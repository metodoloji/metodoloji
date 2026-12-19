"""E-338: CLI `read --key` does not return a retired value as live.

The bench `scripts/bench/bench_cli_read_retired_key.py` is the measured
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
    "bb_cli_e338_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _read(root, key):
    args = SimpleNamespace(project_root=str(root), context=False, key=key)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_read(args)
    return json.loads(buf.getvalue())


def test_retired_key_read_is_withdrawn(tmp_path):
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    out = _read(tmp_path, "decision.old")
    assert out["value"] is None
    assert out["retired"] is True
    assert out["retired_reason"] == "superseded"


def test_active_key_read_is_unchanged(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    out = _read(tmp_path, "decision.live")
    assert out["value"] == "live"
    assert "retired" not in out
