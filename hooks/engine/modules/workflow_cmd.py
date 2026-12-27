"""Shell-token detection of real `workflow.py` CLI invocations.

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
