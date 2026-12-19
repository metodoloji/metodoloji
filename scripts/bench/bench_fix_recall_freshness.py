#!/usr/bin/env python3
"""bench_fix_recall_freshness — does audit trust only a current proven fix?

    python3 scripts/bench/bench_fix_recall_freshness.py --samples docs/experiments/E-327/raw/samples.jsonl
    python3 scripts/bench/bench_fix_recall_freshness.py --broken   # rule-7 control

Probes:
  1. a current fix is recalled before the generic hint
  2. a stale fix with a scoped commit is not recalled
  3. an unknown fix after an unscoped commit is not recalled
  4. a retired fix is not recalled
  5. preserved invariant: a failure with no fix keeps the hardcoded hint

`--broken` makes freshness annotate CURRENT for every key, reproducing the
pre-fix rule that recalled any non-retired fix regardless of its code state.

The metric is `fix_recall_freshness_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import audit as audit_mod  # noqa: E402
from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402

THRESHOLD = "fix_recall_freshness_accuracy == 1.0"
FAILURE_OUTPUT = "Error: listen EADDRINUSE: address already in use :::3000"

PROBE_NAMES = (
    "a current fix is recalled before the generic hint",
    "a stale fix with a scoped commit is not recalled",
    "an unknown fix after an unscoped commit is not recalled",
    "a retired fix is not recalled",
    "preserved invariant: a failure with no fix keeps the hardcoded hint",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL)


def _commit(root: pathlib.Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _record(root: pathlib.Path, key: str, scope: str) -> None:
    path = root / "docs" / "experiments" / f"{key}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {key} — fixture\n"
        f"- **Status:** completed\n"
        f"- **Code Scope:** {scope}\n"
        f"- **Decision:** APPROVED — fixture\n", encoding="utf-8")


def _base_repo(prefix: str) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    return root


def _audit_warnings(root: pathlib.Path) -> list:
    old_cwd = os.environ.get("CLAUDE_PROJECT_DIR")
    old_oh = os.environ.get("OPENHANDS_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    original_annotate = fr.annotate
    if _BROKEN:
        fr.annotate = lambda *args, **kwargs: {"verdict": fr.CURRENT}
    try:
        res = audit_mod.audit({
            "tool_name": "Bash",
            "tool_input": {"command": "python app.py"},
            "tool_response": {"stdout": "", "stderr": FAILURE_OUTPUT},
        })
        return list(res.get("methodology_warnings") or [])
    finally:
        fr.annotate = original_annotate
        if old_cwd is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_cwd
        if old_oh is None:
            os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        else:
            os.environ["OPENHANDS_PROJECT_DIR"] = old_oh


def _setup_current(root: pathlib.Path) -> None:
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use",
                 "Kill the process on :3000, then restart", type_="fix")


def _setup_stale(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use",
                 "Kill the process on :3000, then restart", type_="fix")
    bb.link(str(root), "fix.port_in_use", "E-900", relation="informs")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "engine moves on")


def _setup_unknown(root: pathlib.Path) -> None:
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use",
                 "Kill the process on :3000, then restart", type_="fix")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "engine moves on")


def _setup_retired(root: pathlib.Path) -> None:
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use", "old path", type_="fix")
    bb.retire(str(root), "fix.port_in_use", reason="wrong")


def _setup_absent(root: pathlib.Path) -> None:
    _commit(root, "baseline")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo("fix-recall-")
    try:
        fr.reset_cache()
        setup(root)
        fr.reset_cache()
        warnings = _audit_warnings(root)
        ok, detail = check(warnings)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _recalled(warnings: list) -> bool:
    return any(str(w).startswith("This failure was solved before:")
               for w in warnings)


def _probes() -> list[dict]:
    def check_current(warnings):
        ok = _recalled(warnings) and any("already bound" in w for w in warnings)
        return ok, f"recalled={_recalled(warnings)} warnings={len(warnings)}"

    def check_not_recalled(warnings):
        ok = (not _recalled(warnings)) and any("already bound" in w for w in warnings)
        return ok, f"recalled={_recalled(warnings)} generic={any('already bound' in w for w in warnings)}"

    def check_no_fix(warnings):
        ok = (not _recalled(warnings)) and warnings and "already bound" in warnings[0]
        return ok, f"recalled={_recalled(warnings)} first={warnings[0][:40] if warnings else ''}"

    return [
        _probe(PROBE_NAMES[0], _setup_current, check_current),
        _probe(PROBE_NAMES[1], _setup_stale, check_not_recalled),
        _probe(PROBE_NAMES[2], _setup_unknown, check_not_recalled),
        _probe(PROBE_NAMES[3], _setup_retired, check_not_recalled),
        _probe(PROBE_NAMES[4], _setup_absent, check_no_fix),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: ignore freshness (pre-fix rule)")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()
    _BROKEN = args.broken

    results = _probes()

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
    print(f"fix_recall_freshness_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
