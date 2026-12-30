#!/usr/bin/env python3
"""bench_structural_declaration_diagnosis — does a rejected STRUCT declaration say why?

    python3 scripts/bench/bench_structural_diagnosis.py --samples docs/experiments/E-613/raw/samples.jsonl
    python3 scripts/bench/bench_structural_diagnosis.py --broken   # rule-7 control

Probes:
  1. a valid bullet declaration allows the write and warns, naming the record
  2. a YAML-frontmatter declaration is denied with a diagnostic naming the file,
     the frontmatter format and the template
  3. a draft declaration is denied and the reason names the file and the status
  4. a short justification is denied and the reason reports its length
  5. with no declaration, the deny offers the Structural Scope format and template
  6. an unrelated malformed declaration is not named in the deny reason
  7. a measurement bench deny never offers Structural Scope

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
diagnostic and remedy text existed.

The metric is `structural_declaration_diagnosis_accuracy`.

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
THRESHOLD = "structural_declaration_diagnosis_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

VALID = """# Structural Scope: STRUCT-001 — Application skeleton

- **Status:** declared
- **Justification:** Scaffold only: manifest, TypeScript config and an app root that renders
  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.
- **Scope:** src/**, package.json, tsconfig.json
- **Declared:** 21.10.2026
- **Reviewed-By:**
"""

FRONTMATTER = """---
id: STRUCT-005
status: declared
scope: src/**
justification: "Deterministic signal models and freshness policy; pure domain, no I/O."
declared: 2026-12-28
---
"""

SHORT = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** scaffold")

DRAFT = VALID.replace("**Status:** declared", "**Status:** draft")

BENCH = VALID.replace(
    "**Scope:** src/**, package.json, tsconfig.json",
    "**Scope:** scripts/bench/**")

UNRELATED = FRONTMATTER.replace("scope: src/**", "scope: other/**")

PROBE_NAMES = (
    "valid bullet declaration allows the write with a warning naming the record",
    "YAML-frontmatter declaration is denied naming the file, the format and the template",
    "draft declaration is denied naming the file and the status",
    "short justification is denied reporting its character count",
    "no-declaration deny offers the Structural Scope fields and template",
    "unrelated malformed declaration is not named in the deny reason",
    "measurement bench deny does not offer Structural Scope",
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


def _project(root: pathlib.Path, name: str, declaration: str | None) -> pathlib.Path:
    project = root / name
    project.mkdir(parents=True, exist_ok=True)
    if declaration is not None:
        d = project / "docs" / "development" / "structural"
        d.mkdir(parents=True, exist_ok=True)
        (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    return project


def _write(tree: pathlib.Path, root: pathlib.Path, project: pathlib.Path,
           target: str) -> dict:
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-diagnosis-"))
    try:
        p = _project(tmp, "valid", VALID)
        res = _write(tree, tmp, p, "src/app.ts")
        warn = any("structural scope declared in STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[0], res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn}")

        p = _project(tmp, "frontmatter", FRONTMATTER)
        res = _write(tree, tmp, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[1],
            res.get("decision") == "deny" and "STRUCT-001.md" in reason
            and "YAML frontmatter" in reason and "bullet lines" in reason
            and "_template_STRUCT.md" in reason,
            f"decision={res.get('decision')} reason={reason[:200]!r}")

        p = _project(tmp, "draft", DRAFT)
        res = _write(tree, tmp, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[2],
            res.get("decision") == "deny" and "STRUCT-001.md" in reason
            and "draft" in reason,
            f"decision={res.get('decision')} reason={reason[:200]!r}")

        p = _project(tmp, "short", SHORT)
        res = _write(tree, tmp, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[3],
            res.get("decision") == "deny" and "STRUCT-001.md" in reason
            and "8 character(s)" in reason,
            f"decision={res.get('decision')} reason={reason[:200]!r}")

        p = _project(tmp, "none", None)
        res = _write(tree, tmp, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        tokens = ("Structural Scope", "_template_STRUCT.md", "- **Status:**",
                  "- **Scope:**", "- **Justification:**")
        add(PROBE_NAMES[4],
            res.get("decision") == "deny"
            and all(tok in reason for tok in tokens),
            f"decision={res.get('decision')} missing="
            f"{[tok for tok in tokens if tok not in reason]}")

        p = _project(tmp, "unrelated", UNRELATED)
        res = _write(tree, tmp, p, "src/app.ts")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[5],
            res.get("decision") == "deny" and "STRUCT-001.md" not in reason
            and "_template_STRUCT.md" in reason,
            f"decision={res.get('decision')} names_file="
            f"{'STRUCT-001.md' in reason}")

        p = _project(tmp, "bench", BENCH)
        res = _write(tree, tmp, p, "scripts/bench/bench_x.mjs")
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[6],
            res.get("decision") == "deny" and "Structural Scope" not in reason
            and "_template_STRUCT.md" not in reason,
            f"decision={res.get('decision')} reason={reason[:160]!r}")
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
                tempfile.mkdtemp(prefix="struct-diagnosis-base-")))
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
    print(f"structural_declaration_diagnosis_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
