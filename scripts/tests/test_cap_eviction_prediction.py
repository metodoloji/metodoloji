"""The doctor's cap warning must name the key the next write will evict.

`keys 127/128 (≥90% — oldest will expire soon)` announced a loss without
naming it or offering a remedy. The fold's victim selector is a pure function
of the board, so the diagnostic can predict it — and must predict the SAME key
the fold would drop, which is why both sides call `key_eviction_candidate`.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN / "hooks") not in sys.path:
    sys.path.insert(0, str(PLUGIN / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def _fill(root: str, count: int) -> None:
    for i in range(count):
        bb.write_key(root, f"k{i:03d}", "x")


def _predicted(report: dict) -> str | None:
    return report["checks"]["caps"]["next_eviction"]


def test_cap_warning_names_the_next_victim_and_its_remedy(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    _fill(str(tmp_path), bb.MAX_KEYS)
    report = bb.doctor(str(tmp_path))
    victim = _predicted(report)
    assert victim == "k000"          # oldest unprotected key
    hits = [w for w in report["warnings"] if w.startswith("keys ")]
    assert hits and f"'{victim}'" in hits[0]
    assert f"unset --key {victim}" in hits[0]


def test_prediction_is_the_key_the_fold_actually_drops(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    _fill(root, bb.MAX_KEYS)
    victim = _predicted(bb.doctor(root))
    bb.write_key(root, "overflow", "x")
    keys = bb.read_board(root)["keys"]
    assert victim not in keys
    assert len(keys) == bb.MAX_KEYS


def test_protected_keys_are_never_predicted(tmp_path, monkeypatch):
    """A bridge key and the hot focus never expire, so naming either as the
    "oldest that will expire soon" would be a false promise."""
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    bb.write_key(root, "scope", "src/auth")     # oldest, protected
    bb.write_key(root, "hot.key", "x")
    bb.set_hot(root, "hot.key")
    _fill(root, bb.MAX_KEYS - 2)
    victim = _predicted(bb.doctor(root))
    assert victim not in bb._BRIDGE_KEYS
    assert victim != "hot.key"
