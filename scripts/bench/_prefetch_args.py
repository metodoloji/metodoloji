"""Reading a `git diff` argv the way the caller meant it, not by index.

Two benches asked "which commit, which pathspec?" of the same argv and both
answered it positionally (`args[2]`, `args[4:]`). Adding `--no-renames` (E-294)
moved every flag one slot and turned both into false REDs — the instruments
measured the SPELLING of the command, not the question it asks. The question is
carried by the tokens themselves:

  * the range is the token holding ``..HEAD``;
  * the pathspec is what follows the ``--`` separator, and nothing when there is
    no separator.

Both readers now derive that, so a flag added to the ask cannot make a healthy
tree look broken. This module is not a bench itself.

Not a second owner of what a scope means (E-291): this reads the argv a caller
already built, it does not decide which paths a scope covers.
"""

from __future__ import annotations


def diff_commit(args) -> str:
    """The ``C`` of a ``git diff ... C..HEAD [-- paths...]`` argv, or ``""``."""
    for token in args:
        text = str(token)
        if "..HEAD" in text:
            return text.split("..", 1)[0]
    return ""


def diff_pathspec(args) -> tuple[str, ...]:
    """The pathspec of a ``git diff ... -- paths...`` argv; ``()`` for the tree."""
    tokens = [str(token) for token in args]
    if "--" not in tokens:
        return ()
    return tuple(tokens[tokens.index("--") + 1:])


def diff_key(args) -> tuple[str, tuple[str, ...]]:
    """(commit, pathspec) — one diff question's identity."""
    return diff_commit(args), diff_pathspec(args)
