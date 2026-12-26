#!/usr/bin/env python3
"""Create methodology story record (S-XXX.md) from native story file.

This script implements bridge #1 from the bridge document.
It reads a native story file and creates a methodology record.

Usage:
    python3 scripts/create-methodology-record.py --story <story-file> [--sira <number>] [--force]

The script:
1. Reads the native story file
2. Extracts metadata (title, epic, AC, experiment refs)
3. Creates docs/development/stories/S-<sira>.md from template
4. Updates story file with methodology reference comment

A story record is evidence, so the write is guarded: an existing S file is
never replaced silently (--force replaces exactly that path), and an id that
another file already claims — a title-slug sibling or a differently padded
spelling — is refused. The claim rule is the write gate's (modules.guard), not
a local filename match; this script writes the file itself, so the guard sees
the process, never the target.
"""

import argparse
import os
import re
import shlex
import sys
from pathlib import Path

# The tier rule is the ENGINE's (`story_rigor_tier`), not a second copy: the
# generator writes the value into the S record the gate later reads, so a local
# regex that drifted (one digit matched `12` as Tier 1) would declare a fast
# path the gate never granted (E-125).
_ENGINE_DIR = Path(__file__).resolve().parent.parent / "hooks" / "engine"
sys.path.insert(0, str(_ENGINE_DIR))
from modules.config import story_rigor_tier  # noqa: E402
from modules.story_records import _parse_experiment_refs  # noqa: E402


# Markdown decoration the story templates wrap around field values: a story
# writes `- **Epic:** epic-1`, so a naive `Epic:\s*(.+)` captures `** epic-1`.
_FIELD_DECOR_RE = re.compile(r"[*_`]+")

# A DoD bullet appears in TWO canonical forms, and both must count:
#   checkbox (dev-story style)  `- [ ] DoD-001: …` / `- [x] DoD-001: …`
#   token    (record template)  `- [DoD-001] …`
# The engine's shared parser (hooks/engine/modules/utils.py:scan_dod_items,
# used by guard AND audit alike) recognises both. A generator that only knew
# the checkbox form reported "0 DoD items" for every story written from the
# shipped story template — because that template itself uses the token form.
_DOD_ID_RE = re.compile(r"[\[(]?DoD-(\d+)[\])]?")
# Tolerant of leading whitespace so the helpers stay correct for any caller
# (the section parsers hand them top-level lines, but a stray indented line
# must not leak the box into the description).
_CHECKBOX_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s*")


def _clean_field(value: str) -> str:
    """Field value without the markdown decoration a story line may carry."""
    v = re.sub(r"^[-*]\s+", "", (value or "").strip())
    return _FIELD_DECOR_RE.sub("", v).strip()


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


def _parse_dod_items(section: str) -> list[dict]:
    """DoD items in a story's Definition of Done section (both bullet forms)."""
    items: list[dict] = []
    current: dict | None = None
    for raw in section.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        indented = line[:1].isspace()
        start = None if indented else _dod_item_start(line)
        if start:
            if current:
                items.append(current)
            dod_id, checked = start
            verify = re.search(r"Verify:\s*(.+)", line)
            current = {
                "id": dod_id,
                "checked": checked,
                "description": _dod_description(line),
                "ac_refs": [f"AC-{n}" for n in re.findall(r"AC-(\d+)", line)],
                "verify": verify.group(1).strip() if verify else "",
                "evidence": "",
            }
            continue
        if current and indented:
            stripped = line.strip()
            for field, key in (("Verify:", "verify"), ("Evidence:", "evidence")):
                if field in stripped:
                    current[key] = stripped.split(field, 1)[1].strip()
                    break
    if current:
        items.append(current)
    return items


def _ac_field(block: str, pattern: str) -> str:
    """First capture of *pattern* inside an AC block, or ""."""
    m = re.search(pattern, block)
    return m.group(1).strip() if m else ""


def extract_story_metadata(content: str) -> dict:
    """Extract metadata from a native story file."""
    meta = {
        "title": "",
        "epic": "",
        "status": "",
        "sprint": "",
        "rigor_tier": "",
        "acceptance_criteria": [],
        "experiment_refs": [],
        "tasks": [],
        "dod": [],
    }

    # Title — the three shipped title forms: `# Story: S-XXX — Title` (the
    # story template), `# Story 1.1: Title` (legacy prose), and
    # `# Methodology Record: S-NNN` (this generator's own output). The old
    # pattern matched ONLY the legacy prose form, so a story written from the
    # shipped template produced an S record with an empty `Story Title`.
    colon_title = re.search(
        r"^#\s+Story\s*:\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:[—–-]\s*(.+))?$",
        content, re.MULTILINE | re.IGNORECASE,
    )
    legacy_title = re.search(
        r"^#\s+Story\s+[A-Za-z0-9][A-Za-z0-9._-]*\s*:\s*(.+)$",
        content, re.MULTILINE | re.IGNORECASE,
    )
    if colon_title and colon_title.group(1):
        meta["title"] = _clean_field(colon_title.group(1))
    elif legacy_title:
        meta["title"] = _clean_field(legacy_title.group(1))

    # Status — line-start anchored (with optional list bullet / bold), so an
    # indented YAML `status: APPROVED` under experiment_refs never matches.
    # Vocabulary is the engine's (hooks/engine/modules/guard.py), not the
    # older list in the bridge document.
    status_match = re.search(
        r"^(?:[-*]\s+)?\*{0,2}Status\*{0,2}\s*:\s*\*{0,2}\s*(.+)$",
        content, re.MULTILINE | re.IGNORECASE,
    )
    if status_match:
        meta["status"] = _clean_field(status_match.group(1))

    # Epic / Sprint
    epic_match = re.search(r"Epic:\s*(.+)$", content, re.MULTILINE)
    if epic_match:
        meta["epic"] = _clean_field(epic_match.group(1))
    sprint_match = re.search(r"Sprint:\s*(.+)$", content, re.MULTILINE)
    if sprint_match:
        meta["sprint"] = _clean_field(sprint_match.group(1))

    # Rigor tier: the engine's own reader (`story_rigor_tier`), not a second
    # regex — the S record's `| Rigor Tier |` row is what the gate reads back,
    # and a copy that matched one digit read `12` as Tier 1 (E-125).
    meta["rigor_tier"] = str(story_rigor_tier(content))

    # Acceptance Criteria — one block per AC, so each AC keeps its OWN
    # metadata. The engine parses the same five fields, from the same shapes
    # (hooks/engine/modules/guard.py:_parse_ac_metadata); a record whose
    # Type/Measured/Verify columns stayed empty could not show that an AC is
    # verifiable at all.
    ac_match = re.search(
        r"##\s+Acceptance\s+Criteria\s*\n(.*?)(?=\n#{1,6}\s|\Z)",
        content,
        re.DOTALL | re.IGNORECASE,
    )
    if ac_match:
        for block in re.split(r"(?=\[AC-\d+\])", ac_match.group(1)):
            id_match = re.search(r"\[AC-(\d+)\]", block)
            if not id_match:
                continue
            meta["acceptance_criteria"].append({
                "id": f"AC-{id_match.group(1)}",
                "experiment": _ac_field(block, r"Experiment:\s*(E-\d+|STRUCT-\d{3}|\u2014|-)"),
                "type": _ac_field(block, r"Type:\s*([A-Za-z-]+)"),
                "measured": _ac_field(block, r"Measured:\s*(true|false)"),
                "verify": _ac_field(block, r"Verify:\s*(.+)"),
                "status": "pending",
                "is_hypothesis": bool(re.search(r"\[HYPOTHESIS\]", block)),
            })

    # Experiment refs through the engine's parser: it reads both the `---`
    # frontmatter and the HTML-comment frontmatter the story template writes.
    meta["experiment_refs"] = _parse_experiment_refs(content)

    # Technical Tasks — the line verbatim (indentation + checkbox state kept),
    # so the record reproduces the task tree instead of flattening subtasks and
    # double-prefixing them with a second bullet.
    task_section = re.search(
        r"##\s+Technical\s+Tasks\s*\n(.*?)(?=\n#{1,6}\s|\Z)",
        content,
        re.DOTALL | re.IGNORECASE,
    )
    if task_section:
        for line in task_section.group(1).splitlines():
            if line.strip().startswith(("- [ ]", "- [x]", "- [X]")):
                meta["tasks"].append(line.rstrip())

    # DoD — items with their identifiers, notes and checkbox state (both forms).
    dod_section = re.search(
        r"##\s+Definition\s+of\s+Done\s*\n(.*?)(?=\n#{1,6}\s|\Z)",
        content,
        re.DOTALL | re.IGNORECASE,
    )
    if dod_section:
        meta["dod"] = _parse_dod_items(dod_section.group(1))

    return meta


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
    owns the canonical identity and the scan roots, so the generator cannot
    admit the fork that the write gate refuses.
    """
    from modules.guard import _check_duplicate_record_ids
    rel = out.relative_to(project_root).as_posix()
    unique, reason = _check_duplicate_record_ids(str(project_root), rel)
    return "" if unique else reason


def create_methodology_record(meta: dict, sira: int, project_root: Path) -> Path:
    """Create S-<sira>.md methodology record from template."""
    # Canonical story template lives in stories/ (see templates/_template_S.md
    # header); fall back to the legacy docs/development/_template_S.md copy.
    template_path = project_root / "docs" / "development" / "stories" / "_template_S.md"
    legacy_path = project_root / "docs" / "development" / "_template_S.md"
    if not template_path.exists():
        template_path = legacy_path
    output_path = project_root / "docs" / "development" / "stories" / f"S-{sira:03d}.md"

    # Ensure output directory exists
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        template = template_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # A missing template (fresh tree) or an unreadable one degrades to the
        # minimal shape; the record is still written rather than crashing on a
        # non-UTF-8 file (E-016).
        template = "# Methodology Record: S-{{sira}}\n\n| Field | Value |\n|------|-------|\n| Date | {{tarih}} |\n| Status | {{durum}} |\n"

    # Build AC table — the metadata columns come from the story, so the record
    # shows how each AC is verified, not merely that an AC exists.
    ac_table = ""
    for ac in meta["acceptance_criteria"]:
        ac_status = "⏳ pending" + (" [HYPOTHESIS]" if ac.get("is_hypothesis") else "")
        ac_table += (
            f"| {ac['id']} | {ac_status} | {ac.get('experiment') or '—'} "
            f"| {ac.get('type') or '—'} | {ac.get('measured') or '—'} "
            f"| {ac.get('verify') or '—'} |\n"
        )
    ac_ids_str = ", ".join(ac["id"] for ac in meta["acceptance_criteria"]) or "—"

    # Build experiment refs string. Frontmatter is one place a story declares
    # its experiments; its AC section is another. When the frontmatter list is
    # empty the ACs' `Experiment:` fields are the same claim, so the record
    # must not print `—` while its own AC table cites E records (observed
    # session: "Experiment Refs: 0" next to ACs naming E-079).
    refs = list(meta["experiment_refs"])
    if not refs:
        seen = set()
        for ac in meta["acceptance_criteria"]:
            rid = (ac.get("experiment") or "").strip()
            if re.fullmatch(r"E-\d+|STRUCT-\d{3}", rid) and rid not in seen:
                seen.add(rid)
                refs.append({"id": rid, "status": "cited by AC"})
    exp_refs_str = ", ".join(
        f"{r.get('id', '?')} ({r.get('status', '?')})"
        for r in refs
    ) or "—"

    # Build task list (verbatim bullet lines; already bullets)
    task_list = "\n".join(meta["tasks"]) or "- —"

    # Build DoD table — one row per item the STORY declares, including items
    # written in the record-template token form the old parser never saw.
    dod_table = ""
    for dod in meta["dod"]:
        label = dod["id"]
        if dod.get("description"):
            label += f" — {dod['description']}"
        dod_table += (
            f"| {label} | {'✅ passed' if dod['checked'] else '⏳ pending'} "
            f"| {dod.get('evidence') or '—'} | — |\n"
        )
    dod_passed = sum(1 for d in meta["dod"] if d["checked"])
    # A checkbox records done or not-done; it never records a FAILURE. Counting
    # the unchecked items as failed made every unstarted record claim
    # "Failed: N" — a plan reading as a verdict against itself.
    dod_failed = sum(1 for d in meta["dod"] if d.get("status") == "failed")

    # Sprint reference: the SP record the story names, plus the status file the
    # bridge §2.3 field points at.
    sprint_ref = f"{meta['sprint']} — sprint-status.yaml" if meta.get("sprint") else "sprint-status.yaml"

    # QR reference: the name the QR generator will actually pick. The record
    # used to embed `QR-<story number>.md`, which only coincides with the real
    # file while story and QR numbering stay in lockstep — once they diverge the
    # record points at a QR file that is never created (native S-056 → S-057,
    # real QR-014, embedded QR-057).
    qr_rel = next_qr_rel(project_root)

    # Substitute in template
    from datetime import date
    today = date.today().isoformat()

    record = f"""# Methodology Record: S-{sira:03d}

| Field | Value |
|------|-------|
| Date | {today} |
| Status | {meta.get('status') or 'backlog'} |
| Rigor Tier | {meta.get('rigor_tier') or '3'} |
| Story Title | {meta.get('title') or '—'} |
| Epic | {meta.get('epic') or '—'} |
| Acceptance Criteria | {ac_ids_str} |
| Experiment Refs | {exp_refs_str} |
| File List | — (filled after implementation) |
| Sprint Ref | {sprint_ref} |
| Native Story | {meta.get('native_story_path') or '—'} |

## Acceptance Criteria Details

| AC | Status | Experiment | Type | Measured | Verify |
|----|-------|------------|------|----------|--------|
{ac_table}
## Technical Tasks

{task_list}

## Definition of Done

| DoD Item | Status | Evidence | Date |
|----------|-------|-------|-------|
{dod_table}
## Dev Agent Record

### Debug Log
- —

### Completion Notes
- —

### File List
- —

### Change Log
- —

## Quality Record (QR)

| DoD Item | Status | Evidence | Date |
|----------|-------|-------|-------|
{dod_table}
### QR Summary
- **Total DoD Items**: {len(meta['dod'])}
- **Passed**: {dod_passed}
- **Failed**: {dod_failed}
- **Pending**: {len(meta['dod']) - dod_passed - dod_failed}
- **QR Record Path**: {qr_rel}
"""

    output_path.write_text(record, encoding="utf-8")
    return output_path


def update_story_with_reference(story_path: Path, methodology_path: Path, project_root: Path):
    """Add methodology reference comment to story file."""
    if not story_path.exists():
        return

    content = story_path.read_text(encoding="utf-8")
    # posix: the pointer goes into a document. A Windows path rendered as
    # `docs\development\stories\S-001.md` (a) is not the form bridge §2.3
    # specifies and (b) never matches the same pointer written the normal way,
    # so every regeneration appended a duplicate comment.
    rel_methodology = methodology_path.relative_to(project_root).as_posix()

    # Check if reference already exists
    if str(rel_methodology) in content:
        return

    # Add reference after frontmatter or at top
    ref_comment = f"\n<!-- Methodology record: {rel_methodology} -->\n"

    # Find insertion point (after frontmatter --- block)
    fm_end = re.search(r"^---\s*\n.*?\n---", content, re.DOTALL | re.MULTILINE)
    if fm_end:
        insert_pos = fm_end.end()
        content = content[:insert_pos] + ref_comment + content[insert_pos:]
    else:
        content = ref_comment + content

    story_path.write_text(content, encoding="utf-8")


def next_qr_rel(project_root: Path) -> str:
    """`docs/quality/QR-<next>.md` — the file `create-qr-record.py` will write.

    Both generators number their records independently, so the QR a story record
    predicts must be computed from the QR id space, never from the story number
    — and that space is the one the write gate scans, not just `docs/quality`:
    a legacy `docs/development/QR-001.md` would otherwise be predicted here and
    then refused by the gate. `sync-story-qr.py` re-resolves and repairs the
    path if anything creates a QR record in between.
    """
    from modules.guard import next_record_number
    return f"docs/quality/QR-{next_record_number(str(project_root), 'QR'):03d}.md"


def find_next_sira(project_root: Path) -> int:
    """Find the next S number in the space the write gate scans.

    Counting only the stories directory skipped the legacy/other S homes the
    gate refuses (a same-id file under `docs/development`), so auto-numbering
    proposed the refused id on every run.
    """
    from modules.guard import next_record_number
    return next_record_number(str(project_root), "S")


def _mirror_heartbeat(project_root: Path, run_key: str, value: str,
                      to: str = "", note: str = "", sender: str = "") -> None:
    """Chain heartbeat for the created record, plus the downstream hand-off.

    Producer-side relay (2026-09-23 fix): this script IS the close-out point
    when a session creates the story through the guard-approved script path,
    so waiting for the skill text to also mirror `--to` left the baton
    unposted. Mirror dedup makes the double-post safe: whichever side posts
    first, the second sees the identical `<run_key>:` baton waiting and skips."""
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


_USAGE_VALUE_FLAGS = ("--story", "--sira", "--project-root")
_USAGE_BOOL_FLAGS = ("--force", "--no-blackboard")
_USAGE_PATH_FLAGS = ("--story",)
_USAGE_PLACEHOLDERS = {
    "--story": "<story path>",
    "--sira": "<number>",
    "--project-root": "<project-root>",
}


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-529).

    argparse printed a bare `usage: create-methodology-record.py` block plus
    expected-one-argument, invalid-int or unrecognized-argument errors with no
    script path and no fillable invocation, so a caller in another cwd rebuilt
    every flag. Keep supplied flags in order, resolve supplied path values,
    replace missing, blank or invalid values with quoted placeholders, add a
    story placeholder when --story is not supplied, resolve --project-root
    (or emit a placeholder), anchor at this script's absolute path and drop
    the bare usage block.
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
    parser = _AnchoredParser(description="Create methodology story record")
    parser.add_argument("--story", help="Path to native story file")
    parser.add_argument("--sira", type=int, default=0, help="Record number (auto if 0)")
    parser.add_argument("--project-root", default=".", help="Project root directory")
    parser.add_argument("--force", action="store_true",
                        help="replace this exact S file (never a second file for the id)")
    parser.add_argument("--no-blackboard", action="store_true",
                        help="skip the blackboard heartbeat (record is still created)")
    args = parser.parse_args(raw_argv)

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
    meta["native_story_path"] = story_path.relative_to(project_root).as_posix()

    # Determine sira number
    stories_dir = project_root / "docs" / "development" / "stories"
    stories_dir.mkdir(parents=True, exist_ok=True)

    if args.sira > 0:
        sira = args.sira
    else:
        sira = find_next_sira(project_root)

    target = stories_dir / f"S-{sira:03d}.md"
    if target.exists() and not args.force:
        command = _self_command(project_root, story_path, sira, "--force")
        print(f"❌ {target} already exists; a story record is evidence, so it "
              f"is not replaced silently — replace this exact file with "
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

    # Create methodology record
    output_path = create_methodology_record(meta, sira, project_root)

    # Update story file with reference
    update_story_with_reference(story_path, output_path, project_root)

    print(f"✅ Methodology record created: {output_path}")
    print(f"   Story: {meta.get('title', '—')}")
    print(f"   AC count: {len(meta['acceptance_criteria'])}")
    print(f"   Experiment refs: {len(meta['experiment_refs'])}")
    print(f"   Tasks: {len(meta['tasks'])}")
    print(f"   DoD items: {len(meta['dod'])}")
    if not args.no_blackboard:
        _mirror_heartbeat(project_root, f"S-{sira:03d}",
                          to="dev-story",
                          sender="create-story",
                          note=(f"story record S-{sira:03d} ready-for-dev — open it "
                                f"with dev-story."),
                          value=f"story record created — {meta.get('title', '—')}")


if __name__ == "__main__":
    main()
