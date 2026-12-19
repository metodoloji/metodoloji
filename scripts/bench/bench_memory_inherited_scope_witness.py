#!/usr/bin/env python3
"""bench_memory_inherited_scope_witness — is a linked memory key's witness scoped right?

    python3 scripts/bench/bench_memory_inherited_scope_witness.py --samples docs/experiments/E-328/raw/samples.jsonl
    python3 scripts/bench/bench_memory_inherited_scope_witness.py --broken   # rule-7 control

Probes:
  1. a linked memory key written while an unrelated file is dirty reads CURRENT
  2. preserved invariant: an in-scope uncommitted edit marks the linked key STALE
  3. preserved invariant: an in-scope commit marks the linked key STALE
  4. preserved invariant: an out-of-scope commit leaves the linked key CURRENT
  5. preserved invariant: an unlinked key still reads STALE on an uncommitted edit
  6. preserved invariant: audit recalls a current linked fix written with an unrelated dirty file

`--broken` makes scope_digest report one value for every scope, reproducing the
pre-fix rule that compared the whole-tree stored digest with a scoped digest.

The metric is `memory_scope_witness_accuracy`.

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

THRESHOLD = "memory_scope_witness_accuracy == 1.0"
FAILURE_OUTPUT = "Error: listen EADDRINUSE: address already in use :::3000"

PROBE_NAMES = (
    "a linked memory key written while an unrelated file is dirty reads CURRENT",
    "preserved invariant: an in-scope uncommitted edit marks the linked key STALE",
    "preserved invariant: an in-scope commit marks the linked key STALE",
    "preserved invariant: an out-of-scope commit leaves the linked key CURRENT",
    "preserved invariant: an unlinked key still reads STALE on an uncommitted edit",
    "preserved invariant: audit recalls a current linked fix written with an unrelated dirty file",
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
    (root / "lib").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    (root / "lib" / "b.py").write_text("# b\n", encoding="utf-8")
    _git(root, "init", "-q")
    return root


def _memory_verdict(root: pathlib.Path, key: str) -> str:
    fr.reset_cache()
    ctx = bb.compact_context(str(root))
    for rows in ctx["memory"].values():
        for item in rows:
            if item.get("key") == key:
                return str(item.get("verdict") or "")
    return ""


def _audit_recalled(root: pathlib.Path) -> bool:
    old_cwd = os.environ.get("CLAUDE_PROJECT_DIR")
    old_oh = os.environ.get("OPENHANDS_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    try:
        res = audit_mod.audit({
            "tool_name": "Bash",
            "tool_input": {"command": "python app.py"},
            "tool_response": {"stdout": "", "stderr": FAILURE_OUTPUT},
        })
        return any(str(w).startswith("This failure was solved before:")
                   for w in (res.get("methodology_warnings") or []))
    finally:
        if old_cwd is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_cwd
        if old_oh is None:
            os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        else:
            os.environ["OPENHANDS_PROJECT_DIR"] = old_oh


def _setup_linked_with_unrelated_dirty(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")


def _setup_linked_in_scope_dirty(root: pathlib.Path) -> None:
    _setup_linked_with_unrelated_dirty(root)
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")


def _setup_linked_in_scope_commit(root: pathlib.Path) -> None:
    _setup_linked_with_unrelated_dirty(root)
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "engine moves on")


def _setup_linked_out_of_scope_commit(root: pathlib.Path) -> None:
    _setup_linked_with_unrelated_dirty(root)
    (root / "lib" / "b.py").write_text("# b v2\n", encoding="utf-8")
    _commit(root, "lib moves on")


def _setup_unlinked_dirty(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "decision.unlinked", "no record", type_="decision")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")


def _setup_linked_fix(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    bb.write_key(str(root), "fix.port_in_use",
                 "Kill the process on :3000, then restart", type_="fix")
    bb.link(str(root), "fix.port_in_use", "E-900", relation="informs")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo("memory-scope-")
    original_scope_digest = fr.scope_digest
    try:
        fr.reset_cache()
        setup(root)
        if _BROKEN:
            fr.scope_digest = lambda scope: "none"
        fr.reset_cache()
        ok, detail = check(root)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        fr.scope_digest = original_scope_digest
        fr.reset_cache()
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_current(root):
        verdict = _memory_verdict(root, "decision.scoped")
        return verdict == fr.CURRENT, f"verdict={verdict}"

    def check_stale(root):
        verdict = _memory_verdict(root, "decision.scoped")
        return verdict == fr.STALE, f"verdict={verdict}"

    def check_unlinked_stale(root):
        verdict = _memory_verdict(root, "decision.unlinked")
        return verdict == fr.STALE, f"verdict={verdict}"

    def check_fix_recalled(root):
        recalled = _audit_recalled(root)
        return recalled, f"recalled={recalled}"

    return [
        _probe(PROBE_NAMES[0], _setup_linked_with_unrelated_dirty, check_current),
        _probe(PROBE_NAMES[1], _setup_linked_in_scope_dirty, check_stale),
        _probe(PROBE_NAMES[2], _setup_linked_in_scope_commit, check_stale),
        _probe(PROBE_NAMES[3], _setup_linked_out_of_scope_commit, check_current),
        _probe(PROBE_NAMES[4], _setup_unlinked_dirty, check_unlinked_stale),
        _probe(PROBE_NAMES[5], _setup_linked_fix, check_fix_recalled),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: compare scoped digest against the stored whole-tree digest")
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
    print(f"memory_scope_witness_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
