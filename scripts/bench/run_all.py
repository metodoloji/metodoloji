#!/usr/bin/env python3
"""Run every shipped bench and fail if any reports a red claim (E-162).

    python3 scripts/bench/run_all.py            # every bench, sequential
    python3 scripts/bench/run_all.py --list     # what would run, no work
    python3 scripts/bench/run_all.py --only bench_release_tags

Measured 2026-11-14 on this tree: 43 benches shipped and `.github/workflows/
quality.yml` invoked exactly one of them. Four benches went red when commit
2064fa9 emptied README/LICENSE/SECURITY and stayed red for days, because a
bench nobody runs cannot report anything. E-154 pinned audit REACHABILITY (an
audit must be called from a surface CI runs); this is the same rule for the
measurement plane, and it is what E-161 could not fix from inside its own bench.

The population is DERIVED by glob, never hand-listed (E-039): every
`scripts/bench/bench_*.py` is a member.

Two output shapes ship, and the runner reads both without a hand list:

  * an aggregate (``_accuracy=`/`_rate=`) is the claim. A run is green when
    the aggregate(s) it judges satisfy their direction and the process exited
    0. With no declaration the LAST line is judged (the summary convention);
    with ``BENCH_VERDICT`` every line is, and the declared direction can be
    "lower is better" so a defect rate of 0.0 is a PASS.
  * diagnostic benches print no aggregate (a timing, a byte count) and are run
    for crash-detection only: their numbers are read by a human, and inventing
    a threshold here would be a claim nobody made.

A bench that prints no aggregate and exits non-zero is still red — a crashed
instrument is not a diagnostic.

`--samples` is always pointed at a temp directory, so a run never rewrites the
committed evidence under `docs/experiments/`.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "scripts" / "bench"

# `foo_accuracy=1.00 (4/4)` or `foo_rate=1.00 (4/4)` — a scored aggregate, in
# either label convention. E-247: the suffix was never the claim; six approved
# contract benches print `_rate` and were classified "diagnostic", so a 0.00
# verdict in them read green. A bench that prints a fraction is judged by it.
_AGG_RE = re.compile(r"^(?P<label>[a-z_]+(?:accuracy|rate))=(?P<rate>[0-9.]+) "
                     r"\((?P<ok>\d+)/(?P<n>\d+)\)\s*$", re.MULTILINE)

# Wall-clock ceiling per bench. The slowest shipped bench (bench_freshness_cache)
# measured 79 s on 2026-11-14; this leaves room for a loaded runner without
# letting a hung bench stall the job forever.
TIMEOUT_S = 900


def benches() -> list[pathlib.Path]:
    return sorted(p for p in BENCH_DIR.glob("bench_*.py"))


def _accepts_samples(path: pathlib.Path) -> bool:
    """Whether this bench declares a `--samples` flag.

    Most do; a handful of older benches print their rates and take no sample
    path. Passing the flag to those would turn a green bench into an argparse
    error, so the runner asks the source rather than keeping a second hand list
    (E-039).
    """
    return "--samples" in path.read_text(encoding="utf-8", errors="replace")


# Which direction makes an aggregate a PASS. A bench whose numbers are DEFECT or
# CONTROL rates (a stale-delivery rate, a false-alarm rate, a read that escaped
# its budget) is green at 0.0, so the runner's default — "1.0 is the claim" —
# inverts the verdict and reports a perfect measurement as red. Two shipped
# benches were filed that way (`bench_freshness`, `bench_workflow_evidence`), and
# both were red in every CI run while measuring 0.0 on every arm.
#
# The bench declares its own direction in its source (E-039: the runner keeps no
# hand-kept list), mirroring `META_BENCH`. The declaration covers EVERY
# aggregate the bench prints, because "all of my numbers are defects" is the
# whole claim for such a bench — picking one summary line out of sixteen is a
# guess dressed as a rule.
VERDICT_UP = "all-higher"
VERDICT_DOWN = "all-lower"
_VERDICT_DECL_RE = re.compile(
    r"^BENCH_VERDICT\s*=\s*[\"']([a-z-]+)[\"']\s*$", re.MULTILINE)
VERDICT_DIRECTIONS = (VERDICT_UP, VERDICT_DOWN)


def declared_verdict(path: pathlib.Path) -> str:
    """The direction this bench declares, "" when it declares none.

    The value is returned verbatim — an unknown word is NOT quietly treated as
    "no declaration", because that would silently restore the very inversion
    the declaration exists to fix. `run_one` refuses an unknown value.
    """
    match = _VERDICT_DECL_RE.search(
        path.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else ""


# A bench whose bare invocation is NOT the configuration that carries its claim
# declares the arguments here: `BENCH_ARGS = ["--answers", "…"]`. Six jev benches
# ship committed answer fixtures and were all red in CI, because the runner's
# bare call selected the EMPTY answer set (or a deliberately rejected fixture
# set) and the bench honestly scored that at 0.0 — an instrument measuring a
# configuration nobody ships. Rejected experiment records name their own
# commands, so their replay keeps working; this declaration only states which
# configuration the RUNNER should measure.
def _module_constant(path: pathlib.Path, name: str):
    """The literal value of a module-level `NAME = ...` in a bench, if any.

    Parsed with `ast`, not a regex: a declaration is a Python value, and the
    parser already knows where a multi-line list ends. `None` means "absent".
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ValueError(f"{path.name}: cannot parse the bench to read "
                         f"{name}: {exc}")
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        if not any(isinstance(t, ast.Name) and t.id == name for t in targets):
            continue
        try:
            return ast.literal_eval(node.value)
        except (ValueError, SyntaxError) as exc:
            raise ValueError(f"{path.name}: {name} is not a literal: {exc}")
    return None


def declared_args(path: pathlib.Path) -> list[str]:
    """The invocation this bench declares for a bare run, validated.

    Refused, not ignored, when malformed: a bad declaration would silently run
    the default configuration and report a verdict about the wrong question —
    the defect the declaration exists to remove.
    """
    value = _module_constant(path, "BENCH_ARGS")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{path.name}: BENCH_ARGS must be a list of strings, "
                         f"got {value!r}")
    if "--samples" in value:
        raise ValueError(f"{path.name}: BENCH_ARGS may not set --samples; the "
                         f"runner owns it so a run never rewrites committed "
                         f"evidence")
    return value


# A bench that decides its own verdict against its own documented threshold
# (and says so by exiting 0/2) declares this: its printed aggregates are the
# MEASUREMENT, not a 1.0 claim. Six jev benches print `recall=0.875` beside a
# "PASS"; judging that number by the runner's 1.0 rule would invert their
# documented gate.
def is_self_judged(path: pathlib.Path) -> bool:
    return _module_constant(path, "BENCH_SELF_JUDGED") is True


# The flag a bench ACCEPTS to leave the whole-suite measurement to the dedicated
# test job. Declared by the bench in its own argparse (the literal appears in
# source), so this runner never keeps a hand list (E-039).
SUITE_SKIP_FLAG = "--skip-suite"


def _runs_full_suite(path: pathlib.Path) -> bool:
    """Whether this bench's measurement includes the whole pytest suite.

    Derived from source: an interpreter probe (`--version`, `--collect-only`)
    exits before collection and measures nothing, and a `pytest` with a file
    target is a scoped run.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    for match in re.finditer(r'["\']-m["\'],\s*["\']pytest["\']', text):
        tail = text[match.end():match.end() + 240]
        literals = re.findall(r'["\']([^"\']*)["\']', tail)
        if not literals:
            continue
        if literals[0] in ("--version", "--collect-only", "--help", "-h"):
            continue  # an interpreter/collection probe, not a suite run
        # A file target anywhere in the argument list is a scoped run — and it
        # is usually not the first literal (`-q tests/a.py`, `-q --tb=no
        # tests/a.py`). Reading only the first one classified every scoped run
        # that put a flag first as the whole suite.
        if any(lit.endswith(".py") or "::" in lit for lit in literals):
            continue
        return True
    return False


def _accepts_suite_skip(path: pathlib.Path) -> bool:
    """Whether this bench can measure itself WITHOUT the whole pytest suite."""
    return SUITE_SKIP_FLAG in path.read_text(encoding="utf-8", errors="replace")


def delegation_args(path: pathlib.Path) -> list[str]:
    """The arguments a SPAWNER adds so a nested run measures what the runner does.

    The runner leaves the whole pytest suite to the dedicated test job: a bench
    that declares `--skip-suite` is run with it (`run_one`). A bench that SPAWNS
    another bench must inherit that rule, or the nested call re-runs the suite
    the runner itself skipped — and one `run_all` pays for the suite twice. That
    was live 2026-12-12: `bench_rename_retirement.py` spawned
    `bench_consistency.py` with no flag, so 689s of its 816s was one redundant
    suite run, and a run under load crossed the runner's 900s budget and
    reported RED while every claim was green.

    The answer is the TARGET's own declaration (`--skip-suite` in its argparse),
    so a spawner keeps no hand list (E-039) and the runner keeps one owner.
    """
    return [SUITE_SKIP_FLAG] if _accepts_suite_skip(path) else []


def _reruns_other_surfaces(path: pathlib.Path) -> bool:
    """Whether this bench's measurement is another surface's work.

    Two shapes, both "re-measuring what something else already measured"
    (E-167):

      * another shipped bench — a meta-instrument that spawns `bench_*.py`
        re-runs what this runner runs anyway. Declared by the bench itself: a
        module-level `META_BENCH = True`. A source-text guess cannot tell a
        spawn from a docstring, and the one hand-kept list this repo already
        rejected (E-039) would rot the same way.
      * the whole pytest suite — the dedicated test job runs it.

    The second shape used to drop the bench from CI entirely, which is worse
    than the duplication it avoided: `bench_consistency.py` carries 120
    independent checks, is the only place many of them run, and was skipped by
    this rule in every CI run — so its red verdict could not report anything.
    A bench that DECLARES `--skip-suite` now stays in the population and is run
    with that flag, so the suite is measured once (by the test job) and the rest
    of the bench is measured here.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"^META_BENCH\s*=\s*True\s*$", text, re.MULTILINE):
        return True
    if not _runs_full_suite(path):
        return False
    return not _accepts_suite_skip(path)


def _satisfies(rate: float, direction: str) -> bool:
    """Whether one aggregate's value is a pass under the declared direction."""
    return rate == 0.0 if direction == VERDICT_DOWN else rate >= 1.0


def _describe(aggregates: list) -> str:
    """`label=rate (ok/n)`, joined; the first three and a count, never a wall."""
    shown = [f"{m.group('label')}={float(m.group('rate')):.2f} "
             f"({m.group('ok')}/{m.group('n')})" for m in aggregates[:3]]
    if len(aggregates) > 3:
        shown.append(f"+{len(aggregates) - 3} more")
    return ", ".join(shown)


def run_one(path: pathlib.Path, samples: pathlib.Path,
            skip_suite: bool = False) -> dict:
    cmd = [sys.executable, str(path)]
    try:
        cmd += declared_args(path)
    except ValueError as exc:
        return {"bench": path.name, "status": "fail", "detail": str(exc)}
    if _accepts_samples(path):
        cmd += ["--samples", str(samples)]
    if skip_suite and _accepts_suite_skip(path):
        cmd.append(SUITE_SKIP_FLAG)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", cwd=str(ROOT), timeout=TIMEOUT_S,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"bench": path.name, "status": "timeout",
                "detail": f"no result in {TIMEOUT_S}s"}
    out = (proc.stdout or "") + (proc.stderr or "")
    aggregates = list(_AGG_RE.finditer(out))
    if is_self_judged(path):
        # The bench compares its own numbers against its own documented
        # thresholds; the exit code IS the verdict. Judge anything else and the
        # runner contradicts a gate the record names.
        if proc.returncode == 0:
            return {"bench": path.name, "status": "ok",
                    "detail": ("self-judged " + _describe(aggregates))
                              if aggregates else "self-judged pass"}
        tail = " / ".join((out.strip().splitlines() or [""])[-3:])
        return {"bench": path.name, "status": "fail",
                "detail": f"exit={proc.returncode}, self-judged: {tail}"}
    if not aggregates:
        if proc.returncode != 0:
            tail = " / ".join((out.strip().splitlines() or [""])[-3:])
            return {"bench": path.name, "status": "fail",
                    "detail": f"exit={proc.returncode}, no aggregate: {tail}"}
        return {"bench": path.name, "status": "diagnostic", "detail": "no aggregate"}
    direction = declared_verdict(path)
    if direction and direction not in VERDICT_DIRECTIONS:
        return {"bench": path.name, "status": "fail",
                "detail": (f"BENCH_VERDICT = {direction!r} is not one of "
                           f"{', '.join(VERDICT_DIRECTIONS)} — the runner cannot "
                           f"judge this bench's aggregates.")}
    if not direction:
        # The shipped summary convention (E-247): a bench that prints several
        # aggregates without declaring a direction is judged by its LAST line.
        # Kept, not replaced — a committed record claims it. What changes is
        # that a declaration now governs EVERY line: a bench that says "all of
        # my numbers are defects" is judged on all of them, because the first
        # defect line is as much a claim as the last.
        judged = [aggregates[-1]]
        direction = VERDICT_UP
    else:
        judged = aggregates
    bad = [m for m in judged
           if not _satisfies(float(m.group("rate")), direction)]
    if not bad and proc.returncode == 0:
        return {"bench": path.name, "status": "ok",
                "detail": _describe(judged)}
    return {"bench": path.name, "status": "fail",
            "detail": _describe(judged)
                      + ("" if proc.returncode == 0 else f", exit={proc.returncode}")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", action="store_true", help="list the population and exit")
    ap.add_argument("--only", action="append", default=None,
                    help="run only these bench basenames (repeatable)")
    ap.add_argument("--json", default=None, help="write the per-bench results here")
    ap.add_argument("--skip-full-suite", action="store_true",
                    help="let a bench leave the whole pytest suite to the test "
                         "job (benches that declare --skip-suite stay in the "
                         "population; the rest are skipped)")
    args = ap.parse_args()

    population = benches()
    if args.only:
        wanted = {name if name.endswith(".py") else f"{name}.py" for name in args.only}
        population = [p for p in population if p.name in wanted]
    if args.skip_full_suite:
        population = [p for p in population if not _reruns_other_surfaces(p)]
    if args.list:
        for path in population:
            print(path.relative_to(ROOT).as_posix())
        print(f"{len(population)} bench(es)")
        return 0
    if not population:
        print("no bench enumerated — the population is empty", file=sys.stderr)
        return 2

    results = []
    with tempfile.TemporaryDirectory(prefix="bench-run-") as td:
        for index, path in enumerate(population, 1):
            samples = pathlib.Path(td) / f"{path.stem}.jsonl"
            result = run_one(path, samples, skip_suite=args.skip_full_suite)
            results.append(result)
            print(f"[{index}/{len(population)}] {result['status']:10s} "
                  f"{result['bench']}: {result['detail']}", flush=True)

    if args.json:
        pathlib.Path(args.json).write_text(
            json.dumps(results, indent=1) + "\n", encoding="utf-8")

    failed = [r for r in results if r["status"] in ("fail", "timeout")]
    diagnostic = [r for r in results if r["status"] == "diagnostic"]
    print(f"\nbenches={len(results)} ok={len(results) - len(failed) - len(diagnostic)} "
          f"diagnostic={len(diagnostic)} red={len(failed)}")
    for r in failed:
        print(f"  RED {r['bench']}: {r['detail']}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
