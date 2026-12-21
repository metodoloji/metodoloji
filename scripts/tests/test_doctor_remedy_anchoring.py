"""E-433: every doctor remedy prints a runnable plugin-anchored command.

The bench `scripts/bench/bench_doctor_remedy_anchoring.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
ANCHOR = str(PLUGIN / "hooks" / "scripts" / "blackboard.py")

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402


def _commands(warning: str) -> list[str]:
    return re.findall(r"`([^`]+)`", warning)


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    assert len(hits) == 1, hits
    return hits[0]


def _run(command: str, root) -> dict:
    proc = subprocess.run(
        shlex.split(command) + ["--project-root", str(root)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def _drifted_board(root) -> None:
    bb.write_key(root, "kept", "v")
    snap_path = pathlib.Path(bb.board_paths(root)["snapshot"])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    snap["keys"]["ghost"] = {"value": "x", "type": "note", "updated": 1.0}
    snap_path.write_text(json.dumps(snap), encoding="utf-8")


def test_drift_warning_prints_runnable_anchored_rebuild(tmp_path):
    _drifted_board(str(tmp_path))
    warning = _find_warning(tmp_path, "drifts from the event stream")
    commands = _commands(warning)
    assert len(commands) == 1
    assert ANCHOR in commands[0] and " rebuild" in commands[0]
    assert _run(commands[0], tmp_path)["ok"] is True
    assert bb.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
    assert not [w for w in _warnings(tmp_path)
                if "drifts from the event stream" in w]


def test_blocked_tag_warning_prints_runnable_anchored_untag(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    bb.add_tag(root, "blocked")
    warning = _find_warning(tmp_path, "blocked")
    commands = _commands(warning)
    assert len(commands) == 1
    assert ANCHOR in commands[0] and " untag " in commands[0]
    assert "--tag blocked" in commands[0]
    assert _run(commands[0], tmp_path)["ok"] is True
    assert "blocked" not in bb.read_board(root)["tags"]
    assert not [w for w in _warnings(tmp_path) if "blocked" in w]


def test_stale_direction_warning_prints_runnable_refresh_and_retire(tmp_path, monkeypatch):
    root = str(tmp_path)
    old = bb.time.time() - 31 * 86400
    monkeypatch.setattr(bb.time, "time", lambda: old)
    bb.write_key(root, "direction", "ship it", type_="direction")
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    monkeypatch.undo()
    warning = _find_warning(tmp_path, "direction set but not updated")
    commands = _commands(warning)
    assert len(commands) == 2
    refresh = [c for c in commands if " write " in c and "--key direction" in c]
    retire = [c for c in commands if " handoff-retire " in c]
    assert refresh and retire
    assert ANCHOR in refresh[0] and ANCHOR in retire[0]
    assert "--retire direction" in retire[0] and "--reason" in retire[0]
    assert _run(refresh[0].replace("<direction>", "north"), tmp_path)["ok"] is True
    board = bb.read_board(root)
    assert board["keys"]["direction"]["value"] == "north"
    assert "direction" not in (board.get("retired") or {})
    assert not [w for w in _warnings(tmp_path)
                if "direction set but not updated" in w]


def test_stale_direction_retire_clears_warning(tmp_path, monkeypatch):
    root = str(tmp_path)
    old = bb.time.time() - 31 * 86400
    monkeypatch.setattr(bb.time, "time", lambda: old)
    bb.write_key(root, "direction", "ship it", type_="direction")
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    monkeypatch.undo()
    warning = _find_warning(tmp_path, "direction set but not updated")
    retire = [c for c in _commands(warning) if " handoff-retire " in c]
    assert retire and ANCHOR in retire[0]
    assert _run(retire[0].replace("<why>", "obsolete"), tmp_path)["ok"] is True
    assert "direction" in (bb.read_board(root).get("retired") or {})
    assert not [w for w in _warnings(tmp_path)
                if "direction set but not updated" in w]


def test_direction_drift_warning_prints_runnable_anchored_link(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "direction", "ship it", type_="direction")
    bb.write_key(root, "story.1", "working", type_="state", hot=True)
    warning = _find_warning(tmp_path, "direction drift")
    commands = _commands(warning)
    link = [c for c in commands if " link " in c]
    assert len(commands) == 2 and link
    assert ANCHOR in link[0]
    assert "--a story.1" in link[0] and "--b direction" in link[0]
    assert "--relation informs" in link[0]
    assert _run(link[0], tmp_path)["ok"] is True
    assert bb.doctor(root)["checks"]["direction"]["linked_to_hot"] is True
    assert not [w for w in _warnings(tmp_path) if "direction drift" in w]


def test_every_doctor_warning_command_is_anchored_and_healthy_board_is_read_only(tmp_path, monkeypatch):
    drift = tmp_path / "drift"
    drift.mkdir()
    _drifted_board(drift)
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    bb.write_key(str(blocked), "story.1", "working", type_="state", hot=True)
    bb.add_tag(str(blocked), "blocked")
    direction = tmp_path / "direction"
    direction.mkdir()
    bb.write_key(str(direction), "direction", "ship it", type_="direction")
    bb.write_key(str(direction), "story.1", "working", type_="state", hot=True)
    stale = tmp_path / "stale"
    stale.mkdir()
    old = bb.time.time() - 31 * 86400
    monkeypatch.setattr(bb.time, "time", lambda: old)
    bb.write_key(str(stale), "direction", "ship it", type_="direction")
    bb.write_key(str(stale), "story.1", "working", type_="state", hot=True)
    monkeypatch.undo()
    commands = [c for root in (drift, blocked, direction, stale)
                for warning in _warnings(root) for c in _commands(warning)]
    assert len(commands) >= 5
    assert all(ANCHOR in c for c in commands)
    assert not [c for c in commands
                if c.startswith(("blackboard.py ", "rebuild", "untag ", "write ",
                                 "link ", "handoff-retire "))]

    healthy = tmp_path / "healthy"
    healthy.mkdir()
    bb.write_key(str(healthy), "k", "v")
    before = pathlib.Path(bb.board_paths(str(healthy))["events"]).read_text(encoding="utf-8")
    doc = bb.doctor(str(healthy))
    after = pathlib.Path(bb.board_paths(str(healthy))["events"]).read_text(encoding="utf-8")
    assert doc["verdict"] == "HEALTHY" and not doc.get("warnings")
    assert before == after
    assert ANCHOR in diag._stale_handoff_remedy(True)
    assert ANCHOR in diag._stale_handoff_remedy(False)
