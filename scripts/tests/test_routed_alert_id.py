"""E-389: routed subscription alerts also get distinct ids.

The bench `scripts/bench/bench_routed_alert_id.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def _freeze(monkeypatch, ts=1_800_000_000.0):
    monkeypatch.setattr(bb.time, "time", lambda: ts)


def test_same_instant_routed_alerts_get_distinct_ids(tmp_path, monkeypatch):
    _freeze(monkeypatch)
    root = str(tmp_path)
    bb.subscribe(root, "w", "k*", channel="notes")
    for i in range(3):
        bb.write_key(root, f"k{i}", "v")
    ids = [a["id"] for a in bb.pending_alerts(root, "notes")]
    assert len(ids) == 3 and len(set(ids)) == 3
    second = ids[1]
    ack = bb.retire(root, second, reason="done")
    assert ack["ok"] is True and ack["signals"] == 1
    live = sorted(a["id"] for a in bb.pending_alerts(root, "notes"))
    assert live == sorted([ids[0], ids[2]])


def test_routed_ids_stay_distinct_at_alert_cap(tmp_path, monkeypatch):
    _freeze(monkeypatch)
    root = str(tmp_path)
    bb.subscribe(root, "w", "k*", channel="notes")
    for i in range(bb.MAX_ALERTS + 8):
        bb.write_key(root, f"k{i:02d}", "v")
    notes = [a for a in bb.read_board(root)["alerts"]
             if a.get("channel") == "notes"]
    assert len(notes) == bb.MAX_ALERTS
    assert len({a["id"] for a in notes}) == len(notes)


def test_routed_ids_avoid_existing_markers_and_witnesses(tmp_path, monkeypatch):
    _freeze(monkeypatch)
    root = str(tmp_path)
    base = "a1800000000000001"
    bb.retire(root, base, reason="seed")
    board = bb.read_board(root)
    board.setdefault("witness", {})[base] = {
        "commit": "abc", "tree": "def", "scope": "none", "ts": 1_800_000_000.0}
    bb._write_snapshot_atomic(bb.board_paths(root), board)
    bb.subscribe(root, "w", "k*", channel="notes")
    bb.write_key(root, "k1", "v")
    routed = [a for a in bb.read_board(root)["alerts"]
              if a.get("channel") == "notes"]
    assert len(routed) == 1
    assert routed[0]["id"] != base
    bb.rebuild(root)
    assert [a["id"] for a in bb.pending_alerts(root, "notes")] == [routed[0]["id"]]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
