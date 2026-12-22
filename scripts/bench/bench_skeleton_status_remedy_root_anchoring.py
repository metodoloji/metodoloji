#!/usr/bin/env python3
"""bench_skeleton_status_remedy_root_anchoring — does skeleton --status install the diagnosed project?

    python3 scripts/bench/bench_skeleton_status_remedy_root_anchoring.py --samples docs/experiments/E-444/raw/samples.jsonl
    python3 scripts/bench/bench_skeleton_status_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the skeleton status hint is anchored and carries the exact diagnosed --project-root
  2. running the printed hint from another cwd installs the skeleton and marker in the diagnosed project and leaves the caller cwd empty
  3. the broken-init status hint names the diagnosed root and repairs the marker from another cwd without changing existing templates
  4. the explicit --project-root wins over a decoy cwd and decoy CLAUDE_PROJECT_DIR in the printed hint and installed files
  5. when the project is resolved from CLAUDE_PROJECT_DIR, the hint names that project and installs there from another cwd
  6. an installed project prints no install hint and a status call stays read-only
  7. --json status remains machine-readable and carries the diagnosed project_root without an install hint
  8. preserved invariant: orient build and bootstrap init hints stay anchored and rooted and install from another cwd

`--broken` runs a copy of skeleton.py with the printed --project-root token
removed, restoring the pre-fix cwd-targeting status command.

The metric is `skeleton_status_remedy_root_anchoring_accuracy`.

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

THRESHOLD = "skeleton_status_remedy_root_anchoring_accuracy == 1.0"
SCRIPT = ROOT / "hooks" / "scripts" / "skeleton.py"
BOOTSTRAP = ROOT / "hooks" / "scripts" / "bootstrap.sh"
ANCHOR = str(SCRIPT)

PROBE_NAMES = (
    "the skeleton status hint is anchored and carries the exact diagnosed --project-root",
    "running the printed hint from another cwd installs the skeleton and marker in the diagnosed project and leaves the caller cwd empty",
    "the broken-init status hint names the diagnosed root and repairs the marker from another cwd without changing existing templates",
    "the explicit --project-root wins over a decoy cwd and decoy CLAUDE_PROJECT_DIR in the printed hint and installed files",
    "when the project is resolved from CLAUDE_PROJECT_DIR, the hint names that project and installs there from another cwd",
    "an installed project prints no install hint and a status call stays read-only",
    "--json status remains machine-readable and carries the diagnosed project_root without an install hint",
    "preserved invariant: orient build and bootstrap init hints stay anchored and rooted and install from another cwd",
)

_BROKEN = False


def _skeleton_script(root) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = pathlib.Path(root) / "plugin_copy"
    scripts = plugin / "hooks" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    old = '''f"{state['plugin_root']}/hooks/scripts/skeleton.py --install "
              f"--project-root {state['project_root']}"'''
    new = '''f"{state['plugin_root']}/hooks/scripts/skeleton.py --install"'''
    assert old in text
    target = scripts / "skeleton.py"
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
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


def _status(root, script: pathlib.Path, project: pathlib.Path,
            cwd: pathlib.Path, extra_env: dict | None = None,
            as_json: bool = False) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(script), "--status",
           "--project-root", str(project)] + (["--json"] if as_json else [])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(extra_env))


def _hint(stdout: str) -> str:
    line = next((ln for ln in stdout.splitlines() if "install once:" in ln), "")
    return line.split("install once:", 1)[1].strip() if line else ""


def _run_command(command: str, cwd, extra_env: dict | None = None) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(extra_env))
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _installed(project) -> bool:
    p = pathlib.Path(project)
    return ((p / "docs/experiments/_template.md").is_file()
            and (p / ".metodoloji/initialized").is_file())


def _probe_hint_shape(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    proc = _status(root, _skeleton_script(root), project, cwd)
    command = _hint(proc.stdout)
    ok = (proc.returncode == 0
          and command.startswith("python3 " + ANCHOR + " --install ")
          and f"--project-root {project}" in command
          and not (project / ".metodoloji/initialized").exists()
          and not list(cwd.iterdir()))
    return ok, f"stdout={proc.stdout!r} command={command!r}"


def _probe_hint_installs_elsewhere(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    proc = _status(root, _skeleton_script(root), project, cwd)
    command = _hint(proc.stdout)
    run = _run_command(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    after = _status(root, _skeleton_script(root), project, cwd)
    ok = (bool(command) and run["rc"] == 0 and _installed(project)
          and not list(cwd.iterdir())
          and "NOT installed" in proc.stdout
          and "record skeleton: installed" in after.stdout
          and "install once:" not in after.stdout)
    return ok, f"command={command!r} run={run} installed={_installed(project)} after={after.stdout!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_broken_init_repair(root):
    project = pathlib.Path(root) / "project"
    tpl = _mk(project, "docs/development/_template_IR.md", "keep me\n")
    cwd = _cwd_of(root)
    proc = _status(root, _skeleton_script(root), project, cwd)
    command = _hint(proc.stdout)
    first = _run_command(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    second = _run_command(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (proc.returncode == 1 and "[ERROR]" in proc.stdout
          and bool(command) and f"--project-root {project}" in command
          and first["rc"] == 0 and second["rc"] == 0
          and tpl.read_text(encoding="utf-8") == "keep me\n"
          and (project / ".metodoloji/initialized").is_file()
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} first={first['rc']} second={second['rc']} template={tpl.read_text(encoding='utf-8')!r}"


def _probe_explicit_root_wins(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    decoy = pathlib.Path(root) / "decoy"
    decoy.mkdir()
    cwd = _cwd_of(root)
    extra = {"CLAUDE_PROJECT_DIR": str(decoy),
             "OPENHANDS_PROJECT_DIR": str(decoy)}
    proc = _status(root, _skeleton_script(root), project, cwd, extra_env=extra)
    command = _hint(proc.stdout)
    run = _run_command(command, cwd, extra) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(command) and f"--project-root {project}" in command
          and str(decoy) not in command
          and run["rc"] == 0 and _installed(project)
          and not any(decoy.iterdir()) and not list(cwd.iterdir()))
    return ok, f"command={command!r} run={run} installed={_installed(project)} decoy={sorted(p.name for p in decoy.iterdir())}"


def _probe_env_root_hint(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    env_project = _env({"CLAUDE_PROJECT_DIR": str(project)})
    proc = subprocess.run(
        [sys.executable, str(_skeleton_script(root)), "--status"],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env_project)
    command = _hint(proc.stdout)
    run = _run_command(command, cwd, {"CLAUDE_PROJECT_DIR": str(project)}) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(command) and f"--project-root {project.resolve()}" in command
          and run["rc"] == 0 and _installed(project)
          and not list(cwd.iterdir()))
    return ok, f"stdout={proc.stdout!r} command={command!r} run={run} installed={_installed(project)}"


def _probe_installed_and_readonly(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    before = _status(root, _skeleton_script(root), project, cwd)
    before_run = _run_command(_hint(before.stdout), cwd)
    snapshot = sorted((str(p.relative_to(project)), p.read_bytes())
                      for p in project.rglob("*") if p.is_file())
    after = _status(root, _skeleton_script(root), project, cwd)
    again = sorted((str(p.relative_to(project)), p.read_bytes())
                   for p in project.rglob("*") if p.is_file())
    ok = (before_run["rc"] == 0 and after.returncode == 0
          and "record skeleton: installed" in after.stdout
          and "install once:" not in after.stdout and "→" not in after.stdout
          and snapshot == again and len(snapshot) > 0)
    return ok, f"before_rc={before_run['rc']} after={after.stdout!r} read_only={snapshot == again} files={len(snapshot)}"


def _probe_json_status(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    proc = _status(root, _skeleton_script(root), project, cwd, as_json=True)
    try:
        payload = json.loads(proc.stdout)
    except Exception:
        payload = {}
    ok = (proc.returncode == 0
          and payload.get("project_root") == str(project.resolve())
          and payload.get("installed") is False
          and "install once" not in proc.stdout
          and not (project / ".metodoloji/initialized").exists()
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} payload={payload} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_preserved(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    digest = orient.build(project)
    steps = [s for s in digest["next_steps"] if "skeleton.py" in s]
    orient_cmd = steps[0].split("run: ", 1)[1] if len(steps) == 1 else ""
    run_orient = _run_command(orient_cmd, cwd) if orient_cmd else {"rc": -1, "stdout": "", "stderr": ""}
    project_boot = pathlib.Path(root) / "project_boot"
    project_boot.mkdir()
    home = pathlib.Path(root) / "home"
    home.mkdir()
    boot_env = _env({"HOME": str(home), "CLAUDE_PROJECT_DIR": str(project_boot)})
    boot = subprocess.run(["bash", str(BOOTSTRAP)], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=boot_env)
    lines = [ln for ln in boot.stdout.splitlines() if ln.strip()]
    ctx = json.loads(lines[-1]).get("additionalContext", "") if lines else ""
    m = re.search(r'python3 "([^"]*skeleton\.py)" --install --project-root "([^"]*)"', ctx)
    boot_cmd = (f"python3 {m.group(1)} --install --project-root {m.group(2)}"
                if m else "")
    cwd2 = _cwd_of(project_boot)
    run_boot = _run_command(boot_cmd, cwd2) if boot_cmd else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(orient_cmd) and ANCHOR in orient_cmd
          and f"--project-root {project}" in orient_cmd
          and run_orient["rc"] == 0 and _installed(project)
          and bool(boot_cmd) and ANCHOR in boot_cmd
          and f"--project-root {project_boot}" in boot_cmd
          and run_boot["rc"] == 0 and _installed(project_boot)
          and not list(cwd.iterdir()) and not list(cwd2.iterdir()))
    return ok, f"orient={orient_cmd!r} boot={boot_cmd!r} orient_rc={run_orient['rc']} boot_rc={run_boot['rc']}"


PROBES = (
    _probe_hint_shape,
    _probe_hint_installs_elsewhere,
    _probe_broken_init_repair,
    _probe_explicit_root_wins,
    _probe_env_root_hint,
    _probe_installed_and_readonly,
    _probe_json_status,
    _probe_preserved,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="skel-status-"))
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
    print(f"skeleton_status_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
