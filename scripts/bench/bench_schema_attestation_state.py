#!/usr/bin/env python3
"""The audit asks the schema owner whether a record owes attestation.

    python3 scripts/bench/bench_schema_attestation_state.py --samples docs/experiments/E-277/raw/samples.jsonl
    python3 scripts/bench/bench_schema_attestation_state.py --broken   # rule-7 control

CHECK 10 answered three questions per record in bash: is it attested, what date
is it, and is that date past the cut-off. The date question used a shell regex
that only read `- **Date:** YYYY-MM-DD`, so the sprint template's own dialect
(`- **Date:** Start: X — End: Y`) was unreadable and every SP record was skipped
without a word — the check had no reach over a whole record kind, and a new
unattested sprint would have been invisible. The third question treated every
post-cut-off record as a draft, so five RETIRED tombstones were warned about
with a remedy (`create-record.py`) that cannot reproduce a tombstone and whose
rewriting the retirement policy forbids as forging a withdrawn approval.

Both answers now come from `create-record.py --attest-state`, beside the schema
that defines them, and the audit only formats them. The probes hold the record
body fixed and move one field — the date dialect, the date's position relative
to the cut-off, the status, the marker, or the absence of a date — the way
E-274 held everything but the lifecycle status.

`--broken` runs the same probes against HEAD's CLI and audit.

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
THRESHOLD = "schema_attestation_state_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

_TAB = "\t"


def _write(root: pathlib.Path, rel: str, body: str) -> pathlib.Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _state(root: pathlib.Path, rel: str) -> tuple[str, str]:
    proc = subprocess.run(
        [sys.executable, str(TREE / "scripts" / "create-record.py"),
         "--attest-state", str(root / rel)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"classifier failed: {proc.stderr.strip()[-200:]}")
    _, state, detail = proc.stdout.rstrip("\n").split(_TAB, 2)
    return state, detail


def _audit(root: pathlib.Path) -> tuple[int, str]:
    """The CHECK 10 slice of the real audit, run against `root`."""
    env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
    env["OPENHANDS_PROJECT_DIR"] = str(root)
    env["METODOLOJI_PLUGIN_ROOT"] = str(TREE)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    proc = subprocess.run(
        ["sh", str(TREE / "scripts" / "check-methodology.sh"), "--only", "10"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, env=env, cwd=str(TREE), stdin=subprocess.DEVNULL)
    out = (proc.stdout or "") + (proc.stderr or "")
    i = out.find("CHECK 10: Schema-Attested Records")
    return proc.returncode, out[i:] if i != -1 else out


def _probe_marked_record_is_attested(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/experiments/E-001.md",
           "## Experiment: E-001 — x\n- **Date:** 2026-12-09\n"
           "- **Status:** completed\n"
           "- **Record Schema:** metodoloji.record/v1\n")
    return _state(root, "docs/experiments/E-001.md") == ("attested",
                                                         "metodoloji.record/v1"), ""


def _probe_unmarked_new_draft_is_unattested(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/experiments/E-001.md",
           "## Experiment: E-001 — x\n- **Date:** 2026-12-09\n"
           "- **Status:** completed\n")
    state, detail = _state(root, "docs/experiments/E-001.md")
    _, out = _audit(root)
    ok = (state == "unattested" and detail == "2026-12-09"
          and "no schema attestation" in out)
    return ok, f"state={state} audit_warns={'no schema attestation' in out}"


def _probe_retired_tombstone_owes_nothing(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/experiments/E-054.md",
           "## Experiment: E-054 — x (retired)\n- **Date:** 2026-12-04\n"
           "- **Status:** retired\n- **Retired-By:** E-253 (2026-12-04)\n")
    state, _ = _state(root, "docs/experiments/E-054.md")
    _, out = _audit(root)
    ok = (state == "retired" and "E-054.md" not in out
          and "retired tombstones: 1" in out)
    return ok, f"state={state} audit_mentions={'E-054.md' in out}"


def _probe_retired_by_alone_is_a_tombstone(root: pathlib.Path) -> tuple[bool, str]:
    """The retirement contract is also carried by the `Retired-By` field."""
    _write(root, "docs/experiments/E-055.md",
           "## Experiment: E-055 — x\n- **Date:** 2026-12-04\n"
           "- **Status:** completed\n- **Retired-By:** E-254 (2026-12-04)\n")
    return _state(root, "docs/experiments/E-055.md")[0] == "retired", ""


def _probe_sprint_date_dialect_is_readable(root: pathlib.Path) -> tuple[bool, str]:
    """`Start: … — End: …` used to be unreadable, so the record vanished."""
    _write(root, "docs/development/SP-001.md",
           "# Sprint: SP-001 — x\n"
           "- **Date:** Start: 2026-12-08 — End: 2026-12-09\n"
           "- **Status:** completed\n")
    state, detail = _state(root, "docs/development/SP-001.md")
    _, out = _audit(root)
    ok = (state == "unattested" and detail == "2026-12-09"
          and "SP-001.md" in out and "no schema attestation" in out)
    return ok, f"state={state} detail={detail} audit_names={'SP-001.md' in out}"


def _probe_sprint_span_uses_its_end_date(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/development/SP-002.md",
           "# Sprint: SP-002 — x\n"
           "- **Date:** Start: 2026-11-01 — End: 2026-11-20\n"
           "- **Status:** completed\n")
    state, detail = _state(root, "docs/development/SP-002.md")
    return (state == "unattested" and detail == "2026-11-20"), f"{state} {detail}"


def _probe_legacy_record_stays_silent(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/development/IR-001.md",
           "# Implementation Readiness: IR-001 — x\n"
           "- **Date:** 2026-10-01\n- **Status:** READY\n")
    state, _ = _state(root, "docs/development/IR-001.md")
    _, out = _audit(root)
    ok = state == "legacy" and "IR-001.md" not in out
    return ok, f"state={state} audit_mentions={'IR-001.md' in out}"


def _probe_undated_record_is_named(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/development/IR-002.md",
           "# Implementation Readiness: IR-002 — x\n- **Status:** READY\n")
    state, detail = _state(root, "docs/development/IR-002.md")
    _, out = _audit(root)
    ok = (state == "undated" and "no readable Date" in out
          and "IR-002.md" in out)
    return ok, f"state={state} audit_warns={'no readable Date' in out}"


def _probe_dotted_date_dialect_agrees(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/experiments/E-006.md",
           "## Experiment: E-006 — x\n- **Date:** 09.12.2026\n"
           "- **Status:** completed\n")
    state, detail = _state(root, "docs/experiments/E-006.md")
    return (state == "unattested" and detail == "2026-12-09"), f"{state} {detail}"


def _probe_attested_but_invalid_is_an_issue(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "docs/experiments/E-007.md",
           "## Experiment: E-007 — x\n- **Date:** 2026-12-09\n"
           "- **Status:** completed\n"
           "- **Record Schema:** metodoloji.record/v1\n")
    rc, out = _audit(root)
    ok = rc != 0 and "failed validation" in out and "ISSUE" in out
    return ok, f"rc={rc} issue={'failed validation' in out}"


def _probe_batch_validation_matches_per_record(root: pathlib.Path) -> tuple[bool, str]:
    """One interpreter start must not change a verdict.

    CHECK 10 validates every attested record in ONE `--check -` call now; this
    pins that the batch answers exactly what per-record calls answer, so the
    cost repair can never move a verdict (duration is a diagnosis, the verdict
    is the claim).
    """
    good = _write(root, "docs/development/IR-001.md",
                  "# Implementation Readiness: IR-001 — good\n"
                  "- **Date:** 2026-12-09\n- **Status:** READY\n"
                  "- **Research inputs:** E-001\n"
                  "- **Success criteria:** the audit classifies this record\n"
                  "- **Decision:** READY\n- **Next step:** proceed\n"
                  "- **Record Schema:** metodoloji.record/v1\n")
    bad = _write(root, "docs/experiments/E-002.md",
                 "## Experiment: E-002 — broken\n- **Date:** 2026-12-09\n"
                 "- **Record Schema:** metodoloji.record/v1\n")
    plain = _write(root, "docs/experiments/E-003.md",
                   "## Experiment: E-003 — unmarked\n- **Date:** 2026-12-09\n")
    paths = [str(good), str(bad), str(plain)]
    singles = []
    for path in paths:
        proc = subprocess.run(
            [sys.executable, str(TREE / "scripts" / "create-record.py"),
             "--check", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, stdin=subprocess.DEVNULL)
        singles.append(proc.returncode)
    batch = subprocess.run(
        [sys.executable, str(TREE / "scripts" / "create-record.py"),
         "--check", "-"],
        input="\n".join(paths) + "\n", capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120)
    batch_rcs = [int(line.split("\t")[1]) for line in batch.stdout.splitlines()]
    ok = batch_rcs == singles and singles == [0, 1, 0]
    return ok, f"single={singles} batch={batch_rcs}"


def _probe_live_census_partitions_every_record(root: pathlib.Path) -> tuple[bool, str]:
    """Every record is classified exactly once — no silent bucket.

    The counts are read from the audit's own summary line and compared with the
    number of records on disk, so a state the audit forgets to print shows up as
    a missing record rather than an invisible one.
    """
    roots = [ROOT]
    cloud = ROOT.parent / "cloud-mail"
    if (cloud / "docs" / "experiments").is_dir():
        roots.append(cloud)
    detail: list[str] = []
    for live in roots:
        records = [p for pattern in ("docs/experiments/E-*.md",
                                     "docs/development/IR-*.md",
                                     "docs/development/SP-*.md",
                                     "docs/development/PR-*.md")
                   for p in live.glob(pattern) if p.name != "_template.md"]
        _, out = _audit(live)
        line = next((l for l in out.splitlines()
                     if "schema-attested records:" in l), "")
        numbers = {}
        for part in ("new unattested", "retired tombstones",
                     "legacy before", "undated"):
            for token in line.split(";"):
                if part in token:
                    numbers[part] = int("".join(
                        c for c in token.split(":")[-1] if c.isdigit()) or 0)
        attested = 0
        marker = "schema-attested records: "
        if marker in line:
            attested = int("".join(c for c in line.split(marker)[1]
                                   .split("(")[0] if c.isdigit()) or 0)
        total = attested + sum(numbers.values())
        ok = total == len(records)
        detail.append(f"{live.name}: {total}/{len(records)}"
                      f" (attested={attested} {numbers})")
        if not ok:
            return False, "; ".join(detail)
    return True, "; ".join(detail)


PROBES = [
    ("a marked record is `attested`",
     _probe_marked_record_is_attested),
    ("an unmarked post-cut-off draft is `unattested` and warned about",
     _probe_unmarked_new_draft_is_unattested),
    ("a retired tombstone owes no attestation and is not warned about",
     _probe_retired_tombstone_owes_nothing),
    ("`Retired-By` alone marks a tombstone",
     _probe_retired_by_alone_is_a_tombstone),
    ("the sprint `Start: … — End: …` date dialect is readable",
     _probe_sprint_date_dialect_is_readable),
    ("a sprint spanning the cut-off is judged by its end date",
     _probe_sprint_span_uses_its_end_date),
    ("a legacy record stays silent",
     _probe_legacy_record_stays_silent),
    ("an undated record is named instead of skipped",
     _probe_undated_record_is_named),
    ("the dotted `DD.MM.YYYY` dialect agrees",
     _probe_dotted_date_dialect_agrees),
    ("an attested record that fails its schema is still an ISSUE",
     _probe_attested_but_invalid_is_an_issue),
    ("one batch `--check -` answers exactly what per-record checks answer",
     _probe_batch_validation_matches_per_record),
    ("every live record lands in exactly one attested state",
     _probe_live_census_partitions_every_record),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="schema-state-") as td:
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
    with tempfile.TemporaryDirectory(prefix="schema-state-head-") as td:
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
        if line.startswith("schema_attestation_state_rate="):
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
    print(f"schema_attestation_state_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
