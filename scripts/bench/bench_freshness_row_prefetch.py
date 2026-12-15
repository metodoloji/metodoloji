#!/usr/bin/env python3
"""The commit row's freshness asks run in parallel, once each (E-281).

    python3 scripts/bench/bench_freshness_row_prefetch.py --samples docs/experiments/E-281/raw/samples.jsonl
    python3 scripts/bench/bench_freshness_row_prefetch.py --broken   # rule-7 control

The commit/deploy freshness row visits every APPROVED record and asks git one
question per record: the net diff between that record's witness commit and HEAD.
Each question is its own git process, and about 12ms of a 16ms question is
start-up. Measured on this tree 2026-12-12: 253 approvals, 252 diffs, 3.55s of
git inside a 4.4s row; the PreToolUse envelope is 10s (hooks/hooks.json) and the
whole hook measured 6.0-6.5s, so the row had 1.5x headroom on a quiet host and
none on a loaded one — a 0.25 RED in the bench sweep came from exactly that.

Two defects, one cause — the row priced itself per record and the batch cache
was not sized for the operation it serves (`_CACHE_MAX` 64 against a 500-record
cap, so answers were evicted on the way to being read):

    * `freshness.annotate_many` runs the independent asks concurrently
      (read-only git, one worker pool, 8 wide): 3.55s -> 0.69s, same answers;
    * `batch(expect=N)` sizes the cache to the visit, so no ask is answered
      twice. The ask is still derived by the owner of "what dates a claim"
      (E-160), never by the caller that knows how many records it will read.

Closed set — seven probes, every branch of the repair:

  1. parity                 — annotate_many == sequential annotate, field by field
  2. once each              — the diffs asked are exactly the ones read, no repeat
  3. overlap                — the asks run concurrently (peak in-flight >= 2)
  4. sized to the visit     — batch(expect=N) keeps N answers; the default cap evicts
  5. outside a batch        — no pool, same answers (a single lookup stays single)
  6. one owner              — the reader derives the ask; the caller does not
  7. the fixture is not vacuous — a STALE and a CURRENT verdict both appear

Probes 1-5 run the TREE'S OWN `freshness` module against a throwaway repo the
driver builds: 12 records on 12 commits, then two in-scope edits, so both
verdict branches appear and the answers are independent of this checkout's
history. `--broken` runs the same driver against `CONTROL_BASE`, which has no
`annotate_many`, no `_ask_for` and no `expect` — the probes fail for that
reason, not for a crash.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from _prefetch_args import diff_key

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "freshness_row_prefetch_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "8239deb2cad3a4f6df4a6d22365df499baf80c4b"

RECORD_COUNT = 12
#: Records whose in-scope file moves AFTER they are recorded: the STALE branch.
MOVED_AFTER = (3, 7)


def _git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)


def build_fixture(repo: pathlib.Path) -> list[str]:
    """A throwaway repo: 12 approved records, one commit each, then two edits."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "bench@example.invalid")
    _git(repo, "config", "user.name", "bench")
    (repo / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    (repo / "src").mkdir(exist_ok=True)
    keys = []
    for index in range(1, RECORD_COUNT + 1):
        key = f"E-{index:03d}"
        keys.append(key)
        (repo / "src" / f"mod-{index:03d}.py").write_text(
            f"VALUE = {index}\n", encoding="utf-8")
        (repo / "docs" / "experiments" / f"{key}.md").write_text(
            f"## Experiment: {key} — probe\n\n"
            f"- **Decision:** APPROVED — H: measured=1\n"
            f"- **Code Scope:** src/mod-{index:03d}.py, "
            f"docs/experiments/{key}.md\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"record {key}")
    for index in MOVED_AFTER:
        (repo / "src" / f"mod-{index:03d}.py").write_text(
            f"VALUE = {index}  # moved after the record\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code moves past two records")
    return keys


def _load(root: pathlib.Path):
    """The tree's `modules.freshness`, imported from ITS OWN hooks/engine."""
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


def _batch(fr, keys):
    """The tree's batch context, with the cache hint when the tree accepts one."""
    try:
        return fr.batch(expect=len(keys))
    except TypeError:
        return fr.batch()


def _instrument(fr):
    """Wrap the tree's `_git`: record every ask and the peak concurrency."""
    calls: list[tuple] = []
    lock = threading.Lock()
    flight = {"now": 0, "peak": 0}
    original = fr._git

    def wrapped(root, *args):
        with lock:
            flight["now"] += 1
            flight["peak"] = max(flight["peak"], flight["now"])
        try:
            calls.append(args)
            return original(root, *args)
        finally:
            with lock:
                flight["now"] -= 1

    fr._git = wrapped
    return calls, flight, lambda: setattr(fr, "_git", original)


def _diff_key(args: tuple) -> tuple[str, tuple[str, ...]]:
    """The (commit, pathspec) a `git diff` argv asks about.

    Derived from the tokens, not from their positions: a flag added to the ask
    (`--no-renames`, E-294) moved every slot and this probe read the healthy tree
    as broken. `_prefetch_args` is the one reader of that shape.
    """
    return diff_key(args)


def _probe_tree(root: pathlib.Path) -> list[dict]:
    """Run every probe against `root`'s own freshness module."""
    results: list[dict] = []
    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="row-prefetch-") as td:
        repo = pathlib.Path(td) / "repo"
        keys = build_fixture(repo)

        calls, flight, restore = _instrument(fr)
        try:
            with _batch(fr, keys):
                sequential = {key: fr.annotate(str(repo), key) for key in keys}
            calls.clear()
            flight["peak"] = 0
            has_many = hasattr(fr, "annotate_many")
            if has_many:
                with _batch(fr, keys):
                    many = fr.annotate_many(str(repo), keys)
            else:
                many = {}
            many_diffs = [_diff_key(a) for a in calls if a and a[0] == "diff"]
            peak = flight["peak"]
        finally:
            restore()

        # 1. parity
        fields = ("verdict", "reason", "commit", "anchor", "superseded_by")
        wrong = []
        for key in keys:
            left, right = sequential.get(key), many.get(key) or {}
            for field in fields:
                if left.get(field) != right.get(field):
                    wrong.append(f"{key}.{field}: {left.get(field)!r} != {right.get(field)!r}")
            if sorted(left.get("changed") or []) != sorted(right.get("changed") or []):
                wrong.append(f"{key}.changed differs")
        results.append({
            "check": "the parallel reader returns the sequential reader's answers",
            "ok": bool(many) and not wrong,
            "detail": (f"{len(wrong)} field disagreement(s): {wrong[:3]}" if wrong
                       else f"{len(keys)} record(s) identical over {', '.join(fields)}"),
            "impl": "product"})

        # 2. once each — one diff per witness commit since E-283 grouped them
        # (`git diff C..HEAD -- p1 p2 …` is the union of the per-record asks).
        repeated = sorted({d for d in many_diffs if many_diffs.count(d) > 1})
        grouped: dict[str, list[tuple[str, ...]]] = {}
        for key in keys:
            for ask in (fr._ask_for(str(repo), key),) if hasattr(fr, "_ask_for") else ():
                if ask:
                    grouped.setdefault(ask[0], []).append(tuple(fr._scope_pathspec(ask[1])))
        expected = set()
        for commit, specs in grouped.items():
            union = (() if any(not spec for spec in specs)
                     else tuple(sorted({p for spec in specs for p in spec})))
            expected.add((commit, union))
        extra = sorted(set(many_diffs) - expected)
        results.append({
            "check": "the row asks each diff question exactly once",
            "ok": bool(many_diffs) and not repeated and not extra
                  and set(many_diffs) == expected,
            "detail": (f"{len(many_diffs)} diff(s), repeated={repeated[:2]}, "
                       f"unexpected={extra[:2]}, expected={len(expected)}"),
            "impl": "product"})

        # 3. overlap
        results.append({
            "check": "the independent asks run concurrently",
            "ok": peak >= 2,
            "detail": f"peak in-flight git asks = {peak}",
            "impl": "product"})

        # 4. sized to the visit
        sized = {}
        for label, expect in (("expect", 200), ("default", None)):
            cache: dict = {}
            try:
                context = fr.batch(expect=expect)
            except TypeError:
                context = fr.batch()      # the tree has no cache hint (pre-fix)
            with context:
                for index in range(200):
                    fr._cached(cache, ("synthetic", index), lambda i=index: i)
            sized[label] = len(cache)
        results.append({
            "check": "batch(expect=N) keeps N answers; the default cap does not",
            "ok": sized["expect"] == 200 and sized["default"] < 200,
            "detail": f"expect=200 kept {sized['expect']}; default kept {sized['default']}",
            "impl": "product"})

        # 5. outside a batch: no pool, same answers
        threads_before = threading.active_count()
        outside_single = fr.annotate(str(repo), keys[0])
        outside_many = (fr.annotate_many(str(repo), keys[:2]) if has_many else {})
        threads_after = threading.active_count()
        same = (bool(outside_many) and all(
            outside_many[key]["verdict"] == fr.annotate(str(repo), key)["verdict"]
            for key in keys[:2]))
        results.append({
            "check": "outside a batch it is the sequential reader, pool-free",
            "ok": same and threads_after == threads_before
                  and outside_many.get(keys[0], {}).get("verdict")
                  == outside_single["verdict"],
            "detail": (f"verdicts agree={same}, threads "
                       f"{threads_before}->{threads_after}"),
            "impl": "product"})

        # 6. one owner: the ask is derived by the reader, not by the caller
        guard_source = ""
        guard_path = root / "hooks" / "engine" / "modules" / "guard.py"
        if guard_path.is_file():
            guard_source = guard_path.read_text(encoding="utf-8", errors="replace")
        row = guard_source.split("def _freshness_chain_row", 1)[-1].split("\ndef ", 1)[0]
        calls_many = "annotate_many(" in row
        rederives = ("derived_witness(" in row or "record_scope(" in row
                     or "_scope_pathspec(" in row)
        results.append({
            "check": "the row names the reader once and re-derives no ask",
            "ok": calls_many and not rederives,
            "detail": f"annotate_many={calls_many} re-derives={rederives}",
            "impl": "product"})

        # 7. the fixture is not vacuous
        verdicts = {}
        for key in keys:
            verdicts[sequential.get(key, {}).get("verdict")] = \
                verdicts.get(sequential.get(key, {}).get("verdict"), 0) + 1
        results.append({
            "check": "the fixture exercises both verdict branches",
            "ok": bool(verdicts.get("STALE", 0) and verdicts.get("CURRENT", 0)),
            "detail": f"verdicts={verdicts}",
            "impl": "product"})

    return results


PROBE_NAMES = (
    "the parallel reader returns the sequential reader's answers",
    "the row asks each diff question exactly once",
    "the independent asks run concurrently",
    "batch(expect=N) keeps N answers; the default cap does not",
    "outside a batch it is the sequential reader, pool-free",
    "the row names the reader once and re-derives no ask",
    "the fixture exercises both verdict branches",
)


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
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
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    temp = None
    if args.broken:
        temp = tempfile.mkdtemp(prefix="row-prefetch-base-")
        try:
            root = _base_tree(pathlib.Path(temp))
        except RuntimeError as exc:
            print(f"control unavailable: {exc}")
            shutil.rmtree(temp, ignore_errors=True)
            return 0
    else:
        root = ROOT
    try:
        results = _probe_tree(root)
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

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
    print(f"freshness_row_prefetch_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
