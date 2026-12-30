#!/usr/bin/env python3
"""bench_structural_bench_exclusion — can a STRUCT Scope claim a measurement bench?

    python3 scripts/bench/bench_structural_bench_exclusion.py --samples docs/experiments/E-621/raw/samples.jsonl
    python3 scripts/bench/bench_structural_bench_exclusion.py --broken   # rule-7 control

Probes:
  1. the write helper refuses a scripts/bench/** Scope and names the bench rule
  2. a wider scripts/** Scope is refused for a non-bench target it covers
  3. the story gate refuses a scripts/bench/** Scope and names the bench rule
  4. the story gate refuses a wider scripts/** Scope
  5. guard() still denies a bench write under a bench-claiming declaration
  6. a valid src/** declaration still allows the src write with a warning
  7. a valid src/** declaration still backs the story
  8. a declaration listing src/** and scripts/bench/** is refused for src

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
declaration body rejected any Scope glob that matches a measurement bench path.

The metric is `structural_bench_exclusion_validity`.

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
THRESHOLD = "structural_bench_exclusion_validity == 1.0"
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

PROBE_NAMES = (
    "write helper refuses a scripts/bench/** Scope naming the bench rule",
    "wider scripts/** Scope is refused for a non-bench target",
    "story gate refuses a scripts/bench/** Scope naming the bench rule",
    "story gate refuses a wider scripts/** Scope",
    "guard() still denies a bench write under a bench-claiming declaration",
    "valid src/** declaration still allows the src write with a warning",
    "valid src/** declaration still backs the story",
    "src/** plus scripts/bench/** Scope is refused for src",
)

_CALL_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "op, root, arg = sys.argv[2], sys.argv[3], sys.argv[4]\n"
    "if op == 'helper':\n"
    "    out = guard.find_structural_declaration(arg, root=root)\n"
    "elif op == 'story':\n"
    "    out = guard._dangling_structural_reason(arg, root)\n"
    "else:\n"
    "    out = guard.guard({'tool_name': 'file_editor',\n"
    "                       'tool_input': {'path': arg,\n"
    "                                     'content': 'export const x = 1;\\n'}})\n"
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


def _project(root: pathlib.Path, name: str, scope: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(_declaration(scope), encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-bench-excl-"))
    try:
        p = _project(tmp, "bench-scope", "scripts/bench/**")
        out = _call(tree, p, "helper", "scripts/bench/x.py")
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False
            and "scripts/bench/**" in detail and "bench" in detail,
            detail[:180])

        p = _project(tmp, "scripts-wide", "scripts/**")
        out = _call(tree, p, "helper", "scripts/tool.py")
        detail = str(out)
        add(PROBE_NAMES[1],
            isinstance(out, list) and out[0] is False
            and "scripts/**" in detail and "bench" in detail,
            detail[:180])

        p = _project(tmp, "bench-story", "scripts/bench/**")
        reason = str(_call(tree, p, "story", TABLE) or "")
        add(PROBE_NAMES[2],
            "scripts/bench/**" in reason and "bench" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "wide-story", "scripts/**")
        reason = str(_call(tree, p, "story", TABLE) or "")
        add(PROBE_NAMES[3],
            "scripts/**" in reason and "bench" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "bench-write", "scripts/bench/**")
        res = _call(tree, p, "write", "scripts/bench/bench_x.py")
        add(PROBE_NAMES[4],
            isinstance(res, dict) and res.get("decision") == "deny",
            f"decision={res.get('decision') if isinstance(res, dict) else res}")

        p = _project(tmp, "valid-src", "src/**")
        res = _call(tree, p, "write", "src/app.ts")
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[5],
            isinstance(res, dict) and res.get("decision") == "allow" and warn,
            f"decision={res.get('decision') if isinstance(res, dict) else res} "
            f"warn={warn}")

        p = _project(tmp, "valid-story", "src/**")
        reason = _call(tree, p, "story", TABLE)
        add(PROBE_NAMES[6], reason == "", f"reason={str(reason)[:140]!r}")

        p = _project(tmp, "mixed-scope", "src/**, scripts/bench/**")
        out = _call(tree, p, "helper", "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[7],
            isinstance(out, list) and out[0] is False
            and "scripts/bench/**" in detail and "bench" in detail,
            detail[:180])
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
                tempfile.mkdtemp(prefix="struct-bench-excl-base-")))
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
    print(f"structural_bench_exclusion_validity={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
