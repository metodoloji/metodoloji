#!/usr/bin/env python3
"""A capped key plane must say WHICH key it dropped, on the real write path.

    python3 scripts/bench/bench_key_eviction_notice.py --samples docs/experiments/E-240/raw/samples.jsonl
    python3 scripts/bench/bench_key_eviction_notice.py --broken   # rule-7 control (pre-change tree)

E-113 made the bounded planes announce an eviction, and its bench proved the key
plane does so by calling the notice emitter directly. The shipped path never
reached it: `write_key` checked `len(keys) > MAX_KEYS` AFTER the fold had already
capped the plane, so the condition could not be true, and a 130-write probe on
this tree lost two keys and printed nothing. Even when it fires, "oldest
expired" names no key, so a vanished working key cannot be restored.

The probes drive real writes past the cap in the JSON backend and read the
notice the process actually printed. `--broken` extracts the pre-change tree and
runs the same probes there, where no notice exists.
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
THRESHOLD = "key_eviction_attribution_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def _fill(root: str, count: int, start: int = 0) -> None:
    for i in range(start, start + count):
        bb.write_key(root, f"k{i:03d}", "x")


def _overflow() -> tuple[str, set[str], dict]:
    """Write past the cap; return (stderr, dropped keys, final board)."""
    with tempfile.TemporaryDirectory(prefix="key-evict-") as root:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _fill(root, bb.MAX_KEYS + 1)
        board = bb.read_board(root)
    # Before the overflow every key k000..kNNN existed; whatever is missing was
    # evicted, which is the truth the notice has to match.
    expected = {f"k{i:03d}" for i in range(bb.MAX_KEYS + 1)}
    return err.getvalue(), expected - set(board["keys"]), board


def _named(stderr: str) -> set[str]:
    named: set[str] = set()
    for line in stderr.splitlines():
        if "bounds enforced" not in line or "keys" not in line:
            continue
        if "oldest expired: " in line:
            named |= {part.strip().rstrip("…").strip()
                      for part in line.split("oldest expired: ", 1)[1].split(",")}
    return {name for name in named if name}


def _probe_announced() -> tuple[bool, str]:
    stderr, dropped, _ = _overflow()
    ok = bool(dropped) and "bounds enforced" in stderr and "keys" in stderr
    return ok, f"dropped={sorted(dropped)} stderr={stderr.strip()[:100]!r}"


def _probe_named_exactly() -> tuple[bool, str]:
    stderr, dropped, _ = _overflow()
    named = _named(stderr)
    ok = bool(dropped) and named == dropped
    return ok, f"named={sorted(named)} dropped={sorted(dropped)}"


def _probe_counts_carried() -> tuple[bool, str]:
    stderr, _, board = _overflow()
    expected = f"keys {len(board['keys'])}/{bb.MAX_KEYS}"
    return expected in stderr, f"expected {expected!r} in {stderr.strip()[:100]!r}"


def _probe_silent_below_cap() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="key-evict-") as root:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            _fill(root, bb.MAX_KEYS)
        board = bb.read_board(root)
    ok = err.getvalue() == "" and len(board["keys"]) == bb.MAX_KEYS
    return ok, f"stderr={err.getvalue().strip()!r} keys={len(board['keys'])}"


def _probe_protected_survives() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="key-evict-") as root:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            bb.write_key(root, "scope", "active")   # a _BRIDGE_KEYS member
            _fill(root, bb.MAX_KEYS)
        board = bb.read_board(root)
    named = _named(err.getvalue())
    ok = ("scope" in board["keys"] and "scope" not in named
          and bool(named) and named.issubset(set(board["keys"]) | named))
    return ok, f"bridge_present={'scope' in board['keys']} named={sorted(named)[:3]}"


PROBES = [
    ("an eviction past the cap is announced", _probe_announced),
    ("the notice names exactly the dropped key", _probe_named_exactly),
    ("the notice still carries used/cap", _probe_counts_carried),
    ("no notice is printed below the cap", _probe_silent_below_cap),
    ("a protected bridge key survives and is not named", _probe_protected_survives),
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
    with tempfile.TemporaryDirectory(prefix="key-evict-head-") as td:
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
        if line.startswith("key_eviction_attribution_rate="):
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
    print(f"key_eviction_attribution_rate={_score(results)}")
    # The printed number is the verdict; the control must report a low score.
    return 0


if __name__ == "__main__":
    sys.exit(main())
