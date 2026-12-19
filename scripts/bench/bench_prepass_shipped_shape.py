#!/usr/bin/env python3
"""bench_prepass_shipped_shape — does the pre-pass read the shipped skill shape?

    python3 scripts/bench/bench_prepass_shipped_shape.py --samples docs/experiments/E-318/raw/samples.jsonl
    python3 scripts/bench/bench_prepass_shipped_shape.py --broken   # rule-7 control

The workflow-builder pre-pass reported 14 critical missing-stage findings and
48 low extra-frontmatter findings on the 48 shipped skills. Five skills keep
their numbered stages in steps/step-*.md files, domain-research and
technical-research keep them in sibling step directories, dev-story's
Resolution rules example named a stage file that does not exist, and every
shipped SKILL.md carries a `triggers` list that check-triggers.py reads as a
supported field. The scanner only looked for root 01-*.md files, stripped the
path prefix from a stage reference, did not read stage-to-stage references,
and did not allow `triggers`. It now resolves stage files and references
across the root and step directories, reads stage-to-stage references,
accepts `triggers`, and still flags a truly missing stage and an unknown
frontmatter field. All 48 shipped skills now produce no missing-stage,
stage-naming or extra-frontmatter finding.

Closed set — three probes:

  1. no shipped skill produces a missing-stage or stage-naming finding, and a
     steps/ fixture whose referenced step files exist (including a
     stage-to-stage reference) produces no missing-stage or orphan finding
  2. no shipped skill produces a triggers extra-frontmatter finding, and a
     fixture carrying a triggers list produces no extra-frontmatter finding
  3. preserved invariants: a referenced stage file that is truly absent still
     produces a missing-stage finding, an unknown frontmatter field is still
     flagged, and the 48 shipped skills still produce no progress-visibility
     finding

`--broken` runs the same probes against CONTROL_BASE 3649168, which has the
E-317 progress check but not this stage/triggers fix: probes 1 and 2 fail
there, while the preserved invariant probe 3 passes on both arms.

The metric is `prepass_shipped_precision`.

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
THRESHOLD = "prepass_shipped_precision == 1.0"
CONTROL_BASE = "3649168"

PROBE_NAMES = (
    "shipped skills and a steps/ fixture have no missing-stage or stage-naming finding",
    "triggers is accepted as a frontmatter field on shipped skills and a fixture",
    "preserved invariants: missing stage and unknown field are flagged, shipped skills keep no progress finding",
)

PREPASS_REL = pathlib.Path("skills/workflow-builder/scripts/prepass-workflow-integrity.py")

STAGE_FIXTURE_BODY = """---
name: steps-fixture
description: 'Steps fixture. Use when testing stage resolution.'
triggers: ["steps-fixture"]
---

# Steps Fixture

## Progress Visibility

Progress updates are notifications, not pauses.

- At the start of each task, emit one line: `▶️ {what starts} — {why}`.
- When a task finishes, emit one line: `✅ {what finished} — {result}`.
- During long exploration, if 10 or more consecutive tool calls pass with no output, emit a 1-2 sentence interim summary.
- Write these lines in {communication_language}. When handing work to a subagent, include these progress rules in the subagent prompt.

## Overview

Does one thing.

## On Activation

1. Read `./steps/step-01-discover.md` to begin.
"""


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _prepass(tree: pathlib.Path, skill: pathlib.Path) -> list[dict]:
    proc = subprocess.run(
        [sys.executable, str(tree / PREPASS_REL), str(skill)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
    if not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    return data.get("issues", [])


def _extra_frontmatter(issues: list[dict]) -> list[dict]:
    return [i for i in issues
            if i.get("category") == "frontmatter"
            and "Extra frontmatter fields" in i.get("issue", "")]


def _stage_issues(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") in ("missing-stage", "naming")]


def _progress_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") == "progress-visibility"]


def _make_steps_fixture(dest: pathlib.Path) -> pathlib.Path:
    skill = dest / "steps-fixture"
    (skill / "steps").mkdir(parents=True)
    (skill / "SKILL.md").write_text(STAGE_FIXTURE_BODY, encoding="utf-8")
    (skill / "steps" / "step-01-discover.md").write_text(
        "Next: `steps/step-02-plan.md`.\n", encoding="utf-8")
    (skill / "steps" / "step-02-plan.md").write_text("Done.\n", encoding="utf-8")
    return skill


def _make_missing_stage_fixture(dest: pathlib.Path) -> pathlib.Path:
    skill = dest / "missing-stage-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: missing-stage-fixture\n"
        "description: 'Missing stage fixture. Use when testing.'\n---\n\n"
        "# Missing Stage Fixture\n\n## Overview\n\nBody.\n\n## On Activation\n\n"
        "1. Read `steps/step-01-missing.md`.\n",
        encoding="utf-8")
    return skill


def _make_triggers_fixture(dest: pathlib.Path) -> pathlib.Path:
    skill = dest / "triggers-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: triggers-fixture\n"
        "description: 'Triggers fixture. Use when testing.'\n"
        "triggers: [\"triggers-fixture\", \"/triggers-fixture\"]\n---\n\n"
        "# Triggers Fixture\n\n## Progress Visibility\n\nProgress updates are "
        "notifications, not pauses.\n\n- `▶️` start\n- `✅` done\n"
        "- 10 or more consecutive tool calls: emit a summary.\n\n"
        "## Overview\n\nBody.\n\n## On Activation\n\n1. Run.\n",
        encoding="utf-8")
    return skill


def _make_unknown_field_fixture(dest: pathlib.Path) -> pathlib.Path:
    skill = dest / "unknown-field-fixture"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: unknown-field-fixture\n"
        "description: 'Unknown field fixture. Use when testing.'\n"
        "unknown_field: value\n---\n\n"
        "# Unknown Field Fixture\n\n## Progress Visibility\n\nProgress updates "
        "are notifications, not pauses.\n\n- `▶️` start\n- `✅` done\n"
        "- 10 or more consecutive tool calls: emit a summary.\n\n"
        "## Overview\n\nBody.\n\n## On Activation\n\n1. Run.\n",
        encoding="utf-8")
    return skill


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="prepass-shipped-shape-"))
    try:
        steps = _prepass(tree, _make_steps_fixture(tmp / "steps"))
        missing = _prepass(tree, _make_missing_stage_fixture(tmp / "missing"))
        triggers = _prepass(tree, _make_triggers_fixture(tmp / "triggers"))
        unknown = _prepass(tree, _make_unknown_field_fixture(tmp / "unknown"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    shipped = sorted((tree / "skills").glob("*/SKILL.md"))
    all_issues = {path.parent.name: _prepass(tree, path.parent) for path in shipped}
    shipped_stage_bad = sorted(name for name, issues in all_issues.items()
                               if _stage_issues(issues))
    steps_bad = _stage_issues(steps)
    add(PROBE_NAMES[0],
        not shipped_stage_bad and not steps_bad and len(shipped) == 49,
        f"shipped_bad={shipped_stage_bad[:4]} shipped_n={len(shipped)} "
        f"steps_fixture_bad={len(steps_bad)}")

    shipped_extra_bad = sorted(name for name, issues in all_issues.items()
                               if _extra_frontmatter(issues))
    triggers_bad = _extra_frontmatter(triggers)
    add(PROBE_NAMES[1],
        not shipped_extra_bad and not triggers_bad,
        f"shipped_extra_bad={shipped_extra_bad[:4]} fixture_bad={len(triggers_bad)}")

    missing_flagged = [i for i in _stage_issues(missing)
                       if i.get("category") == "missing-stage"
                       and i.get("severity") == "critical"]
    unknown_flagged = _extra_frontmatter(unknown)
    shipped_progress_bad = sorted(name for name, issues in all_issues.items()
                                  if _progress_findings(issues))
    add(PROBE_NAMES[2],
        bool(missing_flagged) and bool(unknown_flagged)
        and not shipped_progress_bad and len(shipped) == 49,
        f"missing_stage_flagged={len(missing_flagged)} "
        f"unknown_field_flagged={len(unknown_flagged)} "
        f"shipped_progress_bad={shipped_progress_bad[:4]}")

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
                tempfile.mkdtemp(prefix="prepass-shipped-shape-base-")))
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
    print(f"prepass_shipped_precision={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
