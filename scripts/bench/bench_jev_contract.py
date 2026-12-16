#!/usr/bin/env python3
"""bench_jev_contract — does Jev keep its own contract at the edges?

    python3 scripts/bench/bench_jev_contract.py --samples docs/experiments/E-311/raw/samples.jsonl
    python3 scripts/bench/bench_jev_contract.py --broken   # rule-7 control

Probes:
  1. an empty-answer cache entry is a miss and is discarded
  2. a cache entry with the wrong schema is a miss and is discarded
  3. choice probabilities, confidence and noul reject non-finite/out-of-range values
  4. artifact validation rejects a signal probability outside 0..1
  5. artifact validation rejects forbidden gate vocabulary (PASS/FAIL/verified)
  6. review dry-run batches match the per-group batches the run really sends
  7. a negative budget counter is sanitized to zero
  8. story scope resolves a STRUCT declaration's Scope field
  9. a valid cache entry still round-trips (answer-shaped, passes both arms)
  10. valid noul/choice/score answers still parse (answer-shaped, passes both arms)

`--broken` runs the same probes against d07bfd5, before the contract fixes:
probes 1-8 fail there, while probes 9 and 10 pass on both arms.

The metric is `jev_contract_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "jev_contract_rate == 1.0"
CONTROL_BASE = "d07bfd5"

PROBE_NAMES = (
    "an empty-answer cache entry is a miss and is discarded",
    "a cache entry with the wrong schema is a miss and is discarded",
    "choice probabilities, confidence and noul reject non-finite/out-of-range values",
    "artifact validation rejects a signal probability outside 0..1",
    "artifact validation rejects forbidden gate vocabulary (PASS/FAIL/verified)",
    "review dry-run batches match the per-group batches the run really sends",
    "a negative budget counter is sanitized to zero",
    "story scope resolves a STRUCT declaration's Scope field",
    "a valid cache entry still round-trips",
    "valid noul/choice/score answers still parse",
)

QUESTIONS = {
    "n": {"type": "noul", "criteria": {"true": "yes", "false": "no"}},
    "q": {"type": "choice", "criteria": {"a": "first", "b": "second"}},
    "s": {"type": "score", "criteria": ["zero", "one", "two"]},
}

DECLARATION = """# Structural Scope: STRUCT-051 — bench declaration

- **Status:** declared
- **Justification:** This bench path makes no measurable claim and only proves a STRUCT declaration resolves for story scope.
- **Scope:** src/**
- **Declared:** 16.12.2026
- **Reviewed-By:**
"""

STORY = """# Story: S-901 — structural scope bench

Status: ready-for-dev

- **Rigor Tier:** 2

## Story

As a maintainer I want a scope from the declaration.

## Acceptance Criteria

1. [AC-001] **Given** a declared path **When** read **Then** scoped
   - Experiment: STRUCT-051
   - Type: agent-verifiable
   - Measured: false
   - Verify: `true`

## Technical Tasks

- [ ] Task 1: touch src/a.py
"""


def _load(tree: pathlib.Path):
    for name in ("jev", "jev_runtime", "jev_questions"):
        sys.modules.pop(name, None)
    scripts = str(tree / "hooks" / "scripts")
    while scripts in sys.path:
        sys.path.remove(scripts)
    sys.path.insert(0, scripts)
    import jev as cli
    import jev_questions as q
    import jev_runtime as rt
    return cli, rt, q


def _artifact(rt, q, message: str, p: float = 0.5) -> dict:
    result = {
        "ok": True, "answers": {}, "model": "jev-test",
        "model_requested": "jev-test", "usage": {}, "error": None,
        "detail": "", "cached": False, "request_sha256": "a" * 64,
        "state_sha256": "b" * 64, "elapsed_ms": 1, "prompt_version": 1,
        "state_truncated": False, "partial": False,
    }
    return rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-901", "path": "docs/experiments/E-901.md",
                "sha256": "c" * 64},
        result=result, answers={},
        signals=[{"code": "theory_unclear", "question": "theory_is_mechanism",
                  "subject": None, "p": p, "severity": "advisory",
                  "message": message}],
        untrusted_inputs=["record"], now=lambda: 1000.0)


def _write_cache(cache, key: str, envelope: dict) -> pathlib.Path:
    path = cache._path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(envelope), encoding="utf-8")
    return path


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="jev-contract-"))
    try:
        cli, rt, q = _load(tree)

        def add(name: str, ok: bool, detail: str) -> None:
            results.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "product"})

        # 1 / 2 — cache envelopes
        cache = rt.Cache(tmp_root / "p1", 168, now=lambda: 1000.0)
        key = cache.key("jev-1.14.0", {"probe": 1}, QUESTIONS)
        path = _write_cache(cache, key, {
            "schema": q.SCHEMA_CACHE, "cache_key": key, "created_at": 1000,
            "ttl_hours": 168, "model": "jev-1.14.0", "answers": {}, "usage": {}})
        hit = cache.get(key)
        add(PROBE_NAMES[0], hit is None and not path.exists(),
            f"hit={hit is not None} file_exists={path.exists()}")

        cache2 = rt.Cache(tmp_root / "p2", 168, now=lambda: 1000.0)
        key2 = cache2.key("jev-1.14.0", {"probe": 2}, QUESTIONS)
        path2 = _write_cache(cache2, key2, {
            "schema": "wrong/v0", "cache_key": key2, "created_at": 1000,
            "ttl_hours": 168, "model": "jev-1.14.0",
            "answers": {"n": {"type": "noul", "noul": 0.5}}, "usage": {}})
        hit2 = cache2.get(key2)
        add(PROBE_NAMES[1], hit2 is None and not path2.exists(),
            f"hit={hit2 is not None} file_exists={path2.exists()}")

        # 3 — answer probability validation
        parsed = rt.parse_answers(QUESTIONS, {
            "n": {"type": "noul", "noul": float("nan")},
            "q": {"type": "choice", "choice": "a", "confidence": 1.5,
                  "probabilities": {"a": 1.2, "b": -0.1, "c": 0.5,
                                    "d": float("nan")}},
        })
        q_ok = (parsed.get("q", {}).get("probabilities") == {}
                and "confidence" not in parsed.get("q", {}))
        valid = rt.parse_answers(QUESTIONS, {
            "q": {"type": "choice", "choice": "b", "confidence": 0.6,
                  "probabilities": {"a": 0.4, "b": 0.6}}})
        valid_ok = (valid.get("q", {}).get("probabilities") == {"a": 0.4, "b": 0.6}
                    and valid.get("q", {}).get("confidence") == 0.6)
        add(PROBE_NAMES[2], "n" not in parsed and q_ok and valid_ok,
            f"bad_kept={sorted(parsed)} q={parsed.get('q')} valid={valid.get('q')}")

        # 4 / 5 — artifact validation
        issues = rt.validate_artifact(_artifact(rt, q, "ok", p=1.2))
        issues_nan = rt.validate_artifact(_artifact(rt, q, "ok", p=float("nan")))
        add(PROBE_NAMES[3],
            any("probability" in issue for issue in issues)
            and any("probability" in issue for issue in issues_nan),
            f"p120={issues} p_nan={issues_nan}")

        vocab_issues = rt.validate_artifact(_artifact(rt, q, "PASS", p=0.5))
        add(PROBE_NAMES[4],
            any("vocabulary" in issue for issue in vocab_issues),
            f"issues={vocab_issues}")

        # 6 — review dry-run batch count
        root6 = tmp_root / "p6"
        (root6 / ".metodoloji").mkdir(parents=True)
        findings = {
            "schema": q.SCHEMA_FINDINGS, "review_id": "QR-901",
            "review_mode": "full",
            "findings": [
                {"id": str(i), "title": "same words here",
                 "detail": "the same body", "triage_severity": "low"}
                for i in range(1, 31)
            ],
        }
        (root6 / "findings.json").write_text(json.dumps(findings),
                                             encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["review", "--findings", "findings.json",
                             "--project-root", str(root6), "--dry-run", "--json"])
        try:
            payload = json.loads(out.getvalue())
            batches = payload.get("batches")
            questions = len(payload.get("questions") or {})
        except ValueError:
            batches, questions = None, 0
        add(PROBE_NAMES[5], code == 0 and batches == 3,
            f"code={code} batches={batches} questions={questions}")

        # 7 — budget sanitization
        root7 = tmp_root / "p7"
        budget_dir = root7 / ".metodoloji"
        budget_dir.mkdir(parents=True)
        (budget_dir / "jev-budget.json").write_text(json.dumps({
            "schema": q.SCHEMA_BUDGET, "utc_date": "1970-01-01", "calls": -5,
        }), encoding="utf-8")
        budget = rt.Budget(root7, 2, now=lambda: 1000.0)
        before = budget.snapshot()
        reserved = budget.reserve()
        after = budget.snapshot()
        add(PROBE_NAMES[6],
            before["calls"] == 0 and reserved is None and after["calls"] == 1,
            f"before={before['calls']} reserved={reserved} after={after['calls']}")

        # 8 — story scope from STRUCT declaration
        root8 = tmp_root / "p8"
        struct_dir = root8 / "docs" / "development" / "structural"
        struct_dir.mkdir(parents=True)
        (struct_dir / "STRUCT-051.md").write_text(DECLARATION, encoding="utf-8")
        story, error = cli.story_from_text(STORY, pathlib.Path("S-901.md"), root8)
        story_questions, skipped = cli.story_questions(story)
        scope = story.get("code_scope", "")
        add(PROBE_NAMES[7],
            error is None and scope == "src/**"
            and "task_outside_scope" in story_questions,
            f"error={error} scope={scope!r} skipped={skipped}")

        # 9 — valid cache round-trip
        cache3 = rt.Cache(tmp_root / "p9", 168, now=lambda: 1000.0)
        key3 = cache3.key("jev-1.14.0", {"probe": 9}, QUESTIONS)
        cache3.put(key3, "jev-1.14.0",
                   {"n": {"type": "noul", "noul": 0.5}}, {})
        hit3 = cache3.get(key3)
        add(PROBE_NAMES[8],
            hit3 is not None and hit3["answers"]["n"]["noul"] == 0.5,
            f"hit={hit3 is not None}")

        # 10 — valid answers parse
        valid_all = rt.parse_answers(QUESTIONS, {
            "n": {"type": "noul", "noul": 0.25},
            "q": {"type": "choice", "choice": "a", "confidence": 0.8,
                  "probabilities": {"a": 0.8, "b": 0.2}},
            "s": {"type": "score", "score": 1, "confidence": 0.7,
                  "probabilities": {"0": 0.1, "1": 0.7, "2": 0.2}},
        })
        add(PROBE_NAMES[9],
            set(valid_all) == {"n", "q", "s"}
            and valid_all["n"]["noul"] == 0.25
            and valid_all["q"]["choice"] == "a"
            and valid_all["s"]["score"] == 1,
            f"keys={sorted(valid_all)}")
    except Exception as exc:
        while len(results) < len(PROBE_NAMES):
            results.append({"check": PROBE_NAMES[len(results)], "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "product"})
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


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
                tempfile.mkdtemp(prefix="jev-contract-base-")))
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
    print(f"jev_contract_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
