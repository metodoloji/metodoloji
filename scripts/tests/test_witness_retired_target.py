"""E-343: `witness --target` reports RETIRED for a retired key.

The bench `scripts/bench/bench_witness_retired_target.py` is the measured
contract; these tests pin the same rule on the shipped CLI.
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
    "bb_cli_e343_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _witness(root, target):
    args = SimpleNamespace(project_root=str(root), target=target)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_witness(args)
    return json.loads(buf.getvalue())


def test_witness_target_reports_retired(tmp_path):
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    out = _witness(tmp_path, "decision.old")
    assert out["verdict"]["verdict"] == "RETIRED"
    assert "retired" in out["verdict"]["reason"].lower()


def test_witness_active_target_stays_non_retired(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    out = _witness(tmp_path, "decision.live")
    assert out["verdict"]["verdict"] != "RETIRED"
