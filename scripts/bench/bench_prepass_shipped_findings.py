#!/usr/bin/env python3
"""bench_prepass_shipped_findings — does the pre-pass read the shipped findings shape?

    python3 scripts/bench/bench_prepass_shipped_findings.py --samples docs/experiments/E-319/raw/samples.jsonl
    python3 scripts/bench/bench_prepass_shipped_findings.py --broken   # rule-7 control

E-318 fixed stage references and triggers. The pre-pass still reported 55
section findings, 8 description findings and 5 language findings on the 48
shipped skills. The section check demanded exact `## Overview` and
`## On Activation` H2 headings, although the scaffold template has no Overview
heading and the shipped skills open with a Goal line, an opening paragraph or
`## Purpose`, and use `## Activation`, `## Flow`, `## Steps`, `## Execution`
and `## Fast Pass` as entry sections. One-shot utilities need no activation
block. The description check accepted only `Use when`, while shipped skills
also say `Use before`, `Use if` and `Use on`. The five language findings are
fixed in the shipped text, and the three deprecated shims now name their
invocation trigger.

Closed set — three probes:

  1. no shipped skill produces a sections finding, and shipped-shape fixtures
     (Goal line plus `## Flow`/activation heading, and the template's
     Progress Visibility plus destination paragraph) produce none
  2. no shipped skill produces a description-trigger or language finding, and
     a fixture with `Use before`/`Use if` produces no trigger finding
  3. preserved invariants: a missing overview, a workflow with no activation
     section and a description with no trigger clause are still flagged, while
     the 48 shipped skills keep no progress-visibility or stage finding

`--broken` runs the same probes against CONTROL_BASE 95c9827, which has the
E-318 stage/triggers fix but not this overview/activation/trigger-shape fix:
probes 1 and 2 fail there, while the preserved invariant probe 3 passes on
both arms.

The metric is `prepass_shipped_quality`.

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
THRESHOLD = "prepass_shipped_quality == 1.0"
CONTROL_BASE = "95c9827"

PROBE_NAMES = (
    "shipped skills and shipped-shape fixtures have no sections finding",
    "shipped skills have no description-trigger or language finding, and trigger-clause fixtures pass",
    "preserved invariants: missing overview, missing activation and missing trigger are still flagged",
)

PREPASS_REL = pathlib.Path("skills/workflow-builder/scripts/prepass-workflow-integrity.py")

PROGRESS = """## Progress Visibility

Progress updates are notifications, not pauses. Never wait for a reply.

- At the start, emit `▶️ {what starts}`.
- When done, emit `✅ {what finished}`.
- After 10 or more consecutive tool calls without output, emit a summary.

"""

GOAL_FLOW_FIXTURE = """---
name: goal-flow-fixture
description: 'Goal flow fixture. Use when testing the shipped shape.'
---

# Goal Flow Fixture

**Goal:** Test that a Goal line and Flow section satisfy the shape checks.

""" + PROGRESS + """## Flow

### Step 0: Activation

1. Run the check.
"""

TEMPLATE_FIXTURE = """---
name: template-fixture
description: 'Template fixture. Use when testing the scaffold shape.'
---

# Template Fixture

""" + PROGRESS + """State the destination, the outcome, the consumer and the bar.

## Resolution rules

- Bare paths resolve from this skill's installed directory.

## On Activation

1. Resolve config.
"""

TRIGGER_CLAUSE_FIXTURE = """---
name: trigger-clause-fixture
description: 'Runs a release check. Use before a release or if the user asks.'
---

# Trigger Clause Fixture

**Goal:** Test timing and condition trigger clauses.

""" + PROGRESS + """## On Activation

1. Run the check.
"""

MISSING_OVERVIEW_FIXTURE = """---
name: missing-overview-fixture
description: 'Missing overview fixture. Use when testing.'
---

# Missing Overview Fixture

## On Activation

1. Run.
"""

MISSING_ACTIVATION_FIXTURE = """---
name: missing-activation-fixture
description: 'Missing activation fixture. Use when testing.'
---

# Missing Activation Fixture

**Goal:** Test that a workflow without an activation section is flagged.

""" + PROGRESS + """## Details

1. Read `steps/step-01-plan.md`.
"""

MISSING_TRIGGER_FIXTURE = """---
name: missing-trigger-fixture
description: 'Runs a check.'
---

# Missing Trigger Fixture

**Goal:** Test that a description with no trigger clause is flagged.

""" + PROGRESS + """## On Activation

1. Run.
"""


def _write_skill(dest: pathlib.Path, name: str, body: str,
                 step_body: str | None = None) -> pathlib.Path:
    skill = dest / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    if step_body is not None:
        (skill / "steps").mkdir()
        (skill / "steps" / "step-01-plan.md").write_text(step_body, encoding="utf-8")
    return skill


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


def _section_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") == "sections"]


def _trigger_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues
            if i.get("category") == "frontmatter"
            and ("trigger phrase" in i.get("issue", "").lower()
                 or "use when" in i.get("issue", "").lower())]


def _language_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") == "language"]


def _progress_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") == "progress-visibility"]


def _stage_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") in ("missing-stage", "naming")]


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="prepass-shipped-findings-"))
    try:
        goal_flow = _prepass(tree, _write_skill(tmp / "goal", "goal-flow-fixture", GOAL_FLOW_FIXTURE))
        template = _prepass(tree, _write_skill(tmp / "template", "template-fixture", TEMPLATE_FIXTURE))
        trigger = _prepass(tree, _write_skill(tmp / "trigger", "trigger-clause-fixture", TRIGGER_CLAUSE_FIXTURE))
        missing_overview = _prepass(tree, _write_skill(
            tmp / "missing-overview", "missing-overview-fixture", MISSING_OVERVIEW_FIXTURE))
        missing_activation = _prepass(tree, _write_skill(
            tmp / "missing-activation", "missing-activation-fixture",
            MISSING_ACTIVATION_FIXTURE, step_body="Done.\n"))
        missing_trigger = _prepass(tree, _write_skill(
            tmp / "missing-trigger", "missing-trigger-fixture", MISSING_TRIGGER_FIXTURE))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    shipped = sorted((tree / "skills").glob("*/SKILL.md"))
    all_issues = {path.parent.name: _prepass(tree, path.parent) for path in shipped}
    shipped_section_bad = sorted(name for name, issues in all_issues.items()
                                  if _section_findings(issues))
    fixture_section_bad = (len(_section_findings(goal_flow))
                           + len(_section_findings(template)))
    add(PROBE_NAMES[0],
        not shipped_section_bad and not fixture_section_bad and len(shipped) == 48,
        f"shipped_section_bad={shipped_section_bad[:4]} shipped_n={len(shipped)} "
        f"fixture_section_bad={fixture_section_bad}")

    shipped_trigger_bad = sorted(name for name, issues in all_issues.items()
                                  if _trigger_findings(issues))
    shipped_language_bad = sorted(name for name, issues in all_issues.items()
                                  if _language_findings(issues))
    trigger_fixture_bad = len(_trigger_findings(trigger))
    add(PROBE_NAMES[1],
        not shipped_trigger_bad and not shipped_language_bad
        and not trigger_fixture_bad and len(shipped) == 48,
        f"shipped_trigger_bad={shipped_trigger_bad[:4]} "
        f"shipped_language_bad={shipped_language_bad[:4]} "
        f"fixture_trigger_bad={trigger_fixture_bad}")

    overview_flagged = [i for i in _section_findings(missing_overview)
                        if "overview" in i.get("issue", "").lower()]
    activation_flagged = [i for i in _section_findings(missing_activation)
                          if "activation" in i.get("issue", "").lower()]
    trigger_flagged = _trigger_findings(missing_trigger)
    shipped_progress_bad = sorted(name for name, issues in all_issues.items()
                                  if _progress_findings(issues))
    shipped_stage_bad = sorted(name for name, issues in all_issues.items()
                               if _stage_findings(issues))
    add(PROBE_NAMES[2],
        bool(overview_flagged) and bool(activation_flagged) and bool(trigger_flagged)
        and not shipped_progress_bad and not shipped_stage_bad and len(shipped) == 48,
        f"missing_overview_flagged={len(overview_flagged)} "
        f"missing_activation_flagged={len(activation_flagged)} "
        f"missing_trigger_flagged={len(trigger_flagged)} "
        f"shipped_progress_bad={shipped_progress_bad[:4]} "
        f"shipped_stage_bad={shipped_stage_bad[:4]}")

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
                tempfile.mkdtemp(prefix="prepass-shipped-findings-base-")))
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
    print(f"prepass_shipped_quality={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
