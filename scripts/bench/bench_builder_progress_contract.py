#!/usr/bin/env python3
"""bench_builder_progress_contract — does workflow-builder enforce progress notices?

    python3 scripts/bench/bench_builder_progress_contract.py --samples docs/experiments/E-317/raw/samples.jsonl
    python3 scripts/bench/bench_builder_progress_contract.py --broken   # rule-7 control

E-316 put the progress visibility contract in the workflow-builder scaffold
template, so new skills start with it. But the builder's edit and analyze flows
never required it: the quality principles and build process did not name the
contract, and prepass-workflow-integrity.py never flagged a skill that lacked
it. The builder now states the requirement in its build-time principles and
edit flow, and the deterministic Analyze pre-pass reports a high-severity
`progress-visibility` finding when a skill omits the contract. All 48 shipped
skill SKILL.md files already carry the contract and produce no such finding.

Closed set — three probes:

  1. prepass-workflow-integrity.py flags a skill that lacks the progress
     contract with a high-severity progress-visibility finding
  2. skill-quality-principles.md and build-process.md state the progress
     visibility requirement for built and edited skills
  3. preserved invariants: prepass emits no progress-visibility finding for a
     contract-carrying skill or any of the 48 shipped skills, and the scaffold
     template keeps the full contract

`--broken` runs the same probes against CONTROL_BASE 8af320a, which has the
E-316 template but no builder requirement or scanner check: probes 1 and 2
fail there, while the preserved invariant probe 3 passes on both arms.

The metric is `builder_progress_coverage`.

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
THRESHOLD = "builder_progress_coverage == 1.0"
CONTROL_BASE = "8af320a"

PROBE_NAMES = (
    "prepass-workflow-integrity flags a skill missing the progress contract",
    "builder principles and build process require the progress visibility contract",
    "preserved invariants: contract-carrying skills and shipped skills have no progress finding",
)

PREPASS_REL = pathlib.Path("skills/workflow-builder/scripts/prepass-workflow-integrity.py")
PRINCIPLES_REL = pathlib.Path("skills/workflow-builder/references/skill-quality-principles.md")
BUILD_REL = pathlib.Path("skills/workflow-builder/references/build-process.md")
TEMPLATE_REL = pathlib.Path("skills/workflow-builder/assets/SKILL-template.md")

CONTRACT_BLOCK = """## Progress Visibility

Keep the user oriented while the workflow runs. Progress updates are notifications, not pauses: never wait for a reply and never stop the run to show them.

- At the start of each task, emit one line: `▶️ {what starts} — {why or related item}`.
- When a task finishes, emit one line: `✅ {what finished} — {result}`.
- During long exploration, if 10 or more consecutive tool calls pass with no output, emit a 1-2 sentence interim summary.
- Write these lines in {communication_language}. When handing work to a subagent, include these progress rules in the subagent prompt.
"""


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _has_progress_contract(text: str) -> bool:
    low = text.lower()
    return ("▶️" in text and "✅" in text
            and "10 or more consecutive tool calls" in low
            and "not pause" in low)


def _fixture(dest: pathlib.Path, with_contract: bool) -> pathlib.Path:
    skill = dest / "fixture-skill"
    skill.mkdir(parents=True)
    body = f"""---
name: fixture-skill
description: 'A fixture skill. Use when the test needs one.'
---

# Fixture Skill

{CONTRACT_BLOCK if with_contract else ''}
## Overview

Does one thing.

## On Activation

1. Do the thing.
"""
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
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


def _progress_findings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("category") == "progress-visibility"]


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="builder-progress-contract-"))
    try:
        missing = _progress_findings(_prepass(
            tree, _fixture(tmp / "missing", with_contract=False)))
        good = _progress_findings(_prepass(
            tree, _fixture(tmp / "good", with_contract=True)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    flagged = [i for i in missing if i.get("severity") == "high"]
    add(PROBE_NAMES[0], bool(flagged),
        f"missing_findings={len(missing)} high={len(flagged)}")

    principles = _read(tree / PRINCIPLES_REL)
    build = _read(tree / BUILD_REL)
    principles_ok = ("progress visibility" in principles.lower()
                     and _has_progress_contract(principles))
    build_ok = ("progress visibility" in build.lower()
                and "10+ tool-call heartbeat" in build)
    add(PROBE_NAMES[1], principles_ok and build_ok,
        f"principles_ok={principles_ok} build_ok={build_ok}")

    shipped = sorted((tree / "skills").glob("*/SKILL.md"))
    shipped_bad = []
    for path in shipped:
        if _progress_findings(_prepass(tree, path.parent)):
            shipped_bad.append(str(path.relative_to(tree)))
    template = _read(tree / TEMPLATE_REL)
    add(PROBE_NAMES[2],
        not good and not shipped_bad and bool(shipped)
        and _has_progress_contract(template),
        f"contract_fixture_findings={len(good)} skills={len(shipped)} "
        f"shipped_bad={shipped_bad[:4]} template_contract={_has_progress_contract(template)}")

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
                tempfile.mkdtemp(prefix="builder-progress-contract-base-")))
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
    print(f"builder_progress_coverage={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
