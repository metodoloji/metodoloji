"""E-240: the key plane's eviction names the key it dropped.

The bench (`scripts/bench/bench_key_eviction_notice.py`) is the record's
instrument and costs ~7 s; these pins keep the two facts it measures in the
ordinary suite by shrinking the cap instead of filling the real one.
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN / "hooks") not in sys.path:
    sys.path.insert(0, str(PLUGIN / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def test_eviction_names_the_key_it_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    monkeypatch.setattr(bb, "MAX_KEYS", 3)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        for i in range(3):
            bb.write_key(str(tmp_path), f"k{i}", "x")
        bb.write_key(str(tmp_path), "k3", "x")
    notice = err.getvalue()
    assert "bounds enforced" in notice and "oldest expired: k0" in notice
    assert "keys 3/3" in notice
    assert "k0" not in bb.read_board(str(tmp_path))["keys"]


def test_bridge_key_survives_the_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    monkeypatch.setattr(bb, "MAX_KEYS", 2)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        bb.write_key(str(tmp_path), "scope", "active")
        bb.write_key(str(tmp_path), "k1", "x")
        bb.write_key(str(tmp_path), "k2", "x")
    keys = bb.read_board(str(tmp_path))["keys"]
    assert "scope" in keys
    assert "scope" not in err.getvalue()
