#!/usr/bin/env python3
"""bench_workflow_kernel_cli_completed_turn_notice — is a manual CLI run completion announced?

    python3 scripts/bench/bench_workflow_kernel_cli_completed_turn_notice.py --samples docs/experiments/E-535/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_cli_completed_turn_notice.py --broken   # rule-7 control

Probes:
  1. a manual workflow.py complete that finishes the last open run emits a systemMessage naming the run and the completed stage across flat and nested tool_response envelopes
  2. a manual workflow.py complete that only advances to an active stage still announces the advisory position of the new current stage
  3. a refused manual workflow.py complete (missing evidence, non-zero exit) stays silent on the human channel
  4. unrelated Bash commands and malformed/non-JSON CLI output keep the turn edge silent and fail-open
  5. the completed CLI turn line follows the project language and stays on one bounded line
  6. a CLI complete invoked with the --stage=value spelling still names the completed stage in the turn line

`--broken` copies the plugin and restores the pre-fix audit announcement:
`_workflow_notice` receives no CLI completion payload, so a manual complete
that ends the last open run emits no turn line.

The metric is `workflow_kernel_cli_completed_turn_notice_accuracy`.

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

_AUDIT_CLI_NEW = '''        notice_result = reconcile_result
        if mutation_verb:
            if (not cli_ok and cli_refused) or (
                    not cli_ok and not cli_refused
                    and exit_code not in (0, None)):
                # No successful CLI mutation: a refusal did not advance, so
                # keep the human channel quiet instead of re-announcing the
                # unchanged run. A compound command with an earlier successful
                # complete still announces it (E-544); hidden output with a
                # non-zero exit status makes no completion claim (E-543).
                return result
            rows = cli_rows or (cli_fallback_rows if exit_code == 0 else [])
            notice_result = _merge_cli_notice_result(
                reconcile_result, rows)'''
_AUDIT_CLI_OLD = '        notice_result = reconcile_result'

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
        if _AUDIT_CLI_NEW not in text:
            raise AssertionError("audit CLI completion notice changed; update the bench control")
        audit.write_text(text.replace(_AUDIT_CLI_NEW, _AUDIT_CLI_OLD, 1),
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


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    proc = _workflow(plugin, root, "status", "--slug", slug)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {}


def _complete_cmd(plugin: pathlib.Path, project: pathlib.Path,
                  stage: str, *, equals: bool = False) -> str:
    script = plugin / "hooks" / "scripts" / "workflow.py"
    stage_arg = f"--stage={stage}" if equals else f"--stage {stage}"
    return (f"python3 {script} complete --slug seo {stage_arg} "
            f"--project-root {project}")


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


def _prepare(plugin: pathlib.Path, project: pathlib.Path,
             stages: tuple[str, ...]) -> str:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", _SEO_TOKENS)
    out = ""
    for stage in stages:
        out = _workflow(plugin, project, "complete", "--slug", "seo",
                        "--stage", stage).stdout
    return out


def _probe_cli_completion_announced(root):
    plugin = _plugin_for(root)
    envelopes = []
    for label, wrap in (
        ("plain", lambda s: s),
        ("stdout", lambda s: {"stdout": s, "stderr": "", "interrupted": False}),
        ("nested", lambda s: {"output": {"exit": 0, "output": s}}),
    ):
        project = _project(root, f"cli complete {label} project")
        _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
        proc = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": _complete_cmd(plugin, project, "test")},
            "tool_response": wrap(proc.stdout),
        }
        hook_proc, data = _audit(plugin, project, payload)
        sysmsg = _sys(data)
        status = _status(plugin, project, "seo")
        expected = ("workflow 'seo' completed (test -> completed)")
        envelopes.append((label, hook_proc.returncode == 0
                          and status.get("status") == "completed"
                          and expected in sysmsg
                          and len(sysmsg) <= 300 and "\n" not in sysmsg,
                          sysmsg))
    ok = all(item[1] for item in envelopes) and not list(_caller(root).iterdir())
    return ok, " ".join(f"{label}={passed}:{sysmsg!r}"
                        for label, passed, sysmsg in envelopes) + \
               f" cwd_empty={not list(_caller(root).iterdir())}"


def _probe_partial_completion_keeps_advisory(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli partial project")
    _prepare(plugin, project, ())
    # Only the analyze token exists, so the map stage stays active after the
    # CLI advance and the advisory line names it (E-538 cascade has nothing
    # further to satisfy).
    _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    sysmsg = _sys(data)
    status = _status(plugin, project, "seo")
    ok = (hook_proc.returncode == 0
          and status.get("current") == "map"
          and bool(sysmsg) and "seo" in sysmsg and "map" in sysmsg
          and "workflow 'seo' completed" not in sysmsg)
    return ok, f"rc={hook_proc.returncode} current={status.get('current')} sys={sysmsg!r}"


def _probe_refused_completion_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli refused project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    # issues.md has no ISSUE- token: analyze must refuse and exit non-zero.
    _write_file(project / "issues.md", "nothing yet\n")
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    ok = (proc.returncode != 0 and hook_proc.returncode == 0
          and status.get("current") == "analyze"
          and _sys(data) == "")
    return ok, f"cli_rc={proc.returncode} hook_rc={hook_proc.returncode} " \
               f"current={status.get('current')} sys={_sys(data)!r}"


def _probe_unrelated_and_malformed_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli silent project")
    _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "test")
    cases = []
    unrelated_payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": "echo hello"},
        "tool_response": "hello\n",
    }
    hook_proc, data = _audit(plugin, project, unrelated_payload)
    cases.append(("unrelated", hook_proc.returncode == 0 and _sys(data) == ""))

    for label, bogus in (
        ("garbage", "not json at all\n"),
        ("empty", ""),
        ("ok_false", json.dumps({"ok": False, "error": "refused"})),
        ("no_slug", json.dumps({"ok": True, "status": "completed",
                                "completed": ["test"]})),
        ("no_completed", json.dumps({"ok": True, "status": "completed",
                                     "slug": "seo", "completed": []})),
        ("active", json.dumps({"ok": True, "status": "active",
                               "slug": "seo", "completed": ["test"],
                               "current": "done"})),
    ):
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": _complete_cmd(plugin, project, "test")},
            "tool_response": bogus,
        }
        hook_proc, data = _audit(plugin, project, payload)
        cases.append((label, hook_proc.returncode == 0 and _sys(data) == ""))

    # Noise around valid JSON is trimmed to the JSON object.
    noisy = "warning: something\n" + proc.stdout + "\ntrailing noise\n"
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "test")},
        "tool_response": noisy,
    }
    hook_proc, data = _audit(plugin, project, payload)
    cases.append(("noisy_valid",
                  hook_proc.returncode == 0
                  and "workflow 'seo' completed (test -> completed)" in _sys(data)))
    ok = all(passed for _label, passed in cases)
    return ok, " ".join(f"{label}={passed}" for label, passed in cases)


def _probe_language_and_bound(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli turkish project")
    _write_file(project / "docs" / "config.toml",
                '[core]\ncommunication_language = "Turkish"\n')
    _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "test")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "test")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    sysmsg = _sys(data)
    ok = (hook_proc.returncode == 0
          and sysmsg.startswith("Zincir — ")
          and "workflow 'seo' completed (test -> completed)" in sysmsg
          and len(sysmsg) <= 300 and "\n" not in sysmsg)
    return ok, f"rc={hook_proc.returncode} sys={sysmsg!r} bounded={len(sysmsg) <= 300}"


def _probe_equals_stage_spelling(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli equals stage project")
    _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "test")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "test",
                                                equals=True)},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    sysmsg = _sys(data)
    ok = (hook_proc.returncode == 0
          and "workflow 'seo' completed (test -> completed)" in sysmsg)
    return ok, f"rc={hook_proc.returncode} sys={sysmsg!r}"


PROBES = (
    _probe_cli_completion_announced,
    _probe_partial_completion_keeps_advisory,
    _probe_refused_completion_silent,
    _probe_unrelated_and_malformed_silent,
    _probe_language_and_bound,
    _probe_equals_stage_spelling,
)

PROBE_NAMES = (
    "a manual workflow.py complete that finishes the last open run emits a systemMessage naming the run and the completed stage across flat and nested tool_response envelopes",
    "a manual workflow.py complete that only advances to an active stage still announces the advisory position of the new current stage",
    "a refused manual workflow.py complete (missing evidence, non-zero exit) stays silent on the human channel",
    "unrelated Bash commands and malformed/non-JSON CLI output keep the turn edge silent and fail-open",
    "the completed CLI turn line follows the project language and stays on one bounded line",
    "a CLI complete invoked with the --stage=value spelling still names the completed stage in the turn line",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e535-cli-completed-"))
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
    print("workflow_kernel_cli_completed_turn_notice_accuracy="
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
