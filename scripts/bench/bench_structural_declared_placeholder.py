#!/usr/bin/env python3
"""bench_structural_declared_placeholder — can an unfilled Declared field grant a scope?

    python3 scripts/bench/bench_structural_declared_placeholder.py --samples docs/experiments/E-642/raw/samples.jsonl
    python3 scripts/bench/bench_structural_declared_placeholder.py --broken   # rule-7 control

Probes:
  1. write helper denies a declaration with the template Declared placeholder
  2. story gate refuses the same declaration
  3. guard.guard denies the write for the same declaration
  4. a declaration with a real Declared date still allows the write
  5. a declaration with a real Declared date still backs the story
  6. a declaration with no Declared field still allows the write
  7. a declaration with no Declared field still backs the story
  8. a filled template with its comments still allows the write
  9. the filled template still backs the story

`--broken` runs the same probes against CONTROL_BASE 4061d105, before the
Declared template placeholder was refused.

The metric is `structural_declared_placeholder_accuracy`.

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
THRESHOLD = "structural_declared_placeholder_accuracy == 1.0"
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
    "write helper denies template Declared placeholder",
    "story gate refuses template Declared placeholder",
    "guard.guard denies template Declared placeholder",
    "real Declared date still allows the write",
    "real Declared date still backs the story",
    "missing Declared field still allows the write",
    "missing Declared field still backs the story",
    "filled template with comments allows the write",
    "filled template with comments backs the story",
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


def _declaration(declared_line: str = "- **Declared:** <DD.MM.YYYY>") -> str:
    lines = [
        "# Structural Scope: STRUCT-001 — fixture",
        "",
        "- **Status:** declared",
        f"- **Justification:** {REAL_JUSTIFICATION}",
        "- **Scope:** src/**",
    ]
    if declared_line:
        lines.append(declared_line)
    return "\n".join(lines) + "\n"


def _filled_template(tree: pathlib.Path) -> str:
    path = tree / "docs" / "development" / "structural" / "_template_STRUCT.md"
    text = path.read_text(encoding="utf-8")
    body = text.split("## What a reviewer must check")[0]
    body = body.replace("STRUCT-NNN — <what this covers>", "STRUCT-001 — scaffold")
    body = body.replace("- **Status:** declared | ratified", "- **Status:** declared")
    body = body.replace(
        "- **Justification:** <at least 40 characters. What makes these paths "
        "non-empirical?\n  Name the experiment that owns the measurable claims "
        "of this slice, if one exists.>",
        "- **Justification:** Scaffold only: manifest and config with no "
        "measurable claim; the measurable claims live in E-004.")
    body = body.replace(
        "- **Scope:** <globs, comma or space separated, e.g. src/**, "
        "package.json, tsconfig.json>",
        "- **Scope:** src/**")
    body = body.replace("- **Declared:** <DD.MM.YYYY>", "- **Declared:** 21.10.2026")
    body = body.replace(
        "- **Reviewed-By:** <QR-<digits> naming an existing QR record whose "
        "Status is APPROVED;\n  required when ratified, empty while declared>",
        "- **Reviewed-By:**")
    return body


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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-declared-placeholder-"))
    try:
        placeholder = _declaration()
        p = _project(tmp, "placeholder-helper", placeholder)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False
            and "Declared" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "placeholder-story", placeholder)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1],
            "Declared" in reason and "placeholder" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "placeholder-write", placeholder)
        out = _call(tree, p, _WRITE_CODE)
        detail = str(out)
        add(PROBE_NAMES[2],
            isinstance(out, dict) and out.get("decision") == "deny"
            and "Declared" in detail,
            f"out={detail[:200]}")

        real = _declaration("- **Declared:** 21.10.2026")
        p = _project(tmp, "real-write", real)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[3],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "real-story", real)
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[4], reason == "", f"reason={str(reason)[:160]!r}")

        missing = _declaration("")
        p = _project(tmp, "missing-write", missing)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[5],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "missing-story", missing)
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[6], reason == "", f"reason={str(reason)[:160]!r}")

        filled = _filled_template(tree)
        p = _project(tmp, "template-write", filled)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[7],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "template-story", filled)
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[8], reason == "", f"reason={str(reason)[:160]!r}")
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
                tempfile.mkdtemp(prefix="struct-declared-placeholder-base-")))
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
    print(f"structural_declared_placeholder_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
