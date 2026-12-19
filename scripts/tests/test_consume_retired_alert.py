"""E-357: consume delivers only live alerts and skips retired signals.

The bench `scripts/bench/bench_consume_retired_alert.py` is the measured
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


def test_consume_skips_alert_retired_by_id_and_clears_it(tmp_path):
    ack = bb.post_alert(str(tmp_path), "stop", "info", "withdraw me")
    bb.retire(str(tmp_path), ack["id"], reason="withdrawn")
    assert bb.consume_alerts(str(tmp_path), "stop") == []
    board = bb.read_board(str(tmp_path))
    assert [a["text"] for a in board["alerts"]
            if a["channel"] == "stop"] == []


def test_consume_skips_retired_channel_and_retired_cited_key(tmp_path):
    bb.post_alert(str(tmp_path), "stop", "info", "channel note")
    bb.retire(str(tmp_path), "stop", reason="done")
    assert bb.consume_alerts(str(tmp_path), "stop") == []

    bb.write_key(str(tmp_path), "E-900", "old", type_="state")
    bb.post_handoff(str(tmp_path), "code-review", "E-900", "old note")
    bb.retire(str(tmp_path), "E-900", reason="superseded")
    assert bb.consume_alerts(str(tmp_path), "handoff.code-review") == []


def test_consume_returns_only_live_alert_on_mixed_channel(tmp_path):
    old = bb.post_alert(str(tmp_path), "stop", "info", "old note")
    bb.retire(str(tmp_path), old["id"], reason="withdrawn")
    bb.post_alert(str(tmp_path), "stop", "info", "live note")
    taken = bb.consume_alerts(str(tmp_path), "stop")
    assert [a["text"] for a in taken] == ["live note"]
    assert bb.pending_alerts(str(tmp_path), "stop") == []
