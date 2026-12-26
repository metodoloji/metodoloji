"""Shell-token detection of real `workflow.py` CLI invocations.

Both the PostToolUse audit hook (E-536) and the PreToolUse workflow threshold
(E-537) need the same answer: is this command actually invoking workflow.py,
and which verb? A regex that demands `workflow.py <verb>` adjacency misses the
valid global-option spelling (`workflow.py --project-root DIR complete ...`)
and matches prose like `echo workflow.py complete`.

Parse with shlex, accept workflow.py only in command position (start of a
pipeline/list segment or after an interpreter), and skip global options before
the verb. Dependency-free and fail-open so both hooks can import it cheaply.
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


def _command_position(tokens: list[str], index: int) -> bool:
    """True when `tokens[index]` is in command position, not a quoted arg."""
    if index == 0:
        return True
    prev = tokens[index - 1].replace("\\", "/")
    if prev in _COMMAND_PREFIXES:
        return True
    base = prev.rsplit("/", 1)[-1]
    return (base in _INTERPRETERS
            or _is_python_exe(base))


def _is_python_exe(base: str) -> bool:
    return base.startswith("python") and (
        len(base) == len("python") or base[len("python")].isdigit())


def verb_after(tokens: list[str], start: int) -> str:
    """First non-option token after workflow.py (global flags are skipped)."""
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
        return token
    return ""


def invoked_verb(command: str) -> str:
    """Verb of an actual `workflow.py` shell invocation, or ""."""
    text = str(command or "")
    if "workflow.py" not in text:
        return ""
    try:
        import shlex
        tokens = shlex.split(text, posix=True)
    except ValueError:
        return ""
    for index, token in enumerate(tokens):
        if not token.replace("\\", "/").endswith("workflow.py"):
            continue
        if not _command_position(tokens, index):
            continue
        verb = verb_after(tokens, index + 1)
        if verb:
            return verb
    return ""


def mutation_verb(command: str) -> str:
    """Verb of a workflow.py mutation call (`complete`/...), or ""."""
    verb = invoked_verb(str(command or ""))
    return verb if verb in MUTATION_VERBS else ""
