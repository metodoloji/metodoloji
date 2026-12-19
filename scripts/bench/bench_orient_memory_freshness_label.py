#!/usr/bin/env python3
"""bench_orient_memory_freshness_label — does orient show stale memory labels?

    python3 scripts/bench/bench_orient_memory_freshness_label.py --samples docs/experiments/E-332/raw/samples.jsonl
    python3 scripts/bench/bench_orient_memory_freshness_label.py --broken   # rule-7 control

Probes:
  1. a CURRENT memory row carries no verdict suffix
  2. a STALE linked memory row carries a STALE label
  3. an UNKNOWN memory row carries an UNKNOWN label
  4. a retired memory key produces no text row
  5. memory rows stay bounded to two per type and eight overall
  6. preserved invariant: an empty memory summary yields an empty line

`--broken` swaps in the pre-fix formatter, which printed only key and preview
without any freshness label.

The metric is `orient_memory_label_accuracy`.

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
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402
import orient  # noqa: E402

THRESHOLD = "orient_memory_label_accuracy == 1.0"

PROBE_NAMES = (
    "a CURRENT memory row carries no verdict suffix",
    "a STALE linked memory row carries a STALE label",
    "an UNKNOWN memory row carries an UNKNOWN label",
    "a retired memory key produces no text row",
    "memory rows stay bounded to two per type and eight overall",
    "preserved invariant: an empty memory summary yields an empty line",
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
    _record(root, "E-900", "src/**")
    _git(root, "init", "-q")
    _commit(root, "baseline")
    return root


def _memory_line_for(root: pathlib.Path) -> str:
    fr.reset_cache()
    board = orient.board_digest(root)
    return orient._memory_line(board.get("memory") or {})


def _pre_fix_line(memory: dict) -> str:
    rows = []
    for typ in memory or {}:
        for item in (memory.get(typ) or [])[:2]:
            rows.append(f"{typ} {item.get('key')}: "
                        f"{orient._clip(item.get('preview', ''))}")
    return " | ".join(rows[:8])


def _probe(name: str, setup, check) -> dict:
    root = _base_repo("orient-memory-")
    original = orient._memory_line
    try:
        setup(root)
        if _BROKEN:
            orient._memory_line = _pre_fix_line
        ok, detail = check(root)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        orient._memory_line = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def setup_current(root):
        bb.write_key(str(root), "decision.scoped", "uses src",
                     type_="decision")
        bb.link(str(root), "decision.scoped", "E-900", relation="informs")

    def setup_stale(root):
        setup_current(root)
        (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
        _commit(root, "engine moves on")

    def setup_unknown(root):
        bb.write_key(str(root), "decision.unlinked", "no record",
                     type_="decision")
        (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
        _commit(root, "engine moves on")

    def setup_retired(root):
        bb.write_key(str(root), "decision.old", "old decision",
                     type_="decision")
        bb.retire(str(root), "decision.old", reason="superseded")

    def setup_bounded(root):
        for typ in ("direction", "decision", "procedure", "fix", "idea"):
            for i in range(3):
                bb.write_key(str(root), f"{typ}.{i}", f"{typ} item {i}",
                             type_=typ)

    def setup_empty(root):
        pass

    def check_current(root):
        line = _memory_line_for(root)
        ok = ("decision.scoped" in line and "[" not in line)
        return ok, f"line={line!r}"

    def check_stale(root):
        line = _memory_line_for(root)
        ok = "decision.scoped" in line and "[STALE" in line
        return ok, f"line={line!r}"

    def check_unknown(root):
        line = _memory_line_for(root)
        ok = "decision.unlinked" in line and "[UNKNOWN" in line
        return ok, f"line={line!r}"

    def check_retired(root):
        line = _memory_line_for(root)
        return "decision.old" not in line, f"line={line!r}"

    def check_bounded(root):
        memory = orient.board_digest(root).get("memory") or {}
        line = orient._memory_line(memory)
        rows = [r for r in line.split(" | ") if r] if line else []
        ok = len(rows) == 8
        return ok, f"rows={len(rows)} line={line[:80]!r}"

    def check_empty(root):
        line = orient._memory_line({})
        return line == "", f"line={line!r}"

    return [
        _probe(PROBE_NAMES[0], setup_current, check_current),
        _probe(PROBE_NAMES[1], setup_stale, check_stale),
        _probe(PROBE_NAMES[2], setup_unknown, check_unknown),
        _probe(PROBE_NAMES[3], setup_retired, check_retired),
        _probe(PROBE_NAMES[4], setup_bounded, check_bounded),
        _probe(PROBE_NAMES[5], setup_empty, check_empty),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: print memory rows without verdict labels")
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
    print(f"orient_memory_label_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
