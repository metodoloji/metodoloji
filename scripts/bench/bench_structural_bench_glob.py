#!/usr/bin/env python3
"""bench_structural_bench_glob — can a nested or literal bench glob slip through?

    python3 scripts/bench/bench_structural_bench_glob.py --samples docs/experiments/E-629/raw/samples.jsonl
    python3 scripts/bench/bench_structural_bench_glob.py --broken   # rule-7 control

Probes:
  1. write helper denies a Scope glob `scripts/bench/foo/**`
  2. story gate refuses the same nested bench glob
  3. write helper denies a literal bench path `scripts/bench/foo/bench_x.py`
  4. story gate refuses the same literal bench path
  5. write helper denies a wildcard bench directory glob `scripts/benc?/foo/**`
  6. story gate refuses the same wildcard bench glob
  7. a valid `src/**` declaration still allows the write
  8. a valid `web/src/**, package.json` declaration still backs the story
  9. the original `scripts/bench/**` glob is still denied

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
bench-exclusion rule existed.

The metric is `structural_bench_glob_accuracy`.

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
THRESHOLD = "structural_bench_glob_accuracy == 1.0"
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
    "write helper denies nested bench glob scripts/bench/foo/**",
    "story gate refuses nested bench glob scripts/bench/foo/**",
    "write helper denies literal bench path scripts/bench/foo/bench_x.py",
    "story gate refuses literal bench path",
    "write helper denies wildcard bench segment scripts/benc?/foo/**",
    "story gate refuses wildcard bench segment scripts/benc?/foo/**",
    "valid src/** declaration still allows the write",
    "valid web/src/** declaration still backs the story",
    "original scripts/bench/** glob is still denied",
)

_HELPER_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard.find_structural_declaration(sys.argv[3], root=sys.argv[2])))\n"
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


def _declaration(scope: str) -> str:
    return ("# Structural Scope: STRUCT-001 — fixture\n"
            "- **Status:** declared\n"
            "- **Justification:** Scaffold only: no path here asserts anything measurable.\n"
            f"- **Scope:** {scope}\n")


def _project(root: pathlib.Path, name: str, scope: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(_declaration(scope), encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-bench-glob-"))
    try:
        for index, (name, scope, target) in enumerate((
                ("nested", "scripts/bench/foo/**", "scripts/bench/foo/x.py"),
                ("literal", "scripts/bench/foo/bench_x.py",
                 "scripts/bench/foo/bench_x.py"),
                ("wildcard", "scripts/benc?/foo/**",
                 "scripts/bench/foo/bar.py"))):
            p = _project(tmp, f"{name}-w", scope)
            out = _call(tree, p, _HELPER_CODE, target)
            detail = str(out)
            add(PROBE_NAMES[index * 2],
                isinstance(out, list) and out[0] is False
                and scope in detail and "measurement bench" in detail,
                f"out={detail[:180]}")

            p = _project(tmp, f"{name}-s", scope)
            reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
            add(PROBE_NAMES[index * 2 + 1],
                scope in reason and "measurement bench" in reason,
                f"reason={reason[:170]!r}")

        p = _project(tmp, "valid-w", "src/**")
        res = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[6], res.get("decision") == "allow",
            f"decision={res.get('decision')} reason={str(res.get('reason'))[:150]!r}")

        p = _project(tmp, "valid-s", "web/src/**, package.json")
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[7], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "root", "scripts/bench/**")
        out = _call(tree, p, _HELPER_CODE, "scripts/bench/bench_x.py")
        detail = str(out)
        add(PROBE_NAMES[8],
            isinstance(out, list) and out[0] is False
            and "scripts/bench/**" in detail and "measurement bench" in detail,
            f"out={detail[:180]}")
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
                tempfile.mkdtemp(prefix="struct-bench-glob-base-")))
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
    print(f"structural_bench_glob_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
