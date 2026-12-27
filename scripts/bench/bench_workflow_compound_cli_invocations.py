#!/usr/bin/env python3
"""bench_workflow_compound_cli_invocations — compound commands with workflow.py?

    python3 scripts/bench/bench_workflow_compound_cli_invocations.py --samples docs/experiments/E-539/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_compound_cli_invocations.py --broken   # rule-7 control

Probes:
  1. a compound `workflow.py status && workflow.py complete` command is recognised as a mutation and triggers the artifact cascade with the full completed notice
  2. a compound `workflow.py status && workflow.py block` command is logged and announces the blocked position
  3. a compound `status && complete --force` command asks the user in the guard threshold
  4. a compound `status && create --builtin ...` command asks the declare-run threshold
  5. a stray `--force` after an unforced complete stays allowed, while `python3 -u workflow.py --project-root DIR complete --force` asks
  6. a read-only compound `status && next` and a prose mention followed by status keep the read-only fast exit silent with no audit row

`--broken` copies the plugin and restores the pre-fix single-verb detection in
workflow_cmd.mutation_verb plus the first-invocation whole-command guard
threshold, so a mutation after a read verb is missed, a stray `--force` counts,
and interpreter options between python and the script are not recognised.

The metric is `workflow_compound_cli_invocations_accuracy`.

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

_MUTATION_NEW = '''def mutation_verb(command: str) -> str:
    """Verb of any workflow.py mutation call in `command`, or "" (E-539)."""
    for run in invocations(command):
        if run["verb"] in MUTATION_VERBS:
            return run["verb"]
    return ""'''
_MUTATION_OLD = '''def mutation_verb(command: str) -> str:
    """Verb of any workflow.py mutation call in `command`, or "" (E-539)."""
    verb = invoked_verb(str(command or ""))
    return verb if verb in MUTATION_VERBS else ""'''

_THRESHOLD_NEW = '''    from .workflow_cmd import invocations
    for run in invocations(command):
        verb = run["verb"]
        if verb not in _WORKFLOW_THRESHOLDS:
            continue
        if verb == "complete" and not any(
                t == "--force" or t.startswith("--force=")
                for t in run["args"]):
            continue
        return _WORKFLOW_THRESHOLDS[verb]
    return ""'''
_THRESHOLD_OLD = '''    import shlex
    from .workflow_cmd import invoked_verb
    verb = invoked_verb(command)
    if verb not in _WORKFLOW_THRESHOLDS:
        return ""
    if verb == "complete":
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            return ""
        if not any(t == "--force" or t.startswith("--force=") for t in tokens):
            return ""
    return _WORKFLOW_THRESHOLDS[verb]'''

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
        cmd_mod = hooks / "engine" / "modules" / "workflow_cmd.py"
        cmd_text = cmd_mod.read_text(encoding="utf-8")
        if _MUTATION_NEW not in cmd_text:
            raise AssertionError("workflow_cmd mutation_verb changed; update the bench control")
        cmd_mod.write_text(cmd_text.replace(_MUTATION_NEW, _MUTATION_OLD, 1),
                           encoding="utf-8")
        guard = hooks / "engine" / "modules" / "guard.py"
        guard_text = guard.read_text(encoding="utf-8")
        if _THRESHOLD_NEW not in guard_text:
            raise AssertionError("guard workflow threshold changed; update the bench control")
        guard.write_text(guard_text.replace(_THRESHOLD_NEW, _THRESHOLD_OLD, 1),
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


def _pre(plugin: pathlib.Path, root: pathlib.Path, project: pathlib.Path,
         command: str, *, runtime: str = "claude") -> dict:
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    env["METODOLOJI_RUNTIME"] = runtime
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"exit_code": 0},
    }
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"), "pre"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        return json.loads(proc.stdout or "{}")
    except ValueError:
        return {"_raw": proc.stdout, "_err": proc.stderr, "_rc": proc.returncode}


def _decision(out: dict) -> str:
    hso = out.get("hookSpecificOutput") or {}
    return str(hso.get("permissionDecision") or out.get("permissionDecision") or "")


def _reason(out: dict) -> str:
    hso = out.get("hookSpecificOutput") or {}
    return str(hso.get("permissionDecisionReason") or hso.get("additionalContext") or "")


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


def _prepare(plugin: pathlib.Path, project: pathlib.Path,
             tokens: str = _SEO_TOKENS) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", tokens)


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _probe_compound_status_then_complete_cascades(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound complete project")
    _prepare(plugin, project)
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (hook_proc.returncode == 0
          and status.get("status") == "completed"
          and expected in _sys(data)
          and "seo: map -> plan" in _ctx(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"status={status.get('status')} sys={_sys(data)!r} "
                f"ctx={_ctx(data)!r} logged={_log_path(project).is_file()}")


def _probe_compound_status_then_block_logged(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound block project")
    _prepare(plugin, project)
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"python3 {script} --project-root {p} status --slug seo && "
           f"python3 {script} --project-root {p} block --slug seo --reason hold")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    ok = (hook_proc.returncode == 0
          and status.get("status") == "blocked"
          and "WORKFLOW 'seo' is blocked" in _sys(data)
          and _log_path(project).is_file())
    return ok, (f"status={status.get('status')} sys={_sys(data)!r} "
                f"logged={_log_path(project).is_file()}")


def _probe_compound_forced_complete_asks(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound forced project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"python3 {script} --project-root {p} status --slug demo && "
           f"python3 {script} --project-root {p} complete --slug demo "
           f"--stage one --force")
    out = _pre(plugin, root, project, cmd)
    ok = (_decision(out) == "ask"
          and "forcing a stage completion" in _reason(out))
    return ok, f"dec={_decision(out)} reason={_reason(out)!r}"


def _probe_compound_create_asks(root):
    plugin = _plugin_for(root)
    project = _project(root, "compound create project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"python3 {script} --project-root {p} status --slug demo && "
           f"python3 {script} --project-root {p} create --builtin "
           f"seo-visibility --slug seo")
    out = _pre(plugin, root, project, cmd)
    ok = (_decision(out) == "ask"
          and "declaring a workflow run" in _reason(out))
    return ok, f"dec={_decision(out)} reason={_reason(out)!r}"


def _probe_force_scope_and_python_option(root):
    plugin = _plugin_for(root)
    project = _project(root, "force scope project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    stray = (f"python3 {script} --project-root {p} complete --slug demo "
             f"--stage one && echo --force")
    out_stray = _pre(plugin, root, project, stray)
    flagged = (f"python3 -u {script} --project-root {p} complete --slug demo "
               f"--stage one --force")
    out_flag = _pre(plugin, root, project, flagged)
    ok = (_decision(out_stray) == "allow"
          and "Workflow threshold" not in _reason(out_stray)
          and _decision(out_flag) == "ask"
          and "forcing a stage completion" in _reason(out_flag))
    return ok, (f"stray_dec={_decision(out_stray)} "
                f"flag_dec={_decision(out_flag)} reason={_reason(out_flag)!r}")


def _probe_readonly_compound_and_prose_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "readonly compound project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = []
    for label, cmd in (
        ("status_next", f"python3 {script} --project-root {p} status --slug seo && python3 {script} --project-root {p} next --slug seo"),
        ("prose_status", f'echo "workflow.py complete --slug seo" && python3 {script} --project-root {p} status --slug seo'),
    ):
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": "workflow.py complete --slug seo\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        cases.append((label,
                      hook_proc.returncode == 0 and _sys(data) == ""
                      and not _log_path(project).exists(),
                      _sys(data)))
    ok = all(passed for _label, passed, _sysmsg in cases)
    return ok, " ".join(f"{label}={passed}:{sysmsg!r}"
                        for label, passed, sysmsg in cases)


PROBES = (
    _probe_compound_status_then_complete_cascades,
    _probe_compound_status_then_block_logged,
    _probe_compound_forced_complete_asks,
    _probe_compound_create_asks,
    _probe_force_scope_and_python_option,
    _probe_readonly_compound_and_prose_silent,
)

PROBE_NAMES = (
    "a compound `workflow.py status && workflow.py complete` command is recognised as a mutation and triggers the artifact cascade with the full completed notice",
    "a compound `workflow.py status && workflow.py block` command is logged and announces the blocked position",
    "a compound `status && complete --force` command asks the user in the guard threshold",
    "a compound `status && create --builtin ...` command asks the declare-run threshold",
    "a stray `--force` after an unforced complete stays allowed, while `python3 -u workflow.py --project-root DIR complete --force` asks",
    "a read-only compound `status && next` and a prose mention followed by status keep the read-only fast exit silent with no audit row",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e539-compound-cli-"))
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
    print("workflow_compound_cli_invocations_accuracy="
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
