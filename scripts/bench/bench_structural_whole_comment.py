#!/usr/bin/env python3
"""bench_structural_whole_comment — do HTML comments outside a field block count?

    python3 scripts/bench/bench_structural_whole_comment.py --samples docs/experiments/E-637/raw/samples.jsonl
    python3 scripts/bench/bench_structural_whole_comment.py --broken   # rule-7 control

Probes:
  1. the write gate refuses a declaration whose field block sits inside an HTML comment
  2. the story gate refuses the same declaration
  3. `_struct_field` returns empty for a commented-out Scope
  4. a commented-out earlier block with scripts/bench/** does not poison a live declaration
  5. a commented heading example naming another id does not break a matching heading
  6. the story gate accepts the declaration with a commented heading example
  7. a commented-out Status leaves the declaration missing its fields
  8. a plain valid declaration still allows the write

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before HTML
comments were stripped from the whole declaration text.

The metric is `structural_whole_comment_accuracy`.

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
THRESHOLD = "structural_whole_comment_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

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
    "write gate refuses declaration whose fields are inside an HTML comment",
    "story gate refuses declaration whose fields are inside an HTML comment",
    "_struct_field returns empty for a commented-out Scope",
    "commented earlier bench scope does not poison a live declaration",
    "commented heading example does not break a matching heading",
    "story gate accepts declaration with a commented heading example",
    "commented-out Status leaves the declaration missing its fields",
    "plain valid declaration still allows the write",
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

_REASON_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._dangling_structural_reason(sys.argv[3], sys.argv[2])))\n"
)

_FIELD_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import scope_gate\n"
    "text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "print(json.dumps(scope_gate._struct_field(text, sys.argv[4])))\n"
)

_COMMENTED_OUT = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "<!--\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
    "-->\n"
)

_LIVE = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _project(root: pathlib.Path, name: str, body: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "STRUCT-001.md"
    path.write_text(body, encoding="utf-8")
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
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-whole-comment-"))
    try:
        p = _project(tmp, "commented-w", _COMMENTED_OUT)
        out = _call(tree, p, _WRITE_CODE)
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={detail[:180]}")

        p = _project(tmp, "commented-s", _COMMENTED_OUT)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1], "STRUCT-001" in reason, f"reason={reason[:170]!r}")

        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[2], value == "", f"value={value!r}")

        old_block = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "<!--\n"
            "- **Status:** declared\n"
            "- **Justification:** Old draft text long enough for the minimum rule.\n"
            "- **Scope:** scripts/bench/**\n"
            "-->\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "old-block", old_block)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[3],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        heading_comment = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "<!-- example heading: ## Structural Scope: STRUCT-999 -->\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "heading-comment", heading_comment)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[4],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "heading-comment-s", heading_comment)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[5], reason == "", f"reason={reason[:170]!r}")

        status_comment = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "<!-- - **Status:** declared -->\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "status-comment", status_comment)
        out = _call(tree, p, _WRITE_CODE)
        detail = str(out)
        add(PROBE_NAMES[6],
            isinstance(out, dict) and out.get("decision") == "deny"
            and "missing" in detail,
            f"out={detail[:200]}")

        p = _project(tmp, "plain", _LIVE)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[7],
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
                tempfile.mkdtemp(prefix="struct-whole-comment-base-")))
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
    print(f"structural_whole_comment_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
