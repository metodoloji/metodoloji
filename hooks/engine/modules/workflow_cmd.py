"""Shell-token detection of real `workflow.py` CLI invocations.

Both the PostToolUse audit hook (E-536) and the PreToolUse workflow threshold
(E-537) need the same answer: is this command actually invoking workflow.py,
and which verb? A regex that demands `workflow.py <verb>` adjacency misses the
valid global-option spelling (`workflow.py --project-root DIR complete ...`)
and matches prose like `echo workflow.py complete`.

Parse with shlex punctuation-aware, split the command into list/pipeline
segments, accept workflow.py only when the segment's launch head resolves to it
(direct command word, after assignment/launcher prefixes such as `sudo`/`env`
with their options, as a python/uv script, or as the inner script of a
`bash -c`/`sh -c` wrapper reached through those prefixes, E-542), also accept
resource launchers (`timeout`, `nice`, `stdbuf`), shell reserved words that
introduce a command (`then`, `do`, `{`, `!`), backtick substitutions and
active `$()`/backtick substitutions inside double-quoted strings (E-545/E-546),
skip global options before the verb, and descend into wrapper scripts.
A compound command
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
    "timeout", "nice", "stdbuf",
})
_SHELL_RESERVED = frozenset({
    "if", "then", "elif", "else", "while", "until", "do", "done",
    "fi", "esac", "!", "{", "}",
})
_PUNCTUATION = "();<>|&\n`"
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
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
_TIMEOUT_VALUE_OPTS = frozenset({"-s", "-k"})
_TIMEOUT_LONG_VALUE_OPTS = frozenset({"--signal", "--kill-after"})
_TIMEOUT_FLAG_OPTS = frozenset({
    "--preserve-status", "--foreground", "-v", "--verbose",
})
_STDBUF_VALUE_OPTS = frozenset({"-i", "-o", "-e"})
_STDBUF_LONG_VALUE_OPTS = frozenset({"--input", "--output", "--error"})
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


def _collect_backtick(text: str, start: int):
    """Inner text and end index of a backtick substitution, or None."""
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "`":
            return text[start + 1:index], index + 1
        index += 1
    return None


def _collect_dollar_paren(text: str, paren: int):
    """Inner text and end index of `$(...)`, or None when unbalanced."""
    depth = 0
    index = paren
    quote = ""
    while index < len(text):
        ch = text[index]
        if quote == "'":
            if ch == "'":
                quote = ""
            index += 1
            continue
        if quote == '"':
            if ch == "\\":
                index += 2
                continue
            if ch == '"':
                quote = ""
            index += 1
            continue
        if ch == "\\":
            index += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            index += 1
            continue
        if ch == "`":
            found = _collect_backtick(text, index)
            if found is None:
                return None
            index = found[1]
            continue
        if ch == "(":
            depth += 1
            index += 1
            continue
        if ch == ")":
            depth -= 1
            if depth == 0:
                return text[paren + 1:index], index + 1
            index += 1
            continue
        index += 1
    return None


def _expose_quoted_substitutions(command: str, depth: int = 0) -> str:
    """Lift active `$()`/backtick substitutions out of double-quoted strings.

    shlex keeps a quoted string as one token, so `echo "$(workflow.py ...)"`
    hid a real invocation while the same substitution unquoted was parsed.
    Splice the inner command into the token stream between separators so the
    normal segment resolver sees it in source order; single-quoted and escaped
    substitutions stay literal text (E-546).
    """
    if depth >= _WRAPPER_DEPTH or not command:
        return command
    out: list[str] = []
    index = 0
    length = len(command)
    while index < length:
        ch = command[index]
        if ch == "\\":
            out.append(command[index:index + 2])
            index += 2
            continue
        if ch == "'":
            end = command.find("'", index + 1)
            if end == -1:
                out.append(command[index:])
                break
            out.append(command[index:end + 1])
            index = end + 1
            continue
        if ch != '"':
            out.append(ch)
            index += 1
            continue
        out.append('"')
        index += 1
        while index < length:
            inner_ch = command[index]
            if inner_ch == "\\":
                out.append(command[index:index + 2])
                index += 2
                continue
            if inner_ch == '"':
                out.append('"')
                index += 1
                break
            found = None
            if inner_ch == "`":
                found = _collect_backtick(command, index)
            elif (inner_ch == "$" and index + 1 < length
                  and command[index + 1] == "("):
                found = _collect_dollar_paren(command, index + 1)
            if found is not None:
                inner, end = found
                out.append('";')
                out.append(_expose_quoted_substitutions(inner, depth + 1))
                out.append(';"')
                index = end
                continue
            out.append(inner_ch)
            index += 1
    return "".join(out)


def _tokenize(command: str) -> list[str]:
    try:
        import shlex
        exposed = _expose_quoted_substitutions(command)
        lexer = shlex.shlex(exposed, posix=True, punctuation_chars=_PUNCTUATION)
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


def _skip_command_words(tokens: list[str], index: int) -> int:
    """Skip assignments and shell reserved words introducing a command."""
    while index < len(tokens):
        token = tokens[index]
        if _ASSIGNMENT_RE.match(token) or token in _SHELL_RESERVED:
            index += 1
            continue
        break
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
    if base == "timeout":
        index = _skip_options(
            tokens, start, value_opts=_TIMEOUT_VALUE_OPTS,
            long_value_opts=_TIMEOUT_LONG_VALUE_OPTS)
        if index >= len(tokens):
            return None
        duration = tokens[index]
        if not _DURATION_RE.match(duration):
            return None
        return _skip_assignments(tokens, index + 1)
    if base == "nice":
        index = _skip_options(
            tokens, start, value_opts=frozenset({"-n"}),
            long_value_opts=frozenset({"--adjustment"}))
        return _skip_assignments(tokens, index)
    if base == "stdbuf":
        index = _skip_options(
            tokens, start, value_opts=_STDBUF_VALUE_OPTS,
            long_value_opts=_STDBUF_LONG_VALUE_OPTS)
        return _skip_assignments(tokens, index)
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
    index = _skip_command_words(tokens, index)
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
