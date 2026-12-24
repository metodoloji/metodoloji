#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# ///
"""Deferred-work ledger CLI — check, migrate, and append entries mechanically.

The ledger (`{implementation_artifacts}/deferred-work.md`) is the one place a
review, a quick-dev run or a dev-auto run records a finding it deliberately did
not fix. Three skills write to it and a human closes entries, so the format has
exactly one owner: `./references/deferred-work-format.md` next to this script.
This CLI is that owner's mechanical half — the part that must not depend on an
LLM remembering a shape.

Usage:
    python3 deferred-work.py --check [--json] [--project-root R]
    python3 deferred-work.py --migrate [--write] [--project-root R]
    python3 deferred-work.py --add --title T --origin O [--location L]
                             [--severity S] [--reason X] [--project-root R]
    python3 deferred-work.py --close --id DW-N --resolution TEXT
                             [--decision D] [--date YYYY-MM-DD] [--project-root R]

`--check` prints the inventory and every problem it can prove: malformed
entries, duplicate DW numbers, an unterminated fence, and un-migrated legacy
sections. Exit 0 when the ledger is sound (legacy is a warning, not an error),
1 when it is not.

`--migrate` converts `## Deferred from: <origin>` bullet sections into canonical
`DW-N` entries. It is deterministic and idempotent: the same input always
yields the same output, and a second run changes nothing because the legacy
heading is gone. Nothing is lost — the original bullet text is preserved
verbatim in `reason:` when the title is a prefix of it. Dry-run by default;
`--write` performs the rewrite.

`--add` appends one entry with the next free number and the documented dedupe
check: an existing entry with the same normalized title gains a `seen-again:`
line instead of a duplicate.

`--close` rewrites one entry in place — `status: done <date>` plus the
`resolution:` line the format requires — so closing is no longer a hand edit.
It refuses to close without a resolution, and refuses to re-close an entry:
a regression is a new entry, not a rewind.

Read-only by default, stdlib only, no network.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import pathlib
import re
import shlex
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "hooks" / "engine"))

from modules import state  # noqa: E402  (the single parser every surface reads)

_SELF = pathlib.Path(__file__).resolve()
_SKELETON = _SELF.parents[3] / "hooks" / "scripts" / "skeleton.py"


def _quote_arg(arg: str) -> str:
    """Shell-quote one remedy argument, keeping pre-quoted placeholders intact."""
    text = str(arg)
    if re.fullmatch(r'"[^"\n]*"', text):
        return text
    return shlex.quote(text)


def _rooted(root: pathlib.Path, *args: str) -> str:
    """Runnable command for this CLI anchored at the plugin and project (E-450).

    The bare flags this CLI printed (`--migrate --write`, `--check`, `--add`,
    `--close`) were not runnable outside a session that already knew the
    script path and cwd. Every remedy now carries the absolute script path and
    the diagnosed --project-root, quoted so spaced or apostrophe roots survive
    a copy-paste from any cwd (E-476).
    """
    return " ".join([
        "python3", shlex.quote(str(_SELF)),
        *[_quote_arg(arg) for arg in args],
        "--project-root", shlex.quote(str(pathlib.Path(root).resolve())),
    ])


def _skeleton_install(root: pathlib.Path) -> str:
    """Runnable skeleton install that materializes a missing ledger template."""
    return " ".join([
        "python3", shlex.quote(str(_SKELETON)), "--install",
        "--project-root", shlex.quote(str(pathlib.Path(root).resolve())),
    ])


def _close_remedy(root: pathlib.Path, args, *, id_token: str | None = None,
                  date_token: str | None = None) -> str:
    """Runnable close invocation with placeholders for the refused field."""
    entry_id = id_token or (args.id if args.id else '"DW-<n>"')
    resolution = args.resolution if args.resolution else '"<outcome>"'
    tokens = ["--close", "--id", entry_id, "--resolution", resolution]
    if args.decision:
        tokens += ["--decision", args.decision]
    if date_token:
        tokens += ["--date", date_token]
    elif args.date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(args.date)):
        tokens += ["--date", args.date]
    return _rooted(root, *tokens)


_LEGACY_HEADING = re.compile(r"^##\s+Deferred from:\s*(.+?)\s*$")
_MIGRATED_HEADING = re.compile(r"^##\s+Migrated from:\s*(.+?)\s*$")
# A legacy section ends at the next heading through H3: canonical DW
# entries are H3, so stopping only at H1/H2 swallowed every canonical
# entry that followed a legacy section and deleted it on migration (E-440).
_MIGRATE_SECTION_END = re.compile(r"^#{1,3}\s")
_BULLET = re.compile(r"^\s*-\s+(\S.*)$")
_BACKTICK_PATH = re.compile(r"`([^`\s]+:\d+(?:-\d+)?)`")
_DATE_TAIL = re.compile(r"\((\d{4}-\d{2}-\d{2})\)\s*$")
_DW_TITLE = re.compile(r"^###\s+DW-(\d+)\s*:\s*(.*?)\s*$")
_TITLE_MAX = 72


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _strip_path_paren(title: str) -> tuple[str, str]:
    r"""Drop a trailing `(path, path)` group from a title, returning it.

    Legacy bullets routinely end with their file references in parentheses
    (`... drops a channel (watcher, pattern) (\`blackboard_fold.py:224-226\`)`).
    The first reference already lands in `location:`; leaving the group in the
    title makes a 100-character heading. The group is handed back so the caller
    can keep it in `reason:` — the entry stays lossless.
    """
    match = re.search(r"\s*\(([^()]*`[^()]*)\)\s*$", title)
    if not match:
        return title, ""
    return title[:match.start()].rstrip(), match.group(1).strip()


def _split_title(text: str) -> tuple[str, str]:
    """(title, remainder) for one legacy bullet — deterministic, lossless.

    Preference order keeps titles readable without guessing: a short clause
    before a semicolon, else the first sentence, else a word-boundary cut.
    The caller stores `title + remainder` back into the entry, so no text is
    dropped whichever branch fires.
    """
    text = _collapse(text)
    semi = text.find("; ")
    if 0 < semi <= 60:
        return text[:semi].rstrip(".,;:"), text[semi + 2:].strip()
    dot = text.find(". ")
    if 0 < dot <= 120:
        return text[:dot].rstrip("."), text[dot + 2:].strip()
    if len(text) > _TITLE_MAX:
        window = text[:_TITLE_MAX]
        # Prefer a clause boundary inside the window: cutting at a word
        # boundary alone split "paths, so the recorded" from "sha256 cannot be
        # re-derived", which reads as two half-sentences.
        for separator in (", ", " — ", ": "):
            cut = window.rfind(separator)
            if cut >= 30:
                return window[:cut].rstrip(".,;:"), text[cut + len(separator):].strip()
        cut = window.rsplit(" ", 1)[0]
        return cut.rstrip(".,;:"), text[len(cut):].strip()
    return text.rstrip(".,;:"), ""


def _location(text: str) -> str:
    match = _BACKTICK_PATH.search(text)
    return match.group(1) if match else "n/a"


def _origin(heading: str) -> tuple[str, str]:
    """(origin, date) from `## Deferred from: code review of S-001 (2026-11-03)`."""
    label = _collapse(heading)
    date = ""
    match = _DATE_TAIL.search(label)
    if match:
        date = match.group(1)
        label = label[:match.start()].strip()
    return (f"{label}, {date}" if date else label), date


def _entry_block(seq: int, title: str, origin: str, location: str,
                 reason: str, severity: str | None = None) -> list[str]:
    block = [f"### DW-{seq}: {title}", "", f"origin: {origin}",
             f"location: {location}"]
    if severity:
        block.append(f"severity: {severity}")
    block.extend([f"reason: {reason}", "status: open", ""])
    return block


def migrate_text(text: str) -> tuple[str, int]:
    """Return (new_text, entries_written). Deterministic and idempotent."""
    lines = text.splitlines()
    body, _ = state._strip_fences(text)
    existing = [int(m.group(1)) for m in state._DW_ENTRY_RE.finditer(body)]
    next_seq = (max(existing) + 1) if existing else 1

    out: list[str] = []
    written = 0
    index = 0
    while index < len(lines):
        heading = _LEGACY_HEADING.match(lines[index])
        if not heading:
            out.append(lines[index])
            index += 1
            continue
        origin, _date = _origin(heading.group(1))
        # Collect this section's bullets; stop at the next level 1-2 heading.
        end = index + 1
        bullets: list[str] = []
        while end < len(lines) and not _MIGRATE_SECTION_END.match(lines[end]):
            bullet = _BULLET.match(lines[end])
            if bullet:
                bullets.append(bullet.group(1))
            end += 1
        if not bullets:
            out.append(lines[index])
            index += 1
            continue
        out.append(f"## Migrated from: {origin}")
        out.append("")
        for raw in bullets:
            title, remainder = _split_title(raw)
            title, path_note = _strip_path_paren(title)
            # Lossless: whatever the split dropped (a trailing path group, or
            # the whole bullet when the title consumed it) is carried in
            # `reason:`, so title + reason always reconstructs the original.
            tail = " ".join(part for part in (path_note, remainder) if part)
            reason = tail or _collapse(raw)
            out.extend(_entry_block(next_seq, title, origin,
                                    _location(raw), reason))
            next_seq += 1
            written += 1
        index = end
    if not written:
        return text, 0
    return "\n".join(out).rstrip("\n") + "\n", written


def check(project_root: pathlib.Path, as_json: bool) -> int:
    info = state.deferred_work_inventory(project_root)
    problems: list[str] = []
    if info["error"]:
        problems.append(f"ledger unreadable: {info['error']}")
    if info["malformed"]:
        problems.append(f"{info['malformed']} malformed entr"
                        f"{'y' if info['malformed'] == 1 else 'ies'} "
                        "(no status, or a status that is neither open nor "
                        "terminal — `done <date>` / `closed`)")
    if info["duplicate_seq"]:
        problems.append(f"{info['duplicate_seq']} duplicate DW number(s) — "
                        "entries are never renumbered, so two findings share an id")
    warnings: list[str] = []
    if info["legacy_items"]:
        warnings.append(
            f"{info['legacy_items']} un-migrated legacy item(s) — migrate with "
            f"`{_rooted(project_root, '--migrate', '--write')}`")
    # Severity orders triage over the OPEN entries; reporting it is what makes
    # the count a signal instead of a stored number. The ids are named because
    # a count alone cannot be acted on (E-204's rule, one surface over).
    if info["severity_unspecified"]:
        seqs = info["severity_unspecified_seqs"]
        named = ", ".join(f"DW-{seq}" for seq in seqs[:8])
        more = f", +{len(seqs) - 8} more" if len(seqs) > 8 else ""
        count = info["severity_unspecified"]
        subject = ("1 open entry has" if count == 1
                   else f"{count} open entries have")
        warnings.append(
            f"{subject} no severity ({named}{more}) — severity orders triage; "
            f"add `severity: <critical|high|medium|low>`")
    if as_json:
        print(json.dumps({"inventory": info, "problems": problems,
                          "warnings": warnings}, indent=2, sort_keys=True))
    else:
        print(f"ledger   : {info['path'] or '(none)'}")
        print(f"entries  : {info['total']} total, {info['open']} open, "
              f"{info['done']} done, {info['malformed']} malformed")
        print(f"legacy   : {info['legacy_items']} un-migrated item(s)")
        print(f"open work: {info['open_total']}")
        print(f"newest   : DW-{info['newest_seq']}" if info["newest_seq"]
              else "newest   : (none)")
        for line in warnings:
            print(f"[WARN] {line}")
        for line in problems:
            print(f"[ERROR] {line}")
        if not problems and not warnings:
            print("[OK] ledger is canonical and sound")
    return 1 if problems else 0


def migrate(project_root: pathlib.Path, write: bool) -> int:
    path = state.deferred_work_path(project_root)
    if path is None:
        print("[OK] no ledger — nothing to migrate")
        return 0
    text = path.read_text(encoding="utf-8")
    new_text, written = migrate_text(text)
    if not written:
        print(f"[OK] nothing to migrate — {path} carries no legacy section")
        return 0
    before = state.deferred_work_inventory(project_root)
    if not write:
        print(f"[DRY RUN] would convert {written} legacy item(s) in {path}")
        for line in new_text.splitlines()[:40]:
            print(f"  | {line}")
        print("  | ...")
        print(f"  apply with `{_rooted(project_root, '--migrate', '--write')}`")
        return 0
    path.write_text(new_text, encoding="utf-8")
    after = state.deferred_work_inventory(project_root)
    print(f"[OK] migrated {written} item(s) in {path}")
    print(f"     before: {before['total']} entries / {before['legacy_items']} legacy"
          f" · after: {after['total']} entries / {after['legacy_items']} legacy")
    if after["legacy_items"] or after["malformed"] or after["duplicate_seq"]:
        print("[WARN] the ledger still reports problems — check with "
              f"`{_rooted(project_root, '--check')}`")
        return 1
    return 0


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def add(project_root: pathlib.Path, title: str, origin: str, location: str,
        severity: str | None, reason: str) -> int:
    path = state.deferred_work_path(project_root)
    if path is None:
        print("[ERROR] no ledger — install the skeleton with "
              f"`{_skeleton_install(project_root)}`")
        return 1
    text = path.read_text(encoding="utf-8")

    # Dedupe (format §"Before appending"): the same normalized title is the
    # same finding, whatever the wording of the body. Offsets are computed on
    # the raw text, never on the fence-stripped body — the two only coincide
    # when the ledger carries no fenced example.
    target = _normalized(title)
    blocks = list(state._DW_ENTRY_RE.finditer(text))
    for index, match in enumerate(blocks):
        heading = _DW_TITLE.match(text[match.start():text.find("\n", match.start())]
                                  if text.find("\n", match.start()) > 0 else "")
        if not heading or _normalized(heading.group(2)) != target:
            continue
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(text)
        status = re.search(r"^status:.*$", text[match.end():end], re.MULTILINE)
        if not status:
            break  # a status-less entry cannot take a seen-again line
        insert_at = match.end() + status.end()
        seen = f"\nseen-again: {_dt.date.today().isoformat()} ({origin})"
        text = text[:insert_at] + seen + text[insert_at:]
        path.write_text(text, encoding="utf-8")
        print(f"[OK] duplicate — added `seen-again` to DW-{match.group(1)}")
        return 0

    existing = [int(m.group(1)) for m in blocks]
    seq = (max(existing) + 1) if existing else 1
    block = _entry_block(seq, _collapse(title), _collapse(origin),
                         _collapse(location), _collapse(reason), severity)
    text = text.rstrip("\n") + "\n\n" + "\n".join(block)
    path.write_text(text, encoding="utf-8")
    print(f"[OK] appended DW-{seq}: {title}")
    return 0


def _entry_span(text: str, seq: int) -> tuple[int, int] | None:
    """(start, end) of the entry whose number is `seq`, in RAW text offsets."""
    blocks = list(state._DW_ENTRY_RE.finditer(text))
    for index, match in enumerate(blocks):
        if int(match.group(1)) != seq:
            continue
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(text)
        return match.start(), end
    return None


def close(project_root: pathlib.Path, seq: int, resolution: str,
          decision: str, date: str) -> int:
    """Close one entry: `status: done <date>` plus the `resolution:` line.

    DW-10: `--check`, `--migrate` and `--add` were mechanical, but closing an
    entry was a hand edit of `status:` plus a `resolution:` line — exactly the
    "an LLM must remember a shape" cost the CLI exists to remove. The format is
    explicit that entries are never deleted, so a close is a rewrite in place:
    the number, origin, location and reason survive untouched, and the two
    annotations the format defines are what get added.

    A `--resolution` is REQUIRED. A close without a stated outcome is the
    "silently dropped" failure in its final form: the next reader cannot tell
    whether the debt was fixed, superseded or waved away. Re-closing an entry
    is refused (a regression is a NEW entry with `seen-again`, not a rewind)
    unless the resolution is byte-identical, in which case the command is a
    no-op so a re-run script stays safe.
    """
    path = state.deferred_work_path(project_root)
    if path is None:
        print("[ERROR] no ledger — install the skeleton with "
              f"`{_skeleton_install(project_root)}`")
        return 1
    text = path.read_text(encoding="utf-8")
    span = _entry_span(text, seq)
    if span is None:
        remedy = _close_remedy(
            project_root,
            argparse.Namespace(id=f"DW-{seq}", resolution=resolution,
                               decision=decision, date=date),
            id_token='"DW-<n>"')
        print(f"[ERROR] DW-{seq} is not in the ledger ({path}) — close an "
              f"existing entry with `{remedy}`")
        return 1
    start, end = span
    block = text[start:end]

    resolution = " ".join(str(resolution or "").split())
    if not resolution:
        print("[ERROR] --close needs --resolution: a close without a stated "
              "outcome cannot be told apart from a dropped entry — e.g. "
              f"`{_rooted(project_root, '--close', '--id', f'DW-{seq}', '--resolution', '"<outcome>"')}`")
        return 1
    decision = " ".join(str(decision or "").split())
    if decision.lower().startswith("keep-open"):
        # The format says a `keep-open` decision leaves the entry OPEN. Writing
        # it next to `status: done` would produce a line that contradicts the
        # status it annotates — the exact "record disagrees with itself" shape.
        print("[ERROR] --decision keep-open contradicts --close: a keep-open "
              "decision leaves the entry open, so record it without closing; "
              "to close it anyway omit --decision and run "
              f"`{_rooted(project_root, '--close', '--id', f'DW-{seq}', '--resolution', '"<outcome>"')}`")
        return 1

    status = re.search(r"^status:[ \t]*(\S+)[^\n]*$", block, re.MULTILINE)
    if status is None:
        # A status-less entry is malformed; closing it is the repair, so the
        # line is appended rather than refused.
        insert_at = start + len(block.rstrip("\n"))
        new_block = (block.rstrip("\n")
                     + f"\nstatus: done {date}\nresolution: {resolution}\n")
        new_block += "\n" if block.endswith("\n\n") else ""
        text = text[:start] + new_block + text[end:]
        path.write_text(text, encoding="utf-8")
        print(f"[OK] closed DW-{seq} (added the missing status line)")
        return 0

    current = status.group(1).lower()
    existing = re.search(r"^resolution:[ \t]*(.*)$", block, re.MULTILINE)
    # "Already closed" is `state.deferred_status_kind`'s answer, not a second
    # `startswith("done")`: a hand-closed entry writes `status: closed`, which is
    # terminal, and treating it as open rewrote its status AND left the block with
    # two `resolution:` lines — the newer outcome shadowed by the older one
    # (measured on a `status: closed <date>` fixture: rc=0, duplicated line).
    if state.deferred_status_kind(current) == "closed":
        if existing and existing.group(1).strip() == resolution:
            print(f"[OK] DW-{seq} is already closed with this resolution — no change")
            return 0
        print(f"[ERROR] DW-{seq} is already closed ({status.group(0).strip()}); "
              "a regression is a new entry, not a rewind — append one with "
              f"`{_rooted(project_root, '--add', '--title', '"<title>"', '--origin', '"<origin>"')}`")
        return 1

    new_status = f"status: done {date}"
    replacement = new_status + f"\nresolution: {resolution}"
    if decision:
        replacement += f"\ndecision: {date} {decision}"
    new_block = block[:status.start()] + replacement + block[status.end():]
    text = text[:start] + new_block + text[end:]
    path.write_text(text, encoding="utf-8")
    print(f"[OK] closed DW-{seq} — status: done {date}")
    print(f"     resolution: {resolution[:100]}")
    return 0


_USAGE_ACTIONS = ("--check", "--migrate", "--add", "--close")
_USAGE_VALUES = (
    "--project-root", "--title", "--origin", "--location", "--severity",
    "--reason", "--id", "--resolution", "--decision", "--date",
)
_USAGE_BOOLS = ("--write", "--json")
_USAGE_PLACEHOLDERS = {
    "--project-root": '"<project-root>"',
    "--title": '"<title>"',
    "--origin": '"<origin>"',
    "--location": '"<location>"',
    "--severity": '"<severity>"',
    "--reason": '"<reason>"',
    "--id": '"DW-<n>"',
    "--resolution": '"<outcome>"',
    "--decision": '"<decision>"',
    "--date": '"<YYYY-MM-DD>"',
}


def _usage_parse(raw_argv: list[str]) -> tuple[list[str], dict[str, tuple[bool, str | None]], list[str], str]:
    """Split caller argv into actions, value flags, booleans and chosen action (E-510)."""
    actions: list[str] = []
    values: dict[str, tuple[bool, str | None]] = {}
    bools: list[str] = []
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if token in _USAGE_ACTIONS:
            if token not in actions:
                actions.append(token)
            index += 1
            continue
        if token in _USAGE_BOOLS:
            if token not in bools:
                bools.append(token)
            index += 1
            continue
        if token in _USAGE_VALUES:
            value = None
            if index + 1 < len(raw_argv) and not raw_argv[index + 1].startswith("-"):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
            values[token] = (True, value)
            continue
        if token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in _USAGE_VALUES:
                values[name] = (True, candidate)
            index += 1
            continue
        index += 1
    action = actions[0] if actions else "--check"
    return actions, values, bools, action


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-510).

    argparse printed a bare `usage: deferred-work.py` block plus required,
    conflicting, invalid-choice, unrecognized or expected-one-argument errors,
    naming neither this script nor a fillable invocation. Rebuild the caller's
    chosen action and supplied options, insert quoted placeholders for missing,
    blank, dangling or invalid values, anchor at this script's absolute path,
    and resolve a supplied --project-root so the remedy runs from another cwd.
    """
    actions, values, bools, action = _usage_parse(raw_argv)
    severity_ok = True
    if "--severity" in values:
        seen, value = values["--severity"]
        if not seen or value is None or value not in state.DW_SEVERITIES:
            severity_ok = False
    parts: list[str] = [action]
    allowed = {
        "--check": ("--json", "--project-root"),
        "--migrate": ("--write", "--project-root"),
        "--add": ("--title", "--origin", "--location", "--severity",
                  "--reason", "--json", "--project-root"),
        "--close": ("--id", "--resolution", "--decision", "--date",
                    "--json", "--project-root"),
    }[action]
    for flag in (
        "--write", "--title", "--origin", "--location", "--severity",
        "--reason", "--id", "--resolution", "--decision", "--date", "--json",
    ):
        if flag not in allowed:
            continue
        if flag in bools:
            parts.append(flag)
            continue
        if flag not in values:
            continue
        seen, value = values[flag]
        if flag == "--severity" and not severity_ok:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
        elif value is not None and value.strip():
            parts += [flag, value]
        else:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
    if action == "--add":
        if "--title" not in values:
            parts += ["--title", _USAGE_PLACEHOLDERS["--title"]]
        if "--origin" not in values:
            parts += ["--origin", _USAGE_PLACEHOLDERS["--origin"]]
    if action == "--close":
        if "--id" not in values:
            parts += ["--id", _USAGE_PLACEHOLDERS["--id"]]
        if "--resolution" not in values:
            parts += ["--resolution", _USAGE_PLACEHOLDERS["--resolution"]]
    root_seen, root_value = values.get("--project-root", (False, None))
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(pathlib.Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(_SELF))]
        + [part if re.fullmatch(r'"[^"\n]*"', part) else shlex.quote(part)
           for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-510)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"[ERROR] {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _AnchoredParser._raw_argv = raw_argv
    ap = _AnchoredParser(
        description="Check, migrate and append deferred-work ledger entries.")
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true",
                        help="validate the ledger and print the inventory")
    action.add_argument("--migrate", action="store_true",
                        help="convert legacy sections into canonical entries")
    action.add_argument("--add", action="store_true", help="append one entry")
    action.add_argument("--close", action="store_true",
                        help="close one entry: status done + resolution")
    ap.add_argument("--write", action="store_true",
                    help="--migrate: apply (default is a dry run)")
    ap.add_argument("--json", action="store_true", help="--check: JSON output")
    ap.add_argument("--project-root", default=".",
                    help="project root (default: .)")
    ap.add_argument("--title", help="--add: one-line title")
    ap.add_argument("--origin", help="--add: workflow + artifact + date")
    ap.add_argument("--location", default="n/a",
                    help="--add: file:line, component, or n/a")
    ap.add_argument("--severity", choices=tuple(sorted(state.DW_SEVERITIES)),
                    help="--add: severity (optional)")
    ap.add_argument("--reason", default="",
                    help="--add: why it was deferred")
    ap.add_argument("--id", default=None,
                    help="--close: the entry to close (DW-<n> or <n>)")
    ap.add_argument("--resolution", default="",
                    help="--close: one line — what was built or why it closed")
    ap.add_argument("--decision", default="",
                    help="--close: optional human choice recorded with the close")
    ap.add_argument("--date", default=None,
                    help="--close: the closing date (default: today)")
    args = ap.parse_args(raw_argv)

    root = pathlib.Path(args.project_root)
    if args.check:
        return check(root, args.json)
    if args.migrate:
        return migrate(root, args.write)
    if args.close:
        if not args.id:
            print("[ERROR] --close needs --id DW-<n> — e.g. "
                  f"`{_rooted(root, '--close', '--id', 'DW-<n>', '--resolution', '"<outcome>"')}`",
                  file=sys.stderr)
            return 1
        match = re.fullmatch(r"(?:DW-)?(\d+)", str(args.id).strip(), re.IGNORECASE)
        if not match:
            print(f"[ERROR] --id must be DW-<n> or <n>, got {args.id!r} — e.g. "
                  f"`{_close_remedy(root, args, id_token='"DW-<n>"')}`",
                  file=sys.stderr)
            return 1
        date = args.date or _dt.date.today().isoformat()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            print(f"[ERROR] --date must be YYYY-MM-DD, got {date!r} — e.g. "
                  f"`{_close_remedy(root, args, date_token='"<YYYY-MM-DD>"')}`",
                  file=sys.stderr)
            return 1
        return close(root, int(match.group(1)), args.resolution,
                     args.decision, date)
    missing = [name for name in ("title", "origin")
               if not getattr(args, name)]
    if missing:
        print(f"[ERROR] --add needs {', '.join('--' + m for m in missing)} — e.g. "
              f"`{_rooted(root, '--add', '--title', '"<title>"', '--origin', '"<origin>"')}`",
              file=sys.stderr)
        return 1
    return add(root, args.title, args.origin, args.location, args.severity,
               args.reason or f"deferred from {args.origin}")


if __name__ == "__main__":
    sys.exit(main())
