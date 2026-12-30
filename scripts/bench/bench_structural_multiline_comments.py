#!/usr/bin/env python3
"""bench_structural_multiline_comments — are multi-line HTML comments ignored too?

    python3 scripts/bench/bench_structural_multiline_comments.py --samples docs/experiments/E-633/raw/samples.jsonl
    python3 scripts/bench/bench_structural_multiline_comments.py --broken   # rule-7 control

Probes:
  1. `_struct_field` strips a multi-line Scope comment containing scripts/bench/**
  2. the write gate allows a declaration whose commented Scope says scripts/bench/**
  3. the story gate accepts the same declaration
  4. a multi-line comment between continued Scope globs leaves both real globs
  5. the write gate refuses a short justification padded over 40 chars by a multi-line comment
  6. the story gate refuses the same padded justification
  7. a single-line HTML comment is still stripped from Scope
  8. a plain valid declaration still allows the write

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
field parser stripped HTML comments across a field block.

The metric is `structural_multiline_comment_accuracy`.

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
THRESHOLD = "structural_multiline_comment_accuracy == 1.0"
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
    "_struct_field strips multi-line Scope comment",
    "write gate allows declaration with commented bench text",
    "story gate accepts declaration with commented bench text",
    "multi-line comment between continued Scope globs leaves both globs",
    "write gate refuses short justification padded by multi-line comment",
    "story gate refuses padded short justification",
    "single-line HTML comment is still stripped from Scope",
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

_FIELD_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import scope_gate\n"
    "text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "print(json.dumps(scope_gate._struct_field(text, sys.argv[4])))\n"
)

_COMMENTED_SCOPE = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/** <!-- docs only\n"
    "  scripts/bench/**\n"
    "  never a scope -->\n"
)

_PADDED_JUSTIFICATION = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold x. <!-- filler filler filler filler filler filler\n"
    "  filler filler filler filler filler filler filler filler filler filler -->\n"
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-multiline-"))
    try:
        p = _project(tmp, "scope-doc", _COMMENTED_SCOPE)
        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[0], value == "src/**", f"value={value!r}")

        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        add(PROBE_NAMES[1],
            isinstance(out, list) and out[0] is True,
            f"out={str(out)[:180]}")

        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[2], reason == "", f"reason={str(reason)[:160]!r}")

        between = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**,\n"
            "  <!-- comment between globs\n"
            "  more comment -->\n"
            "  package.json\n"
        )
        p = _project(tmp, "between", between)
        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[3], value == "src/**, package.json", f"value={value!r}")

        p = _project(tmp, "padded-w", _PADDED_JUSTIFICATION)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[4],
            isinstance(out, list) and out[0] is False
            and "Justification" in detail and "character(s)" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "padded-s", _PADDED_JUSTIFICATION)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[5],
            "Justification" in reason and "character(s)" in reason,
            f"reason={reason[:170]!r}")

        inline = _COMMENTED_SCOPE.replace(
            "- **Scope:** src/** <!-- docs only\n"
            "  scripts/bench/**\n"
            "  never a scope -->\n",
            "- **Scope:** src/** <!-- docs only -->\n")
        p = _project(tmp, "inline", inline)
        path = p / "docs/development/structural/STRUCT-001.md"
        value = _call(tree, p, _FIELD_CODE, str(path), "Scope")
        add(PROBE_NAMES[6], value == "src/**", f"value={value!r}")

        plain = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
        )
        p = _project(tmp, "plain", plain)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        add(PROBE_NAMES[7],
            isinstance(out, list) and out[0] is True,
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
    print(f"structural_multiline_comment_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
