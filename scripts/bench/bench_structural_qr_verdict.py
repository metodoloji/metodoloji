#!/usr/bin/env python3
"""bench_structural_qr_verdict — must the QR named by a ratified declaration agree?

    python3 scripts/bench/bench_structural_qr_verdict.py --samples docs/experiments/E-625/raw/samples.jsonl
    python3 scripts/bench/bench_structural_qr_verdict.py --broken   # rule-7 control

Probes:
  1. write gate denies a REJECTED QR record named in Reviewed-By
  2. write gate denies an in-review QR record named in Reviewed-By
  3. write gate denies a QR record with no Status field
  4. write gate allows an APPROVED QR record and warns
  5. story gate denies a REJECTED QR record named in Reviewed-By
  6. story gate allows an APPROVED QR record
  7. a lowercase `approved` Status is still approval
  8. a table-row `| Status | APPROVED |` QR record is still approval
  9. two QR ids where one is REJECTED are refused and the rejected id is named

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
verdict check existed (any existing QR record was accepted).

The metric is `structural_qr_verdict_accuracy`.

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
THRESHOLD = "structural_qr_verdict_accuracy == 1.0"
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
    "write gate denies a REJECTED QR record",
    "write gate denies an in-review QR record",
    "write gate denies a QR record with no Status",
    "write gate allows an APPROVED QR record and warns",
    "story gate denies a REJECTED QR record",
    "story gate allows an APPROVED QR record",
    "lowercase approved Status is approval",
    "table-row Status APPROVED is approval",
    "one rejected id among two QR ids is named and refused",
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


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(reviewed_by: str = "QR-001") -> str:
    return ("# Structural Scope\n"
            "- **Status:** ratified\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            f"- **Reviewed-By:** {reviewed_by}\n")


def _project(root: pathlib.Path, name: str,
             qr_files: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(_declaration(), encoding="utf-8")
    quality = project / "docs" / "quality"
    quality.mkdir(parents=True, exist_ok=True)
    for filename, body in qr_files.items():
        (quality / filename).write_text(body, encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-qr-verdict-"))
    try:
        cases = (
            ("rejected", {"QR-001.md": "- **Status:** REJECTED\n"},
             PROBE_NAMES[0], _WRITE_CODE, "REJECTED"),
            ("pending", {"QR-001.md": "- **Status:** in-review\n"},
             PROBE_NAMES[1], _WRITE_CODE, "in-review"),
            ("missing-status", {"QR-001.md": "no status here\n"},
             PROBE_NAMES[2], _WRITE_CODE, "missing"),
        )
        for name, files, probe, code, needle in cases:
            p = _project(tmp, name, files)
            res = _call(tree, p, code)
            reason = str(res.get("reason") or "")
            add(probe,
                res.get("decision") == "deny" and needle in reason
                and "QR-001" in reason and "APPROVED" in reason,
                f"decision={res.get('decision')} reason={reason[:160]!r}")

        p = _project(tmp, "approved", {"QR-001.md": "- **Status:** APPROVED\n"})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[3], res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn}")

        p = _project(tmp, "story-rejected",
                     {"QR-001.md": "- **Status:** REJECTED\n"})
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[4],
            "QR-001" in reason and "REJECTED" in reason
            and "not APPROVED" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "story-approved",
                     {"QR-001.md": "- **Status:** APPROVED\n"})
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[5], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "lower", {"QR-001.md": "- **Status:** approved\n"})
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[6], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        p = _project(tmp, "row", {"QR-001.md": "| Status | APPROVED |\n"})
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[7], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        p = _project(tmp, "two", {
            "QR-001.md": "- **Status:** APPROVED\n",
            "QR-002.md": "- **Status:** REJECTED\n"})
        d = p / "docs" / "development" / "structural" / "STRUCT-001.md"
        d.write_text(_declaration("QR-001, QR-002"), encoding="utf-8")
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[8],
            res.get("decision") == "deny" and "QR-002" in reason
            and "REJECTED" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")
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
                tempfile.mkdtemp(prefix="struct-qr-verdict-base-")))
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
    print(f"structural_qr_verdict_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
