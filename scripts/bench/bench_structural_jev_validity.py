#!/usr/bin/env python3
"""bench_structural_jev_validity — does JEV read scope only from a valid declaration?

    python3 scripts/bench/bench_structural_jev_validity.py --samples docs/experiments/E-626/raw/samples.jsonl
    python3 scripts/bench/bench_structural_jev_validity.py --broken   # rule-7 control

Probes:
  1. a draft Status declaration gives the story no Code Scope
  2. a short Justification declaration gives no Code Scope
  3. a Scope claiming scripts/bench/** gives no Code Scope
  4. a ratified declaration naming a REJECTED QR gives no Code Scope
  5. a YAML frontmatter declaration gives no Code Scope
  6. a valid declared declaration supplies the Code Scope
  7. a valid ratified declaration with an APPROVED QR supplies the Code Scope
  8. a valid slugged declaration with multi-line Scope resolves both globs

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before JEV
consulted the shared declaration validity check.

The metric is `structural_jev_declaration_accuracy`.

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
THRESHOLD = "structural_jev_declaration_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

STORY = """# Story: S-901 — fixture

- **Rigor Tier:** 2

## Acceptance Criteria

- [AC-001] **Given** a declared path **When** read **Then** scoped
  - Experiment: STRUCT-051
  - Type: agent-verifiable
  - Measured: false
  - Verify: `true`
"""

PROBE_NAMES = (
    "draft Status declaration gives no scope",
    "short Justification declaration gives no scope",
    "bench-claiming Scope gives no scope",
    "ratified declaration with a REJECTED QR gives no scope",
    "YAML frontmatter declaration gives no scope",
    "valid declared declaration supplies the scope",
    "valid ratified declaration with APPROVED QR supplies the scope",
    "valid slugged multi-line declaration resolves both globs",
)

_JEV_CODE = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import jev\n"
    "story_text = pathlib.Path(sys.argv[3]).read_text(encoding='utf-8')\n"
    "story, err = jev.story_from_text(story_text, pathlib.Path('S-901.md'),\n"
    "                                 pathlib.Path(sys.argv[2]))\n"
    "print(json.dumps({'scope': story.get('code_scope') if story else None,\n"
    "                  'error': err}))\n"
)

VALID_JUSTIFICATION = (
    "Scaffold only: no path here asserts anything measurable.")


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _declaration(status: str = "declared", scope: str = "src/**",
                 justification: str = VALID_JUSTIFICATION,
                 reviewed_by: str = "") -> str:
    body = ("# Structural Scope\n"
            f"- **Status:** {status}\n"
            f"- **Justification:** {justification}\n"
            f"- **Scope:** {scope}\n")
    if reviewed_by:
        body += f"- **Reviewed-By:** {reviewed_by}\n"
    return body


def _project(root: pathlib.Path, name: str,
             files: dict[str, str],
             qr_files: dict[str, str] | None = None) -> pathlib.Path:
    project = root / name
    d = project / "docs" / "development" / "structural"
    d.mkdir(parents=True, exist_ok=True)
    for filename, body in files.items():
        path = d / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    if qr_files:
        quality = project / "docs" / "quality"
        quality.mkdir(parents=True, exist_ok=True)
        for filename, body in qr_files.items():
            (quality / filename).write_text(body, encoding="utf-8")
    (project / "story.md").write_text(STORY, encoding="utf-8")
    return project


def _call(tree: pathlib.Path, project: pathlib.Path):
    proc = subprocess.run(
        [sys.executable, "-c", _JEV_CODE, str(tree / "hooks" / "scripts"),
         str(project), str(project / "story.md")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(project),
        env=_env(project))
    try:
        payload = json.loads(proc.stdout or "null") or {}
    except ValueError:
        return None
    return payload.get("scope")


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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-jev-validity-"))
    try:
        invalid = (
            ("draft", {"STRUCT-051.md": _declaration(status="draft")}, None),
            ("short-just", {"STRUCT-051.md": _declaration(justification="short")},
             None),
            ("bench", {"STRUCT-051.md": _declaration(scope="scripts/bench/**")},
             None),
            ("rejected", {"STRUCT-051.md": _declaration(
                status="ratified", reviewed_by="QR-001")},
             {"QR-001.md": "- **Status:** REJECTED\n"}),
            ("yaml", {"STRUCT-051.md": (
                "---\nstatus: declared\n"
                f"justification: {VALID_JUSTIFICATION}\n"
                "scope: src/**\n---\n")}, None),
        )
        for index, (name, files, qr) in enumerate(invalid):
            p = _project(tmp, name, files, qr)
            scope = _call(tree, p)
            add(PROBE_NAMES[index], scope == "", f"scope={scope!r}")

        p = _project(tmp, "valid", {"STRUCT-051.md": _declaration()})
        scope = _call(tree, p)
        add(PROBE_NAMES[5], scope == "src/**", f"scope={scope!r}")

        p = _project(tmp, "ratified", {"STRUCT-051.md": _declaration(
            status="ratified", reviewed_by="QR-001")},
            {"QR-001.md": "- **Status:** APPROVED\n"})
        scope = _call(tree, p)
        add(PROBE_NAMES[6], scope == "src/**", f"scope={scope!r}")

        p = _project(tmp, "slugged", {"STRUCT-051-scaffold.md": _declaration(
            scope="src/**, package.json")})
        scope = _call(tree, p)
        add(PROBE_NAMES[7], scope == "src/**, package.json", f"scope={scope!r}")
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
                tempfile.mkdtemp(prefix="struct-jev-validity-base-")))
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
    print(f"structural_jev_declaration_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
