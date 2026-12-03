"""E-239: a rigor-conditioned refusal names the tier, and no engine name is dead.

The bench (`scripts/bench/bench_rigor_label.py`) is the record's instrument; these
pins keep the two facts it measures in the ordinary suite: the label is bound at
every refusal whose condition is the tier, and the public-name census stays
empty (the check that would have caught `story_rigor_label` shipping uncalled).
"""

from __future__ import annotations

import importlib.util
import pathlib

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH = PLUGIN / "scripts" / "bench" / "bench_rigor_label.py"


def _load():
    spec = importlib.util.spec_from_file_location("bench_rigor_label", BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_rigor_refusal_names_its_tier():
    module = _load()
    results = module.run()
    failed = [r["probe"] for r in results if not r["ok"]]
    assert not failed, failed


def test_no_public_engine_function_is_unreferenced():
    module = _load()
    ok, detail = module._probe_no_dead_engine_entrypoint()
    assert ok, detail
