#!/usr/bin/env python3
"""bench_workflow_when_shape_validation — can a malformed `when` shape validate?

    python3 scripts/bench/bench_workflow_when_shape_validation.py --samples docs/experiments/E-555/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_when_shape_validation.py --broken   # rule-7 control

Probes:
  1. a key condition with non-string equals (int, bool, null) is rejected by CLI validate, while string equals passes
  2. a condition mixing forms or carrying extra keys (`key`+`any`, `key`+extra, `all`+`any`) is rejected by CLI validate
  3. malformed `all`/`any` container shapes (non-list, string) are rejected, while composed string-equals conditions pass
  4. `create` refuses malformed-`when` specs before writing any state or snapshot, and correcting the condition yields a runnable branch
  5. builtin specs validate clean under strict condition shapes, and a string-matched branch fires and consumes its flag
  6. malformed-`when` refusals are deterministic per project, isolated across sibling roots, command-free, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-555 spec module that accepted extra keys and non-string equals.

The metric is `workflow_when_shape_validation_accuracy`.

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
    if not str(spec.get("title", "")).strip():
        problems.append("missing 'title'")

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
        if not str(st.get("title", "")).strip():
            problems.append(f"stage '{st_id}' has no title")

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
                    if "retry_delay" in ev and (
                            isinstance(ev["retry_delay"], bool)
                            or not isinstance(ev["retry_delay"], (int, float))
                            or ev["retry_delay"] < 0):
                        problems.append(
                            f"stage '{st_id}': evidence.retry_delay must be a non-negative number")
        elif not st.get("terminal"):
            # Evidence is how a stage is proven done; a non-terminal stage with
            # none would let `complete` advance on nothing — reject it.
            problems.append(f"stage '{st_id}' has no 'evidence' (use kind 'note' for a statement)")

    id_set = set(ids)
    start = spec.get("start")
    if not start or start not in id_set:
        problems.append(f"'start' must name a stage ({start!r} is not one)")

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
                elif req not in id_set:
                    problems.append(f"stage '{st_id}': requires unknown stage '{req}'")
        nxt = st.get("next", [])
        if st.get("terminal"):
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
            if to not in (None, "end") and to not in id_set:
                problems.append(f"stage '{st_id}': next[{j}].to names unknown stage '{to}'")
            if not when_valid:
                continue
            if always_index is not None:
                problems.append(
                    f"stage '{st_id}': next[{j}] is shadowed by the "
                    f"unconditional edge next[{always_index}] before it")
            elif _always_true(when):
                always_index = j

    # Reachability: an unreachable stage is dead weight the executor can never
    # enter, so the spec does not do what it looks like it does.
    reachable = _reachable(spec, start)
    for st_id in ids:
        if st_id not in reachable:
            problems.append(f"stage '{st_id}' is unreachable from start '{start}'")
    return problems


def _valid_when(when) -> bool:
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        return "equals" in when and isinstance(when["key"], str)
    if "all" in when:
        return isinstance(when["all"], list) and all(_valid_when(c) for c in when["all"])
    if "any" in when:
        return isinstance(when["any"], list) and all(_valid_when(c) for c in when["any"])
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


def _reachable(spec: dict, start: str) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    by_id = {st.get("id"): st for st in spec.get("stages", []) if isinstance(st, dict)}
    while stack:
        sid = stack.pop()
        if sid in seen or sid not in by_id:
            continue
        seen.add(sid)
        for edge in (by_id[sid].get("next") or []):
            to = edge.get("to")
            if to and to != "end":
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
    if stage.get("terminal"):
        return {"decision": "end"}
    edges = stage.get("next") or []
    for edge in edges:
        when = edge.get("when")
        if not evaluate_when(when, ctx):
            continue
        to = edge.get("to")
        if to in (None, "end"):
            return {"decision": "end"}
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
        if "_always_true" not in spec_text:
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


def _spec(when=None) -> dict:
    edge = {"to": "b"}
    if when is not None:
        edge["when"] = when
    return {
        "id": "when-shape",
        "title": "When shape",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [edge, {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _validate(plugin: pathlib.Path, project: pathlib.Path, name: str,
              spec: dict):
    path = _write_file(project / f"{name}.json",
                       json.dumps(spec, ensure_ascii=False))
    proc, data = _workflow_json(plugin, project, "validate", "--spec", str(path))
    return proc, data, path


def _probe_non_string_equals(root):
    plugin = _plugin_for(root)
    project = _project(root, "non string equals project")
    cases = [
        ("int-equals", {"key": "go", "equals": 123}),
        ("bool-equals", {"key": "go", "equals": True}),
        ("null-equals", {"key": "go", "equals": None}),
    ]
    details = []
    ok = True
    for name, when in cases:
        proc, data, _ = _validate(plugin, project, name, _spec(when))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "stage 'a': next[0].when is malformed" in error)
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    good_proc, good_data, _ = _validate(
        plugin, project, "string-equals",
        _spec({"key": "go", "equals": "123"}))
    ok = ok and good_proc.returncode == 0 and good_data.get("ok") is True
    return ok, (f"cases={','.join(details)} good_rc={good_proc.returncode} "
                f"good_ok={good_data.get('ok')}")


def _probe_mixed_forms(root):
    plugin = _plugin_for(root)
    project = _project(root, "mixed forms project")
    cases = [
        ("key-and-any", {"key": "go", "equals": "x", "any": []}),
        ("key-and-extra", {"key": "go", "equals": "x", "extra": 1}),
        ("all-and-any", {"all": [{"key": "go", "equals": "x"}], "any": []}),
        ("all-and-extra", {"all": [], "extra": True}),
    ]
    details = []
    ok = True
    for name, when in cases:
        proc, data, _ = _validate(plugin, project, name, _spec(when))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "when is malformed" in error)
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    return ok, f"cases={','.join(details)}"


def _probe_container_shapes_and_composed(root):
    plugin = _plugin_for(root)
    project = _project(root, "container shapes project")
    cases = [
        ("all-string", {"all": "go"}),
        ("any-object", {"any": {"key": "go", "equals": "x"}}),
        ("all-nested-bad", {"all": [{"key": "go", "equals": 1}]}),
        ("any-nested-bad", {"any": [{"key": "go", "equals": "x"},
                                    {"key": "k", "equals": None}]}),
    ]
    details = []
    ok = True
    for name, when in cases:
        proc, data, _ = _validate(plugin, project, name, _spec(when))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "when is malformed" in error)
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    good = {"all": [{"key": "go", "equals": "x"},
                    {"any": [{"key": "force", "equals": "1"}, {}]}]}
    good_proc, good_data, _ = _validate(plugin, project, "good", _spec(good))
    ok = ok and good_proc.returncode == 0 and good_data.get("ok") is True
    return ok, (f"cases={','.join(details)} good_rc={good_proc.returncode} "
                f"good_ok={good_data.get('ok')}")


def _probe_create_refuses_and_fixed_runs(root):
    plugin = _plugin_for(root)
    project = _project(root, "create when project")
    bad_path = _write_file(
        project / "bad.json",
        json.dumps(_spec({"key": "go", "equals": 123}), ensure_ascii=False))
    bad_proc, bad = _workflow_json(plugin, project, "create", "--spec",
                                   str(bad_path), "--slug", "bad-run")
    work = project / ".metodoloji" / "workflow"
    no_state = not list(work.glob("*.state.json")) if work.exists() else True
    no_specs = not (work / "specs").exists()
    good_path = _write_file(
        project / "good.json",
        json.dumps(_spec({"key": "go", "equals": "123"}), ensure_ascii=False))
    create_proc, created = _workflow_json(plugin, project, "create", "--spec",
                                          str(good_path), "--slug", "good-run")
    flag_proc, flag_data = _workflow_json(
        plugin, project, "flag", "--slug", "good-run", "--key", "go", "--value",
        "123")
    moved_proc, moved = _workflow_json(plugin, project, "complete", "--slug",
                                       "good-run", "--stage", "a", "--note",
                                       "done")
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False
          and "when is malformed" in str(bad.get("error") or "")
          and no_state and no_specs
          and create_proc.returncode == 0 and created.get("ok") is True
          and flag_proc.returncode == 0 and flag_data.get("ok") is True
          and moved_proc.returncode == 0 and moved.get("ok") is True
          and moved.get("current") == "b"
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_rc={bad_proc.returncode} no_state={no_state} "
                f"no_specs={no_specs} create_rc={create_proc.returncode} "
                f"moved={moved.get('current')}")


def _probe_builtins_and_branch_flag_consumed(root):
    plugin = _plugin_for(root)
    project = _project(root, "builtin when project")
    chain_proc, chain = _workflow_json(
        plugin, project, "validate", "--builtin", "methodology-chain")
    seo_proc, seo = _workflow_json(
        plugin, project, "validate", "--builtin", "seo-visibility")
    spec_path = _write_file(
        project / "good.json",
        json.dumps(_spec({"key": "go", "equals": "true"}), ensure_ascii=False))
    _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                   "--slug", "good-run")
    _workflow_json(plugin, project, "flag", "--slug", "good-run", "--key", "go",
                   "--value", "true")
    first_proc, first = _workflow_json(plugin, project, "complete", "--slug",
                                       "good-run", "--stage", "a", "--note",
                                       "done")
    status = _workflow_json(plugin, project, "status", "--slug", "good-run")[1]
    second_proc, second = _workflow_json(plugin, project, "complete", "--slug",
                                         "good-run", "--stage", "b", "--note",
                                         "done")
    ok = (chain_proc.returncode == 0 and chain.get("ok") is True
          and seo_proc.returncode == 0 and seo.get("ok") is True
          and first_proc.returncode == 0 and first.get("current") == "b"
          and (status.get("flags") or {}).get("go") == ""
          and second_proc.returncode == 0
          and second.get("status") == "completed"
          and not list(_caller(root).iterdir()))
    return ok, (f"builtin_rc={chain_proc.returncode}/{seo_proc.returncode} "
                f"first={first.get('current')} flags={status.get('flags')!r} "
                f"second={second.get('status')}")


def _probe_refusals_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    errors = []
    for project in (project_a, project_b):
        path = _write_file(
            project / "bad.json",
            json.dumps(_spec({"key": "go", "equals": 5}), ensure_ascii=False))
        first = _workflow_json(plugin, project, "validate", "--spec",
                               str(path))[1]
        second = _workflow_json(plugin, project, "validate", "--spec",
                                str(path))[1]
        first_error = str(first.get("error") or "")
        second_error = str(second.get("error") or "")
        if (first.get("ok") is not False
                or first_error != second_error
                or "next[0].when is malformed" not in first_error
                or "`" in first_error):
            return False, (f"project={project.name} "
                           f"repeat={first_error == second_error} "
                           f"error={first_error!r}")
        errors.append(first_error)
    isolated = (errors[0] == errors[1]
                and str(project_a) not in errors[0]
                and str(project_b) not in errors[1])
    ok = isolated and not list(_caller(root).iterdir())
    return ok, f"isolated={isolated} a={errors[0]!r} b={errors[1]!r}"


PROBES = (
    _probe_non_string_equals,
    _probe_mixed_forms,
    _probe_container_shapes_and_composed,
    _probe_create_refuses_and_fixed_runs,
    _probe_builtins_and_branch_flag_consumed,
    _probe_refusals_deterministic_isolated,
)

PROBE_NAMES = (
    "a key condition with non-string equals (int, bool, null) is rejected by CLI validate, while string equals passes",
    "a condition mixing forms or carrying extra keys (`key`+`any`, `key`+extra, `all`+`any`) is rejected by CLI validate",
    "malformed `all`/`any` container shapes (non-list, string) are rejected, while composed string-equals conditions pass",
    "`create` refuses malformed-`when` specs before writing any state or snapshot, and correcting the condition yields a runnable branch",
    "builtin specs validate clean under strict condition shapes, and a string-matched branch fires and consumes its flag",
    "malformed-`when` refusals are deterministic per project, isolated across sibling roots, command-free, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e555-when-shape-"))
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
    print("workflow_when_shape_validation_accuracy="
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
