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
regexes, no matter how long git takes. The wall time is still measured and printed
(a shipped scan may not be slower than the pre-fix scan; a cell that regresses in
time fails), but it is a guard on the result, not the unit of the claim.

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
    """
    fr.reset_cache()
    inner = decorated.__wrapped__  # type: ignore[attr-defined]
    calls = {"n": 0}
    seen: set[str] = set()

    def counting(pattern: str):
        calls["n"] += 1
        seen.add(pattern)
        return inner(pattern)

    fr.glob_to_regex = counting  # type: ignore[assignment]
    try:
        started = time.monotonic()
        guard._freshness_chain_row(str(ROOT), "commit")
        elapsed = time.monotonic() - started
    finally:
        fr.glob_to_regex = decorated  # type: ignore[assignment]
    return elapsed, calls["n"], len(seen)


def _memo_scan(guard, fr, decorated) -> tuple[float, int, int]:
    """One shipped scan. Returns (seconds, lookups, parses)."""
    fr.reset_cache()
    started = time.monotonic()
    guard._freshness_chain_row(str(ROOT), "commit")
    elapsed = time.monotonic() - started
    info = decorated.cache_info()  # type: ignore[attr-defined]
    return elapsed, info.hits + info.misses, info.misses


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
        once = parses == distinct
        not_slower = after_s <= base_s
        ratio = (base_s / after_s) if after_s else 0.0
        cells.append({
            "route": label,
            "ok": bool(once and not_slower),
            "parses": parses,
            "distinct": distinct,
            "lookups": lookups,
            "uncached_s": round(base_s, 3),
            "cached_s": round(after_s, 3),
            "ratio": round(ratio, 2),
            "uncached_lookups": base_lookups,
        })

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
    for c in cells:
        print(f"  {'ok    ' if c['ok'] else 'MISS  '} {c['route']} — "
              f"{c['lookups']} lookups / {c['distinct']} distinct → {c['parses']} parses; "
              f"{c['uncached_s']:.2f}s -> {c['cached_s']:.2f}s ({c['ratio']:.2f}x)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
