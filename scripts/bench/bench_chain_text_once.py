#!/usr/bin/env python3
"""bench_chain_text_once — is a chain record's text read once per frozen batch?

    python3 scripts/bench/bench_chain_text_once.py --samples docs/experiments/E-303/raw/samples.jsonl
    python3 scripts/bench/bench_chain_text_once.py --broken   # rule-7 control

`_chain_text` is the chain reader's shared file read. On this tree one
commit-gate story check asks it 470 times over 62 distinct files (2026-12-16):
each ask `stat`ed the file to key the content memo, so the text was cached but
the metadata lookup was not. Inside `freshness.batch()` the tree is frozen, so
the path→text answer is now shared for the whole read operation and keyed by
the canonical path (absolute and relative spellings name one file). Outside a
batch `batch_cache` hands back a fresh dict every call, so every ask still
stats the file and an edit is seen immediately.

Closed set — nine probes:

  1. repeated asks inside one batch answer the same text
  2. four asks over one fresh file inside one batch stat it once (1 vs 4)
  3. relative and absolute spellings in one batch share one stat
  4. outside a batch every ask stats the file again (4 asks -> 4 stats)
  5. a new batch after an edit sees the new text
  6. an empty file's text is cached as empty, not missing
  7. a missing file still raises OSError
  8. the live story check on a relative root stats each distinct file once
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which stats on every
`_chain_text` call: probes 2, 3 and 8 fail there (4/2/470 stats for
1/1/62 distinct files), while the answer-shaped probes pass on both arms.

The metric is `chain_text_rate`.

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
THRESHOLD = "chain_text_rate == 1.0"
CONTROL_BASE = "5f38a8b"

PROBE_NAMES = (
    "repeated asks inside one batch answer the same text",
    "four asks over one fresh file inside one batch stat it once",
    "relative and absolute spellings in one batch share one stat",
    "outside a batch every ask stats the file again",
    "a new batch after an edit sees the new text",
    "an empty file's text is cached as empty, not missing",
    "a missing file still raises OSError",
    "the live story check on a relative root stats each distinct file once",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

RECORD = """## Experiment: E-910 — fixture

- **Status:** completed
- **Decision:** APPROVED — fixture
"""


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "guard.py").is_file():
        raise RuntimeError(f"no guard module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    import modules.guard as guard  # noqa: PLC0415
    import modules.story_quality as sq  # noqa: PLC0415
    return {"freshness": freshness, "guard": guard, "sq": sq}


def _count_stats(fn):
    """Run `fn` while counting calls to `pathlib.Path.stat`."""
    original = pathlib.Path.stat
    calls = {"n": 0}

    def counting(path, *args, **kwargs):
        calls["n"] += 1
        return original(path, *args, **kwargs)

    pathlib.Path.stat = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.stat = original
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


def _fixture(file_name="E-910.md", content=RECORD):
    root = pathlib.Path(tempfile.mkdtemp(prefix="chain-text-fixture-"))
    exp = root / "docs" / "experiments"
    exp.mkdir(parents=True)
    target = exp / file_name
    target.write_text(content, encoding="utf-8")
    return root, target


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
        # --- 1: repeated asks inside one batch agree -------------------------
        fixture, target = _fixture("E-911.md")
        try:
            freshness.reset_cache()
            with freshness.batch():
                first = guard._chain_text(target)
                second = guard._chain_text(target)
            add(PROBE_NAMES[0],
                first == second and "E-910" in first,
                f"chars={len(first)} same={first == second}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 2: four asks in one batch stat once -----------------------------
        fixture, target = _fixture("E-912.md")
        try:
            freshness.reset_cache()
            with freshness.batch():
                answers, stats = _count_stats(
                    lambda: [guard._chain_text(target) for _ in range(4)])
            add(PROBE_NAMES[1],
                len(set(answers)) == 1 and stats == 1,
                f"4 asks -> {stats} stat call(s)")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 3: relative and absolute spellings share one stat ---------------
        fixture, target = _fixture("E-913.md")
        try:
            freshness.reset_cache()
            rel = os.path.relpath(str(target), os.getcwd())
            with freshness.batch():
                answers, stats = _count_stats(
                    lambda: [guard._chain_text(target),
                             guard._chain_text(pathlib.Path(rel))])
            add(PROBE_NAMES[2],
                answers[0] == answers[1] and stats == 1,
                f"2 spellings -> {stats} stat call(s)")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 4: outside a batch every ask stats ------------------------------
        fixture, target = _fixture("E-914.md")
        try:
            freshness.reset_cache()
            answers, stats = _count_stats(
                lambda: [guard._chain_text(target) for _ in range(4)])
            add(PROBE_NAMES[3],
                len(set(answers)) == 1 and stats == 4,
                f"4 asks outside a batch -> {stats} stat call(s)")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 5: a new batch after an edit sees the new text ------------------
        fixture, target = _fixture("E-915.md")
        try:
            freshness.reset_cache()
            with freshness.batch():
                before = guard._chain_text(target)
            edited = RECORD + "\n- **Note:** an edited fixture line\n"
            target.write_text(edited, encoding="utf-8")
            with freshness.batch():
                after = guard._chain_text(target)
            add(PROBE_NAMES[4],
                "E-910" in before and "edited fixture" in after,
                f"before={len(before)} chars after={len(after)} chars")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 6: an empty file is empty, not missing --------------------------
        fixture, target = _fixture("E-916.md", content="")
        try:
            freshness.reset_cache()
            with freshness.batch():
                first = guard._chain_text(target)
                second = guard._chain_text(target)
            add(PROBE_NAMES[5], first == "" and second == "",
                f"answers={first!r},{second!r}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 7: a missing file still raises -----------------------------------
        fixture, target = _fixture("E-917.md")
        try:
            target.unlink()
            freshness.reset_cache()
            with freshness.batch():
                try:
                    guard._chain_text(target)
                    raised = ""
                except OSError as exc:
                    raised = type(exc).__name__
            add(PROBE_NAMES[6], raised == "FileNotFoundError",
                f"raised={raised or 'nothing'}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 8: the live check stats each distinct file once -----------------
        freshness.reset_cache()
        seen: list[str] = []
        original_chain = guard._chain_text

        def chain_spy(path):
            seen.append(os.path.abspath(str(path)))
            return original_chain(path)

        guard._chain_text = chain_spy
        original_stat = pathlib.Path.stat
        statted: list[str] = []

        def stat_spy(path, *args, **kwargs):
            # Count the reader's OWN stats, not every Path.stat in the check:
            # on Python 3.12 `Path.is_file` also routes through `Path.stat`.
            if sys._getframe(1).f_code.co_name == "_chain_text":
                statted.append(os.path.abspath(str(path)))
            return original_stat(path, *args, **kwargs)

        pathlib.Path.stat = stat_spy
        try:
            rel_root = os.path.relpath(str(root), os.getcwd())
            result = guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None)
        finally:
            pathlib.Path.stat = original_stat
            guard._chain_text = original_chain
        wanted = set(seen)
        distinct = len(wanted)
        chain_stats = sum(1 for path in statted if path in wanted)
        add(PROBE_NAMES[7],
            result.get("decision") == "allow" and len(seen) > distinct
            and chain_stats == distinct,
            f"decision={result.get('decision')} asks={len(seen)} "
            f"distinct={distinct} chain_text_stats={chain_stats}")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="chain-text-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="chain-text-base-")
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
    print(f"chain_text_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
