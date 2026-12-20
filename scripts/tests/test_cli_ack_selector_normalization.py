"""E-405: CLI acks echo normalized selectors and report only real unset removals.

The bench `scripts/bench/bench_cli_ack_selector_normalization.py` is the
measured contract; these tests pin the same rule on the shipped CLI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
from types import SimpleNamespace

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e405_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _capture(fn, args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def _neighbors(root, node):
    return _capture(cli.cmd_neighbors, SimpleNamespace(
        project_root=str(root), node=node, relation=None))


def _consume(root, channel):
    return _capture(cli.cmd_consume, SimpleNamespace(
        project_root=str(root), channel=channel))


def _forget(root, keys):
    return _capture(cli.cmd_forget, SimpleNamespace(
        project_root=str(root), key=list(keys)))


def test_neighbors_echoes_normalized_node(tmp_path):
    root = str(tmp_path)
    bb.link(root, "a", "b", relation="owns")
    padded = _neighbors(root, "  a  ")
    assert padded["node"] == "a"
    assert padded["neighbors"] == _neighbors(root, "a")["neighbors"]
    long = "n" * 220
    bb.link(root, "n" * 200, "b", relation="owns")
    assert _neighbors(root, "  " + long + "  ")["node"] == "n" * 200


def test_consume_echoes_normalized_channel(tmp_path):
    root = str(tmp_path)
    bb.post_alert(root, "notes", "info", "n1")
    bb.post_alert(root, "session", "info", "s1")
    out = _consume(root, "  notes  ")
    assert out["channel"] == "notes"
    assert [a["text"] for a in out["alerts"]] == ["n1"]
    blank = _consume(root, "   ")
    assert blank["channel"] == "session"
    assert [a["text"] for a in blank["alerts"]] == ["s1"]


def test_multi_key_forget_normalizes_dedupes_and_reports_real_removals(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k1", "v1")
    bb.write_key(root, "k2", "v2")
    out = _forget(root, [" k1 ", "  k2  "])
    assert out == {"ok": True, "keys": ["k1", "k2"],
                   "removed": ["k1", "k2"], "refused": {}}
    assert bb.read_board(root)["keys"] == {}

    bb.write_key(root, "k3", "v3")
    deduped = _forget(root, [" k3 ", "k3"])
    assert deduped == {"ok": True, "key": "k3", "removed": True}

    bb.write_key(root, "k", "v")
    mixed = _forget(root, [" ghost ", " k "])
    assert mixed == {"ok": True, "keys": ["ghost", "k"],
                     "removed": ["k"], "refused": {}}


def test_forget_preserves_refusals_and_blank_single_key(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "status", "working")
    bb.write_key(root, "a", "va")
    out = _forget(root, ["status", "a"])
    assert out["ok"] is False
    assert out["removed"] == ["a"]
    assert set(out["refused"]) == {"status"}
    assert _forget(root, ["   "])["ok"] is False
    bb.rebuild(root)
    assert bb.doctor(root)["checks"]["drift"]["in_sync"] is True
