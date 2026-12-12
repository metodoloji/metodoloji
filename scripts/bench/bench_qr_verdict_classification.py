#!/usr/bin/env python3
"""The audit asks the QR owner what a Quality Record's verdict is.

    python3 scripts/bench/bench_qr_verdict_classification.py --samples docs/experiments/E-278/raw/samples.jsonl
    python3 scripts/bench/bench_qr_verdict_classification.py --broken   # rule-7 control

CHECK 5 classified QR records in bash with two uppercase greps:

    Status:[* ]*APPROVED
    Status:[* ]*REJECTED|QR Status: (fail|failed)

The engine's own reader (`hooks/engine/modules/story_quality.py::_qr_status`)
accepts the canonical bullet in ANY case and the bridge `| Status | approved |`
row, and explicitly refuses `| QR Status | … |` — a DIFFERENT field that names
the DoD roll-up, not the verdict. The audit's grep therefore disagreed with
every other surface: live cloud-mail had 12 approved records (`- **Status:**
approved`, lowercase) reported as "status unknown", while a bare
`| QR Status | fail |` would have been read as a failure the record does not
contain.

CHECK 5 now asks `scripts/create-qr-record.py --status`, which delegates to the
engine owner; the audit only formats `approved / rejected / pending / unknown`.
The probes hold the record body fixed and move only the verdict carrier — the
bullet or the row, the case, the verdict word, or a different field — the way
E-274 held everything but the lifecycle status.

`--broken` runs the same probes against HEAD's audit and CLI.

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
THRESHOLD = "qr_verdict_classification_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

_TAB = "\t"


def _record(path: pathlib.Path, body: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _status(root: pathlib.Path, rel: str) -> tuple[str, str]:
    proc = subprocess.run(
        [sys.executable, str(TREE / "scripts" / "create-qr-record.py"),
         "--status", str(root / rel)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"reader failed: {proc.stderr.strip()[-200:]}")
    _, kind, value = proc.stdout.rstrip("\n").split(_TAB, 2)
    return kind, value


def _audit(root: pathlib.Path) -> tuple[int, str]:
    """The CHECK 5 slice of the real audit, run against `root`."""
    env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
    env["OPENHANDS_PROJECT_DIR"] = str(root)
    env["METODOLOJI_PLUGIN_ROOT"] = str(TREE)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    proc = subprocess.run(
        ["sh", str(TREE / "scripts" / "check-methodology.sh"), "--only", "5"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env, cwd=str(TREE), stdin=subprocess.DEVNULL)
    out = (proc.stdout or "") + (proc.stderr or "")
    i = out.find("CHECK 5: Quality Records")
    return proc.returncode, out[i:] if i != -1 else out


def _counts(section: str) -> dict[str, int]:
    counts = {}
    for line in section.splitlines():
        for label in ("Total QR records", "Passed", "Failed", "Pending", "Unknown"):
            prefix = f"  {label}: "
            if line.startswith(prefix):
                counts[label] = int(line[len(prefix):].strip() or 0)
    return counts


def _probe_lowercase_bullet_is_approved(root: pathlib.Path) -> tuple[bool, str]:
    """The live gap: `- **Status:** approved` read as "status unknown"."""
    _record(root / "docs/quality/QR-001.md",
            "# Quality Record: QR-001\n- **Status:** approved\n")
    kind, value = _status(root, "docs/quality/QR-001.md")
    _, out = _audit(root)
    counts = _counts(out)
    ok = (kind == "approved" and counts.get("Passed") == 1
          and counts.get("Unknown") == 0)
    return ok, f"kind={kind} counts={counts}"


def _probe_uppercase_bullet_is_approved(root: pathlib.Path) -> tuple[bool, str]:
    _record(root / "docs/quality/QR-001.md",
            "# Quality Record: QR-001\n- **Status:** APPROVED\n")
    kind, _ = _status(root, "docs/quality/QR-001.md")
    return kind == "approved", kind


def _probe_table_row_is_approved(root: pathlib.Path) -> tuple[bool, str]:
    """The bridge schema writes `| Status | approved |`, not the bullet."""
    _record(root / "docs/quality/QR-002.md",
            "# Quality Record: QR-002\n\n| Status | approved |\n")
    kind, _ = _status(root, "docs/quality/QR-002.md")
    _, out = _audit(root)
    return (kind == "approved" and _counts(out).get("Passed") == 1), kind


def _probe_qr_status_row_is_a_different_field(root: pathlib.Path) -> tuple[bool, str]:
    """`| QR Status | pass |` names the DoD roll-up; it is not the verdict."""
    _record(root / "docs/quality/QR-003.md",
            "# Quality Record: QR-003\n\n| QR Status | pass |\n")
    kind, _ = _status(root, "docs/quality/QR-003.md")
    _, out = _audit(root)
    counts = _counts(out)
    ok = kind == "unknown" and counts.get("Passed", 0) == 0 and counts.get("Unknown") == 1
    return ok, f"kind={kind} counts={counts}"


def _probe_rejected_bullet_is_rejected(root: pathlib.Path) -> tuple[bool, str]:
    _record(root / "docs/quality/QR-004.md",
            "# Quality Record: QR-004\n- **Status:** REJECTED\n")
    kind, _ = _status(root, "docs/quality/QR-004.md")
    _, out = _audit(root)
    return (kind == "rejected" and _counts(out).get("Failed") == 1), kind


def _probe_cross_mark_is_rejected(root: pathlib.Path) -> tuple[bool, str]:
    """The record's sections write `✗ FAIL`; the verdict vocabulary owns it."""
    _record(root / "docs/quality/QR-005.md",
            "# Quality Record: QR-005\n- **Status:** ✗ FAIL\n")
    kind, _ = _status(root, "docs/quality/QR-005.md")
    return kind == "rejected", kind


def _probe_in_review_is_pending_not_unknown(root: pathlib.Path) -> tuple[bool, str]:
    """A record with no verdict yet is PENDING, not unreadable."""
    _record(root / "docs/quality/QR-006.md",
            "# Quality Record: QR-006\n- **Status:** in-review\n")
    kind, value = _status(root, "docs/quality/QR-006.md")
    _, out = _audit(root)
    counts = _counts(out)
    ok = (kind == "pending" and counts.get("Pending") == 1
          and counts.get("Unknown") == 0)
    return ok, f"kind={kind} counts={counts}"


def _probe_revised_is_pending(root: pathlib.Path) -> tuple[bool, str]:
    _record(root / "docs/quality/QR-007.md",
            "# Quality Record: QR-007\n- **Status:** REVISED\n")
    kind, _ = _status(root, "docs/quality/QR-007.md")
    return kind == "pending", kind


def _probe_empty_bullet_does_not_capture_the_next_line(root: pathlib.Path) -> tuple[bool, str]:
    """A blank field must not borrow the next heading as its verdict."""
    _record(root / "docs/quality/QR-008.md",
            "# Quality Record: QR-008\n- **Status:**\n## DoD\n- **Status:** approved\n")
    kind, value = _status(root, "docs/quality/QR-008.md")
    return (kind == "unknown" and value == ""), f"kind={kind} value={value!r}"


def _probe_unfilled_template_line_is_unknown(root: pathlib.Path) -> tuple[bool, str]:
    _record(root / "docs/quality/QR-009.md",
            "# Quality Record: QR-009\n"
            "- **Status:** in-review | APPROVED | REJECTED | REVISED\n")
    kind, _ = _status(root, "docs/quality/QR-009.md")
    return kind == "unknown", kind


def _probe_batch_matches_per_file(root: pathlib.Path) -> tuple[bool, str]:
    """One interpreter start for the corpus must not move a verdict."""
    bodies = {
        "QR-010.md": "- **Status:** approved\n",
        "QR-011.md": "\n| Status | approved |\n",
        "QR-012.md": "- **Status:** REJECTED\n",
        "QR-013.md": "- **Status:** in-review\n",
        "QR-014.md": "\n| QR Status | pass |\n",
    }
    paths = []
    for name, body in bodies.items():
        paths.append(_record(root / "docs/quality" / name,
                             f"# Quality Record: {name[:-3]}\n{body}"))
    single = [_status(root, p.relative_to(root).as_posix())[0] for p in paths]
    proc = subprocess.run(
        [sys.executable, str(TREE / "scripts" / "create-qr-record.py"),
         "--status", "-"],
        input="\n".join(str(p) for p in paths) + "\n", capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120)
    batch = [line.split(_TAB)[1] for line in proc.stdout.splitlines()]
    ok = batch == single == ["approved", "approved", "rejected", "pending", "unknown"]
    return ok, f"single={single} batch={batch}"


def _probe_live_audit_agrees_with_the_owner(root: pathlib.Path) -> tuple[bool, str]:
    """Every live QR record lands in one bucket, and both surfaces agree.

    The claim is the agreement, not a hard-coded tally: for each live tree the
    audit's own counts are compared with a classification of the same files by
    the owner. A record the audit drops (unknown) shows up as a mismatch.
    """
    live_roots = [ROOT]
    cloud = ROOT.parent / "cloud-mail"
    if (cloud / "docs" / "quality").is_dir():
        live_roots.append(cloud)
    details: list[str] = []
    for live in live_roots:
        files = sorted((live / "docs" / "quality").glob("QR-*.md"))
        if not files:
            continue
        expected = {"approved": 0, "rejected": 0, "pending": 0, "unknown": 0}
        for path in files:
            expected[_status(live, path.relative_to(live).as_posix())[0]] += 1
        _, out = _audit(live)
        counts = _counts(out)
        actual = {
            "approved": counts.get("Passed", 0),
            "rejected": counts.get("Failed", 0),
            "pending": counts.get("Pending", 0),
            "unknown": counts.get("Unknown", 0),
        }
        total = counts.get("Total QR records", 0)
        ok = actual == expected and total == len(files) and sum(actual.values()) == len(files)
        details.append(f"{live.name}: audit={actual} owner={expected} total={total}/{len(files)}")
        if not ok:
            return False, "; ".join(details)
    return True, "; ".join(details)


PROBES = [
    ("a lowercase `- **Status:** approved` bullet is an approval",
     _probe_lowercase_bullet_is_approved),
    ("an uppercase `- **Status:** APPROVED` bullet is an approval",
     _probe_uppercase_bullet_is_approved),
    ("the bridge `| Status | approved |` row is an approval",
     _probe_table_row_is_approved),
    ("`| QR Status | pass |` is a different field, not the verdict",
     _probe_qr_status_row_is_a_different_field),
    ("`- **Status:** REJECTED` is a rejection",
     _probe_rejected_bullet_is_rejected),
    ("a `✗ FAIL` verdict is a rejection",
     _probe_cross_mark_is_rejected),
    ("`in-review` is pending, never unknown",
     _probe_in_review_is_pending_not_unknown),
    ("`REVISED` is pending (a re-review still owes a verdict)",
     _probe_revised_is_pending),
    ("an empty Status bullet does not capture the next line",
     _probe_empty_bullet_does_not_capture_the_next_line),
    ("the unfilled template line is unknown, not a verdict",
     _probe_unfilled_template_line_is_unknown),
    ("one batch `--status -` answers exactly what per-file reads answer",
     _probe_batch_matches_per_file),
    ("the live audit's counts agree with the owner on every record",
     _probe_live_audit_agrees_with_the_owner),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="qr-verdict-") as td:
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
    with tempfile.TemporaryDirectory(prefix="qr-verdict-head-") as td:
        archive = subprocess.run(
            ["git", "archive", "HEAD", "scripts"],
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
        if line.startswith("qr_verdict_classification_rate="):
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
    print(f"qr_verdict_classification_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
