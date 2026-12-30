#!/usr/bin/env python3
"""bench_structural_skill_guidance — do skill instructions match the STRUCT rules?

    python3 scripts/bench/bench_structural_skill_guidance.py --samples docs/experiments/E-631/raw/samples.jsonl
    python3 scripts/bench/bench_structural_skill_guidance.py --broken   # rule-7 control

Probes: every shipped skill or command that tells an agent how to create,
implement, review or ratify a STRUCT declaration states the enforced rules:
active top-level file (or slug), heading id equal to filename id, bullet
fields (not YAML), never scripts/bench/**, and for a ratified declaration
Reviewed-By naming an APPROVED QR record.

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
skill and command guidance was aligned with the enforced rules.

The metric is `structural_skill_guidance_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "structural_skill_guidance_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBES = (
    ("skills/dev-story/SKILL.md",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("skills/dev-story/customize.toml",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("skills/dev-auto/customize.toml",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("skills/quick-dev/customize.toml",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("skills/create-story/customize.toml",
     ("active top-level", "heading id equal to filename id", "bullet fields",
      "scripts/bench/**", "reviewed-by", "approved qr record")),
    ("skills/quality-record/SKILL.md",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status approved")),
    ("skills/quality-record/customize.toml",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("skills/code-review/customize.toml",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status: approved")),
    ("skills/research-experiment/SKILL.md",
     ("active top-level", "heading id equal to filename id", "not yaml",
      "scripts/bench/**", "reviewed-by", "status is approved")),
    ("commands/init.md",
     ("active top-level", "heading id equal to filename id", "bullet fields",
      "reviewed-by", "approved qr record")),
)


def _norm(text: str) -> str:
    return " ".join(text.lower().replace("`", "").split())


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
    for rel, needed in PROBES:
        path = tree / rel
        try:
            text = _norm(path.read_text(encoding="utf-8"))
        except OSError:
            text = ""
        missing = [needle for needle in needed if needle not in text]
        results.append({
            "check": f"{rel} states required STRUCT rules",
            "ok": not missing,
            "detail": f"missing={missing}" if missing else "all present",
            "impl": "product",
        })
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
                tempfile.mkdtemp(prefix="struct-skill-guidance-base-")))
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
    print(f"structural_skill_guidance_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
