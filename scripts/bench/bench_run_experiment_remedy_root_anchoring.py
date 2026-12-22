#!/usr/bin/env python3
"""bench_run_experiment_remedy_root_anchoring — do remaining run_experiment remedies target the diagnosed project?

    python3 scripts/bench/bench_run_experiment_remedy_root_anchoring.py --samples docs/experiments/E-442/raw/samples.jsonl
    python3 scripts/bench/bench_run_experiment_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the guard no-approval deny anchors, roots and names absolute placeholder record paths for run and plan amendment
  2. the guard unverified-experiment remedy is anchored, rooted, names the absolute record and verifies it from another cwd
  3. the guard plan-amendment remedy amends the diagnosed record from another cwd and leaves the caller cwd untouched
  4. the guard staged-instrument warning names the actual absolute staged record and carries the diagnosed root
  5. the guard retry-escalation next command anchors, roots and names the absolute placeholder record
  6. the Stop plan-progress amend command names the absolute diagnosed record, is rooted and amends it from another cwd
  7. the SessionStart open-plan amend command names the absolute diagnosed record and carries the diagnosed root
  8. preserved invariant: plain plugin/board/deferred remedies stay anchored and rooted, and quiet sessions emit no amend command

`--broken` makes the shared plugin_project_cmd helper drop the
--project-root token, restoring the pre-fix project-root-less commands.

The metric is `run_experiment_remedy_root_anchoring_accuracy`.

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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
os.environ.setdefault("METODOLOJI_GATE_KEY",
                      "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")

from modules import audit as audit_mod  # noqa: E402
from modules import blackboard as bb_mod  # noqa: E402
from modules import config as config_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import quality_gate  # noqa: E402
from modules import stop as stop_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "run_experiment_remedy_root_anchoring_accuracy == 1.0"
RUN_EXP = str(ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py")

PROBE_NAMES = (
    "the guard no-approval deny anchors, roots and names absolute placeholder record paths for run and plan amendment",
    "the guard unverified-experiment remedy is anchored, rooted, names the absolute record and verifies it from another cwd",
    "the guard plan-amendment remedy amends the diagnosed record from another cwd and leaves the caller cwd untouched",
    "the guard staged-instrument warning names the actual absolute staged record and carries the diagnosed root",
    "the guard retry-escalation next command anchors, roots and names the absolute placeholder record",
    "the Stop plan-progress amend command names the absolute diagnosed record, is rooted and amends it from another cwd",
    "the SessionStart open-plan amend command names the absolute diagnosed record and carries the diagnosed root",
    "preserved invariant: plain plugin/board/deferred remedies stay anchored and rooted, and quiet sessions emit no amend command",
)

_BROKEN = False
_ORIG_PROJECT_CMD = utils_mod.plugin_project_cmd
_ORIG_SCRIPT_CMD = utils_mod.plugin_script_cmd


def _broken_project_cmd(script: str, project_root: str, *args: str) -> str:
    return _ORIG_SCRIPT_CMD(script, *args)


def _install_control():
    utils_mod.plugin_project_cmd = (
        _broken_project_cmd if _BROKEN else _ORIG_PROJECT_CMD)


PLAN_RECORD = """## Experiment: E-066 — plan
- **Status:** planned
- **Theory:** t
- **Hypothesis:** H-066: "rate == 1.0"
- **Measurement Metrics:** rate == 1.0
- **Experiment Design:** d
- **Code Scope:** none

## Implementation Plan (GRP)

- **Planned Files:** src/a.py, src/b.py
- **Amendments:** none
"""

STAGED_RECORD = """## Experiment: E-002 — staged fixture
- **Status:** planned
- **Theory:** fixture theory
- **Hypothesis:** H-002: "fixture_rate >= 0.90"
- **Measurement Metrics:** fixture_rate >= 0.90
- **Experiment Design:** fixture design
- **Code Scope:** scripts/bench/bench_e002_fixture.py
- **Raw Results:** <gate writes>
- **Decision:** <gate writes>
"""

STORY_UNVERIFIED = """---
experiment_refs:
  - id: E-001
    status: planned
---
# Story
"""


def _mk(root, rel: str, text: str) -> pathlib.Path:
    target = pathlib.Path(root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    return {"rc": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _body(command: str) -> str:
    prefix = "python3 " + RUN_EXP + " "
    return command[len(prefix):] if command.startswith(prefix) else ""


def _anchored_rooted(command: str, root) -> bool:
    return (command.startswith("python3 " + RUN_EXP + " ")
            and f"--project-root {root}" in command)


def _guard_deny(root) -> dict:
    pathlib.Path(root, ".metodoloji", "logs").mkdir(parents=True, exist_ok=True)
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    old_hook = config_mod._hook_gate_value
    config_mod._hook_gate_value = lambda key: "hard"
    try:
        from modules import guard as g
        return g.guard({"tool_name": "file_editor",
                        "tool_input": {"path": "src/app.py", "content": "x = 1"}})
    finally:
        config_mod._hook_gate_value = old_hook
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env


def _probe_guard_no_approval(root):
    res = _guard_deny(root)
    reason = res.get("reason", "")
    run_match = re.search(r"get approval with (python3 .+? --project-root \S+)", reason)
    amend_match = re.search(r"without re-measuring: (python3 .+? --project-root \S+)\.", reason)
    run_cmd = run_match.group(1) if run_match else ""
    amend_cmd = amend_match.group(1) if amend_match else ""
    expected = str(pathlib.Path(root) / "docs" / "experiments" / "E-XXX.md")
    ok = (res.get("decision") == "deny"
          and _anchored_rooted(run_cmd, root)
          and "--record " + expected in run_cmd and "--run <cmd>" in run_cmd
          and _anchored_rooted(amend_cmd, root)
          and "--amend-plan " + expected in amend_cmd
          and "--files src/app.py" in amend_cmd
          and "--reason \"<why>\"" in amend_cmd)
    return ok, f"run={run_cmd!r} amend={amend_cmd!r} expected={expected!r}"


def _probe_guard_verify(root):
    rec = _mk(root, "docs/experiments/E-001.md",
              "## Experiment: E-001 — x\n- **Status:** planned\n")
    ok_ref, reason, _ = guard_mod._validate_story_experiment_refs(
        STORY_UNVERIFIED, str(root))
    command = reason.split("Run: ", 1)[1].strip() if "Run: " in reason else ""
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    ok = (ok_ref is False
          and _anchored_rooted(command, root)
          and "--verify --record " + str(rec) in command
          and proc["rc"] == 1
          and "cannot read record" not in proc["stderr"]
          and "not verified" not in proc["stderr"]
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_guard_amend_runs(root):
    rec = _mk(root, "docs/experiments/E-010.md", PLAN_RECORD.replace("E-066", "E-010"))
    res = _guard_deny(root)
    reason = res.get("reason", "")
    m = re.search(r"without re-measuring: (python3 .+? --project-root \S+)\.", reason)
    command = m.group(1) if m else ""
    expected = str(pathlib.Path(root) / "docs" / "experiments" / "E-XXX.md")
    actual = command.replace(expected, str(rec)).replace('"<why>"', '"needed"')
    cwd = _elsewhere(root)
    proc = _run(actual, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    text = rec.read_text(encoding="utf-8")
    ok = (_anchored_rooted(command, root)
          and expected in command
          and proc["rc"] == 0
          and "Amendment AMEND-1 appended" in proc["stdout"]
          and "src/app.py" in text
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} amended={'src/app.py' in text} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_staged_instrument(root):
    rec = _mk(root, "docs/experiments/E-002.md", STAGED_RECORD)
    pathlib.Path(root, ".metodoloji", "logs").mkdir(parents=True, exist_ok=True)
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    try:
        res = guard_mod.guard({
            "tool_name": "file_editor",
            "tool_input": {"path": "scripts/bench/bench_e002_fixture.py",
                           "content": "print(1)"}})
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    warnings = " ".join(res.get("methodology_warnings", []))
    command = ""
    if "gate measurement run: " in warnings:
        command = warnings.split("gate measurement run: ", 1)[1].split(",", 1)[0].strip()
    ok = (_anchored_rooted(command, root)
          and "--record " + str(rec) in command
          and "E-XXX.md" not in command
          and "--run <cmd>" in command)
    return ok, f"decision={res.get('decision')} command={command!r} warning={warnings!r}"


def _probe_retry_escalation(root):
    log = pathlib.Path(root) / ".metodoloji" / "logs" / "hook-audit.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"tool": "file_editor", "input": {"path": "src/retry.py"}})
    log.write_text((line + "\n") * 3, encoding="utf-8")
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    old_hook = config_mod._hook_gate_value
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    config_mod._hook_gate_value = lambda key: "hard"
    try:
        res = guard_mod.guard({"tool_name": "file_editor",
                               "tool_input": {"path": "src/retry.py", "content": "x=1"}})
    finally:
        config_mod._hook_gate_value = old_hook
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    reason = res.get("reason", "")
    m = re.search(r"then run (python3 .+? --project-root \S+)\.", reason)
    command = m.group(1) if m else ""
    expected = str(pathlib.Path(root) / "docs" / "experiments" / "E-XXX.md")
    ok = ("attempt #4" in reason
          and _anchored_rooted(command, root)
          and "--record " + expected in command
          and "--run <cmd>" in command)
    return ok, f"reason_tail={reason[-500:]!r} command={command!r}"


def _probe_stop_plan_amend(root):
    rec = _mk(root, "docs/experiments/E-066.md", PLAN_RECORD)
    _mk(root, "src/a.py", "x = 1\n")
    note = stop_mod._plan_progress_note(str(root), ["src/a.py"])
    command = note.split("plan with ", 1)[1].rstrip(".") if "plan with " in note else ""
    actual = command.replace("<file>", "src/c.py").replace('"<why>"', '"needed"')
    cwd = _elsewhere(root)
    proc = _run(actual, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    text = rec.read_text(encoding="utf-8")
    ok = (_anchored_rooted(command, root)
          and "--amend-plan " + str(rec) in command
          and "--files <file>" in command
          and proc["rc"] == 0
          and "src/c.py" in text
          and not list(cwd.iterdir()))
    return ok, f"note={note!r} proc={proc} amended={'src/c.py' in text} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_audit_session_plan_amend(root):
    rec = _mk(root, "docs/experiments/E-066.md", PLAN_RECORD)
    _mk(root, "src/a.py", "x = 1\n")
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    old_bb = bb_mod.pending_handoff_channels
    bb_mod.pending_handoff_channels = lambda _root: {}
    try:
        ctx = audit_mod.session_start({"cwd": str(root)})["additionalContext"]
    finally:
        bb_mod.pending_handoff_channels = old_bb
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    m = re.search(r"extend an operation's plan with (python3 .+? --project-root \S+)\.", ctx)
    command = m.group(1) if m else ""
    ok = (_anchored_rooted(command, root)
          and "--amend-plan " + str(rec) in command
          and "--files <file>" in command
          and "--reason \"<why>\"" in command
          and "E-066.md" in ctx)
    return ok, f"command={command!r}"


def _probe_preserved(root):
    legacy = pathlib.Path(root) / "legacy"
    ledger = _mk(legacy, "docs/development/native/deferred-work.md",
                 "# Deferred Work\n\n## Deferred from: code review\n\n- item\n")
    dw_warning = quality_gate.deferred_work_warning(str(legacy))
    board_cmd = utils_mod.plugin_board_cmd(str(legacy), "read")
    plain = utils_mod.plugin_script_cmd("scripts/create-qr-record.py",
                                        "--story", "x.md")
    quiet = pathlib.Path(root) / "quiet"
    quiet.mkdir()
    _mk(quiet, "src/a.py", "x = 1\n")
    _seed = _mk(quiet, "docs/experiments/E-099.md",
                PLAN_RECORD.replace("E-066", "E-099").replace(
                    "- **Status:** planned",
                    "- **Status:** completed\n- **Decision:** APPROVED"))
    note = stop_mod._plan_progress_note(str(quiet), ["src/a.py"])
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(quiet)
    old_bb = bb_mod.pending_handoff_channels
    bb_mod.pending_handoff_channels = lambda _root: {}
    try:
        ctx = audit_mod.session_start({"cwd": str(quiet)})["additionalContext"]
    finally:
        bb_mod.pending_handoff_channels = old_bb
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    ok = (str(ROOT / "skills/code-review/scripts/deferred-work.py") in dw_warning
          and f"--project-root {legacy}" in dw_warning
          and "{metodoloji-root}" not in dw_warning
          and board_cmd.startswith("python3 " + str(ROOT / "hooks/scripts/blackboard.py") + " ")
          and f"--project-root {legacy}" in board_cmd
          and plain.startswith("python3 " + str(ROOT / "scripts/create-qr-record.py") + " ")
          and "--project-root" not in plain
          and note == ""
          and "--amend-plan" not in ctx)
    return ok, f"dw={dw_warning!r} board={board_cmd!r} plain={plain!r} note={note!r} amend_in_ctx={'--amend-plan' in ctx}"


PROBES = (
    _probe_guard_no_approval,
    _probe_guard_verify,
    _probe_guard_amend_runs,
    _probe_staged_instrument,
    _probe_retry_escalation,
    _probe_stop_plan_amend,
    _probe_audit_session_plan_amend,
    _probe_preserved,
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
    try:
        for name, probe in zip(PROBE_NAMES, PROBES):
            root = pathlib.Path(tempfile.mkdtemp(prefix="run-exp-remedy-"))
            try:
                ok, detail = probe(root)
                records.append({"check": name, "ok": bool(ok), "detail": detail,
                                "impl": "broken" if _BROKEN else "product"})
            except Exception as exc:
                records.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "broken" if _BROKEN else "product"})
            finally:
                shutil.rmtree(root, ignore_errors=True)
    finally:
        utils_mod.plugin_project_cmd = _ORIG_PROJECT_CMD
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"run_experiment_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
