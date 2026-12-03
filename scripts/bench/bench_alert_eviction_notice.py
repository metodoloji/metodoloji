#!/usr/bin/env python3
"""The alert plane's bound check must actually fire — and name what it lost.

    python3 scripts/bench/bench_alert_eviction_notice.py --samples docs/experiments/E-243/raw/samples.jsonl
    python3 scripts/bench/bench_alert_eviction_notice.py --broken   # rule-7 control (HEAD tree)

`post_alert` enforced `MAX_ALERTS` by reading the plane AFTER the fold had
already capped it and asking `alert_count > MAX_ALERTS` — false by construction.
A 42-post probe lost ten alerts, among them the waiting hand-off signals the
32-slot pool is shared with, and printed nothing.

E-113 claimed one notice emitter serves keys, alerts and subscriptions, but its
bench only CALLED `_bounds_notice("keys", …)`: the alert plane was never driven
through `post_alert`, so the claim was never measured on the shipped path (the
same stand-in E-171 names).

Each probe drives real `post_alert` calls and reads the stderr the process
actually printed, then compares the names with the alerts that really vanished.

`--broken` extracts HEAD's `hooks/` tree and runs the same probes there, where
the guard is unreachable and the plane is silent. Rule 7: the control must
score below the threshold.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "alert_eviction_notice_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

# A board probe needs no live database: the JSON backend is the shipped one for
# throwaway roots and keeps the measurement out of this project's board.
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def _post(root: str, text: str, *, kind: str = "info") -> None:
    bb.post_alert(root, "session", kind, text)


def _flood(count: int, *, kind: str = "info") -> tuple[str, list[str]]:
    """Post `count` alerts; return (stderr, texts that left the plane)."""
    with tempfile.TemporaryDirectory(prefix="alert-bounds-") as root:
        before = [f"bat{i:03d}" for i in range(count)]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for text in before:
                _post(root, text, kind=kind)
        kept = {a.get("text") for a in bb.pending_alerts(root, "session")}
    return err.getvalue(), [t for t in before if t not in kept]


def _probe_overflow_is_announced() -> tuple[bool, str]:
    stderr, dropped = _flood(bb.MAX_ALERTS + 1)
    ok = bool(dropped) and "bounds enforced" in stderr
    return ok, f"dropped={len(dropped)} stderr={stderr.strip()[:80]!r}"


def _probe_notice_names_plane_and_counts() -> tuple[bool, str]:
    stderr, _ = _flood(bb.MAX_ALERTS + 1)
    line = stderr.strip()
    ok = "alerts" in line and f"{bb.MAX_ALERTS}/{bb.MAX_ALERTS}" in line
    return ok, f"expects alerts {bb.MAX_ALERTS}/{bb.MAX_ALERTS} in {line[:80]!r}"


def _probe_notice_names_the_alert() -> tuple[bool, str]:
    stderr, dropped = _flood(bb.MAX_ALERTS + 1)
    ok = bool(dropped) and all(t in stderr for t in dropped)
    return ok, f"dropped={dropped} stderr={stderr.strip()[:90]!r}"


def _probe_every_evicted_alert_is_named() -> tuple[bool, str]:
    stderr, dropped = _flood(bb.MAX_ALERTS + 10)
    named = {t for t in dropped if t in stderr}
    ok = len(dropped) == 10 and named == set(dropped)
    return ok, f"dropped={len(dropped)} named={len(named)}"


def _probe_handoff_signal_is_named() -> tuple[bool, str]:
    """The pool is shared with waiting hand-off signals: losing one is losing a
    baton, so its notice matters most."""
    stderr, dropped = _flood(bb.MAX_ALERTS + 1, kind="handoff")
    ok = bool(dropped) and all(t in stderr for t in dropped)
    return ok, f"dropped={dropped} stderr={stderr.strip()[:90]!r}"


def _probe_silent_below_cap() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="alert-bounds-") as root:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for i in range(5):
                _post(root, f"bat{i:03d}")
        kept = len(bb.pending_alerts(root, "session"))
    return (err.getvalue() == "" and kept == 5,
            f"stderr={err.getvalue().strip()!r} kept={kept}")


def _probe_duplicate_stays_silent() -> tuple[bool, str]:
    """A deduped announcement changes nothing, so it announces nothing."""
    with tempfile.TemporaryDirectory(prefix="alert-bounds-") as root:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _post(root, "same sentence", kind="retired")
            _post(root, "same sentence", kind="retired")
        kept = len(bb.pending_alerts(root, "session"))
    return (err.getvalue() == "" and kept == 1,
            f"stderr={err.getvalue().strip()!r} kept={kept}")


PROBES = [
    ("an overflow is announced", _probe_overflow_is_announced),
    ("the notice names the plane and its counts",
     _probe_notice_names_plane_and_counts),
    ("the notice names the alert that left", _probe_notice_names_the_alert),
    ("every evicted alert is named", _probe_every_evicted_alert_is_named),
    ("an evicted hand-off signal is named", _probe_handoff_signal_is_named),
    ("nothing is announced below the cap", _probe_silent_below_cap),
    ("a deduped alert announces nothing", _probe_duplicate_stays_silent),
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
    with tempfile.TemporaryDirectory(prefix="alert-bounds-head-") as td:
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
        if line.startswith("alert_eviction_notice_rate="):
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
    print(f"alert_eviction_notice_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
