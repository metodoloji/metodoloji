#!/usr/bin/env python3
"""bench_workflow_kernel_notebook_hook_activation — do notebook writes activate the workflow kernel?

    python3 scripts/bench/bench_workflow_kernel_notebook_hook_activation.py --samples docs/experiments/E-532/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_notebook_hook_activation.py --broken   # rule-7 control

Probes:
  1. a real Claude NotebookEdit payload (notebook_path/new_source/edit_mode) auto-advances an active artifact run, appends an audit line carrying the advance warning, emits additionalContext and systemMessage, and leaves the caller cwd empty
  2. OpenHands notebook_editor, Hermes notebook_edit relative-to-payload-cwd, and Claude delete-mode notebook payloads without new_source all log and auto-advance their owning runs
  3. unrelated notebook writes, unsatisfied notebook artifact writes and read-only notebook views stay silent while a satisfying NotebookEdit afterwards advances
  4. both hooks.json matcher events cover NotebookEdit and notebook_editor, the PreToolUse guard denies notebook writes to an unapproved code target by notebook_path, and sync-hooks-json checks the NotebookEdit matcher token on live and mutated manifests
  5. large notebook cell bodies are redacted in the audit trail while the path/edit mode stay intact, and the plugin keeps the notebook path/write-payload/mode/matcher source invariants
  6. two roots advance through two notebook artifact transitions with byte-identical hook output, and corrupt sibling state or a non-string payload cwd never wedges notebook activation

`--broken` copies the plugin and restores the pre-fix behavior: hooks.json
matchers omit NotebookEdit/notebook_editor, utils ignores notebook_path and
new_source/edit_mode mutation, audit omits new_source from write payload/body
keys and drops edit_mode mutation recognition, and sync-hooks-json no longer
requires NotebookEdit in its matcher scope check.

The metric is `workflow_kernel_notebook_hook_activation_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_NEW_MATCHER = ("Write|Edit|MultiEdit|NotebookEdit|Bash|PowerShell|"
                "file_editor|notebook_editor|terminal")
_OLD_MATCHER = "Write|Edit|MultiEdit|Bash|PowerShell|file_editor|terminal"

_UTILS_COERCE_KEYS_NEW = '''_COERCE_TOOL_KEYS = ("command", "cmd", "path", "file_path", "notebook_path",
                     "content", "new_source")'''
_UTILS_COERCE_KEYS_OLD = '_COERCE_TOOL_KEYS = ("command", "cmd", "path", "file_path", "content")'
_UTILS_MALFORMED_LIST_NEW = (
    '        if k in ("path", "file_path", "notebook_path") and isinstance(x, (list, tuple)):')
_UTILS_MALFORMED_LIST_OLD = (
    '        if k in ("path", "file_path") and isinstance(x, (list, tuple)):')
_UTILS_SINGULAR_NEW = '''    singular = ("path", "file_path", "filePath", "filename", "target_path",
                "notebook_path")'''
_UTILS_SINGULAR_OLD = (
    '    singular = ("path", "file_path", "filePath", "filename", "target_path")')
_UTILS_HERMES_KEYS_NEW = '_HERMES_PATH_KEYS = ("path", "file_path", "notebook_path", "filename")'
_UTILS_HERMES_KEYS_OLD = '_HERMES_PATH_KEYS = ("path", "file_path", "filename")'
_UTILS_NOTEBOOK_BRANCH_NEW = '''        elif tool_name == "NotebookEdit":
            if "path" not in tool_input:
                for key in ("notebook_path", "file_path"):
                    if tool_input.get(key):
                        tool_input["path"] = tool_input[key]
                        break
            tool_name = "notebook_editor"'''
_UTILS_NOTEBOOK_BRANCH_OLD = '''        elif tool_name == "NotebookEdit":
            if "file_path" in tool_input and "path" not in tool_input:
                tool_input["path"] = tool_input["file_path"]
            tool_name = "notebook_editor"'''
_UTILS_PATH_ALIASES_NEW = '''        for value in [*path_values, *(tool_input.get(key) for key in
                                      ("path", "file_path", "filePath", "filename",
                                       "target_path", "notebook_path"))]:'''
_UTILS_PATH_ALIASES_OLD = '''        for value in [*path_values, *(tool_input.get(key) for key in
                                      ("path", "file_path", "filePath", "filename",
                                       "target_path"))]:'''
_UTILS_PATH_KEYS_NEW = '''    path_keys = ("path", "file_path", "filePath", "filename", "target_path",
                 "notebook_path")'''
_UTILS_PATH_KEYS_OLD = (
    '    path_keys = ("path", "file_path", "filePath", "filename", "target_path")')
_UTILS_MUTATION_NEW = '''    mutation_keys = ("content", "new_source", "new_string", "replacement",
                     "patchText", "patch")
    has_mutation = any(
        key in tool_input and tool_input.get(key) is not None
        for key in mutation_keys
    )
    action = str(tool_input.get("action") or "").strip().lower()
    edit_mode = str(tool_input.get("edit_mode") or "").strip().lower()
    has_mutation = (
        has_mutation
        or action in {
            "write", "create", "edit", "replace", "patch", "delete", "remove"
        }
        or edit_mode in {"insert", "replace", "delete"}
    )'''
_UTILS_MUTATION_OLD = '''    mutation_keys = ("content", "new_string", "replacement", "patchText", "patch")
    has_mutation = any(
        key in tool_input and tool_input.get(key) is not None
        for key in mutation_keys
    )
    action = str(tool_input.get("action") or "").strip().lower()
    has_mutation = has_mutation or action in {
        "write", "create", "edit", "replace", "patch", "delete", "remove"
    }'''

_AUDIT_PAYLOAD_NEW = '''_WRITE_PAYLOAD_KEYS = (
    "content", "new_str", "new_string", "old_str", "old_string",
    "insert_line", "edits", "diff", "patch", "patchText", "replacement",
    "new_source",
)
# Claude Code's NotebookEdit mutates through `edit_mode`; `delete` carries no
# replacement body, so body keys alone would read it as a read-only call.
_NOTEBOOK_MUTATION_MODES = frozenset({"insert", "replace", "delete"})'''
_AUDIT_PAYLOAD_OLD = '''_WRITE_PAYLOAD_KEYS = (
    "content", "new_str", "new_string", "old_str", "old_string",
    "insert_line", "edits", "diff", "patch", "patchText", "replacement",
)'''
_AUDIT_MODE_NEW = '''        if tool_name == "notebook_editor":
            edit_mode = str(ti.get("edit_mode") or "").strip().lower()
            if edit_mode in _NOTEBOOK_MUTATION_MODES:
                return False
        # No/unknown verb: a write iff an edit payload is present.'''
_AUDIT_MODE_OLD = '''        # No/unknown verb: a write iff an edit payload is present.'''
_AUDIT_BODY_NEW = '''_BODY_KEYS = frozenset({
    "content", "code", "source", "text", "body", "output",
    "old_str", "new_str", "old_string", "new_string", "new_source",
    "diff", "patch", "edits",
})'''
_AUDIT_BODY_OLD = '''_BODY_KEYS = frozenset({
    "content", "code", "source", "text", "body", "output",
    "old_str", "new_str", "old_string", "new_string", "diff", "patch",
    "edits",
})'''

_SYNC_REQUIRED_NEW = '            for required in ("Write", "PowerShell", "NotebookEdit"):'
_SYNC_REQUIRED_OLD = '            for required in ("Write", "PowerShell"):'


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


def _replace_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"{label} changed; update the bench control")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _copy_plugin(dest: pathlib.Path, *, broken: bool) -> pathlib.Path:
    plugin = pathlib.Path(dest).resolve()
    hooks = plugin / "hooks"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(ROOT / "hooks" / "engine", hooks / "engine", ignore=ignore)
    shutil.copytree(ROOT / "hooks" / "workflow", hooks / "workflow", ignore=ignore)
    hooks.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "hooks" / "hooks.json", hooks / "hooks.json")
    scripts = hooks / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "hooks" / "scripts").glob("*.py"):
        shutil.copy2(path, scripts / path.name)
    top_scripts = plugin / "scripts"
    top_scripts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "scripts" / "sync-hooks-json.py",
                 top_scripts / "sync-hooks-json.py")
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
        utils = hooks / "engine" / "modules" / "utils.py"
        for old, new, label in (
            (_UTILS_COERCE_KEYS_NEW, _UTILS_COERCE_KEYS_OLD, "utils coerce keys"),
            (_UTILS_MALFORMED_LIST_NEW, _UTILS_MALFORMED_LIST_OLD,
             "utils malformed list"),
            (_UTILS_SINGULAR_NEW, _UTILS_SINGULAR_OLD, "utils singular path keys"),
            (_UTILS_HERMES_KEYS_NEW, _UTILS_HERMES_KEYS_OLD, "utils hermes path keys"),
            (_UTILS_NOTEBOOK_BRANCH_NEW, _UTILS_NOTEBOOK_BRANCH_OLD,
             "utils NotebookEdit branch"),
            (_UTILS_PATH_ALIASES_NEW, _UTILS_PATH_ALIASES_OLD,
             "utils path aliases"),
            (_UTILS_PATH_KEYS_NEW, _UTILS_PATH_KEYS_OLD, "utils path keys"),
            (_UTILS_MUTATION_NEW, _UTILS_MUTATION_OLD, "utils mutation keys"),
        ):
            _replace_once(utils, old, new, label)
        audit = hooks / "engine" / "modules" / "audit.py"
        for old, new, label in (
            (_AUDIT_PAYLOAD_NEW, _AUDIT_PAYLOAD_OLD, "audit write payload keys"),
            (_AUDIT_MODE_NEW, _AUDIT_MODE_OLD, "audit notebook edit_mode"),
            (_AUDIT_BODY_NEW, _AUDIT_BODY_OLD, "audit body keys"),
        ):
            _replace_once(audit, old, new, label)
        manifest_path = hooks / "hooks.json"
        text = manifest_path.read_text(encoding="utf-8")
        if text.count(_NEW_MATCHER) != 2:
            raise AssertionError("hooks matcher changed; update the bench control")
        manifest_path.write_text(text.replace(_NEW_MATCHER, _OLD_MATCHER),
                                 encoding="utf-8")
        sync = top_scripts / "sync-hooks-json.py"
        _replace_once(sync, _SYNC_REQUIRED_NEW, _SYNC_REQUIRED_OLD,
                      "sync matcher scope")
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
        "title": "Notebook artifact demo",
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


def _two_transition_spec(spec_id: str, pattern: str) -> dict:
    return {
        "id": spec_id,
        "title": "Notebook two-transition demo",
        "start": "draft",
        "stages": [
            {
                "id": "draft",
                "title": "Draft",
                "evidence": {
                    "kind": "artifact",
                    "path": pattern,
                    "contains": ["ISSUE-"],
                    "min": 1,
                },
                "next": [{"to": "map"}],
            },
            {
                "id": "map",
                "title": "Map",
                "evidence": {
                    "kind": "artifact",
                    "path": pattern,
                    "contains": ["MAP:"],
                    "min": 1,
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _engine(plugin: pathlib.Path, root: pathlib.Path, mode: str, payload: dict,
            *, runtime: str = "claude",
            project_env: str | None = "CLAUDE_PROJECT_DIR",
            cwd: pathlib.Path | None = None):
    env = _env(root)
    if project_env:
        env[project_env] = str(root)
    run_cwd = cwd or _caller(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         mode, f"--runtime={runtime}"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(run_cwd), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict, *,
           runtime: str = "claude",
           project_env: str | None = "CLAUDE_PROJECT_DIR",
           cwd: pathlib.Path | None = None):
    return _engine(plugin, root, "audit", payload, runtime=runtime,
                   project_env=project_env, cwd=cwd)


def _guard(plugin: pathlib.Path, root: pathlib.Path, payload: dict, *,
           runtime: str = "claude",
           project_env: str | None = "CLAUDE_PROJECT_DIR",
           cwd: pathlib.Path | None = None):
    return _engine(plugin, root, "guard", payload, runtime=runtime,
                   project_env=project_env, cwd=cwd)


def _hso(data: dict) -> dict:
    value = data.get("hookSpecificOutput")
    return value if isinstance(value, dict) else {}


def _ctx(data: dict) -> str:
    return str(_hso(data).get("additionalContext") or "")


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


def _notebook_payload(path: pathlib.Path | str, source: str | None,
                      edit_mode: str = "replace", *, tool_name: str = "NotebookEdit",
                      path_key: str = "notebook_path",
                      cwd: pathlib.Path | str | int | None = None) -> dict:
    tool_input: dict = {
        path_key: str(path),
        "cell_id": "cell-1",
        "edit_mode": edit_mode,
    }
    if source is not None:
        tool_input["new_source"] = source
    if cwd is None:
        cwd = pathlib.Path(path).parent if isinstance(path, (str, pathlib.Path)) else ""
    if isinstance(cwd, pathlib.Path):
        cwd = str(cwd)
    return {
        "cwd": cwd,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_response": {},
    }


def _advance_text(slug: str, old: str, new: str) -> str:
    return f"auto-advanced: {slug}: {old} -> {new}"


def _probe_claude_notebook_activation(root):
    plugin = _plugin_for(root)
    project = _project(root, "claude notebook it's project")
    # Two transitions keep the run active after the first write, so the human
    # notice (systemMessage) has a live position to render.
    _create_custom(plugin, project, "nb-run",
                   _two_transition_spec("nb-demo", "issues.ipynb"))
    issues = _write_file(project / "issues.ipynb", "- ISSUE-001 broken\n")
    payload = _notebook_payload(issues, "- ISSUE-001 broken\n",
                                "replace", cwd=project)
    proc, data = _audit(plugin, project, payload, runtime="claude")
    ctx = _ctx(data)
    sys_msg = _sys(data)
    status = _status(plugin, project, "nb-run")
    logs = _logs(project)
    warn = " ".join(str(x) for x in (logs[0].get("methodology_warnings") or [])) if logs else ""
    advance = _advance_text("nb-run", "draft", "map")
    entry = logs[0] if logs else {}
    entry_input = entry.get("input") if isinstance(entry.get("input"), dict) else {}
    ok = (proc.returncode == 0
          and advance in ctx
          and bool(sys_msg) and "nb-run" in sys_msg
          and status.get("status") == "active"
          and status.get("current") == "map"
          and len(logs) == 1 and entry.get("tool") == "notebook_editor"
          and entry_input.get("path") == str(issues)
          and entry_input.get("notebook_path") == str(issues)
          and entry_input.get("new_source") == "- ISSUE-001 broken\n"
          and entry_input.get("edit_mode") == "replace"
          and advance in warn
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} ctx={bool(ctx)} sys={bool(sys_msg)} "
                f"status={status.get('status')} current={status.get('current')} "
                f"logs={len(logs)} tool={entry.get('tool')} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_runtime_notebooks_relative_cwd_and_delete(root):
    plugin = _plugin_for(root)
    details = []
    all_ok = True

    # OpenHands notebook_editor with notebook_path relative to project root.
    project = _project(root, "openhands notebook it's project")
    _create_custom(plugin, project, "oh-nb",
                   _artifact_spec("oh-demo", "oh.ipynb"))
    _write_file(project / "oh.ipynb", "- ISSUE-001 broken\n")
    payload = _notebook_payload("oh.ipynb", "- ISSUE-001 broken\n", "replace",
                                tool_name="notebook_editor", cwd=project)
    proc, data = _audit(plugin, project, payload, runtime="openhands",
                        project_env="OPENHANDS_PROJECT_DIR")
    status = _status(plugin, project, "oh-nb")
    logs = _logs(project)
    ok = (proc.returncode == 0
          and _advance_text("oh-nb", "draft", "completed") in _ctx(data)
          and status.get("status") == "completed"
          and len(logs) == 1 and logs[0].get("tool") == "notebook_editor")
    all_ok = all_ok and ok
    details.append(f"openhands_relative={ok}:{status.get('status')}:logs={len(logs)}")

    # Hermes notebook_edit relative to the payload cwd (no project env).
    project2 = _project(root, "hermes notebook it's project")
    _create_custom(plugin, project2, "hermes-nb",
                   _artifact_spec("hermes-demo", "notes/hermes.ipynb"))
    _write_file(project2 / "notes" / "hermes.ipynb", "- ISSUE-001 broken\n")
    payload2 = _notebook_payload("notes/hermes.ipynb", "- ISSUE-001 broken\n",
                                 "insert", tool_name="notebook_edit", cwd=project2)
    proc2, data2 = _audit(plugin, project2, payload2, runtime="hermes",
                          project_env=None)
    status2 = _status(plugin, project2, "hermes-nb")
    logs2 = _logs(project2)
    ok2 = (proc2.returncode == 0
           and _advance_text("hermes-nb", "draft", "completed") in _ctx(data2)
           and status2.get("status") == "completed"
           and len(logs2) == 1 and logs2[0].get("tool") == "notebook_editor")
    all_ok = all_ok and ok2
    details.append(f"hermes_cwd_relative={ok2}:{status2.get('status')}:logs={len(logs2)}")

    # Claude NotebookEdit delete mode carries no new_source; it is still a write.
    project3 = _project(root, "delete notebook it's project")
    _create_custom(plugin, project3, "delete-nb",
                   _artifact_spec("delete-demo", "deleted.ipynb"))
    deleted = _write_file(project3 / "deleted.ipynb", "- ISSUE-001 broken\n")
    payload3 = _notebook_payload(deleted, None, "delete", cwd=project3)
    proc3, data3 = _audit(plugin, project3, payload3, runtime="claude")
    status3 = _status(plugin, project3, "delete-nb")
    logs3 = _logs(project3)
    entry3 = logs3[0] if logs3 else {}
    entry3_input = entry3.get("input") if isinstance(entry3.get("input"), dict) else {}
    ok3 = (proc3.returncode == 0
           and _advance_text("delete-nb", "draft", "completed") in _ctx(data3)
           and status3.get("status") == "completed"
           and len(logs3) == 1 and entry3.get("tool") == "notebook_editor"
           and entry3_input.get("edit_mode") == "delete"
           and "new_source" not in entry3_input)
    all_ok = all_ok and ok3
    details.append(f"delete_mode={ok3}:{status3.get('status')}:logs={len(logs3)}")
    return all_ok, " ".join(details)


def _probe_unrelated_unsatisfied_and_readonly(root):
    plugin = _plugin_for(root)
    project = _project(root, "quiet notebook it's project")
    _create_custom(plugin, project, "nb-run",
                   _artifact_spec("nb-demo", "issues.ipynb"))
    other = _write_file(project / "other.ipynb", "- ISSUE-001 broken\n")
    proc1, data1 = _audit(
        plugin, project,
        _notebook_payload(other, "- ISSUE-001 broken\n", "replace", cwd=project))
    status1 = _status(plugin, project, "nb-run")
    logs1 = _logs(project)
    ok1 = (proc1.returncode == 0 and status1.get("current") == "draft"
           and not _sys(data1) and "auto-advanced" not in _ctx(data1)
           and len(logs1) == 1)

    issues = _write_file(project / "issues.ipynb", "no marker yet\n")
    proc2, data2 = _audit(
        plugin, project,
        _notebook_payload(issues, "no marker yet\n", "replace", cwd=project))
    status2 = _status(plugin, project, "nb-run")
    logs2 = _logs(project)
    ok2 = (proc2.returncode == 0 and status2.get("current") == "draft"
           and not _sys(data2) and "auto-advanced" not in _ctx(data2)
           and len(logs2) == 2)

    # Disk now satisfies the predicate, but a read-only notebook view stays silent.
    _write_file(issues, "- ISSUE-001 broken\n")
    view_payload = {
        "cwd": str(project),
        "tool_name": "notebook_editor",
        "tool_input": {"command": "view", "notebook_path": str(issues)},
        "tool_output": None,
    }
    proc_view, data_view = _audit(plugin, project, view_payload,
                                  runtime="openhands",
                                  project_env="OPENHANDS_PROJECT_DIR")
    status_view = _status(plugin, project, "nb-run")
    logs_view = _logs(project)
    ok_view = (proc_view.returncode == 0
               and status_view.get("current") == "draft"
               and not _sys(data_view)
               and len(logs_view) == 2)

    proc3, data3 = _audit(
        plugin, project,
        _notebook_payload(issues, "- ISSUE-001 broken\n", "replace", cwd=project))
    status3 = _status(plugin, project, "nb-run")
    logs3 = _logs(project)
    ok3 = (proc3.returncode == 0
           and _advance_text("nb-run", "draft", "completed") in _ctx(data3)
           and status3.get("status") == "completed"
           and len(logs3) == 3)
    ok = ok1 and ok2 and ok_view and ok3
    return ok, (f"unrelated={ok1} unsatisfied={ok2} readonly_view={ok_view} "
                f"positive={ok3} current={status3.get('current')} "
                f"status={status3.get('status')} logs={len(logs3)}")


def _matcher_tokens(manifest: pathlib.Path) -> dict[str, list[str]]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for event in ("PreToolUse", "PostToolUse"):
        entries = (data.get("hooks") or {}).get(event) or []
        matcher = str(entries[0].get("matcher") or "") if entries else ""
        out[event] = [part.strip() for part in matcher.split("|") if part.strip()]
    return out


def _probe_guard_matcher_and_sync_validator(root):
    plugin = _plugin_for(root)
    details = []
    all_ok = True

    tokens = _matcher_tokens(plugin / "hooks" / "hooks.json")
    matcher_ok = True
    for event in ("PreToolUse", "PostToolUse"):
        parts = tokens.get(event, [])
        this_ok = ("Write" in parts and "PowerShell" in parts
                   and "NotebookEdit" in parts and "notebook_editor" in parts)
        matcher_ok = matcher_ok and this_ok
        details.append(f"{event}_tokens={this_ok}")
    all_ok = all_ok and matcher_ok

    project = _project(root, "guard notebook it's project")
    (project / "src").mkdir(parents=True, exist_ok=True)
    claude_payload = {
        "cwd": str(project),
        "tool_name": "NotebookEdit",
        "tool_input": {
            "notebook_path": "src/model.ipynb",
            "new_source": "print(1)\n",
            "cell_id": "cell-1",
            "edit_mode": "replace",
        },
        "tool_response": {},
    }
    proc, data = _guard(plugin, project, claude_payload, runtime="claude")
    reason = str(_hso(data).get("permissionDecisionReason") or "")
    guard_claude = (proc.returncode == 0
                    and _hso(data).get("permissionDecision") == "deny"
                    and "src/model.ipynb" in reason)
    all_ok = all_ok and guard_claude
    details.append(f"guard_claude={guard_claude}:decision={_hso(data).get('permissionDecision')}")

    openhands_payload = {
        "cwd": str(project),
        "tool_name": "notebook_editor",
        "tool_input": {
            "notebook_path": "src/model.ipynb",
            "new_source": "print(1)\n",
            "cell_id": "cell-1",
            "edit_mode": "replace",
        },
        "tool_response": {},
    }
    proc2, data2 = _guard(plugin, project, openhands_payload, runtime="openhands",
                          project_env="OPENHANDS_PROJECT_DIR")
    reason2 = str(_hso(data2).get("permissionDecisionReason") or "")
    guard_oh = (proc2.returncode == 0
                and _hso(data2).get("permissionDecision") == "deny"
                and "src/model.ipynb" in reason2)
    all_ok = all_ok and guard_oh
    details.append(f"guard_openhands={guard_oh}:decision={_hso(data2).get('permissionDecision')}")

    sync = plugin / "scripts" / "sync-hooks-json.py"
    live = subprocess.run(
        [sys.executable, str(sync), "--check", str(plugin / "hooks" / "hooks.json")],
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
        cwd=str(_caller(root)), env=_env(root))
    live_ok = live.returncode == 0 and "[OK]" in live.stdout
    all_ok = all_ok and live_ok
    details.append(f"sync_live={live_ok}:rc={live.returncode}")

    data_live = json.loads((plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for event in ("PreToolUse", "PostToolUse"):
        entry = data_live["hooks"][event][0]
        parts = [p.strip() for p in str(entry.get("matcher") or "").split("|")
                 if p.strip() and p.strip() != "NotebookEdit"]
        entry["matcher"] = "|".join(parts)
    mutated = _write_file(pathlib.Path(root) / "mutated-hooks.json",
                          json.dumps(data_live, indent=2) + "\n")
    miss = subprocess.run(
        [sys.executable, str(sync), "--check", str(mutated)],
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
        cwd=str(_caller(root)), env=_env(root))
    miss_ok = (miss.returncode == 1 and "does not cover" in miss.stdout
               and "NotebookEdit" in miss.stdout)
    all_ok = all_ok and miss_ok
    details.append(f"sync_catches_missing={miss_ok}:rc={miss.returncode}")
    return all_ok, " ".join(details)


def _probe_redaction_and_source_invariants(root):
    plugin = _plugin_for(root)
    project = _project(root, "redaction notebook it's project")
    big = "N" * 5000
    payload = _notebook_payload(project / "notebooks" / "big.ipynb", big,
                                "replace", cwd=project)
    proc, data = _audit(plugin, project, payload)
    logs = _logs(project)
    entry = logs[0] if logs else {}
    entry_input = entry.get("input") if isinstance(entry.get("input"), dict) else {}
    new_source = str(entry_input.get("new_source") or "")
    redaction_ok = (proc.returncode == 0 and len(logs) == 1
                    and entry.get("tool") == "notebook_editor"
                    and "truncated 5000 chars" in new_source
                    and len(new_source) < 5000
                    and entry_input.get("notebook_path") == str(project / "notebooks" / "big.ipynb")
                    and entry_input.get("edit_mode") == "replace")

    utils_src = (plugin / "hooks" / "engine" / "modules" / "utils.py").read_text(
        encoding="utf-8")
    audit_src = (plugin / "hooks" / "engine" / "modules" / "audit.py").read_text(
        encoding="utf-8")
    sync_src = (plugin / "scripts" / "sync-hooks-json.py").read_text(encoding="utf-8")
    tokens = _matcher_tokens(plugin / "hooks" / "hooks.json")
    invariants = (
        'for key in ("notebook_path", "file_path"):' in utils_src
        and '"target_path", "notebook_path"' in utils_src
        and '"new_source"' in utils_src
        and '"edit_mode"' in utils_src
        and "_NOTEBOOK_MUTATION_MODES" in audit_src
        and '"new_source",' in audit_src
        and "edit_mode in _NOTEBOOK_MUTATION_MODES" in audit_src
        and '"new_source",' in audit_src
        and "NotebookEdit" in tokens.get("PreToolUse", [])
        and "notebook_editor" in tokens.get("PreToolUse", [])
        and "NotebookEdit" in tokens.get("PostToolUse", [])
        and "notebook_editor" in tokens.get("PostToolUse", [])
        and '("Write", "PowerShell", "NotebookEdit")' in sync_src
    )
    ok = redaction_ok and invariants
    return ok, (f"redaction={redaction_ok}:logs={len(logs)}"
                f":body_len={len(new_source)} invariants={invariants}")


def _probe_determinism_and_fail_open(root):
    plugin = _plugin_for(root)
    details = []
    all_ok = True

    first_outputs = []
    second_outputs = []
    for name in ("det notebook it's a", "det notebook it's b"):
        det_root = _project(root, name)
        _create_custom(plugin, det_root, "det-run",
                       _two_transition_spec("det-demo", "issues.ipynb"))
        issues = _write_file(det_root / "issues.ipynb", "- ISSUE-001 broken\n")
        p1, d1 = _audit(plugin, det_root,
                        _notebook_payload(issues, "- ISSUE-001 broken\n",
                                          "replace", cwd=det_root))
        st1 = _status(plugin, det_root, "det-run")
        _write_file(issues, "- ISSUE-001 broken\nMAP: src/app.py — demo\n")
        p2, d2 = _audit(plugin, det_root,
                        _notebook_payload(issues,
                                          "- ISSUE-001 broken\nMAP: src/app.py — demo\n",
                                          "replace", cwd=det_root))
        st2 = _status(plugin, det_root, "det-run")
        first_outputs.append(p1.stdout)
        second_outputs.append(p2.stdout)
        this_ok = (p1.returncode == 0 and p2.returncode == 0
                   and st1.get("current") == "map"
                   and st2.get("status") == "completed"
                   and len(_logs(det_root)) == 2
                   and _advance_text("det-run", "draft", "map") in _ctx(d1)
                   and _advance_text("det-run", "map", "completed") in _ctx(d2))
        all_ok = all_ok and this_ok
        details.append(f"{pathlib.Path(name).name}={this_ok}")
    identical = (first_outputs[0] == first_outputs[1]
                 and second_outputs[0] == second_outputs[1])
    all_ok = all_ok and identical
    details.append(f"byte_identical={identical}")

    corrupt_project = _project(root, "failopen corrupt notebook it's project")
    _create_custom(plugin, corrupt_project, "corrupt-nb",
                   _artifact_spec("corrupt-demo", "issues.ipynb"))
    _write_file(corrupt_project / ".metodoloji" / "workflow" / "zzz-corrupt.state.json",
                "{not valid json\n")
    issues = _write_file(corrupt_project / "issues.ipynb", "- ISSUE-001 broken\n")
    p_corrupt, d_corrupt = _audit(
        plugin, corrupt_project,
        _notebook_payload(issues, "- ISSUE-001 broken\n", "replace",
                          cwd=corrupt_project))
    st_corrupt = _status(plugin, corrupt_project, "corrupt-nb")
    corrupt_ok = (p_corrupt.returncode == 0
                  and bool(_hso(d_corrupt))
                  and _advance_text("corrupt-nb", "draft", "completed") in _ctx(d_corrupt)
                  and st_corrupt.get("status") == "completed"
                  and len(_logs(corrupt_project)) == 1)
    all_ok = all_ok and corrupt_ok
    details.append(f"corrupt_state={corrupt_ok}")

    cwd_project = _project(root, "failopen cwd notebook it's project")
    _create_custom(plugin, cwd_project, "cwd-nb",
                   _artifact_spec("cwd-demo", "issues.ipynb"))
    issues2 = _write_file(cwd_project / "issues.ipynb", "- ISSUE-001 broken\n")
    payload2 = _notebook_payload(issues2, "- ISSUE-001 broken\n", "replace",
                                 cwd=123)
    p_cwd, d_cwd = _audit(plugin, cwd_project, payload2)
    st_cwd = _status(plugin, cwd_project, "cwd-nb")
    cwd_ok = (p_cwd.returncode == 0
              and bool(_hso(d_cwd))
              and _advance_text("cwd-nb", "draft", "completed") in _ctx(d_cwd)
              and st_cwd.get("status") == "completed"
              and len(_logs(cwd_project)) == 1)
    all_ok = all_ok and cwd_ok
    details.append(f"non_string_cwd={cwd_ok}")
    details.append(f"cwd_empty={not list(_caller(root).iterdir())}")
    all_ok = all_ok and not list(_caller(root).iterdir())
    return all_ok, " ".join(details)


PROBES = (
    _probe_claude_notebook_activation,
    _probe_runtime_notebooks_relative_cwd_and_delete,
    _probe_unrelated_unsatisfied_and_readonly,
    _probe_guard_matcher_and_sync_validator,
    _probe_redaction_and_source_invariants,
    _probe_determinism_and_fail_open,
)

PROBE_NAMES = (
    "a real Claude NotebookEdit payload (notebook_path/new_source/edit_mode) auto-advances an active artifact run, appends an audit line carrying the advance warning, emits additionalContext and systemMessage, and leaves the caller cwd empty",
    "OpenHands notebook_editor, Hermes notebook_edit relative-to-payload-cwd, and Claude delete-mode notebook payloads without new_source all log and auto-advance their owning runs",
    "unrelated notebook writes, unsatisfied notebook artifact writes and read-only notebook views stay silent while a satisfying NotebookEdit afterwards advances",
    "both hooks.json matcher events cover NotebookEdit and notebook_editor, the PreToolUse guard denies notebook writes to an unapproved code target by notebook_path, and sync-hooks-json checks the NotebookEdit matcher token on live and mutated manifests",
    "large notebook cell bodies are redacted in the audit trail while the path/edit mode stay intact, and the plugin keeps the notebook path/write-payload/mode/matcher source invariants",
    "two roots advance through two notebook artifact transitions with byte-identical hook output, and corrupt sibling state or a non-string payload cwd never wedges notebook activation",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e532-notebook-activation-"))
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
    print("workflow_kernel_notebook_hook_activation_accuracy="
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
