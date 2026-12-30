#!/usr/bin/env python3
"""bench_structural_unpadded_id — does STRUCT-1 resolve like STRUCT-001 everywhere?

    python3 scripts/bench/bench_structural_unpadded_id.py --samples docs/experiments/E-635/raw/samples.jsonl
    python3 scripts/bench/bench_structural_unpadded_id.py --broken   # rule-7 control

Probes:
  1. the table AC parser keeps Experiment: STRUCT-1 as the AC experiment
  2. a table story citing STRUCT-1 is not an orphan when the declaration exists
  3. the story gate resolves STRUCT-1 to STRUCT-1.md without a dangling reason
  4. JEV parses the story and resolves code scope from STRUCT-1.md
  5. the bracket dialect Experiment: STRUCT-1 is parsed too
  6. a table Experiment Refs row naming STRUCT-1 links the story
  7. the write helper still accepts the STRUCT-1.md declaration
  8. a STRUCT-0001 reference resolves the STRUCT-1.md declaration by canonical id

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
story and JEV parsers accepted any-digit STRUCT ids like the record resolver.

The metric is `structural_unpadded_id_accuracy`.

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
THRESHOLD = "structural_unpadded_id_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

TABLE = """## Story: S-900 — fixture

| Field | Value |
| --- | --- |
| Status | review |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | {ref} | agent-verifiable | true | build |
"""

BRACKET = """## Story: S-901 — fixture

- **Status:** review

## Acceptance Criteria

- [AC-001] **Given** a shell **When** it builds **Then** it exits 0
  - Experiment: {ref}
  - Type: agent-verifiable
  - Measured: true
  - Verify: build
"""

TABLE_LINKED = """## Story: S-902 — fixture

| Field | Value |
| --- | --- |
| Status | review |
| Experiment Refs | {ref} |

## Acceptance Criteria

| AC | Status | Experiment | Type | Measured | Verify |
| --- | --- | --- | --- | --- | --- |
| AC-001 | ✅ passed | {ref} | agent-verifiable | true | build |
"""

DECLARATION = """# Structural Scope: STRUCT-1 — fixture

- **Status:** declared
- **Justification:** Scaffold only: no path here asserts anything measurable.
- **Scope:** src/**
"""

PROBE_NAMES = (
    "table AC parser keeps Experiment: STRUCT-1",
    "table story citing STRUCT-1 is not an orphan",
    "story gate resolves STRUCT-1 without a dangling reason",
    "JEV parses story and resolves scope from STRUCT-1.md",
    "bracket dialect Experiment: STRUCT-1 is parsed",
    "table Experiment Refs row naming STRUCT-1 links the story",
    "write helper accepts STRUCT-1.md declaration",
    "STRUCT-0001 reference resolves STRUCT-1.md by canonical id",
)

_CALL_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent / 'scripts'))\n"
    "from modules import guard, story_records\n"
    "import jev\n"
    "mode, root = sys.argv[2], pathlib.Path(sys.argv[3])\n"
    "story = pathlib.Path(sys.argv[4]).read_text(encoding='utf-8')\n"
    "if mode == 'ac':\n"
    "    cells = guard._parse_ac_metadata(story)\n"
    "    out = cells[0].get('experiment', '') if cells else ''\n"
    "elif mode == 'orphan':\n"
    "    out = guard._orphan_story_reason(story)\n"
    "elif mode == 'dangling':\n"
    "    out = guard._dangling_structural_reason(story, str(root))\n"
    "elif mode == 'jev':\n"
    "    parsed, err = jev.story_from_text(story, pathlib.Path('S-900.md'), root)\n"
    "    out = {'error': err, 'scope': parsed.get('code_scope') if parsed else None}\n"
    "elif mode == 'linked':\n"
    "    out = story_records._table_experiment_linked(story)\n"
    "elif mode == 'helper':\n"
    "    out = guard.find_structural_declaration('src/app.ts', root=str(root))\n"
    "else:\n"
    "    out = None\n"
    "print(json.dumps(out))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _project(root: pathlib.Path, name: str, declaration: str = DECLARATION) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-1.md").write_text(declaration, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, mode: str,
          story_text: str):
    story_file = project / "probe-story.md"
    story_file.write_text(story_text, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _CALL_CODE, str(tree / "hooks" / "engine"),
         mode, str(project), str(story_file)],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-unpadded-"))
    try:
        p = _project(tmp, "table")
        story = TABLE.format(ref="STRUCT-1")
        ac = _call(tree, p, "ac", story)
        add(PROBE_NAMES[0], ac == "STRUCT-1", f"experiment={ac!r}")

        orphan = _call(tree, p, "orphan", story)
        add(PROBE_NAMES[1], orphan == "", f"orphan={str(orphan)[:160]!r}")

        dangling = _call(tree, p, "dangling", story)
        add(PROBE_NAMES[2], dangling == "", f"dangling={str(dangling)[:160]!r}")

        jev = _call(tree, p, "jev", story)
        add(PROBE_NAMES[3],
            isinstance(jev, dict) and jev.get("error") in (None, "")
            and jev.get("scope") == "src/**",
            f"jev={jev!r}")

        bracket = BRACKET.format(ref="STRUCT-1")
        ac_b = _call(tree, p, "ac", bracket)
        add(PROBE_NAMES[4], ac_b == "STRUCT-1", f"experiment={ac_b!r}")

        linked_story = TABLE_LINKED.format(ref="STRUCT-1")
        linked = _call(tree, p, "linked", linked_story)
        add(PROBE_NAMES[5], linked is True, f"linked={linked!r}")

        helper = _call(tree, p, "helper", story)
        add(PROBE_NAMES[6],
            isinstance(helper, list) and helper[0] is True,
            f"helper={str(helper)[:170]}")

        p2 = _project(tmp, "canonical")
        four = TABLE.format(ref="STRUCT-0001")
        dangling_four = _call(tree, p2, "dangling", four)
        add(PROBE_NAMES[7], dangling_four == "",
            f"dangling={str(dangling_four)[:170]!r}")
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
                tempfile.mkdtemp(prefix="struct-unpadded-base-")))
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
    print(f"structural_unpadded_id_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
