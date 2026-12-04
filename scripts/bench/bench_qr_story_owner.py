#!/usr/bin/env python3
"""A QR's story owner is read in every form the template writes (E-249).

    python3 scripts/bench/bench_qr_story_owner.py --samples docs/experiments/E-249/raw/samples.jsonl
    python3 scripts/bench/bench_qr_story_owner.py --broken   # rule-7 control

`sync-story-qr.py` read the subject only from the table row `| Story | … |`,
which the GENERATOR writes. The shipped template writes `- **Story:** S-017`,
so every template-born QR had "no owner" and its embedded table could never
sync — a real session added a table row by hand to make the gate happy.

The probes call the shipped `qr_story_owner` and, for the end-to-end case, run
`sync-story-qr.py --check` on a throwaway project.

`--broken` extracts HEAD's script, where only the table row is read. Rule 7:
the control must score below the threshold.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "qr_story_owner_forms_accuracy == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)


def _load_script(tree: pathlib.Path):
    path = tree / "scripts" / "sync-story-qr.py"
    spec = importlib.util.spec_from_file_location("sync_story_qr_bench", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _probe_table_row() -> tuple[bool, str]:
    mod = _load_script(TREE)
    got = mod.qr_story_owner("| Story | docs/development/stories/S-007.md |\n")
    return got == "S-007", f"got={got!r}"


def _probe_bullet_field() -> tuple[bool, str]:
    mod = _load_script(TREE)
    got = mod.qr_story_owner("- **Story:** S-007\n")
    return got == "S-007", f"got={got!r}"


def _probe_path_and_slug_spellings() -> tuple[bool, str]:
    mod = _load_script(TREE)
    got_path = mod.qr_story_owner("- **Story:** docs/development/stories/S-007.md\n")
    got_slug = mod.qr_story_owner("- **Story:** 1-2-mail-bridge\n")
    ok = got_path == "S-007" and got_slug == "1-2-mail-bridge"
    return ok, f"path={got_path!r} slug={got_slug!r}"


def _probe_absent_yields_none() -> tuple[bool, str]:
    mod = _load_script(TREE)
    got = mod.qr_story_owner("# Quality Review: QR-009\n\n- **Date:** 2026-12-04\n")
    return got == "", f"got={got!r}"


def _probe_placeholder_yields_none() -> tuple[bool, str]:
    mod = _load_script(TREE)
    got = mod.qr_story_owner("- **Story:** —\n")
    return got == "", f"got={got!r}"


def _probe_end_to_end_check() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="qr-owner-") as td:
        root = pathlib.Path(td)
        (root / "docs" / "quality").mkdir(parents=True)
        stories = root / "docs" / "development" / "stories"
        stories.mkdir(parents=True)
        (stories / "S-002.md").write_text(
            "# Methodology Record: S-002\n\n- **Story key:** S-002\n\n"
            "- **QR Record Path:** docs/quality/QR-002.md\n", encoding="utf-8")
        (root / "docs" / "quality" / "QR-002.md").write_text(
            "# Quality Review: QR-002 — probe\n\n"
            "- **Date:** 2026-12-04\n- **Status:** APPROVED\n"
            "- **Story:** S-002\n", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(TREE / "scripts" / "sync-story-qr.py"),
             "--check", "--project-root", str(root)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL)
    return proc.returncode == 0, f"rc={proc.returncode} {proc.stdout.strip()[:100]}"


PROBES = [
    ("a table-row declaration resolves", _probe_table_row),
    ("a bullet-field declaration resolves", _probe_bullet_field),
    ("path and slug spellings resolve to the id", _probe_path_and_slug_spellings),
    ("an absent declaration yields no owner", _probe_absent_yields_none),
    ("an em-dash placeholder yields no owner", _probe_placeholder_yields_none),
    ("the reconciler accepts a template-born QR", _probe_end_to_end_check),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="qr-owner-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "scripts"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("qr_story_owner_forms_accuracy="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()
    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"qr_story_owner_forms_accuracy={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
