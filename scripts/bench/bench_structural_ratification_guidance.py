#!/usr/bin/env python3
"""bench_structural_ratification_guidance — does guidance say how to ratify?

    python3 scripts/bench/bench_structural_ratification_guidance.py --samples docs/experiments/E-636/raw/samples.jsonl
    python3 scripts/bench/bench_structural_ratification_guidance.py --broken   # rule-7 control

Probes: the review, quality-record and design guidance that tells an agent how
to ratify a STRUCT declaration states BOTH halves of the action: set
`Status: ratified` and fill `Reviewed-By: QR-<...>` with an APPROVED QR record.
Filling Reviewed-By while leaving Status declared was the live trap after the
closing-story check landed.

`--broken` runs the same probes against CONTROL_BASE e0ff4975, before the
ratification guidance was aligned with the closing-story rule.

The metric is `structural_ratification_guidance_accuracy`.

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
THRESHOLD = "structural_ratification_guidance_accuracy == 1.0"
CONTROL_BASE = "e0ff4975dced24c0abdeafb901854f8795ad0f4f"

PROBES = (
    ("skills/quality-record/SKILL.md",
     ("status: ratified", "reviewed-by", "qr-<digits>", "status approved")),
    ("skills/quality-record/customize.toml",
     ("status: ratified", "reviewed-by", "qr-<digits>",
      "status is approved")),
    ("skills/code-review/customize.toml",
     ("status: ratified", "reviewed-by", "qr-<sequence>",
      "status: approved")),
    ("docs/design/structural-scope.md",
     ("set status: ratified", "fill reviewed-by",
      "story at status done",
      "requires every cited declaration to be ratified")),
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
        try:
            text = _norm((tree / rel).read_text(encoding="utf-8"))
        except OSError:
            text = ""
        missing = [needle for needle in needed if needle not in text]
        results.append({
            "check": f"{rel} states how to ratify a STRUCT declaration",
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
                tempfile.mkdtemp(prefix="struct-rat-guidance-base-")))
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
    print(f"structural_ratification_guidance_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
