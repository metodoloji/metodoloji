#!/usr/bin/env python3
"""bench_retired_chain_readers — do live board readers ignore retired keys?

    python3 scripts/bench/bench_retired_chain_readers.py --samples docs/experiments/E-329/raw/samples.jsonl
    python3 scripts/bench/bench_retired_chain_readers.py --broken   # rule-7 control

Probes:
  1. doctor does not warn about a retired record key with no file
  2. doctor omits a retired run key from methodology progress
  3. compact_context omits a retired run key from methodology and freshness
  4. orient.chain_runs omits a retired run key
  5. preserved invariant: doctor still warns about an active record key with no file
  6. preserved invariant: an active run key still appears in doctor, compact and orient

`--broken` wraps read_board so the retired plane is ignored, reproducing the
pre-fix readers that treated a retired key as live state.

The metric is `retired_chain_reader_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402
import orient  # noqa: E402

THRESHOLD = "retired_chain_reader_accuracy == 1.0"

PROBE_NAMES = (
    "doctor does not warn about a retired record key with no file",
    "doctor omits a retired run key from methodology progress",
    "compact_context omits a retired run key from methodology and freshness",
    "orient.chain_runs omits a retired run key",
    "preserved invariant: doctor still warns about an active record key with no file",
    "preserved invariant: an active run key still appears in doctor, compact and orient",
)

_BROKEN = False


def _with_read_board(fn):
    if not _BROKEN:
        return fn()
    original = bb.read_board

    def _no_retired(project_root: str) -> dict:
        board = dict(original(project_root))
        board["retired"] = {}
        return board

    bb.read_board = _no_retired
    try:
        return fn()
    finally:
        bb.read_board = original


def _root() -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix="retired-chain-"))


def _retired_record(root: pathlib.Path) -> None:
    bb.write_key(str(root), "E-900", "APPROVED — fixture", type_="state")
    bb.retire(str(root), "E-900", reason="superseded")


def _retired_run(root: pathlib.Path) -> None:
    bb.write_key(str(root), "E-900", "APPROVED — fixture", type_="state")
    bb.write_key(str(root), "methodology.last_experiment",
                 "E-900: APPROVED — fixture", type_="state")
    bb.retire(str(root), "E-900", reason="superseded")


def _active_record(root: pathlib.Path) -> None:
    bb.write_key(str(root), "E-901", "APPROVED — fixture", type_="state")


def _active_run(root: pathlib.Path) -> None:
    bb.write_key(str(root), "E-901", "APPROVED — fixture", type_="state")
    bb.write_key(str(root), "methodology.last_experiment",
                 "E-901: APPROVED — fixture", type_="state")


def _doctor(root: pathlib.Path) -> dict:
    return diag.doctor(str(root))


def _orphan_warnings(doc: dict) -> list:
    return [w for w in doc.get("warnings") or [] if "names a record" in w]


def _probe(name: str, setup, check) -> dict:
    root = _root()
    try:
        setup(root)
        ok, detail = _with_read_board(lambda: check(root))
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_no_orphan(root):
        warnings = _orphan_warnings(_doctor(root))
        return not warnings, f"orphan_warnings={len(warnings)}"

    def check_orphan(root):
        warnings = _orphan_warnings(_doctor(root))
        return bool(warnings), f"orphan_warnings={len(warnings)}"

    def check_doctor_no_run(root):
        progress = (_doctor(root).get("checks") or {}).get("methodology", {})
        progress = progress.get("progress") or {}
        return "E" not in progress, f"progress={sorted(progress)}"

    def check_compact_no_run(root):
        ctx = bb.compact_context(str(root))
        method = ctx.get("methodology") or {}
        fresh = ctx.get("methodology_freshness") or {}
        ok = "E" not in method and "E" not in fresh
        return ok, f"methodology={sorted(method)} freshness={sorted(fresh)}"

    def check_orient_no_run(root):
        runs = orient.chain_runs(root)
        return "E" not in runs, f"stages={sorted(runs)}"

    def check_active_run(root):
        doctor_progress = ((_doctor(root).get("checks") or {}).get("methodology") or {}).get("progress") or {}
        compact = bb.compact_context(str(root))
        method = compact.get("methodology") or {}
        fresh = compact.get("methodology_freshness") or {}
        runs = orient.chain_runs(root)
        ok = ("E" in doctor_progress and "E" in method and "E" in fresh
              and "E" in runs)
        return ok, (f"doctor={'E' in doctor_progress} compact={'E' in method} "
                    f"fresh={'E' in fresh} orient={'E' in runs}")

    return [
        _probe(PROBE_NAMES[0], _retired_record, check_no_orphan),
        _probe(PROBE_NAMES[1], _retired_run, check_doctor_no_run),
        _probe(PROBE_NAMES[2], _retired_run, check_compact_no_run),
        _probe(PROBE_NAMES[3], _retired_run, check_orient_no_run),
        _probe(PROBE_NAMES[4], _active_record, check_orphan),
        _probe(PROBE_NAMES[5], _active_run, check_active_run),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: ignore the retired plane")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    results = _probes()

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"retired_chain_reader_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
