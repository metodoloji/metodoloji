#!/usr/bin/env python3
"""bench_skeleton_init_remedy_root_anchoring — do skeleton-init hints initialize the diagnosed project?

    python3 scripts/bench/bench_skeleton_init_remedy_root_anchoring.py --samples docs/experiments/E-443/raw/samples.jsonl
    python3 scripts/bench/bench_skeleton_init_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the orient build skeleton hint is anchored, rooted, and running it from another cwd installs the diagnosed skeleton and marker
  2. the orient CLI text skeleton hint is anchored, rooted and completes the diagnosed init from another cwd
  3. the bootstrap fresh-project init hint names an anchored, rooted command that initializes the diagnosed project from another cwd
  4. the bootstrap broken-init repair hint is anchored, rooted and repairs the diagnosed marker from another cwd
  5. the explicit --project-root wins over a decoy cwd and decoy CLAUDE_PROJECT_DIR and leaves the decoy untouched
  6. the rooted bootstrap repair hint is idempotent when re-run from another cwd
  7. installed projects emit no skeleton install command from orient or bootstrap
  8. preserved invariant: orient board remedies stay anchored and rooted, and skeleton --status stays read-only

`--broken` strips the --project-root token from the orient skeleton hints and
runs a bootstrap copy with the same token removed, restoring the pre-fix
cwd-targeting init commands.

The metric is `skeleton_init_remedy_root_anchoring_accuracy`.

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

THRESHOLD = "skeleton_init_remedy_root_anchoring_accuracy == 1.0"
SCRIPT = ROOT / "hooks" / "scripts" / "skeleton.py"
BOOTSTRAP = ROOT / "hooks" / "scripts" / "bootstrap.sh"
ANCHOR = str(SCRIPT)

PROBE_NAMES = (
    "the orient build skeleton hint is anchored, rooted, and running it from another cwd installs the diagnosed skeleton and marker",
    "the orient CLI text skeleton hint is anchored, rooted and completes the diagnosed init from another cwd",
    "the bootstrap fresh-project init hint names an anchored, rooted command that initializes the diagnosed project from another cwd",
    "the bootstrap broken-init repair hint is anchored, rooted and repairs the diagnosed marker from another cwd",
    "the explicit --project-root wins over a decoy cwd and decoy CLAUDE_PROJECT_DIR and leaves the decoy untouched",
    "the rooted bootstrap repair hint is idempotent when re-run from another cwd",
    "installed projects emit no skeleton install command from orient or bootstrap",
    "preserved invariant: orient board remedies stay anchored and rooted, and skeleton --status stays read-only",
)

_BROKEN = False
_ORIG_BUILD = orient.build


def _install_control():
    if not _BROKEN:
        orient.build = _ORIG_BUILD
        return

    def broken_build(project_root):
        digest = _ORIG_BUILD(project_root)
        digest["next_steps"] = [
            re.sub(r" --project-root \S+", "", step) for step in digest["next_steps"]]
        return digest

    orient.build = broken_build


def _bootstrap_script(root) -> pathlib.Path:
    if not _BROKEN:
        return BOOTSTRAP
    plugin = pathlib.Path(root) / "plugin_copy"
    scripts = plugin / "hooks" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = BOOTSTRAP.read_text(encoding="utf-8").replace(
        ' --project-root \\"$WS\\"', "")
    target = scripts / "bootstrap.sh"
    target.write_text(text, encoding="utf-8")
    target.chmod(0o755)
    shutil.copy2(SCRIPT, scripts / "skeleton.py")
    for rel, src in (("hooks/engine", ROOT / "hooks" / "engine"),
                     ("templates", ROOT / "templates")):
        dest = plugin / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.symlink_to(src)
    return target


def _run_bootstrap(root, project: pathlib.Path, home: pathlib.Path) -> str:
    script = _bootstrap_script(root)
    env = {**os.environ, "HOME": str(home),
           "CLAUDE_PROJECT_DIR": str(project),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("OPENHANDS_PROJECT_DIR", None)
    proc = subprocess.run(["bash", str(script)], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(project),
                          env=env)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert lines, proc.stderr[-500:]
    return json.loads(lines[-1]).get("additionalContext", "")


def _mk(root, rel: str, text: str = "") -> pathlib.Path:
    target = pathlib.Path(root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _run(command: str, cwd, extra_env: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           **(extra_env or {})}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=env)
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _shape(command: str, root) -> bool:
    return (command.startswith("python3 " + ANCHOR + " ")
            and f"--project-root {root}" in command)


def _installed(project) -> bool:
    p = pathlib.Path(project)
    return ((p / "docs/experiments/_template.md").is_file()
            and (p / ".metodoloji/initialized").is_file())


def _orient_step(project) -> str:
    digest = orient.build(pathlib.Path(project))
    steps = [s for s in digest["next_steps"] if "skeleton.py" in s]
    return steps[0] if len(steps) == 1 else ""


def _probe_orient_build(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    step = _orient_step(project)
    command = step.split("run: ", 1)[1] if "run: " in step else ""
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (bool(step) and _shape(command, project) and "--install" in command
          and proc["rc"] == 0 and _installed(project)
          and not list(cwd.iterdir()))
    return ok, f"step={step!r} proc={proc} installed={_installed(project)} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_orient_cli(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "hooks/scripts/orient.py"),
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env)
    line = next((ln for ln in proc.stdout.splitlines()
                 if "skeleton.py" in ln and "--install" in ln), "")
    m = re.search(r"(python3 .+?skeleton\.py --install.*)$", line)
    command = m.group(1).strip() if m else ""
    if _BROKEN:
        command = re.sub(r" --project-root \S+", "", command)
    run = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (proc.returncode == 0 and _shape(command, project)
          and run["rc"] == 0 and _installed(project)
          and not list(cwd.iterdir()))
    return ok, f"line={line!r} command={command!r} proc={run} installed={_installed(project)}"


def _extract_from_ctx(ctx: str, project) -> str:
    m = re.search(r'python3 "([^"]*skeleton\.py)" --install(?: --project-root "([^"]*)")?', ctx)
    if not m:
        return ""
    script = m.group(1)
    root = m.group(2)
    if not root:
        if _BROKEN:
            return ""
        return ""
    command = f"python3 {script} --install --project-root {root}"
    return command


def _probe_bootstrap_fresh(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    home = pathlib.Path(root) / "home"
    home.mkdir()
    ctx = _run_bootstrap(root, project, home)
    command = _extract_from_ctx(ctx, project)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = ("Record skeleton not installed" in ctx
          and bool(command) and command.startswith("python3 " + ANCHOR + " ")
          and f"--project-root {project}" in command
          and proc["rc"] == 0 and _installed(project)
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} installed={_installed(project)} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_bootstrap_repair(root):
    project = pathlib.Path(root) / "project"
    _mk(project, "docs/development/_template_IR.md", "x")
    home = pathlib.Path(root) / "home"
    home.mkdir()
    ctx = _run_bootstrap(root, project, home)
    command = _extract_from_ctx(ctx, project)
    cwd = _cwd_of(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = ("marker is MISSING" in ctx and "broken init" in ctx
          and bool(command) and command.startswith("python3 " + ANCHOR + " ")
          and f"--project-root {project}" in command
          and proc["rc"] == 0
          and (project / ".metodoloji/initialized").is_file()
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} marker={(project / '.metodoloji/initialized').is_file()}"


def _probe_explicit_root_wins(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    decoy = pathlib.Path(root) / "decoy"
    decoy.mkdir()
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(decoy),
           "OPENHANDS_PROJECT_DIR": str(decoy),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--install", "--project-root", str(project)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(decoy), env=env)
    ok = (proc.returncode == 0 and _installed(project)
          and not any(decoy.iterdir()))
    return ok, f"rc={proc.returncode} installed={_installed(project)} decoy={sorted(p.name for p in decoy.iterdir())}"


def _probe_repair_idempotent(root):
    project = pathlib.Path(root) / "project"
    _mk(project, "docs/development/_template_IR.md", "keep me\n")
    home = pathlib.Path(root) / "home"
    home.mkdir()
    ctx = _run_bootstrap(root, project, home)
    command = _extract_from_ctx(ctx, project)
    cwd = _cwd_of(root)
    first = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    template = (project / "docs/development/_template_IR.md").read_text(encoding="utf-8")
    second = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    after = (project / "docs/development/_template_IR.md").read_text(encoding="utf-8")
    ok = (bool(command) and f"--project-root {project}" in command
          and first["rc"] == 0 and second["rc"] == 0
          and template == "keep me\n" and after == template
          and (project / ".metodoloji/initialized").is_file()
          and not list(cwd.iterdir()))
    return ok, f"first={first['rc']} second={second['rc']} template={template!r} after={after!r}"


def _probe_installed_quiet(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    home = pathlib.Path(root) / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    ctx = _run_bootstrap(root, project, home)
    command = _extract_from_ctx(ctx, project)
    _run(command, cwd)
    step = _orient_step(project)
    home2 = pathlib.Path(root) / "home2"
    home2.mkdir()
    ctx2 = _run_bootstrap(root, project, home2)
    ok = (_installed(project) and not step
          and "--install" not in ctx2
          and "already installed" in ctx2)
    return ok, f"step={step!r} has_install={'--install' in ctx2} installed={_installed(project)}"


def _probe_preserved(root):
    project = pathlib.Path(root) / "project"
    project.mkdir()
    digest = orient.build(project)
    board = [s for s in digest["next_steps"] if "blackboard.py" in s]
    status = subprocess.run([sys.executable, str(SCRIPT), "--status",
                             "--project-root", str(project)],
                            capture_output=True, text=True, timeout=60,
                            stdin=subprocess.DEVNULL, cwd=str(root),
                            env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    ok = (all("--project-root " + str(project) in s for s in board)
          and not any("{metodoloji-root}" in s for s in board)
          and status.returncode == 0
          and not (project / ".metodoloji/initialized").exists())
    return ok, f"board={board[:2]!r} status_rc={status.returncode} marker={(project / '.metodoloji/initialized').exists()}"


PROBES = (
    _probe_orient_build,
    _probe_orient_cli,
    _probe_bootstrap_fresh,
    _probe_bootstrap_repair,
    _probe_explicit_root_wins,
    _probe_repair_idempotent,
    _probe_installed_quiet,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="skel-init-"))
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
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"skeleton_init_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
