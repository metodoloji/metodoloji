#!/usr/bin/env python3
"""bench_witness_retired_target — does `witness --target` report RETIRED?

    python3 scripts/bench/bench_witness_retired_target.py --samples docs/experiments/E-343/raw/samples.jsonl
    python3 scripts/bench/bench_witness_retired_target.py --broken   # rule-7 control

Probes:
  1. witness --target returns RETIRED for a retired key
  2. witness --target reason names the retirement
  3. preserved invariant: an active target keeps its non-retired verdict
  4. preserved invariant: the retired map is still exposed in the payload
  5. preserved invariant: a target-less witness call still returns waiting and chain

`--broken` strips the retired flag from the annotation call, reproducing the
pre-fix witness command.

The metric is `witness_retired_target_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e343", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "witness_retired_target_accuracy == 1.0"

PROBE_NAMES = (
    "witness --target returns RETIRED for a retired key",
    "witness --target reason names the retirement",
    "preserved invariant: an active target keeps its non-retired verdict",
    "preserved invariant: the retired map is still exposed in the payload",
    "preserved invariant: a target-less witness call still returns waiting and chain",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="witness-retired-"))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "baseline")
    return root


def _witness(root: pathlib.Path, target: str | None) -> dict:
    args = SimpleNamespace(project_root=str(root), target=target)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_witness(args)
    return json.loads(buf.getvalue())


def _setup_retired(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_active(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.live", "live", type_="decision")


def _probe(name: str, setup, target, check) -> dict:
    root = _base_repo()
    original = bb.fr.annotate
    try:
        setup(root)
        if _BROKEN:
            def _pre_fix_annotate(root_, key, *, stored=None, retired=False,
                                  now=None, scope=None):
                return original(root_, key, stored=stored, retired=False,
                                now=now, scope=scope)
            bb.fr.annotate = _pre_fix_annotate
        out = _witness(root, target)
        ok, detail = check(root, out)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb.fr.annotate = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    probe = lambda n, setup, target, check: _probe(
        PROBE_NAMES[n], setup, target, check)
    return [
        probe(0, _setup_retired, "decision.old",
              lambda r, o: ((o.get("verdict") or {}).get("verdict") == "RETIRED",
                            f"verdict={(o.get('verdict') or {}).get('verdict')!r}")),
        probe(1, _setup_retired, "decision.old",
              lambda r, o: ("retired" in str(
                  (o.get("verdict") or {}).get("reason", "")).lower(),
                  f"reason={(o.get('verdict') or {}).get('reason')!r}")),
        probe(2, _setup_active, "decision.live",
              lambda r, o: (((o.get("verdict") or {}).get("verdict") != "RETIRED"
                             and bool((o.get("witness") or {}).get("commit"))),
                            f"verdict={(o.get('verdict') or {}).get('verdict')!r} "
                            f"witness={o.get('witness')!r}")),
        probe(3, _setup_retired, "decision.old",
              lambda r, o: ("decision.old" in (o.get("retired") or {}),
                            f"retired={sorted((o.get('retired') or {}))}")),
        probe(4, _setup_active, None,
              lambda r, o: ("waiting" in o and "chain" in o,
                            f"keys={sorted(o)}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let witness target ignore retirement")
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
    print(f"witness_retired_target_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
