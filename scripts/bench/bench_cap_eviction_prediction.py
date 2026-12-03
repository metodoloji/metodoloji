#!/usr/bin/env python3
"""A cap warning that says state will vanish must name what will vanish.

    python3 scripts/bench/bench_cap_eviction_prediction.py --samples docs/experiments/E-242/raw/samples.jsonl
    python3 scripts/bench/bench_cap_eviction_prediction.py --broken   # rule-7 control (HEAD tree)

The doctor warned `keys 127/128 (≥90% — oldest will expire soon)`: no key named,
no remedy, and no way to tell a bridge key (which never expires) from a working
one. The engine could do better than a promise — `_cap_keys` picks its victim by
a pure function of the board, so the next victim is computable before the write
that drops it. E-240 fixed the same silence after the fact (the notice now names
what left); this bench measures the prediction BEFORE it.

Each probe fills a throwaway JSON board to the warning threshold, reads the
doctor's prediction from the report it prints, then makes the write that evicts
and compares the prediction with what actually disappeared. A prediction that
merely names *some* key fails: the probes require the exact key the fold drops.

`--broken` extracts HEAD's `hooks/` tree and runs the same probes there, where
the warning named nothing and `checks.caps.next_eviction` does not exist.
Rule 7: the control must score below the threshold.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "cap_eviction_prediction_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

# A board probe needs no live database: the JSON backend is the shipped one for
# throwaway roots and keeps the measurement out of this project's board.
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

# Eviction happens AT the cap (the 90% line is only when the doctor starts
# talking), so the drop probes fill the plane exactly. Filling there also keeps
# them independent of the warning threshold: both must agree at the cap.
FILL = bb.MAX_KEYS


def _predicted(report: dict) -> str | None:
    return (report.get("checks", {}).get("caps") or {}).get("next_eviction")


def _warnings_for_keys(report: dict) -> list[str]:
    return [w for w in report.get("warnings", []) if w.startswith("keys ")]


def _fill(root: str, count: int) -> None:
    for i in range(count):
        bb.write_key(root, f"k{i:03d}", "x")


def _probe_predicts_the_drop() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        _fill(root, FILL)
        predicted = _predicted(bb.doctor(root))
        before = set(bb.read_board(root)["keys"])
        bb.write_key(root, "overflow", "x")
        dropped = sorted(before - set(bb.read_board(root)["keys"]))
    ok = bool(predicted) and dropped == [predicted]
    return ok, f"predicted={predicted!r} actually dropped={dropped}"


def _probe_warning_names_the_victim() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        _fill(root, FILL)
        report = bb.doctor(root)
    predicted = _predicted(report)
    hits = [w for w in _warnings_for_keys(report)
            if predicted and f"'{predicted}'" in w]
    return bool(hits), (hits[0][:110] if hits else _warnings_for_keys(report)[:1])


def _probe_warning_carries_a_remedy() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        _fill(root, FILL)
        report = bb.doctor(root)
    predicted = _predicted(report)
    hits = _warnings_for_keys(report)
    ok = bool(predicted) and bool(hits) and (
        "blackboard.py unset --key " + predicted in hits[0])
    return ok, (hits[0][-100:] if hits else "no keys warning to read a remedy from")


def _probe_bridge_key_never_the_victim() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        bb.write_key(root, "scope", "src/auth")      # oldest + protected
        _fill(root, FILL - 1)
        predicted = _predicted(bb.doctor(root))
    ok = bool(predicted) and predicted not in bb._BRIDGE_KEYS
    return ok, f"predicted={predicted!r} bridge_keys={sorted(bb._BRIDGE_KEYS)[:3]}…"


def _probe_hot_focus_never_the_victim() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        bb.write_key(root, "hot.key", "x")           # oldest + focused
        bb.set_hot(root, "hot.key")
        _fill(root, FILL - 1)
        predicted = _predicted(bb.doctor(root))
        hot = bb.read_board(root)["hot"]
    ok = bool(predicted) and predicted != "hot.key"
    return ok, f"predicted={predicted!r} hot={hot!r}"


def _probe_touched_key_stops_being_the_victim() -> tuple[bool, str]:
    """The prediction must follow `updated`, not insertion order: rewriting the
    oldest key makes the NEXT one the victim."""
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        _fill(root, FILL)
        first = _predicted(bb.doctor(root))
        bb.write_key(root, first, "x")                # touch it: now newest
        predicted = _predicted(bb.doctor(root))
        before = set(bb.read_board(root)["keys"])
        bb.write_key(root, "overflow", "x")
        dropped = sorted(before - set(bb.read_board(root)["keys"]))
    ok = (first is not None and predicted not in (None, first)
          and dropped == [predicted])
    return ok, f"first={first!r} after touch={predicted!r} dropped={dropped}"


def _probe_silent_below_pressure() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="cap-predict-") as root:
        _fill(root, 10)
        report = bb.doctor(root)
    ok = not _warnings_for_keys(report) and _predicted(report) is None
    return ok, f"predictions={_predicted(report)!r} warnings={_warnings_for_keys(report)}"


PROBES = [
    ("the prediction is the key the next write drops", _probe_predicts_the_drop),
    ("the warning names the predicted key", _probe_warning_names_the_victim),
    ("the warning prints a runnable remedy", _probe_warning_carries_a_remedy),
    ("a protected bridge key is never the victim",
     _probe_bridge_key_never_the_victim),
    ("the hot focus is never the victim", _probe_hot_focus_never_the_victim),
    ("touching the oldest key moves the prediction",
     _probe_touched_key_stops_being_the_victim),
    ("nothing is predicted below the warning threshold",
     _probe_silent_below_pressure),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:  # a crashed probe is a failed probe
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="cap-predict-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("cap_eviction_prediction_rate="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe to this path")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()

    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"cap_eviction_prediction_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
