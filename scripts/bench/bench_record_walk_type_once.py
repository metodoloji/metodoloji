#!/usr/bin/env python3
"""bench_record_walk_type_once — does the record walk carry entry type?

    python3 scripts/bench/bench_record_walk_type_once.py --samples docs/experiments/E-304/raw/samples.jsonl
    python3 scripts/bench/bench_record_walk_type_once.py --broken   # rule-7 control

`state._walk_md` walks every record home with `os.scandir`, whose directory
entries already carry the entry type, yet it handed bare paths to
`record_index`, which asked `Path.is_file()` again for every markdown candidate.
On this tree one commit-gate story check made 390 such `is_file` calls (2026-12-16),
one per markdown file after the walk had already read the directory entry.
The walk now records which scanned entries are files (following symlinks, the
same answer `Path.is_file()` gives) and `_md_files` carries that classification
with the list; the list itself still equals the rglob set exactly, including a
directory named `*.md` and a broken symlink. A walker replaced by a plain-list
return falls back to `is_file()`.

Closed set — nine probes:

  1. the walker still yields the rglob set exactly on an odd fixture
  2. record_files includes files and symlinked files, excludes a directory
     named like a record and a broken symlink
  3. the cached record index classifies a batch's candidates without is_file
  4. uncached record_files classifies candidates without is_file
  5. a record written after the batch is seen in the next batch
  6. the cached index agrees with the uncached scan on canonical id spellings
  7. the live story check's record index makes zero Path.is_file calls
  8. an empty root and a missing root do not break classification
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which calls
`Path.is_file()` once per candidate: probes 3, 4 and 7 fail there (6/6/390
calls), while the answer-shaped probes pass on both arms.

The metric is `record_walk_type_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "record_walk_type_rate == 1.0"
CONTROL_BASE = "a3113f8"

PROBE_NAMES = (
    "the walker still yields the rglob set exactly on an odd fixture",
    "record_files reads files and symlinks, not directories or broken links",
    "the cached record index classifies a batch's candidates without is_file",
    "uncached record_files classifies candidates without is_file",
    "a record written after the batch is seen in the next batch",
    "the cached index agrees with the uncached scan on canonical id spellings",
    "the live story check's record index makes zero Path.is_file calls",
    "an empty root and a missing root do not break classification",
    "the live story corpus matches CONTROL_BASE's verdicts",
)


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "state.py").is_file():
        raise RuntimeError(f"no state module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    import modules.guard as guard  # noqa: PLC0415
    import modules.state as state  # noqa: PLC0415
    import modules.story_quality as sq  # noqa: PLC0415
    return {"freshness": freshness, "guard": guard, "state": state, "sq": sq}


def _count_is_file_calls(fn, callers: set[str]):
    """Run `fn` and count `Path.is_file` calls made by the named frames."""
    original = pathlib.Path.is_file
    calls: list[str] = []

    def counting(path, *args, **kwargs):
        caller = sys._getframe(1).f_code.co_name
        if caller in callers:
            calls.append(str(path))
        return original(path, *args, **kwargs)

    pathlib.Path.is_file = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.is_file = original
    return answer, calls


def _verdicts(sq, root: pathlib.Path) -> dict[str, tuple]:
    out: dict[str, tuple] = {}
    stories = root / "docs" / "development" / "stories"
    if not stories.is_dir():
        return out
    for story in sorted(stories.glob("S-*.md")):
        if story.name.startswith("_"):
            continue
        text = story.read_text(encoding="utf-8", errors="replace")
        rel = str(story.relative_to(root)).replace("\\", "/")
        out[story.name] = sq._validate_methodology_chain(text, rel, str(root))
    return out


def _odd_fixture() -> tuple[pathlib.Path, pathlib.Path]:
    root = pathlib.Path(tempfile.mkdtemp(prefix="walk-type-odd-"))
    outside = pathlib.Path(tempfile.mkdtemp(prefix="walk-type-outside-"))
    docs = root / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_text("a", encoding="utf-8")
    (docs / "sub" / "c.md").write_text("c", encoding="utf-8")
    (docs / "weird.md").mkdir()
    (docs / "weird.md" / "inner.md").write_text("i", encoding="utf-8")
    (outside / "o.md").write_text("o", encoding="utf-8")
    (docs / "link").symlink_to(outside)
    (docs / "broken.md").symlink_to(outside / "missing.md")
    return root, outside


def _record_fixture() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="walk-type-records-"))
    exp = root / "docs" / "experiments"
    exp.mkdir(parents=True)
    for rid in ("E-001", "E-002", "E-003", "E-004"):
        (exp / f"{rid}.md").write_text(f"# {rid}\n", encoding="utf-8")
    (exp / "E-009.md").mkdir()
    (exp / "E-010.md").symlink_to(exp / "missing.md")
    target = exp / "target-file.md"
    target.write_text("# linked\n", encoding="utf-8")
    (exp / "E-011.md").symlink_to(target)
    return root


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        mods = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's modules: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    freshness, guard, state, sq = (
        mods["freshness"], mods["guard"], mods["state"], mods["sq"])

    try:
        # --- 1: walker parity on the odd fixture -----------------------------
        fixture, outside = _odd_fixture()
        try:
            oracle = sorted((fixture / "docs").rglob("*.md"))
            mine = state._md_files(fixture, ("docs",), cache=None)
            add(PROBE_NAMES[0], oracle == mine,
                f"rglob={len(oracle)} walker={len(mine)} same={oracle == mine}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # --- 2: type answers on a record fixture -----------------------------
        fixture = _record_fixture()
        try:
            found = {}
            for rid in ("E-001", "E-009", "E-010", "E-011"):
                found[rid] = [p.name for p in state.record_files(
                    fixture, rid, ("docs/experiments",))]
            add(PROBE_NAMES[1],
                found["E-001"] == ["E-001.md"]
                and found["E-009"] == []
                and found["E-010"] == []
                and found["E-011"] == ["E-011.md"],
                f"answers={found}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 3: cached index classifies without is_file ----------------------
        fixture = _record_fixture()
        try:
            freshness.reset_cache()
            with freshness.batch():
                answer, calls = _count_is_file_calls(
                    lambda: [p.name for p in state.record_files(
                        fixture, "E-001", ("docs/experiments",),
                        freshness.record_walk_cache())],
                    {"record_index"})
            add(PROBE_NAMES[2], answer == ["E-001.md"] and not calls,
                f"answer={answer} is_file_calls={len(calls)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 4: uncached scan classifies without is_file ---------------------
        fixture = _record_fixture()
        try:
            freshness.reset_cache()
            answer, calls = _count_is_file_calls(
                lambda: [p.name for p in state.record_files(
                    fixture, "E-001", ("docs/experiments",))],
                {"record_files"})
            add(PROBE_NAMES[3], answer == ["E-001.md"] and not calls,
                f"answer={answer} is_file_calls={len(calls)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 5: classification does not outlive the batch --------------------
        fixture = _record_fixture()
        try:
            freshness.reset_cache()
            with freshness.batch():
                before = state.record_files(
                    fixture, "E-050", ("docs/experiments",),
                    freshness.record_walk_cache())
            (fixture / "docs" / "experiments" / "E-050.md").write_text(
                "# E-050\n", encoding="utf-8")
            with freshness.batch():
                after = state.record_files(
                    fixture, "E-050", ("docs/experiments",),
                    freshness.record_walk_cache())
            add(PROBE_NAMES[4],
                before == [] and [p.name for p in after] == ["E-050.md"],
                f"before={len(before)} after={[p.name for p in after]}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 6: cached index agrees with uncached scan -----------------------
        fixture = _record_fixture()
        try:
            (fixture / "docs" / "experiments" / "E-012-slugged.md").write_text(
                "# slugged\n", encoding="utf-8")
            rel = ("docs/experiments",)
            ids = ("E-1", "E-009", "E-009.md", "E-11", "E-12", "E-50", "")
            mismatches = []
            for rid in ids:
                cold = [str(p) for p in state.record_files(fixture, rid, rel)]
                freshness.reset_cache()
                with freshness.batch():
                    warm = [str(p) for p in state.record_files(
                        fixture, rid, rel, freshness.record_walk_cache())]
                if cold != warm:
                    mismatches.append(rid)
            add(PROBE_NAMES[5], not mismatches,
                f"ids={len(ids)} mismatches={mismatches}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 7: live story check makes no index is_file calls ----------------
        freshness.reset_cache()
        rel_root = os.path.relpath(str(root), os.getcwd())
        calls_seen: list[str] = []
        original_isf = pathlib.Path.is_file

        def counting(path, *args, **kwargs):
            if sys._getframe(1).f_code.co_name == "record_index":
                calls_seen.append(str(path))
            return original_isf(path, *args, **kwargs)

        pathlib.Path.is_file = counting
        try:
            result = guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None)
        finally:
            pathlib.Path.is_file = original_isf
        add(PROBE_NAMES[6],
            result.get("decision") == "allow" and not calls_seen,
            f"decision={result.get('decision')} "
            f"record_index_is_file_calls={len(calls_seen)}")

        # --- 8: empty and missing roots --------------------------------------
        fixture = pathlib.Path(tempfile.mkdtemp(prefix="walk-type-empty-"))
        try:
            (fixture / "docs").mkdir()
            freshness.reset_cache()
            with freshness.batch():
                answer = state.record_files(
                    fixture, "E-001", ("docs", "missing-root", "other"),
                    freshness.record_walk_cache())
            add(PROBE_NAMES[7], answer == [], f"answer={len(answer)} files")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)
    except Exception as exc:
        for name in PROBE_NAMES[:-1]:
            if not any(r["check"] == name for r in results):
                results.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "product"})

    # --- 9: live story verdicts against the control's ------------------------
    control_verdicts = _CONTROL_VERDICTS.get("value")
    try:
        mine = _verdicts(sq, pathlib.Path(root))
    except Exception as exc:
        add(PROBE_NAMES[8], False, f"live verdicts failed: {type(exc).__name__}: {exc}")
    else:
        if control_verdicts is None:
            add(PROBE_NAMES[8], False, "the control tree could not be measured")
        else:
            diffs = sorted(name for name in set(mine) | set(control_verdicts)
                           if mine.get(name) != control_verdicts.get(name))
            add(PROBE_NAMES[8], bool(mine) and not diffs,
                f"{len(mine)} story verdict(s), {len(diffs)} difference(s)"
                + (f"; first={diffs[0]}" if diffs else ""))
    return results


_CONTROL_VERDICTS: dict[str, object] = {"value": None}


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.email=bench@example.invalid",
                  "-c", "user.name=bench", "commit", "-q", "-m", "control"]):
        done = subprocess.run(["git", "-C", str(dest), *args],
                              capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=300)
        if done.returncode != 0:
            raise RuntimeError(f"cannot date the control tree: {done.stderr[:160]!r}")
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

    base_root = None
    try:
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="walk-type-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="walk-type-base-")
        target = pathlib.Path(temp)
    else:
        target = ROOT
    try:
        results = _probes(target)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)
        if temp and temp != base_root:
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
    print(f"record_walk_type_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
