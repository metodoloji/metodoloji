#!/usr/bin/env python3
"""bench_structural_guidance — do the shipped instructions match the enforced rules?

    python3 scripts/bench/bench_structural_guidance.py --samples docs/experiments/E-628/raw/samples.jsonl
    python3 scripts/bench/bench_structural_guidance.py --broken   # rule-7 control

Probes:
  1. the two shipped STRUCT templates are identical and name the slug filename
  2. the template says only a top-level active file backs a story, not an archived copy
  3. the template requires the heading id to equal the filename id
  4. the template says Reviewed-By needs QR-<digits> naming an existing APPROVED QR record
  5. the design doc says only a top-level active file backs a story, not an archived copy
  6. the design doc says the heading id must equal the filename id
  7. the design doc says Reviewed-By must resolve to a QR record whose Status is APPROVED
  8. the write-gate deny hint repeats the QR and heading rules

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
template, design doc and deny hint were aligned with the enforced rules.

The metric is `structural_guidance_accuracy`.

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
THRESHOLD = "structural_guidance_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBE_NAMES = (
    "templates are identical and name the slug filename",
    "template says top-level active only, archived does not back",
    "template requires heading id equal to filename id",
    "template says QR-<digits> must name an existing APPROVED QR record",
    "design doc says top-level active only, archived does not back",
    "design doc requires heading id equal to filename id",
    "design doc says the QR record Status must be APPROVED",
    "write deny hint repeats the QR and heading rules",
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


def _norm(text: str) -> str:
    return " ".join(text.lower().replace("`", "").replace("*", "").split())


def _env(project: pathlib.Path) -> dict:
    env = dict(os.environ)
    for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _write_hint_reason(tree: pathlib.Path) -> str:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="struct-guidance-"))
    try:
        (tmp / "src").mkdir(parents=True)
        proc = subprocess.run(
            [sys.executable, "-c", _WRITE_CODE, str(tree / "hooks" / "engine")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, stdin=subprocess.DEVNULL, cwd=str(tmp),
            env=_env(tmp))
        try:
            payload = json.loads(proc.stdout or "null") or {}
        except ValueError:
            return ""
        return str(payload.get("reason") or "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    template = (tree / "templates" / "_template_STRUCT.md").read_text(
        encoding="utf-8")
    copy = (tree / "docs" / "development" / "structural"
            / "_template_STRUCT.md").read_text(encoding="utf-8")
    design = (tree / "docs" / "design" / "structural-scope.md").read_text(
        encoding="utf-8")
    t = _norm(template)
    d = _norm(design)
    hint = _norm(_write_hint_reason(tree))

    add(PROBE_NAMES[0],
        template == copy and "struct-nnn-<slug>.md" in t,
        f"identical={template == copy} slug={'struct-nnn-<slug>.md' in t}")

    add(PROBE_NAMES[1],
        "top-level" in t and "archived copy" in t
        and "does not back a story" in t,
        f"top-level={'top-level' in t} archived={'archived copy' in t}")

    add(PROBE_NAMES[2],
        "heading id equal to the filename id" in t,
        f"heading-rule={'heading id equal to the filename id' in t}")

    add(PROBE_NAMES[3],
        "qr-<digits>" in t and "existing qr record" in t
        and "status is approved" in t,
        f"qr={'qr-<digits>' in t} existing={'existing qr record' in t} "
        f"approved={'status is approved' in t}")

    add(PROBE_NAMES[4],
        "top-level" in d and "archived copy" in d and "does not back" in d,
        f"top-level={'top-level' in d} archived={'archived copy' in d}")

    add(PROBE_NAMES[5],
        "heading id must equal its filename id" in d,
        f"heading-rule={'heading id must equal its filename id' in d}")

    add(PROBE_NAMES[6],
        "qr record whose status is approved" in d
        and "rejected, pending or missing review" in d,
        f"approved={'qr record whose status is approved' in d}")

    add(PROBE_NAMES[7],
        "qr-<digits>" in hint and "status is approved" in hint
        and "heading id equal to the filename id" in hint,
        f"hint={hint[-180:]!r}")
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
                tempfile.mkdtemp(prefix="struct-guidance-base-")))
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
    print(f"structural_guidance_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
