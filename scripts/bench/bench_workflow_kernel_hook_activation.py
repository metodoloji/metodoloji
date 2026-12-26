#!/usr/bin/env python3
"""bench_workflow_kernel_hook_activation — do PostToolUse hooks activate workflow runs deterministically?

    python3 scripts/bench/bench_workflow_kernel_hook_activation.py --samples docs/experiments/E-531/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_hook_activation.py --broken   # rule-7 control

Probes:
  1. a Claude Write of an active run's declared artifact file auto-advances the run, appends an audit line with the advance warning, emits additionalContext and systemMessage, and leaves the caller cwd empty
  2. OpenHands terminal and Claude/OpenCode shell writes to root-relative, payload-cwd-relative and absolute artifact targets auto-advance the owning run and append the audit trail
  3. OpenCode patchText, multi-path writes whose first path is unrelated, glob artifact patterns and replacement-only file_editor edits all log and auto-advance the matching run
  4. unrelated source writes, artifact writes missing the predicate tokens and read-only artifact views do not advance or announce; a satisfying artifact write afterwards advances
  5. blocked, completed, command-evidence and off-mode runs never auto-advance while an active artifact run in the same pass does
  6. a successful workflow.py adopt mutation is audited and announced, while read-only workflow verbs (status/next/list/history/validate) stay silent and unlogged
  7. record writes auto-adopt through single and multi-path payloads, and repeat artifact audits across two roots are byte-identical per transition and isolated per root
  8. the plugin under test keeps the artifact-target/write-payload/adopt mutation source invariants, and corrupt sibling state or a non-string cwd never wedges audit (a valid run still advances)

`--broken` copies the plugin and restores the pre-fix behavior: is_reconcile_target
never matches artifacts, patchText/replacement are missing from the write payload
keys, and adopt is missing from the workflow mutation regex.

The metric is `workflow_kernel_hook_activation_accuracy`.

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

_BROKEN = False

_BROKEN_ARTIFACT_RETURN = "        return matches_artifact_target(project_root, targets, cwd=cwd)"
_BROKEN_WRITE_KEYS = '"insert_line", "edits", "diff", "patch", "patchText", "replacement",'
_BROKEN_WRITE_KEYS_OLD = '"insert_line", "edits", "diff", "patch",'
_BROKEN_WORKFLOW_VERB = "(?:complete|block|resume|flag|create|adopt)"
_BROKEN_WORKFLOW_VERB_OLD = "(?:complete|block|resume|flag|create)"


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR", "HOOK_TYPE",
                "METODOLOJI_RUNTIME", "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    return env


def _project(root: pathlib.Path, name: str) -> pathlib.Path:
    path = (pathlib.Path(root) / name).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _caller(root: pathlib.Path) -> pathlib.Path:
    path = (pathlib.Path(root) / "caller it's cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_file(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _set_workflow_config(plugin: pathlib.Path, adopt: str, advance: str) -> None:
    cfg = plugin / "config.toml"
    text = cfg.read_text(encoding="utf-8")
    replacement = (f'[workflow]\nauto_adopt = "{adopt}"\n'
                   f'auto_advance = "{advance}"\n\n')
    new_text, count = re.subn(
        r"(?ms)^\[workflow\][^\n]*\n.*?(?=^\[|\Z)", replacement, text)
    if count == 0:
        new_text = text.rstrip() + "\n\n" + replacement
    cfg.write_text(new_text, encoding="utf-8")


def _copy_plugin(dest: pathlib.Path, *, broken: bool) -> pathlib.Path:
    plugin = pathlib.Path(dest).resolve()
    hooks = plugin / "hooks"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(ROOT / "hooks" / "engine", hooks / "engine", ignore=ignore)
    shutil.copytree(ROOT / "hooks" / "workflow", hooks / "workflow", ignore=ignore)
    scripts = hooks / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "hooks" / "scripts").glob("*.py"):
        shutil.copy2(path, scripts / path.name)
    for config_name in ("config.toml", "config.user.toml"):
        config_path = ROOT / config_name
        if config_path.is_file():
            shutil.copy2(config_path, plugin / config_name)
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        target = plugin / ".claude-plugin" / "plugin.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)
    if broken:
        rec = hooks / "engine" / "modules" / "reconciler.py"
        rec_text = rec.read_text(encoding="utf-8")
        if _BROKEN_ARTIFACT_RETURN not in rec_text:
            raise AssertionError("reconciler artifact return changed; update the bench control")
        rec.write_text(
            rec_text.replace(_BROKEN_ARTIFACT_RETURN,
                             "        return False", 1),
            encoding="utf-8")
        audit = hooks / "engine" / "modules" / "audit.py"
        audit_text = audit.read_text(encoding="utf-8")
        if _BROKEN_WRITE_KEYS not in audit_text:
            raise AssertionError("audit write payload keys changed; update the bench control")
        audit_text = audit_text.replace(
            _BROKEN_WRITE_KEYS, _BROKEN_WRITE_KEYS_OLD, 1)
        if audit_text.count(_BROKEN_WORKFLOW_VERB) != 2:
            raise AssertionError("audit workflow mutation regex changed; update the bench control")
        audit_text = audit_text.replace(
            _BROKEN_WORKFLOW_VERB, _BROKEN_WORKFLOW_VERB_OLD)
        audit.write_text(audit_text, encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


def _workflow(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "scripts" / "workflow.py"),
         *args, "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(root), env=env)


def _workflow_json(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    proc = _workflow(plugin, root, *args)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    _proc, data = _workflow_json(plugin, root, "status", "--slug", slug)
    return data


def _create_custom(plugin: pathlib.Path, root: pathlib.Path, slug: str, spec: dict):
    spec_path = _write_file(
        pathlib.Path(root) / ".bench" / f"{slug}.json",
        json.dumps(spec, ensure_ascii=False, indent=2))
    return _workflow_json(plugin, root, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _artifact_spec(spec_id: str, pattern: str, contains: str = "ISSUE-") -> dict:
    return {
        "id": spec_id,
        "title": "Artifact demo",
        "start": "draft",
        "stages": [
            {
                "id": "draft",
                "title": "Draft",
                "evidence": {
                    "kind": "artifact",
                    "path": pattern,
                    "contains": [contains],
                    "min": 1,
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _command_spec(spec_id: str) -> dict:
    return {
        "id": spec_id,
        "title": "Command demo",
        "start": "check",
        "stages": [
            {
                "id": "check",
                "title": "Check",
                "evidence": {
                    "kind": "command",
                    "argv": [sys.executable, "-c", "raise SystemExit(0)"],
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _write_story(root: pathlib.Path, name: str = "S-001.md", *,
                 status: str = "in-progress", tier: int = 2) -> pathlib.Path:
    path = root / "docs" / "development" / "stories" / name
    return _write_file(
        path,
        f"# Story: {name[:-3]} — demo\n\n"
        f"- **Status:** {status}\n"
        f"- **Rigor Tier:** {tier}\n")


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict, *,
           runtime: str = "claude", project_env: str = "CLAUDE_PROJECT_DIR",
           cwd: pathlib.Path | None = None):
    env = _env(root)
    env[project_env] = str(root)
    run_cwd = cwd or _caller(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         "audit", f"--runtime={runtime}"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(run_cwd), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _ctx(data: dict) -> str:
    hso = data.get("hookSpecificOutput") or {}
    return str(hso.get("additionalContext") or "")


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _logs(root: pathlib.Path) -> list[dict]:
    path = pathlib.Path(root) / ".metodoloji" / "logs" / "hook-audit.log"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({"_raw": line})
    return rows


def _payload_write(path: pathlib.Path, content: str) -> dict:
    return {
        "cwd": str(path.parent),
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": content},
        "tool_response": {},
    }


def _probe_claude_write_artifact(root):
    plugin = _plugin_for(root)
    project = _project(root, "claude write it's project")
    create = _workflow(plugin, project, "create", "--builtin",
                       "seo-visibility", "--slug", "seo")
    issues = _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    payload = _payload_write(issues, "- ISSUE-001 broken\n")
    proc, data = _audit(plugin, project, payload, runtime="claude")
    ctx = _ctx(data)
    sys_msg = _sys(data)
    status = _status(plugin, project, "seo")
    logs = _logs(project)
    warn = " ".join(str(x) for x in (logs[0].get("methodology_warnings") or [])) if logs else ""
    ok = (create.returncode == 0 and proc.returncode == 0
          and "auto-advanced: seo: analyze -> map" in ctx
          and bool(sys_msg) and "seo" in sys_msg.lower()
          and status.get("current") == "map"
          and len(logs) == 1 and logs[0].get("tool") == "file_editor"
          and "auto-advanced: seo: analyze -> map" in warn
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} ctx={bool(ctx)} sys={bool(sys_msg)} "
                f"current={status.get('current')} logs={len(logs)} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_terminal_artifact_writes(root):
    plugin = _plugin_for(root)
    details = []
    all_ok = True

    # OpenHands terminal: root-relative target.
    project = _project(root, "terminal openhands it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    command = "printf -- '- ISSUE-001 broken\\n' > issues.md"
    payload = {
        "cwd": str(project), "tool_name": "terminal",
        "tool_input": {"command": command, "command_exit_code": 0},
        "tool_output": {"output": "", "exit_code": 0},
    }
    proc, data = _audit(plugin, project, payload, runtime="openhands",
                        project_env="OPENHANDS_PROJECT_DIR")
    status = _status(plugin, project, "seo")
    logs = _logs(project)
    ok = (proc.returncode == 0
          and "auto-advanced: seo: analyze -> map" in _ctx(data)
          and status.get("current") == "map" and bool(_sys(data))
          and len(logs) == 1 and logs[0].get("tool") == "terminal")
    all_ok = all_ok and ok
    details.append(f"openhands={ok}:{status.get('current')}")

    # OpenCode shell: target relative to the payload cwd inside the root.
    project2 = _project(root, "terminal cwd it's project")
    site = project2 / "site"
    site.mkdir(parents=True, exist_ok=True)
    _create_custom(plugin, project2, "site-run",
                   _artifact_spec("site-demo", "site/issues.md"))
    _write_file(site / "issues.md", "- ISSUE-001 broken\n")
    payload2 = {
        "cwd": str(site), "tool_name": "shell",
        "tool_input": {"command": command}, "tool_response": {},
    }
    proc2, data2 = _audit(plugin, project2, payload2, runtime="opencode")
    status2 = _status(plugin, project2, "site-run")
    logs2 = _logs(project2)
    ok2 = (proc2.returncode == 0
           and "auto-advanced: site-run: draft -> completed" in _ctx(data2)
           and status2.get("status") == "completed"
           and len(logs2) == 1)
    all_ok = all_ok and ok2
    details.append(f"payload_cwd={ok2}:{status2.get('status')}")

    # Claude Bash: absolute target inside a spaced project root.
    project3 = _project(root, "terminal bash project")
    _create_custom(plugin, project3, "abs-run",
                   _artifact_spec("abs-demo", "reports/output.md"))
    out = _write_file(project3 / "reports" / "output.md",
                      "- ISSUE-001 broken\n")
    payload3 = {
        "cwd": str(project3), "tool_name": "Bash",
        "tool_input": {
            "command": f"printf -- '- ISSUE-001 broken\\n' > {shlex.quote(str(out))}",
        },
        "tool_response": {},
    }
    proc3, data3 = _audit(plugin, project3, payload3, runtime="claude")
    status3 = _status(plugin, project3, "abs-run")
    logs3 = _logs(project3)
    ok3 = (proc3.returncode == 0
           and "auto-advanced: abs-run: draft -> completed" in _ctx(data3)
           and status3.get("status") == "completed"
           and len(logs3) == 1)
    all_ok = all_ok and ok3
    details.append(f"absolute={ok3}:{status3.get('status')}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(_caller(root).iterdir())}"


def _probe_opencode_patch_multipath_glob(root):
    plugin = _plugin_for(root)
    details = []
    all_ok = True

    # OpenCode patch: patchText-only payload must not be treated as read-only.
    project = _project(root, "opencode patch it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    patch = ("*** Begin Patch\n*** Update File: issues.md\n@@\n"
             "-- old\n+- ISSUE-001 broken\n*** End Patch\n")
    payload = {
        "cwd": str(project), "tool_name": "patch",
        "tool_input": {"patchText": patch}, "tool_response": {},
    }
    proc, data = _audit(plugin, project, payload, runtime="opencode")
    status = _status(plugin, project, "seo")
    logs = _logs(project)
    ok = (proc.returncode == 0
          and "auto-advanced: seo: analyze -> map" in _ctx(data)
          and status.get("current") == "map" and bool(_sys(data))
          and len(logs) == 1)
    all_ok = all_ok and ok
    details.append(f"patch={ok}:{status.get('current')}:logs={len(logs)}")

    # Multi-path write whose first path is unrelated; glob artifact matches the second.
    project2 = _project(root, "opencode multi it's project")
    _create_custom(plugin, project2, "multi",
                   _artifact_spec("multi-demo", "docs/**/*.md"))
    _write_file(project2 / "docs" / "out" / "fix.md", "- ISSUE-001 broken\n")
    payload2 = {
        "cwd": str(project2), "tool_name": "write",
        "tool_input": {
            "path": "src/app.py",
            "paths": ["src/app.py", "docs/out/fix.md"],
            "content": "- ISSUE-001 broken\n",
        },
        "tool_response": {},
    }
    proc2, data2 = _audit(plugin, project2, payload2, runtime="opencode")
    status2 = _status(plugin, project2, "multi")
    logs2 = _logs(project2)
    ok2 = (proc2.returncode == 0
           and "auto-advanced: multi: draft -> completed" in _ctx(data2)
           and status2.get("status") == "completed"
           and len(logs2) == 1)
    all_ok = all_ok and ok2
    details.append(f"multipath_glob={ok2}:{status2.get('status')}")

    # replacement-only file_editor payload is a write, not a read-only view.
    project3 = _project(root, "opencode replacement it's project")
    _workflow(plugin, project3, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project3 / "issues.md", "- ISSUE-001 broken\n")
    payload3 = {
        "cwd": str(project3), "tool_name": "file_editor",
        "tool_input": {"path": "issues.md",
                       "replacement": "- ISSUE-001 broken\n"},
        "tool_response": {},
    }
    proc3, data3 = _audit(plugin, project3, payload3, runtime="openhands",
                          project_env="OPENHANDS_PROJECT_DIR")
    status3 = _status(plugin, project3, "seo")
    logs3 = _logs(project3)
    ok3 = (proc3.returncode == 0
           and "auto-advanced: seo: analyze -> map" in _ctx(data3)
           and status3.get("current") == "map" and bool(_sys(data3))
           and len(logs3) == 1)
    all_ok = all_ok and ok3
    details.append(f"replacement={ok3}:{status3.get('current')}:logs={len(logs3)}")
    return all_ok, " ".join(details)


def _probe_unrelated_and_unsatisfied_writes(root):
    plugin = _plugin_for(root)
    project = _project(root, "unrelated it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")

    app = _write_file(project / "src" / "app.py", "x = 1\n")
    proc1, data1 = _audit(plugin, project, _payload_write(app, "x = 1\n"))
    status1 = _status(plugin, project, "seo")
    logs1 = _logs(project)
    ok1 = (proc1.returncode == 0 and status1.get("current") == "analyze"
           and not _sys(data1) and "auto-advanced" not in _ctx(data1)
           and len(logs1) == 1)

    issues = _write_file(project / "issues.md", "no marker yet\n")
    proc2, data2 = _audit(plugin, project,
                          _payload_write(issues, "no marker yet\n"))
    status2 = _status(plugin, project, "seo")
    logs2 = _logs(project)
    ok2 = (proc2.returncode == 0 and status2.get("current") == "analyze"
           and not _sys(data2) and "auto-advanced" not in _ctx(data2)
           and len(logs2) == 2)

    # File on disk now satisfies the predicate, but a read-only view must not advance.
    _write_file(issues, "- ISSUE-001 broken\n")
    view_payload = {
        "cwd": str(project), "tool_name": "file_editor",
        "tool_input": {"command": "view", "path": str(issues)},
        "tool_output": None,
    }
    proc_view, data_view = _audit(plugin, project, view_payload,
                                  runtime="openhands",
                                  project_env="OPENHANDS_PROJECT_DIR")
    status_view = _status(plugin, project, "seo")
    logs_view = _logs(project)
    ok_view = (proc_view.returncode == 0
               and status_view.get("current") == "analyze"
               and not _sys(data_view)
               and len(logs_view) == 2)

    proc3, data3 = _audit(plugin, project,
                          _payload_write(issues, "- ISSUE-001 broken\n"))
    status3 = _status(plugin, project, "seo")
    logs3 = _logs(project)
    ok3 = (proc3.returncode == 0
           and "auto-advanced: seo: analyze -> map" in _ctx(data3)
           and status3.get("current") == "map" and bool(_sys(data3))
           and len(logs3) == 3)
    ok = ok1 and ok2 and ok_view and ok3
    return ok, (f"unrelated={ok1} unsatisfied={ok2} view={ok_view} positive={ok3} "
                f"current={status3.get('current')} logs={len(logs3)}")


def _probe_inactive_and_off_modes(root):
    plugin = _plugin_for(root)
    project = _project(root, "inactive it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "blocked")
    _workflow(plugin, project, "block", "--slug", "blocked", "--reason", "hold")
    _create_custom(plugin, project, "done-run",
                   _artifact_spec("done-demo", "done.md", "READY"))
    _write_file(project / "done.md", "READY\n")
    _workflow(plugin, project, "complete", "--slug", "done-run",
              "--stage", "draft")
    _create_custom(plugin, project, "cmd-run", _command_spec("cmd-demo"))

    issues = _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc, data = _audit(plugin, project, _payload_write(issues,
                                                        "- ISSUE-001 broken\n"))
    active = _status(plugin, project, "seo")
    blocked = _status(plugin, project, "blocked")
    completed = _status(plugin, project, "done-run")
    command = _status(plugin, project, "cmd-run")
    logs = _logs(project)
    ok = (proc.returncode == 0
          and "auto-advanced: seo: analyze -> map" in _ctx(data)
          and "blocked" not in _ctx(data)
          and active.get("current") == "map"
          and blocked.get("status") == "blocked"
          and blocked.get("current") == "analyze"
          and completed.get("status") == "completed"
          and command.get("status") == "active"
          and command.get("current") == "check"
          and len(logs) == 1)

    # Off-mode copied plugins never advance the active artifact run.
    off_details = []
    off_ok = True
    for index, (adopt_mode, advance_mode) in enumerate(
            (("off", "off"), ("soft", "off"))):
        off_plugin = _copy_plugin(
            pathlib.Path(root) / f"off plugin it's {index}", broken=_BROKEN)
        _set_workflow_config(off_plugin, adopt_mode, advance_mode)
        off_project = _project(root, f"off project it's {index}")
        _workflow(off_plugin, off_project, "create", "--builtin",
                  "seo-visibility", "--slug", "seo")
        off_issues = _write_file(off_project / "issues.md",
                                 "- ISSUE-001 broken\n")
        off_proc, off_data = _audit(
            off_plugin, off_project,
            _payload_write(off_issues, "- ISSUE-001 broken\n"))
        off_status = _status(off_plugin, off_project, "seo")
        off_logs = _logs(off_project)
        this_ok = (off_proc.returncode == 0
                   and off_status.get("current") == "analyze"
                   and not _sys(off_data)
                   and "auto-advanced" not in _ctx(off_data)
                   and len(off_logs) == 1)
        off_ok = off_ok and this_ok
        off_details.append(f"{adopt_mode}/{advance_mode}={this_ok}")
    ok = ok and off_ok
    return ok, (f"active={active.get('current')} blocked={blocked.get('status')} "
                f"completed={completed.get('status')} command={command.get('current')} "
                f"logs={len(logs)} " + " ".join(off_details))


def _probe_adopt_mutation_vs_read_only(root):
    plugin = _plugin_for(root)
    project = _project(root, "adopt it's project")
    _write_story(project, "S-001.md", status="in-progress", tier=2)
    adopt = _workflow(plugin, project, "adopt", "--story", "S-1")
    adopt_ok = False
    try:
        adopt_data = json.loads(adopt.stdout)
        adopt_ok = adopt.returncode == 0 and bool(adopt_data.get("ok"))
    except ValueError:
        adopt_data = {}
    script = plugin / "hooks" / "scripts" / "workflow.py"
    command = shlex.join(["python3", str(script), "adopt", "--story", "S-1",
                          "--project-root", str(project)])
    proc, data = _audit(
        plugin, project,
        {"cwd": str(project), "tool_name": "terminal",
         "tool_input": {"command": command},
         "tool_output": {"output": "", "exit_code": 0}},
        runtime="openhands", project_env="OPENHANDS_PROJECT_DIR")
    logs_after = _logs(project)
    adopt_resp_ok = (proc.returncode == 0 and len(logs_after) == 1
                     and bool(_sys(data)) and "S-1" in _sys(data))

    readonly_ok = True
    read_details = []
    for verb_args in (
        ("status", "--slug", "S-1"),
        ("next", "--slug", "S-1"),
        ("list",),
        ("history", "--slug", "S-1"),
        ("validate", "--spec", str(plugin / "hooks" / "workflow" / "builtin"
                                   / "seo-visibility.json")),
    ):
        cmd = shlex.join(["python3", str(script), *verb_args,
                          "--project-root", str(project)])
        before = len(_logs(project))
        rproc, rdata = _audit(
            plugin, project,
            {"cwd": str(project), "tool_name": "terminal",
             "tool_input": {"command": cmd},
             "tool_output": {"output": "", "exit_code": 0}},
            runtime="openhands", project_env="OPENHANDS_PROJECT_DIR")
        clean = (rproc.returncode == 0 and not _sys(rdata)
                 and not _ctx(rdata) and len(_logs(project)) == before)
        readonly_ok = readonly_ok and clean
        read_details.append(f"{verb_args[0]}={clean}")
    ok = adopt_ok and adopt_resp_ok and readonly_ok
    return ok, (f"adopt_cli={adopt_ok} adopt_audit={adopt_resp_ok} "
                f"logs={len(logs_after)} readonly={readonly_ok} "
                + " ".join(read_details))


def _probe_record_write_and_determinism(root):
    plugin = _plugin_for(root)
    project = _project(root, "record it's project")
    story = _write_story(project, "S-009.md", status="in-progress", tier=1)
    story_text = story.read_text(encoding="utf-8")
    proc1, data1 = _audit(plugin, project, _payload_write(story, story_text))
    s9 = _status(plugin, project, "S-9")
    logs1 = _logs(project)
    ok1 = (proc1.returncode == 0
           and "Workflow auto-adopted: S-9" in _ctx(data1)
           and "S-9" in _sys(data1)
           and s9.get("ok") is True
           and len(logs1) == 1)

    story2 = _write_story(project, "S-010.md", status="in-progress", tier=1)
    payload2 = {
        "cwd": str(project), "tool_name": "write",
        "tool_input": {
            "path": "src/app.py",
            "paths": ["src/app.py", str(story2)],
            "content": story2.read_text(encoding="utf-8"),
        },
        "tool_response": {},
    }
    proc2, data2 = _audit(plugin, project, payload2, runtime="opencode")
    s10 = _status(plugin, project, "S-10")
    logs2 = _logs(project)
    ok2 = (proc2.returncode == 0
           and "Workflow auto-adopted: S-10" in _ctx(data2)
           and "S-10" in _sys(data2)
           and s10.get("ok") is True
           and len(logs2) == 2)

    det_details = []
    det_ok = True
    first_outputs = []
    second_outputs = []
    for name in ("det root it's a", "det root it's b"):
        det_root = _project(root, name)
        _workflow(plugin, det_root, "create", "--builtin", "seo-visibility",
                  "--slug", "seo")
        issues = _write_file(det_root / "issues.md", "- ISSUE-001 broken\n")
        p1, d1 = _audit(plugin, det_root,
                        _payload_write(issues, "- ISSUE-001 broken\n"))
        st1 = _status(plugin, det_root, "seo")
        _write_file(issues, "- ISSUE-001 broken\nMAP: src/app.py — demo\n")
        p2, d2 = _audit(plugin, det_root,
                        _payload_write(issues,
                                       "- ISSUE-001 broken\nMAP: src/app.py — demo\n"))
        st2 = _status(plugin, det_root, "seo")
        first_outputs.append(p1.stdout)
        second_outputs.append(p2.stdout)
        this_ok = (p1.returncode == 0 and p2.returncode == 0
                   and st1.get("current") == "map"
                   and st2.get("current") == "plan"
                   and len(_logs(det_root)) == 2
                   and "auto-advanced: seo: analyze -> map" in _ctx(d1)
                   and "auto-advanced: seo: map -> plan" in _ctx(d2))
        det_ok = det_ok and this_ok
        det_details.append(f"{pathlib.Path(name).name}={this_ok}")
    det_ok = det_ok and (first_outputs[0] == first_outputs[1]
                         and second_outputs[0] == second_outputs[1])
    det_details.append(f"byte_identical={first_outputs[0] == first_outputs[1] and second_outputs[0] == second_outputs[1]}")
    ok = ok1 and ok2 and det_ok
    return ok, (f"single={ok1} multipath={ok2} " + " ".join(det_details))


def _probe_plugin_invariants_and_fail_open(root):
    plugin = _plugin_for(root)
    rec_src = (plugin / "hooks" / "engine" / "modules" / "reconciler.py").read_text(
        encoding="utf-8")
    audit_src = (plugin / "hooks" / "engine" / "modules" / "audit.py").read_text(
        encoding="utf-8")
    invariants = (
        "def active_artifact_patterns(" in rec_src
        and "def matches_artifact_target(" in rec_src
        and "def is_reconcile_target(" in rec_src
        and _BROKEN_ARTIFACT_RETURN in rec_src
        and '"patchText"' in audit_src
        and '"replacement"' in audit_src
        and _BROKEN_WORKFLOW_VERB in audit_src
        and "is_reconcile_target(" in audit_src
        and "cwd=payload_cwd" in audit_src
    )

    project = _project(root, "failopen corrupt it's project")
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / ".metodoloji" / "workflow" / "zzz-corrupt.state.json",
                "{not valid json\n")
    issues = _write_file(project / "issues.md", "- ISSUE-001 broken\n")
    proc, data = _audit(plugin, project,
                        _payload_write(issues, "- ISSUE-001 broken\n"))
    status = _status(plugin, project, "seo")
    corrupt_ok = (proc.returncode == 0
                  and bool(data.get("hookSpecificOutput"))
                  and "auto-advanced: seo: analyze -> map" in _ctx(data)
                  and status.get("current") == "map"
                  and len(_logs(project)) == 1)

    project2 = _project(root, "failopen cwd it's project")
    _workflow(plugin, project2, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    issues2 = _write_file(project2 / "issues.md", "- ISSUE-001 broken\n")
    payload2 = {
        "cwd": 123, "tool_name": "Write",
        "tool_input": {"file_path": str(issues2),
                       "content": "- ISSUE-001 broken\n"},
        "tool_response": {},
    }
    proc2, data2 = _audit(plugin, project2, payload2)
    status2 = _status(plugin, project2, "seo")
    cwd_ok = (proc2.returncode == 0 and bool(data2.get("hookSpecificOutput"))
              and "auto-advanced: seo: analyze -> map" in _ctx(data2)
              and status2.get("current") == "map")
    ok = invariants and corrupt_ok and cwd_ok
    return ok, (f"invariants={invariants} corrupt_state={corrupt_ok} "
                f"non_string_cwd={cwd_ok}")


PROBES = (
    _probe_claude_write_artifact,
    _probe_terminal_artifact_writes,
    _probe_opencode_patch_multipath_glob,
    _probe_unrelated_and_unsatisfied_writes,
    _probe_inactive_and_off_modes,
    _probe_adopt_mutation_vs_read_only,
    _probe_record_write_and_determinism,
    _probe_plugin_invariants_and_fail_open,
)

PROBE_NAMES = (
    "a Claude Write of an active run's declared artifact file auto-advances the run, appends an audit line with the advance warning, emits additionalContext and systemMessage, and leaves the caller cwd empty",
    "OpenHands terminal and Claude/OpenCode shell writes to root-relative, payload-cwd-relative and absolute artifact targets auto-advance the owning run and append the audit trail",
    "OpenCode patchText, multi-path writes whose first path is unrelated, glob artifact patterns and replacement-only file_editor edits all log and auto-advance the matching run",
    "unrelated source writes, artifact writes missing the predicate tokens and read-only artifact views do not advance or announce; a satisfying artifact write afterwards advances",
    "blocked, completed, command-evidence and off-mode runs never auto-advance while an active artifact run in the same pass does",
    "a successful workflow.py adopt mutation is audited and announced, while read-only workflow verbs (status/next/list/history/validate) stay silent and unlogged",
    "record writes auto-adopt through single and multi-path payloads, and repeat artifact audits across two roots are byte-identical per transition and isolated per root",
    "the plugin under test keeps the artifact-target/write-payload/adopt mutation source invariants, and corrupt sibling state or a non-string cwd never wedges audit (a valid run still advances)",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e531-workflow-activation-"))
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
    print("workflow_kernel_hook_activation_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
