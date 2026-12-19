"""E-330: retiring the hot key clears the live focus, and replay agrees.

The bench `scripts/bench/bench_retired_hot_focus.py` is the measured contract;
these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402


def _hot_then_retired(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "in progress", type_="state",
                 hot=True)
    bb.retire(str(tmp_path), "story.1-1", reason="done")
    return tmp_path


def test_retiring_hot_key_clears_hot_and_surfaces(tmp_path):
    _hot_then_retired(tmp_path)
    assert bb.read_board(str(tmp_path))["hot"] is None
    ctx = bb.compact_context(str(tmp_path))
    assert ctx["hot"] is None and ctx["hot_meta"] is None
    focus = (diag.doctor(str(tmp_path)).get("checks") or {}).get("focus") or {}
    assert focus.get("hot") is None
    bb.rebuild(str(tmp_path))
    assert bb.read_board(str(tmp_path))["hot"] is None


def test_retiring_non_hot_key_keeps_hot_focus(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "in progress", type_="state",
                 hot=True)
    bb.write_key(str(tmp_path), "story.1-2", "queued", type_="state")
    bb.retire(str(tmp_path), "story.1-2", reason="dropped")
    assert bb.read_board(str(tmp_path))["hot"] == "story.1-1"


def test_rewriting_retired_key_with_hot_sets_focus(tmp_path):
    _hot_then_retired(tmp_path)
    bb.write_key(str(tmp_path), "story.1-1", "restarted", type_="state",
                 hot=True)
    assert bb.read_board(str(tmp_path))["hot"] == "story.1-1"
