"""E-412: write_key stores None value as empty text, not the string None.

The bench `scripts/bench/bench_write_value_none_normalization.py` is the
measured contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_none_value_stores_empty_and_equals_blank(tmp_path):
    root = str(tmp_path)
    ack = bb.write_key(root, "k", None)
    assert ack == {"ok": True, "key": "k", "hot": False, "root": root}
    assert bb.read_board(root)["keys"]["k"]["value"] == ""

    bb.write_key(root, "blank", "")
    assert bb.read_board(root)["keys"]["blank"]["value"] == ""

    writes = [e for e in bb.event_entries(bb.board_paths(root))
              if e.get("event") == "write"]
    assert [(e["key"], e["value"]) for e in writes] == [
        ("k", ""), ("blank", "")]


def test_values_keep_content_cap_and_scalar_conversion(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "padded", "  hi  ")
    assert bb.read_board(root)["keys"]["padded"]["value"] == "  hi  "

    long_value = "v" * (bb.MAX_VALUE_LEN + 100)
    bb.write_key(root, "long", long_value)
    assert bb.read_board(root)["keys"]["long"]["value"] == "v" * bb.MAX_VALUE_LEN

    bb.write_key(root, "num", 5)
    assert bb.read_board(root)["keys"]["num"]["value"] == "5"


def test_key_selector_and_replay_with_none_value(tmp_path):
    root = str(tmp_path)
    assert bb.write_key(root, "  padded  ", "v1")["key"] == "padded"
    assert bb.write_key(root, None, "v2") == {"ok": False, "error": "empty key"}
    assert list(bb.read_board(root)["keys"]) == ["padded"]

    bb.subscribe(root, "w", "k", channel="notes")
    bb.write_key(root, "k", None, hot=True)
    bb.write_key(root, "k", "real")
    board = bb.read_board(root)
    assert board["keys"]["k"]["value"] == "real"
    assert board["hot"] == "k"
    assert [(a["channel"], a["text"]) for a in board["alerts"]] == [
        ("notes", "key 'k' updated (note)")]
    bb.rebuild(root)
    rebuilt = bb.read_board(root)
    assert rebuilt["keys"] == board["keys"]
    assert rebuilt["alerts"] == board["alerts"]
    assert rebuilt["hot"] == "k"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
