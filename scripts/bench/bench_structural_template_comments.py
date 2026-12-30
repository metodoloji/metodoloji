#!/usr/bin/env python3
"""bench_structural_template_comments — does the shipped template produce a valid declaration?

    python3 scripts/bench/bench_structural_template_comments.py --samples docs/experiments/E-623/raw/samples.jsonl
    python3 scripts/bench/bench_structural_template_comments.py --broken   # rule-7 control

Probes:
  1. a declaration filled from the shipped template with its comments kept allows the write
  2. the same declaration backs the story
  3. _struct_field on the filled template returns Status "declared"
  4. _struct_field on the filled template returns Scope "src/**"
  5. a Status with an inline HTML comment (design-doc style) allows the write
  6. a multi-line Scope continuation still joins its globs
  7. a YAML-frontmatter declaration is still refused

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the field
parser stripped HTML comments from a bullet field.

The metric is `structural_template_comment_accuracy`.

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
THRESHOLD = "structural_template_comment_accuracy == 1.0"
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
    "template-filled declaration with comments allows the write",
    "template-filled declaration backs the story",
    "_struct_field on filled template returns Status declared",
    "_struct_field on filled template returns Scope src/**",
    "inline HTML comment on Status allows the write",
    "multi-line Scope continuation still joins its globs",
    "YAML-frontmatter declaration is still refused",
)

_CALL_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard, scope_gate\n"
    "op, arg = sys.argv[2], sys.argv[3]\n"
    "if op == 'write':\n"
    "    out = guard.guard({'tool_name': 'file_editor',\n"
    "                       'tool_input': {'path': 'src/app.ts',\n"
    "                                     'content': 'export const x = 1;\\n'}})\n"
    "elif op == 'story':\n"
    "    out = guard._dangling_structural_reason(arg, sys.argv[4])\n"
    "elif op == 'status':\n"
    "    out = scope_gate._struct_field(arg, 'Status')\n"
    "else:\n"
    "    out = scope_gate._struct_field(arg, 'Scope')\n"
    "print(json.dumps(out))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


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
    body = body.replace("- **Declared:** <DD.MM.YYYY>", "- **Declared:** 30.12.2026")
    body = body.replace(
        "- **Reviewed-By:** <QR id — filled when a QR ratifies this "
        "declaration; empty while declared>",
        "- **Reviewed-By:**")
    return body


def _declaration(status_line: str = "declared",
                 scope: str = "src/**") -> str:
    return ("# Structural Scope\n"
            f"- **Status:** {status_line}\n"
            "- **Justification:** Scaffold only: no path here asserts anything "
            "measurable.\n"
            f"- **Scope:** {scope}\n")


def _project(root: pathlib.Path, name: str, declaration: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path,
          op: str, arg: str = ""):
    proc = subprocess.run(
        [sys.executable, "-c", _CALL_CODE, str(tree / "hooks" / "engine"),
         op, arg, str(project)],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-tpl-"))
    template_body = _filled_template(tree)
    try:
        p = _project(tmp, "template", template_body)
        res = _call(tree, p, "write")
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", [])) \
            if isinstance(res, dict) else False
        add(PROBE_NAMES[0],
            isinstance(res, dict) and res.get("decision") == "allow" and warn,
            f"decision={res.get('decision') if isinstance(res, dict) else res} "
            f"warn={warn}")

        p = _project(tmp, "template-story", template_body)
        reason = _call(tree, p, "story", TABLE)
        add(PROBE_NAMES[1], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "template-fields", template_body)
        status = _call(tree, p, "status", template_body)
        add(PROBE_NAMES[2], status == "declared", f"status={status!r}")
        scope = _call(tree, p, "scope", template_body)
        add(PROBE_NAMES[3], scope == "src/**", f"scope={scope!r}")

        inline = _declaration("declared   <!-- declared | ratified -->")
        p = _project(tmp, "inline", inline)
        res = _call(tree, p, "write")
        add(PROBE_NAMES[4],
            isinstance(res, dict) and res.get("decision") == "allow",
            f"decision={res.get('decision') if isinstance(res, dict) else res}")

        multiline = _declaration(scope="src/**, \n  package.json")
        p = _project(tmp, "multiline", multiline)
        scope = _call(tree, p, "scope", multiline)
        add(PROBE_NAMES[5], scope == "src/**, package.json",
            f"scope={scope!r}")

        frontmatter = (
            "---\nid: STRUCT-001\nstatus: declared\nscope: src/**\n"
            "justification: Deterministic signal models and freshness policy; "
            "pure domain, no IO.\n---\n")
        p = _project(tmp, "frontmatter", frontmatter)
        res = _call(tree, p, "write")
        add(PROBE_NAMES[6],
            isinstance(res, dict) and res.get("decision") == "deny",
            f"decision={res.get('decision') if isinstance(res, dict) else res}")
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
                tempfile.mkdtemp(prefix="struct-tpl-base-")))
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
    print(f"structural_template_comment_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
