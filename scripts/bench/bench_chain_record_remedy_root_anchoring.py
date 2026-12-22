#!/usr/bin/env python3
"""bench_chain_record_remedy_root_anchoring — do missing IR/SP/PR remedies run from another cwd?

    python3 scripts/bench/bench_chain_record_remedy_root_anchoring.py --samples docs/experiments/E-463/raw/samples.jsonl
    python3 scripts/bench/bench_chain_record_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a missing-IR gate denial names one anchored create-record draft command, drops the bare skill advice, writes nothing and leaves the caller cwd empty
  2. running that printed IR draft command from another cwd creates an attested IR record and turns the gate allow
  3. a missing-SP gate denial names the cited SP id and an anchored create-record draft command whose execution from another cwd clears the denial
  4. a missing-PR deploy denial names an anchored create-record draft command declaring the stories and its execution from another cwd turns the deploy gate allow
  5. the story-quality missing-SP issue names an anchored create-record draft command carrying the cited SP id and its execution from another cwd creates that SP record
  6. both story-quality missing-IR issues name anchored create-record draft commands (the referenced IR id and the next free IR) whose execution creates the IR records
  7. a relative project root with spaces resolves into quoted commands on both surfaces and both printed commands run from another spaced cwd
  8. allowed gates stay command-free, missing-QR remedies stay anchored and rooted, repeated denials are byte-identical, no legacy advice remains, and the caller cwd stays empty

`--broken` monkeypatches the module's `ir_draft_cmd`, `sp_draft_cmd` and
`pr_draft_cmd` helpers to return the pre-fix bare skill advice, restoring the
non-runnable remedies.

The metric is `chain_record_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "create-record.py"
QR_SCRIPT = ROOT / "scripts" / "create-qr-record.py"
sys.path.insert(0, str(ROOT / "hooks" / "engine"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import guard as guard_mod  # noqa: E402
from modules import story_quality as sq_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "chain_record_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a missing-IR gate denial names one anchored create-record draft command, drops the bare skill advice, writes nothing and leaves the caller cwd empty",
    "running that printed IR draft command from another cwd creates an attested IR record and turns the gate allow",
    "a missing-SP gate denial names the cited SP id and an anchored create-record draft command whose execution from another cwd clears the denial",
    "a missing-PR deploy denial names an anchored create-record draft command declaring the stories and its execution from another cwd turns the deploy gate allow",
    "the story-quality missing-SP issue names an anchored create-record draft command carrying the cited SP id and its execution from another cwd creates that SP record",
    "both story-quality missing-IR issues name anchored create-record draft commands (the referenced IR id and the next free IR) whose execution creates the IR records",
    "a relative project root with spaces resolves into quoted commands on both surfaces and both printed commands run from another spaced cwd",
    "allowed gates stay command-free, missing-QR remedies stay anchored and rooted, repeated denials are byte-identical, no legacy advice remains, and the caller cwd stays empty",
)

LEGACY = (
    "Run check-implementation-readiness",
    "Run sprint-planning",
    "Create PR record before deploying",
    "Create IR record before sprint planning",
    "Create IR record first",
    "Stories cannot be planned without IR",
)

STORY = (
    "# Story: {key} — demo\n\n"
    "- **Status:** done\n"
    "- **Rigor Tier:** 3\n"
    "{extra}"
)
QR = (
    "# Quality Record: {rid}\n\n"
    "- **Status:** APPROVED\n\n"
    "| Story | {story} |\n"
)
IR = (
    "# Implementation Readiness: {rid} — fixture\n\n"
    "- **Status:** READY\n"
)


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _install_control(broken: bool) -> None:
    if broken:
        utils_mod.ir_draft_cmd = (
            lambda root, stories, rid="": "Run check-implementation-readiness to create IR record.")
        utils_mod.sp_draft_cmd = (
            lambda root, sp_id, stories, rid="": "Run sprint-planning to create SP record.")
        utils_mod.pr_draft_cmd = (
            lambda root, stories, rid="": "Create PR record before deploying.")


def _write(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _project(root: pathlib.Path, *, story="S-001", sprint="", tier=3,
             qr=False, ir=False, sp=None, pr=False) -> pathlib.Path:
    project = root / "project"
    extra = ""
    if sprint:
        extra += f"- **Sprint:** {sprint}\n"
    _write(project / "docs" / "development" / "stories" / f"{story}.md",
           STORY.format(key=story, extra=extra).replace(
               "- **Rigor Tier:** 3", f"- **Rigor Tier:** {tier}"))
    if qr:
        _write(project / "docs" / "quality" / "QR-001.md",
               QR.format(rid="QR-001", story=story))
    if ir:
        _write(project / "docs" / "development" / "IR-001.md",
               IR.format(rid="IR-001"))
    if sp:
        _write(project / "docs" / "development" / f"{sp['id']}.md", sp["text"])
    if pr:
        _write(project / "docs" / "development" / "PR-001.md",
               "# Production Readiness: PR-001 — fixture\n\n"
               f"- **Status:** ready\n- **Stories:** {story}\n")
    return project


def _cwd_of(root: pathlib.Path, name="elsewhere") -> pathlib.Path:
    path = root / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _commands(text: str) -> list[str]:
    return re.findall(r"`(python3 [^`\n]*create-record\.py [^`\n]*)`", text or "")


def _anchored(command: str, root: pathlib.Path, kind: str) -> bool:
    root_q = shlex.quote(str(root.resolve()))
    return (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and f"--kind {kind} " in command
            and command.endswith("--project-root " + root_q))


def _legacy_absent(text: str) -> bool:
    return not any(phrase in (text or "") for phrase in LEGACY)


def _run(command: str, cwd: pathlib.Path) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _has_attested(directory: pathlib.Path, pattern: str, heading: str) -> bool:
    for path in directory.glob(pattern):
        text = path.read_text(encoding="utf-8")
        if heading in text and "metodoloji.record/v1" in text:
            return True
    return False


def _probe_ir_denial_command(root):
    project = _project(root)
    cwd = _cwd_of(root)
    res = guard_mod._check_gate_records(str(project), "git commit blocked")
    reason = res.get("reason", "")
    commands = _commands(reason)
    ok = (res.get("decision") == "deny"
          and len(commands) == 1
          and _anchored(commands[0], project, "ir")
          and "Implementation Readiness" in reason
          and "S-001" in reason
          and "Create IR with:" in reason
          and _legacy_absent(reason)
          and not list((project / "docs" / "development").glob("IR-*.md"))
          and not list(cwd.iterdir()))
    return ok, f"res={res!r} commands={commands!r} cwd={list(cwd.iterdir())}"


def _probe_ir_command_runs(root):
    project = _project(root, qr=True)
    cwd = _cwd_of(root)
    first = guard_mod._check_gate_records(str(project), "git commit blocked")
    command = next(iter(_commands(first.get("reason", ""))), "")
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    after = guard_mod._check_gate_records(str(project), "git commit blocked")
    ok = (first.get("decision") == "deny" and command and result["rc"] == 0
          and "created " in result["out"]
          and _has_attested(project / "docs" / "development", "IR-*.md",
                         "# Implementation Readiness: IR-001")
          and after.get("decision") == "allow"
          and not list(cwd.iterdir()))
    return ok, f"first={first!r} command={command!r} run={result!r} after={after!r}"


def _probe_sp_command_runs(root):
    project = _project(root, sprint="SP-002", qr=True, ir=True)
    cwd = _cwd_of(root)
    first = guard_mod._check_gate_records(str(project), "git commit blocked")
    reason = first.get("reason", "")
    commands = _commands(reason)
    command = commands[0] if commands else ""
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    sp = project / "docs" / "development" / "SP-002.md"
    after = guard_mod._check_gate_records(str(project), "git commit blocked")
    ok = (first.get("decision") == "deny" and len(commands) == 1
          and _anchored(command, project, "sp")
          and "--id SP-002" in command
          and "Stories=S-001" in command
          and "Sprint Planning" in reason
          and _legacy_absent(reason)
          and result["rc"] == 0 and sp.is_file()
          and "# Sprint: SP-002" in sp.read_text(encoding="utf-8")
          and "S-001" in sp.read_text(encoding="utf-8")
          and after.get("decision") == "allow"
          and not list(cwd.iterdir()))
    return ok, (f"reason={reason!r} command={command!r} run={result!r} "
                f"after={after!r}")


def _probe_pr_command_runs(root):
    project = _project(root, qr=True, ir=True)
    cwd = _cwd_of(root)
    first = guard_mod._check_gate_records(
        str(project), "Deploy blocked", include_pr=True)
    reason = first.get("reason", "")
    commands = _commands(reason)
    command = commands[0] if commands else ""
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    pr = project / "docs" / "development" / "PR-001.md"
    after = guard_mod._check_gate_records(
        str(project), "Deploy blocked", include_pr=True)
    ok = (first.get("decision") == "deny" and len(commands) == 1
          and _anchored(command, project, "pr")
          and "Stories=S-001" in command
          and "Production Readiness" in reason
          and _legacy_absent(reason)
          and result["rc"] == 0 and pr.is_file()
          and "- **Stories:** S-001" in pr.read_text(encoding="utf-8")
          and after.get("decision") == "allow"
          and not list(cwd.iterdir()))
    return ok, (f"reason={reason!r} command={command!r} run={result!r} "
                f"after={after!r}")


def _probe_story_quality_sp_issue(root):
    project = _project(root, sprint="SP-003")
    cwd = _cwd_of(root)
    content = (project / "docs" / "development" / "stories" /
               "S-001.md").read_text(encoding="utf-8")
    ok_before, reason = sq_mod._validate_methodology_chain(
        content, "docs/development/stories/S-001.md", str(project))
    commands = _commands(reason)
    sp_command = next((c for c in commands if "--kind sp" in c), "")
    result = _run(sp_command, cwd) if sp_command else {"rc": -1, "out": "", "err": ""}
    sp = project / "docs" / "development" / "SP-003.md"
    after_ok, after_reason = sq_mod._validate_methodology_chain(
        content, "docs/development/stories/S-001.md", str(project))
    ok = (ok_before is False
          and "no SP record found for S-001" in reason
          and sp_command and _anchored(sp_command, project, "sp")
          and "--id SP-003" in sp_command
          and "Stories=S-001" in sp_command
          and _legacy_absent(reason)
          and result["rc"] == 0 and sp.is_file()
          and "S-001" in sp.read_text(encoding="utf-8")
          and "no SP record found" not in after_reason
          and after_ok is False
          and not list(cwd.iterdir()))
    return ok, (f"ok_before={ok_before} reason={reason!r} command={sp_command!r} "
                f"run={result!r} after_reason={after_reason!r}")


def _probe_story_quality_ir_issues(root):
    # A: SP cites an IR id that does not exist.
    project_a = _project(
        root / "a", sprint="SP-003",
        sp={"id": "SP-003", "text": (
            "# Sprint: SP-003 — fixture\n\n- **Status:** planned\n"
            "- **Readiness input:** IR-007\n- **Sprint goal:** x\n"
            "- **Stories:** S-001\n")})
    cwd_a = _cwd_of(root / "a")
    content_a = (project_a / "docs" / "development" / "stories" /
                 "S-001.md").read_text(encoding="utf-8")
    ok_a, reason_a = sq_mod._validate_methodology_chain(
        content_a, "docs/development/stories/S-001.md", str(project_a))
    commands_a = _commands(reason_a)
    cmd_a = next((c for c in commands_a if "--kind ir" in c), "")
    result_a = _run(cmd_a, cwd_a) if cmd_a else {"rc": -1, "out": "", "err": ""}
    ir_a = project_a / "docs" / "development" / "IR-007.md"
    after_ok_a, after_reason_a = sq_mod._validate_methodology_chain(
        content_a, "docs/development/stories/S-001.md", str(project_a))

    # B: SP exists without any IR reference.
    project_b = _project(
        root / "b", story="S-002", sprint="SP-004",
        sp={"id": "SP-004", "text": (
            "# Sprint: SP-004 — fixture\n\n- **Status:** planned\n"
            "- **Sprint goal:** x\n- **Stories:** S-002\n")})
    cwd_b = _cwd_of(root / "b")
    content_b = (project_b / "docs" / "development" / "stories" /
                 "S-002.md").read_text(encoding="utf-8")
    ok_b, reason_b = sq_mod._validate_methodology_chain(
        content_b, "docs/development/stories/S-002.md", str(project_b))
    commands_b = _commands(reason_b)
    cmd_b = next((c for c in commands_b if "--kind ir" in c), "")
    result_b = _run(cmd_b, cwd_b) if cmd_b else {"rc": -1, "out": "", "err": ""}
    ir_b = list((project_b / "docs" / "development").glob("IR-*.md"))
    ok = (ok_a is False and ok_b is False
          and "IR record not found" in reason_a and cmd_a
          and _anchored(cmd_a, project_a, "ir")
          and "--id IR-007" in cmd_a and _legacy_absent(reason_a)
          and result_a["rc"] == 0 and ir_a.is_file()
          and "IR record not found" not in after_reason_a
          and after_ok_a is False
          and "does not reference any Implementation Readiness" in reason_b
          and cmd_b and _anchored(cmd_b, project_b, "ir")
          and "--id " not in cmd_b
          and "then add its IR id to SP SP-004" in reason_b
          and _legacy_absent(reason_b)
          and result_b["rc"] == 0 and len(ir_b) == 1
          and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir()))
    return ok, (f"A(ok={ok_a}, reason={reason_a!r}, cmd={cmd_a!r}, run={result_a!r}, "
                f"after={after_reason_a!r}) "
                f"B(ok={ok_b}, reason={reason_b!r}, cmd={cmd_b!r}, run={result_b!r}, "
                f"ir={[p.name for p in ir_b]!r})")


def _probe_relative_spaces(root):
    base = root / "my workspace"
    project = base / "project"
    project.mkdir(parents=True)
    _write(project / "docs" / "development" / "stories" / "S-001.md",
           STORY.format(key="S-001", extra="- **Sprint:** SP-009\n"))
    cwd = root / "other place"
    cwd.mkdir()
    rel_root = os.path.relpath(project, os.getcwd())
    res = guard_mod._check_gate_records(rel_root, "git commit blocked")
    reason = res.get("reason", "")
    commands = _commands(reason)
    ir_cmd = commands[0] if commands else ""
    result = _run(ir_cmd, cwd) if ir_cmd else {"rc": -1, "out": "", "err": ""}

    content = (project / "docs" / "development" / "stories" /
               "S-001.md").read_text(encoding="utf-8")
    ok_sq, reason_sq = sq_mod._validate_methodology_chain(
        content, "docs/development/stories/S-001.md", rel_root)
    sp_cmd = next((c for c in _commands(reason_sq) if "--kind sp" in c), "")
    result_sp = _run(sp_cmd, cwd) if sp_cmd else {"rc": -1, "out": "", "err": ""}
    ok = (res.get("decision") == "deny" and ir_cmd
          and _anchored(ir_cmd, project, "ir")
          and f"--project-root {rel_root}" not in ir_cmd
          and result["rc"] == 0
          and (project / "docs" / "development" / "IR-001.md").is_file()
          and ok_sq is False and sp_cmd
          and _anchored(sp_cmd, project, "sp")
          and f"--project-root {rel_root}" not in sp_cmd
          and "--id SP-009" in sp_cmd
          and result_sp["rc"] == 0
          and (project / "docs" / "development" / "SP-009.md").is_file()
          and not list(cwd.iterdir()))
    return ok, (f"reason={reason!r} ir_cmd={ir_cmd!r} run={result!r} "
                f"sp_cmd={sp_cmd!r} run_sp={result_sp!r}")


def _probe_invariants(root):
    empty = root / "empty"
    empty.mkdir()
    allowed = guard_mod._check_gate_records(str(empty), "git commit blocked")

    project = _project(root / "chain")
    cwd = _cwd_of(root / "chain")
    first = guard_mod._check_gate_records(str(project), "git commit blocked")
    second = guard_mod._check_gate_records(str(project), "git commit blocked")
    commands = _commands(first.get("reason", ""))
    repeated_ok = (first == second and len(commands) == 1
                   and _anchored(commands[0], project, "ir")
                   and _legacy_absent(first.get("reason", "")))

    qr_project = _project(root / "qr", ir=True)
    qr_res = guard_mod._check_gate_records(str(qr_project), "git commit blocked")
    qr_reason = qr_res.get("reason", "")
    qr_cmds = re.findall(r"python3 [^`;]*create-qr-record\.py [^`;]*", qr_reason)
    story_path = str(qr_project / "docs" / "development" / "stories" / "S-001.md")
    qr_ok = (qr_res.get("decision") == "deny" and len(qr_cmds) == 1
             and qr_cmds[0].startswith("python3 " + str(QR_SCRIPT) + " ")
             and story_path in qr_cmds[0]
             and f"--project-root {qr_project}" in qr_cmds[0]
             and not _commands(qr_reason)
             and _legacy_absent(qr_reason))
    ok = (allowed.get("decision") == "allow"
          and "reason" not in allowed
          and repeated_ok and qr_ok
          and not list(cwd.iterdir()))
    return ok, (f"allowed={allowed!r} repeated={repeated_ok} "
                f"qr={qr_res!r} qr_cmds={qr_cmds!r}")


PROBES = (
    _probe_ir_denial_command,
    _probe_ir_command_runs,
    _probe_sp_command_runs,
    _probe_pr_command_runs,
    _probe_story_quality_sp_issue,
    _probe_story_quality_ir_issues,
    _probe_relative_spaces,
    _probe_invariants,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control(_BROKEN)
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="chain-record-remedy-"))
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
    print(f"chain_record_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
