"""E-329: live board readers ignore retired keys.

The bench `scripts/bench/bench_retired_chain_readers.py` is the measured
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


def _retired_run(tmp_path):
    bb.write_key(str(tmp_path), "E-900", "APPROVED — fixture", type_="state")
    bb.write_key(str(tmp_path), "methodology.last_experiment",
                 "E-900: APPROVED — fixture", type_="state")
    bb.retire(str(tmp_path), "E-900", reason="superseded")
    return tmp_path


def test_retired_run_key_leaves_compact_context_and_doctor(tmp_path):
    _retired_run(tmp_path)
    ctx = bb.compact_context(str(tmp_path))
    assert "E" not in (ctx.get("methodology") or {})
    assert "E" not in (ctx.get("methodology_freshness") or {})
    doc = diag.doctor(str(tmp_path))
    assert "E" not in ((doc.get("checks") or {}).get("methodology") or {}).get("progress", {})
    assert not any("names a record" in w for w in doc.get("warnings") or [])


def test_retired_run_key_leaves_orient_chain_runs(tmp_path):
    _retired_run(tmp_path)
    assert "E" not in orient.chain_runs(tmp_path)


def test_active_run_key_still_appears(tmp_path):
    bb.write_key(str(tmp_path), "E-901", "APPROVED — fixture", type_="state")
    bb.write_key(str(tmp_path), "methodology.last_experiment",
                 "E-901: APPROVED — fixture", type_="state")
    assert "E" in orient.chain_runs(tmp_path)
    ctx = bb.compact_context(str(tmp_path))
    assert "E" in (ctx.get("methodology") or {})
    doc = diag.doctor(str(tmp_path))
    assert "E" in ((doc.get("checks") or {}).get("methodology") or {}).get("progress", {})
