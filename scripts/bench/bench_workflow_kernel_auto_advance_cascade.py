#!/usr/bin/env python3
"""bench_workflow_kernel_auto_advance_cascade — does one write advance every satisfied artifact stage?

    python3 scripts/bench/bench_workflow_kernel_auto_advance_cascade.py --samples docs/experiments/E-533/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_auto_advance_cascade.py --broken   # rule-7 control

Probes:
  1. seo-visibility completes analyze->map->plan->apply->test in one reconcile when issues.md satisfies every artifact predicate
  2. the audit hook emits every cascade transition in additionalContext and a systemMessage, logs one audit line, and leaves the caller cwd empty
  3. a partial artifact advances through the satisfied prefix and stops at the first unsatisfied artifact stage
  4. an unsatisfied `requires` refusal mid-cascade is surfaced and stops that run without hiding earlier advances
  5. a cyclic artifact spec terminates after visiting each stage once instead of looping forever
  6. two roots emit byte-identical cascade context, and a corrupt sibling state never wedges a valid cascade

`--broken` copies the plugin and restores the pre-fix single-pass loop: the
reconciler advances at most one stage per reconcile call.

The metric is `workflow_kernel_auto_advance_cascade_accuracy`.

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

_CASCADE_LOOP = "                    while current and current not in visited:"
_BROKEN_LOOP = "                    while current and not visited:"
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
        rec = hooks / "engine" / "modules" / "reconciler.py"
        text = rec.read_text(encoding="utf-8")
        if _CASCADE_LOOP not in text:
            raise AssertionError("reconciler cascade loop changed; update the bench control")
        rec.write_text(text.replace(_CASCADE_LOOP, _BROKEN_LOOP, 1), encoding="utf-8")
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


def _workflow_json(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    proc = _workflow(plugin, root, *args)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    _proc, data = _workflow_json(plugin, root, "status", "--slug", slug)
    return data


def _create_custom(plugin: pathlib.Path, root: pathlib.Path, slug: str, spec: dict):
    spec_path = _write_file(pathlib.Path(root) / ".bench" / f"{slug}.json",
                            json.dumps(spec, ensure_ascii=False, indent=2))
    return _workflow_json(plugin, root, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _reconcile(plugin: pathlib.Path, root: pathlib.Path) -> dict:
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from modules import reconciler\n"
        "print(json.dumps(reconciler.reconcile(sys.argv[2])))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code,
         str(plugin / "hooks" / "engine"), str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(root), env=_env(root))
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {}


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


def _logs(root: pathlib.Path) -> list[dict]:
    path = root / ".metodoloji" / "logs" / "hook-audit.log"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _partial_artifact_spec() -> dict:
    return {
        "id": "prefix-demo",
        "title": "Prefix demo",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "two"}]},
            {"id": "two", "title": "Two",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["MAP:"], "min": 1},
             "next": [{"to": "three"}]},
            {"id": "three", "title": "Three",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["FIX:"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _refusal_cascade_spec() -> dict:
    return {
        "id": "refusal-demo",
        "title": "Refusal demo",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "side", "when": {"key": "waived", "equals": "true"}},
                      {"to": "gate"}]},
            {"id": "side", "title": "Side",
             "evidence": {"kind": "artifact", "path": "side.txt",
                          "contains": ["OK"], "min": 1},
             "next": [{"to": "gate"}]},
            {"id": "gate", "title": "Gate", "requires": ["side"],
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["MAP:"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _cycle_spec() -> dict:
    return {
        "id": "cycle-demo",
        "title": "Cycle demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "a"}]},
        ],
    }


def _probe_seo_cascade_completes(root):
    plugin = _plugin_for(root)
    project = _project(root, "seo cascade it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", _SEO_TOKENS)
    first = _reconcile(plugin, project)
    status = _status(plugin, project, "seo")
    second = _reconcile(plugin, project)
    stages = [row.get("stage") for row in first.get("advanced") or []]
    ok = (stages == ["analyze", "map", "plan", "apply", "test"]
          and status.get("status") == "completed"
          and status.get("current") is None
          and second == {})
    return ok, f"stages={stages} status={status.get('status')} second={second}"


def _probe_audit_announces_cascade(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit cascade it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    issues = _write_file(
        project / "issues.md",
        "- ISSUE-001 broken\nMAP: src/app.py — demo\nFIX: fix A (score: 9)\n")
    payload = {
        "cwd": str(project), "tool_name": "Write",
        "tool_input": {"file_path": str(issues),
                       "content": issues.read_text(encoding="utf-8")},
        "tool_response": {},
    }
    proc, data = _audit(plugin, project, payload)
    ctx = _ctx(data)
    sysmsg = _sys(data)
    logs = _logs(project)
    status = _status(plugin, project, "seo")
    transitions = ("analyze -> map", "map -> plan", "plan -> apply")
    ok = (proc.returncode == 0
          and all(t in ctx for t in transitions)
          and "seo" in sysmsg
          and len(logs) == 1
          and any(all(t in w for t in transitions)
                  for w in (logs[0].get("methodology_warnings") or []))
          and status.get("status") == "active"
          and status.get("current") == "apply"
          and not list(_caller(root).iterdir()))
    return ok, f"rc={proc.returncode} ctx_all={all(t in ctx for t in transitions)} " \
               f"sys={bool(sysmsg)} logs={len(logs)} status={status.get('status')} " \
               f"current={status.get('current')} cwd_empty={not list(_caller(root).iterdir())}"


def _probe_partial_artifact_stops(root):
    plugin = _plugin_for(root)
    project = _project(root, "partial cascade project")
    _create_custom(plugin, project, "prefix", _partial_artifact_spec())
    _write_file(project / "issues.md", "- ISSUE-001 broken\nMAP: src/app.py\n")
    first = _reconcile(plugin, project)
    status1 = _status(plugin, project, "prefix")
    _write_file(project / "issues.md",
                "- ISSUE-001 broken\nMAP: src/app.py\nFIX: fix A\n")
    second = _reconcile(plugin, project)
    status2 = _status(plugin, project, "prefix")
    ok = ([r["stage"] for r in first.get("advanced") or []] == ["one", "two"]
          and status1.get("current") == "three"
          and [r["stage"] for r in second.get("advanced") or []] == ["three"]
          and status2.get("status") == "completed")
    return ok, f"first={[r['stage'] for r in first.get('advanced') or []]}:{status1.get('current')} " \
               f"second={[r['stage'] for r in second.get('advanced') or []]}:{status2.get('status')}"


def _probe_refusal_surfaces_and_stops(root):
    plugin = _plugin_for(root)
    project = _project(root, "refusal cascade project")
    _create_custom(plugin, project, "refusal", _refusal_cascade_spec())
    _write_file(project / "issues.md", "- ISSUE-001 broken\nMAP: src/app.py\n")
    res = _reconcile(plugin, project)
    status = _status(plugin, project, "refusal")
    stages = [r["stage"] for r in res.get("advanced") or []]
    refusals = res.get("refusals") or []
    ctx = str(res.get("additionalContext") or "")
    ok = (stages == ["one"]
          and len(refusals) == 1
          and refusals[0]["stage"] == "gate"
          and "requires" in refusals[0]["error"]
          and "Workflow refusal (refusal @ gate)" in ctx
          and "one -> gate" in ctx
          and status.get("current") == "gate"
          and status.get("status") == "active")
    return ok, f"stages={stages} refusals={refusals} current={status.get('current')}"


def _probe_cycle_terminates(root):
    plugin = _plugin_for(root)
    project = _project(root, "cycle project")
    _create_custom(plugin, project, "cycle", _cycle_spec())
    _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc = subprocess.run(
        [sys.executable, "-c",
         "import json, sys\n"
         "sys.path.insert(0, sys.argv[1])\n"
         "from modules import reconciler\n"
         "print(json.dumps(reconciler.reconcile(sys.argv[2])))\n",
         str(plugin / "hooks" / "engine"), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=15, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(root))
    try:
        res = json.loads(proc.stdout)
    except ValueError:
        res = {}
    status = _status(plugin, project, "cycle")
    stages = [r["stage"] for r in res.get("advanced") or []]
    ok = (proc.returncode == 0
          and stages == ["a", "b"]
          and status.get("current") == "a"
          and status.get("status") == "active")
    return ok, f"rc={proc.returncode} stages={stages} current={status.get('current')}"


def _probe_determinism_and_corrupt_sibling(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "det root it's a")
    project_b = _project(root, "det root it's b")
    contexts = []
    for index, project in enumerate((project_a, project_b)):
        _workflow(plugin, project, "create", "--builtin", "seo-visibility",
                  "--slug", "seo")
        if index == 0:
            _write_file(project / ".metodoloji" / "workflow"
                        / "broken.state.json", "{not json")
        _write_file(project / "issues.md", _SEO_TOKENS)
        res = _reconcile(plugin, project)
        contexts.append(str(res.get("additionalContext") or ""))
        status = _status(plugin, project, "seo")
        if status.get("status") != "completed":
            return False, f"root{index} status={status.get('status')}"
    ok = contexts[0] == contexts[1] and "analyze -> map" in contexts[0]
    return ok, f"byte_identical={contexts[0] == contexts[1]} " \
               f"len={len(contexts[0])} corrupt_ok=True"


PROBES = (
    _probe_seo_cascade_completes,
    _probe_audit_announces_cascade,
    _probe_partial_artifact_stops,
    _probe_refusal_surfaces_and_stops,
    _probe_cycle_terminates,
    _probe_determinism_and_corrupt_sibling,
)

PROBE_NAMES = (
    "seo-visibility completes analyze->map->plan->apply->test in one reconcile when issues.md satisfies every artifact predicate",
    "the audit hook emits every cascade transition in additionalContext and a systemMessage, logs one audit line, and leaves the caller cwd empty",
    "a partial artifact advances through the satisfied prefix and stops at the first unsatisfied artifact stage",
    "an unsatisfied `requires` refusal mid-cascade is surfaced and stops that run without hiding earlier advances",
    "a cyclic artifact spec terminates after visiting each stage once instead of looping forever",
    "two roots emit byte-identical cascade context, and a corrupt sibling state never wedges a valid cascade",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e533-cascade-"))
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
    print("workflow_kernel_auto_advance_cascade_accuracy="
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
