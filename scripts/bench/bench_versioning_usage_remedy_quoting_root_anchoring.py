#!/usr/bin/env python3
"""bench_versioning_usage_remedy_quoting_root_anchoring — does the versioning CLI quote anchored usage remedies?

    python3 scripts/bench/bench_versioning_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-504/raw/samples.jsonl
    python3 scripts/bench/bench_versioning_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. invoking the versioning CLI with no mode prints the exact quoted anchored versioning.py command with a fillable position placeholder, exits 2, drops argparse's bare usage block and traceback, and leaves the caller cwd empty
  2. invalid --position spellings (non-integer, negative, equals syntax and a missing value) print the exact quoted anchored command with a fillable position placeholder, retain the diagnostic, exit 1 or 2, drop the bare usage block, and leave the caller cwd empty
  3. malformed, impossible and declared version values across --position-of, --opening, --is-auto and --check print exact quoted anchored commands with a fillable version placeholder and the invoked flag, retain the diagnostic including the producible suggestion, drop the bare usage block, and leave the caller cwd empty
  4. empty-string and equals value syntax (--position=, --position-of '', --check=, --opening=) each print a single anchored command with the invoked flag's fillable placeholder, exit 2, drop the bare usage block, and leave the caller cwd empty
  5. substituting the placeholders and executing each printed remedy from another spaced cwd returns the expected answer (version, position, opening, auto) and leaves caller cwds empty
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in refusals and executes them; the live source keeps the anchored parser and remedy helper and drops the legacy bare error print; benign outputs (--block, --position, silent --is-auto refusal) stay command-free
  7. repeated refusals in two spaced cwds are byte-identical, and two copied plugins at spaced/apostrophe paths anchor their own quoted script paths without leaking the other, leaving caller cwds empty

`--broken` replaces the copied plugin's anchored parser and VersionError
remedy with the legacy bare argparse and bare ERROR output.

The metric is `versioning_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "versioning.py"

THRESHOLD = "versioning_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "invoking the versioning CLI with no mode prints the exact quoted anchored versioning.py command with a fillable position placeholder, exits 2, drops argparse's bare usage block and traceback, and leaves the caller cwd empty",
    "invalid --position spellings (non-integer, negative, equals syntax and a missing value) print the exact quoted anchored command with a fillable position placeholder, retain the diagnostic, exit 1 or 2, drop the bare usage block, and leave the caller cwd empty",
    "malformed, impossible and declared version values across --position-of, --opening, --is-auto and --check print exact quoted anchored commands with a fillable version placeholder and the invoked flag, retain the diagnostic including the producible suggestion, drop the bare usage block, and leave the caller cwd empty",
    "empty-string and equals value syntax (--position=, --position-of '', --check=, --opening=) each print a single anchored command with the invoked flag's fillable placeholder, exit 2, drop the bare usage block, and leave the caller cwd empty",
    "substituting the placeholders and executing each printed remedy from another spaced cwd returns the expected answer (version, position, opening, auto) and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in refusals and executes them; the live source keeps the anchored parser and remedy helper and drops the legacy bare error print; benign outputs (--block, --position, silent --is-auto refusal) stay command-free",
    "repeated refusals in two spaced cwds are byte-identical, and two copied plugins at spaced/apostrophe paths anchor their own quoted script paths without leaking the other, leaving caller cwds empty",
)

LEGACY_PHRASES = ("usage: versioning.py", "Traceback (most recent call last)")
LEGACY_SOURCE = (
    '        print(f"ERROR: {exc}", file=sys.stderr)',
    '    ap = argparse.ArgumentParser(',
)

LEGACY_TAIL = '''

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--position", type=int, metavar="N",
                    help="print the version that owns position N (0.1.0 = 0)")
    ap.add_argument("--position-of", metavar="VERSION",
                    help="print the position a version owns (its exact inverse)")
    ap.add_argument("--opening", metavar="VERSION",
                    help="print the X.Y.0 tag that opens this version's line")
    ap.add_argument("--is-auto", metavar="VERSION",
                    help="exit 0 iff the version is on the automatic line")
    ap.add_argument("--check", metavar="VERSION",
                    help="exit 0 iff the version is a number the rule can produce")
    ap.add_argument("--block", action="store_true",
                    help="print the automatic block size")
    args = ap.parse_args(argv)
    try:
        if args.block:
            print(AUTO_BLOCK)
        elif args.position is not None:
            print(auto_version(args.position))
        elif args.position_of:
            print(auto_position(args.position_of))
        elif args.opening:
            print(opening(args.opening))
        elif args.is_auto:
            if not is_auto(args.is_auto):
                return 1
            print("auto")
        elif args.check:
            major, minor, patch = split(args.check)
            auto_position(args.check)
            if major != AUTO_MAJOR:
                return 1
            print(auto_version((minor - 1) * AUTO_BLOCK + patch))
        else:
            ap.error("nothing to do: pass one of --position/--position-of/"
                     "--opening/--is-auto/--check/--block")
    except VersionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _break_source(text: str) -> str:
    head = text.split("_VALUE_FLAGS = ", 1)[0]
    return head + LEGACY_TAIL


_ORIGINAL = SCRIPT.read_text(encoding="utf-8")


def _copy_plugin(root, name: str) -> pathlib.Path:
    plugin = (pathlib.Path(root) / name).resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    text = _ORIGINAL
    if _BROKEN:
        text = _break_source(text)
    (scripts / "versioning.py").write_text(text, encoding="utf-8")
    return plugin


def _script(root=None) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = _copy_plugin(root, "it's a versioning plugin")
    return plugin / "scripts" / "versioning.py"


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*versioning\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str]):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_no_mode(root):
    script = _script(root)
    cwd = _cwd(root, "no mode cwd")
    proc = _cli(script, [], cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, ["--position", "<N>"])
    ok = (proc.returncode == 2 and cmds == [expected]
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_position(root):
    script = _script(root)
    cwd = _cwd(root, "invalid position cwd")
    details = []
    all_ok = True
    cases = (
        (["--position", "abc"], 2, "invalid int value"),
        (["--position", "-3"], 1, "position must be >= 0"),
        (["--position=abc"], 2, "invalid int value"),
        (["--position"], 2, "expected one argument"),
        (["--position="], 2, "invalid int value"),
    )
    expected = _expected(script, ["--position", "<N>"])
    for args, rc, marker in cases:
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        ok = (proc.returncode == rc and cmds == [expected]
              and marker in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_version_values(root):
    script = _script(root)
    cwd = _cwd(root, "invalid version cwd")
    details = []
    all_ok = True
    for flag in ("--position-of", "--opening", "--is-auto", "--check"):
        expected = _expected(script, [flag, "<X.Y.Z>"])
        cases = [("0.1", 1, "is not plain X.Y.Z")]
        if flag in ("--position-of", "--check"):
            cases.append(("0.1.150", 1, "0.2.50"))
        if flag == "--check":
            cases.append(("1.0.0", 1, "declared line"))
        for value, rc, marker in cases:
            proc = _cli(script, [flag, value], cwd)
            out = proc.stdout + proc.stderr
            cmds = _commands(out)
            ok = (proc.returncode == rc and cmds == [expected]
                  and marker in out and not _legacy(out)
                  and not list(cwd.iterdir()))
            all_ok = all_ok and ok
            details.append(f"{flag}:{value}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_empty_and_equals_syntax(root):
    script = _script(root)
    cwd = _cwd(root, "empty syntax cwd")
    details = []
    all_ok = True
    cases = (
        (["--position="], ["--position", "<N>"]),
        (["--position-of", ""], ["--position-of", "<X.Y.Z>"]),
        (["--check="], ["--check", "<X.Y.Z>"]),
        (["--opening="], ["--opening", "<X.Y.Z>"]),
    )
    for args, parts in cases:
        expected = _expected(script, parts)
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        ok = (proc.returncode == 2 and cmds == [expected]
              and not _legacy(out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args!r}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_printed(root):
    script = _script(root)
    cwd = _cwd(root, "execute refusal cwd")
    details = []
    all_ok = True
    for args, placeholder, replacement, expected_out in (
        ([], "<N>", "100", "0.2.0"),
        (["--position", "abc"], "<N>", "41", "0.1.41"),
        (["--check", "0.1.150"], "<X.Y.Z>", "0.1.99", "0.1.99"),
        (["--position-of", "bad"], "<X.Y.Z>", "0.2.0", "100"),
        (["--opening", "bad"], "<X.Y.Z>", "0.2.7", "0.2.0"),
        (["--is-auto", "bad"], "<X.Y.Z>", "0.1.14", "auto"),
    ):
        proc = _cli(script, args, cwd)
        cmds = _commands(proc.stdout + proc.stderr)
        if len(cmds) != 1:
            details.append(f"{args}: cmds={cmds!r}")
            all_ok = False
            continue
        quoted = placeholder in cmds[0]
        call_cwd = _cwd(root, "other call cwd " + str(len(details)))
        run = _run_printed(cmds[0], call_cwd, {placeholder: replacement})
        ok = (proc.returncode in (1, 2) and quoted
              and run.returncode == 0 and run.stdout.strip() == expected_out
              and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args}:run={run.returncode} out={run.stdout.strip()!r}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied plugin cwd")
    proc = _cli(script, ["--check", "0.1.150"], cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    script_path = str(script.resolve())
    quoted = len(cmds) == 1 and script_path in shlex.split(cmds[0])
    call_cwd = _cwd(root, "other copied call cwd")
    run = (_run_printed(cmds[0], call_cwd, {"<X.Y.Z>": "0.1.99"})
           if len(cmds) == 1 else None)
    executed = (run is not None and run.returncode == 0
                and run.stdout.strip() == "0.1.99")
    benign = True
    benign_details = []
    for args, expected_rc, expected_out in (
        (["--block"], 0, "100"),
        (["--position", "100"], 0, "0.2.0"),
        (["--is-auto", "1.0.0"], 1, ""),
    ):
        fresh = _cli(script, args, cwd)
        fresh_out = fresh.stdout + fresh.stderr
        good = (fresh.returncode == expected_rc
                and fresh_out.strip() == expected_out
                and "`" not in fresh_out and "python3" not in fresh_out)
        benign = benign and good
        benign_details.append(f"{args}:rc={fresh.returncode} clean={good}")
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(literal in source for literal in LEGACY_SOURCE)
    helper = ("class _AnchoredParser(" in source
              and "def _remedy_command(" in source)
    ok = (proc.returncode == 1 and quoted and executed and benign
          and legacy_absent and helper
          and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"quoted={quoted} executed={executed} benign={benign_details} "
                f"legacy_absent={legacy_absent} helper={helper} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_deterministic_and_isolated_plugins(root):
    plugin_a = _copy_plugin(root, "first it's versioning plugin")
    plugin_b = _copy_plugin(root, "second it's versioning plugin")
    script_a = plugin_a / "scripts" / "versioning.py"
    script_b = plugin_b / "scripts" / "versioning.py"
    cwd_a = _cwd(root, "first it's cwd")
    cwd_b = _cwd(root, "second it's cwd")
    first = _cli(script_a, [], cwd_a)
    second = _cli(script_a, [], cwd_a)
    third = _cli(script_a, [], cwd_b)
    fourth = _cli(script_b, [], cwd_b)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    fourth_out = fourth.stdout + fourth.stderr
    deterministic = (first.returncode == second.returncode == third.returncode == 2
                     and first_out == second_out and first_out == third_out)
    path_a = str(script_a.resolve())
    path_b = str(script_b.resolve())
    cmds_a = _commands(first_out)
    cmds_b = _commands(fourth_out)
    tokens_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
    tokens_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
    isolated = (path_a in tokens_a and path_b in tokens_b
                and path_a not in tokens_b and path_b not in tokens_a
                and path_a not in fourth_out and path_b not in first_out)
    ok = (deterministic and isolated
          and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir()))
    return ok, (f"deterministic={deterministic} isolated={isolated} "
                f"cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (
    _probe_no_mode,
    _probe_invalid_position,
    _probe_invalid_version_values,
    _probe_empty_and_equals_syntax,
    _probe_execute_printed,
    _probe_copied_plugin_and_source,
    _probe_deterministic_and_isolated_plugins,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e504-versioning-remedy-"))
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
    print("versioning_usage_remedy_quoting_root_anchoring_accuracy="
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
