#!/usr/bin/env python3
"""bench_workflow_kernel_completed_turn_notice — is a completed run announced to the human?

    python3 scripts/bench/bench_workflow_kernel_completed_turn_notice.py --samples docs/experiments/E-534/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_completed_turn_notice.py --broken   # rule-7 control

Probes:
  1. an audit-triggered cascade that completes the only open run emits a non-empty systemMessage naming the run and its full transition chain
  2. the completed-run turn line follows the project language (Turkish) and stays on one bounded screen line (<= 300 chars)
  3. an active partial cascade still announces the advisory position of the current stage, not the completed fallback
  4. unrelated writes and no-op reconciles keep the turn edge silent (no systemMessage)
  5. a long slug with many stage transitions is clipped with an ellipsis and never contains a newline
  6. malformed reconcile payloads never raise; the completed fallback is fail-open and the audit hook still exits zero

`--broken` copies the plugin and restores the pre-fix audit call: `_workflow_notice`
receives no reconcile result, so a mutation that completed the last open run
emits no turn line.

The metric is `workflow_kernel_completed_turn_notice_accuracy`.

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

_AUDIT_CALL_NEW = '_workflow_notice(root, "turn", reconcile_result)'
_AUDIT_CALL_OLD = '_workflow_notice(root, "turn")'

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
        if _AUDIT_CALL_NEW not in text:
            raise AssertionError("audit turn notice call changed; update the bench control")
        audit.write_text(text.replace(_AUDIT_CALL_NEW, _AUDIT_CALL_OLD, 1),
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


def _create_custom(plugin: pathlib.Path, root: pathlib.Path, slug: str, spec: dict):
    spec_path = _write_file(pathlib.Path(root) / ".bench" / f"{slug}.json",
                            json.dumps(spec, ensure_ascii=False, indent=2))
    return _workflow(plugin, root, "create", "--spec", str(spec_path),
                     "--slug", slug)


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


def _write_payload(project: pathlib.Path, path: pathlib.Path) -> dict:
    return {
        "cwd": str(project), "tool_name": "Write",
        "tool_input": {"path": str(path),
                       "content": path.read_text(encoding="utf-8")},
        "tool_response": {},
    }


def _long_chain_spec(count: int = 25) -> dict:
    stages = []
    for i in range(count):
        stages.append({
            "id": f"stage-{i:02d}",
            "title": f"Stage {i:02d}",
            "evidence": {"kind": "artifact", "path": "issues.md",
                         "contains": ["ISSUE-"], "min": 1},
            "next": [{"to": f"stage-{i + 1:02d}" if i + 1 < count else "done"}],
        })
    stages.append({"id": "done", "title": "Done", "terminal": True})
    return {"id": "long-chain", "title": "Long chain",
            "start": "stage-00", "stages": stages}


def _probe_completed_cascade_announced(root):
    plugin = _plugin_for(root)
    project = _project(root, "completed cascade project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    issues = _write_file(project / "issues.md", _SEO_TOKENS)
    proc, data = _audit(plugin, project, _write_payload(project, issues))
    ctx = _ctx(data)
    sysmsg = _sys(data)
    status = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (proc.returncode == 0
          and status.get("status") == "completed"
          and all(t in ctx for t in ("analyze -> map", "test -> completed"))
          and expected in sysmsg
          and len(sysmsg) <= 300
          and "\n" not in sysmsg
          and not list(_caller(root).iterdir()))
    return ok, f"rc={proc.returncode} status={status.get('status')} " \
               f"sys={sysmsg!r} ctx_all={'test -> completed' in ctx} " \
               f"cwd_empty={not list(_caller(root).iterdir())}"


def _probe_language_and_bound(root):
    plugin = _plugin_for(root)
    project = _project(root, "turkish completed project")
    _write_file(project / "docs" / "config.toml",
                '[core]\ncommunication_language = "Turkish"\n')
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    issues = _write_file(project / "issues.md", _SEO_TOKENS)
    proc, data = _audit(plugin, project, _write_payload(project, issues))
    sysmsg = _sys(data)
    ok = (proc.returncode == 0
          and sysmsg.startswith("Zincir — ")
          and "workflow 'seo' completed" in sysmsg
          and len(sysmsg) <= 300
          and "\n" not in sysmsg)
    return ok, f"rc={proc.returncode} sys={sysmsg!r} bounded={len(sysmsg) <= 300}"


def _probe_active_partial_keeps_advisory(root):
    plugin = _plugin_for(root)
    project = _project(root, "active partial project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    issues = _write_file(
        project / "issues.md",
        "- ISSUE-001 broken\nMAP: src/app.py — demo\nFIX: fix A (score: 9)\n")
    proc, data = _audit(plugin, project, _write_payload(project, issues))
    sysmsg = _sys(data)
    status = _status(plugin, project, "seo")
    ok = (proc.returncode == 0
          and status.get("current") == "apply"
          and sysmsg
          and "seo" in sysmsg
          and "workflow 'seo' completed" not in sysmsg
          and "apply" in sysmsg)
    return ok, f"rc={proc.returncode} current={status.get('current')} sys={sysmsg!r}"


def _probe_unrelated_and_noop_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "silent project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    unrelated = _write_file(project / "src" / "app.py", "x = 1\n")
    proc1, data1 = _audit(plugin, project, _write_payload(project, unrelated))
    # Writing issues.md WITHOUT any predicate token reaches reconcile as a
    # target but advances nothing, so the turn edge stays silent.
    bare = _write_file(project / "issues.md", "no issues yet\n")
    proc2, data2 = _audit(plugin, project, _write_payload(project, bare))
    ok = (proc1.returncode == 0 and proc2.returncode == 0
          and _sys(data1) == "" and _sys(data2) == ""
          and "auto-advanced" not in _ctx(data1)
          and "auto-advanced" not in _ctx(data2))
    return ok, f"rc1={proc1.returncode} rc2={proc2.returncode} " \
               f"sys1={_sys(data1)!r} sys2={_sys(data2)!r}"


def _probe_long_chain_bounded(root):
    plugin = _plugin_for(root)
    project = _project(root, "long chain project")
    slug = "very-long-workflow-slug-for-the-human-channel"
    _create_custom(plugin, project, slug, _long_chain_spec())
    issues = _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc, data = _audit(plugin, project, _write_payload(project, issues))
    sysmsg = _sys(data)
    status = _status(plugin, project, slug)
    ok = (proc.returncode == 0
          and status.get("status") == "completed"
          and 0 < len(sysmsg) <= 300
          and "\n" not in sysmsg
          and sysmsg.endswith("…")
          and "stage-00" in sysmsg)
    return ok, f"rc={proc.returncode} status={status.get('status')} " \
               f"len={len(sysmsg)} ellipsis={sysmsg.endswith('…')} " \
               f"single_line={chr(10) not in sysmsg}"


def _probe_malformed_payload_fail_open(root):
    plugin = _plugin_for(root)
    project = _project(root, "malformed notice project")
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import notice\n"
        "out = []\n"
        "for bad in (None, 3, 'x', [], {}, {'advanced': 'nope'},\n"
        "            {'advanced': [{'slug': 's', 'stage': 'a', 'next': 'b'}]},\n"
        "            {'advanced': [{'slug': None, 'stage': None}]}):\n"
        "    try:\n"
        "        out.append(notice.turn_line(sys.argv[2], result=bad))\n"
        "    except Exception as exc:\n"
        "        out.append('RAISED:' + type(exc).__name__)\n"
        "print(json.dumps(out))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(root))
    try:
        outcomes = json.loads(proc.stdout)
    except ValueError:
        outcomes = ["PARSE_FAIL"]
    no_raises = all(not str(item).startswith("RAISED") for item in outcomes)
    silent_bad = outcomes[:6] == [""] * 6 if len(outcomes) >= 8 else False
    active_only_silent = outcomes[6] == "" if len(outcomes) >= 8 else False
    # The hook still runs clean on a normal unrelated write.
    unrelated = _write_file(project / "src" / "app.py", "x = 1\n")
    hook_proc, data = _audit(plugin, project, _write_payload(project, unrelated))
    ok = (proc.returncode == 0 and no_raises and silent_bad
          and active_only_silent and hook_proc.returncode == 0
          and _sys(data) == "")
    return ok, f"rc={proc.returncode} no_raises={no_raises} " \
               f"silent_bad={silent_bad} active_only_silent={active_only_silent} " \
               f"hook_rc={hook_proc.returncode} outcomes={outcomes}"


PROBES = (
    _probe_completed_cascade_announced,
    _probe_language_and_bound,
    _probe_active_partial_keeps_advisory,
    _probe_unrelated_and_noop_silent,
    _probe_long_chain_bounded,
    _probe_malformed_payload_fail_open,
)

PROBE_NAMES = (
    "an audit-triggered cascade that completes the only open run emits a non-empty systemMessage naming the run and its full transition chain",
    "the completed-run turn line follows the project language (Turkish) and stays on one bounded screen line (<= 300 chars)",
    "an active partial cascade still announces the advisory position of the current stage, not the completed fallback",
    "unrelated writes and no-op reconciles keep the turn edge silent (no systemMessage)",
    "a long slug with many stage transitions is clipped with an ellipsis and never contains a newline",
    "malformed reconcile payloads never raise; the completed fallback is fail-open and the audit hook still exits zero",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e534-completed-notice-"))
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
    print("workflow_kernel_completed_turn_notice_accuracy="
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
