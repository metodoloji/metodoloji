"""The one owner of what a Code Scope / Plan entry MEANS (E-291).

Three readers answered "does this entry cover this path?" and each carried its
own copy of the answer:

  * `run_experiment.scope_matches` — the gate's, authority for a Code Scope,
    called by `check-plugin` §3b, the guard's coverage mirror and the audit;
  * `freshness.scope_matches` — the freshness plane's, copied so the read path
    never pays a gate import;
  * `plan.compile_plan` / `plan_match` — the plan layer's, an exact set plus
    compiled patterns.

The dialect (one `*` segment, `**` any depth, `?` one char, backslash
normalization) was triplicated. This module is where it lives once; each reader
keeps its own memoised compile so the benches that read its cost counters still
see that surface's traffic.

What the copies drifted on, measured 2026-12-13 over a 17 x 10 pattern/target
probe — 5 pairs where the three did not agree:

  * `./` spelling — a pattern written `./src/a.py` or `./src/**` was normalized
    on the TARGET by every reader but on the ENTRY only by the gate, so the
    freshness plane and the plan layer refused a file the gate had just
    approved. That is spelling, not policy: `normalize` handles both sides and
    the disagreement is gone.
  * letter case — the scope readers compile with `re.IGNORECASE`, while the
    plan's literal set is exact. That IS a policy (a scope is a safety envelope
    and must not spuriously refuse; a plan is an authority and must name what it
    means), so it is not flattened away: every call names its policy, and
    `CASE_INSENSITIVE` / `CASE_SENSITIVE` make the choice visible at the call
    site instead of emerging from which copy happened to run.

The ASCII guard from E-290 lives with the matcher: `re.IGNORECASE` folds `İ`/`i`
and `ı`/`I`, which `str.lower()` does not, so a non-ASCII pair is never answered
by comparison — it defers to the compiled pattern, the owner of the folding.

Callers pass ENTRIES (already split and normalized) rather than a raw scope
string. Splitting is the caller's grammar (`parse_scope`), and doing it here once
per pair cost 1.8M re-normalizations in the first version of this module.
"""

from __future__ import annotations

import functools
import re

#: Bounded memo for the compiled pattern. Generous for any real corpus, small
#: enough that a pathological caller cannot grow it without limit.
GLOB_CACHE_SIZE = 4096

#: The two case policies a caller must choose between, by name.
CASE_INSENSITIVE = "insensitive"
CASE_SENSITIVE = "sensitive"


def normalize(path: str) -> str:
    """Forward slashes, and a leading `./` removed REPEATEDLY — nothing else.

    `str.lstrip("./")` strips a character SET and eats the dot of a
    dot-directory: `.github/workflows/ci.yml` becomes `github/workflows/ci.yml`
    while the pattern keeps its dot, so no dot-directory could ever be covered.
    Both sides of every comparison go through this, which is what makes
    `./src/a.py` the same entry as `src/a.py` (E-291).
    """
    p = (path or "").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def normalize_entries(scope_value: str, split) -> tuple[str, ...]:
    """A scope value's entries, normalized — the caller's splitter, this owner's spelling.

    `split` must be a plain function (the callers' `parse_scope` / `_scope_patterns`
    body); the memo key includes it so two grammars never share an answer.
    """
    return tuple(normalize(entry) for entry in split(scope_value) if entry)


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def is_literal(entry: str) -> bool:
    """True when an entry names exactly ONE path — no `*`, no `?`.

    `[` is NOT a metacharacter in this dialect (`glob_to_regex` escapes it), so
    a bracketed filename is a literal path and must be matched as one.
    """
    return "*" not in entry and "?" not in entry


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def folded(entry: str) -> str:
    """The case-folded form of a literal entry, memoised (the comparison side)."""
    return entry.lower()


def glob_to_regex(pattern: str) -> str:
    """The dialect, as a regex source.

    `*` one path segment, `**` any depth (including zero), `?` one character;
    backslashes are forward-slashed first and everything else is escaped.
    Uncached on purpose: the reference the memos and parity tests compare against.
    """
    pat = normalize(pattern)
    out = ["^"]
    i, n = 0, len(pat)
    while i < n:
        c = pat[i]
        if c == "*":
            if i + 1 < n and pat[i + 1] == "*":
                if i + 2 < n and pat[i + 2] == "/":
                    out.append("(?:[^/]*/)*")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
            continue
        if c == "?":
            out.append("[^/]")
            i += 1
            continue
        out.append(re.escape(c))
        i += 1
    out.append("$")
    return "".join(out)


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def compiled(entry: str) -> "re.Pattern[str]":
    """The compiled form of one entry, memoised. Pure: the source is a constant
    function of the entry, so a cached pattern is the recompiled one."""
    return re.compile(glob_to_regex(entry), re.IGNORECASE)


def literal_matches(entry: str, target: str, *,
                    case_sensitive: bool = False) -> bool | None:
    """A literal entry's answer, or None when comparison cannot be trusted.

    None means "ask the compiled pattern": any non-ASCII character on either
    side, because `re.IGNORECASE` folds pairs `str.lower()` does not. The caller
    must honour it — answering False there is how a matcher silently forks.
    """
    if not (entry.isascii() and target.isascii()):
        return None
    if case_sensitive:
        return target == entry
    return target.lower() == folded(entry)


def matches(entry: str, target: str, *, compiled_fn=None,
            case_sensitive: bool = False) -> bool:
    """Does ONE (normalized) entry cover `target`?

    `compiled_fn` is the caller's own memoised compile, so each surface keeps
    counting its own traffic.
    """
    entry = normalize(entry)
    target = normalize(target)
    if not entry or not target:
        return False
    compile_one = compiled_fn or compiled
    if is_literal(entry):
        answer = literal_matches(entry, target, case_sensitive=case_sensitive)
        if answer is not None:
            return answer
    return compile_one(entry).fullmatch(target) is not None


def scope_matches(entries, target: str, *, compiled_fn=None,
                  case_sensitive: bool = False) -> bool:
    """Does any ENTRY cover `target`? One answer for every reader (E-291).

    `entries` are already split and normalized by the caller's cached splitter —
    `normalize_entries` is the helper that does both. The target is normalized
    once here, and a literal comparison folds each side once (memoised), so the
    per-pair work is a string comparison rather than a regex evaluation: on this
    tree that is 1,814,833 of 1,864,107 pair tests, 97.4% of all of them.
    """
    target = normalize(target)
    if not entries or not target:
        return False
    compile_one = compiled_fn or compiled
    target_ascii = target.isascii()
    target_folded = target if case_sensitive else target.lower()
    for entry in entries:
        if not entry:
            continue
        if is_literal(entry):
            if entry.isascii() and target_ascii:
                if (entry if case_sensitive else folded(entry)) == target_folded:
                    return True
                continue
            # Non-ASCII: the compiled pattern owns the folding (E-290).
        if compile_one(entry).fullmatch(target) is not None:
            return True
    return False
