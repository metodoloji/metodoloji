#!/usr/bin/env python3
"""A board key that names a record must be checked against the tree.

    python3 scripts/bench/bench_board_record_orphans.py --samples docs/experiments/E-241/raw/samples.jsonl
    python3 scripts/bench/bench_board_record_orphans.py --broken   # rule-7 control (HEAD tree)

`guard.record_id_claims` declares both halves of its contract — "Callers report
`len(claims) > 1` as a duplicate and zero as 'no record'" — but only the
duplicate half had a caller. The board meanwhile keeps a key per record it has
seen, with the gate's approval and a witness; when the file behind that key is
gone (a rewound tree, a deleted draft, a board carried across a reset) nothing
noticed. This repo's live board held nine APPROVED `E-24x` keys with witnesses
and no record on disk or in git history, and `doctor` called the board HEALTHY.

The probes drive the shipped `doctor` over throwaway projects and read the
report it prints: an orphan is named, the structured surface counts it, the
remedy it prints is the one that works, and a key whose record exists — or a
key that names no record at all — is never reported.

`--broken` extracts HEAD's `hooks/` tree and runs the same probes there, where
no orphan check exists. Rule 7: the control must score below the threshold.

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
THRESHOLD = "board_record_orphan_detection_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

# A board probe needs no live database: the JSON backend is the shipped one for
# throwaway roots and keeps the measurement out of this project's board.
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

ORPHAN_KEY = "E-999"


def _doctor(root: str) -> dict:
    return bb.doctor(root)


def _orphans(report: dict) -> list:
    return (report.get("checks", {}).get("records") or {}).get("orphans") or []


def _named(report: dict, key: str) -> list[str]:
    """Warnings that report `key` as a board key with no record on disk."""
    return [w for w in report.get("warnings", [])
            if f"'{key}'" in w and "no file on disk" in w]


def _probe_named() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        bb.write_key(root, ORPHAN_KEY, "APPROVED: evidence with no record")
        report = _doctor(root)
    hits = _named(report, ORPHAN_KEY)
    return bool(hits), f"warnings={len(report.get('warnings', []))} named={hits[:1]}"


def _probe_structured_surface() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        bb.write_key(root, ORPHAN_KEY, "APPROVED: evidence with no record")
        report = _doctor(root)
    orphans = _orphans(report)
    ok = ORPHAN_KEY in orphans and report["checks"]["records"]["orphans_total"] == 1
    return ok, f"checks.records.orphans={orphans[:3]}"


def _probe_remedy_is_runnable() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        bb.write_key(root, ORPHAN_KEY, "APPROVED: evidence with no record")
        report = _doctor(root)
    hits = _named(report, ORPHAN_KEY)
    ok = bool(hits) and "blackboard.py unset --key " + ORPHAN_KEY in hits[0]
    return ok, (hits[0][-90:] if hits else "no warning to read a remedy from")


def _probe_present_record_is_silent() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        home = pathlib.Path(root) / "docs" / "experiments"
        home.mkdir(parents=True)
        (home / "E-001.md").write_text("# record\n", encoding="utf-8")
        bb.write_key(root, "E-001", "APPROVED: evidence on disk")
        report = _doctor(root)
    ok = not _named(report, "E-001") and not _orphans(report)
    return ok, f"orphans={_orphans(report)}"


def _probe_non_record_keys_are_silent() -> tuple[bool, str]:
    keys = ("methodology.last_experiment", "status", "workflow.S-016.status",
            "prd.acme")
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        for key in keys:
            bb.write_key(root, key, "x")
        report = _doctor(root)
    ok = not _orphans(report) and not any("no file on disk" in w
                                          for w in report.get("warnings", []))
    return ok, f"orphans={_orphans(report)}"


def _probe_verdict_reads_attention() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        bb.write_key(root, ORPHAN_KEY, "APPROVED: evidence with no record")
        report = _doctor(root)
    return (report["verdict"] == "NEEDS ATTENTION",
            f"verdict={report['verdict']}")


def _probe_unset_clears_the_report() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="orphan-") as root:
        bb.write_key(root, ORPHAN_KEY, "APPROVED: evidence with no record")
        ack = bb.forget_key(root, ORPHAN_KEY)
        report = _doctor(root)
    ok = bool(ack.get("ok")) and not _orphans(report) \
        and not _named(report, ORPHAN_KEY)
    return ok, f"unset={ack.get('ok')} orphans={_orphans(report)}"


PROBES = [
    ("an orphan board key is reported", _probe_named),
    ("the report carries the orphan on its structured surface",
     _probe_structured_surface),
    ("the warning prints a runnable remedy", _probe_remedy_is_runnable),
    ("a key whose record exists is not reported", _probe_present_record_is_silent),
    ("a key that names no record is not reported",
     _probe_non_record_keys_are_silent),
    ("the verdict reads NEEDS ATTENTION", _probe_verdict_reads_attention),
    ("the printed remedy clears the report", _probe_unset_clears_the_report),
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
    with tempfile.TemporaryDirectory(prefix="orphan-head-") as td:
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
        if line.startswith("board_record_orphan_detection_rate="):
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
    print(f"board_record_orphan_detection_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
