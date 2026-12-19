#!/usr/bin/env python3
"""bench_forget_retired_markers — does forget drop a key's freshness metadata?

    python3 scripts/bench/bench_forget_retired_markers.py --samples docs/experiments/E-339/raw/samples.jsonl
    python3 scripts/bench/bench_forget_retired_markers.py --broken   # rule-7 control

Probes:
  1. forgetting a retired key removes its retired marker
  2. forgetting a key removes its witness anchor
  3. retired_map has no entry for the forgotten key
  4. preserved invariant: forgetting still removes the key
  5. preserved invariant: the other key's marker and witness remain
  6. preserved invariant: forgetting an active key adds no retired marker

`--broken` restores the forgotten key's freshness metadata in the snapshot
after the forget, reproducing the pre-fix result.

The metric is `forget_freshness_cleanup_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

THRESHOLD = "forget_freshness_cleanup_accuracy == 1.0"

PROBE_NAMES = (
    "forgetting a retired key removes its retired marker",
    "forgetting a key removes its witness anchor",
    "retired_map has no entry for the forgotten key",
    "preserved invariant: forgetting still removes the key",
    "preserved invariant: the other key's marker and witness remain",
    "preserved invariant: forgetting an active key leaves no stale metadata",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="forget-meta-"))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "baseline")
    return root


def _tamper_snapshot(root: pathlib.Path, mutate) -> None:
    p = bb.board_paths(str(root))
    snap = bb._read_snapshot(p)
    mutate(snap)
    bb._write_snapshot_atomic(p, snap)


def _forget(root: pathlib.Path, key: str) -> dict:
    if not _BROKEN:
        return bb.forget_key(str(root), key)
    before = bb.read_board(str(root))
    ack = bb.forget_key(str(root), key)
    marker = (before.get("retired") or {}).get(key)
    anchor = (before.get("witness") or {}).get(key)

    def restore(snap):
        if marker is not None:
            snap.setdefault("retired", {})[key] = marker
        if anchor is not None:
            snap.setdefault("witness", {})[key] = anchor

    _tamper_snapshot(root, restore)
    return ack


def _setup_retired(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.retire(str(root), "decision.old", reason="done")
    _forget(root, "decision.old")


def _setup_two_keys(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.write_key(str(root), "decision.keep", "keep", type_="decision")
    bb.retire(str(root), "decision.old", reason="done")
    _forget(root, "decision.old")


def _setup_active(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.live", "live", type_="decision")
    _forget(root, "decision.live")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo()
    try:
        setup(root)
        board = bb.read_board(str(root))
        ok, detail = check(root, board)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_retired(root, board):
        return "decision.old" not in (board.get("retired") or {}), (
            f"retired={sorted((board.get('retired') or {}))}")

    def check_witness(root, board):
        return "decision.old" not in (board.get("witness") or {}), (
            f"witness={sorted((board.get('witness') or {}))}")

    def check_retired_map(root, board):
        return "decision.old" not in bb.retired_map(str(root)), (
            f"retired_map={sorted(bb.retired_map(str(root)))}")

    def check_key_gone(root, board):
        return "decision.old" not in (board.get("keys") or {}), (
            f"keys={sorted((board.get('keys') or {}))}")

    def check_other_kept(root, board):
        ok = ("decision.old" not in (board.get("retired") or {})
              and "decision.old" not in (board.get("witness") or {})
              and "decision.keep" in (board.get("keys") or {})
              and "decision.keep" in (board.get("witness") or {}))
        return ok, (f"keys={sorted((board.get('keys') or {}))} "
                    f"witness={sorted((board.get('witness') or {}))}")

    def check_active_no_marker(root, board):
        ok = ("decision.live" not in (board.get("keys") or {})
              and "decision.live" not in (board.get("retired") or {})
              and "decision.live" not in (board.get("witness") or {}))
        return ok, (f"keys={sorted((board.get('keys') or {}))} "
                    f"retired={sorted((board.get('retired') or {}))} "
                    f"witness={sorted((board.get('witness') or {}))}")

    return [
        _probe(PROBE_NAMES[0], _setup_retired, check_retired),
        _probe(PROBE_NAMES[1], _setup_retired, check_witness),
        _probe(PROBE_NAMES[2], _setup_retired, check_retired_map),
        _probe(PROBE_NAMES[3], _setup_retired, check_key_gone),
        _probe(PROBE_NAMES[4], _setup_two_keys, check_other_kept),
        _probe(PROBE_NAMES[5], _setup_active, check_active_no_marker),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let forget leave freshness metadata behind")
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
    print(f"forget_freshness_cleanup_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
