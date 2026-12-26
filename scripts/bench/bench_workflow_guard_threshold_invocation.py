#!/usr/bin/env python3
"""bench_workflow_guard_threshold_invocation — guard sees workflow.py threshold calls?

    python3 scripts/bench/bench_workflow_guard_threshold_invocation.py --samples docs/experiments/E-537/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_guard_threshold_invocation.py --broken   # rule-7 control

Probes:
  1. a forced completion invoked with `workflow.py --project-root DIR complete --force` and `--project-root=DIR` asks the user in Claude Code
  2. a chained `cd DIR && python3 workflow.py --project-root DIR complete --force` and a global-option `block` still trigger the ask threshold
  3. a global-option `create --builtin ...` triggers the declare-run ask threshold
  4. quoted, bare and printf prose mentions of `workflow.py complete --force` stay allowed with no ask or warning
  5. a plain `complete` without `--force` and a read-only global-option `status` stay allowed
  6. a non-Claude runtime keeps the global-option forced completion as allow plus a relay warning, while the standard spelling stays ask in Claude Code

`--broken` copies the plugin and restores the pre-fix adjacency search in
guard._workflow_threshold, so global options before the verb are missed and
bare prose mentions match.

The metric is `workflow_guard_threshold_invocation_accuracy`.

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

_THRESHOLD_NEW = '''    import shlex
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

_THRESHOLD_OLD = '''    import shlex
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return ""
    for i, token in enumerate(tokens[:-1]):
        if not token.endswith("workflow.py"):
            continue
        verb = tokens[i + 1]
        if verb not in _WORKFLOW_THRESHOLDS:
            continue
        if verb == "complete" and not any(
                t == "--force" or t.startswith("--force=") for t in tokens):
            continue
        return _WORKFLOW_THRESHOLDS[verb]
    return ""'''


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR", "HOOK_TYPE",
                "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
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
        guard = hooks / "engine" / "modules" / "guard.py"
        text = guard.read_text(encoding="utf-8")
        if _THRESHOLD_NEW not in text:
            raise AssertionError("guard workflow threshold changed; update the bench control")
        guard.write_text(text.replace(_THRESHOLD_NEW, _THRESHOLD_OLD, 1),
                         encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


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


def _warnings(out: dict) -> str:
    return str(out.get("methodology_warnings") or "")


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _probe_global_root_force_asks(root):
    plugin = _plugin_for(root)
    project = _project(root, "force asks project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = []
    for label, cmd in (
        ("space", f"python3 {script} --project-root {p} complete --slug demo --stage one --force"),
        ("equals", f"python3 {script} --project-root={p} complete --slug demo --stage one --force"),
    ):
        out = _pre(plugin, root, project, cmd)
        cases.append((label,
                      _decision(out) == "ask"
                      and "forcing a stage completion" in _reason(out),
                      _decision(out), _reason(out)))
    ok = all(passed for _label, passed, *_ in cases) \
        and not list(_caller(root).iterdir())
    return ok, " ".join(f"{label}={passed}:{dec}:{why!r}"
                        for label, passed, dec, why in cases) + \
        f" cwd_empty={not list(_caller(root).iterdir())}"


def _probe_chained_and_block_ask(root):
    plugin = _plugin_for(root)
    project = _project(root, "chained block project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = []
    for label, cmd, expected in (
        ("chained", f"cd {p} && python3 {script} --project-root {p} complete --slug demo --stage one --force", "forcing a stage completion"),
        ("block", f"python3 {script} --project-root {p} block --slug demo --reason hold", "blocking the run"),
    ):
        out = _pre(plugin, root, project, cmd)
        cases.append((label,
                      _decision(out) == "ask" and expected in _reason(out),
                      _decision(out), _reason(out)))
    ok = all(passed for _label, passed, *_ in cases)
    return ok, " ".join(f"{label}={passed}:{dec}:{why!r}"
                        for label, passed, dec, why in cases)


def _probe_global_root_create_asks(root):
    plugin = _plugin_for(root)
    project = _project(root, "create asks project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = f"python3 {script} --project-root {p} create --builtin seo-visibility --slug seo"
    out = _pre(plugin, root, project, cmd)
    ok = (_decision(out) == "ask"
          and "declaring a workflow run" in _reason(out))
    return ok, f"dec={_decision(out)} reason={_reason(out)!r}"


def _probe_prose_mentions_allowed(root):
    plugin = _plugin_for(root)
    project = _project(root, "prose project")
    cases = []
    for label, cmd in (
        ("quoted", 'echo "workflow.py complete --force"'),
        ("bare", "echo workflow.py complete --force"),
        ("printf", "printf '%s\\n' 'workflow.py adopt --story S-001'"),
    ):
        out = _pre(plugin, root, project, cmd)
        cases.append((label,
                      _decision(out) == "allow"
                      and "Workflow threshold" not in _reason(out)
                      and "Workflow threshold" not in _warnings(out),
                      _decision(out)))
    ok = all(passed for _label, passed, *_ in cases)
    return ok, " ".join(f"{label}={passed}:{dec}"
                        for label, passed, dec in cases)


def _probe_plain_and_status_allowed(root):
    plugin = _plugin_for(root)
    project = _project(root, "plain status project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = []
    for label, cmd in (
        ("plain_complete", f"python3 {script} --project-root {p} complete --slug demo --stage one"),
        ("status", f"python3 {script} --project-root {p} status --slug demo"),
    ):
        out = _pre(plugin, root, project, cmd)
        cases.append((label,
                      _decision(out) == "allow"
                      and "Workflow threshold" not in _reason(out)
                      and "Workflow threshold" not in _warnings(out),
                      _decision(out)))
    ok = all(passed for _label, passed, *_ in cases)
    return ok, " ".join(f"{label}={passed}:{dec}"
                        for label, passed, dec in cases)


def _probe_openhands_relay_and_standard_ask(root):
    plugin = _plugin_for(root)
    project = _project(root, "relay standard project")
    script = _script(plugin)
    p = shlex.quote(str(project))
    global_cmd = (f"python3 {script} --project-root {p} complete --slug demo "
                  f"--stage one --force")
    relay = _pre(plugin, root, project, global_cmd, runtime="openhands")
    standard = _pre(plugin, root, project, "python3 /x/workflow.py complete "
                                           "--slug demo --stage one --force")
    relay_text = _reason(relay) + " " + _warnings(relay)
    ok = (_decision(relay) == "allow"
          and "Workflow threshold" in relay_text
          and "ask the user" in relay_text
          and _decision(standard) == "ask"
          and "forcing a stage completion" in _reason(standard))
    return ok, (f"relay_dec={_decision(relay)} relay_text={relay_text!r} "
                f"standard_dec={_decision(standard)}")


PROBES = (
    _probe_global_root_force_asks,
    _probe_chained_and_block_ask,
    _probe_global_root_create_asks,
    _probe_prose_mentions_allowed,
    _probe_plain_and_status_allowed,
    _probe_openhands_relay_and_standard_ask,
)

PROBE_NAMES = (
    "a forced completion invoked with `workflow.py --project-root DIR complete --force` and `--project-root=DIR` asks the user in Claude Code",
    "a chained `cd DIR && python3 workflow.py --project-root DIR complete --force` and a global-option `block` still trigger the ask threshold",
    "a global-option `create --builtin ...` triggers the declare-run ask threshold",
    "quoted, bare and printf prose mentions of `workflow.py complete --force` stay allowed with no ask or warning",
    "a plain `complete` without `--force` and a read-only global-option `status` stay allowed",
    "a non-Claude runtime keeps the global-option forced completion as allow plus a relay warning, while the standard spelling stays ask in Claude Code",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e537-guard-threshold-"))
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
    print("workflow_guard_threshold_invocation_accuracy="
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
