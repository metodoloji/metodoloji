#!/usr/bin/env python3
"""bench_names_once — is each name set parsed once, and is the unit index
keyed by the tree rather than by how the root was spelled?

    python3 scripts/bench/bench_names_once.py --samples docs/experiments/E-302/raw/samples.jsonl
    python3 scripts/bench/bench_names_once.py --broken   # rule-7 control

Two derived views of the same read operation were still rebuilt per ask on this
tree (2026-12-15):

* `_names_in` extracts the story keys and `.md` stems from a bare heading or
  filename. It ran two regex scans on every call, and one commit-gate story
  check calls it 336 times over 90 distinct strings — the same heading and the
  same record filename once per (story, record) pair. The scan is now memoised
  on the text itself, and every caller gets its own set (the copy rule E-297).

* `_story_units` caches its whole-corpus index per batch keyed by `str(root)`.
  The check asks with the root it was given (`"."` from a direct caller) and
  the chain validator asks with `os.path.abspath(root)`, so one frozen read
  operation built the same 16-entry map twice (2 builds -> 1). The key is now
  `os.path.abspath(str(root))`: a spelling names the tree, not a different one.

Closed set — nine probes:

  1. `_names_in` repeated asks answer the same
  2. each caller gets a fresh set (mutating one answer does not leak)
  3. four asks over a fresh text run the key regex once (1 ask = 4 asks)
  4. four asks over a fresh text run the path regex once
  5. an edited text answers with the edited names
  6. one batch over a tree builds the unit map once for its absolute and
     relative spellings
  7. outside a batch every unit-map call still rebuilds (no stale snapshot)
  8. the live story check on a relative root builds the unit map once
  9. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which scans `_names_in`
per ask and keys `_story_units` on the raw string: probes 3, 4, 6 and 8 fail
there (4 vs 1 regex scans, 2 vs 1 builds), while the answer-shaped probes
(1, 2, 5, 7, 9) pass on both arms.

The metric is `name_index_rate`.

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
THRESHOLD = "name_index_rate == 1.0"
CONTROL_BASE = "fa424dd"

PROBE_NAMES = (
    "_names_in repeated asks answer the same",
    "each caller gets a fresh set",
    "four asks over one fresh text run the key regex once",
    "four asks over one fresh text run the path regex once",
    "an edited text answers with the edited names",
    "one batch builds the unit map once for both root spellings",
    "outside a batch every unit-map call rebuilds",
    "the live story check on a relative root builds units once",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

SAMPLE = """# Quality Record: QR-900 — fixture

| Story | S-901 |
| Story | S-902-title |

Path mention docs/quality/QR-901.md and docs/development/stories/S-903.md
"""


class _CountingPattern:
    """A compiled-pattern stand-in that counts `.findall` calls."""

    def __init__(self, pattern):
        self.pattern = pattern
        self.calls = 0

    def findall(self, *args, **kwargs):
        self.calls += 1
        return self.pattern.findall(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.pattern, name)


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


def _count_findall(guard_mod, attr, fn):
    original = getattr(guard_mod, attr)
    wrapper = _CountingPattern(original)
    setattr(guard_mod, attr, wrapper)
    try:
        answer = fn()
    finally:
        setattr(guard_mod, attr, original)
    return answer, wrapper.calls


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


def _unit_fixture() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="names-unit-fixture-"))
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (root / "docs" / "experiments").mkdir()
    for key, slug in (("S-901", "1-901-alpha"), ("S-902", "1-902-beta")):
        (stories / f"{key}.md").write_text(
            f"# Story {key}\n\n- **Story key:** {slug}\n- **Status:** done\n",
            encoding="utf-8")
    return root


def _count_builds(sq, fn):
    original = sq._build_story_units
    calls = {"n": 0}

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    sq._build_story_units = counting
    try:
        answer = fn()
    finally:
        sq._build_story_units = original
    return answer, calls["n"]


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
        # --- 1: repeated asks agree ------------------------------------------
        first = sq._names_in(SAMPLE)
        second = sq._names_in(SAMPLE)
        add(PROBE_NAMES[0],
            first == second and "s-901" in first and "qr-901" in first,
            f"names={sorted(first)}")

        # --- 2: each caller gets its own set ---------------------------------
        before = sq._names_in(SAMPLE)
        mine = sq._names_in(SAMPLE)
        mine.add("mutated-by-caller")
        after = sq._names_in(SAMPLE)
        add(PROBE_NAMES[1],
            "mutated-by-caller" not in after and after == before,
            f"after mutation: {sorted(after)}")

        # --- 3: four asks run the key regex once (fresh texts) --------------
        one_text = SAMPLE.replace("S-901", "S-951")
        four_text = SAMPLE.replace("S-901", "S-952")
        _, one = _count_findall(guard, "_DECLARED_KEY_RE",
                                lambda: sq._names_in(one_text))
        _, four = _count_findall(guard, "_DECLARED_KEY_RE",
                                 lambda: [sq._names_in(four_text)
                                          for _ in range(4)])
        add(PROBE_NAMES[2], four == one,
            f"1 ask runs {one} key scan(s), 4 asks run {four}")

        # --- 4: four asks run the path regex once (fresh texts) -------------
        one_text = SAMPLE.replace("QR-901", "QR-961")
        four_text = SAMPLE.replace("QR-901", "QR-962")
        _, one = _count_findall(guard, "_DECLARED_PATH_RE",
                                lambda: sq._names_in(one_text))
        _, four = _count_findall(guard, "_DECLARED_PATH_RE",
                                 lambda: [sq._names_in(four_text)
                                          for _ in range(4)])
        add(PROBE_NAMES[3], four == one,
            f"1 ask runs {one} path scan(s), 4 asks run {four}")

        # --- 5: edited text is a new key -------------------------------------
        edited = SAMPLE.replace("S-901", "S-999").replace("QR-901", "QR-999")
        names = sq._names_in(edited)
        add(PROBE_NAMES[4],
            "s-999" in names and "qr-999" in names
            and "s-901" not in names and "qr-901" not in names,
            f"edited names={sorted(names)}")

        # --- 6: one batch, two spellings, one build --------------------------
        fixture = _unit_fixture()
        try:
            freshness.reset_cache()
            rel = os.path.relpath(str(fixture), os.getcwd())

            def two_spellings():
                with freshness.batch():
                    return (sq._story_units(str(fixture)),
                            sq._story_units(rel))

            (first_units, second_units), builds = _count_builds(
                sq, two_spellings)
            add(PROBE_NAMES[5],
                builds == 1 and first_units is second_units
                and bool(first_units["entries"]),
                f"builds={builds} same object={first_units is second_units} "
                f"entries={len(first_units['entries'])}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 7: outside a batch every call rebuilds --------------------------
        fixture = _unit_fixture()
        try:
            freshness.reset_cache()
            _, builds = _count_builds(
                sq, lambda: (sq._story_units(str(fixture)),
                             sq._story_units(str(fixture))))
            add(PROBE_NAMES[6], builds == 2,
                f"2 calls outside a batch built {builds} time(s)")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)

        # --- 8: the live story check on a relative root builds once ----------
        freshness.reset_cache()
        rel_root = os.path.relpath(str(root), os.getcwd())
        result, builds = _count_builds(
            sq,
            lambda: guard._check_all_stories_quality(
                rel_root, "probe blocked", changed_paths=None))
        add(PROBE_NAMES[7],
            builds == 1 and result.get("decision") == "allow",
            f"decision={result.get('decision')} builds={builds} root={rel_root}")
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="names-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="names-base-")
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
    print(f"name_index_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
