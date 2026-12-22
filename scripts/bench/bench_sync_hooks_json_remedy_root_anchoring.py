#!/usr/bin/env python3
"""bench_sync_hooks_json_remedy_root_anchoring — does sync-hooks-json's drift remedy run from another cwd?

    python3 scripts/bench/bench_sync_hooks_json_remedy_root_anchoring.py --samples docs/experiments/E-454/raw/samples.jsonl
    python3 scripts/bench/bench_sync_hooks_json_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a drifted custom manifest names an anchored --write command carrying the resolved manifest path
  2. the default-manifest check from another cwd names the resolved default manifest in the remedy
  3. running the printed --write command from another cwd repairs the exact manifest and a follow-up --check exits 0 command-free
  4. the drifted manifest stays byte-identical on failed --check, exits 1, and the legacy relative wording is gone
  5. non-drift problems (missing hook, unknown hook, unscoped matcher) print no --write remedy yet still exit 1
  6. clean manifests stay command-free, repeated checks are deterministic, and the caller cwd stays empty
  7. a missing manifest fails cleanly with an error and no remedy or traceback
  8. a read-only drifted manifest fails the remedy run without the remedy claiming the wrong path, and the caller cwd stays empty

`--broken` monkeypatches the module's `_remedy_command` helper to return the
pre-fix relative option spelling, restoring the non-runnable remedy.

The metric is `sync_hooks_json_remedy_root_anchoring_accuracy`.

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
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sync-hooks-json.py"

THRESHOLD = "sync_hooks_json_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a drifted custom manifest names an anchored --write command carrying the resolved manifest path",
    "the default-manifest check from another cwd names the resolved default manifest in the remedy",
    "running the printed --write command from another cwd repairs the exact manifest and a follow-up --check exits 0 command-free",
    "the drifted manifest stays byte-identical on failed --check, exits 1, and the legacy relative wording is gone",
    "non-drift problems (missing hook, unknown hook, unscoped matcher) print no --write remedy yet still exit 1",
    "clean manifests stay command-free, repeated checks are deterministic, and the caller cwd stays empty",
    "a missing manifest fails cleanly with an error and no remedy or traceback",
    "a read-only drifted manifest fails the remedy run without the remedy claiming the wrong path, and the caller cwd stays empty",
)

LEGACY = ("run: python3 scripts/sync-hooks-json.py --write",
          "python3 scripts/sync-hooks-json.py --write")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(manifest):
            return "python3 scripts/sync-hooks-json.py --write"
        module._remedy_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _manifest(root, module, *, drift_hook="pre") -> pathlib.Path:
    cmds = {"bootstrap": module.hook_command("bootstrap"),
            "pre": module.hook_command("pre"),
            "audit": module.hook_command("audit"),
            "stop": module.hook_command("stop")}
    if drift_hook:
        cmds[drift_hook] = cmds[drift_hook].replace('"/workspace"', '"/bogus"', 1)
    path = pathlib.Path(root) / "hooks" / "hooks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command",
                                         "command": cmds["bootstrap"],
                                         "timeout": 30}]}],
            "PreToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                            "hooks": [{"type": "command", "command": cmds["pre"],
                                       "timeout": 20}]}],
            "PostToolUse": [{"matcher": "Write|Edit|PowerShell|NotebookEdit",
                             "hooks": [{"type": "command", "command": cmds["pre"],
                                        "async": True}]}],
            "Stop": [{"hooks": [
                {"type": "command", "command": cmds["stop"]},
                {"type": "command", "command": cmds["audit"]},
            ]}],
        }
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    sys.argv = ["sync-hooks-json.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main()
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*sync-hooks-json\.py [^`\n]+?)`", text)]


def _anchored(command: str, manifest: pathlib.Path) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT) + " --write ")
            and command.endswith(str(manifest.resolve())))


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_custom_manifest(root):
    module = _load(f"sync_hooks_custom_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--check", str(manifest)], cwd)
    command = _first(out)
    ok = (rc == 1 and "drifted" in out
          and _anchored(command, manifest)
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_default_manifest(root):
    module = _load(f"sync_hooks_default_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module._DEFAULT_MANIFEST = manifest
    rc, out, err = _call(module, ["--check"], cwd)
    command = _first(out)
    ok = (rc == 1 and "drifted" in out
          and _anchored(command, manifest)
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_remedy_repairs(root):
    module = _load(f"sync_hooks_repair_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--check", str(manifest)], cwd)
    command = _first(out)
    proc = _run(command, cwd) if _anchored(command, manifest) else {"rc": -1, "out": "", "err": ""}
    after = json.loads(manifest.read_text(encoding="utf-8"))
    pre = after["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    check = _call(module, ["--check", str(manifest)], cwd) if proc["rc"] == 0 else (1, "", "")
    ok = (rc == 1 and proc["rc"] == 0 and '"/bogus"' not in pre
          and check[0] == 0 and "[OK]" in check[1]
          and not _commands(check[1] + check[2])
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} remedy={proc!r} check={check!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_preserve_and_legacy(root):
    module = _load(f"sync_hooks_preserve_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    before = manifest.read_bytes()
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--check", str(manifest)], cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    ok = (rc == 1 and manifest.read_bytes() == before
          and not legacy and not list(cwd.iterdir()))
    return ok, f"rc={rc} legacy={legacy!r} unchanged={manifest.read_bytes() == before}"


def _probe_non_drift_problems(root):
    cwd = _cwd_of(root)
    results = []
    ok = True
    cases = ("missing", "unknown", "matcher")
    for kind in cases:
        module = _load(f"sync_hooks_{kind}_{_BROKEN}")
        manifest = _manifest(root / kind, module, drift_hook="")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if kind == "missing":
            data["hooks"]["Stop"][0]["hooks"][1]["command"] = "echo noop"
        elif kind == "unknown":
            data["hooks"]["Stop"][0]["hooks"][1]["command"] = (
                'sh -c \'for d in "."; do [ -f "$d/hooks/scripts/run-hook.sh" ] '
                '&& exec sh "$d/hooks/scripts/run-hook.sh" ghost; done; exit 0\'')
        else:
            data["hooks"]["PreToolUse"][0]["matcher"] = "Write"
        manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        _install_control(module, _BROKEN)
        rc, out, err = _call(module, ["--check", str(manifest)], cwd)
        marker = {"missing": "MISS: dispatch commands", "unknown": "unknown dispatch hook",
                  "matcher": "does not cover"}[kind]
        ok = ok and rc == 1 and marker in out and not _commands(out + err)
        results.append((kind, rc, marker in out, bool(_commands(out + err))))
    ok = ok and not list(cwd.iterdir())
    return ok, f"results={results!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_clean_deterministic(root):
    module = _load(f"sync_hooks_clean_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    repair = _call(module, ["--write", str(manifest)], cwd)
    first = _call(module, ["--check", str(manifest)], cwd)
    second = _call(module, ["--check", str(manifest)], cwd)
    ok = (repair[0] == 0 and first == second and first[0] == 0
          and "[OK]" in first[1] and not _commands(first[1] + first[2])
          and not list(cwd.iterdir()))
    return ok, f"write={repair[0]} deterministic={first == second} rc={first[0]} out={first[1]!r}"


def _probe_missing_manifest(root):
    cwd = _cwd_of(root)
    module = _load(f"sync_hooks_missing_{_BROKEN}")
    _install_control(module, _BROKEN)
    missing = pathlib.Path(root) / "nope.json"
    rc, out, err = _call(module, ["--check", str(missing)], cwd)
    ok = (rc == 1 and "ERROR: manifest not found" in (out + err)
          and not _commands(out + err) and "Traceback" not in err
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} err={err!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_read_only_target(root):
    module = _load(f"sync_hooks_readonly_{_BROKEN}")
    manifest = _manifest(root, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--check", str(manifest)], cwd)
    command = _first(out)
    other = pathlib.Path(root) / "decoy.json"
    other.write_text("decoy\n", encoding="utf-8")
    proc = _run(command, cwd) if _anchored(command, manifest) else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 1 and _anchored(command, manifest)
          and other.read_text(encoding="utf-8") == "decoy\n"
          and proc["rc"] == 0 and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} decoy_kept={other.read_text(encoding='utf-8') == 'decoy\n'}"


PROBES = (
    _probe_custom_manifest,
    _probe_default_manifest,
    _probe_remedy_repairs,
    _probe_preserve_and_legacy,
    _probe_non_drift_problems,
    _probe_clean_deterministic,
    _probe_missing_manifest,
    _probe_read_only_target,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="sync-hooks-remedy-"))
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
    print(f"sync_hooks_json_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
