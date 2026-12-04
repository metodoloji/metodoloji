"""The key-plane cap remedy must free enough keys to clear its own warning.

`keys 122/128 … free it first with unset --key E-125` freed one key, left 121,
and the same warning returned. The remedy is now the fold's own drop-order
prefix, sized to the count that clears the threshold (E-246).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN / "hooks") not in sys.path:
    sys.path.insert(0, str(PLUGIN / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

CLI = PLUGIN / "hooks" / "scripts" / "blackboard.py"


def _fill(root: str, count: int) -> None:
    for i in range(count):
        bb.write_key(root, f"k{i:03d}", "x")


def _keys_warnings(report: dict) -> list[str]:
    return [w for w in report["warnings"] if w.startswith("keys ")]


def _run(root: str, *tail: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), *tail,
                           "--project-root", root],
                          capture_output=True, text=True, encoding="utf-8",
                          stdin=subprocess.DEVNULL)


def test_remedy_count_is_the_set_that_clears_the_threshold(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    _fill(root, bb.MAX_KEYS - 4)
    board = bb.read_board(root)
    victims = bb.key_eviction_victims(board, 0)
    needed = len(board["keys"]) - len(victims)
    # The doctor warns below 90%: freeing `victims` must land under the line.
    assert needed * 100 < 90 * bb.MAX_KEYS
    assert victims == bb.key_eviction_order(board)[:len(victims)]


def test_running_the_printed_set_clears_the_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    _fill(root, bb.MAX_KEYS - 4)
    assert _keys_warnings(bb.doctor(root))
    board = bb.read_board(root)
    from engine.modules.blackboard_diagnostics import _cap_keys_target
    needed = len(board["keys"]) - _cap_keys_target(bb.MAX_KEYS)
    victims = bb.key_eviction_order(board)[:needed]
    args = ["unset"]
    for victim in victims:
        args += ["--key", victim]
    proc = _run(root, *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _keys_warnings(bb.doctor(root)) == []


def test_multi_key_unset_refuses_protected_and_keeps_the_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    root = str(tmp_path)
    bb.write_key(root, "scope", "src/auth")
    _fill(root, 5)
    proc = _run(root, "unset", "--key", "scope", "--key", "k000")
    ack = json.loads(proc.stdout.strip().splitlines()[-1])
    assert proc.returncode != 0
    assert ack["removed"] == ["k000"]
    assert "scope" in ack["refused"]
    keys = bb.read_board(root)["keys"]
    assert "k000" not in keys and "scope" in keys
