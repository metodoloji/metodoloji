#!/usr/bin/env python3
"""Create Quality Record (QR-XXX.md) from story file DoD validation.

This script implements bridge #3 from the bridge document.
It reads a story file and creates a QR record.

Usage:
    python3 scripts/create-qr-record.py --story <story-file> [--sira <number>] [--force]

The script:
1. Reads the native story file
2. Extracts DoD items and their verification status
3. Creates docs/quality/QR-<sira>.md
4. Updates story file Quality Record section

A QR is evidence, so the write is guarded: an existing QR file is never
replaced silently (--force replaces exactly that path), and an id that another
file already claims — the same number under the legacy docs/development home,
a title-slug sibling, or another padding — is refused. The claim rule is the
write gate's (modules.guard), not a local filename match; this script writes
the file itself, so the guard sees the process, never the target.
"""

import argparse
import os
import re
import shlex
import sys
from datetime import date
from pathlib import Path

# The engine carries the identity and duplicate rules; import it lazily so the
# parsing helpers stay dependency-free.
_ENGINE_DIR = Path(__file__).resolve().parent.parent / "hooks" / "engine"


# A DoD bullet appears in TWO canonical forms and both must count, because the
# engine's shared parser (hooks/engine/modules/utils.py:scan_dod_items — used
# by guard AND audit) recognises both:
#   checkbox (dev-story style)  `- [ ] DoD-001: …` / `- [x] DoD-001: …`
#   token    (record template)  `- [DoD-001] …`
# A QR generator that only knew the checkbox form produced an EMPTY DoD table
# for every story written from the shipped story template, which uses the token
# form — a QR record that silently drops the items it is supposed to evidence.
# scripts/tests/test_record_generators.py pins this contract for both
# generators against the engine's scanner.
_DOD_ID_RE = re.compile(r"[\[(]?DoD-(\d+)[\])]?")
# Tolerant of leading whitespace so the helpers stay correct for any caller
# (the section parsers hand them top-level lines, but a stray indented line
# must not leak the box into the description).
_CHECKBOX_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s*")

# --- Story identity grammar -------------------------------------------------
# Three title forms ship, and the QR record must name the story it was built
# for in ONE of them:
#   template   `# Story: S-XXX — Title`          (docs/development/stories/_template_S.md)
#   native     `# Story: 1-2-slug`               (+ `- **Story key:** 1-2-slug`)
#   record     `# Methodology Record: S-NNN`     (create-methodology-record.py)
# The old pattern `^#\s+Story\s+(\S+)\s*:\s*(.+)$` matched ONLY the legacy
# prose form (`# Story 1.1: Title`), so a QR generated for a template story or
# a methodology record carried an EMPTY `| Story |` row — a declaration that
# covers nothing. The guard's QR gate therefore kept denying the very story the
# record had just been generated for, and the gate's own suggested remedy
# (`create-qr-record.py --story docs/development/stories/S-XXX.md`) could never
# satisfy the gate.
_STORY_KEY_FIELD_RE = re.compile(
    r"\*\*Story key:\*\*\s*([A-Za-z0-9][A-Za-z0-9._-]*)", re.IGNORECASE)
_METHODOLOGY_TITLE_RE = re.compile(
    r"^#\s*Methodology\s+Record\s*:\s*([A-Za-z0-9][A-Za-z0-9._-]*)",
    re.IGNORECASE | re.MULTILINE)
_STORY_COLON_TITLE_RE = re.compile(
    r"^#\s*Story\s*:\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:[—–-]\s*(.*))?$",
    re.IGNORECASE | re.MULTILINE)
_STORY_SPACE_TITLE_RE = re.compile(
    r"^#\s*Story\s+([A-Za-z0-9][A-Za-z0-9._-]*)\s*:\s*(.*)$",
    re.IGNORECASE | re.MULTILINE)
_STORY_TITLE_ROW_RE = re.compile(
    r"^\|\s*Story Title\s*\|\s*(.+?)\s*\|", re.IGNORECASE | re.MULTILINE)
_NATIVE_STORY_ROW_RE = re.compile(
    r"^\|\s*Native Story\s*\|\s*(.+?)\s*\|", re.IGNORECASE | re.MULTILINE)


def _story_identity(content: str) -> tuple[str, str]:
    """(story_key, title) from every shipped story-title form.

    Key precedence: the explicit native field (`- **Story key:**`), then the
    methodology-record heading, then the `# Story: <key>` / `# Story <key>:`
    headings, then the `| Native Story |` path stem. Title precedence: the
    `| Story Title |` row, then the heading's own remainder.
    """
    key = title = ""
    m = _STORY_KEY_FIELD_RE.search(content)
    if m:
        key = m.group(1)
    m = _METHODOLOGY_TITLE_RE.search(content)
    if m and not key:
        key = m.group(1)
    m = _STORY_COLON_TITLE_RE.search(content)
    if m:
        key = key or m.group(1)
        title = title or (m.group(2) or "").strip()
    m = _STORY_SPACE_TITLE_RE.search(content)
    if m:
        key = key or m.group(1)
        title = title or m.group(2).strip()
    m = _STORY_TITLE_ROW_RE.search(content)
    if m:
        title = title or m.group(1).strip()
    if not key:
        m = _NATIVE_STORY_ROW_RE.search(content)
        if m and m.group(1).strip() not in ("", "—"):
            key = Path(m.group(1).strip().replace("\\", "/")).stem
    if not title and not key:
        return "", ""
    return key, title


def _dod_item_start(line: str) -> tuple[str, bool] | None:
    """(id, checked) when *line* opens a DoD item, else None (both forms)."""
    body = re.sub(r"^-\s+", "", line, count=1)
    checked = False
    box = _CHECKBOX_RE.match(line)
    if box:
        checked = box.group(1).lower() == "x"
        body = _CHECKBOX_RE.sub("", line, count=1)
    id_match = _DOD_ID_RE.search(body)
    if not id_match:
        return None
    return f"DoD-{id_match.group(1)}", checked


def _dod_description(line: str) -> str:
    """The item's text with the bullet and the identifier marker removed.

    The checkbox is stripped FIRST (its pattern includes the leading bullet);
    stripping the bare bullet first leaves "[x] …" and the ^-anchored box
    pattern can no longer match, so the box leaks into the description."""
    body = _CHECKBOX_RE.sub("", line, count=1)
    body = re.sub(r"^\s*-\s+", "", body, count=1)
    body = re.sub(r"[\[(]?DoD-\d+[\])]?\s*:?\s*", "", body, count=1)
    return body.strip()


def extract_dod_items(content: str) -> list[dict]:
    """Extract DoD items and their status from story file."""
    items = []

    dod_section = re.search(
        r"##\s+Definition\s+of\s+Done\s*\n(.*?)(?=\n##\s|\Z)",
        content,
        re.DOTALL | re.IGNORECASE,
    )
    if not dod_section:
        return items

    lines = dod_section.group(1).splitlines()
    current_item = None

    for line in lines:
        stripped = line.strip()

        # Top-level DoD item — checkbox or record-template token form
        start = None if line[:1].isspace() else _dod_item_start(stripped)
        if start:
            if current_item:
                items.append(current_item)

            dod_id, is_checked = start
            if not _DOD_ID_RE.search(stripped):
                dod_id = f"DoD-{len(items)+1}"

            desc = _dod_description(stripped)

            # Extract AC references
            ac_refs = re.findall(r"AC-(\d+)", stripped)
            ac_refs = [f"AC-{r}" for r in ac_refs]

            # Extract Verify method
            verify_match = re.search(r"Verify:\s*(.+)", stripped)
            verify = verify_match.group(1).strip() if verify_match else ""

            current_item = {
                "id": dod_id,
                "checked": is_checked,
                "description": desc,
                "ac_refs": ac_refs,
                "verify": verify,
                "evidence": "",
                "status": "passed" if is_checked else "pending",
            }

        # Sub-lines with Verify/Evidence
        elif current_item and stripped.startswith("- Verify:"):
            current_item["verify"] = stripped.replace("- Verify:", "").strip()
        elif current_item and stripped.startswith("- Evidence:"):
            current_item["evidence"] = stripped.replace("- Evidence:", "").strip()

    if current_item:
        items.append(current_item)

    return items


def extract_story_metadata(content: str) -> dict:
    """Extract the story key and title from every shipped title form.

    Delegates to `_story_identity`, which reads the template heading
    (`# Story: S-XXX — Title`), the native slug heading and its explicit
    `- **Story key:**` field, and the generated methodology-record heading
    (`# Methodology Record: S-NNN`). The old legacy-only pattern left the key
    empty for two of the three, so the QR declared nothing (see the grammar
    note above).
    """
    key, title = _story_identity(content)
    return {"title": title, "story_key": key}


def create_qr_record(
    meta: dict,
    dod_items: list[dict],
    sira: int,
    project_root: Path,
) -> Path:
    """Create QR-<sira>.md record."""
    qr_dir = project_root / "docs" / "quality"
    qr_dir.mkdir(parents=True, exist_ok=True)
    qr_path = qr_dir / f"QR-{sira:03d}.md"

    today = date.today().isoformat()

    passed = sum(1 for d in dod_items if d["status"] == "passed")
    failed = sum(1 for d in dod_items if d["status"] == "failed")
    total = len(dod_items)

    if total == 0:
        qr_status = "pending"
    elif passed == total:
        qr_status = "pass"
    elif failed > 0:
        qr_status = "fail"
    else:
        qr_status = "partial"

    # Build DoD table
    dod_table = ""
    for d in dod_items:
        status_icon = "✅" if d["status"] == "passed" else ("❌" if d["status"] == "failed" else "⏳")
        dod_table += f"| {d['id']} | {status_icon} {d['status']} | {d.get('evidence', '—') or '—'} | {today} |\n"

    record = f"""# Quality Record: QR-{sira:03d}

| Field | Value |
|------|-------|
| Story | {meta.get('story_key', '—')} |
| Story Title | {meta.get('title', '—')} |
| Date | {today} |
| QR Status | {qr_status} |

- **Status:** in-review

## DoD Verification Results

| DoD Item | Status | Evidence | Date |
|----------|-------|-------|-------|
{dod_table}
## AC Verification Results

| AC | Status | Method | Evidence |
|----|-------|--------|----------|
| — | — | — | — |

## Test Summary

- Unit tests: —
- Integration tests: —
- Regression: —

## File List

- —

## Change Summary

- —

## Summary

- **Total DoD Items**: {total}
- **Passed**: {passed}
- **Failed**: {failed}
- **Pending**: {total - passed - failed}
"""

    qr_path.write_text(record, encoding="utf-8")
    return qr_path


def update_story_qr_section(story_path: Path, qr_path: Path, dod_items: list[dict], project_root: Path):
    """Update the Quality Record section in the story file."""
    if not story_path.exists():
        return

    content = story_path.read_text(encoding="utf-8")
    # posix: the record is written into a document, and a Windows path would
    # put backslashes into it
    rel_qr = qr_path.relative_to(project_root).as_posix()

    today = date.today().isoformat()
    passed = sum(1 for d in dod_items if d["status"] == "passed")
    failed = sum(1 for d in dod_items if d["status"] == "failed")
    total = len(dod_items)

    # Build QR table
    qr_table = ""
    for d in dod_items:
        status_icon = "✅" if d["status"] == "passed" else ("❌" if d["status"] == "failed" else "⏳")
        qr_table += f"| {d['id']} | {status_icon} {d['status']} | {d.get('evidence', '—') or '—'} | {today} |\n"

    # Columns follow the shipped story template (English, like every other
    # record); the earlier Turkish header was the only non-English row in the
    # record set. `Failed` counts recorded failures only — an unchecked item is
    # pending, not failed.
    new_qr_section = f"""## Quality Record (QR)

| DoD Item | Status | Evidence | Date |
|----------|--------|----------|------|
{qr_table}
### QR Summary
- **Total DoD Items**: {total}
- **Passed**: {passed}
- **Failed**: {failed}
- **Pending**: {total - passed - failed}
- **QR Record Path**: {rel_qr}
"""

    # Replace existing QR section or append.
    # The replacement must be a CALLABLE: a string replacement is parsed as a
    # template, so a Windows path in it ("...\quality\QR-001.md") raised
    # "bad escape \q" and, worse, a "\1"-looking sequence would silently inject
    # a capture group instead of the text.
    qr_pattern = r"##\s+Quality\s+Record\s*\(QR\).*?(?=\n##\s|\Z)"
    if re.search(qr_pattern, content, re.DOTALL | re.IGNORECASE):
        content = re.sub(qr_pattern, lambda _m: new_qr_section.strip(), content,
                         flags=re.DOTALL | re.IGNORECASE)
    else:
        content += "\n" + new_qr_section

    story_path.write_text(content, encoding="utf-8")


QR_PATH_LINE_RE = re.compile(r"(- \*\*QR Record Path:?\*\*:?\s*)(\S+)(\s*)$",
                             re.MULTILINE)
METHOD_POINTER_RE = re.compile(r"<!--\s*Methodology record:\s*([^\s>]+)\s*-->")


def _retarget_path_line(path: Path, rel_qr: str) -> bool:
    """Point `path`'s `QR Record Path` row at `rel_qr`. True when it changed."""
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    new = QR_PATH_LINE_RE.sub(lambda m: m.group(1) + rel_qr + m.group(3), text)
    if new == text:
        return False
    path.write_text(new, encoding="utf-8")
    return True


def retarget_qr_references(story_path: Path, qr_path: Path,
                           project_root: Path) -> list[str]:
    """Name the record just created in every record that belongs to it.

    A story record is written BEFORE its QR exists, so it can only predict the
    name (`create-methodology-record.py` now predicts it from the QR directory,
    but a QR created in between still shifts it). Once the real file exists the
    prediction is checked and corrected here, so no record is left pointing at
    a QR file that was never created — and the native story's pointer is
    followed to its methodology record, which is the record that used to keep
    the stale number.
    """
    rel_qr = qr_path.relative_to(project_root).as_posix()
    touched = []
    if _retarget_path_line(story_path, rel_qr):
        touched.append(story_path.relative_to(project_root).as_posix())
    try:
        text = story_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    m = METHOD_POINTER_RE.search(text)
    if m:
        method = project_root / m.group(1)
        if _retarget_path_line(method, rel_qr):
            touched.append(method.relative_to(project_root).as_posix())
    return touched


def _self_command(project_root: Path, story_path: Path, sira: int,
                  *extra: str) -> str:
    """Runnable, plugin-anchored command for a refusal remedy (E-451).

    The refusal prose used to say bare "use --force" / "Pick a free --sira"
    with no script path, story, number or project root, so a caller in another
    cwd had to reconstruct the command. Anchor the generator's own absolute
    path and name the diagnosed story, number and root so the printed command
    replaces this exact file (or creates the next free one) where it was
    printed.
    """
    return " ".join([
        "python3", shlex.quote(str(Path(__file__).resolve())),
        "--story", shlex.quote(str(Path(story_path).resolve())),
        "--sira", shlex.quote(str(sira)),
        *[shlex.quote(str(part)) for part in extra],
        "--project-root", shlex.quote(str(Path(project_root).resolve())),
    ])


def _missing_story_command(project_root: Path, raw_argv: list[str]) -> str:
    """Anchored completion of a refusal that omitted --story (E-502).

    The QR and S generators used to answer a missing --story with argparse's
    bare usage error ("--story is required unless --status is given" /
    "the following arguments are required: --story") and no script path, no
    diagnosed project root, or fillable placeholder. Rebuild the caller's own
    flags with a <story path> placeholder anchored at this script and the
    resolved --project-root.
    """
    parts = ["--story", "<story path>"]
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if token == "--project-root":
            index += 2
            continue
        if token.startswith("--project-root="):
            index += 1
            continue
        if token == "--story":
            index += 2
            continue
        if token.startswith("--story="):
            index += 1
            continue
        parts.append(token)
        index += 1
    root_text = str(Path(project_root).resolve())
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


def claimed_record_reason(project_root: Path, out: Path) -> str:
    """The write gate's duplicate reason for `out`, or '' when the id is free.

    Delegated rather than restated: `modules.guard._check_duplicate_record_ids`
    owns the canonical identity and the four scan roots (including the legacy
    `docs/development` QR home this file's own glob never saw).
    """
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    from modules.guard import _check_duplicate_record_ids
    rel = out.relative_to(project_root).as_posix()
    unique, reason = _check_duplicate_record_ids(str(project_root), rel)
    return "" if unique else reason


def find_next_sira(project_root: Path) -> int:
    """Find the next QR number in the space the write gate scans.

    Counting only `docs/quality` skipped the legacy `docs/development` QR home
    the gate refuses as a duplicate, so auto-numbering proposed the refused id
    on every run. The gate's own allocator sees both.
    """
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    from modules.guard import next_record_number
    return next_record_number(str(project_root), "QR")


def _mirror_heartbeat(project_root: Path, run_key: str, value: str,
                      to: str = "", note: str = "", sender: str = "") -> None:
    """Chain heartbeat for the created record, plus the downstream hand-off.

    Producer-side relay (2026-09-23 fix): this script IS the close-out point
    when a session creates the record through the guard-approved script path,
    so waiting for the skill text to also mirror `--to` left the baton
    unposted (the code-review signal that was forgotten one turn later).
    Mirror dedup makes the double-post safe: whichever side posts first, the
    second sees the identical `<run_key>:` baton waiting and skips."""
    if os.environ.get("METODOLOJI_NO_BLACKBOARD", "").strip() == "1":
        return
    try:
        engine = str(Path(__file__).resolve().parent.parent / "hooks" / "engine")
        if engine not in sys.path:
            sys.path.insert(0, engine)
        from modules import mirror as mir
        mir.mirror(str(project_root), run_key, value,
                   to=to or None, note=note, sender=sender or None)
    except Exception as exc:
        print(f"blackboard mirror skipped ({exc})", file=sys.stderr)


def qr_status_rows(paths: list[str]):
    """``(path, kind, value)`` per QR record, read by the engine owner.

    The verdict reader and its vocabulary live in
    `hooks/engine/modules/story_quality.py` (`_qr_status` + `qr_verdict_kind`);
    this CLI only formats them for a shell caller, so the audit cannot grow a
    second spelling list that disagrees (E-278: the audit read 12 lowercase
    `approved` records as "status unknown").
    """
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    from modules import story_quality
    for raw in paths:
        try:
            text = Path(raw).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            yield raw, "unknown", ""
            continue
        value = story_quality._qr_status(text)
        yield raw, story_quality.qr_verdict_kind(value), value


_USAGE_VALUE_FLAGS = ("--story", "--sira", "--project-root", "--status")
_USAGE_BOOL_FLAGS = ("--force", "--no-blackboard")
_USAGE_PATH_FLAGS = ("--story", "--status")
_USAGE_PLACEHOLDERS = {
    "--story": "<story path>",
    "--sira": "<number>",
    "--project-root": "<project-root>",
    "--status": "<path-or-dash>",
}


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-529).

    argparse printed a bare `usage: create-qr-record.py` block plus
    expected-one-argument, invalid-int or unrecognized-argument errors with no
    script path and no fillable invocation, so a caller in another cwd rebuilt
    every flag. Keep supplied flags in order, resolve supplied path values,
    replace missing, blank or invalid values with quoted placeholders, add a
    story placeholder when neither --story nor --status is present, resolve
    --project-root (or emit a placeholder), anchor at this script's absolute
    path and drop the bare usage block.
    """
    value_flags = set(_USAGE_VALUE_FLAGS)
    bool_flags = set(_USAGE_BOOL_FLAGS)
    parts: list[str] = []
    story_seen = False
    status_seen = False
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
        if flag == "--story":
            story_seen = True
        if flag == "--status":
            status_seen = True
        if value is None or not value.strip():
            rendered = _USAGE_PLACEHOLDERS[flag]
        elif flag == "--sira":
            try:
                int(value)
            except ValueError:
                rendered = _USAGE_PLACEHOLDERS[flag]
            else:
                rendered = value
        elif flag in _USAGE_PATH_FLAGS and value != "-":
            rendered = str(Path(value).resolve())
        else:
            rendered = value
        parts += [flag, rendered]
    if not story_seen and not status_seen:
        parts = ["--story", _USAGE_PLACEHOLDERS["--story"], *parts]
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-529)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def main():
    raw_argv = list(sys.argv[1:])
    _AnchoredParser._raw_argv = raw_argv
    parser = _AnchoredParser(description="Create QR record from story DoD")
    parser.add_argument("--story", help="Path to native story file")
    parser.add_argument("--sira", type=int, default=0, help="QR number (auto if 0)")
    parser.add_argument("--project-root", default=".", help="Project root directory")
    parser.add_argument("--force", action="store_true",
                        help="replace this exact QR file (never a second file for the id)")
    parser.add_argument("--no-blackboard", action="store_true",
                        help="skip the blackboard heartbeat (record is still created)")
    parser.add_argument("--status", metavar="PATH_OR_DASH",
                        help="print 'PATH<TAB>KIND<TAB>VALUE' for a QR record (or "
                             "for each path read from stdin with '-'); KIND is "
                             "approved / rejected / pending / unknown, the engine "
                             "owner's single verdict vocabulary")
    args = parser.parse_args(raw_argv)

    if args.status is not None:
        if args.status == "-":
            # Batch mode: the audit pays ONE interpreter start for the corpus,
            # and stdin keeps a path with a space one path.
            paths = [line.strip() for line in sys.stdin if line.strip()]
        else:
            paths = [args.status]
        for raw, kind, value in qr_status_rows(paths):
            print(f"{raw}\t{kind}\t{value}")
        return

    _proj = os.environ.get("OPENHANDS_PROJECT_DIR") or args.project_root
    project_root = Path(_proj).resolve()
    if not args.story:
        command = _missing_story_command(project_root, sys.argv[1:])
        print(f"❌ --story is required — run `{command}`", file=sys.stderr)
        sys.exit(2)
    story_path = Path(args.story).resolve()

    if not story_path.exists():
        print(f"❌ Story file not found: {story_path}", file=sys.stderr)
        sys.exit(1)

    # Read and parse story — a non-UTF-8 file is an honest refusal, never a
    # traceback (E-016: the E-009 decode seam on the record tooling).
    try:
        content = story_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(f"❌ Story file is not valid UTF-8: {story_path}", file=sys.stderr)
        sys.exit(1)
    meta = extract_story_metadata(content)
    dod_items = extract_dod_items(content)

    if not dod_items:
        print("⚠️  No DoD items found in story file", file=sys.stderr)
        sys.exit(1)

    # Determine sira number
    quality_dir = project_root / "docs" / "quality"
    quality_dir.mkdir(parents=True, exist_ok=True)

    if args.sira > 0:
        sira = args.sira
    else:
        sira = find_next_sira(project_root)

    target = quality_dir / f"QR-{sira:03d}.md"
    if target.exists() and not args.force:
        command = _self_command(project_root, story_path, sira, "--force")
        print(f"❌ {target} already exists; a QR is evidence, so it is not "
              f"replaced silently — replace this exact file with "
              f"`{command}`", file=sys.stderr)
        sys.exit(2)
    if not target.exists():
        claimed = claimed_record_reason(project_root, target)
        if claimed:
            free = find_next_sira(project_root)
            command = _self_command(project_root, story_path, free)
            print(f"❌ {claimed} Pick a free --sira — create {free} with "
                  f"`{command}`", file=sys.stderr)
            sys.exit(2)

    # Create QR record
    qr_path = create_qr_record(meta, dod_items, sira, project_root)

    # Update story file QR section
    update_story_qr_section(story_path, qr_path, dod_items, project_root)

    # Correct any record that predicted a different QR name (the methodology
    # record is written before this file exists, so its path is a prediction).
    retargeted = retarget_qr_references(story_path, qr_path, project_root)

    passed = sum(1 for d in dod_items if d["status"] == "passed")
    total = len(dod_items)

    failed = sum(1 for d in dod_items if d["status"] == "failed")
    print(f"✅ QR record created: {qr_path}")
    print(f"   Story: {meta.get('title', '—')}")
    print(f"   DoD items: {total}")
    print(f"   Passed: {passed}")
    # An unchecked box is PENDING work, not a failure — same rule the record
    # itself follows; the old `total - passed` summary read unreviewed items
    # as failures.
    print(f"   Failed: {failed}")
    print(f"   Pending: {total - passed - failed}")
    if retargeted:
        print(f"   Retargeted QR path in: {', '.join(retargeted)}")
    if not args.no_blackboard:
        # The baton claims readiness — post it only when every DoD item
        # passed (the mirror dedup keeps a skill-side close-out safe either
        # way: whichever side posts first, the other sees the identical
        # `<run_key>:` baton waiting and skips).
        if total and passed == total:
            _mirror_heartbeat(project_root, f"QR-{sira:03d}",
                              to="production-readiness",
                              sender="quality-record",
                              note=(f"QR-{sira:03d} ready for the production "
                                    f"readiness check."),
                              value=f"QR record created — {meta.get('title', '—')} "
                                    f"({passed}/{total} DoD passed)")
        else:
            _mirror_heartbeat(project_root, f"QR-{sira:03d}",
                              value=f"QR record created — {meta.get('title', '—')} "
                                    f"({passed}/{total} DoD passed, pending review)")


if __name__ == "__main__":
    main()
