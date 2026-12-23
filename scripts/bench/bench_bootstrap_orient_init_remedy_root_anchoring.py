#!/usr/bin/env python3
"""bench_bootstrap_orient_init_remedy_root_anchoring — do SessionStart/orient hints quote runnable roots?

    python3 scripts/bench/bench_bootstrap_orient_init_remedy_root_anchoring.py --samples docs/experiments/E-469/raw/samples.jsonl
    python3 scripts/bench/bench_bootstrap_orient_init_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a fresh-project bootstrap hint names the quoted anchored skeleton install command, carries no slash-only remedy, and executing it from another spaced cwd installs the spaced/apostrophe project
  2. a broken-init bootstrap hint names the quoted anchored repair command, repairs the marker without overwriting an existing template, is idempotent, and leaves the caller cwd empty
  3. a marker-present bootstrap hint is command-free and slash-free, while a key-missing hint names the quoted anchored init-secret command that creates the gate key in an isolated HOME from elsewhere
  4. skeleton --status with a spaced/apostrophe root prints the quoted anchored install command, with no raw unquoted root, and executing it from elsewhere installs that project
  5. orient build's fresh-install next step prints the quoted anchored skeleton command and repairs the spaced/apostrophe project from another spaced cwd
  6. orient's human digest skeleton line prints the quoted anchored skeleton command and repairs the spaced/apostrophe project from another spaced cwd
  7. orient board, hand-off peek, and Jev next-step commands quote the spaced/apostrophe root and plugin path; board and peek commands execute against the diagnosed project from elsewhere
  8. repeated bootstrap, skeleton-status, and orient outputs are byte-identical, legacy slash/raw wording is absent from sources and outputs, commands match the canonical quoted owners, and every caller cwd stays empty

`--broken` simulates the pre-fix surfaces: bootstrap context strings are
rewritten back to the bare `/metodoloji:init` advice and raw key command,
skeleton --status and orient outputs go back to unquoted paths, and orient's
command helpers return unquoted commands.

The metric is `bootstrap_orient_init_remedy_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "hooks" / "scripts" / "bootstrap.sh"
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
ORIENT = ROOT / "hooks" / "scripts" / "orient.py"
JEV = ROOT / "hooks" / "scripts" / "jev.py"
GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
BLACKBOARD = ROOT / "hooks" / "scripts" / "blackboard.py"

THRESHOLD = "bootstrap_orient_init_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a fresh-project bootstrap hint names the quoted anchored skeleton install command, carries no slash-only remedy, and executing it from another spaced cwd installs the spaced/apostrophe project",
    "a broken-init bootstrap hint names the quoted anchored repair command, repairs the marker without overwriting an existing template, is idempotent, and leaves the caller cwd empty",
    "a marker-present bootstrap hint is command-free and slash-free, while a key-missing hint names the quoted anchored init-secret command that creates the gate key in an isolated HOME from elsewhere",
    "skeleton --status with a spaced/apostrophe root prints the quoted anchored install command, with no raw unquoted root, and executing it from elsewhere installs that project",
    "orient build's fresh-install next step prints the quoted anchored skeleton command and repairs the spaced/apostrophe project from another spaced cwd",
    "orient's human digest skeleton line prints the quoted anchored skeleton command and repairs the spaced/apostrophe project from another spaced cwd",
    "orient board, hand-off peek, and Jev next-step commands quote the spaced/apostrophe root and plugin path; board and peek commands execute against the diagnosed project from elsewhere",
    "repeated bootstrap, skeleton-status, and orient outputs are byte-identical, legacy slash/raw wording is absent from sources and outputs, commands match the canonical quoted owners, and every caller cwd stays empty",
)

LEGACY_BOOT = (
    "run /metodoloji:init once",
    "do NOT re-run /metodoloji:init",
    "python $SYNCED/skills/research-experiment/scripts/run_experiment.py --init-secret",
)

_BROKEN = False
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
_SPEC = importlib.util.spec_from_file_location("orient_e469", ORIENT)
orient = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(orient)
_ORIG_INSTALL = orient._skeleton.install_command
_ORIG_BOARD = orient._board_cmd
_ORIG_SCRIPT = orient._plugin_script_cmd


def _env(home: pathlib.Path | None = None,
         project: pathlib.Path | None = None,
         extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    env.update(extra or {})
    return env


def _install_cmd(project: pathlib.Path) -> str:
    return ("python3 " + shlex.quote(str(SKELETON))
            + " --install --project-root "
            + shlex.quote(str(project.resolve())))


def _old_install_cmd(project: pathlib.Path) -> str:
    return (f"python3 {SKELETON} --install --project-root "
            f"{project.resolve()}")


def _old_board_cmd(project_root, *args: str) -> str:
    tail = " ".join(str(a) for a in args)
    return (f"python3 {BLACKBOARD} {tail} --project-root {project_root}")


def _old_script_cmd(script: str, *args: str) -> str:
    return "python3 " + " ".join([str(ROOT / script), *[str(a) for a in args]])


def _cwd(root: pathlib.Path, name: str = "other place") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_command(command: str, cwd: pathlib.Path,
                 env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env or _env())


def _installed(project: pathlib.Path) -> bool:
    return ((project / "docs" / "experiments" / "_template.md").is_file()
            and (project / ".metodoloji" / "initialized").is_file())


def _bootstrap(project: pathlib.Path, home: pathlib.Path,
               cwd: pathlib.Path) -> str:
    proc = subprocess.run(
        ["bash", str(BOOTSTRAP)], capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=home, project=project))
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    ctx = json.loads(lines[-1])["additionalContext"] if lines else ""
    if _BROKEN:
        if "Record skeleton not installed — run: " in ctx:
            ctx = re.sub(
                r"Record skeleton not installed — run: .*? METODOLOJI session started",
                "Record skeleton not installed — run /metodoloji:init once (no slash "
                "commands in this harness? run: python3 \\\"$SYNCED/hooks/scripts/"
                "skeleton.py\\\" --install --project-root \\\"$WS\\\"). "
                "METODOLOJI session started", ctx, count=1)
        if "marker is MISSING (broken init) — repair once: " in ctx:
            ctx = re.sub(
                r"marker is MISSING \(broken init\) — repair once: .*? METODOLOJI session started",
                "marker is MISSING (broken init) — repair once: python3 "
                "\\\"$SYNCED/hooks/scripts/skeleton.py\\\" --install --project-root "
                "\\\"$WS\\\" (idempotent: copies nothing new, only writes the marker). "
                "METODOLOJI session started", ctx, count=1)
        ctx = ctx.replace("do NOT re-run init.", "do NOT re-run /metodoloji:init.")
        if "gate key: MISSING — " in ctx:
            ctx = ctx.replace(
                "gate key: MISSING — python3 " + shlex.quote(str(GATE))
                + " --init-secret",
                "gate key: MISSING — python $SYNCED/skills/research-experiment/"
                "scripts/run_experiment.py --init-secret", 1)
    return ctx


def _orient_build(project: pathlib.Path) -> dict:
    if _BROKEN:
        orient._skeleton.install_command = lambda pr: _old_install_cmd(pathlib.Path(pr))
        orient._board_cmd = _old_board_cmd
        orient._plugin_script_cmd = _old_script_cmd
    else:
        orient._skeleton.install_command = _ORIG_INSTALL
        orient._board_cmd = _ORIG_BOARD
        orient._plugin_script_cmd = _ORIG_SCRIPT
    try:
        return orient.build(project)
    finally:
        orient._skeleton.install_command = _ORIG_INSTALL
        orient._board_cmd = _ORIG_BOARD
        orient._plugin_script_cmd = _ORIG_SCRIPT


def _section(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0] if start in text else ""


def _bootstrap_install_command(ctx: str) -> str:
    marker = "Record skeleton not installed — run: "
    if marker not in ctx:
        return ""
    tail = ctx.split(marker, 1)[1]
    return tail.split(" METODOLOJI session started", 1)[0].strip()


def _bootstrap_repair_command(ctx: str) -> str:
    marker = "marker is MISSING (broken init) — repair once: "
    if marker not in ctx:
        return ""
    return ctx.split(marker, 1)[1].split(" (idempotent", 1)[0].strip()


def _bootstrap_key_command(ctx: str) -> str:
    marker = "gate key: MISSING — "
    if marker not in ctx:
        return ""
    return ctx.split(marker, 1)[1].split(". Record skeleton", 1)[0].strip()


def _probe_bootstrap_fresh(root):
    project = root / "it's my project"
    project.mkdir()
    home = root / "home"
    home.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    ctx = _bootstrap(project, home, cwd)
    command = _bootstrap_install_command(ctx)
    repaired = _run_command(command, run_cwd) if command else None
    ok = (command == _install_cmd(project)
          and "Record skeleton not installed" in ctx
          and not any(phrase in ctx for phrase in LEGACY_BOOT)
          and repaired is not None and repaired.returncode == 0
          and _installed(project)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(repaired, 'returncode', None)}"


def _probe_bootstrap_broken(root):
    project = root / "broken it's project"
    template = project / "docs" / "development" / "_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    home = root / "home"
    home.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    ctx = _bootstrap(project, home, cwd)
    command = _bootstrap_repair_command(ctx)
    first = _run_command(command, run_cwd) if command else None
    second = _run_command(command, run_cwd) if command else None
    marker = project / ".metodoloji" / "initialized"
    ok = (command == _install_cmd(project)
          and "broken init" in ctx and "idempotent" in ctx
          and not any(phrase in ctx for phrase in LEGACY_BOOT)
          and first is not None and first.returncode == 0
          and second is not None and second.returncode == 0
          and marker.is_file()
          and template.read_text(encoding="utf-8") == "keep me\n"
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(first, 'returncode', None)}"


def _probe_bootstrap_marker_and_key(root):
    project = root / "marker project"
    marker = project / ".metodoloji" / "initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    home = root / "home"
    home.mkdir()
    cwd = _cwd(root, "caller place")
    ctx = _bootstrap(project, home, cwd)
    present_ok = ("already installed" in ctx and "do NOT re-run init" in ctx
                  and "/metodoloji:init" not in ctx
                  and " --install" not in ctx)

    key_project = root / "key it's project"
    key_project.mkdir()
    home_file = root / "home file"
    home_file.write_text("not a directory\n", encoding="utf-8")
    cwd2 = _cwd(root, "caller key place")
    ctx2 = _bootstrap(key_project, home_file, cwd2)
    command = _bootstrap_key_command(ctx2)
    expected = ("python3 " + shlex.quote(str(GATE)) + " --init-secret")
    isolated = root / "isolated home"
    isolated.mkdir()
    run_cwd = _cwd(root, "run key place")
    created = (_run_command(command, run_cwd, _env(home=isolated))
               if command else None)
    key_file = isolated / ".metodoloji" / "gate-key"
    ok = (present_ok and command == expected
          and not any(phrase in ctx2 for phrase in LEGACY_BOOT)
          and created is not None and created.returncode == 0
          and key_file.is_file()
          and not list(cwd.iterdir()) and not list(cwd2.iterdir())
          and not list(run_cwd.iterdir()))
    return ok, f"present_ok={present_ok} command={command!r} expected={expected!r}"


def _probe_skeleton_status(root):
    project = root / "skeleton it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    proc = subprocess.run(
        [sys.executable, str(SKELETON), "--status",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    line = next((ln for ln in proc.stdout.splitlines()
                 if "install once:" in ln), "")
    command = line.split("install once:", 1)[1].strip() if line else ""
    if _BROKEN and command:
        command = _old_install_cmd(project)
    repaired = _run_command(command, run_cwd) if command else None
    ok = (proc.returncode == 0 and command == _install_cmd(project)
          and f"--project-root {project}" not in proc.stdout
          and repaired is not None and repaired.returncode == 0
          and _installed(project)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(repaired, 'returncode', None)}"


def _probe_orient_build(root):
    project = root / "orient it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    digest = _orient_build(project)
    steps = [s for s in digest["next_steps"]
             if s.startswith("record skeleton not installed — run: ")]
    command = (steps[0].split(" — run: ", 1)[1].strip()
               if len(steps) == 1 else "")
    repaired = _run_command(command, run_cwd) if command else None
    ok = (command == _install_cmd(project)
          and repaired is not None and repaired.returncode == 0
          and _installed(project)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(repaired, 'returncode', None)}"


def _probe_orient_cli(root):
    project = root / "cli it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    proc = subprocess.run(
        [sys.executable, str(ORIENT), "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    line = next((ln for ln in proc.stdout.splitlines()
                 if "skeleton" in ln and " — run: " in ln), "")
    command = line.split(" — run: ", 1)[1].strip() if line else ""
    if _BROKEN and command:
        command = _old_install_cmd(project)
    repaired = _run_command(command, run_cwd) if command else None
    ok = (proc.returncode == 0 and command == _install_cmd(project)
          and f"--project-root {project}" not in proc.stdout
          and repaired is not None and repaired.returncode == 0
          and _installed(project)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(repaired, 'returncode', None)}"


def _probe_orient_board_handoff_jev(root):
    project = root / "board it's project"
    project.mkdir()
    bb = orient._engine()
    if bb is None:
        return False, "blackboard engine unavailable"
    bb.write_key(str(project), "status", "complete", type_="state")
    bb.write_key(str(project), "ux.mailjs", "discovery started", type_="state")
    bb.set_hot(str(project), "ux.mailjs")
    bb.post_handoff(str(project), "ux", "prd.mailjs", "PRD final")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    digest = _orient_build(project)
    hits = [s for s in digest["next_steps"]
            if "board focus says 'complete'" in s]
    commands = re.findall(r"`([^`]+)`", hits[0]) if len(hits) == 1 else []
    command = commands[0] if len(commands) == 1 else ""
    expected = ("python3 " + shlex.quote(str(BLACKBOARD))
                + " write --key status --value in-progress --type state"
                + " --project-root " + shlex.quote(str(project.resolve())))
    board_run = _run_command(command, run_cwd) if command else None
    entry = bb.read_board(str(project))["keys"].get("status") or {}
    peek = ((digest.get("handoffs") or {}).get("waiting") or {}).get(
        "ux", {}).get("peek", "")
    expected_peek = ("python3 " + shlex.quote(str(BLACKBOARD))
                     + " handoffs --skill ux --project-root "
                     + shlex.quote(str(project.resolve())))
    peek_run = _run_command(peek, run_cwd) if peek else None

    jev_project = root / "jev it's project"
    (jev_project / "docs").mkdir(parents=True)
    (jev_project / "docs" / "config.toml").write_text(
        '[core]\nproject_name = "p"\n'
        '[jev]\nenabled = true\negress = "redacted"\n'
        'surfaces = ["record-preflight"]\n', encoding="utf-8")
    jev_digest = _orient_build(jev_project)
    jev_steps = [s for s in jev_digest["next_steps"]
                 if s.startswith("Jev is enabled")]
    jev_cmd = (jev_steps[0].split(" — run: ", 1)[1].strip()
               if len(jev_steps) == 1 else "")
    expected_jev = ("python3 " + shlex.quote(str(JEV))
                    + " status --project-root "
                    + shlex.quote(str(jev_project.resolve())))
    ok = (command == expected
          and board_run is not None and board_run.returncode == 0
          and entry.get("value") == "in-progress"
          and entry.get("type") == "state"
          and peek == expected_peek
          and peek_run is not None and peek_run.returncode == 0
          and "handoffs" in peek_run.stdout
          and not (run_cwd / ".metodoloji").exists()
          and jev_cmd == expected_jev
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"board={command!r} peek={peek!r} jev={jev_cmd!r} "
                f"board_rc={getattr(board_run, 'returncode', None)} "
                f"peek_rc={getattr(peek_run, 'returncode', None)}")


def _probe_determinism_legacy(root):
    project = root / "determinism it's project"
    project.mkdir()
    home = root / "home"
    home.mkdir()
    cwd = _cwd(root, "caller place")
    first = _bootstrap(project, home, cwd)
    second = _bootstrap(project, home, cwd)
    command = _bootstrap_install_command(first)
    status_a = subprocess.run(
        [sys.executable, str(SKELETON), "--status",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    status_b = subprocess.run(
        [sys.executable, str(SKELETON), "--status",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    digest_a = _orient_build(project)
    digest_b = _orient_build(project)
    boot_text = BOOTSTRAP.read_text(encoding="utf-8")
    orient_text = ORIENT.read_text(encoding="utf-8")
    skeleton_text = SKELETON.read_text(encoding="utf-8")
    legacy_sources = (
        any(phrase in boot_text for phrase in LEGACY_BOOT)
        or "python3 {_PLUGIN_ROOT}/hooks/scripts/blackboard.py" in orient_text
        or "python3 {_PLUGIN_ROOT}/hooks/scripts/jev.py" in orient_text
        or "install once: python3 \"\n              f\"{state['plugin_root']}/hooks/scripts/skeleton.py"
        in skeleton_text
    )
    legacy_output = (any(phrase in first + second for phrase in LEGACY_BOOT)
                     or "/metodoloji:init" in first + second
                     or f"--project-root {project}" in status_a.stdout)
    ok = (first == second
          and command == _install_cmd(project)
          and status_a.returncode == status_b.returncode == 0
          and status_a.stdout == status_b.stdout
          and digest_a["next_steps"] == digest_b["next_steps"]
          and not legacy_sources and not legacy_output
          and not list(cwd.iterdir()))
    return ok, (f"boot_equal={first == second} command={command!r} "
                f"status_equal={status_a.stdout == status_b.stdout} "
                f"legacy_sources={legacy_sources} legacy_output={legacy_output}")


PROBES = (
    _probe_bootstrap_fresh,
    _probe_bootstrap_broken,
    _probe_bootstrap_marker_and_key,
    _probe_skeleton_status,
    _probe_orient_build,
    _probe_orient_cli,
    _probe_orient_board_handoff_jev,
    _probe_determinism_legacy,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="bootstrap-orient-init-"))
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
    print(f"bootstrap_orient_init_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
