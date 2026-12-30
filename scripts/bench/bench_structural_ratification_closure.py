#!/usr/bin/env python3
"""bench_structural_ratification_closure — must a done story cite a ratified declaration?

    python3 scripts/bench/bench_structural_ratification_closure.py --samples docs/experiments/E-634/raw/samples.jsonl
    python3 scripts/bench/bench_structural_ratification_closure.py --broken   # rule-7 control

Probes:
  1. the closing-story helper refuses a done story citing a declared declaration
  2. the closing-story helper allows a review story citing a declared declaration
  3. the closing-story helper allows a backlog story citing a declared declaration
  4. the closing-story helper allows a done story citing a ratified declaration with APPROVED QR
  5. the closing-story helper ignores a done story with no STRUCT reference
  6. the closing-story helper refuses a done story citing a ratified declaration with REJECTED QR
  7. the story quality gate denies a done story citing a declared declaration
  8. the story quality gate allows a review story citing a declared declaration

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
closing-story ratification check existed.

The metric is `structural_ratification_closure_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "structural_ratification_closure_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBE_NAMES = (
    "closing helper refuses done story with declared declaration",
    "closing helper allows review story with declared declaration",
    "closing helper allows backlog story with declared declaration",
    "closing helper allows done story with ratified APPROVED declaration",
    "closing helper ignores done story with no STRUCT reference",
    "closing helper refuses done story with ratified REJECTED QR",
    "story quality gate denies done story with declared declaration",
    "story quality gate allows review story with declared declaration",
)

STORY = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | {status} |
| Rigor Tier | 1 |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | {experiment} | agent-verifiable | true | build |
"""

_CALL_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard, story_quality\n"
    "mode, root = sys.argv[2], pathlib.Path(sys.argv[3])\n"
    "story = pathlib.Path(sys.argv[4]).read_text(encoding='utf-8')\n"
    "if mode == 'closing':\n"
    "    out = guard._closing_story_structural_reason(story, str(root))\n"
    "elif mode == 'gate':\n"
    "    sd = root / 'docs/development/stories'\n"
    "    sd.mkdir(parents=True, exist_ok=True)\n"
    "    (sd / 'S-900.md').write_text(story, encoding='utf-8')\n"
    "    out = story_quality._check_all_stories_quality(str(root), 'COMMIT')\n"
    "else:\n"
    "    out = None\n"
    "print(json.dumps(out))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(status: str, reviewed_by: str = "") -> str:
    return ("# Structural Scope: STRUCT-001 — fixture\n"
            f"- **Status:** {status}\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            + (f"- **Reviewed-By:** {reviewed_by}\n" if reviewed_by else ""))


def _project(root: pathlib.Path, name: str, declaration: str,
             qr_status: str | None = None) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    if qr_status is not None:
        q = project / "docs" / "quality"
        q.mkdir(parents=True, exist_ok=True)
        (q / "QR-001.md").write_text(
            f"# Quality Review: QR-001\n\n- **Status:** {qr_status}\n",
            encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, mode: str,
          story_text: str):
    story_file = project / "probe-story.md"
    story_file.write_text(story_text, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _CALL_CODE, str(tree / "hooks" / "engine"),
         mode, str(project), str(story_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project),
        env=_env(project))
    try:
        return json.loads(proc.stdout or "null")
    except ValueError:
        return proc.stderr


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-closure-"))
    try:
        declared = _declaration("declared")
        ratified_ok = _declaration("ratified", "QR-001")

        p = _project(tmp, "done-declared", declared)
        story = STORY.format(status="done", experiment="STRUCT-001")
        reason = str(_call(tree, p, "closing", story) or "")
        add(PROBE_NAMES[0],
            "STRUCT-001" in reason and "declared" in reason
            and "ratified" in reason and "Reviewed-By" in reason,
            f"reason={reason[:180]!r}")

        for index, status in ((1, "review"), (2, "backlog")):
            p = _project(tmp, f"{status}-declared", declared)
            story = STORY.format(status=status, experiment="STRUCT-001")
            reason = _call(tree, p, "closing", story)
            add(PROBE_NAMES[index], reason == "",
                f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "done-ratified", ratified_ok, qr_status="APPROVED")
        story = STORY.format(status="done", experiment="STRUCT-001")
        reason = _call(tree, p, "closing", story)
        add(PROBE_NAMES[3], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "done-none", ratified_ok, qr_status="APPROVED")
        story = STORY.format(status="done", experiment="E-404")
        reason = _call(tree, p, "closing", story)
        add(PROBE_NAMES[4], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "done-rejected", ratified_ok, qr_status="REJECTED")
        story = STORY.format(status="done", experiment="STRUCT-001")
        reason = str(_call(tree, p, "closing", story) or "")
        add(PROBE_NAMES[5],
            "QR-001" in reason and "not APPROVED" in reason,
            f"reason={reason[:180]!r}")

        p = _project(tmp, "gate-done", declared)
        story = STORY.format(status="done", experiment="STRUCT-001")
        res = _call(tree, p, "gate", story)
        reason = str((res or {}).get("reason") or "") if isinstance(res, dict) else ""
        add(PROBE_NAMES[6],
            isinstance(res, dict) and res.get("decision") == "deny"
            and "Structural reference failed" in reason
            and "ratified" in reason,
            f"res={str(res)[:180]}")

        p = _project(tmp, "gate-review", declared)
        story = STORY.format(status="review", experiment="STRUCT-001")
        res = _call(tree, p, "gate", story)
        add(PROBE_NAMES[7],
            isinstance(res, dict) and res.get("decision") == "allow",
            f"res={str(res)[:180]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return results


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
                tempfile.mkdtemp(prefix="struct-closure-base-")))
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
    print(f"structural_ratification_closure_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
