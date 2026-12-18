#!/usr/bin/env python3
"""A missing QR record is a gap only when the story claims a review.

    python3 scripts/bench/bench_qr_record_owed.py --samples docs/experiments/E-274/raw/samples.jsonl
    python3 scripts/bench/bench_qr_record_owed.py --broken   # rule-7 control

`sync-story-qr.py --check` asked "does this story own a QR record?" for every
story, whatever its status. A story created from the shipped create-story
template (`Status: backlog`, `QR Record Path` still a placeholder) therefore
turned the check red on every project that had a draft — red forever, about a
record nothing had claimed, and for a draft the red was even phrased as
"DANGLING: … names docs/quality/QR-090.md", a path the story never names.

The rule now comes from `config.REVIEWED_STATUSES` — the same vocabulary the
story stage, the methodology-record requirement and the commit gate's draft
scoping read. The probes hold everything but the status fixed, so the cells
measure the rule rather than the fixture.

`--broken` runs the same probes against HEAD's reconciler (must score below the
threshold).

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "qr_record_owed_verdict_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)
#: The shipped story template — read, never copied, so a change to what the
#: generator writes is measured instead of assumed.
STORY_TEMPLATE = TREE / "skills" / "create-story" / "references" / "template.md"


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _check(root: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TREE / "scripts" / "sync-story-qr.py"),
         "--check", "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)


def _row(root: pathlib.Path, story: str) -> dict:
    rows = {r["story"]: r for r in _load_sync(TREE).compute_sync_rows(root)}
    return rows.get(story, {})


def _load_sync(tree: pathlib.Path):
    spec = importlib.util.spec_from_file_location(
        "sync_story_qr_owed", tree / "scripts" / "sync-story-qr.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _story(root: pathlib.Path, status: str, pointer: str = "") -> pathlib.Path:
    body = f"# Story 9.1: Bir dilim\n\n- **Status:** {status}\n"
    if pointer:
        body += f"\n### QR Summary\n\n- **QR Record Path**: {pointer}\n"
    path = root / "docs" / "development" / "stories" / "S-090.md"
    _write(path, body)
    return path


def _verdict(root: pathlib.Path, story: str = "S-090.md") -> tuple[dict, str]:
    row = _row(root, story)
    return row, _check(root)


def _probe_draft_without_any_record(root: pathlib.Path) -> tuple[bool, str]:
    """backlog + no pointer: there is no review to record, so nothing is owed."""
    _story(root, "backlog")
    row, proc = _verdict(root)
    ok = (proc.returncode == 0 and not row.get("unowned")
          and not row.get("dangling")
          and "UNOWNED" not in proc.stdout and "DANGLING" not in proc.stdout)
    return ok, f"rc={proc.returncode} unowned={row.get('unowned')!r}"


def _probe_same_tree_draft_vs_review(root: pathlib.Path) -> tuple[bool, str]:
    """One tree, one filled-in pointer, two statuses — the sharpest cell.

    A draft that has pre-written its QR path is not claiming the record exists
    yet; the SAME file at `review` is claiming exactly that.
    """
    pointer = "docs/quality/QR-090.md"
    _story(root, "in-progress", pointer)
    draft_row, draft_proc = _verdict(root)
    _story(root, "review", pointer)
    review_row, review_proc = _verdict(root)
    ok = (draft_proc.returncode == 0 and not draft_row.get("dangling")
          and review_proc.returncode == 1
          and review_row.get("dangling") == pointer
          and "DANGLING" in review_proc.stdout)
    return ok, (f"draft rc={draft_proc.returncode} "
                f"dangling={draft_row.get('dangling')!r} / "
                f"review rc={review_proc.returncode} "
                f"dangling={review_row.get('dangling')!r}")


def _probe_review_without_record_names_it_unowned(root: pathlib.Path) -> tuple[bool, str]:
    """At review a record IS owed; the verdict names it UNOWNED, not DANGLING.

    "DANGLING: S-090.md names docs/quality/QR-090.md" was false — the story
    named nothing. The label is the honest half of the answer.
    """
    _story(root, "review")
    row, proc = _verdict(root)
    ok = (proc.returncode == 1 and row.get("unowned") == "docs/quality/QR-090.md"
          and row.get("dangling") == ""
          and "UNOWNED" in proc.stdout and "DANGLING" not in proc.stdout)
    return ok, f"rc={proc.returncode} unowned={row.get('unowned')!r}"


def _probe_done_with_a_missing_declaration_stays_red(root: pathlib.Path) -> tuple[bool, str]:
    """Regression guard: a `done` story naming a record that is not there."""
    _story(root, "done", "docs/quality/QR-090.md")
    row, proc = _verdict(root)
    ok = (proc.returncode == 1 and row.get("dangling") == "docs/quality/QR-090.md"
          and "DANGLING" in proc.stdout)
    return ok, f"rc={proc.returncode} dangling={row.get('dangling')!r}"


def _probe_shipped_template_draft_is_green(root: pathlib.Path) -> tuple[bool, str]:
    """The generator's own output shape must not be a standing red.

    Reads the `QR Record Path` line out of the shipped create-story template so
    the cell measures what the generator writes, not a copy of it.
    """
    try:
        template = STORY_TEMPLATE.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"cannot read {STORY_TEMPLATE}: {exc}"
    m = re.search(r"^- \*\*QR Record Path\*\*:.*$", template, re.MULTILINE)
    if not m:
        return False, "template no longer carries a QR Record Path line"
    pointer = "docs/quality/QR-090.md"   # the template's `<sequence>` filled in
    _write(root / "docs" / "development" / "stories" / "S-090.md",
           "# Story 9.1: Bir dilim\n\n- **Status:** ready-for-dev\n\n"
           "### QR Summary\n\n" + m.group(0).replace("docs/quality/QR-<sequence>.md",
                                                    pointer) + "\n")
    row, proc = _verdict(root)
    ok = (proc.returncode == 0 and not row.get("dangling")
          and not row.get("unowned"))
    return ok, f"template line={m.group(0)[:52]!r} rc={proc.returncode}"


PROBES = [
    ("a draft that owns no record is not a gap",
     _probe_draft_without_any_record),
    ("the same pointer is silent at draft and dangling at review",
     _probe_same_tree_draft_vs_review),
    ("a review with no record is UNOWNED, not a fabricated path",
     _probe_review_without_record_names_it_unowned),
    ("a done story naming a missing record stays red",
     _probe_done_with_a_missing_declaration_stays_red),
    ("the shipped create-story draft shape passes --check",
     _probe_shipped_template_draft_is_green),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="qr-record-owed-") as td:
            root = pathlib.Path(td)
            try:
                ok, detail = probe(root)
            except Exception as exc:  # a crash is a failed probe, not an abort
                ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="qr-record-owed-head-") as td:
        archive = subprocess.run(
            ["git", "archive", "HEAD", "scripts", "hooks", "skills/create-story"],
            cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL)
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
        if line.startswith("qr_record_owed_verdict_rate="):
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
                                     "impl": r["impl"]}, ensure_ascii=False) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"qr_record_owed_verdict_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
