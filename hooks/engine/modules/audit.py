"""Audit logic for PostToolUse hook.

Log-only (Faz 3): every invocation appends ONE redacted JSON line to the
audit trail and returns. No blackboard reads/writes, no canvas/bridge
mutation, no per-call board I/O — record-graph tracking belongs to the
skill-side CLI (blackboard.py), not to the per-write hot path.
"""

import json
import pathlib
import re
import sys
import time
from typing import Any

from .config import log_file
from .utils import (brief_text, counted_list, dod_issues, has_dod_content,
                    repo_root, scan_dod_items)


# Read-only call detection (2026-09-25, LIMX OpenHands session): the audit
# trail logged EVERY PostToolUse — including `ls`, `find`, `git status`,
# `wc -l` and file_editor `view` calls. In that session 423/652 tool blocks
# (65%) were hook allow echoes and the log filled with read-only noise the
# stop report then had to wade through. Read-only calls carry no
# methodology signal (guard already allows them; kopru checks need content),
# so audit() skips them: no log line, no I/O, immediate allow.
#
# The one exception is outcome, not input: a read-only command whose OUTPUT
# matches a known cross-platform failure signature IS logged (command_failure
# below). Noise is "ls succeeded"; a failure is the signal the trail exists
# to show — B-003's zsh nomatch abort and B-004's path collapse both died
# unrecorded behind this skip.
#
# Kept local (not imported from guard.py) so the audit hot path stays
# blackboard/gate-free per the Faz-1 lazy-import contract. The two patterns
# below mirror guard._is_git_commit / guard._DEPLOY_CMD_RE — commit/deploy
# commands are ALWAYS logged even when they resolve no file target.
_AUDIT_COMMIT_RE = re.compile(r"\bgit\b.*\bcommit\b")
# A kernel mutation writes workflow state, so it is never a "read-only" call —
# the fast exit would swallow the one turn the human channel exists to show
# (E-175). The verb must follow the script as a shell token, not sit in prose.
_AUDIT_WORKFLOW_RE = re.compile(
    r"workflow\.py\s+(?:complete|block|resume|flag|create|adopt)\b")
def _workflow_mutation_verb(command: str) -> str:
    """Verb of a workflow.py mutation call (`complete`/...), or "" (E-536).

    Delegates to the dependency-free shell-token parser shared with the guard
    threshold (E-537): global options before the verb are valid CLI spellings,
    and a prose mention (`echo "workflow.py complete"`) is not an invocation.
    """
    from .workflow_cmd import mutation_verb
    return mutation_verb(command)


_AUDIT_DEPLOY_RE = re.compile(
    r"(?i)(?:"
    r"\bterraform\s+(?:apply|destroy|plan)\b|"
    r"\bkubectl\s+(?:apply|rollout|deploy)\b|"
    r"\bdocker\s+(?:compose\s+)?(?:up|deploy)\b|"
    r"\bansible\s+(?:playbook|deploy)\b|"
    r"\bgit\s+push\s+(?:origin|upstream)\s+(?:main|master|production|prod)\b|"
    r"\b部署\b|"
    r"\bdeploy\b"
    r")"
)

# file_editor verbs that never mutate a file (OpenHands view/open/search).
_READONLY_EDITOR_COMMANDS = frozenset({"view", "open", "search", "list", "show"})
# file_editor verbs that DO mutate the file. A write verb is a write even when
# the body is empty (a create/truncate still changes the tree).
_WRITE_EDITOR_COMMANDS = frozenset({
    "create", "write", "write_file", "edit", "replace", "str_replace",
    "insert", "append", "undo_edit",
})
# Keys an edit carries its body under. `content` is only the whole-file shape:
# Claude Code's Edit normalizes to old_string/new_string, OpenHands uses
# old_str/new_str on str_replace/insert, a notebook edit uses new_str or
# Claude Code's NotebookEdit `new_source`. Deciding "write" from `content`
# alone read every one of them as a read-only call, so incremental edits never
# reached the trail (2026-10-03, E-064).
_WRITE_PAYLOAD_KEYS = (
    "content", "new_str", "new_string", "old_str", "old_string",
    "insert_line", "edits", "diff", "patch", "patchText", "replacement",
    "new_source",
)
# Claude Code's NotebookEdit mutates through `edit_mode`; `delete` carries no
# replacement body, so body keys alone would read it as a read-only call.
_NOTEBOOK_MUTATION_MODES = frozenset({"insert", "replace", "delete"})


def _has_write_payload(tool_input: dict) -> bool:
    """True when an edit body is present, under any of the write-payload keys.

    `content` keeps its historical rule (non-empty to count); the edit keys
    count on presence, since an edit always carries a replacement body.
    """
    for key in _WRITE_PAYLOAD_KEYS:
        if key not in tool_input:
            continue
        value = tool_input[key]
        if key == "content":
            if value is not None and str(value).strip():
                return True
            continue
        if value not in (None, "", [], {}):
            return True
    return False


# --- cross-platform command-failure signatures ------------------------------
#
# The agent sees its own shell error; the TRAIL is what lets a later session
# count failures per class — and every output_summary in the shipped trail is
# null (the audit read `tool_output`, a key no harness sends; Claude Code's
# PostToolUse payload carries the outcome as `tool_response`), so no command
# failure, on either OS, was ever recorded. Each signature below is a failure
# class a research record MEASURED, paired with the one bounded correction
# that fixes it; unknown output yields no signature and no hint (silence
# beats a wrong hint, and one hint per failing call keeps the edge bounded):
#   B-002 S1  `$M` set in an earlier call expands empty → command not found
#   B-003     zsh (macOS) cancels the WHOLE command on an unmatched glob
#   B-004 S2  a native `C:\…` path collapses inside a POSIX shell
#   B-004 S1  PowerShell is a different vocabulary (no grep/sed; PS 5.1 no `&&`)
#   macOS     GNU-style `sed -i 's/…/'` under BSD sed → invalid command code
# The signature below is a SHELL diagnostic, not the words "no matches".
# E-177: the pre-fix pattern matched the harness's own label
# (`returnCodeInterpretation: "No matches found"`) on a grep that simply
# found nothing, so the agent was told a glob abort had happened.
_COMMAND_FAILURES = (
    ("glob_nomatch",
     re.compile(r"(?im)(?:^|[\n;])\s*(?:zsh|bash|dash|sh|fish):\s*no match(?:es)?\b"),
     "Command aborted by an unmatched glob — zsh (macOS) cancels the whole "
     "line when a pattern matches nothing: confirm the target exists before "
     "a `path/*` command, and never let a glob decide whether the rest runs."),
    # E-181: the FILESYSTEM TOOL prints this, with its name at line start. A
    # bare phrase matched any file naming it — the module's own tests and the
    # shipped bench both did, so reading them bought a forward-slash correction.
    # Only the COLLAPSED drive form is a backslash problem: `C:/Users/x` reached
    # the tool intact, and `'notes:draft.md'` is a filename, not a drive.
    ("backslash_path",
     re.compile(r"(?im)^\s*(?:ls|cat|cp|mv|rm|stat|file|find|cd|dir|type|test|"
                r"touch|mkdir|chmod)\s*:\s*cannot access\s+['\"]?[a-z]:[^/\\]"),
     "A native backslash path collapsed inside the POSIX shell — rewrite it "
     "with forward slashes (`C:/Users/...` works in Bash, PowerShell and "
     "Python alike)."),
    # E-180: these are PROGRAM diagnostics, not phrases. This module's own
    # failure table names them, so reading the table must stay silent. PowerShell
    # quotes the term it could not resolve and names the error id; cmd.exe quotes
    # the command it could not find; the token message quotes the token.
    ("powershell_dialect",
     re.compile(r"(?im)(?:^\s*\S+\s*:\s*The term ['\"][^'\"\n]+['\"] is not "
                r"recognized as the name of a cmdlet"
                r"|\bFullyQualifiedErrorId\s*:\s*CommandNotFoundException\b"
                r"|['\"][^'\"\n]+['\"] is not recognized as an internal or "
                r"external command"
                r"|\bThe token ['\"][^'\"\n]+['\"] is not a valid statement "
                r"separator\b)"),
     "Shell dialect mismatch — PowerShell has no grep/sed/ls flags and PS 5.1 "
     "has no `&&`: run POSIX pipelines in the Bash tool or use the cmdlet "
     "equivalents (Bash = POSIX sh; PowerShell = PowerShell)."),
    # E-180: `sed` prefixes its own diagnostic (`sed: 1: "file": invalid command
    # code f`). The bare phrase also appears in this module's table and in docs.
    ("bsd_sed",
     re.compile(r"(?im)^\s*sed:\s*[^\n]{0,80}?\binvalid command code\b"),
     "GNU-style `sed -i 's/…/'` fails under BSD sed (macOS) — use "
     "`sed -i.bak 's/…/' file`, which works on both, or `sed -i '' …` on "
     "macOS only."),
    # E-179: the phrase alone is not a diagnostic — this module's own source
    # and any `grep -rn "command not found"` contain it. A shell names the
    # word that failed and then says the phrase on the SAME line:
    #   bash: line 1: rg: command not found      zsh: command not found: rg
    #   sh: 1: foo: command not found            /bin/bash: line 7: x: ...
    # fish uses different words (`fish: Unknown command: rg`) and is left
    # silent rather than guessed at.
    ("command_not_found",
     re.compile(r"(?im)^\s*(?:\S*/)?(?:zsh|bash|dash|sh|fish|ksh)\s*:\s*"
                r"(?:(?:line\s+)?\d+\s*:\s*)?(?:[^\n:]{1,60}:\s*)?"
                r"command not found\b"),
     "The command never resolved — check the tool exists in THIS shell and "
     "that nothing relies on a shell variable from an earlier tool call "
     "(every call is a fresh shell: run commands self-contained with literal "
     "paths)."),
    # Application-level failures below follow the E-177/E-180 rule: each is a
    # PROGRAM DIAGNOSTIC anchored to a line start / client prefix / error code,
    # never a bare phrase. This module's own source and tests must stay silent
    # when read as output.
    ("db_deadlock",
     re.compile(r"(?m)^\s*(?:ERROR|FATAL):\s+deadlock detected\b"
                r"|^\s*DETAIL:\s+Process \d+ waits for .*; blocked by process\b"
                r"|^\s*ERROR 1213 \(40001\):\s*Deadlock found when trying to get lock\b"
                r"|^\s*(?:sqlite3\.OperationalError|sqlite3\.DatabaseError):\s*database is locked\b"
                r"|^\s*Error:\s*database is locked\b"
                r"|^\s*Msg 1205, Level 13, State 51\b"
                r"|^\s*Transaction \(Process ID \d+\) was deadlocked\b"
                r"|^\s*[\w.]*(?:DeadlockDetected|OperationalError|DatabaseError):\s*(?:\([^)\n]*\)\s*)?deadlock detected\b"
                r"|^\s*(?:pymysql|MySQLdb)\.\w+: \((?:1213|40001), ['\"]Deadlock found when trying to get lock"),
     "The database transaction deadlocked — order writes consistently and "
     "retry the transaction with backoff; for SQLite set a busy_timeout and "
     "use BEGIN IMMEDIATE. Do not blindly repeat the same transaction shape."),
    ("db_connection_refused",
     re.compile(r"(?m)^\s*(?:psql: error: connection to server at .* failed: Connection refused"
                r"|(?<!\w)could not connect to server: Connection refused"
                r"|ERROR 2002 \(HY000\):\s*Can't connect to local MySQL server"
                r"|(?:psql|pg_isready|mysql|maria|mysqldump|redis-cli|mongosh):.*(?:Connection refused|Can't connect))\b"
                r"|^\s*[\w.]*(?:OperationalError|InterfaceError|ConnectionError):\s*(?:\([^)\n]*\)\s*)?(?:connection to server at .* failed: Connection refused|could not connect to server: Connection refused|Can't connect to (?:local )?(?:MySQL|PostgreSQL|server))\b"
                r"|^\s*(?:Error|AggregateError):\s*connect ECONNREFUSED\b"),
     "The database server is not accepting connections — confirm the service "
     "is running, the host/port are right, and credentials or a socket path "
     "did not shift before retrying the command."),
    ("port_in_use",
     re.compile(r"(?m)^\s*Error:\s*listen EADDRINUSE: address already in use\b"
                r"|^\s*OSError:\s*\[Errno (?:48|98|10048)\]\s*Address already in use\b"
                r"|^\s*java\.net\.BindException:.*Address already in use\b"
                r"|^\s*listen tcp\S*\s+.*bind: address already in use\b"),
     "The port is already bound — find and stop the process holding it (or "
     "pick another port) instead of retrying the same bind."),
)


# `tool_response` is a MAPPING in every harness that sends one, and the mapping
# is not always flat: Claude Code carries `stdout`, `stderr`, `interrupted` and
# `returnCodeInterpretation` at the top level, while another adapter wraps the
# same thing one level down (`{'output': {'exit': 0, 'output': '...'}}`,
# observed in this checkout's trail 2026-11-17). Only output-bearing values are
# process output; an interpretation of the exit code is the harness's summary
# of the CALL. Stringifying the envelope let that label be scanned as command
# text (E-177), and a flat extractor then read `status: ok` while dropping the
# nested command-not-found (E-178).
_OUTPUT_FIELDS = frozenset({
    "stdout", "stderr", "output", "content", "text", "result", "log", "logs",
})
_NON_OUTPUT_FIELDS = frozenset({
    "returncodeinterpretation", "returncode", "exitcode", "exit", "code",
    "status", "success", "ok", "interrupted", "isimage",
    "nooutputexpected", "truncated", "duration", "elapsed", "cwd", "command",
    "metadata",
})
# Past this depth the envelope stops yielding output. A harness nesting deeper
# than this gets silence, never a guessed failure class (one bounded walk).
_MAX_OUTPUT_DEPTH = 4


def _collect_output(value, depth: int = 0) -> list[str]:
    """Text values that are command output, walking a harness envelope."""
    if isinstance(value, str):
        return [value] if value else []
    if depth >= _MAX_OUTPUT_DEPTH:
        return []
    if isinstance(value, dict):
        keys = [key for key in value if str(key).lower() in _OUTPUT_FIELDS]
        if not keys:
            # No named output field at this level: descend only into nested
            # containers. A bare string under an unknown key (a status word)
            # is not output, and must not be read as it.
            keys = [key for key, item in value.items()
                    if str(key).lower() not in _NON_OUTPUT_FIELDS
                    and isinstance(item, (dict, list, tuple))]
        parts: list[str] = []
        for key in keys:
            parts.extend(_collect_output(value[key], depth + 1))
        return parts
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            parts.extend(_collect_output(item, depth + 1))
        return parts
    return []


def command_output_text(tool_output) -> str:
    """The command's own output from a harness envelope, never its metadata.

    Walks nested mappings and lists, reads only output-bearing fields (or the
    containers they live in), and stops at a bounded depth. Metadata fields and
    scalars (`status`, `exit`, flags) never contribute.
    """
    return "\n".join(_collect_output(tool_output))


_EXIT_CODE_FIELDS = frozenset({
    "exit_code", "exitcode", "return_code", "returncode", "exit",
})


def _exit_code_values(value, depth: int = 0) -> list[int]:
    if depth >= _MAX_OUTPUT_DEPTH:
        return []
    if isinstance(value, dict):
        found: list[int] = []
        for key, item in value.items():
            if str(key).lower() in _EXIT_CODE_FIELDS and not isinstance(item, bool):
                if isinstance(item, int):
                    found.append(item)
                elif isinstance(item, str) and re.fullmatch(r"-?\d+", item.strip()):
                    found.append(int(item.strip()))
            found.extend(_exit_code_values(item, depth + 1))
        return found
    if isinstance(value, (list, tuple)):
        found = []
        for item in value:
            found.extend(_exit_code_values(item, depth + 1))
        return found
    return []


def command_exit_code(tool_output) -> int | None:
    """Numeric exit code carried by a harness envelope, or None (fail-open).

    Only explicit exit-status fields count; a harness label such as
    `returnCodeInterpretation` is not a code. Conflicting values return None so
    a mixed envelope never authorizes a fallback (E-543).
    """
    try:
        values = _exit_code_values(tool_output)
    except Exception:
        return None
    if not values or len(set(values)) != 1:
        return None
    return values[0]


# The one view of an output that BOTH the classifier and the trail use (E-182).
# Every signature is anchored to a line start, so a repr (escaped `\n`) has no
# anchor and a head-only cut loses a tail traceback: either one left a stored
# row unable to reproduce the class it recorded.
_OUTPUT_WINDOW = 4000


def _output_window(text: str, limit: int = _OUTPUT_WINDOW) -> str:
    """Head+tail of `text`, so a diagnostic at either end survives the cut."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return (text[:half] + f"\n…[{len(text) - limit} chars omitted]…\n"
            + text[-half:])


def command_failure(tool_name: str, tool_output) -> tuple[str, str] | None:
    """(kind, bounded correction) when a terminal output shows a known
    cross-platform failure; None otherwise.

    Only terminal output is inspected, only against the fixed table above.
    The match window keeps the hot path off multi-MB outputs: these failures
    print at the head (nomatch, command-not-found) or the tail (tracebacks).
    """
    if tool_name != "terminal" or not tool_output:
        return None
    s = command_output_text(tool_output)
    if not s:
        return None
    hay = _output_window(s)
    for kind, rx, hint in _COMMAND_FAILURES:
        if rx.search(hay):
            return kind, hint
    return None


def is_readonly_call(
    tool_name: str, tool_input: dict, *, powershell: bool = False
) -> bool:
    """True when the call cannot mutate project state (safe to skip logging)."""
    if tool_name == "terminal":
        cmd = str((tool_input or {}).get("command", "") or "")
        if not cmd.strip():
            return True
        if (_AUDIT_COMMIT_RE.search(cmd) or _AUDIT_DEPLOY_RE.search(cmd)
                or _workflow_mutation_verb(cmd)):
            return False
        try:
            from .bash_targets import extract_bash_targets_ex
            targets, dropped = extract_bash_targets_ex(cmd, powershell=powershell)
            # A dropped destination is still a write (the guard treats it as
            # one and warns); skip only when there is no static target AND
            # nothing was dropped, so the guard's blind spot is recorded in
            # the trail instead of vanishing from it.
            return not targets and not dropped
        except Exception:
            return False
    if tool_name in ("file_editor", "notebook_editor"):
        ti = tool_input or {}
        verb = str(ti.get("command", "") or "").strip().lower()
        if verb in _READONLY_EDITOR_COMMANDS:
            return True
        if verb in _WRITE_EDITOR_COMMANDS:
            return False
        if tool_name == "notebook_editor":
            edit_mode = str(ti.get("edit_mode") or "").strip().lower()
            if edit_mode in _NOTEBOOK_MUTATION_MODES:
                return False
        # No/unknown verb: a write iff an edit payload is present.
        return not _has_write_payload(ti)
    return False


# The fixed first sentence every session-start inject carries. Exported so the
# tests pin the contract in one place instead of re-typing it (and so a change
# here is visibly a contract change, not an incidental string edit).
#
# The path-form clause exists because the guard's target detection and every
# shell probe share one dialect problem: on Windows a native `C:\Users\…` path
# collapses inside a POSIX shell (`ls C:\a\b` reads as `ls C:ab`), which a real
# win32 Claude Code session hit repeatedly. Forward slashes are the one path
# form Bash, PowerShell and Python all accept.
#
# The second clause is shell-state discipline (2026-10-01 graph-engineering-arge
# session): the agent set `M=<metodoloji-root>` in one tool call and used `$M`
# in later ones — each Bash/hook call is a fresh shell, so the variable was gone
# and the command ran as an empty expansion (the agent hit it twice in one
# session and called it "yine $M sorunu"). The session edge already prints the
# literal roots, so it is where the rule belongs: one bounded sentence, never a
# filesystem hunt.
#
# The glob clause is the third measured dialect abort (B-003: an unmatched
# glob cancelled the whole zsh command in a real session; the steps that warn
# about it are documentation only). The session edge is where the other two
# rules already live, so the third joins them.
FIXED_SESSION_CONTEXT = (
    "METODOLOJI session started. Record chain: E → IR → SP → S → QR → PR. "
    "Run every command self-contained — a shell variable set in one tool "
    "call does not exist in the next (`M=...` then `$M` expands empty); "
    "use the literal {metodoloji-root}/{project-root} roots named in this "
    "context. Write every path with forward slashes on every OS — "
    "`C:/Users/...` works in Bash, PowerShell and Python, while a `C:\\...` "
    "path collapses inside a POSIX shell. Match the dialect to the shell tool "
    "you call (Bash = POSIX sh; PowerShell = PowerShell). Guard globs — an "
    "unmatched pattern cancels the whole command in zsh (macOS), so confirm "
    "the target exists before running a `path/*` command."
)

# The configured languages, on the session edge (E-173). `communication_language`
# and `document_output_language` were reachable only through orient.py, which
# runs when a SKILL loads — a plain conversation runs no skill, so a project
# configured Turkish answered in English until the first skill opened
# (2026-11-16 session: "the config has no effect"). Every runtime injects THIS
# handler's context (bootstrap.sh, Hermes session_context, OpenCode), so the
# sentence belongs here, once.
#
# Both values are PROJECT data that lands in a prompt: a language name is a few
# words, so anything longer or carrying a newline is not one and is dropped —
# docs/config.toml must not be able to add a context line.
_LANGUAGE_VALUE_MAX = 40
_LANGUAGE_VALUE_WORDS = 3
_LANGUAGE_VALUE_RE = re.compile(r"[\w ()-]+", re.UNICODE)
def _core_config(root: str) -> dict:
    """The project's resolved `core` table, through the ONE merge.

    resolve_config.py owns the layer order (plugin team/user < project
    docs/team/user). Reading a config file here directly would be a second
    opinion about what the user configured — the defect E-146/E-147 closed.
    Loaded lazily: the audit hot path never pays for this import.
    """
    import importlib.util
    path = (pathlib.Path(__file__).resolve().parents[2]
            / "scripts" / "resolve_config.py")  # <root>/hooks/scripts/
    spec = importlib.util.spec_from_file_location("audit_resolve_config", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return (module.resolve(root) or {}).get("core") or {}

def _language_sentence(root: str) -> str:
    """`Language: answer the user in X; write every document in Y.` or "".

    Fail-open: a config that cannot be read leaves the fixed sentence alone,
    exactly as an absent one does. Bounded: see the caps above.
    """
    try:
        core = _core_config(root)
    except Exception:
        return ""
    clauses = []
    for label, key in (("answer the user in", "communication_language"),
                       ("write every document in", "document_output_language")):
        value = " ".join(str(core.get(key) or "").split())
        if (value and len(value) <= _LANGUAGE_VALUE_MAX
                and len(value.split()) <= _LANGUAGE_VALUE_WORDS
                and _LANGUAGE_VALUE_RE.fullmatch(value)):
            clauses.append(f"{label} {value}")
    return "Language: " + "; ".join(clauses) + "." if clauses else ""

# Preview caps for the audit trail: bodies never land whole in the log.
_INPUT_PREVIEW_LEN = 300
_OUTPUT_PREVIEW_LEN = 500
# Keys whose values are file/command bodies, not metadata — preview only.
# The edit-body keys (new_str/old_str/…) MUST be here or the very content the
# module promises never to log whole lands in the trail at full length.
_BODY_KEYS = frozenset({
    "content", "code", "source", "text", "body", "output",
    "old_str", "new_str", "old_string", "new_string", "new_source",
    "diff", "patch", "edits",
})


def _redacted_input(tool_input: dict) -> dict:
    """Copy tool input with body values reduced to preview + length.

    Paths, commands and flags stay whole (stop/guard need them); only
    potentially large or sensitive bodies are cut.
    """
    redacted: dict[str, Any] = {}
    for key, value in tool_input.items():
        if key in _BODY_KEYS and isinstance(value, str) and len(value) > _INPUT_PREVIEW_LEN:
            redacted[key] = value[:_INPUT_PREVIEW_LEN] + f"... [truncated {len(value)} chars]"
        elif key in _BODY_KEYS and isinstance(value, list):
            joined = "\n".join(str(v) for v in value)
            if len(joined) > _INPUT_PREVIEW_LEN:
                redacted[key] = joined[:_INPUT_PREVIEW_LEN] + f"... [truncated {len(joined)} chars]"
            else:
                redacted[key] = value
        else:
            redacted[key] = value
    return redacted


def _check_kopru_consumption(tool_name: str, tool_input: dict,
                             root: str | None = None) -> list[str]:
    """Check if bridge outputs exist for recently modified files.

    Scoped to the modified file only (never a directory scan): a QR edit
    without structurally sound DoD items warns; the done-story→QR chain check
    lives in check-plugin.sh (static audit), not on the per-write hot path.
    QR DoD content is validated with the SAME rules and parser the guard
    applies to a story's Definition of Done (.utils.dod_issues) — identifier
    on every item plus a recorded verification — so the two layers can never
    disagree about what "valid DoD" means.

    Neither path shape nor payload shape may skip the check: a native
    Windows path (`C:\\…\\QR-001.md`) matches like a forward-slash one, and
    an incremental edit that carries no `content` body (Claude Code Edit
    old_string/new_string, OpenHands str_replace — the payload diversity
    E-064 documented for writes) is validated against the file on disk,
    which PostToolUse already reflects. Fail-open: an unreadable file
    returns no warning.
    """
    warnings: list[str] = []

    if tool_name == "file_editor":
        path = tool_input.get("path", "")
        if not path:
            return warnings

        # Check: QR-NNN.md modified → should carry DoD verification items.
        # Separator-agnostic (the pinned backslash BUG: the slash-anchored
        # regex never matched a native Windows path, so the whole check was
        # silently skipped on that platform).
        normed = path.replace("\\", "/")
        if re.search(r"/QR-\d+\.md$", normed, re.IGNORECASE):
            content = str(tool_input.get("content", "") or "")
            if not content:
                # No whole-file body in the payload → the tool already ran
                # (PostToolUse), so the file on disk IS the current content.
                # Fail-open: a missing/unreadable file never turns this hot-
                # path check into noise (the old silent skip stays for it).
                try:
                    p = pathlib.Path(normed)
                    if not p.is_absolute():
                        p = pathlib.Path(root or repo_root({})) / p
                    content = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    return warnings
            if not has_dod_content(content):
                warnings.append(
                    f"Bridge inconsistency: {path} does not contain DoD items. "
                    f"The QR record may be missing or incorrectly created."
                )
                return warnings
            # DoD content is referenced but no bullet/table item parsed → the
            # QR only repeats the words, it does not record the verification.
            if not scan_dod_items(content, qr=True):
                warnings.append(
                    f"Bridge inconsistency: {path} mentions DoD but has no DoD items "
                    f"(expected '- DoD-NNN …' bullets or a '| DoD-NNN | … |' table)."
                )
            # Structural defects — the guard's DoD rules applied to QR content.
            for issue in dod_issues(content, qr=True):
                warnings.append(f"Bridge inconsistency: {path} — {issue}")

    return warnings


def _workflow_peek(root: str) -> str:
    """One read-only sentence about unfinished workflow runs (fail-open → "").

    The kernel lives in the plugin tree next to hooks/, not in a module of this
    engine — the engine deliberately owns no workflow logic, so this imports the
    kernel lazily (path derived from __file__, never guessed) and returns ""
    whenever the tree or the state is absent. Fail-open is the contract: a
    session must open even if the kernel cannot be reached.
    """
    try:
        plugin_root = str(pathlib.Path(__file__).resolve().parents[3])
        if plugin_root not in sys.path:
            sys.path.insert(0, plugin_root)
        from hooks.workflow import advisory
        return advisory.peek(root)
    except Exception:
        return ""


def _json_objects(text: str) -> list[dict]:
    """Every top-level JSON object in `text`, in order (noise tolerated)."""
    decoder = json.JSONDecoder()
    objects: list[dict] = []
    index = 0
    while index < len(text):
        start = text.find("{", index)
        if start == -1:
            break
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(value, dict):
            objects.append(value)
        index = end
    return objects


def _is_readonly_cli_payload(data: dict) -> bool:
    """True for a workflow.py read-surface result (status/next/list/history)."""
    if "runs" in data or "history" in data or "after" in data:
        return True
    if "total_stages" in data:
        return True
    return "id" in data and "stages" in data


def _looks_like_cli_mutation(data: dict) -> bool:
    return (isinstance(data, dict) and "ok" in data
            and not _is_readonly_cli_payload(data))


def _workflow_cli_payload(tool_output, command: str = "") -> dict:
    """The mutation result printed by workflow.py, or {} (fail-open).

    A compound shell command prints one JSON object per workflow.py invocation
    (`status && complete` emits both). Parse every top-level object rather than
    the whole text: when the command's invocation order matches the output
    objects, pick the last mutation invocation's object; otherwise drop
    read-surface objects and take the last mutation-shaped one (E-541).
    """
    try:
        text = command_output_text(tool_output).strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
        objects = _json_objects(text)
        if not objects:
            return {}
        if len(objects) == 1:
            return objects[0]
        if command:
            try:
                from .workflow_cmd import MUTATION_VERBS, invocations
                runs = invocations(command)
            except Exception:
                runs = []
            if len(runs) == len(objects):
                for run, data in reversed(list(zip(runs, objects))):
                    if run.get("verb") in MUTATION_VERBS:
                        return data
        mutation_objects = [obj for obj in objects
                            if _looks_like_cli_mutation(obj)]
        if mutation_objects:
            return mutation_objects[-1]
        return {}
    except Exception:
        return {}


def _workflow_stage_arg(command: str) -> str:
    """The `--stage` value of the last complete invocation, or ""."""
    try:
        from .workflow_cmd import invocations
        stage = ""
        for run in invocations(command):
            if run.get("verb") != "complete":
                continue
            args = [str(arg) for arg in (run.get("args") or [])]
            for index, arg in enumerate(args):
                if arg == "--stage" and index + 1 < len(args):
                    stage = args[index + 1]
                elif arg.startswith("--stage="):
                    stage = arg.split("=", 1)[1]
        if stage:
            return stage
    except Exception:
        pass
    match = re.search(r"--stage(?:=|\s+)(['\"]?)([^\s'\"]+)\1",
                      str(command or ""))
    return match.group(2) if match else ""


def _workflow_option_value(args: list[str], name: str) -> str:
    value = ""
    for index, arg in enumerate(args):
        if arg == name and index + 1 < len(args):
            value = args[index + 1]
        elif arg.startswith(name + "="):
            value = arg.split("=", 1)[1]
    return str(value or "").strip()


def _workflow_cli_records(tool_output, command: str = "") -> list[dict]:
    """Every mutation result object paired with its invocation, in order (E-544).

    A compound command can complete several stages or runs, and each
    workflow.py invocation prints its own JSON object. Pair objects with the
    parsed invocations when their counts agree and keep only mutation verbs;
    fall back to the primary mutation payload so malformed or noisy output
    stays fail-open. Returns [] when no workflow result was parsed.
    """
    try:
        primary = _workflow_cli_payload(tool_output, command)
        if not isinstance(primary, dict) or not primary:
            return []
        text = command_output_text(tool_output).strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            single = parsed if isinstance(parsed, dict) else None
        except ValueError:
            single = None
        runs: list[dict] = []
        mutation_runs: list[dict] = []
        if command:
            try:
                from .workflow_cmd import MUTATION_VERBS, invocations
                runs = invocations(command)
            except Exception:
                runs = []
            mutation_runs = [run for run in runs
                             if run.get("verb") in MUTATION_VERBS]
        if single is not None:
            run = mutation_runs[-1] if mutation_runs else {}
            completed = single.get("completed")
            if isinstance(completed, list) and completed:
                completed_set = {str(s) for s in completed}
                for candidate in reversed(mutation_runs):
                    candidate_args = [str(a) for a
                                      in (candidate.get("args") or [])]
                    if _workflow_option_value(
                            candidate_args, "--stage") in completed_set:
                        run = candidate
                        break
            return [{
                "verb": str(run.get("verb") or ""),
                "args": [str(a) for a in (run.get("args") or [])],
                "data": single,
            }]
        objects = _json_objects(text)
        if not objects:
            return []
        if runs and len(runs) == len(objects):
            records: list[dict] = []
            for run, data in zip(runs, objects):
                verb = str(run.get("verb") or "")
                if verb not in MUTATION_VERBS:
                    continue
                records.append({
                    "verb": verb,
                    "args": [str(a) for a in (run.get("args") or [])],
                    "data": data,
                })
            if records:
                return records
        mutation_objects = [obj for obj in objects
                            if _looks_like_cli_mutation(obj)]
        if not mutation_objects:
            return [{"verb": "", "args": [], "data": primary}]
        if len(mutation_objects) == len(mutation_runs):
            return [{
                "verb": str(run.get("verb") or ""),
                "args": [str(a) for a in (run.get("args") or [])],
                "data": data,
            } for run, data in zip(mutation_runs, mutation_objects)]
        return [{"verb": "", "args": [], "data": data}
                for data in mutation_objects]
    except Exception:
        return []


def _workflow_cli_rows(records, command: str = "") -> list[dict]:
    """Transition rows for every successful CLI `complete` record (E-544).

    Each row uses its OWN invocation's `--stage` argument (or `--stage=value`),
    so a compound command that completes several stages reports each stage
    instead of mislabelling earlier ones with the last stage on the line.
    """
    rows: list[dict] = []
    prompt_stage = _workflow_stage_arg(command)
    record_list = [r for r in (records or []) if isinstance(r, dict)]
    for record in record_list:
        data = record.get("data")
        if not isinstance(data, dict) or data.get("ok") is not True:
            continue
        verb = str(record.get("verb") or "")
        if verb and verb != "complete":
            continue
        slug = str(data.get("slug") or "").strip()
        completed = data.get("completed")
        if not slug or not isinstance(completed, list) or not completed:
            continue
        args = [str(a) for a in (record.get("args") or [])]
        completed_set = {str(s) for s in completed}
        stage = _workflow_option_value(args, "--stage")
        if stage and stage not in completed_set:
            stage = ""
        if not stage and len(record_list) == 1:
            stage = prompt_stage if prompt_stage in completed_set else ""
        if not stage:
            stage = str(completed[-1] or "")
        stage = stage.strip()
        if not stage:
            continue
        rows.append({
            "slug": slug,
            "stage": stage,
            "next": data.get("current"),
            "status": str(data.get("status") or ""),
        })
    return rows


def _workflow_cli_state_rows(root: str, command: str) -> list[dict]:
    """Every transition row the CLI reached when stdout was hidden (E-544).

    Derive one row per `complete` invocation from the run state captured
    before reconciliation cascades. A compound hidden command that completes
    several stages or runs reports every step; intermediate rows point at the
    next invocation stage, and only the last step of a run carries the store's
    final next/status. Fail-open: any missing piece is skipped.
    """
    try:
        from .workflow_cmd import invocations
        runs = invocations(command)
    except Exception:
        return []
    entries: list[tuple[str, str]] = []
    for run in runs:
        if run.get("verb") != "complete":
            continue
        args = [str(arg) for arg in (run.get("args") or [])]
        slug = _workflow_option_value(args, "--slug")
        stage = _workflow_option_value(args, "--stage")
        if slug and stage:
            entries.append((slug, stage))
    if not entries:
        return []
    states: dict[str, dict] = {}
    valid: list[tuple[int, str, str]] = []
    for index, (slug, stage) in enumerate(entries):
        if slug not in states:
            try:
                plugin_root = str(pathlib.Path(__file__).resolve().parents[3])
                if plugin_root not in sys.path:
                    sys.path.insert(0, plugin_root)
                from hooks.workflow import store
                state = store.read_state(str(root), slug)
            except Exception:
                state = {}
            states[slug] = state if isinstance(state, dict) else {}
        state = states[slug]
        completed = [str(s) for s in (state.get("completed") or [])]
        if not state or stage not in completed:
            continue
        valid.append((index, slug, stage))
    by_slug: dict[str, list[tuple[int, str, str]]] = {}
    for item in valid:
        by_slug.setdefault(item[1], []).append(item)
    later_stage: dict[int, str] = {}
    last_indexes: set[int] = set()
    for slug_items in by_slug.values():
        last_indexes.add(slug_items[-1][0])
        for earlier, later in zip(slug_items, slug_items[1:]):
            later_stage[earlier[0]] = later[2]
    rows: list[dict] = []
    for index, slug, stage in valid:
        state = states[slug]
        if index in last_indexes:
            nxt = state.get("current")
            row_status = str(state.get("status") or "")
        else:
            nxt = later_stage.get(index)
            row_status = "active"
        rows.append({
            "slug": slug,
            "stage": stage,
            "next": nxt,
            "status": row_status,
        })
    return rows


def _workflow_cli_state_row(root: str, command: str) -> dict:
    """Transition row derived from state when CLI stdout was hidden (E-543).

    A redirected or pipeline-transformed command still exits 0 when the
    mutation succeeded. Read the last `complete` invocation's slug/stage from
    the command and the resulting run position from the store. Fail-open: any
    missing piece yields {}.
    """
    try:
        from .workflow_cmd import invocations
        runs = invocations(command)
    except Exception:
        return {}
    for run in reversed(runs):
        if run.get("verb") != "complete":
            continue
        args = [str(arg) for arg in (run.get("args") or [])]
        slug = _workflow_option_value(args, "--slug")
        stage = _workflow_option_value(args, "--stage")
        if not slug or not stage:
            return {}
        try:
            plugin_root = str(pathlib.Path(__file__).resolve().parents[3])
            if plugin_root not in sys.path:
                sys.path.insert(0, plugin_root)
            from hooks.workflow import store
            state = store.read_state(str(root), slug)
        except Exception:
            return {}
        if not isinstance(state, dict) or not state:
            return {}
        if stage not in (state.get("completed") or []):
            return {}
        return {
            "slug": slug,
            "stage": stage,
            "next": state.get("current"),
            "status": str(state.get("status") or ""),
        }
    return {}


def _workflow_cli_transition(tool_output, command: str = "") -> dict:
    """The one transition row a successful CLI mutation printed, or {}.

    Returns the slug, the stage the command completed, the current stage the
    CLI reported next, and the resulting status. Used both for a CLI completion
    notice (E-535) and to prepend the CLI step to a reconciler cascade that
    continued from the same run (E-538). Fail-open: malformed output -> {}.
    """
    try:
        data = _workflow_cli_payload(tool_output, command)
        if not data or not data.get("ok"):
            return {}
        slug = str(data.get("slug") or "").strip()
        completed = data.get("completed")
        if not slug or not isinstance(completed, list) or not completed:
            return {}
        last_stage = (_workflow_stage_arg(command) or
                      str(completed[-1] or "")).strip()
        if not last_stage:
            return {}
        return {
            "slug": slug,
            "stage": last_stage,
            "next": data.get("current"),
            "status": str(data.get("status") or ""),
        }
    except Exception:
        return {}


def _workflow_cli_completed_result(tool_output, command: str = "") -> dict:
    """Reconcile-shaped payload for a manual CLI `complete` that ended a run.

    `advisory.peek` skips completed runs, so a hand-run `workflow.py complete`
    that finishes the last open run left the human channel silent the same way
    a hook cascade did before E-534. The CLI's own JSON result carries the
    run slug, status and completed stages; turn it into the one transition row
    `notice.turn_line(result=...)` renders. Fail-open: malformed output -> {}.
    """
    row = _workflow_cli_transition(tool_output, command)
    if not row or row.get("status") != "completed":
        return {}
    return {"advanced": [row]}


def _merge_cli_notice_result(reconcile_result: dict, cli_rows) -> dict:
    """Combine a reconciler payload with the CLI rows that preceded it.

    When a successful manual `complete` leaves an active run whose remaining
    artifact stages are already satisfied, the reconciler cascades from the new
    stage. Prepending the CLI rows lets `notice.turn_line` render the whole
    chain (analyze -> map -> ... -> completed) instead of only the tail; a
    compound command can contribute rows for several stages or runs (E-544).
    """
    if isinstance(cli_rows, dict):
        rows = [cli_rows] if cli_rows else []
    else:
        rows = [r for r in (cli_rows or []) if isinstance(r, dict)]
    if not rows:
        return reconcile_result
    cli_by_slug: dict[str, list[dict]] = {}
    cli_order: list[str] = []
    for row in rows:
        slug = str(row.get("slug") or "")
        if not slug or not row.get("stage"):
            continue
        if slug not in cli_by_slug:
            cli_by_slug[slug] = []
            cli_order.append(slug)
        cli_by_slug[slug].append(row)
    if not cli_by_slug:
        return reconcile_result
    advanced = [r for r in ((reconcile_result or {}).get("advanced") or [])
                if isinstance(r, dict)]
    advanced_slugs = {str(r.get("slug") or "") for r in advanced}
    merged_rows: list[dict] = []
    prepended: set[str] = set()
    for row in advanced:
        slug = str(row.get("slug") or "")
        if slug in cli_by_slug and slug not in prepended:
            merged_rows.extend(cli_by_slug[slug])
            prepended.add(slug)
        merged_rows.append(row)
    for slug in cli_order:
        if slug in advanced_slugs:
            continue
        group = cli_by_slug[slug]
        terminal = any(r.get("status") == "completed"
                       or r.get("next") is None for r in group)
        if terminal:
            merged_rows.extend(group)
    if not reconcile_result:
        if not merged_rows:
            return {}
        return {"advanced": merged_rows}
    if merged_rows == advanced:
        return reconcile_result
    merged = dict(reconcile_result)
    merged["advanced"] = merged_rows
    return merged


def _workflow_notice(root: str, kind: str, result=None) -> str:
    """One user-facing workflow line ("session" | "turn" | "stop"), or "".

    `_workflow_peek` feeds the MODEL; this feeds the HUMAN through the
    harness's `systemMessage`, which is the only channel the person at the
    keyboard reads (E-175). Same lazy kernel import, same fail-open contract.
    `result` carries the reconciler payload (or the CLI completion payload) so
    a mutation that completed the last open run still emits a turn line
    (E-534/E-535).
    """
    try:
        plugin_root = str(pathlib.Path(__file__).resolve().parents[3])
        if plugin_root not in sys.path:
            sys.path.insert(0, plugin_root)
        from hooks.workflow import notice
        fn = getattr(notice, f"{kind}_line")
        if kind == "turn" and result is not None:
            return fn(root, result=result)
        return fn(root)
    except Exception:
        return ""


# Proactive workflow offer: the states where implementation is already in
# flight, so a story with no declared run is work the kernel could be carrying.
# `review` is included because the chain's later stages (QR/PR) are still ahead.
_OFFER_STATUSES = ("in-progress", "review")
_OFFER_LIMIT = 2


def _workflow_offer(root: str) -> str:
    """One bounded sentence offering a run for an in-flight story (E-186).

    The kernel only ever reported runs that already existed, so a story being
    implemented without one was silent: creation depended on the agent
    remembering `create`, and nothing in the project said which run it meant.
    The session edge now names the stories whose own record says work is under
    way and whose id no run claims, plus the ONE command that derives the run
    (slug + Rigor Tier) from that record. Read-only and fail-open: no state is
    written, no run is created, and any unreadable input yields "".

    A methodology record and the native story it mirrors are ONE work unit:
    the record's `| Native Story |` row names the story, while `adopt` keyed
    its run on the native id the agent works with. The scan resolves that link
    in both directions before offering anything, so a stale `review` record
    whose story is already `done` is not work in flight, and a unit that has a
    run under either id is not offered a second one.
    """
    try:
        from . import reconciler as _reconciler
        rows = _reconciler.find_unadopted_stories(root, statuses=_OFFER_STATUSES)
    except Exception:
        return ""
    if not rows:
        return ""
    from .utils import plugin_project_cmd
    shown = counted_list([f"{sid} ({status})" for sid, status in rows],
                         _OFFER_LIMIT, noun="story")
    commands = "; ".join(
        f"`{plugin_project_cmd('hooks/scripts/workflow.py', root, 'adopt', '--story', sid)}`"
        for sid, _status in rows[:_OFFER_LIMIT])
    return (f"PROACTIVE — no declared workflow run for {shown}: "
            f"the story record already declares the run, so open it with "
            f"{commands}.")


def _scope_debt_is_paid(root: str) -> bool:
    """True only when the commit gate's own coverage check RUNS and finds no
    edited file outside an approved scope.

    The "scope" channel holds an observation from commit time, and the session
    edge used to replay it as current debt forever. The answer is computed by
    the SAME check the commit gate uses (never a second matcher): when it
    answers and finds nothing, the debt it described no longer exists. A check
    that could not run (no git, no gate companion, timeout) is NOT clean — an
    unverifiable tree cannot pay a debt (E-037's rule, one channel over).
    """
    try:
        from . import guard
        misses, ran = guard._check_scope_coverage(root)
    except Exception:
        return False
    return bool(ran) and not misses


# A kernel mutation is the only turn worth announcing: reads (`status`, `next`,
# `list`, `history`) and enquiries must not spam the human channel (E-175).
_WORKFLOW_MUTATION_RE = re.compile(
    r"workflow\.py\s+(complete|block|resume|flag|create|adopt)\b")


def session_start(json_in: dict) -> dict:
    """SessionStart: stamp a session_start marker into the audit trail.

    Marker + relay announcement (Faz 5): stop counts touched files only
    after the newest marker, so previous sessions' leftovers never wedge a
    new session. The context stays one fixed sentence, plus a read-only peek
    at the handoff channels (pending_handoff_channels): waiting relay signals
    surface as PROACTIVE nudges — announce-only, never consumed; the
    addressed skill completes the shake. When methodology run keys exist,
    the chain progress (E→IR→SP→S→QR→PR values from compact_context) is
    appended read-only so the session grounds in live state. Fail-open (never
    blocks startup) and blackboard-mutation-free: a missing or corrupt board
    leaves just the fixed sentence. Returns additionalContext so SessionStart
    can inject it.
    """
    from .utils import (repo_root, plugin_board_cmd as _board_cmd,
                        plugin_project_cmd as _project_cmd)
    root = repo_root(json_in)
    try:
        from .stop import record_session_start
        record_session_start(root)
    except Exception:
        pass

    context = FIXED_SESSION_CONTEXT
    # The configured languages ride the same edge (E-173): the sentence is
    # derived from the resolved config, so a project that says Turkish is
    # answered in Turkish from the first turn, before any skill loads.
    language = _language_sentence(root)
    if language:
        context += " " + language
    # Project state, one bounded sentence (state.py — the same source orient.py
    # reports from): the mailjs session (2026-09-23, OpenHands) opened with zero
    # progress signal, grounded in the model's memory instead of the board
    # ("Epic 6 in-progress" from last week), and spent its first minutes
    # re-deriving state the record tree + sprint-status already held. Fail-open:
    # an empty project contributes nothing here.
    try:
        from . import state as _state
        inv = _state.record_inventory(root)
        if inv:
            inv_s = ", ".join(f"{kind}={info['count']} (newest {info['newest']})"
                              for kind, info in sorted(inv.items()))
            context += f" Records: {inv_s}."
        sprint_line = _state.format_sprint_line(_state.sprint_summary(root))
        if sprint_line:
            context += f" {sprint_line}."
        # Tool steering at the session edge (2026-09-24): the digest names the
        # reachable MCP servers on every run opener; the inject carries the same
        # one bounded line so even a session that never runs a digest-first
        # opener knows which servers exist. Empty when none configured.
        mcp_line = _state.mcp_steering_line(_state.mcp_inventory(root))
        if mcp_line:
            context += f" {mcp_line}."
    except Exception:
        pass
    # Open Implementation Plans (E-068): an operation that spans sessions must
    # not start blind. The session edge injects the same derived progress the
    # Stop report names (one shared formatter — plan.open_plans_text), so a
    # resumed multi-file run resumes its declared set instead of re-deriving it
    # from chat. Read-only (record files only, mtime+size cached), capped, and
    # silent when nothing is pending or the records dir is absent. Fail-open.
    try:
        from . import plan as _plan
        records_dir = str(pathlib.Path(root) / "docs" / "experiments")
        opens = _plan.open_plans_text(records_dir, root)
        if opens:
            rows = _plan.open_plans(records_dir, root)
            target = rows[0]["path"] if rows else "<rec>"
            context += (f" Plan progress (GRP): {opens} — extend an operation's "
                        f"plan with "
                        f"{_project_cmd('skills/research-experiment/scripts/run_experiment.py', root, '--amend-plan', target, '--files', '<file>', '--reason', '\"<why>\"')}.")
    except Exception:
        pass
    # Both peeks below are read-only (never consume, never mutate) and
    # fail-open: a missing or corrupt board leaves just the fixed sentence.
    try:
        from . import blackboard as bb
        from . import freshness as fr
        # `[freshness] unknown_policy = "silent"` counts UNKNOWNs without
        # announcing them: a legacy corpus with no witnesses would otherwise
        # repeat "unverifiable" on every surface of every session. STALE is
        # never silenced — that is the defect itself.
        announce_unknown = fr.unknown_policy() != "silent"
        waiting = bb.pending_handoff_channels(root)
        if waiting:
            # The count is the routing seam; the DERIVED verdict is what makes
            # the nudge honest (E-053). A signal the code moved past is no
            # longer "nobody picked up the baton" — it may be work that no
            # longer applies, and the sentence has to say which it is instead
            # of repeating yesterday's decision in the present tense (F-01/F-02).
            try:
                detail = bb.pending_handoff_freshness(root)
            except Exception:
                detail = {}
            parts = []
            for s, n in waiting.items():
                info = detail.get(s) or {}
                stale = list(info.get("stale_keys") or [])
                unknown = list(info.get("unknown_keys") or []) if announce_unknown else []
                peek_cmd = _board_cmd(root, 'handoffs', '--skill', s)
                consume_cmd = _board_cmd(root, 'consume',
                                         '--channel', 'handoff.' + s)
                if stale:
                    # Only a STALE verdict rewrites the sentence: the code has
                    # moved past these claims, so announcing them as "work
                    # nobody picked up" is the exact defect E-052 measured.
                    labels = {str(item.get("key")): str(item.get("label"))
                              for item in (info.get("freshness") or [])}
                    # E-196: the illustrate list was sliced at five with no
                    # marker, so a channel with eight dated claims named five
                    # and read as complete. Bound it once, count the rest.
                    shown = counted_list(
                        [f"{k} ({labels.get(k, fr.STALE)})" for k in stale + unknown],
                        5, noun="signal", sep=" ")
                    unknown_count = len(info.get("unknown_keys") or [])
                    parts.append(
                        f"{s} ({n}: {info.get('current', 0)} current, "
                        f"{len(stale)} stale, {unknown_count} unknown) — NO LONGER "
                        f"VALID WORK: {shown}; verify with `{peek_cmd}`, then "
                        f"retire it "
                        f"(`{_board_cmd(root, 'handoff-retire', '--retire', '<key>', '--reason', '<why>')}`) "
                        f"or consume the channel with `{consume_cmd}`")
                    continue
                legacy = (
                    f"{s} ({n}): {n} unclaimed signal(s) from completed "
                    f"upstream runs — a run finished its work but nobody "
                    f"picked up the baton; peek `{peek_cmd}`, then consume its "
                    f"handoff channel with `{consume_cmd}`")
                if unknown:
                    # UNKNOWN is not stale: the claim simply cannot be dated
                    # here (no record, no git). It stays delivered as work and
                    # is FLAGGED, so a session knows the anchor is missing
                    # instead of mistaking silence for verification.
                    # E-196: the same slice said "4 of them" and named three
                    # (live inject, 2026-11-22). Count the remainder instead.
                    legacy += (f" NOTE: {len(unknown)} of them carry no "
                               f"code-state anchor (UNKNOWN: "
                               f"{counted_list(unknown, 3, noun='key')}) "
                               f"— verify before obeying ("
                               f"`{_board_cmd(root, 'witness', '--target', '<key>')}`)")
                parts.append(legacy)
            context += f" PROACTIVE — hand-off waiting: {'; '.join(parts)}."
        # Chain progress: when methodology run keys exist on the board,
        # surface how far the relay progressed so the session grounds in
        # live state instead of a static chain reminder. Empty board →
        # nothing appended (keeps the fixed sentence for fresh projects).
        # Each stage carries its DERIVED freshness label, so a relay position
        # whose scope moved on reads as such (F-03: the most durable surface
        # used to be the least checked one).
        compact = bb.compact_context(root)
        progress = compact.get("methodology", {})
        if progress:
            verdicts = compact.get("methodology_freshness", {}) or {}
            chain_s = "; ".join(
                f"{stage}: {brief_text(val, 60)}"
                + (f" [{verdicts[stage]['label']}]"
                   if verdicts.get(stage, {}).get("verdict") not in (None, fr.CURRENT)
                   and (verdicts[stage]['verdict'] != fr.UNKNOWN
                        or announce_unknown)
                   else "")
                for stage, val in progress.items())
            # An elided value already ends in its own marker; a second period
            # would read as `… .` and make the bound look like a typo.
            context += (f" Chain progress — {chain_s}"
                        + ("" if chain_s.endswith("…") else "."))
        # Typed memory (project-memory): active decisions, proven fixes, ideas
        # and the declared direction ride the session edge so a resumed session
        # does not re-litigate a settled choice. Bounded to 8 entries; an
        # UNKNOWN verdict stays silent under the configured unknown policy.
        _mem = compact.get("memory") or {}
        _mem_parts: list = []
        for _typ in getattr(bb, "MEMORY_TYPES",
                            ("direction", "decision", "procedure", "fix", "idea")):
            for _item in (_mem.get(_typ) or []):
                _verdict = _item.get("verdict")
                _label = ""
                if (_verdict not in (None, fr.CURRENT)
                        and (_verdict != fr.UNKNOWN or announce_unknown)):
                    _label = f" [{_item.get('label') or _verdict}]"
                _mem_parts.append(
                    f"{_typ} {_item.get('key')}: "
                    f"{brief_text(_item.get('preview', ''), 80)}{_label}")
                if len(_mem_parts) >= 8:
                    break
            if len(_mem_parts) >= 8:
                break
        if _mem_parts:
            context += " Memory — " + "; ".join(_mem_parts) + "."
        # Graph peek (blackboard full-integration P1): the hot run's
        # neighborhood grounds a resumed session in what the run is wired
        # to (decision map, upstream spec, downstream consumer). Read-only,
        # bounded to 5, fail-open — a hot-less or link-less board adds
        # nothing. `neighbors` already rides `compact_context`; this only
        # renders it into the injected sentence.
        try:
            _hot = bb.read_board(root).get("hot")
            if _hot:
                _nbs = bb.neighbors(root, _hot)[:5]
                if _nbs:
                    _nb_s = ", ".join(
                        f"{n.get('node')} ({n.get('relation')},{n.get('direction')})"
                        for n in _nbs)
                    context += f" Graph — {_hot} ↔ [{_nb_s}]."
        except Exception:
            pass
        # Workflow-kernel peek (2026-10-02): the run's position is COMPUTED
        # state, not memory — a resumed session continues the declared workflow
        # instead of re-deriving the plan from chat, and the sentence names
        # where the kernel will go next so ordering is never re-negotiated.
        # Read-only, bounded, and silent when nothing is running.
        wf_line = _workflow_peek(root)
        if wf_line:
            context += f" {wf_line}"
        else:
            # E-186: no unfinished run is exactly when creation is the missing
            # step, so the offer rides the same edge instead of a second hook.
            offer = _workflow_offer(root)
            if offer:
                context += f" {offer}"
        # Scope-debt peek (2026-09-25): the commit-time mirror posts uncovered
        # files to the "scope" channel; a later session should still see the
        # debt even though the commit warning has scrolled away. Read-only —
        # consuming here would silence the debt for everyone else; only the
        # remediation (E record approval / next commit without misses, which
        # replaces the alert) may clear it.
        scope_alerts = bb.pending_alerts(root, "scope")
        if scope_alerts:
            # E-199: this was the last raw `[:160]` on a routed alert. Live on
            # this tree, 2026-11-22, a missed-scope commit injected
            # `… blackboard_diag.` — cut mid-path and with no marker, so the
            # reader could not tell the sentence had been shortened (E-192
            # fixed the same slice on the stop edge; this edge kept it).
            first = brief_text(str(scope_alerts[0].get("text", "")), 160)
            more = f" (+{len(scope_alerts) - 1} older)" if len(scope_alerts) > 1 else ""
            if _scope_debt_is_paid(root):
                # The persisted claim is replayed in the present tense forever;
                # this tree kept telling every session to open an E record for
                # `uv.lock` after the file had gone back to matching HEAD
                # (observed 2026-11-20). Label it, never consume it — the
                # session edge is announce-only.
                context += (f" SCOPE DEBT [STALE — no edited file sits outside "
                            f"an approved scope now; clear with "
                            f"`{_board_cmd(root, 'consume', '--channel', 'scope')}`]"
                            f" — {first}{more}.")
            else:
                context += f" SCOPE DEBT — {first}{more}."
        # Subscription-plane delivery announcement (the engine's contract: "session
        # → injected at session start"). The engine invariants bar the session
        # edge from consuming (announce-only: never consume, never mutate), so
        # the edge surfaces the routed alerts and the addressed watcher clears
        # them by hand with `consume --channel session` — deliver-once stays
        # with the consumer, exactly like the handoff handshake. Silent when
        # nothing was ever routed (fresh boards contribute nothing).
        session_alerts = bb.pending_alerts(root, "session")
        if session_alerts:
            first = brief_text(str(session_alerts[0].get("text", "")), 160)
            # E-223: the session-channel alert list surfaced only the first
            # and a bare `(+N more routed)`, so five routed alerts read as one
            # and the reader could not tell withheld alerts from withheld paths.
            # Name the unit (alert) and the true count.
            _n = len(session_alerts) - 1
            more = (f" (+{_n} more routed alert{'s' if _n != 1 else ''})"
                    if _n > 0 else "")
            context += (f" Blackboard — {len(session_alerts)} routed alert(s) on the "
                        f"session channel: {first}{more}; clear with "
                        f"`{_board_cmd(root, 'consume', '--channel', 'session')}`.")
    except Exception:
        pass

    result: dict[str, Any] = {
        "decision": "allow",
        "additionalContext": context,
    }
    # The human channel (E-175): the same position `_workflow_peek` gives the
    # model, rendered for the person at the keyboard. Silent when idle.
    user_message = _workflow_notice(root, "session")
    if user_message:
        result["user_message"] = user_message
    return result


def _trail_output(tool_name: str, tool_output, failed: bool) -> str | None:
    """The row's own text: real output, in the window the classifier read.

    A failing terminal call keeps the whole window, so a later session can
    re-derive the class from the row and nothing else; a silent one keeps a
    short preview, because a subset of text that matched nothing cannot match
    anything. Other tools keep the bounded preview of the response: their
    payload is an edit body, not command output.
    """
    if not tool_output:
        return None
    if tool_name == "terminal":
        text = command_output_text(tool_output)
        if text:
            return _output_window(
                text, _OUTPUT_WINDOW if failed else _OUTPUT_PREVIEW_LEN)
    return str(tool_output)[:_OUTPUT_PREVIEW_LEN]


def audit(json_in: dict) -> dict:
    """PostToolUse audit: append one redacted JSON line, return.

    Fail-open: a log write failure never blocks the tool call. The QR DoD
    consumption check is content-only (no I/O) and stays as the single
    warn-only signal; story-file AC / experiment_refs validation lives in
    the guard — auditing it again here would double-report the same defect.
    """
    from .utils import normalize_hook_input
    norm = normalize_hook_input(json_in)
    tool_name = norm["tool_name"]
    tool_input = norm["tool_input"]
    # Claude Code's PostToolUse payload carries the tool's outcome under
    # `tool_response`; `tool_output` is this engine's own (test) spelling.
    # Reading only the latter left output_summary null on every real record —
    # no command outcome, on either OS, ever reached the trail.
    tool_output = (json_in.get("tool_response")
                   or json_in.get("tool_output") or {})
    exit_code = command_exit_code(tool_output)

    # A FAILED command is signal even when the command itself only reads: the
    # fast exit below must not swallow the one outcome the trail exists to
    # show (B-003's nomatch abort and B-004's path collapse died behind it).
    failure = command_failure(tool_name, tool_output)

    # Read-only fast exit FIRST: ls/find/cat/git-status/file views carry no
    # methodology signal — skip the log write entirely (no I/O). Commit,
    # deploy, real file writes and known-failure outputs fall through below.
    if failure is None and is_readonly_call(
            tool_name, tool_input,
            powershell=norm["raw_tool_name"] == "PowerShell"):
        return {"decision": "allow"}

    # Project root anchored like guard/quality/deploy (cwd may differ under
    # OpenHands; repo_root resolves via OPENHANDS_PROJECT_DIR).
    from .utils import repo_root
    root = repo_root(json_in)

    # Build audit record. File content is NEVER logged whole: large or
    # sensitive bodies stay out of the trail (preview + length only).
    record = {
        "timestamp": time.time(),
        "tool": tool_name,
        "input": _redacted_input(tool_input),
        "output_summary": _trail_output(tool_name, tool_output, failure is not None),
    }
    if failure:
        # Machine-countable class for the trail (failures per session per OS
        # is the baseline the research records' Next Steps ask to measure).
        record["command_failed"] = failure[0]

    warnings = _check_kopru_consumption(tool_name, tool_input, root)

    # Reconcile workflow runs when a story/chain record OR an active run's
    # current artifact was written. Inspect every path in multi-path writes.
    reconcile_result: dict[str, Any] = {}
    mutation_verb = ""
    cli_rows: list[dict[str, Any]] = []
    cli_fallback_rows: list[dict[str, Any]] = []
    cli_ok = False
    cli_refused = False
    if failure is None:
        command_text = str(tool_input.get("command") or "")
        mutation_verb = _workflow_mutation_verb(command_text)
        if mutation_verb:
            cli_records = _workflow_cli_records(tool_output, command_text)
            cli_ok = any(r["data"].get("ok") is True for r in cli_records)
            cli_refused = any(r["data"].get("ok") is False
                              for r in cli_records)
            cli_rows = _workflow_cli_rows(cli_records, command_text)
            if exit_code == 0:
                # Capture every position the CLI itself reached before
                # reconciliation cascades the runs further (E-543/E-544).
                cli_fallback_rows = _workflow_cli_state_rows(
                    root, command_text)
        try:
            from . import reconciler as _reconciler
            reconcile_due = False
            if mutation_verb:
                # A successful CLI mutation writes run state, so the artifact
                # cascade can continue from its new stage (E-538). A refused
                # mutation (ok=false) did not advance and must not reconcile,
                # but in a compound command any successful mutation authorizes
                # the cascade even when a later one refused (E-544). When
                # stdout was redirected or transformed, a numeric exit code 0
                # stands in for a parsed ok=true result (E-543).
                if cli_ok:
                    reconcile_due = True
                elif cli_refused:
                    reconcile_due = False
                elif exit_code == 0:
                    reconcile_due = (mutation_verb != "complete"
                                     or bool(cli_fallback_rows))
            else:
                reconcile_targets: list[str] = []
                if tool_name in ("file_editor", "notebook_editor"):
                    raw_paths = tool_input.get("paths")
                    if isinstance(raw_paths, list):
                        reconcile_targets.extend(
                            str(p) for p in raw_paths
                            if str(p or "").strip())
                    path = str(tool_input.get("path") or "").strip()
                    if path:
                        reconcile_targets.append(path)
                elif tool_name == "terminal":
                    cmd = command_text
                    if cmd.strip():
                        from .bash_targets import extract_bash_targets_ex
                        targets, _dropped = extract_bash_targets_ex(
                            cmd, powershell=norm["raw_tool_name"] == "PowerShell")
                        reconcile_targets.extend(targets)
                raw_cwd = json_in.get("cwd")
                payload_cwd = (raw_cwd.strip()
                               if isinstance(raw_cwd, str) and raw_cwd.strip()
                               else None)
                reconcile_due = bool(
                    reconcile_targets and _reconciler.is_reconcile_target(
                        root, reconcile_targets, cwd=payload_cwd))
            if reconcile_due:
                reconcile_result = _reconciler.reconcile(root) or {}
                rec_ctx = _reconciler.format_context(reconcile_result)
                if rec_ctx:
                    warnings.append(rec_ctx)
        except Exception:
            reconcile_result = {}

    if failure:
        # Project-specific proven fix before the generic correction (evidence
        # beats a general hint). Board I/O happens ONLY on a classified
        # failure — the read-only and clean-success paths stay board-free.
        solved = None
        try:
            from . import blackboard as _bb
            from . import freshness as _fr
            board = _bb.read_board(root)
            fkey = f"fix.{failure[0]}"
            entry = (board.get("keys") or {}).get(fkey)
            if (isinstance(entry, dict)
                    and fkey not in (board.get("retired") or {})):
                val = str(entry.get("value") or "").strip()
                if val:
                    # A proven fix is evidence only while the code state still
                    # matches its witness. A linked record lends the key its
                    # Code Scope; without a current verdict the generic hint
                    # is safer than repeating a procedure the code moved past.
                    ann = _fr.annotate(
                        root, fkey,
                        stored=(board.get("witness") or {}).get(fkey),
                        scope=_bb._memory_scope(root, fkey, board) or None)
                    if ann.get("verdict") == _fr.CURRENT:
                        solved = brief_text(val, 200)
        except Exception:
            solved = None
        # One bounded correction per failing call; main.py feeds warnings to
        # the model as additionalContext — the fact arrives where the session
        # is, right after the error the agent just saw.
        ordered = ([f"This failure was solved before: {solved}"] if solved else [])
        warnings = ordered + [failure[1]] + warnings

    if warnings:
        record["methodology_warnings"] = warnings

    log_path = pathlib.Path(root).absolute() / log_file()

    try:
        # Ensure log directory exists
        log_path.parent.mkdir(parents=True, exist_ok=True)

        # Append record
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        import sys
        print(f"audit log write failed: {exc}", file=sys.stderr)

    result: dict[str, Any] = {"decision": "allow"}
    if warnings:
        result["methodology_warnings"] = warnings
    # Announce the advance to the HUMAN, not only to the trail: a run that
    # moves stage by stage in silence is the complaint this answers (E-175).
    # A refused `complete` did not advance, so `failure` keeps it quiet.
    command_text = str(tool_input.get("command") or "")
    mutation_verb = (_workflow_mutation_verb(command_text)
                     if failure is None else "")
    if failure is None and (
        mutation_verb
        or reconcile_result.get("changed")
        or reconcile_result.get("refusals")
    ):
        notice_result = reconcile_result
        if mutation_verb:
            if (not cli_ok and cli_refused) or (
                    not cli_ok and not cli_refused
                    and exit_code not in (0, None)):
                # No successful CLI mutation: a refusal did not advance, so
                # keep the human channel quiet instead of re-announcing the
                # unchanged run. A compound command with an earlier successful
                # complete still announces it (E-544); hidden output with a
                # non-zero exit status makes no completion claim (E-543).
                return result
            rows = cli_rows or (cli_fallback_rows if exit_code == 0 else [])
            notice_result = _merge_cli_notice_result(
                reconcile_result, rows)
        user_message = _workflow_notice(root, "turn", notice_result)
        if user_message:
            result["user_message"] = user_message
    return result
