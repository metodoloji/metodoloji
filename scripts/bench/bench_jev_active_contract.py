#!/usr/bin/env python3
"""bench_jev_active_contract — do the shipping docs agree Jev call sites are required?

    python3 scripts/bench/bench_jev_active_contract.py --samples docs/experiments/E-348/raw/samples.jsonl
    python3 scripts/bench/bench_jev_active_contract.py --broken   # rule-7 control

E-347 made an enabled Jev surface a required workflow call site, but the guide,
README and integration plan still described the shipped call sites as optional
or run by hand. This bench pins the contradiction phrases and the required
wording across those documents and the boundary tests.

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
THRESHOLD = "jev_active_contract_docs_accuracy == 1.0"
CONTROL_BASE = "67f01d2"

SURFACES = (
    ("record-preflight", "jev.py check-record",
     "skills/research-experiment/SKILL.md"),
    ("review-second-opinion", "jev.py review",
     "skills/code-review/steps/step-03-triage.md"),
    ("deferred-dedupe", "jev.py dedupe",
     "skills/code-review/steps/step-04-present.md"),
    ("eval-grading", "jev.py grade", "skills/eval-runner/SKILL.md"),
)


def _read(tree: pathlib.Path, rel: str) -> str:
    return (tree / rel).read_text(encoding="utf-8")


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok),
                        "detail": detail, "impl": "product"})

    guide = _read(tree, "docs/JEV.md")
    lowered = guide.lower()
    add("guide title and intro keep opt-in but state the required advisory call site",
        "# jev — opt-in advisory semantic review" in lowered
        and "off by" in lowered
        and "default and opt-in per project" in lowered
        and "required" in lowered
        and "optional semantic review" not in lowered
        and "optional\ntool you run by hand" not in lowered
        and "optional tool you run by hand" not in lowered,
        "guide intro aligned with active-call contract")

    row_ok = {}
    for surface in ("record-preflight", "review-second-opinion",
                    "deferred-dedupe", "eval-grading"):
        match = re.search(
            rf"^\|\s*`jev\.py [^`]+`\s*\|\s*`{re.escape(surface)}`\s*\|([^|\n]*)\|",
            guide, re.MULTILINE)
        cell = match.group(1).lower() if match else ""
        row_ok[surface] = "required call site when listed" in cell
    for surface in ("story-advisory", "external-claims"):
        match = re.search(
            rf"^\|\s*`jev\.py [^`]+`\s*\|\s*`{re.escape(surface)}`\s*\|([^|\n]*)\|",
            guide, re.MULTILINE)
        cell = match.group(1).lower() if match else ""
        row_ok[surface] = "no shipped call site" in cell
    add("guide availability table labels shipped surfaces required and unshipped ones callerless",
        all(row_ok.values())
        and re.search(r"\|\s*available \(opt-in\)\s*\|", guide) is None,
        f"rows={row_ok}")

    add("guide eval-runner paragraph says required-when-active pre-pass, never optional",
        "required-when-active pre-pass" in lowered
        and "advisory, never a grade" in lowered
        and "optional pre-pass" not in lowered
        and "grading.json" in guide,
        "eval-runner call site described as required when active")

    readme = _read(tree, "README.md")
    readme_lower = readme.lower()
    add("README keeps off-by-default advisory framing and names the required call site",
        "optional jev review" not in readme_lower
        and "off by default" in readme_lower
        and "advisory-only" in readme_lower
        and "call site is required" in readme_lower
        and "docs/JEV.md" in readme,
        "README blurb aligned")

    plan = _read(tree, "docs/specs/spec-jev-integration/implementation.md")
    plan_lower = plan.lower()
    plan_flat = " ".join(plan_lower.split())
    add("implementation plan grades integration says required when active",
        "makes the call required when the surface is active" in plan_flat
        and "advisory, never a grade" in plan_lower
        and "makes the call optional" not in plan_lower,
        "eval-grading integration aligned")

    add("implementation plan skill-text and file rows drop optional call-site wording",
        "it is optional" not in plan_lower
        and "optional pre-flight subsection" not in plan_lower
        and "required-when-active pre-flight subsection" in plan_lower
        and "required when the project lists the surface" in plan_lower,
        "plan skill-text instructions aligned")

    boundary = _read(tree, "hooks/scripts/tests/test_jev_boundary.py")
    add("boundary tests pin the active-contract contradiction phrases",
        "test_active_contract_docs_do_not_call_sites_optional" in boundary
        and "optional jev review" in boundary
        and "makes the call optional" in boundary
        and "required-when-active pre-pass" in boundary,
        "boundary guard present")

    coherent = True
    detail = []
    for surface, command, owner in SURFACES:
        table_row = re.search(
            rf"^\|\s*`{re.escape(surface)}`\s*\|\s*`{re.escape(command)}`\s*\|"
            rf"[^\n]*`{re.escape(owner)}`", guide, re.MULTILINE)
        owner_text = _read(tree, owner).lower()
        if table_row is None or "required when active" not in owner_text:
            coherent = False
            detail.append(f"{surface}->{owner}")
    add("guide surface table still matches each owner's required-when-active text",
        coherent, f"mismatch={detail}")

    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(
            f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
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
                tempfile.mkdtemp(prefix="jev-active-contract-base-")))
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
    print(f"jev_active_contract_docs_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
