"""E-370: memory scope closure treats a retired canvas node as withdrawn.

The bench `scripts/bench/bench_retired_canvas_scope_closure.py` is the measured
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


def _record(root, rid, scope):
    path = root / "docs" / "experiments" / f"{rid}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {rid} — Test\n\n"
        f"- **Date:** 2026-12-19\n"
        f"- **Code Scope:** {scope}\n",
        encoding="utf-8",
    )


def test_retired_canvas_node_is_not_traversed(tmp_path):
    _record(tmp_path, "E-900", "src/core.py")
    bb.write_key(str(tmp_path), "fix.x", "do it", type_="fix")
    bb.canvas_create(str(tmp_path), "m")
    bb.link(str(tmp_path), "fix.x", "canvas:m", "relates")
    bb.link(str(tmp_path), "canvas:m", "E-900", "relates")
    bb.retire(str(tmp_path), "m", reason="old")
    board = bb.read_board(str(tmp_path))
    assert "canvas:m" not in bb._memory_scope_nodes(board, "fix.x")
    assert bb._memory_scope(str(tmp_path), "fix.x", board) == ""
    bb.rebuild(str(tmp_path))
    board = bb.read_board(str(tmp_path))
    assert bb._memory_scope(str(tmp_path), "fix.x", board) == ""


def test_active_canvas_node_still_passes_scope(tmp_path):
    _record(tmp_path, "E-900", "src/core.py")
    bb.write_key(str(tmp_path), "fix.x", "do it", type_="fix")
    bb.canvas_create(str(tmp_path), "m")
    bb.link(str(tmp_path), "fix.x", "canvas:m", "relates")
    bb.link(str(tmp_path), "canvas:m", "E-900", "relates")
    board = bb.read_board(str(tmp_path))
    assert "canvas:m" in bb._memory_scope_nodes(board, "fix.x")
    assert bb._memory_scope(str(tmp_path), "fix.x", board) == "src/core.py"
