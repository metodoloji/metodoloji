#!/usr/bin/env python3
"""bench_chain_gate_story_batch — does the story gate read its chain in one batch?

    python3 scripts/bench/bench_chain_gate_story_batch.py --samples docs/experiments/E-312/raw/samples.jsonl
    python3 scripts/bench/bench_chain_gate_story_batch.py --broken   # rule-7 control

`chain-gate.py --stage story` asked `_validate_methodology_chain` and then
`_check_qr_approval` outside `freshness.batch()`. The record glob and chain
text caches (E-305, E-307) are batch-scoped, so the gate re-listed and re-stat'ed
the same records for one read-only validation. The two calls now run in one
frozen batch; `_reproduce_check` still runs after the batch closes.

Closed set — six probes:

  1. chain validation runs while a freshness batch is active
  2. QR approval runs while the same freshness batch is active
  3. duplicate SP and IR reads stat each record once in the gate
  4. the batch is closed when the gate returns
  5. a new gate call after an edited SP sees the change inside a new batch
  6. a failing chain still returns refusal code 1 and closes its batch

`--broken` runs the same probes against CONTROL_BASE c5b68cd, which calls both
without a batch: probes 1, 2, 3 and 5 fail there while behavior probes 4 and 6
pass on both arms.

The metric is `chain_gate_batch_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "chain_gate_batch_rate == 1.0"
CONTROL_BASE = "c5b68cd"

PROBE_NAMES = (
    "chain validation runs while a freshness batch is active",
    "QR approval runs while the same freshness batch is active",
    "duplicate SP and IR reads stat each record once in the gate",
    "the batch is closed when the gate returns",
    "a new gate call after an edited SP sees the change inside a new batch",
    "a failing chain still returns refusal code 1 and closes its batch",
)

STORY = """# Story: S-900 — fixture

- **Status:** review
- **Rigor Tier:** 3
- **Sprint:** SP-900

## Acceptance Criteria

- [AC-001] **Given** a shell **When** it builds **Then** it exits 0
  - Experiment: STRUCT-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: build
"""

METHODOLOGY_RECORD = """# Methodology Record: S-901

| Field | Value |
|---|---|
| Native Story | S-900 |
| Status | in-progress |
"""

DECLARATION = """# Structural Scope: STRUCT-001

- **Status:** declared
- **Justification:** Scaffold only: no path here asserts anything measurable.
- **Scope:** src/**
"""

SPRINT = """# Sprint Plan: SP-900

- **Readiness input:** IR-900

Story S-900
"""

IR = """# Implementation Readiness: IR-900

- **Research inputs:** E-900
"""

EXPERIMENT = """## Experiment: E-900 — fixture

- **Status:** completed
- **Decision:** APPROVED — fixture
"""


def _load(tree: pathlib.Path):
    for name in list(sys.modules):
        if (name in ("modules", "hooks")
                or name.startswith("modules.")
                or name.startswith("hooks.")):
            del sys.modules[name]
    root = str(tree)
    if root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)
    spec = importlib.util.spec_from_file_location(
        "chain_gate_under_test", tree / "hooks" / "scripts" / "chain-gate.py")
    chain_gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(chain_gate)
    from hooks.engine.modules import freshness, story_quality
    return chain_gate, freshness, story_quality


def _fixture() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="chain-gate-batch-"))
    dev = root / "docs" / "development"
    (dev / "stories").mkdir(parents=True)
    (dev / "structural").mkdir(parents=True)
    (root / "docs" / "experiments").mkdir(parents=True)
    (dev / "stories" / "S-900.md").write_text(STORY, encoding="utf-8")
    (dev / "stories" / "S-901.md").write_text(
        METHODOLOGY_RECORD, encoding="utf-8")
    (dev / "structural" / "STRUCT-001.md").write_text(
        DECLARATION, encoding="utf-8")
    (dev / "SP-900.md").write_text(SPRINT, encoding="utf-8")
    (dev / "IR-900.md").write_text(IR, encoding="utf-8")
    (root / "docs" / "experiments" / "E-900.md").write_text(
        EXPERIMENT, encoding="utf-8")
    return root


def _gate_with_counters(chain_gate, story_quality, freshness, root):
    events: list[tuple[str, bool]] = []
    stats: dict[str, int] = {}
    orig_validate = story_quality._validate_methodology_chain
    orig_approval = story_quality._check_qr_approval
    orig_stat = pathlib.Path.stat

    def validate(*args, **kwargs):
        events.append(("validate", freshness.record_walk_cache() is not None))
        return orig_validate(*args, **kwargs)

    def approval(*args, **kwargs):
        events.append(("approval", freshness.record_walk_cache() is not None))
        return orig_approval(*args, **kwargs)

    def stat(path, *args, **kwargs):
        name = str(path)
        if name.endswith(("SP-900.md", "IR-900.md")):
            stats[name] = stats.get(name, 0) + 1
        return orig_stat(path, *args, **kwargs)

    story_quality._validate_methodology_chain = validate
    story_quality._check_qr_approval = approval
    pathlib.Path.stat = stat
    try:
        chain_gate._SLUG = "S-900"
        rc = chain_gate._gate_story(root)
    finally:
        story_quality._validate_methodology_chain = orig_validate
        story_quality._check_qr_approval = orig_approval
        pathlib.Path.stat = orig_stat
    return rc, events, stats, freshness.record_walk_cache()


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    old_path = list(sys.path)
    root = _fixture()
    try:
        chain_gate, freshness, story_quality = _load(tree)
        rc, events, stats, after = _gate_with_counters(
            chain_gate, story_quality, freshness, root)
        by_stage = {stage: active for stage, active in events}
        add(PROBE_NAMES[0], rc == 0 and by_stage.get("validate") is True,
            f"rc={rc} validate_batch={by_stage.get('validate')}")
        add(PROBE_NAMES[1], rc == 0 and by_stage.get("approval") is True,
            f"rc={rc} approval_batch={by_stage.get('approval')}")
        sp = stats.get(str(root / "docs" / "development" / "SP-900.md"), 0)
        ir = stats.get(str(root / "docs" / "development" / "IR-900.md"), 0)
        add(PROBE_NAMES[2], rc == 0 and sp == 1 and ir == 1,
            f"sp_stats={sp} ir_stats={ir}")
        add(PROBE_NAMES[3], after is None,
            f"batch_cache_after={after!r}")

        # Probe 5: the next call opens a new batch and sees the edited SP.
        sp_path = root / "docs" / "development" / "SP-900.md"
        sp_path.write_text("# Sprint Plan: SP-900\n\nNo readiness input here.\n",
                           encoding="utf-8")
        freshness.reset_cache()
        rc_seen, events_seen, _, after_seen = _gate_with_counters(
            chain_gate, story_quality, freshness, root)
        add(PROBE_NAMES[4],
            rc_seen == 1 and after_seen is None
            and all(active for _, active in events_seen),
            f"rc={rc_seen} batch_after={after_seen!r} "
            f"events={events_seen}")

        # Probe 6: a failing chain still returns 1 and closes its batch.
        freshness.reset_cache()
        rc_bad, events_bad, _, after_bad = _gate_with_counters(
            chain_gate, story_quality, freshness, root)
        add(PROBE_NAMES[5],
            rc_bad == 1 and bool(events_bad) and after_bad is None,
            f"rc={rc_bad} events={events_bad} batch_after={after_bad!r}")
    except Exception as exc:
        while len(results) < len(PROBE_NAMES):
            results.append({"check": PROBE_NAMES[len(results)],
                            "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "product"})
    finally:
        sys.path[:] = old_path
        shutil.rmtree(root, ignore_errors=True)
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

    base_root = None
    try:
        if args.broken:
            base_root = _base_tree(pathlib.Path(
                tempfile.mkdtemp(prefix="chain-gate-batch-base-")))
            target = base_root
        else:
            target = ROOT
        results = _probes(target)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)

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
    print(f"chain_gate_batch_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
