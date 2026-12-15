#!/usr/bin/env python3
"""The row answers one diff per witness commit, not per record (E-283).

    python3 scripts/bench/bench_freshness_commit_grouping.py --samples docs/experiments/E-283/raw/samples.jsonl
    python3 scripts/bench/bench_freshness_commit_grouping.py --broken   # rule-7 control

The commit/deploy freshness row asks git one question per record: the net tree
difference between that record's witness commit and HEAD. E-281 made the asks
parallel; the asks are still mostly REDUNDANT, because one commit dates many
records. Measured on this tree 2026-12-13: 276 approvals asked 255 distinct
(commit, scope) questions over only 79 distinct witness commits — one commit
dated 105 of them. `git diff C..HEAD -- p1 p2 …` answers the union of the
per-record asks exactly, so one process per commit, split back to records by
the pathspec rule, is the same answer for a third of the processes:
255 asks 1.07s at 8 workers -> 79 grouped diffs 0.38s.

The exactness is the whole claim. A grouped diff is a TREE comparison; it must
not be confused with the union of the commits' touched-file lists, which would
report a file changed and reverted back as moved. It is also split with a
pathspec matcher (`_pathspec_covers`), which must agree with git's
component-boundary rule or a record would receive another record's files.

Closed set — seven probes, every branch of the repair:

  1. one diff per commit        — the diff calls equal the distinct witness
                                  commits, and there are fewer of them than asks
  2. split parity               — every record's grouped answer equals the
                                  ungrouped per-record diff, path for path
  3. a revert is not a change   — a file restored after the witness commit is
                                  not reported (a tree diff, not a union)
  4. verdict parity             — annotate_many == annotate, field by field
  5. a whole-tree ask           — an empty scope in a group widens the diff, and
                                  the scoped record still gets only its own paths
  6. a failed diff stays UNKNOWN — an unreadable witness stores None, never []
  7. the fixture is not vacuous — STALE and CURRENT both appear and at least one
                                  commit dates more than one record

Probes 1-7 run the TREE'S OWN `freshness` module against a throwaway repo the
driver builds: nine approved records on three commits, then a move commit and a
revert commit, so both verdict branches and the revert case exist and no answer
depends on this checkout's history. `--broken` runs the same driver against
`CONTROL_BASE`, which has no `prefetch_changes` — the probes fail for that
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
import _prefetch_args as _args

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "commit_grouping_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "ff50442"

#: Records added in each of three bulk commits, so one commit dates several
#: records and the grouping is observable. The `None` scope is the whole-tree
#: ask; `src/rev.txt` is the file that is changed and then restored.
GROUPS = (
    ("E-001", "src/g1/**"),
    ("E-002", "src/g1/**"),
    ("E-003", "src/g1/**"),
    ("E-009", "src/rev.txt"),
    ("E-004", "src/b4.txt"),
    ("E-005", "src/b5.txt"),
    ("E-006", "src/b6.txt"),
    ("E-007", "src/c7/**"),
    ("E-008", None),
)
#: The files the later commits move: in scope of E-001 and E-004 (STALE), and
#: the revert pair for E-009 (which must stay CURRENT).
MOVED = ("src/g1/one.py", "src/b4.txt")


def _git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)


def _record(path: pathlib.Path, key: str, scope: str | None) -> None:
    line = "- **Code Scope:**" + (f" {scope}" if scope else "") + "\n"
    path.write_text(
        f"## Experiment: {key} — probe\n\n"
        f"- **Status:** completed\n"
        f"- **Decision:** APPROVED — H: measured=1\n" + line, encoding="utf-8")


def build_fixture(repo: pathlib.Path) -> list[str]:
    """A throwaway repo: nine records on three commits, then a move and a revert."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "bench@example.invalid")
    _git(repo, "config", "user.name", "bench")
    experiments = repo / "docs" / "experiments"
    experiments.mkdir(parents=True)
    (repo / "src").mkdir()

    for path in ("src/g1/one.py", "src/g1/two.py", "src/b4.txt", "src/b5.txt",
                 "src/b6.txt", "src/c7/one.py", "src/rev.txt"):
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# {path}\n", encoding="utf-8")

    groups = (GROUPS[:4], GROUPS[4:7], GROUPS[7:])
    for index, group in enumerate(groups, start=1):
        for key, scope in group:
            _record(experiments / f"{key}.md", key, scope)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"records {index}")

    for path in MOVED:
        (repo / path).write_text(f"# {path} — moved after the record\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code moves past two records")

    # The revert: rev.txt differs from E-009's witness commit at an intermediate
    # commit and is restored before HEAD. A tree diff sees no change; a union of
    # the commits' file lists would call it moved.
    (repo / "src" / "rev.txt").write_text("# rev v2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "rev v2")
    (repo / "src" / "rev.txt").write_text("# src/rev.txt\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "rev back")
    return [key for key, _ in GROUPS]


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


def _instrument(fr):
    """Wrap the tree's `_git`: record every diff commit and the peak concurrency."""
    calls: list[tuple] = []
    lock = threading.Lock()
    flight = {"now": 0, "peak": 0}
    original = fr._git

    def wrapped(root, *args):
        with lock:
            flight["now"] += 1
            flight["peak"] = max(flight["peak"], flight["now"])
        try:
            if args and args[0] == "diff":
                calls.append(args)
            return original(root, *args)
        finally:
            with lock:
                flight["now"] -= 1

    fr._git = wrapped
    return calls, flight, lambda: setattr(fr, "_git", original)


def _diff_commit(args: tuple) -> str:
    """The witness commit a `git diff` argv asks about, read from its tokens.

    Positional reading (`args[2]`) broke the moment a flag was added to the ask
    (E-294): the probe then measured the command's spelling, not its question.
    """
    return _args.diff_commit(args)


def _ask(fr, root: str, key: str):
    ask_for = getattr(fr, "_ask_for", None)
    return ask_for(root, key) if ask_for else None


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="commit-grouping-") as td:
        repo = pathlib.Path(td) / "repo"
        keys = build_fixture(repo)

        has_grouping = hasattr(fr, "prefetch_changes")
        asks = [ask for ask in (_ask(fr, str(repo), key) for key in keys) if ask]
        distinct_commits = sorted({commit for commit, _ in asks})

        calls, flight, restore = _instrument(fr)
        try:
            with fr.batch(expect=len(keys)):
                many = fr.annotate_many(str(repo), keys)
            diff_commits = [_diff_commit(args) for args in calls]
            peak = flight["peak"]
        finally:
            restore()

        per_commit = {commit: diff_commits.count(commit) for commit in distinct_commits}
        ask_sizes: dict[str, int] = {}
        for commit, _ in asks:
            ask_sizes[commit] = ask_sizes.get(commit, 0) + 1

        # --- 1. one diff per commit ------------------------------------------
        results.append({
            "check": "the row asks one diff per witness commit, not per record",
            "ok": (has_grouping and bool(diff_commits)
                   and set(diff_commits) == set(distinct_commits)
                   and all(count == 1 for count in per_commit.values())
                   and len(diff_commits) < len(asks)),
            "detail": (f"{len(diff_commits)} diff(s) for {len(asks)} ask(s) over "
                       f"{len(distinct_commits)} commit(s); repeats="
                       f"{sorted((c[:8], n) for c, n in per_commit.items() if n != 1)[:2]}"
                       if has_grouping else "the tree has no grouped prefetch"),
            "impl": "product"})

        # --- 2. split parity --------------------------------------------------
        mismatches = []
        with fr.batch(expect=len(asks)):
            has_prefetch = hasattr(fr, "prefetch_changes")
            if has_prefetch:
                fr.prefetch_changes(str(repo), asks)
            for commit, scope in asks:
                grouped = fr.changed_since(str(repo), commit, scope)
                fr._CHANGED_CACHE.clear()          # the ungrouped arm
                single = fr.changed_since(str(repo), commit, scope)
                if sorted(grouped or []) != sorted(single or []):
                    mismatches.append((commit[:8], scope[:24]))
        results.append({
            "check": "every grouped answer equals the ungrouped per-record diff",
            "ok": has_grouping and bool(asks) and not mismatches,
            "detail": (f"{len(mismatches)} disagreement(s): {mismatches[:2]}" if mismatches
                       else f"{len(asks)} ask(s) agree path for path"),
            "impl": "product"})

        # --- 3. a revert is not a change -------------------------------------
        revert = many.get("E-009") or {}
        results.append({
            "check": "a file restored after the witness commit is not reported moved",
            "ok": (revert.get("verdict") == fr.CURRENT and not revert.get("changed")),
            "detail": f"E-009 verdict={revert.get('verdict')} changed={revert.get('changed')}",
            "impl": "product"})

        # --- 4. verdict parity ------------------------------------------------
        wrong = []
        for key in keys:
            fr._CHANGED_CACHE.clear()
            solo = fr.annotate(str(repo), key)
            for field in ("verdict", "reason", "commit", "anchor"):
                if solo.get(field) != (many.get(key) or {}).get(field):
                    wrong.append(f"{key}.{field}")
            if sorted(solo.get("changed") or []) != sorted((many.get(key) or {}).get("changed") or []):
                wrong.append(f"{key}.changed")
        results.append({
            "check": "the grouped reader returns the per-record reader's answers",
            "ok": bool(many) and not wrong,
            "detail": (f"{len(wrong)} disagreement(s): {wrong[:3]}" if wrong
                       else f"{len(keys)} record(s) identical over verdict, reason, "
                            f"commit, anchor, changed"),
            "impl": "product"})

        # --- 5. a whole-tree ask does not leak across records -----------------
        scoped = many.get("E-007") or {}
        whole = many.get("E-008") or {}
        scoped_changed = sorted(scoped.get("changed") or [])
        whole_changed = sorted(whole.get("changed") or [])
        results.append({
            "check": "an empty-scope ask widens the group's diff without leaking paths",
            "ok": (not any(path.startswith("src/b4.txt") for path in scoped_changed)
                   and any(path.startswith("src/b4.txt") for path in whole_changed)),
            "detail": f"E-007 changed={scoped_changed[:3]} E-008 sees b4="
                      f"{any(p.startswith('src/b4.txt') for p in whole_changed)}",
            "impl": "product"})

        # --- 6. a failed diff stays UNKNOWN -----------------------------------
        ghost = ("deadbeef" * 5)
        with fr.batch(expect=1):
            if has_grouping:
                fr.prefetch_changes(str(repo), [(ghost, "src/**")])
            cached = fr.changed_since(str(repo), ghost, "src/**")
            fr._CHANGED_CACHE.clear()
            direct = fr.changed_since(str(repo), ghost, "src/**")
        results.append({
            "check": "an unreadable witness commit stores None, never an empty diff",
            "ok": has_grouping and cached is None and direct is None,
            "detail": f"grouped={cached!r} ungrouped={direct!r}",
            "impl": "product"})

        # --- 7. the fixture is not vacuous ------------------------------------
        verdicts: dict[str, int] = {}
        for key in keys:
            verdict = (many.get(key) or {}).get("verdict", "MISSING")
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
        biggest = max(ask_sizes.values(), default=0)
        results.append({
            "check": "the fixture exercises both verdicts and a shared commit",
            "ok": bool(verdicts.get("STALE", 0) and verdicts.get("CURRENT", 0)) and biggest > 1,
            "detail": f"verdicts={verdicts} records on the busiest commit={biggest}",
            "impl": "product"})

        # The drive-by signal: grouping must actually overlap, or 79 processes
        # would be as slow as one. Informational, not part of the closed set.
        print(f"  [info] peak in-flight git asks = {peak} (grouped prefetch)")
    return results


PROBE_NAMES = (
    "the row asks one diff per witness commit, not per record",
    "every grouped answer equals the ungrouped per-record diff",
    "a file restored after the witness commit is not reported moved",
    "the grouped reader returns the per-record reader's answers",
    "an empty-scope ask widens the group's diff without leaking paths",
    "an unreadable witness commit stores None, never an empty diff",
    "the fixture exercises both verdicts and a shared commit",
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
        temp = tempfile.mkdtemp(prefix="commit-grouping-base-")
        try:
            root = _base_tree(pathlib.Path(temp))
        except RuntimeError as exc:
            print(f"control unavailable: {exc}")
            shutil.rmtree(temp, ignore_errors=True)
            return 0
    else:
        root = ROOT
    try:
        results = _probes(root)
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
    print(f"commit_grouping_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
