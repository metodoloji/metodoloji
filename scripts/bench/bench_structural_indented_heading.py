#!/usr/bin/env python3
"""bench_structural_indented_heading — does an indented ATX heading count as the declaration heading?

    python3 scripts/bench/bench_structural_indented_heading.py --samples docs/experiments/E-644/raw/samples.jsonl
    python3 scripts/bench/bench_structural_indented_heading.py --broken   # rule-7 control

Probes:
  1. write helper refuses a two-space-indented heading naming STRUCT-999
  2. story gate refuses the same indented heading declaration
  3. guard.guard denies the write for the same indented heading declaration
  4. `_struct_heading_reason` flags a one-space-indented mismatched heading
  5. `_struct_heading_reason` flags a three-space-indented mismatched heading
  6. `_struct_heading_reason` accepts a two-space-indented matching heading
  7. write gate allows a two-space-indented matching heading
  8. `_struct_heading_reason` ignores a four-space-indented mismatched heading
  9. unindented mismatched heading is still refused
 10. plain valid declaration still allows the write

`--broken` runs the same probes against CONTROL_BASE 4061d105, before an
indented ATX heading was read by the heading identity check.

The metric is `structural_indented_heading_accuracy`.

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
THRESHOLD = "structural_indented_heading_accuracy == 1.0"
CONTROL_BASE = "4061d10525e411fb9dd8e1d89c9505d5142db743"

TABLE = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
"""

PROBE_NAMES = (
    "write helper refuses two-space-indented mismatched heading",
    "story gate refuses indented mismatched heading",
    "guard.guard denies indented mismatched heading",
    "_struct_heading_reason flags one-space-indented mismatch",
    "_struct_heading_reason flags three-space-indented mismatch",
    "_struct_heading_reason accepts indented matching heading",
    "write gate allows indented matching heading",
    "_struct_heading_reason ignores four-space-indented heading",
    "unindented mismatched heading is still refused",
    "plain valid declaration still allows the write",
)

_HELPER_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard.find_structural_declaration(sys.argv[3], root=sys.argv[2])))\n"
)

_REASON_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._dangling_structural_reason(sys.argv[3], sys.argv[2])))\n"
)

_HEADING_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "print(json.dumps(guard._struct_heading_reason(text, 'STRUCT-001')))\n"
)

_WRITE_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules.guard import guard\n"
    "res = guard({'tool_name': 'file_editor',\n"
    "             'tool_input': {'path': 'src/app.ts',\n"
    "                           'content': 'export const x = 1;\\n'}})\n"
    "print(json.dumps(res))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(heading: str = "# Structural Scope: STRUCT-001 — fixture") -> str:
    return (f"{heading}\n"
            "\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            "- **Declared:** 21.10.2026\n")


def _project(root: pathlib.Path, name: str, body: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(body, encoding="utf-8")
    (project / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, code: str, *args: str):
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tree / "hooks" / "engine"),
         str(project), *args],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-indented-heading-"))
    try:
        wrong_two = _declaration("  # Structural Scope: STRUCT-999 — wrong")
        p = _project(tmp, "wrong-helper", wrong_two)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False
            and "STRUCT-999" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "wrong-story", wrong_two)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1],
            "STRUCT-999" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "wrong-write", wrong_two)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[2],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={str(out)[:180]}")

        for index, indent in ((3, " "), (4, "   ")):
            body = _declaration(f"{indent}# Structural Scope: STRUCT-999 — wrong")
            p = _project(tmp, f"wrong-{index}", body)
            path = p / "docs/development/structural/STRUCT-001.md"
            reason = str(_call(tree, p, _HEADING_CODE, str(path)) or "")
            add(PROBE_NAMES[index],
                "STRUCT-999" in reason,
                f"reason={reason[:170]!r}")

        matching = _declaration("  # Structural Scope: STRUCT-001 — fixture")
        p = _project(tmp, "match-reason", matching)
        path = p / "docs/development/structural/STRUCT-001.md"
        reason = _call(tree, p, _HEADING_CODE, str(path))
        add(PROBE_NAMES[5], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "match-write", matching)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[6],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        code_block = _declaration(
            "    # Structural Scope: STRUCT-999 — indented code example")
        p = _project(tmp, "code-block", code_block)
        path = p / "docs/development/structural/STRUCT-001.md"
        reason = _call(tree, p, _HEADING_CODE, str(path))
        add(PROBE_NAMES[7], reason == "", f"reason={str(reason)[:160]!r}")

        plain_wrong = _declaration("# Structural Scope: STRUCT-999 — wrong")
        p = _project(tmp, "plain-wrong", plain_wrong)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[8],
            isinstance(out, list) and out[0] is False
            and "STRUCT-999" in detail,
            f"out={detail[:180]}")

        valid = _declaration()
        p = _project(tmp, "valid", valid)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[9],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")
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
                tempfile.mkdtemp(prefix="struct-indented-heading-base-")))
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
    print(f"structural_indented_heading_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
