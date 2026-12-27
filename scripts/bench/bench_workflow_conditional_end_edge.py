#!/usr/bin/env python3
"""bench_workflow_conditional_end_edge — does an end edge obey its when condition?

    python3 scripts/bench/bench_workflow_conditional_end_edge.py --samples docs/experiments/E-552/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_conditional_end_edge.py --broken   # rule-7 control

Probes:
  1. an unmatched conditional `end` edge is skipped and the default stage edge runs to completion
  2. a matched conditional `end` edge ends the run at the current stage without advancing
  3. composed `all`/`any` conditions on an `end` edge follow normal condition evaluation
  4. the `next` read surface reports the same `end`/advance decision before completion
  5. conditional and unconditional `end` edges validate cleanly, while an unconditional `end` edge before a conditional one is still rejected as shadowed
  6. conditional `end` transitions are deterministic and isolated across sibling roots with different flags, leaving caller cwds empty

`--broken` copies the plugin and restores the pre-E-552 spec module that returned `end` before evaluating `when`.

The metric is `workflow_conditional_end_edge_accuracy`.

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
                if kind == "artifact" and not str(ev.get("path", "")).strip():
                    problems.append(f"stage '{st_id}': artifact evidence needs 'path'")
                if kind == "artifact":
                    try:
                        min_val = int(ev.get("min", 1))
                        if min_val < 1:
                            problems.append(
                                f"stage '{st_id}': evidence.min must be >= 1 (got {min_val})")
                    except (TypeError, ValueError):
                        problems.append(
                            f"stage '{st_id}': evidence.min must be an integer")
                if kind == "command" and not ev.get("argv"):
                    problems.append(f"stage '{st_id}': command evidence needs 'argv' (list)")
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
        for req in st.get("requires", []) or []:
            if req not in id_set:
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
        to = edge.get("to")
        if to in (None, "end"):
            return {"decision": "end"}
        when = edge.get("when")
        if not evaluate_when(when, ctx):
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


def _end_branch_spec() -> dict:
    return {
        "id": "end-branch",
        "title": "Conditional end branch",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "end", "when": {"key": "stop", "equals": "true"}},
                 {"to": "b"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    }


def _create(plugin: pathlib.Path, project: pathlib.Path,
            slug: str, spec: dict):
    spec_path = _write_file(project / "spec.json",
                            json.dumps(spec, ensure_ascii=False))
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _probe_false_condition_advances(root):
    plugin = _plugin_for(root)
    project = _project(root, "false condition project")
    create_proc, created = _create(plugin, project, "end-branch",
                                   _end_branch_spec())
    first_proc, first = _workflow_json(plugin, project, "complete", "--slug",
                                       "end-branch", "--stage", "a", "--note",
                                       "done")
    second_proc, second = _workflow_json(plugin, project, "complete", "--slug",
                                         "end-branch", "--stage", "b", "--note",
                                         "done")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and first_proc.returncode == 0 and first.get("ok") is True
          and first.get("status") == "active"
          and first.get("current") == "b"
          and (first.get("next") or {}).get("decision") == "advance"
          and (first.get("next") or {}).get("stage") == "b"
          and second_proc.returncode == 0 and second.get("ok") is True
          and second.get("status") == "completed"
          and second.get("current") is None
          and not list(_caller(root).iterdir()))
    return ok, (f"first={first.get('status')}/{first.get('current')} "
                f"next={first.get('next')!r} second={second.get('status')}")


def _probe_true_condition_ends(root):
    plugin = _plugin_for(root)
    project = _project(root, "true condition project")
    _create(plugin, project, "end-branch", _end_branch_spec())
    flag_proc, flag_data = _workflow_json(
        plugin, project, "flag", "--slug", "end-branch", "--key", "stop",
        "--value", "true")
    proc, data = _workflow_json(plugin, project, "complete", "--slug",
                                "end-branch", "--stage", "a", "--note", "done")
    ok = (flag_proc.returncode == 0 and flag_data.get("ok") is True
          and proc.returncode == 0 and data.get("ok") is True
          and data.get("status") == "completed"
          and data.get("current") is None
          and data.get("next") == {"decision": "end"}
          and not list(_caller(root).iterdir()))
    return ok, (f"flag_rc={flag_proc.returncode} rc={proc.returncode} "
                f"status={data.get('status')} current={data.get('current')!r} "
                f"next={data.get('next')!r}")


def _probe_composed_condition_on_end_edge(root):
    plugin = _plugin_for(root)
    project = _project(root, "composed condition project")
    spec = _end_branch_spec()
    spec["stages"][0]["next"][0]["when"] = {
        "all": [{"key": "stop", "equals": "true"},
                {"key": "approved", "equals": "true"}]}
    _create(plugin, project, "end-branch", spec)
    _workflow_json(plugin, project, "flag", "--slug", "end-branch", "--key",
                   "stop", "--value", "true")
    partial_proc, partial = _workflow_json(plugin, project, "complete",
                                           "--slug", "end-branch", "--stage",
                                           "a", "--note", "done")
    spec_any = _end_branch_spec()
    spec_any["stages"][0]["next"][0]["when"] = {
        "any": [{"key": "stop", "equals": "true"},
                {"key": "abort", "equals": "true"}]}
    any_path = _write_file(project / "any.json",
                           json.dumps(spec_any, ensure_ascii=False))
    _workflow_json(plugin, project, "create", "--spec", str(any_path),
                   "--slug", "end-branch", "--force")
    _workflow_json(plugin, project, "flag", "--slug", "end-branch", "--key",
                   "abort", "--value", "true")
    any_proc, any_data = _workflow_json(plugin, project, "complete", "--slug",
                                        "end-branch", "--stage", "a",
                                        "--note", "done")
    ok = (partial_proc.returncode == 0 and partial.get("ok") is True
          and partial.get("status") == "active"
          and partial.get("current") == "b"
          and any_proc.returncode == 0 and any_data.get("ok") is True
          and any_data.get("status") == "completed"
          and any_data.get("current") is None
          and not list(_caller(root).iterdir()))
    return ok, (f"partial={partial.get('status')}/{partial.get('current')} "
                f"any={any_data.get('status')}/{any_data.get('current')}")


def _probe_next_surface_reports_end_decision(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "next advance project")
    project_b = _project(root, "next end project")
    _create(plugin, project_a, "end-branch", _end_branch_spec())
    _create(plugin, project_b, "end-branch", _end_branch_spec())
    _workflow_json(plugin, project_b, "flag", "--slug", "end-branch", "--key",
                   "stop", "--value", "true")
    adv_proc, adv = _workflow_json(plugin, project_a, "next", "--slug",
                                   "end-branch")
    end_proc, end = _workflow_json(plugin, project_b, "next", "--slug",
                                   "end-branch")
    ok = (adv_proc.returncode == 0
          and adv.get("current") == "a"
          and adv.get("after") == {"decision": "advance", "stage": "b",
                                   "cleared": []}
          and end_proc.returncode == 0
          and end.get("current") == "a"
          and end.get("after") == {"decision": "end"}
          and not list(_caller(root).iterdir()))
    return ok, (f"adv={adv.get('after')!r} end={end.get('after')!r}")


def _probe_validation_and_default_end(root):
    plugin = _plugin_for(root)
    project = _project(root, "validation end project")
    good_path = _write_file(project / "good.json",
                            json.dumps(_end_branch_spec(), ensure_ascii=False))
    shadowed = _end_branch_spec()
    shadowed["stages"][0]["next"] = [
        {"to": "end"},
        {"to": "b", "when": {"key": "go", "equals": "true"}},
    ]
    shadowed_path = _write_file(project / "shadowed.json",
                                json.dumps(shadowed, ensure_ascii=False))
    default_end = {
        "id": "default-end",
        "title": "Default end branch",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": "go", "equals": "true"}},
                 {"to": "end"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    }
    default_path = _write_file(project / "default.json",
                               json.dumps(default_end, ensure_ascii=False))
    good_proc, good = _workflow_json(plugin, project, "validate", "--spec",
                                     str(good_path))
    bad_proc, bad = _workflow_json(plugin, project, "validate", "--spec",
                                   str(shadowed_path))
    default_proc, default = _workflow_json(plugin, project, "validate",
                                           "--spec", str(default_path))
    bad_error = str(bad.get("error") or "")
    _create(plugin, project, "default-end", default_end)
    noflag_proc, noflag = _workflow_json(plugin, project, "complete",
                                         "--slug", "default-end", "--stage",
                                         "a", "--note", "done")
    ok = (good_proc.returncode == 0 and good.get("ok") is True
          and default_proc.returncode == 0 and default.get("ok") is True
          and bad_proc.returncode == 1 and bad.get("ok") is False
          and "next[1] is shadowed" in bad_error
          and noflag_proc.returncode == 0 and noflag.get("ok") is True
          and noflag.get("status") == "completed"
          and noflag.get("current") is None
          and not list(_caller(root).iterdir()))
    return ok, (f"good_rc={good_proc.returncode} default_rc={default_proc.returncode} "
                f"bad_rc={bad_proc.returncode} bad={bad_error!r} "
                f"noflag={noflag.get('status')}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    outcomes = []
    for project, stop in ((project_a, ""), (project_b, "true")):
        _create(plugin, project, "end-branch", _end_branch_spec())
        if stop:
            _workflow_json(plugin, project, "flag", "--slug", "end-branch",
                           "--key", "stop", "--value", stop)
        first = _workflow_json(plugin, project, "complete", "--slug",
                               "end-branch", "--stage", "a", "--note",
                               "done")[1]
        status = _workflow_json(plugin, project, "status", "--slug",
                                "end-branch")[1]
        outcomes.append((first.get("status"), first.get("current"),
                         first.get("next"), status.get("status"),
                         status.get("current")))
    repeat_project = _project(root, "repeat it's project")
    _create(plugin, repeat_project, "end-branch", _end_branch_spec())
    repeat = _workflow_json(plugin, repeat_project, "complete", "--slug",
                            "end-branch", "--stage", "a", "--note", "done")[1]
    repeat_outcome = (repeat.get("status"), repeat.get("current"),
                      repeat.get("next"))
    ok = (outcomes[0] == ("active", "b",
                          {"decision": "advance", "stage": "b",
                           "cleared": []}, "active", "b")
          and outcomes[1] == ("completed", None, {"decision": "end"},
                              "completed", None)
          and repeat_outcome == outcomes[0][:3]
          and not list(_caller(root).iterdir()))
    return ok, f"a={outcomes[0]!r} b={outcomes[1]!r} repeat={repeat_outcome!r}"


PROBES = (
    _probe_false_condition_advances,
    _probe_true_condition_ends,
    _probe_composed_condition_on_end_edge,
    _probe_next_surface_reports_end_decision,
    _probe_validation_and_default_end,
    _probe_deterministic_isolated,
)

PROBE_NAMES = (
    "an unmatched conditional `end` edge is skipped and the default stage edge runs to completion",
    "a matched conditional `end` edge ends the run at the current stage without advancing",
    "composed `all`/`any` conditions on an `end` edge follow normal condition evaluation",
    "the `next` read surface reports the same `end`/advance decision before completion",
    "conditional and unconditional `end` edges validate cleanly, while an unconditional `end` edge before a conditional one is still rejected as shadowed",
    "conditional `end` transitions are deterministic and isolated across sibling roots with different flags, leaving caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e552-conditional-end-"))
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
    print("workflow_conditional_end_edge_accuracy="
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
