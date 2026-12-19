#!/usr/bin/env python3
"""bench_cli_read_freshness_planes — does full `read` expose retired and witness?

    python3 scripts/bench/bench_cli_read_freshness_planes.py --samples docs/experiments/E-340/raw/samples.jsonl
    python3 scripts/bench/bench_cli_read_freshness_planes.py --broken   # rule-7 control

Probes:
  1. a full board read includes the retired marker for a retired key
  2. a full board read includes the witness anchor for a witnessed key
  3. preserved invariant: the stored key value is still returned
  4. preserved invariant: active keys and hot focus are still returned
  5. preserved invariant: the other board planes are still returned

`--broken` strips the retired and witness planes from the CLI output,
reproducing the pre-fix full read.

The metric is `cli_full_read_planes_accuracy`.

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
    "bb_cli_e340", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "cli_full_read_planes_accuracy == 1.0"

PROBE_NAMES = (
    "a full board read includes the retired marker for a retired key",
    "a full board read includes the witness anchor for a witnessed key",
    "preserved invariant: the stored key value is still returned",
    "preserved invariant: active keys and hot focus are still returned",
    "preserved invariant: the other board planes are still returned",
)

_BROKEN = False


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL, check=False)


def _base_repo() -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cli-read-planes-"))
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "baseline")
    return root


def _read_full(root: pathlib.Path) -> dict:
    args = SimpleNamespace(project_root=str(root), context=False, key=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.cmd_read(args)
    out = json.loads(buf.getvalue())
    if _BROKEN:
        out.pop("retired", None)
        out.pop("witness", None)
    return out


def _setup_retired(root: pathlib.Path) -> None:
    bb.write_key(str(root), "decision.old", "old", type_="decision")
    bb.retire(str(root), "decision.old", reason="superseded")


def _setup_active_hot(root: pathlib.Path) -> None:
    bb.write_key(str(root), "story.1-1", "run", type_="state", hot=True)
    bb.write_key(str(root), "decision.live", "live", type_="decision")
    bb.add_tag(str(root), "alpha")
    bb.add_contribution(str(root), "tester", "fixture")


def _probe(name: str, setup, check) -> dict:
    root = _base_repo()
    try:
        setup(root)
        out = _read_full(root)
        ok, detail = check(root, out)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _probes() -> list[dict]:
    def check_retired(root, out):
        marker = (out.get("retired") or {}).get("decision.old")
        ok = isinstance(marker, dict) and marker.get("reason") == "superseded"
        return ok, f"retired={out.get('retired')!r}"

    def check_witness(root, out):
        anchor = (out.get("witness") or {}).get("decision.old")
        ok = isinstance(anchor, dict) and bool(anchor.get("commit"))
        return ok, f"witness={out.get('witness')!r}"

    def check_stored_value(root, out):
        value = ((out.get("keys") or {}).get("decision.old") or {}).get("value")
        return value == "old", f"value={value!r}"

    def check_active_hot(root, out):
        live = ((out.get("keys") or {}).get("decision.live") or {}).get("value")
        ok = out.get("hot") == "story.1-1" and live == "live"
        return ok, f"hot={out.get('hot')!r} live={live!r}"

    def check_planes(root, out):
        ok = ("links" in out and "alerts" in out and "watchers" in out
              and "alpha" in (out.get("tags") or [])
              and any(c.get("what") == "fixture"
                      for c in (out.get("contributions") or [])))
        return ok, ("planes=" + ",".join(sorted(k for k in
                    ("links", "alerts", "watchers", "tags", "contributions")
                    if k in out)))

    return [
        _probe(PROBE_NAMES[0], _setup_retired, check_retired),
        _probe(PROBE_NAMES[1], _setup_retired, check_witness),
        _probe(PROBE_NAMES[2], _setup_retired, check_stored_value),
        _probe(PROBE_NAMES[3], _setup_active_hot, check_active_hot),
        _probe(PROBE_NAMES[4], _setup_active_hot, check_planes),
    ]


def main() -> int:
    global _BROKEN
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: hide freshness planes from full read")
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
    print(f"cli_full_read_planes_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
