"""Story record, chain, and embedded quality validation.

The public compatibility functions remain in ``guard``; implementations here
bind shared dependencies from that module per call so existing callers and
focused monkeypatch seams keep their behavior.
"""

from __future__ import annotations

import os
import pathlib
import re
from functools import lru_cache

_STORY_READ_ROOTS = (
    ("docs/development/stories", "S-*.md"),
    ("docs/development/native", "*.md"),
)

# Native story drafts name their key explicitly (`- **Story key:** 1-1-slug`);
# the title line is prose (`# Story 1.1: …`) and key extraction from it yields
# junk, so the explicit field wins when present.
_STORY_KEY_FIELD_RE = re.compile(
    r"\*\*Story key:\*\*\s*([A-Za-z0-9][A-Za-z0-9._-]*)", re.IGNORECASE)

def _iter_story_files(root: str):
    """Story files across the methodology + Option A native roots (sorted)."""
    from . import guard as _guard
    _STORY_READ_ROOTS = _guard._STORY_READ_ROOTS
    pathlib = _guard.pathlib
    for rel, pattern in _STORY_READ_ROOTS:
        base = pathlib.Path(root) / rel
        if not base.is_dir():
            continue
        for f in _sorted_paths(base.glob(pattern)):
            if f.name.startswith("_") or not f.is_file():
                continue
            yield f

def _sorted_paths(paths):
    """Sort paths by the documented path-parts order (state.path_sort_key)."""
    from . import state as _state
    return sorted(paths, key=_state.path_sort_key)


def _record_glob(directory: pathlib.Path, pattern: str) -> list[pathlib.Path]:
    """One directory listing asked once per frozen read operation (E-305).

    The chain validator lists the same record directories for every story it
    checks: on this tree one commit-gate story check ran 48 `Path.glob` calls
    over four directory/pattern pairs (`quality/QR-*.md`,
    `development/stories/S-*.md`, `development/SP-*.md`,
    `development/IR-*.md`), re-listing a tree the batch has frozen. Inside
    `freshness.batch()` the sorted path tuple is cached under the directory and
    pattern; outside a batch `batch_cache` hands back a fresh dict every call,
    so every ask lists the directory again and a new record is seen at once.
    Every caller gets its OWN list (the copy rule E-297): the scan result is a
    tuple and the answer is a fresh list, so one caller's mutation cannot
    rewrite the next answer.
    """
    from . import freshness as _freshness
    cache = _freshness.batch_cache("record_glob")
    key = (str(directory), pattern)
    hit = cache.get(key)
    if hit is not None:
        return list(hit)
    found = tuple(directory.glob(pattern))
    cache[key] = found
    return list(found)


# A story names the sprint it belongs to (`- **Sprint:** SP-001`); an SP record
# names its IR, an IR its experiment. The id may carry further numeric segments
# (a date-named record, `SP-2026-01-15` / `IR-2026-09-28`).
_SP_REF_RE = re.compile(r"\bSP-(\d+(?:-\d+)*)\b", re.IGNORECASE)
_IR_REF_RE = re.compile(r"\bIR-(\d+(?:-\d+)*)\b", re.IGNORECASE)
_E_REF_RE = re.compile(r"\bE-(\d+(?:-\d+)*)\b", re.IGNORECASE)

@lru_cache(maxsize=512)
def _first_heading(text: str) -> str:
    """A record's identity line (`# Sprint: SP-001 — …`) or "" when it has none.

    Pure in the text, and asked over the same record once per story that is
    checked against it (E-300): parsed once, and the value is an immutable str
    so the memo hands every caller the same object safely."""
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            return line
    return ""

def _record_id_token(match: "re.Match[str]") -> "re.Pattern[str]":
    """Regex matching the SAME record id a document references, zero-pad tolerant.

    Segment-wise on purpose. `SP-9` must still find `SP-009.md` (the record
    convention zero-pads, story rows often don't), but `SP-2026-01-15` must NOT
    find `SP-2026-11-02` — a leading-number-only match let ANY sprint of the
    same year satisfy a story's reference, so the SP gate could pass with the
    wrong record and no January record at all (found by the 2026-10-01 scratch
    run of sprint-planning, whose SKILL named the record `SP-{date}`).
    """
    from . import guard as _guard
    re = _guard.re
    kind = match.group(0).split("-", 1)[0]
    segs = [s.lstrip("0") or "0" for s in match.group(1).split("-")]
    body = "-".join(rf"0*{re.escape(s)}" for s in segs)
    return re.compile(rf"\b{re.escape(kind)}-{body}\b", re.IGNORECASE)

# A record DECLARES its subject in a labelled field or table row, never in prose:
# `scripts/sync-story-qr.py` calls the `| Story |` row "the fact" it trusts, and
# `scripts/create-qr-record.py` writes exactly that row; the QR/PR templates write
# `- **Story:**` / `- **Stories:**`. A declaration's indented continuation lines
# belong to it — the SP template lists its story keys as sub-bullets under
# `- **Stories:**`.
_SUBJECT_LABEL_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?:[-*][ \t]+)?\|?[ \t]*\*{0,2}"
    r"(?P<label>stor(?:y|ies)|story key|story keys|native story|target)"
    r"\*{0,2}[ \t]*[:|]",
    re.IGNORECASE)

# Story identifiers a declaration may use: the methodology key (`S-001`,
# `S-001-slug`) or the native key (`1-1-slug`). `.md` paths are reduced to stems.
_DECLARED_KEY_RE = re.compile(
    r"\b(?:S-\d+(?:-[a-z0-9-]+)?|\d+-\d+-[a-z][a-z0-9-]*)\b", re.IGNORECASE)
_DECLARED_PATH_RE = re.compile(r"[\w./\\-]*[A-Za-z0-9_-]+\.md")

def _names_in(text: str) -> set[str]:
    """Story keys / path stems appearing in a bare text (heading, id line).

    Pure in the text, and the chain gate asks it about the SAME heading and
    filename once per (story, record) pair: 336 asks over 90 distinct strings in
    one check on this tree (E-302). The regex scan is done once per text and
    every caller gets its OWN set, because `_declaration_names` unions into the
    answer (`names |= ...`) and one shared mutable set would let the first
    caller rewrite every later answer (the copy rule E-297).
    """
    return set(_names_in_of(text))


@lru_cache(maxsize=512)
def _names_in_of(text: str) -> frozenset[str]:
    """The cached scan `_names_in` copies (keyed by the whole text)."""
    from . import guard as _guard
    _DECLARED_KEY_RE = _guard._DECLARED_KEY_RE
    _DECLARED_PATH_RE = _guard._DECLARED_PATH_RE
    pathlib = _guard.pathlib
    names = {k.lower() for k in _DECLARED_KEY_RE.findall(text)}
    names |= {pathlib.PurePosixPath(p.replace("\\", "/")).stem.lower()
              for p in _DECLARED_PATH_RE.findall(text)}
    return frozenset(names)

def _declared_story_names(text: str) -> set[str]:
    """Story keys/paths a record DECLARES as its subject (never a prose mention).

    The answer is a pure function of the text, and one read operation asks it
    about the same record once per story it is checked against: 136 asks over 16
    records in this project's commit gate (E-297). It is parsed once per text
    here, and each caller still gets its OWN set — a memo that handed back one
    mutable set would let the first caller's `|=` edit every later answer.
    """
    return set(_declaration_names(text))


@lru_cache(maxsize=256)
def _declaration_names(text: str) -> frozenset[str]:
    """`_declared_story_names`, parsed once per text (the cached form)."""
    from . import guard as _guard
    _SUBJECT_LABEL_RE = _guard._SUBJECT_LABEL_RE
    _names_in = _guard._names_in
    names: set[str] = set()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = _SUBJECT_LABEL_RE.match(line)
        if not m:
            continue
        names |= _names_in(line[m.end():])
        indent = len(m.group("indent"))
        for nxt in lines[i + 1:]:
            if not nxt.strip() or len(nxt) - len(nxt.lstrip()) <= indent:
                break
            names |= _names_in(nxt)
    return frozenset(names)

def _declaration_covers(names: set[str], story_key: str, story_stem: str) -> bool:
    """True when a declaration names this story (its key or its file stem)."""
    if story_key.lower() in names or story_stem.lower() in names:
        return True
    # A bare `S-060` declaration covers `S-060-scope-guard-hermeticity.md`.
    return any(story_stem.lower().startswith(f"{n}-") for n in names)

def _story_units(root: str) -> dict:
    """Index story records by the ONE work unit each identity names.

    A generated methodology record and the native story it mirrors are ONE
    work unit — in either layout: an `S-NNN.md` story under
    `docs/development/stories`, or an Option A native draft under
    `docs/development/native` whose only runnable id is the record's. The
    record's `| Native Story |` declaration names the story; the run is keyed
    on the native id when it has one, otherwise on the record's id, while the
    native story always owns the unit's lifecycle (status/tier).

    Two surfaces decide that identity — the session offer and
    `workflow.py adopt` — and a second copy of the rule is how they drift
    (E-008/E-062/E-252). Matching goes through `_declaration_covers`, so a bare
    `S-013` covers `S-013-title.md` exactly as in the commit and QR gates.

    Returns:
      entries: runnable records only — `[(path, text, canonical_id, is_record)]`
      unit_of: `{alias: run_id}` for every id AND stem, lowercase
      unit_ids: `{run_id: {every alias naming it}}` (native draft aliases too)
      unit_entry: `{run_id: (path, text, key, is_record)}` — the lifecycle file

    ONE build per read operation. The map is a whole-corpus index — it reads
    every story file — and the commit gate asked it once per story: 16 stories
    built it 19 times inside one hook, ~14.5ms each, because each caller needs
    the same snapshot (E-285). It now joins the `freshness` batch contract the
    rest of the engine already follows (the record walk, the id index, the git
    reads): inside one read operation the story tree is frozen and the map is
    built once; outside one every call rebuilds, so a writer that edits a story
    never reads an index of the tree as it was before the edit.
    """
    from . import freshness as _freshness
    cache = _freshness.batch_cache("story_units")
    # One project, one key: the commit gate asks with the root it was given and
    # the chain validator with `os.path.abspath(root)`, so `.` and the absolute
    # path built the same 16-entry map twice inside one frozen read operation
    # (E-302). Spelling names the filesystem entry, not the tree.
    key = os.path.abspath(str(root))
    cached = cache.get(key)
    if cached is not None:
        return cached
    built = _build_story_units(root)
    cache[key] = built
    return built


def _build_story_units(root: str) -> dict:
    from . import guard as _guard
    from . import state as _state

    all_entries: list[tuple[pathlib.Path, str, str, bool]] = []
    for path in _iter_story_files(root):
        try:
            text = _guard._chain_text(path)
        except OSError:
            continue
        sid = _state.record_id_of_stem(path.stem)
        key = sid or _story_key_of(text, path)
        if not key:
            continue
        all_entries.append((path, text, key, _guard._is_methodology_record(text)))

    # A run can only be keyed on a record id; native drafts are lifecycle
    # sources, never runnable identities of their own.
    entries = [e for e in all_entries if _state.record_id_of_stem(e[0].stem)]

    def aliases(entry) -> set[str]:
        names = {entry[0].stem.lower(), entry[2].lower()}
        # A native story also names its own key (`- **Story key:** 1-1-slug`)
        # and a QR may declare that spelling. Without the alias a QR naming the
        # key covered the native through the forward hop but still denied the
        # record beside it — one unit, one spelling short.
        m = _guard._STORY_KEY_FIELD_RE.search(entry[1])
        if m:
            names.add(m.group(1).strip().lower())
        return names

    def native_for(names: set[str]):
        for entry in all_entries:
            if entry[3]:
                continue
            if _declaration_covers(names, entry[2], entry[0].stem):
                return entry
        return None

    unit_of: dict[str, str] = {}
    unit_ids: dict[str, set[str]] = {}
    unit_entry: dict[str, tuple] = {}

    # Mirror records onto their native unit FIRST, so a record alias can never
    # be left pointing at the record itself and then shadowed by setdefault.
    for entry in entries:
        if not entry[3]:
            continue
        target = native_for(_declared_story_names(entry[1]))
        if target is None:
            run_id = entry[2]
            lifecycle = entry
            names = aliases(entry)
        else:
            target_id = _state.record_id_of_stem(target[0].stem)
            # An S-native story names the run; an Option A native draft has no
            # record id, so the record that mirrors it stays the run identity
            # while the draft owns the lifecycle.
            run_id = target_id or entry[2]
            lifecycle = target
            names = aliases(entry) | aliases(target)
        uid = run_id.lower()
        unit_entry[uid] = lifecycle
        unit_ids.setdefault(uid, set()).update(names)
        for alias in names:
            unit_of[alias] = run_id

    # Everything not mirrored is its own unit: a native story, or a record
    # whose declaration names no file (an orphan record still needs a unit).
    for entry in entries:
        if unit_of.get(entry[2].lower()) not in (None, entry[2]):
            continue
        uid = entry[2].lower()
        unit_entry.setdefault(uid, entry)
        unit_ids.setdefault(uid, set()).update(aliases(entry))
        for alias in aliases(entry):
            unit_of.setdefault(alias, entry[2])

    return {"entries": entries, "unit_of": unit_of,
            "unit_ids": unit_ids, "unit_entry": unit_entry}

@lru_cache(maxsize=256)
def _record_cover_names(text: str, path_name: str) -> frozenset[str]:
    """The names a record's identity covers, assembled once per (text, filename).

    `_record_covers_story` asks the same record about every story: one commit
    gate made 136 asks over 16 records on this tree (2026-12-16). The declaration,
    heading and filename scans were each memoised (E-297, E-300, E-302), but the
    union of the three was rebuilt and copied on every story. Keyed on the whole
    text and the filename the answer is exact, and the frozen set is only read
    by `_declaration_covers`; public name readers still hand out fresh sets.
    """
    from . import guard as _guard
    _declared_story_names = _guard._declared_story_names
    _first_heading = _guard._first_heading
    _names_in = _guard._names_in
    return frozenset(_declared_story_names(text)
                     | _names_in(_first_heading(text))
                     | _names_in(path_name))


def _record_covers_story(text: str, path: pathlib.Path, story_key: str,
                         story_stem: str) -> bool:
    """A record covers a story when it DECLARES it or its identity names it.

    Never when the story key merely appears somewhere in the body: the shipped
    QR-015 named 1-1-bench-in-ci only inside a regression note about a moved
    test path, and that mention alone counted as the story's quality record
    (2026-10-01 audit of the same looseness fixed for SP ids).
    """
    from . import guard as _guard
    _declaration_covers = _guard._declaration_covers
    names = _record_cover_names(text, path.name)
    return _declaration_covers(names, story_key, story_stem)

def _story_key_of(content: str, path: pathlib.Path) -> str:
    """The story key for a story file: explicit field, then title, then slug,
    then filename stem. Every caller needs the same precedence."""
    from . import guard as _guard
    _STORY_KEY_FIELD_RE = _guard._STORY_KEY_FIELD_RE
    extract_story_key_from_content = _guard.extract_story_key_from_content
    re = _guard.re
    m = _STORY_KEY_FIELD_RE.search(content)
    if m:
        return m.group(1).strip()
    key = extract_story_key_from_content(content)
    if key:
        return key
    m = re.search(r"(\d+-\d+-[a-z][a-z0-9-]+)", content, re.IGNORECASE)
    if m:
        return m.group(1)
    return path.stem

def _story_paths_for_keys(root: str, keys: "list[str]") -> dict[str, str]:
    """Map each missing story key to its project-relative file path.

    A remedy the gate prints must name the file the operator actually has, not
    a literal ``S-XXX`` placeholder — the observed E-028 session hand-substituted
    the path (and then the script path failed too). Reuses ``_iter_story_files``
    and ``_story_key_of`` so the mapping is the SAME precedence the gate itself
    matched the story by; a key that resolves to nothing is left out (the caller
    falls back to the key).
    """
    from . import guard as _guard
    _iter_story_files = _guard._iter_story_files
    _story_key_of = _guard._story_key_of
    pathlib = _guard.pathlib
    wanted = set(keys)
    found: dict[str, str] = {}
    if not wanted:
        return found
    base = pathlib.Path(root)
    for story_file in _iter_story_files(root):
        try:
            content = _guard._chain_text(story_file)
        except OSError:
            continue
        key = _story_key_of(content, story_file)
        if key in wanted and key not in found:
            try:
                found[key] = story_file.relative_to(base).as_posix()
            except ValueError:
                found[key] = story_file.as_posix()
    return found

def _unit_id_for(unit_of: dict[str, str], story_key: str, stem: str) -> str:
    """Resolve a story to its work unit by any identity it is known under.

    ``_story_key_of`` prefers a story's declared ``Story key`` — a Turkish slug
    for the native stories cloud-mail ships — while ``_story_units`` keys the
    unit on the file's ``S-NNN`` id. Looking up only the declared key split the
    pair apart and false-denied four done stories, so try both spellings and
    their canonical ids.
    """
    from . import state as _state
    for candidate in (story_key, stem):
        for spelling in (candidate.lower(),
                         _state.canonical_record_id(candidate).lower()):
            run_id = unit_of.get(spelling)
            if run_id is not None:
                return run_id
    return story_key

def _methodology_mirror_map(root: str) -> dict[str, str]:
    """Native story alias -> the methodology record key that mirrors it.

    A convenience view over `_story_units`: every alias a unit is known by
    (native stem, canonical id, record id) maps to the record that mirrors it.
    The gates read `_story_units` directly so that a QR naming EITHER spelling
    covers the pair; this map remains for callers that need the record side.

    E-032: the commit gate originally read this link only native -> record, so
    a QR covering the record left the mirrored native story looking unrecorded.
    """
    units = _story_units(root)
    record_of_unit: dict[str, str] = {}
    for entry in units["entries"]:
        if not entry[3]:
            continue
        unit_id = units["unit_of"].get(entry[2].lower(), entry[2])
        record_of_unit.setdefault(unit_id.lower(), entry[0].stem)
    if not record_of_unit:
        return {}
    out: dict[str, str] = {}
    for alias, unit_id in units["unit_of"].items():
        rec_key = record_of_unit.get(unit_id.lower())
        if rec_key:
            out.setdefault(alias, rec_key)
    return out

def _denial_names(units: dict, first_by_unit: dict[str, str],
                  denied_stems: set[str]) -> list[str]:
    """Name each denied work unit once, after its lifecycle file.

    A unit's denial names the file the operator must act on. When the lifecycle
    file (the native story) is itself one of the denied files it is the right
    name, and it does not depend on scan order: a record sorting before its
    native used to make the denial name the generated record, and the QR remedy
    then pointed `create-qr-record.py` at the record instead of the story. When
    only the mirrored record is done (the native is still `review`), the record
    is the denied file and keeps its own name.
    """
    out: list[str] = []
    for unit_id, first_key in first_by_unit.items():
        lifecycle = units["unit_entry"].get(unit_id.lower())
        if lifecycle is not None and lifecycle[0].stem.lower() in denied_stems:
            out.append(_story_key_of(lifecycle[1], lifecycle[0]))
        else:
            out.append(first_key)
    return out

def _find_done_stories_without_record(root: str, record_glob: str, record_dir: str,
                                      require_sp_ref: bool = False,
                                      min_tier: int = 1) -> list[str]:
    """Find stories with Status: done that lack a record of the given type.

    Args:
        record_glob: glob for record files (e.g. 'QR-*.md', 'SP-*.md').
        record_dir: directory to scan (project-relative, e.g. 'docs/quality').
        require_sp_ref: only check stories that reference an SP record.
        min_tier: only check stories at or above this rigor tier. Tier 1/2
            stories intentionally skip the IR/SP/PR planning chain; the tier
            is read from the story's own `- **Rigor Tier:**` field.

    Returns list of story keys (e.g. '1-2-user-auth' or 'S-001') missing the record.
    """
    from . import guard as _guard
    _SP_REF_RE = _guard._SP_REF_RE
    _declaration_covers = _guard._declaration_covers
    _declared_story_names = _guard._declared_story_names
    _first_heading = _guard._first_heading
    _iter_story_files = _guard._iter_story_files
    _record_id_token = _guard._record_id_token
    _story_key_of = _guard._story_key_of
    pathlib = _guard.pathlib
    story_status = _guard.story_status
    from .config import story_rigor_tier
    rec_dir = pathlib.Path(root) / record_dir

    # Collect all record content to search for story references.
    # rec_id_texts holds what counts as a record's OWN identity — its filename
    # plus its heading line, never its body — for the SP numeric-id match;
    # rec_content is the plain concatenation the story-key search reads.
    rec_id_texts: list[str] = []
    rec_names: set[str] = set()
    if rec_dir.is_dir():
        for rec_file in rec_dir.glob(record_glob):
            try:
                text = _guard._chain_text(rec_file)
            except OSError:
                continue
            rec_id_texts.append(rec_file.name)
            rec_id_texts.append(_first_heading(text))
            rec_names |= _declared_story_names(text)

    missing: list[str] = []
    first_by_unit: dict[str, str] = {}
    denied_stems: set[str] = set()
    units: dict | None = None
    unit_of: dict[str, str] | None = None
    for story_file in _iter_story_files(root):
        try:
            content = _guard._chain_text(story_file)
        except OSError:
            continue
        if story_status(content) != "done":
            continue
        if story_rigor_tier(content) < min_tier:
            continue
        sp_ref = None
        if require_sp_ref:
            # Only check stories that reference an SP record
            sp_ref = _SP_REF_RE.search(content)
            if not sp_ref:
                continue
        story_key = _story_key_of(content, story_file)
        # Identity, not prose: some record of this kind must DECLARE the story
        # (a `Story`/`Stories` field or table row, or the SP template's Stories
        # list). A body mention used to be enough — see _record_covers_story.
        if _declaration_covers(rec_names, story_key, story_file.stem):
            continue
        # Forward hop, and the fallback for a native story outside the scanned
        # roots: when this file DECLARES a subject and a record of this kind
        # covers that declaration, the file is covered (E-032's original
        # direction).
        if any(_declaration_covers(rec_names, n, n)
               for n in _declared_story_names(content)):
            continue
        # A generated methodology record and the native story it mirrors are
        # ONE work unit. Ask the one unit reader for every alias it binds (the
        # record's id and the native's stem/key) instead of re-deriving the hop
        # in each direction. E-032 fixed one direction; a bare `S-060` on one
        # side and `S-060-slug.md` on the other still false-denied the pair.
        # `_declaration_covers` supplies the bare-id prefix rule, so either
        # spelling covers the unit.
        if units is None:
            units = _story_units(root)
            unit_of = units["unit_of"]
        unit_id = _unit_id_for(unit_of, story_key, story_file.stem)
        aliases = units["unit_ids"].get(unit_id.lower(), set())
        aliases |= {story_key.lower(), story_file.stem.lower()}
        if any(_declaration_covers(rec_names, alias, alias)
               for alias in aliases):
            continue
        # SP records may be referenced by ID even when the story key isn't in
        # content. ID equality is NUMERIC and SEGMENT-WISE (SP-9 == SP-009 —
        # the record-name convention zero-pads while the story row often
        # doesn't; a string match false-denied every padded record, fikir
        # deep-check 2026-10-01) and the id must appear in some record's own
        # IDENTITY — its filename or heading — never merely in a body: a bare
        # substring check let SP-12 match SP-123's name (different sprint!), a
        # leading-number-only check let SP-2026-01-15 match SP-2026-11-02 (same
        # year), and a body-wide check let record N's "SP-002 opens next …"
        # mention satisfy sprint 2's stories before their record existed
        # (2026-10-01 second-sprint run; the shipped records really do carry
        # forward references like "carried to SP-004").
        if sp_ref is not None:
            sp_token = _record_id_token(sp_ref)
            if any(sp_token.search(entry) for entry in rec_id_texts):
                continue
        # ONE work unit, one denial (E-032's Known Gap): the done record and
        # the done native it mirrors are the same unit, so the gate counts
        # units, not files. `_denial_names` resolves the display name after the
        # loop, so it does not depend on which file the scan reached first.
        denied_stems.add(story_file.stem.lower())
        first_by_unit.setdefault(unit_id, story_key)
    return _denial_names(units or {"unit_entry": {}}, first_by_unit, denied_stems)

def _find_done_stories_without_qr(root: str) -> list[str]:
    """Find stories with Status: done that lack a QR record."""
    from . import guard as _guard
    _find_done_stories_without_record = _guard._find_done_stories_without_record
    return _find_done_stories_without_record(root, "QR-*.md", "docs/quality")

def _find_done_stories_without_pr(root: str) -> list[str]:
    """Find stories with Status: done that lack a PR record.

    Restored: the deploy gate (Gate 4) calls this when include_pr is set;
    commit 48ed1f2 dropped the definition while the call site survived,
    raising NameError at deploy time.

    Tier 1/2 stories skip the production-readiness chain by policy; Tier 3
    keeps it. The tier is read from the story itself (default Tier 3), so a
    legacy story without the field is still checked.
    """
    from . import guard as _guard
    _find_done_stories_without_record = _guard._find_done_stories_without_record
    return _find_done_stories_without_record(root, "PR-*.md", "docs/development",
                                             min_tier=3)

def _find_done_stories_without_sp(root: str) -> list[str]:
    """Find stories with Status: done that reference an SP but lack SP record.

    Only Tier 3 stories require the sprint-planning record; Tier 1/2 skip the
    IR→SP chain by policy (the tier field is the operator's public risk claim).
    """
    from . import guard as _guard
    _find_done_stories_without_record = _guard._find_done_stories_without_record
    return _find_done_stories_without_record(root, "SP-*.md", "docs/development",
                                             require_sp_ref=True, min_tier=3)

def _find_done_stories_without_ir(root: str) -> list[str]:
    """Find done stories when no IR record exists (Kapi 1 gate bypassed).

    IR is a project-level readiness record — if ANY done stories exist but
    NO IR records exist in docs/development/, the readiness gate was skipped.
    Returns list of story keys if IR is missing, empty list if IR exists.
    """
    from . import guard as _guard
    _iter_story_files = _guard._iter_story_files
    _story_key_of = _guard._story_key_of
    pathlib = _guard.pathlib
    story_status = _guard.story_status
    from .config import story_rigor_tier
    dev_dir = pathlib.Path(root) / "docs" / "development"

    # Check if ANY IR record exists
    has_ir = False
    if dev_dir.is_dir():
        for ir_file in _record_glob(dev_dir, "IR-*.md"):
            if ir_file.name.startswith("_"):
                continue
            has_ir = True
            break
    if has_ir:
        return []  # IR gate was evaluated — OK

    # No IR records exist — check if there are done stories
    units: dict | None = None
    unit_of: dict[str, str] | None = None
    first_by_unit: dict[str, str] = {}
    denied_stems: set[str] = set()
    for story_file in _iter_story_files(root):
        try:
            content = _guard._chain_text(story_file)
        except OSError:
            continue
        if story_status(content) != "done":
            continue
        if story_rigor_tier(content) < 3:
            continue
        # ONE work unit, one denial (E-032's Known Gap): a done native story
        # and the done record that mirrors it are the same unit, so the IR
        # gate must not count them as two stories.
        key = _story_key_of(content, story_file)
        if units is None:
            units = _story_units(root)
            unit_of = units["unit_of"]
        unit_id = _unit_id_for(unit_of, key, story_file.stem)
        denied_stems.add(story_file.stem.lower())
        first_by_unit.setdefault(unit_id, key)
    return _denial_names(units or {"unit_entry": {}}, first_by_unit, denied_stems)

def _unit_declaration_aliases(root: str, content: str, rel_path: str,
                              units: dict | None = None) -> set[str]:
    """Every alias (lowercase) of the work unit the given file belongs to.

    The chain gate reads one file at a time, but a generated methodology record
    and the native story it mirrors are ONE unit (E-032). Asking `_story_units`
    — the same reader the session offer, `adopt` and the record-chain gate use —
    keeps a single coverage rule across surfaces instead of re-deriving it from
    the file's prose (E-008/E-062/E-252).

    `units` lets a caller that asks about MANY files build the index once. That
    is not a second rule, just a batch: the one caller that passes it
    (sync-story-qr) builds it at the top of the same call, so the index always
    describes the tree being asked about.
    """
    path = pathlib.Path(rel_path)
    key = _story_key_of(content, path)
    if units is None:
        units = _story_units(root)
    unit_id = _unit_id_for(units["unit_of"], key, path.stem)
    aliases = set(units["unit_ids"].get(unit_id.lower(), set()))
    aliases |= {key.lower(), path.stem.lower()}
    aliases |= {n.lower() for n in _declared_story_names(content)}
    return aliases

def _board_key_identity(content: str, path: pathlib.Path) -> str:
    """A story file's own identity for board-key resolution.

    Deliberately NOT ``_story_key_of``'s last fallback (an ``N-N-slug`` anywhere
    in the body): a METHODOLOGY record names its subject by label, so a slug in
    its prose is a mention, not an identity. Measured while closing E-046 — a
    record whose regression note named a since-renamed story resolved that
    board key by itself, and the phantom read as covered. The story gate keeps
    the wider precedence because it validates story files, where a draft may
    carry its key only in the body.
    """
    from . import guard as _guard
    _STORY_KEY_FIELD_RE = _guard._STORY_KEY_FIELD_RE
    extract_story_key_from_content = _guard.extract_story_key_from_content
    m = _STORY_KEY_FIELD_RE.search(content)
    if m:
        return m.group(1).strip()
    return extract_story_key_from_content(content) or path.stem

def board_story_keys_without_records(root: str) -> list[str]:
    """Sprint-board story keys that resolve to no story record.

    Every chain rule in this module starts from a story FILE
    (``_iter_story_files``) and looks outward, so a key the board carries with
    no story behind it is invisible to all of them. Measured 2026-10-15 on a
    board carrying ``9-9-ghost-story-that-does-not-exist``: the gates returned
    nothing, ``check-methodology.sh`` never printed the key, and the only trace
    was an in-progress count one too high — a nudge to go verify records for a
    story that does not exist. CHECK 6's opening comment had promised this hunt
    ("stories in sprint-status that lack methodology records") since the
    counting was written; nothing implemented it.

    A key resolves when a story file is NAMED by it (``_board_key_identity``: the
    explicit field, the title, else the filename) or when a record DECLARES it —
    the vocabulary the write-time gates use, where a prose mention deliberately
    does not count (``_record_covers_story``).

    Keys still in ``backlog`` are exempt: the board template defines backlog as
    "Story only exists in epic file", so those keys are planned work without a
    story record yet, not phantoms. The check applies from ready-for-dev upward.
    """
    from . import guard as _guard
    _board_key_identity = _guard._board_key_identity
    _chain_text = _guard._chain_text
    _iter_story_files = _guard._iter_story_files
    _record_covers_story = _guard._record_covers_story
    state_mod = _guard.state_mod
    from .config import MAX_STORY_COUNT  # noqa: PLC0415 — same bound as the gate

    summary = state_mod.sprint_summary(root)
    if not summary.get("found"):
        return []  # no board: there are no keys to resolve
    stories = summary.get("stories", {})
    keys: list[str] = sorted(
        key for key, status in stories.items() if status != "backlog"
    )
    if not keys:
        return []
    wanted = {k.lower() for k in keys}
    resolved: set[str] = set()
    seen = 0
    for story_file in _iter_story_files(root):
        seen += 1
        if seen > MAX_STORY_COUNT:  # Bounds check (MEDIUM #11)
            break
        try:
            content = _chain_text(story_file)
        except OSError:
            continue
        identity = _board_key_identity(content, story_file).lower()
        if identity in wanted:
            resolved.add(identity)
        if story_file.stem.lower() in wanted:
            resolved.add(story_file.stem.lower())
        for candidate in keys:
            if candidate.lower() in resolved:
                continue
            if _record_covers_story(content, story_file, candidate, candidate):
                resolved.add(candidate.lower())
    return [k for k in keys if k.lower() not in resolved]

def _validate_methodology_chain(content: str, rel_path: str, root: str = "") -> tuple[bool, str]:
    """Validate that the methodology chain is intact for a story file.

    Checks:
    - If story status is 'done', QR record must exist
    - If story status is 'review', methodology record must exist
    - If story references SP-XXX, SP record must exist
    - If story references SP-XXX, SP must reference IR which must reference E (backreference chain)
    - Every AC must reference an approved experiment E-NNN

    Returns (is_valid, reason).
    """

    # Bind guard dependencies at call time to preserve existing patch seams.
    from . import guard as _guard
    _E_REF_RE = _guard._E_REF_RE
    _IR_REF_RE = _guard._IR_REF_RE
    _SP_REF_RE = _guard._SP_REF_RE
    _STORY_KEY_FIELD_RE = _guard._STORY_KEY_FIELD_RE
    _chain_text = _guard._chain_text
    _cited_experiment_problem = _guard._cited_experiment_problem
    _dangling_test_problem = _guard._dangling_test_problem
    _declaration_covers = _guard._declaration_covers
    _declared_story_names = _guard._declared_story_names
    _first_heading = _guard._first_heading
    _is_methodology_record = _guard._is_methodology_record
    _parse_ac_metadata = _guard._parse_ac_metadata
    _plugin_script_cmd = _guard._plugin_script_cmd
    _record_covers_story = _guard._record_covers_story
    _record_id_token = _guard._record_id_token
    _story_key_of = _guard._story_key_of
    extract_story_key_from_content = _guard.extract_story_key_from_content
    os = _guard.os
    pathlib = _guard.pathlib
    re = _guard.re
    repo_root = _guard.repo_root
    story_status = _guard.story_status
    from .config import (MAX_DUPLICATE_CHECK_RECORDS, MAX_STORY_COUNT,
                         status_expects_review,
                         story_rigor_label, story_rigor_tier)

    issues = []
    if not root:
        root = repo_root({})
    root = os.path.abspath(root)

    # Extract story status via the shared reader (field form or bridge
    # table row). Line-start anchored so indented YAML 'status:' keys never
    # match (same rationale as _validate_story_metadata).
    status = story_status(content)
    if not status:
        return True, ""  # No status = not a story file

    # Story key, the shared precedence MINUS the filename fallback: the explicit
    # `- **Story key:** …` field first (a native draft's `# Story 1.1: …` title
    # used to be read as the key "1.1:", so the gate then hunted a QR record for
    # `1.1:` and a correctly-declared native story could never satisfy it), then
    # the title, then an N-N-slug anywhere, then the path. An S-record generated
    # by create-methodology-record.py has none of those, and skipping it here is
    # deliberate: this function validates STORY files, and widening it to the
    # generated records is a separate decision (they carry a `| Sprint Ref |`
    # claim, not a story's own `Sprint:` field).
    story_key = ""
    m_key = _STORY_KEY_FIELD_RE.search(content)
    if m_key:
        story_key = m_key.group(1).strip()
    if not story_key:
        story_key = extract_story_key_from_content(content)
    story_stem = pathlib.Path(rel_path).stem
    if not story_key and _is_methodology_record(content):
        # A generated record names its subject by label; a slug in its prose is
        # a mention, not an identity — the rule `_board_key_identity` applies.
        # Reading the prose here validated a record only when it HAPPENED to
        # quote an `N-N-slug`, then denied it under that slug while the record
        # gate already called the same unit covered (measured on a record whose
        # notes named a since-renamed story). Its own id is its identity.
        from . import state as _state
        story_key = _state.record_id_of_stem(story_stem)
    if not story_key:
        key_match = re.search(r"(\d+-\d+-[a-z][a-z0-9-]+)", content, re.IGNORECASE)
        if key_match:
            story_key = key_match.group(1)
    if not story_key:
        key_match = re.search(r"(\d+-\d+-[a-z][a-z0-9-]+)", rel_path, re.IGNORECASE)
        if key_match:
            story_key = key_match.group(1)
    if not story_key:
        return True, ""

    # Rigor tier: the story's own declaration of how much ceremony its risk
    # justifies. Tier 1 (trivial/doc/hotfix) needs QR + regression only;
    # Tier 2 (feature/refactor) adds the story record + AC + unit tests;
    # Tier 3 (probabilistic/security/core/ML) keeps the full chain. Absent
    # means Tier 3, so no legacy story loses a gate. Every refusal below is
    # CONDITIONED on that tier, so each one names it: an operator holding a
    # Tier 2 story denied for a missing SP record was told a rule applied but
    # not which risk claim put it in scope.
    tier = story_rigor_tier(content)
    tier_label = story_rigor_label(content)

    # Check 1: If status is 'done', QR record must exist.
    # ponytail: read each QR file at most once per story write — the chain
    # cache below keeps (mtime_ns, size) so repeated writes don't re-read
    # unchanged records.
    if status == "done":
        qr_dir = pathlib.Path(root) / "docs" / "quality"
        if qr_dir.is_dir():
            # Look for QR record that references this story. A generated record
            # is covered through its unit's aliases (native stem/key and its own
            # id) rather than its single derived key: the record gate already
            # resolves the hop that way, and re-deriving it here made the two
            # surfaces disagree (E-032).
            unit_aliases = (_unit_declaration_aliases(root, content, rel_path)
                            if _is_methodology_record(content) else set())
            found_qr = False
            count = 0
            for qr_file in _record_glob(qr_dir, "QR-*.md"):
                count += 1
                if count > MAX_DUPLICATE_CHECK_RECORDS:  # Bounds check (MEDIUM #11)
                    break
                try:
                    qr_content = _chain_text(qr_file)
                    if _record_covers_story(qr_content, qr_file, story_key,
                                            story_stem):
                        found_qr = True
                        break
                    if unit_aliases and any(
                            _declaration_covers(unit_aliases, alias, alias)
                            for alias in _declared_story_names(qr_content)):
                        found_qr = True
                        break
                except OSError:
                    pass
            if not found_qr:
                from .utils import plugin_project_cmd
                story_abs = str(pathlib.Path(root) / rel_path)
                issues.append(
                    f"Story status is 'done' but no QR record found for {story_key}. "
                    f"A QR covers a story only when it DECLARES it (a `| Story | … |` "
                    f"row or a `- **Story:** …` field) — a mention in the body is "
                    f"not a record. Binding rule: {tier_label}. Run: "
                    f"{plugin_project_cmd('scripts/create-qr-record.py', root, '--story', story_abs)}"
                )

    # Check 2: If status is 'review', methodology record must exist.
    # Self-evident records skip the peer hunt: a file that IS a generated
    # methodology record (title `# Methodology Record:` or a `| Native
    # Story |` field row) cannot lack one — hunting peers for it only
    # matched on coincidence (a debug log quoting the slug). Native-shaped
    # drafts without record markers are still hunted exactly as before.
    if status_expects_review(status) and tier >= 2 and not _is_methodology_record(content):
        meth_dir = pathlib.Path(root) / "docs" / "development" / "stories"
        if meth_dir.is_dir():
            # S-014 fix (E-010, GATE-OK-E-010-44abfab68a12b8b4f46ba8984dfa3f89):
            # exclude the story file itself from the methodology search. The
            # story mentions its own key, so without this check, the glob
            # trivially matched and the methodology check false-positived.
            target_name = pathlib.Path(rel_path).name
            found_meth = False
            count = 0
            for meth_file in _record_glob(meth_dir, "S-*.md"):
                count += 1
                if count > MAX_STORY_COUNT:  # Bounds check (MEDIUM #11)
                    break
                if meth_file.name == target_name:
                    continue
                try:
                    meth_content = _chain_text(meth_file)
                    if _record_covers_story(meth_content, meth_file, story_key,
                                            story_stem):
                        found_meth = True
                        break
                except OSError:
                    pass
            if not found_meth:
                from .utils import plugin_project_cmd
                story_abs = str(pathlib.Path(root) / rel_path)
                issues.append(
                    f"Story status is '{status}' but no methodology record found for {story_key}. "
                    f"A record covers a story when it declares it (`| Native Story | … |` "
                    f"or a Story field) or its own title/filename names it. "
                    f"Binding rule: {tier_label}. "
                    f"Run: {plugin_project_cmd('scripts/create-methodology-record.py', root, '--story', story_abs)}"
                )

    # Check 3: If story references SP-XXX, SP record must exist AND backreference chain S→SP→IR→E
    # Only Tier 3 requires the planning chain; Tier 1/2 skip IR and SP by policy.
    sprint_match = _SP_REF_RE.search(content) if tier >= 3 else None
    if sprint_match:
        sp_id = sprint_match.group(0)  # e.g. SP-001
        # Same segment-wise id match the done-story gate uses: the record may
        # be named by the story key OR by the sprint id, and the id comparison
        # must not let a different sprint of the same year stand in.
        sp_token = _record_id_token(sprint_match)
        dev_dir = pathlib.Path(root) / "docs" / "development"
        if dev_dir.is_dir():
            found_sp = False
            sp_file_found = None
            for sp_file in _record_glob(dev_dir, "SP-*.md"):
                try:
                    sp_content = _chain_text(sp_file)
                    # The id must be the record's identity (filename or heading),
                    # not a passing body mention — see _find_done_stories_without_sp.
                    if (story_key in sp_content
                            or sp_token.search(sp_file.name)
                            or sp_token.search(_first_heading(sp_content))):
                        found_sp = True
                        sp_file_found = sp_file
                        break
                except OSError:
                    pass
            if not found_sp:
                from .utils import sp_draft_cmd
                issues.append(
                    f"Story references {sp_id} but no SP record found for {story_key}. "
                    f"Binding rule: {tier_label}. "
                    f"Run: `{sp_draft_cmd(root, sp_id, [story_key])}`"
                )
            else:
                # NEW: Check backreference chain S→SP→IR→E (HIGH #4 / HIGH #8)
                # SP must reference IR, IR must reference E
                if sp_file_found:
                    sp_content = _chain_text(sp_file_found)
                    # Look for IR-NNN reference in SP
                    ir_match = _IR_REF_RE.search(sp_content)
                    if ir_match:
                        ir_id = ir_match.group(0)
                        # The id must be the IR record's OWN identity (filename or
                        # heading): an IR record that merely names IR-001 ("what
                        # IR-001 left open") is not the record the SP points at.
                        ir_token = _record_id_token(ir_match)
                        found_ir = False
                        ir_file_found = None
                        for ir_file in _record_glob(dev_dir, "IR-*.md"):
                            if ir_file.name.startswith("_"):
                                continue
                            try:
                                ir_content = _chain_text(ir_file)
                            except OSError:
                                continue
                            if (ir_token.search(ir_file.name)
                                    or ir_token.search(_first_heading(ir_content))):
                                found_ir = True
                                ir_file_found = ir_file
                                break
                        if not found_ir:
                            from .utils import ir_draft_cmd
                            issues.append(
                                f"SP {sp_id} references {ir_id} but IR record not found. "
                                f"Run: `{ir_draft_cmd(root, [story_key], rid=ir_id)}`"
                            )
                        else:
                            # Check if IR references E
                            if ir_file_found:
                                ir_content = _chain_text(ir_file_found)
                                # Look for E-NNN reference in IR. The IR body IS the
                                # declaration of its research inputs (`- **Research
                                # inputs:** E-001, D-005`), so a labelled id is the
                                # link here — unlike the story→record links above,
                                # there is no separate identity channel to prefer.
                                e_match = _E_REF_RE.search(ir_content)
                                if not e_match:
                                    issues.append(
                                        f"IR record {ir_id} does not reference any Experiment (E-NNN). "
                                        f"IR must trace back to an approved experiment."
                                    )
                    else:
                        # NEW: SP exists but does NOT reference any IR (HIGH #4 - orphaned detection)
                        from .utils import ir_draft_cmd
                        issues.append(
                            f"SP record {sp_id} does not reference any Implementation Readiness (IR) record. "
                            f"Run: `{ir_draft_cmd(root, [story_key])}` then add its IR "
                            f"id to SP {sp_id}."
                        )

    # Check 4: a cited experiment must still be able to back a criterion.
    # Without this the "approved experiment" requirement was a docstring: an AC
    # citing a withdrawn or rejected record read as valid everywhere.
    for ac in _parse_ac_metadata(content):
        if ac.get("test"):
            continue  # decided by a named test — Check 5 resolves that instead
        ref = ac.get("experiment", "")
        if not re.fullmatch(r"E-\d+", ref or ""):
            continue
        problem = _cited_experiment_problem(ref, root)
        if problem:
            issues.append(problem)

    # Check 5: a test-decided criterion must name a test that exists.
    dangling_test = _dangling_test_problem(content, root)
    if dangling_test:
        issues.append(dangling_test)

    if issues:
        # E-195: three issues used to stand in for the whole list silently.
        from .utils import issue_summary
        return False, issue_summary(issues, 3)
    return True, ""


def _check_all_stories_quality(root: str, blocked_action: str,
                               changed_paths: set[str] | None = None) -> dict:
    """Validate stories in docs/development/stories for metadata, orphan links, and chain.

    ``changed_paths`` is the commit gate's scope: the paths staged for this
    commit. A story at ``review``/``done`` is always checked; a DRAFT
    (backlog / ready-for-dev / in-progress) is checked only when it is part of
    the commit being made. Without that distinction one incomplete draft
    elsewhere in the tree blocked an unrelated story's commit — a live session
    was refused eight times while committing finished work. ``None`` means "no
    scope information" (no git, or a direct caller) and keeps the old
    check-everything behaviour.
    """
    from . import guard as _guard
    _dangling_structural_reason = _guard._dangling_structural_reason
    _closing_structural_reason = _guard._closing_story_structural_reason
    _orphan_story_reason = _guard._orphan_story_reason
    _validate_methodology_chain = _guard._validate_methodology_chain
    _validate_story_metadata = _guard._validate_story_metadata
    from . import freshness as _freshness
    from .config import story_status
    from .config import status_expects_review
    pathlib = _guard.pathlib
    rel_to_root = _guard.rel_to_root
    from .config import story_rigor_tier
    stories_dir = pathlib.Path(root) / "docs" / "development" / "stories"
    if not stories_dir.is_dir():
        return {"decision": "allow"}
    # A generated record that mirrors a native story is not a story of its own:
    # its AC/orphan obligations belong to the native that owns the unit's
    # lifecycle. Counting the record separately denied a live cloud-mail commit
    # (`S-048` mirrored `S-047`) because the record's copied ACs carry no
    # `Experiment:` link — the native's do get checked, as its own file.
    # One read operation: the tree cannot change while this loop runs, so the
    # record walk, its id index AND the story-unit map are built once and every
    # story's chain validation reads from that snapshot (see
    # `freshness.record_walk_cache`; the unit map joined it in E-285).
    with _freshness.batch():
        units = _story_units(root)
        mirror_stems: set[str] = set()
        for unit_id, lifecycle in units["unit_entry"].items():
            own = {lifecycle[0].stem.lower(), lifecycle[2].lower()}
            mirror_stems |= units["unit_ids"].get(unit_id, set()) - own
        for s_file in _sorted_paths(stories_dir.glob("S-*.md")):
            if s_file.name.startswith("_"):
                continue
            try:
                content = _guard._chain_text(s_file)
            except OSError:
                continue
            rel = rel_to_root(root, str(s_file))
            if (changed_paths is not None
                    and not status_expects_review(story_status(content))
                    and rel not in changed_paths):
                continue
            valid, reason = _validate_story_metadata(content)
            if not valid:
                return {
                    "decision": "deny",
                    "reason": f"{blocked_action}: Story metadata validation failed for {s_file.name}: {reason}",
                }
            orphan = "" if s_file.stem.lower() in mirror_stems \
                else _orphan_story_reason(content)
            if orphan and story_rigor_tier(content) >= 2:
                return {
                    "decision": "deny",
                    "reason": f"{blocked_action}: Story experiment validation failed for {s_file.name}: {orphan}",
                }
            dangling = _dangling_structural_reason(content, root)
            if dangling:
                return {
                    "decision": "deny",
                    "reason": f"{blocked_action}: Structural reference failed for {s_file.name}: {dangling}",
                }
            closing = _closing_structural_reason(content, root)
            if closing:
                return {
                    "decision": "deny",
                    "reason": f"{blocked_action}: Structural reference failed for {s_file.name}: {closing}",
                }
            valid, reason = _validate_methodology_chain(content, rel, root)
            if not valid:
                return {
                    "decision": "deny",
                    "reason": f"{blocked_action}: Methodology chain validation failed for {s_file.name}: {reason}",
                }
    return {"decision": "allow"}

_QR_SECTION_RE = re.compile(
    r"##\s+Quality\s+Record\s*\(QR\).*?(?=\n##\s|\Z)",
    re.DOTALL | re.IGNORECASE)
_QR_PATH_RE = re.compile(r"QR Record Path:?\*\*:?\s*(docs/quality/QR-\d+\.md)")
_QR_STATUS_RE = re.compile(r"^\s*-\s*\*\*Status:\*\*[ \t]*(.*?)[ \t]*$",
                           re.MULTILINE)

# The bridge-schema records write their verdict as a table row (`| Status | … |`)
# instead of the template's bullet; both forms name the same field.
_QR_STATUS_ROW_RE = re.compile(r"^\|[ \t]*Status[ \t]*\|[ \t]*([^|\n]+)",
                               re.MULTILINE)


def _qr_status(text: str) -> str:
    """A QR record's Status value, in either shipped form (bullet or table row).

    Take whichever form appears FIRST, not always the bullet: a bridge-schema
    record puts its verdict in a top `| Status | APPROVED |` row and then the
    template's Mechanical Checks section carries `- **Status:** ✓ PASS` bullets
    further down. Preferring the bullet reaad the mechanical check as the
    verdict and refused an approved record. The topmost field is the record's
    own Status; a later section bullet is not.
    """
    from . import guard as _guard
    matches = [m for m in (_guard._QR_STATUS_RE.search(text),
                           _guard._QR_STATUS_ROW_RE.search(text))
               if m is not None]
    if not matches:
        return ""
    first = min(matches, key=lambda m: m.start())
    return first.group(1).strip()


def _qr_is_approved(text: str) -> bool:
    """Whether a QR record's verdict is approval, regardless of how it is spelled.

    Case and spacing are formatting, not verdict: a live record wrote
    `- **Status:** approved`, and the three readers that compare this value
    (`chain-gate.py quality-review`, this module's coherence check, and
    `scripts/sync-story-qr.py`) each compared `== "APPROVED"`. The stage then
    denied a reviewed story as "Status 'approved'" while the coherence check
    silently skipped the same record — the drift it exists to catch stayed
    invisible and `--apply` would not fix it.
    """
    return _verdict_is_approved(_qr_status(text))


#: The verdict vocabulary a QR record's own `Status` field may carry. The
#: writer (`scripts/create-qr-record.py`) opens a record `in-review`; a reviewer
#: lands it `approved` or `rejected`; the template also names `REVISED` (a
#: re-review still owes a verdict). Kept here, beside `_qr_status`, because the
#: audit, the gate and the syncer all meet this field and must not each invent
#: their own spelling list (live cloud-mail wrote `approved` lowercase in 12
#: records and the audit read every one as "status unknown").
QR_VERDICT_REJECTED = ("REJECTED", "FAIL", "FAILED", "REDDEDİLDİ")
QR_VERDICT_PENDING = ("IN-REVIEW", "IN REVIEW", "PENDING", "REVISED")


def qr_verdict_kind(value: str) -> str:
    """``approved`` / ``rejected`` / ``pending`` / ``unknown`` for a verdict VALUE.

    The classifier for every surface that reports a QR's state (the audit's
    CHECK 5, and any caller holding a parsed status). ``unknown`` is reserved
    for a value this vocabulary does not name (an unfilled template line, a
    different field read by mistake) — never for a legitimate pending record.
    """
    normalized = (value or "").strip().upper()
    if not normalized:
        return "unknown"
    if normalized == "APPROVED":
        return "approved"
    if normalized in QR_VERDICT_REJECTED or normalized.startswith("✗"):
        return "rejected"
    if normalized in QR_VERDICT_PENDING:
        return "pending"
    return "unknown"


def _verdict_is_approved(value: str) -> bool:
    """Whether a verdict VALUE is approval, whatever carried it.

    One spelling rule for the three ways this module meets a verdict: raw
    record text (`_qr_is_approved`), a parsed `compute_sync_rows` status, and
    the status a caller already holds. Spreading `== "APPROVED"` again is how
    the lowercase `approved` (live QR-018) got three wrong answers.
    """
    return qr_verdict_kind(value) == "approved"


def _qr_table_has_pending(section: str) -> bool:
    """True if any DoD row in a QR table lacks a pass/fail mark."""
    from . import guard as _guard
    re = _guard.re
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not re.match(r"DoD-\d+", cells[0]):
            continue
        if "✅" not in cells[1] and "❌" not in cells[1]:
            return True
    return False

_SYNC_OWNERSHIP_MODULE: dict[str, object] = {}


def _qr_ownership_module():
    """`scripts/sync-story-qr.py`, the single owner of "which QR speaks".

    The rule (supersede chain, approval, lineage, heading declarations) is real
    and non-trivial, so it lives in ONE place. Loading it by path here — the
    same way `chain-gate.py` does — keeps this module from growing a second
    copy that can answer differently.
    """
    if "mod" not in _SYNC_OWNERSHIP_MODULE:
        import importlib.util
        import pathlib as _pathlib
        plugin_root = _pathlib.Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location(
            "sync_story_qr_engine",
            plugin_root / "scripts" / "sync-story-qr.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SYNC_OWNERSHIP_MODULE["mod"] = mod
    return _SYNC_OWNERSHIP_MODULE["mod"]


def _operative_qr_path(root: str, story_path, content: str) -> str:
    """The QR record whose verdict governs this story ("" when unresolvable).

    The story's own `QR Record Path` is a PREDICTION: a re-review files a new
    record and leaves the old pointer in place. Reading the pointer made this
    check look at the superseded verdict and skip the story entirely — live
    cloud-mail S-001 is done, its embedded table reads pending, its pointer
    names QR-001 (REJECTED), and the operative QR-002 is APPROVED. The commit
    gate stayed silent while `sync --check` and the quality stage both named it.
    """
    import pathlib as _pathlib
    mod = _qr_ownership_module()
    try:
        index, _ = mod.qr_ownership(_pathlib.Path(root))
    except Exception:  # pragma: no cover - a broken syncer must not crash a gate
        index = {}
    story = _pathlib.Path(story_path)
    rel = f"docs/development/stories/{story.name}"
    aliases = _unit_declaration_aliases(root, content, rel)
    by_alias = {key.lower(): value for key, value in index.items()}
    for alias in [story.name, story.stem, *sorted(aliases)]:
        resolved = by_alias.get(alias.lower(), "")
        if resolved and (_pathlib.Path(root) / resolved).is_file():
            return resolved
    return ""


def _check_qr_approval(root: str, blocked_action: str,
                       story: str = "") -> dict:
    """Deny commit when a `done` story's operative QR did not APPROVE it.

    The two commit-time QR checks explicitly skip a record that is not APPROVED
    and their docstrings defer to "other checks" — but no check owned it on the
    commit surface. A done story whose operative record read REJECTED (or
    PENDING, or carried no verdict at all) passed the commit gate and the
    `story` stage while `chain-gate.py quality-review` refused the same tree
    ("a quality stage completes only on APPROVED"). Measured 2026-12-08 on a
    minimal project (S-900 done, QR-900 REJECTED): commit allow, story rc=0,
    quality-review rc=1.

    The verdict is `compute_sync_rows`'s: it resolves the OPERATIVE record via
    `qr_ownership`, so a superseded rejection does not deny an approved
    re-review (live cloud-mail S-001: QR-001 REJECTED -> QR-002 APPROVED) and a
    later rejection does deny an earlier approval. `story` scopes the question
    to one row so the story stage cannot block a clean story on a neighbour's
    defect.
    """
    import pathlib
    mod = _qr_ownership_module()
    try:
        rows = mod.compute_sync_rows(pathlib.Path(root))
    except Exception:  # pragma: no cover - a broken syncer must not crash a gate
        return {"decision": "allow"}
    if story:
        rows = [r for r in rows if r.get("story") == story]
    for row in rows:
        if row.get("s_status") != "done" or not row.get("qr"):
            continue
        if row.get("unreadable"):
            continue  # a corrupt STORY is the syncer's own report
        if not (pathlib.Path(root) / row["qr"]).is_file():
            continue  # no record at all is Check 1's question, not this one
        if _verdict_is_approved(row.get("qr_status", "")):
            continue
        return {
            "decision": "deny",
            "reason": (
                f"{blocked_action}: {row['story']} is done but its operative QR "
                f"record ({pathlib.Path(row['qr']).name}) is "
                f"'{row.get('qr_status') or 'no Status field'}', not APPROVED. "
                f"A done story claims quality review approved it; get the "
                f"record approved or move the story back to review."
            ),
        }
    return {"decision": "allow"}


def _check_qr_coverage(root: str, blocked_action: str) -> dict:
    """Deny commit when an APPROVED QR approves items it never evidenced.

    The commit gate is the last surface an approval passes through, and it only
    compared the embedded table to the record's table — never the story's
    Definition of Done to the items the record actually records. A story can be
    `done`, its QR APPROVED, both tables coherent, and an item the story
    declares still have no evidence behind it: live cloud-mail S-025
    (DoD-005/006), S-026 (DoD-004), S-028 (DoD-005). The quality-review stage
    and `sync-story-qr.py --check` both name it; the gate that blocks the commit
    stayed silent, so the same approval got opposite answers from two surfaces.

    The rule is `scripts/sync-story-qr.py`'s, not a second copy: `compute_sync_rows`
    owns when a gap is real (done + APPROVED + the record keeps item-level
    evidence), so a prose-only legacy review stays silent here too.
    """
    import pathlib
    mod = _qr_ownership_module()
    try:
        rows = mod.compute_sync_rows(pathlib.Path(root))
    except Exception:  # pragma: no cover - a broken syncer must not crash a gate
        return {"decision": "allow"}
    gaps = [r for r in rows if r.get("uncovered")]
    if not gaps:
        return {"decision": "allow"}
    row = gaps[0]
    return {
        "decision": "deny",
        "reason": (
            f"{blocked_action}: {row['story']} is done and its QR record "
            f"({pathlib.Path(row['qr']).name}) is APPROVED, but it records no "
            f"evidence for {', '.join(row['uncovered'])} — add the missing DoD "
            f"item(s) to the record or drop the claim"
        ),
    }


def _check_qr_table_coherence(root: str, blocked_action: str) -> dict:
    """Deny commit when a done story's embedded QR table still reads pending
    while its QR record is APPROVED (SP-020 structural gap: approval never
    propagated back, and nothing alarmed because no reader checked the
    embedded copy).

    Conservative by design: files without a QR section, without a resolvable
    QR record, or whose operative QR is not APPROVED are skipped, never denied
    — other checks own those cases."""
    from . import guard as _guard
    _QR_PATH_RE = _guard._QR_PATH_RE
    _QR_SECTION_RE = _guard._QR_SECTION_RE
    _plugin_script_cmd = _guard._plugin_script_cmd
    _qr_is_approved = _guard._qr_is_approved
    _qr_table_has_pending = _guard._qr_table_has_pending
    pathlib = _guard.pathlib
    story_status = _guard.story_status
    stories_dir = pathlib.Path(root) / "docs" / "development" / "stories"
    if not stories_dir.is_dir():
        return {"decision": "allow"}
    for s_file in _sorted_paths(stories_dir.glob("S-*.md")):
        if s_file.name.startswith("_"):
            continue
        try:
            content = _guard._chain_text(s_file)
        except OSError:
            continue
        if story_status(content) != "done":
            continue
        m = _QR_SECTION_RE.search(content)
        if not m or not _qr_table_has_pending(m.group(0)):
            continue
        # The operative record first: a stale pointer must not hide the drift
        # (S-001 pointed at the superseded QR-001 while QR-002 approved it).
        # The pointer is the fallback for a tree the ownership index cannot
        # resolve, so this check only ever loses coverage, never invents it.
        qr_rel = _operative_qr_path(root, s_file, content)
        if not qr_rel:
            pm = _QR_PATH_RE.search(content)
            if not pm:
                continue
            qr_rel = pm.group(1)
        try:
            qr_text = (pathlib.Path(root) / qr_rel).read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not _qr_is_approved(qr_text):
            continue
        from .utils import plugin_project_cmd
        return {
            "decision": "deny",
            "reason": (
                f"{blocked_action}: {s_file.name} is done and its QR record "
                f"({pathlib.Path(qr_rel).name}) is APPROVED, but its embedded "
                f"QR table still reads pending. Run: "
                f"{plugin_project_cmd('scripts/sync-story-qr.py', root, '--apply')}"
            ),
        }
    return {"decision": "allow"}
