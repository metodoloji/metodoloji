"""E-331: retired focus and methodology mirror keys are not live state.

The bench `scripts/bench/bench_retired_mirror_focus.py` is the measured
contract; these tests pin the same rule on the live engine and orient module.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
SCRIPTS = PLUGIN / "hooks" / "scripts"

for path in (ENGINE, SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402
import orient  # noqa: E402


def test_retired_focus_status_is_absent(tmp_path):
    bb.write_key(str(tmp_path), "status", "in-progress", type_="state")
    bb.retire(str(tmp_path), "status", reason="done")
    assert "status" not in (bb.compact_context(str(tmp_path)).get("focus") or {})


def test_retired_mirror_leaves_compact_and_doctor(tmp_path):
    bb.write_key(str(tmp_path), "E-900", "APPROVED — raw", type_="state")
    bb.write_key(str(tmp_path), "methodology.last_experiment",
                 "E-900: APPROVED — mirrored", type_="state")
    bb.retire(str(tmp_path), "methodology.last_experiment", reason="stale")
    ctx = bb.compact_context(str(tmp_path))
    assert "E" not in (ctx.get("methodology") or {})
    assert "E" not in (ctx.get("methodology_freshness") or {})
    doc = diag.doctor(str(tmp_path))
    assert "E" not in ((doc.get("checks") or {}).get("methodology") or {}).get("progress", {})


def test_retired_mirror_keeps_active_raw_run_in_orient(tmp_path):
    bb.write_key(str(tmp_path), "E-900", "APPROVED — raw", type_="state")
    bb.write_key(str(tmp_path), "methodology.last_experiment",
                 "E-900: APPROVED — mirrored", type_="state")
    bb.retire(str(tmp_path), "methodology.last_experiment", reason="stale")
    assert orient.chain_runs(tmp_path)["E"]["value"] == "APPROVED — raw"


def test_retired_status_does_not_trigger_stale_focus_warning(tmp_path):
    bb.write_key(str(tmp_path), "story.1-1", "in progress", type_="state",
                 hot=True)
    bb.write_key(str(tmp_path), "status", "done", type_="state")
    bb.retire(str(tmp_path), "status", reason="finished")
    doc = diag.doctor(str(tmp_path))
    assert (doc.get("checks") or {}).get("focus", {}).get("bridge_status") == ""
    assert not any("focus says" in w for w in doc.get("warnings") or [])
