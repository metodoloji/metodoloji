"""E-344: replace_handoff refuses to edit a retired signal.

The bench `scripts/bench/bench_replace_retired_handoff.py` is the measured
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


def test_replace_retired_alert_id_is_refused(tmp_path):
    bb.post_handoff(str(tmp_path), "ux", "prd.acme", "draft")
    aid = bb.read_board(str(tmp_path))["alerts"][0]["id"]
    bb.retire(str(tmp_path), aid, reason="withdrawn")
    ack = bb.replace_handoff(str(tmp_path), "ux", "prd.acme", "corrected")
    assert ack["ok"] is False and ack["retired"] is True
    assert ack["replaced"] is False
    alert = [a for a in bb.read_board(str(tmp_path))["alerts"]
             if a["id"] == aid][0]
    assert alert["text"] == "prd.acme: draft"


def test_replace_live_signal_still_works(tmp_path):
    bb.post_handoff(str(tmp_path), "ux", "prd.acme", "draft")
    ack = bb.replace_handoff(str(tmp_path), "ux", "prd.acme", "corrected")
    assert ack["ok"] is True and ack["replaced"] is True
    texts = [a["text"] for a in bb.read_board(str(tmp_path))["alerts"]
             if a.get("channel") == "handoff.ux"]
    assert texts == ["prd.acme: corrected"]
