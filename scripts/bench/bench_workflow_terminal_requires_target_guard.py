#!/usr/bin/env python3
"""bench_workflow_terminal_requires_target_guard — can a stage require a terminal stage that ends the run before it can be met?

    python3 scripts/bench/bench_workflow_terminal_requires_target_guard.py --samples docs/experiments/E-576/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_terminal_requires_target_guard.py --broken   # rule-7 control

Probes:
  1. CLI `validate` refuses a `requires` target that is terminal (with or without evidence, alone or mixed with a non-terminal requirement) while non-terminal requires chains, terminal stages declaring requires and both builtins validate
  2. CLI `create` refuses a terminal-requires-target spec before writing, leaving an existing sibling run's state and events byte-identical
  3. a non-terminal requires chain creates and completes end to end while a terminal-requires-target spec is never writable
  4. terminal-requires-target diagnostics name the stage and requirement and keep other problems in the same spec
  5. terminal-requires-target refusals are deterministic and isolated across sibling roots with no project path leaked and empty caller cwds
  6. terminal-requires-target refusals are command-free and create no workflow directory

`--broken` copies the plugin and restores the pre-E-576 workflow spec without terminal requires-target detection.

The metric is `workflow_terminal_requires_target_guard_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_TERMINAL_REQUIRES = (
    "stage 'b': requires 'done' but 'done' is terminal — completing it ends "
    "the run, so it can never be completed first"
)

_OLD_SPEC_SOURCE = r'''"""Workflow spec — schema, validation, and deterministic transition computation.

A workflow is DECLARED data, never model improvisation. The model authors the
spec from the user's intent (that part is creative); everything after is
mechanical: which stage is current, whether it may start, whether its evidence
is real, and which stage comes next are all computed from the spec plus the
recorded state. That is the property that makes a multi-session process
"correct and stable" instead of "usually remembered".

Spec shape (JSON)::

    {
      "id": "seo-visibility",
      "version": 1,
      "title": "SEO visibility + performance",
      "intent": "one paragraph: what this workflow is for",
      "artifact": "issues.md",          # optional durable source of truth
      "start": "analyze",
      "stages": [
        {"id": "analyze", "title": "...", "goal": "...",
         "actions": ["what the executor must do"],
         "evidence": {"kind": "artifact", "path": "issues.md",
                      "contains": ["ISSUE-"], "min": 1},
         "next": [{"to": "map"}]},
        {"id": "map", "title": "...", "requires": ["analyze"], "next": [{"to": "plan"}]},
        {"id": "plan", "title": "...", "next": [{"to": "apply"}]},
        {"id": "apply", "title": "...", "next": [{"to": "test"}]},
        {"id": "test", "title": "...",
         "next": [{"to": "apply", "when": {"key": "regressed", "equals": "true"}},
                  {"to": "done"}]},
        {"id": "done", "title": "Complete", "terminal": true}
      ]
    }

Condition grammar (``when``), deliberately tiny and total:

    {"key": "<flag>", "equals": "<string>"}       # flag value == string
    {"all": [<cond>, ...]}                          # every condition holds
    {"any": [<cond>, ...]}                          # at least one holds
    {} / null                                       # always true

A conditional edge whose key held is "consumed": the engine clears that key
after taking it, so an unset flag falls through to the default edge next time
and a branch can never loop forever on a stale value.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import sys

EVIDENCE_KINDS = ("artifact", "command", "note")
CLEARED_FLAG_VALUE = ""

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class SpecError(ValueError):
    """A spec is malformed or internally inconsistent."""


def load(path: str | pathlib.Path) -> dict:
    """Read a JSON spec, validate it, and return it (raises SpecError)."""
    p = pathlib.Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SpecError(f"cannot read spec {p}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SpecError(f"spec {p} is not valid JSON: {exc}") from exc
    problems = validate(data)
    if problems:
        raise SpecError("; ".join(problems))
    return data


def stage_by_id(spec: dict, stage_id: str) -> dict | None:
    for st in spec.get("stages", []):
        if st.get("id") == stage_id:
            return st
    return None


def spec_id(spec: dict) -> str:
    return str(spec.get("id", "")).strip()


def expand(spec: dict, *, project_root: str, slug: str) -> dict:
    """Fill a run's environment placeholders in its copy of the spec.

    The spec is committed data; the machine and the run are not. `{python}`
    keeps the interpreter that invoked the kernel (Windows has no `python3`),
    `{project-root}` / `{metodoloji-root}` keep the two roots distinct, and
    `{slug}` scopes evidence to ONE run — which is what stops one story's
    completion being proven by another story's record.
    """
    repo = str(pathlib.Path(__file__).resolve().parents[2])
    values = {
        "{python}": sys.executable,
        "{project-root}": str(project_root),
        "{metodoloji-root}": repo,
        "{slug}": str(slug),
    }

    def fill(text: str) -> str:
        out = str(text)
        for key, value in values.items():
            out = out.replace(key, value)
        return out

    for stage in spec.get("stages", []) or []:
        ev = stage.get("evidence")
        if not isinstance(ev, dict):
            continue
        if isinstance(ev.get("path"), str):
            ev["path"] = fill(ev["path"])
        if isinstance(ev.get("argv"), list):
            ev["argv"] = [fill(a) for a in ev["argv"]]
    return spec


def validate(spec: dict) -> list[str]:
    """Return a list of structural problems; empty means the spec is runnable."""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec is not an object"]

    sid = spec.get("id")
    if not sid or not isinstance(sid, str) or not _ID_RE.match(sid):
        problems.append("missing or malformed 'id' (lowercase [a-z0-9._-])")
    title = spec.get("title")
    if "title" not in spec:
        problems.append("missing 'title'")
    elif not isinstance(title, str):
        problems.append("'title' must be a string")
    elif not title.strip():
        problems.append("missing 'title'")
    artifact = spec.get("artifact")
    if artifact is not None and not isinstance(artifact, str):
        problems.append("'artifact' must be a string")
    intent = spec.get("intent")
    if intent is not None and not isinstance(intent, str):
        problems.append("'intent' must be a string")
    version = spec.get("version")
    if version is not None and (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version < 1):
        problems.append("'version' must be a positive integer")

    stages = spec.get("stages")
    if not isinstance(stages, list) or not stages:
        problems.append("'stages' must be a non-empty list")
        return problems

    ids: list[str] = []
    for i, st in enumerate(stages):
        if not isinstance(st, dict):
            problems.append(f"stage[{i}] is not an object")
            continue
        st_id = st.get("id")
        if not st_id or not isinstance(st_id, str) or not _ID_RE.match(st_id):
            problems.append(f"stage[{i}] has a missing/malformed id")
            continue
        if st_id in ids:
            problems.append(f"duplicate stage id '{st_id}'")
        ids.append(st_id)
        if st_id == "end":
            problems.append(
                "stage 'end': id 'end' is reserved — 'end' is the edge "
                "sentinel that finishes a run; rename the stage")
            continue
        st_title = st.get("title")
        if "title" not in st:
            problems.append(f"stage '{st_id}' has no title")
        elif not isinstance(st_title, str):
            problems.append(f"stage '{st_id}': title must be a string")
        elif not st_title.strip():
            problems.append(f"stage '{st_id}' has no title")
        goal = st.get("goal")
        if goal is not None and not isinstance(goal, str):
            problems.append(f"stage '{st_id}': goal must be a string")
        actions = st.get("actions")
        if actions is not None:
            if not isinstance(actions, list):
                problems.append(
                    f"stage '{st_id}': actions must be a list of strings")
            else:
                for i, action in enumerate(actions):
                    if not isinstance(action, str):
                        problems.append(
                            f"stage '{st_id}': actions[{i}] must be a string")
                    elif not action.strip():
                        problems.append(
                            f"stage '{st_id}': actions[{i}] must be a "
                            f"non-empty string")

        terminal = st.get("terminal", False)
        if not isinstance(terminal, bool):
            problems.append(
                f"stage '{st_id}': terminal must be a boolean "
                f"(true or false, got {terminal!r})")
        terminal = bool(terminal)

        ev = st.get("evidence")
        if ev is not None:
            if not isinstance(ev, dict):
                problems.append(f"stage '{st_id}': evidence must be an object")
            else:
                kind = ev.get("kind")
                if kind not in EVIDENCE_KINDS:
                    problems.append(
                        f"stage '{st_id}': evidence.kind must be one of {EVIDENCE_KINDS}")
                if kind == "artifact":
                    path = ev.get("path")
                    if not isinstance(path, str) or not path.strip():
                        problems.append(f"stage '{st_id}': artifact evidence needs 'path'")
                    contains = ev.get("contains")
                    if contains is not None and not (
                            isinstance(contains, list)
                            and all(isinstance(t, str) for t in contains)):
                        problems.append(
                            f"stage '{st_id}': evidence.contains must be a list of strings")
                    elif contains is not None and any(t == "" for t in contains):
                        problems.append(
                            f"stage '{st_id}': evidence.contains entries must be "
                            f"non-empty strings (an empty token matches any file)")
                    min_val = ev.get("min", 1)
                    if isinstance(min_val, bool) or not isinstance(min_val, int):
                        problems.append(
                            f"stage '{st_id}': evidence.min must be an integer")
                    elif min_val < 1:
                        problems.append(
                            f"stage '{st_id}': evidence.min must be >= 1 (got {min_val})")
                if kind == "command":
                    argv = ev.get("argv")
                    if not (isinstance(argv, list) and argv
                            and all(isinstance(a, str) and a for a in argv)):
                        problems.append(
                            f"stage '{st_id}': evidence.argv must be a non-empty list of strings")
                    elif not argv[0].strip():
                        problems.append(
                            f"stage '{st_id}': evidence.argv[0] must name the "
                            f"command to run (got {argv[0]!r})")
                    if "rc" in ev and (isinstance(ev["rc"], bool)
                                       or not isinstance(ev["rc"], int)):
                        problems.append(
                            f"stage '{st_id}': evidence.rc must be an integer")
                    if "timeout" in ev and (
                            isinstance(ev["timeout"], bool)
                            or not isinstance(ev["timeout"], int)
                            or ev["timeout"] < 1):
                        problems.append(
                            f"stage '{st_id}': evidence.timeout must be a positive integer")
                    if "retry_delay" in ev:
                        delay = ev["retry_delay"]
                        if (isinstance(delay, bool)
                                or not isinstance(delay, (int, float))
                                or delay < 0
                                or (isinstance(delay, float)
                                    and not math.isfinite(delay))):
                            problems.append(
                                f"stage '{st_id}': evidence.retry_delay must be a non-negative "
                                f"number and finite (got {delay!r})")
        elif not terminal:
            # Evidence is how a stage is proven done; a non-terminal stage with
            # none would let `complete` advance on nothing — reject it.
            problems.append(f"stage '{st_id}' has no 'evidence' (use kind 'note' for a statement)")

    id_set = set(ids)
    start = spec.get("start")
    if not isinstance(start, str) or not start or start not in id_set:
        problems.append(f"'start' must name a stage ({start!r} is not one)")
    else:
        start_stage = next((st for st in stages
                            if isinstance(st, dict) and st.get("id") == start),
                           None)
        if (start_stage is not None and start_stage.get("terminal") is True
                and not start_stage.get("evidence")):
            problems.append(
                f"'start' cannot be a terminal stage with no evidence — "
                f"stage '{start}' is an end marker")

    requires_map: dict[str, list[str]] = {}
    for st in stages:
        if not isinstance(st, dict) or st.get("id") not in id_set:
            continue
        st_id = st["id"]
        requires = st.get("requires", [])
        if requires is None:
            requires = []
        if not isinstance(requires, list):
            problems.append(f"stage '{st_id}': requires must be a list of stage ids")
        else:
            for i, req in enumerate(requires):
                if not isinstance(req, str) or not req:
                    problems.append(
                        f"stage '{st_id}': requires[{i}] must be a stage id string")
                    continue
                if req == st_id:
                    problems.append(f"stage '{st_id}': requires itself")
                    continue
                if req not in id_set:
                    problems.append(f"stage '{st_id}': requires unknown stage '{req}'")
                    continue
                requires_map.setdefault(st_id, []).append(req)
            if (st_id == start and requires
                    and any(isinstance(r, str) and r and r != st_id
                            for r in requires)):
                problems.append(
                    f"stage '{st_id}': 'start' stage cannot require other "
                    f"stages — nothing is completed before it")
            if (st.get("terminal") is True and not st.get("evidence")
                    and requires
                    and any(isinstance(r, str) and r and r != st_id
                            for r in requires)):
                problems.append(
                    f"stage '{st_id}': terminal end marker cannot require "
                    f"other stages — entering it finishes the run without "
                    f"checking requires")
        nxt = st.get("next", [])
        if bool(st.get("terminal")):
            if nxt:
                problems.append(f"terminal stage '{st_id}' must not declare 'next'")
            continue
        if not isinstance(nxt, list) or not nxt:
            problems.append(f"non-terminal stage '{st_id}' has no 'next' edge")
            continue
        always_index: int | None = None
        for j, edge in enumerate(nxt):
            if not isinstance(edge, dict):
                problems.append(f"stage '{st_id}': next[{j}] is not an object")
                continue
            when = edge.get("when")
            when_valid = (when is None or _valid_when(when))
            if not when_valid:
                problems.append(f"stage '{st_id}': next[{j}].when is malformed")
            to = edge.get("to")
            if to is None:
                problems.append(
                    f"stage '{st_id}': next[{j}] needs a 'to' (name a stage or 'end')")
            elif not isinstance(to, str) or not to:
                problems.append(
                    f"stage '{st_id}': next[{j}].to must be a stage id or "
                    f"'end' (got {to!r})")
            elif to != "end" and to not in id_set:
                problems.append(f"stage '{st_id}': next[{j}].to names unknown stage '{to}'")
            if not when_valid:
                continue
            if always_index is not None:
                problems.append(
                    f"stage '{st_id}': next[{j}] is shadowed by the "
                    f"unconditional edge next[{always_index}] before it")
            elif _always_true(when):
                always_index = j

    # A cycle in `requires` is a deadlock: every member waits for another
    # member to complete first, and nothing can complete it. Report each cycle
    # once, naming the first stage in declaration order that closes it.
    seen_cycle_nodes: set[str] = set()
    for st_id in ids:
        if st_id in seen_cycle_nodes:
            continue
        path_stack: list[str] = [st_id]
        on_path: set[str] = {st_id}
        cycle = _find_requires_cycle(requires_map, st_id, path_stack, on_path)
        if cycle:
            seen_cycle_nodes.update(cycle)
            problems.append(
                f"stage '{cycle[0]}': requires cycle "
                + " -> ".join(cycle + [cycle[0]]))

    # Reachability: an unreachable stage is dead weight the executor can never
    # enter, so the spec does not do what it looks like it does.
    reachable = _reachable(spec, start)
    for st_id in ids:
        if st_id != "end" and st_id not in reachable:
            problems.append(f"stage '{st_id}' is unreachable from start '{start}'")

    # A requirement that can only be reached by going THROUGH the requiring
    # stage is a deadlock even in an acyclic graph: the run must complete `s`
    # to reach `r`, and `s` refuses to complete until `r` is completed.
    reported: set[tuple[str, str]] = set()
    for st_id in ids:
        for req in requires_map.get(st_id, []):
            if (st_id, req) in reported:
                continue
            if req not in reachable:
                continue
            if req not in _reachable(spec, start, blocked=st_id):
                reported.add((st_id, req))
                problems.append(
                    f"stage '{st_id}': requires '{req}' but '{req}' is only "
                    f"reachable through '{st_id}' — completing '{st_id}' "
                    f"first would deadlock")
    return problems


def _find_requires_cycle(graph: dict[str, list[str]], start: str,
                         path: list[str], on_path: set[str]) -> list[str] | None:
    """Return the first requires cycle reachable from ``start``, or None."""
    for req in graph.get(start, []):
        if req in on_path:
            idx = path.index(req)
            return path[idx:]
        path.append(req)
        on_path.add(req)
        found = _find_requires_cycle(graph, req, path, on_path)
        if found:
            return found
        on_path.discard(req)
        path.pop()
    return None


def _valid_when(when) -> bool:
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        key = when.get("key")
        equals = when.get("equals")
        return (set(when) == {"key", "equals"}
                and isinstance(key, str)
                and bool(key)
                and key == key.strip()
                and isinstance(equals, str)
                and equals == equals.strip())
    if "all" in when:
        return (set(when) == {"all"}
                and isinstance(when["all"], list)
                and all(_valid_when(c) for c in when["all"]))
    if "any" in when:
        return (set(when) == {"any"}
                and isinstance(when["any"], list)
                and all(_valid_when(c) for c in when["any"]))
    return False


def _always_true(when) -> bool:
    """True when a ``when`` condition matches every flag context."""
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        return False
    if "all" in when:
        return (isinstance(when["all"], list)
                and all(_always_true(c) for c in when["all"]))
    if "any" in when:
        return (isinstance(when["any"], list)
                and any(_always_true(c) for c in when["any"]))
    return False


def _reachable(spec: dict, start: str, *, blocked: str | None = None) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    by_id = {st.get("id"): st for st in spec.get("stages", []) if isinstance(st, dict)}
    while stack:
        sid = stack.pop()
        if not isinstance(sid, str) or sid in seen or sid not in by_id:
            continue
        if sid == blocked:
            continue
        seen.add(sid)
        for edge in (by_id[sid].get("next") or []):
            if not isinstance(edge, dict):
                continue
            to = edge.get("to")
            if isinstance(to, str) and to and to != "end":
                stack.append(to)
    return seen


def evaluate_when(when, ctx: dict) -> bool:
    """Evaluate a ``when`` condition against a flat {flag: value} context."""
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        return str(ctx.get(when["key"], "")) == str(when.get("equals", ""))
    if "all" in when:
        return all(evaluate_when(c, ctx) for c in when["all"])
    if "any" in when:
        return any(evaluate_when(c, ctx) for c in when["any"])
    return False


def condition_keys(when) -> list[str]:
    """Flag names a ``when`` reads (used to clear consumed branch flags)."""
    out: list[str] = []
    if not isinstance(when, dict):
        return out
    if "key" in when:
        out.append(str(when["key"]))
    for sub in ("all", "any"):
        for c in when.get(sub, []) or []:
            out.extend(condition_keys(c))
    return out


def declared_flag_keys(spec: dict) -> list[str]:
    """Every branch flag a spec's conditional edges can read, sorted."""
    out: list[str] = []
    for stage in (spec or {}).get("stages", []) or []:
        if not isinstance(stage, dict):
            continue
        for edge in stage.get("next", []) or []:
            if not isinstance(edge, dict):
                continue
            for key in condition_keys(edge.get("when")):
                if key not in out:
                    out.append(key)
    return sorted(out)


def compute_next(spec: dict, *, current: str, completed: set[str],
                 ctx: dict) -> dict:
    """Deterministically decide where the run goes after ``current``.

    Returns one of:
        {"decision": "advance", "stage": <id>, "cleared": [keys]}
        {"decision": "end"}
        {"decision": "blocked", "reason": "<why>"}
    """
    stage = stage_by_id(spec, current)
    if stage is None:
        return {"decision": "blocked", "reason": f"unknown current stage {current!r}"}
    if stage.get("terminal") is True:
        return {"decision": "end"}
    edges = stage.get("next") or []
    for edge in edges:
        when = edge.get("when")
        if not evaluate_when(when, ctx):
            continue
        to = edge.get("to")
        if to == "end":
            return {"decision": "end"}
        if not isinstance(to, str) or not to:
            # An edge with no target is malformed, never an implicit end: only
            # an explicit `"to": "end"` finishes the run (E-559).
            continue
        return {"decision": "advance", "stage": to,
                "cleared": condition_keys(when)}
    return {"decision": "blocked",
            "reason": f"no 'next' edge from '{current}' matched the current state"}
'''


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR", "HOOK_TYPE",
                "METODOLOJI_RUNTIME", "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    return env


def _project(root: pathlib.Path, name: str) -> pathlib.Path:
    path = (pathlib.Path(root) / name).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _caller(root: pathlib.Path) -> pathlib.Path:
    path = (pathlib.Path(root) / "caller it's cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_file(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _copy_plugin(dest: pathlib.Path, *, broken: bool) -> pathlib.Path:
    plugin = pathlib.Path(dest).resolve()
    hooks = plugin / "hooks"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(ROOT / "hooks" / "engine", hooks / "engine", ignore=ignore)
    shutil.copytree(ROOT / "hooks" / "workflow", hooks / "workflow", ignore=ignore)
    scripts = hooks / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "hooks" / "scripts").glob("*.py"):
        shutil.copy2(path, scripts / path.name)
    for config_name in ("config.toml", "config.user.toml"):
        config_path = ROOT / config_name
        if config_path.is_file():
            shutil.copy2(config_path, plugin / config_name)
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        target = plugin / ".claude-plugin" / "plugin.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)
    if broken:
        spec_mod = hooks / "workflow" / "spec.py"
        spec_text = spec_mod.read_text(encoding="utf-8")
        if "completing it ends the run" not in spec_text:
            raise AssertionError("workflow spec changed; update the bench control")
        spec_mod.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


def _workflow(plugin: pathlib.Path, root: pathlib.Path, *args: str,
              cwd: pathlib.Path | None = None):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "scripts" / "workflow.py"),
         *args, "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd or root), env=env)


def _workflow_json(plugin: pathlib.Path, root: pathlib.Path, *args: str,
                   cwd: pathlib.Path | None = None):
    proc = _workflow(plugin, root, *args, cwd=cwd)
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return proc, data


def _spec(requires_by_stage: dict[str, list[str]] | None = None, *,
          slug: str = "chain-demo") -> dict:
    spec = {
        "id": slug,
        "title": "Chain demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["b"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    for stage_id, requires in (requires_by_stage or {}).items():
        next(st for st in spec["stages"] if st["id"] == stage_id)["requires"] = requires
    return spec


def _branch_spec(requires: list[str] | None = None, *,
                 done_evidence: bool = False,
                 slug: str = "terminal-requires-demo") -> dict:
    done: dict = {"id": "done", "title": "Done", "terminal": True}
    if done_evidence:
        done["evidence"] = {"kind": "note"}
    return {
        "id": slug,
        "title": "Terminal requires demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B",
             "requires": list(requires if requires is not None else ["a"]),
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            done,
        ],
    }


def _spec_file(project: pathlib.Path, name: str, spec: dict) -> pathlib.Path:
    return _write_file(project / name,
                       json.dumps(spec, ensure_ascii=False))


def _work_dir(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _probe_terminal_requires_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "terminal requires validate project")
    details = []
    ok = True
    bad_cases = [
        (_branch_spec(["done"]), _TERMINAL_REQUIRES),
        (_branch_spec(["done"], done_evidence=True), _TERMINAL_REQUIRES),
        (_branch_spec(["a", "done"]), _TERMINAL_REQUIRES),
    ]
    for index, (spec, needle) in enumerate(bad_cases):
        path = _spec_file(project, f"bad-{index}.json", spec)
        proc, data = _workflow_json(plugin, project, "validate", "--spec",
                                    str(path))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and needle in error)
        ok = ok and case_ok
        details.append(f"bad-{index}={case_ok}")
    valid = []
    terminal_declares = {
        "id": "terminal-declares",
        "title": "Terminal declares",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "requires": ["b"],
             "evidence": {"kind": "note"}, "terminal": True},
        ],
    }
    good_cases = [
        ("acyclic", _spec()),
        ("branch", _branch_spec(["a"])),
        ("terminal-declares", terminal_declares),
    ]
    for index, (name, spec) in enumerate(good_cases):
        path = _spec_file(project, f"ok-{index}.json", spec)
        proc, data = _workflow_json(plugin, project, "validate", "--spec",
                                    str(path))
        case_ok = proc.returncode == 0 and data.get("ok") is True
        ok = ok and case_ok
        valid.append(f"{name}={case_ok}")
    for name in ("seo-visibility", "methodology-chain"):
        proc, data = _workflow_json(plugin, project, "validate", "--builtin",
                                    name)
        case_ok = proc.returncode == 0 and data.get("ok") is True
        ok = ok and case_ok
        valid.append(f"{name}={case_ok}")
    ok = ok and not list(_caller(root).iterdir())
    return ok, f"bad={','.join(details)} ok={','.join(valid)}"


def _probe_create_refuses_before_writing(root):
    plugin = _plugin_for(root)
    project = _project(root, "terminal requires create project")
    good = _spec_file(project, "good.json", _spec(slug="existing"))
    _workflow_json(plugin, project, "create", "--spec", str(good), "--slug",
                   "existing")
    state_path = _work_dir(project) / "existing.state.json"
    events_path = _work_dir(project) / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = _bytes(events_path)
    before_files = sorted(p.relative_to(_work_dir(project)).as_posix()
                          for p in _work_dir(project).rglob("*"))
    bad = _spec_file(project, "bad.json",
                     _branch_spec(["done"], slug="bad"))
    proc, data = _workflow_json(plugin, project, "create", "--spec", str(bad),
                                "--slug", "bad")
    error = str(data.get("error") or "")
    after_files = sorted(p.relative_to(_work_dir(project)).as_posix()
                         for p in _work_dir(project).rglob("*"))
    ok = (proc.returncode == 1 and data.get("ok") is False
          and _TERMINAL_REQUIRES in error
          and state_path.read_bytes() == before_state
          and _bytes(events_path) == before_events
          and after_files == before_files
          and not (_work_dir(project) / "bad.state.json").exists()
          and not (_work_dir(project) / "specs" / "bad.json").exists()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} error={error!r} "
                f"files_same={after_files == before_files}")


def _probe_chain_runs_and_terminal_requires_never_writable(root):
    plugin = _plugin_for(root)
    project = _project(root, "terminal requires run project")
    good = _spec_file(project, "good.json", _spec(slug="good-run"))
    created_proc, created = _workflow_json(plugin, project, "create",
                                           "--spec", str(good), "--slug",
                                           "good-run")
    results = []
    for stage in ("a", "b", "c"):
        results.append(_workflow_json(plugin, project, "complete", "--slug",
                                      "good-run", "--stage", stage,
                                      "--note", "ok"))
    final_proc, final = results[-1]
    bad = _spec_file(project, "bad.json",
                     _branch_spec(["done"], slug="bad-run"))
    bad_proc, bad_created = _workflow_json(plugin, project, "create",
                                           "--spec", str(bad), "--slug",
                                           "bad-run")
    ok = (created_proc.returncode == 0 and created.get("ok") is True
          and all(proc.returncode == 0 and data.get("ok") is True
                  for proc, data in results)
          and final_proc.returncode == 0 and final.get("status") == "completed"
          and bad_proc.returncode == 1 and bad_created.get("ok") is False
          and _TERMINAL_REQUIRES in str(bad_created.get("error") or "")
          and not (_work_dir(project) / "bad-run.state.json").exists()
          and not list(_caller(root).iterdir()))
    return ok, (f"created={created.get('ok')} "
                f"steps={[data.get('ok') for _, data in results]} "
                f"status={final.get('status')} "
                f"bad={bad_created.get('error')!r}")


def _probe_diagnostics_keep_context(root):
    plugin = _plugin_for(root)
    project = _project(root, "terminal requires diagnostics project")
    spec = _branch_spec(["done"])
    spec["stages"][0]["title"] = "  "
    spec["stages"][1]["actions"] = [""]
    path = _spec_file(project, "multi.json", spec)
    proc, data = _workflow_json(plugin, project, "validate", "--spec",
                                str(path))
    error = str(data.get("error") or "")
    ok = (proc.returncode == 1 and data.get("ok") is False
          and _TERMINAL_REQUIRES in error
          and "stage 'a' has no title" in error
          and "stage 'b': actions[0] must be a non-empty string" in error
          and not list(_caller(root).iterdir()))
    return ok, f"error={error!r}"


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first terminal it's project")
    project_b = _project(root, "second terminal it's project")
    errors = []
    for project in (project_a, project_b):
        bad = _spec_file(project, "bad.json", _branch_spec(["done"]))
        first_proc, first = _workflow_json(plugin, project, "validate",
                                           "--spec", str(bad))
        second_proc, second = _workflow_json(plugin, project, "validate",
                                             "--spec", str(bad))
        first_error = str(first.get("error") or "")
        second_error = str(second.get("error") or "")
        if (first_proc.returncode != 1 or second_proc.returncode != 1
                or first_error != second_error
                or "can never be completed first" not in first_error):
            return False, (f"project={project.name} "
                           f"repeat={first_error == second_error} "
                           f"error={first_error!r}")
        errors.append(first_error)
    isolated = (errors[0] == errors[1]
                and str(project_a) not in errors[0]
                and str(project_b) not in errors[0])
    ok = isolated and not list(_caller(root).iterdir())
    return ok, f"isolated={isolated} errors={errors!r}"


def _probe_refusals_command_free(root):
    plugin = _plugin_for(root)
    project = _project(root, "command free terminal requires project")
    bad = _spec_file(project, "bad.json", _branch_spec(["done"]))
    val_proc, val = _workflow_json(plugin, project, "validate", "--spec",
                                   str(bad))
    val_text = str(val.get("error") or "")
    create_proc, created = _workflow_json(plugin, project, "create", "--spec",
                                          str(bad), "--slug", "bad")
    create_text = str(created.get("error") or "")
    ok = (val_proc.returncode == 1 and create_proc.returncode == 1
          and "`" not in val_text and "python3" not in val_text
          and ".py" not in val_text
          and "`" not in create_text and "python3" not in create_text
          and ".py" not in create_text
          and not _work_dir(project).exists()
          and not list(_caller(root).iterdir()))
    return ok, (f"validate={val_text!r} create={create_text!r} "
                f"work_dir={_work_dir(project).exists()}")


PROBES = (
    _probe_terminal_requires_refused,
    _probe_create_refuses_before_writing,
    _probe_chain_runs_and_terminal_requires_never_writable,
    _probe_diagnostics_keep_context,
    _probe_deterministic_isolated,
    _probe_refusals_command_free,
)

PROBE_NAMES = (
    "CLI `validate` refuses a `requires` target that is terminal (with or without evidence, alone or mixed with a non-terminal requirement) while non-terminal requires chains, terminal stages declaring requires and both builtins validate",
    "CLI `create` refuses a terminal-requires-target spec before writing, leaving an existing sibling run's state and events byte-identical",
    "a non-terminal requires chain creates and completes end to end while a terminal-requires-target spec is never writable",
    "terminal-requires-target diagnostics name the stage and requirement and keep other problems in the same spec",
    "terminal-requires-target refusals are deterministic and isolated across sibling roots with no project path leaked and empty caller cwds",
    "terminal-requires-target refusals are command-free and create no workflow directory",
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e576-terminal-requires-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("workflow_terminal_requires_target_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
