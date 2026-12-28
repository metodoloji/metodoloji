#!/usr/bin/env python3
"""bench_workflow_matched_flag_consumption — does a branch consume only the flags that held?

    python3 scripts/bench/bench_workflow_matched_flag_consumption.py --samples docs/experiments/E-581/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_matched_flag_consumption.py --broken   # rule-7 control

Probes:
  1. an `any` branch matching its first clause clears that clause's flag while a flag named only by an unmatched sibling clause survives in state
  2. a nested `all`/`any` branch clears only the flags whose clauses held, and a later stage still fires on the surviving flag
  3. a single-key conditional branch and a default/unconditional edge keep the existing consumption contract (single flag cleared, no flag cleared on the default)
  4. when both `any` clauses match, both flags are consumed, and `flag` setting a declared value after the branch still works while late/completed refusals keep precedence
  5. unconditional and conditional end edges clear no flags, and missing/corrupt-run refusals stay intact
  6. consumption results are deterministic, rooted, isolated across sibling roots, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-581 workflow spec that clears every key referenced by a taken condition.

The metric is `workflow_matched_flag_consumption_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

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
# The evidence plane enforces at most this many `contains` tokens per stage
# (E-578): the matcher truncates to the bound, so a longer declared list would
# silently stop enforcing its trailing tokens. Validation refuses it instead.
MAX_CONTAINS = 32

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
                    elif contains is not None and len(contains) > MAX_CONTAINS:
                        problems.append(
                            f"stage '{st_id}': evidence.contains has "
                            f"{len(contains)} tokens — at most {MAX_CONTAINS} are "
                            f"enforced (a longer list would silently drop the rest)")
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
                    else:
                        if not argv[0].strip():
                            problems.append(
                                f"stage '{st_id}': evidence.argv[0] must name the "
                                f"command to run (got {argv[0]!r})")
                        nul = next((i for i, a in enumerate(argv) if "\x00" in a),
                                   None)
                        if nul is not None:
                            problems.append(
                                f"stage '{st_id}': evidence.argv[{nul}] must not "
                                f"contain a NUL byte — a command argument cannot "
                                f"carry one")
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

    stages_by_id: dict[str, dict] = {}
    for st in stages:
        if isinstance(st, dict) and isinstance(st.get("id"), str):
            stages_by_id.setdefault(st["id"], st)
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
                target_stage = stages_by_id.get(req)
                if (target_stage is not None
                        and target_stage.get("terminal") is True):
                    problems.append(
                        f"stage '{st_id}': requires '{req}' but '{req}' is "
                        f"terminal — completing it ends the run, so it can "
                        f"never be completed first")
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


def _collect_flag_values(when, out: dict[str, set[str]]) -> None:
    if not isinstance(when, dict):
        return
    if "key" in when:
        key = when.get("key")
        equals = when.get("equals")
        if isinstance(key, str) and key:
            out.setdefault(key, set()).add(
                equals if isinstance(equals, str) else str(equals))
        return
    for sub in ("all", "any"):
        for clause in when.get(sub, []) or []:
            _collect_flag_values(clause, out)


def declared_flag_values(spec: dict) -> dict[str, list[str]]:
    """Every value each branch flag condition compares against, sorted."""
    out: dict[str, set[str]] = {}
    for stage in (spec or {}).get("stages", []) or []:
        if not isinstance(stage, dict):
            continue
        for edge in stage.get("next", []) or []:
            if not isinstance(edge, dict):
                continue
            _collect_flag_values(edge.get("when"), out)
    return {key: sorted(values) for key, values in out.items()}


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
        if "matched_condition_keys" not in spec_text:
            raise AssertionError("workflow spec changed; update the bench control")
        spec_mod.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


def _workflow(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "scripts" / "workflow.py"),
         *args, "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(root), env=env)


def _workflow_json(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    proc = _workflow(plugin, root, *args)
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return proc, data


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         "audit", "--runtime=claude"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _branch_spec(flag: str = "go", value: str = "true") -> dict:
    return {
        "id": "demo",
        "title": "Branch flag demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": flag, "equals": value}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _multi_value_spec() -> dict:
    return {
        "id": "multi",
        "title": "Multi value demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"any": [
                         {"key": "state", "equals": "in progress"},
                         {"key": "state", "equals": ""}]}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _linear_spec() -> dict:
    return {
        "id": "linear",
        "title": "Linear demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _create_custom(plugin: pathlib.Path, project: pathlib.Path,
                   slug: str, spec: dict):
    spec_path = _write_file(project / "spec.json",
                            json.dumps(spec, ensure_ascii=False))
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _state_path(project: pathlib.Path, slug: str = "demo") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _any_branch_spec() -> dict:
    return {
        "id": "any-consume",
        "title": "Any consume",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"any": [
                     {"key": "go", "equals": "true"},
                     {"key": "hold", "equals": "yes"}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [
                 {"to": "c", "when": {"key": "hold", "equals": "true"}},
                 {"to": "done"},
             ]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _nested_branch_spec() -> dict:
    return {
        "id": "nested-consume",
        "title": "Nested consume",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"any": [
                         {"key": "state", "equals": "redo"},
                         {"key": "force", "equals": "true"},
                     ]}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [
                 {"to": "c", "when": {"key": "state", "equals": "keep"}},
                 {"to": "done"},
             ]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _single_branch_spec() -> dict:
    return {
        "id": "single-consume",
        "title": "Single consume",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": "go", "equals": "true"}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _spec_file(project: pathlib.Path, name: str, spec: dict) -> pathlib.Path:
    return _write_file(project / name,
                       json.dumps(spec, ensure_ascii=False))


def _create_flags(plugin, project, slug, spec, flags):
    path = _spec_file(project, f"{slug}.json", spec)
    args = ["create", "--spec", str(path), "--slug", slug]
    for key, value in flags.items():
        args += ["--flag", f"{key}={value}"]
    return _workflow_json(plugin, project, *args)


def _probe_any_branch_consumes_only_matched_clause(root):
    plugin = _plugin_for(root)
    project = _project(root, "any consume project")
    spec = _any_branch_spec()
    path = _spec_file(project, "any.json", spec)
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "any",
        "--flag", "go=true", "--flag", "hold=true")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "any", "--stage", "a",
        "--note", "a")
    status_proc, status = _workflow_json(
        plugin, project, "status", "--slug", "any")
    state = store_flags(project, "any")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and comp_proc.returncode == 0 and comp.get("ok") is True
          and comp.get("current") == "b"
          and comp.get("next", {}).get("cleared") == ["go"]
          and status_proc.returncode == 0
          and status.get("flags") == {"go": "", "hold": "true"}
          and state == {"go": "", "hold": "true"}
          and not list(_caller(root).iterdir()))
    return ok, (f"create={create_proc.returncode} comp={comp_proc.returncode} "
                f"current={comp.get('current')} "
                f"cleared={comp.get('next', {}).get('cleared')!r} "
                f"status_flags={status.get('flags')!r} state={state!r}")


def _probe_nested_branch_clears_only_holding_clauses(root):
    plugin = _plugin_for(root)
    project = _project(root, "nested consume project")
    spec = _nested_branch_spec()
    path = _spec_file(project, "nested.json", spec)
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "nested",
        "--flag", "tier=2", "--flag", "state=keep", "--flag", "force=true")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "nested", "--stage", "a",
        "--note", "a")
    status = _workflow_json(
        plugin, project, "status", "--slug", "nested")[1]
    next_comp_proc, next_comp = _workflow_json(
        plugin, project, "complete", "--slug", "nested", "--stage", "b",
        "--note", "b")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and comp_proc.returncode == 0 and comp.get("ok") is True
          and comp.get("current") == "b"
          and comp.get("next", {}).get("cleared") == ["tier", "force"]
          and status.get("flags") == {"tier": "", "state": "keep",
                                      "force": ""}
          and next_comp_proc.returncode == 0
          and next_comp.get("current") == "c"
          and next_comp.get("next", {}).get("cleared") == ["state"]
          and not list(_caller(root).iterdir()))
    return ok, (f"create={create_proc.returncode} comp={comp_proc.returncode} "
                f"current={comp.get('current')} "
                f"cleared={comp.get('next', {}).get('cleared')!r} "
                f"flags={status.get('flags')!r} "
                f"next={next_comp.get('current')}/"
                f"{next_comp.get('next', {}).get('cleared')!r}")


def _probe_single_and_default_consumption_contract(root):
    plugin = _plugin_for(root)
    project = _project(root, "single consume project")
    path = _spec_file(project, "single.json", _single_branch_spec())
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "single",
        "--flag", "go=true")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "single", "--stage", "a",
        "--note", "a")
    single_flags = _workflow_json(
        plugin, project, "status", "--slug", "single")[1].get("flags")
    default_proc, default = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "default")
    default_comp_proc, default_comp = _workflow_json(
        plugin, project, "complete", "--slug", "default", "--stage", "a",
        "--note", "a")
    default_flags = _workflow_json(
        plugin, project, "status", "--slug", "default")[1].get("flags")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and comp_proc.returncode == 0 and comp.get("current") == "b"
          and comp.get("next", {}).get("cleared") == ["go"]
          and single_flags == {"go": ""}
          and default_proc.returncode == 0
          and default_comp_proc.returncode == 0
          and default_comp.get("status") == "completed"
          and default_comp.get("next") == {"decision": "advance",
                                           "stage": "done", "cleared": []}
          and default_flags == {}
          and not list(_caller(root).iterdir()))
    return ok, (f"single={comp_proc.returncode}/"
                f"{comp.get('next', {}).get('cleared')!r}/{single_flags!r} "
                f"default={default_comp_proc.returncode}/"
                f"{default_comp.get('next')!r}/{default_flags!r}")


def _probe_both_any_clauses_consumed_and_flag_after_branch(root):
    plugin = _plugin_for(root)
    project = _project(root, "both any project")
    spec = _any_branch_spec()
    path = _spec_file(project, "any.json", spec)
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "both",
        "--flag", "go=true", "--flag", "hold=yes")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "both", "--stage", "a",
        "--note", "a")
    cleared = comp.get("next", {}).get("cleared")
    after_flags = _workflow_json(
        plugin, project, "status", "--slug", "both")[1].get("flags")
    bad_proc, bad = _workflow_json(
        plugin, project, "flag", "--slug", "both", "--key", "go",
        "--value", "no")
    good_proc, good = _workflow_json(
        plugin, project, "flag", "--slug", "both", "--key", "hold",
        "--value", "true")
    comp_b_proc, comp_b = _workflow_json(
        plugin, project, "complete", "--slug", "both", "--stage", "b",
        "--note", "b")
    done_comp_proc, done_comp = _workflow_json(
        plugin, project, "complete", "--slug", "both", "--stage", "c",
        "--note", "c")
    late_proc, late = _workflow_json(
        plugin, project, "flag", "--slug", "both", "--key", "go",
        "--value", "false")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and comp_proc.returncode == 0
          and sorted(cleared or []) == ["go", "hold"]
          and after_flags == {"go": "", "hold": ""}
          and bad_proc.returncode == 1 and bad.get("ok") is False
          and "matching flag" in str(bad.get("error") or "")
          and good_proc.returncode == 0 and good.get("ok") is True
          and comp_b_proc.returncode == 0 and comp_b.get("current") == "c"
          and done_comp_proc.returncode == 0
          and done_comp.get("status") == "completed"
          and late_proc.returncode == 1 and late.get("ok") is False
          and "completed" in str(late.get("error") or "")
          and not list(_caller(root).iterdir()))
    return ok, (f"cleared={cleared!r} flags={after_flags!r} "
                f"bad_rc={bad_proc.returncode} good_rc={good_proc.returncode} "
                f"next={comp_b.get('current')} final={done_comp.get('status')} "
                f"late={late_proc.returncode}")


def _probe_end_edges_and_broken_runs(root):
    plugin = _plugin_for(root)
    project = _project(root, "end edge consume project")
    spec = {
        "id": "end-edge",
        "title": "End edge",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "end", "when": {"any": [
                     {"key": "tier", "equals": "2"},
                     {"key": "state", "equals": "ready"}]}},
                 {"to": "done"},
             ]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    path = _spec_file(project, "end.json", spec)
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(path), "--slug", "end",
        "--flag", "tier=2", "--flag", "state=ready")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "end", "--stage", "a",
        "--note", "a")
    end_flags = _workflow_json(
        plugin, project, "status", "--slug", "end")[1].get("flags")
    # A plain unconditional edge leaves flags untouched as well.
    spec2 = {
        "id": "plain-edge",
        "title": "Plain edge",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [
                 {"to": "done", "when": {"key": "go", "equals": "true"}},
                 {"to": "done"},
             ]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    path2 = _spec_file(project, "plain.json", spec2)
    p_create, _ = _workflow_json(
        plugin, project, "create", "--spec", str(path2), "--slug", "plain",
        "--flag", "go=true")
    p_comp_proc, p_comp = _workflow_json(
        plugin, project, "complete", "--slug", "plain", "--stage", "a",
        "--note", "a")
    plain_flags = _workflow_json(
        plugin, project, "status", "--slug", "plain")[1].get("flags")
    missing_proc, missing = _workflow_json(
        plugin, project, "status", "--slug", "absent")
    corrupt_path = _write_file(
        project / ".metodoloji" / "workflow" / "corrupt.state.json",
        "{{{corrupt")
    corrupt_proc, corrupt = _workflow_json(
        plugin, project, "status", "--slug", "corrupt")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and comp_proc.returncode == 0
          and comp.get("next") == {"decision": "end"}
          and end_flags == {"tier": "2", "state": "ready"}
          and p_create.returncode == 0
          and p_comp_proc.returncode == 0 and p_comp.get("current") == "b"
          and plain_flags == {"go": "true"}
          and missing_proc.returncode == 1
          and "no workflow 'absent'" in str(missing.get("error") or "")
          and corrupt_proc.returncode == 1
          and "corrupt" in str(corrupt.get("error") or "")
          and corrupt_path.read_bytes() == b"{{{corrupt"
          and not list(_caller(root).iterdir()))
    return ok, (f"end={comp_proc.returncode}/{comp.get('next')!r}/"
                f"{end_flags!r} plain={p_comp.get('current')}/"
                f"{plain_flags!r} missing="
                f"{str(missing.get('error') or '')!r}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    path_a = _spec_file(project_a, "any.json", _any_branch_spec())
    path_b = _spec_file(project_b, "any.json", _any_branch_spec())
    results = []
    for project, path in ((project_a, path_a), (project_b, path_b)):
        first_create = _workflow_json(
            plugin, project, "create", "--spec", str(path), "--slug", "any",
            "--flag", "go=true", "--flag", "hold=true")
        if first_create[1].get("ok"):
            one = _workflow_json(
                plugin, project, "complete", "--slug", "any", "--stage", "a",
                "--note", "a")
            cleared_a = one[1].get("next", {}).get("cleared")
            flags_a = _workflow_json(
                plugin, project, "status", "--slug", "any")[1].get("flags")
        else:
            cleared_a, flags_a = None, None
        second_create = _workflow_json(
            plugin, project, "create", "--spec", str(path), "--slug", "any",
            "--force", "--flag", "go=false", "--flag", "hold=true")
        # The second root cannot declare go=false, so this is only expected to
        # refuse; we compare the first run's observable consumption instead.
        results.append((cleared_a, flags_a, second_create[0].returncode))
    ok = (results[0][0] == results[1][0] == ["go"]
          and results[0][1] == results[1][1] == {"go": "", "hold": "true"}
          and results[0][2] == results[1][2] == 1
          and not list(_caller(root).iterdir()))
    return ok, f"results={results!r}"


def store_flags(project: pathlib.Path, slug: str) -> dict:
    path = _state_path(project, slug)
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("flags", {})
    except (OSError, ValueError):
        return {}


PROBES = (
    _probe_any_branch_consumes_only_matched_clause,
    _probe_nested_branch_clears_only_holding_clauses,
    _probe_single_and_default_consumption_contract,
    _probe_both_any_clauses_consumed_and_flag_after_branch,
    _probe_end_edges_and_broken_runs,
    _probe_deterministic_isolated,
)

PROBE_NAMES = (
    "an `any` branch matching its first clause clears that clause's flag while a flag named only by an unmatched sibling clause survives in state",
    "a nested `all`/`any` branch clears only the flags whose clauses held, and a later stage still fires on the surviving flag",
    "a single-key conditional branch and a default/unconditional edge keep the existing consumption contract (single flag cleared, no flag cleared on the default)",
    "when both `any` clauses match, both flags are consumed, and `flag` setting a declared value after the branch still works while late/completed refusals keep precedence",
    "unconditional and conditional end edges clear no flags, and missing/corrupt-run refusals stay intact",
    "consumption results are deterministic, rooted, isolated across sibling roots, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e581-matched-flags-"))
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
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("workflow_matched_flag_consumption_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
