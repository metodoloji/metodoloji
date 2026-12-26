#!/usr/bin/env python3
"""bench_sync_hooks_json_usage_remedy_quoting_root_anchoring — do sync-hooks-json usage refusals print runnable remedies?

    python3 scripts/bench/bench_sync_hooks_json_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-528/raw/samples.jsonl
    python3 scripts/bench/bench_sync_hooks_json_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a no-argument refusal prints the exact quoted anchored --check command carrying the resolved default manifest, keeps the required-action diagnosis, drops the bare usage block, exits 2, and leaves the caller cwd empty
  2. conflicting actions keep the first supplied action and drop later actions and an unknown flag, print exact quoted anchored commands with the resolved supplied manifest, keep the mutual-exclusion diagnosis, drop the bare usage block, and leave caller cwds empty
  3. an explicit action value and extra positional arguments drop the value/extra argument, keep the first action and first manifest, print exact quoted anchored commands, keep the ignored/unrecognized diagnoses, drop the bare usage block, and leave caller cwds empty
  4. executing the printed --write refusal remedy from another spaced cwd repairs a drifted custom manifest, and executing its printed --check refusal remedy from another spaced cwd exits 0 command-free while caller cwds stay empty
  5. a copied plugin at a spaced/apostrophe path quotes its own sync-hooks-json.py and executes its printed check command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, keeps benign valid output and the missing-manifest error command-free, and leaves caller cwds empty
  6. unknown-flag refusals with a relative manifest path resolve the manifest against the caller cwd, anchor the script at its absolute path, and execute the printed check command from another spaced cwd
  7. repeated usage refusals across two spaced/apostrophe manifests are byte-identical per manifest, differ between manifests, anchor each at its own resolved manifest, and leave caller cwds empty

`--broken` copies the script with its top-level parser restored to plain
`argparse.ArgumentParser`, reproducing the pre-fix bare usage block and
command-free refusal.

The metric is `sync_hooks_json_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "sync-hooks-json.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"

PRODUCT_PARSER = (
    '    ap = _AnchoredParser(description="Regenerate/verify hooks.json dispatch commands")'
)
LEGACY_PARSER = (
    '    ap = argparse.ArgumentParser(description="Regenerate/verify hooks.json dispatch commands")'
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _manifest(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HOOKS_JSON, path)
    return path.resolve()


def _quote(arg) -> str:
    return shlex.quote(str(arg))


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", _quote(script.resolve())]
        + [_quote(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]*sync-hooks-json\.py[^`\n]+?)`", text)]


def _legacy(text: str) -> bool:
    return ("usage: sync-hooks-json.py" in text
            or "sync-hooks-json.py: error:" in text)


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run(command: str, cwd: pathlib.Path):
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())


def _copied_plugin(root, *, broken: bool) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a copied sync plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        if PRODUCT_PARSER not in text:
            raise AssertionError("sync-hooks-json parser changed; update the bench control")
        text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "sync-hooks-json.py").write_text(text, encoding="utf-8")
    hooks = plugin / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HOOKS_JSON, hooks / "hooks.json")
    return scripts / "sync-hooks-json.py"


def _script(root=None) -> pathlib.Path:
    if _BROKEN:
        return _copied_plugin(root, broken=True)
    return SCRIPT


def _default_manifest(script: pathlib.Path) -> pathlib.Path:
    return (script.resolve().parent.parent / "hooks" / "hooks.json").resolve()


def _probe_missing_action(root):
    script = _script(root)
    cwd = _cwd(root, "caller it's cwd")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    commands = _commands(out)
    expected = _expected(script, ["--check", str(_default_manifest(script))])
    ok = (proc.returncode == 2 and commands == [expected]
          and "one of the arguments --write --check --print-remedy is required" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={commands == [expected]} "
                f"legacy={_legacy(out)} cwd_empty={not list(cwd.iterdir())}")


def _probe_conflicting_actions(root):
    script = _script(root)
    manifest = _manifest(root, "project it's spaced/hooks.json")
    cwd = _cwd(root, "caller it's cwd")
    cases = (
        (["--write", "--check", "--bogus", str(manifest)], "--write",
         "not allowed with argument --write"),
        (["--check", "--write", "--print-remedy", str(manifest)], "--check",
         "not allowed with argument --check"),
    )
    details = []
    all_ok = True
    for args, action, diagnosis in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected(script, [action, str(manifest.resolve())])
        ok = (proc.returncode == 2 and commands == [expected]
              and diagnosis in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_equals_and_extra_args(root):
    script = _script(root)
    manifest = _manifest(root, "equals it's manifest.json")
    cwd = _cwd(root, "equals caller it's cwd")
    cases = (
        (["--write=yes", str(manifest)], "--write", str(manifest),
         "ignored explicit argument 'yes'"),
        (["--check", str(manifest), "extra-extra.json"], "--check",
         str(manifest.resolve()), "unrecognized arguments: extra-extra.json"),
        (["--check", "--bogus", str(manifest)], "--check", str(manifest.resolve()),
         "unrecognized arguments: --bogus"),
    )
    details = []
    all_ok = True
    for args, action, target, diagnosis in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected(script, [action, target])
        ok = (proc.returncode == 2 and commands == [expected]
              and diagnosis in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_remedies(root):
    script = _script(root)
    manifest = _manifest(root, "execute it's manifest/hooks.json")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    command = data["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    data["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = command.replace(
        '"/workspace"', '"/bogus"', 1)
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    cwd = _cwd(root, "execute it's cwd")
    cwd2 = _cwd(root, "execute second it's cwd")
    cwd3 = _cwd(root, "execute third it's cwd")

    refusal = _cli(script, ["--write", "--check", str(manifest)], cwd)
    commands = _commands(refusal.stderr + refusal.stdout)
    repair = _run(commands[0], cwd2) if len(commands) == 1 else None
    repaired = (repair is not None and repair.returncode == 0
                and "regenerated" in repair.stdout)

    check_refusal = _cli(script, ["--bogus", str(manifest)], cwd)
    check_commands = _commands(check_refusal.stderr + check_refusal.stdout)
    check = _run(check_commands[0], cwd3) if len(check_commands) == 1 else None
    checked = (check is not None and check.returncode == 0
               and "[OK]" in check.stdout
               and "`" not in check.stdout + check.stderr
               and not _commands(check.stdout + check.stderr))

    ok = (refusal.returncode == 2 and repaired and check_refusal.returncode == 2
          and checked
          and not list(cwd.iterdir()) and not list(cwd2.iterdir())
          and not list(cwd3.iterdir()))
    return ok, (f"refusal={refusal.returncode} repaired={repaired} "
                f"checked={checked} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(cwd2.iterdir()) and not list(cwd3.iterdir())}")


def _probe_copied_plugin(root):
    copied = _script(root)
    cwd = _cwd(root, "copied caller it's cwd")
    refusal = _cli(copied, [], cwd)
    out = refusal.stderr + refusal.stdout
    commands = _commands(out)
    expected = _expected(copied, ["--check", str(_default_manifest(copied))])
    quoted = (refusal.returncode == 2 and commands == [expected]
              and "one of the arguments --write --check --print-remedy is required" in out
              and not _legacy(out) and not list(cwd.iterdir()))

    run_cwd = _cwd(root, "copied execute it's cwd")
    executed = False
    if len(commands) == 1:
        run = _run(commands[0], run_cwd)
        executed = (run.returncode == 0
                    and "[OK]" in run.stdout
                    and "`" not in run.stdout + run.stderr
                    and not _commands(run.stdout + run.stderr)
                    and not list(run_cwd.iterdir()))

    live = SCRIPT.read_text(encoding="utf-8")
    helper = (
        "class _AnchoredParser(argparse.ArgumentParser):" in live
        and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
        and PRODUCT_PARSER in live
    )
    legacy_absent = LEGACY_PARSER not in live

    manifest = _manifest(root, "benign it's manifest.json")
    benign = _cli(SCRIPT, ["--check", str(manifest)], cwd)
    clean = (
        benign.returncode == 0
        and "[OK]" in benign.stdout
        and "`" not in benign.stdout + benign.stderr
        and not _commands(benign.stdout + benign.stderr)
        and not list(cwd.iterdir())
    )

    missing = _cli(SCRIPT, ["--check", str(pathlib.Path(root) / "missing.json")], cwd)
    missing_clean = (
        missing.returncode == 1
        and "ERROR: manifest not found" in missing.stdout + missing.stderr
        and "`" not in missing.stdout + missing.stderr
        and not _commands(missing.stdout + missing.stderr)
        and not list(cwd.iterdir())
    )
    ok = (quoted and executed and helper and legacy_absent and clean and missing_clean)
    return ok, (f"quoted={quoted} executed={executed} helper={helper} "
                f"legacy_absent={legacy_absent} clean={clean} missing_clean={missing_clean}")


def _probe_relative_manifest(root):
    script = _script(root)
    cwd = _cwd(root, "relative caller it's cwd")
    relative = pathlib.Path("relative it's hooks.json")
    target = cwd / relative
    shutil.copy2(HOOKS_JSON, target)
    proc = _cli(script, ["--bogus", str(relative)], cwd)
    out = proc.stderr + proc.stdout
    commands = _commands(out)
    expected = _expected(script, ["--check", str(target.resolve())])
    run_cwd = _cwd(root, "relative execute it's cwd")
    run = _run(commands[0], run_cwd) if len(commands) == 1 else None
    ran = (run is not None and run.returncode == 0
           and "[OK]" in run.stdout
           and not _commands(run.stdout + run.stderr)
           and not list(run_cwd.iterdir()))
    ok = (proc.returncode == 2 and commands == [expected]
          and "one of the arguments --write --check --print-remedy is required" in out
          and not _legacy(out) and ran and not list(run_cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={commands == [expected]} "
                f"ran={ran} legacy={_legacy(out)}")


def _probe_determinism(root):
    script = _script(root)
    manifest_a = _manifest(root, "first usage it's project/hooks.json")
    manifest_b = _manifest(root, "second usage it's project/hooks.json")
    cwd_a = _cwd(root, "first usage it's cwd")
    cwd_b = _cwd(root, "second usage it's cwd")

    first_a = _cli(script, ["--bogus", str(manifest_a)], cwd_a)
    second_a = _cli(script, ["--bogus", str(manifest_a)], cwd_a)
    first_b = _cli(script, ["--bogus", str(manifest_b)], cwd_b)
    out_a1 = first_a.stderr + first_a.stdout
    out_a2 = second_a.stderr + second_a.stdout
    out_b1 = first_b.stderr + first_b.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    expected_a = _expected(script, ["--check", str(manifest_a.resolve())])
    expected_b = _expected(script, ["--check", str(manifest_b.resolve())])
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (
        str(manifest_a.resolve()) in tokens_a
        and str(manifest_b.resolve()) not in tokens_a
        and str(manifest_b.resolve()) in tokens_b
        and str(manifest_a.resolve()) not in tokens_b
        and not _legacy(out_a1) and not _legacy(out_b1)
    )
    deterministic = (
        first_a.returncode == second_a.returncode == first_b.returncode == 2
        and out_a1 == out_a2 and out_a1 != out_b1
        and cmd_a == [expected_a] and cmd_b == [expected_b]
        and isolated
        and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())
    )
    return deterministic, (
        f"deterministic={deterministic} isolated={isolated} "
        f"cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (
    _probe_missing_action,
    _probe_conflicting_actions,
    _probe_equals_and_extra_args,
    _probe_execute_remedies,
    _probe_copied_plugin,
    _probe_relative_manifest,
    _probe_determinism,
)

PROBE_NAMES = (
    "a no-argument refusal prints the exact quoted anchored --check command carrying the resolved default manifest, keeps the required-action diagnosis, drops the bare usage block, exits 2, and leaves the caller cwd empty",
    "conflicting actions keep the first supplied action and drop later actions and an unknown flag, print exact quoted anchored commands with the resolved supplied manifest, keep the mutual-exclusion diagnosis, drop the bare usage block, and leave caller cwds empty",
    "an explicit action value and extra positional arguments drop the value/extra argument, keep the first action and first manifest, print exact quoted anchored commands, keep the ignored/unrecognized diagnoses, drop the bare usage block, and leave caller cwds empty",
    "executing the printed --write refusal remedy from another spaced cwd repairs a drifted custom manifest, and executing its printed --check refusal remedy from another spaced cwd exits 0 command-free while caller cwds stay empty",
    "a copied plugin at a spaced/apostrophe path quotes its own sync-hooks-json.py and executes its printed check command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, keeps benign valid output and the missing-manifest error command-free, and leaves caller cwds empty",
    "unknown-flag refusals with a relative manifest path resolve the manifest against the caller cwd, anchor the script at its absolute path, and execute the printed check command from another spaced cwd",
    "repeated usage refusals across two spaced/apostrophe manifests are byte-identical per manifest, differ between manifests, anchor each at its own resolved manifest, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e528-sync-hooks-usage-"))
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
    print("sync_hooks_json_usage_remedy_quoting_root_anchoring_accuracy="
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
