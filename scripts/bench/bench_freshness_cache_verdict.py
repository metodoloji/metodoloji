#!/usr/bin/env python3
"""The cache bench's verdict depends on counts, never on a scan's clock (E-280).

    python3 scripts/bench/bench_freshness_cache_verdict.py --samples docs/experiments/E-280/raw/samples.jsonl
    python3 scripts/bench/bench_freshness_cache_verdict.py --broken   # rule-7 control

`bench_freshness_cache.py` claims an exact invariant — the shipped scan compiles one
regex per DISTINCT pattern. Its first version made a cell's verdict
`parses == distinct and after_s <= base_s`, i.e. it re-admitted the wall clock the
invariant had just removed. On 2026-12-12 a quiet host read 1.00, 0.67, 1.00 over
three consecutive runs while every cell compiled exactly 791 regexes for 791 distinct
patterns: the claim held, the verdict flipped, and `run_all` reported RED.

The defect is not "the guard was wrong" but "the guard could not distinguish": ~5 s
of a ~5.6 s scan is git subprocesses the memo never touches, so one comparison of two
scans carries ~12 % noise — wider than the ~8 % the memo saves. An alarm that fires on
noise cannot be told apart from a regression alarm, so it is not a guard.

Closed set — seven probes, every branch of the verdict:

  1. an adverse scan clock changes no verdict   — memo arm inflated 10x, still ok
  2. a favourable scan clock buys no verdict    — memo arm 10x faster, still ok
  3. a wrong parse count fails                  — parses != distinct
  4. a corpus with no repeats fails             — the memo removes no work
  5. a hit more expensive than a parse fails    — the memo is a net loss
  6. the shipped corpus measures 1.00 live      — 3/3 cells, real counts and costs
  7. the control (no memo) reads 0.00 live      — the defect E-133 named is alive

Probes 1-2 hold the counts exact and move ONLY the elapsed numbers the cell sees: on
the pre-fix tree that is exactly how the verdict flipped, so the control fails them.
Probes 3-5 move one count or one unit cost at a time. Probes 6-7 run the tree's own
cell loop on the REAL corpus, so the control arm's old verdict logic meets the same
data the shipped one does — a `git archive` tree has no history, and a freshness scan
with no history parses nothing (measured: 0 lookups), which would have made the
control vacuous rather than failing.

Deterministic, in-process, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tarfile
import tempfile
from contextlib import redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "scripts" / "bench"
THRESHOLD = "cache_verdict_determinism_rate == 1.0"

#: The revision this repair replaces: HEAD as it stood when the flaky guard was
#: measured. Pinned, not `HEAD`, so the control still falsifies after the merge.
CONTROL_BASE = "8de56c772bb58adfb1df9b602cbd1d5f1f0b49a7"

#: Modules that must be imported fresh per arm: the engine caches its own state.
_ENGINE_MODULES = ("modules.freshness", "modules.guard")


def _load(root: pathlib.Path, corpus: pathlib.Path | None = None):
    """`bench_freshness_cache.py` AS `root` SHIPS IT, measuring `corpus`.

    The pre-fix tree has no bench loop worth importing if it has no corpus, and a
    `git archive` tree has no history for the freshness scan to read. Pointing the
    loaded module at the real tree (`ROOT`, `ENGINE_DIR` are read at call time)
    keeps the ONE thing under test — the verdict logic — and removes the corpus as
    a confounder.
    """
    for name in _ENGINE_MODULES:
        sys.modules.pop(name, None)
    path = root / "scripts" / "bench" / "bench_freshness_cache.py"
    spec = importlib.util.spec_from_file_location("cache_bench_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if corpus is not None:
        module.ROOT = corpus
        module.ENGINE_DIR = corpus / "hooks" / "engine"
    return module


def _drive_main(module, argv: list[str], factor: float = 1.0,
                cells: list[str] | None = None) -> float | None:
    """Run the tree's OWN `main()` and return the rate it printed.

    Driving `main()` instead of a helper is what lets the control arm fail for the
    reason this record names: the pre-fix tree welded the counts and the clock into
    one inline expression, so `factor` reaches the exact place the verdict was
    decided. A tree that has a separable verdict runs the same code path.
    """
    real_scan = getattr(module, "_memo_scan", None)

    def scaled(guard_, fr_, decorated_):
        seconds, lookups, parses = real_scan(guard_, fr_, decorated_)
        return seconds * factor, lookups, parses

    saved_argv = sys.argv
    saved_cells = getattr(module, "CELLS", None)
    sys.argv = ["bench_freshness_cache.py", *argv]
    if cells is not None:
        module.CELLS = list(cells)
    if factor != 1.0 and real_scan is not None:
        module._memo_scan = scaled
    try:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            module.main()
        out = buffer.getvalue()
    finally:
        sys.argv = saved_argv
        if cells is not None and saved_cells is not None:
            module.CELLS = saved_cells
        if factor != 1.0 and real_scan is not None:
            module._memo_scan = real_scan
    for line in out.splitlines():
        if line.startswith("freshness_parse_once_rate="):
            return float(line.split("=", 1)[1].split()[0])
    return None


def _probe_adverse_clock(root: pathlib.Path, corpus: pathlib.Path) -> tuple[bool, str]:
    """A memo arm 10x slower than the pre-fix one still passes."""
    module = _load(root, corpus)
    # One cell is enough: the clock response is per-cell and identical. Probes 6-7
    # drive the full three-cell claim.
    rate = _drive_main(module, [], factor=10.0, cells=["clock-probe"])
    if rate is None:
        return False, "the tree's main() printed no rate"
    return rate == 1.0, f"rate={rate:.2f} with a 10x slower memo arm"


def _probe_favourable_clock(root: pathlib.Path, corpus: pathlib.Path) -> tuple[bool, str]:
    """A memo arm 10x faster buys no verdict either: the clock is not the claim."""
    module = _load(root, corpus)
    rate = _drive_main(module, [], factor=0.1, cells=["clock-probe"])
    if rate is None:
        return False, "the tree's main() printed no rate"
    return rate == 1.0, f"rate={rate:.2f} with a 10x faster memo arm"


def _probe_wrong_parse_count_fails(root: pathlib.Path,
                                   corpus: pathlib.Path) -> tuple[bool, str]:
    """One extra parse for the same distinct set is a miss."""
    verdict = getattr(_load(root, corpus), "_cell_verdict", None)
    if verdict is None:
        return False, "the tree has no _cell_verdict"
    ok, note = verdict(792, 791, 17914, 13.0, 0.19)
    return not ok, f"ok={ok} note={note!r}"


def _probe_no_repeats_fails(root: pathlib.Path,
                            corpus: pathlib.Path) -> tuple[bool, str]:
    """A corpus with no repeated pattern makes the memo pointless, not green."""
    verdict = getattr(_load(root, corpus), "_cell_verdict", None)
    if verdict is None:
        return False, "the tree has no _cell_verdict"
    ok, note = verdict(791, 791, 791, 13.0, 0.19)
    return not ok, f"ok={ok} note={note!r}"


def _probe_net_loss_fails(root: pathlib.Path, corpus: pathlib.Path) -> tuple[bool, str]:
    """A hit that costs more than a parse is a regression in the memo itself."""
    verdict = getattr(_load(root, corpus), "_cell_verdict", None)
    if verdict is None:
        return False, "the tree has no _cell_verdict"
    ok, note = verdict(791, 791, 17914, 0.19, 13.0)
    return not ok, f"ok={ok} note={note!r}"


def _probe_shipped_corpus_is_green(root: pathlib.Path,
                                   corpus: pathlib.Path) -> tuple[bool, str]:
    """The real corpus, the tree's own loop, the shipped clock: 1.00."""
    module = _load(root, corpus)
    rate = _drive_main(module, [])
    if rate is None:
        return False, "the tree's main() printed no rate"
    return rate == 1.0, f"rate={rate:.2f} on the real corpus"


def _probe_control_still_red(root: pathlib.Path, corpus: pathlib.Path) -> tuple[bool, str]:
    """Without the memo every cell must miss: the defect stays measurable."""
    module = _load(root, corpus)
    rate = _drive_main(module, ["--no-cache"])
    if rate is None:
        return False, "the tree's main() printed no rate in control mode"
    return rate == 0.0, f"rate={rate:.2f} without the memo"


PROBES = (
    ("an adverse scan clock changes no verdict", _probe_adverse_clock),
    ("a favourable scan clock buys no verdict", _probe_favourable_clock),
    ("a wrong parse count fails", _probe_wrong_parse_count_fails),
    ("a corpus with no repeats fails", _probe_no_repeats_fails),
    ("a hit more expensive than a parse fails", _probe_net_loss_fails),
    ("the shipped corpus measures 1.00 live", _probe_shipped_corpus_is_green),
    ("the control reads 0.00 live", _probe_control_still_red),
)


def run(root: pathlib.Path, corpus: pathlib.Path | None = None) -> list[dict]:
    target = corpus or root
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe(root, target)
        except Exception as exc:  # a probe that cannot answer is a failure
            ok, detail = False, f"probe error: {type(exc).__name__}: {exc}"
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """`CONTROL_BASE`'s tree — the revision the repair replaces."""
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite, "
                         "so the flag changes nothing")
    args = ap.parse_args()

    if args.broken:
        with tempfile.TemporaryDirectory(prefix="cache-verdict-base-") as td:
            try:
                root = _base_tree(pathlib.Path(td))
            except RuntimeError as exc:
                print(f"control unavailable: {exc}")
                return 0
            results = run(root, ROOT)
    else:
        results = run(ROOT)

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"cache_verdict_determinism_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
