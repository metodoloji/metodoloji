"""The alert cap warning must name the alert the next post drops.

At `alerts 32/32` the doctor said `oldest will expire soon` — no alert, no id, no
remedy. The victim now comes from the fold's own head (`alert_eviction_candidate`)
and the remedy is the shipped drain, `consume --channel`.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN / "hooks") not in sys.path:
    sys.path.insert(0, str(PLUGIN / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def _fill(root: str, count: int, *, kind: str = "info",
          channel: str = "session") -> None:
    for i in range(count):
        bb.post_alert(root, channel, kind, f"bat{i:03d}")


def _alerts_warnings(report: dict) -> list[str]:
    return [w for w in report["warnings"] if w.startswith("alerts ")]


def _predicted(report: dict) -> dict | None:
    return report["checks"]["caps"]["alerts"]["next_eviction"]


def test_warning_names_the_alert_that_will_go(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    _fill(root, bb.MAX_ALERTS)
    head = bb.pending_alerts(root, "session")[0]
    report = bb.doctor(root)
    (warning,) = _alerts_warnings(report)
    assert head["id"] in warning and f"'{head['text']}'" in warning
    assert "blackboard.py consume --channel session" in warning
    assert _predicted(report)["text"] == head["text"]

    before = [a["text"] for a in bb.pending_alerts(root, "session")]
    bb.post_alert(root, "session", "info", "overflow")
    after = [a["text"] for a in bb.pending_alerts(root, "session")]
    assert [t for t in before if t not in after] == [head["text"]]


def test_handoff_victim_is_named_as_a_baton(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    bb.post_alert(root, "handoff.bmad-dev", "handoff", "baton for the next stage")
    _fill(root, bb.MAX_ALERTS - 1)
    report = bb.doctor(root)
    (warning,) = _alerts_warnings(report)
    assert "drops a baton" in warning
    assert _predicted(report)["kind"] == "handoff"


def test_quiet_below_threshold_and_consuming_clears_it(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    _fill(root, 5)
    quiet = bb.doctor(root)
    assert _alerts_warnings(quiet) == []
    assert _predicted(quiet) is None

    _fill(root, bb.MAX_ALERTS - 5)
    assert _alerts_warnings(bb.doctor(root))
    assert bb.consume_alerts(root, "session")
    assert _alerts_warnings(bb.doctor(root)) == []
