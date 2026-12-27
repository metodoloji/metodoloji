#!/usr/bin/env python3
"""bench_workflow_compound_cli_output — compound CLI output carries several JSON results?

    python3 scripts/bench/bench_workflow_compound_cli_output.py --samples docs/experiments/E-541/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_compound_cli_output.py --broken   # rule-7 control

Probes:
  1. a real compound `status && complete` output (two JSON objects) selects the complete result and cascades the run to completed with the full chain notice
  2. a final `complete` followed by a read-only `status` object still announces the completed run (status JSON does not displace the mutation result)
  3. a three-invocation `status && complete && complete` output reports every mutation stage (analyze -> map -> ...) with each own `--stage` argument
  4. a refused mutation followed by a successful read `status` object does not reconcile another satisfied active run and emits no user message
  5. a successful final `complete` followed by an error-only read `status` object still selects the complete result and announces the completion
  6. noisy multi-object output still selects the mutation payload, while garbage-only output stays non-reconciling and fail-open

`--broken` copies the plugin and restores the pre-fix `_workflow_cli_payload`
parser that searches the first `{` to the last `}` and therefore returns `{}`
for any output carrying more than one JSON object.

The metric is `workflow_compound_cli_output_accuracy`.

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

_PAYLOAD_NEW = '''def _json_objects(text: str) -> list[dict]:
    """Every top-level JSON object in `text`, in order (noise tolerated)."""
    decoder = json.JSONDecoder()
    objects: list[dict] = []
    index = 0
    while index < len(text):
        start = text.find("{", index)
        if start == -1:
            break
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(value, dict):
            objects.append(value)
        index = end
    return objects


def _is_readonly_cli_payload(data: dict) -> bool:
    """True for a workflow.py read-surface result (status/next/list/history)."""
    if "runs" in data or "history" in data or "after" in data:
        return True
    if "total_stages" in data:
        return True
    return "id" in data and "stages" in data


def _looks_like_cli_mutation(data: dict) -> bool:
    return (isinstance(data, dict) and "ok" in data
            and not _is_readonly_cli_payload(data))


def _workflow_cli_payload(tool_output, command: str = "") -> dict:
    """The mutation result printed by workflow.py, or {} (fail-open).

    A compound shell command prints one JSON object per workflow.py invocation
    (`status && complete` emits both). Parse every top-level object rather than
    the whole text: when the command's invocation order matches the output
    objects, pick the last mutation invocation's object; otherwise drop
    read-surface objects and take the last mutation-shaped one (E-541).
    """
    try:
        text = command_output_text(tool_output).strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
        objects = _json_objects(text)
        if not objects:
            return {}
        if len(objects) == 1:
            return objects[0]
        if command:
            try:
                from .workflow_cmd import MUTATION_VERBS, invocations
                runs = invocations(command)
            except Exception:
                runs = []
            if len(runs) == len(objects):
                for run, data in reversed(list(zip(runs, objects))):
                    if run.get("verb") in MUTATION_VERBS:
                        return data
        mutation_objects = [obj for obj in objects
                            if _looks_like_cli_mutation(obj)]
        if mutation_objects:
            return mutation_objects[-1]
        return {}
    except Exception:
        return {}


'''
_PAYLOAD_OLD = '''def _workflow_cli_payload(tool_output, command: str = "") -> dict:
    """The JSON object printed by workflow.py, or {} (fail-open)."""
    try:
        text = command_output_text(tool_output).strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            start = text.find("{")
            end = text.rfind("}")
            if start == -1 or end <= start:
                return {}
            data = json.loads(text[start:end + 1])
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


'''

_SEO_TOKENS = ("- ISSUE-001 broken\n"
               "MAP: src/app.py — demo\n"
               "FIX: fix A (score: 9)\n"
               "APPLIED: shipped\n"
               "RESULT: 100 — PASS\n")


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
        audit = hooks / "engine" / "modules" / "audit.py"
        text = audit.read_text(encoding="utf-8")
        if _PAYLOAD_NEW not in text:
            raise AssertionError("audit CLI payload parser changed; update the bench control")
        audit.write_text(text.replace(_PAYLOAD_NEW, _PAYLOAD_OLD, 1),
                         encoding="utf-8")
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


def _ctx(data: dict) -> str:
    hso = data.get("hookSpecificOutput") or {}
    return str(hso.get("additionalContext") or "")


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    proc = _workflow(plugin, root, "status", "--slug", slug)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {}


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _project_arg(project: pathlib.Path) -> str:
    return shlex.quote(str(project))


def _prepare(plugin: pathlib.Path, project: pathlib.Path,
             tokens: str = _SEO_TOKENS) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", tokens)


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _artifact_spec(run_id: str) -> dict:
    return {
        "id": run_id,
        "title": "Compound output spec",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _set_cfg(project: pathlib.Path) -> None:
    _write_file(project / "docs" / "config.toml",
                '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n')


def _create_artifact_run(plugin: pathlib.Path, project: pathlib.Path,
                         slug: str) -> None:
    spec_path = project / f"{slug}.spec.json"
    _write_file(spec_path, json.dumps(_artifact_spec(slug)))
    proc = _workflow(plugin, project, "create", "--spec", str(spec_path),
                     "--slug", slug)
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)


def _probe_status_then_complete_cascades(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound output cascade project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = _project_arg(project)
    status = _workflow(plugin, project, "status", "--slug", "seo")
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    output = status.stdout + complete.stdout
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd}, "tool_response": output,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (complete.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and "seo: map -> plan" in _ctx(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r} ctx={_ctx(data)!r}")


def _probe_complete_then_status_announces(root):
    plugin = _plugin_for(root)
    project = _project(root, "complete then status project")
    _prepare(plugin, project)
    for stage in ("analyze", "map", "plan", "apply"):
        _workflow(plugin, project, "complete", "--slug", "seo", "--stage", stage)
    script = _script(plugin)
    p = _project_arg(project)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
    status = _workflow(plugin, project, "status", "--slug", "seo")
    cmd = (f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage test && python3 {script} --project-root {p} status "
           f"--slug seo")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": complete.stdout + status.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = "workflow 'seo' completed (test -> completed)"
    ok = (complete.returncode == 0 and status.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={state.get('status')} sys={_sys(data)!r}")


def _probe_three_invocations_use_last_stage(root):
    plugin = _plugin_for(root)
    project = _project(root, "three invocation project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = _project_arg(project)
    status = _workflow(plugin, project, "status", "--slug", "seo")
    first = _workflow(plugin, project, "complete", "--slug", "seo",
                      "--stage", "analyze")
    second = _workflow(plugin, project, "complete", "--slug", "seo",
                       "--stage", "map")
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage map")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": status.stdout + first.stdout + second.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (first.returncode == 0 and second.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={state.get('status')} sys={_sys(data)!r}")


def _probe_refused_mutation_trailing_status_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "refused trailing status project")
    _set_cfg(project)
    _create_artifact_run(plugin, project, "other")
    _write_file(project / "go.md", "GO\n")
    _prepare(plugin, project, tokens="nothing yet\n")
    script = _script(plugin)
    p = _project_arg(project)
    refused = _workflow(plugin, project, "complete", "--slug", "seo",
                        "--stage", "analyze")
    status = _workflow(plugin, project, "status", "--slug", "seo")
    cmd = (f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze ; python3 {script} --project-root {p} status "
           f"--slug seo")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": refused.stdout + status.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    other = _status(plugin, project, "other")
    seo = _status(plugin, project, "seo")
    ok = (refused.returncode != 0 and status.returncode == 0
          and hook_proc.returncode == 0
          and other.get("status") == "active"
          and other.get("current") == "one"
          and seo.get("current") == "analyze"
          and _sys(data) == "")
    return ok, (f"other={other.get('current')},{other.get('status')} "
                f"seo={seo.get('current')} sys={_sys(data)!r}")


def _probe_complete_then_status_error_announces(root):
    plugin = _plugin_for(root)
    project = _project(root, "complete then status error project")
    _prepare(plugin, project)
    for stage in ("analyze", "map", "plan", "apply"):
        _workflow(plugin, project, "complete", "--slug", "seo", "--stage", stage)
    script = _script(plugin)
    p = _project_arg(project)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
    missing = _workflow(plugin, project, "status", "--slug", "missing")
    cmd = (f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage test && python3 {script} --project-root {p} status "
           f"--slug missing")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": complete.stdout + missing.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = "workflow 'seo' completed (test -> completed)"
    ok = (complete.returncode == 0 and missing.returncode != 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"missing_rc={missing.returncode} sys={_sys(data)!r}")


def _probe_noisy_multi_object_and_garbage(root):
    plugin = _plugin_for(root)
    noisy_project = _project(root, "noisy multi object project")
    _set_cfg(noisy_project)
    _prepare(plugin, noisy_project)
    script = _script(plugin)
    p = _project_arg(noisy_project)
    status = _workflow(plugin, noisy_project, "status", "--slug", "seo")
    complete = _workflow(plugin, noisy_project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze")
    noisy = ("warning: something\n" + status.stdout + "\nnote\n"
             + complete.stdout + "\ntrailing noise\n")
    payload = {
        "cwd": str(noisy_project), "tool_name": "Bash",
        "tool_input": {"command": cmd}, "tool_response": noisy,
    }
    hook_proc, data = _audit(plugin, noisy_project, payload)
    noisy_state = _status(plugin, noisy_project, "seo")

    garbage_project = _project(root, "garbage output project")
    _set_cfg(garbage_project)
    _create_artifact_run(plugin, garbage_project, "other")
    _write_file(garbage_project / "go.md", "GO\n")
    payload_garbage = {
        "cwd": str(garbage_project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": "not json at all\n",
    }
    garbage_proc, garbage_data = _audit(plugin, garbage_project, payload_garbage)
    garbage_state = _status(plugin, garbage_project, "other")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (hook_proc.returncode == 0
          and noisy_state.get("status") == "completed"
          and expected in _sys(data)
          and garbage_proc.returncode == 0
          and garbage_state.get("status") == "active"
          and garbage_state.get("current") == "one"
          and "completed" not in _sys(garbage_data))
    return ok, (f"noisy={noisy_state.get('status')},{_sys(data)!r} "
                f"garbage={garbage_state.get('current')},{garbage_state.get('status')}")


PROBES = (
    _probe_status_then_complete_cascades,
    _probe_complete_then_status_announces,
    _probe_three_invocations_use_last_stage,
    _probe_refused_mutation_trailing_status_silent,
    _probe_complete_then_status_error_announces,
    _probe_noisy_multi_object_and_garbage,
)

PROBE_NAMES = (
    "a real compound `status && complete` output (two JSON objects) selects the complete result and cascades the run to completed with the full chain notice",
    "a final `complete` followed by a read-only `status` object still announces the completed run (status JSON does not displace the mutation result)",
    "a three-invocation `status && complete && complete` output reports every mutation stage (analyze -> map -> ...) with each own `--stage` argument",
    "a refused mutation followed by a successful read `status` object does not reconcile another satisfied active run and emits no user message",
    "a successful final `complete` followed by an error-only read `status` object still selects the complete result and announces the completion",
    "noisy multi-object output still selects the mutation payload, while garbage-only output stays non-reconciling and fail-open",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e541-compound-output-"))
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
    print("workflow_compound_cli_output_accuracy="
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
