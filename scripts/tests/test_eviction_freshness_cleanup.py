"""E-341: key-cap eviction removes the evicted key's freshness metadata.

The bench `scripts/bench/bench_eviction_freshness_cleanup.py` is the measured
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


def test_cap_eviction_removes_evicted_freshness_metadata(tmp_path, monkeypatch):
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
    monkeypatch.setattr(bb, "MAX_KEYS", 2)
    bb.write_key(str(tmp_path), "decision.a", "a", type_="decision")
    bb.write_key(str(tmp_path), "decision.b", "b", type_="decision")
    bb.retire(str(tmp_path), "decision.a", reason="done")
    bb.write_key(str(tmp_path), "decision.c", "c", type_="decision")
    board = bb.read_board(str(tmp_path))
    assert "decision.a" not in board["keys"]
    assert "decision.a" not in board["retired"]
    assert "decision.a" not in board["witness"]
    assert "decision.b" in board["keys"]
    assert "decision.b" in board["witness"]
