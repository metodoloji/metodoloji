#!/usr/bin/env python3
"""One record's freshness verdict is derived once per read operation (E-289).

    python3 scripts/bench/bench_annotation_once.py --samples docs/experiments/E-289/raw/samples.jsonl
    python3 scripts/bench/bench_annotation_once.py --broken   # rule-7 control

The commit/deploy freshness row asks `annotate_many` to WARM the batch with every
approved record's git ask (E-281), then reads each verdict through
`_record_freshness` → `annotate`, the one reader of the verdict. That second pass
re-derived the SAME answer: on this tree (2026-12-13) one row derived 522
annotations for 261 approved records — every verdict computed twice, once to warm
and once to read, 0.85s of derivation.

`annotate` now memoises its canonical form (no caller-supplied witness, no clock
override) inside the batch, exactly like the record walk, the id index and the
field parse. The batch contract is what licenses it: inside one read operation the
tree is frozen (`record_walk_cache` states the rule), and outside one every call
derives afresh. A caller asking a DIFFERENT question — `stored=` a posted witness,
`now=` a fixed clock — is never answered from the canonical entry.

The claim is the invariant, not a stopwatch: derivations per read operation equal
the number of DISTINCT keys. Wall time is reported, not claimed — one scan's
duration is too noisy to adjudicate (E-280).

Closed set — eight probes:

  1. one read operation derives each distinct key exactly once
  2. repeating the same key in one operation derives nothing new
  3. the memoised answer equals the derived answer, field by field
  4. `stored=` is a different question and is never answered from the memo
  5. `now=` is a different question and is never answered from the memo
  6. outside a batch every call derives (the tree may have moved)
  7. the next read operation derives again (the memo does not outlive the batch)
  8. `reset_cache` drops the memo (a test that counts derivations starts at zero)

The driver runs the tree's OWN freshness module against a throwaway project with
three records. `--broken` runs the same driver against `CONTROL_BASE`, whose
`annotate` has no memo: probes 1-2 fail there.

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
THRESHOLD = "annotation_once_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "1191638"

PROBE_NAMES = (
    "one read operation derives each distinct key exactly once",
    "repeating a key in one operation derives nothing new",
    "the memoised answer equals the derived answer, field by field",
    "`stored=` is a different question and is not answered from the memo",
    "`now=` is a different question and is not answered from the memo",
    "outside a batch every call derives",
    "the next read operation derives again",
    "reset_cache drops the memo",
)

#: The fields a caller reads; the memo must not move any of them.
FIELDS = ("verdict", "reason", "changed", "changed_count", "run_key", "anchor",
          "commit", "superseded_by")


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


def _build(root: pathlib.Path) -> pathlib.Path:
    """Three experiment records whose claim is dated to a committed record."""
    exp = root / "docs" / "experiments"
    exp.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    for did in ("E-001", "E-002", "E-003"):
        (exp / f"{did}.md").write_text(
            f"## Experiment: {did} — fixture\n"
            "- **Status:** completed\n"
            "- **Code Scope:** src/**\n"
            "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n",
            encoding="utf-8")
    env = {"GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "b@x.invalid",
           "GIT_COMMITTER_NAME": "bench", "GIT_COMMITTER_EMAIL": "b@x.invalid"}
    import os
    env = dict(os.environ, **env)
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "records"]):
        subprocess.run(["git", "-C", str(root), *args], check=True,
                       capture_output=True, stdin=subprocess.DEVNULL, env=env)
    return root


class _Derivations:
    """Count the DERIVATION — `classify`, which decides the verdict — for a block.

    Counting the derivation rather than a private helper is what lets the control
    falsify for the right reason: `classify` exists on both trees, so the pre-fix
    arm pays it once per annotate (memoryless) and the shipped arm pays it once
    per key. A helper absent from the control would score 0 and prove nothing.
    """

    def __init__(self, module):
        self.module = module
        self.original = getattr(module, "classify", None)
        self.available = self.original is not None
        self.n = 0

    def __enter__(self):
        if not self.available:
            return self
        original = self.original

        def wrapped(*a, **k):
            self.n += 1
            return original(*a, **k)

        self.module.classify = wrapped
        return self

    def __exit__(self, *exc):
        if self.available:
            self.module.classify = self.original
        return False


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="annotation-once-") as td:
        project = str(_build(pathlib.Path(td) / "project"))
        keys = ["E-001", "E-002", "E-003"]

        fr.reset_cache()
        with fr.batch(expect=len(keys)), _Derivations(fr) as d:
            warmed = fr.annotate_many(project, keys)
            read = {key: fr.annotate(project, key) for key in keys}
        add(PROBE_NAMES[0], d.n == len(keys),
            f"{d.n} derivation(s) for {len(keys)} distinct key(s)")

        fr.reset_cache()
        with fr.batch(expect=len(keys)), _Derivations(fr) as d:
            for _ in range(5):
                for key in keys:
                    fr.annotate(project, key)
        add(PROBE_NAMES[1], d.n == len(keys),
            f"{d.n} derivation(s) for 15 calls over {len(keys)} key(s)")

        fr.reset_cache()
        solo = {key: fr.annotate(project, key) for key in keys}
        same = all(all(read[key].get(f) == solo[key].get(f) for f in FIELDS)
                   for key in keys)
        add(PROBE_NAMES[2], same,
            "every field agrees" if same else "a field moved between passes")

        fr.reset_cache()
        with fr.batch(expect=len(keys)), _Derivations(fr) as d:
            fr.annotate(project, "E-001")
            fr.annotate(project, "E-001", stored={"commit": "0" * 40, "tree": "none"})
        add(PROBE_NAMES[3], d.n == 2,
            f"{d.n} derivation(s): a supplied witness must be derived, not reused")

        fr.reset_cache()
        with fr.batch(expect=len(keys)), _Derivations(fr) as d:
            fr.annotate(project, "E-001")
            fr.annotate(project, "E-001", now=0.0)
        add(PROBE_NAMES[4], d.n == 2,
            f"{d.n} derivation(s): a fixed clock must be derived, not reused")

        fr.reset_cache()
        with _Derivations(fr) as d:
            for _ in range(3):
                fr.annotate(project, "E-001")
        add(PROBE_NAMES[5], d.n == 3,
            f"{d.n} derivation(s) for 3 calls outside a batch")

        fr.reset_cache()
        with fr.batch(expect=len(keys)):
            fr.annotate(project, "E-001")
        with fr.batch(expect=len(keys)), _Derivations(fr) as d:
            fr.annotate(project, "E-001")
        add(PROBE_NAMES[6], d.n == 1,
            f"{d.n} derivation(s) in the next operation (the memo must not outlive it)")

        with fr.batch(expect=len(keys)):
            fr.annotate(project, "E-001")
            fr.reset_cache()
            with _Derivations(fr) as d:
                fr.annotate(project, "E-001")
        add(PROBE_NAMES[7], d.n == 1,
            f"{d.n} derivation(s) after reset_cache (a counter must start at zero)")
    return results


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
        temp = tempfile.mkdtemp(prefix="annotation-once-base-")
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
    print(f"annotation_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
