#!/usr/bin/env python3
"""bench_structural_duplicate_fields — does a second bullet field of the same name count?

    python3 scripts/bench/bench_structural_duplicate_fields.py --samples docs/experiments/E-645/raw/samples.jsonl
    python3 scripts/bench/bench_structural_duplicate_fields.py --broken   # rule-7 control

Probes:
  1. write helper refuses a declaration with two Status bullets
  2. story gate refuses the same duplicate Status declaration
  3. guard.guard denies the write for the same duplicate Status declaration
  4. write helper refuses a declaration with two Scope bullets (second claims a bench)
  5. story gate refuses the same duplicate Scope declaration
  6. write helper refuses a declaration with two Justification bullets
  7. closing helper refuses a done story whose declaration has ratified then declared Status
  8. a fenced duplicate field does not reject a valid declaration
  9. a plain valid declaration still allows the write
 10. a plain valid declaration still backs the story

`--broken` runs the same probes against CONTROL_BASE 4061d105, before
duplicate declaration fields were refused.

The metric is `structural_duplicate_field_accuracy`.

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
THRESHOLD = "structural_duplicate_field_accuracy == 1.0"
CONTROL_BASE = "4061d10525e411fb9dd8e1d89c9505d5142db743"

STORY = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
"""

CLOSING_STORY = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | done |
| Rigor Tier | 1 |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
"""

PROBE_NAMES = (
    "write helper refuses duplicate Status",
    "story gate refuses duplicate Status",
    "guard.guard denies duplicate Status",
    "write helper refuses duplicate Scope",
    "story gate refuses duplicate Scope",
    "write helper refuses duplicate Justification",
    "closing helper refuses duplicated Status declaration",
    "fenced duplicate field does not reject valid declaration",
    "plain valid declaration allows the write",
    "plain valid declaration backs the story",
)

REAL_JUSTIFICATION = "Scaffold only: no path here asserts anything measurable."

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

_CLOSING_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._closing_story_structural_reason(sys.argv[3], sys.argv[2])))\n"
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


def _declaration(extra: str = "",
                 status: str = "declared",
                 scope: str = "src/**",
                 justification: str = REAL_JUSTIFICATION,
                 reviewed_by: str = "") -> str:
    body = ("# Structural Scope: STRUCT-001 — fixture\n"
            f"- **Status:** {status}\n"
            f"- **Justification:** {justification}\n"
            f"- **Scope:** {scope}\n"
            "- **Declared:** 21.10.2026\n")
    if reviewed_by:
        body += f"- **Reviewed-By:** {reviewed_by}\n"
    return body + extra


def _project(root: pathlib.Path, name: str, body: str,
             qr: bool = False) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(body, encoding="utf-8")
    (project / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    if qr:
        q = project / "docs" / "quality"
        q.mkdir(parents=True, exist_ok=True)
        (q / "QR-001.md").write_text(
            "# Quality Review: QR-001\n\n- **Status:** APPROVED\n",
            encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-duplicate-fields-"))
    try:
        dup_status = _declaration(extra="- **Status:** draft\n")
        p = _project(tmp, "dup-status-helper", dup_status)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False
            and "Status" in detail and "more than once" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "dup-status-story", dup_status)
        reason = str(_call(tree, p, _REASON_CODE, STORY) or "")
        add(PROBE_NAMES[1],
            "Status" in reason and "more than once" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "dup-status-write", dup_status)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[2],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={str(out)[:180]}")

        dup_scope = _declaration(extra="- **Scope:** scripts/bench/**\n")
        p = _project(tmp, "dup-scope-helper", dup_scope)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[3],
            isinstance(out, list) and out[0] is False
            and "Scope" in detail and "more than once" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "dup-scope-story", dup_scope)
        reason = str(_call(tree, p, _REASON_CODE, STORY) or "")
        add(PROBE_NAMES[4],
            "Scope" in reason and "more than once" in reason,
            f"reason={reason[:170]!r}")

        dup_just = _declaration(
            extra="- **Justification:** A second justification line claiming "
                  "that these paths still assert nothing measurable.\n")
        p = _project(tmp, "dup-just-helper", dup_just)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[5],
            isinstance(out, list) and out[0] is False
            and "Justification" in detail and "more than once" in detail,
            f"out={detail[:180]}")

        dup_ratified = _declaration(
            status="ratified", reviewed_by="QR-001",
            extra="- **Status:** declared\n")
        p = _project(tmp, "dup-closing", dup_ratified, qr=True)
        reason = str(_call(tree, p, _CLOSING_CODE, CLOSING_STORY) or "")
        add(PROBE_NAMES[6],
            "Status" in reason and "more than once" in reason,
            f"reason={reason[:170]!r}")

        fenced_dup = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "- **Status:** declared\n"
            f"- **Justification:** {REAL_JUSTIFICATION}\n"
            "- **Scope:** src/**\n"
            "- **Declared:** 21.10.2026\n"
            "```markdown\n"
            "- **Status:** draft\n"
            "```\n"
        )
        p = _project(tmp, "fenced-dup", fenced_dup)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[7],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        valid = _declaration()
        p = _project(tmp, "valid-write", valid)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[8],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "valid-story", valid)
        reason = _call(tree, p, _REASON_CODE, STORY)
        add(PROBE_NAMES[9], reason == "", f"reason={str(reason)[:160]!r}")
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
                tempfile.mkdtemp(prefix="struct-duplicate-fields-base-")))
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
    print(f"structural_duplicate_field_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
