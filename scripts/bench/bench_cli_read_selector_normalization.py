#!/usr/bin/env python3
"""bench_cli_read_selector_normalization — do CLI read-side selectors normalize keys and handoff skills?

    python3 scripts/bench/bench_cli_read_selector_normalization.py --samples docs/experiments/E-403/raw/samples.jsonl
    python3 scripts/bench/bench_cli_read_selector_normalization.py --broken   # rule-7 control

Probes:
  1. CLI read with a padded key returns the stored value, type and updated and echoes the trimmed key
  2. CLI read with a padded key on a retired key returns value null, retired true and the reason while echoing the trimmed key
  3. CLI witness with a padded target reports the same stored witness and derived verdict as the exact target and sets target to the trimmed key
  4. CLI witness with a padded target on a retired key reports the RETIRED verdict with the trimmed target
  5. CLI handoffs with a padded skill lists the waiting signal, echoes the trimmed skill and returns a freshness breakdown for that skill
  6. CLI handoffs with a padded skill for a missing skill returns no handoffs and an empty freshness breakdown
  7. CLI read and witness with a whitespace-only key or target and handoffs with a whitespace-only skill act like the omitted selector, returning the full board, witness summary and whole-board waiting handoffs respectively
  8. preserved invariant: exact-key read, full-board read with no key, exact-target witness, witness summary without target, exact-skill handoffs freshness and a snapshot rebuild keep doctor drift in sync

`--broken` restores the pre-fix raw CLI key, target and skill selectors so
padded and whitespace-only selectors look up impossible names.

The metric is `cli_read_selector_normalization_accuracy`.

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
import time
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e403_bench", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "cli_read_selector_normalization_accuracy == 1.0"

PROBE_NAMES = (
    "CLI read with a padded key returns the stored value, type and updated and echoes the trimmed key",
    "CLI read with a padded key on a retired key returns value null, retired true and the reason while echoing the trimmed key",
    "CLI witness with a padded target reports the same stored witness and derived verdict as the exact target and sets target to the trimmed key",
    "CLI witness with a padded target on a retired key reports the RETIRED verdict with the trimmed target",
    "CLI handoffs with a padded skill lists the waiting signal, echoes the trimmed skill and returns a freshness breakdown for that skill",
    "CLI handoffs with a padded skill for a missing skill returns no handoffs and an empty freshness breakdown",
    "CLI read and witness with a whitespace-only key or target and handoffs with a whitespace-only skill act like the omitted selector, returning the full board, witness summary and whole-board waiting handoffs respectively",
    "preserved invariant: exact-key read, full-board read with no key, exact-target witness, witness summary without target, exact-skill handoffs freshness and a snapshot rebuild keep doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cli._normalized_key_arg = lambda value: value
        cli._normalized_skill_arg = lambda value: value


def _capture(fn, args) -> dict:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def _read(root, key):
    return _capture(cli.cmd_read,
                    SimpleNamespace(project_root=str(root), context=False,
                                    key=key))


def _witness(root, target):
    return _capture(cli.cmd_witness,
                    SimpleNamespace(project_root=str(root), target=target))


def _handoffs(root, skill, freshness=True):
    return _capture(cli.cmd_handoffs,
                    SimpleNamespace(project_root=str(root), skill=skill,
                                    only_current=False, freshness=freshness))


def _store_witness(root, target):
    ev = {"event": "witness", "target": target,
          "commit": "a" * 40, "tree": "b" * 40,
          "scope": "src/", "ts": time.time()}
    bb._append_event(bb.board_paths(str(root)), ev)
    bb.rebuild(str(root))


def _stable_handoffs(out: dict) -> dict:
    fr = out.get("freshness") or {}
    return {
        "ok": out.get("ok"), "skill": out.get("skill"),
        "handoffs": [{k: v for k, v in h.items() if k != "age_s"}
                     for h in (out.get("handoffs") or [])],
        "freshness": {k: fr.get(k) for k in
                      ("total", "current", "stale", "unknown",
                       "stale_keys", "unknown_keys")},
    }


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cli-read-selector-"))
    try:
        setup(root)
        result = action(root)
        ok, detail = check(root, result)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _active_witness(root):
    bb.write_key(str(root), "k", "v")
    _store_witness(root, "k")


def _retired(root):
    bb.write_key(str(root), "k", "v")
    bb.retire(str(root), "k", reason="superseded")


def _handoff(root):
    bb.post_handoff(str(root), "ux", "story.1", "done")


def _board_with_handoff(root):
    bb.write_key(str(root), "k", "v")
    bb.retire(str(root), "old", reason="superseded")
    bb.post_handoff(str(root), "ux", "story.1", "done")


def _active_with_handoff(root):
    bb.write_key(str(root), "k", "v")
    _store_witness(root, "k")
    bb.post_handoff(str(root), "ux", "story.1", "done")


def _a1(root):
    return {"out": _read(root, " k "), "board": bb.read_board(str(root))}


def _a2(root):
    return {"out": _read(root, " k "),
            "board": bb.read_board(str(root))}


def _a3(root):
    return {"padded": _witness(root, " k "),
            "exact": _witness(root, "k"),
            "stored": bb.witness_map(str(root))}


def _a4(root):
    return {"out": _witness(root, " k "),
            "retired": bb.retired_map(str(root))}


def _a5(root):
    return {"padded": _handoffs(root, " ux "),
            "exact": _handoffs(root, "ux")}


def _a6(root):
    return {"out": _handoffs(root, " ghost ", freshness=True)}


def _a7(root):
    return {"read_blank": _read(root, "   "),
            "read_none": _read(root, None),
            "witness_blank": _witness(root, "   "),
            "witness_none": _witness(root, None),
            "handoffs_blank": _handoffs(root, "   "),
            "handoffs_none": _handoffs(root, None),
            "board": bb.read_board(str(root))}


def _a8(root):
    exact_read = _read(root, "k")
    full_read = _read(root, None)
    exact_witness = _witness(root, "k")
    summary = _witness(root, None)
    exact_handoffs = _handoffs(root, "ux")
    bb.rebuild(str(root))
    padded_read = _read(root, " k ")
    drift = bb.doctor(str(root))["checks"]["drift"]["in_sync"]
    return {"exact_read": exact_read, "full_read": full_read,
            "exact_witness": exact_witness, "summary": summary,
            "exact_handoffs": exact_handoffs,
            "padded_read": padded_read, "drift": drift,
            "board": bb.read_board(str(root))}


CHECKS = (
    lambda root, r: (
        r["out"] == {"ok": True, "key": "k", "value": "v", "type": "note",
                     "updated": r["board"]["keys"]["k"]["updated"]},
        f"out={r['out']} board_key={r['board']['keys'].get('k')}",
    ),
    lambda root, r: (
        r["out"].get("ok") is True and r["out"].get("key") == "k"
        and r["out"].get("value") is None
        and r["out"].get("retired") is True
        and r["out"].get("retired_reason") == "superseded",
        f"out={r['out']} retired={r['board'].get('retired')}",
    ),
    lambda root, r: (
        r["padded"].get("target") == "k"
        and r["padded"].get("witness") == r["exact"].get("witness")
        and r["padded"]["witness"] == r["stored"]["k"]
        and r["padded"].get("verdict", {}).get("verdict")
        == r["exact"].get("verdict", {}).get("verdict")
        and r["padded"].get("verdict", {}).get("anchor")
        == r["exact"].get("verdict", {}).get("anchor"),
        f"padded={r['padded']} exact={r['exact']} stored={r['stored']}",
    ),
    lambda root, r: (
        r["out"].get("target") == "k"
        and r["out"].get("verdict", {}).get("verdict") == "RETIRED"
        and "k" in r["retired"]
        and "retired" in str(r["out"].get("verdict", {}).get("reason", "")).lower(),
        f"out={r['out']} retired={r['retired']}",
    ),
    lambda root, r: (
        r["padded"].get("ok") is True and r["padded"].get("skill") == "ux"
        and len(r["padded"].get("handoffs") or []) == 1
        and r["padded"].get("freshness", {}).get("total") == 1
        and sum(r["padded"]["freshness"].get(k, 0)
                for k in ("current", "stale", "unknown")) == 1
        and _stable_handoffs(r["padded"]) == _stable_handoffs(r["exact"]),
        f"padded={r['padded']} exact={r['exact']}",
    ),
    lambda root, r: (
        r["out"].get("ok") is True and r["out"].get("skill") == "ghost"
        and r["out"].get("handoffs") == []
        and r["out"].get("freshness") == {},
        f"out={r['out']}",
    ),
    lambda root, r: (
        r["read_blank"].get("ok") is True
        and "key" not in r["read_blank"]
        and r["read_blank"] == r["read_none"]
        and r["witness_blank"].get("stored") == r["witness_none"].get("stored")
        and r["witness_blank"].get("retired") == r["witness_none"].get("retired")
        and "target" not in r["witness_blank"]
        and "target" not in r["witness_none"]
        and r["witness_blank"].get("waiting", {}).get("ux", {}).get("total") == 1
        and r["witness_blank"].get("chain", {}).get("total") == 1
        and r["handoffs_blank"].get("ok") is True
        and "skill" not in r["handoffs_blank"]
        and r["handoffs_blank"].get("waiting") == r["handoffs_none"].get("waiting")
        and r["handoffs_blank"].get("waiting") == {"ux": 1}
        and "k" in r["board"]["keys"],
        f"read_blank={r['read_blank']} witness_blank={r['witness_blank']} handoffs_blank={r['handoffs_blank']}",
    ),
    lambda root, r: (
        r["exact_read"] == {"ok": True, "key": "k", "value": "v",
                            "type": "note",
                            "updated": r["board"]["keys"]["k"]["updated"]}
        and r["padded_read"] == r["exact_read"]
        and "keys" in r["full_read"] and "k" in r["full_read"]["keys"]
        and r["exact_witness"].get("target") == "k"
        and r["exact_witness"].get("witness") is not None
        and "target" not in r["summary"]
        and "stored" in r["summary"] and "waiting" in r["summary"]
        and r["exact_handoffs"].get("freshness", {}).get("total") == 1
        and r["drift"] is True,
        f"exact_read={r['exact_read']} exact_witness={r['exact_witness']} summary={r['summary']} exact_handoffs={r['exact_handoffs']} padded_read={r['padded_read']} drift={r['drift']}",
    ),
)

ACTIONS = (
    (_active_witness, _a1),
    (_retired, _a2),
    (_active_witness, _a3),
    (_retired, _a4),
    (_handoff, _a5),
    (_handoff, _a6),
    (_board_with_handoff, _a7),
    (_active_with_handoff, _a8),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    for name, (setup, action), check in zip(PROBE_NAMES, ACTIONS, CHECKS):
        records.append(_probe(name, setup, action, check))
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"cli_read_selector_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
