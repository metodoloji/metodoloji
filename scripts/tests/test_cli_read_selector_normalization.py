"""E-403: CLI read-side selectors normalize keys and handoff skills like the writers.

The bench `scripts/bench/bench_cli_read_selector_normalization.py` is the
measured contract; these tests pin the same rule on the shipped CLI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import time
from types import SimpleNamespace

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e403_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _capture(fn, args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def _read(root, key):
    return _capture(cli.cmd_read, SimpleNamespace(
        project_root=str(root), context=False, key=key))


def _witness(root, target):
    return _capture(cli.cmd_witness, SimpleNamespace(
        project_root=str(root), target=target))


def _handoffs(root, skill, freshness=True):
    return _capture(cli.cmd_handoffs, SimpleNamespace(
        project_root=str(root), skill=skill, only_current=False,
        freshness=freshness))


def test_padded_read_returns_trimmed_key_value_and_retired(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    out = _read(root, " k ")
    assert out["key"] == "k" and out["value"] == "v"
    bb.retire(root, "k", reason="superseded")
    retired = _read(root, " k ")
    assert retired["key"] == "k" and retired["value"] is None
    assert retired["retired"] is True
    assert retired["retired_reason"] == "superseded"


def test_padded_witness_target_matches_stored_and_retired(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    ev = {"event": "witness", "target": "k", "commit": "a" * 40,
          "tree": "b" * 40, "scope": "src/", "ts": time.time()}
    bb._append_event(bb.board_paths(root), ev)
    bb.rebuild(root)
    padded = _witness(root, " k ")
    exact = _witness(root, "k")
    assert padded["target"] == "k"
    assert padded["witness"] == exact["witness"]
    bb.retire(root, "k", reason="superseded")
    retired = _witness(root, " k ")
    assert retired["target"] == "k"
    assert retired["verdict"]["verdict"] == "RETIRED"


def test_padded_handoffs_skill_returns_trimmed_skill_and_freshness(tmp_path):
    root = str(tmp_path)
    bb.post_handoff(root, "ux", "story.1", "done")
    out = _handoffs(root, " ux ", freshness=True)
    assert out["skill"] == "ux"
    assert len(out["handoffs"]) == 1
    assert out["freshness"]["total"] == 1
    blank = _handoffs(root, "   ")
    assert "skill" not in blank and blank["waiting"] == {"ux": 1}


def test_blank_optional_selectors_act_like_omitted(tmp_path):
    root = str(tmp_path)
    bb.write_key(root, "k", "v")
    assert _read(root, "   ") == _read(root, None)
    left = _witness(root, "   ")
    right = _witness(root, None)
    assert "target" not in left and "target" not in right
    assert left["stored"] == right["stored"]
