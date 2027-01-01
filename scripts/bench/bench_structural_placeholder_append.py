#!/usr/bin/env python3
"""bench_structural_placeholder_append — does a placeholder with extra text still grant scope?

    python3 scripts/bench/bench_structural_placeholder_append.py --samples docs/experiments/E-643/raw/samples.jsonl
    python3 scripts/bench/bench_structural_placeholder_append.py --broken   # rule-7 control

Probes:
  1. write helper denies the Scope template placeholder with an appended continuation glob
  2. write helper denies the same declaration for a placeholder example glob (package.json)
  3. write helper denies the same declaration for the appended glob (lib/x.ts)
  4. story gate refuses the same placeholder declaration
  5. guard.guard denies the write for the same placeholder declaration
  6. write helper denies the Scope placeholder with a glob appended on the same line
  7. write helper denies the Justification placeholder with a trailing sentence
  8. a fully wrapped Scope placeholder is still refused
  9. a real Scope declaration still allows the write
 10. a real Scope declaration still backs the story

`--broken` runs the same probes against CONTROL_BASE 4061d105, before a
placeholder with appended text was refused.

The metric is `structural_placeholder_append_accuracy`.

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
THRESHOLD = "structural_placeholder_append_accuracy == 1.0"
CONTROL_BASE = "4061d10525e411fb9dd8e1d89c9505d5142db743"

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
    "write helper denies appended Scope placeholder for src/app.ts",
    "write helper denies appended Scope placeholder for package.json",
    "write helper denies appended Scope placeholder for lib/x.ts",
    "story gate refuses appended Scope placeholder",
    "guard.guard denies appended Scope placeholder",
    "write helper denies same-line appended Scope placeholder",
    "write helper denies Justification placeholder with trailing sentence",
    "fully wrapped Scope placeholder is still refused",
    "real declaration still allows the write",
    "real declaration still backs the story",
)

REAL_JUSTIFICATION = "Scaffold only: no path here asserts anything measurable."
SCOPE_PLACEHOLDER = (
    "<globs, comma or space separated, e.g. src/**, package.json, "
    "tsconfig.json>")

_HELPER_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard.find_structural_declaration(sys.argv[3], root=sys.argv[2])))\n"
)

_REASON_CODE = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import guard\n"
    "print(json.dumps(guard._dangling_structural_reason(sys.argv[3], sys.argv[2])))\n"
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


def _declaration(scope: str = "src/**",
                 justification: str = REAL_JUSTIFICATION) -> str:
    return ("# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "- **Status:** declared\n"
            f"- **Justification:** {justification}\n"
            f"- **Scope:** {scope}\n"
            "- **Declared:** 21.10.2026\n")


def _project(root: pathlib.Path, name: str, body: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(body, encoding="utf-8")
    (project / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-placeholder-append-"))
    try:
        appended = (
            "# Structural Scope: STRUCT-001 — fixture\n"
            "\n"
            "- **Status:** declared\n"
            f"- **Justification:** {REAL_JUSTIFICATION}\n"
            f"- **Scope:** {SCOPE_PLACEHOLDER}\n"
            "  lib/**\n"
            "- **Declared:** 21.10.2026\n"
        )
        for index, target in enumerate(("src/app.ts", "package.json",
                                        "lib/x.ts")):
            p = _project(tmp, f"append-helper-{index}", appended)
            out = _call(tree, p, _HELPER_CODE, target)
            detail = str(out)
            add(PROBE_NAMES[index],
                isinstance(out, list) and out[0] is False
                and "Scope" in detail and "placeholder" in detail,
                f"out={detail[:180]}")

        p = _project(tmp, "append-story", appended)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[3],
            "Scope" in reason and "placeholder" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "append-write", appended)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[4],
            isinstance(out, dict) and out.get("decision") == "deny",
            f"out={str(out)[:180]}")

        same_line = _declaration(scope=f"{SCOPE_PLACEHOLDER} lib/**")
        p = _project(tmp, "same-line", same_line)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[5],
            isinstance(out, list) and out[0] is False
            and "Scope" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        just_appended = _declaration(
            justification="<at least 40 characters. What makes these paths "
                          "non-empirical?> The measurable claims live in E-004.")
        p = _project(tmp, "just-appended", just_appended)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[6],
            isinstance(out, list) and out[0] is False
            and "Justification" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        wrapped = _declaration(scope=SCOPE_PLACEHOLDER)
        p = _project(tmp, "wrapped", wrapped)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[7],
            isinstance(out, list) and out[0] is False
            and "Scope" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        real = _declaration(scope="src/**, lib/**")
        p = _project(tmp, "real-write", real)
        out = _call(tree, p, _WRITE_CODE)
        add(PROBE_NAMES[8],
            isinstance(out, dict) and out.get("decision") == "allow",
            f"out={str(out)[:180]}")

        p = _project(tmp, "real-story", real)
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[9], reason == "", f"reason={str(reason)[:160]!r}")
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
                tempfile.mkdtemp(prefix="struct-placeholder-append-base-")))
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
    print(f"structural_placeholder_append_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
