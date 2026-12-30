#!/usr/bin/env python3
"""bench_structural_qr_table_row — does a top table-row verdict beat mechanical Status bullets?

    python3 scripts/bench/bench_structural_qr_table_row.py --samples docs/experiments/E-630/raw/samples.jsonl
    python3 scripts/bench/bench_structural_qr_table_row.py --broken   # rule-7 control

Probes:
  1. write gate allows ratified naming a bridge-style QR with top `| Status | APPROVED |`
     and a later `- **Status:** ✓ PASS` mechanical bullet
  2. story gate allows the same bridge-style QR
  3. write gate still allows a top bullet `- **Status:** APPROVED` with mechanical bullets
  4. write gate denies a top `| Status | REJECTED |` with mechanical PASS bullets
  5. story gate denies the same rejected bridge-style QR
  6. write gate allows lowercase `approved` in the top table row
  7. `_qr_status` returns APPROVED for the table-row record with mechanical bullets
  8. a top bullet `- **Status:** in-review` wins over a later `| Status | APPROVED |` row

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
structural ratification verdict check and the topmost-Status rule existed.

The metric is `structural_qr_table_row_accuracy`.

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
THRESHOLD = "structural_qr_table_row_accuracy == 1.0"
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
    "write allows table-row APPROVED with mechanical Status bullets",
    "story allows table-row APPROVED with mechanical Status bullets",
    "write still allows top bullet APPROVED with mechanical bullets",
    "write denies table-row REJECTED with mechanical PASS bullets",
    "story denies table-row REJECTED with mechanical PASS bullets",
    "write allows lowercase table-row approved",
    "_qr_status reads the top table row over mechanical bullets",
    "top bullet in-review wins over a later APPROVED table row",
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

_STATUS_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import story_quality\n"
    "print(json.dumps(story_quality._qr_status(\n"
    "    pathlib.Path(sys.argv[3]).read_text(encoding='utf-8'))))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration() -> str:
    return ("# Structural Scope: STRUCT-001 — fixture\n"
            "- **Status:** ratified\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            "- **Scope:** src/**\n"
            "- **Reviewed-By:** QR-001\n")


MECHANICAL = (
    "## Mechanical Checks\n\n"
    "### Test Results\n"
    "- **Status:** ✓ PASS\n\n"
    "### Linter / Formatter\n"
    "- **Status:** ✓ PASS\n"
)


def _qr(body: str) -> str:
    return "# Quality Review: QR-001 — S-900\n\n" + body + "\n" + MECHANICAL


def _project(root: pathlib.Path, name: str, qr_body: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(_declaration(), encoding="utf-8")
    q = project / "docs" / "quality"
    q.mkdir(parents=True, exist_ok=True)
    (q / "QR-001.md").write_text(_qr(qr_body), encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-qr-row-"))
    try:
        approved = "| Status | APPROVED |\n| Story | S-900 |\n"
        p = _project(tmp, "row-w", approved)
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[0], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        p = _project(tmp, "row-s", approved)
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[1], reason == "", f"reason={str(reason)[:160]!r}")

        bullet_ok = "- **Status:** APPROVED\n- **Story:** S-900\n"
        p = _project(tmp, "bullet", bullet_ok)
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[2], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        rejected = "| Status | REJECTED |\n| Story | S-900 |\n"
        p = _project(tmp, "rej-w", rejected)
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[3],
            res.get("decision") == "deny" and "REJECTED" in reason
            and "not APPROVED" in reason,
            f"decision={res.get('decision')} reason={reason[:170]!r}")

        p = _project(tmp, "rej-s", rejected)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[4],
            "REJECTED" in reason and "not APPROVED" in reason,
            f"reason={reason[:170]!r}")

        lower = "| Status | approved |\n| Story | S-900 |\n"
        p = _project(tmp, "lower", lower)
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[5], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        p = _project(tmp, "status-read", approved)
        status = _call(tree, p, _STATUS_CODE, str(p / "docs/quality/QR-001.md"))
        add(PROBE_NAMES[6], status == "APPROVED", f"status={status!r}")

        pending_then_row = (
            "- **Status:** in-review\n"
            "- **Story:** S-900\n\n"
            "| Status | APPROVED |\n")
        p = _project(tmp, "bullet-first", pending_then_row)
        res = _call(tree, p, _WRITE_CODE)
        reason = str(res.get("reason") or "")
        add(PROBE_NAMES[7],
            res.get("decision") == "deny" and "in-review" in reason,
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
                tempfile.mkdtemp(prefix="struct-qr-row-base-")))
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
    print(f"structural_qr_table_row_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
