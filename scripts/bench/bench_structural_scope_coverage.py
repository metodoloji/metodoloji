#!/usr/bin/env python3
"""bench_structural_scope_coverage — does commit scope coverage honor a STRUCT declaration?

    python3 scripts/bench/bench_structural_scope_coverage.py --samples docs/experiments/E-622/raw/samples.jsonl
    python3 scripts/bench/bench_structural_scope_coverage.py --broken   # rule-7 control

Probes:
  1. an edited src/app.ts with no declaration is a scope-coverage miss
  2. a valid declared STRUCT-001 Scope src/** clears the miss
  3. a slugged STRUCT-001-scaffold.md declaration clears the miss
  4. a draft Status declaration does not clear the miss
  5. a declaration with Scope other/** does not clear the src miss
  6. a bench-claiming declaration does not clear a scripts/bench/** miss
  7. the commit warning for an uncovered file names the Structural Scope remedy

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
commit scope-coverage mirror consulted valid structural declarations.

The metric is `structural_coverage_gap_accuracy`.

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
THRESHOLD = "structural_coverage_gap_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBE_NAMES = (
    "edited src/app.ts with no declaration is a miss",
    "valid declared STRUCT-001 Scope src/** clears the miss",
    "slugged STRUCT-001-scaffold.md declaration clears the miss",
    "draft Status declaration does not clear the miss",
    "Scope other/** declaration does not clear the src miss",
    "bench-claiming declaration does not clear a scripts/bench/** miss",
    "commit warning for an uncovered file names the Structural Scope remedy",
)

_CALL_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "op, root = sys.argv[2], sys.argv[3]\n"
    "if op == 'coverage':\n"
    "    out = guard._check_scope_coverage(root)\n"
    "else:\n"
    "    from modules import blackboard as bb\n"
    "    guard._freshness_chain_row = lambda *a, **k: {'decision': 'allow'}\n"
    "    guard._check_gate_records = lambda *a, **k: {'decision': 'allow'}\n"
    "    guard._check_all_stories_quality = lambda *a, **k: {'decision': 'allow'}\n"
    "    guard._check_qr_table_coherence = lambda *a, **k: {'decision': 'allow'}\n"
    "    guard._check_qr_coverage = lambda *a, **k: {'decision': 'allow'}\n"
    "    bb.consume_alerts = lambda *a, **k: []\n"
    "    bb.post_alert = lambda *a, **k: {'ok': True}\n"
    "    out = guard.quality({'tool_name': 'terminal',\n"
    "                         'tool_input': {'command': \"git commit -m 'x'\"},\n"
    "                         'cwd': root})\n"
    "print(json.dumps(out))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(scope: str = "src/**", status: str = "declared") -> str:
    return ("# Structural Scope\n"
            f"- **Status:** {status}\n"
            "- **Justification:** Scaffold only: no path here asserts anything "
            "measurable.\n"
            f"- **Scope:** {scope}\n")


def _repo(root: pathlib.Path, name: str, declaration: str | None,
          edited: str = "src/app.ts") -> pathlib.Path:
    project = root / name
    path = project / edited
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("export const x = 1;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(project), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL, capture_output=True)
    subprocess.run(["git", "-C", str(project), "config", "user.email", "b@e"],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    subprocess.run(["git", "-C", str(project), "config", "user.name", "b"],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    subprocess.run(["git", "-C", str(project), "add", "."], check=True,
                   stdin=subprocess.DEVNULL, capture_output=True)
    subprocess.run(["git", "-C", str(project), "commit", "-qm", "init"],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True)
    path.write_text("export const x = 2;\n", encoding="utf-8")
    if declaration is not None:
        d = project / "docs" / "development" / "structural"
        d.mkdir(parents=True, exist_ok=True)
        (d / "STRUCT-001.md").write_text(declaration, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path, op: str):
    proc = subprocess.run(
        [sys.executable, "-c", _CALL_CODE, str(tree / "hooks" / "engine"),
         op, str(project)],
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-cov-"))
    try:
        p = _repo(tmp, "none", None)
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else []
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[1] is True
            and "src/app.ts" in misses,
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "declared", _declaration("src/**"))
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else None
        add(PROBE_NAMES[1],
            isinstance(out, list) and out[1] is True
            and misses == [],
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "slugged", _declaration("src/**"))
        d = p / "docs" / "development" / "structural"
        (d / "STRUCT-001.md").rename(d / "STRUCT-001-scaffold.md")
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else None
        add(PROBE_NAMES[2],
            isinstance(out, list) and out[1] is True
            and misses == [],
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "draft", _declaration("src/**", status="draft"))
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else []
        add(PROBE_NAMES[3],
            isinstance(out, list) and "src/app.ts" in misses,
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "other-scope", _declaration("other/**"))
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else []
        add(PROBE_NAMES[4],
            isinstance(out, list) and "src/app.ts" in misses,
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "bench-scope", _declaration("scripts/bench/**"),
                  edited="scripts/bench/bench_x.py")
        out = _call(tree, p, "coverage")
        misses = out[0] if isinstance(out, list) and len(out) == 2 else []
        add(PROBE_NAMES[5],
            isinstance(out, list) and "scripts/bench/bench_x.py" in misses,
            f"out={str(out)[:140]!r}")

        p = _repo(tmp, "warning", None)
        res = _call(tree, p, "quality")
        warn = " ".join(res.get("methodology_warnings", [])) \
            if isinstance(res, dict) else ""
        add(PROBE_NAMES[6],
            "SCOPE COVERAGE" in warn and "Structural Scope" in warn,
            f"warn={warn[:180]!r}")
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
                tempfile.mkdtemp(prefix="struct-cov-base-")))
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
    print(f"structural_coverage_gap_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
