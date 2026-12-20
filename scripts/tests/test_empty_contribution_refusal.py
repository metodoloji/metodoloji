"""E-391: contributing an empty note is refused without an event.

The bench `scripts/bench/bench_empty_contribution_refusal.py` is the measured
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


def test_blank_contribution_is_refused_without_event(tmp_path):
    root = str(tmp_path)
    bb.add_contribution(root, "a", "did a")
    n = _events(root)
    for value in ("", "   "):
        ack = bb.add_contribution(root, "ux", value)
        assert ack["ok"] is False and "error" in ack
    assert _events(root) == n
    assert [(c["who"], c["what"])
            for c in bb.read_board(root)["contributions"]] == [("a", "did a")]


def test_named_contribution_trims_and_replays(tmp_path):
    root = str(tmp_path)
    n = _events(root)
    ack = bb.add_contribution(root, "  ux  ", "  Katkı ✓  ")
    assert ack == {"ok": True, "who": "ux"}
    assert _events(root) == n + 1
    before = bb.read_board(root)["contributions"]
    assert [(c["who"], c["what"]) for c in before] == [("ux", "Katkı ✓")]
    bb.rebuild(root)
    after = bb.read_board(root)["contributions"]
    assert after == before
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True


def test_refused_blank_contribution_does_not_evict_full_plane(tmp_path):
    root = str(tmp_path)
    for i in range(bb.MAX_CONTRIBUTIONS):
        bb.add_contribution(root, "w", f"note {i:03d}")
    before = bb.read_board(root)["contributions"]
    n = _events(root)
    assert bb.add_contribution(root, "ux", "   ")["ok"] is False
    assert _events(root) == n
    assert bb.read_board(root)["contributions"] == before
