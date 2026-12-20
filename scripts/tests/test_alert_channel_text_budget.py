"""E-396: the alert text budget follows the normalized channel.

The bench `scripts/bench/bench_alert_channel_text_budget.py` is the measured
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


def _events(root) -> int:
    path = pathlib.Path(bb.board_paths(str(root))["events"])
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_padded_handoff_channel_keeps_handoff_budget(tmp_path):
    root = str(tmp_path)
    text = "r:" + "A" * 298
    ack = bb.post_alert(root, " handoff.ux ", "retired", text)
    assert ack["ok"] is True
    alerts = bb.read_board(root)["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["channel"] == "handoff.ux"
    assert alerts[0]["text"] == text
    assert len(alerts[0]["text"]) == 300


def test_padded_and_plain_handoff_notes_truncate_identically(tmp_path):
    root_padded = str(tmp_path / "padded")
    root_plain = str(tmp_path / "plain")
    text = "r:" + "B" * 1199
    bb.post_alert(root_padded, " handoff.ux ", "handoff", text)
    bb.post_alert(root_plain, "handoff.ux", "handoff", text)
    padded = bb.read_board(root_padded)["alerts"][0]
    plain = bb.read_board(root_plain)["alerts"][0]
    assert padded["channel"] == plain["channel"] == "handoff.ux"
    assert len(padded["text"]) == bb.MAX_HANDOFF_TEXT
    assert padded["text"] == plain["text"]


def test_non_handoff_and_blank_channels_keep_alert_budget(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "   ", "info", "C" * 500)
    bb.post_alert(root, "  notes  ", "info", "D" * 500)
    alerts = bb.read_board(root)["alerts"]
    assert [a["channel"] for a in alerts] == ["session", "notes"]
    assert [len(a["text"]) for a in alerts] == [bb.MAX_ALERT_TEXT, bb.MAX_ALERT_TEXT]


def test_padded_handoff_alert_survives_rebuild(tmp_path):
    root = str(tmp_path)
    text = "E" * 450
    bb.post_alert(root, " handoff.ux ", "handoff", text)
    bb.rebuild(root)
    alerts = bb.read_board(root)["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["channel"] == "handoff.ux"
    assert alerts[0]["text"] == text
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_dedup_spans_padded_and_unpadded_channel_spellings(tmp_path):
    root = str(tmp_path)
    text = "F" * 300
    first = bb.post_alert(root, " handoff.ux ", "retired", text)
    second = bb.post_alert(root, "handoff.ux", "retired", text)
    assert first["ok"] is True
    assert second.get("duplicate") is True
    assert len(bb.read_board(root)["alerts"]) == 1


def test_blank_text_refusal_and_real_handoff_preserved(tmp_path):
    root = str(tmp_path)
    ack = bb.post_handoff(root, "ux", "story.1", "G" * 450)
    assert ack["ok"] is True
    alerts = bb.read_board(root)["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["channel"] == "handoff.ux"
    assert alerts[0]["text"].startswith("story.1: ")
    assert len(alerts[0]["text"]) == len("story.1: ") + 450
    n = _events(root)
    blank = bb.post_alert(root, "handoff.ux", "info", "   ")
    assert blank["ok"] is False
    assert _events(root) == n
