#!/usr/bin/env python3
"""bench_structural_fenced_blocks — do fenced code blocks count as declaration text?

    python3 scripts/bench/bench_structural_fenced_blocks.py --samples docs/experiments/E-641/raw/samples.jsonl
    python3 scripts/bench/bench_structural_fenced_blocks.py --broken   # rule-7 control

Probes:
  1. the write gate refuses a declaration whose fields exist only inside a fence
  2. the story gate refuses the same fenced-only declaration
  3. `_struct_field` returns empty for a Scope only inside a fence
  4. a fenced example heading before the live heading does not break a matching heading
  5. `_struct_heading_reason` ignores a fenced example heading
  6. a fenced bench-scope example does not poison a valid declaration
  7. YAML frontmatter plus a fenced canonical example is still refused as YAML
  8. the story gate refuses YAML frontmatter plus a fenced canonical example
  9. tilde-fenced fields only are ignored by `_struct_field`
 10. an unclosed fence hides the fields that follow it
 11. a fenced example field block does not override live fields after it
 12. a plain valid declaration still allows the write
 13. a plain valid declaration is still accepted by the story gate

`--broken` runs the same probes against CONTROL_BASE 4061d105, before fenced
code blocks were stripped from the whole declaration text.

The metric is `structural_fenced_block_accuracy`.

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
THRESHOLD = "structural_fenced_block_accuracy == 1.0"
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
    "write gate refuses a declaration whose fields exist only inside a fence",
    "story gate refuses a fenced-only declaration",
    "_struct_field returns empty for a Scope only inside a fence",
    "fenced example heading before the live heading does not break a matching heading",
    "_struct_heading_reason ignores a fenced example heading",
    "fenced bench-scope example does not poison a valid declaration",
    "YAML frontmatter plus a fenced canonical example is refused as YAML",
    "story gate refuses YAML frontmatter plus a fenced canonical example",
    "tilde-fenced fields only are ignored by _struct_field",
    "unclosed fence hides the fields that follow it",
    "fenced example field block does not override live fields after it",
    "plain valid declaration still allows the write",
    "plain valid declaration is still accepted by the story gate",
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

_HEADING_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "print(json.dumps(guard._struct_heading_reason(text, 'STRUCT-001')))\n"
)

_FENCED_ONLY = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "\n"
    "Example only:\n"
    "\n"
    "```markdown\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
    "```\n"
)

_YAML_FENCED = (
    "---\n"
    "Status: declared\n"
    "Justification: Scaffold only: no path here asserts anything measurable.\n"
    "Scope: src/**\n"
    "---\n"
    "\n"
    "```markdown\n"
    "# Structural Scope: STRUCT-001 — example\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
    "```\n"
)

_LIVE = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "\n"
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-fenced-block-"))
    try:
        p = _project(tmp, "fenced-only-w", _FENCED_ONLY)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[0],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={str(out)[:180]}")

        p = _project(tmp, "fenced-only-s", _FENCED_ONLY)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1], "STRUCT-001" in reason, f"reason={reason[:170]!r}")

        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[2], value == "", f"value={value!r}")

        example_heading = (
            "```markdown\n"
            "# Structural Scope: STRUCT-999 — example heading\n"
            "```\n"
            "\n"
            + _LIVE
        )
        p = _project(tmp, "example-heading", example_heading)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[3],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        path = p / "docs/development/structural/STRUCT-001.md"
        reason = str(_call(tree, p, _HEADING_CODE, str(path)) or "")
        add(PROBE_NAMES[4], reason == "", f"reason={reason[:170]!r}")

        bench_example = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "```markdown\n"
            "- **Scope:** scripts/bench/**\n"
            "```\n"
            "\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "bench-example", bench_example)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[5],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "yaml-fenced-w", _YAML_FENCED)
        out = _call(tree, p, _WRITE_CODE)
        detail = str(out)
        add(PROBE_NAMES[6],
            isinstance(out, dict) and out.get("decision") == "deny"
            and "YAML" in detail,
            f"out={detail[:200]}")

        p = _project(tmp, "yaml-fenced-s", _YAML_FENCED)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[7], "STRUCT-001" in reason, f"reason={reason[:170]!r}")

        tilde_only = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "~~~markdown\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            "~~~\n"
        )
        p = _project(tmp, "tilde-only", tilde_only)
        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Status")
        add(PROBE_NAMES[8], value == "", f"value={value!r}")

        unclosed = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "```markdown\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "unclosed", unclosed)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[9],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={str(out)[:180]}")

        override_example = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "```markdown\n"
            "- **Scope:** lib/**\n"
            "```\n"
            "\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "override-example", override_example)
        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[10], value == "src/**", f"value={value!r}")

        p = _project(tmp, "plain-w", _LIVE)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[11],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "plain-s", _LIVE)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[12], reason == "", f"reason={reason[:170]!r}")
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
                tempfile.mkdtemp(prefix="struct-fenced-block-base-")))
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
    print(f"structural_fenced_block_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
