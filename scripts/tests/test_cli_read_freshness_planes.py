"""E-340: full CLI `read` exposes the retired and witness planes.

The bench `scripts/bench/bench_cli_read_freshness_planes.py` is the measured
contract; these tests pin the same rule on the shipped CLI.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
from types import SimpleNamespace

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e340_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _read_full(root):
    args = SimpleNamespace(project_root=str(root), context=False, key=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_read(args)
    return json.loads(buf.getvalue())


def test_full_read_exposes_retired_and_witness(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.email=t@e.invalid",
         "-c", "user.name=t", "commit", "-q", "-m", "base"], check=True,
        stdin=subprocess.DEVNULL)
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    out = _read_full(tmp_path)
    assert out["retired"]["decision.old"]["reason"] == "superseded"
    assert "decision.old" in out["witness"]
    assert out["keys"]["decision.old"]["value"] == "old"
