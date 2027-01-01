#!/usr/bin/env python3
"""bench_story_fenced_struct_refs — are fenced STRUCT examples in a story citations?

    python3 scripts/bench/bench_story_fenced_struct_refs.py --samples docs/experiments/E-646/raw/samples.jsonl
    python3 scripts/bench/bench_story_fenced_struct_refs.py --broken   # rule-7 control

Probes:
  1. `_cited_structural_refs` ignores a fenced prose STRUCT-999 example
  2. `_cited_structural_refs` ignores a fenced AC-section STRUCT-999 example
  3. story gate allows a fenced prose STRUCT-999 example
  4. story gate allows a fenced AC-section STRUCT-999 example
  5. closing helper allows a done story with a fenced STRUCT-999 example
  6. `_validate_story_experiment_refs` ignores a fenced bracket AC STRUCT-999 example
  7. comment frontmatter STRUCT-001 still counts as a citation
  8. story gate still refuses a real missing STRUCT-999 beside a fence example
  9. plain story citing STRUCT-001 still backs the story
 10. plain story citing missing STRUCT-999 is still refused

`--broken` runs the same probes against CONTROL_BASE 4061d105, before fenced
code blocks were stripped from the story citation scan.

The metric is `story_fenced_struct_ref_accuracy`.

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
THRESHOLD = "story_fenced_struct_ref_accuracy == 1.0"
CONTROL_BASE = "4061d10525e411fb9dd8e1d89c9505d5142db743"

PROBE_NAMES = (
    "_cited_structural_refs ignores fenced prose STRUCT-999",
    "_cited_structural_refs ignores fenced AC-section STRUCT-999",
    "story gate allows fenced prose STRUCT-999 example",
    "story gate allows fenced AC-section STRUCT-999 example",
    "closing helper allows done story with fenced STRUCT-999 example",
    "_validate_story_experiment_refs ignores fenced bracket AC STRUCT-999",
    "comment frontmatter STRUCT-001 still counts as citation",
    "story gate still refuses real missing STRUCT-999 beside fence example",
    "plain story citing STRUCT-001 still backs the story",
    "plain story citing missing STRUCT-999 is still refused",
)

_DECLARED = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "- **Status:** declared\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
    "- **Declared:** 21.10.2026\n"
)

_RATIFIED = (
    "# Structural Scope: STRUCT-001 — fixture\n"
    "- **Status:** ratified\n"
    "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
    "- **Scope:** src/**\n"
    "- **Declared:** 21.10.2026\n"
    "- **Reviewed-By:** QR-001\n"
)

_STORY_HEAD = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

"""

_AC_TABLE = """## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
"""

_FENCED_PROSE = (
    _STORY_HEAD
    + "Example only:\n\n"
    "```markdown\n"
    "| AC-001 | passed | STRUCT-999 | agent-verifiable | true | build |\n"
    "```\n\n"
    + _AC_TABLE
)

_FENCED_AC_SECTION = (
    _STORY_HEAD
    + "## Acceptance Criteria\n\n"
    "Example:\n\n"
    "```markdown\n"
    "| AC | Status | Experiment | Type | Measured | Verify |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
    "| AC-009 | ✅ passed | STRUCT-999 | agent-verifiable | true | build |\n"
    "```\n\n"
    "| AC | Status | Experiment | Type | Measured | Verify |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
    "| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |\n"
)

_DONE_FENCED = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | done |
| Rigor Tier | 1 |

Example only:

```markdown
| AC-001 | passed | STRUCT-999 | agent-verifiable | true | build |
```

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-001 | agent-verifiable | true | build |
"""

_FRONTMATTER_FENCED = """<!--
experiment_refs:
  - id: STRUCT-001
    scope: "AC-001"
    status: declared
-->

## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

Example only:

```markdown
- [AC-009] Example
  - Experiment: STRUCT-999
```

## Acceptance Criteria

- [AC-001] Real criterion
  - Experiment: STRUCT-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: `true`
"""

_FRONTMATTER_ONLY = """<!--
experiment_refs:
  - id: STRUCT-001
    scope: "AC-001"
    status: declared
-->

## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

- [AC-001] Real criterion
  - Experiment: STRUCT-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: `true`
"""

_MISSING_BESIDE_FENCE = (
    _STORY_HEAD
    + "Example only:\n\n"
    "```markdown\n"
    "| AC-001 | passed | STRUCT-999 | agent-verifiable | true | build |\n"
    "```\n\n"
    "## Acceptance Criteria\n\n"
    "| AC | Status | Experiment | Type | Measured | Verify |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
    "| AC-001 | ✅ passed | STRUCT-999 | agent-verifiable | true | build |\n"
)

_PLAIN = _STORY_HEAD + _AC_TABLE

_PLAIN_MISSING = _STORY_HEAD + """## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | STRUCT-999 | agent-verifiable | true | build |
"""

_REFS_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._cited_structural_refs(sys.argv[3])))\n"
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

_VALIDATE_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._validate_story_experiment_refs(sys.argv[3], sys.argv[2])))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _project(root: pathlib.Path, name: str, declaration: str = _DECLARED,
             qr: bool = False) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="story-fenced-struct-refs-"))
    try:
        p = _project(tmp, "probe")
        refs = _call(tree, p, _REFS_CODE, _FENCED_PROSE)
        add(PROBE_NAMES[0],
            isinstance(refs, list) and refs == ["STRUCT-001"],
            f"refs={refs!r}")

        refs = _call(tree, p, _REFS_CODE, _FENCED_AC_SECTION)
        add(PROBE_NAMES[1],
            isinstance(refs, list) and refs == ["STRUCT-001"],
            f"refs={refs!r}")

        reason = _call(tree, p, _REASON_CODE, _FENCED_PROSE)
        add(PROBE_NAMES[2], reason == "", f"reason={str(reason)[:160]!r}")

        reason = _call(tree, p, _REASON_CODE, _FENCED_AC_SECTION)
        add(PROBE_NAMES[3], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "closing", _RATIFIED, qr=True)
        reason = _call(tree, p, _CLOSING_CODE, _DONE_FENCED)
        add(PROBE_NAMES[4], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "validate")
        res = _call(tree, p, _VALIDATE_CODE, _FRONTMATTER_FENCED)
        add(PROBE_NAMES[5],
            isinstance(res, list) and res[0] is True,
            f"res={str(res)[:180]}")

        refs = _call(tree, p, _REFS_CODE, _FRONTMATTER_ONLY)
        add(PROBE_NAMES[6],
            isinstance(refs, list) and "STRUCT-001" in refs,
            f"refs={refs!r}")

        reason = _call(tree, p, _REASON_CODE, _MISSING_BESIDE_FENCE)
        add(PROBE_NAMES[7],
            "STRUCT-999" in str(reason or ""),
            f"reason={str(reason)[:160]!r}")

        reason = _call(tree, p, _REASON_CODE, _PLAIN)
        add(PROBE_NAMES[8], reason == "", f"reason={str(reason)[:160]!r}")

        reason = _call(tree, p, _REASON_CODE, _PLAIN_MISSING)
        add(PROBE_NAMES[9],
            "STRUCT-999" in str(reason or ""),
            f"reason={str(reason)[:160]!r}")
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
                tempfile.mkdtemp(prefix="story-fenced-struct-refs-base-")))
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
    print(f"story_fenced_struct_ref_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
