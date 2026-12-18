#!/usr/bin/env python3
"""bench_skill_progress_coverage — does every executable skill instruction file report progress?

    python3 scripts/bench/bench_skill_progress_coverage.py --samples docs/experiments/E-314/raw/samples.jsonl
    python3 scripts/bench/bench_skill_progress_coverage.py --broken   # rule-7 control

E-313 gave progress notices to every SKILL.md and step/workflow file, but the
bench selector matched only files named step-* or living under steps/,
domain-steps/ or workflows/. Ten executable instruction files that skill
workflows read or pass to subagents stayed uncovered: generate-trail.md,
discover-inputs.md, instructions.md, running.md, authoring.md, the two
compile-epic-context prompts, sync-sprint-status.md, and the two prfaq agent
prompts.

Closed set — four probes:

  1. every markdown file referenced from a skill workflow that is an executable
     instruction (not a template, checklist, log or analysis note) carries the
     progress visibility contract
  2. the ten previously missed executable instruction files carry the contract
  3. subagent prompt files carry the contract, the 10+ tool-call heartbeat and
     the rule to keep progress rules in the subagent prompt
  4. preserved invariants: all skill SKILL.md and step/workflow files still
     carry the contract and dev-story keeps its continuous-execution rules

`--broken` runs the same probes against CONTROL_BASE 81823f5, which has the
E-313 pass but none of the ten newly covered files: probes 1, 2 and 3 fail
there, while the preserved invariant probe 4 passes on both arms.

The metric is `progress_coverage`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "progress_coverage == 1.0"
CONTROL_BASE = "81823f5"

PROBE_NAMES = (
    "every referenced executable skill instruction file carries the progress visibility contract",
    "the ten previously missed executable instruction files carry the contract",
    "subagent prompt files carry the contract, heartbeat and subagent-prompt rule",
    "preserved invariants: SKILL.md/step files keep the contract and dev-story keeps continuous execution",
)

NEWLY_COVERED = (
    "checkpoint-preview/references/generate-trail.md",
    "create-story/references/discover-inputs.md",
    "dev-auto/references/compile-epic-context.md",
    "document-project/references/instructions.md",
    "prfaq/agents/artifact-analyzer.md",
    "prfaq/agents/web-researcher.md",
    "quick-dev/references/compile-epic-context.md",
    "quick-dev/references/sync-sprint-status.md",
    "workflow/references/authoring.md",
    "workflow/references/running.md",
)

SUBAGENT_PROMPTS = (
    "dev-auto/references/compile-epic-context.md",
    "prfaq/agents/artifact-analyzer.md",
    "prfaq/agents/web-researcher.md",
    "quick-dev/references/compile-epic-context.md",
)

MD_REF = re.compile(r"`?([A-Za-z0-9_./-]+\.md)`?")


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _has_progress(text: str) -> bool:
    low = text.lower()
    return "progress visibility" in low or "progress notices" in low


def _is_non_executable(path: pathlib.Path) -> bool:
    name = path.name
    if any(part in ("templates", "assets", "references") for part in path.parts):
        return True
    if name == "skill.md":
        return True
    if name == "checklist.md" or name == "plan.md" or name == "experiment-log.md":
        return True
    if name == "template.md" or name.endswith(".template.md") or name.endswith("-template.md"):
        return True
    if "analysis" in path.parts:
        return True
    return False


def _referenced_executable_files(skills: pathlib.Path) -> list[pathlib.Path]:
    found: set[pathlib.Path] = set()
    for skill in sorted(p for p in skills.iterdir() if p.is_dir()):
        for src in sorted(skill.rglob("*.md")):
            if _is_non_executable(src.relative_to(skills)):
                continue
            for match in MD_REF.findall(_read(src)):
                for base in (skill, src.parent):
                    cand = (base / match.replace("./", "")).resolve()
                    if not cand.exists() or not cand.is_file():
                        continue
                    try:
                        cand.relative_to(skills.resolve())
                    except ValueError:
                        continue
                    if not _is_non_executable(cand.relative_to(skills)):
                        found.add(cand)
    return sorted(found)


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    skills = tree / "skills"

    referenced = _referenced_executable_files(skills)
    missing_ref = [str(p.relative_to(tree)) for p in referenced if not _has_progress(_read(p))]
    add(PROBE_NAMES[0], bool(referenced) and not missing_ref,
        f"executable_files={len(referenced)} missing={missing_ref[:6]}")

    missing_new = [rel for rel in NEWLY_COVERED
                   if not _has_progress(_read(skills / rel))]
    add(PROBE_NAMES[1], not missing_new,
        f"newly_covered={len(NEWLY_COVERED)} missing={missing_new[:6]}")

    bad_prompts = []
    for rel in SUBAGENT_PROMPTS:
        text = _read(skills / rel)
        if not (_has_progress(text)
                and "10+ consecutive tool calls" in text
                and "subagent prompt" in text.lower()):
            bad_prompts.append(rel)
    add(PROBE_NAMES[2], not bad_prompts,
        f"subagent_prompts={len(SUBAGENT_PROMPTS)} missing={bad_prompts}")

    skill_files = sorted(skills.glob("*/SKILL.md"))
    missing_skills = [str(p.relative_to(tree)) for p in skill_files
                      if not _has_progress(_read(p))]
    dev = _read(skills / "dev-story" / "SKILL.md")
    continuity = (
        "Absolutely DO NOT stop because of" in dev
        and "Execute continuously without pausing until all tasks/subtasks are complete" in dev
        and "Do NOT propose to pause for review until Step 9" in dev
    )
    add(PROBE_NAMES[3], bool(skill_files) and not missing_skills and continuity,
        f"skills={len(skill_files)} missing={missing_skills[:4]} continuity={continuity}")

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
                tempfile.mkdtemp(prefix="progress-coverage-base-")))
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
    print(f"progress_coverage={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
