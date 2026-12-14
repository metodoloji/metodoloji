#!/usr/bin/env python3
"""bench_anchor_once — is a claim's anchor derived once per read operation?

    python3 scripts/bench/bench_anchor_once.py --samples docs/experiments/E-292/raw/samples.jsonl
    python3 scripts/bench/bench_anchor_once.py --broken   # rule-7 control

A freshness row asks one claim two questions and derives the same answer twice:

  * `_ask_for` derives the claim's anchor to NAME the git question the prefetch
    will put to git ("which commits moved since this record's last touch?");
  * `_annotate` derives it again to DECIDE the verdict.

Both legitimately call `derived_witness`, the owner of what dates a claim
(E-160) — sharing its answer does not make either a second reader. But the
answer is a pure function of a tree the batch already freezes (E-282), so the
row paid for it twice: 528 derivations for 264 claims, each deriving a record's
last touch, its scope and that scope's digest. `record_scope` was asked 792
times for the same 264 claims and `read_fields` parsed 1,320 times.

Measured on this tree (2026-12-14), one row of 285 claims:

    last-touch reads         570 -> 285   (once per claim)
    scope digests            570 -> 285
    record parses          1,425 -> 570   (the anchor and the supersede marker)

The guard's own commit row (264 claims) reads the same way: 528 -> 264
derivations, 1,320 -> 528 parses, 1,888 -> 832 record-path lookups.

Wall time did NOT move: 965ms (old) vs 983ms (new) median over three interleaved
runs of the guard row. That is stated, not claimed (E-280) — the row is ~460ms of
`git` in a prefetch pool, and the ~150ms of CPU the memo removes is already
hidden behind those waits. What the claim measures is the work, not the clock.

Nothing may outlive its operation: outside a batch every ask derives afresh (the
tree may have moved), and the batch closes onto empty caches. The memo is only
sound because writers do not hold a batch — the same contract `read_fields`
states and every cache in this module follows.

Closed set — eight probes:

  1. one row derives each claim's anchor exactly once
  2. one row digests each anchored claim's scope exactly once
  3. inside one batch, asking the same claim twice derives once
  4. one row parses each record at most twice (anchor + supersede marker)
  5. outside a batch, two asks derive twice — nothing is remembered
  6. the memo does not outlive its batch
  7. one batch asking N distinct claims derives N anchors — no cross-claim sharing
  8. every verdict inside a batch equals the verdict computed outside one

`--broken` runs the same probes against CONTROL_BASE, whose row derives twice
per claim: probes 1, 2, 3 and 7 fail there.

The metric is `anchor_once_rate`. `_rate` is stripped once by the gate's stem
vocabulary, so `anchor_once` survives unchanged (`literal_scope_rate` did not:
`_scope` is in that vocabulary and it was stripped twice — E-290).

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
THRESHOLD = "anchor_once_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "2d27fc1"

PROBE_NAMES = (
    "one row derives each claim's anchor exactly once",
    "one row digests each anchored claim's scope exactly once",
    "inside one batch, asking the same claim twice derives once",
    "one row parses each record at most twice",
    "outside a batch, two asks derive twice",
    "the memo does not outlive its batch",
    "one batch asking N distinct claims derives N anchors",
    "every verdict inside a batch equals the verdict outside one",
)


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


class _Counter:
    """Count calls to named freshness functions without changing their answers."""

    def __init__(self, fr, names):
        self.saved = {}
        self.counts = {name: 0 for name in names}
        for name in names:
            fn = getattr(fr, name, None)
            if fn is None:
                continue
            self.saved[name] = fn
            setattr(fr, name, self._wrap(fn, name))

    def _wrap(self, fn, name):
        def inner(*args, **kwargs):
            self.counts[name] += 1
            return fn(*args, **kwargs)
        return inner

    def restore(self):
        for name, fn in self.saved.items():
            setattr(sys.modules["modules.freshness"], name, fn)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.restore()
        return False


def _claims(fr, root: pathlib.Path) -> list[str]:
    return sorted(p.stem for p in (root / "docs" / "experiments").glob("E-*.md"))


def _row(fr, root: pathlib.Path, keys) -> dict:
    """The row as the guard runs it: `annotate_many` inside one read operation.

    `annotate` alone never asks the prefetch question, so a bench that called it
    key-by-key would measure one derivation per claim and see nothing to repair:
    the double derivation exists only because the row BOTH names the git question
    (`_ask_for`) and decides the verdict (`_annotate`).
    """
    with fr.batch(expect=len(keys) * 2):
        return fr.annotate_many(str(root), keys)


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

    keys = _claims(fr, root)
    if not keys:
        keys = ["E-900"]  # a tree with no records still exercises the rule

    def counted(names, fn):
        with _Counter(fr, names) as counter:
            answer = fn()
        return counter.counts, answer

    # 1 and 2 — one derivation per claim, measured on the row itself.
    #
    # A claim with no commit behind it stays unanchored: the record this bench
    # ships with is not in the history until it is committed, so `derived_witness`
    # honestly returns None for it and there is no scope to digest. The
    # expectation is therefore derived — how many claims the tree actually
    # anchors — not assumed to equal the record count.
    anchored = [key for key in keys if fr.derived_witness(str(root), key)]
    fr.reset_cache()
    counts, _answers = counted(("_last_touch_map", "scope_digest", "read_fields"),
                               lambda: _row(fr, root, keys))
    # One derivation per claim reaches the last-touch map and the scope digest
    # once. The map itself is memoised per directory, so this counts what the
    # DERIVATION asks, not how often git runs.
    add(PROBE_NAMES[0],
        counts.get("_last_touch_map", 0) == len(keys),
        f"{counts.get('_last_touch_map', 0)} last-touch read(s) for {len(keys)} claim(s)")
    add(PROBE_NAMES[1],
        counts.get("scope_digest", 0) == len(anchored),
        f"{counts.get('scope_digest', 0)} scope digest(s) for {len(anchored)} "
        f"anchored claim(s) of {len(keys)}")

    # 4 — parses per record, on the same row.
    parse_counts = counts
    per = parse_counts.get("read_fields", 0) / max(1, len(keys))
    add(PROBE_NAMES[3], per <= 2.0,
        f"{parse_counts.get('read_fields', 0)} parse(s) for {len(keys)} claim(s) "
        f"= {per:.2f} per claim")

    # 3 — the same claim twice inside one batch.
    fr.reset_cache()
    one = [keys[0]]
    counts, _ = counted(("scope_digest",), lambda: _row(fr, root, one + one))
    add(PROBE_NAMES[2], counts.get("scope_digest", 0) == 1,
        f"{counts.get('scope_digest', 0)} derivation(s) for the same claim asked twice")

    # 5 — outside a batch nothing is remembered.
    fr.reset_cache()
    counts, _ = counted(("scope_digest",),
                        lambda: (fr.annotate(str(root), keys[0]),
                                 fr.annotate(str(root), keys[0])))
    add(PROBE_NAMES[4], counts.get("scope_digest", 0) == 2,
        f"{counts.get('scope_digest', 0)} derivation(s) outside a batch (expected 2)")

    # 6 — the memo does not outlive its batch.
    fr.reset_cache()
    def inside_then_outside():
        _row(fr, root, [keys[0]])
        return fr.annotate(str(root), keys[0])
    counts, _ = counted(("scope_digest",), inside_then_outside)
    add(PROBE_NAMES[5], counts.get("scope_digest", 0) == 2,
        f"{counts.get('scope_digest', 0)} derivation(s): one inside the batch, one after it")

    # 7 — distinct claims do not share one answer.
    pick = keys[:3] if len(keys) >= 3 else keys
    fr.reset_cache()
    counts, _ = counted(("scope_digest",), lambda: _row(fr, root, pick))
    add(PROBE_NAMES[6], counts.get("scope_digest", 0) == len(pick),
        f"{counts.get('scope_digest', 0)} derivation(s) for {len(pick)} distinct claim(s)")

    # 8 — parity: one batch's verdicts are the verdicts computed without one.
    fr.reset_cache()
    batched = _row(fr, root, keys)
    fr.reset_cache()
    alone = [fr.annotate(str(root), key) for key in keys]
    diffs = [k for k, alone_answer in zip(keys, alone) if batched.get(k) != alone_answer]
    add(PROBE_NAMES[7], not diffs,
        f"{len(keys)} claim(s), {len(diffs)} verdict difference(s)"
        + (f"; first {diffs[0]}" if diffs else ""))
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """CONTROL_BASE's code in a tree with resolvable history.

    `git archive` carries no `.git`, and every probe here is about a claim being
    DATED to a commit: without history `derived_witness` returns None for every
    claim, nothing is derived, and the control would "fail" its probes for the
    wrong reason (measured: 0 derivations where the old row makes 2 per claim).
    So the archive is committed once — the commit identity is irrelevant to a
    count, only that one exists.
    """
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    for args in (["init", "-q"],
                 ["add", "-A"],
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

    temp = None
    if args.broken:
        temp = tempfile.mkdtemp(prefix="anchor-once-base-")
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
    print(f"anchor_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
