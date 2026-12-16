#!/usr/bin/env python3
"""bench_path_sort_once — are paths sorted by one parts key, not pairwise?

    python3 scripts/bench/bench_path_sort_once.py --samples docs/experiments/E-306/raw/samples.jsonl
    python3 scripts/bench/bench_path_sort_once.py --broken   # rule-7 control

Three readers sorted Path objects by default comparison: `state._walk_md`'s
record walk, `_iter_story_files`'s story listing, and the two `sorted(...glob)`
loops of `_check_all_stories_quality`. `Path.__lt__` rebuilt and compared the
normalised path parts on every pairwise comparison — 2696 comparisons in one
commit-gate story check on this tree (2026-12-16). One `path_sort_key`
(`path.parts`, the order `PurePath` documents) is computed once per path, so
the same order is produced with a single key read instead of pairwise
comparisons. Live work: the story check's `Path.__lt__` calls drop 2696 -> 0.

Closed set — nine probes:

  1. `path_sort_key` returns the path's parts tuple
  2. sorting by the key equals the default Path sort on a tricky fixture
  3. `_walk_md` keeps its rglob order on an odd fixture
  4. the odd-fixture walk runs zero `Path.__lt__` comparisons
  5. the live record walk equals the sorted rglob oracle
  6. the live record walk runs zero `Path.__lt__` comparisons
  7. `_iter_story_files` keeps its sorted order with zero comparisons
  8. the live story check runs zero `Path.__lt__` comparisons and allows
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which sorts with plain
`sorted`/`sort` (no key): probes 1, 2, 4, 6, 7 and 8 fail there, while the
order-and-verdict probes 3, 5 and 9 pass on both arms.

The metric is `path_sort_rate`.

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
THRESHOLD = "path_sort_rate == 1.0"
CONTROL_BASE = "9479d53"

PROBE_NAMES = (
    "path_sort_key returns the path's parts tuple",
    "sorting by the key equals the default Path sort on a tricky fixture",
    "the walker keeps its rglob order on an odd fixture",
    "the odd-fixture walk runs zero Path.__lt__ comparisons",
    "the live record walk equals the sorted rglob oracle",
    "the live record walk runs zero Path.__lt__ comparisons",
    "_iter_story_files keeps its sorted order with zero comparisons",
    "the live story check runs zero Path.__lt__ comparisons and allows",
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


def _count_path_lt(fn):
    """Run `fn` and count calls to `Path.__lt__`."""
    original = pathlib.Path.__lt__
    calls = {"n": 0}

    def counting(path, other):
        calls["n"] += 1
        return original(path, other)

    pathlib.Path.__lt__ = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.__lt__ = original
    return answer, calls["n"]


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


def _tricky_fixture() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="path-sort-tricky-"))
    docs = root / "docs"
    for rel in (
        "a/x.md",
        "a-b/y.md",
        "a_b/z.md",
        "a-b.md",
        "a_b.md",
        "Z.md",
        "a.md",
        "docs/a.md",
    ):
        target = docs / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    return root


def _odd_fixture() -> tuple[pathlib.Path, pathlib.Path]:
    root = pathlib.Path(tempfile.mkdtemp(prefix="path-sort-odd-"))
    outside = pathlib.Path(tempfile.mkdtemp(prefix="path-sort-outside-"))
    docs = root / "docs"
    (docs / "sub").mkdir(parents=True)
    for rel in ("a.md", "sub/c.md", "sub/a-b.md", "sub/a_b.md", "Z.md"):
        (docs / rel).write_text(rel, encoding="utf-8")
    (docs / "weird.md").mkdir()
    (docs / "weird.md" / "inner.md").write_text("i", encoding="utf-8")
    (outside / "o.md").write_text("o", encoding="utf-8")
    (docs / "link").symlink_to(outside)
    (docs / "broken.md").symlink_to(outside / "missing.md")
    return root, outside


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
    sort_key = getattr(state, "path_sort_key", None)

    try:
        # --- 1: the key is the parts tuple ----------------------------------
        sample = pathlib.Path("docs") / "a" / "x.md"
        if sort_key is None:
            add(PROBE_NAMES[0], False, "the tree has no path_sort_key")
        else:
            key = sort_key(sample)
            add(PROBE_NAMES[0], key == sample.parts and isinstance(key, tuple),
                f"key={key!r}")

        # --- 2: key sort equals default Path sort on a tricky fixture -------
        fixture = _tricky_fixture()
        try:
            paths = [pathlib.Path("docs") / rel for rel in (
                "a/x.md", "a-b/y.md", "a_b/z.md", "a-b.md", "a_b.md",
                "Z.md", "a.md", "docs/a.md")]
            default = sorted(paths)
            if sort_key is None:
                add(PROBE_NAMES[1], False, "the tree has no path_sort_key")
            else:
                keyed = sorted(paths, key=sort_key)
                add(PROBE_NAMES[1], keyed == default,
                    f"same={keyed == default} order="
                    f"{[p.as_posix() for p in keyed]}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 3,4: odd-fixture walk order and comparison count ---------------
        fixture, outside = _odd_fixture()
        try:
            oracle = sorted((fixture / "docs").rglob("*.md"))
            freshness.reset_cache()
            mine, comparisons = _count_path_lt(
                lambda: state._md_files(fixture, ("docs",), cache=None))
            add(PROBE_NAMES[2], mine == oracle,
                f"rglob={len(oracle)} walker={len(mine)} same={mine == oracle}")
            add(PROBE_NAMES[3], comparisons == 0,
                f"Path.__lt__ comparisons={comparisons}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # --- 5,6: live record walk order and comparison count ---------------
        live_root = pathlib.Path(".") if root == ROOT else pathlib.Path(root)
        oracle = sorted(p for rel in state.RECORD_SCAN_ROOTS
                        for p in (live_root / rel).rglob("*.md"))
        freshness.reset_cache()
        mine, comparisons = _count_path_lt(
            lambda: state._md_files(live_root, state.RECORD_SCAN_ROOTS,
                                    cache=None))
        rel_oracle = [os.path.abspath(str(p)) for p in oracle]
        rel_mine = [os.path.abspath(str(p)) for p in mine]
        add(PROBE_NAMES[4], rel_mine == rel_oracle,
            f"rglob={len(rel_oracle)} walker={len(rel_mine)} "
            f"same={rel_mine == rel_oracle}")
        add(PROBE_NAMES[5], comparisons == 0,
            f"live walk Path.__lt__ comparisons={comparisons}")

        # --- 7: _iter_story_files order with zero comparisons ----------------
        freshness.reset_cache()
        oracle_stories: list[pathlib.Path] = []
        for rel, pattern in (("docs/development/stories", "S-*.md"),
                             ("docs/development/native", "*.md")):
            base = pathlib.Path(root) / rel
            if not base.is_dir():
                continue
            for found in sorted(base.glob(pattern)):
                if found.name.startswith("_") or not found.is_file():
                    continue
                oracle_stories.append(found)
        freshness.reset_cache()
        mine_stories, comparisons = _count_path_lt(
            lambda: list(sq._iter_story_files(str(root))))
        add(PROBE_NAMES[6],
            mine_stories == oracle_stories and comparisons == 0,
            f"files={len(mine_stories)} same={mine_stories == oracle_stories} "
            f"Path.__lt__ comparisons={comparisons}")

        # --- 8: live story check comparisons and decision ---------------------
        freshness.reset_cache()
        rel_root = os.path.relpath(str(root), os.getcwd())
        result, comparisons = _count_path_lt(
            lambda: guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None))
        add(PROBE_NAMES[7],
            result.get("decision") == "allow" and comparisons == 0,
            f"decision={result.get('decision')} "
            f"Path.__lt__ comparisons={comparisons}")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="path-sort-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="path-sort-base-")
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
    print(f"path_sort_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
