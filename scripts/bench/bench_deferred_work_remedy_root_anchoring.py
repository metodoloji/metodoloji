#!/usr/bin/env python3
"""bench_deferred_work_remedy_root_anchoring — is the deferred-work migrate remedy runnable and lossless?

    python3 scripts/bench/bench_deferred_work_remedy_root_anchoring.py --samples docs/experiments/E-440/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_work_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the legacy deferred-work warning resolves the plugin script anchor with no placeholder left
  2. the legacy deferred-work warning carries the diagnosed --project-root token
  3. running the printed migrate command from another cwd migrates the diagnosed ledger and writes nothing in the caller cwd
  4. migrating a mixed ledger preserves the canonical entries that follow a legacy section
  5. migrating a mixed ledger preserves canonical entries on both sides of a legacy section and continues numbering
  6. a canonical open ledger offers only the close instruction, never a migrate command
  7. a second migration of the same mixed ledger is a byte-identical no-op
  8. preserved invariant: mixed counts, advisory wording, and absent/zero-open silence hold

`--broken` restores the pre-fix advisory command (literal `{metodoloji-root}`
placeholder, no --project-root) and makes the migration section scan stop only
at H1/H2 headings so canonical H3 entries after a legacy section are swallowed.

The metric is `deferred_work_remedy_root_anchoring_accuracy`.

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
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

from modules import quality_gate  # noqa: E402
from modules import state  # noqa: E402

THRESHOLD = "deferred_work_remedy_root_anchoring_accuracy == 1.0"

LEDGER_REL = "docs/development/native/deferred-work.md"
SCRIPT = ROOT / "skills" / "code-review" / "scripts" / "deferred-work.py"
ANCHOR = str(SCRIPT)

PROBE_NAMES = (
    "the legacy deferred-work warning resolves the plugin script anchor with no placeholder left",
    "the legacy deferred-work warning carries the diagnosed --project-root token",
    "running the printed migrate command from another cwd migrates the diagnosed ledger and writes nothing in the caller cwd",
    "migrating a mixed ledger preserves the canonical entries that follow a legacy section",
    "migrating a mixed ledger preserves canonical entries on both sides of a legacy section and continues numbering",
    "a canonical open ledger offers only the close instruction, never a migrate command",
    "a second migration of the same mixed ledger is a byte-identical no-op",
    "preserved invariant: mixed counts, advisory wording, and absent/zero-open silence hold",
)

_BROKEN = False
_ORIG_HELPER = quality_gate._deferred_migrate_cmd


def _load_dw():
    spec = importlib.util.spec_from_file_location("bench_deferred_work_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dw = _load_dw()
_ORIG_SECTION_END = dw._MIGRATE_SECTION_END

LEGACY = """# Deferred Work

## Deferred from: code review

- legacy item worth migrating
"""

MIXED_LEGACY_FIRST = """# Deferred Work

## Deferred from: code review

- legacy item worth migrating

### DW-5: canonical entry
origin: quick-dev, 2026-11-03
location: src/a.py:1
severity: low
reason: keep me intact
status: open
"""

MIXED_BOTH_SIDES = """# Deferred Work

### DW-1: early canonical
origin: quick-dev, 2026-11-02
location: src/early.py:1
severity: high
reason: already canonical
status: open

## Deferred from: code review

- legacy item worth migrating

### DW-5: late canonical
origin: quick-dev, 2026-11-03
location: src/late.py:1
severity: low
reason: keep me intact
status: open
"""

CANONICAL_OPEN = """# Deferred Work

### DW-1: canonical open
origin: quick-dev, 2026-11-03
location: src/a.py:1
severity: medium
reason: later
status: open
"""

ZERO_OPEN = """# Deferred Work

### DW-1: closed one
origin: quick-dev, 2026-11-03
location: src/a.py:1
severity: low
reason: done
status: done 2026-11-03
"""


def _broken_helper(root: str) -> str:
    return ("python3 {metodoloji-root}/skills/code-review/"
            "scripts/deferred-work.py --migrate --write")


def _install_control():
    quality_gate._deferred_migrate_cmd = _broken_helper if _BROKEN else _ORIG_HELPER
    dw._MIGRATE_SECTION_END = (
        re.compile(r"^#{1,2}\s") if _BROKEN else _ORIG_SECTION_END)


def _ledger(root, text: str) -> pathlib.Path:
    path = pathlib.Path(root) / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _warning(root) -> str:
    return quality_gate.deferred_work_warning(str(root))


def _extract_cmd(warning: str) -> str:
    match = re.search(r"migrate them: (.+)$", warning, re.M)
    return match.group(1).strip() if match else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    return {"rc": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _migrate_in_process(root) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = dw.main(["--migrate", "--write", "--project-root", str(root)])
    return rc, buf.getvalue()


def _probe_anchor(root):
    _ledger(root, LEGACY)
    warning = _warning(root)
    command = _extract_cmd(warning)
    ok = ("{metodoloji-root}" not in warning
          and SCRIPT.is_file()
          and command.startswith("python3 ")
          and ANCHOR in command)
    return ok, f"warning={warning!r} command={command!r}"


def _probe_root(root):
    _ledger(root, LEGACY)
    warning = _warning(root)
    command = _extract_cmd(warning)
    tokens = shlex.split(command) if command else []
    has_flag = "--project-root" in tokens and tokens.index("--project-root") + 1 < len(tokens)
    value = tokens[tokens.index("--project-root") + 1] if has_flag else ""
    ok = (has_flag and value == str(root)
          and "--migrate" in tokens and "--write" in tokens)
    return ok, f"tokens={tokens!r} value={value!r}"


def _probe_cross_cwd_run(root):
    ledger = _ledger(root, LEGACY)
    warning = _warning(root)
    command = _extract_cmd(warning)
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    text = ledger.read_text(encoding="utf-8")
    after = _warning(root)
    ok = (proc["rc"] == 0
          and "### DW-1: legacy item worth migrating" in text
          and "## Deferred from:" not in text
          and "legacy/unparsed" not in after
          and not list(cwd.iterdir()))
    return ok, f"proc={proc} after={after!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_mixed_legacy_first(root):
    ledger = _ledger(root, MIXED_LEGACY_FIRST)
    rc, out = _migrate_in_process(root)
    text = ledger.read_text(encoding="utf-8")
    ok = (rc == 0
          and "### DW-6: legacy item worth migrating" in text
          and "### DW-5: canonical entry" in text
          and "reason: keep me intact" in text
          and "status: open" in text
          and "## Deferred from:" not in text)
    return ok, f"rc={rc} out={out!r} text={text!r}"


def _probe_mixed_both_sides(root):
    ledger = _ledger(root, MIXED_BOTH_SIDES)
    rc, out = _migrate_in_process(root)
    text = ledger.read_text(encoding="utf-8")
    ok = (rc == 0
          and "### DW-1: early canonical" in text
          and "### DW-6: legacy item worth migrating" in text
          and "### DW-5: late canonical" in text
          and "reason: already canonical" in text
          and "reason: keep me intact" in text
          and text.count("### DW-") == 3)
    return ok, f"rc={rc} out={out!r} entries={re.findall(r'^### DW-\d+:', text, re.M)}"


def _probe_canonical_warning(root):
    _ledger(root, CANONICAL_OPEN)
    warning = _warning(root)
    ok = ("migrate them:" not in warning
          and "python3" not in warning
          and "close them in a later story" in warning
          and "status: done <date>" in warning)
    return ok, f"warning={warning!r}"


def _probe_idempotent(root):
    ledger = _ledger(root, MIXED_BOTH_SIDES)
    first_rc, _ = _migrate_in_process(root)
    once = ledger.read_text(encoding="utf-8")
    second_rc, second_out = _migrate_in_process(root)
    twice = ledger.read_text(encoding="utf-8")
    ok = (first_rc == 0 and second_rc == 0 and once == twice
          and "### DW-1: early canonical" in twice
          and "### DW-5: late canonical" in twice
          and "### DW-6: legacy item worth migrating" in twice)
    return ok, f"first={first_rc} second={second_rc} second_out={second_out!r} stable={once == twice}"


def _probe_preserved(root):
    mixed = pathlib.Path(root) / "mixed"
    mixed.mkdir()
    _ledger(mixed, MIXED_BOTH_SIDES)
    info = state.deferred_work_inventory(mixed)
    mixed_warning = _warning(mixed)
    zero = pathlib.Path(root) / "zero"
    zero.mkdir()
    zero_warning = _warning(zero) if _ledger(zero, ZERO_OPEN) else ""
    absent = pathlib.Path(root) / "absent"
    absent.mkdir()
    absent_warning = _warning(absent)
    ok = ((info["open"], info["legacy_items"], info["open_total"], info["total"])
          == (2, 1, 3, 2)
          and "3 open, 1 legacy/unparsed" in mixed_warning
          and "documented, not blocking" in mixed_warning
          and str(mixed / LEDGER_REL) in mixed_warning
          and zero_warning == "" and absent_warning == "")
    return ok, f"info={info} mixed={mixed_warning!r} zero={zero_warning!r} absent={absent_warning!r}"


PROBES = (
    _probe_anchor,
    _probe_root,
    _probe_cross_cwd_run,
    _probe_mixed_legacy_first,
    _probe_mixed_both_sides,
    _probe_canonical_warning,
    _probe_idempotent,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="dw-remedy-"))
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
        quality_gate._deferred_migrate_cmd = _ORIG_HELPER
        dw._MIGRATE_SECTION_END = _ORIG_SECTION_END
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"deferred_work_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
