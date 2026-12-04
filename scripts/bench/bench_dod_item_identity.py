#!/usr/bin/env python3
"""A DoD item is a bullet that LEADS with its id, not one that mentions it.

    python3 scripts/bench/bench_dod_item_identity.py --samples docs/experiments/E-245/raw/samples.jsonl
    python3 scripts/bench/bench_dod_item_identity.py --broken   # rule-7 control (HEAD tree)

The parser's docstring already says "a bullet or row that does not name a DoD
id is simply not a DoD item", but the implementation tested `search` over the
whole line, so a prose bullet that MENTIONS an id was an item. The live
consequence is on this tree: `docs/quality/QR-031.md` is an APPROVED record
whose Technical Debt note says "DoD-004 points at that token", and the audit
reports a missing Verify field for that sentence.

The probes drive the shipped `utils.scan_dod_items` / `utils.dod_issues` over
fixed fixtures and over the shipped QR-031. They pin both directions: prose and
the Gate 3 checklist are not items, while an unidentified story checkbox and an
identified item with no Verify are still defects.

`--broken` extracts HEAD's `hooks/` tree and runs the same probes there, where
the checklist and every mention are items. Rule 7: the control must score
below the threshold.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "dod_item_identity_accuracy == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import utils  # noqa: E402

QR_MENTION = (
    "## DoD Verification Results\n\n"
    "| DoD Item | Status | Evidence | Date |\n"
    "|----------|--------|----------|------|\n"
    "| DoD-001 | ✅ passed | pytest output | 2026-12-03 |\n"
    "\n"
    "## Technical Debt\n\n"
    "- **Renumbering note:** the record was renamed; DoD-004 points at that token.\n"
)

STORY_MENTION = (
    "- [DoD-001] All acceptance criteria met (AC: AC-001)\n"
    "  - Verify: pytest -q\n"
    "- **Renumbering note:** the record was renamed; DoD-001 points at that token.\n"
)

QR_CHECKLIST = (
    "## Checklist (Gate 3 Check)\n\n"
    "- [ ] Test coverage >= 80%\n"
    "- [x] All tests passed (unit, integration, e2e)\n"
    "- [ ] AC and DoD verification results tables present\n"
)

def _probe_qr_mention_is_not_an_item() -> tuple[bool, str]:
    items = utils.scan_dod_items(QR_MENTION, qr=True)
    issues = utils.dod_issues(QR_MENTION, qr=True)
    ok = len(items) == 1 and issues == []
    return ok, f"items={len(items)} issues={issues[:1]}"

def _probe_story_mention_is_not_an_item() -> tuple[bool, str]:
    items = utils.scan_dod_items(STORY_MENTION)
    issues = utils.dod_issues(STORY_MENTION)
    ok = len(items) == 1 and issues == []
    return ok, f"items={len(items)} issues={issues[:1]}"

def _probe_checklist_is_not_items() -> tuple[bool, str]:
    items = utils.scan_dod_items(QR_CHECKLIST, qr=True)
    issues = utils.dod_issues(QR_CHECKLIST, qr=True)
    ok = items == [] and issues == []
    return ok, f"items={len(items)} issues={issues[:1]}"

def _probe_unidentified_checkbox_still_flagged() -> tuple[bool, str]:
    issues = utils.dod_issues("- [ ] all criteria met\n")
    ok = any("without identifier" in issue for issue in issues)
    return ok, f"issues={issues[:1]}"

def _probe_missing_verify_still_flagged() -> tuple[bool, str]:
    issues = utils.dod_issues("- [DoD-001] done\n")
    ok = any("missing Verify" in issue for issue in issues)
    return ok, f"issues={issues[:1]}"

def _probe_checkbox_item_passes() -> tuple[bool, str]:
    text = "- [x] [DoD-001] done\n  - Verify: pytest -q\n"
    issues = utils.dod_issues(text)
    ok = issues == []
    return ok, f"issues={issues[:1]}"

def _probe_token_item_passes() -> tuple[bool, str]:
    text = "- [DoD-001] done\n  - Verify: pytest -q\n"
    issues = utils.dod_issues(text)
    ok = issues == []
    return ok, f"issues={issues[:1]}"

def _probe_table_row_passes() -> tuple[bool, str]:
    text = ("| DoD Item | Status | Evidence | Date |\n"
            "|----------|--------|----------|------|\n"
            "| DoD-001 | ✅ passed | pytest output | 2026-12-03 |\n")
    items = utils.scan_dod_items(text, qr=True)
    issues = utils.dod_issues(text, qr=True)
    ok = len(items) == 1 and issues == []
    return ok, f"items={len(items)} issues={issues[:1]}"

def _probe_result_bullet_passes() -> tuple[bool, str]:
    text = "- [DoD-001] DENY unapproved → ✓ PASS\n"
    items = utils.scan_dod_items(text, qr=True)
    issues = utils.dod_issues(text, qr=True)
    ok = len(items) == 1 and issues == []
    return ok, f"items={len(items)} issues={issues[:1]}"

def _probe_live_qr031_is_clean() -> tuple[bool, str]:
    # The surface that actually warned: the audit's QR write check.
    from engine.modules import audit
    path = ROOT / "docs" / "quality" / "QR-031.md"
    text = path.read_text(encoding="utf-8")
    warnings = audit._check_kopru_consumption(
        "file_editor", {"path": "docs/quality/QR-031.md", "content": text})
    ok = warnings == []
    return ok, f"warnings={warnings[:1]}"

PROBES = [
    ("a QR prose mention is not a DoD item", _probe_qr_mention_is_not_an_item),
    ("a story DoD prose mention is not an item",
     _probe_story_mention_is_not_an_item),
    ("the Gate 3 checklist is not DoD items", _probe_checklist_is_not_items),
    ("an unidentified story checkbox is still flagged",
     _probe_unidentified_checkbox_still_flagged),
    ("an identified item without Verify is still flagged",
     _probe_missing_verify_still_flagged),
    ("a checkbox item with Verify passes", _probe_checkbox_item_passes),
    ("a token item with Verify passes", _probe_token_item_passes),
    ("a QR table row with evidence passes", _probe_table_row_passes),
    ("a QR result bullet passes", _probe_result_bullet_passes),
    ("the shipped QR-031 parses clean", _probe_live_qr031_is_clean),
]

def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:  # a crashed probe is a failed probe
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results

def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"

def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="dod-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks"],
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
        if line.startswith("dod_item_identity_accuracy="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]}")
    return 0

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe to this path")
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
    print(f"dod_item_identity_accuracy={_score(results)}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
