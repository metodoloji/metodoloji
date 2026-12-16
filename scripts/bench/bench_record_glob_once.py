#!/usr/bin/env python3
"""bench_record_glob_once — is a record directory listed once per frozen batch?

    python3 scripts/bench/bench_record_glob_once.py --samples docs/experiments/E-305/raw/samples.jsonl
    python3 scripts/bench/bench_record_glob_once.py --broken   # rule-7 control

The chain validator lists the same record directories for every story it checks.
On this tree one commit-gate story check ran 48 `Path.glob` calls over three
directory/pattern pairs — `quality/QR-*.md`, `development/SP-*.md`,
`development/IR-*.md` — re-listing a tree that
`freshness.batch()` has frozen (2026-12-16). `_record_glob` now caches the
directory listing per frozen batch, keyed by directory and pattern, and hands
every caller its OWN list (the copy rule E-297). Outside a batch
`batch_cache` returns a fresh dict every call, so every ask lists the directory
again and a newly written record is seen immediately.

Closed set — nine probes:

  1. repeated asks inside one batch answer the same paths, each own list copy
  2. four asks inside one batch run Path.glob once (4 asks -> 1 glob)
  3. outside a batch every ask runs Path.glob (4 asks -> 4 globs)
  4. a new file written after the batch closes is seen by the next batch
  5. a non-matching pattern returns an empty list
  6. the helper's answer equals Path.glob's on a mixed fixture
  7. the live story check lists each record directory once
     (chain-validator globs 48 -> 3)
  8. the key separates directories and patterns
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which has no
`_record_glob` and calls `.glob` directly per story: probes 1, 2, 3, 5, 6, 7
and 8 fail there, while the live-verdict probe 9 passes on both arms.

The metric is `record_glob_rate`.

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
THRESHOLD = "record_glob_rate == 1.0"
CONTROL_BASE = "474ba96"

PROBE_NAMES = (
    "repeated asks inside one batch answer the same paths, each own list copy",
    "four asks inside one batch run Path.glob once",
    "outside a batch every ask runs Path.glob",
    "a new file written after the batch closes is seen by the next batch",
    "a non-matching pattern returns an empty list",
    "the helper's answer equals Path.glob's on a mixed fixture",
    "the live story check lists each record directory once",
    "the key separates directories and patterns",
    "the live story corpus matches CONTROL_BASE's verdicts",
)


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


def _count_globs(fn):
    original = pathlib.Path.glob
    calls = {"n": 0}

    def counting(path, pattern, *args, **kwargs):
        calls["n"] += 1
        return original(path, pattern, *args, **kwargs)

    pathlib.Path.glob = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.glob = original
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


def _glob_fixture() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="record-glob-"))
    qr = root / "docs" / "quality"
    qr.mkdir(parents=True)
    for name in ("QR-001.md", "QR-002.md", "QR-003.md", "QR-010.md"):
        (qr / name).write_text(f"# {name}\n", encoding="utf-8")
    (qr / "QR-009.md").mkdir()
    (qr / "notes.md").write_text("not a QR\n", encoding="utf-8")
    (qr / "QR-011.txt").write_text("wrong extension\n", encoding="utf-8")
    other = root / "docs" / "other"
    other.mkdir(parents=True)
    (other / "QR-001.md").write_text("# another directory\n", encoding="utf-8")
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

    freshness, guard, sq = mods["freshness"], mods["guard"], mods["sq"]
    record_glob = getattr(sq, "_record_glob", None)

    def no_helper(name):
        add(name, False, "the tree has no _record_glob helper")

    try:
        fixture = _glob_fixture()
        try:
            qr_dir = fixture / "docs" / "quality"
            other_dir = fixture / "docs" / "other"
            oracle = list(qr_dir.glob("QR-*.md"))

            # --- 1,2: repeat asks inside one batch share one listing --------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[0])
                no_helper(PROBE_NAMES[1])
            else:
                with freshness.batch():
                    first = record_glob(qr_dir, "QR-*.md")
                    second = record_glob(qr_dir, "QR-*.md")
                    copied_ok = True
                    if first:
                        first.append(pathlib.Path("sentinel"))
                        copied_ok = pathlib.Path("sentinel") not in second
                add(PROBE_NAMES[0],
                    oracle == second and first is not second and copied_ok,
                    f"paths={len(second)} copy_isolated={copied_ok}")
                freshness.reset_cache()
                with freshness.batch():
                    answers, glob_calls = _count_globs(
                        lambda: [record_glob(qr_dir, "QR-*.md") for _ in range(4)])
                add(PROBE_NAMES[1],
                    all(a == oracle for a in answers) and glob_calls == 1,
                    f"4 asks -> {glob_calls} glob call(s)")

            # --- 3: outside a batch every ask lists --------------------------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[2])
            else:
                answers, glob_calls = _count_globs(
                    lambda: [record_glob(qr_dir, "QR-*.md") for _ in range(4)])
                add(PROBE_NAMES[2],
                    all(a == oracle for a in answers) and glob_calls == 4,
                    f"4 asks outside a batch -> {glob_calls} glob call(s)")

            # --- 4: a new file between batches is seen -----------------------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[3])
            else:
                with freshness.batch():
                    before = record_glob(qr_dir, "QR-*.md")
                new_file = qr_dir / "QR-004.md"
                new_file.write_text("# QR-004\n", encoding="utf-8")
                with freshness.batch():
                    after = record_glob(qr_dir, "QR-*.md")
                new_file.unlink()
                add(PROBE_NAMES[3],
                    new_file not in before and new_file in after,
                    f"before={len(before)} after={len(after)}")

            # --- 5: no match is an empty list --------------------------------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[4])
            else:
                with freshness.batch():
                    empty = record_glob(qr_dir, "NOPE-*.md")
                add(PROBE_NAMES[4],
                    isinstance(empty, list) and empty == [],
                    f"answer={empty!r} type={type(empty).__name__}")

            # --- 6: equals Path.glob on a mixed fixture ----------------------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[5])
            else:
                with freshness.batch():
                    mine = record_glob(qr_dir, "QR-*.md")
                add(PROBE_NAMES[5], mine == oracle,
                    f"glob={[p.name for p in oracle]} "
                    f"helper={[p.name for p in mine]}")

            # --- 8: directory and pattern are both keyed ---------------------
            freshness.reset_cache()
            if record_glob is None:
                no_helper(PROBE_NAMES[7])
            else:
                with freshness.batch():
                    in_qr = record_glob(qr_dir, "QR-*.md")
                    in_other = record_glob(other_dir, "QR-*.md")
                add(PROBE_NAMES[7],
                    len(in_qr) == len(oracle) and len(in_other) == 1
                    and in_other[0].parent == other_dir,
                    f"qr_dir={len(in_qr)} other_dir={len(in_other)}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 7: the live story check lists each directory once ---------------
        freshness.reset_cache()
        rel_root = os.path.relpath(str(root), os.getcwd())
        original_glob = pathlib.Path.glob
        chain_globs: list[tuple[str, str]] = []

        def glob_spy(path, pattern, *args, **kwargs):
            caller = sys._getframe(1).f_code.co_name
            if caller in ("_record_glob", "_validate_methodology_chain"):
                chain_globs.append((str(path), pattern))
            return original_glob(path, pattern, *args, **kwargs)

        pathlib.Path.glob = glob_spy
        try:
            result = guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None)
        finally:
            pathlib.Path.glob = original_glob
        distinct = len(set(chain_globs))
        add(PROBE_NAMES[6],
            result.get("decision") == "allow"
            and len(chain_globs) == distinct == 3,
            f"decision={result.get('decision')} "
            f"chain_globs={len(chain_globs)} distinct={distinct}")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="record-glob-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="record-glob-base-")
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
    print(f"record_glob_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
