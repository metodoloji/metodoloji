#!/usr/bin/env python3
"""Every rigor-tier refusal must name the tier that put the story in scope.

    python3 scripts/bench/bench_rigor_label.py --samples docs/experiments/E-239/raw/samples.jsonl
    python3 scripts/bench/bench_rigor_label.py --broken   # rule-7 control (pre-change tree)

`config.story_rigor_label` existed with the docstring "used in deny messages"
and no caller. The refusals it was written for all key off the story's declared
rigor tier — a Tier 3 story denied for a missing SP record, a 'done' story
denied for an unmeasured AC — and none of them said which claim bound the
operator: the tier was computed, used as a condition, and never shown.

The probes drive the shipped validators on throwaway projects. The control
(`--broken`) extracts the pre-change tree from git and runs the same probes
there, so the low score is measured rather than asserted.

Probe 5 is the check that would have caught the dead name: a census over the
engine's public functions, where a caller anywhere in the shipped tree counts as
a binding. It is what turned the docstring's claim into a measured one.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "rigor_label_binding_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE / "hooks"))
sys.path.insert(0, str(TREE / "hooks" / "engine"))

from engine.modules import blackboard as _bb  # noqa: E402,F401  (module import order)


def _story(*, tier: int, status: str, measured: bool = False) -> str:
    return (
        "# Story: S-001 — Rigor label fixture\n\n"
        f"- **Status:** {status}\n"
        f"- **Rigor Tier:** {tier}\n"
        "- **Story key:** S-001\n\n"
        "## Acceptance Criteria\n\n"
        "- [AC-001] **Given** a fixture **When** it is validated **Then** it answers\n"
        "  - Experiment: —\n"
        "  - Type: user-evaluable\n"
        f"  - Measured: {'true' if measured else 'false'}\n"
        "  - Verify: manual\n"
        "  - [HYPOTHESIS]\n\n"
        "## Technical Tasks\n\n"
        "- [ ] Task 1: wire it (AC: AC-001)\n\n"
        "## Definition of Done\n\n"
        "- [DoD-001] Done\n"
        "  - Verify: manual\n"
    )


def _chain_reason(tier: int, status: str) -> str:
    from engine.modules import story_quality as sq
    with tempfile.TemporaryDirectory(prefix="rigor-label-") as root:
        for rel in ("docs/development/stories", "docs/development",
                    "docs/quality"):
            pathlib.Path(root, rel).mkdir(parents=True, exist_ok=True)
        ok, reason = sq._validate_methodology_chain(
            _story(tier=tier, status=status),
            "docs/development/stories/S-001.md", root)
    return "" if ok else reason


def _probe_tier3_review() -> tuple[bool, str]:
    reason = _chain_reason(3, "review")
    ok = bool(reason) and "Tier 3" in reason
    return ok, reason[:120] or "no refusal produced"


def _probe_tier2_review() -> tuple[bool, str]:
    reason = _chain_reason(2, "review")
    ok = bool(reason) and "Tier 2" in reason
    return ok, reason[:120] or "no refusal produced"


def _probe_tier3_done_no_qr() -> tuple[bool, str]:
    reason = _chain_reason(3, "done")
    ok = bool(reason) and "Tier 3" in reason
    return ok, reason[:120] or "no refusal produced"


def _probe_done_unmeasured() -> tuple[bool, str]:
    from engine.modules import guard
    ok, reason = guard._validate_story_metadata(
        _story(tier=3, status="done", measured=False))
    named = (not ok) and "Tier 3" in reason
    return named, reason[:120]


def _probe_no_dead_engine_entrypoint() -> tuple[bool, str]:
    """Census: every public engine function has a caller in the shipped tree."""
    modules_dir = TREE / "hooks" / "engine" / "modules"
    callers = []
    for pattern in ("hooks/**/*.py", "scripts/**/*.py", "skills/**/*.py"):
        for path in TREE.glob(pattern):
            callers.append(path.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(callers)
    dead = []
    for path in sorted(modules_dir.glob("*.py")):
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):
                continue
            references = len(re.findall(r"\b" + re.escape(node.name) + r"\b", blob))
            if references <= 1:  # the definition itself is the only hit
                dead.append(f"{path.name}:{node.name}")
    return not dead, "; ".join(dead) or "no unreferenced public function"


PROBES = [
    ("tier3 review refusal names Tier 3", _probe_tier3_review),
    ("tier2 review refusal names Tier 2", _probe_tier2_review),
    ("tier3 done refusal names Tier 3", _probe_tier3_done_no_qr),
    ("done-but-unmeasured refusal names Tier 3", _probe_done_unmeasured),
    ("no public engine function is unreferenced", _probe_no_dead_engine_entrypoint),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:  # a crashed probe is a failed probe
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _write_samples(results: list[dict], target: str) -> None:
    path = pathlib.Path(target)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                 "impl": r["impl"]}) + "\n")


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    """Run the same file against the pre-change tree extracted from HEAD."""
    with tempfile.TemporaryDirectory(prefix="rigor-label-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks", "scripts",
                                  "skills"], cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        extract = subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                                 capture_output=True)
        if extract.returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__)),
                                "--no-samples"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("rigor_label_binding_rate="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe to this path")
    ap.add_argument("--no-samples", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()

    results = run()
    if args.samples:
        _write_samples(results, args.samples)
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"rigor_label_binding_rate={_score(results)}")
    # The printed number is the verdict; the control must report a low score.
    return 0


if __name__ == "__main__":
    sys.exit(main())
