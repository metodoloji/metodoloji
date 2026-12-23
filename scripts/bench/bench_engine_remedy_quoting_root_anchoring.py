#!/usr/bin/env python3
"""bench_engine_remedy_quoting_root_anchoring — do engine remedy commands survive spaced roots?

    python3 scripts/bench/bench_engine_remedy_quoting_root_anchoring.py --samples docs/experiments/E-470/raw/samples.jsonl
    python3 scripts/bench/bench_engine_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. plugin_script_cmd and plugin_project_cmd quote a spaced/apostrophe plugin path and project root so shlex.split recovers exact arguments, keep operator placeholders readable, and leave no unquoted path tokens
  2. plugin_board_cmd on a spaced/apostrophe project produces a quoted command that executes from another spaced cwd and writes to the diagnosed board with an empty caller cwd
  3. a guard denial for a spaced/apostrophe project embeds parseable run and amend commands carrying the exact quoted project root, project record path, and readable `<cmd>` / `<why>` placeholders, with no legacy raw-root wording
  4. amend_plan_command on a spaced/apostrophe project names a quoted plan record and a new target file; executing it with a spaced reason from another spaced cwd appends the target and leaves cwd empty
  5. ir_draft_cmd with a spaced/apostrophe project and spaced plugin root quotes script and values exactly once; executing the command from another spaced cwd creates the IR record in the diagnosed project
  6. guard._qr_remedy on a spaced/apostrophe project quotes the story path and project root so shlex.split recovers exact arguments and no legacy unquoted story path appears
  7. quality_gate._deferred_migrate_cmd and guard._plugin_script_cmd quote spaced project roots and scripts through the shared owner, with exact parsed tokens
  8. every caller cwd stays empty, repeated helper outputs are byte-identical, and plugin_script_cmd's source quotes through shlex.quote rather than raw joining

`--broken` restores the pre-fix unquoted plugin_script_cmd: raw path joins
with no argument quoting, so spaced roots split or break shell parsing.

The metric is `engine_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib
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
ENGINE = ROOT / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
from modules import config as config_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import quality_gate as qg_mod  # noqa: E402
from modules import utils as utils_mod  # noqa: E402

THRESHOLD = "engine_remedy_quoting_root_anchoring_accuracy == 1.0"
BLACKBOARD = ROOT / "hooks" / "scripts" / "blackboard.py"

PROBE_NAMES = (
    "plugin_script_cmd and plugin_project_cmd quote a spaced/apostrophe plugin path and project root so shlex.split recovers exact arguments, keep operator placeholders readable, and leave no unquoted path tokens",
    "plugin_board_cmd on a spaced/apostrophe project produces a quoted command that executes from another spaced cwd and writes to the diagnosed board with an empty caller cwd",
    "a guard denial for a spaced/apostrophe project embeds parseable run and amend commands carrying the exact quoted project root, project record path, and readable <cmd> / <why> placeholders, with no legacy raw-root wording",
    "amend_plan_command on a spaced/apostrophe project names a quoted plan record and a new target file; executing it with a spaced reason from another spaced cwd appends the target and leaves cwd empty",
    "ir_draft_cmd with a spaced/apostrophe project and spaced plugin root quotes script and values exactly once; executing the command from another spaced cwd creates the IR record in the diagnosed project",
    "guard._qr_remedy on a spaced/apostrophe project quotes the story path and project root so shlex.split recovers exact arguments and no legacy unquoted story path appears",
    "quality_gate._deferred_migrate_cmd and guard._plugin_script_cmd quote spaced project roots and scripts through the shared owner, with exact parsed tokens",
    "every caller cwd stays empty, repeated helper outputs are byte-identical, and plugin_script_cmd's source quotes through shlex.quote rather than raw joining",
)

PLAN_RECORD = """## Experiment: E-010 — plan
- **Status:** planned
- **Theory:** t
- **Hypothesis:** H-010: "x"
- **Measurement Metrics:** x
- **Experiment Design:** d
- **Code Scope:** none

## Implementation Plan (GRP)

- **Planned Files:** src/a.py
- **Amendments:** none
"""

_BROKEN = False
_ORIG_SCRIPT_CMD = utils_mod.plugin_script_cmd
_ORIG_PROJECT_ROOT = getattr(config_mod, "_METHODOLOGY_ROOT", None)


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _old_script_cmd(script: str, *args: str) -> str:
    return "python3 " + " ".join([str(config_mod._METHODOLOGY_ROOT / script),
                                  *args])


def _install_control(broken: bool) -> None:
    if broken:
        utils_mod.plugin_script_cmd = _old_script_cmd
    else:
        utils_mod.plugin_script_cmd = _ORIG_SCRIPT_CMD


def _cwd(root: pathlib.Path, name: str = "other place") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_args(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _probe_helpers_quote(root):
    fake_plugin = root / "it's my plugin"
    project = root / "it's my project"
    project.mkdir()
    config_mod._METHODOLOGY_ROOT = fake_plugin
    try:
        plain = utils_mod.plugin_script_cmd("scripts/x.py", "--run", "<cmd>",
                                            "--channel", "handoff.<skill>")
        rooted = utils_mod.plugin_project_cmd(
            "scripts/create-qr-record.py", str(project),
            "--story", str(project / "story file.md"))
        utils_mod.plugin_board_cmd(str(project), "read")
    finally:
        if _ORIG_PROJECT_ROOT is not None:
            config_mod._METHODOLOGY_ROOT = _ORIG_PROJECT_ROOT
    plain_tokens = _tokens(plain)
    rooted_tokens = _tokens(rooted)
    ok = (plain_tokens == ["python3", str(fake_plugin / "scripts" / "x.py"),
                           "--run", "<cmd>", "--channel", "handoff.<skill>"]
          and "--run <cmd>" in plain
          and "--channel handoff.<skill>" in plain
          and rooted_tokens == [
              "python3", str(fake_plugin / "scripts" / "create-qr-record.py"),
              "--story", str(project / "story file.md"),
              "--project-root", str(project)]
          and f"--project-root {project}" not in rooted
          and str(project) not in plain_tokens)
    return ok, f"plain={plain!r} rooted={rooted!r}"


def _probe_board_cmd_runs(root):
    project = root / "board it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    project_cmd = utils_mod.plugin_board_cmd(
        str(project), "write", "--key", "k", "--value", "v", "--type", "state")
    tokens = _tokens(project_cmd)
    ok_tokens = (tokens == [
        "python3", str(BLACKBOARD), "write", "--key", "k", "--value", "v",
        "--type", "state", "--project-root", str(project)])
    proc = _run_args(tokens, run_cwd) if ok_tokens else None
    ok = (ok_tokens
          and proc is not None and proc.returncode == 0
          and json.loads(proc.stdout).get("ok") is True
          and json.loads(proc.stdout).get("root") == str(project)
          and (project / ".metodoloji").is_dir()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={project_cmd!r} rc={getattr(proc, 'returncode', None)}"


def _probe_guard_denial(root):
    project = root / "guard it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    old_env = dict(os.environ)
    old_gate = config_mod._hook_gate_value
    try:
        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        config_mod._hook_gate_value = lambda key: "hard"
        res = guard_mod.guard({"tool_name": "file_editor",
                               "tool_input": {"path": "src/app.py",
                                              "content": "x = 1"}})
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        config_mod._hook_gate_value = old_gate
    reason = res.get("reason", "")
    run_cmd = ""
    amend_cmd = ""
    if "get approval with " in reason and " Plan path (E-065):" in reason:
        run_cmd = reason.split("get approval with ", 1)[1].split(
            " Plan path (E-065):", 1)[0].strip()
    if "without re-measuring: " in reason:
        amend_cmd = reason.split("without re-measuring: ", 1)[1].split(
            ".\nA decided record", 1)[0]
        amend_cmd = amend_cmd.split(". A decided record", 1)[0].strip()
    record = str(project / "docs" / "experiments" / "E-XXX.md")
    run_tokens = _tokens(run_cmd)
    amend_tokens = _tokens(amend_cmd)
    ok = (res.get("decision") == "deny"
          and run_tokens[:2] == [
              "python3",
              str(ROOT / "skills" / "research-experiment" / "scripts"
                  / "run_experiment.py")]
          and run_tokens[run_tokens.index("--record") + 1] == record
          and run_tokens[run_tokens.index("--run") + 1] == "<cmd>"
          and run_tokens[run_tokens.index("--project-root") + 1] == str(project)
          and amend_tokens[:2] == run_tokens[:2]
          and amend_tokens[amend_tokens.index("--amend-plan") + 1] == record
          and amend_tokens[amend_tokens.index("--files") + 1] == "src/app.py"
          and amend_tokens[amend_tokens.index("--reason") + 1] == "<why>"
          and amend_tokens[amend_tokens.index("--project-root") + 1]
          == str(project)
          and f"--project-root {project}" not in reason
          and f"--record {record}" not in reason
          and not list(cwd.iterdir()))
    return ok, f"run={run_cmd!r} amend={amend_cmd!r}"


def _probe_amend_plan_runs(root):
    project = root / "amend it's project"
    rec = project / "docs" / "experiments" / "E-010.md"
    rec.parent.mkdir(parents=True)
    rec.write_text(PLAN_RECORD, encoding="utf-8")
    (project / "src").mkdir()
    (project / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    command = utils_mod.amend_plan_command(str(project), "src/b.py")
    tokens = _tokens(command)
    ok_shape = (tokens != []
                and tokens[0] == "python3"
                and tokens[tokens.index("--amend-plan") + 1] == str(rec)
                and tokens[tokens.index("--files") + 1] == "src/b.py"
                and tokens[tokens.index("--reason") + 1] == "<why>"
                and tokens[tokens.index("--project-root") + 1] == str(project))
    actual = command.replace("<why>", "needed because spaced")
    proc = _run_args(_tokens(actual), run_cwd) if ok_shape else None
    ok = (ok_shape and proc is not None and proc.returncode == 0
          and "src/b.py" in rec.read_text(encoding="utf-8")
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} rc={getattr(proc, 'returncode', None)} "
                f"out={getattr(proc, 'stdout', '')!r}")


def _probe_draft_cmd_runs(root):
    project = root / "draft it's project"
    project.mkdir()
    subprocess.run(
        [sys.executable, str(ROOT / "hooks" / "scripts" / "skeleton.py"),
         "--install", "--project-root", str(project)],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=_env())
    fake_plugin = root / "it's my plugin"
    config_mod._METHODOLOGY_ROOT = fake_plugin
    try:
        command = utils_mod.ir_draft_cmd(str(project), ["S-001"])
    finally:
        if _ORIG_PROJECT_ROOT is not None:
            config_mod._METHODOLOGY_ROOT = _ORIG_PROJECT_ROOT
    tokens = _tokens(command)
    script = str(fake_plugin / "scripts" / "create-record.py")
    ok_tokens = (tokens[:2] == ["python3", script]
                 and tokens[tokens.index("--kind") + 1] == "ir"
                 and tokens[tokens.index("--title") + 1]
                 == "Implementation readiness for S-001"
                 and tokens[tokens.index("--project-root") + 1]
                 == str(project.resolve())
                 and "''" not in command and '""' not in command)
    real_cmd = utils_mod.ir_draft_cmd(str(project), ["S-001"])
    real_tokens = _tokens(real_cmd)
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    proc = _run_args(real_tokens, run_cwd) if real_tokens else None
    created = list((project / "docs" / "development").glob("IR-*.md"))
    ok = (ok_tokens and proc is not None and proc.returncode == 0
          and len(created) == 1
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"command={command!r} real={real_cmd!r} "
                f"rc={getattr(proc, 'returncode', None)} created={len(created)}")


def _probe_qr_remedy(root):
    project = root / "qr it's project"
    project.mkdir()
    remedy = guard_mod._qr_remedy(str(project), ["S-001"])
    tokens = _tokens(remedy)
    story = str(project / "docs" / "development" / "stories" / "S-001.md")
    ok = (tokens == [
        "python3", str(ROOT / "scripts" / "create-qr-record.py"),
        "--story", story, "--project-root", str(project)]
          and f"--story {story}" not in remedy
          and f"--project-root {project}" not in remedy)
    return ok, f"remedy={remedy!r} tokens={tokens!r}"


def _probe_shared_consumers(root):
    project = root / "consumers it's project"
    project.mkdir()
    migrate = qg_mod._deferred_migrate_cmd(str(project))
    migrate_tokens = _tokens(migrate)
    scoped = guard_mod._plugin_script_cmd(
        "hooks/scripts/workflow.py", "adopt", "--story", "S-001")
    scoped_tokens = _tokens(scoped)
    ok = (migrate_tokens == [
        "python3", str(ROOT / "skills" / "code-review" / "scripts"
                        / "deferred-work.py"),
        "--migrate", "--write", "--project-root", str(project)]
          and scoped_tokens == [
              "python3", str(ROOT / "hooks" / "scripts" / "workflow.py"),
              "adopt", "--story", "S-001"]
          and f"--project-root {project}" not in migrate)
    return ok, f"migrate={migrate!r} scoped={scoped!r}"


def _probe_determinism_source(root):
    project = root / "determinism it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    first = utils_mod.plugin_board_cmd(str(project), "read")
    second = utils_mod.plugin_board_cmd(str(project), "read")
    source = (ROOT / "hooks" / "engine" / "modules" / "utils.py").read_text(
        encoding="utf-8")
    body = source.split("def plugin_script_cmd", 1)[1].split("\ndef ", 1)[0]
    legacy_join = '" ".join([str(_METHODOLOGY_ROOT / script), *args])'
    ok = (first == second and "shlex.quote" in body
          and legacy_join not in body
          and not list(cwd.iterdir()))
    return ok, f"first={first!r} equal={first == second}"


PROBES = (
    _probe_helpers_quote,
    _probe_board_cmd_runs,
    _probe_guard_denial,
    _probe_amend_plan_runs,
    _probe_draft_cmd_runs,
    _probe_qr_remedy,
    _probe_shared_consumers,
    _probe_determinism_source,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        _install_control(_BROKEN)
        root = pathlib.Path(tempfile.mkdtemp(prefix="engine-remedy-quote-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            _install_control(False)
            if _ORIG_PROJECT_ROOT is not None:
                config_mod._METHODOLOGY_ROOT = _ORIG_PROJECT_ROOT
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"engine_remedy_quoting_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
