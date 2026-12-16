#!/usr/bin/env python3
"""bench_record_cover_once — are a record's cover names assembled once per record?

    python3 scripts/bench/bench_record_cover_once.py --samples docs/experiments/E-308/raw/samples.jsonl
    python3 scripts/bench/bench_record_cover_once.py --broken   # rule-7 control

`_record_covers_story` asks whether a record covers a story, and the chain gate
asks it once per (story, record) pair — 136 asks over 16 records in one
commit-gate check on this tree (2026-12-16). The declaration, heading and
filename scans were each memoised (E-297, E-300, E-302), but the union of the
three sets was rebuilt and copied on every story: 120 redundant assemblies and
240 redundant `_names_in` copies in one check. `_record_cover_names(text,
path_name)` memoises that assembly as a frozen set, so each record's identity is
assembled once per (text, filename) and every story reads the same frozen set.

Closed set — nine probes:

  1. a second story asked of one record adds no name scan for that record
  2. an edited record text is a new key and answers anew
  3. the filename is part of the key: same text, different file, different answer
  4. a declaration covers its story while a body mention does not
  5. a bare `S-060` declaration covers a `S-060-slug.md` stem
  6. repeated asks are stable and mutating a public answer does not change them
  7. the assembled cover names are a frozen set and the memo counts a hit
  8. the live check assembles each record's cover names once (16 for 136 asks)
  9. the live story corpus matches CONTROL_BASE's chain verdicts

`--broken` runs the same probes against CONTROL_BASE, which rebuilds the union
per story and has no `_record_cover_names`: probes 1, 7 and 8 fail there while
the answer-shaped probes 2, 3, 4, 5, 6 and 9 pass on both arms.

The metric is `record_cover_rate`.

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
THRESHOLD = "record_cover_rate == 1.0"
CONTROL_BASE = "6f1ed3a"

PROBE_NAMES = (
    "a second story asked of one record adds no name scan for that record",
    "an edited record text is a new key and answers anew",
    "the filename is part of the key: same text, different file, different answer",
    "a declaration covers its story while a body mention does not",
    "a bare S-060 declaration covers an S-060-slug.md stem",
    "repeated asks are stable and mutating a public answer does not change them",
    "the assembled cover names are a frozen set and the memo counts a hit",
    "the live check assembles each record's cover names once",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

SAMPLE = """# Quality Record: QR-990

- **Owner:** bench
- **Story:** S-901

A body sentence mentioning S-902 is a mention, not a declaration.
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
        # --- 1: a repeated record across two stories scans names once --------
        text_one = SAMPLE.replace("QR-990", "QR-991").replace("S-901", "S-911")
        path_one = pathlib.Path("QR-991.md")
        original_names_in = guard._names_in
        calls = {"n": 0}

        def counting_names_in(*args, **kwargs):
            calls["n"] += 1
            return original_names_in(*args, **kwargs)

        guard._names_in = counting_names_in
        try:
            first = sq._record_covers_story(text_one, path_one, "s-911", "s-911")
            first_calls = calls["n"]
            calls["n"] = 0
            second = sq._record_covers_story(text_one, path_one, "s-999", "s-999")
            second_calls = calls["n"]
        finally:
            guard._names_in = original_names_in
        add(PROBE_NAMES[0],
            first and first_calls > 0 and not second and second_calls == 0,
            f"first={first} first_calls={first_calls} second={second} "
            f"second_calls={second_calls}")

        # --- 2: an edited text answers anew ----------------------------------
        before = sq._record_covers_story(
            SAMPLE.replace("S-901", "S-921"), pathlib.Path("QR-921.md"),
            "s-921", "s-921")
        edited = SAMPLE.replace("S-901", "S-921").replace(
            "- **Story:** S-921", "- **Story:** S-922")
        after = sq._record_covers_story(
            edited, pathlib.Path("QR-921.md"), "s-921", "s-921")
        moved = sq._record_covers_story(
            edited, pathlib.Path("QR-921.md"), "s-922", "s-922")
        add(PROBE_NAMES[1], before and not after and moved,
            f"before={before} after_edit={after} new_story={moved}")

        # --- 3: filename part of the key -------------------------------------
        same_text = "# Quality Record: QR-930\n\nNo declaration here.\n"
        by_name_yes = sq._record_covers_story(
            same_text, pathlib.Path("S-931.md"), "s-931", "s-931")
        by_name_no = sq._record_covers_story(
            same_text, pathlib.Path("S-932.md"), "s-931", "s-931")
        add(PROBE_NAMES[2], by_name_yes and not by_name_no,
            f"same_text_different_file: yes={by_name_yes} no={by_name_no}")

        # --- 4: declaration covers, prose mention does not --------------------
        declared = sq._record_covers_story(
            SAMPLE, pathlib.Path("QR-901.md"), "s-901", "s-901")
        mentioned = sq._record_covers_story(
            SAMPLE, pathlib.Path("QR-901.md"), "s-902", "s-902")
        add(PROBE_NAMES[3], declared and not mentioned,
            f"declared={declared} mentioned={mentioned}")

        # --- 5: bare id covers the slug stem ----------------------------------
        bare = sq._record_covers_story(
            "# Quality Record: QR-940\n\n- **Story:** S-060\n",
            pathlib.Path("QR-940.md"), "s-060-slug", "s-060-scope-guard")
        add(PROBE_NAMES[4], bare, f"bare_id_covers_slug={bare}")

        # --- 6: stable and mutation-isolated --------------------------------
        public_one = sq._declared_story_names(SAMPLE)
        public_one.add("mutated-by-the-caller")
        public_two = sq._declared_story_names(SAMPLE)
        again = sq._record_covers_story(
            SAMPLE, pathlib.Path("QR-901.md"), "s-901", "s-901")
        add(PROBE_NAMES[5],
            "mutated-by-the-caller" not in public_two and again,
            f"public_fresh={'mutated-by-the-caller' not in public_two} "
            f"again={again}")

        # --- 7: frozen helper and memo hit -----------------------------------
        cover_names = getattr(sq, "_record_cover_names", None)
        if cover_names is None:
            add(PROBE_NAMES[6], False, "the tree has no _record_cover_names")
        else:
            probe_text = SAMPLE.replace("QR-990", "QR-950").replace(
                "S-901", "S-951")
            before_info = cover_names.cache_info()
            answer = cover_names(probe_text, "QR-950.md")
            again = cover_names(probe_text, "QR-950.md")
            after_info = cover_names.cache_info()
            p7_ok = (
                isinstance(answer, frozenset)
                and answer == again
                and after_info.hits - before_info.hits == 1
                and after_info.misses - before_info.misses == 1
                and "s-951" in answer
            )
            add(PROBE_NAMES[6], p7_ok,
                f"frozen={isinstance(answer, frozenset)} "
                f"hits+={after_info.hits - before_info.hits} "
                f"misses+={after_info.misses - before_info.misses}")

        # --- 8: live check assembles each record once ------------------------
        freshness.reset_cache()
        asks = {"n": 0, "pairs": set()}
        original_covers = guard._record_covers_story

        def counting_covers(text, path, story_key, story_stem):
            asks["n"] += 1
            asks["pairs"].add((text, path.name))
            return original_covers(text, path, story_key, story_stem)

        guard._record_covers_story = counting_covers
        try:
            cover_names = getattr(sq, "_record_cover_names", None)
            before_info = cover_names.cache_info() if cover_names else None
            rel_root = os.path.relpath(str(root), os.getcwd())
            result = guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None)
            after_info = cover_names.cache_info() if cover_names else None
        finally:
            guard._record_covers_story = original_covers
        if cover_names is None or before_info is None or after_info is None:
            add(PROBE_NAMES[7], False,
                f"decision={result.get('decision')} no _record_cover_names")
        else:
            misses = after_info.misses - before_info.misses
            hits = after_info.hits - before_info.hits
            ok = (
                result.get("decision") == "allow"
                and asks["n"] > len(asks["pairs"])
                and len(asks["pairs"]) > 0
                and misses == len(asks["pairs"])
                and hits >= asks["n"] - len(asks["pairs"])
            )
            add(PROBE_NAMES[7], ok,
                f"decision={result.get('decision')} asks={asks['n']} "
                f"distinct_pairs={len(asks['pairs'])} misses={misses} hits={hits}")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="record-cover-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="record-cover-base-")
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
    print(f"record_cover_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
