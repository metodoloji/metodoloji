#!/usr/bin/env python3
"""bench_cli_read_retired_key — does `read --key` return a retired value as live?

    python3 scripts/bench/bench_cli_read_retired_key.py --samples docs/experiments/E-338/raw/samples.jsonl
    python3 scripts/bench/bench_cli_read_retired_key.py --broken   # rule-7 control

Probes:
  1. a retired key read returns a null value
  2. a retired key read reports its retired flag and reason
  3. preserved invariant: an active key read still returns its value
  4. preserved invariant: a missing key read is unchanged
  5. preserved invariant: a full board read still keeps the stored value

`--broken` hides the retired plane from the CLI read, reproducing the pre-fix
output where a retired key looked like a live value.

The metric is `cli_retired_read_accuracy`.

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
import sys
import tempfile
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e338", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "cli_retired_read_accuracy == 1.0"

PROBE_NAMES = (
    "a retired key read returns a null value",
    "a retired key read reports its retired flag and reason",
    "preserved invariant: an active key read still returns its value",
    "preserved invariant: a missing key read is unchanged",
    "preserved invariant: a full board read still keeps the stored value",
)

_BROKEN = False


def _read(root: pathlib.Path, key: str | None = None) -> dict:
    args = SimpleNamespace(project_root=str(root), context=False, key=key)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_read(args)
    return json.loads(buf.getvalue())


def _setup_retired(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.old", "old decision", type_="decision")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_active(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.live", "live decision", type_="decision")


def _probe(name: str, setup, read_args, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cli-retired-"))
    original = bb.read_board

    def _pre_fix_read(project_root: str) -> dict:
        board = original(project_root)
        board["retired"] = {}
        return board

    try:
        setup(root)
        if _BROKEN:
            bb.read_board = _pre_fix_read
        out = _read(root, *read_args)
        ok, detail = check(out)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        bb.read_board = original
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    probe = lambda n, setup, args, check: _probe(PROBE_NAMES[n], setup, args, check)
    return [
        probe(0, _setup_retired, ("decision.old",),
              lambda o: (o.get("value") is None, f"value={o.get('value')!r}")),
        probe(1, _setup_retired, ("decision.old",),
              lambda o: (o.get("retired") is True
                         and o.get("retired_reason") == "superseded",
                         f"retired={o.get('retired')!r} "
                         f"reason={o.get('retired_reason')!r}")),
        probe(2, _setup_active, ("decision.live",),
              lambda o: (o.get("value") == "live decision"
                         and "retired" not in o,
                         f"value={o.get('value')!r} key_retired={'retired' in o}")),
        probe(3, _setup_active, ("absent.key",),
              lambda o: (o.get("value") is None and "retired" not in o,
                         f"value={o.get('value')!r} key_retired={'retired' in o}")),
        probe(4, _setup_retired, (None,),
              lambda o: ((o.get("keys") or {}).get("decision.old", {})
                         .get("value") == "old decision",
                         f"stored={(o.get('keys') or {}).get('decision.old')!r}")),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: let retired keys read as live values")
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
    print(f"cli_retired_read_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
