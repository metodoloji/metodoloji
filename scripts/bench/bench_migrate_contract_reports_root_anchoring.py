#!/usr/bin/env python3
"""bench_migrate_contract_reports_root_anchoring — does migrate-contract-records' report remedy run from another cwd?

    python3 scripts/bench/bench_migrate_contract_reports_root_anchoring.py --samples docs/experiments/E-455/raw/samples.jsonl
    python3 scripts/bench/bench_migrate_contract_reports_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the report-only footer names an anchored --apply command carrying the resolved records directory
  2. running the printed --apply command from another cwd writes Record Kind into the exact legacy contract record
  3. after apply the report prints no remedy, and the record carries its contract kind
  4. a second --apply is idempotent, leaves bytes unchanged and stays deterministic
  5. trees with no writable contract (experiments, already declared) print no command
  6. --json stays machine-readable with no backticked command remedy
  7. a relative --records-dir and a path with spaces resolve and round-trip through the printed command
  8. legacy bare 're-run with --apply' wording is gone, a non-directory error stays clean, and the caller cwd stays empty

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare option spelling, restoring the non-runnable remedy.

The metric is `migrate_contract_reports_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "migrate-contract-records.py"

THRESHOLD = "migrate_contract_reports_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the report-only footer names an anchored --apply command carrying the resolved records directory",
    "running the printed --apply command from another cwd writes Record Kind into the exact legacy contract record",
    "after apply the report prints no remedy, and the record carries its contract kind",
    "a second --apply is idempotent, leaves bytes unchanged and stays deterministic",
    "trees with no writable contract (experiments, already declared) print no command",
    "--json stays machine-readable with no backticked command remedy",
    "a relative --records-dir and a path with spaces resolve and round-trip through the printed command",
    "legacy bare 're-run with --apply' wording is gone, a non-directory error stays clean, and the caller cwd stays empty",
)

LEGACY = ("re-run with --apply to write Record Kind",
          "re-run with --apply")

_CENSUS = ("the twelve enumerated cases in the shipped regression suite are "
           "the complete closed population")


def _record(hypothesis: str, *, census: str = "", command: str = "",
            kind: str = "") -> str:
    lines = ["## Experiment: E-900 — fixture", "- **Status:** completed"]
    if kind:
        lines.append(f"- **Record Kind:** {kind}")
    lines += ["- **Theory:** t", f"- **Hypothesis:** {hypothesis}"]
    if census:
        lines.append(f"- **Census:** {census}")
    if command:
        lines.append(f"- **Measurement Command:** {command}")
    return "\n".join(lines) + "\n"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(records_dir, *extra):
            return " ".join(extra) if extra else "--apply"
        module._self_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _records_dir(root, *, contract=True, experiment=True) -> pathlib.Path:
    base = pathlib.Path(root) / "records"
    base.mkdir(parents=True, exist_ok=True)
    if contract:
        (base / "E-001.md").write_text(
            _record('H-1: "x == 1.0"', census=_CENSUS), encoding="utf-8")
    if experiment:
        (base / "E-002.md").write_text(
            _record('H-2: "accuracy >= 0.9"'), encoding="utf-8")
    return base


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    sys.argv = ["migrate-contract-records.py", *argv]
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
        r"`(python3 [^`\n]*migrate-contract-records\.py [^`\n]+?)`", text)]


def _anchored(command: str, base: pathlib.Path, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT) + " ")
            and command.endswith(f"--records-dir {shlex.quote(str(base.resolve()))}")
            and all(needle in command for needle in needles))


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_report_footer(root):
    module = _load(f"migrate_footer_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--records-dir", str(base)], cwd)
    command = _first(out)
    ok = (rc == 0 and "report-only" in out
          and _anchored(command, base, "--apply")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_apply_from_elsewhere(root):
    module = _load(f"migrate_apply_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--records-dir", str(base)], cwd)
    command = _first(out)
    proc = _run(command, cwd) if _anchored(command, base, "--apply") else {"rc": -1, "out": "", "err": ""}
    text = (base / "E-001.md").read_text(encoding="utf-8")
    other = (base / "E-002.md").read_text(encoding="utf-8")
    ok = (rc == 0 and proc["rc"] == 0
          and "- **Record Kind:** contract" in text
          and "Record Kind" not in other
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc!r} contract={'Record Kind:** contract' in text} other_plain={'Record Kind' not in other}"


def _probe_after_apply_no_remedy(root):
    module = _load(f"migrate_after_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _call(module, ["--records-dir", str(base), "--apply"], cwd)
    rc, out, err = _call(module, ["--records-dir", str(base)], cwd)
    ok = (rc == 0 and "report-only" in out and "no legacy contract record" in out
          and not _commands(out + err) and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r}"


def _probe_idempotent(root):
    module = _load(f"migrate_idem_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _call(module, ["--records-dir", str(base), "--apply"], cwd)
    before = (base / "E-001.md").read_bytes()
    first = _call(module, ["--records-dir", str(base), "--apply"], cwd)
    second = _call(module, ["--records-dir", str(base), "--apply"], cwd)
    ok = (first[0] == 0 and first == second
          and (base / "E-001.md").read_bytes() == before
          and not list(cwd.iterdir()))
    return ok, f"deterministic={first == second} rc={first[0]} unchanged={(base / 'E-001.md').read_bytes() == before}"


def _probe_no_writable(root):
    module = _load(f"migrate_nowrite_{_BROKEN}")
    base = _records_dir(root, contract=False, experiment=True)
    (base / "E-003.md").write_text(
        _record('H-3: "x == 1.0"', census=_CENSUS, kind="contract"),
        encoding="utf-8")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--records-dir", str(base)], cwd)
    ok = (rc == 0 and "report-only" in out and "no legacy contract record" in out
          and not _commands(out + err) and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r}"


def _probe_json(root):
    module = _load(f"migrate_json_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--records-dir", str(base), "--json"], cwd)
    payload = json.loads(out)
    ok = (rc == 0 and len(payload) == 2
          and {row["kind"] for row in payload} == {"contract", "experiment"}
          and "`" not in out
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} rows={len(payload)} backtick={'`' in out}"


def _probe_relative_and_spaces(root):
    project = pathlib.Path(root) / "my project"
    base = project / "records"
    base.mkdir(parents=True)
    (base / "E-001.md").write_text(
        _record('H-1: "x == 1.0"', census=_CENSUS), encoding="utf-8")
    cwd = project / "elsewhere"
    cwd.mkdir()
    module = _load(f"migrate_relative_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--records-dir", "../records"], cwd)
    command = _first(out)
    proc = _run(command, cwd) if _anchored(command, base, "--apply") else {"rc": -1}
    ok = (rc == 0 and proc["rc"] == 0
          and "- **Record Kind:** contract" in (base / "E-001.md").read_text(encoding="utf-8")
          and "--records-dir ../records" not in out
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r}"


def _probe_legacy_and_missing(root):
    module = _load(f"migrate_legacy_{_BROKEN}")
    base = _records_dir(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--records-dir", str(base)], cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    missing = _call(module, ["--records-dir", str(pathlib.Path(root) / "nope")], cwd)
    ok = (rc == 0 and not legacy
          and missing[0] == 2 and "ERROR: not a directory" in missing[2]
          and "Traceback" not in missing[2]
          and not _commands(missing[1] + missing[2])
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} legacy={legacy!r} missing={missing[0]} err={missing[2]!r}"


PROBES = (
    _probe_report_footer,
    _probe_apply_from_elsewhere,
    _probe_after_apply_no_remedy,
    _probe_idempotent,
    _probe_no_writable,
    _probe_json,
    _probe_relative_and_spaces,
    _probe_legacy_and_missing,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="migrate-contract-"))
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
    print(f"migrate_contract_reports_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
