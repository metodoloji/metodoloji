#!/usr/bin/env python3
"""bench_workflow_evidence_shape_validation — can malformed evidence validate?

    python3 scripts/bench/bench_workflow_evidence_shape_validation.py --samples docs/experiments/E-553/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_evidence_shape_validation.py --broken   # rule-7 control

Probes:
  1. artifact evidence with a string `contains`, mixed-type `contains`, non-string `path`, or string/bool `min` is rejected by CLI validate, while well-formed artifact evidence passes
  2. command evidence with a string or empty-element `argv`, non-integer `rc`, non-positive/non-integer `timeout`, or negative/non-numeric `retry_delay` is rejected by CLI validate, while well-formed command evidence passes
  3. create refuses every malformed-evidence spec before writing any run state or spec snapshot
  4. a command-evidence run created with a valid `rc` still completes on success and refuses on mismatch without crashing the CLI
  5. builtin specs and an artifact-evidence run with a real token still validate and complete
  6. malformed-evidence validation refusals are deterministic per project, isolated across sibling roots, command-free, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-553 spec module without evidence shape validation.

The metric is `workflow_evidence_shape_validation_accuracy`.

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


def _artifact_spec(evidence: dict | None = None) -> dict:
    return {
        "id": "evidence-shape",
        "title": "Evidence shape",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": evidence or {"kind": "artifact", "path": "log.md",
                                      "contains": ["OK"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _command_spec(ev_extra: dict | None = None) -> dict:
    evidence = {"kind": "command",
                "argv": [sys.executable, "-c", "print('ok')"]}
    evidence.update(ev_extra or {})
    return _artifact_spec(evidence)


def _validate(plugin: pathlib.Path, project: pathlib.Path, name: str,
              spec: dict):
    path = _write_file(project / f"{name}.json",
                       json.dumps(spec, ensure_ascii=False))
    proc, data = _workflow_json(plugin, project, "validate", "--spec", str(path))
    return proc, data, path


def _probe_malformed_artifact_evidence(root):
    plugin = _plugin_for(root)
    project = _project(root, "artifact evidence project")
    cases = [
        ("contains-string",
         {"kind": "artifact", "path": "log.md", "contains": "OK"},
         "evidence.contains must be a list of strings"),
        ("contains-mixed",
         {"kind": "artifact", "path": "log.md", "contains": ["OK", 1]},
         "evidence.contains must be a list of strings"),
        ("path-int", {"kind": "artifact", "path": 7},
         "artifact evidence needs 'path'"),
        ("min-string",
         {"kind": "artifact", "path": "log.md", "min": "2"},
         "evidence.min must be an integer"),
        ("min-bool",
         {"kind": "artifact", "path": "log.md", "min": True},
         "evidence.min must be an integer"),
    ]
    details = []
    ok = True
    for name, evidence, needle in cases:
        proc, data, _ = _validate(plugin, project, name,
                                  _artifact_spec(evidence))
        error = str(data.get("error") or "")
        case_ok = proc.returncode == 1 and data.get("ok") is False and needle in error
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    good = {"kind": "artifact", "path": "log.md", "contains": ["OK"], "min": 1}
    good_proc, good_data, _ = _validate(plugin, project, "good",
                                        _artifact_spec(good))
    ok = ok and good_proc.returncode == 0 and good_data.get("ok") is True
    return ok, (f"cases={','.join(details)} "
                f"good_rc={good_proc.returncode} good_ok={good_data.get('ok')}")


def _probe_malformed_command_evidence(root):
    plugin = _plugin_for(root)
    project = _project(root, "command evidence project")
    cases = [
        ("argv-string", {"argv": "echo hi"},
         "evidence.argv must be a non-empty list of strings"),
        ("argv-empty-item", {"argv": ["echo", ""]},
         "evidence.argv must be a non-empty list of strings"),
        ("argv-mixed", {"argv": ["echo", 1]},
         "evidence.argv must be a non-empty list of strings"),
        ("rc-string", {"rc": "abc"}, "evidence.rc must be an integer"),
        ("rc-bool", {"rc": True}, "evidence.rc must be an integer"),
        ("timeout-zero", {"timeout": 0},
         "evidence.timeout must be a positive integer"),
        ("timeout-string", {"timeout": "slow"},
         "evidence.timeout must be a positive integer"),
        ("delay-negative", {"retry_delay": -1},
         "evidence.retry_delay must be a non-negative number"),
        ("delay-string", {"retry_delay": "fast"},
         "evidence.retry_delay must be a non-negative number"),
    ]
    details = []
    ok = True
    for name, extra, needle in cases:
        proc, data, _ = _validate(plugin, project, name,
                                  _command_spec(extra))
        error = str(data.get("error") or "")
        case_ok = proc.returncode == 1 and data.get("ok") is False and needle in error
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    good = {"rc": 0, "timeout": 30, "retry_delay": 0.5}
    good_proc, good_data, _ = _validate(plugin, project, "good",
                                        _command_spec(good))
    ok = ok and good_proc.returncode == 0 and good_data.get("ok") is True
    return ok, (f"cases={','.join(details)} "
                f"good_rc={good_proc.returncode} good_ok={good_data.get('ok')}")


def _probe_create_refuses_before_writing(root):
    plugin = _plugin_for(root)
    project = _project(root, "create evidence project")
    cases = [
        _artifact_spec({"kind": "artifact", "path": "log.md",
                        "contains": "OK"}),
        _command_spec({"argv": "echo hi"}),
        _command_spec({"rc": "abc"}),
        _command_spec({"timeout": "slow"}),
    ]
    details = []
    ok = True
    for index, spec in enumerate(cases):
        spec = json.loads(json.dumps(spec))
        spec["id"] = f"bad-{index}"
        path = _write_file(project / f"bad-{index}.json",
                           json.dumps(spec, ensure_ascii=False))
        proc, data = _workflow_json(plugin, project, "create", "--spec",
                                    str(path), "--slug", f"bad-{index}")
        work = project / ".metodoloji" / "workflow"
        states = list(work.glob("*.state.json")) if work.exists() else []
        specs = work / "specs"
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and not states and not specs.exists())
        ok = ok and case_ok
        details.append(f"bad-{index}={case_ok}")
    return ok, f"cases={','.join(details)}"


def _probe_valid_command_run_completes_cleanly(root):
    plugin = _plugin_for(root)
    project = _project(root, "valid command project")
    pass_path = _write_file(project / "pass.json",
                            json.dumps(_command_spec(), ensure_ascii=False))
    create_proc, created = _workflow_json(plugin, project, "create",
                                          "--spec", str(pass_path), "--slug",
                                          "pass-run")
    ok_proc, ok_data = _workflow_json(plugin, project, "complete", "--slug",
                                      "pass-run", "--stage", "a")
    fail_spec = _command_spec({"rc": 1})
    fail_path = _write_file(project / "fail.json",
                            json.dumps(fail_spec, ensure_ascii=False))
    fail_create, _ = _workflow_json(plugin, project, "create", "--spec",
                                    str(fail_path), "--slug", "fail-run")
    fail_proc, fail_data = _workflow_json(plugin, project, "complete",
                                          "--slug", "fail-run", "--stage", "a")
    fail_error = str(fail_data.get("error") or "")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and ok_proc.returncode == 0 and ok_data.get("ok") is True
          and ok_data.get("status") == "completed"
          and fail_create.returncode == 0
          and fail_proc.returncode == 1 and fail_data.get("ok") is False
          and "evidence for 'a' is not satisfied" in fail_error
          and "Traceback" not in fail_error
          and not list(_caller(root).iterdir()))
    return ok, (f"ok_rc={ok_proc.returncode} status={ok_data.get('status')} "
                f"fail_rc={fail_proc.returncode} error={fail_error!r}")


def _probe_builtins_and_artifact_run_work(root):
    plugin = _plugin_for(root)
    project = _project(root, "builtin evidence project")
    chain_proc, chain = _workflow_json(
        plugin, project, "validate", "--builtin", "methodology-chain")
    seo_proc, seo = _workflow_json(
        plugin, project, "validate", "--builtin", "seo-visibility")
    spec_path = _write_file(project / "artifact.json",
                            json.dumps(_artifact_spec(), ensure_ascii=False))
    create_proc, created = _workflow_json(plugin, project, "create",
                                          "--spec", str(spec_path), "--slug",
                                          "artifact-run")
    missing_proc, missing = _workflow_json(plugin, project, "complete",
                                           "--slug", "artifact-run", "--stage",
                                           "a")
    _write_file(project / "log.md", "OK\n")
    done_proc, done = _workflow_json(plugin, project, "complete", "--slug",
                                     "artifact-run", "--stage", "a")
    ok = (chain_proc.returncode == 0 and chain.get("ok") is True
          and seo_proc.returncode == 0 and seo.get("ok") is True
          and create_proc.returncode == 0 and created.get("ok") is True
          and missing_proc.returncode == 1
          and "not satisfied" in str(missing.get("error") or "")
          and done_proc.returncode == 0 and done.get("ok") is True
          and done.get("status") == "completed"
          and not list(_caller(root).iterdir()))
    return ok, (f"builtin_rc={chain_proc.returncode}/{seo_proc.returncode} "
                f"missing_rc={missing_proc.returncode} "
                f"done={done.get('status')}")


def _probe_refusals_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    errors = []
    for project in (project_a, project_b):
        path = _write_file(project / "bad.json",
                           json.dumps(_command_spec({"argv": "echo hi"}),
                                      ensure_ascii=False))
        first = _workflow_json(plugin, project, "validate", "--spec",
                               str(path))[1]
        second = _workflow_json(plugin, project, "validate", "--spec",
                                str(path))[1]
        first_error = str(first.get("error") or "")
        second_error = str(second.get("error") or "")
        if (first.get("ok") is not False
                or first_error != second_error
                or "evidence.argv must be a non-empty list of strings" not in first_error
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
    _probe_malformed_artifact_evidence,
    _probe_malformed_command_evidence,
    _probe_create_refuses_before_writing,
    _probe_valid_command_run_completes_cleanly,
    _probe_builtins_and_artifact_run_work,
    _probe_refusals_deterministic_isolated,
)

PROBE_NAMES = (
    "artifact evidence with a string `contains`, mixed-type `contains`, non-string `path`, or string/bool `min` is rejected by CLI validate, while well-formed artifact evidence passes",
    "command evidence with a string or empty-element `argv`, non-integer `rc`, non-positive/non-integer `timeout`, or negative/non-numeric `retry_delay` is rejected by CLI validate, while well-formed command evidence passes",
    "create refuses every malformed-evidence spec before writing any run state or spec snapshot",
    "a command-evidence run created with a valid `rc` still completes on success and refuses on mismatch without crashing the CLI",
    "builtin specs and an artifact-evidence run with a real token still validate and complete",
    "malformed-evidence validation refusals are deterministic per project, isolated across sibling roots, command-free, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e553-evidence-shape-"))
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
    print("workflow_evidence_shape_validation_accuracy="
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
