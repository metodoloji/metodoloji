"""E-438: cap, rotate and orphan doctor remedies carry the diagnosed project root.

The bench `scripts/bench/bench_doctor_remaining_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live engine.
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


def _warnings(root) -> list[str]:
    doc = bb.doctor(str(root))
    return list(doc.get("warnings") or []) + list(doc.get("signal_warnings") or [])


def _find_warning(root, needle: str) -> str:
    hits = [w for w in _warnings(root) if needle in w]
    assert len(hits) == 1, hits
    return hits[0]


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout.strip() or "{}")


def test_alerts_cap_and_orphan_remedies_target_the_diagnosed_root(tmp_path):
    root = str(tmp_path / "project")
    pathlib.Path(root).mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for i in range(bb.MAX_ALERTS):
        bb.post_alert(root, "session", "info", f"bat{i:03d}")
    bb.write_key(root, "E-999", "x")
    warning = _find_warning(root, "the next alert evicts")
    (consume,) = _commands(warning)
    assert ANCHOR in consume and f"--project-root {root}" in consume
    assert _run(consume, cwd)["ok"] is True
    assert not [w for w in _warnings(root) if "the next alert evicts" in w]
    orphan = _find_warning(root, "names a record with no file on disk")
    (unset,) = _commands(orphan)
    assert ANCHOR in unset and f"--project-root {root}" in unset
    assert _run(unset, cwd)["ok"] is True
    assert "E-999" not in bb.read_board(root)["keys"]
    assert not [w for w in _warnings(root)
                if "names a record with no file on disk" in w]
    assert not (cwd / ".metodoloji").exists()


def test_keys_cap_and_rotate_remedies_carry_the_diagnosed_root(tmp_path):
    keys = tmp_path / "keys"
    keys.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    for i in range(bb.MAX_KEYS - 4):
        bb.write_key(str(keys), f"k{i:03d}", "x")
    warning = _find_warning(keys, "the next write evicts")
    (unset,) = _commands(warning)
    assert ANCHOR in unset and f"--project-root {keys}" in unset
    assert _run(unset, cwd)["ok"] is True
    assert not [w for w in _warnings(keys) if "the next write evicts" in w]

    rotate_root = tmp_path / "rotate"
    rotate_root.mkdir()
    bb.write_key(str(rotate_root), "k", "v")
    events = pathlib.Path(bb.board_paths(str(rotate_root))["events"])
    with events.open("a", encoding="utf-8") as fh:
        for i in range(bb.MAX_EVENTS - 1):
            fh.write(json.dumps({"event": "tag", "tag": f"t{i}", "ts": 1}) + "\n")
    warning = _find_warning(rotate_root, "event log at bound")
    (rotate,) = _commands(warning)
    assert ANCHOR in rotate and f"--project-root {rotate_root}" in rotate
    assert _run(rotate, cwd)["ok"] is True
    assert not [w for w in _warnings(rotate_root) if "event log at bound" in w]
    assert not (cwd / ".metodoloji").exists()
