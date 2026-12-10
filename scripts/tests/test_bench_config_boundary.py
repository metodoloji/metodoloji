"""`bench_config_consolidation` must measure the MOVE, not pin one era's values.

Measured 2026-12-09, the bench read 5/6 with the single failure produced by the
instrument itself: the full dump was compared against
`fixtures/config-baseline.json`, captured before E-146. Two later changes — the
`hooks.reproduce` knob and the `jev` section — made the resolver's answer differ
from that snapshot, so the consolidation's own claim read red although the move
had changed nothing.

The shape being pinned here is the same one `bench_fold` needed: when a record
claims "relocating/merging X changed no answer", the measurement is the two
readers that bracket the change, each on its own side of the boundary. A
snapshot can only ever answer "did anything change since the day I was
captured", which is a different — and permanently rotting — question.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import pathlib

BENCH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"


def _load():
    spec = importlib.util.spec_from_file_location("bench_config_consolidation", BENCH / "bench_config_consolidation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_dump_cases_read_the_boundary_not_a_snapshot():
    """A committed baseline rots on the first legal addition after capture."""
    bench = _load()
    for case in (bench._case_full_dump_matches, bench._case_targeted_matches):
        body = inspect.getsource(case)
        assert "baseline" not in body.lower(), (
            f"{case.__name__} compares against a captured baseline, so every later "
            "addition reads as consolidation drift")
        assert "_boundary_dumps" in body


def test_the_boundary_holds_the_personal_layer_constant():
    """Personal answers are input: both sides must see the same probe."""
    bench = _load()
    before, after = bench._boundary_dumps()
    assert before["core"]["user_name"] == "bench-probe"
    assert after["core"]["user_name"] == "bench-probe"
    assert before["modules"]["bmm"]["user_skill_level"] == "advanced"
    assert after["modules"]["bmm"]["user_skill_level"] == "advanced"


def test_a_later_section_is_not_boundary_drift():
    """Today carries `jev`; the boundary does not — and the case must stay green."""
    bench = _load()
    before, after = bench._boundary_dumps()
    assert "jev" not in before and "jev" not in after, (
        "this test is meaningless if the boundary already carries the later section")
    ok, detail = bench._case_full_dump_matches()
    assert ok, detail


def test_engine_and_resolver_disagreement_is_red(monkeypatch):
    """The live check measures agreement between the two readers, not a frozen value."""
    bench = _load()
    real = bench._run_resolver

    def lying_resolver(script, project_root, *extra):
        code, out, err = real(script, project_root, *extra)
        dump = json.loads(out)
        dump.setdefault("hooks", {})["code_guard"] = "soft"
        return code, json.dumps(dump), err

    monkeypatch.setattr(bench, "_run_resolver", lying_resolver)
    ok, detail = bench._case_hook_modes_match()
    assert not ok
    assert "code_guard" in detail


def test_normalization_keeps_bool_and_int_comparable():
    """The engine returns typed values; the resolver dump does too — compare text."""
    bench = _load()
    assert bench._norm(True) == bench._norm("true") == "true"
    assert bench._norm(False) == "false"
    assert bench._norm(2000) == bench._norm("2000") == "2000"
