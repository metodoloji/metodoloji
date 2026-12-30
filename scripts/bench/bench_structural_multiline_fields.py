#!/usr/bin/env python3
"""bench_structural_multiline_fields — are wrapped STRUCT fields read whole?

    python3 scripts/bench/bench_structural_multiline_fields.py --samples docs/experiments/E-614/raw/samples.jsonl
    python3 scripts/bench/bench_structural_multiline_fields.py --broken   # rule-7 control

Probes:
  1. a declaration whose Justification first line is short but whose indented
     continuation reaches 40 characters is allowed with a warning
  2. a Scope glob on an indented continuation line still covers the target
  3. a genuinely short wrapped Justification reports the joined character count
  4. an unindented line ends the field and does not join Justification
  5. a single-line valid declaration still allows with its warning

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
multi-line field parser (and the structural diagnosis) existed.

The metric is `structural_multiline_field_accuracy`.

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
THRESHOLD = "structural_multiline_field_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

VALID = """# Structural Scope: STRUCT-001 — Application skeleton

- **Status:** declared
- **Justification:** Scaffold only: manifest, TypeScript config and an app root that renders
  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.
- **Scope:** src/**, package.json, tsconfig.json
- **Declared:** 21.10.2026
- **Reviewed-By:**
"""

WRAPPED_JUSTIFICATION = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** Scaffold only.\n"
    "  Manifest, TypeScript config and an app root that render nothing measurable; "
    "claims live in E-004.")

WRAPPED_SCOPE = VALID.replace(
    "**Scope:** src/**, package.json, tsconfig.json",
    "**Scope:** other/**, package.json,\n  src/**, tsconfig.json")

WRAPPED_SHORT = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** Scaffold\n  only.")

UNINDENTED = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** scaffold\nSome long unindented sentence that should not count.")

PROBE_NAMES = (
    "wrapped justification continuation lines count toward the 40 characters",
    "a Scope glob on an indented continuation line covers the target",
    "a genuinely short wrapped justification reports the joined character count",
    "an unindented line ends the field and does not join Justification",
    "single-line valid declaration still allows with its warning",
)

_GUARD_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules.guard import guard\n"
    "res = guard({'tool_name': 'file_editor',\n"
    "             'tool_input': {'path': sys.argv[2],\n"
    "                           'content': 'export const x = 1;\\n'}})\n"
    "print(json.dumps(res))\n"
)


def _env(root: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return env


def _project(root: pathlib.Path, name: str, declaration: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    return project


def _write(tree: pathlib.Path, project: pathlib.Path, target: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _GUARD_CODE, str(tree / "hooks" / "engine"), target],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(project))
    try:
        return json.loads(proc.stdout or "{}")
    except ValueError:
        return {"decision": "error", "reason": proc.stderr}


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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-multiline-"))
    try:
        p = _project(tmp, "wrapped-justification", WRAPPED_JUSTIFICATION)
        res = _write(tree, p, "src/app.ts")
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[0], res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn} "
            f"reason={str(res.get('reason') or '')[:140]!r}")

        p = _project(tmp, "wrapped-scope", WRAPPED_SCOPE)
        res = _write(tree, p, "src/app.ts")
        add(PROBE_NAMES[1], res.get("decision") == "allow",
            f"decision={res.get('decision')} "
            f"reason={str(res.get('reason') or '')[:140]!r}")

        p = _project(tmp, "wrapped-short", WRAPPED_SHORT)
        res = _write(tree, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[2],
            res.get("decision") == "deny" and "14 character(s)" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "unindented", UNINDENTED)
        res = _write(tree, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[3],
            res.get("decision") == "deny" and "8 character(s)" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "valid", VALID)
        res = _write(tree, p, "src/app.ts")
        warn = any("structural scope declared in STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[4], res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn}")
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
                tempfile.mkdtemp(prefix="struct-multiline-base-")))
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
    print(f"structural_multiline_field_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
