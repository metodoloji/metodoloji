"""E-354: a hand-off cannot be posted from a retired key.

The bench `scripts/bench/bench_post_retired_handoff.py` is the measured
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


def test_post_handoff_from_retired_key_is_refused(tmp_path):
    bb.write_key(str(tmp_path), "E-900", "old", type_="state")
    bb.retire(str(tmp_path), "E-900", reason="superseded")
    ack = bb.post_handoff(str(tmp_path), "code-review", "E-900", "do it")
    assert ack["ok"] is False and ack["retired"] is True
    assert "retired" in ack["error"].lower()
    board = bb.read_board(str(tmp_path))
    assert [a for a in board["alerts"]
            if a.get("channel") == "handoff.code-review"] == []
    assert bb.pending_handoffs(str(tmp_path), "code-review") == []


def test_replace_handoff_with_retired_source_is_refused(tmp_path):
    bb.write_key(str(tmp_path), "E-900", "old", type_="state")
    bb.retire(str(tmp_path), "E-900", reason="superseded")
    ack = bb.replace_handoff(str(tmp_path), "code-review", "E-900", "fixed")
    assert ack["ok"] is False and ack["retired"] is True
    assert bb.pending_handoffs(str(tmp_path), "code-review") == []


def test_active_and_forward_sources_still_post_and_replace(tmp_path):
    bb.write_key(str(tmp_path), "E-901", "live", type_="state")
    assert bb.post_handoff(str(tmp_path), "code-review", "E-901", "draft")["ok"]
    assert bb.pending_handoffs(str(tmp_path), "code-review")
    replaced = bb.replace_handoff(str(tmp_path), "code-review", "E-901", "fixed")
    assert replaced["ok"] and replaced["replaced"]
    sigs = bb.pending_handoffs(str(tmp_path), "code-review")
    assert len(sigs) == 1 and "fixed" in sigs[0]["text"]
    assert bb.post_handoff(str(tmp_path), "code-review", "E-999", "next")["ok"]
    texts = [s["text"] for s in bb.pending_handoffs(str(tmp_path), "code-review")]
    assert any("E-999" in t for t in texts)
