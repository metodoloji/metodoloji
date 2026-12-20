"""E-388: alerts posted in the same instant get distinct ids.

The bench `scripts/bench/bench_same_instant_alert_id.py` is the measured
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


def test_same_instant_alerts_get_distinct_ids_and_edit_only_target(tmp_path, monkeypatch):
    _freeze(monkeypatch)
    root = str(tmp_path)
    bb.write_key(root, "a", "x")
    bb.write_key(root, "b", "x")
    first = bb.post_handoff(root, "ux", "a", "one")
    second = bb.post_handoff(root, "ux", "b", "two")
    assert first["id"] == "m1800000000000"
    assert second["id"] != first["id"]
    assert len(bb.pending_handoffs(root, "ux")) == 2
    ack = bb.replace_handoff(root, "ux", "b", "two-fixed")
    assert ack["ok"] is True and ack["count"] == 1
    assert [a["text"] for a in bb.read_board(root)["alerts"]] == [
        "a: one", "b: two-fixed"]


def test_retire_by_id_only_withdraws_that_alert(tmp_path, monkeypatch):
    _freeze(monkeypatch)
    root = str(tmp_path)
    bb.write_key(root, "a", "x")
    bb.write_key(root, "b", "x")
    first = bb.post_handoff(root, "ux", "a", "one")
    second = bb.post_handoff(root, "ux", "b", "two")
    bb.retire(root, second["id"], reason="done")
    pending = [a["text"] for a in bb.pending_handoffs(root, "ux")]
    assert pending == ["a: one"]
    assert second["id"] in bb.retired_map(root)
    assert first["id"] not in bb.retired_map(root)
    bb.rebuild(root)
    assert [a["text"] for a in bb.pending_handoffs(root, "ux")] == ["a: one"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_distinct_timestamps_keep_base_id(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setattr(bb.time, "time", lambda: 1_800_000_000.0)
    first = bb.post_alert(root, "session", "info", "first")
    monkeypatch.setattr(bb.time, "time", lambda: 1_800_000_000.123)
    second = bb.post_alert(root, "session", "info", "second")
    assert first["id"] == "m1800000000000"
    assert second["id"] == "m1800000000123"
