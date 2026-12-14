#!/usr/bin/env python3
"""bench_freshness_cache — does the memo make the parser run once per pattern?

E-132 measured the freshness scan calling `glob_to_regex` 114,109 times over 248
distinct patterns and authorised the repair; the repair is one `functools.lru_cache`
on that pure function. E-133 then scored the repair as a WALL-CLOCK ratio ("each
trial reaches 1.5x") and measured 1.6-2.0x, because in that tree thirty-one
`git diff` calls were 16.6 s of a ~19 s scan — a small, stable denominator.

After the pathspec/last-touch repair (2026-12-09) that denominator moved: the same
scan is ~4-7 s and one git log replaces 243 diffs, so the memo's share of the whole
row grew while the ratio became hostage to variance in the part NO cache can touch.
Measured on 2026-12-09 the three trials read 1.57x / 1.46x / 1.34x — the repair is
intact and the claim had gone flaky. A wall ratio over a workload that is mostly
subprocesses is not a stable statement about a parser.

So the claim measured here is the parser's own invariant, exactly:

    freshness_parse_once_rate = cells where parses == distinct patterns / cells

A cell parses the corpus twice — once with the memo unused (the pre-fix work, and
the source of the distinct-pattern count) and once shipped — then requires the
shipped scan to reach the parser exactly as many times as there are DISTINCT
patterns. That is deterministic: 94,014 lookups over 780 patterns must compile 780
regexes, no matter how long git takes.

E-290 narrowed the population, not the invariant: `freshness.scope_matches` now
answers a literal scope entry (no `*`, no `?`) by comparison, so the parser only
ever sees GLOB entries — 483 lookups over 15 glob patterns on 2026-12-13 instead
of 13,121 over 860. `distinct` is still read from the parser itself, so the
equality is over exactly the set that can reach it, and the pre-fix arm still
parses once per lookup (483 vs 15). The literal entries carry their own
"looked up once per distinct pattern" claim, measured in
`bench_literal_scope_match`.

E-280: the first version of that sentence had a second half — "a shipped scan may not
be slower than the pre-fix scan" — implemented as `after_s <= base_s` on the two whole
scans. That is the SAME mistake E-133 made, one level down: 5-7 s of a scan is git
subprocesses the memo cannot touch, and a single comparison of two scans carries
~12 % noise against the memo's ~8 % share. Measured 2026-12-12 on a quiet host, three
consecutive runs read 1.00, 0.67, 1.00 while EVERY cell compiled exactly `distinct`
regexes — the claim held and the verdict flipped. An alarm that fires on noise cannot
be told apart from a real regression, so it is not a guard.

The guard is now measured where the memo acts, with the margin the question deserves:

    a memo hit vs a parse, median per-call cost over 5 x 200 in-process calls

Measured 30-60x (a hit 0.09-0.16 us, a parse 4.7-9.9 us), against the ~12 % coin flip
the scan clock offered. A cell passes only if the memo (1) compiles exactly one regex
per distinct pattern, (2) actually removes work (`lookups > parses` — a corpus with no
repeats makes the memo pointless even when the equality is trivially true), and (3) a
hit is cheaper than a parse. Whole-scan wall times are still printed, as diagnostics:
they describe the host, not the parser.

`--no-cache` is the control: both arms run with the memo unused, so the second arm
reaches the parser once per LOOKUP, the equality fails by construction and the rate
is 0.0 — the defect E-133 described, measured the same way. It cannot clear the
claim.

`--profile` shows where the remaining time goes, which is the honest next question
rather than a victory lap.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "docs" / "experiments" / "E-271" / "raw"


def _samples_path() -> pathlib.Path:
    """`--samples <path>` wins, then BENCH_SAMPLES, then the record's own file.

    Reading only the env var made the flag a lie: `run_all.py` passes a temp
    path so a CI run never rewrites committed evidence, but the bench ignored
    the value and overwrote its record's samples.jsonl on every sweep (E-168).
    """
    for i, arg in enumerate(sys.argv):
        if arg == "--samples" and i + 1 < len(sys.argv):
            return pathlib.Path(sys.argv[i + 1])
        if arg.startswith("--samples="):
            return pathlib.Path(arg.split("=", 1)[1])
    return pathlib.Path(os.environ.get("BENCH_SAMPLES", str(RAW / "samples.jsonl")))


ENGINE_DIR = ROOT / "hooks" / "engine"

#: The scan is ONE operation: `_freshness_chain_row` reads the record corpus and does not
#: branch on adapter mode or message form. Cells are therefore independent trials, not
#: different surfaces — they exist to show the invariant holds under repeated runs rather
#: than to multiply n by inventing axes. E-132 could use modes and shapes because its claim
#: was about the runtime budget, which those do reach; this claim is about the parser,
#: which they do not.
CELLS = ["trial-1", "trial-2", "trial-3"]


def _engine():
    if str(ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(ENGINE_DIR))
    from modules import freshness as fr
    from modules import guard
    return fr, guard


def _counted_scan(guard, fr, decorated) -> tuple[float, int, int]:
    """The pre-fix scan: every lookup reaches the parser. Returns (s, lookups, distinct).

    `reset_cache()` runs BEFORE the patch — it reaches through the module global
    (`glob_to_regex.cache_clear()`), so replacing that name first raises
    AttributeError instead of measuring.

    The compile memo sits IN FRONT of the parser (E-287), so this arm must not
    consume it either: "every lookup parses" means both layers are bypassed,
    which is exactly the pre-E-287 work — a parse and a compile per comparison.
    """
    fr.reset_cache()
    inner = decorated.__wrapped__  # type: ignore[attr-defined]
    calls = {"n": 0}
    seen: set[str] = set()

    def counting(pattern: str):
        calls["n"] += 1
        seen.add(pattern)
        return inner(pattern)

    original_compiled = getattr(fr, "compiled_glob", None)
    fr.glob_to_regex = counting  # type: ignore[assignment]
    if original_compiled is not None:
        fr.compiled_glob = lambda p: re.compile(counting(p), re.IGNORECASE)  # type: ignore[assignment]
    try:
        started = time.monotonic()
        guard._freshness_chain_row(str(ROOT), "commit")
        elapsed = time.monotonic() - started
    finally:
        fr.glob_to_regex = decorated  # type: ignore[assignment]
        if original_compiled is not None:
            fr.compiled_glob = original_compiled  # type: ignore[assignment]
    return elapsed, calls["n"], len(seen)


def _memo_scan(guard, fr, decorated) -> tuple[float, int, int]:
    """One shipped scan. Returns (seconds, lookups, parses).

    Lookups are counted at the matcher's per-comparison seam — the compile memo
    when the tree has one (E-287), the parse memo otherwise — and parses at the
    parser itself. Both must describe the same corpus, and parses must equal the
    distinct patterns the counted arm saw.
    """
    fr.reset_cache()
    started = time.monotonic()
    guard._freshness_chain_row(str(ROOT), "commit")
    elapsed = time.monotonic() - started
    info = decorated.cache_info()  # type: ignore[attr-defined]
    seam = getattr(fr, "compiled_glob", None)
    lookups = (seam.cache_info().hits + seam.cache_info().misses
               if seam is not None and hasattr(seam, "cache_info")
               else info.hits + info.misses)
    return elapsed, lookups, info.misses


#: Patterns for the micro-cost probe. Distinct strings so the parse arm really
#: compiles; the memo arm is the same list, already warm.
_MICRO_PATTERNS = [f"docs/**/*probe-{i}.md" for i in range(200)]
_MICRO_BATCHES = 5


def _per_call_us(fn, patterns: list[str]) -> float:
    """Median microseconds per call over `_MICRO_BATCHES` passes."""
    samples = []
    for _ in range(_MICRO_BATCHES):
        started = time.perf_counter()
        for pattern in patterns:
            fn(pattern)
        samples.append((time.perf_counter() - started) / len(patterns) * 1e6)
    return statistics.median(samples)


def _unit_costs(decorated) -> tuple[float, float]:
    """(parse_us, hit_us) — the memo's contribution, measured in-process.

    E-280: the whole scan is 5-7 s of git subprocesses, so two scans cannot
    resolve a parser (a single scan's noise is wider than the memo's entire
    share). Here the same work is run 1,000 times with nothing else on the
    clock: measured 30-60x apart, so a flipped comparison needs a 30x noise
    event rather than the 12 % that flipped the scan clock.
    """
    inner = decorated.__wrapped__  # type: ignore[attr-defined]
    for pattern in _MICRO_PATTERNS:  # warm: measure the hit, not a cold miss
        decorated(pattern)
    parse_us = _per_call_us(inner, _MICRO_PATTERNS)
    hit_us = _per_call_us(decorated, _MICRO_PATTERNS)
    return parse_us, hit_us


def _cell_verdict(parses: int, distinct: int, lookups: int,
                  parse_us: float, hit_us: float) -> tuple[bool, str]:
    """The cell's verdict from COUNTS and unit costs — never from a scan's clock.

    Deterministic on the counts; the one clock left (`hit_us < parse_us`) is a
    micro-probe with a 30-60x margin, not a comparison of two whole scans.
    """
    if parses != distinct:
        return False, f"{parses} parses for {distinct} distinct patterns"
    removed = lookups - parses
    if removed <= 0:
        return False, f"the memo removes no work ({lookups} lookups, no repeats)"
    if not hit_us < parse_us:
        return False, (f"a memo hit costs {hit_us:.2f}us, a parse {parse_us:.2f}us "
                       f"— the memo is a net loss")
    return True, (f"{parses} parses for {distinct} distinct patterns; "
                  f"{removed} calls removed, {parse_us - hit_us:.2f}us each")


def _profile() -> None:
    import cProfile
    import io
    import pstats

    _fr, guard = _engine()
    profiler = cProfile.Profile()
    profiler.enable()
    guard._freshness_chain_row(str(ROOT), "commit")
    profiler.disable()

    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(12)
    print("mode=profile")
    for line in stream.getvalue().splitlines():
        if any(tok in line for tok in ("cumtime", "freshness.py", "guard.py", "subprocess")):
            print(" ", line.strip()[:150])


def _measure_cells(guard, fr, decorated, no_cache: bool,
                   parse_us: float, hit_us: float) -> list[dict]:
    """One dict per cell. The verdict comes from `_cell_verdict` alone (E-280)."""
    cells = []
    for label in CELLS:
        base_s, base_lookups, distinct = _counted_scan(guard, fr, decorated)
        if no_cache:
            # Control: the pre-fix scan against itself. It reaches the parser once
            # per lookup, so parses != distinct and the cell cannot pass.
            after_s, after_lookups, _ = _counted_scan(guard, fr, decorated)
            parses, lookups = after_lookups, after_lookups
        else:
            after_s, lookups, parses = _memo_scan(guard, fr, decorated)
        ok, note = _cell_verdict(parses, distinct, lookups, parse_us, hit_us)
        ratio = (base_s / after_s) if after_s else 0.0
        cells.append({
            "route": label,
            "ok": bool(ok),
            "detail": note,
            "parses": parses,
            "distinct": distinct,
            "lookups": lookups,
            "uncached_s": round(base_s, 3),
            "cached_s": round(after_s, 3),
            "ratio": round(ratio, 2),
            "uncached_lookups": base_lookups,
        })
    return cells


def main() -> int:
    if "--profile" in sys.argv:
        _profile()
        return 0

    fr, guard = _engine()
    no_cache = "--no-cache" in sys.argv
    decorated = fr.glob_to_regex

    # Warm both paths once so import and git-cache costs are not attributed to a cell.
    _counted_scan(guard, fr, decorated)
    _memo_scan(guard, fr, decorated)
    parse_us, hit_us = _unit_costs(decorated)

    cells = _measure_cells(guard, fr, decorated, no_cache, parse_us, hit_us)

    reached = sum(1 for c in cells if c["ok"])
    n = len(cells)
    rate = reached / n if n else 0.0

    if "--samples" in sys.argv and not no_cache:
        _samples_path().parent.mkdir(parents=True, exist_ok=True)
        with _samples_path().open("w", encoding="utf-8") as fh:
            for cell in cells:
                # The claim is exact, so one sample per cell carries that cell's
                # outcome. `ok: True` for every row made the gate's recount
                # unfalsifiable (E-168).
                fh.write(json.dumps({**{k: cell[k] for k in
                                         ("route", "ok", "parses", "distinct", "ratio")},
                                     "impl": "product"}) + "\n")

    print(f"freshness_parse_once_rate={rate:.4f} ({reached}/{n})")
    print(f"mode={'no-cache-control' if no_cache else 'shipped'}")
    # Diagnostics: the host, not the parser. They carry no verdict (E-280).
    print(f"unit_costs parse={parse_us:.2f}us hit={hit_us:.2f}us "
          f"({parse_us / hit_us:.0f}x)" if hit_us else
          f"unit_costs parse={parse_us:.2f}us hit={hit_us:.2f}us")
    for c in cells:
        print(f"  {'ok    ' if c['ok'] else 'MISS  '} {c['route']} — "
              f"{c['lookups']} lookups / {c['distinct']} distinct → {c['parses']} parses; "
              f"scan {c['uncached_s']:.2f}s -> {c['cached_s']:.2f}s ({c['ratio']:.2f}x)"
              + ("" if c['ok'] else f" — {c['detail']}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
