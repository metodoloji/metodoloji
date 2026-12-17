#!/usr/bin/env python3
"""bench_skill_template_progress — do scaffolded skills start with progress notices?

    python3 scripts/bench/bench_skill_template_progress.py --samples docs/experiments/E-316/raw/samples.jsonl
    python3 scripts/bench/bench_skill_template_progress.py --broken   # rule-7 control

E-313, E-314 and E-315 gave the progress visibility contract to every existing
skill instruction file and slash-command file, but the workflow-builder
scaffold template (skills/workflow-builder/assets/SKILL-template.md) stayed
outside those scans. init_skill.py writes every new SKILL.md from that
template, so each newly scaffolded skill would start without the contract.
The template now carries the full contract, and init_skill.py produces a
SKILL.md that starts with it while keeping the scaffold guidance comment,
placeholders, resolution rules and activation steps intact.

Closed set — three probes:

  1. SKILL-template.md carries the full progress visibility contract elements
  2. init_skill.py default scaffold output carries the contract and preserves
     the scaffold guidance marker, frontmatter placeholders, resolution rules
     and activation steps
  3. preserved invariants: all 48 skill SKILL.md files still carry the contract
     and the template keeps its builder guidance marker and placeholders

`--broken` runs the same probes against CONTROL_BASE 18021ee, which has the
E-314 pass but no contract in the template: probes 1 and 2 fail there, while
the preserved invariant probe 3 passes on both arms.

The metric is `template_progress_coverage`.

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
THRESHOLD = "template_progress_coverage == 1.0"
CONTROL_BASE = "18021ee"

PROBE_NAMES = (
    "SKILL-template.md carries the full progress visibility contract elements",
    "init_skill.py scaffold output carries the contract and keeps the scaffold structure",
    "preserved invariants: skill SKILL.md contracts and template placeholders stay intact",
)

TEMPLATE_REL = pathlib.Path("skills/workflow-builder/assets/SKILL-template.md")
INIT_REL = pathlib.Path("skills/workflow-builder/scripts/init_skill.py")

CONTRACT_ELEMENTS = (
    "notifications, not pauses",
    "▶️",
    "✅",
    "10 or more consecutive tool calls",
    "Şu an X'i inceliyorum çünkü Y",
    "{communication_language}",
    "subagent prompt",
)

TEMPLATE_MARKERS = (
    "BUILDER SCAFFOLD GUIDANCE",
    "{skill-name}",
    "## Resolution rules",
    "## On Activation",
)

SCAFFOLD_MARKERS = (
    "BUILDER SCAFFOLD GUIDANCE",
    "name: sample-skill",
    "## Resolution rules",
    "## On Activation",
)


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _has_progress(text: str) -> bool:
    low = text.lower()
    return "progress visibility" in low or "progress notices" in low


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    template = _read(tree / TEMPLATE_REL)
    missing_elements = [el for el in CONTRACT_ELEMENTS if el not in template]
    add(PROBE_NAMES[0], bool(template) and not missing_elements,
        f"elements={len(CONTRACT_ELEMENTS)} missing={missing_elements[:4]}")

    scaffold_ok = False
    scaffold_detail = "scaffold_not_run"
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="skill-template-progress-"))
    try:
        proc = subprocess.run(
            [sys.executable, str(tree / INIT_REL), "--name", "Sample Skill",
             "--dest", str(tmp)],
            capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
        scaffold_detail = f"rc={proc.returncode}"
        if proc.returncode == 0:
            skill_md = tmp / "sample-skill" / "SKILL.md"
            text = _read(skill_md)
            missing = [el for el in CONTRACT_ELEMENTS if el not in text]
            missing_markers = [m for m in SCAFFOLD_MARKERS if m not in text]
            scaffold_ok = bool(text) and not missing and not missing_markers
            scaffold_detail = (f"present={bool(text)} elements_missing={missing[:4]} "
                               f"markers_missing={missing_markers[:4]}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        scaffold_detail = f"error={type(exc).__name__}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    add(PROBE_NAMES[1], scaffold_ok, scaffold_detail)

    skill_files = sorted((tree / "skills").glob("*/SKILL.md"))
    missing_skills = [str(p.relative_to(tree)) for p in skill_files
                      if not _has_progress(_read(p))]
    missing_template_markers = [m for m in TEMPLATE_MARKERS if m not in template]
    add(PROBE_NAMES[2],
        bool(skill_files) and not missing_skills and not missing_template_markers,
        f"skills={len(skill_files)} missing={missing_skills[:4]} "
        f"template_missing={missing_template_markers[:4]}")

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
                tempfile.mkdtemp(prefix="skill-template-progress-base-")))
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
    print(f"template_progress_coverage={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
