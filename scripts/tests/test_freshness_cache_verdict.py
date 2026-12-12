"""The freshness-cache verdict is decided by counts, not by a scan's clock.

`bench_freshness_cache.py` claimed an exact invariant (one regex per DISTINCT
pattern) and then made a cell's verdict `parses == distinct and after_s <=
base_s`. On 2026-12-12 three consecutive runs read 1.00, 0.67, 1.00 while every
cell compiled exactly 791 regexes for 791 distinct patterns: ~5 s of a ~5.6 s
scan is git subprocesses the memo cannot touch, so two whole scans differ by more
than the memo saves. The claim held; the verdict flipped; `run_all` went RED.

These tests pin the repaired contract: one pure verdict over counts and unit
costs, and a bench whose `ok` never reads a scan's elapsed seconds. The bench
`bench_freshness_cache_verdict.py` carries the full closed set, including the
clock-injection probes the pre-fix tree fails.
"""

from __future__ import annotations

import importlib.util
import pathlib

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"


def _bench():
    path = BENCH_DIR / "bench_freshness_cache.py"
    spec = importlib.util.spec_from_file_location("cache_bench_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_exact_counts_with_a_slow_memo_still_pass():
    """The scan clock is not the claim: adverse timing changes nothing."""
    module = _bench()
    ok, note = module._cell_verdict(791, 791, 17914, parse_us=13.0, hit_us=0.19)
    assert ok, note


def test_exact_counts_with_a_fast_memo_still_pass():
    module = _bench()
    ok, note = module._cell_verdict(791, 791, 17914, parse_us=13.0, hit_us=12.9)
    assert ok, note


def test_one_extra_parse_fails():
    module = _bench()
    ok, note = module._cell_verdict(792, 791, 17914, 13.0, 0.19)
    assert not ok and "792" in note


def test_no_repeats_fails_even_though_the_equality_is_vacuous():
    """0 lookups / 0 distinct / 0 parses used to read as a pass."""
    module = _bench()
    ok, note = module._cell_verdict(791, 791, 791, 13.0, 0.19)
    assert not ok and "no work" in note


def test_a_memo_that_costs_more_than_a_parse_fails():
    module = _bench()
    ok, note = module._cell_verdict(791, 791, 17914, parse_us=0.19, hit_us=13.0)
    assert not ok and "net loss" in note


def test_a_cell_verdict_takes_no_scan_elapsed_time():
    """The regression guard: a clock in this signature is how the defect returns."""
    module = _bench()
    params = set(module._cell_verdict.__code__.co_varnames[
        :module._cell_verdict.__code__.co_argcount])
    assert params == {"parses", "distinct", "lookups", "parse_us", "hit_us"}


def test_the_bench_never_compares_two_whole_scans():
    """`after_s <= base_s` is the exact expression that flipped on noise."""
    import ast

    source = (BENCH_DIR / "bench_freshness_cache.py").read_text(encoding="utf-8")
    assert "not_slower" not in source
    tree = ast.parse(source)
    clock_comparisons = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Compare)
        and isinstance(node.left, ast.Name)
        and node.left.id in {"after_s", "base_s", "elapsed"}
    ]
    assert not clock_comparisons, "a scan's elapsed seconds must not decide a cell"


def test_unit_costs_measure_a_hit_below_a_parse():
    """The one clock left must agree with the memo's whole purpose."""
    module = _bench()
    fr, _guard = module._engine()
    parse_us, hit_us = module._unit_costs(fr.glob_to_regex)
    assert 0.0 < hit_us < parse_us, f"parse={parse_us}us hit={hit_us}us"
