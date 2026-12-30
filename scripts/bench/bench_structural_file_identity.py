#!/usr/bin/env python3
"""bench_structural_file_identity — can a non-record file unlock structural code?

    python3 scripts/bench/bench_structural_file_identity.py --samples docs/experiments/E-618/raw/samples.jsonl
    python3 scripts/bench/bench_structural_file_identity.py --broken   # rule-7 control

Probes:
  1. a stray notes.md with valid fields and a matching scope is denied naming the file
  2. a STRUCT-abc.md with a non-numeric id is denied naming the file
  3. two files claiming one STRUCT id are denied as ambiguous, naming both
  4. a slugged STRUCT-001-scaffold.md still allows with its warning
  5. an exact STRUCT-001.md still allows with its warning
  6. two distinct valid STRUCT ids covering the target still allow

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the write
gate checked the STRUCT file identity grammar and duplicate ids.

The metric is `structural_file_identity_accuracy`.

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
THRESHOLD = "structural_file_identity_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

VALID = """# Structural Scope: STRUCT-001 — Application skeleton

- **Status:** declared
- **Justification:** Scaffold only: manifest, TypeScript config and an app root that renders
  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.
- **Scope:** src/**, package.json, tsconfig.json
- **Declared:** 21.10.2026
- **Reviewed-By:**
"""

VALID_2 = VALID.replace("STRUCT-001", "STRUCT-002")

PROBE_NAMES = (
    "stray notes.md with valid fields is denied naming the file",
    "STRUCT-abc.md with a non-numeric id is denied naming the file",
    "two files claiming one STRUCT id are denied as ambiguous naming both",
    "slugged STRUCT-001-scaffold.md still allows with its warning",
    "exact STRUCT-001.md still allows with its warning",
    "two distinct valid STRUCT ids covering the target still allow",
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


def _project(root: pathlib.Path, name: str, files: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    for filename, body in files.items():
        (d / filename).write_text(body, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, code: str):
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tree / "hooks" / "engine"),
         str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(project))
    try:
        return json.loads(proc.stdout or "null")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-identity-"))
    try:
        p = _project(tmp, "notes", {"notes.md": VALID})
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[0],
            res.get("decision") == "deny" and "notes.md" in reason
            and "not a STRUCT-NNN declaration" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "bad-name", {"STRUCT-abc.md": VALID})
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[1],
            res.get("decision") == "deny" and "STRUCT-abc.md" in reason
            and "not a STRUCT-NNN declaration" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "duplicate", {
            "STRUCT-001.md": VALID, "STRUCT-001-copy.md": VALID})
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[2],
            res.get("decision") == "deny"
            and "2 declarations claim id STRUCT-1" in reason
            and "STRUCT-001.md" in reason and "STRUCT-001-copy.md" in reason,
            f"decision={res.get('decision')} reason={reason[:190]!r}")

        p = _project(tmp, "slugged", {"STRUCT-001-scaffold.md": VALID})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001-scaffold.md" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[3],
            res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn}")

        p = _project(tmp, "exact", {"STRUCT-001.md": VALID})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001.md" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[4],
            res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn}")

        p = _project(tmp, "two-ids", {
            "STRUCT-001.md": VALID, "STRUCT-002-other.md": VALID_2})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001.md" in w or "STRUCT-002-other.md" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[5],
            res.get("decision") == "allow" and warn,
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
                tempfile.mkdtemp(prefix="struct-identity-base-")))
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
    print(f"structural_file_identity_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
