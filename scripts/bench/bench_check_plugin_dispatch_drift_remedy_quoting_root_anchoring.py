#!/usr/bin/env python3
"""bench_check_plugin_dispatch_drift_remedy_quoting_root_anchoring — is §1b's drift remedy runnable?

    python3 scripts/bench/bench_check_plugin_dispatch_drift_remedy_quoting_root_anchoring.py --samples docs/experiments/E-485/raw/samples.jsonl
    python3 scripts/bench/bench_check_plugin_dispatch_drift_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-plugin §1b on a copied plugin whose path carries spaces, an apostrophe, `$HOME`, and backticks names the exact single-quoted anchored sync-hooks-json --write command on the dispatch-locator drift line, drops the old bare "sync hooks.json copies with run-hook.sh" wording, and leaves the caller cwd empty
  2. executing the printed drift remedy through a real shell from another metachar cwd regenerates hooks.json, leaves branch copies byte-identical to the canonical generator, and makes a follow-up §1b clean and command-free with both cwds empty
  3. live check-plugin source keeps the single shared sync_repair_cmd helper and the quoted framed fallback, references the helper on the dispatch-locator drift line, and drops the legacy bare wording
  4. repeated §1b drift diagnostics across two metachar project roots and caller cwds are byte-identical, quote the copied plugin's own sync-hooks-json and hooks.json paths, stay project/cwd independent, and leave caller cwds empty

`--broken` rewrites the dispatch-locator drift line back to the pre-fix bare
wording (sync hooks.json copies with run-hook.sh) with no command.

The metric is `check_plugin_dispatch_drift_remedy_quoting_root_anchoring_accuracy`.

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
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"

THRESHOLD = "check_plugin_dispatch_drift_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check-plugin §1b on a copied plugin whose path carries spaces, an apostrophe, `$HOME`, and backticks names the exact single-quoted anchored sync-hooks-json --write command on the dispatch-locator drift line, drops the old bare \"sync hooks.json copies with run-hook.sh\" wording, and leaves the caller cwd empty",
    "executing the printed drift remedy through a real shell from another metachar cwd regenerates hooks.json, leaves branch copies byte-identical to the canonical generator, and makes a follow-up §1b clean and command-free with both cwds empty",
    "live check-plugin source keeps the single shared sync_repair_cmd helper and the quoted framed fallback, references the helper on the dispatch-locator drift line, and drops the legacy bare wording",
    "repeated §1b drift diagnostics across two metachar project roots and caller cwds are byte-identical, quote the copied plugin's own sync-hooks-json and hooks.json paths, stay project/cwd independent, and leave caller cwds empty",
)

LEGACY_LINE = (
    '    echo "[ERROR] hooks.json dispatch locator drift (see above) — '
    'sync hooks.json copies with run-hook.sh"\n'
)
NEW_LINE = (
    '    echo "[ERROR] hooks.json dispatch locator drift (see above) — '
    'align hooks/scripts/run-hook.sh with scripts/sync-hooks-json.py, '
    'then run: $(sync_repair_cmd)"\n'
)
HELPER_BODY = (
    'sync_repair_cmd() {   # anchored command that regenerates hooks.json\n'
)

IGNORE = shutil.ignore_patterns(
    ".git", ".venv", ".pytest_cache", "__pycache__", ".metodoloji",
    "scratch", "tests", "bench", "assets",
)

_BROKEN = False


def _sq(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _expected_sync(plugin: pathlib.Path) -> str:
    script = plugin / "scripts" / "sync-hooks-json.py"
    hooks = plugin / "hooks" / "hooks.json"
    return "python3 " + _sq(str(script)) + " --write " + _sq(str(hooks))


def _copy_plugin(root: pathlib.Path, label: str) -> pathlib.Path:
    plugin = (pathlib.Path(root)
              / f"{label} it's $HOME `id` plugin").resolve()
    shutil.copytree(ROOT, plugin, ignore=IGNORE)
    if _BROKEN:
        cp = plugin / "scripts" / "check-plugin.sh"
        source = cp.read_text(encoding="utf-8")
        if NEW_LINE not in source:
            raise AssertionError("missing source snippet for --broken rewrite")
        cp.write_text(source.replace(NEW_LINE, LEGACY_LINE, 1),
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
        "    --print-remedy|--print-init-secret-command|--print-install-command|"
        "--print-verify-command|--print-run-command|--print-import-key-command) "
        "exit 1 ;;\n"
        "  esac\n"
        "done\n"
        f"exec {_sq(sys.executable)} \"$@\"\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    return bin_dir


def _env(home: pathlib.Path, project: pathlib.Path,
         bin_dir: pathlib.Path) -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_PLUGIN_ROOT", "METODOLOJI_GATE_KEY",
                "TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    env["HOME"] = str(home)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    return env


def _cwd(root: pathlib.Path, label: str) -> pathlib.Path:
    path = (pathlib.Path(root) / f"{label} it's $HOME `id` cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _drift_hooks(plugin: pathlib.Path,
                 base_text: str | None = None) -> pathlib.Path:
    hooks = plugin / "hooks" / "hooks.json"
    text = base_text if base_text is not None else hooks.read_text(encoding="utf-8")
    if "/workspace/metodoloji" not in text:
        raise AssertionError("hooks.json lacks expected canonical locator")
    hooks.write_text(text.replace("/workspace/metodoloji", "/workspace/drift"),
                     encoding="utf-8")
    return hooks


def _run_check(plugin: pathlib.Path, project: pathlib.Path,
               cwd: pathlib.Path, home: pathlib.Path,
               bin_dir: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(plugin / "scripts" / "check-plugin.sh"),
         "--strict-keys", "--project-root", str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home, project, bin_dir))


def _drift_line(out: str) -> str:
    for line in out.splitlines():
        if (line.startswith("[ERROR]")
                and "hooks.json dispatch locator drift" in line):
            return line
    return ""


def _drift_command(out: str) -> str:
    line = _drift_line(out)
    if "then run: " not in line:
        return ""
    return line.split("then run: ", 1)[1].strip()


def _section_1b(out: str) -> str:
    lines = out.splitlines()
    chunk = []
    inside = False
    for line in lines:
        if line.startswith("== 1b)"):
            inside = True
            continue
        if inside and line.startswith("== 2)"):
            break
        if inside:
            chunk.append(line)
    return "\n".join(chunk)


def _run_shell(command: str, cwd: pathlib.Path, home: pathlib.Path,
               project: pathlib.Path,
               bin_dir: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", command], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home, project, bin_dir))


def _probe_exact(root):
    plugin = _copy_plugin(root, "drift")
    project = (pathlib.Path(root)
               / "exact it's $HOME `id` project").resolve()
    project.mkdir()
    home = (pathlib.Path(root) / "exact home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller exact")
    bin_dir = _wrapper(root)
    _drift_hooks(plugin)
    proc = _run_check(plugin, project, cwd, home, bin_dir)
    out = proc.stdout + proc.stderr
    line = _drift_line(out)
    command = _drift_command(out)
    expected = _expected_sync(plugin)
    legacy = "sync hooks.json copies with run-hook.sh" in out
    ok = (command == expected
          and "align hooks/scripts/run-hook.sh with scripts/sync-hooks-json.py" in line
          and not legacy
          and not list(cwd.iterdir()))
    return ok, (f"command={command!r} expected={expected!r} "
                f"line={line!r} legacy={legacy} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute(root):
    plugin = _copy_plugin(root, "exec")
    project = (pathlib.Path(root)
               / "exec it's $HOME `id` project").resolve()
    project.mkdir()
    home = (pathlib.Path(root) / "exec home").resolve()
    home.mkdir()
    cwd = _cwd(root, "caller exec")
    run_cwd = _cwd(root, "run exec")
    bin_dir = _wrapper(root)
    hooks = _drift_hooks(plugin)
    proc = _run_check(plugin, project, cwd, home, bin_dir)
    command = _drift_command(proc.stdout + proc.stderr)
    run = _run_shell(command, run_cwd, home, project,
                     bin_dir) if command else None
    canonical = subprocess.run(
        [sys.executable, str(plugin / "scripts" / "sync-hooks-json.py"),
         "--check", str(hooks)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(run_cwd),
        env=_env(home, project, bin_dir))
    follow = _run_check(plugin, project, cwd, home, bin_dir)
    follow_out = follow.stdout + follow.stderr
    follow_section = _section_1b(follow_out)
    ok = (command == _expected_sync(plugin)
          and run is not None and run.returncode == 0
          and canonical.returncode == 0
          and "[OK]   hooks.json dispatch locators in sync with run-hook.sh" in follow_section
          and "[OK]   hooks.json generated dispatch commands in sync" in follow_section
          and "[ERROR]" not in follow_section
          and "`" not in follow_section
          and "python3" not in follow_section
          and "— run:" not in follow_section
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} expected={_expected_sync(plugin)!r} "
                f"rc={getattr(run, 'returncode', None)} "
                f"canonical_rc={canonical.returncode} "
                f"follow_section={follow_section!r} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_sources(root):
    source = CHECK_PLUGIN.read_text(encoding="utf-8")
    if _BROKEN:
        if NEW_LINE not in source:
            raise AssertionError("missing live source snippet for --broken")
        source = source.replace(NEW_LINE, LEGACY_LINE, 1)
    legacy_absent = LEGACY_LINE.strip() not in source
    helper = (HELPER_BODY in source
              and 'SYNC_REPAIR_CMD=$(sync_repair_cmd)' in source
              and '"python3 $(_sq "$PLUGIN_ROOT/scripts/sync-hooks-json.py") '
                  '--write $(_sq "$PLUGIN_ROOT/hooks/hooks.json")"' in source
              and '--print-remedy "$PLUGIN_ROOT/hooks/hooks.json"' in source)
    new_line = NEW_LINE.strip() in source and "$(sync_repair_cmd)" in source
    ok = legacy_absent and helper and new_line
    return ok, (f"legacy_absent={legacy_absent} helper={helper} "
                f"new_line={new_line}")


def _probe_determinism(root):
    plugin = _copy_plugin(root, "det")
    project_a = (pathlib.Path(root)
                 / "first it's $HOME `id` project").resolve()
    project_b = (pathlib.Path(root)
                 / "second it's $HOME `id` project").resolve()
    project_a.mkdir()
    project_b.mkdir()
    home = (pathlib.Path(root) / "det home").resolve()
    home.mkdir()
    cwd_a = _cwd(root, "caller det a")
    cwd_b = _cwd(root, "caller det b")
    bin_dir = _wrapper(root)
    base_hooks = (plugin / "hooks" / "hooks.json").read_text(encoding="utf-8")
    first_out = ""
    outputs = []
    for project, cwd in ((project_a, cwd_a), (project_a, cwd_a),
                         (project_b, cwd_b)):
        _drift_hooks(plugin, base_hooks)
        proc = _run_check(plugin, project, cwd, home, bin_dir)
        first_out = proc.stdout + proc.stderr
        outputs.append(_section_1b(first_out))
    cmd = _drift_command(outputs[0])
    tokens = shlex.split(cmd) if cmd else []
    script_path = str(plugin / "scripts" / "sync-hooks-json.py")
    hooks_path = str(plugin / "hooks" / "hooks.json")
    rooted = (script_path in tokens and hooks_path in tokens
              and str(project_a) not in tokens
              and str(project_b) not in tokens
              and "--write" in tokens)
    ok = (outputs[0] == outputs[1] == outputs[2]
          and cmd == _expected_sync(plugin)
          and rooted
          and "dispatch locator drift" in outputs[0]
          and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir()))
    return ok, (f"repeat_equal={outputs[0] == outputs[1]} "
                f"root_equal={outputs[0] == outputs[2]} "
                f"command={cmd!r} expected={_expected_sync(plugin)!r} "
                f"rooted={rooted} "
                f"cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (_probe_exact, _probe_execute, _probe_sources, _probe_determinism)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e485-dispatch-drift-"))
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
    print("check_plugin_dispatch_drift_remedy_quoting_root_anchoring_accuracy="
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
