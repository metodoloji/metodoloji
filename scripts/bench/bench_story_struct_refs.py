#!/usr/bin/env python3
"""bench_story_struct_refs — do STRUCT refs and comment frontmatter reach the gate?

    python3 scripts/bench/bench_story_struct_refs.py --samples docs/experiments/E-309/raw/samples.jsonl
    python3 scripts/bench/bench_story_struct_refs.py --broken   # rule-7 control

Probes:
  1. the engine reads experiment_refs from the HTML-comment frontmatter
  2. the story generator reads the same comment frontmatter refs
  3. the generator captures a STRUCT-NNN AC experiment and its [HYPOTHESIS] tag
  4. the generated S record shows STRUCT-NNN in Experiment Refs and the AC table
  5. the guard accepts a story whose cited STRUCT declaration exists
  6. the guard refuses a story whose cited STRUCT declaration is missing
  7. the experiment table linkage accepts a STRUCT-NNN refs row
  8. the orphan check treats a table-linked STRUCT story as linked

`--broken` runs the same probes against HEAD/6f1ed3a, which only accepts E-NNN
and ignores comment frontmatter: probes 1, 2, 3, 4, 6, 7 and 8 fail there,
while probe 5 passes on both arms because the control ignores the STRUCT ref
entirely.

The metric is `story_struct_rate`.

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
THRESHOLD = "story_struct_rate == 1.0"
CONTROL_BASE = "6f1ed3a"

PROBE_NAMES = (
    "the engine reads experiment_refs from the HTML-comment frontmatter",
    "the story generator reads the comment frontmatter refs",
    "the generator captures a STRUCT-NNN AC experiment and its [HYPOTHESIS] tag",
    "the generated S record shows STRUCT-NNN in Experiment Refs and the AC table",
    "the guard accepts a story whose cited STRUCT declaration exists",
    "the guard refuses a story whose cited STRUCT declaration is missing",
    "the experiment table linkage accepts a STRUCT-NNN refs row",
    "the orphan check treats a table-linked STRUCT story as linked",
)

STORY = """<!-- Methodology record: docs/development/stories/S-900.md -->
# Story 99.1: A structural declaration reaches the story record

Status: ready-for-dev

- **Rigor Tier:** 2

<!--
experiment_refs:
  - id: STRUCT-051
    scope: "AC-001"
    status: declared
-->

## Story

**As** the maintainer **I want** STRUCT refs to carry through **So that** the record shows them.

## Acceptance Criteria

1. [AC-001] **[HYPOTHESIS]** **Given** a wiring path **When** the record is generated **Then** it cites STRUCT-051
   - Experiment: STRUCT-051
   - Type: agent-verifiable
   - Measured: false — environment does not exist yet
   - Verify: `true`

## Technical Tasks

- [ ] Task 1: wire the record

## Definition of Done

- [DoD-001] All acceptance criteria met (AC: AC-001)
  - Verify: pytest
  - Evidence: output
"""

DECLARATION = """# Structural Scope: STRUCT-051 — bench declaration

- **Status:** declared
- **Justification:** This bench path makes no measurable claim and only proves a STRUCT declaration resolves for the story gate.
- **Scope:** src/**
- **Declared:** 16.12.2026
- **Reviewed-By:**
"""

TABLE_STORY = """# Story 99.2: A table-linked structural story

## Story

As a maintainer I want a STRUCT refs row.

| Field | Value |
|-------|-------|
| Experiment Refs | STRUCT-051 (declared) |

## Acceptance Criteria

1. [AC-001] **Given** a path **When** checked **Then** linked
   - Experiment: —
   - Type: agent-verifiable
   - Measured: false
   - Verify: `true`
"""


def _load(tree: pathlib.Path):
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    engine = str(tree / "hooks" / "engine")
    if engine in sys.path:
        sys.path.remove(engine)
    sys.path.insert(0, engine)
    import modules.guard as guard
    import modules.story_records as sr

    spec = importlib.util.spec_from_file_location(
        "gen_under_test", tree / "scripts" / "create-methodology-record.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    return sr, guard, gen


def _fixture(tmp: pathlib.Path) -> pathlib.Path:
    struct_dir = tmp / "docs" / "development" / "structural"
    struct_dir.mkdir(parents=True, exist_ok=True)
    (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
    (tmp / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    return tmp


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-refs-"))
    try:
        root = _fixture(tmp)
        sr, guard, gen = _load(tree)

        def add(name: str, ok: bool, detail: str) -> None:
            results.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "product"})

        refs = sr._parse_experiment_refs(STORY)
        ids = [r.get("id") for r in refs]
        statuses = [r.get("status") for r in refs]
        add(PROBE_NAMES[0], ids == ["STRUCT-051"] and statuses == ["declared"],
            f"ids={ids} statuses={statuses}")

        meta = gen.extract_story_metadata(STORY)
        gids = [r.get("id") for r in meta.get("experiment_refs", [])]
        add(PROBE_NAMES[1], gids == ["STRUCT-051"], f"ids={gids}")

        ac = meta.get("acceptance_criteria", [{}])[0]
        add(PROBE_NAMES[2],
            ac.get("experiment") == "STRUCT-051"
            and ac.get("is_hypothesis") is True,
            f"experiment={ac.get('experiment')!r} "
            f"hypothesis={ac.get('is_hypothesis')!r}")

        out = gen.create_methodology_record(meta, 900, root)
        text = out.read_text(encoding="utf-8")
        refs_row = "| Experiment Refs | STRUCT-051 (declared) |" in text
        ac_row = "| AC-001 | ⏳ pending [HYPOTHESIS] | STRUCT-051 |" in text
        add(PROBE_NAMES[3], refs_row and ac_row,
            f"refs_row={refs_row} ac_row={ac_row}")

        valid, reason, _ = guard._validate_story_experiment_refs(STORY, str(root))
        add(PROBE_NAMES[4], valid is True, f"valid={valid} reason={reason[:80]}")

        missing = STORY.replace("STRUCT-051", "STRUCT-999")
        valid_missing, reason_missing, _ = guard._validate_story_experiment_refs(
            missing, str(root))
        add(PROBE_NAMES[5],
            valid_missing is False and "STRUCT-999" in reason_missing,
            f"valid={valid_missing} reason={reason_missing[:80]}")

        linked = sr._table_experiment_linked(TABLE_STORY)
        add(PROBE_NAMES[6], linked is True, f"linked={linked}")

        orphan = guard._orphan_story_reason(TABLE_STORY)
        add(PROBE_NAMES[7], orphan == "", f"orphan_reason={orphan[:80]!r}")
    except Exception as exc:
        while len(results) < len(PROBE_NAMES):
            results.append({"check": PROBE_NAMES[len(results)], "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "product"})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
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
                tempfile.mkdtemp(prefix="story-struct-base-")))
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
    print(f"story_struct_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
