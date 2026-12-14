"""`bench_freshness_cache` must score the parser's invariant, not a wall ratio.

E-133 scored "the memo buys 1.5x" as a wall-clock ratio, which was a fair
statement while 31 `git diff` calls were 16.6 s of a ~19 s scan. After the
pathspec/last-touch repair the row is ~4-7 s of mostly subprocess time, and the
same intact memo read 1.57x / 1.46x / 1.34x — a flaky claim about a workload the
cache cannot touch. E-271 re-measures the repair on the exact invariant (parses ==
distinct patterns). These tests pin the shape that makes that true, so a later
"small tweak" cannot quietly reintroduce a threshold-on-noise:

  * the shipped aggregate is a share of cells, and a cell's verdict is the parse
    equality plus a unit-cost guard measured in-process, not a ratio against a
    constant and not a comparison of two whole scans (E-280);
  * the pre-fix arm really reaches the parser once per lookup — if instrumenting
    got wrong, the equality would pass trivially and prove nothing;
  * samples carry each cell's measured numbers, so the gate's recount is
    falsifiable.
"""

from __future__ import annotations

import importlib.util
import inspect
import pathlib

BENCH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
ROOT = BENCH.parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("bench_freshness_cache", BENCH / "bench_freshness_cache.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_claim_is_the_parse_equality_not_a_ratio_threshold():
    bench = _load()
    source = inspect.getsource(bench)
    assert "freshness_parse_once_rate" in source
    assert "TARGET_RATIO" not in source, (
        "a fixed wall-ratio threshold scores the git-call noise, not the parser")
    verdict = inspect.getsource(bench._cell_verdict)
    assert "parses != distinct" in verdict, (
        "the parse equality is the cell's verdict, in one reader")
    # E-280: the no-regression guard is a unit cost measured in-process, never a
    # comparison of two whole scans (~12% noise against a ~8% memo share).
    assert "hit_us" in verdict and "parse_us" in verdict
    assert "after_s" not in verdict and "base_s" not in verdict


def test_the_counted_arm_sees_every_lookup_and_the_real_distinct_set():
    """The pre-fix arm is the measuring stick: instrumenting must not be inert."""
    bench = _load()
    fr, guard = bench._engine()
    elapsed, lookups, distinct = bench._counted_scan(guard, fr, fr.glob_to_regex)
    assert lookups > distinct > 0, (lookups, distinct)
    # The population is the GLOB entries only (E-290: a literal scope entry is
    # matched by comparison, so it never reaches the parser). 483 glob tests over
    # 15 distinct globs on 2026-12-13 — still 30 repeats per pattern, which is
    # what makes the memo's equality non-vacuous.
    assert lookups > distinct * 10, "the corpus must repeat its patterns to measure"
    assert elapsed >= 0


def test_the_memo_arm_reaches_the_parser_exactly_once_per_distinct_pattern():
    bench = _load()
    fr, guard = bench._engine()
    _s, lookups, distinct = bench._counted_scan(guard, fr, fr.glob_to_regex)
    _s2, memo_lookups, parses = bench._memo_scan(guard, fr, fr.glob_to_regex)
    assert memo_lookups == lookups, "both arms must scan the same corpus"
    assert parses == distinct, (parses, distinct)


def test_a_mid_scan_cache_clear_would_be_caught():
    """If the memo were cleared between lookups, parses would exceed distinct.

    The equality is only meaningful if extra parsing shows up in `misses`. This
    installs a wrapper over the memoised parser that clears the memo every 2000
    lookups (the "cache_clear inside the scan" defect) and requires the parse
    count to rise past the distinct-pattern count.
    """
    bench = _load()
    fr, guard = bench._engine()
    decorated = fr.glob_to_regex
    _s, _lookups, distinct = bench._counted_scan(guard, fr, decorated)

    # `cache_info().misses` resets on `cache_clear()`, so it cannot observe the
    # clears themselves. Count at the PARSER instead: the memoised function is
    # rebuilt around a counting inner, and the same scan then runs with a clear
    # every 2000 lookups.
    import functools

    inner = decorated.__wrapped__  # type: ignore[attr-defined]
    parses = {"n": 0}

    def counting(pattern: str):
        parses["n"] += 1
        return inner(pattern)

    memo = functools.lru_cache(maxsize=4096)(counting)
    _real_reset = fr.reset_cache
    fr.reset_cache = lambda: memo.cache_clear()  # type: ignore[assignment]
    lookups = {"n": 0}
    # The clear interval is derived from the population, not a constant: a fixed
    # 2000 never fired once the parser's population narrowed to the glob entries
    # (E-290: 483 lookups, 15 distinct globs), and a probe that never triggers
    # its own defect passes for the wrong reason.
    step = max(2, distinct // 4)

    def clearing(pattern: str):
        lookups["n"] += 1
        if lookups["n"] % step == 0:
            memo.cache_clear()
        return memo(pattern)

    fr.glob_to_regex = clearing  # type: ignore[assignment]
    # The compile memo sits in front of the parser (E-287): a mid-scan parser
    # clear can only be observed if every comparison reaches the parser, so this
    # arm bypasses that layer too. Without it the probe would read
    # `parses == distinct` no matter how often the memo was cleared.
    import re as _re
    _original_compiled = getattr(fr, "compiled_glob", None)
    if _original_compiled is not None:
        fr.compiled_glob = lambda p: _re.compile(clearing(p), _re.IGNORECASE)  # type: ignore[assignment]
    try:
        guard._freshness_chain_row(str(ROOT), "commit")
    finally:
        fr.glob_to_regex = decorated  # type: ignore[assignment]
        if _original_compiled is not None:
            fr.compiled_glob = _original_compiled  # type: ignore[assignment]
        fr.reset_cache = _real_reset  # type: ignore[assignment]
    assert parses["n"] > distinct, (
        "a mid-scan cache clear must show up as extra parses, or the equality "
        f"measures nothing ({parses['n']} parses vs {distinct} distinct)")


def test_samples_record_each_cells_own_numbers():
    source = inspect.getsource(_load()._measure_cells)
    assert '"parses"' in source and '"distinct"' in source, (
        "a sample that only carries ok=True makes the gate's recount unfalsifiable")
