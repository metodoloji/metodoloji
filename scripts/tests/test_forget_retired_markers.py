"""E-339: forgetting a key removes its retired marker and witness anchor.

The bench `scripts/bench/bench_forget_retired_markers.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402


def test_forget_removes_retired_marker(tmp_path):
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="done")
    bb.forget_key(str(tmp_path), "decision.old")
    board = bb.read_board(str(tmp_path))
    assert "decision.old" not in board["keys"]
    assert "decision.old" not in board["retired"]
    assert "decision.old" not in bb.retired_map(str(tmp_path))


def test_forget_removes_witness_anchor_and_keeps_other(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.email=t@e.invalid",
         "-c", "user.name=t", "commit", "-q", "-m", "base"], check=True,
        stdin=subprocess.DEVNULL)
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.write_key(str(tmp_path), "decision.keep", "keep", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="done")
    bb.forget_key(str(tmp_path), "decision.old")
    board = bb.read_board(str(tmp_path))
    assert "decision.old" not in board["witness"]
    assert "decision.keep" in board["witness"]
    assert "decision.keep" in board["keys"]
