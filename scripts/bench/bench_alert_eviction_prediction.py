#!/usr/bin/env python3
"""A cap warning on the alert plane must name the alert, its id and a remedy.

    python3 scripts/bench/bench_alert_eviction_prediction.py --samples docs/experiments/E-244/raw/samples.jsonl
    python3 scripts/bench/bench_alert_eviction_prediction.py --broken   # rule-7 control (HEAD tree)

At `alerts 32/32` the doctor said `oldest will expire soon` — no alert named, no
id, no remedy, and no machine-readable prediction (E-242 gave the key plane
one). The fold pops index 0, so the next victim is computable before the write
that drops it, and E-243 measured that a dropped alert can be another stage's
waiting hand-off signal.

`handoff-retire` is NOT a remedy here: retiring an alert id posts a retirement
notice and leaves the alert in place (measured: kept=['bat000', ...]), so the
probes require the shipped drain, `consume --channel`, and require it to name
the victim's own channel.

Each probe fills a throwaway JSON board to the warning threshold, reads the
doctor's report, and then makes the write that evicts and compares prediction
with reality.

`--broken` extracts HEAD's `hooks/` tree, where the warning named nothing and
`checks.caps.alerts` does not exist. Rule 7: the control must score lower.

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
THRESHOLD = "alert_eviction_prediction_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

# Eviction happens AT the cap; the 90% line only starts the warning. Probes fill
# to the cap so prediction and action are compared where they both exist.
FILL = bb.MAX_ALERTS


def _fill(root: str, count: int, *, channel: str = "session",
          kind: str = "info") -> None:
    for i in range(count):
        bb.post_alert(root, channel, kind, f"bat{i:03d}")


def _predicted(report: dict) -> dict | None:
    caps = report.get("checks", {}).get("caps") or {}
    return (caps.get("alerts") or {}).get("next_eviction")


def _warnings_for_alerts(report: dict) -> list[str]:
    return [w for w in report.get("warnings", []) if w.startswith("alerts ")]


def _probe_predicts_the_drop() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, FILL)
        predicted = _predicted(bb.doctor(root))
        before = [a["text"] for a in bb.pending_alerts(root, "session")]
        bb.post_alert(root, "session", "info", "overflow")
        after = [a["text"] for a in bb.pending_alerts(root, "session")]
    dropped = [t for t in before if t not in after]
    ok = bool(predicted) and dropped == [predicted["text"]]
    return ok, f"predicted={predicted and predicted['text']!r} dropped={dropped}"


def _probe_warning_names_the_victim() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, FILL)
        report = bb.doctor(root)
    predicted = _predicted(report)
    hits = _warnings_for_alerts(report)
    ok = bool(predicted) and bool(hits) and (
        f"'{predicted['text']}'" in hits[0] and predicted["id"] in hits[0])
    return ok, (hits[0][:120] if hits else "no alerts warning")


def _probe_warning_carries_a_remedy() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, FILL, channel="stop")
        report = bb.doctor(root)
    predicted = _predicted(report)
    hits = _warnings_for_alerts(report)
    ok = bool(predicted) and bool(hits) and (
        "blackboard.py consume --channel stop" in hits[0])
    return ok, (hits[0][-110:] if hits else "no alerts warning to read a remedy from")


def _probe_handoff_victim_is_called_a_baton() -> tuple[bool, str]:
    """The pool is shared: if the head is a hand-off signal, the warning must
    say a baton is at stake, not just 'some alert'."""
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        bb.post_alert(root, "handoff.bmad-dev", "handoff", "baton for the next stage")
        _fill(root, FILL - 1)
        report = bb.doctor(root)
    predicted = _predicted(report)
    hits = _warnings_for_alerts(report)
    ok = bool(predicted) and predicted["kind"] == "handoff" and bool(hits) and (
        "drops a baton" in hits[0])
    return ok, (hits[0][:130] if hits else "no alerts warning")


def _probe_prediction_is_machine_readable() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, FILL)
        head = bb.pending_alerts(root, "session")[0]
        predicted = _predicted(bb.doctor(root))
    keys = {"id", "channel", "kind", "text"}
    ok = bool(predicted) and set(predicted) == keys and all(
        predicted[k] == head.get(k) for k in keys)
    return ok, f"predicted={predicted} head={ {k: head.get(k) for k in keys} }"


def _probe_silent_below_pressure() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, 5)
        report = bb.doctor(root)
    ok = not _warnings_for_alerts(report) and _predicted(report) is None
    return ok, f"prediction={_predicted(report)!r} warnings={_warnings_for_alerts(report)}"


def _probe_draining_the_channel_clears_the_warning() -> tuple[bool, str]:
    """The remedy the warning prints must actually work."""
    with tempfile.TemporaryDirectory(prefix="alert-predict-") as root:
        _fill(root, FILL)
        before = _warnings_for_alerts(bb.doctor(root))
        drained = bb.consume_alerts(root, "session")
        after = _warnings_for_alerts(bb.doctor(root))
    ok = bool(before) and bool(drained) and after == []
    return ok, f"drained={len(drained)} warnings_before={len(before)} after={after}"


PROBES = [
    ("the prediction is the alert the next post drops", _probe_predicts_the_drop),
    ("the warning names the alert and its id", _probe_warning_names_the_victim),
    ("the warning prints a runnable remedy", _probe_warning_carries_a_remedy),
    ("a hand-off victim is called a baton", _probe_handoff_victim_is_called_a_baton),
    ("the prediction is machine readable",
     _probe_prediction_is_machine_readable),
    ("nothing is predicted below the warning threshold",
     _probe_silent_below_pressure),
    ("the printed remedy clears the warning",
     _probe_draining_the_channel_clears_the_warning),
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
    with tempfile.TemporaryDirectory(prefix="alert-predict-head-") as td:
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
        if line.startswith("alert_eviction_prediction_rate="):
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
    print(f"alert_eviction_prediction_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
