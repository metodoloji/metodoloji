"""Shell-token detection of real `workflow.py` CLI invocations.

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
