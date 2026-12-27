#!/usr/bin/env python3
"""bench_workflow_command_position — is workflow.py launched, or just an argument?

    python3 scripts/bench/bench_workflow_command_position.py --samples docs/experiments/E-542/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_command_position.py --broken   # rule-7 control

Probes:
  1. unquoted prose carrying an interpreter or wrapper before workflow.py (`echo python3 workflow.py complete --force`, `printf ... python3 -u workflow.py block`) stays silent and allowed in guard and audit
  2. real launcher chains (`sudo`, `sudo -u root`, `env FOO=1`, `uv run python`, `time python3`) still raise the guard threshold and audit mutation
  3. prefixed shell wrappers (`sudo bash -c`, `env FOO=1 sh -lc`, `nohup bash -lc`) are descended into for guard thresholds and audit notice/logging
  4. nested prefixed wrappers with inner assignments, `-u`, `py -3`, `python.exe` and shell options resolve to the inner workflow invocation
  5. read-only `status`/`next`/`list` and query-only `command -v` / `python3 --version` forms stay silent and allowed
  6. a prefixed wrapper around a successful `complete` triggers the reconcile cascade and full completion notice

`--broken` copies the plugin and restores the pre-fix workflow_cmd.py parser
whose command-position check looks only one token back (so `echo python3
workflow.py` false-positives and `uv run python` needs luck) and whose wrapper
check only inspects segment[0] (so `sudo bash -c` is missed).

The metric is `workflow_command_position_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_OLD_CMD_SOURCE = r'''"""Shell-token detection of real `workflow.py` CLI invocations.

Both the PostToolUse audit hook (E-536) and the PreToolUse workflow threshold
(E-537) need the same answer: is this command actually invoking workflow.py,
and which verb? A regex that demands `workflow.py <verb>` adjacency misses the
valid global-option spelling (`workflow.py --project-root DIR complete ...`)
and matches prose like `echo workflow.py complete`.

Parse with shlex punctuation-aware, split the command into list/pipeline
segments, accept workflow.py only in command position (start of a segment,
after an interpreter, or after an environment-assignment prefix), skip global
options before the verb, and descend into `bash -c`/`sh -c` wrapper scripts.
A compound command may invoke workflow.py more than once (`status && complete`,
E-539), so callers iterate :func:`invocations` rather than reading only the
first verb; each invocation carries its own arguments so `--force` is scoped to
the command that actually holds it. Dependency-free and fail-open so both
hooks can import it cheaply.
"""

from __future__ import annotations

import re

MUTATION_VERBS = frozenset({
    "complete", "block", "resume", "flag", "create", "adopt",
})

_INTERPRETERS = frozenset({
    "python", "python3", "uv", "env", "bash", "sh", "zsh", "py",
})
_SHELLS = frozenset({"bash", "sh", "zsh"})
_COMMAND_PREFIXES = frozenset({
    "&&", "||", ";", "|", "&", "(", "nohup", "time", "sudo", "command", "exec",
})
_PUNCTUATION = "();<>|&\n"
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_WRAPPER_DEPTH = 4


def _is_separator(token: str) -> bool:
    return bool(token) and all(ch in _PUNCTUATION for ch in token)


def _tokenize(command: str) -> list[str]:
    try:
        import shlex
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except Exception:
        return []


def _is_python_exe(base: str) -> bool:
    base = base.lower()
    if base in ("python.exe",):
        return True
    return base.startswith("python") and (
        len(base) == len("python") or base[len("python")].isdigit())


def _is_workflow_script(token: str) -> bool:
    """Exact script basename, so `myworkflow.py` is not mistaken for it."""
    return token.replace("\\", "/").rsplit("/", 1)[-1] == "workflow.py"


def _command_position(tokens: list[str], index: int) -> bool:
    """True when `tokens[index]` is in command position, not a quoted arg."""
    back = index - 1
    # `python3 -u workflow.py ...`: options sit between the interpreter and the
    # script, so look past dash-prefixed tokens before naming the interpreter.
    while back >= 0 and tokens[back].startswith("-") and not _is_separator(tokens[back]):
        back -= 1
    # `FOO=1 /path/workflow.py ...`: assignment prefixes precede the command.
    while back >= 0 and _ASSIGNMENT_RE.match(tokens[back]):
        back -= 1
    if back < 0:
        return True
    prev = tokens[back].replace("\\", "/")
    if prev in _COMMAND_PREFIXES:
        return True
    base = prev.rsplit("/", 1)[-1]
    return base in _INTERPRETERS or _is_python_exe(base)


def _segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if _is_separator(token):
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _verb_index(tokens: list[str], start: int) -> int | None:
    """Index of the first non-option token after workflow.py, or None."""
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token == "--project-root":
            index += 2
            continue
        if token.startswith("--project-root="):
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        return index
    return None


def verb_after(tokens: list[str], start: int) -> str:
    """First non-option token after workflow.py (global flags are skipped)."""
    index = _verb_index(tokens, start)
    return tokens[index] if index is not None else ""


def _wrapper_script(segment: list[str]) -> str | None:
    """Inner script of a `bash -c SCRIPT` / `sh -lc SCRIPT` wrapper segment."""
    if not segment:
        return None
    head = segment[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if head not in _SHELLS or head not in _INTERPRETERS:
        return None
    index = 1
    while index < len(segment):
        token = segment[index]
        if token == "--":
            return None
        if token.startswith("-") and "c" in token[1:] and not token.startswith("--"):
            if index + 1 < len(segment):
                return segment[index + 1]
            return None
        if token.startswith("-"):
            index += 1
            continue
        break
    return None


def _invocations_text(command: str, depth: int) -> list[dict]:
    found: list[dict] = []
    for segment in _segments(_tokenize(command)):
        inner = _wrapper_script(segment)
        if inner is not None and depth < _WRAPPER_DEPTH:
            found.extend(_invocations_text(inner, depth + 1))
            continue
        for index, token in enumerate(segment):
            if not _is_workflow_script(token):
                continue
            if not _command_position(segment, index):
                continue
            verb_idx = _verb_index(segment, index + 1)
            if verb_idx is None:
                continue
            found.append({
                "verb": segment[verb_idx],
                "args": segment[verb_idx + 1:],
            })
            break
    return found


def invocations(command: str) -> list[dict]:
    """Every real workflow.py invocation in `command`, in order.

    Each row is ``{"verb": str, "args": list[str]}`` where `args` are the tokens
    after the verb up to the segment boundary (e.g. `--force` belongs only to
    the invocation that carries it). Empty list when the command does not parse
    or never invokes workflow.py in command position.
    """
    text = str(command or "")
    if "workflow.py" not in text:
        return []
    return _invocations_text(text, 0)


def invoked_verb(command: str) -> str:
    """Verb of the first actual `workflow.py` shell invocation, or ""."""
    runs = invocations(command)
    return runs[0]["verb"] if runs else ""


def mutation_verb(command: str) -> str:
    """Verb of any workflow.py mutation call in `command`, or "" (E-539)."""
    for run in invocations(command):
        if run["verb"] in MUTATION_VERBS:
            return run["verb"]
    return ""
'''

_SEO_TOKENS = ("- ISSUE-001 broken\n"
               "MAP: src/app.py — demo\n"
               "FIX: fix A (score: 9)\n"
               "APPLIED: shipped\n"
               "RESULT: 100 — PASS\n")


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
        cmd_mod = hooks / "engine" / "modules" / "workflow_cmd.py"
        cmd_text = cmd_mod.read_text(encoding="utf-8")
        if ("def _resolve_command(" not in cmd_text
                or "def _python_script_index(" not in cmd_text
                or "def _shell_target(" not in cmd_text):
            raise AssertionError("workflow_cmd parser changed; update the bench control")
        cmd_mod.write_text(_OLD_CMD_SOURCE, encoding="utf-8")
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


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         "audit", "--runtime=claude"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _pre(plugin: pathlib.Path, root: pathlib.Path, project: pathlib.Path,
         command: str, *, runtime: str = "claude") -> dict:
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(project)
    env["METODOLOJI_RUNTIME"] = runtime
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"exit_code": 0},
    }
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"), "pre"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        return json.loads(proc.stdout or "{}")
    except ValueError:
        return {"_raw": proc.stdout, "_err": proc.stderr, "_rc": proc.returncode}


def _decision(out: dict) -> str:
    hso = out.get("hookSpecificOutput") or {}
    return str(hso.get("permissionDecision") or out.get("permissionDecision") or "")


def _reason(out: dict) -> str:
    hso = out.get("hookSpecificOutput") or {}
    return str(hso.get("permissionDecisionReason")
               or hso.get("additionalContext") or "")


def _ctx(data: dict) -> str:
    hso = data.get("hookSpecificOutput") or {}
    return str(hso.get("additionalContext") or "")


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _status(plugin: pathlib.Path, root: pathlib.Path, slug: str) -> dict:
    proc = _workflow(plugin, root, "status", "--slug", slug)
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {}


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _prepare(plugin: pathlib.Path, project: pathlib.Path,
             tokens: str = _SEO_TOKENS) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", tokens)


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _guard_probe(plugin: pathlib.Path, root: pathlib.Path,
                 project: pathlib.Path, cases) -> list[str]:
    failures = []
    for label, cmd, phrase in cases:
        out = _pre(plugin, root, project, cmd)
        if not (_decision(out) == "ask"
                and phrase in _reason(out)):
            failures.append(
                f"{label}={_decision(out)}:{_reason(out)!r}")
    return failures


def _probe_unquoted_launcher_args_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "unquoted launcher prose project")
    _prepare(plugin, project)
    guard_cases = (
        ("echo_python",
         "echo python3 workflow.py complete --slug seo --stage one --force", ""),
        ("printf_python_u",
         "printf '%s' python3 -u workflow.py block --slug seo --reason hold", ""),
        ("echo_assignment",
         "echo FOO=1 python3 workflow.py create --builtin seo-visibility --slug seo",
         ""),
        ("echo_uv_run",
         "echo uv run python workflow.py complete --slug seo --force", ""),
        ("wrapper_echo_python",
         "bash -c 'echo python3 workflow.py complete --slug seo --force'", ""),
    )
    failures = []
    for label, cmd, _phrase in guard_cases:
        out = _pre(plugin, root, project, cmd)
        if not (_decision(out) == "allow"
                and "Workflow threshold" not in _reason(out)):
            failures.append(f"guard_{label}={_decision(out)}:{_reason(out)!r}")
    audit_cases = (
        ("echo_python_audit",
         "echo python3 workflow.py complete --slug seo --stage one"),
        ("echo_sudo_python_audit",
         "echo sudo python3 workflow.py block --slug seo --reason hold"),
        ("wrapper_echo_audit",
         "bash -c 'echo python3 workflow.py create --builtin seo-visibility'"),
    )
    for label, cmd in audit_cases:
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": "python3 workflow.py complete --slug seo\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        if not (hook_proc.returncode == 0 and _sys(data) == ""
                and not _log_path(project).exists()):
            failures.append(
                f"audit_{label}=rc{hook_proc.returncode}:{_sys(data)!r}:"
                f"logged={_log_path(project).exists()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "all silent and allowed"


def _probe_real_launcher_chains_detected(root):
    plugin = _plugin_for(root)
    project = _project(root, "real launcher project")
    _prepare(plugin, project)
    guard_cases = (
        ("sudo_python",
         "sudo python3 /x/workflow.py complete --slug demo --stage one --force",
         "forcing a stage completion"),
        ("sudo_user_python",
         "sudo -u root python3 /x/workflow.py block --slug demo --reason hold",
         "blocking the run"),
        ("env_python",
         "env FOO=1 python3 /x/workflow.py create --builtin seo-visibility --slug demo",
         "declaring a workflow run"),
        ("uv_run_python",
         "uv run python /x/workflow.py complete --slug demo --stage one --force",
         "forcing a stage completion"),
        ("time_python",
         "time python3 /x/workflow.py complete --slug demo --stage one --force",
         "forcing a stage completion"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    script = _script(plugin)
    p = shlex.quote(str(project))
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    cmd = (f"sudo -u root python3 {script} --project-root {p} block "
           f"--slug seo --reason hold")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    if not (hook_proc.returncode == 0
            and "WORKFLOW 'seo' is blocked" in _sys(data)
            and _log_path(project).is_file()):
        failures.append(f"audit_sudo={hook_proc.returncode}:{_sys(data)!r}:"
                        f"logged={_log_path(project).is_file()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "launchers detected"


def _probe_prefixed_shell_wrappers_detected(root):
    plugin = _plugin_for(root)
    project = _project(root, "prefixed wrapper project")
    _prepare(plugin, project)
    guard_cases = (
        ("sudo_bash_block",
         'sudo bash -c "python3 workflow.py --project-root /p block '
         '--slug demo --reason hold"',
         "blocking the run"),
        ("env_sh_force",
         "env FOO=1 sh -lc 'python3 workflow.py --project-root /p complete "
         "--slug demo --stage one --force'",
         "forcing a stage completion"),
        ("nohup_bash_create",
         "nohup bash -lc 'python3 workflow.py --project-root /p create "
         "--builtin seo-visibility --slug demo'",
         "declaring a workflow run"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    script = _script(plugin)
    p = shlex.quote(str(project))
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    cmd = (f'sudo bash -c "python3 {script} --project-root {p} block '
           f'--slug seo --reason hold"')
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    if not (hook_proc.returncode == 0
            and "WORKFLOW 'seo' is blocked" in _sys(data)
            and _log_path(project).is_file()):
        failures.append(f"audit_wrapper={hook_proc.returncode}:{_sys(data)!r}:"
                        f"logged={_log_path(project).is_file()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "prefixed wrappers detected"


def _probe_nested_prefixed_wrapper_launch_chain(root):
    plugin = _plugin_for(root)
    project = _project(root, "nested wrapper project")
    _prepare(plugin, project)
    guard_cases = (
        ("sudo_env_bash_inner_assignment",
         'sudo env FOO=1 bash -lc "FOO=1 python3 -u workflow.py complete '
         '--slug demo --stage one --force"',
         "forcing a stage completion"),
        ("time_sudo_sh_inner_env_py",
         "time sudo sh -c 'env BAR=2 py -3 workflow.py block --slug demo "
         "--reason hold'",
         "blocking the run"),
        ("env_bash_norc_inner_py_exe",
         "env -i PATH=/usr/bin bash --norc -c 'python.exe workflow.py create "
         "--builtin seo-visibility --slug demo'",
         "declaring a workflow run"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "nested chains detected"


def _probe_readonly_and_query_forms_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "readonly launcher project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = (
        ("sudo_status",
         f"sudo python3 {script} --project-root {p} status --slug seo",
         f"sudo python3 {script} --project-root {p} status --slug seo"),
        ("sudo_user_next",
         f"sudo -u root python3 {script} --project-root {p} next --slug seo",
         f"sudo -u root python3 {script} --project-root {p} next --slug seo"),
        ("uv_run_status",
         f"uv run python {script} --project-root {p} status --slug seo",
         f"uv run python {script} --project-root {p} status --slug seo"),
        ("sudo_bash_status",
         f'sudo bash -c "python3 {script} --project-root {p} status --slug seo"',
         f'sudo bash -c "python3 {script} --project-root {p} status --slug seo"'),
        ("env_sh_list",
         f"env FOO=1 sh -lc 'python3 {script} --project-root {p} list'",
         f"env FOO=1 sh -lc 'python3 {script} --project-root {p} list'"),
        ("command_v_query",
         "command -v python3 workflow.py complete --slug seo --force",
         "command -v python3 workflow.py complete --slug seo --force"),
        ("python_version_query",
         "python3 --version workflow.py complete --slug seo --force",
         "python3 --version workflow.py complete --slug seo --force"),
    )
    failures = []
    for label, cmd, audit_cmd in cases:
        out = _pre(plugin, root, project, cmd)
        if not (_decision(out) == "allow"
                and "Workflow threshold" not in _reason(out)):
            failures.append(f"guard_{label}={_decision(out)}:{_reason(out)!r}")
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": audit_cmd},
            "tool_response": "workflow.py status\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        if not (hook_proc.returncode == 0 and _sys(data) == ""
                and not _log_path(project).exists()):
            failures.append(
                f"audit_{label}=rc{hook_proc.returncode}:{_sys(data)!r}:"
                f"logged={_log_path(project).exists()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "silent and allowed"


def _probe_prefixed_wrapper_complete_cascade_notice(root):
    plugin = _plugin_for(root)
    project = _project(root, "prefixed wrapper cascade project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = (f'sudo env FOO=1 bash -lc "python3 {script} --project-root {p} '
           f'complete --slug seo --stage analyze"')
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": complete.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (complete.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and "seo: map -> plan" in _ctx(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r} ctx={_ctx(data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_unquoted_launcher_args_silent,
    _probe_real_launcher_chains_detected,
    _probe_prefixed_shell_wrappers_detected,
    _probe_nested_prefixed_wrapper_launch_chain,
    _probe_readonly_and_query_forms_silent,
    _probe_prefixed_wrapper_complete_cascade_notice,
)

PROBE_NAMES = (
    "unquoted prose carrying an interpreter or wrapper before workflow.py (`echo python3 workflow.py complete --force`, `printf ... python3 -u workflow.py block`) stays silent and allowed in guard and audit",
    "real launcher chains (`sudo`, `sudo -u root`, `env FOO=1`, `uv run python`, `time python3`) still raise the guard threshold and audit mutation",
    "prefixed shell wrappers (`sudo bash -c`, `env FOO=1 sh -lc`, `nohup bash -lc`) are descended into for guard thresholds and audit notice/logging",
    "nested prefixed wrappers with inner assignments, `-u`, `py -3`, `python.exe` and shell options resolve to the inner workflow invocation",
    "read-only `status`/`next`/`list` and query-only `command -v` / `python3 --version` forms stay silent and allowed",
    "a prefixed wrapper around a successful `complete` triggers the reconcile cascade and full completion notice",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e542-command-position-"))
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
    print("workflow_command_position_accuracy="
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
