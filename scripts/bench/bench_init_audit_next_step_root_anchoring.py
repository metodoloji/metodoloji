#!/usr/bin/env python3
"""bench_init_audit_next_step_root_anchoring — does init hand off a runnable audit command?

    python3 scripts/bench/bench_init_audit_next_step_root_anchoring.py --samples docs/experiments/E-464/raw/samples.jsonl
    python3 scripts/bench/bench_init_audit_next_step_root_anchoring.py --broken   # rule-7 control

Probes:
  1. skeleton.install returns an anchored audit command carrying the plugin script path and the resolved project root, with no bare slash command
  2. the skeleton CLI --install --json from another cwd with a relative spaced root prints the same anchored absolute command
  3. executing the printed audit command from another cwd audits the diagnosed drift root even when cwd and OPENHANDS_PROJECT_DIR name a healthy project
  4. executing the printed audit command rooted at a healthy project audits that project even when OPENHANDS_PROJECT_DIR names a drift project
  5. the printed audit command round-trips a root with spaces and an apostrophe and runs from another spaced cwd
  6. Hermes handle_init next_step is the same anchored shell command, not a bare slash/tool name
  7. check-plugin.sh rejects a missing or empty --project-root value quickly with exit 2
  8. repeated installs are byte-identical, status emits no command, no legacy slash wording remains, and the caller cwd stays empty

`--broken` monkeypatches skeleton.audit_command and hermes_tools._init_next_step
to return the pre-fix bare slash advice, restoring the non-runnable handoff.

The metric is `init_audit_next_step_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"
sys.path.insert(0, str(ROOT))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

import hermes_tools as hermes_mod  # noqa: E402

_spec = importlib.util.spec_from_file_location("skeleton", SKELETON)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

THRESHOLD = "init_audit_next_step_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "skeleton.install returns an anchored audit command carrying the plugin script path and the resolved project root, with no bare slash command",
    "the skeleton CLI --install --json from another cwd with a relative spaced root prints the same anchored absolute command",
    "executing the printed audit command from another cwd audits the diagnosed drift root even when cwd and OPENHANDS_PROJECT_DIR name a healthy project",
    "executing the printed audit command rooted at a healthy project audits that project even when OPENHANDS_PROJECT_DIR names a drift project",
    "the printed audit command round-trips a root with spaces and an apostrophe and runs from another spaced cwd",
    "Hermes handle_init next_step is the same anchored shell command, not a bare slash/tool name",
    "check-plugin.sh rejects a missing or empty --project-root value quickly with exit 2",
    "repeated installs are byte-identical, status emits no command, no legacy slash wording remains, and the caller cwd stays empty",
)

LEGACY = ("/metodoloji:audit", "/metodoloji-audit")
DRIFT = "record skeleton installed but .metodoloji/initialized is missing"
CONSISTENT = "init marker consistent with skeleton (marker present)"

_BROKEN = False
_ORIG_AUDIT = sk.audit_command
_ORIG_HERMES_NEXT = hermes_mod._init_next_step


def _env(extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    env.update(extra or {})
    return env


def _install_control(broken: bool) -> None:
    if broken:
        sk.audit_command = lambda project_root: "/metodoloji:audit (health check)"
        hermes_mod._init_next_step = (
            lambda summary, cwd: "/metodoloji-audit — verify the skeleton and the record chain.")
    else:
        sk.audit_command = _ORIG_AUDIT
        hermes_mod._init_next_step = _ORIG_HERMES_NEXT


def _anchored(command: str, root: pathlib.Path) -> bool:
    return (command.startswith(
                f"sh {shlex.quote(str(CHECK_PLUGIN))} --project-root ")
            and command.endswith(shlex.quote(str(root.resolve())))
            and not any(phrase in command for phrase in LEGACY))


def _run(command: str, cwd: pathlib.Path,
         extra_env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=180, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env(extra_env))


def _cli_main(argv: list[str], cwd: pathlib.Path) -> tuple[int, str, str]:
    old_cwd = os.getcwd()
    old_argv = sys.argv
    out, err = io.StringIO(), io.StringIO()
    try:
        os.chdir(cwd)
        sys.argv = ["skeleton.py", *argv]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sk.main()
        return rc, out.getvalue(), err.getvalue()
    finally:
        sys.argv = old_argv
        os.chdir(old_cwd)


def _make_pair(base: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    healthy = base / "healthy"
    drift = base / "drift"
    healthy.mkdir(parents=True)
    drift.mkdir(parents=True)
    sk.install(healthy)
    sk.install(drift)
    (drift / ".metodoloji" / "initialized").unlink()
    return healthy, drift


def _probe_install_command(root):
    project = root / "my workspace" / "project"
    project.mkdir(parents=True)
    result = sk.install(project)
    step = result.get("next_step", "")
    ok = (result.get("ok") is True and _anchored(step, project)
          and str(project.resolve()) in step
          and not any(phrase in step for phrase in LEGACY))
    return ok, f"step={step!r}"


def _probe_cli_relative_spaced_root(root):
    base = root / "my workspace"
    project = base / "project"
    project.mkdir(parents=True)
    caller = root / "elsewhere"
    caller.mkdir()
    rc, out, err = _cli_main(
        ["--install", "--json", "--project-root", "my workspace/project"], root)
    try:
        payload = json.loads(out)
    except ValueError:
        payload = {}
    step = payload.get("next_step", "")
    ok = (rc == 0 and not err and _anchored(step, project)
          and "--project-root my workspace/project" not in step
          and not any(phrase in step for phrase in LEGACY)
          and (project / ".metodoloji" / "initialized").is_file()
          and not list(caller.iterdir()))
    return ok, f"rc={rc} err={err!r} step={step!r}"


def _probe_target_over_env_and_cwd(root):
    healthy, drift = _make_pair(root)
    cwd = root / "elsewhere"
    cwd.mkdir()
    command = sk.audit_command(drift)
    if not _anchored(command, drift):
        return False, f"not anchored: {command!r}"
    proc = _run(command, cwd, {"OPENHANDS_PROJECT_DIR": str(healthy)})
    ok = (proc.returncode == 1 and DRIFT in proc.stdout
          and CONSISTENT not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} command={command!r} stdout_tail={proc.stdout[-500:]!r}"


def _probe_healthy_target_over_env_drift(root):
    healthy, drift = _make_pair(root)
    cwd = root / "elsewhere"
    cwd.mkdir()
    command = sk.audit_command(healthy)
    if not _anchored(command, healthy):
        return False, f"not anchored: {command!r}"
    proc = _run(command, cwd, {"OPENHANDS_PROJECT_DIR": str(drift)})
    ok = (CONSISTENT in proc.stdout and DRIFT not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} command={command!r} stdout_tail={proc.stdout[-500:]!r}"


def _probe_quoted_spaced_apostrophe_root(root):
    project = root / "it's my workspace" / "project"
    project.mkdir(parents=True)
    cwd = root / "other place"
    cwd.mkdir()
    sk.install(project)
    command = sk.audit_command(project)
    if not _anchored(command, project):
        return False, f"not anchored: {command!r}"
    proc = _run(command, cwd)
    ok = (CONSISTENT in proc.stdout and DRIFT not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} command={command!r} stdout_tail={proc.stdout[-400:]!r}"


def _probe_hermes_init_next_step(root):
    project = root / "project"
    project.mkdir(parents=True)
    payload = json.loads(hermes_mod.handle_init({"project_root": str(project)}))
    step = payload.get("next_step", "")
    expected = sk.install(project)["next_step"]
    ok = (payload.get("success") is True
          and _anchored(step, project)
          and step == expected
          and not any(phrase in step for phrase in LEGACY))
    return ok, f"payload={payload!r} expected={expected!r}"


def _probe_missing_project_root_arg(root):
    missing = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--project-root"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=_env())
    empty = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--project-root="],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=_env())
    ok = (missing.returncode == 2 and "requires a directory" in missing.stderr
          and empty.returncode == 2 and "requires a directory" in empty.stderr
          and not list(root.iterdir()))
    return ok, f"missing={missing.returncode}/{missing.stderr!r} empty={empty.returncode}/{empty.stderr!r}"


def _probe_invariants(root):
    project = root / "my workspace" / "project"
    project.mkdir(parents=True)
    cwd = root / "elsewhere"
    cwd.mkdir()
    first = sk.install(project)
    second = sk.install(project)
    state = sk.status(project)
    status_text = json.dumps(state, ensure_ascii=False)
    ok = (first.get("next_step") == second.get("next_step")
          and _anchored(first.get("next_step", ""), project)
          and "next_step" not in state
          and not any(phrase in status_text for phrase in LEGACY)
          and second.get("marker_written") is False
          and not list(cwd.iterdir()))
    return ok, (f"first={first.get('next_step')!r} second={second.get('next_step')!r} "
                f"marker_written={second.get('marker_written')!r}")


PROBES = (
    _probe_install_command,
    _probe_cli_relative_spaced_root,
    _probe_target_over_env_and_cwd,
    _probe_healthy_target_over_env_drift,
    _probe_quoted_spaced_apostrophe_root,
    _probe_hermes_init_next_step,
    _probe_missing_project_root_arg,
    _probe_invariants,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control(_BROKEN)
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="init-audit-next-"))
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
    print(f"init_audit_next_step_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
