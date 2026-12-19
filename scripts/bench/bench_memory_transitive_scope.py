#!/usr/bin/env python3
"""bench_memory_transitive_scope — does linked-memory scope travel a chain?

    python3 scripts/bench/bench_memory_transitive_scope.py --samples docs/experiments/E-346/raw/samples.jsonl
    python3 scripts/bench/bench_memory_transitive_scope.py --broken   # rule-7 control

Probes:
  1. a direct linked record still supplies its scope
  2. a memory key linked through one live memory node inherits the record scope
  3. a memory key linked through two live memory nodes inherits the record scope
  4. a retired intermediary supplies no scope
  5. preserved invariant: an in-scope commit marks a transitive key STALE

`--broken` restores the direct-only neighbor lookup, reproducing the pre-fix
scope inheritance.

The metric is `memory_chain_inherit_accuracy`.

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

from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402

THRESHOLD = "memory_chain_inherit_accuracy == 1.0"

PROBE_NAMES = (
    "a direct linked record still supplies its scope",
    "a memory key linked through one live memory node inherits the record scope",
    "a memory key linked through two live memory nodes inherits the record scope",
    "a retired intermediary supplies no scope",
    "preserved invariant: an in-scope commit marks a transitive key STALE",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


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


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="transitive-scope-"))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    return root


def _verdict(root: pathlib.Path, key: str) -> str:
    fr.reset_cache()
    ctx = bb.compact_context(str(root))
    for rows in ctx["memory"].values():
        for item in rows:
            if item.get("key") == key:
                return str(item.get("verdict") or "")
    return ""


def _pre_fix_nodes(board: dict, key: str) -> list[str]:
    nodes: list[str] = []
    for link in board.get("links") or []:
        if not isinstance(link, dict):
            continue
        a, b = link.get("a"), link.get("b")
        other = b if a == key else (a if b == key else None)
        if other and other not in nodes:
            nodes.append(other)
    return nodes


def _setup_direct(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")


def _setup_one_hop(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.write_key(str(root), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")
    bb.link(str(root), "fix.port_in_use", "decision.scoped", relation="informs")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")


def _setup_two_hop(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.write_key(str(root), "proc.port", "check port", type_="procedure")
    bb.write_key(str(root), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")
    bb.link(str(root), "proc.port", "decision.scoped", relation="informs")
    bb.link(str(root), "fix.port_in_use", "proc.port", relation="informs")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")


def _setup_retired_bridge(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.write_key(str(root), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(root), "decision.old", "E-900", relation="informs")
    bb.link(str(root), "fix.port_in_use", "decision.old", relation="informs")
    bb.retire(str(root), "decision.old", reason="superseded")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")


def _setup_in_scope_commit(root: pathlib.Path) -> None:
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.write_key(str(root), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")
    bb.link(str(root), "fix.port_in_use", "decision.scoped", relation="informs")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "code moved")


def _probe(name: str, setup, key: str, expected: str) -> dict:
    root = _base_repo()
    original = bb._memory_scope_nodes
    try:
        setup(root)
        if _BROKEN:
            bb._memory_scope_nodes = _pre_fix_nodes
        verdict = _verdict(root, key)
        return {"check": name, "ok": verdict == expected,
                "detail": f"verdict={verdict!r} expected={expected!r}",
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb._memory_scope_nodes = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    probe = lambda n, setup, key, exp: _probe(PROBE_NAMES[n], setup, key, exp)
    return [
        probe(0, _setup_direct, "decision.scoped", fr.CURRENT),
        probe(1, _setup_one_hop, "fix.port_in_use", fr.CURRENT),
        probe(2, _setup_two_hop, "fix.port_in_use", fr.CURRENT),
        probe(3, _setup_retired_bridge, "fix.port_in_use", fr.STALE),
        probe(4, _setup_in_scope_commit, "fix.port_in_use", fr.STALE),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: use direct-only scope inheritance")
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
    print(f"memory_chain_inherit_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
