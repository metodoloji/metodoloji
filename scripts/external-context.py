#!/usr/bin/env python3
"""Scaffold, validate, migrate and audit external-technology context entries.

`/metodoloji:add` leaves the analysis to the agent — it fetches pages, reads
repositories and extracts supplied documents with the harness's own tools.
This tool owns the deterministic half:

    prepare        create docs/research/external/<slug>/context.md from the template
    finalize       validate a completed entry, record the review and rebuild the index
    check          audit every registered entry, the schema and the generated index
    refresh        start a revalidation without losing the last reviewed analysis
    discard        archive an abandoned entry under .archive/ (never deletes)
    list           list entries with status and computed freshness
    rebuild-index  regenerate the README index from the entries themselves
    migrate        upgrade schema-1 entries to the current schema

Stdlib only, offline. It never fetches a URL and never parses a PDF; the agent
records what it actually inspected, and `finalize` refuses placeholders.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import shlex
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_COMMON_NAME = "external_context_common"
# A stale cached copy from another tree must not shadow this script's sibling
# module: the bench loads the same CLIs from seeded copies of the tree.
_cached_common = sys.modules.get(_COMMON_NAME)
if _cached_common is not None:
    _cached_file = getattr(_cached_common, "__file__", "")
    try:
        same = Path(_cached_file).resolve() == (
            _SCRIPT_DIR / f"{_COMMON_NAME}.py").resolve()
    except (OSError, TypeError):
        same = False
    if not same:
        del sys.modules[_COMMON_NAME]
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from external_context_common import (  # noqa: E402
    ARCHIVE_DIR,
    DEFAULT_REVALIDATE_DAYS,
    INTEGRATION_BULLETS,
    PLUGIN_README_REL,
    PLUGIN_TEMPLATE_REL,
    PROJECT_README_REL,
    PROJECT_TEMPLATE_REL,
    REGISTRY_REL,
    REQUIRED_FIELDS,
    REQUIRED_SECTIONS,
    SCHEMA_VERSION,
    STATUSES,
    ContextError,
    atomic_write_bytes,
    atomic_write_text,
    cell,
    classify_source,
    derive_name,
    field as _field,
    fold,
    freshness,
    future_date,
    heading_name,
    inside,
    link_text,
    parse_date,
    parse_fields,
    parse_sections,
    read_text,
    registry_lock,
    registry_root,
    rel as _rel,
    require_inside,
    require_inside_target,
    resolve_today,
    slugify,
    source_key,
    source_rows,
    table_cells,
    utc_stamp,
)

REVIEWER_PENDING = {"", "pending", "<reviewer name or role>"}
_CITATION_RE = re.compile(
    r"(docs/[\w./-]+|E-\d{3,}|STORY-[\w-]+|\bIR-[\w-]+|\bSP-[\w-]+|ADR-[\w-]+)",
    re.IGNORECASE)
_MIN_SECTION_CHARS = {
    "Summary": 40,
    "Maintenance, license, and security": 20,
    "Risks, alternatives, and open questions": 20,
    "Use in this project": 10,
}
BEGIN_MARKER = "<!-- BEGIN GENERATED REGISTRY -->"
END_MARKER = "<!-- END GENERATED REGISTRY -->"
EMPTY_REGISTRY = "No external contexts registered yet."


# --------------------------------------------------------------------------
# Template and metadata helpers
# --------------------------------------------------------------------------

def _skeleton_install_command(project_root: str | Path) -> str:
    """Runnable init command for a missing external-context skeleton (E-462).

    `check` and the template lookup told the operator to `run
    /metodoloji:init` or said only `registry is missing`, naming neither the
    executable half of init nor the diagnosed project root. Anchor the
    skeleton installer at the plugin tree and carry the resolved root so the
    printed command works from any cwd.
    """
    root = Path(project_root).resolve()
    script = (Path(__file__).resolve().parents[1]
              / "hooks" / "scripts" / "skeleton.py")
    return " ".join([
        "python3", shlex.quote(str(script)),
        "--install", "--project-root", shlex.quote(str(root)),
    ])


def _template(root: Path) -> tuple[Path, str]:
    project = root / PROJECT_TEMPLATE_REL
    if project.is_file():
        return project, read_text(project)
    plugin = Path(__file__).resolve().parents[1] / PLUGIN_TEMPLATE_REL
    if plugin.is_file():
        return plugin, read_text(plugin)
    raise ContextError(
        "no external-context template found (expected "
        f"{PROJECT_TEMPLATE_REL} or {PLUGIN_TEMPLATE_REL}); install the record "
        f"skeleton with `{_skeleton_install_command(root)}`")


def _placeholders(template: str) -> set[str]:
    return set(re.findall(r"<[^<>\n]+>", template))


def _set_field(text: str, name: str, value: str) -> str:
    """Replace (or insert) one `- **Name:** value` bullet.

    The replacement is a callable, never a replacement template: a Windows
    path in `value` used to reach `re.sub` as `\\U...` and raise
    `re.PatternError: bad escape \\U` (F-01).
    """
    line = f"- **{name}:** {value}".rstrip()
    pattern = rf"(?m)^-\s*\*\*{re.escape(name)}:\*\*.*$"
    if re.search(pattern, text):
        return re.sub(pattern, lambda _match: line, text, count=1)
    heading = re.search(r"(?m)^#\s+.*$", text)
    if heading:
        insert_at = heading.end()
        return text[:insert_at] + "\n\n" + line + text[insert_at:]
    return line + "\n\n" + text


def _has_placeholder(value: str, placeholders: set[str]) -> str:
    return next((token for token in sorted(placeholders) if token in value), "")


def _revision_rows(text: str) -> list[str]:
    section = parse_sections(text).get("Revision history", "")
    return source_rows(section)


def _append_revision(text: str, day: str, ref: str, reviewer: str,
                     note: str = "reviewed") -> str:
    """Append one revision row unless the same review is already the last row."""
    rows = _revision_rows(text)
    new_row = (f"| {day} | {cell(ref or 'unknown')} | {cell(note)} | "
               f"{cell(reviewer or 'unrecorded')} |")
    if rows:
        last = table_cells(rows[-1])
        if len(last) >= 4 and last[0] == day and last[1] == (ref or "unknown"):
            return text
    if "## Revision history" not in text:
        text = text.rstrip() + (
            "\n\n## Revision history\n\n"
            "| Date | Version/ref | Change | Reviewer |\n"
            "|---|---|---|---|\n" + new_row + "\n")
        return text
    pattern = re.compile(r"(?ms)^##\s+Revision history\s*$(.*?)(?=^##\s+|\Z)")
    match = pattern.search(text)
    if not match:
        return text
    body = match.group(1).rstrip()
    if not body:
        body = "\n\n| Date | Version/ref | Change | Reviewer |\n|---|---|---|---|"
    updated = body + "\n" + new_row + "\n\n"
    return text[:match.start(1)] + updated + text[match.end(1):]


# --------------------------------------------------------------------------
# Entry reading, collisions, validation
# --------------------------------------------------------------------------

def _entries(registry: Path) -> list[dict]:
    """Every live entry, sorted by slug; dot-directories (archives) skipped."""
    found: list[dict] = []
    try:
        folders = sorted(registry.iterdir(), key=lambda path: path.name.casefold())
    except OSError as exc:
        raise ContextError(
            f"registry could not be listed ({type(exc).__name__})") from exc
    for folder in folders:
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        entry = folder / "context.md"
        if not entry.is_file():
            continue
        # The folder itself may be a symlink that escapes the registry; the
        # root guard cannot see that, and `migrate` writes this path.
        entry = require_inside(entry, registry, f"entry {folder.name}")
        text = read_text(entry)
        fields = parse_fields(text)
        found.append({
            "slug": folder.name,
            "entry": entry,
            "text": text,
            "name": heading_name(text, folder.name),
            "status": fields.get("status", "").casefold(),
            "ref": fields.get("analyzed version/ref", ""),
            "analyzed_on": fields.get("analyzed on", ""),
            "revalidate_after": fields.get("revalidate after", ""),
            "last_reviewed": fields.get("last reviewed on", ""),
            "reviewer": fields.get("reviewer", ""),
            "schema": fields.get("schema", ""),
            "aliases": [value.strip() for value in re.split(
                r"[,;]", fields.get("aliases", "")) if value.strip()],
            "superseded_by": fields.get("superseded by", ""),
        })
    return found


def _alias_index(entries: list[dict]) -> dict[str, str]:
    index: dict[str, str] = {}
    for entry in entries:
        for value in [entry["name"], *entry["aliases"]]:
            key = fold(value).strip()
            if key:
                index.setdefault(key, entry["slug"])
    return index


def _pointer_key(value: str) -> str:
    """The registry-facing key of a `Superseded by` target.

    A pointer may name a sibling slug, its display name, one of its aliases,
    or its `.../<slug>/context.md` path; all of them denote the same entry.
    """
    text = (value or "").strip().strip("`").strip().replace("\\", "/")
    match = re.search(r"(?:^|/)([^/]+)/context\.md$", text.rstrip("/"))
    if match:
        text = match.group(1)
    return fold(text).strip()


def _live_index(entries: list[dict]) -> dict[str, str]:
    """Every registered entry by slug, display name and alias."""
    index: dict[str, str] = {}
    for entry in _indexable(entries):
        index[fold(entry["slug"]).strip()] = entry["slug"]
        for value in [entry["name"], *entry["aliases"]]:
            key = fold(value).strip()
            if key:
                index.setdefault(key, entry["slug"])
    return index


def _free_slug(entries: list[dict], slug: str) -> str:
    """A slug no registered entry owns, as slug, name, or alias (E-460)."""
    keys = set(_live_index(entries))
    base = slug or "external-context"
    candidate = base
    suffix = 2
    while fold(candidate).strip() in keys:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _source_owner(entries: list[dict], root: Path, canonical: str) -> str:
    """The slug that already registers this source, or '' (E-460)."""
    wanted = source_key(canonical, root)
    for entry in entries:
        rows = source_rows(parse_sections(entry["text"]).get("Sources inspected", ""))
        for row in rows:
            cells = table_cells(row)
            if len(cells) >= 1 and source_key(cells[0], root) == wanted:
                return entry["slug"]
    return ""


def _prepare_remedy(root: Path, canonical: str, name: str, slug: str) -> str:
    return _self_command(root, "prepare", "--source", canonical,
                         "--name", name, "--slug", slug)


def _collision(root: Path, slug: str, name: str, canonical: str) -> None:
    registry = registry_root(root, create=True)
    entries = _entries(registry)
    aliases = _alias_index(entries)
    # E-460: every collision refusal names the runnable command that clears it
    # — refresh on the owning entry, or prepare with a free slug — because the
    # pre-fix wording said only `update that entry`, `choose --slug`, or
    # `refresh` with no script path and no project root.
    source_owner = _source_owner(entries, root, canonical)
    if source_owner:
        raise ContextError(
            f"this source is already registered under "
            f"{REGISTRY_REL}/{source_owner}/context.md; update it with "
            f"`{_self_command(root, 'refresh', '--slug', source_owner)}` "
            "instead of creating a second entry")
    free = _free_slug(entries, slug)
    prepare_cmd = _prepare_remedy(root, canonical, name, free)
    key = fold(name).strip()
    owner = aliases.get(key)
    if owner and owner != slug:
        raise ContextError(
            f"'{name}' (or one of its aliases) is already registered as "
            f"{REGISTRY_REL}/{owner}/context.md; update that entry with "
            f"`{_self_command(root, 'refresh', '--slug', owner)}` instead of "
            "creating a duplicate, or prepare a distinct entry with "
            f"`{prepare_cmd}`")
    for entry in entries:
        if fold(entry["slug"]) == fold(slug):
            raise ContextError(
                f"slug '{slug}' is already registered as "
                f"{_rel(root, entry['entry'])}; prepare a distinct entry with "
                f"`{prepare_cmd}`")
        if entry["slug"].casefold() == slug.casefold():
            raise ContextError(
                f"slug '{slug}' differs only by case from '{entry['slug']}'; "
                f"prepare a distinct entry with `{prepare_cmd}`")
    # A `Superseded by` pointer may name a slug or a display name/alias. Two
    # spaces share one key, but `_live_index` indexes slugs first, so a slug
    # that spells another entry's name/alias silently steals every pointer to
    # that entry. `prepare` used to accept it because it compared the new slug
    # only with existing slugs.
    owner = aliases.get(fold(slug).strip())
    if owner and owner != slug:
        raise ContextError(
            f"slug '{slug}' is already the display name or an alias of "
            f"{REGISTRY_REL}/{owner}/context.md; prepare a distinct entry with "
            f"`{prepare_cmd}`")


def _entry_report_text(root: Path, text: str,
                       today: date | None = None,
                       slug: str = "") -> list[dict]:
    """Structured findings for one entry's text: error or warning (F-18).

    Validation is separated from the file read so `finalize` can validate a
    candidate before it writes anything. `today` is injectable for the same
    reason the finder accepts `--today`: a date-sensitive warning must not
    depend on the calendar of the machine running the audit.
    """
    findings: list[dict] = []

    def add(severity: str, message: str) -> None:
        findings.append({"severity": severity, "message": message})

    entry_slug = slug or "<slug>"
    _, template = _template(root)
    placeholders = _placeholders(template)
    fields = parse_fields(text)

    def placeholder(label: str, value: str) -> None:
        hit = _has_placeholder(value, placeholders)
        if hit:
            add("error", f"{label} still holds a template placeholder: {hit}")

    if not re.search(r"(?m)^#\s+\S", text):
        add("error", "missing the '# <name> Context' heading")
    for name in REQUIRED_FIELDS:
        value = fields.get(name.casefold(), "")
        if not value:
            add("error", f"missing or empty field: {name}")
            continue
        placeholder(name, value)

    schema = fields.get("schema", "")
    if schema and schema.strip() != str(SCHEMA_VERSION):
        add("error", f"Schema must be {SCHEMA_VERSION}; migrate schema "
                     f"{schema.strip()} entries with "
                     f"`{_self_command(root, 'migrate')}`")
    status = fields.get("status", "").casefold()
    if status and status not in STATUSES:
        add("error", "Status must be one of: " + ", ".join(STATUSES))
    if status == "draft":
        add("error", "Status is 'draft' (entry is still a draft, not registered)")
    if status == "revalidating":
        add("warning", "revalidation is in progress; the last reviewed analysis "
                       "is still readable but is not current evidence")
    if status == "stale":
        add("warning", "entry is explicitly marked stale; revalidate it with "
                       f"`{_self_command(root, 'refresh', '--slug', entry_slug)}`, "
                       "then finalize with "
                       f"`{_self_command(root, 'finalize', '--slug', entry_slug)}`")
    if status == "superseded":
        if not fields.get("superseded by", "").strip():
            add("error", "Status is 'superseded' but 'Superseded by' is empty")
        else:
            add("warning", "entry is superseded and should not be used as "
                           "current evidence")

    analyzed = parse_date(fields.get("analyzed on", ""))
    if fields.get("analyzed on") and analyzed is None:
        add("error", "Analyzed on must be a YYYY-MM-DD date")
    revalidate = parse_date(fields.get("revalidate after", ""))
    if fields.get("revalidate after") and revalidate is None:
        add("error", "Revalidate after must be a YYYY-MM-DD date")
    last_reviewed = parse_date(fields.get("last reviewed on", ""))
    if fields.get("last reviewed on") and last_reviewed is None \
            and fields.get("last reviewed on", "").casefold() != "pending":
        add("error", "Last reviewed on must be a YYYY-MM-DD date or 'pending'")
    if status == "reviewed" and not fields.get("last reviewed on", "").strip():
        add("error", "reviewed entry has no 'Last reviewed on' date")
    if status == "reviewed" and fields.get("last reviewed on", "").casefold() == "pending":
        add("error", "reviewed entry still has 'Last reviewed on: pending'; "
                     "finalize it with "
                     f"`{_self_command(root, 'finalize', '--slug', entry_slug)}`")
    if analyzed and revalidate and revalidate < analyzed:
        add("error", "Revalidate after is earlier than Analyzed on")
    if revalidate and revalidate < (today or date.today()) and status == "reviewed":
        add("warning", "Revalidate after has passed; the entry is stale")
    reviewer = fields.get("reviewer", "").strip()
    if status == "reviewed" and reviewer.casefold() in REVIEWER_PENDING:
        add("error", "reviewed entry has no reviewer; set the 'Reviewer' field")

    sections = parse_sections(text)
    for section in REQUIRED_SECTIONS:
        if section not in sections:
            add("error", f"missing section: ## {section}")
            continue
        if not sections[section]:
            add("error", f"empty section: ## {section}")
            continue
        minimum = _MIN_SECTION_CHARS.get(section)
        if minimum and len(sections[section]) < minimum:
            add("error", f"section is too thin to be evidence: ## {section} "
                         f"({len(sections[section])} < {minimum} characters)")

    integration = sections.get("Integration guidance", "")
    for label in INTEGRATION_BULLETS:
        match = re.search(
            rf"(?m)^-\s*\*\*{re.escape(label)}:\*\*\s*(.*)$", integration)
        if not match:
            add("error", f"Integration guidance is missing the '{label}' bullet")
            continue
        value = match.group(1).strip()
        if not value:
            add("error", f"Integration guidance bullet is empty: {label}")
            continue
        placeholder(label, value)

    risks = sections.get("Risks, alternatives, and open questions", "")
    gaps = re.search(r"(?m)^-\s*\*\*Known gaps:\*\*\s*(.*)$", risks)
    if not gaps:
        add("error", "Risks section is missing the '- **Known gaps:**' bullet")
    elif not gaps.group(1).strip():
        add("error", "the 'Known gaps' bullet is empty; write 'none observed'")

    rows = source_rows(sections.get("Sources inspected", ""))
    if not rows:
        add("error", "Sources inspected has no data row (a header alone is not evidence)")
    seen_sources: set[str] = set()
    for row in rows:
        cells = table_cells(row)
        if len(cells) != 4:
            add("error", f"Sources inspected row has {len(cells)} cells, expected 4")
            continue
        if any(not value for value in cells):
            add("error", "Sources inspected row has an empty cell")
            continue
        placeholder("Sources inspected", row)
        source = cells[0]
        if not (re.match(r"^https?://", source, re.IGNORECASE)
                or "/" in source or "\\" in source
                or re.match(r"^[A-Za-z]:", source)):
            add("error", "Sources inspected row does not name a URL or a path: "
                         f"{source!r}")
        if parse_date(cells[2]) is None:
            add("error", "Sources inspected row has no access date (YYYY-MM-DD): "
                         f"{cells[2]!r}")
        key = source_key(source)
        if key in seen_sources:
            add("warning", f"duplicate source row: {source}")
        seen_sources.add(key)

    revisions = _revision_rows(text)
    if not revisions:
        add("error", "Revision history has no data row")
    else:
        for row in revisions:
            cells = table_cells(row)
            if len(cells) != 4:
                add("error", "Revision history row has the wrong number of cells")
                break
        last = table_cells(revisions[-1])
        if len(last) == 4:
            if parse_date(last[0]) is None:
                add("error", "Revision history row has no YYYY-MM-DD date")
            if fields.get("analyzed version/ref") and last[1] != fields.get(
                    "analyzed version/ref"):
                add("warning", "the last revision row does not name the analyzed ref")
            if not last[3]:
                add("error", "Revision history row has no reviewer")

    use = sections.get("Use in this project", "")
    if use and not _CITATION_RE.search(use):
        add("warning", "Use in this project cites no project record or docs path")

    if any(token in text for token in placeholders):
        remaining = sorted(token for token in placeholders if token in text)
        add("error", f"template placeholders remain: {', '.join(remaining[:3])}")

    seen: set[tuple[str, str]] = set()
    unique: list[dict] = []
    for finding in findings:
        key = (finding["severity"], finding["message"])
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def _entry_report(root: Path, entry: Path,
                  today: date | None = None) -> list[dict]:
    """Read one entry inside the registry and validate its text."""
    findings: list[dict] = []

    def add(severity: str, message: str) -> None:
        findings.append({"severity": severity, "message": message})

    try:
        registry = registry_root(root)
    except ContextError as exc:
        add("error", str(exc))
        return findings
    if not inside(entry, registry):
        add("error", "entry is outside the external-context registry")
        return findings
    try:
        text = read_text(entry)
    except ContextError as exc:
        add("error", str(exc))
        return findings
    return _entry_report_text(root, text, today, slug=entry.parent.name)


def validate(project_root: str | Path, entry: str | Path) -> list[str]:
    """Error messages that keep an entry from being registered (compat shape)."""
    root = Path(project_root).resolve()
    path = Path(entry)
    if not path.is_absolute():
        path = root / path
    try:
        path = path.resolve()
    except OSError:
        return ["entry cannot be resolved"]
    try:
        registry = registry_root(root)
    except ContextError as exc:
        return [str(exc)]
    if not inside(path, registry):
        return ["entry is outside the external-context registry"]
    return [finding["message"] for finding in _entry_report(root, path)
            if finding["severity"] == "error"]


def validate_report(project_root: str | Path, entry: str | Path) -> list[dict]:
    """Every finding, split into errors and warnings."""
    root = Path(project_root).resolve()
    path = Path(entry)
    if not path.is_absolute():
        path = root / path
    return _entry_report(root, path)


def _require_entry(registry: Path, root: Path, slug: str, verb: str) -> Path:
    """The entry path, proven to resolve inside the registry.

    `finalize`, `refresh` and `discard` used to build `registry/<slug>/context.md`
    and write it without checking the folder: a symlinked slug could move the
    write outside the project. The error keeps the old "no entry to <verb>"
    shape for a missing file and adds a distinct refusal for an escaping one.
    """
    entry = registry / slug / "context.md"
    if not entry.is_file():
        raise ContextError(f"no entry to {verb}: {_rel(root, entry)}")
    return require_inside(entry, registry, _rel(root, entry))


# --------------------------------------------------------------------------
# Index generation
# --------------------------------------------------------------------------

def _index_line(entry: dict) -> str:
    name = entry["name"] or entry["slug"]
    ref = entry["ref"] or "unknown"
    day = entry["analyzed_on"] or "unknown"
    return f"- [{link_text(name)}]({entry['slug']}/context.md) — {ref} ({day})"


def _indexable(entries: list[dict]) -> list[dict]:
    # A draft is not registered and must not appear in the index. Legacy
    # entries without a Status field stay listed (their line says unknown), and
    # a superseded entry stays listed so readers can follow the replacement.
    return [entry for entry in entries if entry["status"] != "draft"]


def _generated_block(entries: list[dict]) -> str:
    lines = [_index_line(entry) for entry in _indexable(entries)]
    body = "\n".join(lines) if lines else EMPTY_REGISTRY
    return f"{BEGIN_MARKER}\n{body}\n{END_MARKER}"


def _index_text(root: Path) -> tuple[Path, str, bool]:
    """The index path, its text (seeding from the template if absent), and
    whether it already existed.

    Reading is shared by `_write_index` and `_index_precheck` so a structural
    refusal cannot disagree with the writer about which text counts.
    """
    index = root / PROJECT_README_REL
    if index.is_file():
        return index, read_text(index), True
    seeded = Path(__file__).resolve().parents[1] / PLUGIN_README_REL
    if not seeded.is_file():
        raise ContextError("registry README is missing and no template is available")
    return index, read_text(seeded), False


def _index_anchor_ok(text: str) -> bool:
    return (BEGIN_MARKER in text and END_MARKER in text) \
        or "## Registered contexts" in text


def _index_precheck(root: Path) -> tuple[Path, bytes | None]:
    """Prove the index can be regenerated before any entry is mutated.

    `finalize` and `discard` used to write/move the entry first and rebuild the
    index last, so a malformed README left the entry changed (or archived) while
    the command reported failure. E-092 claims a command either completes and is
    indexed or leaves the entry untouched; this preflight is that claim's other
    half for the deterministic failures.
    """
    index, text, existed = _index_text(root)
    if not _index_anchor_ok(text):
        raise ContextError("registry README has no '## Registered contexts' section")
    return index, (index.read_bytes() if existed else None)


def _restore_index(index: Path, before: bytes | None) -> None:
    """Put the README back exactly as the failed command found it."""
    if before is None:
        with contextlib.suppress(OSError):
            index.unlink()
        return
    with contextlib.suppress(OSError):
        atomic_write_bytes(index, before)


def _restore_text(path: Path, before: bytes | None) -> None:
    """Undo a candidate write; None means nothing was written."""
    if before is not None:
        with contextlib.suppress(OSError):
            atomic_write_bytes(path, before)


def _restore_move(path: Path, source: Path) -> None:
    """Move an archived entry back after a failed index rebuild."""
    with contextlib.suppress(OSError):
        if path.exists() and not source.exists():
            shutil.move(str(path), str(source))


def _entry_bytes(path: Path) -> bytes:
    """The exact bytes a command found, so a rollback restores them verbatim."""
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ContextError(
            f"cannot read {path}: {exc.strerror or exc}") from exc


def _write_index(root: Path, registry: Path) -> tuple[bool, str]:
    """Regenerate the README index from the entries themselves (F-16)."""
    index, text, existed = _index_text(root)
    if not existed:
        atomic_write_text(index, text)
    entries = _entries(registry)
    block = _generated_block(entries)
    if BEGIN_MARKER in text and END_MARKER in text:
        updated = re.sub(
            re.escape(BEGIN_MARKER) + r".*?" + re.escape(END_MARKER),
            lambda _match: block, text, count=1, flags=re.DOTALL)
    else:
        start = text.find("## Registered contexts")
        if start < 0:
            raise ContextError("registry README has no '## Registered contexts' section")
        following = text.find("\n## ", start + 1)
        end = len(text) if following < 0 else following
        section = "## Registered contexts\n\n" + block + "\n\n"
        updated = text[:start] + section + text[end:]
    changed = updated != text
    if changed:
        atomic_write_text(index, updated)
    lines = [line for line in block.splitlines() if line.startswith("- [")]
    return changed, (lines[0] if lines else EMPTY_REGISTRY)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def _self_command(project_root: str | Path, *args: str) -> str:
    """Runnable re-invocation of this tool for a printed remedy (E-458).

    Prepare, finalize, refresh, discard and check used to print bare subcommand
    or option advice (`then run finalize`, `re-run finalize`, `run
    rebuild-index`, `pass --force`) with no script path and no resolved
    project root, so a caller in another cwd could not run them and a
    non-default root or slug was lost. Anchor this script's absolute path and
    the resolved --project-root, and quote every part for spaces.
    """
    root = Path(project_root).resolve()
    return " ".join([
        "python3", shlex.quote(str(Path(__file__).resolve())),
        *[shlex.quote(str(part)) for part in args],
        "--project-root", shlex.quote(str(root)),
    ])

def prepare(project_root: str | Path, source: str, name: str = "",
            slug: str = "", today: str | None = None) -> dict:
    root = Path(project_root).resolve()
    # Validate every input before creating the registry: `prepare` used to
    # mkdir the registry first, so a missing source or an unparseable date left
    # a new `docs/research/external/` directory behind on a command that failed.
    kind, identity, canonical = classify_source(source, root)
    template_path, template = _template(root)
    raw_name = (name or "").strip()
    # A display name is one heading line. A newline used to reach the scaffold
    # and inject a second `- **Status:**` bullet under `# <name> Context`.
    chosen_name = " ".join(raw_name.split()) if raw_name else derive_name(
        canonical, kind, identity).strip()
    if not chosen_name or chosen_name.isdigit():
        raise ContextError(
            "cannot derive a name from the source; supply one with "
            f"`{_self_command(root, 'prepare', '--source', canonical, '--name', '<display name>')}`")
    chosen_slug = slugify(slug or chosen_name)
    if "<Technology or Project>" not in template:
        raise ContextError("the template has no '<Technology or Project>' heading placeholder")
    day_date = resolve_today(today)
    day = day_date.isoformat()
    registry = registry_root(root, create=True)
    text = template.replace("<Technology or Project>", chosen_name, 1)
    text = _set_field(text, "Status", "draft")
    text = _set_field(text, "Analyzed on", day)
    text = _set_field(text, "Revalidate after", future_date(
        DEFAULT_REVALIDATE_DAYS, day_date))
    text = _set_field(text, "Last reviewed on", "pending")
    source_row = (f"| {cell(canonical)} | {kind} | <ref>; {day} | "
                  "<what was inspected> |")
    text, replaced = re.subn(
        r"(?m)^\| <URL or local path> \|.*$", lambda _match: source_row, text, count=1)
    if not replaced:
        raise ContextError("the template has no source-table placeholder row")
    # Collision detection and the write must be one critical section: two
    # concurrent `prepare` calls could both see no collision and one would
    # silently overwrite the other's scaffold.
    with registry_lock(registry):
        _collision(root, chosen_slug, chosen_name, canonical)
        entry = registry / chosen_slug / "context.md"
        # The folder is new, so the E-092 per-entry guard (which needs an
        # existing file) cannot see a pre-existing symlink/junction here. Prove
        # the nearest existing ancestor stays inside before mkdir/write.
        require_inside_target(entry, registry, _rel(root, entry))
        if entry.exists():
            raise ContextError(
                f"entry already exists: {_rel(root, entry)} — update it with "
                f"`{_self_command(root, 'refresh', '--slug', chosen_slug)}` or "
                "create a distinct entry with "
                f"`{_prepare_remedy(root, canonical, chosen_name, _free_slug(entries, chosen_slug))}`")
        atomic_write_text(entry, text)
    return {
        "ok": True, "action": "prepare", "slug": chosen_slug, "name": chosen_name,
        "source": canonical, "source_kind": kind, "date": day,
        "entry": _rel(root, entry), "template": _rel(root, template_path),
        "next": (f"complete the analysis in {_rel(root, entry)}, then run "
                 f"`{_self_command(root, 'finalize', '--slug', chosen_slug)}`"),
    }


def finalize(project_root: str | Path, slug: str, today: str | None = None) -> dict:
    """Register a completed entry; a failed run leaves the file untouched.

    The review date and revision row used to be written before validation, so
    a rejected registration still left review evidence behind. Build a
    candidate, validate it, and write only when there are no errors.
    """
    root = Path(project_root).resolve()
    registry = registry_root(root)
    slug = slugify(slug)
    entry = _require_entry(registry, root, slug, "finalize")
    day_date = resolve_today(today)
    day = day_date.isoformat()
    with registry_lock(registry):
        text = read_text(entry)
        fields = parse_fields(text)
        status = fields.get("status", "").casefold()
        candidate = text
        if status == "reviewed":
            if not fields.get("last reviewed on", "").strip() \
                    or fields.get("last reviewed on", "").casefold() == "pending":
                candidate = _set_field(candidate, "Last reviewed on", day)
            reviewer = fields.get("reviewer", "").strip()
            if reviewer.casefold() in REVIEWER_PENDING:
                reviewer = "unrecorded"
            candidate = _append_revision(
                candidate, day, fields.get("analyzed version/ref", ""), reviewer)
        report = _entry_report_text(root, candidate, day_date, slug=slug)
        errors = [finding["message"] for finding in report
                  if finding["severity"] == "error"]
        warnings = [finding["message"] for finding in report
                    if finding["severity"] == "warning"]
        if status != "reviewed":
            errors.append("Status must be 'reviewed' after the analysis is complete")
        if errors:
            return {"ok": False, "action": "finalize", "entry": _rel(root, entry),
                    "findings": errors, "warnings": warnings,
                    "next": ("fix the findings and re-run "
                             f"`{_self_command(root, 'finalize', '--slug', slug)}`")}
        # The index rebuild is part of the same transaction: a malformed
        # README must fail before the review evidence is written.
        index, index_before = _index_precheck(root)
        entry_before = entry.read_bytes() if candidate != text else None
        try:
            if candidate != text:
                atomic_write_text(entry, candidate)
            changed, line = _write_index(root, registry)
        except BaseException:
            _restore_text(entry, entry_before)
            _restore_index(index, index_before)
            raise
        entries = _entries(registry)
        own = next((item for item in entries if item["slug"] == slug), None)
        return {"ok": True, "action": "finalize", "entry": _rel(root, entry),
                "index": _rel(root, root / PROJECT_README_REL),
                "index_line": line, "updated": changed, "warnings": warnings,
                "entry_line": _index_line(own) if own else line}


def refresh(project_root: str | Path, slug: str, today: str | None = None) -> dict:
    """Start revalidation without destroying or hiding the last reviewed analysis.

    The previous behaviour set `Status: draft`, which made the finder hide an
    entry whose reviewed analysis was still the best evidence available (F-03).
    `revalidating` keeps the analysis, keeps `Analyzed on` and
    `Last reviewed on`, and marks the entry as no longer current.
    """
    root = Path(project_root).resolve()
    registry = registry_root(root)
    slug = slugify(slug)
    entry = _require_entry(registry, root, slug, "refresh")
    day = resolve_today(today).isoformat()
    with registry_lock(registry):
        text = read_text(entry)
        fields = parse_fields(text)
        previous_status = fields.get("status", "")
        if previous_status.casefold() == "draft":
            raise ContextError(
                f"{_rel(root, entry)} is still a draft; complete and finalize "
                "it with "
                f"`{_self_command(root, 'finalize', '--slug', slug)}` instead "
                "of refreshing it")
        if previous_status.casefold() == "superseded":
            replacement = fields.get("superseded by", "").strip()
            where = f" (superseded by {replacement})" if replacement else ""
            owner = (_live_index(_entries(registry)).get(_pointer_key(replacement))
                     if replacement else None)
            action = (f"`{_self_command(root, 'refresh', '--slug', owner)}`"
                      if owner else
                      f"`{_self_command(root, 'check')}`")
            raise ContextError(
                f"{_rel(root, entry)} is superseded{where}; revalidate the "
                f"replacement instead of reviving this entry: {action}")
        if previous_status.casefold() == "revalidating":
            started = fields.get("revalidation started on", "").strip()
            since = f" since {started}" if started else ""
            raise ContextError(
                f"{_rel(root, entry)} is already being revalidated{since}; "
                "finalize it with "
                f"`{_self_command(root, 'finalize', '--slug', slug)}` or "
                "discard it with "
                f"`{_self_command(root, 'discard', '--slug', slug, '--force')}` "
                "instead of restarting the pass")
        text = _set_field(text, "Status", "revalidating")
        text = _set_field(text, "Revalidation started on", day)
        atomic_write_text(entry, text)
    return {"ok": True, "action": "refresh", "slug": slug,
            "entry": _rel(root, entry), "date": day,
            "previous_status": previous_status,
            "last_analyzed_on": fields.get("analyzed on", ""),
            "next": ("re-analyze the source, update the refs/sections, set "
                     "Status: reviewed and Last reviewed on, then run "
                     f"`{_self_command(root, 'finalize', '--slug', slug)}`")}


def discard(project_root: str | Path, slug: str, force: bool = False,
            reason: str = "", today: str | None = None) -> dict:
    """Archive an entry under `<registry>/.archive/` instead of deleting it.

    `--force` is required for any entry that was ever reviewed, not only for one
    that is reviewed right now: `refresh` used to reset the status to draft, so
    a reviewed entry could be archived without force immediately after refresh
    (F-04). The folder is moved, never removed.
    """
    root = Path(project_root).resolve()
    registry = registry_root(root)
    slug = slugify(slug)
    entry_dir = registry / slug
    entry = _require_entry(registry, root, slug, "discard")
    day = resolve_today(today).isoformat()
    with registry_lock(registry):
        text = read_text(entry)
        fields = parse_fields(text)
        status = fields.get("status", "").casefold()
        last_reviewed = fields.get("last reviewed on", "").strip()
        # A superseded entry was reviewed by definition: the replacement is
        # what should be read now, and archiving it would drop the record of
        # what it said without the same safeguard as any other reviewed entry.
        ever_reviewed = (
            status in ("reviewed", "revalidating", "stale", "superseded")
            or bool(parse_date(last_reviewed)))
        if ever_reviewed and not force:
            raise ContextError(
                f"{_rel(root, entry)} was reviewed (status: {status or 'unknown'}); "
                "archive it by re-running "
                f"`{_self_command(root, 'discard', '--slug', slug, '--force')}` "
                "(the folder is kept under .archive/, not deleted)")
        archive_root = registry / ARCHIVE_DIR
        # `.archive` is skipped by the audit (dot-directory), so a linked
        # archive directory would move the entry outside the project without
        # any entry-level guard noticing. Refuse before creating or moving.
        require_inside_target(archive_root, registry, _rel(root, archive_root))
        # As in `finalize`, prove the index can be rebuilt before the move; a
        # failure afterwards must put the entry back, not leave it archived.
        index, index_before = _index_precheck(root)
        archive_root.mkdir(parents=True, exist_ok=True)
        stamp = utc_stamp()
        target = archive_root / f"{stamp}-{slug}"
        suffix = 1
        while target.exists():
            suffix += 1
            target = archive_root / f"{stamp}-{slug}-{suffix}"
        require_inside_target(target, registry, _rel(root, target))
        try:
            shutil.move(str(entry_dir), str(target))
            note = (
                f"# Archived external context: {heading_name(text, slug)}\n\n"
                f"- **Archived on:** {day}\n"
                f"- **Previous status:** {status or 'unknown'}\n"
                f"- **Analyzed on:** {fields.get('analyzed on', 'unknown')}\n"
                f"- **Analyzed version/ref:** "
                f"{fields.get('analyzed version/ref', 'unknown')}\n"
                f"- **Last reviewed on:** {last_reviewed or 'never'}\n"
                f"- **Reason:** {reason or 'not recorded'}\n")
            atomic_write_text(target / "ARCHIVED.md", note)
            changed, _line = _write_index(root, registry)
        except BaseException:
            with contextlib.suppress(OSError):
                (target / "ARCHIVED.md").unlink()
            _restore_move(target, entry_dir)
            _restore_index(index, index_before)
            raise
    return {"ok": True, "action": "discard", "slug": slug,
            "archived": _rel(root, target), "index_updated": changed}


def list_entries(project_root: str | Path, today: str | None = None) -> dict:
    root = Path(project_root).resolve()
    registry = registry_root(root)
    day = resolve_today(today)
    entries = []
    for entry in _entries(registry):
        state = entry["status"] or "unknown"
        entries.append({
            "slug": entry["slug"], "name": entry["name"], "status": state,
            "analyzed_on": entry["analyzed_on"], "analyzed_version_ref":
                entry["ref"] or "unknown",
            "revalidate_after": entry["revalidate_after"] or "",
            "freshness": freshness(state, entry["revalidate_after"], day),
            "reviewer": entry["reviewer"] or "unrecorded",
            "schema": entry["schema"] or "1",
            "path": _rel(root, entry["entry"]),
        })
    return {"ok": True, "action": "list", "entries": entries,
            "count": len(entries)}


def rebuild_index(project_root: str | Path) -> dict:
    root = Path(project_root).resolve()
    registry = registry_root(root)
    with registry_lock(registry):
        changed, line = _write_index(root, registry)
    return {"ok": True, "action": "rebuild-index",
            "index": _rel(root, root / PROJECT_README_REL),
            "updated": changed, "index_line": line}


def migrate(project_root: str | Path, dry_run: bool = False,
            today: str | None = None) -> dict:
    """Upgrade schema-1 entries in place; the only writer of missing fields.

    A migration is one transaction (E-096). Every candidate is built before the
    first write, so a read failure cannot leave the registry half upgraded, and
    a write that fails puts the entries already written back byte for byte.
    Before this, a registry with two legacy entries and a failing second write
    kept the first one migrated while the command raised.
    """
    root = Path(project_root).resolve()
    registry = registry_root(root)
    day_date = resolve_today(today)
    day = day_date.isoformat()
    plan: list[tuple[Path, str, str]] = []
    with registry_lock(registry):
        for entry in _entries(registry):
            text = entry["text"]
            fields = parse_fields(text)
            if fields.get("schema", "").strip() == str(SCHEMA_VERSION):
                continue
            status = fields.get("status", "").casefold()
            analyzed_on = fields.get("analyzed on", "")
            analyzed = parse_date(analyzed_on) or day_date
            text = _set_field(text, "Schema", str(SCHEMA_VERSION))
            if not fields.get("revalidate after", "").strip():
                explicit = parse_date(fields.get("revalidate when", ""))
                text = _set_field(
                    text, "Revalidate after",
                    (explicit or analyzed + timedelta(
                        days=DEFAULT_REVALIDATE_DAYS)).isoformat())
            if status == "reviewed" and not fields.get("last reviewed on", "").strip():
                text = _set_field(text, "Last reviewed on", analyzed_on or day)
            if not fields.get("reviewer", "").strip():
                text = _set_field(text, "Reviewer", "unrecorded (migrated)")
            if "## Revision history" not in text:
                text = _append_revision(
                    text, analyzed_on or day,
                    fields.get("analyzed version/ref", ""),
                    fields.get("reviewer", "") or "unrecorded (migrated)",
                    note="migrated")
            plan.append((entry["entry"], text, _rel(root, entry["entry"])))
        changed = [entry for _path, _text, entry in plan]
        if not dry_run:
            written: list[tuple[Path, bytes]] = []
            try:
                for path, text, _entry in plan:
                    written.append((path, _entry_bytes(path)))
                    atomic_write_text(path, text)
            except BaseException:
                # Reverse order: the newest write is the likeliest partial one.
                for path, before in reversed(written):
                    _restore_text(path, before)
                raise
    return {"ok": True, "action": "migrate", "dry_run": dry_run,
            "changed": changed, "count": len(changed)}


def check(project_root: str | Path, strict: bool = False,
          today: str | None = None) -> dict:
    root = Path(project_root).resolve()
    day = resolve_today(today)
    registry_path = root / REGISTRY_REL
    if not registry_path.exists() and not registry_path.is_symlink():
        return {"ok": False, "action": "check", "registry": "missing",
                "entries": 0, "findings": [], "warnings": [],
                "index_findings": [
                    f"registry is missing: {REGISTRY_REL}; install the record "
                    f"skeleton with `{_skeleton_install_command(root)}`"]}
    try:
        registry = registry_root(root)
    except ContextError as exc:
        return {"ok": False, "action": "check", "registry": "unsafe",
                "entries": 0, "findings": [], "warnings": [],
                "index_findings": [str(exc)]}
    try:
        entries = _entries(registry)
    except ContextError as exc:
        return {"ok": False, "action": "check", "registry": "unreadable",
                "entries": 0, "findings": [], "warnings": [],
                "index_findings": [str(exc)]}

    findings: list[dict] = []
    warnings: list[str] = []
    try:
        folders = sorted(registry.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        folders = []
    for folder in folders:
        if (folder.is_dir() and not folder.name.startswith(".")
                and not (folder / "context.md").is_file()):
            warnings.append(
                f"{_rel(root, folder)}: folder has no context.md (orphan entry)")
    for entry in entries:
        report = _entry_report(root, entry["entry"], day)
        errors = [finding["message"] for finding in report
                  if finding["severity"] == "error"]
        entry_warnings = [finding["message"] for finding in report
                          if finding["severity"] == "warning"]
        if errors:
            findings.append({"entry": _rel(root, entry["entry"]),
                             "findings": errors, "warnings": entry_warnings})
        warnings.extend(f"{_rel(root, entry['entry'])}: {message}"
                        for message in entry_warnings)

    # `prepare` refuses a slug that folds onto an existing one (for example
    # `MASTRA` and `mastra`), because two folders would be one registry name in
    # every folded map. The audit must derive the same rule: an entry created
    # outside the writer (a manual copy) used to pass while the writer would
    # have refused it.
    folded_slugs: dict[str, str] = {}
    for entry in entries:
        key = fold(entry["slug"]).strip()
        owner = folded_slugs.get(key)
        if owner is not None and owner != entry["slug"]:
            findings.append({
                "entry": _rel(root, entry["entry"]),
                "findings": [f"slug '{entry['slug']}' differs only by case from "
                             f"'{owner}'; keep one folder per folded slug"],
                "warnings": []})
        else:
            folded_slugs[key] = entry["slug"]

    aliases: dict[str, str] = {}
    for entry in entries:
        for value in [entry["name"], *entry["aliases"]]:
            key = fold(value).strip()
            if not key:
                continue
            # `_live_index` gives a slug precedence over a name or alias with
            # the same key, so the name/alias would address the wrong entry in
            # every `Superseded by` pointer. Report the shadowed identity.
            slug_owner = folded_slugs.get(key)
            if slug_owner and slug_owner != entry["slug"]:
                findings.append({
                    "entry": _rel(root, entry["entry"]),
                    "findings": [f"alias '{value}' is also the slug of "
                                 f"{slug_owner}/context.md"],
                    "warnings": []})
            if key in aliases and aliases[key] != entry["slug"]:
                findings.append({
                    "entry": _rel(root, entry["entry"]),
                    "findings": [f"alias '{value}' is also used by "
                                 f"{aliases[key]}/context.md"],
                    "warnings": []})
            else:
                aliases[key] = entry["slug"]

    # One source, one entry: the audit derives the same identity `prepare`
    # compares, so a legacy duplicate written before the canonical spelling
    # existed is reported instead of surviving because its text differs.
    sources: dict[str, str] = {}
    for entry in entries:
        rows = source_rows(parse_sections(entry["text"]).get("Sources inspected", ""))
        for row in rows:
            cells = table_cells(row)
            if len(cells) != 4:
                continue
            key = source_key(cells[0], root)
            if not key:
                continue
            owner = sources.get(key)
            if owner and owner != entry["slug"]:
                findings.append({
                    "entry": _rel(root, entry["entry"]),
                    "findings": [f"source '{cells[0]}' is also registered by "
                                 f"{owner}/context.md"],
                    "warnings": []})
            else:
                sources[key] = entry["slug"]

    # A superseded entry hands its authority to another entry. A pointer that
    # names nothing live (or names the entry itself) makes the replacement
    # impossible to follow, so it is drift even though the entry's own fields
    # are well formed. A warning keeps a default audit non-fatal and lets
    # `--strict` fail on it, the same split the other derived findings use.
    live = _live_index(entries)
    for entry in entries:
        if entry["status"] != "superseded":
            continue
        raw = entry["superseded_by"].strip()
        key = _pointer_key(raw)
        if not key:
            continue
        rel = _rel(root, entry["entry"])
        owner = live.get(key)
        if owner is None:
            warnings.append(
                f"{rel}: 'Superseded by: {raw}' does not name a registered entry")
        elif owner == entry["slug"]:
            warnings.append(f"{rel}: 'Superseded by' names the entry itself")

    index = registry / "README.md"
    index_findings: list[str] = []
    if not index.is_file():
        index_findings.append(
            "registry README is missing; run "
            f"`{_self_command(root, 'rebuild-index')}` to seed it")
    else:
        index_text = read_text(index)
        listed = re.sub(r"<!--.*?-->", "", index_text, flags=re.DOTALL)
        linked = set(re.findall(r"\(([^)/<>]+)/context\.md\)", listed))
        slugs = {entry["slug"] for entry in _indexable(entries)}
        missing = sorted(slugs - linked)
        dead = sorted(linked - slugs)
        if missing:
            index_findings.append(
                f"entries missing from the index: {missing}; run "
                f"`{_self_command(root, 'rebuild-index')}` to regenerate it")
        if dead:
            # A dead link outside the generated block is not removed by a
            # rebuild, so no command here claims to repair it.
            index_findings.append(f"index links with no entry: {dead}")
        by_slug = {entry["slug"]: entry for entry in entries}
        for slug in sorted(slugs & linked):
            match = re.search(
                rf"(?m)^-\s*\[([^\]]*)\]\({re.escape(slug)}/context\.md\)"
                rf"\s*—\s*(.*?)\s*\((\d{{4}}-\d{{2}}-\d{{2}})\)\s*$", listed)
            if not match:
                index_findings.append(
                    f"index line for {slug} is not in the format finalize writes")
                continue
            entry = by_slug[slug]
            expected_name = entry["name"] or slug
            expected_ref = entry["ref"] or "unknown"
            expected_date = entry["analyzed_on"] or "unknown"
            if match.group(2) != expected_ref:
                index_findings.append(
                    f"index line for {slug} shows ref '{match.group(2)}' but the "
                    f"entry analyzes '{expected_ref}'")
            if match.group(3) != expected_date:
                index_findings.append(
                    f"index line for {slug} shows date '{match.group(3)}' but the "
                    f"entry was analyzed on '{expected_date}'")
            if match.group(1) != expected_name:
                index_findings.append(
                    f"index line for {slug} names '{match.group(1)}' but the "
                    f"entry heading is '{expected_name}'")
        if BEGIN_MARKER in index_text and END_MARKER in index_text:
            # The block is generated, so the writer's own output is the
            # invariant. Per-line checks cannot see a second line for the same
            # entry: a correct line followed by a stale duplicate used to pass
            # the audit while the README showed two contradictory records.
            current = re.search(
                re.escape(BEGIN_MARKER) + r".*?" + re.escape(END_MARKER),
                index_text, flags=re.DOTALL)
            if current and current.group(0) != _generated_block(entries):
                index_findings.append(
                    "generated index block does not match the entries; run "
                    f"`{_self_command(root, 'rebuild-index')}` to regenerate it")
        else:
            index_findings.append(
                "registry index is hand-maintained; run "
                f"`{_self_command(root, 'rebuild-index')}` to generate it "
                "from the entries")
    ok = not findings and not index_findings and not (strict and warnings)
    return {"ok": ok, "action": "check", "registry": "available",
            "entries": len(entries), "findings": findings,
            "warnings": warnings, "index_findings": index_findings,
            "strict": strict}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _date_arg(value: str) -> str:
    """argparse type for `--today`: reject a value instead of ignoring it."""
    try:
        resolve_today(value)
    except ContextError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return value


def _emit(result: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if result.get("error"):
        print(f"ERROR: {result['error']}", file=sys.stderr)
        return
    action = result.get("action")
    if action == "prepare":
        print(f"Prepared {result['entry']} ({result['source_kind']}, slug {result['slug']}).")
        print(f"Next: {result['next']}.")
        return
    if action == "finalize":
        if result.get("ok"):
            print(f"Registered {result['entry']}.")
            print(f"Index: {result.get('entry_line') or result['index_line']}")
        else:
            print(f"Not registered: {result['entry']}")
            for finding in result["findings"]:
                print(f"- {finding}")
        for warning in result.get("warnings", []):
            print(f"Warning: {warning}")
        if result.get("next"):
            print(f"Next: {result['next']}.")
        return
    if action == "refresh":
        print(f"Started revalidation for {result['entry']} "
              f"(was {result['previous_status'] or 'unknown'}, now revalidating, "
              f"date {result['date']}).")
        print(f"Last reviewed analysis kept (Analyzed on: "
              f"{result['last_analyzed_on'] or 'unknown'}).")
        print(f"Next: {result['next']}.")
        return
    if action == "discard":
        print(f"Archived {result['archived']} (removed from the registry).")
        print("Index: rebuilt." if result["index_updated"]
              else "Index: unchanged.")
        return
    if action == "list":
        print(f"{result['count']} external context entr(y/ies):")
        for entry in result["entries"]:
            print(f"- {entry['slug']}: {entry['status']} / {entry['freshness']} "
                  f"({entry['analyzed_version_ref']}, {entry['analyzed_on']})")
        return
    if action == "rebuild-index":
        print(f"Rebuilt {result['index']} "
              f"({'updated' if result['updated'] else 'already current'}).")
        return
    if action == "migrate":
        mode = "would change" if result["dry_run"] else "changed"
        print(f"Migrate {mode} {result['count']} entr(y/ies).")
        for entry in result["changed"]:
            print(f"- {entry}")
        return
    if action == "check":
        print(f"External context registry: {result['entries']} entries, "
              f"{len(result['findings'])} entr(y/ies) with findings, "
              f"{len(result['warnings'])} warning(s), "
              f"{len(result['index_findings'])} index finding(s)")
        for item in result["findings"]:
            print(f"- {item['entry']}")
            for finding in item["findings"]:
                print(f"  - {finding}")
            for warning in item.get("warnings", []):
                print(f"  warning: {warning}")
        for warning in result["warnings"]:
            print(f"- warning: {warning}")
        for finding in result["index_findings"]:
            print(f"- {finding}")
        if result.get("strict") and result["warnings"]:
            print("- strict: warnings are failures in this mode")
        return


_USAGE_COMMANDS = (
    "prepare", "finalize", "check", "refresh", "discard", "list",
    "rebuild-index", "migrate",
)
_USAGE_REQUIRED = {
    "prepare": ("--source",),
    "finalize": ("--slug",),
    "check": (),
    "refresh": ("--slug",),
    "discard": ("--slug",),
    "list": (),
    "rebuild-index": (),
    "migrate": (),
}
_USAGE_VALUES = {
    "prepare": ("--source", "--name", "--slug", "--today"),
    "finalize": ("--slug", "--today"),
    "check": ("--today",),
    "refresh": ("--slug", "--today"),
    "discard": ("--slug", "--reason", "--today"),
    "list": ("--today",),
    "rebuild-index": (),
    "migrate": ("--today",),
}
_USAGE_BOOLS = {
    "prepare": ("--json",),
    "finalize": ("--json",),
    "check": ("--strict", "--json"),
    "refresh": ("--json",),
    "discard": ("--force", "--json"),
    "list": ("--json",),
    "rebuild-index": ("--json",),
    "migrate": ("--dry-run", "--json"),
}
_USAGE_PLACEHOLDERS = {
    "--project-root": "<project-root>",
    "--source": "<source>",
    "--name": "<display name>",
    "--slug": "<slug>",
    "--reason": "<reason>",
    "--today": "<YYYY-MM-DD>",
}


def _usage_command(raw_argv: list[str]) -> str:
    for token in raw_argv:
        if token in _USAGE_COMMANDS:
            return token
    return "check"


def _usage_supplied(raw_argv: list[str], command: str) -> dict[str, tuple[bool, str | None]]:
    """Map value flags to (seen, value) from caller argv, tolerating equals syntax."""
    allowed = ("--project-root", *_USAGE_VALUES[command])
    supplied: dict[str, tuple[bool, str | None]] = {}
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if token in allowed:
            value = None
            if index + 1 < len(raw_argv) and not raw_argv[index + 1].startswith("-"):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
            supplied[token] = (True, value)
            continue
        if token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in allowed:
                supplied[name] = (True, candidate)
        index += 1
    return supplied


def _infer_usage_replacements(raw_argv: list[str]) -> dict[str, str]:
    """Fillable placeholders for missing, blank or invalid caller values (E-508)."""
    command = _usage_command(raw_argv)
    supplied = _usage_supplied(raw_argv, command)
    replacements: dict[str, str] = {}
    root_seen, root_value = supplied.get("--project-root", (False, None))
    if not root_seen or root_value is None or not root_value.strip():
        replacements["--project-root"] = _USAGE_PLACEHOLDERS["--project-root"]
    for flag in _USAGE_REQUIRED[command]:
        seen, value = supplied.get(flag, (False, None))
        if (not seen or value is None or not value.strip()
                or flag in replacements):
            replacements[flag] = _USAGE_PLACEHOLDERS[flag]
    for flag in _USAGE_VALUES[command]:
        seen, value = supplied.get(flag, (False, None))
        if seen and value is None:
            replacements[flag] = _USAGE_PLACEHOLDERS[flag]
    today_seen, today_value = supplied.get("--today", (False, None))
    if today_seen and today_value is not None and today_value.strip():
        try:
            resolve_today(today_value)
        except ContextError:
            replacements["--today"] = _USAGE_PLACEHOLDERS["--today"]
    return replacements


def _usage_remedy(raw_argv: list[str],
                  replacements: dict[str, str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-508).

    argparse printed a bare `usage:` block plus `the following arguments are
    required` or a raw invalid value, naming neither this script nor a
    fillable invocation, so a caller in another cwd rebuilt every flag. Keep
    the chosen subcommand and every supplied flag, replace missing, blank or
    invalid values with quoted placeholders, resolve --project-root and anchor
    the command at this script's absolute path.
    """
    command = _usage_command(raw_argv)
    supplied = _usage_supplied(raw_argv, command)
    allowed_values = ("--project-root", *_USAGE_VALUES[command])
    allowed_bools = _USAGE_BOOLS[command]
    parts: list[str] = [command]
    seen: set[str] = set()
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        flag = None
        value = None
        if token in allowed_values:
            flag = token
            if index + 1 < len(raw_argv) and not raw_argv[index + 1].startswith("-"):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
        elif token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in allowed_values:
                flag = name
                value = candidate
            index += 1
        elif token in allowed_bools:
            parts.append(token)
            index += 1
            continue
        else:
            index += 1
            continue
        seen.add(flag)
        if flag == "--project-root":
            continue
        if flag in replacements:
            parts += [flag, replacements[flag]]
        elif value is not None and value.strip():
            parts += [flag, value]
        else:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
    for flag in _USAGE_REQUIRED[command]:
        if flag not in seen:
            parts += [flag, replacements.get(flag, _USAGE_PLACEHOLDERS[flag])]
    root_value = replacements.get("--project-root")
    if root_value is None:
        raw_root = (supplied.get("--project-root") or (False, None))[1]
        root_value = str(Path(raw_root).resolve()) if raw_root else _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_value]
    return " ".join(
        ["python3", shlex.quote(str(Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-508)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        replacements = _infer_usage_replacements(type(self)._raw_argv)
        command = _usage_remedy(type(self)._raw_argv, replacements)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def _usage_refuse(message: str, raw_argv: list[str],
                  replacements: dict[str, str]) -> None:
    command = _usage_remedy(raw_argv, replacements)
    print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
    raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _AnchoredParser._raw_argv = raw_argv
    parser = _AnchoredParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare", help="create a draft entry from the template")
    prep.add_argument("--project-root", required=True)
    prep.add_argument("--source", required=True,
                      help="repository/docs URL, or a local PDF/Markdown file or directory")
    prep.add_argument("--name", default="", help="display name (derived from the source by default)")
    prep.add_argument("--slug", default="", help="registry folder name (derived from the name by default)")
    prep.add_argument("--today", type=_date_arg, default=None,
                      help="pin the scaffold date (YYYY-MM-DD)")
    prep.add_argument("--json", action="store_true")
    fin = commands.add_parser("finalize", help="validate a completed entry and index it")
    fin.add_argument("--project-root", required=True)
    fin.add_argument("--slug", required=True)
    fin.add_argument("--today", type=_date_arg, default=None,
                     help="pin the review date (YYYY-MM-DD)")
    fin.add_argument("--json", action="store_true")
    chk = commands.add_parser("check", help="audit every entry and the registry index")
    chk.add_argument("--project-root", required=True)
    chk.add_argument("--strict", action="store_true",
                     help="treat warnings as failures (CI mode)")
    chk.add_argument("--today", type=_date_arg, default=None,
                     help="pin freshness checks (YYYY-MM-DD)")
    chk.add_argument("--json", action="store_true")
    ref = commands.add_parser(
        "refresh", help="start a revalidation (keeps the last reviewed analysis)")
    ref.add_argument("--project-root", required=True)
    ref.add_argument("--slug", required=True)
    ref.add_argument("--today", type=_date_arg, default=None,
                     help="pin the revalidation start date (YYYY-MM-DD)")
    ref.add_argument("--json", action="store_true")
    dsc = commands.add_parser(
        "discard", help="archive an abandoned entry under .archive/ (never deletes)")
    dsc.add_argument("--project-root", required=True)
    dsc.add_argument("--slug", required=True)
    dsc.add_argument("--force", action="store_true",
                     help="also archive an entry that was ever reviewed")
    dsc.add_argument("--reason", default="", help="why the entry is archived")
    dsc.add_argument("--today", type=_date_arg, default=None,
                     help="pin the archive date (YYYY-MM-DD)")
    dsc.add_argument("--json", action="store_true")
    lst = commands.add_parser("list", help="list entries with status and freshness")
    lst.add_argument("--project-root", required=True)
    lst.add_argument("--today", type=_date_arg, default=None,
                     help="pin computed freshness (YYYY-MM-DD)")
    lst.add_argument("--json", action="store_true")
    reb = commands.add_parser(
        "rebuild-index", help="regenerate the README index from the entries")
    reb.add_argument("--project-root", required=True)
    reb.add_argument("--json", action="store_true")
    mig = commands.add_parser("migrate", help="upgrade schema-1 entries in place")
    mig.add_argument("--project-root", required=True)
    mig.add_argument("--dry-run", action="store_true")
    mig.add_argument("--today", type=_date_arg, default=None,
                     help="pin the migration date (YYYY-MM-DD)")
    mig.add_argument("--json", action="store_true")
    args = parser.parse_args(raw_argv)
    if args.command == "prepare" and not args.source.strip():
        replacements = _infer_usage_replacements(raw_argv)
        replacements["--source"] = _USAGE_PLACEHOLDERS["--source"]
        _usage_refuse("--source is required", raw_argv, replacements)
    if args.command in ("finalize", "refresh", "discard") and not args.slug.strip():
        replacements = _infer_usage_replacements(raw_argv)
        replacements["--slug"] = _USAGE_PLACEHOLDERS["--slug"]
        _usage_refuse("--slug is required", raw_argv, replacements)
    try:
        if args.command == "prepare":
            result = prepare(args.project_root, args.source, args.name, args.slug,
                             today=args.today or None)
        elif args.command == "finalize":
            result = finalize(args.project_root, args.slug,
                              today=args.today or None)
        elif args.command == "discard":
            result = discard(args.project_root, args.slug, args.force, args.reason,
                             today=args.today or None)
        elif args.command == "refresh":
            result = refresh(args.project_root, args.slug,
                             today=args.today or None)
        elif args.command == "list":
            result = list_entries(args.project_root, today=args.today or None)
        elif args.command == "rebuild-index":
            result = rebuild_index(args.project_root)
        elif args.command == "migrate":
            result = migrate(args.project_root, args.dry_run,
                             today=args.today or None)
        else:
            result = check(args.project_root, args.strict,
                           today=args.today or None)
    except ContextError as exc:
        result = {"ok": False, "action": args.command, "error": str(exc)}
        _emit(result, args.json)
        return 2
    _emit(result, args.json)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
