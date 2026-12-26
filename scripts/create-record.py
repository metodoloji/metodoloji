#!/usr/bin/env python3
"""Schema-validated record generator (and checker) for methodology records.

Hand-edited Markdown records drift: a missing field is discovered by the gate
minutes later, and a typo in a field label silently changes the record's
meaning. This CLI writes records from a declared schema, validates them before
and after writing, and stamps `- **Record Schema:** metodoloji.record/v1` so a
later check can tell an attested record from a hand-written one.

It does NOT replace the experiment gate: `run_experiment.py --run` is still the
only writer of a decision. This tool only produces the DRAFT.

One id, one file: a new draft is refused when another file already claims the
same canonical record id (`E-001.md`, `E-001-gate.md` and `E-1.md` are one
record). The check IS the write gate's (`modules.guard`), not a local filename
rule — this script writes the file itself, so the guard sees the process, not
the write target, and a second spelling of the identity here would be the
unchecked half.

Usage (experiment / contract):
    python scripts/create-record.py --kind experiment --id E-119 \
        --title "..." --theory "..." --hypothesis 'H-119: "x >= 0.90"' \
        --metrics "x >= 0.90" --design "..." --scope "src/**" \
        --lineage none --raw-samples docs/experiments/E-119/raw/samples.jsonl

Usage (contract):
    ... --kind contract ... --census "the closed input set ..."

Usage (IR/SP/PR):
    python scripts/create-record.py --kind ir --id IR-018 --title "..." \
        --field "Research inputs=E-119" \
        --field "Success criteria=the gate refuses a partial contract"

Usage (validate an existing attested record):
    python scripts/create-record.py --check docs/experiments/E-119.md

Usage (the audit's two batch questions, one interpreter start each):
    printf '%s\n' docs/experiments/*.md | python scripts/create-record.py --check -
    printf '%s\n' docs/development/*.md | python scripts/create-record.py --attest-state -
"""
from __future__ import annotations

import argparse
import pathlib
import re
import shlex
import sys

SCHEMA_MARKER = "metodoloji.record/v1"
SCHEMA_FIELD = "Record Schema"

GATE_SCRIPT_REL = ("skills", "research-experiment", "scripts", "run_experiment.py")


def self_command(root: pathlib.Path, argv: list[str], *,
                 force: bool = False, free_id: str = "") -> str:
    """Runnable re-invocation of this CLI for a refusal remedy (E-453).

    The duplicate and claimed-id refusals printed bare option advice
    (`use --force to overwrite`, `Pick a free id with --id`) with no script
    path, no diagnosed project root and no actual id to use, so a caller in
    another cwd had to rebuild the whole invocation. Rebuild the caller's own
    argv anchored at this script's absolute path with the resolved
    --project-root, an explicit --force for an overwrite, or the next free
    --id for a claimed id.
    """
    import shlex
    args = list(argv)
    cleaned: list[str] = []
    skip = False
    for index, token in enumerate(args):
        if skip:
            skip = False
            continue
        if token == "--project-root":
            skip = True
            continue
        if token.startswith("--project-root="):
            continue
        if free_id and (token == "--id" or token.startswith("--id=")):
            if token == "--id":
                skip = True
            continue
        if token == "--force":
            continue
        cleaned.append(token)
    if free_id:
        cleaned += ["--id", free_id]
    if force:
        cleaned.append("--force")
    cleaned += ["--project-root", str(root)]
    return " ".join(
        ["python3", shlex.quote(str(pathlib.Path(__file__).resolve()))]
        + [shlex.quote(part) for part in cleaned])


def _placehold_arg(argv: list[str], flag: str, placeholder: str,
                   *, occurrence: int = 0) -> list[str]:
    """Copy argv with one `--flag VALUE` (or `--flag=VALUE`) value replaced.

    E-499: malformed `--id`/`--field` refusals used to print a bare rule with no
    runnable invocation of this CLI. Rebuild the caller's own argv with the
    offending value swapped for a fillable placeholder, so the printed command
    carries every other supplied flag and `self_command` anchors it at this
    script plus the resolved `--project-root`.
    """
    out: list[str] = []
    seen = 0
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == flag and index + 1 < len(argv):
            value = placeholder if seen == occurrence else argv[index + 1]
            out += [token, value]
            seen += 1
            index += 2
            continue
        if token.startswith(flag + "="):
            if seen == occurrence:
                out.append(flag + "=" + placeholder)
            else:
                out.append(token)
            seen += 1
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def _drop_field_args(argv: list[str], drop_occurrences: set[int]) -> list[str]:
    """Copy argv with selected `--field` occurrences removed (E-505).

    The duplicate-field refusal used to print a bare rule with no runnable
    invocation. Keep the caller's first value for each conflicted label and
    rebuild the invocation without the repeated `--field` occurrences, so the
    printed command carries every other supplied flag and `self_command`
    anchors it at this script plus the resolved `--project-root`.
    """
    out: list[str] = []
    seen = 0
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--field" and index + 1 < len(argv):
            if seen not in drop_occurrences:
                out += [token, argv[index + 1]]
            seen += 1
            index += 2
            continue
        if token.startswith("--field="):
            if seen not in drop_occurrences:
                out.append(token)
            seen += 1
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def gate_next_command(root: pathlib.Path, record_path: pathlib.Path) -> str:
    """Runnable, plugin-anchored gate command for a fresh draft (E-449).

    The generator used to end with "next: run the gate with --dry-run, then
    --run" — a bare option pair that named neither the plugin script, the
    record just written, nor the project root. A consumer in another cwd had
    to reconstruct all three. Anchor the command at the plugin's own tree and
    fill in the exact record and diagnosed root so the printed preview and
    decision run where they were printed.
    """
    plugin_root = pathlib.Path(__file__).resolve().parent.parent
    gate = plugin_root.joinpath(*GATE_SCRIPT_REL)
    return " ".join([
        "python3", shlex.quote(str(gate)),
        "--record", shlex.quote(str(record_path)),
        "--run", '"<measurement command>"',
        "--project-root", shlex.quote(str(pathlib.Path(root).resolve())),
        "--dry-run"])


def gate_verify_command(root: pathlib.Path, record_path: pathlib.Path) -> str:
    """Runnable verification command for a decided record (E-449)."""
    plugin_root = pathlib.Path(__file__).resolve().parent.parent
    gate = plugin_root.joinpath(*GATE_SCRIPT_REL)
    return " ".join([
        "python3", shlex.quote(str(gate)),
        "--verify", "--record", shlex.quote(str(record_path)),
        "--project-root", shlex.quote(str(pathlib.Path(root).resolve()))])

# The engine carries the identity and duplicate rules; import it lazily so the
# --check/--status-regex paths stay dependency-free.
_ENGINE_DIR = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "engine"

E_REQUIRED = (
    "Date", "Status", "Theory", "Hypothesis", "Measurement Metrics",
    "Experiment Design", "Code Scope", "Lineage", "Raw Samples",
)
E_CONTRACT_REQUIRED = E_REQUIRED + ("Census",)

_SCHEMAS = {
    "experiment": {
        "prefix": "E",
        "dir": ("docs", "experiments"),
        "title": ("## Experiment:", "{id} — {title}"),
        "required": E_REQUIRED,
        "optional": ("Record Kind", "Control Command", "Sample Size n"),
        "statuses": ("planned", "completed", "REJECTED", "retired"),
    },
    "contract": {
        "prefix": "E",
        "dir": ("docs", "experiments"),
        "title": ("## Experiment:", "{id} — {title}"),
        "required": E_CONTRACT_REQUIRED,
        "optional": ("Record Kind", "Control Command", "Sample Size n"),
        "statuses": ("planned", "completed", "REJECTED", "retired"),
    },
    "ir": {
        "prefix": "IR",
        "dir": ("docs", "development"),
        "title": ("# Implementation Readiness:", "{id} — {title}"),
        "required": ("Date", "Status", "Research inputs", "Success criteria",
                     "Decision", "Next step"),
        "optional": ("Design documents", "Instrumentation gaps",
                     "Technical dependencies", "Risk assessment", "Gaps"),
        "statuses": ("READY", "NOT-READY", "BLOCKED"),
    },
    "sp": {
        "prefix": "SP",
        "dir": ("docs", "development"),
        "title": ("# Sprint:", "{id} — {title}"),
        "required": ("Date", "Status", "Readiness input", "Sprint goal", "Stories"),
        "optional": ("Capacity", "Technical debt", "Blockers", "Dependencies"),
        "statuses": ("planned", "active", "completed", "cancelled"),
    },
    "pr": {
        "prefix": "PR",
        "dir": ("docs", "development"),
        "title": ("# Production Readiness:", "{id} — {title}"),
        "required": ("Date", "Status", "Release type", "Version", "Stories"),
        "optional": ("Release scope",),
        "statuses": ("preparing", "ready", "deployed", "rolled-back"),
    },
}

_USAGE_VALUE_FLAGS = (
    "--check", "--status-regex", "--attest-state", "--kind", "--id",
    "--title", "--field", "--project-root", "--date", "--theory",
    "--hypothesis", "--metrics", "--design", "--scope", "--lineage",
    "--raw-samples", "--census", "--control",
)
_USAGE_BOOL_FLAGS = ("--force",)
_USAGE_CHOICE_FLAGS = ("--kind", "--status-regex")
_USAGE_PATH_FLAGS = ("--check", "--attest-state")
_USAGE_PLACEHOLDERS = {
    "--check": "<record-path>",
    "--status-regex": "<kind>",
    "--attest-state": "<path-or-dash>",
    "--kind": "<kind>",
    "--id": "<ID>",
    "--title": "<title>",
    "--field": "<NAME=VALUE>",
    "--project-root": "<project-root>",
    "--date": "<YYYY-MM-DD>",
    "--theory": "<theory>",
    "--hypothesis": "<hypothesis>",
    "--metrics": "<metrics>",
    "--design": "<design>",
    "--scope": "<scope>",
    "--lineage": "<lineage-or-none>",
    "--raw-samples": "<samples.jsonl>",
    "--census": "<census>",
    "--control": "<control-command>",
}


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-526).

    argparse printed a bare `usage: create-record.py` block plus required,
    invalid-choice, expected-one-argument or unrecognized-argument errors with
    no script path and no fillable invocation, so a caller in another cwd had
    to rebuild every flag. Keep supplied flags in order, resolve supplied path
    values, replace missing, blank or invalid values with quoted placeholders,
    resolve --project-root (or emit a placeholder), anchor at this script's
    absolute path and drop the bare usage block.
    """
    value_flags = set(_USAGE_VALUE_FLAGS)
    bool_flags = set(_USAGE_BOOL_FLAGS)
    choices = {flag: tuple(sorted(_SCHEMAS)) for flag in _USAGE_CHOICE_FLAGS}
    parts: list[str] = []
    root_seen = False
    root_value: str | None = None
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        flag = ""
        value: str | None = None
        if token in value_flags:
            flag = token
            if (index + 1 < len(raw_argv)
                    and (not raw_argv[index + 1].startswith("-")
                         or raw_argv[index + 1] == "-")):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
        elif token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in value_flags:
                flag = name
                value = candidate
            elif name in bool_flags:
                if name not in parts:
                    parts.append(name)
            index += 1
        elif token in bool_flags:
            if token not in parts:
                parts.append(token)
            index += 1
        else:
            index += 1
        if not flag:
            continue
        if flag == "--project-root":
            root_seen = True
            root_value = value
            continue
        if value is None or not value.strip():
            rendered = _USAGE_PLACEHOLDERS[flag]
        elif flag in choices and value not in choices[flag]:
            rendered = _USAGE_PLACEHOLDERS[flag]
        elif flag in _USAGE_PATH_FLAGS and value != "-":
            rendered = str(pathlib.Path(value).resolve())
        else:
            rendered = value
        parts += [flag, rendered]
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(pathlib.Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(pathlib.Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-526)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


# --- the status vocabulary every surface reads -------------------------------
# `_SCHEMAS[...]["statuses"]` is the CANONICAL set: a writer is told to use one
# of these, and `validate_text` refuses anything else. `check-methodology.sh`
# CHECK 4 used to carry its own hand-typed alternation (`planned|PENDING|
# BEKLİYOR`), so the two were two copies that only agreed by hand — the same
# shape E-047/E-048 closed for the version manifests. The audit now asks this
# file (`--status-regex`) instead of restating it.
#
# `_DRAFT_ALIASES` are the draft words that are NOT canonical but still mean
# "work in progress". They exist because a non-canonical draft word used to make
# a record unclassifiable, and an unclassifiable record fails the pytest
# falsifier *while it is being measured* — so the record rejected itself and
# could not be re-run once decided (E-110, DW-9). A draft synonym is pending
# work, not an error; the error class stays reserved for a word that is neither
# a draft nor a decision (a typo, or a missing status).
_DRAFT_ALIASES = ("PENDING", "BEKLİYOR", "proposed", "draft", "in-progress",
                  "in progress", "active")

# Words that are a DECISION, never a draft. Kept out of the pending pattern so
# `Status: completed` on a gate-written record is not read as pending.
_TERMINAL_STATUSES = frozenset({"completed", "REJECTED", "retired", "READY", "DEPLOYED",
                                "ROLLED-BACK", "CANCELLED", "BLOCKED"})


def status_regex(kind: str) -> str:
    """POSIX-ERE alternation of every PENDING status word for `kind`.

    Derived, never restated: the schema's non-terminal statuses plus the draft
    aliases. A terminal status is excluded so the audit's approved/rejected
    branches keep first refusal (the shell applies them in order).
    """
    spec = _SCHEMAS[kind]
    words: list[str] = []
    for word in tuple(spec["statuses"]) + _DRAFT_ALIASES:
        if word.lower() in {w.lower() for w in _TERMINAL_STATUSES}:
            continue
        if word not in words:
            words.append(word)
    # Longest first so `in progress` is not shadowed by a prefix, and escape
    # nothing: the vocabulary is [A-Za-z -] only, safe in an ERE.
    words.sort(key=len, reverse=True)
    return "|".join(words)


_PLACEHOLDER_RE = re.compile(r"^\s*(?:<.*>|\[.*\]|—\s*\(.*\)|TBD|PLACEHOLDER)\s*$",
                             re.IGNORECASE)
_CONTRACT_CLAIM_RE = re.compile(r"(?:==|>=)\s*1(?:\.0+)?\s*[\"']?\s*$")
_EID_RE = re.compile(r"E-[\w.\-]*\d[\w.\-]*$")


def _field_line(label: str, value: str) -> str:
    return f"- **{label}:** {value}".rstrip()


def _parse_fields(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*-\s*\*\*([^*]+):\*\*\s*(.*)$", line)
        if m:
            out.setdefault(m.group(1).strip(), []).append(m.group(2).strip())
    return out


def parse_record_fields(text: str) -> dict[str, list[str]]:
    """Public reader for surfaces that must not re-implement this grammar.

    `_parse_fields` stays the implementation; this alias exists so a consumer
    (e.g. hooks/scripts/jev.py) reads the record the same way the schema tool
    does instead of growing a second, divergent field parser.
    """
    return _parse_fields(text)


def _one(fields: dict[str, list[str]], key: str) -> str:
    values = fields.get(key) or []
    return values[0].strip() if values else ""


# Labels that legitimately carry more than one line: a re-measurement names
# every later record that measured the same claim (E-128) and an amended plan
# keeps the hash it superseded (E-158, E-159). Everything else is one label,
# one value — two `- **Status:**` lines are read differently by `_one()` (first
# match) and by a line scan such as check-methodology CHECK 4 (E-171, DW-11).
_APPEND_ONLY_LABELS = frozenset({"Re-Measured-By", "Final Plan Hash"})


def _duplicate_labels(kind: str, fields: dict[str, list[str]]) -> list[str]:
    """Schema-owned labels that carry more than one value."""
    spec = _SCHEMAS[kind]
    owned = set(spec["required"]) | set(spec["optional"]) | {SCHEMA_FIELD}
    return sorted(label for label in owned - _APPEND_ONLY_LABELS
                  if len(fields.get(label) or []) > 1)


def validate_text(kind: str, text: str) -> list[str]:
    """Schema issues for a rendered record (empty list = valid)."""
    spec = _SCHEMAS[kind]
    fields = _parse_fields(text)
    issues: list[str] = []
    for label in _duplicate_labels(kind, fields):
        count = len(fields[label])
        issues.append(f"duplicate field '{label}' ({count} values) — one label "
                      f"carries one value; use an indented continuation line "
                      f"for a multi-line value")
    for need in spec["required"]:
        value = _one(fields, need)
        if not value or _PLACEHOLDER_RE.match(value):
            issues.append(f"missing or placeholder field '{need}'")
    status = _one(fields, "Status")
    if status and status not in spec["statuses"]:
        issues.append(f"Status '{status}' is not one of {', '.join(spec['statuses'])}")
    if kind in ("experiment", "contract"):
        rid = _one(fields, "Experiment")
        if not rid:
            m = re.search(r"^##\s+Experiment:\s*([\w.\-]+)", text, re.M)
            rid = m.group(1) if m else ""
        if not _EID_RE.match(rid):
            issues.append("Experiment id must look like E-<number>")
        hypothesis = _one(fields, "Hypothesis")
        if '"' not in hypothesis:
            issues.append("Hypothesis must carry the quoted claim, e.g. H-001: \"x >= 0.90\"")
        declared = (_one(fields, "Record Kind") or "experiment").strip().lower()
        if declared not in ("experiment", "contract"):
            issues.append(f"Record Kind '{declared}' must be experiment or contract")
        if kind == "contract" or declared == "contract":
            if not _CONTRACT_CLAIM_RE.search(hypothesis):
                issues.append("contract Hypothesis must claim 100% ('== 1.0' or '>= 1.0')")
            census = _one(fields, "Census")
            if len(census) < 40:
                issues.append("contract Census must name the closed set (>= 40 chars)")
    return issues


def render(kind: str, rid: str, title: str, values: dict[str, list[str]]) -> str:
    spec = _SCHEMAS[kind]
    head, title_tpl = spec["title"]
    lines = [f"{head} {title_tpl.format(id=rid, title=title)}", ""]
    if kind in ("experiment", "contract"):
        # Canonical E order, with the kind made explicit.
        order = ["Date", "Status", "Record Kind", "Theory", "Hypothesis",
                 "Measurement Metrics", "Experiment Design", "Sample Size n",
                 "Code Scope", "Lineage", "Control Command", "Falsifiability",
                 "Raw Samples", "Raw Sample Evidence", "Measure", "Census",
                 "Raw Results", "Uncertainty", "Metric", "Decision",
                 "Gate Evidence", "Witness", "Next Step"]
        defaults = {
            "Record Kind": kind,
            "Falsifiability": "<gate writes>",
            "Raw Sample Evidence": "<gate writes>",
            "Measure": "categorical",
            "Raw Results": "<gate writes>",
            "Uncertainty": "<gate writes>",
            "Metric": "<gate writes>",
            "Decision": "<gate writes>",
            "Gate Evidence": "<gate writes>",
            "Witness": "<gate writes>",
            "Next Step": "<gate writes>",
        }
    else:
        order = list(spec["required"]) + list(spec["optional"])
        defaults = {}
    seen: set[str] = set()
    for label in order:
        vals = values.get(label) or ([defaults[label]] if label in defaults else [])
        if not vals:
            continue
        seen.add(label)
        # Multi-line values render as indented continuation bullets.
        for value in vals:
            if "\n" in value:
                first, *rest = value.splitlines()
                lines.append(_field_line(label, first))
                for cont in rest:
                    lines.append("  - " + cont.strip())
            else:
                lines.append(_field_line(label, value))
    # Any caller-supplied field the schema does not order explicitly.
    for label, vals in values.items():
        if label in seen:
            continue
        for value in vals:
            lines.append(_field_line(label, value))
    lines.append(_field_line(SCHEMA_FIELD, SCHEMA_MARKER))
    if kind in ("experiment", "contract"):
        lines += ["", "## Implementation Plan (GRP)", "",
                  _field_line("Planned Files", _one(values, "Code Scope")),
                  _field_line("Planned Tests", "—"),
                  _field_line("Known Gaps", "—"),
                  _field_line("Amendments", "none")]
    return "\n".join(lines) + "\n"


def _duplicate_claim(root: pathlib.Path, out: pathlib.Path) -> str:
    """The write gate's duplicate reason for `out`, or '' when the id is free.

    Delegated rather than restated: the guard's `_check_duplicate_record_ids`
    owns the canonical identity (state.record_id_of_stem), the four scan roots
    and the budget, so the generator and the write gate cannot disagree about
    what counts as a second file for one record.
    """
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    from modules.guard import _check_duplicate_record_ids
    rel = out.relative_to(root).as_posix()
    unique, reason = _check_duplicate_record_ids(str(root), rel)
    return "" if unique else reason


def _next_id(kind: str, root: pathlib.Path) -> str:
    """The next id, numbered in the space the write gate enforces.

    Numbering from this generator's own directory ignored a record under a
    legacy/target tree (`metodoloji-output/…`, a slug-named neighbour elsewhere), so
    the auto id could be the one the gate refuses — every run, until the caller
    passed `--id` by hand. The gate owns the id space, so it owns the number.
    """
    spec = _SCHEMAS[kind]
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    from modules.guard import next_record_number
    number = next_record_number(str(root), spec["prefix"])
    return f"{spec['prefix']}-{number:03d}"


def _check_kind(path: pathlib.Path, text: str) -> tuple[int, str]:
    """``(rc, detail)`` for one record whose text is already in hand."""
    fields = _parse_fields(text)
    if _one(fields, SCHEMA_FIELD) != SCHEMA_MARKER:
        return 0, "SKIP"
    kind = _record_kind(text)
    if not kind:
        return 1, "cannot determine record kind from its heading"
    issues = validate_text(kind, text)
    if issues:
        return 1, f"FAIL ({kind}): " + "; ".join(issues)
    return 0, f"OK ({kind})"


def _check(path: pathlib.Path) -> int:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"ERROR: cannot read {path}: {exc}", file=sys.stderr)
        return 2
    if _one(_parse_fields(text), SCHEMA_FIELD) != SCHEMA_MARKER:
        print(f"SKIP: {path} has no '{SCHEMA_FIELD}: {SCHEMA_MARKER}' attestation "
              f"(hand-written legacy record)")
        return 0
    rc, detail = _check_kind(path, text)
    if rc:
        kind = _record_kind(text) or "unknown"
        print(f"FAIL: {path} ({kind})")
        for issue in validate_text(kind, text):
            print(f"  - {issue}")
        return rc
    print(f"OK: {path} {detail}")
    return 0


def _check_batch(paths: list[str]) -> int:
    """Validate many records in ONE interpreter start (the audit's cost).

    CHECK 10 spent ~0.15s of interpreter start per attested record — 153 of
    them in this tree, 23s of a 25s check. Prints ``path<TAB>rc<TAB>detail`` so
    the audit keeps per-record verdicts while paying for one process.
    """
    worst = 0
    for raw in paths:
        path = pathlib.Path(raw)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"{raw}\t2\tcannot read: {exc.__class__.__name__}")
            worst = max(worst, 2)
            continue
        rc, detail = _check_kind(path, text)
        print(f"{raw}\t{rc}\t{detail}")
        worst = max(worst, rc)
    return 1 if worst == 1 else worst


def _record_kind(text: str) -> str:
    """The schema `kind` a record's own heading declares, or ""."""
    if "## Experiment:" in text:
        return ("contract"
                if _one(_parse_fields(text), "Record Kind").lower() == "contract"
                else "experiment")
    if "# Implementation Readiness:" in text:
        return "ir"
    if "# Sprint:" in text:
        return "sp"
    if "# Production Readiness:" in text:
        return "pr"
    return ""


# --- attestation state: who produced this record, and does that matter? -------
# CHECK 10 asks three questions per record and used to answer all three with
# bash: is it attested, what date is it, and is that date past the cut-off. The
# date question was answered by a shell regex that only read
# `- **Date:** YYYY-MM-DD`, so the sprint template's own dialect
# (`- **Date:** Start: X — End: Y`) was unreadable and every SP record was
# SKIPPED without a word — the check had no reach over a whole record kind
# (E-277). And the third question treated every post-cut-off record as a
# hand-written draft, so five RETIRED tombstones were warned about with a
# remedy (`create-record.py`) that cannot reproduce a tombstone and whose
# rewriting the retirement policy forbids as forging an approval.
#
# The answers live here now, beside the schema that defines them, and the audit
# formats them. One classifier, one vocabulary, no second date grammar.

#: Records dated before this were written before the CLI was the sanctioned
#: producer; they stay readable and are never warned about.
SCHEMA_CUTOFF = "2026-11-10"

_ANY_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})\b")


def _iso(value: str) -> str:
    """`2026-11-06` / `06.11.2026` -> ISO, or "" when the value carries none."""
    m = _ANY_DATE_RE.search(value or "")
    if not m:
        return ""
    token = m.group(1)
    if "." in token:
        day, month, year = token.split(".")
        return f"{year}-{month}-{day}"
    return token


def record_date(fields: dict[str, list[str]]) -> str:
    """The LAST date a record's own `Date` field names, as ISO.

    The sprint template writes `Start: 2026-11-06 — End: 2026-11-06`; the end is
    the bound that decides whether the record is new enough to owe an
    attestation. Taking the first date would let a sprint that spans the cut-off
    escape on its start date.
    """
    values = _ANY_DATE_RE.findall(_one(fields, "Date"))
    return _iso(values[-1]) if values else ""


def attest_state(text: str) -> tuple[str, str]:
    """``(state, detail)`` for one record text.

    States, in the order they are decided:

    - ``retired``    — the record declares itself retired (`Status: retired…`,
      or a `Retired-By:` field). A tombstone is deliberately NOT produced by the
      CLI: re-signing the approval it withdrew is forgery, and its fields were
      intentionally not rewritten. It owes no attestation, and the check must
      not ask for one.
    - ``attested``   — carries the marker; the caller runs `--check` on it.
    - ``undated``    — no readable `Date` at all. The schema requires the field,
      so this is a draft that also skipped the writer — never a silent skip.
    - ``legacy``     — a readable date before the cut-off; readable, not warned.
    - ``unattested`` — dated at/after the cut-off with no marker: a hand-written
      draft, which is what the warning exists for.
    """
    fields = _parse_fields(text)
    status = _one(fields, "Status").strip().lower()
    if status.startswith("retired") or _one(fields, "Retired-By"):
        return "retired", (status or "retired-by")
    if _one(fields, SCHEMA_FIELD) == SCHEMA_MARKER:
        return "attested", SCHEMA_MARKER
    iso = record_date(fields)
    if not iso:
        return "undated", "no readable Date"
    if iso < SCHEMA_CUTOFF:
        return "legacy", iso
    return "unattested", iso


def main() -> int:
    raw_argv = list(sys.argv[1:])
    _AnchoredParser._raw_argv = raw_argv
    ap = _AnchoredParser(description="Schema-validated methodology record CLI")
    ap.add_argument("--check", metavar="PATH", help="validate an attested record")
    ap.add_argument("--status-regex", metavar="KIND", choices=sorted(_SCHEMAS),
                    help="print the pending-status ERE for KIND (the audit's "
                         "single source for that vocabulary)")
    ap.add_argument("--attest-state", metavar="PATH_OR_DASH",
                    help="print 'PATH<TAB>STATE<TAB>DETAIL' for PATH (or for "
                         "each path read from stdin with '-') — attested / "
                         "retired / legacy / undated / unattested (the audit's "
                         "single source for whether a record owes attestation)")
    ap.add_argument("--kind", choices=sorted(_SCHEMAS), default="experiment")
    ap.add_argument("--id", default="", help="record id (default: next free)")
    ap.add_argument("--title", default="", help="record title")
    ap.add_argument("--field", action="append", default=[],
                    metavar="NAME=VALUE", help="field value (repeatable)")
    ap.add_argument("--project-root", default=".")
    # Convenience flags for the E-record fields.
    for flag in ("date", "theory", "hypothesis", "metrics", "design", "scope",
                 "lineage", "raw-samples", "census", "control"):
        ap.add_argument("--" + flag, default="")
    ap.add_argument("--force", action="store_true", help="overwrite an existing file")
    args = ap.parse_args()

    if args.status_regex:
        print(status_regex(args.status_regex))
        return 0
    if args.attest_state:
        # Batch mode (`-`) exists so the audit pays ONE interpreter start for a
        # few hundred records instead of one per record; stdin is used rather
        # than argv so a path with a space stays one path.
        if args.attest_state == "-":
            paths = [line.strip() for line in sys.stdin if line.strip()]
        else:
            paths = [args.attest_state]
        rc = 0
        for raw in paths:
            path = pathlib.Path(raw)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                print(f"ERROR: cannot read {path}: {exc}", file=sys.stderr)
                rc = 2
                continue
            state, detail = attest_state(text)
            print(f"{raw}\t{state}\t{detail}")
        return rc
    if args.check:
        if args.check == "-":
            return _check_batch([line.strip() for line in sys.stdin
                                 if line.strip()])
        return _check(pathlib.Path(args.check))

    root = pathlib.Path(args.project_root).resolve()
    kind = args.kind
    if not args.title.strip():
        print("ERROR: --title is required", file=sys.stderr)
        return 2
    rid = args.id.strip() or _next_id(kind, root)
    spec = _SCHEMAS[kind]
    if not re.fullmatch(rf"{spec['prefix']}-[\w.\-]*\d[\w.\-]*", rid):
        command = self_command(
            root, _placehold_arg(sys.argv[1:], "--id",
                                 f"{spec['prefix']}-<number>"))
        print(f"ERROR: --id {args.id!r} is not {spec['prefix']}-<number> — "
              f"run `{command}`", file=sys.stderr)
        return 2

    values: dict[str, list[str]] = {}
    explicit: set[str] = set()
    conflicts: list[str] = []
    conflict_occurrences: dict[str, list[int]] = {}

    def seed(label: str, value: str) -> None:
        """The CLI's own default for a label the caller did not supply."""
        if value and value.strip() and label not in values:
            values[label] = [value.strip()]

    def put(label: str, value: str) -> None:
        """A caller-supplied value: it OWNS its label.

        `--field Date=2020-01-02` used to be APPENDED after the auto-seeded
        Date, so the record carried two Date lines, two Status lines and a
        `Lineage: none` ahead of the real lineage — and passed --check, because
        the schema had no duplicate rule (E-171's generated draft, DW-11).
        An explicit value now replaces the seed, and a second explicit value
        for the same label is refused instead of silently dropped: keeping
        either one would be the same ambiguity under a quieter rule.
        """
        label = label.strip()
        if not (value and value.strip()):
            return
        if label in explicit:
            conflicts.append(label)
            return
        values[label] = [value.strip()]
        explicit.add(label)

    from datetime import date
    if args.date:
        put("Date", args.date)
    else:
        seed("Date", date.today().isoformat())
    default_status = {"experiment": "planned", "contract": "planned",
                      "ir": "NOT-READY", "sp": "planned", "pr": "preparing"}[kind]
    seed("Status", default_status)
    if kind in ("experiment", "contract"):
        put("Theory", args.theory)
        put("Hypothesis", args.hypothesis)
        put("Measurement Metrics", args.metrics)
        put("Experiment Design", args.design)
        put("Code Scope", args.scope)
        if args.lineage:
            put("Lineage", args.lineage)
        else:
            seed("Lineage", "none")
        put("Raw Samples", args.raw_samples)
        put("Census", args.census)
        put("Control Command", args.control)
    field_index = 0
    for raw in args.field:
        if "=" not in raw:
            command = self_command(
                root, _placehold_arg(sys.argv[1:], "--field", "NAME=VALUE",
                                     occurrence=field_index))
            print(f"ERROR: --field {raw!r} is not NAME=VALUE — "
                  f"run `{command}`", file=sys.stderr)
            return 2
        name, value = raw.split("=", 1)
        before = len(conflicts)
        put(name, value)
        if len(conflicts) > before:
            conflict_occurrences.setdefault(conflicts[-1], []).append(field_index)
        field_index += 1

    if conflicts:
        drop = {index for indices in conflict_occurrences.values()
                for index in indices}
        command = self_command(root, _drop_field_args(sys.argv[1:], drop))
        for label in dict.fromkeys(conflicts):
            print(f"ERROR: field '{label}' was supplied more than once — "
                  f"a record carries one value per field; drop a duplicate "
                  f"with `{command}`", file=sys.stderr)
        return 2

    text = render(kind, rid, args.title.strip(), values)
    issues = validate_text(kind, text)
    if issues:
        print("REFUSED: the draft does not satisfy the schema:", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1

    out = root.joinpath(*spec["dir"]) / f"{rid}.md"
    if out.exists() and not args.force:
        command = self_command(root, sys.argv[1:], force=True)
        print(f"ERROR: {out} already exists (overwrite it with `{command}`)",
              file=sys.stderr)
        return 2
    if not out.exists():
        claimed = _duplicate_claim(root, out)
        if claimed:
            free = _next_id(kind, root)
            command = self_command(root, sys.argv[1:], free_id=free)
            print(f"ERROR: {claimed} Create the next free id {free} with "
                  f"`{command}`; a forced overwrite only replaces this exact "
                  f"path, never a second id.", file=sys.stderr)
            return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"created {out} ({kind}, {SCHEMA_MARKER})")
    if kind in ("experiment", "contract"):
        print(f"next: preview with `{gate_next_command(root, out)}`, then "
              f"drop --dry-run to write the decision (verify later with "
              f"`{gate_verify_command(root, out)}`)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
