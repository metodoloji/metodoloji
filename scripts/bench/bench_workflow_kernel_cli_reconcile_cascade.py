#!/usr/bin/env python3
"""bench_workflow_kernel_cli_reconcile_cascade — CLI mutations feed the reconciler?

    python3 scripts/bench/bench_workflow_kernel_cli_reconcile_cascade.py --samples docs/experiments/E-538/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_cli_reconcile_cascade.py --broken   # rule-7 control

Probes:
  1. a successful manual `workflow.py complete` that leaves an active run whose remaining artifact stages are satisfied cascades to completed and announces the full chain
  2. a partial artifact stops the CLI-triggered cascade at the first unsatisfied stage and keeps the active advisory line
  3. a refused CLI mutation (ok=false) does not reconcile any other active run on disk
  4. malformed or non-ok CLI output does not reconcile and fails open with exit 0
  5. a successful CLI `block` keeps the run blocked while `resume` triggers the artifact cascade to completed
  6. a successful global-option invocation (`workflow.py --project-root DIR complete ...`) triggers the same cascade

`--broken` copies the plugin and restores the pre-fix audit gate that skips
reconciling whenever a workflow CLI mutation was invoked, so a successful CLI
advance never cascades remaining satisfied artifact stages.

The metric is `workflow_kernel_cli_reconcile_cascade_accuracy`.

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

_RECONCILE_NEW = '''            if mutation_verb:
                # A successful CLI mutation writes run state, so the artifact
                # cascade can continue from its new stage (E-538). A refused
                # mutation (ok=false) did not advance and must not reconcile,
                # but in a compound command any successful mutation authorizes
                # the cascade even when a later one refused (E-544). When
                # stdout was redirected or transformed, a numeric exit code 0
                # stands in for a parsed ok=true result (E-543).
                if cli_ok:
                    reconcile_due = True
                elif cli_refused:
                    reconcile_due = False
                elif exit_code == 0:
                    reconcile_due = (mutation_verb != "complete"
                                     or bool(cli_fallback_rows))'''
_RECONCILE_OLD = '''            if mutation_verb:
                reconcile_due = False'''

_SEO_TOKENS = ("- ISSUE-001 broken\n"
               "MAP: src/app.py — demo\n"
               "FIX: fix A (score: 9)\n"
               "APPLIED: shipped\n"
               "RESULT: 100 — PASS\n")

_PARTIAL_TOKENS = ("- ISSUE-001 broken\n"
                   "MAP: src/app.py — demo\n")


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
        if _RECONCILE_NEW not in text:
            raise AssertionError("audit CLI reconcile gate changed; update the bench control")
        audit.write_text(text.replace(_RECONCILE_NEW, _RECONCILE_OLD, 1),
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


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _prepare(plugin: pathlib.Path, project: pathlib.Path,
             tokens: str = _SEO_TOKENS) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", tokens)


def _complete_cmd(plugin: pathlib.Path, project: pathlib.Path,
                  stage: str, *, global_root: bool = False) -> str:
    script = _script(plugin)
    p = shlex.quote(str(project))
    if global_root:
        return (f"python3 {script} --project-root={p} complete --slug seo "
                f"--stage {stage}")
    return (f"python3 {script} complete --slug seo --stage {stage} "
            f"--project-root {p}")


def _probe_full_artifact_cascades(root):
    plugin = _plugin_for(root)
    project = _project(root, "full cascade project")
    _prepare(plugin, project)
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    sysmsg = _sys(data)
    ctx = _ctx(data)
    expected_chain = ("workflow 'seo' completed "
                      "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (hook_proc.returncode == 0
          and status.get("status") == "completed"
          and expected_chain in sysmsg
          and "seo: map -> plan" in ctx
          and "seo: test -> completed" in ctx
          and len(sysmsg) <= 300 and "\n" not in sysmsg
          and not list(_caller(root).iterdir()))
    return ok, (f"status={status.get('status')} sys={sysmsg!r} ctx={ctx!r} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_partial_artifact_stops(root):
    plugin = _plugin_for(root)
    project = _project(root, "partial cascade project")
    _prepare(plugin, project, _PARTIAL_TOKENS)
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    sysmsg = _sys(data)
    ctx = _ctx(data)
    ok = (hook_proc.returncode == 0
          and status.get("status") == "active"
          and status.get("current") == "plan"
          and "seo: map -> plan" in ctx
          and "seo: plan -> apply" not in ctx
          and "WORKFLOW 'seo' is active" in sysmsg
          and "stage 3/6 'plan'" in sysmsg
          and "workflow 'seo' completed" not in sysmsg)
    return ok, (f"status={status.get('status')} current={status.get('current')} "
                f"ctx={ctx!r} sys={sysmsg!r}")


def _probe_refused_cli_does_not_reconcile(root):
    plugin = _plugin_for(root)
    project = _project(root, "refused no reconcile project")
    # A second active run whose artifact is already satisfied: refusal must not
    # reconcile it either.
    _prepare(plugin, project, "nothing yet\n")
    hold = _project(root, "refused hold project")
    hold_spec = {
        "id": "hold-artifact",
        "title": "Hold artifact",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "ready.md",
                          "contains": ["READY"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    spec_path = _write_file(root / "hold.json", json.dumps(hold_spec))
    _workflow(plugin, hold, "create", "--spec", str(spec_path),
              "--slug", "hold")
    _write_file(hold / "ready.md", "READY\n")
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze")},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    hold_status = _status(plugin, hold, "hold")
    seo_status = _status(plugin, project, "seo")
    ok = (proc.returncode != 0 and hook_proc.returncode == 0
          and seo_status.get("current") == "analyze"
          and hold_status.get("current") == "one"
          and hold_status.get("status") == "active"
          and _sys(data) == "")
    return ok, (f"cli_rc={proc.returncode} seo={seo_status.get('current')} "
                f"hold={hold_status.get('current')}/{hold_status.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_malformed_output_no_reconcile(root):
    plugin = _plugin_for(root)
    project = _project(root, "malformed no reconcile project")
    _prepare(plugin, project)
    cmd = _complete_cmd(plugin, project, "analyze")
    cases = []
    for label, bogus in (
        ("garbage", "not json at all\n"),
        ("empty", ""),
        ("ok_false", json.dumps({"ok": False, "error": "refused"})),
        ("no_ok", json.dumps({"slug": "seo", "status": "active"})),
    ):
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd}, "tool_response": bogus,
        }
        hook_proc, data = _audit(plugin, project, payload)
        status = _status(plugin, project, "seo")
        cases.append((label,
                      hook_proc.returncode == 0
                      and status.get("current") == "analyze"
                      and status.get("status") == "active",
                      status.get("current")))
    ok = all(passed for _label, passed, _cur in cases)
    return ok, " ".join(f"{label}={passed}:{cur}"
                        for label, passed, cur in cases)


def _probe_block_then_resume_cascade(root):
    plugin = _plugin_for(root)
    project = _project(root, "block resume project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    block_payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": f"python3 {script} --project-root {p} block --slug seo --reason hold"},
        "tool_response": blocked.stdout,
    }
    hp1, d1 = _audit(plugin, project, block_payload)
    blocked_status = _status(plugin, project, "seo")
    resumed = _workflow(plugin, project, "resume", "--slug", "seo")
    resume_payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": f"python3 {script} --project-root {p} resume --slug seo"},
        "tool_response": resumed.stdout,
    }
    hp2, d2 = _audit(plugin, project, resume_payload)
    final_status = _status(plugin, project, "seo")
    sys2 = _sys(d2)
    ok = (hp1.returncode == 0
          and blocked_status.get("status") == "blocked"
          and "WORKFLOW 'seo' is blocked" in _sys(d1)
          and hp2.returncode == 0
          and final_status.get("status") == "completed"
          and "workflow 'seo' completed (analyze -> map -> plan -> apply -> test -> completed)" in sys2)
    return ok, (f"blocked={blocked_status.get('status')} block_sys={_sys(d1)!r} "
                f"final={final_status.get('status')} resume_sys={sys2!r}")


def _probe_global_option_cascade(root):
    plugin = _plugin_for(root)
    project = _project(root, "global option cascade project")
    _prepare(plugin, project)
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": _complete_cmd(plugin, project, "analyze",
                                                global_root=True)},
        "tool_response": {"stdout": proc.stdout, "stderr": "",
                          "interrupted": False},
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    sysmsg = _sys(data)
    ok = (hook_proc.returncode == 0
          and status.get("status") == "completed"
          and "workflow 'seo' completed (analyze -> map -> plan -> apply -> test -> completed)" in sysmsg
          and len(sysmsg) <= 300 and "\n" not in sysmsg)
    return ok, f"status={status.get('status')} sys={sysmsg!r}"


PROBES = (
    _probe_full_artifact_cascades,
    _probe_partial_artifact_stops,
    _probe_refused_cli_does_not_reconcile,
    _probe_malformed_output_no_reconcile,
    _probe_block_then_resume_cascade,
    _probe_global_option_cascade,
)

PROBE_NAMES = (
    "a successful manual `workflow.py complete` that leaves an active run whose remaining artifact stages are satisfied cascades to completed and announces the full chain",
    "a partial artifact stops the CLI-triggered cascade at the first unsatisfied stage and keeps the active advisory line",
    "a refused CLI mutation (ok=false) does not reconcile any other active run on disk",
    "malformed or non-ok CLI output does not reconcile and fails open with exit 0",
    "a successful CLI `block` keeps the run blocked while `resume` triggers the artifact cascade to completed",
    "a successful global-option invocation (`workflow.py --project-root DIR complete ...`) triggers the same cascade",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e538-cli-cascade-"))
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
    print("workflow_kernel_cli_reconcile_cascade_accuracy="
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
