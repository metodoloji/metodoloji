"""E-431: handoff.<skill> channels canonicalize case on every plane.

The bench `scripts/bench/bench_handoff_channel_case_canonicalization.py` is
the measured contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
from types import SimpleNamespace

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e431_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _capture(fn, args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def test_post_alert_mixed_case_handoff_channel_is_canonical_and_keeps_budget(tmp_path):
    root = str(tmp_path)
    text = "A" * 1200
    ack1 = bb.post_alert(root, "HANDOFF.DEV", "handoff", text)
    ack2 = bb.post_alert(root, "handoff.Dev", "info", text)
    assert ack1["channel"] == ack2["channel"] == "handoff.dev"
    alerts = bb.read_board(root)["alerts"]
    assert all(a["channel"] == "handoff.dev" for a in alerts)
    assert all(len(a["text"]) == bb.MAX_HANDOFF_TEXT for a in alerts)


def test_post_and_replace_handoff_mixed_case_skill_share_canonical_channel(tmp_path):
    root = str(tmp_path)
    posted = bb.post_handoff(root, "DEV", "E-1", "first note")
    old = bb.read_board(root)["alerts"][0]
    replaced = bb.replace_handoff(root, "Dev", "E-1", "second note")
    after = bb.read_board(root)["alerts"]
    assert posted["channel"] == "handoff.dev"
    assert replaced["channel"] == "handoff.dev" and replaced["replaced"] is True
    assert len(after) == 1
    assert after[0]["channel"] == "handoff.dev"
    assert after[0]["text"] == "E-1: second note"
    assert after[0]["id"] == old["id"] and after[0]["ts"] == old["ts"]
    assert len(bb.pending_handoffs(root, "dev")) == 1
    assert len(bb.pending_handoffs(root, " DEV ")) == 1


def test_mixed_case_padded_channel_selects_pending_consume_and_cli(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "HANDOFF.DEV", "handoff", "E-2: pickup")
    pending = bb.pending_alerts(root, "  HANDOFF.DEV  ")
    assert len(pending) == 1 and pending[0]["channel"] == "handoff.dev"
    alerts_out = _capture(cli.cmd_alerts, SimpleNamespace(
        project_root=root, channel=" Handoff.Dev "))
    assert alerts_out["alerts"][0]["channel"] == "handoff.dev"
    taken = bb.consume_alerts(root, " HANDOFF.DEV ")
    assert len(taken) == 1 and taken[0]["channel"] == "handoff.dev"
    bb.post_alert(root, "HANDOFF.DEV", "handoff", "E-3: second")
    consumed_out = _capture(cli.cmd_consume, SimpleNamespace(
        project_root=root, channel=" Handoff.Dev "))
    assert consumed_out["channel"] == "handoff.dev"
    assert len(consumed_out["alerts"]) == 1


def test_retire_mixed_case_handoff_withdraws_signal_and_is_idempotent(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "dev", "E-4", "pickup")
    ack = bb.retire(root, " HANDOFF.DEV ", reason="obsolete")
    board = bb.read_board(root)
    assert ack["ok"] is True and ack["target"] == "handoff.dev"
    assert ack["signals"] == 1
    assert "handoff.dev" in board["retired"]
    assert "HANDOFF.DEV" not in board["retired"]
    assert bb.pending_handoffs(root, "dev") == []
    events_before = len(bb.event_entries(bb.board_paths(root)))
    repeat = bb.retire(root, "handoff.dev", reason="obsolete")
    assert repeat["ok"] is True and repeat.get("duplicate") is True
    assert len(bb.event_entries(bb.board_paths(root))) == events_before


def test_mixed_case_handoff_subscription_routes_canonical_and_retired_posts_refused(tmp_path):
    sub_root = tmp_path / "sub"
    sub_root.mkdir()
    sub = bb.subscribe(str(sub_root), "w", "K*", channel="HANDOFF.DEV")
    assert sub["channel"] == "handoff.dev"
    long_key = "K" * 200
    bb.write_key(str(sub_root), long_key, "v")
    routed = bb.read_board(str(sub_root))["alerts"]
    assert len(routed) == 1 and routed[0]["channel"] == "handoff.dev"
    assert len(routed[0]["text"]) > bb.MAX_ALERT_TEXT
    unsub = bb.unsubscribe(str(sub_root), "w", "K*", channel=" HANDOFF.DEV ")
    assert unsub["ok"] is True and unsub["removed"] == 1

    ref_root = tmp_path / "ref"
    ref_root.mkdir()
    bb.retire(str(ref_root), "HANDOFF.DEV", reason="closed")
    before = len(bb.event_entries(bb.board_paths(str(ref_root))))
    refused = bb.post_alert(str(ref_root), "HANDOFF.DEV", "handoff", "E-5: x")
    assert refused["ok"] is False and refused.get("retired") is True
    assert not [a for a in bb.read_board(str(ref_root))["alerts"]
                if a.get("kind") == "handoff"]
    assert len(bb.event_entries(bb.board_paths(str(ref_root)))) == before


def test_mixed_case_handoff_survives_rebuild_and_tallies_canonical_skill(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "DEV", "E-6", "F" * 1200)
    bb.replace_handoff(root, "Dev", "E-6", "G" * 1200)
    live = bb.read_board(root)["alerts"]
    bb.rebuild(root)
    rebuilt = bb.read_board(root)["alerts"]
    assert live == rebuilt
    assert len(live) == 1 and live[0]["channel"] == "handoff.dev"
    assert len(live[0]["text"]) == bb.MAX_HANDOFF_TEXT
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
    bb.consume_alerts(root, "HANDOFF.DEV")
    bb.rebuild(root)
    board = bb.read_board(root)
    assert not [a for a in (board.get("alerts") or [])
                if a.get("channel") == "handoff.dev"]
    assert sum(tally.get("dev", 0)
               for tally in (board.get("consumed") or {}).values()) == 1
    assert bb.chain_health(root)["total_waiting"] == 0


def test_non_handoff_channels_stay_case_sensitive(tmp_path):
    root = str(tmp_path)
    a = bb.post_alert(root, "Notes", "info", "N" * 500)
    b = bb.post_alert(root, "notes", "info", "n" * 500)
    assert a["channel"] == "Notes" and b["channel"] == "notes"
    taken = bb.consume_alerts(root, "notes")
    assert [al["channel"] for al in taken] == ["notes"]
    left = bb.read_board(root)["alerts"]
    assert {al["channel"] for al in left} == {"Notes"}
    assert left[0]["text"] == "N" * bb.MAX_ALERT_TEXT
    bb.post_alert(root, " handoff.ux ", "handoff", "H" * 1200)
    handoff = [al for al in bb.read_board(root)["alerts"]
               if al["channel"] == "handoff.ux"]
    assert len(handoff[0]["text"]) == bb.MAX_HANDOFF_TEXT
