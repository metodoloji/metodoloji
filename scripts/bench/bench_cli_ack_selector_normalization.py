#!/usr/bin/env python3
"""bench_cli_ack_selector_normalization — do CLI acks echo normalized selectors and real unset removals?

    python3 scripts/bench/bench_cli_ack_selector_normalization.py --samples docs/experiments/E-405/raw/samples.jsonl
    python3 scripts/bench/bench_cli_ack_selector_normalization.py --broken   # rule-7 control

Probes:
  1. cmd_neighbors with a padded node echoes the trimmed node and returns the same neighbors as the exact node
  2. cmd_neighbors with an over-long padded node echoes the stripped capped node
  3. cmd_consume with a whitespace-padded channel consumes that channel's alerts, echoes the trimmed channel and leaves other channels live
  4. cmd_consume with a whitespace-only channel consumes and echoes session and leaves other channels live
  5. cmd_forget with padded keys forgets the trimmed keys, echoes trimmed keys and trimmed removed keys and survives a snapshot rebuild with doctor drift in sync
  6. cmd_forget with mixed spellings of one key dedupes to a single normalized key and returns the single-key ack with the trimmed key
  7. cmd_forget with a padded absent ghost key and a padded real key normalizes both in keys and reports only the real trimmed key in removed with ok true
  8. preserved invariant: exact multi-key unset still refuses a protected key and removes the rest, exact neighbors and consume selectors still echo exactly, a blank single-key unset is still refused with ok false, and snapshot rebuild keeps doctor drift in sync

`--broken` restores the pre-fix raw CLI selector echoes and unconditional
removed reporting, so padded selectors are echoed untrimmed and absent or
duplicate keys are reported as removed.

The metric is `cli_ack_selector_normalization_accuracy`.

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
    "bb_cli_e405_bench", ROOT / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

THRESHOLD = "cli_ack_selector_normalization_accuracy == 1.0"

LONG_NODE = "n" * 220
CAP_NODE = "n" * 200

PROBE_NAMES = (
    "cmd_neighbors with a padded node echoes the trimmed node and returns the same neighbors as the exact node",
    "cmd_neighbors with an over-long padded node echoes the stripped capped node",
    "cmd_consume with a whitespace-padded channel consumes that channel's alerts, echoes the trimmed channel and leaves other channels live",
    "cmd_consume with a whitespace-only channel consumes and echoes session and leaves other channels live",
    "cmd_forget with padded keys forgets the trimmed keys, echoes trimmed keys and trimmed removed keys and survives a snapshot rebuild with doctor drift in sync",
    "cmd_forget with mixed spellings of one key dedupes to a single normalized key and returns the single-key ack with the trimmed key",
    "cmd_forget with a padded absent ghost key and a padded real key normalizes both in keys and reports only the real trimmed key in removed with ok true",
    "preserved invariant: exact multi-key unset still refuses a protected key and removes the rest, exact neighbors and consume selectors still echo exactly, a blank single-key unset is still refused with ok false, and snapshot rebuild keeps doctor drift in sync",
)

_BROKEN = False


def _install_control():
    if _BROKEN:
        cli._normalized_node_arg = lambda value: value
        cli._normalized_channel_arg = lambda value: value
        cli._normalized_forget_keys = lambda keys: list(dict.fromkeys(keys))
        cli._removed_key = lambda ack: bool(ack.get("ok"))


def _capture(fn, args) -> dict:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(args)
    return json.loads(buf.getvalue())


def _neighbors(root, node):
    return _capture(cli.cmd_neighbors, SimpleNamespace(
        project_root=str(root), node=node, relation=None))


def _consume(root, channel):
    return _capture(cli.cmd_consume, SimpleNamespace(
        project_root=str(root), channel=channel))


def _forget(root, keys):
    return _capture(cli.cmd_forget, SimpleNamespace(
        project_root=str(root), key=list(keys)))


def _probe(name: str, setup, action, check) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cli-ack-selector-"))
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


def _edge_one(root):
    bb.link(str(root), "a", "b", relation="owns")


def _edge_long(root):
    bb.link(str(root), CAP_NODE, "b", relation="owns")


def _two_channels(root):
    bb.post_alert(str(root), "notes", "info", "n1")
    bb.post_alert(str(root), "session", "info", "s1")


def _two_keys(root):
    bb.write_key(str(root), "k1", "v1")
    bb.write_key(str(root), "k2", "v2")


def _one_key(root):
    bb.write_key(str(root), "k3", "v3")


def _real_key(root):
    bb.write_key(str(root), "k", "v")


def _invariant_board(root):
    bb.write_key(str(root), "a", "va")
    bb.write_key(str(root), "status", "working")
    bb.link(str(root), "a", "b", relation="owns")
    bb.post_alert(str(root), "notes", "info", "n1")


def _a1(root):
    return {"padded": _neighbors(root, "  a  "),
            "exact": _neighbors(root, "a")}


def _a2(root):
    return {"padded": _neighbors(root, "  " + LONG_NODE + "  "),
            "exact": _neighbors(root, CAP_NODE)}


def _a3(root):
    return {"out": _consume(root, "  notes  "),
            "board": bb.read_board(str(root))}


def _a4(root):
    return {"out": _consume(root, "   "),
            "board": bb.read_board(str(root))}


def _a5(root):
    out = _forget(root, [" k1 ", "  k2  "])
    bb.rebuild(str(root))
    return {"out": out, "board": bb.read_board(str(root)),
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"]}


def _a6(root):
    return {"out": _forget(root, [" k3 ", "k3"]),
            "board": bb.read_board(str(root))}


def _a7(root):
    return {"out": _forget(root, [" ghost ", " k "]),
            "board": bb.read_board(str(root))}


def _a8(root):
    multi = _forget(root, ["status", "a"])
    neighbors = _neighbors(root, "a")
    consume = _consume(root, "notes")
    blank = _forget(root, ["   "])
    bb.rebuild(str(root))
    return {"multi": multi, "neighbors": neighbors, "consume": consume,
            "blank": blank,
            "drift": bb.doctor(str(root))["checks"]["drift"]["in_sync"],
            "board": bb.read_board(str(root))}


CHECKS = (
    lambda root, r: (
        r["padded"] == r["exact"]
        and r["padded"].get("node") == "a"
        and r["padded"].get("neighbors")
        == [{"node": "b", "relation": "owns", "direction": "out"}],
        f"padded={r['padded']} exact={r['exact']}",
    ),
    lambda root, r: (
        r["exact"].get("node") == CAP_NODE
        and r["padded"] == r["exact"]
        and r["padded"].get("neighbors")
        == [{"node": "b", "relation": "owns", "direction": "out"}],
        f"padded={r['padded']} exact={r['exact']}",
    ),
    lambda root, r: (
        r["out"].get("ok") is True and r["out"].get("channel") == "notes"
        and [a["text"] for a in r["out"].get("alerts") or []] == ["n1"]
        and [a["channel"] for a in r["board"]["alerts"]] == ["session"],
        f"out={r['out']} alerts={r['board']['alerts']}",
    ),
    lambda root, r: (
        r["out"].get("ok") is True and r["out"].get("channel") == "session"
        and [a["text"] for a in r["out"].get("alerts") or []] == ["s1"]
        and [a["channel"] for a in r["board"]["alerts"]] == ["notes"],
        f"out={r['out']} alerts={r['board']['alerts']}",
    ),
    lambda root, r: (
        r["out"] == {"ok": True, "keys": ["k1", "k2"],
                     "removed": ["k1", "k2"], "refused": {}}
        and r["board"]["keys"] == {}
        and r["drift"] is True,
        f"out={r['out']} keys={r['board']['keys']} drift={r['drift']}",
    ),
    lambda root, r: (
        r["out"] == {"ok": True, "key": "k3", "removed": True}
        and r["board"]["keys"] == {},
        f"out={r['out']} keys={r['board']['keys']}",
    ),
    lambda root, r: (
        r["out"] == {"ok": True, "keys": ["ghost", "k"],
                     "removed": ["k"], "refused": {}}
        and r["board"]["keys"] == {},
        f"out={r['out']} keys={r['board']['keys']}",
    ),
    lambda root, r: (
        r["multi"].get("ok") is False
        and r["multi"].get("keys") == ["status", "a"]
        and r["multi"].get("removed") == ["a"]
        and set(r["multi"].get("refused") or {}) == {"status"}
        and r["neighbors"] == {"ok": True, "node": "a", "neighbors": []}
        and r["consume"].get("channel") == "notes"
        and [a["text"] for a in r["consume"].get("alerts") or []] == ["n1"]
        and r["blank"].get("ok") is False
        and "error" in r["blank"]
        and r["drift"] is True
        and r["board"]["keys"].get("status", {}).get("value") == "working",
        f"multi={r['multi']} neighbors={r['neighbors']} consume={r['consume']} blank={r['blank']} drift={r['drift']} board={r['board']}",
    ),
)

ACTIONS = (
    (_edge_one, _a1),
    (_edge_long, _a2),
    (_two_channels, _a3),
    (_two_channels, _a4),
    (_two_keys, _a5),
    (_one_key, _a6),
    (_real_key, _a7),
    (_invariant_board, _a8),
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
    print(f"cli_ack_selector_normalization_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
