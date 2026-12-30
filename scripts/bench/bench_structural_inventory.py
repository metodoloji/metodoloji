#!/usr/bin/env python3
"""bench_structural_inventory — do STRUCT declarations appear in project state?

    python3 scripts/bench/bench_structural_inventory.py --samples docs/experiments/E-615/raw/samples.jsonl
    python3 scripts/bench/bench_structural_inventory.py --broken   # rule-7 control

Probes:
  1. state.record_inventory counts STRUCT-001 under STRUCT with its directory
  2. a slugged STRUCT-002-scaffold counts and _template_STRUCT.md is ignored
  3. orient's JSON inventory agrees with state and includes STRUCT
  4. orient's text digest prints `STRUCT=... (newest STRUCT-001.md)`
  5. session_start context reports Records with STRUCT for a project whose only
     record is a structural declaration
  6. a project with no declarations gains no STRUCT key

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before STRUCT
entered the record inventory.

The metric is `structural_inventory_accuracy`.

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
THRESHOLD = "structural_inventory_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBE_NAMES = (
    "state inventory counts STRUCT-001 with its directory",
    "slugged STRUCT-002-scaffold counts and _template_STRUCT.md is ignored",
    "orient JSON inventory agrees with state and includes STRUCT",
    "orient text records line prints STRUCT=1 (newest STRUCT-001.md)",
    "session_start context reports Records with STRUCT",
    "a project with no declarations gains no STRUCT key",
)

_STATE_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import state\n"
    "print(json.dumps(state.record_inventory(sys.argv[2])))\n"
)

_SESSION_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules.audit import session_start\n"
    "res = session_start({'cwd': sys.argv[2]})\n"
    "print(json.dumps({'context': res.get('additionalContext', '')}))\n"
)


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _project(root: pathlib.Path, name: str, declarations: dict[str, str]) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (project / ".metodoloji").mkdir(exist_ok=True)
    for filename, body in declarations.items():
        (d / filename).write_text(body, encoding="utf-8")
    return project


def _state_inventory(tree: pathlib.Path, project: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _STATE_CODE, str(tree / "hooks" / "engine"),
         str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(project))
    try:
        return json.loads(proc.stdout or "{}")
    except ValueError:
        return {"_error": proc.stderr}


def _orient(tree: pathlib.Path, project: pathlib.Path, *args: str):
    env = _env(project)
    proc = subprocess.run(
        [sys.executable, str(tree / "hooks" / "scripts" / "orient.py"),
         "--project-root", str(project), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=90, stdin=subprocess.DEVNULL, cwd=str(project), env=env)
    return proc


def _session_context(tree: pathlib.Path, project: pathlib.Path) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", _SESSION_CODE, str(tree / "hooks" / "engine"),
         str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=_env(project))
    try:
        return json.loads(proc.stdout or "{}").get("context", "")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-inventory-"))
    try:
        p = _project(tmp, "one", {"STRUCT-001.md": "x"})
        inv = _state_inventory(tree, p)
        info = inv.get("STRUCT") or {}
        add(PROBE_NAMES[0],
            info.get("count") == 1 and info.get("newest") == "STRUCT-001.md"
            and info.get("dirs") == ["docs/development/structural"],
            f"STRUCT={info!r}")

        p = _project(tmp, "slugged", {
            "STRUCT-001.md": "x",
            "STRUCT-002-scaffold.md": "x",
            "_template_STRUCT.md": "x",
        })
        inv = _state_inventory(tree, p)
        info = inv.get("STRUCT") or {}
        add(PROBE_NAMES[1],
            info.get("count") == 2
            and "template" not in str(info.get("newest", "")).lower(),
            f"STRUCT={info!r}")

        p = _project(tmp, "one", {"STRUCT-001.md": "x"})
        proc = _orient(tree, p, "--json")
        try:
            orient_inv = json.loads(proc.stdout or "{}").get("records", {})
        except ValueError:
            orient_inv = {}
        state_inv = _state_inventory(tree, p)
        add(PROBE_NAMES[2],
            orient_inv == state_inv and "STRUCT" in orient_inv,
            f"orient={orient_inv.get('STRUCT')!r} state={state_inv.get('STRUCT')!r}")

        proc = _orient(tree, p)
        records_line = next(
            (ln for ln in proc.stdout.splitlines()
             if ln.strip().startswith("records")), "")
        add(PROBE_NAMES[3],
            "STRUCT=1 (newest STRUCT-001.md)" in records_line,
            f"line={records_line.strip()[:160]!r}")

        context = _session_context(tree, p)
        add(PROBE_NAMES[4],
            "Records: STRUCT=1 (newest STRUCT-001.md)." in context,
            f"context={context[:200]!r}")

        p = _project(tmp, "empty", {})
        inv = _state_inventory(tree, p)
        add(PROBE_NAMES[5], "STRUCT" not in inv, f"keys={sorted(inv)}")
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
                tempfile.mkdtemp(prefix="struct-inventory-base-")))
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
    print(f"structural_inventory_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
