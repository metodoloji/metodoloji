#!/usr/bin/env python3
"""bench_stale_handoff_remedy_commands — do doctor stale-handoff warnings print runnable commands?

    python3 scripts/bench/bench_stale_handoff_remedy_commands.py --samples docs/experiments/E-430/raw/samples.jsonl
    python3 scripts/bench/bench_stale_handoff_remedy_commands.py --broken   # rule-7 control

Probes:
  1. the obsolete stale-handoff warning no longer prints the nonexistent handoff --retire command and prints handoff-retire
  2. the obsolete stale-handoff warning command carries the absolute plugin script path and the --retire and --reason flags
  3. the current stale-handoff warning prints plugin-anchored handoffs and consume commands instead of bare handoffs --skill
  4. preserved split: obsolete warnings say obsolete work while current warnings say crashed/hung
  5. preserved context: stale warnings keep the signal count, >24h wording and oldest from->to pair
  6. executing the emitted obsolete handoff-retire command with the real key retires the signal and clears the stale warning
  7. executing the emitted current handoffs and consume commands with the real skill drains the channel and clears the stale warning
  8. preserved invariant: a fresh waiting handoff gets no stale warning, doctor stays read-only and the verdict stays healthy

`--broken` restores the pre-fix stale-handoff remedy text that printed a
nonexistent handoff --retire command and a bare handoffs --skill command.

The metric is `stale_handoff_remedy_command_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import blackboard as bb  # noqa: E402
from modules import blackboard_diagnostics as diag  # noqa: E402
from modules import freshness as fr  # noqa: E402

THRESHOLD = "stale_handoff_remedy_command_accuracy == 1.0"

PROBE_NAMES = (
    "the obsolete stale-handoff warning no longer prints the nonexistent handoff --retire command and prints handoff-retire",
    "the obsolete stale-handoff warning command carries the absolute plugin script path and the --retire and --reason flags",
    "the current stale-handoff warning prints plugin-anchored handoffs and consume commands instead of bare handoffs --skill",
    "preserved split: obsolete warnings say obsolete work while current warnings say crashed/hung",
    "preserved context: stale warnings keep the signal count, >24h wording and oldest from->to pair",
    "executing the emitted obsolete handoff-retire command with the real key retires the signal and clears the stale warning",
    "executing the emitted current handoffs and consume commands with the real skill drains the channel and clears the stale warning",
    "preserved invariant: a fresh waiting handoff gets no stale warning, doctor stays read-only and the verdict stays healthy",
)

_BROKEN = False

_PRODUCT_REMEDY = diag._stale_handoff_remedy

RECEIVER_STALE = "check-implementation-readiness"
RECEIVER_CURRENT = "architecture"
KEY_STALE = "E-900"
KEY_CURRENT = "E-901"


def _legacy_remedy(obsolete: bool) -> str:
    if obsolete:
        return ('retire them (`handoff --retire <key> --reason "…"`) '
                'or re-post, then consume the channel')
    return "claim via handoffs --skill <downstream>, then consume"


def _install_control():
    diag._stale_handoff_remedy = _legacy_remedy if _BROKEN else _PRODUCT_REMEDY


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        timeout=30, stdin=subprocess.DEVNULL)


def _commit(root, message):
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _write_record(root, key, scope):
    path = root / "docs" / "experiments" / f"{key}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {key} — fixture\n"
        f"- **Status:** completed\n"
        f"- **Code Scope:** {scope}\n"
        f"- **Decision:** APPROVED — fixture\n",
        encoding="utf-8")


def _backdate_handoffs(root, old_ts):
    paths = bb.board_paths(str(root))
    events_path = pathlib.Path(paths["events"])
    lines = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            lines.append(line)
            continue
        if ev.get("event") == "alert" and ev.get("kind") == "handoff":
            ev["ts"] = old_ts
        lines.append(json.dumps(ev, ensure_ascii=False))
    events_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    snapshot_path = pathlib.Path(paths["snapshot"])
    snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
    for alert in snap.get("alerts", []):
        if alert.get("kind") == "handoff":
            alert["ts"] = old_ts
    snapshot_path.write_text(json.dumps(snap, ensure_ascii=False),
                             encoding="utf-8")


def _make_root(obsolete: bool, *, age: bool = True) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp(prefix="stale-remedy-"))
    (root / "src").mkdir()
    (root / "lib").mkdir()
    (root / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    (root / "lib" / "b.py").write_text("# b\n", encoding="utf-8")
    _write_record(root, KEY_STALE, "src/**")
    _write_record(root, KEY_CURRENT, "lib/**")
    _git(root, "init", "-q")
    _commit(root, "baseline")
    if obsolete:
        bb.post_handoff(str(root), RECEIVER_STALE, KEY_STALE, "stale probe")
    else:
        bb.post_handoff(str(root), RECEIVER_CURRENT, KEY_CURRENT, "current probe")
    if obsolete:
        (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
        _commit(root, "engine moves on")
    if age:
        _backdate_handoffs(root, bb.time.time()
                           - bb.HANDOFF_SIGNAL_TTL_SECONDS - 7200)
    fr.reset_cache()
    return root


def _stale_warnings(report) -> list[str]:
    return [w for w in report.get("warnings", [])
            if "STALE hand-off signal(s)" in w]


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run_emitted(command: str, root, replacements: dict):
    for old, new in replacements.items():
        command = command.replace(old, new)
    argv = shlex.split(command) + ["--project-root", str(root)]
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    except OSError as exc:
        return 127, f"exec failed: {type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout.strip()


def _probe(name: str, action, check) -> dict:
    root = None
    try:
        root, result = action()
        ok, detail = check(result)
        return {"check": name, "ok": bool(ok), "detail": detail,
                "impl": "broken" if _BROKEN else "product"}
    except Exception as exc:
        return {"check": name, "ok": False,
                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                "impl": "broken" if _BROKEN else "product"}
    finally:
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)


def _a1():
    root = _make_root(True)
    report = bb.doctor(str(root))
    warning = next(iter(_stale_warnings(report)), "")
    return root, {"warning": warning}


def _a2():
    root = _make_root(True)
    report = bb.doctor(str(root))
    warning = next(iter(_stale_warnings(report)), "")
    cmds = _commands(warning)
    return root, {"warning": warning, "cmds": cmds}


def _a3():
    root = _make_root(False)
    report = bb.doctor(str(root))
    warning = next(iter(_stale_warnings(report)), "")
    return root, {"warning": warning, "cmds": _commands(warning)}


def _a4():
    obsolete_root = _make_root(True)
    current_root = _make_root(False)
    try:
        obs = next(iter(_stale_warnings(bb.doctor(str(obsolete_root)))), "")
        cur = next(iter(_stale_warnings(bb.doctor(str(current_root)))), "")
        return None, {"obs": obs, "cur": cur}
    finally:
        shutil.rmtree(obsolete_root, ignore_errors=True)
        shutil.rmtree(current_root, ignore_errors=True)


def _a5():
    obsolete_root = _make_root(True)
    current_root = _make_root(False)
    try:
        obs = next(iter(_stale_warnings(bb.doctor(str(obsolete_root)))), "")
        cur = next(iter(_stale_warnings(bb.doctor(str(current_root)))), "")
        return None, {"obs": obs, "cur": cur}
    finally:
        shutil.rmtree(obsolete_root, ignore_errors=True)
        shutil.rmtree(current_root, ignore_errors=True)


def _a6():
    root = _make_root(True)
    warning = next(iter(_stale_warnings(bb.doctor(str(root)))), "")
    cmd = next((c for c in _commands(warning) if "handoff-retire" in c), "")
    rc, out = _run_emitted(cmd, root, {"<key>": KEY_STALE,
                                       "<why>": "obsolete"})
    try:
        payload = json.loads(out or "{}")
    except json.JSONDecodeError:
        payload = {"raw": out}
    after = bb.doctor(str(root))
    pending = bb.pending_handoffs(str(root), RECEIVER_STALE)
    return root, {"rc": rc, "ack": payload, "pending": len(pending),
                  "stale_after": len(_stale_warnings(after))}


def _a7():
    root = _make_root(False)
    warning = next(iter(_stale_warnings(bb.doctor(str(root)))), "")
    cmds = _commands(warning)
    claim = next((c for c in cmds if "handoffs" in c), "")
    consume = next((c for c in cmds if "consume" in c), "")
    rc1, out1 = _run_emitted(claim, root, {"<downstream>": RECEIVER_CURRENT})
    rc2, out2 = _run_emitted(consume, root, {"<downstream>": RECEIVER_CURRENT})
    try:
        ack1 = json.loads(out1 or "{}")
    except json.JSONDecodeError:
        ack1 = {"raw": out1}
    try:
        ack2 = json.loads(out2 or "{}")
    except json.JSONDecodeError:
        ack2 = {"raw": out2}
    after = bb.doctor(str(root))
    pending = bb.pending_handoffs(str(root), RECEIVER_CURRENT)
    alerts = bb.pending_alerts(str(root), f"handoff.{RECEIVER_CURRENT}")
    return root, {"rc1": rc1, "ack1": ack1, "rc2": rc2, "ack2": ack2,
                  "pending": len(pending), "alerts": len(alerts),
                  "stale_after": len(_stale_warnings(after))}


def _a8():
    root = _make_root(False, age=False)
    events_path = pathlib.Path(bb.board_paths(str(root))["events"])
    before = events_path.read_text(encoding="utf-8")
    report = bb.doctor(str(root))
    after = events_path.read_text(encoding="utf-8")
    return root, {"stale": len(_stale_warnings(report)),
                  "verdict": report.get("verdict"),
                  "readonly": before == after}


CHECKS = (
    lambda r: (
        "handoff --retire" not in r["warning"]
        and "blackboard.py handoff-retire" in r["warning"],
        f"warning={r['warning'][:170]}",
    ),
    lambda r: (
        len(r["cmds"]) == 1
        and "handoff-retire" in r["cmds"][0]
        and "--retire" in r["cmds"][0]
        and "--reason" in r["cmds"][0]
        and "hooks/scripts/blackboard.py" in r["cmds"][0]
        and "$" not in r["cmds"][0].split()[0],
        f"cmds={r['cmds']}",
    ),
    lambda r: (
        len(r["cmds"]) == 2
        and "handoffs --skill" in r["cmds"][0]
        and "blackboard.py handoffs" in r["cmds"][0]
        and "consume --channel handoff.<downstream>" in r["cmds"][1]
        and "blackboard.py consume" in r["cmds"][1]
        and "claim via handoffs --skill" not in r["warning"],
        f"cmds={r['cmds']} warning={r['warning'][:180]}",
    ),
    lambda r: (
        "obsolete work, not a hung skill" in r["obs"]
        and "claims still current" not in r["obs"]
        and "claims still current" in r["cur"]
        and "obsolete work, not a hung skill" not in r["cur"],
        f"obs={r['obs'][:110]} cur={r['cur'][:110]}",
    ),
    lambda r: (
        "1 STALE hand-off signal(s)" in r["obs"]
        and "> 24h old" in r["obs"]
        and "research-experiment->check-implementation-readiness" in r["obs"]
        and "1 STALE hand-off signal(s)" in r["cur"]
        and "research-experiment->architecture" in r["cur"],
        f"obs={r['obs'][:120]} cur={r['cur'][:120]}",
    ),
    lambda r: (
        r["rc"] == 0 and r["ack"].get("ok") is True
        and r["ack"].get("target") == KEY_STALE
        and r["pending"] == 0 and r["stale_after"] == 0,
        f"rc={r['rc']} ack={r['ack']} pending={r['pending']} "
        f"stale_after={r['stale_after']}",
    ),
    lambda r: (
        r["rc1"] == 0 and r["ack1"].get("ok") is True
        and any(h.get("skill") == RECEIVER_CURRENT
                for h in r["ack1"].get("handoffs", []))
        and r["rc2"] == 0 and r["ack2"].get("ok") is True
        and r["pending"] == 0 and r["alerts"] == 0
        and r["stale_after"] == 0,
        f"rc1={r['rc1']} ack1={r['ack1']} rc2={r['rc2']} ack2={r['ack2']} "
        f"pending={r['pending']} alerts={r['alerts']} "
        f"stale_after={r['stale_after']}",
    ),
    lambda r: (
        r["stale"] == 0 and r["verdict"] == "HEALTHY"
        and r["readonly"] is True,
        f"stale={r['stale']} verdict={r['verdict']} readonly={r['readonly']}",
    ),
)

ACTIONS = (_a1, _a2, _a3, _a4, _a5, _a6, _a7, _a8)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    try:
        records = [_probe(name, action, check)
                   for name, action, check in zip(PROBE_NAMES, ACTIONS, CHECKS)]
    finally:
        diag._stale_handoff_remedy = _PRODUCT_REMEDY
        fr.reset_cache()
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"stale_handoff_remedy_command_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
