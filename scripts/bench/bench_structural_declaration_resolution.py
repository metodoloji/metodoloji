#!/usr/bin/env python3
"""bench_structural_declaration_resolution — does the story gate find slugged STRUCT files?

    python3 scripts/bench/bench_structural_declaration_resolution.py --samples docs/experiments/E-616/raw/samples.jsonl
    python3 scripts/bench/bench_structural_declaration_resolution.py --broken   # rule-7 control

Probes:
  1. the story gate resolves an exact STRUCT-001.md declaration
  2. the story gate resolves a slugged STRUCT-001-scaffold.md declaration
  3. a slugged declaration with invalid Status is refused, naming the status
  4. a slugged declaration with a short Justification is refused, naming the length
  5. two files claiming one STRUCT id are refused as ambiguous, naming both
  6. a missing STRUCT declaration is still refused with "no declaration exists"
  7. the write gate honors the slugged declaration (parity with the story gate)

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the story
gate resolved STRUCT ids through the shared record id grammar.

The metric is `structural_declaration_resolution_accuracy`.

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
THRESHOLD = "structural_declaration_resolution_accuracy == 1.0"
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
    "story gate resolves exact STRUCT-001.md declaration",
    "story gate resolves slugged STRUCT-001-scaffold.md declaration",
    "slugged declaration with invalid Status is refused naming the status",
    "slugged declaration with short Justification is refused naming the length",
    "two files claiming one STRUCT id are refused as ambiguous naming both",
    "missing declaration is refused with no declaration exists",
    "write gate honors the slugged declaration",
)

_GUARD_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "op, root, arg = sys.argv[2], sys.argv[3], sys.argv[4]\n"
    "if op == 'reason':\n"
    "    out = guard._dangling_structural_reason(arg, root)\n"
    "else:\n"
    "    out = guard.find_structural_declaration(arg, root=root)\n"
    "print(json.dumps(out))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(status: str = "declared",
                 justification: str = "Scaffold only: no path here asserts anything measurable.",
                 scope: str = "src/**") -> str:
    return ("# Structural Scope\n"
            f"- **Status:** {status}\n"
            f"- **Justification:** {justification}\n"
            f"- **Scope:** {scope}\n")


def _project(root: pathlib.Path, name: str, files: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    for filename, body in files.items():
        (d / filename).write_text(body, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, op: str, arg: str):
    proc = subprocess.run(
        [sys.executable, "-c", _GUARD_CODE, str(tree / "hooks" / "engine"),
         op, str(project), arg],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-resolution-"))
    try:
        p = _project(tmp, "exact", {"STRUCT-001.md": _declaration()})
        reason = _call(tree, p, "reason", TABLE)
        add(PROBE_NAMES[0], reason == "",
            f"reason={str(reason)[:140]!r}")

        p = _project(tmp, "slugged", {"STRUCT-001-scaffold.md": _declaration()})
        reason = _call(tree, p, "reason", TABLE)
        add(PROBE_NAMES[1], reason == "",
            f"reason={str(reason)[:140]!r}")

        p = _project(tmp, "bad-status", {
            "STRUCT-001-scaffold.md": _declaration(status="maybe")})
        reason = str(_call(tree, p, "reason", TABLE) or "")
        add(PROBE_NAMES[2], "Status 'maybe'" in reason,
            f"reason={reason[:140]!r}")

        p = _project(tmp, "short", {
            "STRUCT-001-scaffold.md": _declaration(justification="we moved")})
        reason = str(_call(tree, p, "reason", TABLE) or "")
        add(PROBE_NAMES[3], "Justification" in reason and "40" in reason,
            f"reason={reason[:140]!r}")

        p = _project(tmp, "duplicate", {
            "STRUCT-001.md": _declaration(),
            "STRUCT-001-copy.md": _declaration(),
        })
        reason = str(_call(tree, p, "reason", TABLE) or "")
        add(PROBE_NAMES[4],
            "2 declarations" in reason and "STRUCT-001.md" in reason
            and "STRUCT-001-copy.md" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "missing", {})
        reason = str(_call(tree, p, "reason", TABLE) or "")
        add(PROBE_NAMES[5],
            "no declaration exists" in reason and "STRUCT-001" in reason,
            f"reason={reason[:140]!r}")

        p = _project(tmp, "write-slugged", {"STRUCT-001-scaffold.md": _declaration()})
        out = _call(tree, p, "write", "src/app.ts")
        add(PROBE_NAMES[6],
            isinstance(out, list) and len(out) == 2 and out[0] is True,
            f"out={str(out)[:140]!r}")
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
                tempfile.mkdtemp(prefix="struct-resolution-base-")))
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
    print(f"structural_declaration_resolution_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
