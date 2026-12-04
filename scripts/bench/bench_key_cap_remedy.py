#!/usr/bin/env python3
"""The key-plane cap remedy must clear the warning it names.

    python3 scripts/bench/bench_key_cap_remedy.py --samples docs/experiments/E-246/raw/samples.jsonl
    python3 scripts/bench/bench_key_cap_remedy.py --broken   # rule-7 control (HEAD tree)

E-242 made the doctor name the key the next write evicts and print
`unset --key <victim>`. Measured live on this tree 2026-12-04: the board sat at
keys 122/128, the warning printed `unset --key E-125`, and running exactly that
left 121/128 — still above the 90% line, so the same warning came back naming
the next victim. The remedy was a treadmill: it never cleared its own condition.
E-244 already requires this on the alert plane ("the printed remedy clears the
warning"); the key plane only ever checked that the command named a key.

The probes run the command the warning PRINTS, verbatim, through the shipped CLI
(`hooks/scripts/blackboard.py unset …`), the same way an operator would, and
then read the doctor again. No probe re-implements the selection: the fix asks
the fold's own drop order for the whole sufficient prefix.

`--broken` extracts HEAD's `hooks/` tree and runs the same probes there, where
the command frees one key and the warning survives. Rule 7: the control must
score below the threshold.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "key_cap_remedy_sufficiency_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402

CLI = TREE / "hooks" / "scripts" / "blackboard.py"
_CAP_RE = re.compile(r"`([^`]*blackboard\.py unset[^`]*)`")


def _fill(root: str, count: int) -> None:
    for i in range(count):
        bb.write_key(root, f"k{i:03d}", "x")


def _keys_warnings(report: dict) -> list[str]:
    return [w for w in report.get("warnings", []) if w.startswith("keys ")]


def _printed_command(report: dict) -> list[str] | None:
    """The `unset` command the keys warning prints, as an argv tail."""
    hits = _keys_warnings(report)
    if not hits:
        return None
    found = _CAP_RE.search(hits[0])
    if not found:
        return None
    return shlex.split(found.group(1))


def _run_cli(root: str, tail: list[str]) -> subprocess.CompletedProcess:
    """Run the shipped CLI against *root* (its `--project-root` wins).

    *tail* is subcommands/flags only. A caller that hands over a printed
    command first strips its own leading `python3 <path>` — running that again
    as CLI arguments is the argparse error that made this bench fail itself.
    """
    while tail and (tail[0] in ("python3", "python") or tail[0].endswith(".py")):
        tail = tail[1:]
    return subprocess.run([sys.executable, str(CLI), *tail,
                           "--project-root", root],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def _named_keys(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--key"]


def _probe_printed_remedy_clears_the_warning() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        _fill(root, bb.MAX_KEYS - 4)  # 124/128: inside the warning band
        before = _keys_warnings(bb.doctor(root))
        argv = _printed_command(bb.doctor(root))
        if not argv:
            return False, f"no unset command in warning: {before[:1]}"
        proc = _run_cli(root, argv)
        after = _keys_warnings(bb.doctor(root))
    ok = bool(before) and proc.returncode == 0 and after == []
    return ok, f"rc={proc.returncode} freed={_named_keys(argv)} after={after[:1]}"


def _probe_every_named_key_is_really_dropped() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        _fill(root, bb.MAX_KEYS - 4)
        argv = _printed_command(bb.doctor(root))
        if not argv:
            return False, "no unset command to check"
        named = _named_keys(argv)
        protected = set(bb._BRIDGE_KEYS) | {bb.read_board(root).get("hot")}
        _run_cli(root, argv)
        remaining = set(bb.read_board(root)["keys"])
    survivors = [k for k in named if k in remaining]
    unsafe = [k for k in named if k in protected]
    ok = bool(named) and not survivors and not unsafe
    return ok, f"named={named} survivors={survivors} protected={unsafe}"


def _probe_prediction_still_exact() -> tuple[bool, str]:
    """The one-victim prediction must still be the first named key AND the key
    the next write really drops — the multi-key remedy must not weaken E-242."""
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        _fill(root, bb.MAX_KEYS)
        report = bb.doctor(root)
        predicted = report["checks"]["caps"]["next_eviction"]
        named = _named_keys(_printed_command(report) or [])
        before = set(bb.read_board(root)["keys"])
        bb.write_key(root, "overflow", "x")
        dropped = sorted(before - set(bb.read_board(root)["keys"]))
    ok = bool(named) and named[0] == predicted and dropped == [predicted]
    return ok, f"predicted={predicted} first_named={named[:1]} dropped={dropped}"


def _probe_silent_below_the_threshold() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        _fill(root, 10)
        report = bb.doctor(root)
    hits = _keys_warnings(report)
    cmd = _printed_command(report)
    ok = hits == [] and cmd is None
    return ok, f"warnings={hits[:1]} command={cmd}"


def _probe_refusal_names_the_protected_key() -> tuple[bool, str]:
    """A set that includes a bridge key must not cost the rest: the free keys
    are removed, the protected one is named back, and the run fails loudly."""
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        bb.write_key(root, "scope", "src/auth")   # protected
        _fill(root, 5)
        proc = _run_cli(root, ["unset", "--key", "scope", "--key", "k000"])
        remaining = set(bb.read_board(root)["keys"])
    ack = json.loads(proc.stdout.strip().splitlines()[-1])
    ok = (proc.returncode != 0 and "scope" in ack.get("refused", {})
          and ack.get("removed") == ["k000"] and "k000" not in remaining
          and "scope" in remaining)
    return ok, f"rc={proc.returncode} removed={ack.get('removed')} refused={list(ack.get('refused', {}))}"


def _probe_remedy_frees_no_more_than_needed() -> tuple[bool, str]:
    """Clearing the warning is not enough — the remedy must stop at the line.

    `order[:needed]` is the sufficient prefix; printing the whole drop order
    would also clear the warning while silently costing keys nobody asked to
    lose. The count the warning states must equal what it names.
    """
    with tempfile.TemporaryDirectory(prefix="key-remedy-") as root:
        _fill(root, bb.MAX_KEYS - 4)
        report = bb.doctor(root)
        warning = _keys_warnings(report)[0]
        named = _named_keys(_printed_command(report) or [])
        before = bb.read_board(root)["keys"]
        target = 0  # the warning's own line, recomputed from its own text
        m = re.search(r"free (\d+) key", warning)
        target = int(m.group(1)) if m else -1
    ok = target > 0 and len(named) == target < len(before)
    return ok, f"stated={target} named={len(named)} of {len(before)} keys"


PROBES = [
    ("the printed remedy clears the warning",
     _probe_printed_remedy_clears_the_warning),
    ("every named key is really dropped and unprotected",
     _probe_every_named_key_is_really_dropped),
    ("the single-victim prediction is unchanged and exact",
     _probe_prediction_still_exact),
    ("nothing is predicted below the threshold",
     _probe_silent_below_the_threshold),
    ("a refused key is named while the rest are removed",
     _probe_refusal_names_the_protected_key),
    ("the remedy frees no more keys than it needs",
     _probe_remedy_frees_no_more_than_needed),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:  # a crashed probe is a failed probe
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="key-remedy-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("key_cap_remedy_sufficiency_rate="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe to this path")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()

    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"key_cap_remedy_sufficiency_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
