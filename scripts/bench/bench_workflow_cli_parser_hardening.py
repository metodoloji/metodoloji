#!/usr/bin/env python3
"""bench_workflow_cli_parser_hardening — shell spellings of workflow.py?

    python3 scripts/bench/bench_workflow_cli_parser_hardening.py --samples docs/experiments/E-540/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_cli_parser_hardening.py --broken   # rule-7 control

Probes:
  1. no-whitespace shell separators (`status;... block`, `status&&... complete --force`) are split and both the audit log/blocked notice and the guard threshold fire
  2. `bash -c` and `sh -lc` wrapper scripts containing workflow.py are descended into for audit logging and guard thresholds
  3. `python.exe`, `py -3` and environment-assignment prefixes are recognised as command-position invocations
  4. prose mentions, wrapper prose and a lookalike `myworkflow.py` script stay silent and allowed
  5. read-only compound and wrapped `status`/`next` calls keep the audit fast exit silent with no row and the guard allowed
  6. a no-whitespace compound with global options and full artifacts triggers the reconcile cascade and the complete turn notice

`--broken` copies the plugin and restores the pre-fix workflow_cmd.py parser
(shlex.split without punctuation tokens, no wrapper descent, no environment
assignment prefixes, no `py`/`python.exe` handling and suffix-only script
matching), so compact separators, wrappers, Windows/launcher spellings are
missed and a lookalike script false-positives.

The metric is `workflow_cli_parser_hardening_accuracy`.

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

Parse with shlex, split the command into list/pipeline segments, accept
workflow.py only in command position (start of a segment or after an
interpreter), and skip global options before the verb. A compound command may
invoke workflow.py more than once (`status && complete`, E-539), so callers
iterate :func:`invocations` rather than reading only the first verb; each
invocation carries its own arguments so `--force` is scoped to the command
that actually holds it. Dependency-free and fail-open so both hooks can import
it cheaply.
"""

from __future__ import annotations

MUTATION_VERBS = frozenset({
    "complete", "block", "resume", "flag", "create", "adopt",
})

_INTERPRETERS = frozenset({
    "python", "python3", "uv", "env", "bash", "sh", "zsh",
})
_COMMAND_PREFIXES = frozenset({
    "&&", "||", ";", "|", "(", "nohup", "time", "sudo", "command", "exec",
})
_SEPARATORS = frozenset({"&&", "||", ";", "|", "(", ")"})


def _command_position(tokens: list[str], index: int) -> bool:
    """True when `tokens[index]` is in command position, not a quoted arg."""
    if index == 0:
        return True
    back = index - 1
    # `python3 -u workflow.py ...`: options sit between the interpreter and the
    # script, so look past dash-prefixed tokens before naming the interpreter.
    while back >= 0 and tokens[back].startswith("-") and tokens[back] != "-":
        back -= 1
    if back < 0:
        return False
    prev = tokens[back].replace("\\", "/")
    if prev in _COMMAND_PREFIXES:
        return True
    base = prev.rsplit("/", 1)[-1]
    return base in _INTERPRETERS or _is_python_exe(base)


def _is_python_exe(base: str) -> bool:
    return base.startswith("python") and (
        len(base) == len("python") or base[len("python")].isdigit())


def _segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in _SEPARATORS:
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
    try:
        import shlex
        tokens = shlex.split(text, posix=True)
    except ValueError:
        return []
    found: list[dict] = []
    for segment in _segments(tokens):
        for index, token in enumerate(segment):
            if not token.replace("\\", "/").endswith("workflow.py"):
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
        if ("punctuation_chars=True" not in cmd_text
                or "def _wrapper_script(" not in cmd_text
                or "_is_workflow_script" not in cmd_text):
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
    return str(hso.get("permissionDecisionReason") or hso.get("additionalContext") or "")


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


def _probe_compact_separators_audit_and_guard(root):
    plugin = _plugin_for(root)
    project = _project(root, "compact separator project")
    _prepare(plugin, project)
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"python3 {script} --project-root {p} status --slug seo;"
           f"python3 {script} --project-root {p} block --slug seo --reason hold")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    forced = (f"python3 {script} --project-root {p} status --slug demo&&"
              f"python3 {script} --project-root {p} complete --slug demo "
              f"--stage one --force")
    out = _pre(plugin, root, project, forced)
    ok = (hook_proc.returncode == 0
          and status.get("status") == "blocked"
          and "WORKFLOW 'seo' is blocked" in _sys(data)
          and _log_path(project).is_file()
          and _decision(out) == "ask"
          and "forcing a stage completion" in _reason(out)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={status.get('status')} sys={_sys(data)!r} "
                f"logged={_log_path(project).is_file()} "
                f"dec={_decision(out)} reason={_reason(out)!r}")


def _probe_wrapper_scripts_audit_and_guard(root):
    plugin = _plugin_for(root)
    project = _project(root, "wrapper project")
    _prepare(plugin, project)
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    cmd = ('bash -c "python3 workflow.py --project-root /p status --slug seo && '
           'python3 workflow.py --project-root /p block --slug seo --reason hold"')
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    forced = ('bash -c "python3 workflow.py --project-root /p complete '
              '--slug demo --stage one --force"')
    out_forced = _pre(plugin, root, project, forced)
    created = ("sh -lc 'python3 workflow.py --project-root /p create "
               "--builtin seo-visibility --slug seo'")
    out_create = _pre(plugin, root, project, created)
    ok = (hook_proc.returncode == 0
          and status.get("status") == "blocked"
          and "WORKFLOW 'seo' is blocked" in _sys(data)
          and _log_path(project).is_file()
          and _decision(out_forced) == "ask"
          and "forcing a stage completion" in _reason(out_forced)
          and _decision(out_create) == "ask"
          and "declaring a workflow run" in _reason(out_create)
          and not list(_caller(root).iterdir()))
    return ok, (f"status={status.get('status')} sys={_sys(data)!r} "
                f"forced={_decision(out_forced)}/{_reason(out_forced)!r} "
                f"create={_decision(out_create)}/{_reason(out_create)!r}")


def _probe_interpreter_and_assignment_variants(root):
    plugin = _plugin_for(root)
    project = _project(root, "interpreter project")
    _prepare(plugin, project)
    blocked = _workflow(plugin, project, "block", "--slug", "seo",
                        "--reason", "hold")
    p = shlex.quote(str(project))
    cmd = (f"python.exe /x/workflow.py --project-root {p} status --slug seo && "
           f"python.exe /x/workflow.py --project-root {p} block --slug seo "
           f"--reason hold")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": blocked.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    py3 = ("py -3 /x/workflow.py complete --slug demo --stage one --force")
    out_py = _pre(plugin, root, project, py3)
    assigned = ("FOO=1 BAR=2 /x/workflow.py complete --slug demo "
                "--stage one --force")
    out_env = _pre(plugin, root, project, assigned)
    ok = (hook_proc.returncode == 0
          and status.get("status") == "blocked"
          and "WORKFLOW 'seo' is blocked" in _sys(data)
          and _log_path(project).is_file()
          and _decision(out_py) == "ask"
          and "forcing a stage completion" in _reason(out_py)
          and _decision(out_env) == "ask"
          and "forcing a stage completion" in _reason(out_env))
    return ok, (f"status={status.get('status')} logged={_log_path(project).is_file()} "
                f"py={_decision(out_py)}/{_reason(out_py)!r} "
                f"env={_decision(out_env)}/{_reason(out_env)!r}")


def _probe_prose_wrapper_and_lookalike_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "prose lookalike project")
    _prepare(plugin, project)
    guard_cases = (
        ("prose", 'echo "python3 workflow.py complete --slug seo --stage one --force"'),
        ("wrapper_prose", "bash -c 'echo workflow.py block --slug seo --reason hold'"),
        ("lookalike", "python3 /x/myworkflow.py complete --slug seo --stage one --force"),
    )
    failures = []
    for label, cmd in guard_cases:
        out = _pre(plugin, root, project, cmd)
        if not (_decision(out) == "allow"
                and "Workflow threshold" not in _reason(out)):
            failures.append(f"{label}_guard={_decision(out)}:{_reason(out)!r}")
    audit_cases = (
        ("prose_audit", 'echo "workflow.py complete --slug seo"'),
        ("wrapper_prose_audit", "bash -c 'echo workflow.py block --slug seo --reason hold'"),
        ("lookalike_audit", "python3 /x/myworkflow.py complete --slug seo --stage one"),
    )
    for label, cmd in audit_cases:
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": "workflow.py complete --slug seo\n",
        }
        hook_proc, data = _audit(plugin, project, payload)
        if not (hook_proc.returncode == 0 and _sys(data) == ""
                and not _log_path(project).exists()):
            failures.append(f"{label}={_sys(data)!r} logged={_log_path(project).exists()}")
    return not failures, "; ".join(failures) if failures else "all silent"


def _probe_readonly_fast_exit_preserved(root):
    plugin = _plugin_for(root)
    project = _project(root, "readonly parser project")
    _prepare(plugin, project)
    script = _script(plugin)
    p = shlex.quote(str(project))
    cases = (
        ("compact", f"python3 {script} --project-root {p} status --slug seo;"
                    f"python3 {script} --project-root {p} next --slug seo"),
        ("wrapped", 'bash -c "python3 workflow.py --project-root /p status --slug seo"'),
    )
    failures = []
    for label, cmd in cases:
        payload = {
            "cwd": str(project), "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "tool_response": '{"ok": true, "status": "active"}\n',
        }
        hook_proc, data = _audit(plugin, project, payload)
        out = _pre(plugin, root, project, cmd)
        if not (hook_proc.returncode == 0 and _sys(data) == ""
                and not _log_path(project).exists()
                and _decision(out) == "allow"
                and "Workflow threshold" not in _reason(out)):
            failures.append(f"{label}:sys={_sys(data)!r},"
                            f"logged={_log_path(project).exists()},"
                            f"dec={_decision(out)},{_reason(out)!r}")
    return not failures, "; ".join(failures) if failures else "silent and allowed"


def _probe_global_option_compound_cascade(root):
    plugin = _plugin_for(root)
    project = _project(root, "global compound project")
    _prepare(plugin, project)
    proc = _workflow(plugin, project, "complete", "--slug", "seo",
                     "--stage", "analyze")
    script = _script(plugin)
    p = shlex.quote(str(project))
    cmd = (f"cd {p};python3 {script} --project-root {p} status --slug seo&&"
           f"python3 {script} --project-root {p} complete --slug seo "
           f"--stage analyze")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": proc.stdout,
    }
    hook_proc, data = _audit(plugin, project, payload)
    status = _status(plugin, project, "seo")
    expected = ("workflow 'seo' completed "
                "(analyze -> map -> plan -> apply -> test -> completed)")
    ok = (hook_proc.returncode == 0
          and status.get("status") == "completed"
          and expected in _sys(data)
          and "seo: map -> plan" in _ctx(data)
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"status={status.get('status')} sys={_sys(data)!r} "
                f"ctx={_ctx(data)!r} logged={_log_path(project).is_file()}")


PROBES = (
    _probe_compact_separators_audit_and_guard,
    _probe_wrapper_scripts_audit_and_guard,
    _probe_interpreter_and_assignment_variants,
    _probe_prose_wrapper_and_lookalike_silent,
    _probe_readonly_fast_exit_preserved,
    _probe_global_option_compound_cascade,
)

PROBE_NAMES = (
    "no-whitespace shell separators (`status;... block`, `status&&... complete --force`) are split and both the audit log/blocked notice and the guard threshold fire",
    "`bash -c` and `sh -lc` wrapper scripts containing workflow.py are descended into for audit logging and guard thresholds",
    "`python.exe`, `py -3` and environment-assignment prefixes are recognised as command-position invocations",
    "prose mentions, wrapper prose and a lookalike `myworkflow.py` script stay silent and allowed",
    "read-only compound and wrapped `status`/`next` calls keep the audit fast exit silent with no row and the guard allowed",
    "a no-whitespace compound with global options and full artifacts triggers the reconcile cascade and the complete turn notice",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e540-cli-parser-"))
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
    print("workflow_cli_parser_hardening_accuracy="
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
