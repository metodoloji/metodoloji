#!/usr/bin/env python3
"""bench_cited_once — is a cited experiment record read once per operation?

    python3 scripts/bench/bench_cited_once.py --samples docs/experiments/E-301/raw/samples.jsonl
    python3 scripts/bench/bench_cited_once.py --broken   # rule-7 control

`_cited_experiment_problem` answers "can this record back an acceptance
criterion?" for every AC reference in every story. The commit gate asks it 73
times over 16 distinct experiment files on this tree, and each ask used to call
`path.read_text` again and run its two field searches again — 73 reads where 16
files exist. The chain reader beside it already owns a cached read of these
files (`_chain_text`, keyed by path + mtime_ns + size); the experiment
provenance reader did not use it.

The two field searches are pure in the text and now sit behind a memo keyed by
the whole text (`_inert_experiment_label`), so the verdict for a record is
derived once per text and a changed record is a different text (or a new
mtime/size for the cached read).

Measured work, not clock (E-280): on this tree one story check reads 73
experiment files over 16 distinct files before, and 16 reads (one per file)
after; the field searches drop from 146 to 32. Clock timing is noise-dominated
at this size (~102ms vs ~105ms median over 15 fresh-cache samples), so the bench
counts WORK: file reads and regex searches.

Closed set — eight probes:

  1. an active record answers "" and repeated asks agree
  2. four asks over one active record read the file once
  3. four asks over one active record run the field searches once
  4. a withdrawn Status reads as "withdrawn"
  5. a rejected Decision reads as "rejected" even with a benign Status
  6. a refused Decision reads as "refused"
  7. an edited record answers with its NEW verdict (the read follows mtime/size)
  8. the live corpus: every story verdict equals CONTROL_BASE's

`--broken` runs the same probes against CONTROL_BASE, which reads and searches
per ask: probes 2 and 3 fail there (1 vs 4 reads / 1 vs 4 searches), while the
answer-shaped probes (1, 4-8) pass on both arms — the correct shape for a repair
that changes only what WORK is done.

The metric is `cited_once_rate`.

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
THRESHOLD = "cited_once_rate == 1.0"
CONTROL_BASE = "47f6fb0"

PROBE_NAMES = (
    "an active record answers empty and repeated asks agree",
    "four asks over one active record read the file once",
    "four asks over one active record run the field searches once",
    "a withdrawn Status reads as withdrawn",
    "a rejected Decision reads as rejected even with a benign Status",
    "a refused Decision reads as refused",
    "an edited record answers with its new verdict",
    "the live story corpus matches CONTROL_BASE's verdicts",
)

ACTIVE = """## Experiment: E-910 — fixture

- **Status:** completed
- **Decision:** APPROVED — H-910: measured=1.0
"""

WITHDRAWN = """## Experiment: E-911 — fixture

- **Status:** withdrawn — measured, but not falsifiable at the budget
- **Decision:** APPROVED — H-911: measured=1.0
"""

REJECTED = """## Experiment: E-912 — fixture

- **Status:** completed
- **Decision:** REJECTED — threshold not cleared
"""

REFUSED = """## Experiment: E-913 — fixture

- **Status:** completed
- **Decision:** REFUSED — no budget for a second run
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
    import modules.guard as guard  # noqa: PLC0415 — the tree under test
    import modules.story_quality as sq  # noqa: PLC0415
    return guard, sq


def _fixture(root: pathlib.Path, records: dict[str, str]) -> pathlib.Path:
    exp = root / "docs" / "experiments"
    exp.mkdir(parents=True, exist_ok=True)
    for rid, text in records.items():
        (exp / f"{rid}.md").write_text(text, encoding="utf-8")
    return root


def _read_calls(guard_mod, fn):
    """Run `fn()` counting `Path.read_text` calls under the fixture's docs."""
    original = pathlib.Path.read_text
    calls = {"n": 0}

    def counting(self, *args, **kwargs):
        if "docs" in str(self) or "experiments" in str(self):
            calls["n"] += 1
        return original(self, *args, **kwargs)

    pathlib.Path.read_text = counting
    try:
        answer = fn()
    finally:
        pathlib.Path.read_text = original
    return answer, calls["n"]


def _search_calls(guard_mod, fn):
    """Run `fn()` counting `re.search` calls made through the guard module."""
    import re as _real_re

    original = guard_mod.re
    calls = {"n": 0}

    class _Proxy:
        def __getattr__(self, name):
            return getattr(original, name)

        def search(self, *args, **kwargs):
            calls["n"] += 1
            return original.search(*args, **kwargs)

    guard_mod.re = _Proxy()
    try:
        answer = fn()
    finally:
        guard_mod.re = original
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


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        guard, sq = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's modules: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    base = pathlib.Path(tempfile.mkdtemp(prefix="cited-once-"))
    try:
        _fixture(base, {"E-910": ACTIVE, "E-911": WITHDRAWN,
                        "E-912": REJECTED, "E-913": REFUSED,
                        "E-920": ACTIVE.replace("E-910", "E-920"),
                        "E-922": ACTIVE.replace("E-910", "E-922"),
                        "E-921": ACTIVE.replace("E-910", "E-921"),
                        "E-923": ACTIVE.replace("E-910", "E-923")})
        spot = str(base)

        # --- 1: active record, repeated answers agree ------------------------
        first = guard._cited_experiment_problem("E-910", spot)
        second = guard._cited_experiment_problem("E-910", spot)
        add(PROBE_NAMES[0], first == second == "",
            f"answers={first!r}/{second!r}")

        # --- 2: four asks read the file once (a fresh record per measurement) -
        _, one = _read_calls(guard, lambda: guard._cited_experiment_problem("E-920", spot))
        _, four = _read_calls(
            guard,
            lambda: [guard._cited_experiment_problem("E-922", spot) for _ in range(4)])
        add(PROBE_NAMES[1], four == one,
            f"1 ask reads the file {one} time(s), 4 asks read it {four}")

        # --- 3: four asks run the field searches once ------------------------
        _, one = _search_calls(guard, lambda: guard._cited_experiment_problem("E-921", spot))
        _, four = _search_calls(
            guard,
            lambda: [guard._cited_experiment_problem("E-923", spot) for _ in range(4)])
        add(PROBE_NAMES[2], four == one,
            f"1 ask runs {one} search(es), 4 asks run {four}")

        # --- 4..6: the three inert verdicts ----------------------------------
        withdrawn = guard._cited_experiment_problem("E-911", spot)
        add(PROBE_NAMES[3], "withdrawn" in withdrawn, f"answer={withdrawn[:110]!r}")
        rejected = guard._cited_experiment_problem("E-912", spot)
        add(PROBE_NAMES[4], "rejected" in rejected, f"answer={rejected[:110]!r}")
        refused = guard._cited_experiment_problem("E-913", spot)
        add(PROBE_NAMES[5], "refused" in refused, f"answer={refused[:110]!r}")

        # --- 7: an edited record answers with its new verdict ----------------
        # Write a same-length edit and move mtime_ns forward, so the cached read
        # (keyed by path + mtime_ns + size) sees a changed file on any filesystem.
        edited = base / "docs" / "experiments" / "E-910.md"
        before = guard._cited_experiment_problem("E-910", spot)
        new_text = ACTIVE.replace("- **Decision:** APPROVED",
                                  "- **Decision:** REJECTED")
        assert len(new_text) == len(ACTIVE), "fixture edit must keep the size equal"
        edited.write_text(new_text, encoding="utf-8")
        st = edited.stat()
        os.utime(edited, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        after = guard._cited_experiment_problem("E-910", spot)
        add(PROBE_NAMES[6],
            before == "" and "rejected" in after,
            f"before={before!r} after={after[:110]!r}")
    except Exception as exc:
        for name in PROBE_NAMES[:-1]:
            if not any(r["check"] == name for r in results):
                results.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "product"})
    finally:
        shutil.rmtree(base, ignore_errors=True)

    # --- 8: live corpus verdicts against the control's -----------------------
    control_verdicts = _CONTROL_VERDICTS.get("value")
    try:
        mine = _verdicts(sq, pathlib.Path(root))
    except Exception as exc:
        add(PROBE_NAMES[7], False, f"live verdicts failed: {type(exc).__name__}: {exc}")
    else:
        if control_verdicts is None:
            add(PROBE_NAMES[7], False, "the control tree could not be measured")
        else:
            diffs = sorted(name for name in set(mine) | set(control_verdicts)
                           if mine.get(name) != control_verdicts.get(name))
            add(PROBE_NAMES[7], bool(mine) and not diffs,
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
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="cited-base-")))
        base_guard, base_sq = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_sq, base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="cited-once-base-")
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
    print(f"cited_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
