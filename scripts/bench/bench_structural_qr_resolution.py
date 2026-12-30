#!/usr/bin/env python3
"""bench_structural_qr_resolution — does Reviewed-By QR-001 name a real QR record?

    python3 scripts/bench/bench_structural_qr_resolution.py --samples docs/experiments/E-619/raw/samples.jsonl
    python3 scripts/bench/bench_structural_qr_resolution.py --broken   # rule-7 control

Probes:
  1. write gate denies ratified QR-001 when no QR record exists, naming QR-001
  2. story gate refuses ratified QR-001 when no QR record exists, naming QR-001
  3. write gate allows ratified QR-001 when docs/quality/QR-001.md exists and warns
  4. story gate accepts ratified QR-001 when its QR record exists
  5. a slugged QR record QR-001-review.md resolves and allows the write
  6. two QR files claiming QR-001 are refused as more than one QR record
  7. declared with empty Reviewed-By still allows without any QR record

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the QR
resolution check existed.

The metric is `structural_qr_resolution_accuracy`.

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
THRESHOLD = "structural_qr_resolution_accuracy == 1.0"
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
    "write gate denies ratified QR-001 when no QR record exists",
    "story gate refuses ratified QR-001 when no QR record exists",
    "write gate allows ratified QR-001 when its QR record exists and warns",
    "story gate accepts ratified QR-001 when its QR record exists",
    "slugged QR-001-review.md resolves and allows the write",
    "two QR files claiming QR-001 are refused as more than one QR record",
    "declared with empty Reviewed-By still allows without any QR record",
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


def _declaration(status: str, reviewed_by: str) -> str:
    return ("# Structural Scope\n"
            f"- **Status:** {status}\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            f"- **Reviewed-By:** {reviewed_by}\n")


def _project(root: pathlib.Path, name: str, declaration: str,
             qr_files: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    if qr_files:
        q = project / "docs" / "quality"
        q.mkdir(parents=True, exist_ok=True)
        for filename, body in qr_files.items():
            (q / filename).write_text(body, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, code: str, *args: str):
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tree / "hooks" / "engine"),
         str(project), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(project))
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-qr-"))
    try:
        p = _project(tmp, "missing-w", _declaration("ratified", "QR-001"), {})
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[0],
            res.get("decision") == "deny" and "QR-001" in reason
            and "no QR record" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "missing-s", _declaration("ratified", "QR-001"), {})
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1],
            "QR-001" in reason and "no QR record" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "present-w", _declaration("ratified", "QR-001"),
                     {"QR-001.md": "- **Status:** APPROVED\n"})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[2], res.get("decision") == "allow" and warn,
            f"decision={res.get('decision')} warn={warn} "
            f"reason={str(res.get('reason') or '')[:120]!r}")

        p = _project(tmp, "present-s", _declaration("ratified", "QR-001"),
                     {"QR-001.md": "- **Status:** APPROVED\n"})
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[3], reason == "",
            f"reason={str(reason)[:140]!r}")

        p = _project(tmp, "slugged-qr", _declaration("ratified", "QR-001"),
                     {"QR-001-review.md": "- **Status:** APPROVED\n"})
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[4], res.get("decision") == "allow",
            f"decision={res.get('decision')} "
            f"reason={str(res.get('reason') or '')[:140]!r}")

        p = _project(tmp, "duplicate-qr", _declaration("ratified", "QR-001"),
                     {"QR-001.md": "x", "QR-001-copy.md": "x"})
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[5],
            res.get("decision") == "deny" and "QR-001" in reason
            and "more than one QR record" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "declared", _declaration("declared", ""), {})
        res = _call(tree, p, _WRITE_CODE)
        warn = any("STRUCT-001" in w
                   for w in res.get("methodology_warnings", []))
        add(PROBE_NAMES[6], res.get("decision") == "allow" and warn,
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
                tempfile.mkdtemp(prefix="struct-qr-base-")))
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
    print(f"structural_qr_resolution_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
