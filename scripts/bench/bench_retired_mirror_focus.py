#!/usr/bin/env python3
"""bench_retired_mirror_focus — do readers skip a retired focus or mirror key?

    python3 scripts/bench/bench_retired_mirror_focus.py --samples docs/experiments/E-331/raw/samples.jsonl
    python3 scripts/bench/bench_retired_mirror_focus.py --broken   # rule-7 control

Probes:
  1. compact_context omits a retired focus key from focus
  2. compact_context omits a retired methodology mirror key from methodology and freshness
  3. doctor omits a retired methodology mirror key from progress
  4. doctor treats a retired status key as absent (no stale-focus warning)
  5. orient.chain_runs ignores a retired mirror and keeps the active raw run value
  6. preserved invariant: active focus, mirror and raw run keys still appear

`--broken` wraps read_board so the retired plane is ignored, reproducing the
pre-fix readers that treated a retired focus or mirror key as live state.

The metric is `retired_mirror_focus_accuracy`.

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

THRESHOLD = "retired_mirror_focus_accuracy == 1.0"

PROBE_NAMES = (
    "compact_context omits a retired focus key from focus",
    "compact_context omits a retired methodology mirror key from methodology and freshness",
    "doctor omits a retired methodology mirror key from progress",
    "doctor treats a retired status key as absent",
    "orient.chain_runs ignores a retired mirror and keeps the active raw run value",
    "preserved invariant: active focus, mirror and raw run keys still appear",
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
    return pathlib.Path(tempfile.mkdtemp(prefix="retired-mirror-"))


def _retired_status(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "in-progress", type_="state")
    bb.retire(str(root), "status", reason="done")


def _retired_mirror(root: pathlib.Path) -> None:
    bb.write_key(str(root), "E-900", "APPROVED — raw", type_="state")
    bb.write_key(str(root), "methodology.last_experiment",
                 "E-900: APPROVED — mirrored", type_="state")
    bb.retire(str(root), "methodology.last_experiment", reason="stale mirror")


def _retired_done_status(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "in progress", type_="state", hot=True)
    bb.write_key(str(root), "status", "done", type_="state")
    bb.retire(str(root), "status", reason="finished")


def _active_focus_and_mirror(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "in-progress", type_="state")
    bb.write_key(str(root), "E-901", "APPROVED — raw", type_="state")
    bb.write_key(str(root), "methodology.last_experiment",
                 "E-901: APPROVED — mirrored", type_="state")


def _probe(name: str, setup, check) -> dict:
    root = _root()
    try:
        def run():
            setup(root)
            return check(root)
        ok, detail = _with_read_board(run)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_focus_retired(root):
        focus = bb.compact_context(str(root)).get("focus") or {}
        return "status" not in focus, f"focus_keys={sorted(focus)}"

    def check_compact_mirror_retired(root):
        ctx = bb.compact_context(str(root))
        return ("E" not in (ctx.get("methodology") or {})
                and "E" not in (ctx.get("methodology_freshness") or {}),
                f"methodology={sorted(ctx.get('methodology') or {})} "
                f"freshness={sorted(ctx.get('methodology_freshness') or {})}")

    def check_doctor_mirror_retired(root):
        progress = (((diag.doctor(str(root)).get("checks") or {})
                     .get("methodology") or {}).get("progress") or {})
        return "E" not in progress, f"progress={sorted(progress)}"

    def check_doctor_status_retired(root):
        doc = diag.doctor(str(root))
        focus = (doc.get("checks") or {}).get("focus") or {}
        warning = any("focus says" in w for w in doc.get("warnings") or [])
        return (focus.get("bridge_status") == "" and not warning,
                f"bridge_status={focus.get('bridge_status')!r} warning={warning}")

    def check_orient_mirror_retired(root):
        value = (orient.chain_runs(root).get("E") or {}).get("value")
        return value == "APPROVED — raw", f"value={value!r}"

    def check_active_present(root):
        ctx = bb.compact_context(str(root))
        doctor = diag.doctor(str(root))
        progress = (((doctor.get("checks") or {}).get("methodology") or {})
                    .get("progress") or {})
        runs = orient.chain_runs(root)
        ok = (ctx.get("focus", {}).get("status") == "in-progress"
              and ctx.get("methodology", {}).get("E") is not None
              and "E" in progress and "E" in runs)
        return ok, (f"focus={ctx.get('focus', {}).get('status')!r} "
                    f"compact={'E' in (ctx.get('methodology') or {})} "
                    f"doctor={'E' in progress} orient={'E' in runs}")

    return [
        _probe(PROBE_NAMES[0], _retired_status, check_focus_retired),
        _probe(PROBE_NAMES[1], _retired_mirror, check_compact_mirror_retired),
        _probe(PROBE_NAMES[2], _retired_mirror, check_doctor_mirror_retired),
        _probe(PROBE_NAMES[3], _retired_done_status, check_doctor_status_retired),
        _probe(PROBE_NAMES[4], _retired_mirror, check_orient_mirror_retired),
        _probe(PROBE_NAMES[5], _active_focus_and_mirror, check_active_present),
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
    print(f"retired_mirror_focus_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
