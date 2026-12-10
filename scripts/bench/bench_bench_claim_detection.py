#!/usr/bin/env python3
"""A bench that prints a scored aggregate carries a claim, whatever its label.

    python3 scripts/bench/bench_bench_claim_detection.py --samples docs/experiments/E-247/raw/samples.jsonl
    python3 scripts/bench/bench_bench_claim_detection.py --broken   # rule-7 control

`run_all.py` matched only `[a-z_]+accuracy=`, so six approved contract benches
that print `_rate` were classified "diagnostic — no aggregate" and a 0.00
verdict in any of them read green. E-162's rule is that a bench which prints an
aggregate is judged by it; the suffix was never the claim.

Each probe writes a throwaway bench and runs it through the shipped `run_one`,
so the measurement is the runner's own decision, not a restatement of it.

`--broken` extracts HEAD's `scripts/bench/run_all.py` and runs the same probes
there, where the rate probes report diagnostic. Rule 7: the control must score
lower.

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
THRESHOLD = "bench_claim_detection_accuracy == 1.0"
# The control arm must measure the code BEFORE the fix. `HEAD` stopped being
# that the moment E-247 was committed: extracting HEAD under a green tree makes
# every probe pass in both arms, so the control silently stops discriminating
# (measured 2026-12-09: control 1.00 = product 1.00). Pinning the parent of the
# fix commit is the same convention `bench_fold` uses for its boundary.
CONTROL_REV = "63c8696"  # e3856c3^ — the tree before E-247 landed
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE / "scripts" / "bench"))

import run_all  # noqa: E402

# The six shipped benches that make a 1.0 claim but print `_rate`.
RATE_BENCHES = [
    "bench_alert_eviction_notice.py",
    "bench_alert_eviction_prediction.py",
    "bench_board_record_orphans.py",
    "bench_cap_eviction_prediction.py",
    "bench_key_cap_remedy.py",
    "bench_key_eviction_notice.py",
]


def _judge(source: str, name: str = "probe.py") -> dict:
    """Run *source* through the shipped runner and return its verdict."""
    with tempfile.TemporaryDirectory(prefix="claim-detect-") as td:
        path = pathlib.Path(td) / name
        path.write_text(source, encoding="utf-8")
        return run_all.run_one(path, pathlib.Path(td) / "samples.jsonl")


def _probe_rate_at_one_is_green() -> tuple[bool, str]:
    v = _judge("print('probe_rate=1.00 (4/4)')\n")
    return v["status"] == "ok", f"status={v['status']} detail={v['detail']}"


def _probe_rate_at_zero_is_red() -> tuple[bool, str]:
    v = _judge("print('probe_rate=0.00 (0/4)')\n")
    return v["status"] == "fail", f"status={v['status']} detail={v['detail']}"


def _probe_no_aggregate_stays_diagnostic() -> tuple[bool, str]:
    v = _judge("print('elapsed=1.2s')\n")
    return v["status"] == "diagnostic", f"status={v['status']}"


def _probe_last_aggregate_wins() -> tuple[bool, str]:
    v = _judge("print('a_rate=1.00 (1/1)')\nprint('b_rate=0.50 (1/2)')\n")
    return (v["status"] == "fail" and "b_rate" in v["detail"],
            f"status={v['status']} detail={v['detail']}")


def _probe_crash_without_aggregate_is_red() -> tuple[bool, str]:
    v = _judge("import sys\nprint('boom')\nsys.exit(3)\n")
    return v["status"] == "fail", f"status={v['status']}"


def _probe_shipped_rate_benches_are_judged() -> tuple[bool, str]:
    """Each shipped rate bench must land in ok/fail, never diagnostic."""
    bad = []
    for name in RATE_BENCHES:
        path = TREE / "scripts" / "bench" / name
        if not path.exists():
            bad.append(f"{name}: missing")
            continue
        v = run_all.run_one(path, pathlib.Path(tempfile.gettempdir()) / "s.jsonl")
        if v["status"] not in ("ok", "fail"):
            bad.append(f"{name}: {v['status']}")
    return not bad, f"misjudged={bad or 'none'}"


PROBES = [
    ("a rate aggregate at 1.0 is green", _probe_rate_at_one_is_green),
    ("a rate aggregate at 0.00 is red", _probe_rate_at_zero_is_red),
    ("no aggregate stays diagnostic", _probe_no_aggregate_stays_diagnostic),
    ("the last aggregate is the summary", _probe_last_aggregate_wins),
    ("a crash without an aggregate is red",
     _probe_crash_without_aggregate_is_red),
    ("every shipped rate claim is judged",
     _probe_shipped_rate_benches_are_judged),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="claim-detect-head-") as td:
        archive = subprocess.run(["git", "archive", CONTROL_REV, "scripts/bench"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print(f"control unavailable: cannot read {CONTROL_REV} from git")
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
        if line.startswith("bench_claim_detection_accuracy="):
            print(f"[control: {CONTROL_REV}] {line}")
            break
    else:
        print(f"[control: {CONTROL_REV}] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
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
    print(f"bench_claim_detection_accuracy={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
