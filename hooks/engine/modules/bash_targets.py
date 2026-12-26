"""Bash command target extraction for METODOLOJI hooks engine."""

import pathlib
import re
import shlex

from .archive import targets_from_tar, targets_from_unzip
from .config import CODE_BASENAMES, CODE_DIRS, TAR_ARG_OPTS
from .utils import is_code_target


def _space_out_redirects(command: str) -> str:
    """Separate redirect and separator operators without spaces.

    `>` and its append spelling `>>` (kept as ONE token, like `&&`/`||`)
    plus the segment separators (`;`, `&`, `|`) are spaced out quote-aware,
    so destinations never arrive glued to a terminator (`> out;` used to
    yield the phantom target `out;`, which the shell-junk filter then
    discarded — F1/T-03: the write escaped the gate entirely).

    Unquoted newlines become `;` separators for the same reason: without
    them the whole multi-line command is one segment and per-command
    branches vacuum trailing lines as filenames (`sed -i …` on line 1
    swallowed `#` comments and heredoc bodies from lines below as
    targets — the guard denied "for #"). Backslash-newline continuations
    and quoted newlines are preserved (no split).

    `#` comments are stripped here (before the newline fold — afterwards
    the text is one line and a single `#` would eat the rest). Shell
    rule: `#` starts a comment iff unquoted and at the start or after a
    separator/whitespace; mid-word `#` (`out#1.txt`) stays literal.
    """
    out: list[str] = []
    in_s = in_d = False
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "'" and not in_d:
            in_s = not in_s
            out.append(c)
            i += 1
        elif c == '"' and not in_s:
            in_d = not in_d
            out.append(c)
            i += 1
        elif c == "\\" and not in_s and not in_d:
            out.append(c)
            if i + 1 < n:
                out.append(command[i + 1])
                i += 2
            else:
                i += 1
        elif c == "#" and not in_s and not in_d and (
            i == 0 or command[i - 1] in " \t\r\n;&|()"
        ):
            while i < n and command[i] != "\n":
                i += 1
        elif c == "\n" and not in_s and not in_d:
            out.append(" ; ")
            i += 1
        elif c == ">" and not in_s and not in_d:
            # `>>` (append) is spaced as ONE unit: two bare `>` markers make
            # the second a remnant every consumer has to reassemble and skip,
            # and the operator itself must never arrive glued to a filename
            # (`>>log` would reach shlex as a single `>>log` token). The old
            # split (`cat f  >  > log.txt`) is the defect documented by
            # test_space_out_redirects_double_gt.
            if command[i + 1:i + 2] == ">":
                out.append(" >> ")
                i += 2
            else:
                out.append(" > ")
                i += 1
        elif c in (";", "&", "|") and not in_s and not in_d:
            nxt = command[i + 1] if i + 1 < n else ""
            if (c == "&" and nxt == "&") or (c == "|" and nxt == "|"):
                out.append(f" {c}{nxt} ")
                i += 2
            else:
                out.append(f" {c} ")
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _heredoc_tags(line: str) -> list[tuple[str, bool]]:
    """Heredoc (tag, strip_tabs) markers opened by one shell line."""
    tags: list[tuple[str, bool]] = []
    in_s = in_d = False
    i = 0
    while i < len(line) - 1:
        c = line[i]
        if c == "'" and not in_d:
            in_s = not in_s
        elif c == '"' and not in_s:
            in_d = not in_d
        elif c == "\\" and not in_s and not in_d:
            i += 1
        elif c == "<" and line[i + 1:i + 2] == "<":
            if line[i + 2:i + 3] == "<":  # here-string <<<
                i += 2
                continue
            j = i + 2
            strip_tabs = line[j:j + 1] == "-"
            if strip_tabs:
                j += 1
            while j < len(line) and line[j] in " \t":
                j += 1
            quote = line[j:j + 1] if line[j:j + 1] in ("'", '"') else ""
            if quote:
                j += 1
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", line[j:])
            if m:
                tag = m.group(0)
                tags.append((tag, strip_tabs))
                i = j + len(tag) + (1 if quote else 0)
                continue
        i += 1
    return tags


def _strip_heredoc_bodies(command: str) -> str:
    """Remove heredoc bodies so their contents are never read as shell targets.

    A heredoc payload is data for the fed command, not shell syntax: JavaScript
    `o => o.Key` inside `cat > file <<'EOF'` was split at its `>` and denied
    as a write to `o.Key` (2026-12-15). The opening line (and its redirect
    destination) stays, the body and terminator are dropped for target scan.
    """
    lines = command.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for tag, strip_tabs in _heredoc_tags(line):
            while i < len(lines):
                body = lines[i]
                i += 1
                check = body.rstrip("\r\n")
                if strip_tabs:
                    check = check.lstrip("\t")
                if check == tag:
                    break
    return "".join(out)


def _read_patch_targets(path: str, prefix: str = "") -> list[str]:
    """Extract target paths from patch/diff file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
    except OSError:
        return []
    out: list[str] = []
    for m in re.finditer(r"(?m)^diff --git a/[^\t]+ b/(.+?)(?:[\t ]|$)", content):
        out.append(prefix + m.group(1))
    for m in re.finditer(r"(?m)^\+\+\+ (?:b/)?(.+?)(?:[\t ]|$)", content):
        out.append(prefix + m.group(1))
    return out


def extract_bash_targets_ex(
    command: str, *, powershell: bool = False
) -> tuple[list[str], bool]:
    """Return (file paths the command may write to, had_variable_drop).

    had_variable_drop is True when a write DESTINATION was collected and
    then dropped for containing an unexpanded shell variable ($var): the
    caller gated nothing for that destination (total blind spot). Plain
    `$` mentions without a write operator (e.g. `echo $HOME`) never set
    the flag — only dropped destinations do.

    Two dialects feed this: the POSIX/shell token walk (`_extract_raw`) and
    the PowerShell write-cmdlet scan (`_extract_powershell_targets`). Both run
    on every command — a cmdlet name is distinctive enough that the scan is
    inert for ordinary shell input.
    """
    targets, dropped = _extract_raw(command)
    ps_targets, ps_unresolved = _extract_powershell_targets(
        command, aliases=powershell
    )
    if ps_targets:
        targets = targets + ps_targets
        if not dropped:
            dropped = any(t and "$" in t for t in ps_targets)
    dropped = dropped or ps_unresolved
    kept = [t for t in targets if t and "$" not in t]
    # Order-preserving dedupe: more than one branch (or two interpreter
    # tokens in different segments) can report the same destination; guard
    # and stop iterate this list, so duplicates were pure re-work and could
    # inflate per-target deny messaging.
    return list(dict.fromkeys(kept)), dropped


def extract_bash_targets(command: str) -> list[str]:
    """Return file paths the command may write to.

    Unexpanded shell variables ($var, ${var}) are caller-resolved or skipped:
    individual targets containing '$' are dropped rather than dropping the
    entire command, so static targets in compound commands are still caught
    while literal '$spool_file' paths never leak into guard decisions.
    See extract_bash_targets_ex for the drop signal (F1/T-03).
    """
    targets, _ = extract_bash_targets_ex(command)
    return targets


# --- interpreter inline-eval detection ---------------------------------------
#
# An interpreter evaluates inline code only when an EVAL FLAG appears among the
# interpreter's OWN options — i.e. before the first non-flag operand.
# `python script.py -c …` passes -c to the script; it does not evaluate code.
_INTERPRETER_BASENAME_RE = re.compile(
    r"(?i)^(?:python\d*(?:\.\d+)?|node|nodejs|perl|ruby|php|deno|bun|lua|rscript)"
    r"(?:\.exe)?$"
)
# Exact flags only: single-letter shorts (python -c, node/ruby/perl -e, php -r,
# Rscript -E), optionally bundled (-ce), plus the long --eval form. The previous
# pattern `-[a-zA-Z]*[cEer]\b` accepted ANY long flag ending in c/E/e/r —
# --value, --type, --scope, --clear — so a blackboard write command was treated
# as an eval whose quoted script path (blackboard.py) became a code-write
# target and the board write was DENIED (real opencode session, 2026-09-30).
_EVAL_OPTION_RE = re.compile(r"^(?:-[cEer]+|--eval(?:=.*)?)$")


# Write-shaped markers for inline eval code. The eval branch below is
# deliberately broad (it cannot parse the code, so every quoted path is a
# candidate), but "broad" must mean "could write", not "mentions a path": a
# READ-ONLY one-liner had its quoted path treated as a write destination and
# the guard denied it — `python3 -c "print(open('src/config.ts').read())"`
# (real session, graph-engineering-arge, 2026-10-01: it took a read-only python3
# command for a write and blocked it).
#
# Fail-closed is preserved by inverting the test: the branch fires unless the
# code is RECOGNIZABLY read-only. An unknown call like `run("scripts/gen.py")`
# is not a read and keeps taking the broad path, so a dynamic writer still
# cannot slip through. Dynamic writers that use os.system/subprocess/popen/
# exec/eval are also write markers here, so they never qualify as reads.
#
# A read is only recognized from explicit file-read shapes (single-arg
# `open(x)` = default read mode, an explicit 'r'/'rb'/'rt' mode, or a read
# method). `print(...)` is deliberately NOT a read marker: `print(foo(path))`
# says nothing about whether foo reads or writes.
_INLINE_WRITE_RE = re.compile(
    r"""(?ix)
        \bopen\s*\([^)]*?,\s*['"](?!r['"]|rb['"]|rt['"])[^'"]*['"]
      | \.write(?:_text|_bytes)?\s*\(
      | \b(?:write_text|write_bytes|writelines|truncate|unlink|rmtree|rmdir
            |makedirs?|mkdir|remove|touch|dump|savefig|copytree
            |writefile|writefilesync|appendfile|appendfilesync|createwritestream)\s*\(
      | \.replace\(\s*[^,()]+\s*\)
      | \b(?:shutil|os)\.(?:copy2?|copyfile|move|rename|replace|remove|unlink
            |mkdir|makedirs|rmdir|removedirs)\b
      | \b(?:os\.system|subprocess|popen|exec|eval)\b
    """
)


_INLINE_READ_RE = re.compile(
    r"""(?ix)
        # single-argument open() uses the default read mode; a second argument
        # means the mode is explicit and is judged by the write/read regexes.
        \bopen\s*\(\s*['"][^'"]*['"]\s*\)
      | \bopen\s*\([^)]*,\s*['"](?:r|rb|rt|r\+|rb\+|rt\+)['"]
      | \.read(?:_text|_bytes|lines)?\s*\(
      | \b(?:readFileSync|readFile|readlink|readlinkSync|listdir|scandir|walk)\s*\(
    """
)


# A quoted token with no path separator and an extension nobody lists is a
# dotted IDENTIFIER (a board key like `epics.agently`, `record.field`), not a
# write path. Treating it as a candidate denied read-only inline code with
# "No approved experiment record for epics.agently" (E-174, 2026-11-16). Only
# separator-bearing or known-code-extension tokens are candidates; a real
# write to an unknown extension still trips the opaque-write fail-closed path.
_INLINE_CODE_EXT_RE = re.compile(
    r"(?i)\.(?:py|pyi|pyx|ts|tsx|mts|cts|js|jsx|mjs|cjs|go|rs|java|kt|kts|cs|fs"
    r"|rb|php|sh|bash|zsh|fish|ps1|psm1|sql|c|h|cc|cpp|cxx|hpp|hh|swift|scala"
    r"|ex|exs|erl|lua|r|jl|dart|vue|svelte|astro|nim|zig|hs|ml|clj|cljs|groovy"
    r"|pl|pm|tcl|awk|bat|cmd)$"
)

# A path literal passed straight to `print`/`echo`/`console.log` is DATA being
# shown, never a destination — a pure-print inline program cannot write it.
# This is the narrow, provable half of the read-only problem: the broad
# `_INLINE_READ_RE` path needs a file-read shape, so `python3 -c
# "print('apps/web/index.ts')"` was denied with "No approved experiment record
# for apps/web/index.ts" (real session, 2026-11-16 — a read-only probe). Only a
# SINGLE-ARGUMENT call whose argument is exactly one quoted literal qualifies;
# `run("scripts/gen.py")` and `print(open(p).read())` keep the broad path, so
# the dynamic-writer fail-closed guarantee is untouched.
_INLINE_PRINT_ONLY_RE = re.compile(
    r"""(?ix)
        \b(?:print|console\.log|alert)\s*\(\s*
        (['"])(?:(?!\1).)*\1\s*\)
      | \becho\s+(['"])[^'"]+\2\s*$
    """
)
# The code text of an inline eval: the argument after the eval flag, or a
# heredoc body. Extracted so the print check reads CODE, not the wrapper.
_EVAL_CODE_RE = re.compile(
    r"""(?:^|\s)(?:-[cEer]+|--eval=?)\s*(?P<q>['"])(?P<code>.*)(?P=q)\s*$""", re.S)
_HEREDOC_CODE_RE = re.compile(
    r"""<<-?\s*(['"]?)(?P<tag>[A-Za-z_][A-Za-z0-9_]*)\1\s*\n(?P<code>.*?)\n\s*(?P=tag)\s*$""",
    re.S)


def _inline_program(command: str) -> str | None:
    """The inline code an interpreter evaluates, or None when not extractable."""
    m = _EVAL_CODE_RE.search(command)
    if m:
        return m.group("code")
    m = _HEREDOC_CODE_RE.search(command)
    if m:
        return m.group("code")
    return None


# Import and module-loader path literals are READ references: importing a
# module or adding a path to sys.path never writes that file. The broad
# inline-eval scan below cannot parse code, so it previously promoted these
# quoted paths to write targets and denied read-only heredocs. Mask only the
# quoted literals in explicit import/loader syntax; unknown calls keep the
# fail-closed broad scan.
_INLINE_IMPORT_PATTERNS = (
    # JS/TS static import/export: `import ... from './src/a.ts'`.
    re.compile(
        r"""\b(?:import|export)\b(?:\s+type\b)?(?:\s*\{[^{}]*\})?"""
        r"""[^\n;]*?\bfrom\s*(?P<q>['"])[^'"\n]+(?P=q)"""
    ),
    # JS/TS side-effect import: `import './src/a.ts'`.
    re.compile(r"""\bimport\s*(?P<q>['"])[^'"\n]+(?P=q)"""),
    # JS/TS dynamic import / CommonJS require.
    re.compile(
        r"""\b(?:import|require(?:\.resolve)?)\s*\(\s*"""
        r"""(?P<q>['"])[^'"\n]+(?P=q)\s*\)"""
    ),
    # Python sys.path extension: the added directory is a search path, not a
    # write destination.
    re.compile(
        r"""\bsys\.path\.(?:insert|append)\s*\(\s*(?:[^,\n]*,\s*)?"""
        r"""(?P<q>['"])[^'"\n]+(?P=q)"""
    ),
)
_INLINE_LOADER_CALL_RE = re.compile(
    r"""\b(?:spec_from_file_location|SourceFileLoader|run_path|import_module)"""
    r"""\s*\((?P<args>[^)\n]*)\)"""
)
_INLINE_QUOTED_RE = re.compile(r"""(?P<q>['"])[^'"\n]+(?P=q)""")


def _mask_inline_import_literals(command: str) -> str:
    """Blank quoted paths in import/module-loader syntax for target scanning."""
    chars = list(command)
    spans = [m.span() for pat in _INLINE_IMPORT_PATTERNS
             for m in pat.finditer(command)]
    spans.extend(m.span("args") for m in _INLINE_LOADER_CALL_RE.finditer(command))
    for start, end in spans:
        for m in _INLINE_QUOTED_RE.finditer(command, start, end):
            for idx in range(m.start(), m.end()):
                chars[idx] = " "
    return "".join(chars)


def _inline_prints_only(command: str) -> bool:
    """True when the inline program is nothing but literal-only prints.

    Requires every statement to be a print of a single quoted literal. Anything
    else (a call, an import, an assignment) returns False and the caller keeps
    the fail-closed path.
    """
    if _INLINE_WRITE_RE.search(command):
        return False
    code = _inline_program(command)
    if code is None:
        return False
    stmts = [s.strip() for s in re.split(r"[;\n]+", code) if s.strip()]
    if not stmts:
        return False
    return all(_INLINE_PRINT_ONLY_RE.fullmatch(s) for s in stmts)


def _inline_readonly(command: str) -> bool:
    """True only when inline code is recognizably a pure file read.

    Requires a read shape and the absence of any write/dynamic-exec marker, so
    anything unrecognized stays on the fail-closed broad path.
    """
    if _INLINE_WRITE_RE.search(command):
        return False
    return bool(_INLINE_READ_RE.search(command))


_INLINE_ASSIGN_RE = re.compile(
    r"^([A-Za-z_]\w*)\s*=\s*(.+)$")


def _inline_statements(command: str) -> list[str]:
    """Split inline code into newline/semicolon statements, quote-aware."""
    stmts: list[str] = []
    buf: list[str] = []
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            if ch == "\\" and quote != "'" and i + 1 < len(command):
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            buf.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in ";\n":
            text = "".join(buf).strip()
            buf = []
            if text:
                stmts.append(text)
        else:
            buf.append(ch)
        i += 1
    text = "".join(buf).strip()
    if text:
        stmts.append(text)
    return stmts
_INLINE_DIRECT_LITERAL_RE = re.compile(
    r"(?:(?:pathlib\.)?Path\(\s*)?(['\"])([^'\"]+)\1\s*\)?")
_INLINE_OPEN_VAR_WRITE_RE = re.compile(
    r"\bopen\(\s*([A-Za-z_]\w*)\s*,\s*['\"](?:w|a|x|w\+|a\+|x\+)[bt]?['\"]")
_INLINE_METHOD_VAR_WRITE_RE = re.compile(
    r"\b([A-Za-z_]\w*)\.(?:write_text|write_bytes|unlink)\s*\(")
_INLINE_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_INLINE_DIRECT_METHOD_WRITE_RE = re.compile(
    r"(?:pathlib\.)?Path\s*\(\s*(['\"])([^'\"]+)\1\s*\)"
    r"\s*\.\s*(?:write_text|write_bytes|unlink)\s*\(")


def _inline_split_join(expr: str) -> list[str]:
    """Split a `/` join on top-level slashes only (quotes respected)."""
    parts: list[str] = []
    buf: list[str] = []
    quote = ""
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(expr):
                buf.append(expr[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "/":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    return parts


def _inline_static_path(expr: str, var_paths: dict[str, str | None]) -> str | None:
    """Resolve a literal or literal/known-var `/` join; None when dynamic."""
    expr = expr.strip()
    if not expr:
        return None
    direct = _INLINE_DIRECT_LITERAL_RE.fullmatch(expr)
    if direct:
        return direct.group(2)
    ident = _INLINE_IDENT_RE.fullmatch(expr)
    if ident:
        return var_paths.get(ident.group(0))
    if "/" not in expr:
        return None
    vals: list[str] = []
    for part in _inline_split_join(expr):
        direct = _INLINE_DIRECT_LITERAL_RE.fullmatch(part)
        if direct:
            vals.append(direct.group(2))
            continue
        if _INLINE_IDENT_RE.fullmatch(part):
            val = var_paths.get(part)
            if val is None:
                return None
            vals.append(val)
            continue
        return None
    if not vals:
        return None
    joined = vals[0]
    for val in vals[1:]:
        joined = joined.rstrip("/") + "/" + val.lstrip("/")
    return joined


def _inline_var_write_targets(command: str) -> tuple[list[str], bool]:
    """Resolve static inline write destinations and flag unresolved ones.

    A heredoc commonly binds a path to a variable first (`p = 'docs/x.md'`,
    `p = Path('docs/x.md')`, `p = events / 'catalog.yaml'`) and then writes
    through it. The broad quoted-path scan cannot see the destination and
    flagged the whole program as an UNRESOLVED write, denying a doc edit with
    code_guard=hard (real harbor session). Resolve only fully static literal
    or literal/known-variable joins; a dynamic join (`base/slug/"context.md"`
    with an unknown loop variable) stays unresolved instead of collapsing to
    its last literal (`context.md`) and reporting a wrong destination.
    """
    var_paths: dict[str, str | None] = {}
    for stmt in _inline_statements(command):
        m = _INLINE_ASSIGN_RE.fullmatch(stmt)
        if not m:
            continue
        var, rhs = m.group(1), m.group(2).strip()
        var_paths[var] = _inline_static_path(rhs, var_paths)
    out: list[str] = []
    unresolved = False
    for m in _INLINE_OPEN_VAR_WRITE_RE.finditer(command):
        val = var_paths.get(m.group(1))
        if val:
            out.append(val)
        else:
            unresolved = True
    for m in _INLINE_METHOD_VAR_WRITE_RE.finditer(command):
        val = var_paths.get(m.group(1))
        if val:
            out.append(val)
        else:
            unresolved = True
    for m in _INLINE_DIRECT_METHOD_WRITE_RE.finditer(command):
        out.append(m.group(2))
    return out, unresolved


def _interpreter_eval_hit(seg: list[str]) -> bool:
    """True when some interpreter in this segment carries an eval flag.

    The scan starts at each interpreter token and stops at that interpreter's
    first non-flag token (the operand): flags positioned after a script
    argument belong to the script and never count as eval flags.
    """
    for i, tok in enumerate(seg):
        base = tok.replace("\\", "/").rsplit("/", 1)[-1]
        if not _INTERPRETER_BASENAME_RE.match(base):
            continue
        for opt in seg[i + 1:]:
            if opt == "-":
                # `python3 -` / `node -` read the program from stdin (a
                # heredoc or a pipe): that IS inline eval, and it used to be
                # scanned as ordinary arguments, so a board key read through a
                # heredoc was denied as a write (E-174, 2026-11-16).
                return True
            if opt.startswith("-"):
                if _EVAL_OPTION_RE.match(opt):
                    return True
                continue
            break
    return False


# --- PowerShell write-cmdlet detection (Windows shell tool) -------------------
# On Windows, Claude Code exposes a `PowerShell` shell tool. Its write cmdlets
# are not POSIX commands, so the token walk in _extract_raw never sees a
# destination: `Set-Content src/a.py 'x'` yielded zero targets and the guard
# allowed the write unconditionally. This bounded scanner covers the cmdlets
# that create or modify files. Redirection (`>` / `>>`) is shared with POSIX
# and is already handled by _extract_raw. A small alias set is recognized only
# when the caller knows the input came from Claude's PowerShell tool; globally
# matching `sc` or `tee` would collide with ordinary POSIX commands/words.
# NOTE: `Remove-Item` is deliberately ABSENT. Deletion is not a gated write in
# this methodology — POSIX `rm`/`rm -rf` yields no target and is allowed — so
# gating Remove-Item alone would make the guard stricter on Windows than on
# macOS for the same intent, the platform asymmetry this scanner exists to
# remove.
_PS_WRITE_CMDLETS = frozenset({
    "set-content", "add-content", "clear-content", "out-file", "tee-object",
    "set-item", "new-item", "copy-item", "move-item",
})
# Cmdlets whose first positional (or -Path/-FilePath/-LiteralPath) is the write
# destination.
_PS_DEST_FIRST = frozenset({
    "set-content", "add-content", "clear-content", "out-file", "tee-object",
    "set-item", "new-item",
})
# Cmdlets whose destination is -Destination or the SECOND positional
# (`Copy-Item src dst`).
_PS_DEST_SECOND = frozenset({"copy-item", "move-item"})
# Flags whose following token is a path (never content).
_PS_PATH_FLAGS = frozenset({
    "-path", "-filepath", "-literalpath", "-pspath", "-lp",
    "-outfile", "-destination",
})


def _ps_word_split(s: str) -> list[str]:
    r"""Whitespace split honouring PowerShell quotes, backslashes kept literal.

    shlex is unusable here: posix mode eats the backslash, so `C:\Users\x`
    collapses to `C:Usersx` — the exact corruption the guard must avoid.
    """
    out: list[str] = []
    cur: list[str] = []
    quote = ""
    for ch in s:
        if quote:
            if ch == quote:
                quote = ""
            else:
                cur.append(ch)
        elif ch in ("'", '"'):
            quote = ch
        elif ch.isspace():
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


_PS_WRITE_ALIASES = {
    # PowerShell's built-in aliases for file-writing cmdlets. They are enabled
    # only for the PowerShell tool surface; several collide with POSIX words.
    "sc": "set-content", "ac": "add-content", "clc": "clear-content",
    "tee": "tee-object", "si": "set-item", "ni": "new-item",
    "cpi": "copy-item", "cp": "copy-item", "copy": "copy-item",
    "mi": "move-item", "mv": "move-item", "move": "move-item",
}


_PS_DOTNET_WRITE_RE = re.compile(
    r"(?:\[(?:system\.)?io\.file\]\s*::\s*"
    r"(?:writealltext|appendalltext|writealllines|appendalllines|"
    r"writeallbytes|appendallbytes|create|createtext|appendtext|openwrite|open)"
    r"|\[(?:system\.)?io\.streamwriter\]\s*::\s*new"
    r"|\[(?:system\.)?io\.filestream\]\s*::\s*new)\s*\(",
    re.IGNORECASE,
)


def _extract_powershell_dotnet_targets(command: str) -> tuple[list[str], bool]:
    """Return literal paths and whether a recognized .NET write has a dynamic path."""
    targets: list[str] = []
    unresolved = False
    quote = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if not quote and command.startswith("<#", i):
            # Skip PowerShell block comments (including nested blocks) so a
            # code example in a comment cannot fabricate a write target.
            depth = 1
            i += 2
            while i < len(command) and depth:
                if command.startswith("<#", i):
                    depth += 1
                    i += 2
                elif command.startswith("#>", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        if quote:
            if quote == '"' and ch == "`" and i + 1 < len(command):
                i += 2
                continue
            if ch == quote:
                if i + 1 < len(command) and command[i + 1] == quote:
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "#" and (
            i == 0 or command[i - 1].isspace() or command[i - 1] in ";|&"
        ):
            newline = command.find("\n", i)
            i = len(command) if newline < 0 else newline + 1
            continue
        match = _PS_DOTNET_WRITE_RE.match(command, i)
        if not match:
            i += 1
            continue

        # Read the first method argument through nested expressions, stopping
        # only at its top-level comma or closing parenthesis.
        start = match.end()
        j = start
        depth = 0
        arg_quote = ""
        while j < len(command):
            c = command[j]
            if arg_quote:
                if arg_quote == '"' and c == "`" and j + 1 < len(command):
                    j += 2
                    continue
                if c == arg_quote:
                    if j + 1 < len(command) and command[j + 1] == arg_quote:
                        j += 2
                        continue
                    arg_quote = ""
            elif c in ("'", '"'):
                arg_quote = c
            elif c == "(":
                depth += 1
            elif c == ")":
                if depth == 0:
                    break
                depth -= 1
            elif c == "," and depth == 0:
                break
            j += 1

        raw_path = command[start:j].strip()
        api = match.group(0).lower()
        if ("file]::open" in api or "filestream]::new" in api) and command[j:j + 1] == ",":
            # File.Open/FileStream can also be read-only. Respect an explicit
            # FileAccess.Read; absent/unclear access remains write-capable.
            tail_start = j + 1
            k = tail_start
            depth = 0
            tail_quote = ""
            while k < len(command):
                c = command[k]
                if tail_quote:
                    if tail_quote == '"' and c == "`" and k + 1 < len(command):
                        k += 2
                        continue
                    if c == tail_quote:
                        tail_quote = ""
                elif c in ("'", '"'):
                    tail_quote = c
                elif c == "(":
                    depth += 1
                elif c == ")":
                    if depth == 0:
                        break
                    depth -= 1
                k += 1
            call_tail = command[tail_start:k]
            if re.search(
                r"\[(?:system\.)?io\.fileaccess\]\s*::\s*read\b",
                call_tail,
                re.IGNORECASE,
            ):
                i = max(k, match.end())
                continue
        if len(raw_path) >= 2 and raw_path[0] in ("'", '"') and raw_path[-1] == raw_path[0]:
            path = raw_path[1:-1]
            if raw_path[0] == "'":
                path = path.replace("''", "'")
            targets.append(path)
        else:
            unresolved = True
        i = max(j, match.end())
    return targets, unresolved


def _extract_powershell_targets(
    command: str, *, aliases: bool = False
) -> tuple[list[str], bool]:
    """Paths a PowerShell command may write to (bounded cmdlet scan).

    Best-effort: an empty result means "no cmdlet destination recognized",
    never "proven safe" — the caller still applies the normal free/code checks
    to whatever is returned.
    """
    if not command:
        return [], False
    if aliases:
        # A single trailing backtick continues the PowerShell statement on
        # the next physical line. Keep escaped pairs of backticks intact and
        # remove only the final continuation marker plus its newline.
        command = re.sub(
            r"(?<!`)(?:``)*`\r?\n",
            lambda m: m.group(0)[:-3] if m.group(0).endswith("\r\n")
            else m.group(0)[:-2],
            command,
        )
    targets: list[str] = []
    unresolved = False
    if aliases:
        dotnet_targets, unresolved = _extract_powershell_dotnet_targets(command)
        targets.extend(dotnet_targets)
    for stmt in re.split(r"[;\r\n]", command):
        words = _ps_word_split(stmt)
        if not words:
            continue
        # A cmdlet runs only at the HEAD of a pipeline segment. Matching a
        # cmdlet name anywhere would let prose fabricate a target
        # (`git commit -m 'Set-Content'` / `echo 'Set-Content' notes`) and the
        # extensionless path would then fail is_code_target CLOSED.
        segments: list[list[str]] = [[]]
        for w in words:
            if w == "|":
                segments.append([])
            else:
                segments[-1].append(w)
        for seg in segments:
            if not seg:
                continue
            # PowerShell's call operator is a valid command prefix (`&
            # Set-Content ...`). Only accept it in the PowerShell tool context
            # so POSIX background-operator syntax is not reinterpreted.
            cmd_index = 1 if aliases and seg[0] == "&" and len(seg) > 1 else 0
            cmd = seg[cmd_index].replace("\\", "/").rsplit("/", 1)[-1].lower()
            if aliases:
                cmd = _PS_WRITE_ALIASES.get(cmd, cmd)
            if cmd not in _PS_WRITE_CMDLETS:
                continue
            args = seg[cmd_index + 1:]
            # Directory/container creation is not a code write — and an
            # extensionless path fails is_code_target CLOSED, so extracting
            # `New-Item -ItemType Directory docs/foo` would deny a
            # mkdir-equivalent (`mkdir` yields no target and is allowed).
            if cmd == "new-item":
                lowered = [a.lower() for a in args]
                if "-itemtype" in lowered:
                    ti = lowered.index("-itemtype")
                    if ti + 1 < len(args) and args[ti + 1].lower() in (
                            "directory", "container", "junction",
                            "symboliclink", "hardlink"):
                        continue
            flag_vals: list[str] = []
            positionals: list[str] = []
            i = 0
            while i < len(args):
                tok = args[i]
                if tok.startswith("-") and len(tok) > 1:
                    if tok.lower() in _PS_PATH_FLAGS and i + 1 < len(args):
                        flag_vals.append(args[i + 1])
                        i += 2
                        continue
                    i += 1
                    continue
                positionals.append(tok)
                i += 1
            if cmd in _PS_DEST_SECOND:
                if flag_vals:
                    targets.append(flag_vals[0])
                elif len(positionals) >= 2:
                    targets.append(positionals[1])
            elif cmd in _PS_DEST_FIRST:
                if flag_vals:
                    targets.append(flag_vals[0])
                elif positionals:
                    targets.append(positionals[0])
    return targets, unresolved


# --- bounded per-command output/operand scanners -----------------------------
#
# Forms the token walk above has no POSIX keyword for, each a real write to a
# code path that used to extract nothing (E-063):
#   wget -O FILE / --output-document=FILE   (only lowercase -o was matched,
#                                            which is wget's LOG flag)
#   curl --output FILE / --output=FILE      (and any -o past the first token)
#   sed --in-place[=bak]                    (long form does not start with -i)
#   touch FILE / truncate -s N FILE         (create/truncate by coreutils)
#   sort -o FILE / --output=FILE            (output redirection by flag)
#   perl -i -pe '…' FILE / ruby -i -e '…'   (in-place one-liners)
#
# They are per-command rather than a generic "-o means output" rule on
# purpose: a generic rule re-opens the false-positive class that once denied a
# legitimate blackboard write (2026-09-30 session, long flags read as eval).

_OP_TOKENS = frozenset({">", ">>", "<", "|"})

# The command words whose branches below are position-sensitive.
_WRITE_CMD_WORDS = frozenset({
    "tee", "sed", "cp", "mv", "install", "rsync", "ln", "curl", "wget",
    "sort", "touch", "truncate", "perl", "ruby", "git", "patch", "tar",
    "unzip",
})


def _attached_value(tok: str, short: str, longs: tuple) -> str | None:
    """Value carried INSIDE one token (`-oX`, `--output=X`), else None.

    Separate-token forms (`-o X`) are the caller's job; this only reads the
    attached spelling so both spellings name the same destination.
    """
    if not tok.startswith("--") and tok.startswith(short) and len(tok) > len(short):
        return tok[len(short):]
    for lp in longs:
        if tok.startswith(lp + "="):
            return tok[len(lp) + 1:]
    return None


def _output_flag_targets(args: list[str], value_flags: tuple, short: str) -> list[str]:
    """Destinations named by an output flag: `-o X`, `-oX`, `--output=X`.

    `-` means stdout and yields no target. Scans the WHOLE segment, so a
    destination is found even when other flags precede the output flag.
    """
    out: list[str] = []
    longs = tuple(f for f in value_flags if f.startswith("--"))
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in value_flags:
            if i + 1 < len(args) and args[i + 1] != "-":
                out.append(args[i + 1])
            i += 2
            continue
        val = _attached_value(tok, short, longs)
        if val is not None:
            if val and val != "-":
                out.append(val)
            i += 1
            continue
        i += 1
    return out


def _fd_prefix(args: list[str], i: int) -> bool:
    """True when `args[i]` is a file-descriptor prefix, not a path.

    The spacing pass separates `2>` / `2>>` into `2` + `>`, so the bare digit
    would otherwise arrive as an operand (`sed … 2> err.log` reported `2`,
    and an extensionless token is code by the fail-closed tail).
    """
    return args[i].isdigit() and i + 1 < len(args) and args[i + 1] in _OP_TOKENS


def _write_operands(args: list[str]) -> list[str]:
    """File operands of a write command: non-flag tokens before the first
    redirect operator.

    The stop is where the flat "last non-flag token" rule broke: everything
    from `>`/`>>`/`<` on belongs to that operator (the redirect branch
    collects its own destination; `<` names a read), and without it
    `cp a.py src/b.py > /dev/null` took `/dev/null` as cp's DESTINATION — the
    real copy target never reached the guard (probe, 2026-10-04). A `2`
    glued to an operator is an fd prefix, never a path.
    """
    out: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _OP_TOKENS:
            break
        if _fd_prefix(args, i):
            i += 1
            continue
        if tok and not tok.startswith("-"):
            out.append(tok)
        i += 1
    return out


# --- the destination a FLAG carries ------------------------------------------
# `cp -t DIR src/a.py` writes DIR/src/a.py, but its only operand is the
# SOURCE, so the last-operand rule read the copy as a read and allowed it
# (probe, 2026-11-20; same for `mv`, `install`, `ln`). GNU getopt accepts the
# value three ways — `-t DIR`, `--target-directory DIR`, `--target-directory=DIR`
# — plus inside a short bundle (`-at DIR`) and attached (`-tDIR`).
_TARGET_DIR_LONG = "--target-directory"


def _take_target_directory(args: list[str]) -> tuple[str | None, list[str]]:
    """(directory, the same args without that flag and its value).

    The value is REMOVED from the returned args so the operand walk never
    reads the directory as an operand (`-t src` would otherwise leave `src`
    in the list and join it into `src/src`). None means the flag is absent;
    the caller then keeps the last-operand rule.
    """
    rest: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _OP_TOKENS:
            rest.extend(args[i:])
            break
        if tok == _TARGET_DIR_LONG:
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if nxt and nxt not in _OP_TOKENS:
                return nxt, rest + args[i + 2:]
            return None, rest + args[i + 1:]
        if tok.startswith(_TARGET_DIR_LONG + "="):
            return tok[len(_TARGET_DIR_LONG) + 1:] or None, rest + args[i + 1:]
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            pos = tok.find("t", 1)
            if pos != -1:
                # `-tDIR` carries the value; `-at DIR` ends here.
                attached = tok[pos + 1:]
                if attached:
                    return attached, rest + args[i + 1:]
                nxt = args[i + 1] if i + 1 < len(args) else ""
                if nxt and nxt not in _OP_TOKENS:
                    return nxt, rest + args[i + 2:]
                return None, rest + args[i + 1:]
        rest.append(tok)
        i += 1
    return None, rest


# `git checkout` without `--` is git's ambiguous spelling: ONE operand is a
# branch or revision (switch), TWO are `<tree-ish> <pathspec>`. Flags that
# create a branch never name a path, so they answer [] outright.
_CHECKOUT_BRANCH_FLAGS = ("-b", "-B", "--orphan")
# A bare version token (`v0.3.15`) is a tag, not a file (E-037's rule).
_REVISIONISH_RE = re.compile(r"v?\d+(?:\.\d+)+")


def _plain_path(operand: str) -> bool:
    """True when a lone checkout operand plainly spells a file path."""
    return ("/" in operand
            or (bool(pathlib.PurePosixPath(operand).suffix)
                and not _REVISIONISH_RE.fullmatch(operand)))


def _checkout_paths(args: list[str]) -> list[str]:
    """Paths a `git checkout <rev> [--] <path>` rewrites, else [].

    The gated spelling `git checkout -- P` is handled by its own branch; this
    covers the separator-less forms `git checkout P` and `git checkout REV P`,
    which write the working tree exactly like `git restore P` and were allowed
    while `git restore P` was denied (probe, 2026-11-20).

    A single bare operand stays a branch switch: `git checkout main` is how a
    working tree changes branches, and denying it would gate every branch
    change. A lone operand that is plainly a path — it carries a `/` or a
    file extension — is reported. `.`/`./` name the whole tree, not a path
    this write spells, and are dropped exactly as the restore branch drops
    them.
    """
    for tok in args:
        if tok in _CHECKOUT_BRANCH_FLAGS or tok.startswith("--orphan="):
            return []
    operands: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in _OP_TOKENS:
            break
        if _fd_prefix(args, i):
            i += 1
            continue
        if tok.startswith("-") and tok != "-":
            i += 1
            continue
        operands.append(tok)
        i += 1
    paths = [p for p in (operands[1:] if len(operands) > 1 else operands)
             if p not in (".", "./")]
    if len(operands) > 1:
        return paths
    if not paths:
        return []
    return [paths[0]] if _plain_path(paths[0]) else []


# `git mv` renames with git's own verb: the table gates `mv` (last operand)
# but had no `mv` arm under `git`, so `git mv docs/x.md src/a.py` created a
# gated file while naming no target at all (probe, 2026-11-20). The shape is
# `<source>... <destination>`; the flags (`-f/--force`, `-k`, `-v/--verbose`)
# carry no value, and `-n/--dry-run` moves nothing at all.
_GIT_MV_DRY_RUN = ("-n", "--dry-run")


def _git_mv_targets(args: list[str]) -> list[str]:
    """The destination `git mv` writes, or [] when it writes nothing.

    One operand is a usage error (the destination is missing) and a dry run
    moves nothing, so neither names a write. `--` ends flag parsing, exactly
    where git stops reading options.
    """
    operands: list[str] = []
    seen_separator = False
    for tok in args:
        if tok in _OP_TOKENS:
            break
        if not seen_separator:
            if tok == "--":
                seen_separator = True
                continue
            if tok in _GIT_MV_DRY_RUN or (
                    not tok.startswith("--") and len(tok) > 1 and "n" in tok[1:]):
                return []  # also a bundle like `-vn`
            if tok.startswith("-") and tok != "-":
                continue
        operands.append(tok)
    return [operands[-1]] if len(operands) > 1 else []


def _operand_targets(args: list[str], value_flags: tuple = ()) -> list[str]:
    """Non-flag operands, skipping the value of each value-taking flag.

    Used where the file operands ARE the targets (`touch`, `truncate`). The
    value-skip keeps a `-d DATE` argument out of the list; the walk stops at
    the first redirect operator (its destination belongs to the redirect
    branch and a `<` operand is a read), an fd prefix (`2>`) is skipped, and
    a stray non-code token is harmless downstream (is_code_target filters it).
    """
    out: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in value_flags:
            i += 2
            continue
        if tok.startswith("-") and tok != "-":
            i += 1
            continue
        if tok in _OP_TOKENS:
            break
        if _fd_prefix(args, i):
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def _inplace_edit_targets(args: list[str]) -> list[str]:
    """Files an in-place `perl`/`ruby` one-liner rewrites.

    Requires BOTH an in-place flag (`-i`, `-i.bak`, `--in-place`) among the
    interpreter's own options AND an inline program (a short option bundle
    carrying `e`, e.g. `-e`/`-pe`/`-ne`). Without the inline program the
    following tokens are the SCRIPT file, not operands, and guessing there
    would flag a read as a write — so an unknown shape extracts nothing.
    """
    opts: list[str] = []
    k = 0
    while k < len(args) and args[k].startswith("-") and args[k] != "-":
        opts.append(args[k])
        k += 1
    # `-i` may sit inside a short bundle (`perl -pi -e …`), so look for the
    # letter in the bundle rather than only a leading `-i`. Long `--in-place`
    # is matched exactly (its letters are not bundle flags).
    inplace = any(
        o == "--in-place" or o.startswith("--in-place=")
        or (not o.startswith("--") and "i" in o[1:])
        for o in opts
    )
    if not inplace:
        return []
    # Only short bundles count for `e`: `--in-place` contains an 'e' but is
    # not a program flag.
    has_program = any(
        not o.startswith("--") and "e" in o[1:] for o in opts
    )
    if not has_program or k >= len(args):
        return []
    # args[k] is the inline program string; operands follow it.
    return _operand_targets(args[k + 1:])


# A bare command word is only a command when it sits in COMMAND POSITION.
# `blackboard.py canvas touch --path P --tool dev-story` has `touch` as a
# subcommand and `dev-story` as a flag VALUE, yet the token walk fired the
# touch branch on the word `touch` and gated the value as a write path — the
# documented canvas-touch call was denied with "No approved experiment record
# for dev-story" (real Agently session, 2026-11-16). Position is the
# missing guard, not a list of known flags: the same walk also missed the real
# write in `sudo cp a.py src/b.py` (cp was never at index 0).
#
# An unrecognizable prefix chain returns None and the caller keeps the OLD
# behavior for that segment, so an unknown shape can never turn into a
# fail-open.
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_CMD_PREFIXES = frozenset({
    "sudo", "doas", "env", "nohup", "time", "timeout", "nice", "ionice",
    "stdbuf", "command", "builtin", "exec", "xargs",
})
# Prefix flags that take a separate value (`sudo -u root`, `env -u X`).
# Bundled spellings (`xargs -n1`) are not listed and need no skip.
_PREFIX_VALUE_FLAGS = frozenset({
    "-u", "-g", "-p", "-C", "-T", "-U", "-n", "-c", "-o", "-e", "-i",
    "-s", "-r", "-t", "-P", "-L", "-I", "-d", "-a", "-D", "-S",
})
_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")


def _command_word_index(seg: list[str]) -> int | None:
    """Index of the command word in one segment, or None when unsure.

    `blackboard.py canvas touch --path P --tool T` has `touch` as a
    SUBCOMMAND and `T` as a flag value, yet the token walk fired touch(1)'s
    branch on the word `touch` and gated the value as a write path — the
    documented canvas-touch call was denied with "No approved experiment
    record for create-story" (real Agently session, 2026-11-16).

    Prefix wrappers are walked (`sudo`, `env VAR=1`, `timeout 5`, `xargs`),
    so `sudo cp a.py b.py` still names `cp` and its real destination — a
    case the old `seg[0] == cmd` rule silently missed. None means "cannot
    tell": the caller then keeps the OLD, broader reading for that segment,
    so an unrecognized shape never becomes fail-open.
    """
    i = 0
    saw_timeout = False
    while i < len(seg):
        t = seg[i]
        if _ENV_ASSIGN_RE.match(t):
            i += 1
            continue
        if t in _CMD_PREFIXES:
            saw_timeout = saw_timeout or t in ("timeout", "nice", "ionice")
            i += 1
            while i < len(seg) and seg[i].startswith("-") and seg[i] != "-":
                if seg[i] in _PREFIX_VALUE_FLAGS and i + 1 < len(seg):
                    i += 2
                else:
                    i += 1
            if saw_timeout and i < len(seg) and _DURATION_RE.match(seg[i]):
                i += 1
            continue
        if t.startswith("-"):
            return None  # an option we cannot place — stay fail-closed
        return i
    return None


def _extract_raw(command: str) -> tuple[list[str], bool]:
    if not command:
        return [], False
    targets: list[str] = []
    # Keep the ORIGINAL text: _space_out_redirects folds newlines into ` ; `,
    # which would destroy the heredoc shape the inline-program reader needs.
    original_command = command
    command = _space_out_redirects(_strip_heredoc_bodies(command))
    try:
        # No comments=True: `#` comments are already stripped line-wise in
        # _space_out_redirects (after the newline fold the text is one
        # line — a single `#` would eat everything past it).
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return [], False

    # Split command on && / || / ; / | / & — every per-command branch below
    # must scan its own segment, never the flat token stream, or operators
    # leak in as targets (2026-09-07: `git checkout -- a.py && git status |
    # head` yielded ['a.py', '&&', 'git', 'status', '|', 'head'] and the stop
    # hook denied on the phantom `&&`).
    _SHELL_OPS = ("&&", "||", ";", "|", "&")
    seg_tokens: list[list[str]] = []
    seg_index: list[list[int]] = []  # global token index per segment token
    _cur: list[str] = []
    _cur_idx: list[int] = []
    for _n, _t in enumerate(tokens):
        if _t in _SHELL_OPS:
            if _cur:
                seg_tokens.append(_cur)
                seg_index.append(_cur_idx)
                _cur, _cur_idx = [], []
        else:
            _cur.append(_t)
            _cur_idx.append(_n)
    if _cur:
        seg_tokens.append(_cur)
        seg_index.append(_cur_idx)

    # Indices allowed to act as a command word (see _command_word_index).
    # A segment whose prefix chain could not be placed contributes EVERY
    # index, so an unknown shape keeps the old, broader reading.
    cmd_allowed: set[int] = set()
    for _seg, _idxs in zip(seg_tokens, seg_index):
        _k = _command_word_index(_seg)
        if _k is None:
            cmd_allowed.update(_idxs)
        else:
            cmd_allowed.add(_idxs[_k])
        # `find … -exec touch f` runs touch too: the token after -exec is a
        # command word even though it is not the segment's first.
        for _j, _t in enumerate(_seg):
            if _t in ("-exec", "-execdir", "-ok") and _j + 1 < len(_seg):
                cmd_allowed.add(_idxs[_j + 1])

    def _seg_after(idx: int) -> list[str]:
        """Tokens after idx up to the next shell operator (this segment only)."""
        out: list[str] = []
        for t in tokens[idx + 1 :]:
            if t in _SHELL_OPS:
                break
            out.append(t)
        return out


    for i, tok in enumerate(tokens):
        if tok in _SHELL_OPS:
            continue
        # A command word only acts when it IS the command word: `canvas touch`
        # names a subcommand, so the word `touch` must not fire touch(1)'s
        # branch on the subcommand's flags. Arg-keyed branches (`of=`,
        # redirects) are position-independent and stay outside this guard.
        if i not in cmd_allowed and (tok in _WRITE_CMD_WORDS
                                     or tok.startswith("python")):
            continue
        if tok in (">", ">>"):
            # `>>` arrives as ONE token (the spacing pass keeps it whole); the
            # skip only guards a hand-spaced `> >` pair, whose second marker
            # would re-report the destination the first already claimed.
            if i and tokens[i - 1] in (">", ">>"):
                continue
            after = [t for t in _seg_after(i) if t not in (">", ">>")]
            if after and not after[0].startswith("&"):
                targets.append(after[0])
        elif tok == "tee":
            for t in _seg_after(i):
                if not t.startswith("-"):
                    targets.append(t)
                    break
        elif tok == "sed":
            after = _seg_after(i)
            has_i = any(
                t == "--in-place" or t.startswith("--in-place=")
                or t.startswith("-i")
                for t in after[:2]
            )
            if has_i:
                # Operand walk: stop at the first redirect operator (its
                # destination belongs to the redirect branch, `<` is a read),
                # skip an fd prefix, and consume the program exactly once —
                # an explicit `-e`/`-f` (or attached `-es…`/`-f…`) carries it,
                # else the first non-flag token is the inline `s/…/…/` string.
                # The old "tail[1:] / else tail[-1]" rule leaked operator
                # tokens as paths (`>`, `>>` once `>>` became one token) and
                # reported the script itself when no file followed
                # (`sed -i 's/a/b/'` → `s/a/b/`, which is_code_target accepts
                # by the extensionless fail-closed tail).
                program_taken = False
                files: list[str] = []
                j = 0
                while j < len(after):
                    t = after[j]
                    if t in _OP_TOKENS:
                        break
                    if t in ("-e", "-f"):
                        program_taken = True
                        j += 2  # skip the program / script file that follows
                        continue
                    if t.startswith("-"):
                        # attached program form: `-es/…/…/` / `-fprog.sed`
                        if (not t.startswith("--") and len(t) > 2
                                and t[1] in "ef"):
                            program_taken = True
                        j += 1
                        continue
                    if _fd_prefix(after, j):
                        j += 1
                        continue
                    if not program_taken:
                        # the inline program string — never a file operand
                        program_taken = True
                        j += 1
                        continue
                    files.append(t)
                    j += 1
                targets.extend(files)
        elif tok in ("cp", "mv", "install", "rsync", "ln"):
            # Operands come from THIS segment, not from `st[0] == tok`: a
            # prefixed call (`sudo cp a.py src/b.py`, `env X=1 mv a b`) never
            # has the verb at index 0, so the old scan reported nothing and
            # the copy destination escaped the gate (real session, 2026-11-16).
            #
            # `rsync` and `ln` name their destination the same way (E-183):
            # LAST operand, so `rsync -a /tmp/x src/a.py` and `ln -sf /tmp/x
            # src/a.py` overwrite a gated file while naming no target at all.
            # `ln -s TARGET` with no link name lands in the cwd under the
            # target's basename, which no operand states — it reports nothing
            # rather than guessing a path the command never spelled.
            _verbs_args = _seg_after(i)
            # `rsync -t` means "preserve times", not a target directory, so
            # only the copy verbs read the flag.
            carried, _verbs_args = (None, _verbs_args) if tok == "rsync" else \
                _take_target_directory(_verbs_args)
            if carried:
                # The file written is `DIR/<basename of each operand>`; joining
                # keeps the target inside the tree when DIR is (`src/x.py`)
                # and outside it when DIR is (`/tmp/x.py`), exactly like the
                # operand spelling `cp x.py src/` / `cp x.py /tmp/`.
                operands = _write_operands(_verbs_args)
                landed = [
                    f"{carried.rstrip('/')}/{pathlib.PurePosixPath(op.rstrip('/')).name}"
                    for op in operands if op.strip("/") and op != "-"
                ]
                targets.extend(landed or [carried])
            else:
                operands = _write_operands(_verbs_args)
                if operands and not (tok == "ln" and len(operands) < 2):
                    targets.append(operands[-1])
        elif tok == "curl":
            targets.extend(_output_flag_targets(_seg_after(i), ("-o", "--output"), "-o"))
        elif tok == "wget":
            # -O / --output-document write the fetched document; -o / --output-file
            # / --append-output write the log. Both are writes to the named path.
            _wget_args = _seg_after(i)
            targets.extend(_output_flag_targets(
                _wget_args, ("-O", "--output-document"), "-O"))
            targets.extend(_output_flag_targets(
                _wget_args, ("-o", "--output-file", "--append-output"), "-o"))
        elif tok == "sort":
            targets.extend(_output_flag_targets(_seg_after(i), ("-o", "--output"), "-o"))
        elif tok == "touch":
            targets.extend(_operand_targets(
                _seg_after(i),
                ("-d", "-t", "-r", "--date", "--reference", "--time",
                 "--timestamp", "--file")))
        elif tok == "truncate":
            targets.extend(_operand_targets(
                _seg_after(i), ("-s", "--size", "-r", "--reference")))
        elif tok in ("perl", "ruby"):
            targets.extend(_inplace_edit_targets(_seg_after(i)))
        elif tok.startswith("of="):  # dd of=/path
            targets.append(tok[3:])
        elif tok == "git":
            rest = _seg_after(i)
            if rest and rest[0] in ("apply", "am"):
                args_after = rest[1:]
                prefix = ""
                for t in args_after:
                    m2 = re.match(r"--directory=(.+)$", t)
                    if m2:
                        prefix = m2.group(1).rstrip("/") + "/"
                patch_path = next((t for t in args_after if not t.startswith("-")), None)
                if patch_path:
                    targets.extend(_read_patch_targets(patch_path, prefix))
            elif rest and rest[0] == "checkout" and "--" not in rest:
                # Separator-less checkout (`git checkout P`,
                # `git checkout REV P`) writes the tree like `git restore P`.
                targets.extend(_checkout_paths(rest[1:]))
            elif rest and rest[0] == "checkout" and "--" in rest:
                # Operands before any redirect only: `>`/`>>` (and a glued fd
                # prefix) are operators, never checked-out paths.
                targets.extend(_write_operands(rest[rest.index("--") + 1 :]))
            elif rest and rest[0] == "mv":
                # `git mv` writes the destination operand exactly as `mv` does;
                # without this arm the verb named no target and the rename was
                # read as a read (E-185).
                targets.extend(_git_mv_targets(rest[1:]))
            elif rest and rest[0] == "restore":
                # `git restore P` rewrites the working tree exactly like
                # `git checkout -- P` (E-183). The checkout branch above needs
                # the `--` separator, so restore's own shape (`git restore
                # src/a.py`, no `--`) named no target and the write was read as
                # a read.
                #
                # Flags are dropped with their VALUE (`-s HEAD`,
                # `--source origin/main`), so a revision argument is never
                # mistaken for a path. `.`/`./` name the whole tree, not a
                # path this write spells, and are dropped too; any other
                # operand is a pathspec and is reported — fail-closed, even
                # when it is a bare name (`git restore Makefile`) or a
                # directory (`git restore src/`), because the guard gates
                # those paths just as it gates `src/a.py`.
                cleaned: list[str] = []
                skip_value = False
                for t in rest[1:]:
                    if skip_value:
                        skip_value = False
                    elif t in ("-s", "--source"):
                        skip_value = True
                    elif t not in (".", "./"):
                        cleaned.append(t)
                targets.extend(_write_operands(cleaned))
        elif tok == "patch":
            rest = _seg_after(i)
            nonflags = [t for t in rest if not t.startswith("-")]
            if "<" in rest:
                j = rest.index("<")
                if j + 1 < len(rest):
                    targets.extend(_read_patch_targets(rest[j + 1]))
            elif len(nonflags) == 1:
                targets.extend(_read_patch_targets(nonflags[0]))
            elif len(nonflags) >= 2:
                targets.append(nonflags[0])
                targets.extend(_read_patch_targets(nonflags[1]))
        elif tok == "tar":
            args_after = _seg_after(i)
            _extract = False
            _skip_next = False
            _n = 0
            for t in args_after:
                _n += 1
                if _n > 32:
                    break
                if _skip_next:
                    _skip_next = False
                    continue
                if t in TAR_ARG_OPTS:
                    _skip_next = True
                    continue
                if t.startswith("-"):
                    if t.startswith("--extract") or t.startswith("-x"):
                        _extract = True
                    continue
                if t.startswith("x"):
                    _extract = True
                break
            if _extract:
                targets.extend(targets_from_tar(args_after))
        elif tok == "unzip":
            targets.extend(targets_from_unzip(_seg_after(i)))
        elif tok.startswith("python"):
            for m in re.finditer(
                r"""\bopen\(\s*['"]([^'"]+)['"]\s*,\s*['"](?:w|a|w\+|a\+)['"]\s*\)""",
                original_command,
            ):
                targets.append(m.group(1))
            for m in re.finditer(
                r"""(?<![.\w])(?:write_text|write_bytes|touch)\(\s*['"]([^'"]+)['"]""",
                original_command,
            ):
                targets.append(m.group(1))
            for m in re.finditer(
                r"""\b(?:copy|copyfile|copy2|move)\s*\([^,]+,\s*['"]([^'"]+)['"]""",
                original_command,
            ):
                targets.append(m.group(1))
            for m in re.finditer(
                r"""\bos\.(?:rename|replace)\s*\([^,]+,\s*['"]([^'"]+)['"]""",
                original_command,
            ):
                targets.append(m.group(1))
    # Interpreter inline-eval branch — evaluated ONCE for the whole command
    # (the old per-token elif re-scanned the flat command text for every token
    # that fell through, appending the same quoted candidates N times).
    # Candidates are the quote-delimited paths in the command: inline eval code
    # is passed as a quoted string, so a dotted quoted path inside it is a
    # likely write destination. The invoked script operand itself is never a
    # candidate here: eval mode requires the flag BEFORE the operand.
    opaque_inline_write = False
    _inline_is_eval = any(_interpreter_eval_hit(seg) for seg in seg_tokens)
    _prints_only = _inline_is_eval and _inline_prints_only(original_command)
    # A print-only program is the narrower twin of the read-only case below:
    # the heredoc shape (`python3 - <<'PY' … PY`) is already an eval hit, so the
    # gate has to be applied to the branch itself, not only to `-c`.
    if _inline_is_eval and not _prints_only and not _inline_readonly(original_command):
        before_inline = len(targets)
        inline_var_targets, inline_var_unresolved = _inline_var_write_targets(
            original_command)
        for t in inline_var_targets:
            if t and t not in targets:
                targets.append(t)
        inline_scan = _mask_inline_import_literals(original_command)
        for m in re.finditer(r"""['"]([^'"]+\.[A-Za-z0-9]+)['"]""", inline_scan):
            token = m.group(1)
            if ("/" not in token and "\\" not in token
                    and not _INLINE_CODE_EXT_RE.search(token)):
                continue  # a dotted identifier, not a path (E-174)
            if is_code_target(token):
                targets.append(token)
        for m in re.finditer(r"""['"](?=([^'"]*)['"])""", inline_scan):
            s = m.group(1)
            if not s or re.search(r"\.[A-Za-z0-9]+$", s):
                continue
            base = pathlib.PurePosixPath(s).name.lower()
            first = s.split("/", 1)[0].lstrip(".")
            if (first in CODE_DIRS and ("/" in s or "\\" in s)) or base in CODE_BASENAMES:
                if is_code_target(s):
                    targets.append(s)
        # Fail closed on an OPAQUE interpreter write (critique #4): inline code
        # can build its destination at runtime (`p = 'src/x'; open(p + '.py',
        # 'w')`) or hand the write to a compiled binary, so static regexes
        # cannot name the target. If the inline code carries a write/dynamic
        # exec marker and we resolved no COMPLETE path (a filename with an
        # extension) from it, report an UNRESOLVED write instead of silently
        # allowing it. Recognizably read-only code never reaches this branch
        # (`_inline_readonly` above), and plain `print(1)` carries no write
        # marker, so the false-positive class that blocked a legitimate read
        # (2026-10-01) stays closed.
        inline_targets = targets[before_inline:]
        resolved_complete = any(
            re.search(r"\.[A-Za-z0-9]+$", t) for t in inline_targets)
        if ((not resolved_complete or inline_var_unresolved)
                and _INLINE_WRITE_RE.search(original_command)):
            opaque_inline_write = True
    # Drop unexpanded shell variable targets (e.g. $spool_file, ${OUT_DIR}/x)
    kept = [t for t in targets if t and "$" not in t]
    dropped = any(t and "$" in t for t in targets) or opaque_inline_write
    return kept, dropped

