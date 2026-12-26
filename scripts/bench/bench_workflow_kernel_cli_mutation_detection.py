#!/usr/bin/env python3
"""bench_workflow_kernel_cli_mutation_detection — are workflow CLI mutations detected?

    python3 scripts/bench/bench_workflow_kernel_cli_mutation_detection.py --samples docs/experiments/E-536/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_cli_mutation_detection.py --broken   # rule-7 control

Probes:
  1. a completed run invoked with `workflow.py --project-root DIR complete ...` and `--project-root=DIR` emits the completion turn line
  2. a partial CLI mutation with `--project-root` before the verb still announces the advisory position of the active run
  3. a refused CLI mutation with `--project-root` before the verb stays silent on the human channel
  4. a quoted or echoed prose mention of `workflow.py complete` is not treated as a mutation and stays silent
  5. a read-only `workflow.py --project-root DIR status` keeps the read-only fast exit and stays silent
  6. a standard invocation and a chained invocation after `cd ... && python3 ...` still announce the completed turn

`--broken` copies the plugin and restores the pre-fix text-search detection in
`_workflow_mutation_verb`, so global options before the verb are missed and a
prose mention is treated as a mutation.

The metric is `workflow_kernel_cli_mutation_detection_accuracy`.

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

_DETECTION_NEW = '''    from .workflow_cmd import mutation_verb
    return mutation_verb(command)'''
_DETECTION_OLD = '''    match = _WORKFLOW_MUTATION_RE.search(str(command or ""))
    return match.group(1) if match else ""'''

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
        if _DETECTION_NEW not in text:
            raise AssertionError("audit mutation detection changed; update the bench control")
        audit.write_text(text.replace(_DETECTION_NEW, _DETECTION_OLD, 1),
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


def _script(plugin: pathlib.Path) -> pathlib.Path:
    return plugin / "hooks" / "scripts" / "workflow.py"


def _probe_global_root_completion_announced(root):
    plugin = _plugin_for(root)
    results = []
    for label, spelling in (
        ("space", lambda p, x: f"--project-root {shlex.quote(str(p))}"),
        ("equals", lambda p, x: f"--project-root={shlex.quote(str(p))}"),
    ):
        project = _project(root, f"global completion {label} project")
        _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
        proc = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
        cmd = (f"python3 {shlex.quote(str(_script(plugin)))} "
               f"{spelling(project, label)} complete --slug seo --stage test")
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": proc.stdout,
        }
        hook_proc, data = _audit(plugin, project, payload)
        sysmsg = _sys(data)
        log_path = project / ".metodoloji" / "logs" / "hook-audit.log"
        results.append((label,
                        hook_proc.returncode == 0
                        and "workflow 'seo' completed (test -> completed)" in sysmsg
                        and log_path.is_file()
                        and len(sysmsg) <= 300 and "\n" not in sysmsg,
                        sysmsg))
    ok = all(passed for _label, passed, _sysmsg in results) \
        and not list(_caller(root).iterdir())
    return ok, " ".join(f"{label}={passed}:{sysmsg!r}"
                        for label, passed, sysmsg in results) + \
        f" cwd_empty={not list(_caller(root).iterdir())}"


def _probe_global_root_partial_advisory(root):
    plugin = _plugin_for(root)
    project = _project(root, "global partial project")
    _prepare(plugin, project, ())
    # Only the analyze token exists, so the map stage stays active after the
    # CLI advance (E-538 cascade has nothing further to satisfy).
    _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    cmd = (f"python3 {shlex.quote(str(_script(plugin)))} "
           f"--project-root {shlex.quote(str(project))} "
           f"complete --slug seo --stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    sysmsg = _sys(data)
    ok = (hook_proc.returncode == 0
          and "WORKFLOW 'seo' is active" in sysmsg
          and "stage 2/6 'map'" in sysmsg
          and "workflow 'seo' completed" not in sysmsg
          and (project / ".metodoloji" / "logs" / "hook-audit.log").is_file())
    return ok, f"rc={hook_proc.returncode} sys={sysmsg!r}"


def _probe_global_root_refusal_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "global refused project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", "nothing yet\n")
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    cmd = (f"python3 {shlex.quote(str(_script(plugin)))} "
           f"--project-root {shlex.quote(str(project))} "
           f"complete --slug seo --stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    ok = (proc.returncode != 0 and hook_proc.returncode == 0
          and _sys(data) == "")
    return ok, f"cli_rc={proc.returncode} hook_rc={hook_proc.returncode} sys={_sys(data)!r}"


def _probe_prose_mention_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "prose mention project")
    _prepare(plugin, project, ())
    log_path = project / ".metodoloji" / "logs" / "hook-audit.log"
    cases = []
    for label, command in (
        ("quoted", 'echo "workflow.py complete --slug seo --stage analyze"'),
        ("bare", "echo workflow.py complete --slug seo --stage analyze"),
        ("printf", "printf '%s\\n' 'workflow.py adopt --story S-001'"),
    ):
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_response": "workflow.py complete --slug seo --stage analyze\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        cases.append((label,
                      hook_proc.returncode == 0 and _sys(data) == ""
                      and not log_path.exists()))
    ok = all(passed for _label, passed in cases)
    return ok, " ".join(f"{label}={passed}" for label, passed in cases)


def _probe_global_root_status_fast_exit(root):
    plugin = _plugin_for(root)
    project = _project(root, "global status project")
    _prepare(plugin, project, ())
    proc = _workflow(plugin, project, "status", "--slug", "seo")
    cmd = (f"python3 {shlex.quote(str(_script(plugin)))} "
           f"--project-root {shlex.quote(str(project))} status --slug seo")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    log_path = project / ".metodoloji" / "logs" / "hook-audit.log"
    ok = (hook_proc.returncode == 0 and _sys(data) == ""
          and not log_path.exists())
    return ok, f"rc={hook_proc.returncode} sys={_sys(data)!r} logged={log_path.exists()}"


def _probe_standard_and_chained_invocations(root):
    plugin = _plugin_for(root)
    results = []
    for label, template in (
        ("standard", lambda p, c: f"python3 {shlex.quote(str(c))} complete --slug seo --stage test --project-root {shlex.quote(str(p))}"),
        ("chained", lambda p, c: f"cd {shlex.quote(str(p))} && python3 {shlex.quote(str(c))} --project-root {shlex.quote(str(p))} complete --slug seo --stage test"),
    ):
        project = _project(root, f"standard chained {label} project")
        _prepare(plugin, project, ("analyze", "map", "plan", "apply"))
        proc = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "test")
        cmd = template(project, _script(plugin))
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": {"stdout": proc.stdout, "stderr": "",
                              "interrupted": False},
        }
        hook_proc, data = _audit(plugin, project, payload)
        sysmsg = _sys(data)
        results.append((label,
                        hook_proc.returncode == 0
                        and "workflow 'seo' completed (test -> completed)" in sysmsg,
                        sysmsg))
    ok = all(passed for _label, passed, _sysmsg in results)
    return ok, " ".join(f"{label}={passed}:{sysmsg!r}"
                        for label, passed, sysmsg in results)


PROBES = (
    _probe_global_root_completion_announced,
    _probe_global_root_partial_advisory,
    _probe_global_root_refusal_silent,
    _probe_prose_mention_silent,
    _probe_global_root_status_fast_exit,
    _probe_standard_and_chained_invocations,
)

PROBE_NAMES = (
    "a completed run invoked with `workflow.py --project-root DIR complete ...` and `--project-root=DIR` emits the completion turn line",
    "a partial CLI mutation with `--project-root` before the verb still announces the advisory position of the active run",
    "a refused CLI mutation with `--project-root` before the verb stays silent on the human channel",
    "a quoted or echoed prose mention of `workflow.py complete` is not treated as a mutation and stays silent",
    "a read-only `workflow.py --project-root DIR status` keeps the read-only fast exit and stays silent",
    "a standard invocation and a chained invocation after `cd ... && python3 ...` still announce the completed turn",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e536-cli-mutation-"))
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
    print("workflow_kernel_cli_mutation_detection_accuracy="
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
