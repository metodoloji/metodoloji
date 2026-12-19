"""E-336: doctor's graph orphans do not treat retired keys as live nodes.

The bench `scripts/bench/bench_retired_graph_orphans.py` is the measured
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


def test_retired_link_endpoint_is_reported_as_orphan(tmp_path):
    bb.write_key(str(tmp_path), "decision.live", "live", type_="decision")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.link(str(tmp_path), "decision.live", "decision.old", relation="related")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    graph = diag.doctor(str(tmp_path))["checks"]["graph"]
    assert graph["orphans"] == ["decision.old"]


def test_active_link_endpoints_are_not_orphans(tmp_path):
    bb.write_key(str(tmp_path), "decision.a", "a", type_="decision")
    bb.write_key(str(tmp_path), "decision.b", "b", type_="decision")
    bb.link(str(tmp_path), "decision.a", "decision.b", relation="related")
    assert diag.doctor(str(tmp_path))["checks"]["graph"]["orphans"] == []
