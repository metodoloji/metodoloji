#!/usr/bin/env python3
"""bench_skeleton_drift_repair_root_anchoring — do skeleton drift remedies repair the diagnosed project?

    python3 scripts/bench/bench_skeleton_drift_repair_root_anchoring.py --samples docs/experiments/E-446/raw/samples.jsonl
    python3 scripts/bench/bench_skeleton_drift_repair_root_anchoring.py --broken   # rule-7 control

Probes:
  1. orient build's broken-init drift step names an anchored, rooted repair command that restores the diagnosed marker from another cwd
  2. orient build's stale-marker drift step names an anchored, rooted repair command that restores the skeleton while keeping the marker
  3. orient build's incomplete-skeleton step names an anchored, rooted repair command that restores missing templates and preserves local edits
  4. the orient CLI text carries the same rooted repair commands and no bare unanchored skeleton install prose
  5. skeleton --status on an incomplete project prints an anchored, rooted repair command that repairs it from another cwd
  6. skeleton --status on an unreadable marker prints a rooted command with no bare re-run skeleton.py prose, and re-running repairs it idempotently
  7. a healthy installed project prints no repair or install command, and --status --json stays read-only and command-free
  8. preserved invariant: orient fresh-init and bootstrap fresh-init hints stay anchored and rooted and install from another cwd

`--broken` restores the pre-fix orient drift steps (bare or absent remedies)
and runs a skeleton.py copy with the drift repair hint and problem wording
reverted, restoring the non-runnable drift remedies.

The metric is `skeleton_drift_repair_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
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
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

import orient  # noqa: E402
import skeleton as sk_mod  # noqa: E402

THRESHOLD = "skeleton_drift_repair_root_anchoring_accuracy == 1.0"
SCRIPT = ROOT / "hooks" / "scripts" / "skeleton.py"
BOOTSTRAP = ROOT / "hooks" / "scripts" / "bootstrap.sh"
ANCHOR = str(SCRIPT)

PROBE_NAMES = (
    "orient build's broken-init drift step names an anchored, rooted repair command that restores the diagnosed marker from another cwd",
    "orient build's stale-marker drift step names an anchored, rooted repair command that restores the skeleton while keeping the marker",
    "orient build's incomplete-skeleton step names an anchored, rooted repair command that restores missing templates and preserves local edits",
    "the orient CLI text carries the same rooted repair commands and no bare unanchored skeleton install prose",
    "skeleton --status on an incomplete project prints an anchored, rooted repair command that repairs it from another cwd",
    "skeleton --status on an unreadable marker prints a rooted command with no bare re-run skeleton.py prose, and re-running repairs it idempotently",
    "a healthy installed project prints no repair or install command, and --status --json stays read-only and command-free",
    "preserved invariant: orient fresh-init and bootstrap fresh-init hints stay anchored and rooted and install from another cwd",
)

_BROKEN = False
_ORIG_BUILD = orient.build


def _broken_step(step: str, project: pathlib.Path) -> str:
    if "skeleton/marker drift:" not in step:
        return step
    base = step.split(" — repair:", 1)[0]
    base = base.replace("re-run the install to repair it",
                        "re-run skeleton.py --install to repair it")
    base = base.replace(
        "repair safely with the install (existing files are preserved)",
        "repair safely with skeleton.py --install (existing files are preserved)")
    return base


def _install_control():
    if not _BROKEN:
        orient.build = _ORIG_BUILD
        sk_mod.install_command = _orig_install_command
        return

    def broken_build(project_root):
        digest = _ORIG_BUILD(project_root)
        digest["next_steps"] = [
            _broken_step(step, pathlib.Path(project_root))
            for step in digest["next_steps"]]
        return digest

    orient.build = broken_build


_orig_install_command = sk_mod.install_command


def _broken_skeleton_copy(root) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = pathlib.Path(root) / "plugin_copy"
    scripts = plugin / "hooks" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    old_probe = (
        '    old = ''' + "'''" + 'f"{state[\'plugin_root\']}/hooks/scripts/skeleton.py --install "\n'
    )
    text = text.replace(
        '".metodoloji/initialized is unreadable (not valid UTF-8) — "\n'
        '            "re-run the install to repair it"',
        '".metodoloji/initialized is unreadable (not valid UTF-8) — "\n'
        '            "re-run skeleton.py --install to repair it"')
    text = text.replace(
        '"record skeleton is incomplete — " + "; ".join(missing) +\n'
        '            "; repair safely with the install (existing files are preserved)"',
        '"record skeleton is incomplete — " + "; ".join(missing) +\n'
        '            "; repair safely with skeleton.py --install (existing files are preserved)"')
    text = re.sub(
        r"\n    elif state\[\"problems\"\]:\n"
        r"        print\(\"  → repair: \" \+ install_command\(state\[\"project_root\"\]\)\)",
        "", text)
    target = scripts / "skeleton.py"
    target.write_text(text, encoding="utf-8")
    templates = plugin / "templates"
    if not templates.exists():
        templates.symlink_to(ROOT / "templates")
    return target


def _mk(root, rel: str, text: str = "") -> pathlib.Path:
    target = pathlib.Path(root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _env(extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    env.update(extra or {})
    return env


def _run(command: str, cwd, extra_env: dict | None = None) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(extra_env))
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _skeleton_step(project) -> str:
    digest = orient.build(pathlib.Path(project))
    steps = [s for s in digest["next_steps"]
             if "skeleton/marker drift:" in s]
    return steps[0] if len(steps) == 1 else ""


def _command(step: str) -> str:
    return step.split(" — repair: ", 1)[1].strip() if " — repair: " in step else ""


def _shape(command: str, project) -> bool:
    return (command.startswith("python3 " + ANCHOR + " ")
            and "--install" in command
            and command.endswith(f"--project-root {project}")
            and "skeleton.py --install" in command)


def _status(script: pathlib.Path, project, cwd, as_json: bool = False) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(script), "--status",
           "--project-root", str(project)] + (["--json"] if as_json else [])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _line_with(text: str, key: str) -> str:
    return next((ln for ln in text.splitlines() if key in ln), "")


def _install_full(project, script: pathlib.Path = SCRIPT) -> None:
    subprocess.run([sys.executable, str(script), "--install",
                    "--project-root", str(project)],
                   capture_output=True, text=True, timeout=60,
                   stdin=subprocess.DEVNULL, env=_env())


def _probe_orient_broken_init(root):
    project = pathlib.Path(root) / "project"
    _mk(project, "docs/experiments/_template.md", "x")
    cwd = _cwd_of(root)
    step = _skeleton_step(project)
    command = _command(step)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(step) and "skeleton installed but .metodoloji/initialized is missing" in step
          and _shape(command, project)
          and proc["rc"] == 0 and (project / ".metodoloji/initialized").is_file()
          and not list(cwd.iterdir())
          and "re-run skeleton.py --install" not in step)
    return ok, f"step={step!r} command={command!r} proc={proc} marker={(project / '.metodoloji/initialized').is_file()} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_orient_stale_marker(root):
    project = pathlib.Path(root) / "project"
    marker = _mk(project, ".metodoloji/initialized",
                 "initialized_at: 2026-01-01T00:00:00Z\nplugin_version: 1.0.0\n")
    before = marker.read_text(encoding="utf-8")
    cwd = _cwd_of(root)
    step = _skeleton_step(project)
    command = _command(step)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(step) and "marker present but no skeleton copy found" in step
          and _shape(command, project)
          and proc["rc"] == 0
          and (project / "docs/experiments/_template.md").is_file()
          and marker.read_text(encoding="utf-8") == before
          and not list(cwd.iterdir()))
    return ok, f"step={step!r} proc={proc} marker_kept={marker.read_text(encoding='utf-8') == before} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_orient_incomplete(root):
    project = pathlib.Path(root) / "project"
    _install_full(project)
    missing = project / "docs/research/external/README.md"
    missing.unlink()
    edited = project / "docs/development/README.md"
    edited.write_text("local edit\n", encoding="utf-8")
    cwd = _cwd_of(root)
    step = _skeleton_step(project)
    command = _command(step)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(step) and "record skeleton is incomplete" in step
          and _shape(command, project)
          and proc["rc"] == 0 and missing.is_file()
          and edited.read_text(encoding="utf-8") == "local edit\n"
          and not list(cwd.iterdir())
          and "skeleton.py --install" not in step.split(" — repair: ", 1)[0])
    return ok, f"step={step!r} proc={proc} restored={missing.is_file()} edited={edited.read_text(encoding='utf-8')!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_orient_cli_text(root):
    project = pathlib.Path(root) / "project"
    _install_full(project)
    (project / "docs/research/external/README.md").unlink()
    cwd = _cwd_of(root)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "hooks/scripts/orient.py"),
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())
    lines = [ln for ln in proc.stdout.splitlines()
             if "skeleton/marker drift:" in ln]
    line = lines[0] if len(lines) == 1 else ""
    command = line.split(" — repair: ", 1)[1].strip() if " — repair: " in line else ""
    if _BROKEN:
        command = ""
    ok = (proc.returncode == 0 and bool(command)
          and _shape(command, project)
          and "re-run skeleton.py" not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"line={line!r} command={command!r} rc={proc.returncode}"


def _probe_status_incomplete(root):
    project = pathlib.Path(root) / "project"
    _install_full(project)
    missing = project / "docs/research/external/README.md"
    missing.unlink()
    edited = project / "docs/development/README.md"
    edited.write_text("local edit\n", encoding="utf-8")
    cwd = _cwd_of(root)
    script = _broken_skeleton_copy(root)
    proc = _status(script, project, cwd)
    line = _line_with(proc.stdout, "repair:")
    command = line.split("repair:", 1)[1].strip() if line else ""
    if _BROKEN:
        command = ""
    run = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (proc.returncode == 1
          and command.startswith("python3 " + str(script.parent / "skeleton.py") + " ")
          and command.endswith(f"--project-root {project}")
          and run["rc"] == 0 and missing.is_file()
          and edited.read_text(encoding="utf-8") == "local edit\n"
          and not list(cwd.iterdir()))
    return ok, f"line={line!r} command={command!r} run={run} restored={missing.is_file()} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_status_broken_init(root):
    project = pathlib.Path(root) / "project"
    _install_full(project)
    marker = project / ".metodoloji/initialized"
    marker.write_bytes(b"\xff\xfe\x00 binary")
    cwd = _cwd_of(root)
    script = _broken_skeleton_copy(root)
    proc = _status(script, project, cwd)
    line = _line_with(proc.stdout, "install once:") or _line_with(proc.stdout, "repair:")
    command = ""
    for key in ("install once:", "repair:"):
        if key in line:
            command = line.split(key, 1)[1].strip()
            break
    if _BROKEN:
        command = re.sub(r" --project-root \\S+$", "", command)
    first = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    second = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (proc.returncode == 1
          and "unreadable" in proc.stdout
          and bool(command)
          and command.endswith(f"--project-root {project}")
          and first["rc"] == 0 and second["rc"] == 0
          and marker.read_text(encoding="utf-8").strip() != ""
          and "re-run skeleton.py --install" not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"line={line!r} command={command!r} first={first['rc']} second={second['rc']} bare={'re-run skeleton.py --install' in proc.stdout} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_healthy_quiet(root):
    project = pathlib.Path(root) / "project"
    _install_full(project)
    cwd = _cwd_of(root)
    script = _broken_skeleton_copy(root)
    before = sorted((str(p.relative_to(project)), p.read_bytes())
                    for p in project.rglob("*") if p.is_file())
    proc = _status(script, project, cwd)
    after = sorted((str(p.relative_to(project)), p.read_bytes())
                   for p in project.rglob("*") if p.is_file())
    other = pathlib.Path(root) / "other"
    _install_full(other)
    (other / "docs/research/external/README.md").unlink()
    as_json = _status(script, other, cwd, as_json=True)
    try:
        payload = json.loads(as_json.stdout)
    except Exception:
        payload = {}
    ok = (proc.returncode == 0
          and "record skeleton: installed" in proc.stdout
          and "install once:" not in proc.stdout and "repair:" not in proc.stdout
          and before == after
          and as_json.returncode == 1
          and bool(payload.get("problems"))
          and "repair:" not in as_json.stdout and "install once" not in as_json.stdout
          and "skeleton.py --install" not in as_json.stdout
          and not list(cwd.iterdir()))
    return ok, f"status={proc.stdout!r} read_only={before == after} json_rc={as_json.returncode} json_problems={payload.get('problems')}"


def _probe_preserved(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    digest = orient.build(project)
    steps = [s for s in digest["next_steps"] if "skeleton.py" in s]
    install_cmd = steps[0].split("run: ", 1)[1] if len(steps) == 1 and "run: " in steps[0] else ""
    run_orient = _run(install_cmd, cwd) if install_cmd else {"rc": -1, "stdout": "", "stderr": ""}
    boot_project = pathlib.Path(root) / "boot_project"
    boot_project.mkdir()
    home = pathlib.Path(root) / "home"
    home.mkdir()
    boot_env = _env({"HOME": str(home), "CLAUDE_PROJECT_DIR": str(boot_project)})
    boot = subprocess.run(["bash", str(BOOTSTRAP)], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=boot_env)
    lines = [ln for ln in boot.stdout.splitlines() if ln.strip()]
    ctx = json.loads(lines[-1]).get("additionalContext", "") if lines else ""
    m = re.search(r'python3 "([^"]*skeleton\.py)" --install --project-root "([^"]*)"', ctx)
    boot_cmd = (f"python3 {m.group(1)} --install --project-root {m.group(2)}"
                if m else "")
    cwd2 = _cwd_of(boot_project)
    run_boot = _run(boot_cmd, cwd2) if boot_cmd else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(install_cmd) and install_cmd.startswith("python3 " + ANCHOR + " ")
          and install_cmd.endswith(f"--project-root {project}")
          and run_orient["rc"] == 0
          and (project / "docs/experiments/_template.md").is_file()
          and bool(boot_cmd) and ANCHOR in boot_cmd
          and boot_cmd.endswith(f"--project-root {boot_project}")
          and run_boot["rc"] == 0
          and (boot_project / "docs/experiments/_template.md").is_file()
          and not list(cwd.iterdir()) and not list(cwd2.iterdir()))
    return ok, f"install_cmd={install_cmd!r} boot_cmd={boot_cmd!r} orient_rc={run_orient['rc']} boot_rc={run_boot['rc']}"


PROBES = (
    _probe_orient_broken_init,
    _probe_orient_stale_marker,
    _probe_orient_incomplete,
    _probe_orient_cli_text,
    _probe_status_incomplete,
    _probe_status_broken_init,
    _probe_healthy_quiet,
    _probe_preserved,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    try:
        for name, probe in zip(PROBE_NAMES, PROBES):
            root = pathlib.Path(tempfile.mkdtemp(prefix="skel-drift-"))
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
    finally:
        orient.build = _ORIG_BUILD
        sk_mod.install_command = _orig_install_command
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"skeleton_drift_repair_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
