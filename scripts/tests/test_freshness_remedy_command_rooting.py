"""E-445: freshness and stale-scope remedies name runnable rooted commands.

The bench `scripts/bench/bench_freshness_remedy_command_rooting.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

os.environ.setdefault("METODOLOJI_GATE_KEY",
                      "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import config as config_mod  # noqa: E402
from modules import freshness as freshness_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

RUN_EXP = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
BOARD = PLUGIN / "hooks" / "scripts" / "blackboard.py"


def _record(root: pathlib.Path, name: str, *, plan: str = "",
            decision: str = "APPROVED", status: str = "planned",
            re_measured: str = "") -> pathlib.Path:
    text = (f"## Experiment: {name} — fixture\n"
            f"- **Status:** {status}\n"
            f"- **Decision:** {decision} — fixture\n")
    if re_measured:
        text += f"- **Re-Measured-By:** {re_measured}\n"
    if plan:
        text += ("\n## Implementation Plan (GRP)\n\n"
                 f"- **Planned Files:** {plan}\n"
                 "- **Amendments:** none\n")
    target = root / "docs" / "experiments" / f"{name}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _seams(monkeypatch, root: pathlib.Path, fresh: dict, blocks: bool):
    def _record_fields(text):
        m = re.search(r"\*\*Decision:\*\*\s*([^\n]+)", text)
        return {"Decision": m.group(1).strip()} if m else {}
    monkeypatch.setattr(guard_mod, "verify_record", lambda rec: (0, "src/**"))
    monkeypatch.setattr(guard_mod, "_load_gate", lambda: True)
    monkeypatch.setattr(guard_mod, "gate", type(
        "G", (), {"scope_matches": staticmethod(lambda s, t: True),
                  "record_fields": staticmethod(_record_fields)})())
    monkeypatch.setattr(guard_mod, "record_scope_cached", lambda rec: "src/**")
    monkeypatch.setattr(guard_mod, "_record_freshness", lambda r, rec: dict(
        fresh, record=pathlib.Path(rec).name))
    monkeypatch.setattr(freshness_mod, "blocks", lambda verdict: blocks)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    guard_mod._VERIFY_CACHE.clear()


def _stale(reason="2 file(s) in the claim's scope changed", changed=None,
           superseded_by=""):
    return {"verdict": freshness_mod.STALE, "reason": reason,
            "changed": list(changed if changed is not None else ["src/a.py"]),
            "superseded_by": superseded_by, "commit": "0123456789abcdef0123"}


def _amend_commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"(python3 \S+run_experiment\.py --amend-plan .+?--project-root \S+)",
        text)]


def _assert_rooted(command: str, record: pathlib.Path, root: pathlib.Path,
                   target: str) -> None:
    assert command.startswith("python3 " + str(RUN_EXP) + " ")
    assert f"--amend-plan {record}" in command
    assert f"--files {target} " in command
    assert '--reason "<why>"' in command
    assert command.endswith(f"--project-root {root}")


def test_stale_scope_denials_name_rooted_amend_commands(tmp_path, monkeypatch):
    _record(tmp_path, "E-001", decision="APPROVED", status="completed")
    covering = _record(tmp_path, "E-010", plan="src/a.py")
    _record(tmp_path, "E-020", plan="src/z.py")
    _seams(monkeypatch, tmp_path, _stale(), blocks=True)
    approved, detail, _fresh = guard_mod.find_approved(
        "src/a.py", root=str(tmp_path))
    assert approved is False
    commands = _amend_commands(detail)
    assert len(commands) == 1, detail
    _assert_rooted(commands[0], covering, tmp_path, "src/a.py")
    assert "(--amend-plan)" not in detail

    root2 = tmp_path / "template"
    _record(root2, "E-001", decision="APPROVED", status="completed")
    _seams(monkeypatch, root2, _stale(
        reason="superseded by E-118 (cascade invalidation)",
        changed=[], superseded_by="E-118"), blocks=True)
    approved2, detail2, _fresh2 = guard_mod.find_approved(
        "src/a.py", root=str(root2))
    assert approved2 is False
    assert "a later record supersedes it: superseded by E-118" in detail2
    assert "Re-Measured-By:** E-NNN" not in detail2
    expected = root2 / "docs" / "experiments" / "E-XXX.md"
    commands2 = _amend_commands(detail2)
    assert len(commands2) == 1, detail2
    _assert_rooted(commands2[0], expected, root2, "src/a.py")


def test_write_warnings_carry_rooted_amend_commands(tmp_path, monkeypatch):
    _record(tmp_path, "E-001", decision="APPROVED", status="completed")
    open_plan = _record(tmp_path, "E-020", plan="src/other.py")
    (tmp_path / ".metodoloji" / "logs").mkdir(parents=True)

    def _write() -> dict:
        return guard_mod.guard({
            "tool_name": "file_editor",
            "tool_input": {"path": "src/a.py", "content": "x = 1"}})

    _seams(monkeypatch, tmp_path, _stale(), blocks=False)
    res = _write()
    warnings = " ".join(res.get("methodology_warnings", []))
    assert res.get("decision") in (None, "allow")
    assert "Re-Measured-By" in warnings
    commands = _amend_commands(warnings)
    assert len(commands) == 1, warnings
    _assert_rooted(commands[0], open_plan, tmp_path, "src/a.py")

    _seams(monkeypatch, tmp_path, _stale(
        reason="superseded by E-118 (cascade invalidation)",
        changed=[], superseded_by="E-118"), blocks=False)
    res2 = _write()
    warnings2 = " ".join(res2.get("methodology_warnings", []))
    assert "Re-Measured-By" not in warnings2
    commands2 = _amend_commands(warnings2)
    assert len(commands2) == 1, warnings2
    _assert_rooted(commands2[0], open_plan, tmp_path, "src/a.py")

    current = {"verdict": freshness_mod.CURRENT, "reason": "unchanged",
               "changed": [], "superseded_by": "", "commit": "deadbeef"}
    _seams(monkeypatch, tmp_path, current, blocks=False)
    quiet = _write()
    assert quiet.get("decision") in (None, "allow")
    assert "amend-plan" not in " ".join(quiet.get("methodology_warnings", []))
    row = guard_mod._freshness_chain_row(str(tmp_path), "git commit")
    assert row.get("decision") == "allow"
    assert not row.get("methodology_warnings")


def test_freshness_denials_name_rooted_retire_command(tmp_path, monkeypatch):
    _record(tmp_path, "E-001", decision="APPROVED", status="completed")
    _seams(monkeypatch, tmp_path, _stale(), blocks=True)
    row = guard_mod._freshness_chain_row(str(tmp_path), "git commit blocked")
    reason = row.get("reason", "")
    m = re.search(r"retire the old one \((python3 .+? --project-root \S+)\)", reason)
    assert row.get("decision") == "deny" and m, reason
    command = m.group(1)
    assert command.startswith("python3 " + str(BOARD) + " handoff-retire ")
    assert command.endswith(f"--project-root {tmp_path}")
    deploy = guard_mod._freshness_chain_row(str(tmp_path), "Deploy blocked")
    assert deploy.get("decision") == "deny"
    assert "Deploy blocked: freshness denies" in deploy["reason"]
    assert command in deploy["reason"]

    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    seed = subprocess.run(
        [sys.executable, str(BOARD), "write", "--key", "E-900", "--value", "x",
         "--type", "state", "--project-root", str(tmp_path)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env)
    assert seed.returncode == 0, seed.stderr
    actual = command.replace("<key>", "E-900").replace("<why>", "stale")
    run = subprocess.run(shlex.split(actual), capture_output=True, text=True,
                         timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                         env=env)
    assert run.returncode == 0, run.stderr
    read = subprocess.run(
        [sys.executable, str(BOARD), "read", "--key", "E-900",
         "--project-root", str(tmp_path)],
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=env)
    assert json.loads(read.stdout).get("retired") is True
    assert not list(cwd.iterdir())

    no_root = utils_mod.amend_plan_command("", "src/a.py")
    assert no_root.startswith("python3 " + str(RUN_EXP) + " --amend-plan ")
    assert "--project-root" not in no_root
