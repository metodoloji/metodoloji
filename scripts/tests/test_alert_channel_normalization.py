"""E-398: pending and consumed alert channels normalize like stored channels.

The bench `scripts/bench/bench_alert_channel_normalization.py` is the measured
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


def test_padded_pending_and_consume_channels_match_stored_channel(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "notes", "info", "n1")
    bb.post_alert(root, "session", "info", "s1")
    assert [a["text"] for a in bb.pending_alerts(root, " notes ")] == ["n1"]
    taken = bb.consume_alerts(root, " notes ")
    assert [a["text"] for a in taken] == ["n1"]
    assert [a["text"] for a in bb.pending_alerts(root)] == ["s1"]


def test_blank_pending_filter_means_all_and_blank_consume_means_session(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "notes", "info", "n1")
    bb.post_alert(root, "session", "info", "s1")
    omitted = bb.pending_alerts(root)
    assert bb.pending_alerts(root, "") == omitted
    assert bb.pending_alerts(root, "   ") == omitted
    taken = bb.consume_alerts(root, "   ")
    assert [a["text"] for a in taken] == ["s1"]
    assert [a["text"] for a in bb.pending_alerts(root)] == ["n1"]


def test_padded_handoff_consume_completes_handshake(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "story.1", "done")
    taken = bb.consume_alerts(root, " handoff.ux ")
    assert len(taken) == 1 and taken[0]["channel"] == "handoff.ux"
    bb.rebuild(root)
    assert bb.read_board(root).get("alerts") == []
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_retired_only_channel_consume_delivers_nothing_but_clears(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "notes", "info", "withdrawn-claim")
    retired = bb.read_board(root)["alerts"][0]
    bb.retire(root, retired["id"], reason="done")
    assert bb.consume_alerts(root, " notes ") == []
    assert [a for a in bb.read_board(root)["alerts"]
            if a.get("channel") == "notes"] == []
