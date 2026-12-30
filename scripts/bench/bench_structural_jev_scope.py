#!/usr/bin/env python3
"""bench_structural_jev_scope — does JEV resolve a STRUCT scope like the gates?

    python3 scripts/bench/bench_structural_jev_scope.py --samples docs/experiments/E-620/raw/samples.jsonl
    python3 scripts/bench/bench_structural_jev_scope.py --broken   # rule-7 control

Probes:
  1. the exact STRUCT-051.md declaration supplies the story Code Scope
  2. the slugged STRUCT-051-scaffold.md declaration supplies the Code Scope
  3. a multi-line Scope bullet keeps its continuation line
  4. a slugged declaration with a multi-line Scope resolves both globs
  5. a backticked Scope value is stripped to the globs
  6. two declarations claiming STRUCT-051 resolve to no scope (no guess)
  7. a missing declaration resolves to no scope
  8. an explicit story Code Scope field still wins over the declaration

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the JEV
story advisory resolved STRUCT declarations by record id and read multi-line
Scope fields.

The metric is `structural_jev_resolution_accuracy`.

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
THRESHOLD = "structural_jev_resolution_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

STORY = """# Story: S-901 — fixture

- **Rigor Tier:** 2

## Acceptance Criteria

- [AC-001] **Given** a declared path **When** read **Then** scoped
  - Experiment: STRUCT-051
  - Type: agent-verifiable
  - Measured: false
  - Verify: `true`
"""

STORY_SCOPED = STORY.replace("- **Rigor Tier:** 2",
                             "- **Rigor Tier:** 2\n- **Code Scope:** web/**")

PROBE_NAMES = (
    "exact STRUCT-051.md supplies the Code Scope",
    "slugged STRUCT-051-scaffold.md supplies the Code Scope",
    "multi-line Scope keeps its continuation line",
    "slugged multi-line Scope resolves both globs",
    "backticked Scope value is stripped",
    "two declarations claiming one id resolve to no scope",
    "missing declaration resolves to no scope",
    "explicit story Code Scope wins over the declaration",
)

_JEV_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import jev\n"
    "story_text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "story, err = jev.story_from_text(story_text, pathlib.Path('S-901.md'),\n"
    "                                 pathlib.Path(sys.argv[2]))\n"
    "print(json.dumps({'scope': story.get('code_scope') if story else None,\n"
    "                  'error': err}))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(scope: str = "src/**") -> str:
    return ("# Structural Scope\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything "
            "measurable.\n"
            f"- **Scope:** {scope}\n")


def _project(root: pathlib.Path, name: str,
             files: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    for filename, body in files.items():
        (d / filename).write_text(body, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path,
          story: str) -> tuple[str, str]:
    story_file = project / "story.md"
    story_file.write_text(story, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _JEV_CODE, str(tree / "hooks" / "scripts"),
         str(project), str(story_file)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project),
        env=_env(project))
    try:
        payload = json.loads(proc.stdout or "null") or {}
    except ValueError:
        return "", (proc.stderr or proc.stdout)[:200]
    return str(payload.get("scope") or ""), str(payload.get("error") or "")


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


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-jev-scope-"))
    try:
        cases = [
            (0, "exact", {"STRUCT-051.md": _declaration()}, STORY, "src/**"),
            (1, "slugged", {"STRUCT-051-scaffold.md": _declaration()},
             STORY, "src/**"),
            (2, "multiline", {
                "STRUCT-051.md": _declaration("src/**, \n  package.json")},
             STORY, "src/**, package.json"),
            (3, "slug-multiline", {
                "STRUCT-051-scaffold.md":
                    _declaration("src/**, \n  package.json")},
             STORY, "src/**, package.json"),
            (4, "backticked", {
                "STRUCT-051.md": _declaration("`src/**`")},
             STORY, "src/**"),
            (5, "duplicate", {
                "STRUCT-051.md": _declaration(),
                "STRUCT-051-copy.md": _declaration()},
             STORY, ""),
            (6, "missing", {}, STORY, ""),
            (7, "story-scope", {
                "STRUCT-051.md": _declaration("src/**")},
             STORY_SCOPED, "web/**"),
        ]
        for index, name, files, story, expected in cases:
            project = _project(tmp, name, files)
            scope, error = _call(tree, project, story)
            add(PROBE_NAMES[index], scope == expected and not error,
                f"scope={scope!r} error={error[:80]!r}")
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
                tempfile.mkdtemp(prefix="struct-jev-scope-base-")))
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
    print(f"structural_jev_resolution_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
