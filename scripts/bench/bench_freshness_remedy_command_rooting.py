#!/usr/bin/env python3
"""bench_freshness_remedy_command_rooting — do freshness denials name runnable rooted commands?

    python3 scripts/bench/bench_freshness_remedy_command_rooting.py --samples docs/experiments/E-445/raw/samples.jsonl
    python3 scripts/bench/bench_freshness_remedy_command_rooting.py --broken   # rule-7 control

Probes:
  1. the stale-scope denial names the covering open plan in an anchored, rooted --amend-plan command for the target file
  2. the superseded stale-scope denial names an absolute placeholder record in an anchored, rooted --amend-plan command and keeps the no-marker rule
  3. the write-time stale warning carries a rooted --amend-plan command naming the project's open plan and still offers the Re-Measured-By line
  4. the write-time superseded warning omits Re-Measured-By and carries a rooted --amend-plan command naming the open plan
  5. the commit freshness denial names an anchored handoff-retire command that retires the key in the diagnosed board from another cwd
  6. the deploy freshness denial carries the same anchored, rooted retire command and no bare board script mention
  7. current freshness emits no freshness warning and no amendment remedy
  8. preserved invariant: the no-approval deny keeps rooted run/amend commands and the no-root helper stays plugin-anchored

`--broken` replaces the shared amend and board helpers with the pre-fix bare
option/script mentions, restoring the non-runnable freshness advice.

The metric is `freshness_remedy_command_rooting_accuracy`.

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

from modules import config as config_mod  # noqa: E402
from modules import freshness as freshness_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "freshness_remedy_command_rooting_accuracy == 1.0"
RUN_EXP = str(ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py")
BOARD = str(ROOT / "hooks" / "scripts" / "blackboard.py")

PROBE_NAMES = (
    "the stale-scope denial names the covering open plan in an anchored, rooted --amend-plan command for the target file",
    "the superseded stale-scope denial names an absolute placeholder record in an anchored, rooted --amend-plan command and keeps the no-marker rule",
    "the write-time stale warning carries a rooted --amend-plan command naming the project's open plan and still offers the Re-Measured-By line",
    "the write-time superseded warning omits Re-Measured-By and carries a rooted --amend-plan command naming the open plan",
    "the commit freshness denial names an anchored handoff-retire command that retires the key in the diagnosed board from another cwd",
    "the deploy freshness denial carries the same anchored, rooted retire command and no bare board script mention",
    "current freshness emits no freshness warning and no amendment remedy",
    "preserved invariant: the no-approval deny keeps rooted run/amend commands and the no-root helper stays plugin-anchored",
)

_BROKEN = False
_ORIG_AMEND = utils_mod.amend_plan_command
_ORIG_BOARD = utils_mod.plugin_board_cmd


def _install_control():
    if _BROKEN:
        utils_mod.amend_plan_command = lambda *a, **k: "--amend-plan"
        utils_mod.plugin_board_cmd = (
            lambda *a, **k: "blackboard.py handoff-retire --retire <key> --reason <why>")
    else:
        utils_mod.amend_plan_command = _ORIG_AMEND
        utils_mod.plugin_board_cmd = _ORIG_BOARD


APPROVED_RECORD = """## Experiment: E-001 — fixture
- **Status:** completed
- **Theory:** fixture
- **Hypothesis:** H-001: "rate == 1.0"
- **Measurement Metrics:** rate == 1.0
- **Experiment Design:** fixture
- **Code Scope:** src/**
- **Decision:** APPROVED — fixture
- **Witness:** deadbeef
"""


def _record(root, name: str, *, plan: str = "", decision: str = "APPROVED",
            status: str = "planned", re_measured: str = "") -> pathlib.Path:
    text = (f"## Experiment: {name} — fixture\n"
            f"- **Status:** {status}\n"
            f"- **Decision:** {decision} — fixture\n")
    if re_measured:
        text += f"- **Re-Measured-By:** {re_measured}\n"
    if plan:
        text += ("\n## Implementation Plan (GRP)\n\n"
                 f"- **Planned Files:** {plan}\n"
                 "- **Amendments:** none\n")
    target = pathlib.Path(root) / "docs" / "experiments" / f"{name}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


class _Seams:
    """Patch the record/gate freshness seams for one probe and restore them."""

    def __init__(self, root, fresh: dict, blocks: bool):
        self.root = str(root)
        self.fresh = fresh
        self.blocks = blocks

    def __enter__(self):
        self.saved = (
            guard_mod.verify_record,
            guard_mod._load_gate,
            guard_mod.gate,
            guard_mod.record_scope_cached,
            guard_mod._record_freshness,
            freshness_mod.blocks,
            config_mod._hook_gate_value,
        )
        guard_mod._VERIFY_CACHE.clear()
        guard_mod.verify_record = lambda rec: (0, "src/**")
        guard_mod._load_gate = lambda: True
        def _record_fields(text):
            m = re.search(r"\*\*Decision:\*\*\s*([^\n]+)", text)
            return {"Decision": m.group(1).strip()} if m else {}
        guard_mod.gate = type(
            "G", (), {"scope_matches": staticmethod(lambda s, t: True),
                      "record_fields": staticmethod(_record_fields)})()
        guard_mod.record_scope_cached = lambda rec: "src/**"
        guard_mod._record_freshness = lambda root, rec: dict(
            self.fresh, record=pathlib.Path(rec).name)
        freshness_mod.blocks = lambda verdict: self.blocks
        self.saved_env = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = self.root
        os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        return self

    def __exit__(self, *exc):
        (guard_mod.verify_record,
         guard_mod._load_gate,
         guard_mod.gate,
         guard_mod.record_scope_cached,
         guard_mod._record_freshness,
         freshness_mod.blocks,
         config_mod._hook_gate_value) = self.saved
        if self.saved_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = self.saved_env
        guard_mod._VERIFY_CACHE.clear()


def _stale(reason="2 file(s) in the claim's scope changed", changed=None,
           superseded_by=""):
    return {"verdict": freshness_mod.STALE, "reason": reason,
            "changed": list(changed if changed is not None else ["src/a.py"]),
            "superseded_by": superseded_by, "commit": "0123456789abcdef0123"}


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env={**os.environ,
                               "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _amend_commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"(python3 \S+run_experiment\.py --amend-plan .+?--project-root \S+)",
        text)]


def _amend_ok(command: str, root, record: pathlib.Path, target: str = "src/a.py") -> bool:
    return (command.startswith("python3 " + RUN_EXP + " ")
            and f"--amend-plan {record}" in command
            and f"--files {target} " in command
            and '--reason "<why>"' in command
            and command.endswith(f"--project-root {root}"))


def _probe_scope_stale_open_plan(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    covering = _record(root, "E-010", plan="src/a.py")
    _record(root, "E-020", plan="src/z.py")
    with _Seams(root, _stale(), blocks=True):
        approved, detail, _fresh = guard_mod.find_approved(
            "src/a.py", root=str(root))
    commands = _amend_commands(detail)
    command = commands[0] if len(commands) == 1 else ""
    ok = (approved is False
          and f"--amend-plan {covering}" in detail
          and _amend_ok(command, root, covering)
          and "(--amend-plan)" not in detail
          and "new E record" in detail)
    return ok, f"detail={detail!r} command={command!r} covering={covering}"


def _probe_scope_superseded_placeholder(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    expected = pathlib.Path(root) / "docs/experiments/E-XXX.md"
    with _Seams(root, _stale(
            reason="superseded by E-118 (cascade invalidation)",
            changed=[], superseded_by="E-118"), blocks=True):
        approved, detail, _fresh = guard_mod.find_approved(
            "src/a.py", root=str(root))
    commands = _amend_commands(detail)
    command = commands[0] if len(commands) == 1 else ""
    ok = (approved is False
          and "a later record supersedes it: superseded by E-118" in detail
          and "Re-Measured-By:** E-NNN" not in detail
          and _amend_ok(command, root, expected)
          and "(--amend-plan)" not in detail)
    return ok, f"detail={detail!r} command={command!r} expected={expected}"


def _guard_write(root):
    pathlib.Path(root, ".metodoloji", "logs").mkdir(parents=True, exist_ok=True)
    return guard_mod.guard({
        "tool_name": "file_editor",
        "tool_input": {"path": "src/a.py", "content": "x = 1"}})


def _probe_write_warning_drift(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    open_plan = _record(root, "E-020", plan="src/other.py")
    with _Seams(root, _stale(), blocks=False):
        res = _guard_write(root)
    warnings = " ".join(res.get("methodology_warnings", []))
    commands = _amend_commands(warnings)
    command = commands[0] if len(commands) == 1 else ""
    ok = (res.get("decision") in (None, "allow")
          and "Re-Measured-By" in warnings
          and _amend_ok(command, root, open_plan)
          and "(--amend-plan)" not in warnings)
    return ok, f"res={res!r} command={command!r}"


def _probe_write_warning_superseded(root):
    _record(root, "E-001", decision="APPROVED", status="completed",
            re_measured="E-118 (2026-12-01)")
    open_plan = _record(root, "E-020", plan="src/other.py")
    with _Seams(root, _stale(
            reason="superseded by E-118 (cascade invalidation)",
            changed=[], superseded_by="E-118"), blocks=False):
        res = _guard_write(root)
    warnings = " ".join(res.get("methodology_warnings", []))
    commands = _amend_commands(warnings)
    command = commands[0] if len(commands) == 1 else ""
    ok = (res.get("decision") in (None, "allow")
          and "Re-Measured-By" not in warnings
          and _amend_ok(command, root, open_plan)
          and "(--amend-plan)" not in warnings)
    return ok, f"res={res!r} command={command!r}"


def _retire_command(reason: str) -> str:
    m = re.search(r"retire the old one \((python3 .+? --project-root \S+)\)", reason)
    return m.group(1) if m else ""


def _probe_commit_deny_retire_runs(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    with _Seams(root, _stale(), blocks=True):
        row = guard_mod._freshness_chain_row(str(root), "git commit blocked")
    reason = row.get("reason", "")
    command = _retire_command(reason)
    cwd = _elsewhere(root)
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    script = ROOT / "hooks" / "scripts" / "blackboard.py"
    seed = subprocess.run(
        [sys.executable, str(script), "write", "--key", "E-900", "--value", "x",
         "--type", "state", "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env)
    actual = (command.replace("<key>", "E-900").replace("<why>", "stale")
              if command else "")
    run = _run(actual, cwd) if actual else {"rc": -1, "stdout": "", "stderr": ""}
    read = subprocess.run(
        [sys.executable, str(script), "read", "--key", "E-900",
         "--project-root", str(root)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env)
    try:
        payload = json.loads(read.stdout)
    except Exception:
        payload = {}
    ok = (row.get("decision") == "deny"
          and command.startswith("python3 " + BOARD + " handoff-retire ")
          and f"--project-root {root}" in command
          and seed.returncode == 0 and run["rc"] == 0
          and payload.get("retired") is True
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} run={run} retired={payload.get('retired')} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_deploy_deny_retire_command(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    with _Seams(root, _stale(), blocks=True):
        row = guard_mod._freshness_chain_row(str(root), "Deploy blocked")
    reason = row.get("reason", "")
    command = _retire_command(reason)
    ok = (row.get("decision") == "deny"
          and reason.startswith("Deploy blocked: freshness denies")
          and "blackboard.py handoff-retire" not in reason.replace(command, "")
          and command.startswith("python3 " + BOARD + " handoff-retire ")
          and f"--project-root {root}" in command)
    return ok, f"reason={reason!r} command={command!r}"


def _probe_current_quiet(root):
    _record(root, "E-001", decision="APPROVED", status="completed")
    _record(root, "E-020", plan="src/other.py")
    current = {"verdict": freshness_mod.CURRENT, "reason": "unchanged",
               "changed": [], "superseded_by": "", "commit": "deadbeef"}
    with _Seams(root, current, blocks=False):
        res = _guard_write(root)
        row = guard_mod._freshness_chain_row(str(root), "git commit")
    warnings = " ".join(res.get("methodology_warnings", []))
    ok = (res.get("decision") in (None, "allow")
          and "amend-plan" not in warnings
          and "FRESHNESS" not in warnings
          and row.get("decision") == "allow"
          and not row.get("methodology_warnings"))
    return ok, f"res={res!r} row={row!r}"


def _probe_preserved(root):
    pathlib.Path(root, ".metodoloji", "logs").mkdir(parents=True, exist_ok=True)
    old_env = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    saved = config_mod._hook_gate_value
    config_mod._hook_gate_value = lambda key: "hard"
    try:
        res = guard_mod.guard({
            "tool_name": "file_editor",
            "tool_input": {"path": "src/app.py", "content": "x = 1"}})
    finally:
        config_mod._hook_gate_value = saved
        if old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old_env
    reason = res.get("reason", "")
    run_match = re.search(r"get approval with (python3 .+? --project-root \S+)", reason)
    amend_match = re.search(r"without re-measuring: (python3 .+? --project-root \S+)\.", reason)
    run_cmd = run_match.group(1) if run_match else ""
    amend_cmd = amend_match.group(1) if amend_match else ""
    no_root = utils_mod.amend_plan_command("", "src/a.py")
    ok = (res.get("decision") == "deny"
          and run_cmd.startswith("python3 " + RUN_EXP + " ")
          and run_cmd.endswith(f"--project-root {root}")
          and amend_cmd.startswith("python3 " + RUN_EXP + " ")
          and amend_cmd.endswith(f"--project-root {root}")
          and no_root.startswith("python3 " + RUN_EXP + " --amend-plan ")
          and "--project-root" not in no_root)
    return ok, f"run={run_cmd!r} amend={amend_cmd!r} no_root={no_root!r}"


PROBES = (
    _probe_scope_stale_open_plan,
    _probe_scope_superseded_placeholder,
    _probe_write_warning_drift,
    _probe_write_warning_superseded,
    _probe_commit_deny_retire_runs,
    _probe_deploy_deny_retire_command,
    _probe_current_quiet,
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
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="fresh-remedy-"))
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
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"freshness_remedy_command_rooting_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
