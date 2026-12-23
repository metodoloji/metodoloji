#!/usr/bin/env python3
"""bench_fallback_remedy_metachar_quoting_root_anchoring — do fallback remedies survive shell metacharacters?

    python3 scripts/bench/bench_fallback_remedy_metachar_quoting_root_anchoring.py --samples docs/experiments/E-484/raw/samples.jsonl
    python3 scripts/bench/bench_fallback_remedy_metachar_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a fresh-project bootstrap fallback names the single-quoted anchored skeleton install command on a plugin/project path carrying spaces, an apostrophe, `$HOME`, and backticks, and running it through a real shell from another metachar cwd installs that project with every caller cwd empty
  2. a broken-init bootstrap fallback names the same quoted anchored repair command, repairs the marker idempotently without overwriting an existing template, and leaves caller cwds empty
  3. a key-missing bootstrap fallback names the quoted anchored init-secret command and running it through a real shell creates the gate key in an isolated HOME from another metachar cwd
  4. check-plugin's fallback init-secret, sync-repair, and skeleton-repair commands quote the copied plugin's own metachar paths and project root exactly, drop the double-quoted forms, and execute from another metachar cwd to create the key, resynchronize hooks.json, and install the skeleton
  5. live sources keep the single-quote helpers and drop the double-quoted fallbacks; two metachar project roots produce byte-identical repeated bootstrap output, isolated root-quoted commands, and empty caller cwds

`--broken` rewrites the copied check-plugin/bootstrap fallbacks and the source
invariants back to the pre-fix double-quoted strings (`python3 "$SCRIPT" ...`
with `"$ROOT"`), which split on spaces/apostrophes and expand `$HOME` and
backticks under a real shell.

The metric is `fallback_remedy_metachar_quoting_root_anchoring_accuracy`.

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
BOOTSTRAP = ROOT / "hooks" / "scripts" / "bootstrap.sh"
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"

THRESHOLD = "fallback_remedy_metachar_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a fresh-project bootstrap fallback names the single-quoted anchored skeleton install command on a plugin/project path carrying spaces, an apostrophe, `$HOME`, and backticks, and running it through a real shell from another metachar cwd installs that project with every caller cwd empty",
    "a broken-init bootstrap fallback names the same quoted anchored repair command, repairs the marker idempotently without overwriting an existing template, and leaves caller cwds empty",
    "a key-missing bootstrap fallback names the quoted anchored init-secret command and running it through a real shell creates the gate key in an isolated HOME from another metachar cwd",
    "check-plugin's fallback init-secret, sync-repair, and skeleton-repair commands quote the copied plugin's own metachar paths and project root exactly, drop the double-quoted forms, and execute from another metachar cwd to create the key, resynchronize hooks.json, and install the skeleton",
    "live sources keep the single-quote helpers and drop the double-quoted fallbacks; two metachar project roots produce byte-identical repeated bootstrap output, isolated root-quoted commands, and empty caller cwds",
)

CHECK_REPLACEMENTS = (
    (
        'INIT_SECRET_CMD="python3 $(_sq "$GATE") --init-secret"',
        'INIT_SECRET_CMD="python3 \\"$GATE\\" --init-secret"',
    ),
    (
        'SYNC_REPAIR_CMD="python3 $(_sq "$PLUGIN_ROOT/scripts/sync-hooks-json.py") '
        '--write $(_sq "$PLUGIN_ROOT/hooks/hooks.json")"',
        'SYNC_REPAIR_CMD="python3 \\"$PLUGIN_ROOT/scripts/sync-hooks-json.py\\" '
        '--write \\"$PLUGIN_ROOT/hooks/hooks.json\\""',
    ),
    (
        'INIT_REPAIR_CMD="python3 $(_sq "$PLUGIN_ROOT/hooks/scripts/skeleton.py") '
        '--install --project-root $(_sq "$PROJECT_ROOT")"',
        'INIT_REPAIR_CMD="python3 \\"$PLUGIN_ROOT/hooks/scripts/skeleton.py\\" '
        '--install --project-root \\"$PROJECT_ROOT\\""',
    ),
    (
        'for _arg in "$@"; do _out="$_out $(_sq "$_arg")"; done',
        'for _arg in "$@"; do _out="$_out $_arg"; done',
    ),
)

BOOT_REPLACEMENTS = (
    (
        'SKELETON_CMD="python3 $(_sq "$SYNCED/hooks/scripts/skeleton.py") '
        '--install --project-root $(_sq "$WS")"',
        'SKELETON_CMD="python3 \\"$SYNCED/hooks/scripts/skeleton.py\\" '
        '--install --project-root \\"$WS\\""',
    ),
    (
        'INIT_SECRET_CMD="python3 $(_sq "$SYNCED/skills/research-experiment/'
        'scripts/run_experiment.py") --init-secret"',
        'INIT_SECRET_CMD="python3 \\"$SYNCED/skills/research-experiment/'
        'scripts/run_experiment.py\\" --init-secret"',
    ),
)

IGNORE = shutil.ignore_patterns(
    ".git", ".venv", ".pytest_cache", "__pycache__", ".metodoloji",
    "scratch", "tests", "bench", "assets",
)

_BROKEN = False


def _sq(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _cmd(script: pathlib.Path, *args: str) -> str:
    return "python3 " + _sq(str(script)) + "".join(" " + a for a in args)


def _to_old(text: str, replacements) -> str:
    for new, old in replacements:
        if new not in text:
            raise AssertionError(f"missing source snippet: {new!r}")
        text = text.replace(new, old, 1)
    return text


def _copy_plugin(root: pathlib.Path, label: str) -> pathlib.Path:
    plugin = (pathlib.Path(root)
              / f"{label} it's $HOME `id` plugin").resolve()
    shutil.copytree(ROOT, plugin, ignore=IGNORE)
    if _BROKEN:
        cp = plugin / "scripts" / "check-plugin.sh"
        cp.write_text(_to_old(cp.read_text(encoding="utf-8"), CHECK_REPLACEMENTS),
                      encoding="utf-8")
        bs = plugin / "hooks" / "scripts" / "bootstrap.sh"
        bs.write_text(_to_old(bs.read_text(encoding="utf-8"), BOOT_REPLACEMENTS),
                      encoding="utf-8")
    return plugin


def _wrapper(root: pathlib.Path, name: str = "bin") -> pathlib.Path:
    bin_dir = pathlib.Path(root) / name
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper = bin_dir / "python3"
    wrapper.write_text(
        "#!/bin/sh\n"
        "for arg in \"$@\"; do\n"
        "  case \"$arg\" in\n"
        "    --print-init-secret-command|--print-remedy|--print-install-command|"
        "--print-verify-command|--print-run-command|--print-import-key-command) "
        "exit 1 ;;\n"
        "  esac\n"
        "done\n"
        f"exec {_sq(sys.executable)} \"$@\"\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    return bin_dir


def _env(home: pathlib.Path | None = None,
         project: pathlib.Path | None = None,
         bin_dir: pathlib.Path | None = None) -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_PLUGIN_ROOT", "METODOLOJI_GATE_KEY",
                "TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    if bin_dir is not None:
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    return env


def _cwd(root: pathlib.Path, label: str) -> pathlib.Path:
    path = (pathlib.Path(root) / f"{label} it's $HOME `id` cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bootstrap(plugin: pathlib.Path, project: pathlib.Path, home: pathlib.Path,
               cwd: pathlib.Path, bin_dir: pathlib.Path) -> str:
    proc = subprocess.run(
        ["bash", str(plugin / "hooks" / "scripts" / "bootstrap.sh")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=home, project=project, bin_dir=bin_dir))
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    if not lines:
        return ""
    try:
        return json.loads(lines[-1]).get("additionalContext", "")
    except json.JSONDecodeError:
        return ""


def _run_shell(command: str, cwd: pathlib.Path, home: pathlib.Path,
               bin_dir: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", command], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=home, bin_dir=bin_dir))


def _install_from_ctx(ctx: str) -> str:
    marker = "Record skeleton not installed — run: "
    if marker not in ctx:
        return ""
    return ctx.split(marker, 1)[1].split(" METODOLOJI session started", 1)[0].strip()


def _repair_from_ctx(ctx: str) -> str:
    marker = "marker is MISSING (broken init) — repair once: "
    if marker not in ctx:
        return ""
    return ctx.split(marker, 1)[1].split(" (idempotent", 1)[0].strip()


def _key_from_ctx(ctx: str) -> str:
    marker = "gate key: MISSING — "
    if marker not in ctx:
        return ""
    return ctx.split(marker, 1)[1].split(". Record skeleton", 1)[0].strip()


def _installed(project: pathlib.Path) -> bool:
    return ((project / "docs" / "experiments" / "_template.md").is_file()
            and (project / ".metodoloji" / "initialized").is_file())


def _line_command(text: str, needle: str, prefix: str) -> str:
    for line in text.splitlines():
        if needle in line and prefix in line:
            return line.split(prefix, 1)[1].strip()
    return ""


def _skeleton_repair_command(text: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if ("record skeleton installed" in line
                and ".metodoloji/initialized is missing" in line):
            for tail in lines[i + 1:i + 3]:
                if "→ run: " in tail:
                    return tail.split("→ run: ", 1)[1].strip()
    return ""


def _probe_bootstrap_fresh(root):
    plugin = _copy_plugin(root, "fresh")
    project = (pathlib.Path(root)
               / "fresh it's $HOME `id` project").resolve()
    project.mkdir()
    home = (pathlib.Path(root) / "fresh home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller fresh")
    run_cwd = _cwd(root, "run fresh")
    bin_dir = _wrapper(root)
    ctx = _bootstrap(plugin, project, home, cwd, bin_dir)
    command = _install_from_ctx(ctx)
    expected = _cmd(plugin / "hooks" / "scripts" / "skeleton.py",
                    "--install", "--project-root", _sq(str(project)))
    run = _run_shell(command, run_cwd, home, bin_dir) if command else None
    ok = (command == expected
          and run is not None and run.returncode == 0
          and _installed(project)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} expected={expected!r} "
                f"rc={getattr(run, 'returncode', None)} "
                f"installed={_installed(project)} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_bootstrap_repair(root):
    plugin = _copy_plugin(root, "repair")
    project = (pathlib.Path(root)
               / "repair it's $HOME `id` project").resolve()
    template = project / "docs" / "development" / "_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    home = (pathlib.Path(root) / "repair home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller repair")
    run_cwd = _cwd(root, "run repair")
    bin_dir = _wrapper(root)
    ctx = _bootstrap(plugin, project, home, cwd, bin_dir)
    command = _repair_from_ctx(ctx)
    expected = _cmd(plugin / "hooks" / "scripts" / "skeleton.py",
                    "--install", "--project-root", _sq(str(project)))
    first = _run_shell(command, run_cwd, home, bin_dir) if command else None
    second = _run_shell(command, run_cwd, home, bin_dir) if command else None
    marker = project / ".metodoloji" / "initialized"
    ok = (command == expected
          and "broken init" in ctx
          and first is not None and first.returncode == 0
          and second is not None and second.returncode == 0
          and marker.is_file()
          and template.read_text(encoding="utf-8") == "keep me\n"
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} expected={expected!r} "
                f"rc={getattr(first, 'returncode', None)} "
                f"marker={marker.is_file()} "
                f"template_ok={template.read_text(encoding='utf-8') == 'keep me' + chr(10)} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_bootstrap_key(root):
    plugin = _copy_plugin(root, "key")
    project = (pathlib.Path(root)
               / "key it's $HOME `id` project").resolve()
    marker = project / ".metodoloji" / "initialized"
    marker.parent.mkdir(parents=True)
    marker.write_text("initialized_at: 2026-01-01T00:00:00Z\n", encoding="utf-8")
    bad_home = pathlib.Path(root) / "not a dir"
    bad_home.write_text("file\n", encoding="utf-8")
    cwd = _cwd(root, "caller key")
    run_cwd = _cwd(root, "run key")
    iso_home = (pathlib.Path(root) / "isolated home").resolve()
    iso_home.mkdir()
    bin_dir = _wrapper(root)
    ctx = _bootstrap(plugin, project, bad_home, cwd, bin_dir)
    command = _key_from_ctx(ctx)
    expected = _cmd(plugin / "skills" / "research-experiment" / "scripts"
                    / "run_experiment.py", "--init-secret")
    created = (_run_shell(command, run_cwd, iso_home, bin_dir)
               if command else None)
    key_file = iso_home / ".metodoloji" / "gate-key"
    ok = (command == expected
          and "already installed" in ctx
          and created is not None and created.returncode == 0
          and key_file.is_file()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} expected={expected!r} "
                f"rc={getattr(created, 'returncode', None)} "
                f"key={key_file.is_file()} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_check_plugin(root):
    plugin = _copy_plugin(root, "audit")
    project = (pathlib.Path(root)
               / "audit it's $HOME `id` project").resolve()
    template = project / "docs" / "development" / "_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    home = (pathlib.Path(root) / "audit home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller audit")
    run_cwd = _cwd(root, "run audit")
    run_home = (pathlib.Path(root) / "run home").resolve()
    run_home.mkdir()
    bin_dir = _wrapper(root)
    hooks_file = plugin / "hooks" / "hooks.json"
    hooks_text = hooks_file.read_text(encoding="utf-8")
    hooks_file.write_text(hooks_text.replace("/workspace/metodoloji",
                                             "/workspace/drift", 1),
                          encoding="utf-8")
    proc = subprocess.run(
        ["sh", str(plugin / "scripts" / "check-plugin.sh"),
         "--strict-keys", "--project-root", str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=home, bin_dir=bin_dir))
    out = proc.stdout + proc.stderr
    init_cmd = _line_command(out, "gate key MISSING. Run: ",
                             "gate key MISSING. Run: ")
    sync_cmd = _line_command(out, "hooks.json locator drifted",
                             "— run: ")
    repair_cmd = _skeleton_repair_command(out)
    expected_init = _cmd(plugin / "skills" / "research-experiment" / "scripts"
                         / "run_experiment.py", "--init-secret")
    expected_sync = _cmd(plugin / "scripts" / "sync-hooks-json.py",
                         "--write", _sq(str(hooks_file)))
    expected_repair = _cmd(plugin / "hooks" / "scripts" / "skeleton.py",
                           "--install", "--project-root", _sq(str(project)))
    legacy = PLUGIN_LEGACY_CHECK
    legacy_seen = [p for p in legacy if p in out]
    runs = []
    if init_cmd and sync_cmd and repair_cmd:
        runs.append(_run_shell(init_cmd, run_cwd, run_home, bin_dir))
        runs.append(_run_shell(sync_cmd, run_cwd, run_home, bin_dir))
        runs.append(_run_shell(repair_cmd, run_cwd, run_home, bin_dir))
    sync_check = subprocess.run(
        [sys.executable, str(plugin / "scripts" / "sync-hooks-json.py"),
         "--check", str(hooks_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(run_cwd),
        env=_env(home=run_home, bin_dir=bin_dir))
    key_file = run_home / ".metodoloji" / "gate-key"
    ok = (init_cmd == expected_init
          and sync_cmd == expected_sync
          and repair_cmd == expected_repair
          and not legacy_seen
          and len(runs) == 3 and all(r.returncode == 0 for r in runs)
          and key_file.is_file()
          and sync_check.returncode == 0
          and (project / ".metodoloji" / "initialized").is_file()
          and template.read_text(encoding="utf-8") == "keep me\n"
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"init={init_cmd!r} sync={sync_cmd!r} repair={repair_cmd!r} "
                f"expected_init={expected_init!r} expected_sync={expected_sync!r} "
                f"expected_repair={expected_repair!r} legacy={legacy_seen} "
                f"rcs={[r.returncode for r in runs]} key={key_file.is_file()} "
                f"sync_rc={sync_check.returncode} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_sources_and_determinism(root):
    check_src = CHECK_PLUGIN.read_text(encoding="utf-8")
    boot_src = BOOTSTRAP.read_text(encoding="utf-8")
    if _BROKEN:
        check_src = _to_old(check_src, CHECK_REPLACEMENTS)
        boot_src = _to_old(boot_src, BOOT_REPLACEMENTS)
    legacy_check = [old for _new, old in CHECK_REPLACEMENTS
                    if old in check_src]
    legacy_boot = [old for _new, old in BOOT_REPLACEMENTS if old in boot_src]
    required = all(new in check_src for new, _old in CHECK_REPLACEMENTS) and \
        all(new in boot_src for new, _old in BOOT_REPLACEMENTS)
    plugin = _copy_plugin(root, "determinism")
    project_a = (pathlib.Path(root)
                 / "first it's $HOME `id` project").resolve()
    project_b = (pathlib.Path(root)
                 / "second it's $HOME `id` project").resolve()
    project_a.mkdir()
    project_b.mkdir()
    home = (pathlib.Path(root) / "det home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller det")
    bin_dir = _wrapper(root)
    ctx_a1 = _bootstrap(plugin, project_a, home, cwd, bin_dir)
    ctx_a2 = _bootstrap(plugin, project_a, home, cwd, bin_dir)
    ctx_b = _bootstrap(plugin, project_b, home, cwd, bin_dir)
    cmd_a = _install_from_ctx(ctx_a1)
    cmd_b = _install_from_ctx(ctx_b)
    expected_a = _cmd(plugin / "hooks" / "scripts" / "skeleton.py",
                      "--install", "--project-root", _sq(str(project_a)))
    expected_b = _cmd(plugin / "hooks" / "scripts" / "skeleton.py",
                      "--install", "--project-root", _sq(str(project_b)))
    tokens_a = shlex.split(cmd_a) if cmd_a else []
    tokens_b = shlex.split(cmd_b) if cmd_b else []
    script_path = str(plugin / "hooks" / "scripts" / "skeleton.py")
    isolated = (str(project_a) in tokens_a
                and str(project_b) not in tokens_a
                and str(project_b) in tokens_b
                and str(project_a) not in tokens_b
                and script_path in tokens_a and script_path in tokens_b)
    ok = (required and not legacy_check and not legacy_boot
          and ctx_a1 == ctx_a2 and ctx_a1 != ctx_b
          and cmd_a == expected_a and cmd_b == expected_b
          and isolated and not list(cwd.iterdir()))
    return ok, (f"required={required} legacy_check={legacy_check} "
                f"legacy_boot={legacy_boot} "
                f"repeat_equal={ctx_a1 == ctx_a2} differs={ctx_a1 != ctx_b} "
                f"cmd_a={cmd_a!r} cmd_b={cmd_b!r} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PLUGIN_LEGACY_CHECK = (
    'INIT_SECRET_CMD="python3 \\"$GATE\\" --init-secret"',
    'SYNC_REPAIR_CMD="python3 \\"$PLUGIN_ROOT/scripts/sync-hooks-json.py\\" '
    '--write \\"$PLUGIN_ROOT/hooks/hooks.json\\""',
    'INIT_REPAIR_CMD="python3 \\"$PLUGIN_ROOT/hooks/scripts/skeleton.py\\" '
    '--install --project-root \\"$PROJECT_ROOT\\""',
)

PROBES = (
    _probe_bootstrap_fresh,
    _probe_bootstrap_repair,
    _probe_bootstrap_key,
    _probe_check_plugin,
    _probe_sources_and_determinism,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e484-fallback-quote-"))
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
    print("fallback_remedy_metachar_quoting_root_anchoring_accuracy="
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
