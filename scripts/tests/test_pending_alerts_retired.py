"""E-353: pending alerts exclude signals retired by id, channel or cited key.

The bench `scripts/bench/bench_pending_alerts_retired.py` is the measured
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


def test_pending_alerts_omits_retired_by_id_channel_and_key(tmp_path):
    bb.post_alert(str(tmp_path), "stop", "info", "withdraw me")
    aid = [a["id"] for a in bb.read_board(str(tmp_path))["alerts"]
           if a["text"] == "withdraw me"][0]
    bb.retire(str(tmp_path), aid, reason="withdrawn")
    assert bb.pending_alerts(str(tmp_path), "stop") == []

    bb.post_alert(str(tmp_path), "stop", "info", "channel note")
    bb.retire(str(tmp_path), "stop", reason="channel done")
    assert bb.pending_alerts(str(tmp_path), "stop") == []

    bb.post_handoff(str(tmp_path), "code-review", "E-900", "old note")
    bb.retire(str(tmp_path), "E-900", reason="superseded")
    assert bb.pending_alerts(str(tmp_path), "handoff.code-review") == []


def test_pending_alerts_keeps_live_alerts_after_unrelated_retirement(tmp_path):
    bb.post_alert(str(tmp_path), "stop", "info", "live note")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    alerts = bb.pending_alerts(str(tmp_path), "stop")
    assert [a["text"] for a in alerts] == ["live note"]
