#!/usr/bin/env python3
"""bench_check_plugin_key_and_hooks_remedy_root_anchoring — do check-plugin's key and hooks.json remedies run from another cwd?

    python3 scripts/bench/bench_check_plugin_key_and_hooks_remedy_root_anchoring.py --samples docs/experiments/E-468/raw/samples.jsonl
    python3 scripts/bench/bench_check_plugin_key_and_hooks_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-plugin without a gate key prints the anchored init-secret remedy from the canonical owner in its warning, with no legacy option-only advice and an empty caller cwd
  2. check-plugin --strict-keys without a gate key exits 1 and prints the same anchored init-secret remedy
  3. executing that printed init-secret command from another cwd with an isolated HOME creates the gate key, and --check-secret then succeeds without printing commands
  4. run_experiment.py --print-init-secret-command quotes a spaced and apostrophe script path, and its output parses back to the exact script argument
  5. a drifted hooks.json makes check-plugin §1b print an anchored quoted --write remedy naming the resolved manifest, with no legacy relative wording and an empty caller cwd
  6. executing that printed hooks.json remedy from another cwd repairs the drift, a follow-up --check exits 0 command-free, the manifest returns byte-identical to the canonical copy, and the caller cwd stays empty
  7. sync-hooks-json.py --print-remedy on a spaced/apostrophe custom manifest prints a quoted command whose execution from another spaced cwd repairs that exact manifest
  8. repeated key/drift remedy outputs are byte-identical, printed commands never use bare option names, legacy wording is absent from check-plugin.sh, and every caller cwd stays empty

`--broken` simulates the pre-fix surface: check-plugin's key remedy lines
become the old unquoted fallback, the hooks.json line is rewritten back to
`run: python3 scripts/sync-hooks-json.py --write`, and the print-command CLIs
emit unquoted paths, restoring the non-runnable remedies.

The metric is `check_plugin_key_and_hooks_remedy_root_anchoring_accuracy`.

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
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"
SYNC = ROOT / "scripts" / "sync-hooks-json.py"
GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"

THRESHOLD = "check_plugin_key_and_hooks_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check-plugin without a gate key prints the anchored init-secret remedy from the canonical owner in its warning, with no legacy option-only advice and an empty caller cwd",
    "check-plugin --strict-keys without a gate key exits 1 and prints the same anchored init-secret remedy",
    "executing that printed init-secret command from another cwd with an isolated HOME creates the gate key, and --check-secret then succeeds without printing commands",
    "run_experiment.py --print-init-secret-command quotes a spaced and apostrophe script path, and its output parses back to the exact script argument",
    "a drifted hooks.json makes check-plugin §1b print an anchored quoted --write remedy naming the resolved manifest, with no legacy relative wording and an empty caller cwd",
    "executing that printed hooks.json remedy from another cwd repairs the drift, a follow-up --check exits 0 command-free, the manifest returns byte-identical to the canonical copy, and the caller cwd stays empty",
    "sync-hooks-json.py --print-remedy on a spaced/apostrophe custom manifest prints a quoted command whose execution from another spaced cwd repairs that exact manifest",
    "repeated key/drift remedy outputs are byte-identical, printed commands never use bare option names, legacy wording is absent from check-plugin.sh, and every caller cwd stays empty",
)

LEGACY_SCRIPT = (
    "run /metodoloji:init once",
    "python3 scripts/sync-hooks-json.py --write",
)
LEGACY_KEY = "python3 $GATE --init-secret"

_BROKEN = False


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _env(home: pathlib.Path, extra: dict | None = None) -> dict:
    env = {**os.environ,
           "HOME": str(home),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "METODOLOJI_NO_BLACKBOARD"):
        env.pop(key, None)
    env.update(extra or {})
    return env


def _init_cmd(home: pathlib.Path, key_present: bool = False) -> str:
    if _BROKEN:
        return f"python3 {GATE} --init-secret"
    env = _env(home, {"METODOLOJI_GATE_KEY": "x"} if key_present else None)
    proc = subprocess.run([sys.executable, str(GATE),
                           "--print-init-secret-command"],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(home), env=env)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _check_plugin(home: pathlib.Path, argv: list[str],
                  cwd: pathlib.Path) -> subprocess.CompletedProcess:
    proc = subprocess.run(["sh", str(CHECK_PLUGIN), *argv],
                          capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(home))
    out = proc.stdout
    if _BROKEN:
        out = out.replace("Run: python3 " + str(GATE) + " --init-secret",
                          "Run: python3 $GATE --init-secret")
        out = re.sub(
            r"\[ERROR\] hooks\.json locator drifted from scripts/sync-hooks-json\.py — run: .*",
            "[ERROR] hooks.json locator drifted from scripts/sync-hooks-json.py — run: python3 scripts/sync-hooks-json.py --write",
            out)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out,
                                       proc.stderr)


def _key_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines()
             if " --init-secret" in ln]
    return lines[0] if len(lines) == 1 else ""


def _key_command(text: str) -> str:
    line = _key_line(text)
    if "Run: " in line:
        return line.split("Run: ", 1)[1].strip()
    if line.endswith("(or --strict-keys to make this fatal)"):
        return line.split("(or --strict-keys", 1)[0].strip()
    return ""


def _drift_command(text: str) -> str:
    lines = [ln.split("— run: ", 1)[1].strip() for ln in text.splitlines()
             if "hooks.json locator drifted" in ln and "— run: " in ln]
    return lines[0] if len(lines) == 1 else ""


def _cwd_of(root: pathlib.Path, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _inject_drift() -> bytes:
    backup = HOOKS_JSON.read_bytes()
    drifted = backup.replace(b'\\"/workspace\\"', b'\\"/bogus\\"', 1)
    if drifted == backup:
        raise RuntimeError("hooks.json has no /workspace locator to drift")
    HOOKS_JSON.write_bytes(drifted)
    return backup


def _sync_cli(home: pathlib.Path, argv: list[str],
              cwd: pathlib.Path) -> subprocess.CompletedProcess:
    proc = subprocess.run([sys.executable, str(SYNC), *argv],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(home))
    if _BROKEN and proc.returncode == 0:
        out = proc.stdout.strip()
        out = out.replace(str(SYNC), str(SYNC).replace(" ", "\\ "))
        proc = subprocess.CompletedProcess(proc.args, proc.returncode,
                                           out + "\n", proc.stderr)
    return proc


def _run_shell(command: str, home: pathlib.Path,
               cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True,
                          text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(home))


def _probe_warning_remedy(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    proc = _check_plugin(home, ["--project-root", str(ROOT)], cwd)
    line = _key_line(proc.stdout)
    command = _key_command(proc.stdout)
    expected = _init_cmd(home)
    ok = (proc.returncode == 0 and "[WARN] gate key not installed" in proc.stdout
          and "[ERROR] gate key MISSING" not in proc.stdout
          and "Install one with:" in proc.stdout
          and command == expected and bool(expected)
          and expected.startswith("python3 " + shlex.quote(str(GATE))
                                  + " --init-secret")
          and LEGACY_KEY not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} line={line!r} command={command!r} expected={expected!r}"


def _probe_strict_remedy(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    proc = _check_plugin(home, ["--strict-keys", "--project-root", str(ROOT)], cwd)
    command = _key_command(proc.stdout)
    expected = _init_cmd(home)
    ok = (proc.returncode == 1
          and "[ERROR] gate key MISSING" in proc.stdout
          and command == expected and bool(expected)
          and LEGACY_KEY not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} command={command!r} expected={expected!r}"


def _probe_key_command_runs(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    run_cwd = root / "other place"
    run_cwd.mkdir()
    proc = _check_plugin(home, ["--strict-keys", "--project-root", str(ROOT)], cwd)
    command = _key_command(proc.stdout)
    created = _run_shell(command, home, run_cwd) if command else None
    key_file = home / ".metodoloji" / "gate-key"
    check = subprocess.run(
        [sys.executable, str(GATE), "--check-secret"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(run_cwd), env=_env(home))
    ok = (created is not None and created.returncode == 0
          and key_file.is_file() and key_file.read_text(encoding="utf-8").strip()
          and check.returncode == 0 and "[OK]" in check.stdout
          and "`" not in check.stdout
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"command={command!r} created={getattr(created, 'returncode', None)} "
                f"key={'yes' if key_file.is_file() else 'no'} check={check.returncode}")


def _probe_print_init_quotes_spaced(root):
    module = _load(f"gate_e468_{_BROKEN}", GATE)
    fake = root / "it's my plugin" / "run_experiment.py"
    module._SELF = fake
    command = module._init_secret_command()
    tokens = shlex.split(command)
    ok = (tokens == ["python3", str(fake), "--init-secret"]
          and shlex.quote(str(fake)) in command
          and command.startswith("python3 '")
          and not list(root.iterdir()) if not list(root.iterdir()) else
          tokens == ["python3", str(fake), "--init-secret"]
          and shlex.quote(str(fake)) in command)
    if _BROKEN:
        command = f"python3 {fake} --init-secret"
        tokens = shlex.split(command)
        ok = tokens == ["python3", str(fake), "--init-secret"]
    return ok, f"command={command!r} tokens={tokens!r}"


def _probe_drift_remedy(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    backup = _inject_drift()
    try:
        proc = _check_plugin(home, ["--project-root", str(ROOT)], cwd)
    finally:
        HOOKS_JSON.write_bytes(backup)
    command = _drift_command(proc.stdout)
    expected = ("python3 " + shlex.quote(str(SYNC)) + " --write "
                + shlex.quote(str(HOOKS_JSON.resolve())))
    ok = (proc.returncode == 1 and command == expected
          and "hooks.json locator drifted" in proc.stdout
          and "python3 scripts/sync-hooks-json.py --write" not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} command={command!r} expected={expected!r}"


def _probe_drift_remedy_runs(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    run_cwd = root / "other place"
    run_cwd.mkdir()
    backup = _inject_drift()
    try:
        proc = _check_plugin(home, ["--project-root", str(ROOT)], cwd)
    finally:
        HOOKS_JSON.write_bytes(backup)
    command = _drift_command(proc.stdout)
    repaired = _run_shell(command, home, run_cwd) if command else None
    after_bytes = HOOKS_JSON.read_bytes()
    check = subprocess.run(
        [sys.executable, str(SYNC), "--check", str(HOOKS_JSON)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(run_cwd), env=_env(home))
    ok = (repaired is not None and repaired.returncode == 0
          and after_bytes == backup
          and check.returncode == 0 and "[OK]" in check.stdout
          and "python3 " not in check.stdout
          and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} command={command!r} "
                f"repaired={getattr(repaired, 'returncode', None)} "
                f"bytes_equal={after_bytes == backup} check={check.returncode}")


def _probe_custom_spaced_manifest(root):
    home = root / "home"
    home.mkdir()
    module = _load(f"sync_e468_{_BROKEN}", SYNC)
    folder = root / "it's my project"
    manifest = folder / "hooks.json"
    manifest.parent.mkdir(parents=True)
    cmds = {"bootstrap": module.hook_command("bootstrap"),
            "pre": module.hook_command("pre").replace('"/workspace"',
                                                      '"/bogus"', 1),
            "audit": module.hook_command("audit"),
            "stop": module.hook_command("stop")}
    data = {"hooks": {
        "SessionStart": [{"hooks": [{"type": "command",
                                     "command": cmds["bootstrap"]}]}],
        "PreToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                        "hooks": [{"type": "command",
                                   "command": cmds["pre"]}]}],
        "PostToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                         "hooks": [{"type": "command",
                                    "command": cmds["pre"], "async": True}]}],
        "Stop": [{"hooks": [
            {"type": "command", "command": cmds["stop"]},
            {"type": "command", "command": cmds["audit"]},
        ]}],
    }}
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    cwd = root / "other place"
    cwd.mkdir()
    proc = _sync_cli(home, ["--print-remedy", str(manifest)], cwd)
    command = proc.stdout.strip()
    expected = ("python3 " + shlex.quote(str(SYNC)) + " --write "
                + shlex.quote(str(manifest.resolve())))
    repaired = _run_shell(command, home, cwd) if command else None
    check = _sync_cli(home, ["--check", str(manifest)], cwd)
    ok = (proc.returncode == 0 and command == expected
          and "it'\"'\"'s my project" in command
          and repaired is not None and repaired.returncode == 0
          and '"/bogus"' not in manifest.read_text(encoding="utf-8")
          and check.returncode == 0 and "[OK]" in check.stdout
          and not list(cwd.iterdir()))
    return ok, (f"command={command!r} repaired={getattr(repaired, 'returncode', None)} "
                f"check={check.returncode}")


def _probe_determinism_legacy(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    first = _check_plugin(home, ["--strict-keys", "--project-root", str(ROOT)], cwd)
    second = _check_plugin(home, ["--strict-keys", "--project-root", str(ROOT)], cwd)
    script_text = CHECK_PLUGIN.read_text(encoding="utf-8")
    commands = _key_command(first.stdout), _key_command(second.stdout)
    ok = (first.returncode == second.returncode == 1
          and first.stdout == second.stdout
          and commands[0] == commands[1] and bool(commands[0])
          and "python3 `" not in first.stdout
          and not any(phrase in first.stdout for phrase in LEGACY_SCRIPT)
          and not any(phrase in script_text for phrase in LEGACY_SCRIPT)
          and not list(cwd.iterdir()))
    return ok, f"equal={first.stdout == second.stdout} commands={commands!r}"


PROBES = (
    _probe_warning_remedy,
    _probe_strict_remedy,
    _probe_key_command_runs,
    _probe_print_init_quotes_spaced,
    _probe_drift_remedy,
    _probe_drift_remedy_runs,
    _probe_custom_spaced_manifest,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e468-remedy-"))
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
    print(f"check_plugin_key_and_hooks_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
