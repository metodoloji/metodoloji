#!/usr/bin/env python3
"""Sync embedded QR tables in S records from their QR-*.md records (SP-020).

Structural gap it closes: the record chain flows forward (S → QR file) but
nothing ever propagated QR approval BACK into the S file's embedded
"## Quality Record (QR)" table — 24 of 26 S files read Status: done atop an
all-pending table, and no gate alarmed because nothing mechanical reads the
embedded copy. The closing discipline from here on: QR APPROVED →
`python3 scripts/sync-story-qr.py --apply`; done S + APPROVED QR implies no
pending rows (pinned by bench_sp020.py).

Mapping is robust, not positional: each S file names its QR file in its own
`QR Record Path` row, and when that name resolves to nothing the QR record that
declares the story (`| Story |`) wins, so a stale prediction is repaired rather
than silently ignored. A declared path that resolves to nothing at all is
reported as DANGLING (and makes `--check` fail). Only files whose embedded
table still holds a pending row AND whose S status is done AND whose QR status
is APPROVED are rewritten, plus path-only repairs — everything else (already
filled tables, any non-done story) is left byte-identical.

Usage:
  python3 scripts/sync-story-qr.py --dry-run   # report only (bench uses this)
  python3 scripts/sync-story-qr.py --apply     # rewrite embedded tables + paths
  python3 scripts/sync-story-qr.py --check     # exit 1 if any sync/repair/dangling is pending
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

QR_SECTION_RE = re.compile(
    r"##\s+Quality\s+Record\s*\(QR\).*?(?=\n##\s|\Z)",
    re.DOTALL | re.IGNORECASE)
QR_PATH_RE = re.compile(
    r"QR Record Path:?\*\*:?\s*(docs/quality/QR-\d+\.md)")
QR_STORY_RE = re.compile(r"^\|\s*Story\s*\|\s*(.+?)\s*\|", re.MULTILINE)
# The shipped QR template declares its subject as a field, not a table row:
# `- **Story:** S-017`. Reading only the table form made every template-born
# QR "no owner", so its embedded table could never sync.
QR_STORY_FIELD_RE = re.compile(
    r"^\s*-\s*\*\*(?:Story|Stories):\*\*\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
NATIVE_STORY_RE = re.compile(r"^\|\s*Native Story\s*\|\s*(.+?)\s*\|",
                             re.MULTILINE)
_STORY_REF_RE = re.compile(
    r"\b(?:S-\d+|\d+-\d+-[a-z0-9][a-z0-9-]*)\b", re.IGNORECASE)
# Story status is read through the ENGINE's own reader, not a local dialect.
# This script used to match only the bridge table row (`| Status | done |`),
# while every native-draft story writes the field (`- **Status:** done`). The
# two readers disagreed on a whole record shape: cloud-mail's S-001 read as
# status "" here, so its done story with three pending embedded rows was never
# reported and `--apply` never repaired it — the drift the script exists to
# close, invisible because the script spoke a different dialect than the gate.
_ENGINE_DIR = Path(__file__).resolve().parent.parent / "hooks" / "engine"
# `story_units` imports the engine's unit reader; put it on the path once here
# rather than relying on a later call to have done it.
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))
from modules.config import status_expects_review  # noqa: E402  (needs the path)
_STATUS_READER = None


def _story_status(text: str) -> str:
    """The story lifecycle status, in either record dialect (engine reader)."""
    global _STATUS_READER
    if _STATUS_READER is None:
        if str(_ENGINE_DIR) not in sys.path:
            sys.path.insert(0, str(_ENGINE_DIR))
        from modules.config import story_status as _engine_story_status
        _STATUS_READER = _engine_story_status
    return _STATUS_READER(text)
# Line-bounded on purpose: `\s*` between the field and its value crosses
# newlines, so an EMPTY `- **Status:**` captured the next line (a heading, or a
# bare `APPROVED`) as the verdict — a blank field could read as an approval.
# The engine's `_QR_STATUS_RE` carries the same shape; the two readers must
# answer one question the same way (measured 2026-12-08).
QR_STATUS_RE = re.compile(r"^\s*-\s*\*\*Status:\*\*[ \t]*(.*?)[ \t]*$",
                          re.MULTILINE)
# The bridge-schema records write their verdict as a table row; both forms name
# the same field (QR-018 on this tree uses the bullet, `| QR Status |` rows are
# a different field and must not be read as the verdict).
QR_STATUS_ROW_RE = re.compile(r"^\|[ \t]*Status[ \t]*\|[ \t]*([^|\n]+)",
                              re.MULTILINE)
QR_PREVIOUS_RE = re.compile(r"^\s*-\s*\*\*Previous:\*\*\s*(.+?)\s*$",
                            re.MULTILINE | re.IGNORECASE)
QR_ID_TOKEN_RE = re.compile(r"\bQR-\d+\b", re.IGNORECASE)


def _qr_verdict(text: str) -> str:
    """A QR record's Status value, from the bullet or the table row."""
    m = QR_STATUS_RE.search(text) or QR_STATUS_ROW_RE.search(text)
    return m.group(1).strip() if m else ""


def _qr_approved(text: str) -> bool:
    """A verdict is not its spelling: `approved` and `APPROVED` are one status."""
    return _qr_verdict(text).upper() == "APPROVED"


def _qr_id(rel_path: str) -> str:
    stem = Path(rel_path).stem
    m = QR_ID_TOKEN_RE.search(stem)
    return m.group(0).upper() if m else stem.upper()


def _qr_number(rel_path: str) -> int:
    m = re.search(r"\d+", _qr_id(rel_path))
    return int(m.group(0)) if m else 0


def _read_text(path: Path) -> str | None:
    """File text, or None when it is missing or not valid UTF-8.

    A record written by another tool (or damaged) can be non-UTF-8; reading it
    must never crash the linter (E-016: the E-009 decode seam on the record
    tooling). Callers treat None as CORRUPT and REPORT it — never guess — so a
    broken record surfaces instead of silently reading as "nothing to sync".
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _qr_table_rows(text: str) -> list[dict]:
    """Parse a | DoD Item | Status | Evidence | Date | table into rows."""
    rows = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not re.match(r"DoD-\d+", cells[0]):
            continue
        status = cells[1]
        if "✅" in status:
            state = "passed"
        elif "❌" in status:
            state = "failed"
        else:
            state = "pending"
        rows.append({"id": re.search(r"DoD-\d+", cells[0]).group(0),
                     "label": cells[0], "status": state,
                     "evidence": cells[2], "raw_status": status})
    return rows


_DOD_SECTION_RE = re.compile(
    r"^##\s+Definition\s+of\s+Done\b.*?(?=\n##\s|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE)
_DOD_ID_RE = re.compile(r"\bDoD-\d+\b")


def _dod_ids(text: str, *, qr: bool = False) -> set[str]:
    """The DoD item ids *text* carries — bullets and table rows, one vocabulary.

    The engine's scanner owns the bullet/table grammar (`scan_dod_items`), so a
    QR written as `- DoD-001 …` and one written as `| DoD-001 | … |` answer the
    same. Reading only the table form made every bullet-style QR look like it
    evidenced nothing (QR-030..QR-036 on this tree).
    """
    from modules.utils import scan_dod_items
    if str(_ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(_ENGINE_DIR))
    ids = {x for item in scan_dod_items(text, qr=qr)
           for x in _DOD_ID_RE.findall(item["first"])}
    ids |= {row["id"] for row in _qr_table_rows(text)}
    return ids


def _declared_dod_ids(story_text: str) -> set[str]:
    """The DoD items the STORY declares, from its own DoD section.

    Only `## Definition of Done` is the declaration; an id quoted in the body
    (dev notes, a debug log) is a mention. A story with no such section
    declares nothing this check can weigh.
    """
    m = _DOD_SECTION_RE.search(story_text)
    return _dod_ids(m.group(0)) if m else set()


def _embedded_qr_section(s_text: str) -> str:
    m = QR_SECTION_RE.search(s_text)
    return m.group(0) if m else ""


def _story_ref(value: str) -> str:
    """The story id in a declaration value (`S-017`, a path, or a native slug).

    A declaration may be a bare id, a `docs/…/S-017.md` path, or a native key;
    the alias index resolves any of them, so return the id token rather than a
    decorated string that matches no alias.
    """
    value = value.strip().strip("[]")
    m = _STORY_REF_RE.search(value)
    if m:
        return m.group(0)
    return Path(value).name


def qr_story_owners(qr_text: str) -> list[str]:
    """Every story a QR record DECLARES, in the forms the tools actually write.

    Three shapes are live on this tree:
      * `| Story | <path or name> |` — `create-qr-record.py`'s table row
      * `- **Story:** <id>` / `- **Stories:** …` — the shipped template's field
      * `# QR-011 — S-001, S-003, S-004 …` — a review whose only subject line is
        its heading (QR-002 is `# QR-002 — S-001 yeniden inceleme`, QR-011 names
        five stories). The heading is a record's own identity, the same rule the
        SP reader applies; missing it made QR-002 invisible to the index, so a
        story that pointed anywhere else had no operative review at all.

    A review may cover several stories, so the result is a list, not the first
    match: indexing only `S-001` left the other subjects of QR-011 unowned.
    """
    values: list[str] = []
    m = QR_STORY_RE.search(qr_text)
    if m and m.group(1) not in ("", "—"):
        values.append(m.group(1))
    for field in QR_STORY_FIELD_RE.finditer(qr_text):
        if field.group(1) not in ("", "—"):
            # A parenthetical is a note about the subject, not a second one:
            # `- **Story:** S-021 (native: S-015)` declared the S-015 native as
            # a subject and made an unrelated review the native's operative one.
            values.append(re.sub(r"\([^)]*\)", "", field.group(1)))
    for line in qr_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            values.append(stripped)
        break
    owners: list[str] = []
    for value in values:
        refs = _STORY_REF_RE.findall(value)
        if not refs and not value.lstrip().startswith("#"):
            refs = [_story_ref(value)]
        for ref in refs:
            if ref and ref not in owners:
                owners.append(ref)
    return owners


def qr_story_owner(qr_text: str) -> str:
    """The first story a QR record declares (compatibility helper)."""
    owners = qr_story_owners(qr_text)
    return owners[0] if owners else ""


_STORY_KEY_FIELD_RE = re.compile(r"^\s*-\s*\*\*Story key:\*\*\s*(.+?)\s*$",
                                 re.MULTILINE | re.IGNORECASE)
_SLUG_TOKEN_RE = re.compile(r"\b\d+-\d+-[a-z0-9][a-z0-9-]*")


def story_aliases(project_root: Path) -> dict[str, str]:
    """Every name an S record answers to -> its file name.

    A QR's `| Story |` cell is written by an agent and may name the S file, its
    stem, or the sprint's native key (`2-1-tenants-json`) instead. Treating
    only the file name as an identity made `sync-story-qr` report "no owner"
    for a real QR that named the slug (a live session had to hand-edit the
    table). Aliases come from the record itself: its file name, its `Story
    key:` field, and any `N-N-slug` token in its `Native Story` row.
    """
    aliases: dict[str, str] = {}
    stories_dir = project_root / "docs" / "development" / "stories"
    for s_file in sorted(stories_dir.glob("S-*.md")):
        if s_file.name.startswith("_"):
            continue
        aliases.setdefault(s_file.name, s_file.name)
        aliases.setdefault(s_file.stem, s_file.name)
        # A titled stem's bare id names the same story: `S-060` covers
        # `S-060-scope-guard-hermeticity.md` in the commit gate, so the QR
        # reconciler must resolve it the same way or the mirror hop reports
        # a real QR as DANGLING (measured on a record naming `S-056` while
        # its QR named the titled stem).
        bare = re.match(r"(S-\d+)", s_file.stem, re.IGNORECASE)
        if bare:
            aliases.setdefault(bare.group(1), s_file.name)
        text = _read_text(s_file)
        if text is None:
            continue
        key = _STORY_KEY_FIELD_RE.search(text)
        if key:
            aliases.setdefault(Path(key.group(1).strip()).name, s_file.name)
        native = NATIVE_STORY_RE.search(text)
        if native and native.group(1) not in ("", "—", "none"):
            value = native.group(1).strip()
            aliases.setdefault(Path(value).name, s_file.name)
            for slug in _SLUG_TOKEN_RE.findall(value):
                aliases.setdefault(slug, s_file.name)
    return aliases


def story_units(project_root: Path) -> dict[str, set[str]]:
    """Every S file -> every lowercase alias of the work unit it belongs to.

    A generated methodology record and the native story it mirrors are ONE
    work unit (E-032), so a QR that declares either side speaks for both.
    `story_aliases` maps one SPELLING to one file and cannot express that: the
    record's native alias collides with the native's own name and is dropped,
    so a QR declaring the RECORD was invisible to the NATIVE story's row.

    The rule is not re-derived here. This asks the engine's unit reader —
    `_story_units` plus `_unit_declaration_aliases`, the same owner the session
    offer, `adopt`, the commit gate and the chain gate use — so the reconciler
    and the gate cannot answer one unit's identity two ways (E-008/E-062/E-252).
    The index is built once and passed down: `_unit_declaration_aliases` would
    otherwise re-scan every story for every file.

    Measured on live cloud-mail 2026-12-10: S-055/S-057 are `done`, their
    operative QR (QR-038/QR-039) declares the record (S-056/S-058), and this
    reconciler answered `docs/quality/QR-055.md`/`QR-057.md` — files those
    stories never name — then failed `--check` on a tree whose chain gate
    answers QR-038/QR-039 APPROVED.
    """
    from modules import story_quality as _sq
    units = _sq._story_units(str(project_root))
    stories_dir = project_root / "docs" / "development" / "stories"
    out: dict[str, set[str]] = {}
    for s_file in sorted(stories_dir.glob("S-*.md")):
        if s_file.name.startswith("_"):
            continue
        text = _read_text(s_file)
        if text is None:
            continue
        rel = f"docs/development/stories/{s_file.name}"
        out[s_file.name] = _sq._unit_declaration_aliases(
            str(project_root), text, rel, units=units)
    return out


def qr_ownership(project_root: Path) -> tuple[dict[str, str], dict[str, set[str]]]:
    """story name -> operative QR, plus the ids each story's records superseded.

    The declaration inside the S record is a prediction (written before the QR
    existed); the QR record's own `Story` declaration is the fact. This index is
    what lets a stale or dangling prediction be resolved instead of silently
    ignored — a missing file used to make `qr_status` empty, which read as "no
    sync needed" rather than "this record names nothing".

    Several records can declare one story, because a re-review is a new record:
    `QR-014` (REJECTED) -> `QR-015` (APPROVED) for S-014, `QR-016` ->
    `QR-017` for S-015, each later record naming the earlier in
    `- **Previous:**`. The first sorted file used to win the index, so the
    syncer bound S-014 to the SUPERSEDED rejected review while the chain gate
    resolved the operative one: `needs_sync` was computed against a record with
    no DoD rows (never repair a real drift), and a `PATH REPAIR` would have
    written the superseded path into the story.

    Supersede is scoped to the story it belongs to. `QR-003` names `QR-002` as
    its previous review while reviewing OTHER stories, and reading that as a
    global replacement made S-001's own approved review look superseded. A
    record is replaced only by another record that covers the same story.

    ONE build per read operation. The index reads every story file and every QR
    file, and its callers ask it once per story: the commit gate resolved each
    done story's operative QR through it, so a 16-story tree read the whole QR
    corpus 16 times (~60ms each here; more on a larger corpus). It joins the
    engine's `freshness` batch contract like every other derived index: inside
    one read operation the story and QR trees are frozen and the index is built
    once; outside one every call rebuilds, so a writer that files a new QR never
    reads an index of the tree before that record existed.
    """
    key = str(project_root)
    cache = _operation_cache("qr_ownership")
    cached = cache.get(key)
    if cached is not None:
        return cached
    built = _build_qr_ownership(project_root)
    cache[key] = built
    return built


def _operation_cache(name: str) -> dict:
    """The engine's batch-scoped dict, or a throwaway one when unavailable."""
    try:
        from modules import freshness as _freshness
    except Exception:  # noqa: BLE001 — a syncer without the engine still works
        return {}
    return _freshness.batch_cache(name)


def _build_qr_ownership(project_root: Path) -> tuple[dict[str, str], dict[str, set[str]]]:
    aliases = story_aliases(project_root)
    aliases_by_file: dict[str, set[str]] = {}
    for alias, file_name in aliases.items():
        aliases_by_file.setdefault(file_name, set()).add(alias)
    records: list[dict] = []
    for qr_file in sorted((project_root / "docs" / "quality").glob("QR-*.md")):
        if qr_file.name.startswith("_"):
            continue
        text = _read_text(qr_file)
        if text is None:          # missing OR non-UTF-8 → no owner to index
            continue
        owners = qr_story_owners(text)
        if not owners:
            continue
        previous = QR_PREVIOUS_RE.search(text)
        records.append({
            "rel": qr_file.relative_to(project_root).as_posix(),
            "owners": owners,
            "approved": _qr_approved(text),
            "previous": ({i.upper() for i in
                          QR_ID_TOKEN_RE.findall(previous.group(1))}
                         if previous else set()),
        })

    candidates: dict[str, list[dict]] = {}
    units = story_units(project_root)
    lower_aliases = {a.lower(): file_name for a, file_name in aliases.items()}

    def unit_keys(owner: str) -> set[str]:
        """Every name one QR declaration answers to — its whole unit's names.

        The keys stay SPELLINGS (bare id, stem, file name, slug, and the
        engine's lowercase aliases), because both readers ask by spelling:
        `qr_index()["S-001"]` here and `by_alias.get(story.stem)` in the gate.
        """
        target = aliases.get(owner) or lower_aliases.get(owner.lower())
        if not target:
            return {owner} if owner else set()
        names = ({target, Path(target).stem}
                 | aliases_by_file.get(target, set())
                 | units.get(target, set()))
        # The unit's OTHER files answer to the same QR, and a row is looked up
        # by FILE NAME (`index.get(s_file.name)`). Without this the native
        # side's row fell back to its pointer: S-022 declared QR-020 while the
        # record covering its native S-016 was QR-019.
        for alias in units.get(target, ()):
            member = lower_aliases.get(alias)
            if not member:
                continue
            names |= {member, Path(member).stem}
            names |= aliases_by_file.get(member, set())
        keys: set[str] = set()
        for name in names:
            keys.add(name)
            keys.add(name.lower())
        return keys

    for rec in records:
        keys: set[str] = set()
        for owner in rec["owners"]:
            # EVERY alias of the owning unit, not just the spelling this QR
            # used: a single-name index made the mirror hop fail whenever the
            # record and the QR named the same unit differently (the record's
            # `| Native Story | S-056 |` found no owner while its QR declared
            # `S-056-scope-guard-hermeticity`), and left a native story unable
            # to see the QR that declares its mirror record (live cloud-mail
            # S-055 → QR-038). `unit_keys` reads that rule from the engine.
            keys |= unit_keys(owner)
        for key in keys:
            candidates.setdefault(key, []).append(rec)

    index: dict[str, str] = {}
    superseded_by_story: dict[str, set[str]] = {}
    for alias, recs in candidates.items():
        candidate_ids = {_qr_id(rec["rel"]) for rec in recs}
        replaced: set[str] = set()
        for rec in recs:
            # Only a replacement that is itself a candidate for THIS story
            # replaces anything: `QR-011` names QR-003/004/005 as its previous
            # reviews while covering S-001 too, and counting those made S-001's
            # own approved review look replaced.
            replaced |= rec["previous"] & candidate_ids
        superseded_by_story[alias] = replaced
        operative = [r for r in recs if _qr_id(r["rel"]) not in replaced] or recs
        # A record that explicitly supersedes another candidate continues that
        # record's lineage, so it speaks for the story ahead of an unrelated
        # review that merely covers it too (`QR-002` replaces `QR-001` for
        # S-001; the Epic-closing `QR-011` covers S-001 without continuing it).
        # Approval and then the id order break the remaining ties.
        index[alias] = max(
            operative,
            key=lambda r: (1 if r["previous"] & candidate_ids else 0,
                           1 if r["approved"] else 0,
                           _qr_number(r["rel"])))["rel"]
    return index, superseded_by_story


def qr_index(project_root: Path) -> dict[str, str]:
    """story file name -> the operative QR path it owns (see `qr_ownership`)."""
    return qr_ownership(project_root)[0]


def compute_sync_rows(project_root: Path = ROOT) -> list[dict]:
    """One row per S file. Pure (no writes).

    `qr` is the record whose verdict governs the story. The QR's own `Story`
    declaration is the fact and the record a re-review superseded is not a
    candidate (see `qr_index`); the story's `QR Record Path` and the positional
    guess are predictions. Predictions used to win whenever the guessed file
    happened to exist, so S-014's row read the SUPERSEDED `QR-014` (REJECTED,
    no DoD rows) while its operative re-review was `QR-015` — a real pending
    table could never be reported for it. `declared` keeps what the record
    says, `repair` is the path it should say, and `dangling` is a declared path
    that no QR record backs.
    """
    out = []
    index, superseded_by_story = qr_ownership(project_root)
    stories = sorted((project_root / "docs" / "development" / "stories"
                      ).glob("S-*.md"))
    for s_file in stories:
        if s_file.name.startswith("_"):
            continue
        s_text = _read_text(s_file)
        if s_text is None:
            # A non-UTF-8 S record is corrupt: report it, do not guess.
            out.append({"story": s_file.name, "qr": "", "declared": "",
                        "repair": "", "dangling": "", "unowned": "",
                        "s_status": "", "qr_status": "",
                        "pending": 0, "qr_rows": 0,
                        "uncovered": [], "needs_sync": False,
                        "unreadable": True})
            continue
        s_status = _story_status(s_text)
        section = _embedded_qr_section(s_text)
        s_rows = _qr_table_rows(section)
        pending = [r for r in s_rows if r["status"] == "pending"]
        m = QR_PATH_RE.search(s_text)
        declared = m.group(1) if m else ""
        guess = f"docs/quality/QR-{s_file.stem.split('-')[1]}.md"
        # The operative record the QR's own declaration names, if any. The
        # unit rule lives in `story_units`, so a record whose QR declares the
        # native side is already indexed under this file.
        owner = index.get(s_file.name, "")
        # The QR record's own declaration is the FACT; the story's pointer and
        # the positional guess are PREDICTIONS written before that record
        # existed. Letting a surviving prediction outrank the fact is what made
        # this syncer answer QR-020 for S-022 (its pointer) while the chain gate
        # answered QR-019 (the record that actually declares its native S-016) —
        # one story, two operative reviews, and `--apply` would have rewritten
        # the good pointer back to the stale one.
        qr_rel = owner or declared or guess
        repair = owner if owner and declared and declared != owner else ""
        # `dangling` is a DECLARED path that resolves to nothing AND that no QR
        # record backs. When an owner exists, the declaration is a stale
        # prediction — `repair` names the right path, and calling it dangling
        # would claim "no QR declares this story" about a story that has one.
        # Reporting the positional GUESS as if the story named it was a lie
        # about what the record said (live cloud-mail: "S-055 names
        # docs/quality/QR-055.md", a path S-055 never mentions); a story with
        # neither an owner nor a declaration is `unowned`, its own verdict.
        #
        # Both verdicts answer a question about a REVIEW, so they are owed only
        # when the story claims one. A draft that has no record yet is the
        # lifecycle, not a gap: the shipped create-story template writes
        # `Status: backlog` with a placeholder QR path, and treating that as a
        # missing record made `--check` red on every project that had a draft —
        # forever, and about a record nothing had claimed. The status vocabulary
        # is `config.REVIEWED_STATUSES`, the same reader the story stage, the
        # methodology requirement and the commit gate's draft scoping use.
        owes_record = status_expects_review(s_status)
        dangling = (declared if owes_record and declared and not owner
                    and not (project_root / declared).is_file() else "")
        unowned = "" if owner or declared or not owes_record else guess
        qr_file = project_root / qr_rel
        qr_status, qr_rows = "", []
        uncovered: list[str] = []
        if qr_file.is_file():
            qr_text = _read_text(qr_file)
            if qr_text is not None:
                qr_status = _qr_verdict(qr_text)
                qr_rows = _qr_table_rows(qr_text)
                # An approval must cover the unit it approves. Only weighed when
                # the QR actually records item-level evidence: a prose-only
                # review (the legacy QR-017 shape) declares no item set, so it
                # is silent here rather than failing for a convention it never
                # adopted. A QR that DOES record items but omits some of the
                # story's DoD approved those items unverified — measured on
                # cloud-mail S-025 (DoD-005/006), S-026 (DoD-004), S-028
                # (DoD-005), every one `done` under an APPROVED QR.
                evidenced = _dod_ids(qr_text, qr=True)
                declared_dod = _declared_dod_ids(s_text)
                if (s_status == "done" and evidenced and declared_dod
                        and _qr_approved(qr_text)):
                    uncovered = sorted(declared_dod - evidenced)
        out.append({"story": s_file.name, "qr": qr_rel, "declared": declared,
                    "repair": repair, "dangling": dangling, "unowned": unowned,
                    "s_status": s_status, "qr_status": qr_status,
                    "pending": len(pending), "qr_rows": len(qr_rows),
                    "uncovered": uncovered,
                    # A verdict is not its spelling: `approved` and `APPROVED`
                    # are the same status (QR-018 wrote the lowercase form, and
                    # this comparison — like the commit gate's — read the
                    # approved record as unapproved, so the pending embedded
                    # table it exists to sync stayed invisible).
                    "needs_sync": bool(pending) and s_status == "done"
                    and qr_status.strip().upper() == "APPROVED"
                    and bool(qr_rows),
                    "unreadable": False})
    return out


def build_section(qr_rel: str, qr_rows: list[dict], date_fallback: str) -> str:
    lines = []
    passed = failed = 0
    for r in qr_rows:
        if r["status"] == "passed":
            icon, passed = "✅ passed", passed + 1
        elif r["status"] == "failed":
            icon, failed = "❌ failed", failed + 1
        else:
            icon = "⏳ pending"
        date = r.get("date", "") or date_fallback
        lines.append(f"| {r['label']} | {icon} "
                     f"| {r.get('evidence') or '—'} | {date} |")
    table = "\n".join(lines)
    total = len(qr_rows)
    return f"""## Quality Record (QR)

| DoD Item | Status | Evidence | Date |
|----------|--------|----------|------|
{table}
### QR Summary
- **Total DoD Items**: {total}
- **Passed**: {passed}
- **Failed**: {failed}
- **Pending**: {total - passed - failed}
- **QR Record Path**: {qr_rel}
"""


def _qr_rows_with_dates(qr_text: str) -> list[dict]:
    rows = _qr_table_rows(qr_text)
    for line in qr_text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.match(r"DoD-\d+", cells[0]):
            for r in rows:
                if r["id"] in cells[0] and not r.get("date"):
                    r["date"] = cells[3] if cells[3] != "—" else ""
    return rows


def apply_sync(project_root: Path = ROOT, dry_run: bool = True) -> list[str]:
    """Rewrite embedded tables and stale QR paths where needed.

    Two kinds of row are touched: a row whose embedded table still holds a
    pending item (table sync), and a row whose `QR Record Path` resolves to a
    QR file that exists but is not the one the record names (path repair).
    Everything else stays byte-identical.
    """
    from datetime import date
    changed = []
    for row in compute_sync_rows(project_root):
        if not row["needs_sync"] and not row["repair"]:
            continue
        s_file = (project_root / "docs" / "development" / "stories"
                  / row["story"])
        s_text = s_file.read_text(encoding="utf-8")
        if row["needs_sync"]:
            qr_file = project_root / row["qr"]
            qr_text = qr_file.read_text(encoding="utf-8")
            section = build_section(row["qr"], _qr_rows_with_dates(qr_text),
                                    date.today().isoformat())
            new_text = QR_SECTION_RE.sub(lambda _m: section.strip(), s_text,
                                         count=1)
        else:
            # Path-only repair. The lambda keeps the path out of the template
            # parser (a string replacement would read a backslash escape).
            new_text = QR_PATH_RE.sub(
                lambda _m: "QR Record Path**: " + row["repair"], s_text)
        if new_text != s_text and not dry_run:
            s_file.write_text(new_text, encoding="utf-8")
            changed.append(row["story"])
        elif new_text != s_text:
            changed.append(row["story"] + " (dry-run)")
    return changed


def _self_command(root: Path, *args: str) -> str:
    """Runnable, plugin-anchored command for the diagnosed project (E-452).

    `--check` and `--dry-run` reported every pending table/path but printed no
    remedy, and `--apply` rewrote files without naming the verification pass.
    Anchor this script's absolute path and the diagnosed --project-root so the
    printed apply/check command runs from another cwd against the same tree.
    """
    return " ".join([
        "python3", shlex.quote(str(Path(__file__).resolve())),
        *[shlex.quote(str(part)) for part in args],
        "--project-root", shlex.quote(str(Path(root).resolve())),
    ])


_USAGE_BOOLS = ("--dry-run", "--apply", "--check")
_USAGE_PLACEHOLDER_ROOT = "<project-root>"


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-511).

    argparse printed a bare `usage: sync-story-qr.py` block plus unrecognized or
    expected-one-argument errors with no script path and no fillable invocation.
    Keep supplied flags and the --project-root value (or a quoted placeholder),
    anchor at this script's absolute path and drop the bare usage block.
    """
    flags: list[str] = []
    root_seen = False
    root_value: str | None = None
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        if token in _USAGE_BOOLS:
            if token not in flags:
                flags.append(token)
            index += 1
            continue
        if token == "--project-root":
            root_seen = True
            if index + 1 < len(raw_argv) and not raw_argv[index + 1].startswith("-"):
                root_value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
            continue
        if token.startswith("--project-root="):
            root_seen = True
            root_value = token.split("=", 1)[1]
            index += 1
            continue
        index += 1
    parts = list(flags)
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDER_ROOT
    return " ".join(
        ["python3", shlex.quote(str(Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts + ["--project-root", root_text]])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-511)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def main() -> int:
    raw_argv = list(sys.argv[1:])
    _AnchoredParser._raw_argv = raw_argv
    ap = _AnchoredParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--project-root", default=".")
    args = ap.parse_args(raw_argv)
    if not str(args.project_root).strip():
        ap.error("--project-root must not be empty")
    root = Path(args.project_root).resolve()
    rows = compute_sync_rows(root)
    needy = [r for r in rows if r["needs_sync"]]
    repairs = [r for r in rows if r["repair"] and not r["needs_sync"]]
    dangling = [r for r in rows if r["dangling"]]
    unowned = [r for r in rows if r.get("unowned")]
    unreadable = [r for r in rows if r.get("unreadable")]
    uncovered = [r for r in rows if r.get("uncovered")]
    print(f"stories scanned: {len(rows)}, needing sync: {len(needy)}")
    for r in needy:
        print(f"  {r['story']} <- {r['qr']} "
              f"({r['pending']} pending rows, QR {r['qr_status']})")
    for r in repairs:
        print(f"  PATH REPAIR: {r['story']} declares {r['declared'] or '(none)'} "
              f"-> {r['qr']}")
    for r in dangling:
        print(f"  DANGLING: {r['story']} names {r['dangling']}, which does not "
              f"exist and no QR record declares this story")
    for r in unowned:
        print(f"  UNOWNED: {r['story']} declares no QR record and no QR "
              f"record declares this story (expected {r['unowned']})")
    for r in unreadable:
        print(f"  UNREADABLE: {r['story']} is not valid UTF-8 (corrupt record)")
    for r in uncovered:
        print(f"  COVERAGE: {r['story']} declares "
              f"{', '.join(r['uncovered'])} but {r['qr']} records no such "
              f"DoD item")
    fixable = bool(needy or repairs)
    if args.apply:
        changed = apply_sync(root, dry_run=False)
        print(f"rewrote {len(changed)} file(s)")
        print(f"next: verify with `{_self_command(root, '--check')}`")
    elif fixable:
        print(f"next: sync with `{_self_command(root, '--apply')}`")
    if args.check:
        return 1 if (needy or repairs or dangling or unowned or unreadable
                      or uncovered) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
