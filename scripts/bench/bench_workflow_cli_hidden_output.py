#!/usr/bin/env python3
"""bench_workflow_cli_hidden_output — CLI mutations whose stdout was hidden?

    python3 scripts/bench/bench_workflow_cli_hidden_output.py --samples docs/experiments/E-543/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_cli_hidden_output.py --broken   # rule-7 control

Probes:
  1. a redirected final `workflow.py complete` (empty stdout, numeric exit 0) announces the completed run on the human channel
  2. a redirected mid-run `complete` with full artifacts cascades the remaining stages to completed and announces the full chain
  3. a transformed JSON stdout (an unrelated single object with numeric exit 0) falls back to the run state row and cascades the full chain
  4. a redirected refused mutation (numeric exit 1) keeps the human channel quiet and does not reconcile another satisfied active run
  5. empty output without any numeric exit status stays fail-open: no completion claim, no reconcile cascade
  6. a redirected successful complete with another satisfied active artifact run cascades and announces both runs

`--broken` copies the plugin and replaces `command_exit_code` with a stub that
always returns None (the pre-fix behavior: only parsed workflow JSON could
authorize reconciliation or announce completion).

The metric is `workflow_cli_hidden_output_accuracy`.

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

_EXIT_NEW = '''def command_exit_code(tool_output) -> int | None:
    """Numeric exit code carried by a harness envelope, or None (fail-open).

    Only explicit exit-status fields count; a harness label such as
    `returnCodeInterpretation` is not a code. Conflicting values return None so
    a mixed envelope never authorizes a fallback (E-543).
    """
    try:
        values = _exit_code_values(tool_output)
    except Exception:
        return None
    if not values or len(set(values)) != 1:
        return None
    return values[0]
'''
_EXIT_OLD = '''def command_exit_code(tool_output) -> int | None:
    return None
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
        if _EXIT_NEW not in text:
            raise AssertionError("audit command_exit_code changed; update the bench control")
        audit.write_text(text.replace(_EXIT_NEW, _EXIT_OLD, 1), encoding="utf-8")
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


def _set_cfg(project: pathlib.Path) -> None:
    _write_file(project / "docs" / "config.toml",
                '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n')


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _artifact_spec(run_id: str) -> dict:
    return {
        "id": run_id,
        "title": "Hidden output artifact spec",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _create_artifact_run(plugin: pathlib.Path, project: pathlib.Path,
                         slug: str) -> None:
    spec_path = project / f"{slug}.spec.json"
    _write_file(spec_path, json.dumps(_artifact_spec(slug)))
    proc = _workflow(plugin, project, "create", "--spec", str(spec_path),
                     "--slug", slug)
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)


def _complete_cmd(plugin: pathlib.Path, project: pathlib.Path,
                  slug: str, stage: str,
                  redirect: str = " > out.json") -> str:
    script = _script(plugin)
    p = _project_arg(project)
    return (f"python3 {script} --project-root {p} complete --slug {slug} "
            f"--stage {stage}{redirect}")


def _probe_redirected_final_complete_announces(root):
    plugin = _plugin_for(root)
    project = _project(root, "redirected final project")
    _prepare(plugin, project)
    for stage in ("analyze", "map", "plan", "apply"):
        _workflow(plugin, project, "complete", "--slug", "seo", "--stage", stage)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
    cmd = _complete_cmd(plugin, project, "seo", "test")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"output": {"exit": 0, "output": ""}},
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = "workflow 'seo' completed (test -> completed)"
    ok = (complete.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_redirected_mid_complete_cascades(root):
    plugin = _plugin_for(root)
    project = _project(root, "redirected mid project")
    _prepare(plugin, project)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = _complete_cmd(plugin, project, "seo", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"exit_code": 0, "stdout": ""},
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
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r} ctx={_ctx(data)!r}")


def _probe_transformed_output_falls_back_to_state(root):
    plugin = _plugin_for(root)
    project = _project(root, "transformed output project")
    _prepare(plugin, project)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = _complete_cmd(plugin, project, "seo", "analyze",
                        redirect=" | jq '.state'")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"stdout": '{"state": "completed"}', "exit_code": 0},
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
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r} ctx={_ctx(data)!r}")


def _probe_redirected_refusal_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "redirected refusal project")
    _set_cfg(project)
    _create_artifact_run(plugin, project, "other")
    _write_file(project / "go.md", "GO\n")
    _prepare(plugin, project, tokens="nothing yet\n")
    refused = _workflow(plugin, project, "complete", "--slug", "seo",
                        "--stage", "analyze")
    cmd = _complete_cmd(plugin, project, "seo", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"output": {"exit": 1, "output": ""}},
    }
    hook_proc, data = _audit(plugin, project, payload)
    other = _status(plugin, project, "other")
    seo = _status(plugin, project, "seo")
    ok = (refused.returncode != 0
          and hook_proc.returncode == 0
          and other.get("status") == "active"
          and other.get("current") == "one"
          and seo.get("current") == "analyze"
          and _sys(data) == "")
    return ok, (f"other={other.get('current')},{other.get('status')} "
                f"seo={seo.get('current')} sys={_sys(data)!r}")


def _probe_missing_exit_status_stays_fail_open(root):
    plugin = _plugin_for(root)
    project = _project(root, "missing exit project")
    _set_cfg(project)
    _create_artifact_run(plugin, project, "other")
    _write_file(project / "go.md", "GO\n")
    _prepare(plugin, project)
    cmd = _complete_cmd(plugin, project, "seo", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"stdout": "", "stderr": ""},
    }
    hook_proc, data = _audit(plugin, project, payload)
    other = _status(plugin, project, "other")
    seo = _status(plugin, project, "seo")
    ok = (hook_proc.returncode == 0
          and other.get("status") == "active"
          and other.get("current") == "one"
          and seo.get("current") == "analyze"
          and "completed" not in _sys(data)
          and "auto-advanced" not in _ctx(data))
    return ok, (f"other={other.get('current')},{other.get('status')} "
                f"seo={seo.get('current')} sys={_sys(data)!r} "
                f"ctx={_ctx(data)!r}")


def _probe_redirected_complete_cascades_all_runs(root):
    plugin = _plugin_for(root)
    project = _project(root, "redirected multiple runs project")
    _set_cfg(project)
    _create_artifact_run(plugin, project, "other")
    _write_file(project / "go.md", "GO\n")
    _prepare(plugin, project)
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = _complete_cmd(plugin, project, "seo", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"output": {"exit": 0, "output": ""}},
    }
    hook_proc, data = _audit(plugin, project, payload)
    other = _status(plugin, project, "other")
    seo = _status(plugin, project, "seo")
    expected_seo = ("workflow 'seo' completed "
                    "(analyze -> map -> plan -> apply -> test -> completed)")
    expected_other = "workflow 'other' completed (one -> completed)"
    ok = (complete.returncode == 0
          and hook_proc.returncode == 0
          and other.get("status") == "completed"
          and seo.get("status") == "completed"
          and expected_seo in _sys(data)
          and expected_other in _sys(data)
          and not list(_caller(root).iterdir()))
    return ok, (f"other={other.get('status')} seo={seo.get('status')} "
                f"sys={_sys(data)!r}")


PROBES = (
    _probe_redirected_final_complete_announces,
    _probe_redirected_mid_complete_cascades,
    _probe_transformed_output_falls_back_to_state,
    _probe_redirected_refusal_silent,
    _probe_missing_exit_status_stays_fail_open,
    _probe_redirected_complete_cascades_all_runs,
)

PROBE_NAMES = (
    "a redirected final `workflow.py complete` (empty stdout, numeric exit 0) announces the completed run on the human channel",
    "a redirected mid-run `complete` with full artifacts cascades the remaining stages to completed and announces the full chain",
    "a transformed JSON stdout (an unrelated single object with numeric exit 0) falls back to the run state row and cascades the full chain",
    "a redirected refused mutation (numeric exit 1) keeps the human channel quiet and does not reconcile another satisfied active run",
    "empty output without any numeric exit status stays fail-open: no completion claim, no reconcile cascade",
    "a redirected successful complete with another satisfied active artifact run cascades and announces both runs",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e543-cli-hidden-output-"))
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
    print("workflow_cli_hidden_output_accuracy="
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
