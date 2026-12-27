#!/usr/bin/env python3
"""bench_workflow_shell_context_launchers — are wrapped and grammar-introduced workflow CLI calls seen?

    python3 scripts/bench/bench_workflow_shell_context_launchers.py --samples docs/experiments/E-545/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_shell_context_launchers.py --broken   # rule-7 control

Probes:
  1. resource launchers (`timeout 30`, `nice -n 10`, `stdbuf -o0`) raise guard thresholds and audit a wrapped successful `complete`
  2. shell reserved words introducing a command (`then`, `do`, `!`, `{`, `if ...`) raise guard thresholds and audit a wrapped block notice
  3. backtick command substitution around a workflow invocation raises guard thresholds and audits a wrapped successful `complete`
  4. resource launchers compose with shell wrappers, env prefixes, uv and sudo chains for guard thresholds
  5. hidden stdout through a timeout + shell wrapper (`exit_code` 0) resolves the inner complete and cascades the full chain
  6. wrapped prose, single-quoted command text, missing timeout durations, grep arguments and read-only wrapped statuses stay silent and allowed in guard and audit

`--broken` copies the plugin and restores the pre-E-545 workflow_cmd.py parser
without timeout/nice/stdbuf launchers, shell reserved-word skipping or backtick
tokenization.

The metric is `workflow_shell_context_launchers_accuracy`.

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
segments, accept workflow.py only when the segment's launch head resolves to it
(direct command word, after assignment/launcher prefixes such as `sudo`/`env`
with their options, as a python/uv script, or as the inner script of a
`bash -c`/`sh -c` wrapper reached through those prefixes, E-542), skip global
options before the verb, and descend into wrapper scripts. A compound command
may invoke workflow.py more than once (`status && complete`, E-539), so callers
iterate :func:`invocations` rather than reading only the first verb; each
invocation carries its own arguments so `--force` is scoped to the command that
actually holds it. Dependency-free and fail-open so both hooks can import it
cheaply.
"""

from __future__ import annotations

import re

MUTATION_VERBS = frozenset({
    "complete", "block", "resume", "flag", "create", "adopt",
})

_SHELLS = frozenset({"bash", "sh", "zsh"})
_LAUNCH_PREFIXES = frozenset({
    "sudo", "env", "command", "exec", "time", "nohup",
})
_PUNCTUATION = "();<>|&\n"
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_WRAPPER_DEPTH = 4
_PYTHON_VALUE_OPTS = frozenset({
    "-W", "-X", "-Q", "--check-hash-based-pycs",
})
_SUDO_VALUE_OPTS = frozenset({
    "-a", "-c", "-C", "-D", "-g", "-p", "-r", "-t", "-T", "-u", "-U",
})
_SUDO_LONG_VALUE_OPTS = frozenset({
    "--user", "--group", "--host", "--prompt", "--chdir", "--role", "--type",
    "--command-timeout", "--other-user", "--close-from",
})
_ENV_VALUE_OPTS = frozenset({"-u", "-C", "-S"})
_ENV_LONG_VALUE_OPTS = frozenset({"--unset", "--chdir", "--split-string"})
_UV_GLOBAL_VALUE_OPTS = frozenset({
    "--directory", "--project", "--config-file", "--cache-dir", "--python",
    "--python-preference", "--color", "--link-mode", "--resolution",
    "--prerelease", "--exclude-newer", "--index", "--index-url",
    "--default-index", "--find-links", "--constraints", "--overrides",
})
_UV_RUN_VALUE_OPTS = frozenset({
    "--with", "--with-editable", "--with-requirements", "--extra", "--group",
    "--package", "--script", "--from", "--module", "--env-file",
    "--refresh-package", "--only-group", "--python", "--directory",
    "--project", "--config-file", "--cache-dir", "--index", "--index-url",
    "--default-index", "--find-links", "--constraints", "--overrides",
    "--resolution", "--prerelease", "--exclude-newer", "--link-mode",
    "--color", "--python-preference",
})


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


def _command_base(token: str) -> str:
    return token.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _skip_assignments(tokens: list[str], index: int) -> int:
    while index < len(tokens) and _ASSIGNMENT_RE.match(tokens[index]):
        index += 1
    return index


def _skip_options(
    tokens: list[str],
    index: int,
    *,
    value_opts: frozenset[str] = frozenset(),
    long_value_opts: frozenset[str] = frozenset(),
) -> int:
    """Skip dash options starting at `index`; returns the next token index."""
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            return index + 1
        if not token.startswith("-") or token == "-":
            break
        if token in value_opts or token in long_value_opts:
            index += 2
        else:
            index += 1
    return index


def _shell_target(tokens: list[str], start: int):
    """Shell wrapper target after a shell command word.

    Returns ("command", inner_script) for `-c`/`-lc`, ("script", index) for a
    shell script file argument, or None when the shell has no target.
    """
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            index += 1
            if index < len(tokens):
                return ("script", index)
            return None
        if token.startswith("-") and token != "-":
            if token.startswith("--"):
                if token in ("--rcfile", "--init-file"):
                    index += 2
                    continue
                if token.startswith(("--rcfile=", "--init-file=")):
                    index += 1
                    continue
                index += 1
                continue
            flags = token[1:]
            if flags in ("o", "O"):
                index += 2
                continue
            if "c" in flags:
                if index + 1 < len(tokens):
                    return ("command", tokens[index + 1])
                return None
            index += 1
            continue
        return ("script", index)
    return None


def _python_script_index(tokens: list[str], start: int) -> int | None:
    """Index of the script a python launcher runs, or None for -c/-m/help."""
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            index += 1
            break
        if token == "-" or not token.startswith("-"):
            break
        if token in ("-V", "--version", "-h", "--help"):
            return None
        if token.startswith("--"):
            if token == "--check-hash-based-pycs":
                index += 2
            else:
                index += 1
            continue
        flags = token[1:]
        if "c" in flags or "m" in flags:
            return None
        if token in _PYTHON_VALUE_OPTS:
            index += 2
            continue
        index += 1
    return index if index < len(tokens) else None


def _prefix_command_index(
    tokens: list[str], base: str, start: int
) -> int | None:
    """Index of the command word a launcher prefix introduces, or None."""
    if base == "sudo":
        index = _skip_options(
            tokens, start, value_opts=_SUDO_VALUE_OPTS,
            long_value_opts=_SUDO_LONG_VALUE_OPTS)
        return _skip_assignments(tokens, index)
    if base == "env":
        index = start
        while index < len(tokens):
            token = tokens[index]
            if token == "--":
                index += 1
                break
            if token in _ENV_VALUE_OPTS or token in _ENV_LONG_VALUE_OPTS:
                index += 2
                continue
            if token.startswith("-") and token != "-":
                index += 1
                continue
            break
        return _skip_assignments(tokens, index)
    if base == "command":
        index = start
        while index < len(tokens):
            token = tokens[index]
            if token == "--":
                index += 1
                break
            if token.startswith("-") and token != "-":
                if not token.startswith("--") and (
                        "v" in token[1:] or "V" in token[1:]):
                    return None
                index += 1
                continue
            break
        return _skip_assignments(tokens, index)
    if base == "exec":
        index = start
        while index < len(tokens):
            token = tokens[index]
            if token == "--":
                index += 1
                break
            if token == "-a":
                index += 2
                continue
            if token.startswith("-") and token != "-":
                index += 1
                continue
            break
        return _skip_assignments(tokens, index)
    if base == "time":
        index = start
        while index < len(tokens):
            token = tokens[index]
            if token == "--":
                index += 1
                break
            if token in ("-f", "-o"):
                index += 2
                continue
            if token.startswith("-") and token != "-":
                index += 1
                continue
            break
        return _skip_assignments(tokens, index)
    if base == "nohup":
        return _skip_assignments(tokens, start)
    return None


def _workflow_resolution(tokens: list[str], script_index: int | None):
    if script_index is None or script_index >= len(tokens):
        return None
    if not _is_workflow_script(tokens[script_index]):
        return None
    verb_idx = _verb_index(tokens, script_index + 1)
    if verb_idx is None:
        return None
    return {
        "kind": "workflow",
        "verb": tokens[verb_idx],
        "args": tokens[verb_idx + 1:],
    }


def _resolve_uv(tokens: list[str], start: int, depth: int):
    index = _skip_options(
        tokens, start, long_value_opts=_UV_GLOBAL_VALUE_OPTS)
    if index >= len(tokens):
        return None
    if tokens[index] == "run":
        run_index = _skip_options(
            tokens, index + 1, long_value_opts=_UV_RUN_VALUE_OPTS)
        if run_index < len(tokens) and tokens[run_index] == "--":
            run_index += 1
        return _resolve_command(tokens, run_index, depth)
    return _resolve_command(tokens, index, depth)


def _resolve_command(tokens: list[str], index: int = 0, depth: int = 0):
    """Resolve the launch head at `tokens[index]` to workflow/wrapper/None."""
    index = _skip_assignments(tokens, index)
    if index >= len(tokens):
        return None
    word = tokens[index]
    if _is_workflow_script(word):
        return _workflow_resolution(tokens, index)
    base = _command_base(word)
    if base in _SHELLS:
        target = _shell_target(tokens, index + 1)
        if target is None:
            return None
        kind, value = target
        if kind == "command":
            if depth < _WRAPPER_DEPTH:
                return {"kind": "wrapper", "script": value}
            return None
        return _workflow_resolution(tokens, value)
    if base == "py" or _is_python_exe(base):
        script_index = _python_script_index(tokens, index + 1)
        return _workflow_resolution(tokens, script_index)
    if base == "uv":
        return _resolve_uv(tokens, index + 1, depth)
    if base in _LAUNCH_PREFIXES:
        next_index = _prefix_command_index(tokens, base, index + 1)
        if next_index is None:
            return None
        return _resolve_command(tokens, next_index, depth)
    return None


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
    """Inner script of a command-position shell wrapper (`[sudo] bash -c SCRIPT`)."""
    if not segment:
        return None
    resolved = _resolve_command(segment, 0, 0)
    if resolved and resolved.get("kind") == "wrapper":
        return resolved.get("script")
    return None


def _invocations_text(command: str, depth: int) -> list[dict]:
    found: list[dict] = []
    for segment in _segments(_tokenize(command)):
        resolved = _resolve_command(segment, 0, depth)
        if not resolved:
            continue
        if resolved.get("kind") == "wrapper":
            found.extend(_invocations_text(
                str(resolved.get("script") or ""), depth + 1))
            continue
        if resolved.get("kind") == "workflow":
            found.append({
                "verb": resolved["verb"],
                "args": resolved["args"],
            })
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
        if "def _skip_command_words(" not in cmd_text:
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


def _prepare(plugin: pathlib.Path, project: pathlib.Path) -> None:
    _workflow(plugin, project, "create", "--builtin", "seo-visibility",
              "--slug", "seo")
    _write_file(project / "issues.md", _SEO_TOKENS)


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


def _probe_resource_launchers_detected(root):
    plugin = _plugin_for(root)
    project = _project(root, "resource launcher project")
    _prepare(plugin, project)
    guard_cases = (
        ("timeout_force",
         "timeout 30 python3 /x/workflow.py complete --slug demo --stage one --force",
         "forcing a stage completion"),
        ("timeout_nice_block",
         "timeout -s KILL -k 5s 30s nice -n 10 python3 /x/workflow.py block "
         "--slug demo --reason hold",
         "blocking the run"),
        ("stdbuf_create",
         "stdbuf -o0 python3 /x/workflow.py create --builtin seo-visibility "
         "--slug demo",
         "declaring a workflow run"),
        ("nice_timeout_force",
         "nice -n 10 timeout 20 python3 /x/workflow.py complete --slug demo "
         "--stage one --force",
         "forcing a stage completion"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    script = _script(plugin)
    p = shlex.quote(str(project))
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = (f"timeout 30 nice -n 10 python3 {script} --project-root {p} "
           f"complete --slug seo --stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": complete.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    if not (complete.returncode == 0
            and hook_proc.returncode == 0
            and state.get("status") == "completed"
            and expected in _sys(data)
            and _log_path(project).is_file()):
        failures.append(f"audit_timeout={hook_proc.returncode}:"
                        f"{state.get('status')}:{_sys(data)!r}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "resource launchers detected"


def _probe_shell_reserved_contexts_detected(root):
    plugin = _plugin_for(root)
    project = _project(root, "reserved context project")
    _prepare(plugin, project)
    guard_cases = (
        ("then_force",
         "if true; then python3 /x/workflow.py complete --slug demo "
         "--stage one --force; fi",
         "forcing a stage completion"),
        ("do_block",
         "for s in demo; do python3 /x/workflow.py block --slug demo "
         "--reason hold; done",
         "blocking the run"),
        ("bang_create",
         "! python3 /x/workflow.py create --builtin seo-visibility --slug demo",
         "declaring a workflow run"),
        ("brace_force",
         "{ python3 /x/workflow.py complete --slug demo --stage one --force; }",
         "forcing a stage completion"),
        ("if_condition_force",
         "if python3 /x/workflow.py complete --slug demo --stage one --force; "
         "then echo ok; fi",
         "forcing a stage completion"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    script = _script(plugin)
    p = shlex.quote(str(project))
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    cmd = (f"if true; then python3 {script} --project-root {p} block "
           f"--slug seo --reason hold; fi")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    if not (hook_proc.returncode == 0
            and "WORKFLOW 'seo' is blocked" in _sys(data)
            and _log_path(project).is_file()):
        failures.append(f"audit_then={hook_proc.returncode}:{_sys(data)!r}:"
                        f"logged={_log_path(project).is_file()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "reserved words detected"


def _probe_backtick_substitution_detected(root):
    plugin = _plugin_for(root)
    project = _project(root, "backtick project")
    _prepare(plugin, project)
    guard_cases = (
        ("backtick_force",
         "echo `python3 /x/workflow.py complete --slug demo --stage one --force`",
         "forcing a stage completion"),
        ("assignment_backtick_create",
         "out=`python3 /x/workflow.py create --builtin seo-visibility --slug demo`",
         "declaring a workflow run"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    script = _script(plugin)
    p = shlex.quote(str(project))
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = (f"out=`python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze`")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": complete.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    if not (complete.returncode == 0
            and hook_proc.returncode == 0
            and state.get("status") == "completed"
            and expected in _sys(data)
            and _log_path(project).is_file()):
        failures.append(f"audit_backtick={hook_proc.returncode}:"
                        f"{state.get('status')}:{_sys(data)!r}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "backticks detected"


def _probe_launcher_wrapper_chains_resolve(root):
    plugin = _plugin_for(root)
    project = _project(root, "launcher wrapper chains project")
    _prepare(plugin, project)
    guard_cases = (
        ("timeout_bash_force",
         "timeout 30 bash -c 'python3 /x/workflow.py complete --slug demo "
         "--stage one --force'",
         "forcing a stage completion"),
        ("nice_env_sh_block",
         'nice -n 10 env FOO=1 sh -lc "python3 /x/workflow.py block '
         '--slug demo --reason hold"',
         "blocking the run"),
        ("timeout_uv_create",
         "timeout 30 uv run python /x/workflow.py create --builtin "
         "seo-visibility --slug demo",
         "declaring a workflow run"),
        ("stdbuf_sudo_bash_force",
         "stdbuf -o0 sudo -u root bash --norc -c 'python3 /x/workflow.py "
         "complete --slug demo --stage one --force'",
         "forcing a stage completion"),
    )
    failures = _guard_probe(plugin, root, project, guard_cases)
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "launcher wrapper chains resolved"


def _probe_hidden_timeout_wrapper_cascades(root):
    plugin = _plugin_for(root)
    project = _project(root, "hidden timeout wrapper project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    complete = _workflow(plugin, project, "complete", "--slug", "seo",
                         "--stage", "analyze")
    cmd = (f'timeout 30 bash -c "python3 {script} --project-root {p} complete '
           f'--slug seo --stage analyze > /dev/null"')
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": {"exit_code": 0, "stdout": ""},
    }
    hook_proc, data = _audit(plugin, project, payload)
    state = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (complete.returncode == 0
          and hook_proc.returncode == 0
          and state.get("status") == "completed"
          and expected in _sys(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={complete.returncode} status={state.get('status')} "
                f"sys={_sys(data)!r}")


def _probe_wrapped_prose_and_readonly_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "wrapped prose silent project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    silent_cases = (
        ("timeout_echo",
         "timeout 30 echo python3 workflow.py complete --slug seo --force"),
        ("nice_printf",
         "nice -n 10 printf '%s' python3 workflow.py block --slug seo --reason hold"),
        ("stdbuf_echo",
         "stdbuf -o0 echo uv run python workflow.py create --builtin seo-visibility"),
        ("quoted_timeout",
         "echo 'timeout 30 python3 workflow.py complete --slug seo --stage one --force'"),
        ("single_quoted_backtick",
         "echo '`python3 workflow.py complete --slug seo --force`'"),
        ("missing_duration",
         "timeout python3 workflow.py complete --slug seo --stage one"),
        ("grep_argument",
         "timeout 30 grep workflow.py complete"),
        ("timeout_status",
         f"timeout 30 python3 {script} --project-root {p} status --slug seo"),
        ("braces_status",
         f"{{ python3 {script} --project-root {p} status --slug seo; }}"),
        ("backtick_status",
         f"echo `python3 {script} --project-root {p} status --slug seo`"),
    )
    failures = []
    for label, cmd in silent_cases:
        out = _pre(plugin, root, project, cmd)
        if not (_decision(out) == "allow"
                and "Workflow threshold" not in _reason(out)):
            failures.append(f"guard_{label}={_decision(out)}:{_reason(out)!r}")
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": "workflow.py status\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        if not (hook_proc.returncode == 0 and _sys(data) == ""
                and not _log_path(project).exists()):
            failures.append(
                f"audit_{label}=rc{hook_proc.returncode}:{_sys(data)!r}:"
                f"logged={_log_path(project).exists()}")
    ok = not failures and not list(_caller(root).iterdir())
    return ok, "; ".join(failures) if failures else "all silent and allowed"


PROBES = (
    _probe_resource_launchers_detected,
    _probe_shell_reserved_contexts_detected,
    _probe_backtick_substitution_detected,
    _probe_launcher_wrapper_chains_resolve,
    _probe_hidden_timeout_wrapper_cascades,
    _probe_wrapped_prose_and_readonly_silent,
)

PROBE_NAMES = (
    "resource launchers (`timeout 30`, `nice -n 10`, `stdbuf -o0`) raise guard thresholds and audit a wrapped successful `complete`",
    "shell reserved words introducing a command (`then`, `do`, `!`, `{`, `if ...`) raise guard thresholds and audit a wrapped block notice",
    "backtick command substitution around a workflow invocation raises guard thresholds and audits a wrapped successful `complete`",
    "resource launchers compose with shell wrappers, env prefixes, uv and sudo chains for guard thresholds",
    "hidden stdout through a timeout + shell wrapper (`exit_code` 0) resolves the inner complete and cascades the full chain",
    "wrapped prose, single-quoted command text, missing timeout durations, grep arguments and read-only wrapped statuses stay silent and allowed in guard and audit",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e545-shell-launchers-"))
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
    print("workflow_shell_context_launchers_accuracy="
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
