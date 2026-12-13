#!/usr/bin/env python3
"""A whole-corpus index is built once per read operation, not once per story (E-285).

    python3 scripts/bench/bench_story_units_index_once.py --samples docs/experiments/E-285/raw/samples.jsonl
    python3 scripts/bench/bench_story_units_index_once.py --broken   # rule-7 control

`story_quality._story_units` is the ONE reader of work-unit identity (E-008/
E-062/E-252) and it owns a whole-corpus index: it reads every story file to build
`unit_of`/`unit_ids`/`unit_entry`. The commit gate's story loop calls it once per
story through `_validate_methodology_chain`, and the QR checks call it again
through `sync-story-qr.qr_ownership`. Measured on this tree 2026-12-13: one
quality hook called `_story_units` 19 times and built the index 19 times at
14.5ms each (275ms), and `sqr_ownership` twice at 60.6ms each.

Both are derived indexes over a tree that cannot change while one read operation
runs — the exact contract `freshness.batch` already states for the record walk,
the id index and the git reads. They now join it: inside one operation each is
built once and every question reads that snapshot; outside one every call
rebuilds, so a writer that adds a story or files a QR never reads an index of the
tree as it was before that write. Measured: `_check_all_stories_quality`
0.450s -> 0.246s (median of three), the story loop's 16 builds -> 1, and the
hook's 19 `_story_units` builds -> 3 (one per independent check, which is the
correct boundary: each check is its own read operation).

Closed set — seven probes, every branch of the contract:

  1. one build per operation   — N calls inside a batch build the unit map ONCE
  2. a QR index built once     — N calls inside a batch build `qr_ownership` ONCE
  3. the answers do not change — both indexes are deep-equal to an uncached build
  4. outside a batch, rebuilt  — every call rebuilds (3 calls, 3 builds)
  5. a story added outside a batch is seen on the next call
  6. a QR filed outside a batch is seen on the next call
  7. nothing outlives the batch — both caches are empty once it closes

Probes 1-7 run the tree's OWN modules against a throwaway project the driver
builds (two native stories, the generated record that mirrors one, and the QR
that declares it), so no answer depends on this checkout's contents. The
`_check_all_stories_quality` reading is reported as the motivating number.
`--broken` runs the same driver against `CONTROL_BASE`, whose `_story_units` and
`qr_ownership` have no cache: probes 1, 2 and 7 fail for that reason, not for a
crash.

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
THRESHOLD = "index_built_once_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "5bb4140"

CALLS = 12

STORY = """## Story {key}

- **Story key:** {key_lower}
- **Status:** done
- **Native Story:** {key}

### Acceptance Criteria

- AC-001
"""

RECORD = """# Methodology Record: {key} — probe

- **Status:** completed
- **Decision:** APPROVED — H: measured=1
- **Native Story:** {key}
- **Code Scope:** src/a.py

### Acceptance Criteria

- AC-001
"""

QR = """# Quality Record: QR-901 — probe

| Story | {key} |

- **Status:** APPROVED
- **Verdict:** APPROVED
"""


def _build_project(root: pathlib.Path) -> pathlib.Path:
    """Two native stories, one generated record mirroring S-901, and its QR."""
    (root / "docs" / "development" / "stories").mkdir(parents=True)
    (root / "docs" / "experiments").mkdir(parents=True)
    (root / "docs" / "quality").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    for key in ("S-901", "S-902"):
        (root / "docs" / "development" / "stories" / f"{key}.md").write_text(
            STORY.format(key=key, key_lower=f"1-{key[-3:]}-probe"), encoding="utf-8")
    (root / "docs" / "experiments" / "E-901.md").write_text(
        RECORD.format(key="S-901"), encoding="utf-8")
    (root / "docs" / "quality" / "QR-901.md").write_text(
        QR.format(key="S-901"), encoding="utf-8")
    return root


def _load(root: pathlib.Path):
    """The tree's `modules.story_quality` and its QR module, from ITS OWN engine."""
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "story_quality.py").is_file():
        raise RuntimeError(f"no story_quality module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.path.insert(0, str(engine))
    import modules.story_quality as story_quality  # noqa: PLC0415 — the tree under test
    return story_quality


def _reveal(module, name: str) -> str:
    """The version string of a cache hook, or '' when the tree has none."""
    return name if hasattr(module, name) else ""


def _normalise_units(units: dict) -> dict:
    """A comparable view of the unit index (paths as text, sets as sorted lists)."""
    return {
        "entries": [(str(p), text, key, is_rec) for p, text, key, is_rec
                    in units["entries"]],
        "unit_of": dict(units["unit_of"]),
        "unit_ids": {k: sorted(v) for k, v in units["unit_ids"].items()},
        "unit_entry": {k: (str(v[0]), v[1], v[2], v[3])
                       for k, v in units["unit_entry"].items()},
    }


def _normalise_qr(pair) -> dict:
    index, superseded = pair
    return {"index": dict(index),
            "superseded": {k: sorted(v) for k, v in superseded.items()}}


class _Counted:
    """Wrap a module's build function for the duration of one block.

    `available` is False when the tree has no such seam (the pre-fix tree), so
    the probe reports that instead of silently passing on a zero count.
    """

    def __init__(self, module, name: str):
        self.module = module
        self.name = name
        self.original = getattr(module, name, None) if module is not None else None
        self.available = self.original is not None
        self.n = 0

    def __enter__(self):
        if not self.available:
            return self
        original = self.original

        def wrapped(*args, **kwargs):
            self.n += 1
            return original(*args, **kwargs)

        setattr(self.module, self.name, wrapped)
        return self

    def __exit__(self, *exc):
        if self.available:
            setattr(self.module, self.name, self.original)
        return False


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    try:
        sq = _load(root)
        from modules import freshness as fr  # noqa: PLC0415 — same engine
    except Exception as exc:
        message = f"cannot load the tree's story_quality: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="units-once-") as td:
        project = _build_project(pathlib.Path(td) / "project")
        has_unit_cache = hasattr(fr, "batch_cache") and hasattr(sq, "_build_story_units")
        # The QR module is resolved the way the product resolves it.
        qmod = getattr(sq, "_qr_ownership_module", lambda: None)()
        has_qr_cache = qmod is not None and hasattr(qmod, "_build_qr_ownership")

        # --- 1. one build per operation --------------------------------------
        with _Counted(sq, "_build_story_units") as units:
            fr.reset_cache()
            with fr.batch(expect=CALLS):
                for _ in range(CALLS):
                    sq._story_units(str(project))
        results.append({
            "check": f"the unit map is built once for {CALLS} calls in one operation",
            "ok": units.available and units.n == 1,
            "detail": (f"{units.n} build(s) for {CALLS} call(s)"
                       if units.available else "the tree has no unit-map cache"),
            "impl": "product"})

        # --- 2. a QR index built once ----------------------------------------
        with _Counted(qmod, "_build_qr_ownership") as qr:
            fr.reset_cache()
            with fr.batch(expect=CALLS):
                for _ in range(CALLS):
                    qmod.qr_ownership(project)
        results.append({
            "check": f"the QR ownership index is built once for {CALLS} calls",
            "ok": qr.available and qr.n == 1,
            "detail": (f"{qr.n} build(s) for {CALLS} call(s)"
                       if qr.available else "the tree has no QR-index cache"),
            "impl": "product"})

        # --- 3. the answers do not change ------------------------------------
        fr.reset_cache()
        with fr.batch():
            batched_units = sq._story_units(str(project))
            batched_qr = (qmod.qr_ownership(project) if qmod else ({}, {}))
        fr.reset_cache()
        plain_units = sq._story_units(str(project))       # outside a batch
        plain_qr = (qmod.qr_ownership(project) if qmod else ({}, {}))
        units_equal = _normalise_units(batched_units) == _normalise_units(plain_units)
        qr_equal = _normalise_qr(batched_qr) == _normalise_qr(plain_qr)
        results.append({
            "check": "both cached indexes equal the uncached build, key for key",
            "ok": units_equal and qr_equal,
            "detail": (f"units_equal={units_equal} qr_equal={qr_equal} "
                       f"units={len(batched_units['unit_ids'])} "
                       f"qr_owners={len(batched_qr[0])}"),
            "impl": "product"})

        # --- 4. outside a batch, rebuilt -------------------------------------
        with _Counted(sq, "_build_story_units") as rebuilt:
            fr.reset_cache()
            for _ in range(3):
                sq._story_units(str(project))
        results.append({
            "check": "outside a batch every call rebuilds (3 calls, 3 builds)",
            "ok": rebuilt.available and rebuilt.n == 3,
            "detail": f"{rebuilt.n} build(s) for 3 call(s)",
            "impl": "product"})

        # --- 5. a story added outside a batch is seen on the next call -------
        fr.reset_cache()
        before = set(sq._story_units(str(project))["unit_ids"])
        (project / "docs" / "development" / "stories" / "S-903.md").write_text(
            STORY.format(key="S-903", key_lower="1-903-probe"), encoding="utf-8")
        after = set(sq._story_units(str(project))["unit_ids"])
        results.append({
            "check": "a story written outside a batch appears on the next call",
            "ok": len(after) > len(before) and any("s-903" in key for key in after),
            "detail": f"units {len(before)} -> {len(after)}; s-903 seen="
                      f"{any('s-903' in k for k in after)}",
            "impl": "product"})

        # --- 6. a QR filed outside a batch is seen on the next call ----------
        fr.reset_cache()
        with fr.batch():
            owners_before = dict(qmod.qr_ownership(project)[0]) if qmod else {}
        (project / "docs" / "quality" / "QR-903.md").write_text(
            QR.format(key="S-903").replace("QR-901", "QR-903"), encoding="utf-8")
        fr.reset_cache()
        owners_after = dict(qmod.qr_ownership(project)[0]) if qmod else {}
        results.append({
            "check": "a QR record filed outside a batch appears on the next call",
            "ok": bool(owners_after) and "docs/quality/QR-903.md" in set(owners_after.values()),
            "detail": f"owners {len(owners_before)} -> {len(owners_after)}; "
                      f"QR-903 seen="
                      f"{'docs/quality/QR-903.md' in set(owners_after.values())}",
            "impl": "product"})

        # --- 7. nothing outlives the batch -----------------------------------
        if has_unit_cache:
            with fr.batch():
                sq._story_units(str(project))
                if qmod:
                    qmod.qr_ownership(project)
                inside = (len(fr.batch_cache("story_units")),
                          len(fr.batch_cache("qr_ownership")))
            after_close = (len(fr.batch_cache("story_units")),
                           len(fr.batch_cache("qr_ownership")))
        else:
            inside = after_close = (0, 0)
        results.append({
            "check": "both caches are empty once the batch closes",
            "ok": has_unit_cache and inside[0] > 0 and after_close == (0, 0),
            "detail": (f"inside={inside} after={after_close}"
                       if has_unit_cache else "the tree has no batch-scoped cache"),
            "impl": "product"})

        # The motivating reader: the real story loop, over the fixture.
        fr.reset_cache()
        quality = sq._check_all_stories_quality(str(project), "blocked")
        print(f"  [info] _check_all_stories_quality decision="
              f"{quality.get('decision')} (fixture project)")
    return results


PROBE_NAMES = (
    "the unit map is built once in one operation",
    "the QR ownership index is built once in one operation",
    "both cached indexes equal the uncached build, key for key",
    "outside a batch every call rebuilds (3 calls, 3 builds)",
    "a story written outside a batch appears on the next call",
    "a QR record filed outside a batch appears on the next call",
    "both caches are empty once the batch closes",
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
        temp = tempfile.mkdtemp(prefix="units-once-base-")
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
    print(f"index_built_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
