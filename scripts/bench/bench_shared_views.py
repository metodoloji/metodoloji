#!/usr/bin/env python3
"""bench_shared_views — is one document parsed once per read, and are the record
homes walked once with the cheapest correct walker?

    python3 scripts/bench/bench_shared_views.py --samples docs/experiments/E-300/raw/samples.jsonl
    python3 scripts/bench/bench_shared_views.py --broken   # rule-7 control

The commit gate's story check derives several views of the SAME document text,
and asks each of them once per reader: `_parse_ac_metadata` four times per story
(metadata check, dangling STRUCT check, dangling Test check, method chain),
`story_status` three times, `story_rigor_tier` six times, and the record
coverage walk asks `_is_methodology_record` / `_first_heading` once per
(record, story) pair. On this tree that is 64 AC parses, 144 status reads, 288
tier reads and 396 record-title reads inside ONE story check, all over 16 story
files whose text does not change while the operation runs.

Measured on this tree (2026-12-15, fresh process per sample, cache cleared
between samples so each sample is one hook invocation): the check took a median
of 195ms before this change and 112ms after it.

The record homes are also walked with pathlib's `rglob("*.md")` — 39ms to list
386 markdown names, the single largest item in the read path. `os.scandir`
returns the entries with their type already read on Linux and walks the same set
in 27ms.

The contract of the sharing is the point, not the speed:

  * the answer is a pure function of the text, so the memo key is the text
    itself — an edited document is a different key;
  * mutable answers (the AC list and its dicts) are copied per caller: handing
    one memoised container to four readers would let the first reader's edit
    rewrite every later answer;
  * the walker yields the rglob SET exactly, including hidden entries, entries
    named `*.md` that are directories or broken links, and NOT following
    symlinked directories (rglob does not follow them either).

Closed set — ten probes:

  1. every view answers the same on a repeated ask
  2. each caller of the AC parse gets its own list and dicts
  3. four AC parses over one text cost one parse
  4. four status reads over one text cost one regex search
  5. four rigor-tier reads over one text cost one regex search
  6. four methodology-record reads over one text cost one title search
  7. an edited text answers with the edited view
  8. the walker matches rglob on a fixture with hidden, nested, `*.md`-named
     and symlinked entries
  9. the live record homes walk equals rglob's list, in the same order
 10. the live story corpus yields the same chain verdicts as CONTROL_BASE

`--broken` runs the same probes against CONTROL_BASE, which parses per ask and
walks with rglob: probes 3, 4, 5 and 6 fail there (it re-reads), while every
answer-shaped probe (1, 2, 7, 8, 9, 10) passes on both arms — the shape a repair
that changes only what WORK is done must have.

The metric is `shared_view_rate`.

Deterministic, offline, stdlib only.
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

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "shared_view_rate == 1.0"
CONTROL_BASE = "bd6ee09"

PROBE_NAMES = (
    "every view answers the same on a repeated ask",
    "each caller of the AC parse gets its own list and dicts",
    "four AC parses over one text cost one parse",
    "four status reads over one text cost one search",
    "four rigor-tier reads over one text cost one search",
    "four methodology-record reads over one text cost one search",
    "an edited text answers with the edited view",
    "the walker matches rglob on the odd fixture",
    "the live record homes walk equals rglob, in order",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

SAMPLE = """# Story 1.4: shared view fixture

- **Status:** review
- **Rigor Tier:** 2
- **Story key:** 1-4-shared-view

## Acceptance Criteria

[AC-001] An acceptance criterion
- **Experiment:** E-001
- **Type:** behavior
- **Measured:** true
- **Verify:** unit test
"""


class _CountingPattern:
    """A compiled-pattern stand-in that counts `.search` calls."""

    def __init__(self, pattern):
        self.pattern = pattern
        self.searches = 0

    def search(self, *args, **kwargs):
        self.searches += 1
        return self.pattern.search(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.pattern, name)


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "story_records.py").is_file():
        raise RuntimeError(f"no story_records module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.config as config  # noqa: PLC0415 — the tree under test
    import modules.guard as guard  # noqa: PLC0415
    import modules.state as state  # noqa: PLC0415
    import modules.story_quality as sq  # noqa: PLC0415
    import modules.story_records as sr  # noqa: PLC0415
    return {"config": config, "guard": guard, "state": state,
            "sq": sq, "sr": sr}


def _count_calls(module, attr, fn):
    """Run `fn()` counting calls to `module.attr`; return (answer, calls)."""
    original = getattr(module, attr)
    calls = {"n": 0}

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    setattr(module, attr, counting)
    try:
        answer = fn()
    finally:
        setattr(module, attr, original)
    return answer, calls["n"]


def _count_searches(module, attr, fn):
    """Run `fn()` counting `.search` calls on `module.attr`; return (answer, n)."""
    original = getattr(module, attr)
    wrapper = _CountingPattern(original)
    setattr(module, attr, wrapper)
    try:
        answer = fn()
    finally:
        setattr(module, attr, original)
    return answer, wrapper.searches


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
    root = pathlib.Path(tempfile.mkdtemp(prefix="shared-view-fixture-"))
    outside = pathlib.Path(tempfile.mkdtemp(prefix="shared-view-outside-"))
    docs = root / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("x", encoding="utf-8")
    (docs / "sub").mkdir()
    (docs / "sub" / "b.md").write_text("y", encoding="utf-8")
    (docs / "sub" / "notmd.txt").write_text("z", encoding="utf-8")
    (docs / ".hidden").mkdir()
    (docs / ".hidden" / "c.md").write_text("h", encoding="utf-8")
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

    config, guard, state, sq, sr = (mods["config"], mods["guard"], mods["state"],
                                    mods["sq"], mods["sr"])

    try:
        # --- 1: repeat-ask equality across every view ------------------------
        acs1 = sr._parse_ac_metadata(SAMPLE)
        acs2 = sr._parse_ac_metadata(SAMPLE)
        same = (acs1 == acs2
                and config.story_status(SAMPLE) == config.story_status(SAMPLE)
                and config.story_rigor_tier(SAMPLE) == config.story_rigor_tier(SAMPLE)
                and sq._first_heading(SAMPLE) == sq._first_heading(SAMPLE)
                and guard._is_methodology_record(SAMPLE)
                == guard._is_methodology_record(SAMPLE))
        add(PROBE_NAMES[0], same and bool(acs1),
            f"acs={len(acs1)} status={config.story_status(SAMPLE)!r} "
            f"tier={config.story_rigor_tier(SAMPLE)}")

        # --- 2: mutable AC answers are copied per caller ---------------------
        before = sr._parse_ac_metadata(SAMPLE)
        first = sr._parse_ac_metadata(SAMPLE)
        first.append({"id": "AC-999"})
        first[0]["id"] = "AC-MUTATED"
        after = sr._parse_ac_metadata(SAMPLE)
        leaked = ("AC-999" in [a["id"] for a in after]
                  or after[0]["id"] == "AC-MUTATED")
        add(PROBE_NAMES[1], not leaked and after == before,
            f"after mutating one answer: ids={[a['id'] for a in after]}")

        # --- 3..6: one parse/search per text, however many asks --------------
        # Two FRESH texts per probe, so neither measurement rides a warm memo:
        # the question is what ONE ask costs versus FOUR over the same text.
        one_text = SAMPLE.replace("AC-001", "AC-101")
        four_text = SAMPLE.replace("AC-001", "AC-102")
        _, one = _count_calls(sr, "_section_body",
                              lambda: sr._parse_ac_metadata(one_text))
        _, four = _count_calls(sr, "_section_body",
                               lambda: [sr._parse_ac_metadata(four_text)
                                        for _ in range(4)])
        add(PROBE_NAMES[2], four == one,
            f"1 ask runs {one} section read(s), 4 asks run {four}")

        one_text = SAMPLE.replace("**Status:** review", "**Status:** blocked")
        four_text = SAMPLE.replace("**Status:** review", "**Status:** ready-for-dev")
        _, one = _count_searches(config, "_FIELD_STATUS_RE",
                                 lambda: config.story_status(one_text))
        _, four = _count_searches(config, "_FIELD_STATUS_RE",
                                  lambda: [config.story_status(four_text)
                                           for _ in range(4)])
        add(PROBE_NAMES[3], four == one,
            f"1 ask runs {one} status search(es), 4 asks run {four}")

        one_text = SAMPLE.replace("**Rigor Tier:** 2", "**Rigor Tier:** 3")
        four_text = SAMPLE.replace("**Rigor Tier:** 2", "**Rigor Tier:** 1")
        _, one = _count_searches(config, "_RIGOR_TIER_RE",
                                 lambda: config.story_rigor_tier(one_text))
        _, four = _count_searches(config, "_RIGOR_TIER_RE",
                                  lambda: [config.story_rigor_tier(four_text)
                                           for _ in range(4)])
        add(PROBE_NAMES[4], four == one,
            f"1 ask runs {one} rigor search(es), 4 asks run {four}")

        one_text = SAMPLE + "\n<!-- one -->\n"
        four_text = SAMPLE + "\n<!-- four -->\n"
        _, one = _count_searches(guard, "_RECORD_TITLE_RE",
                                 lambda: guard._is_methodology_record(one_text))
        _, four = _count_searches(guard, "_RECORD_TITLE_RE",
                                  lambda: [guard._is_methodology_record(four_text)
                                           for _ in range(4)])
        add(PROBE_NAMES[5], four == one,
            f"1 ask runs {one} title search(es), 4 asks run {four}")

        # --- 7: edited text is a new key -------------------------------------
        edited = (SAMPLE.replace("- **Status:** review", "- **Status:** done")
                  .replace("- **Rigor Tier:** 2", "- **Rigor Tier:** 1")
                  .replace("[AC-001]", "[AC-002]"))
        add(PROBE_NAMES[6],
            config.story_status(edited) == "done"
            and config.story_rigor_tier(edited) == 1
            and [a["id"] for a in sr._parse_ac_metadata(edited)] == ["AC-002"],
            f"status={config.story_status(edited)!r} "
            f"tier={config.story_rigor_tier(edited)} "
            f"ids={[a['id'] for a in sr._parse_ac_metadata(edited)]}")

        # --- 8: walker parity on the odd fixture ------------------------------
        fixture, outside = _odd_fixture()
        try:
            oracle = sorted(p for rel in ("docs", "missing-root", "empty-root")
                            for p in (fixture / rel).rglob("*.md"))
            mine = state._md_files(fixture, ("docs", "missing-root", "empty-root"),
                                   cache=None)
            rel_oracle = [str(p.relative_to(fixture)) for p in oracle]
            rel_mine = [str(p.relative_to(fixture)) for p in mine]
            add(PROBE_NAMES[7], oracle == mine,
                f"rglob={rel_oracle} walker={rel_mine}")
        finally:
            shutil.rmtree(fixture, ignore_errors=True)
            shutil.rmtree(outside, ignore_errors=True)

        # --- 9: live record homes walk equals rglob, in order -----------------
        roots = state.RECORD_SCAN_ROOTS
        live_oracle = sorted(p for rel in roots
                             for p in (pathlib.Path(root) / rel).rglob("*.md"))
        live_mine = state._md_files(pathlib.Path(root), roots, cache=None)
        add(PROBE_NAMES[8], live_oracle == live_mine,
            f"rglob={len(live_oracle)} files, walker={len(live_mine)} files, "
            f"same order={live_oracle == live_mine}")
    except Exception as exc:
        for name in PROBE_NAMES:
            if not any(r["check"] == name for r in results):
                results.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "product"})

    # --- 10: live story corpus verdicts against the control's ----------------
    control_verdicts = _CONTROL_VERDICTS.get("value")
    try:
        mine = _verdicts(sq, pathlib.Path(root))
    except Exception as exc:
        mine = {}
        add(PROBE_NAMES[9], False, f"live verdicts failed: {type(exc).__name__}: {exc}")
    else:
        if control_verdicts is None:
            add(PROBE_NAMES[9], False, "the control tree could not be measured")
        else:
            diffs = sorted(name for name in set(mine) | set(control_verdicts)
                           if mine.get(name) != control_verdicts.get(name))
            add(PROBE_NAMES[9], bool(mine) and not diffs,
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="shared-base-")))
        base_mods = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_mods["sq"], base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="shared-view-base-")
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
    print(f"shared_view_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
