"""E-410: the write plane treats None arguments as blank, not the string None.

The bench `scripts/bench/bench_none_argument_normalization.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import contextlib
import io
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_none_relation_channel_and_kind_default(tmp_path):
    root = str(tmp_path)
    assert bb.link(root, "a", "b", relation=None)["relation"] == "related"
    assert bb.neighbors(root, "a") == [
        {"node": "b", "relation": "related", "direction": "out"}]

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        alert = bb.post_alert(root, None, None, "hello")
    assert alert["channel"] == "session"
    assert err.getvalue() == ""
    alert_board = bb.read_board(root)["alerts"]
    assert alert_board[0]["channel"] == "session"
    assert alert_board[0]["kind"] == "info"
    assert len(bb.pending_alerts(root, None)) == 1
    assert len(bb.consume_alerts(root, None)) == 1

    sub = bb.subscribe(root, "w", "k*", channel=None)
    assert sub["channel"] == "session"
    assert bb.read_board(root)["subscriptions"][0]["channel"] == "session"


def test_none_canvas_kind_and_content_default(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    assert bb.canvas_set(root, "c", "cell", None, kind=None)["ok"] is True
    cell = bb.read_board(root)["canvases"]["c"]["cells"]["cell"]
    assert cell["kind"] == "note"
    assert cell["content"] == ""


def test_none_selectors_are_refused_without_events(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    results = (
        bb.subscribe(root, None, "k*"),
        bb.subscribe(root, "w", None),
        bb.list_add(root, "k", None),
        bb.link(root, None, "b"),
        bb.link(root, "a", None),
        bb.add_tag(root, None),
        bb.record_watcher(root, None),
        bb.add_contribution(root, None, "note"),
        bb.add_contribution(root, "who", None),
        bb.post_handoff(root, "ux", None),
        bb.post_handoff(root, None, "E-1"),
        bb.replace_handoff(root, "ux", None),
        bb.replace_handoff(root, None, "E-1"),
        bb.canvas_create(root, None),
        bb.canvas_set(root, None, "cell", "x"),
        bb.canvas_watch(root, None, "docs/"),
    )
    assert all(r["ok"] is False for r in results)
    assert bb.read_board(root)["keys"] == {}
    assert bb.read_board(root)["links"] == []
    assert bb.read_board(root)["alerts"] == []
    assert bb.read_board(root)["tags"] == []
    assert bb.read_board(root)["contributions"] == []
    assert list(bb.read_board(root)["canvases"]) == ["c"]
    assert bb.read_canvas(root, None) == {
        "ok": True, "canvas": "", "exists": False, "cells": {}}


def test_none_note_and_exact_writes_survive_replay(tmp_path):
    root = str(tmp_path)
    bb.canvas_create(root, "c")
    ack = bb.post_handoff(root, "ux", "E-1", note=None)
    assert ack["ok"] is True
    assert [a["text"] for a in bb.read_board(root)["alerts"]] == ["E-1:"]

    bb.link(root, "a", "b", relation="owns")
    bb.canvas_set(root, "c", "c1", "content", kind="decision")
    bb.subscribe(root, "w", "k*", channel="notes")
    bb.post_alert(root, "notes", "info", "n1")
    bb.list_add(root, "todo", "item1")
    bb.add_tag(root, "tag1")
    bb.add_contribution(root, "who", "what")
    before = bb.read_board(root)
    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["keys"] == before["keys"]
    assert after["links"] == before["links"]
    assert after["canvases"] == before["canvases"]
    assert after["subscriptions"] == before["subscriptions"]
    assert after["alerts"] == before["alerts"]
    assert after["tags"] == before["tags"]
    assert after["contributions"] == before["contributions"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
