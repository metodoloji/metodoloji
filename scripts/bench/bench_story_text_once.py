#!/usr/bin/env python3
"""bench_story_text_once — is each story file read once per frozen batch?

    python3 scripts/bench/bench_story_text_once.py --samples docs/experiments/E-307/raw/samples.jsonl
    python3 scripts/bench/bench_story_text_once.py --broken   # rule-7 control

The commit-gate story check reads every story file in `_check_all_stories_quality`,
and `_story_units` (built in the same `freshness.batch()`) reads every story
file again in `_build_story_units`. On this tree (2026-12-16) one story check
made 95 file reads over 79 distinct files: all 16 story files were read twice.
Those readers (`_build_story_units`, `_story_paths_for_keys`,
`_find_done_stories_without_record`, `_find_done_stories_without_qr`-style story loops
and the two story loops of `_check_all_stories_quality`) now use the guard's
shared `_chain_text` reader, which caches path→text per frozen batch; outside a
batch every ask stats the file, so an edit is seen immediately.

Closed set — nine probes:

  1. `_build_story_units` reads each story file once and its text is the
     shared reader's text (a later `_chain_text` ask reads nothing)
  2. `_story_paths_for_keys` reuses the text already read in the batch
  3. a story edited between batches is seen by the next batch
  4. an empty story file is read once and yields ""
  5. a missing story path still raises OSError from `_chain_text`
  6. the shared reader's text equals the file's own read_text
  7. the live story check's file reads equal its distinct files (95 -> 79)
  8. the live story check reads no story file twice (16 dupes -> 0)
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which calls
`read_text` directly in each reader: probes 1, 2, 7 and 8 fail there (the
shared reader reads a story again after the unit build; path lookup reads 2
extra; the live check makes 95 reads over 79 distinct with 16 duplicates),
while the answer-shaped probes 3, 4, 5, 6 and 9 pass on both arms.

The metric is `story_text_rate`.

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
THRESHOLD = "story_text_rate == 1.0"
CONTROL_BASE = "197624b"

PROBE_NAMES = (
    "_build_story_units reads each story file once",
    "_story_paths_for_keys reuses the text already read in the batch",
    "a story edited between batches is seen by the next batch",
    "an empty story file is read once and yields an empty text",
    "a missing story path still raises OSError from the shared reader",
    "the shared reader's text equals the file's own read_text",
    "the live story check's file reads equal its distinct files",
    "the live story check reads no story file twice",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

STORY = """# Story S-{num}: fixture

- **Status:** in-progress
- **Story key:** 1-{num}-fixture

## Acceptance Criteria

- [AC-001] **Given** a fixture **When** it runs **Then** it passes
  - Experiment: E-910
  - Type: agent-verifiable
  - Measured: false
  - Verify: test
"""


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "story_quality.py").is_file():
        raise RuntimeError(f"no story_quality module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    import modules.guard as guard  # noqa: PLC0415
    import modules.story_quality as sq  # noqa: PLC0415
    return {"freshness": freshness, "guard": guard, "sq": sq}


def _count_reads(fn):
    """Run `fn` and count `Path.read_text` calls by absolute path."""
    original = pathlib.Path.read_text
    reads: list[str] = []

    def counting(path, *args, **kwargs):
        reads.append(os.path.abspath(str(path)))
        return original(path, *args, **kwargs)

    pathlib.Path.read_text = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.read_text = original
    return answer, reads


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


def _story_fixture(count: int = 2) -> tuple[pathlib.Path, list[pathlib.Path]]:
    root = pathlib.Path(tempfile.mkdtemp(prefix="story-text-"))
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    targets = []
    for num in range(1, count + 1):
        target = stories / f"S-{num:03d}.md"
        target.write_text(STORY.format(num=num), encoding="utf-8")
        targets.append(target)
    (root / "docs" / "experiments").mkdir(parents=True)
    return root, targets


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

    freshness, guard, sq = mods["freshness"], mods["guard"], mods["sq"]

    try:
        # --- 1: unit build reads each story once -----------------------------
        fixture, targets = _story_fixture(2)
        try:
            freshness.reset_cache()
            with freshness.batch():
                units, reads = _count_reads(
                    lambda: sq._story_units(str(fixture)))
                shared, extra = _count_reads(
                    lambda: guard._chain_text(targets[0]))
            unique = set(reads)
            add(PROBE_NAMES[0],
                len(units.get("entries", [])) == 2 and len(reads) == 2
                and len(unique) == 2 and not extra
                and shared == targets[0].read_text(encoding="utf-8"),
                f"stories=2 reads={len(reads)} distinct={len(unique)} "
                f"extra_chain_reads={len(extra)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 2: path lookup reuses the batch's story text ---------------------
        fixture, targets = _story_fixture(2)
        try:
            freshness.reset_cache()
            with freshness.batch():
                units, first_reads = _count_reads(
                    lambda: sq._story_units(str(fixture)))
                paths, second_reads = _count_reads(
                    lambda: sq._story_paths_for_keys(
                        str(fixture), ["1-1-fixture", "1-2-fixture"]))
            add(PROBE_NAMES[1],
                len(units.get("entries", [])) == 2
                and paths == {"1-1-fixture": "docs/development/stories/S-001.md",
                              "1-2-fixture": "docs/development/stories/S-002.md"}
                and len(first_reads) == 2 and not second_reads,
                f"first={len(first_reads)} extra_for_paths={len(second_reads)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 3: an edited story is seen by the next batch --------------------
        fixture, targets = _story_fixture(1)
        try:
            freshness.reset_cache()
            with freshness.batch():
                before = sq._story_units(str(fixture))["entries"][0][1]
            targets[0].write_text(
                STORY.format(num=1) + "\n- **Note:** edited between batches\n",
                encoding="utf-8")
            with freshness.batch():
                after = sq._story_units(str(fixture))["entries"][0][1]
            add(PROBE_NAMES[2],
                "edited between batches" not in before
                and "edited between batches" in after,
                f"before={len(before)} chars after={len(after)} chars")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 4: empty story read once yields "" -------------------------------
        fixture = pathlib.Path(tempfile.mkdtemp(prefix="story-text-empty-"))
        try:
            stories = fixture / "docs" / "development" / "stories"
            stories.mkdir(parents=True)
            target = stories / "S-001.md"
            target.write_text("", encoding="utf-8")
            freshness.reset_cache()
            with freshness.batch():
                first, reads_first = _count_reads(
                    lambda: guard._chain_text(target))
                second, reads_second = _count_reads(
                    lambda: guard._chain_text(target))
            add(PROBE_NAMES[3],
                first == "" and second == "" and len(reads_first) == 1
                and not reads_second,
                f"answers={first!r},{second!r} reads="
                f"{len(reads_first) + len(reads_second)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 5: a missing path still raises -----------------------------------
        fixture, targets = _story_fixture(1)
        try:
            target = targets[0]
            target.unlink()
            freshness.reset_cache()
            with freshness.batch():
                try:
                    guard._chain_text(target)
                    raised = ""
                except OSError as exc:
                    raised = type(exc).__name__
            add(PROBE_NAMES[4], raised != "",
                f"raised={raised or 'nothing'}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 6: shared reader text equals read_text ---------------------------
        fixture, targets = _story_fixture(1)
        try:
            expected = targets[0].read_text(encoding="utf-8", errors="replace")
            freshness.reset_cache()
            with freshness.batch():
                mine = guard._chain_text(targets[0])
            add(PROBE_NAMES[5], mine == expected and "Story S-1" in mine,
                f"same={mine == expected} chars={len(mine)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 7,8: the live story check's reads and distinct files -------------
        freshness.reset_cache()
        rel_root = os.path.relpath(str(root), os.getcwd())
        result, reads = _count_reads(
            lambda: guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None))
        distinct = len(set(reads))
        add(PROBE_NAMES[6],
            result.get("decision") == "allow" and len(reads) == distinct,
            f"decision={result.get('decision')} reads={len(reads)} "
            f"distinct={distinct}")
        add(PROBE_NAMES[7],
            result.get("decision") == "allow"
            and len(reads) - distinct == 0,
            f"duplicate reads={len(reads) - distinct} "
            f"(reads={len(reads)} distinct={distinct})")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="story-text-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="story-text-base-")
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
    print(f"story_text_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
