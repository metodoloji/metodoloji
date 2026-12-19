"""E-335: doctor drift comparison covers the freshness, watcher and
contribution planes.

The bench `scripts/bench/bench_board_drift_freshness_planes.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402


def _tamper(root: pathlib.Path, mutate) -> None:
    p = bb.board_paths(str(root))
    snap = bb._read_snapshot(p)
    mutate(snap)
    bb._write_snapshot_atomic(p, snap)


def test_drift_sees_snapshot_only_retired_marker(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "run", type_="state")
    bb.retire(str(tmp_path), "story.1-1", reason="finished")
    _tamper(tmp_path, lambda b: b["retired"].clear())
    assert diag.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is False


def test_drift_sees_snapshot_only_witness_and_watcher(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "run", type_="state", hot=True)

    def mutate(b):
        b["witness"]["ghost.key"] = {
            "commit": "abc", "tree": "t", "scope": "s", "ts": 1.0}
        b["watchers"]["ghost.stage"] = 1.0

    _tamper(tmp_path, mutate)
    assert diag.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is False


def test_fresh_event_sourced_board_stays_in_sync(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "run", type_="state", hot=True)
    bb.retire(str(tmp_path), "story.1-1", reason="finished")
    bb.add_contribution(str(tmp_path), "tester", "fixture")
    assert diag.doctor(str(tmp_path))["checks"]["drift"]["in_sync"] is True
