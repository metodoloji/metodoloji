#!/usr/bin/env python3
"""bench_gate_offer_remedy_root_anchoring — do gate and offer script remedies target the diagnosed project?

    python3 scripts/bench/bench_gate_offer_remedy_root_anchoring.py --samples docs/experiments/E-441/raw/samples.jsonl
    python3 scripts/bench/bench_gate_offer_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the missing-QR gate remedy is anchored, rooted, names the real absolute story and creates the QR from another cwd
  2. the story-quality missing-QR remedy is anchored, rooted, names the real absolute story and creates the QR from another cwd
  3. the story-quality missing-methodology remedy is anchored, rooted and creates the S record from another cwd
  4. the story-quality QR-coherence sync remedy is anchored, rooted and rewrites the diagnosed story from another cwd
  5. the chain-gate quality-review sync remedy is anchored, rooted and clears the pending table from another cwd
  6. the SessionStart workflow offer carries the anchor and --project-root and adopts the run in the diagnosed project from another cwd
  7. every collected gate and offer remedy command carries the plugin anchor and the exact diagnosed project root
  8. preserved invariant: deferred-work and board remedies stay anchored and rooted, and quiet offers emit no command

`--broken` makes plugin_project_cmd drop the --project-root token, restoring
the pre-fix cwd-targeting gate and offer commands.

The metric is `gate_offer_remedy_root_anchoring_accuracy`.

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
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks" / "engine"))
sys.path.insert(0, str(ROOT / "hooks" / "scripts"))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from modules import audit as audit_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import quality_gate  # noqa: E402
from modules import story_quality as sq_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "gate_offer_remedy_root_anchoring_accuracy == 1.0"
ANCHOR_DIR = str(ROOT)
PLUGIN_ANCHOR = str(ROOT / "hooks" / "scripts" / "blackboard.py")

PROBE_NAMES = (
    "the missing-QR gate remedy is anchored, rooted, names the real absolute story and creates the QR from another cwd",
    "the story-quality missing-QR remedy is anchored, rooted, names the real absolute story and creates the QR from another cwd",
    "the story-quality missing-methodology remedy is anchored, rooted and creates the S record from another cwd",
    "the story-quality QR-coherence sync remedy is anchored, rooted and rewrites the diagnosed story from another cwd",
    "the chain-gate quality-review sync remedy is anchored, rooted and clears the pending table from another cwd",
    "the SessionStart workflow offer carries the anchor and --project-root and adopts the run in the diagnosed project from another cwd",
    "every collected gate and offer remedy command carries the plugin anchor and the exact diagnosed project root",
    "preserved invariant: deferred-work and board remedies stay anchored and rooted, and quiet offers emit no command",
)

import hooks.engine.modules.utils as pkg_utils_mod  # noqa: E402

_BROKEN = False
_ORIG_PROJECT_CMD = utils_mod.plugin_project_cmd
_ORIG_SCRIPT_CMD = utils_mod.plugin_script_cmd
_ORIG_PKG_PROJECT_CMD = pkg_utils_mod.plugin_project_cmd


def _broken_project_cmd(script: str, project_root: str, *args: str) -> str:
    return _ORIG_SCRIPT_CMD(script, *args)


def _install_control():
    chosen = _broken_project_cmd if _BROKEN else _ORIG_PROJECT_CMD
    utils_mod.plugin_project_cmd = chosen
    pkg_utils_mod.plugin_project_cmd = (
        _broken_project_cmd if _BROKEN else _ORIG_PKG_PROJECT_CMD)


def _load_chain_gate():
    spec = importlib.util.spec_from_file_location(
        "bench_e441_chain_gate", ROOT / "hooks" / "scripts" / "chain-gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cg = _load_chain_gate()

STORY_DONE = """# Story: S-001 — demo

- **Status:** done
- **Rigor Tier:** 1

## Definition of Done

- [ ] DoD-001: check
"""

STORY_REVIEW = """# Story: S-002 — demo

- **Status:** review
- **Rigor Tier:** 2

## Acceptance Criteria
- [AC-001] Given a case When run Then it passes
"""

STORY_OFFER = """# Story: S-001 — demo

- **Status:** in-progress
- **Rigor Tier:** 1
"""

S_COHERENT = """# Methodology Record: S-900

| Field | Value |
|------|-------|
| Status | done |
| Experiment Refs | E-900 (APPROVED) |

## Quality Record (QR)

| DoD Item | Status | Evidence | Date |
|----------|--------|----------|------|
| DoD-001 | ⏳ pending | — | — |
### QR Summary
- **Total DoD Items**: 1
- **Passed**: 0
- **Failed**: 0
- **Pending**: 1
- **QR Record Path**: docs/quality/QR-900.md
"""

QR_APPROVED = """# Quality Record: QR-900

- **Status:** APPROVED

| Story | S-900 |

| DoD Item | Status | Evidence | Date |
|----------|-------|-------|-------|
| DoD-001 | ✅ passed | fixture | 2026-09-19 |
"""


def _commands(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    return {"rc": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip()}


def _elsewhere(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _mk(root, rel: str, text: str) -> pathlib.Path:
    target = pathlib.Path(root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _shape_ok(command: str, root, script_rel: str) -> bool:
    return (command.startswith("python3 " + str(ROOT / script_rel) + " ")
            and f"--project-root {root}" in command)


def _probe_guard_qr(root):
    story = _mk(root, "docs/development/stories/S-001.md", STORY_DONE)
    command = guard_mod._qr_remedy(str(root), ["S-001"])
    cwd = _elsewhere(root)
    proc = _run(command, cwd)
    qr = pathlib.Path(root) / "docs" / "quality" / "QR-001.md"
    ok = (_shape_ok(command, root, "scripts/create-qr-record.py")
          and str(story) in command
          and proc["rc"] == 0 and qr.is_file()
          and not list(cwd.iterdir()))
    return ok, f"command={command!r} proc={proc} qr={qr.is_file()} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_story_quality_qr(root):
    _mk(root, "docs/development/stories/S-001.md", STORY_DONE)
    (pathlib.Path(root) / "docs" / "quality").mkdir(parents=True)
    ok_chain, reason = sq_mod._validate_methodology_chain(
        STORY_DONE, "docs/development/stories/S-001.md", str(root))
    command = reason.split("Run: ", 1)[1].strip() if "Run: " in reason else ""
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    qr = pathlib.Path(root) / "docs" / "quality" / "QR-001.md"
    ok = (ok_chain is False
          and _shape_ok(command, root, "scripts/create-qr-record.py")
          and str(pathlib.Path(root) / "docs/development/stories/S-001.md") in command
          and proc["rc"] == 0 and qr.is_file()
          and not list(cwd.iterdir()))
    return ok, f"reason={reason!r} proc={proc} qr={qr.is_file()} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_story_quality_methodology(root):
    _mk(root, "docs/development/stories/S-002.md", STORY_REVIEW)
    ok_chain, reason = sq_mod._validate_methodology_chain(
        STORY_REVIEW, "docs/development/stories/S-002.md", str(root))
    command = reason.split("Run: ", 1)[1].strip() if "Run: " in reason else ""
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    created = sorted(p.name for p in
                     (pathlib.Path(root) / "docs/development/stories").glob("S-*.md")
                     if p.name != "S-002.md")
    ok = (ok_chain is False
          and _shape_ok(command, root, "scripts/create-methodology-record.py")
          and str(pathlib.Path(root) / "docs/development/stories/S-002.md") in command
          and proc["rc"] == 0 and bool(created)
          and not list(cwd.iterdir()))
    return ok, f"reason={reason!r} proc={proc} created={created} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_story_quality_sync(root):
    story = _mk(root, "docs/development/stories/S-900.md", S_COHERENT)
    _mk(root, "docs/quality/QR-900.md", QR_APPROVED)
    res = sq_mod._check_qr_table_coherence(str(root), "blocked")
    command = res.get("reason", "").split("Run: ", 1)[1].strip()
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    after = sq_mod._check_qr_table_coherence(str(root), "blocked")
    text = story.read_text(encoding="utf-8")
    ok = (res.get("decision") == "deny"
          and _shape_ok(command, root, "scripts/sync-story-qr.py")
          and proc["rc"] == 0
          and "| DoD-001 | ✅ passed" in text
          and after.get("decision") == "allow"
          and not list(cwd.iterdir()))
    return ok, f"res={res} proc={proc} after={after} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_chain_gate_sync(root):
    _mk(root, "docs/development/stories/S-900.md", S_COHERENT)
    _mk(root, "docs/quality/QR-900.md", QR_APPROVED)
    cg._SLUG = "S-900"
    cwd = _elsewhere(root)
    out1 = io.StringIO()
    with contextlib.redirect_stdout(out1):
        rc1 = cg._gate_qr(pathlib.Path(root))
    commands = _commands(out1.getvalue())
    command = commands[0] if len(commands) == 1 else ""
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    out2 = io.StringIO()
    with contextlib.redirect_stdout(out2):
        rc2 = cg._gate_qr(pathlib.Path(root))
    ok = (rc1 == 1 and _shape_ok(command, root, "scripts/sync-story-qr.py")
          and proc["rc"] == 0 and rc2 == 0
          and "coherent" in out2.getvalue()
          and not list(cwd.iterdir()))
    return ok, f"out1={out1.getvalue()!r} commands={commands} proc={proc} out2={out2.getvalue()!r}"


def _probe_workflow_offer(root):
    _mk(root, "docs/development/stories/S-001.md", STORY_OFFER)
    offer = audit_mod._workflow_offer(str(root))
    commands = _commands(offer)
    command = commands[0] if len(commands) == 1 else ""
    cwd = _elsewhere(root)
    proc = _run(command, cwd) if command else {"rc": -1, "stdout": "", "stderr": ""}
    states = list((pathlib.Path(root) / ".metodoloji" / "workflow").glob("*.state.json"))
    second = audit_mod._workflow_offer(str(root))
    ok = (len(commands) == 1
          and _shape_ok(command, root, "hooks/scripts/workflow.py")
          and "adopt --story S-1" in command
          and proc["rc"] == 0 and bool(states)
          and second == ""
          and not (cwd / ".metodoloji").exists())
    return ok, f"offer={offer!r} second={second!r} proc={proc} states={[p.name for p in states]} cwd={sorted(p.name for p in cwd.iterdir())}"


def _collect_commands(root) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    cases = []

    def case(name: str, fn):
        sub = pathlib.Path(root) / name
        sub.mkdir(parents=True)
        cases.append((name, sub, fn(sub)))

    case("guard_qr", lambda r: (
        _mk(r, "docs/development/stories/S-001.md", STORY_DONE),
        guard_mod._qr_remedy(str(r), ["S-001"]))[1])
    def _sq_qr(r):
        _mk(r, "docs/development/stories/S-001.md", STORY_DONE)
        (r / "docs" / "quality").mkdir(parents=True)
        return sq_mod._validate_methodology_chain(
            STORY_DONE, "docs/development/stories/S-001.md", str(r))[1]
    case("sq_qr", _sq_qr)
    def _sq_s(r):
        _mk(r, "docs/development/stories/S-002.md", STORY_REVIEW)
        return sq_mod._validate_methodology_chain(
            STORY_REVIEW, "docs/development/stories/S-002.md", str(r))[1]
    case("sq_s", _sq_s)
    def _sq_sync(r):
        _mk(r, "docs/development/stories/S-900.md", S_COHERENT)
        _mk(r, "docs/quality/QR-900.md", QR_APPROVED)
        return sq_mod._check_qr_table_coherence(str(r), "blocked").get("reason", "")
    case("sq_sync", _sq_sync)
    def _cg_sync(r):
        _mk(r, "docs/development/stories/S-900.md", S_COHERENT)
        _mk(r, "docs/quality/QR-900.md", QR_APPROVED)
        cg._SLUG = "S-900"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cg._gate_qr(r)
        return buf.getvalue()
    case("cg_sync", _cg_sync)
    def _offer(r):
        _mk(r, "docs/development/stories/S-001.md", STORY_OFFER)
        return audit_mod._workflow_offer(str(r))
    case("offer", _offer)

    for name, sub, text in cases:
        cmds = _commands(text)
        if name == "guard_qr":
            cmds = [c for c in text.split("; ") if c.strip()]
        elif name == "sq_qr" or name == "sq_s":
            if "Run: " in text:
                cmds = [text.split("Run: ", 1)[1].strip()]
        elif name == "sq_sync":
            if "Run: " in text:
                cmds = [text.split("Run: ", 1)[1].strip()]
        for cmd in cmds:
            found.append((name, cmd))
    return found


def _probe_all_commands_root(root):
    collected = _collect_commands(root)
    names = {name for name, _ in collected}
    bad = []
    for name, cmd in collected:
        sub = pathlib.Path(root) / name
        if ROOT.as_posix() in cmd and f"--project-root {sub}" in cmd:
            continue
        bad.append((name, cmd))
    ok = (len(names) == 6 and len(collected) >= 6 and not bad
          and all(not cmd.startswith("python3 scripts/") for _, cmd in collected))
    return ok, f"names={sorted(names)} count={len(collected)} bad={bad}"


def _probe_preserved(root):
    legacy = pathlib.Path(root) / "legacy"
    ledger = legacy / "docs/development/native/deferred-work.md"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("# Deferred Work\n\n## Deferred from: code review\n\n- item\n",
                      encoding="utf-8")
    dw_warning = quality_gate.deferred_work_warning(str(legacy))
    board_cmd = utils_mod.plugin_board_cmd(str(legacy), "read")
    quiet = pathlib.Path(root) / "quiet"
    _mk(quiet, "docs/development/stories/S-001.md",
        "# Story: S-001 — demo\n\n- **Status:** done\n- **Rigor Tier:** 1\n")
    offer = audit_mod._workflow_offer(str(quiet))
    ok = (str(ROOT / "skills/code-review/scripts/deferred-work.py") in dw_warning
          and f"--project-root {legacy}" in dw_warning
          and "{metodoloji-root}" not in dw_warning
          and board_cmd.startswith("python3 " + PLUGIN_ANCHOR + " ")
          and f"--project-root {legacy}" in board_cmd
          and offer == "")
    return ok, f"dw={dw_warning!r} board={board_cmd!r} offer={offer!r}"


PROBES = (
    _probe_guard_qr,
    _probe_story_quality_qr,
    _probe_story_quality_methodology,
    _probe_story_quality_sync,
    _probe_chain_gate_sync,
    _probe_workflow_offer,
    _probe_all_commands_root,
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
            root = pathlib.Path(tempfile.mkdtemp(prefix="gate-offer-"))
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
        pkg_utils_mod.plugin_project_cmd = _ORIG_PKG_PROJECT_CMD
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"gate_offer_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
