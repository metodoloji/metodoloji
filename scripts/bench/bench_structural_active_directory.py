#!/usr/bin/env python3
"""bench_structural_active_directory — can a nested STRUCT declaration back a story?

    python3 scripts/bench/bench_structural_active_directory.py --samples docs/experiments/E-624/raw/samples.jsonl
    python3 scripts/bench/bench_structural_active_directory.py --broken   # rule-7 control

Probes:
  1. the write helper ignores an archived-only declaration
  2. the story gate refuses an archived-only declaration naming the active directory
  3. an active declaration plus an archived duplicate backs the story
  4. two active declarations for one id are still refused as ambiguous
  5. an active top-level declaration still backs the story
  6. JEV story scope ignores an archived-only declaration
  7. JEV story scope reads the active declaration when an archived duplicate exists

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the story
gate and JEV restricted STRUCT resolution to the active declaration directory.

The metric is `structural_active_directory_validity`.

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
THRESHOLD = "structural_active_directory_validity == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

TABLE = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
| AC-002 | ✅ passed | STRUCT-001 | agent-verifiable | true | test |
"""

JEV_STORY = """# Story: S-901 — fixture

- **Rigor Tier:** 2

## Acceptance Criteria

- [AC-001] **Given** a declared path **When** read **Then** scoped
  - Experiment: STRUCT-001
  - Type: agent-verifiable
  - Measured: false
  - Verify: `true`
"""

PROBE_NAMES = (
    "write helper ignores an archived-only declaration",
    "story gate refuses an archived-only declaration naming the active directory",
    "active declaration plus archived duplicate backs the story",
    "two active declarations for one id are refused as ambiguous",
    "active top-level declaration still backs the story",
    "JEV story scope ignores an archived-only declaration",
    "JEV story scope reads the active declaration beside an archived duplicate",
)

_CALL_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "op, root, arg = sys.argv[2], sys.argv[3], sys.argv[4]\n"
    "if op == 'jev':\n"
    "    sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent / 'scripts'))\n"
    "    import jev\n"
    "    story, err = jev.story_from_text(\n"
    "        pathlib.Path(arg).read_text(encoding='utf-8'),\n"
    "        pathlib.Path('S-901.md'), pathlib.Path(root))\n"
    "    out = story.get('code_scope') if story else None\n"
    "else:\n"
    "    from modules import guard\n"
    "    if op == 'helper':\n"
    "        out = guard.find_structural_declaration(arg, root=root)\n"
    "    else:\n"
    "        out = guard._dangling_structural_reason(arg, root)\n"
    "print(json.dumps(out))\n"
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
    for rel, body in files.items():
        path = d / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    (project / "story.md").write_text(JEV_STORY, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path,
          op: str, arg: str):
    proc = subprocess.run(
        [sys.executable, "-c", _CALL_CODE, str(tree / "hooks" / "engine"),
         op, str(project), arg],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-active-"))
    try:
        decl = _declaration()

        p = _project(tmp, "archived-write", {
            "archive/STRUCT-001.md": decl})
        out = _call(tree, p, "helper", "src/app.ts")
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False,
            f"out={str(out)[:150]!r}")

        p = _project(tmp, "archived-story", {
            "archive/STRUCT-001.md": decl})
        reason = str(_call(tree, p, "story", TABLE) or "")
        add(PROBE_NAMES[1],
            "active directory" in reason and "archived" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "active-and-archived", {
            "STRUCT-001.md": decl,
            "archive/STRUCT-001.md": decl})
        reason = _call(tree, p, "story", TABLE)
        add(PROBE_NAMES[2], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "duplicate-active", {
            "STRUCT-001.md": decl,
            "STRUCT-001-copy.md": decl})
        reason = str(_call(tree, p, "story", TABLE) or "")
        add(PROBE_NAMES[3],
            "2 declarations" in reason and "STRUCT-001.md" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "active-story", {"STRUCT-001.md": decl})
        reason = _call(tree, p, "story", TABLE)
        add(PROBE_NAMES[4], reason == "", f"reason={str(reason)[:160]!r}")

        story_file = str(p / "story.md")
        p = _project(tmp, "archived-jev", {
            "archive/STRUCT-001.md": decl})
        scope = _call(tree, p, "jev", story_file)
        add(PROBE_NAMES[5], scope == "", f"scope={scope!r}")

        p = _project(tmp, "active-jev", {
            "STRUCT-001.md": decl,
            "archive/STRUCT-001.md": decl})
        scope = _call(tree, p, "jev", str(p / "story.md"))
        add(PROBE_NAMES[6], scope == "src/**", f"scope={scope!r}")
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
                tempfile.mkdtemp(prefix="struct-active-base-")))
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
    print(f"structural_active_directory_validity={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
