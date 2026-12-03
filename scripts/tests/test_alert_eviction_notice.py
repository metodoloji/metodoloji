"""The alert plane must announce the alert it evicts, by name.

`post_alert` checked the bound after the fold had already capped the plane, so
`alert_count > MAX_ALERTS` could never be true: ten alerts vanished from the
shared pool without a line of output. The notice now reads the difference
before/after the fold, like the key plane does since E-240.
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


def _flood(root: str, count: int, *, kind: str = "info") -> str:
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        for i in range(count):
            bb.post_alert(root, "session", kind, f"bat{i:03d}")
    return err.getvalue()


def test_overflow_names_the_evicted_alert(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    stderr = _flood(str(tmp_path), bb.MAX_ALERTS + 1)
    assert "bounds enforced" in stderr
    assert f"alerts {bb.MAX_ALERTS}/{bb.MAX_ALERTS}" in stderr
    assert "bat000" in stderr          # the one that actually left
    assert "bat001" not in stderr      # nothing it did not drop


def test_evicted_handoff_signal_is_named(tmp_path, monkeypatch):
    """MAX_ALERTS is a pool shared with waiting hand-off signals — losing one
    silently loses a baton, so its notice is the one that matters most."""
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    stderr = _flood(str(tmp_path), bb.MAX_ALERTS + 1, kind="handoff")
    assert "bat000" in stderr


def test_quiet_below_cap_and_on_deduped_alert(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    stderr = _flood(root, 5)
    assert stderr == ""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        bb.post_alert(root, "session", "retired", "same sentence")
        bb.post_alert(root, "session", "retired", "same sentence")
    assert err.getvalue() == ""
    kinds = [a["kind"] for a in bb.pending_alerts(root, "session")]
    assert kinds.count("retired") == 1
