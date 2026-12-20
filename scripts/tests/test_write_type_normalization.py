"""E-408: write_key normalizes its type like the other kind labels.

The bench `scripts/bench/bench_write_type_normalization.py` is the measured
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


def _write_types(root):
    return [e for e in bb.event_entries(bb.board_paths(str(root)))
            if e.get("event") == "write"]


def test_padded_blank_none_and_overlong_types_normalize(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "padded", "v", type_="  state  ")
    bb.write_key(root, "blank", "v", type_="   ")
    bb.write_key(root, "none", "v", type_=None)
    bb.write_key(root, "long", "v", type_="  " + "z" * 60 + "  ")
    board = bb.read_board(root)
    assert board["keys"]["padded"]["type"] == "state"
    assert board["keys"]["blank"]["type"] == "note"
    assert board["keys"]["none"]["type"] == "note"
    assert board["keys"]["long"]["type"] == "z" * 50
    types = {e["key"]: e["type"] for e in _write_types(root)}
    assert types == {
        "padded": "state",
        "blank": "note",
        "none": "note",
        "long": "z" * 50,
    }


def test_padded_decision_surfaces_in_compact_context_memory(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "decision.padded", "Use SQLite", type_="  decision  ")
    ctx = bb.compact_context(root)
    decision = ctx["memory"]["decision"]
    assert len(decision) == 1
    assert decision[0]["key"] == "decision.padded"
    assert decision[0]["preview"] == "Use SQLite"
    assert ctx["memory"]["fix"] == []


def test_padded_tool_type_and_rewrite_to_note(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "last_tool.Edit", "docs/a.md", type_="  tool  ")
    bb.rebuild(root)
    board = bb.read_board(root)
    assert board["keys"]["last_tool.Edit"]["type"] == "tool"
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True

    bb.write_key(root, "decision.switch", "first", type_="decision")
    assert [r["key"] for r in bb.compact_context(root)["memory"]["decision"]] == [
        "decision.switch"
    ]
    bb.write_key(root, "decision.switch", "second", type_="   ")
    assert bb.compact_context(root)["memory"]["decision"] == []
    entry = bb.read_board(root)["keys"]["decision.switch"]
    assert entry["type"] == "note"
    assert entry["value"] == "second"


def test_exact_types_list_hot_retire_and_replay_preserved(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "state.key", "s", type_="state")
    bb.write_key(root, "decision.one", "d", type_="decision")
    bb.write_key(root, "fix.one", "f", type_="fix")
    bb.write_key(root, "procedure.one", "p", type_="procedure")
    bb.write_key(root, "idea.one", "i", type_="idea")
    bb.list_add(root, "todo", "item1")
    bb.write_key(root, "hotkey", "hv", type_="state")
    bb.set_hot(root, "hotkey")
    bb.retire(root, "state.key", reason="old")
    assert "state.key" in bb.retired_map(root)
    bb.write_key(root, "state.key", "fresh", type_="state")
    assert "state.key" not in bb.retired_map(root)

    before = bb.read_board(root)
    assert before["hot"] == "hotkey"
    assert before["keys"]["todo"]["type"] == "list"
    for key, kind in (
        ("state.key", "state"),
        ("decision.one", "decision"),
        ("fix.one", "fix"),
        ("procedure.one", "procedure"),
        ("idea.one", "idea"),
    ):
        assert before["keys"][key]["type"] == kind

    bb.rebuild(root)
    after = bb.read_board(root)
    assert after["keys"] == before["keys"]
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
