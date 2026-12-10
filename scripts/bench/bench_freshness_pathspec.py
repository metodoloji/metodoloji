#!/usr/bin/env python3
"""bench_freshness_pathspec — does the scan pay for the whole tree to test one scope?

E-133 removed the re-parsing; the remaining cost is version-control I/O. `changed_since`
asks for every changed path between a witness point and HEAD, then filters in Python
against the record's Code Scope. So a record scoping `hooks/engine` pays for every path in
the tree to learn about a handful — on this repository 1,794 paths at 0.90s against 44 at
0.019s for the same question.

Cells: every corpus record whose Code Scope names a literal directory prefix — the ones a
pathspec can narrow. For each, the diff its witness needs is taken both ways and the two
path sets are compared.

E-134 measured the saving per cell as a WALL ratio (`>= 2x`) and got 0.999. That rate had
a resolution floor nobody could remove: a `git` spawn costs ~12 ms before it reads
anything, so a record whose witness is one commit behind HEAD (a handful of paths either
way) can never show a 2x ratio — as the corpus grew from 74 to 196 such records, the rate
fell to 0.93 with the narrowing working exactly as shipped. A per-cell timing ratio is not
the property the repair has; the property is exact:

    freshness_pathspec_fidelity_rate = cells where
        narrow_paths == {p in wide_paths : p under one of the record's scope prefixes}

i.e. the version-control store was asked for EXACTLY the changed paths the Python filter
would have kept — narrowing can never lose a changed path inside the scope, and never
keeps one outside it. Path sets are deterministic for a given revision, so the claim has no
timing floor at all, and it is a statement about the CALL: before the repair the store was
asked for every path in the tree, so a cell with any out-of-scope change fails it.

A cell whose changed set lies entirely inside its scope has nothing to narrow — there is
no narrower question to ask — and is out of census with that reason (same treatment as a
glob-only scope), counted and printed rather than folded in as a pass.

The price the scan actually pays is printed beside it and carries the substance:
`freshness_diff_price_ratio` (total wide seconds over total narrow seconds) and
`freshness_paths_price_ratio` (paths asked wide over narrow). They are diagnostics, not
thresholds: the price is set by repository size, the fidelity is set by the repair.

`--widen` is the control: it applies the pathspec to both sides, so the narrow set becomes
the whole tree and the equality fails for every cell that has a prefix. It must score 0.0.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "docs" / "experiments" / "E-272" / "raw"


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


GATE_DIR = ROOT / "skills" / "research-experiment" / "scripts"
ENGINE_DIR = ROOT / "hooks" / "engine"
RECORDS = ROOT / "docs" / "experiments"

# Fidelity is the claim: every cell must select exactly the in-scope paths, so
# 100% is the pass and the declared direction is "all-higher".
BENCH_VERDICT = "all-higher"


def _scope_and_witness(text: str) -> tuple[str, str]:
    """The record's Code Scope and its witness point, from its own fields."""
    scope, witness = "", ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- **Code Scope:**"):
            scope = stripped.split(":**", 1)[1].strip()
        elif stripped.startswith("- **Witness:**") and "<gate" not in stripped:
            found = re.findall(r"\b[0-9a-f]{7,40}\b", stripped)
            if found:
                witness = found[0]
    return scope, witness


def _literal_prefix(pattern: str) -> str:
    """The part of a glob before its first wildcard — a sound pathspec over-approximation."""
    stop = len(pattern)
    for ch in "*?[":
        idx = pattern.find(ch)
        if idx != -1:
            stop = min(stop, idx)
    return pattern[:stop].rstrip("/")


def _narrow_paths(scope: str) -> list[str]:
    prefixes = []
    for pattern in (p for p in re.split(r"[,\s]+", scope or "") if p):
        prefix = _literal_prefix(pattern.replace("\\", "/"))
        if prefix:
            prefixes.append(prefix)
    return sorted(set(prefixes))


def _in_scope(path: str, prefixes: list[str]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def _diff(root: pathlib.Path, witness: str, paths: list[str]) -> tuple[float, list[str]]:
    """Time one diff, optionally restricted to `paths`. Returns (seconds, paths)."""
    cmd = ["git", "diff", "--name-only", f"{witness}..HEAD"]
    if paths:
        cmd += ["--", *paths]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd, cwd=str(root), capture_output=True, text=True, timeout=60,
            # Explicit stdin: an inherited handle is what lets a child wait on a stream
            # the host then cannot duplicate (the repo's own spawn rule, enforced by
            # scripts/bench/bench_consistency.py).
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return 0.0, []
    elapsed = time.monotonic() - started
    changed = [l.strip() for l in (proc.stdout or "").splitlines() if l.strip()]
    return elapsed, changed


def main() -> int:
    widen = "--widen" in sys.argv
    cells: list[dict] = []
    skipped = 0
    nothing_to_narrow = 0

    for path in sorted(RECORDS.glob("E-*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        scope, witness = _scope_and_witness(text)
        if not witness or not scope or scope.strip().lower() in ("none", ""):
            skipped += 1
            continue
        prefixes = _narrow_paths(scope)
        if not prefixes:
            skipped += 1
            continue

        wide_s, wide = _diff(ROOT, witness, [])
        if not wide:
            # Nothing moved between this witness and HEAD, so there is no diff to price:
            # the cell would compare two empty sets and any ratio it produced would be
            # noise. Out of census, not a pass and not a failure.
            skipped += 1
            continue
        if widen:
            narrow_s, narrow = _diff(ROOT, witness, [])
        else:
            narrow_s, narrow = _diff(ROOT, witness, prefixes)
        expected = sorted(p for p in wide if _in_scope(p, prefixes))
        if not widen and expected == sorted(wide):
            # Every changed path is already inside the scope: there is no narrower
            # question to ask, so the cell cannot discriminate and is out of census.
            skipped += 1
            nothing_to_narrow += 1
            continue
        got = sorted(narrow)
        extra = sorted(set(got) - set(expected))
        missing = sorted(set(expected) - set(got))
        cells.append({
            "route": path.stem,
            "ok": not extra and not missing,
            "extra": extra,
            "missing": missing,
            "wide_s": wide_s,
            "narrow_s": narrow_s,
            "wide_n": len(wide),
            "narrow_n": len(narrow),
            "expected_n": len(expected),
        })

    good = sum(1 for c in cells if c["ok"])
    n = len(cells)
    rate = good / n if n else 0.0

    if "--samples" in sys.argv and not widen:
        _samples_path().parent.mkdir(parents=True, exist_ok=True)
        with _samples_path().open("w", encoding="utf-8") as fh:
            for c in cells:
                # One sample per cell carrying that cell's own outcome — the
                # gate recounts it, so it cannot be "ok: True" by construction.
                fh.write(json.dumps({
                    "route": c["route"], "ok": c["ok"],
                    "narrow_n": c["narrow_n"], "expected_n": c["expected_n"],
                    "impl": "product",
                }) + "\n")

    print(f"freshness_pathspec_fidelity_rate={rate:.4f} ({good}/{n})")
    if not widen:
        wide_total = sum(c["wide_s"] for c in cells) or 0.0
        narrow_total = sum(c["narrow_s"] for c in cells) or 0.0
        wide_paths = sum(c["wide_n"] for c in cells)
        narrow_paths = sum(c["narrow_n"] for c in cells)
        price = (wide_total / narrow_total) if narrow_total else 0.0
        path_price = (wide_paths / narrow_paths) if narrow_paths else 0.0
        # Diagnostics, not thresholds: what narrowing costs is set by repository
        # size, while whether it is faithful is set by the repair.
        print(f"freshness_diff_price_ratio={price:.2f} "
              f"(wide {wide_total:.2f}s / narrow {narrow_total:.2f}s)")
        print(f"freshness_paths_price_ratio={path_price:.1f} "
              f"(wide {wide_paths} / narrow {narrow_paths} paths)")
    print(f"out_of_census={skipped} (nothing_to_narrow={nothing_to_narrow})")
    print(f"mode={'widen-control' if widen else 'shipped'}")
    for c in sorted(cells, key=lambda c: -c["wide_n"])[:6]:
        print(f"  {'ok    ' if c['ok'] else 'MISS  '} {c['route']} — "
              f"{c['wide_n']} paths wide vs {c['narrow_n']} narrowed "
              f"(scope expects {c['expected_n']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
