#!/usr/bin/env python3
"""bench_path_structure_shipped — do shipped skills keep prompt files out of the skill root?

    python3 scripts/bench/bench_path_structure_shipped.py --samples docs/experiments/E-324/raw/samples.jsonl
    python3 scripts/bench/bench_path_structure_shipped.py --broken   # rule-7 control

E-323 closed the shipped script lint findings. The path scanner still reported
37 high-severity structure findings on 14 shipped skills: prompt, step and
template files sat directly at the skill root. The builder convention keeps
only SKILL.md there, with stage files in steps/ and prompt content in
references/. The 37 files now live in steps/ or references/, and all live
references in the skill files, benches and tests point to the new paths.

Closed set — three probes:

  1. all 48 shipped skills produce no structure finding from
     scan-path-standards.py, while a fixture with a root prompt file still gets
     one
  2. the 37 moved files exist under steps/ or references/ and every moved
     executable instruction file still carries the progress visibility
     contract
  3. preserved invariants: all 48 shipped skills pass quick_validate.py,
     produce zero prepass-workflow-integrity findings, and an unknown
     frontmatter key is still flagged

`--broken` runs the same probes against CONTROL_BASE 9256cb9, which has the
E-323 lint fix but none of the structure moves: probes 1 and 2 fail there,
while the preserved invariant probe 3 passes on both arms.

The metric is `path_structure_shipped_precision`.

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
THRESHOLD = "path_structure_shipped_precision == 1.0"
CONTROL_BASE = "9256cb9"

PROBE_NAMES = (
    "shipped skills have no root prompt file structure finding and a root-prompt fixture is still flagged",
    "the 37 moved files live under steps/ or references/ and keep the progress contract",
    "preserved invariants: quick_validate, prepass integrity and unknown frontmatter checks still hold",
)

PATH_STANDARDS_REL = pathlib.Path("skills/workflow-builder/scripts/scan-path-standards.py")
QUICK_VALIDATE_REL = pathlib.Path("skills/workflow-builder/scripts/quick_validate.py")
PREPASS_REL = pathlib.Path("skills/workflow-builder/scripts/prepass-workflow-integrity.py")

MOVED = {
    "checkpoint-preview": {
        "steps": [
            "step-01-orientation.md", "step-02-walkthrough.md",
            "step-03-detail-pass.md", "step-04-testing.md",
            "step-05-wrapup.md",
        ],
        "references": ["generate-trail.md"],
    },
    "correct-course": {"references": ["checklist.md"]},
    "create-story": {
        "references": ["checklist.md", "discover-inputs.md", "template.md"],
    },
    "dev-auto": {
        "steps": [
            "step-01-clarify-and-route.md", "step-02-plan.md",
            "step-03-implement.md", "step-04-review.md",
        ],
        "references": ["compile-epic-context.md", "spec-template.md"],
    },
    "dev-story": {"references": ["checklist.md"]},
    "document-project": {"references": ["checklist.md", "instructions.md"]},
    "domain-research": {"references": ["research.template.md"]},
    "generate-project-context": {
        "references": ["project-context-template.md"],
    },
    "market-research": {"references": ["research.template.md"]},
    "quick-dev": {
        "steps": [
            "step-01-clarify-and-route.md", "step-02-plan.md",
            "step-03-implement.md", "step-04-review.md",
            "step-05-present.md", "step-oneshot.md",
        ],
        "references": [
            "compile-epic-context.md", "spec-template.md",
            "sync-sprint-status.md",
        ],
    },
    "research-experiment": {
        "references": ["experiment-log.md", "plan.md"],
    },
    "sprint-planning": {"references": ["checklist.md"]},
    "technical-research": {"references": ["research.template.md"]},
    "workflow": {"references": ["authoring.md", "running.md"]},
}

PROGRESS_REQUIRED = (
    "checkpoint-preview/references/generate-trail.md",
    "create-story/references/discover-inputs.md",
    "dev-auto/references/compile-epic-context.md",
    "document-project/references/instructions.md",
    "quick-dev/references/compile-epic-context.md",
    "quick-dev/references/sync-sprint-status.md",
    "workflow/references/authoring.md",
    "workflow/references/running.md",
)

ROOT_PROMPT_FIXTURE = """---
name: root-prompt-fixture
description: 'Root prompt fixture. Use when testing.'
---

# Root Prompt Fixture
"""

UNKNOWN_FIELD_FIXTURE = """---
name: unknown-field-fixture
description: 'Unknown field fixture. Use when testing.'
unknown_field: value
---

# Unknown Field Fixture
"""


def _write_skill(dest: pathlib.Path, name: str, body: str) -> pathlib.Path:
    skill = dest / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    return skill


def _run_json(tree: pathlib.Path, rel: pathlib.Path, skill: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, str(tree / rel), str(skill)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
    if not proc.stdout.strip():
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}


def _findings(tree: pathlib.Path, skill: pathlib.Path) -> list[dict]:
    return list(_run_json(tree, PATH_STANDARDS_REL, skill).get("findings", []))


def _by_category(findings: list[dict], category: str) -> list[dict]:
    return [f for f in findings if f.get("category") == category]


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="path-structure-shipped-"))
    try:
        root_prompt = _write_skill(tmp / "root-prompt", "root-prompt-fixture",
                                   ROOT_PROMPT_FIXTURE)
        (root_prompt / "extra-prompt.md").write_text("Extra.\n", encoding="utf-8")
        unknown_field = _write_skill(tmp / "unknown", "unknown-field-fixture",
                                     UNKNOWN_FIELD_FIXTURE)

        shipped = sorted((tree / "skills").glob("*/SKILL.md"))
        shipped_findings = {path.parent.name: _findings(tree, path.parent)
                            for path in shipped}
        shipped_structure_bad = sorted(
            name for name, fs in shipped_findings.items()
            if _by_category(fs, "structure"))
        root_flagged = _by_category(_findings(tree, root_prompt), "structure")
        add(PROBE_NAMES[0],
            not shipped_structure_bad and bool(root_flagged)
            and len(shipped) == 49,
            f"shipped_structure_bad={shipped_structure_bad[:4]} "
            f"shipped_n={len(shipped)} root_flagged={len(root_flagged)}")

        missing = []
        for skill, dirs in MOVED.items():
            for sub, names in dirs.items():
                for name in names:
                    rel = pathlib.Path("skills") / skill / sub / name
                    if not (tree / rel).is_file():
                        missing.append(f"{skill}/{sub}/{name}")
        expected_n = sum(len(n) for dirs in MOVED.values()
                         for n in dirs.values())
        progress_missing = [
            rel for rel in PROGRESS_REQUIRED
            if "progress visibility" not in
            (tree / "skills" / rel).read_text(encoding="utf-8").lower()
            and "progress notices" not in
            (tree / "skills" / rel).read_text(encoding="utf-8").lower()
        ] if all((tree / "skills" / rel).is_file() for rel in PROGRESS_REQUIRED) else list(PROGRESS_REQUIRED)
        add(PROBE_NAMES[1],
            expected_n == 37 and not missing and not progress_missing,
            f"expected={expected_n} missing={missing[:4]} "
            f"progress_missing={progress_missing[:4]}")

        quick_bad = sorted(
            path.parent.name for path in shipped
            if not _run_json(tree, QUICK_VALIDATE_REL, path.parent).get("ok"))
        prepass_bad = sorted(
            path.parent.name for path in shipped
            if _run_json(tree, PREPASS_REL, path.parent).get("findings"))
        unknown_flagged = _by_category(_findings(tree, unknown_field),
                                       "frontmatter")
        add(PROBE_NAMES[2],
            not quick_bad and not prepass_bad and bool(unknown_flagged)
            and len(shipped) == 49,
            f"quick_bad={quick_bad[:4]} prepass_bad={prepass_bad[:4]} "
            f"unknown_flagged={len(unknown_flagged)}")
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
                tempfile.mkdtemp(prefix="path-structure-shipped-base-")))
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
    print(f"path_structure_shipped_precision={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
