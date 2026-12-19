#!/usr/bin/env python3
"""bench_eviction_freshness_cleanup — does key-cap eviction drop freshness metadata?

    python3 scripts/bench/bench_eviction_freshness_cleanup.py --samples docs/experiments/E-341/raw/samples.jsonl
    python3 scripts/bench/bench_eviction_freshness_cleanup.py --broken   # rule-7 control

Probes:
  1. an evicted key's retired marker is removed
  2. an evicted key's witness anchor is removed
  3. preserved invariant: the newest keys remain on the board
  4. preserved invariant: a kept key's marker and witness remain
  5. preserved invariant: a bridge key is still protected from eviction

`--broken` restores the evicted key's freshness metadata in the snapshot after
the cap write, reproducing the pre-fix result.

The metric is `eviction_freshness_cleanup_accuracy`.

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

THRESHOLD = "eviction_freshness_cleanup_accuracy == 1.0"

PROBE_NAMES = (
    "an evicted key's retired marker is removed",
    "an evicted key's witness anchor is removed",
    "preserved invariant: the newest keys remain on the board",
    "preserved invariant: a kept key's marker and witness remain",
    "preserved invariant: a bridge key is still protected from eviction",
)

_BROKEN = False
_CAP = 2


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="evict-meta-"))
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


def _cap_write(root: pathlib.Path, key: str) -> None:
    before = bb.read_board(str(root))
    bb.write_key(str(root), key, f"{key} value", type_="decision")
    if not _BROKEN:
        return
    after = bb.read_board(str(root))
    evicted = [k for k in before.get("keys", {}) if k not in after.get("keys", {})]

    def restore(snap):
        for old in evicted:
            marker = (before.get("retired") or {}).get(old)
            if marker is not None:
                snap.setdefault("retired", {})[old] = marker
            anchor = (before.get("witness") or {}).get(old)
            if anchor is not None:
                snap.setdefault("witness", {})[old] = anchor

    _tamper_snapshot(root, restore)


def _setup_retired_evicted(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.a", "a", type_="decision")
    bb.write_key(str(root), "decision.b", "b", type_="decision")
    bb.retire(str(root), "decision.a", reason="done")
    _cap_write(root, "decision.c")


def _setup_kept_metadata(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.a", "a", type_="decision")
    bb.write_key(str(root), "decision.b", "b", type_="decision")
    bb.retire(str(root), "decision.b", reason="kept")
    _cap_write(root, "decision.c")


def _setup_bridge(root: pathlib.Path) -> None:
    bb.write_key(str(root), "status", "in-progress", type_="state")
    bb.write_key(str(root), "decision.a", "a", type_="decision")
    _cap_write(root, "decision.b")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo()
    old_cap = bb.MAX_KEYS
    try:
        bb.MAX_KEYS = _CAP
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
        bb.MAX_KEYS = old_cap
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_retired_removed(root, board):
        ok = ("decision.a" not in (board.get("keys") or {})
              and "decision.a" not in (board.get("retired") or {}))
        return ok, f"retired={sorted((board.get('retired') or {}))}"

    def check_witness_removed(root, board):
        ok = ("decision.a" not in (board.get("keys") or {})
              and "decision.a" not in (board.get("witness") or {}))
        return ok, f"witness={sorted((board.get('witness') or {}))}"

    def check_newest_kept(root, board):
        keys = sorted(board.get("keys") or {})
        return keys == ["decision.b", "decision.c"], f"keys={keys}"

    def check_kept_metadata(root, board):
        ok = ("decision.b" in (board.get("keys") or {})
              and "decision.b" in (board.get("retired") or {})
              and "decision.b" in (board.get("witness") or {})
              and "decision.a" not in (board.get("keys") or {}))
        return ok, (f"keys={sorted((board.get('keys') or {}))} "
                    f"retired={sorted((board.get('retired') or {}))} "
                    f"witness={sorted((board.get('witness') or {}))}")

    def check_bridge_kept(root, board):
        keys = sorted(board.get("keys") or {})
        return keys == ["decision.b", "status"], f"keys={keys}"

    return [
        _probe(PROBE_NAMES[0], _setup_retired_evicted, check_retired_removed),
        _probe(PROBE_NAMES[1], _setup_retired_evicted, check_witness_removed),
        _probe(PROBE_NAMES[2], _setup_retired_evicted, check_newest_kept),
        _probe(PROBE_NAMES[3], _setup_kept_metadata, check_kept_metadata),
        _probe(PROBE_NAMES[4], _setup_bridge, check_bridge_kept),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let cap eviction leave freshness metadata")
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
    print(f"eviction_freshness_cleanup_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
