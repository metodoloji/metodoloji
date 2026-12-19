"""E-326: a retired direction is absent from doctor's liveness checks.

The bench `scripts/bench/bench_retired_direction_doctor.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.blackboard as bb  # noqa: E402


def _clock(monkeypatch):
    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(bb.time, "time", lambda: now["t"])
    return now


def test_retired_direction_is_not_reported_present_or_warned(tmp_path, monkeypatch):
    root = str(tmp_path)
    clock = _clock(monkeypatch)
    bb.write_key(root, "direction", "ship memory", type_="direction")
    clock["t"] += 31 * 86400
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)
    bb.retire(root, "direction", "superseded")
    doc = bb.doctor(root)
    info = doc["checks"]["direction"]
    assert info["present"] is False
    assert info["status"] == "ok"
    assert not any("direction set but not updated" in w for w in doc["warnings"])
    assert not any("direction drift" in w for w in doc["signal_warnings"])


def test_active_direction_still_reports_staleness_and_drift(tmp_path, monkeypatch):
    root = str(tmp_path)
    clock = _clock(monkeypatch)
    bb.write_key(root, "direction", "ship memory", type_="direction")
    clock["t"] += 31 * 86400
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)
    doc = bb.doctor(root)
    info = doc["checks"]["direction"]
    assert info["present"] is True
    assert info["status"] == "warn"
    assert any("direction set but not updated" in w for w in doc["warnings"])
    assert any("direction drift" in w for w in doc["signal_warnings"])


def test_rewriting_a_retired_direction_reasserts_the_doctor_check(tmp_path, monkeypatch):
    root = str(tmp_path)
    clock = _clock(monkeypatch)
    bb.write_key(root, "direction", "ship memory", type_="direction")
    bb.retire(root, "direction", "paused")
    bb.write_key(root, "direction", "ship memory again", type_="direction")
    clock["t"] += 31 * 86400
    bb.write_key(root, "story.1-1", "in progress", type_="state", hot=True)
    doc = bb.doctor(root)
    assert doc["checks"]["direction"]["present"] is True
    assert any("direction set but not updated" in w for w in doc["warnings"])
