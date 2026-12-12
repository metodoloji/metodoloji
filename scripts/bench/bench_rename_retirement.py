#!/usr/bin/env python3
"""The retired re-measurement records leave a verified replacement (E-253).

    python3 scripts/bench/bench_rename_retirement.py --samples docs/experiments/E-253/raw/samples.jsonl
    python3 scripts/bench/bench_rename_retirement.py --broken   # rule-7 control

Five records existed only as cross-machine re-measurement evidence for older
approvals: E-054 (freshness), E-072 (corpus consistency), E-120 and E-123 (the
suite contract) and E-121 (epic advice). A naming migration made their
HMAC-bound Code Scope lines stale, and their tokens cannot be re-derived here
without re-signing somebody else's approval (forgery, not repair). They are
retired; this record re-measures the three claims whose instruments fit in one
run and declares the link from every record that cited them for those claims.
The suite-contract claim is re-measured separately by its own record, so the
signal here never depends on an audit that is waiting for this approval.

Closed set — five probes, every branch of the retirement:

  1. freshness still holds    — bench_freshness stale_delivery_rate <= 0.0
  2. consistency still holds  — bench_consistency consistency_accuracy >= 0.90
  3. epic advice still holds  — bench_orient_epic_advice accuracy >= 0.999
  4. the five records are retired — a Retirement Notice, no decision, no token
  5. every record that cited them for these claims names this record

Control: `--broken` extracts HEAD's tree, where the five records still carry
their decisions and no replacement marker exists; the same five probes must not
clear 100%. Stdlib + git, offline, deterministic; no gate key is required.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "scripts" / "bench"
BROKEN = False

REPLACEMENT = "E-253"
RETIRED = ("E-054", "E-072", "E-120", "E-121", "E-123")
LINKED = (
    "E-024", "E-025", "E-026", "E-027", "E-028", "E-029", "E-030",
    "E-031", "E-032", "E-033", "E-034", "E-053", "E-114",
)
NOTICE = "Retirement Notice"
MARKER_RE = re.compile(
    rf"^-\s*(\*\*)?Re-Measured-By:(\*\*)?\s*{REPLACEMENT}\b", re.MULTILINE)
DECISION_RE = re.compile(
    r"\*\*(Decision|Karar):\*\*\s*(APPROVED|ONAYLANDI)")
TOKEN_RE = re.compile(r"GATE-OK-")
AGG_RE = re.compile(r"^(?P<label>[a-z_]+)=(?P<value>[0-9.]+)\s")

DEFAULT_TIMEOUT = 1800
MAX_TIMEOUT = 7200


def _timeout() -> int:
    """The gate's own measurement budget, clamped exactly like the gate."""
    try:
        value = int(os.environ.get("METODOLOJI_MEASUREMENT_TIMEOUT", ""))
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT
    return max(30, min(value, MAX_TIMEOUT))


def _run(root: pathlib.Path, script: str, *args: str) -> subprocess.CompletedProcess:
    """Spawn a member bench, delegating the suite exactly as the runner does.

    The runner (`run_all.py`) runs a bench that declares `--skip-suite` with it,
    leaving the whole pytest suite to the dedicated test job. A nested spawn
    used to pass NO flag: 689s of this bench's 816s was a suite run the runner
    itself skips, and one `run_all` under load crossed the 900s budget and went
    RED with every claim green (E-279). `run_all.delegation_args` owns the rule
    (the target's own `--skip-suite` declaration), so this file does not keep a
    second copy of it.
    """
    target = root / "scripts" / "bench" / script
    if str(BENCH_DIR) not in sys.path:
        sys.path.insert(0, str(BENCH_DIR))
    from run_all import delegation_args  # noqa: PLC0415 — sibling, same tree
    return subprocess.run(
        [sys.executable, str(target), *delegation_args(target), *args],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=_timeout(), stdin=subprocess.DEVNULL)


def _aggregate(proc: subprocess.CompletedProcess, label: str) -> float | None:
    for line in ((proc.stdout or "") + (proc.stderr or "")).splitlines():
        match = AGG_RE.match(line)
        if match and match.group("label") == label:
            return float(match.group("value"))
    return None


def _freshness(root: pathlib.Path) -> tuple[bool, str]:
    proc = _run(root, "bench_freshness.py")
    rate = _aggregate(proc, "stale_delivery_rate")
    if rate is None:
        return False, f"no stale_delivery_rate (exit={proc.returncode})"
    return rate <= 0.0, f"stale_delivery_rate={rate:.4f}"


def _consistency(root: pathlib.Path) -> tuple[bool, str]:
    proc = _run(root, "bench_consistency.py")
    rate = _aggregate(proc, "consistency_accuracy")
    if rate is None:
        return False, f"no consistency_accuracy (exit={proc.returncode})"
    return rate >= 0.90, f"consistency_accuracy={rate:.2f}"


def _epic_advice(root: pathlib.Path) -> tuple[bool, str]:
    proc = _run(root, "bench_orient_epic_advice.py")
    rate = _aggregate(proc, "digest_epic_advice_accuracy")
    if rate is None:
        return False, f"no digest_epic_advice_accuracy (exit={proc.returncode})"
    return rate >= 0.999, f"digest_epic_advice_accuracy={rate:.4f}"


def _retired(root: pathlib.Path) -> tuple[bool, str]:
    problems = []
    for rid in RETIRED:
        path = root / "docs" / "experiments" / f"{rid}.md"
        if not path.is_file():
            continue  # absent is a valid retirement
        text = path.read_text(encoding="utf-8")
        if NOTICE not in text:
            problems.append(f"{rid} carries no {NOTICE}")
        if DECISION_RE.search(text):
            problems.append(f"{rid} still carries a decision")
        if TOKEN_RE.search(text):
            problems.append(f"{rid} still carries a gate token")
    return not problems, ("all 5 retired" if not problems else "; ".join(problems))


def _linked(root: pathlib.Path) -> tuple[bool, str]:
    missing = []
    for rid in LINKED:
        path = root / "docs" / "experiments" / f"{rid}.md"
        if not path.is_file() or not MARKER_RE.search(path.read_text(encoding="utf-8")):
            missing.append(rid)
    return not missing, (f"{len(LINKED)}/{len(LINKED)} name the replacement"
                         if not missing else "no marker: " + ", ".join(missing))


PROBES = (
    ("freshness still holds", _freshness),
    ("consistency still holds", _consistency),
    ("epic advice still holds", _epic_advice),
    ("the five records are retired", _retired),
    ("every citation names the replacement", _linked),
)


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """HEAD's whole tree, so each member resolves its own ROOT."""
    import io

    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "HEAD"],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive HEAD: {out.stderr[:200]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def run(root: pathlib.Path) -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe(root)
        except Exception as exc:  # a probe that cannot answer is a failure
            ok, detail = False, f"probe error: {type(exc).__name__}: {exc}"
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "reference"})
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here (the gate recomputes x/n)")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: measure HEAD's pre-retirement tree")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench always delegates "
                         "the suite to the dedicated test job, so the flag "
                         "changes nothing")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="retire-tree-") as td:
        root = _base_tree(pathlib.Path(td)) if args.broken else ROOT
        results = run(root)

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
    print(f"retirement_contract_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
