#!/usr/bin/env python3
"""bench_structural_template_placeholders — can an unfilled template field grant a scope?

    python3 scripts/bench/bench_structural_template_placeholders.py --samples docs/experiments/E-632/raw/samples.jsonl
    python3 scripts/bench/bench_structural_template_placeholders.py --broken   # rule-7 control

Probes:
  1. write helper denies a declaration with the template Justification placeholder
  2. story gate refuses the same declaration
  3. write helper denies a declaration with the template Scope placeholder
  4. story gate refuses the same Scope placeholder declaration
  5. write helper denies the Scope placeholder for package.json (a glob it contains)
  6. a valid declared declaration with real values still allows the write
  7. a valid declared declaration with real values still backs the story
  8. a Status placeholder `<declared | ratified>` is still refused

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before
template-placeholder fields were refused.

The metric is `structural_template_placeholder_accuracy`.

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
THRESHOLD = "structural_template_placeholder_accuracy == 1.0"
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
    "write helper denies template Justification placeholder",
    "story gate refuses template Justification placeholder",
    "write helper denies template Scope placeholder",
    "story gate refuses template Scope placeholder",
    "write helper denies Scope placeholder for package.json",
    "valid real declaration still allows the write",
    "valid real declaration still backs the story",
    "Status placeholder <declared | ratified> is refused",
)

JUSTIFICATION_PLACEHOLDER = (
    "<at least 40 characters. What makes these paths non-empirical? "
    "Name the experiment that owns the measurable claims of this slice, "
    "if one exists.>")
SCOPE_PLACEHOLDER = (
    "<globs, comma or space separated, e.g. src/**, package.json, "
    "tsconfig.json>")
REAL_JUSTIFICATION = "Scaffold only: no path here asserts anything measurable."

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


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(status: str = "declared",
                 justification: str = REAL_JUSTIFICATION,
                 scope: str = "src/**") -> str:
    return ("# Structural Scope: STRUCT-001 — fixture\n"
            f"- **Status:** {status}\n"
            f"- **Justification:** {justification}\n"
            f"- **Scope:** {scope}\n")


def _project(root: pathlib.Path, name: str, body: str) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    (d / "STRUCT-001.md").write_text(body, encoding="utf-8")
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-placeholders-"))
    try:
        just_bad = _declaration(justification=JUSTIFICATION_PLACEHOLDER)
        p = _project(tmp, "just-w", just_bad)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[0],
            isinstance(out, list) and out[0] is False
            and "Justification" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "just-s", just_bad)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[1],
            "Justification" in reason and "placeholder" in reason,
            f"reason={reason[:170]!r}")

        scope_bad = _declaration(scope=SCOPE_PLACEHOLDER)
        p = _project(tmp, "scope-w", scope_bad)
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[2],
            isinstance(out, list) and out[0] is False
            and "Scope" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "scope-s", scope_bad)
        reason = str(_call(tree, p, _REASON_CODE, TABLE) or "")
        add(PROBE_NAMES[3],
            "Scope" in reason and "placeholder" in reason,
            f"reason={reason[:170]!r}")

        p = _project(tmp, "scope-pkg", scope_bad)
        out = _call(tree, p, _HELPER_CODE, "package.json")
        detail = str(out)
        add(PROBE_NAMES[4],
            isinstance(out, list) and out[0] is False
            and "Scope" in detail and "placeholder" in detail,
            f"out={detail[:180]}")

        p = _project(tmp, "valid-w", _declaration())
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        add(PROBE_NAMES[5],
            isinstance(out, list) and out[0] is True,
            f"out={str(out)[:180]}")

        p = _project(tmp, "valid-s", _declaration())
        reason = _call(tree, p, _REASON_CODE, TABLE)
        add(PROBE_NAMES[6], reason == "", f"reason={str(reason)[:160]!r}")

        p = _project(tmp, "status", _declaration(status="<declared | ratified>"))
        out = _call(tree, p, _HELPER_CODE, "src/app.ts")
        detail = str(out)
        add(PROBE_NAMES[7],
            isinstance(out, list) and out[0] is False
            and "Status" in detail,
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
                tempfile.mkdtemp(prefix="struct-placeholders-base-")))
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
    print(f"structural_template_placeholder_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
