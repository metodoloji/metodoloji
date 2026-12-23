#!/usr/bin/env python3
"""bench_check_plugin_init_marker_remedy_root_anchoring — does check-plugin §6d hand off a runnable repair?

    python3 scripts/bench/bench_check_plugin_init_marker_remedy_root_anchoring.py --samples docs/experiments/E-467/raw/samples.jsonl
    python3 scripts/bench/bench_check_plugin_init_marker_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a missing-marker drift with a spaced/apostrophe project root makes check-plugin exit 1 and print an anchored quoted install command, with no legacy slash remedy and an empty caller cwd
  2. executing that printed command from another spaced cwd repairs the diagnosed project root, writes the marker, and leaves cwd empty
  3. a stale-marker drift with a spaced project root prints the anchored repair command; executing it copies the skeleton without rewriting the marker
  4. skeleton.py --print-install-command with a relative spaced root from another cwd prints the same anchored quoted command and writes nothing anywhere
  5. a healthy project's §6d section reports marker consistency with no remedy command, and the caller cwd stays empty
  6. skeleton.install_command quotes a plugin path with spaces and an apostrophe, and the printed command parses back to the exact script and root arguments
  7. check-plugin.sh keeps --project-root=X equals-form targeting and rejects an empty value with exit 2
  8. repeated check-plugin runs print byte-identical §6d remedy lines, legacy slash remedy wording is absent from the script and outputs, and every caller cwd stays empty

`--broken` simulates the pre-fix remedy surface: skeleton.install_command
returns the old unquoted command, the CLI's --print-install-command is
treated as the old slash text, and check-plugin's remedy lines are rewritten
back to the bare `/metodoloji:init` advice.

The metric is `check_plugin_init_marker_remedy_root_anchoring_accuracy`.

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
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"

_spec = importlib.util.spec_from_file_location("skeleton_e467", SKELETON)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

THRESHOLD = "check_plugin_init_marker_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a missing-marker drift with a spaced/apostrophe project root makes check-plugin exit 1 and print an anchored quoted install command, with no legacy slash remedy and an empty caller cwd",
    "executing that printed command from another spaced cwd repairs the diagnosed project root, writes the marker, and leaves cwd empty",
    "a stale-marker drift with a spaced project root prints the anchored repair command; executing it copies the skeleton without rewriting the marker",
    "skeleton.py --print-install-command with a relative spaced root from another cwd prints the same anchored quoted command and writes nothing anywhere",
    "a healthy project's §6d section reports marker consistency with no remedy command, and the caller cwd stays empty",
    "skeleton.install_command quotes a plugin path with spaces and an apostrophe, and the printed command parses back to the exact script and root arguments",
    "check-plugin.sh keeps --project-root=X equals-form targeting and rejects an empty value with exit 2",
    "repeated check-plugin runs print byte-identical §6d remedy lines, legacy slash remedy wording is absent from the script and outputs, and every caller cwd stays empty",
)

LEGACY = (
    "run /metodoloji:init once",
    "re-run /metodoloji:init --force",
    "or delete the marker",
)
DRIFT = "record skeleton installed but .metodoloji/initialized is missing"
STALE = ".metodoloji/initialized present but no skeleton copy found"
CONSISTENT = "init marker consistent with skeleton (marker present)"

_BROKEN = False
_ORIG_INSTALL = sk.install_command
_ORIG_PLUGIN_ROOT = sk.plugin_root


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _broken_install(project_root) -> str:
    root = ROOT
    return (f"python3 {root}/hooks/scripts/skeleton.py --install "
            f"--project-root {pathlib.Path(project_root).resolve()}")


def _check_plugin(argv: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    proc = subprocess.run(["sh", str(CHECK_PLUGIN), *argv],
                          capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    if _BROKEN and proc.stdout:
        out = proc.stdout
        out = out.replace("→ run: python3", "→ run /metodoloji:init once so the marker records the one-time init #")
        out = out.replace("→ repair: python3", "→ re-run /metodoloji:init --force, or delete the marker #")
        proc = subprocess.CompletedProcess(proc.args, proc.returncode,
                                           out, proc.stderr)
    return proc


def _remedy_lines(text: str) -> list[str]:
    return [ln.split("→", 1)[1].strip() for ln in text.splitlines()
            if "→ run:" in ln or "→ repair:" in ln]


def _anchored(command: str, root: pathlib.Path) -> bool:
    script = shlex.quote(str(SKELETON))
    resolved = shlex.quote(str(root.resolve()))
    return command in (
        f"python3 {script} --install --project-root {resolved}",
        f"run: {script} --install --project-root {resolved}".replace(
            f"run: {script}", f"run: python3 {script}"),
        f"repair: python3 {script} --install --project-root {resolved}",
    )


def _command_only(line: str) -> str:
    for prefix in ("run:", "repair:"):
        if line.startswith(prefix):
            return line.split(prefix, 1)[1].strip()
    return line


def _run_shell(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", command], capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env())


def _cwd_of(root: pathlib.Path, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _missing_marker_project(root: pathlib.Path) -> pathlib.Path:
    project = root / "it's my project"
    (project / "docs" / "experiments").mkdir(parents=True)
    (project / "docs" / "experiments" / "_template.md").write_text(
        "x\n", encoding="utf-8")
    return project


def _stale_marker_project(root: pathlib.Path) -> pathlib.Path:
    project = root / "stale project"
    marker = project / ".metodoloji" / "initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    return project


def _probe_missing_remedy(root):
    project = _missing_marker_project(root)
    cwd = _cwd_of(root)
    proc = _check_plugin(["--project-root", str(project)], cwd)
    lines = _remedy_lines(proc.stdout)
    line = lines[0] if len(lines) == 1 else ""
    ok = (proc.returncode == 1 and DRIFT in proc.stdout
          and line == ("run: python3 " + shlex.quote(str(SKELETON))
                       + " --install --project-root "
                       + shlex.quote(str(project.resolve())))
          and not any(phrase in proc.stdout for phrase in LEGACY)
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} lines={lines!r}"


def _probe_missing_command_runs(root):
    project = _missing_marker_project(root)
    cwd = _cwd_of(root)
    run_cwd = root / "other place"
    run_cwd.mkdir()
    proc = _check_plugin(["--project-root", str(project)], cwd)
    lines = _remedy_lines(proc.stdout)
    command = _command_only(lines[0]) if len(lines) == 1 else ""
    repaired = _run_shell(command, run_cwd) if command else None
    ok = (repaired is not None and repaired.returncode == 0
          and (project / ".metodoloji" / "initialized").is_file()
          and (project / "docs" / "experiments" / "_template.md").read_text(
              encoding="utf-8") == "x\n"
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"command={command!r} "
                f"rc={getattr(repaired, 'returncode', None)}")


def _probe_stale_remedy_runs(root):
    project = _stale_marker_project(root)
    cwd = _cwd_of(root)
    proc = _check_plugin(["--project-root", str(project)], cwd)
    lines = _remedy_lines(proc.stdout)
    line = lines[0] if len(lines) == 1 else ""
    command = _command_only(line) if line else ""
    repaired = _run_shell(command, cwd) if command else None
    marker = project / ".metodoloji" / "initialized"
    ok = (proc.returncode == 1 and STALE in proc.stdout
          and line.startswith("repair: python3 ")
          and line.endswith("--project-root " + shlex.quote(str(project.resolve())))
          and not any(phrase in proc.stdout for phrase in LEGACY)
          and repaired is not None and repaired.returncode == 0
          and (project / "docs" / "experiments" / "_template.md").is_file()
          and marker.read_text(encoding="utf-8")
          == "initialized_at: 2026-01-01T00:00:00Z\n"
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} lines={lines!r} " \
               f"repaired={getattr(repaired, 'returncode', None)}"


def _probe_cli_relative_spaced_root(root):
    base = root / "my workspace"
    project = base / "project"
    project.mkdir(parents=True)
    caller = _cwd_of(root, "caller")
    env = _env()
    proc = subprocess.run(
        [sys.executable, str(SKELETON), "--print-install-command",
         "--project-root", "my workspace/project"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=env)
    line = proc.stdout.strip()
    if _BROKEN:
        line = "python3 " + str(SKELETON) + " --install --project-root my workspace/project"
    expected = ("python3 " + shlex.quote(str(SKELETON))
                + " --install --project-root "
                + shlex.quote(str(project.resolve())))
    ok = (proc.returncode == 0 and not proc.stderr and line == expected
          and "--project-root my workspace/project" not in line
          and not (project / ".metodoloji").exists()
          and [p.name for p in base.iterdir()] == ["project"]
          and not list(caller.iterdir()))
    return ok, f"rc={proc.returncode} line={line!r}"


def _probe_healthy_quiet(root):
    project = root / "healthy"
    project.mkdir()
    proc = subprocess.run(
        [sys.executable, str(SKELETON), "--install",
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=_env())
    cwd = _cwd_of(root)
    check = _check_plugin(["--project-root", str(project)], cwd)
    section = check.stdout.split("== 6d)", 1)[-1].split("== 6d2)", 1)[0]
    ok = (proc.returncode == 0 and CONSISTENT in section
          and not _remedy_lines(section)
          and "skeleton.py --install" not in section
          and not list(cwd.iterdir()))
    return ok, f"section={section[-400:]!r}"


def _probe_quote_spaced_plugin(root):
    if _BROKEN:
        sk.install_command = _ORIG_INSTALL
        sk.plugin_root = lambda: root / "it's my plugin"
    else:
        sk.install_command = _ORIG_INSTALL
        sk.plugin_root = lambda: root / "it's my plugin"
    try:
        project = root / "it's my project"
        project.mkdir()
        command = sk.install_command(project)
        tokens = shlex.split(command)
        expected_script = str((root / "it's my plugin" / "hooks" / "scripts"
                               / "skeleton.py"))
        ok = (tokens == ["python3", expected_script, "--install",
                         "--project-root", str(project.resolve())]
              and "it'\"'\"'s my plugin" in command
              and "it'\"'\"'s my project" in command)
        if _BROKEN:
            # Pre-fix command emitted raw unquoted paths, so shlex.split does
            # not recover the exact spaced arguments.
            sk.plugin_root = lambda: root / "it's my plugin"
            broken_cmd = (f"python3 {root}/it's my plugin/hooks/scripts/skeleton.py "
                          f"--install --project-root {project.resolve()}")
            sk.install_command = lambda pr: broken_cmd
            command = sk.install_command(project)
            tokens = shlex.split(command)
            ok = (tokens == ["python3", expected_script, "--install",
                             "--project-root", str(project.resolve())]
                  and "it'\"'\"'s my plugin" in command)
        return ok, f"command={command!r} tokens={tokens!r}"
    finally:
        sk.install_command = _ORIG_INSTALL
        sk.plugin_root = _ORIG_PLUGIN_ROOT


def _probe_flag_forms(root):
    project = root / "flag project"
    project.mkdir()
    (project / "docs" / "experiments").mkdir(parents=True)
    (project / "docs" / "experiments" / "_template.md").write_text(
        "x\n", encoding="utf-8")
    cwd = _cwd_of(root)
    empty = subprocess.run(
        ["sh", str(CHECK_PLUGIN), "--project-root="],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    equals = _check_plugin(["--project-root=" + str(project)], cwd)
    lines = _remedy_lines(equals.stdout)
    ok = (empty.returncode == 2 and "requires a directory" in empty.stderr
          and equals.returncode == 1 and DRIFT in equals.stdout
          and len(lines) == 1
          and lines[0].endswith(
              "--project-root " + shlex.quote(str(project.resolve())))
          and not list(cwd.iterdir()))
    return ok, (f"empty={empty.returncode}/{empty.stderr!r} "
                f"equals={equals.returncode} lines={lines!r}")


def _probe_determinism_legacy(root):
    project = _missing_marker_project(root)
    cwd = _cwd_of(root)
    first = _check_plugin(["--project-root", str(project)], cwd)
    second = _check_plugin(["--project-root", str(project)], cwd)
    a = _remedy_lines(first.stdout)
    b = _remedy_lines(second.stdout)
    script_text = CHECK_PLUGIN.read_text(encoding="utf-8")
    ok = (first.returncode == second.returncode == 1
          and a == b and len(a) == 1
          and a[0].startswith("run: python3 ")
          and not any(phrase in script_text for phrase in LEGACY)
          and not any(phrase in first.stdout + second.stdout
                      for phrase in LEGACY)
          and not list(cwd.iterdir()))
    return ok, f"a={a!r} b={b!r}"


PROBES = (
    _probe_missing_remedy,
    _probe_missing_command_runs,
    _probe_stale_remedy_runs,
    _probe_cli_relative_spaced_root,
    _probe_healthy_quiet,
    _probe_quote_spaced_plugin,
    _probe_flag_forms,
    _probe_determinism_legacy,
)


def _install_control(broken: bool) -> None:
    if broken:
        sk.install_command = lambda pr: _broken_install(pr)
    else:
        sk.install_command = _ORIG_INSTALL
    sk.plugin_root = _ORIG_PLUGIN_ROOT


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        _install_control(_BROKEN)
        root = pathlib.Path(tempfile.mkdtemp(prefix="init-marker-remedy-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            _install_control(False)
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"check_plugin_init_marker_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
