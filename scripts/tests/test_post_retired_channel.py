"""E-355: posting an alert to a retired channel is refused.

The bench `scripts/bench/bench_post_retired_channel.py` is the measured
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


def test_post_alert_to_retired_channel_is_refused(tmp_path):
    bb.retire(str(tmp_path), "stop", reason="done")
    ack = bb.post_alert(str(tmp_path), "stop", "info", "note")
    assert ack["ok"] is False and ack["retired"] is True
    assert "retired" in ack["error"].lower()
    assert [a for a in bb.read_board(str(tmp_path))["alerts"]
            if a.get("channel") == "stop"] == []


def test_post_handoff_to_retired_channel_is_refused(tmp_path):
    bb.write_key(str(tmp_path), "E-901", "live", type_="state")
    bb.retire(str(tmp_path), "handoff.code-review", reason="closed")
    ack = bb.post_handoff(str(tmp_path), "code-review", "E-901", "note")
    assert ack["ok"] is False and ack["retired"] is True
    assert [a for a in bb.read_board(str(tmp_path))["alerts"]
            if a.get("channel") == "handoff.code-review"] == []


def test_active_channel_and_retired_alert_id_still_allow_posting(tmp_path):
    au = bb.post_alert(str(tmp_path), "stop", "info", "old")
    bb.retire(str(tmp_path), au["id"], reason="done")
    assert bb.post_alert(str(tmp_path), "stop", "info", "note")["ok"]
    assert len(bb.pending_alerts(str(tmp_path), "stop")) == 1
    bb.write_key(str(tmp_path), "E-901", "live", type_="state")
    assert bb.post_handoff(str(tmp_path), "code-review", "E-901", "note")["ok"]
    assert len(bb.pending_alerts(str(tmp_path), "handoff.code-review")) == 1
