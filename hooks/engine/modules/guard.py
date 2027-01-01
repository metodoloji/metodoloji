"""Guard logic for PreToolUse hook."""

import contextlib
import io
import os
import pathlib
import re
import subprocess
import sys
import time
from functools import lru_cache
from typing import Any

from .config import (GATE_DIR, SCOPE_GIT_TIMEOUT_SECONDS, _BMD_DIR,
                     _KEY_ACCESS_IN_CONTENT, hook_gate_mode, story_status)
from .utils import (counted_list, is_code_target, is_free, norm_path,
                    normalize_hook_input,
                    rel_to_root, repo_root, extract_story_key_from_content,
                    brief_text, dod_issues, _VERIFY_FIELD_RE)  # noqa: F401 — compatibility imports
from .bash_targets import extract_bash_targets, extract_bash_targets_ex  # noqa: F401
from . import plan as plan_mod
from . import state as state_mod  # noqa: F401 — consumed by story-quality service
from .deploy_gate import DEPLOY_CMD_RE as _DEPLOY_CMD_RE  # noqa: F401 — compatibility export
from .story_records import (  # noqa: F401 — stable guard compatibility surface
    _AC_ID_RE, _EXPERIMENT_FIELD_RE, _HYPOTHESIS_RE, _MEASURED_FIELD_RE,
    _STORY_BASENAME_RE, _TABLE_AC_COLUMNS, _TABLE_AC_ID_RE,
    _TABLE_AC_KNOWN_TYPES, _TABLE_REFS_ROW_RE, _TASK_AC_RE, _TEST_FIELD_RE,
    _section_body,
    _TYPE_FIELD_RE, _frontmatter_block, _is_ac_table_header, _is_story_file,
    _parse_ac_metadata, _parse_experiment_refs, _parse_table_ac_row,
    _parse_task_ac_refs, _story_heredoc_body, _table_column_map,
    _table_experiment_linked, _unchecked_story_write_warning,
)

# Import gate script — deferred: sys.exit at module level kills the entire process
# (including audit which doesn't need the gate). Instead, gate is loaded lazily
# and guard/quality/deploy fail-closed at call time if it's missing.
gate = None

def _load_gate():
    global gate
    if gate is not None:
        return True
    if GATE_DIR is None:
        sys.stderr.write("metodoloji-hooks: gate script not found — fail-closed\n")
        return False
    if str(GATE_DIR) not in sys.path:
        sys.path.insert(0, str(GATE_DIR))
    try:
        import run_experiment as _gate  # noqa: E402
        gate = _gate
        return True
    except (Exception, SystemExit) as exc:
        sys.stderr.write(f"metodoloji-hooks: gate import failed — {exc}\n")
        return False

_LISTING_SEG_RE = re.compile(r"^\s*(ls|dir)(\s|$)", re.IGNORECASE)
_ECHO_SEG_RE = re.compile(r"^\s*echo(\s|$)", re.IGNORECASE)
# Read-only git metadata subcommands reveal no key CONTENT: `git check-ignore`
# and `git ls-files` answer about paths, and `git status`/`restore --staged`
# only inspect/clear the index. Real-session false positive: `git check-ignore
# -v .metodoloji/initialized` killed the whole chain as a gate-key reference.
_GIT_META_SEG_RE = re.compile(
    r"^\s*git\s+(?:status|check-ignore|ls-files|restore\s+--staged|"
    r"reset(?:\s+--(?:soft|mixed))?|rm\s+--cached)(\s|$)", re.IGNORECASE)

def _fold_glob_classes(s: str) -> str:
    """Fold shell character classes (`.[m]etodoloji`) to their literal letters.

    A one-char bracket class is a common spelling of the same hidden path; the
    regex guards otherwise read `.[m]etodoloji/gate-key` as harmless text and
    let the access past (harbor session).
    """
    return re.sub(r"\[([^\[\]])\]", r"\1", s)

def _is_home_state_mention(seg: str) -> bool:
    """True when seg names the HOME key store (`~/.metodoloji`), not project state.

    The gate key and its trust ring live in the user's HOME. The project's own
    `.metodoloji/` directory holds workflow state, events, blackboard and logs,
    which the agent must read during normal work. Real-session false positive:
    `cat <project>/.metodoloji/workflow/S-1.state.json` and
    `head -50 <project>/.metodoloji/workflow/events.jsonl` were denied as gate-key
    references, so the agent had to issue several extra calls to read its own
    workflow state.
    """
    low = seg.replace("\\", "/").lower()
    try:
        home = str(pathlib.Path.home()).replace("\\", "/").rstrip("/").lower()
    except (Exception, SystemExit):
        home = ""
    prefixes = ["~/.metodoloji", "$home/.metodoloji", "${home}/.metodoloji",
                "%userprofile%/.metodoloji"]
    if home:
        prefixes.append(home + "/.metodoloji")
    stops = "/ \t\"'*?[]=&;|)\n"
    for prefix in prefixes:
        start = 0
        while True:
            found = low.find(prefix, start)
            if found == -1:
                break
            end = found + len(prefix)
            if end == len(low) or low[end] in stops:
                return True
            start = found + 1
    return False

def _secret_ref(s: str) -> bool:
    """True if s reaches for key material (fail-closed), False for a bare
    directory listing (fail-open).

    Key filenames (`gate-key`, incl. the `gate-keys/` trust ring, and `jev-key`)
    and the env identifier are always denied — `ls ~/.metodoloji/gate-key`
    included. The HOME `.metodoloji` key store without a key filename denies too,
    EXCEPT pure `ls`/`dir` segments, plain `echo` separators and read-only git
    metadata: listing the directory reveals only presence, which the orient
    digest already publishes (`gate_key: present`), while `ls ~/.metodoloji` in
    an exploration chain must not kill the whole command (real-session false
    positive). Reads, copies, greps and chained consumers of the HOME store
    (`cat ~/.metodoloji/*`, `cp -r ~/.metodoloji …`, `cd ~/.metodoloji`) stay
    denied. A project-local `.metodoloji/` mention is not the key store and stays
    allowed: workflow state, events, blackboard and logs are normal reads, and a
    grep pattern that merely spells `.metodoloji` reveals no key content.
    """
    folded = _fold_glob_classes(s)
    low = folded.lower()
    if ("gate-key" in low or "metodoloji_gate_key" in low
            or "jev-key" in low):
        return True
    if not _BMD_DIR.search(folded):
        return False
    for seg in re.split(r"[;&|\n]+", folded):
        if not _BMD_DIR.search(seg):
            continue
        if not _is_home_state_mention(seg):
            continue
        seg = seg.strip()
        if _LISTING_SEG_RE.match(seg):
            continue
        if _GIT_META_SEG_RE.match(seg):
            continue
        if _ECHO_SEG_RE.match(seg) and "$(" not in seg and "`" not in seg:
            continue
        return True
    return False

def _plan_record_verified(rec_path: str) -> bool:
    """HMAC-verified approval check for the plan layer (E-065).

    A plan unlocks code ONLY under a genuinely VERIFIED record — the plan is
    a working-set optimization, never an approval substitute. Uses the cached
    verify (mtime+size keyed, 5-min TTL) so repeated writes in one session
    don't re-run the HMAC over unchanged records.
    """
    rc, _scope = _cached_verify(rec_path)
    return rc == 0

@lru_cache(maxsize=256)
def _cached_scope(path: str, mtime_ns: int, size: int) -> str:
    if not _load_gate() or gate is None:
        return ""
    try:
        return gate.record_scope(path)
    except Exception:
        return ""

def record_scope_cached(path: str) -> str:
    """gate.record_scope with (mtime_ns, size)-based LRU cache."""
    try:
        st = pathlib.Path(path).stat()
        return _cached_scope(path, st.st_mtime_ns, st.st_size)
    except OSError:
        if not _load_gate() or gate is None:
            return ""
        try:
            return gate.record_scope(path)
        except Exception:
            return ""

def verify_record(rec: str) -> tuple[int, str]:
    """Run gate verify on a record; return (rc, scope)."""
    if not _load_gate() or gate is None:
        return 1, ""
    try:
        rec_path = pathlib.Path(rec)
        if not rec_path.exists():
            return 1, ""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = gate.verify(rec)
        return rc, record_scope_cached(rec)
    except (AttributeError, TypeError, ValueError):
        return 1, ""
    except Exception as exc:
        try:
            sys.stderr.write(f"metodoloji: verify_record({rec}) unexpected error: {exc}\n")
        except Exception:
            pass
        return 1, ""

# Matches native story files (1-2-user-auth.md) AND methodology story records
# (S-001.md, S-056-gate-id-guard.md). Basename-anchored: notes-S-001.md or
# a/b-S-001.md/notes.md must NOT count as story files (substring match would
# drag ordinary files into the story metadata chain).

_STRUCT_QR_ID_RE = re.compile(r"\bQR-\d+\b")
_STRUCT_HEADING_RE = re.compile(
    r"^[ ]{0,3}#{1,3}\s+Structural\s+Scope\s*:\s*([A-Za-z0-9][A-Za-z0-9-]*)",
    re.M | re.I)


def _struct_template_placeholder(value: str) -> bool:
    """True when a field still carries an unfilled `<...>` template placeholder.

    The shipped Justification placeholder is longer than 40 characters and the
    Scope placeholder contains `src/**` and `package.json` examples, so a
    declaration whose author replaced Status and heading but left those fields
    untouched used to pass and grant an unintended glob. An angle-bracket-wrapped
    field is the template's placeholder shape, never a real justification or
    glob. A field that opens with the placeholder and appends a real value
    after it (`<globs, ... e.g. src/**, package.json> lib/**`) is still
    unfilled: requiring the closing `>` to be the last character let the
    placeholder's example globs be split into live patterns and grant `src/**`
    and `package.json`. The template shape is a value that opens with `<` and
    closes that angle-bracket token somewhere; a real field never does.
    """
    v = value.strip().strip("`").strip()
    return len(v) >= 2 and v.startswith("<") and ">" in v


def _struct_strip_fences(text: str) -> str:
    """Remove fenced code blocks from a declaration before reading it.

    A fenced block is documentation, not value. A declaration that showed an
    example field block in a fence, or carried YAML frontmatter plus a fenced
    canonical example, had the example read as live fields: the story gate
    accepted the YAML declaration and a fenced example Scope could poison or
    override a valid declaration. Fences are removed line by line with their
    content; an unclosed fence hides the rest of the document, as Markdown
    renders it.
    """
    out = []
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        if fence_char:
            m = re.fullmatch(r"[ \t]*(`{3,}|~{3,})[ \t]*", raw)
            if (m and m.group(1)[0] == fence_char
                    and len(m.group(1)) >= fence_len):
                fence_char = ""
                fence_len = 0
            continue
        m = re.match(r"^[ \t]*(`{3,}|~{3,})(.*)$", raw)
        if m:
            marker, rest = m.group(1), m.group(2)
            if marker[0] == "`" and "`" in rest:
                out.append(line)
                continue
            fence_char = marker[0]
            fence_len = len(marker)
            continue
        out.append(line)
    return "".join(out)


def _struct_strip_comments(text: str) -> str:
    """Remove documentation blocks from the whole declaration before reading.

    Comments and fenced code are documentation, not value. Reading fields only
    stripped comments inside one field block, so a comment that opened before
    a field and closed after it left the commented lines looking like live
    fields: a declaration whose whole field block sat inside `<!-- ... -->` was
    honored by both gates. A commented heading example also matched the heading
    check. Fenced code blocks had the same effect: an example field block or
    heading inside a fence was read as the declaration. Whole-line comment
    blocks and fences are removed with their lines so continued field lines
    keep their shape; inline comments are then removed in place.
    """
    text = re.sub(r"(?m)^[ \t]*<!--.*?-->[ \t]*\n?", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return _struct_strip_fences(text)


def _struct_heading_reason(text: str, rid: str) -> str:
    """Why a declaration's heading id disagrees with its filename id, or ''.

    The filename id is what the write gate, story gate and inventory resolve.
    A heading naming a different id (or the unedited template placeholder
    `STRUCT-NNN`) makes one document claim two identities: the writer and a
    reader can point at different declarations. A missing heading stays
    allowed for older minimal declarations; only a heading that names an id
    is checked. Markdown renders an ATX heading indented by up to three
    spaces, so the regex reads those too; four spaces is an indented code
    block and stays ignored.
    """
    m = _STRUCT_HEADING_RE.search(_struct_strip_comments(text))
    if not m:
        return ""
    named = m.group(1).rstrip(".,;:")

    def _display(value: str) -> str:
        num = re.fullmatch(r"(?i)STRUCT-(\d+)", value)
        return f"STRUCT-{int(num.group(1)):03d}" if num else value.upper()

    if _display(named) == _display(rid):
        return ""
    return (f"heading names {named} but filename claims {_display(rid)} — one "
            f"declaration has to carry one id in both places")


_STRUCT_CANONICAL_FIELDS = ("Status", "Justification", "Scope", "Declared",
                            "Reviewed-By")


def _struct_duplicate_field(text: str) -> str:
    """First canonical field that appears on more than one bullet line, or ''.

    The field reader returns the first matching bullet, so a second Status or
    Scope bullet is silently ignored. A declaration that says both ratified
    and declared, or src/** and scripts/bench/**, then carries two opposite
    claims while the first wins by position — the closing gate honored a stale
    ratified line above a visible declared line, and a later bench Scope line
    was never rejected. One declaration has to carry one line per field;
    comments and fenced examples are documentation and still do not count.
    """
    clean = _struct_strip_comments(text)
    for name in _STRUCT_CANONICAL_FIELDS:
        found = re.findall(rf"(?m)^-\s*\*\*{re.escape(name)}:\*\*", clean)
        if len(found) > 1:
            return name
    return ""


def _struct_ratification_reason(text: str, status: str, root: str = "") -> str:
    """Why a 'ratified' declaration is not a ratification, or '' when it is.

    The template says 'ratified' means a QR looked and agreed, and Reviewed-By
    holds that QR id. Accepted without it, a declaration could call itself
    ratified and the exemption would claim a review that never happened.
    When a project root is given, every named QR id must resolve to a QR
    record: a dangling reference is a review that cannot be read. 'declared'
    is the honest working state and needs no QR yet.
    """
    if status != "ratified":
        return ""
    reviewed_by = _struct_field(text, "Reviewed-By").strip()
    if not reviewed_by:
        return ("Status is 'ratified' but Reviewed-By is empty — a ratified "
                "declaration must name the QR that agreed: "
                "'- **Reviewed-By:** QR-<id>'")
    qr_ids = list(dict.fromkeys(_STRUCT_QR_ID_RE.findall(reviewed_by)))
    if not qr_ids:
        return (f"Status is 'ratified' but Reviewed-By '{reviewed_by[:40]}' "
                f"names no QR id — use '- **Reviewed-By:** QR-<id>'")
    if root:
        from . import story_quality as _sq  # noqa: PLC0415
        missing = []
        ambiguous = []
        unreadable = []
        not_approved = []
        for qr_id in qr_ids:
            matches = state_mod.record_files(
                root, qr_id, state_mod.RECORD_SCAN_ROOTS)
            if not matches:
                missing.append(qr_id)
            elif len(matches) > 1:
                ambiguous.append(qr_id)
            else:
                try:
                    qr_text = matches[0].read_text(
                        encoding="utf-8", errors="replace")
                except OSError as exc:
                    unreadable.append(
                        f"{qr_id} ({exc.__class__.__name__})")
                    continue
                # Existing is not the same as agreed: a rejected, pending or
                # unverdict QR record cannot ratify a declaration that claims
                # a review. Reuse the verdict vocabulary and normalization of
                # the quality gate so lowercase `approved` resolves here too.
                if not _sq._qr_is_approved(qr_text):
                    status_value = _sq._qr_status(qr_text) or "missing"
                    not_approved.append(f"{qr_id} Status '{status_value}'")
        if missing:
            return (f"Status is 'ratified' but Reviewed-By "
                    f"{', '.join(missing)} names no QR record — the review "
                    f"the declaration claims has to resolve")
        if ambiguous:
            return (f"Status is 'ratified' but Reviewed-By "
                    f"{', '.join(ambiguous)} names more than one QR record — "
                    f"one id has to name one review")
        if unreadable:
            return (f"Status is 'ratified' but Reviewed-By "
                    f"{', '.join(unreadable)} could not be read — the review "
                    f"the declaration claims cannot be checked")
        if not_approved:
            return (f"Status is 'ratified' but Reviewed-By "
                    f"{', '.join(not_approved)} is not APPROVED — only a QR "
                    f"record whose Status is APPROVED can ratify a declaration")
    return ""


def _structural_declaration_reason(ref: str, root: str,
                                    require_ratified: bool = False) -> str:
    """Why a cited STRUCT-NNN cannot stand as a story's declared basis.

    Existence alone is the weak version of this rule: a declaration whose
    Status is unknown, whose justification is one sentence of schedule, or
    which names no Scope glob is not a declaration — the write gate already
    ignores exactly those, so the story gate must not accept them either.
    One helper, both gates; a mismatch here is how a story closes on an
    exemption the guard would never have granted a write.
    """
    root_path = pathlib.Path(root)
    rel_dir = "/".join(_STRUCTURAL_DIR)
    # Resolve by the record id grammar, not one guessed filename: the write
    # gate honors a slugged declaration (`STRUCT-001-scaffold.md`) and the
    # inventory counts it, so the story gate must find it too. Zero matches is
    # missing; more than one is an ambiguous id, never the first sorted hit.
    matches = state_mod.record_files(root, ref, (rel_dir,))
    base = root_path.joinpath(*_STRUCTURAL_DIR)
    # The write gate reads the active directory only (top-level `*.md`). A
    # declaration filed in a subdirectory (an archive, a draft folder) must
    # not back a story: the story would close on an exemption the write gate
    # never grants. Active matches win over archived duplicates, like the
    # write gate; zero active matches is a refusal even when archived ones exist.
    active = [p for p in matches if p.parent == base]
    if not active:
        if matches:
            shown = ", ".join(
                (p.relative_to(root_path).as_posix()
                 if p.is_relative_to(root_path) else p.name)
                for p in sorted(matches)[:3])
            return (f"{ref}: declaration is not in the active directory "
                    f"{rel_dir} ({shown}) — a nested or archived declaration "
                    f"cannot back a story")
        return (f"{ref} is cited but no declaration exists for it under "
                f"{rel_dir} (expected STRUCT-NNN.md or STRUCT-NNN-<slug>.md) "
                f"— a structural reference has to resolve, exactly like an "
                f"E record")
    if len(active) > 1:
        shown = ", ".join(p.name for p in sorted(active)[:3])
        return (f"{ref}: {len(active)} declarations claim this id "
                f"({shown}) — one id has to name one declaration before it "
                f"can back a story")
    path = active[0]
    try:
        rel = path.relative_to(root_path).as_posix()
    except ValueError:
        rel = path.name
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return (f"{ref}: declaration is unreadable "
                f"({exc.__class__.__name__}) at {rel}")
    heading_reason = _struct_heading_reason(text, ref)
    if heading_reason:
        return f"{ref}: {heading_reason}"
    duplicate_field = _struct_duplicate_field(text)
    if duplicate_field:
        return (f"{ref}: field '{duplicate_field}' appears more than once — "
                f"one declaration has to carry one {duplicate_field} line; "
                f"keep only the live value")
    status = _struct_field(text, "Status").strip().lower()
    if status not in ("declared", "ratified"):
        return (f"{ref}: Status '{status or 'missing'}' — a structural "
                f"declaration must say declared or ratified, or it declares nothing "
                f"(use bullet lines: '- **Status:** declared', '- **Scope:** ...', "
                f"'- **Justification:** ...'; YAML frontmatter is not read)")
    ratify_reason = _struct_ratification_reason(text, status, root)
    if ratify_reason:
        return f"{ref}: {ratify_reason}"
    justification = _struct_field(text, "Justification").strip()
    if _struct_template_placeholder(justification):
        return (f"{ref}: Justification still carries the template placeholder "
                f"— replace it with what makes these paths non-empirical")
    if len(justification) < _STRUCTURAL_MIN_JUSTIFICATION:
        return (f"{ref}: Justification is {len(justification)} character(s); "
                f"a non-empirical claim needs at least "
                f"{_STRUCTURAL_MIN_JUSTIFICATION} to be reviewable (bullet line "
                f"'- **Justification:** ...')")
    scope = _struct_field(text, "Scope").strip()
    if not scope:
        return (f"{ref}: Scope is empty — an exemption that names no paths covers "
                f"nothing (bullet line '- **Scope:** <glob>')")
    if _struct_template_placeholder(scope):
        return (f"{ref}: Scope still carries the template placeholder — "
                f"replace it with the real globs of this declaration")
    declared = _struct_field(text, "Declared").strip()
    if _struct_template_placeholder(declared):
        return (f"{ref}: Declared still carries the template placeholder — "
                f"write the date the declaration was made, e.g. "
                f"'- **Declared:** 21.10.2026'")
    from .scope_gate import _scope_instrument_pattern  # noqa: PLC0415
    patterns = [p for p in re.split(r"[,\s]+", scope.replace("`", "")) if p]
    bad = _scope_instrument_pattern(patterns)
    if bad:
        return (f"{ref}: Scope glob '{bad}' claims a measurement bench under "
                f"scripts/bench/** — a bench needs a real experiment, not a "
                f"structural declaration")
    if require_ratified and status != "ratified":
        return (f"{ref}: Status is '{status}' — a closing story needs a "
                f"ratified declaration (set Status: ratified and fill "
                f"Reviewed-By: QR-<digits> with an APPROVED QR record)")
    return ""


def _cited_structural_refs(content: str) -> list[str]:
    """STRUCT ids a story cites, with fenced examples left as documentation.

    A fenced code block in a story is documentation, not a citation: an
    example AC row or snippet mentioning STRUCT-999 was read as a real
    reference and refused the story as a dangling declaration. Fences are
    stripped before the citation scan; HTML comments stay, because the story
    format uses comment frontmatter for live experiment_refs.
    """
    clean = _struct_strip_fences(content)
    cited = {ac.get("experiment", "") for ac in _parse_ac_metadata(clean)}
    cited |= set(re.findall(r"STRUCT-\d+", clean))
    return sorted(c for c in cited if c.startswith("STRUCT-"))


def _closing_story_structural_reason(content: str, root: str) -> str:
    """Why a done story cannot close on an unratified STRUCT declaration.

    The design says a QR must ratify the declaration before the story closes,
    but the commit gate accepted Status: declared forever: review instructions
    asked for Reviewed-By, nothing checked it. Enforce the closure rule only
    for `done` stories so a review/draft story can still work with the honest
    declared state, exactly like the write gate warning describes.
    """
    try:
        from .config import story_status  # noqa: PLC0415
        if (story_status(content) or "").strip().lower() != "done":
            return ""
    except Exception:
        return ""
    for ref in _cited_structural_refs(content):
        reason = _structural_declaration_reason(ref, root,
                                                require_ratified=True)
        if reason:
            return reason
    return ""


def _dangling_structural_reason(content: str, root: str) -> str:
    """A cited STRUCT-NNN must resolve to a valid declaration on disk.

    Teaching the gate to accept a structural reference without checking that
    the declaration exists would swap one silent assumption for another: a
    story could cite STRUCT-404, pass every field check, and point at nothing.
    An E reference is resolved the same way; this is not a weaker rule. The
    declaration is then read for Status/Justification/Scope, so the story gate
    cannot accept an exemption the write gate would ignore.
    """
    for ref in _cited_structural_refs(content):
        reason = _structural_declaration_reason(ref, root)
        if reason:
            return reason
    return ""

def _orphan_story_reason(content: str) -> str:
    """Reason text when a story has no link to any experiment (orphan);
    empty string when the story is experiment-linked.

    A story is an orphan when it has neither frontmatter ``experiment_refs``
    nor any AC-level ``Experiment: E-NNN`` field nor bridge table linkage
    (field-table refs row or AC-table column) — with the documented
    ``[HYPOTHESIS]`` opt-out honoured, so an AC that is explicitly a hypothesis
    is not counted as missing its Experiment (E-031; the write-time validator
    and this probe share one parser). Strictness for this case is decided by
    the gate branch in the story-write path (soft → warn, hard → deny); this
    helper only detects it.
    """
    if _parse_experiment_refs(content):
        return ""
    if _table_experiment_linked(content):
        return ""
    acs = _parse_ac_metadata(content)
    if acs:
        # One parser, both gates. `_validate_story_metadata` (write time)
        # honours the documented [HYPOTHESIS] opt-out — "The [HYPOTHESIS] tag
        # is an explicit opt-out from the Experiment field requirement" — but
        # this probe read the raw text and filtered `Experiment: —` out, so a
        # story whose ACs are all hypotheses PASSED the write gate and was
        # denied at COMMIT as an orphan (observed session 2026-10-1x: S-002
        # stuck on "the methodology's approved hypothesis exception"). A story
        # is an orphan only when some AC is neither experiment-linked nor a
        # hypothesis.
        if all(ac["experiment"] not in ("", "—", "-") or ac["is_hypothesis"]
               or ac.get("test")
               for ac in acs):
            return ""
    else:
        # No AC metadata parsed (legacy/table-less shape): keep the text probe.
        ac_exp_pattern = re.compile(r"\[AC-\d+\].*?Experiment:\s*(E-\d+|STRUCT-\d+|—|-)", re.DOTALL | re.IGNORECASE)
        actual_ac_exp_refs = [e for e in ac_exp_pattern.findall(content) if e not in ("—", "-")]
        if actual_ac_exp_refs:
            return ""
    return (
        "Story has no experiment reference: every acceptance criterion must reference "
        "an Experiment (E-NNN). Add 'Experiment: E-XXX' field to each AC to link this story "
        "to the experiment that validates it."
    )

def _superseded_by(root: str, exp_id: str) -> str:
    """The record that re-measured `exp_id` (`Re-Measured-By`), or ''.

    Read through modules/freshness.py — the plane that already owns this
    question for the board — so a story and a baton can never disagree about
    whether a decision was superseded.
    """
    try:
        from . import freshness as fr
        return fr.superseded_by(root, exp_id) or ""
    except Exception:
        return ""

def _cascade_warning(exp_id: str, superseded_by: str) -> str:
    """One advisory line: this story cites a decision a newer record replaced."""
    return (f"CASCADE INVALIDATION: {exp_id} was re-measured by "
            f"{superseded_by} — the decision is no longer the operative one; "
            f"re-point the AC at {superseded_by} or retire {exp_id} "
            f"explicitly.")

def _validate_story_experiment_refs(content: str, root: str = "") -> tuple[bool, str, list]:
    """Validate that all experiment_refs in a story file point to approved records.

    Also validates that a story file has at least 1 AC with an experiment reference.

    Cascade invalidation (E-053): a story AC citing an APPROVED record that a
    newer record has re-measured (`- **Re-Measured-By:** E-NNN`) is citing a
    decision that is no longer the operative one. That is not a validity
    failure — the record was genuine — so it comes back as a WARNING beside the
    verdict, derived from modules/freshness.py (the same single source every
    other surface reads), never as a second opinion computed here.

    Returns (is_valid, reason, cascade_warnings).
    """
    if not root:
        root = repo_root({})
    # Fenced code is documentation: an example AC snippet citing STRUCT-999
    # must not be validated as a live reference. HTML comment frontmatter
    # stays, because _parse_experiment_refs reads it.
    clean = _struct_strip_fences(content)
    refs = _parse_experiment_refs(clean)
    
    # NEW: Check for AC experiment references using regex to find AC-NNN with Experiment: E-NNN
    ac_exp_pattern = re.compile(r"\[AC-\d+\].*?Experiment:\s*(E-\d+|STRUCT-\d+|—|-)", re.DOTALL | re.IGNORECASE)
    ac_experiment_refs = ac_exp_pattern.findall(clean)
    
    # Filter out dashes (—, -) to get actual experiment IDs
    actual_ac_exp_refs = [e for e in ac_experiment_refs if e not in ("—", "-")]
    
    # NEW: A story must have at least 1 AC with an experiment reference (not mandatory, but recommended)
    # For now, warn but don't block. Can be made mandatory later.
    if not actual_ac_exp_refs and not refs:
        # No experiment references found anywhere in story
        # This is a warning case (story can still proceed but should be linked to an experiment)
        pass  # Allow it to proceed (soft enforcement)
    
    if not refs:
        # No experiment_refs in frontmatter: the story may still be linked
        # via AC-level 'Experiment:' fields; when it is not, it is an ORPHAN
        # story. Orphan strictness is decided by the gate branch in the
        # story-write path (_orphan_story_reason) — soft gate warns, hard
        # gate denies. Refs that DO exist are always strictly validated
        # below, regardless of gate mode (an unapproved/missing experiment
        # reference must never pass).
        return True, "", []

    # STRUCT-NNN refs resolve as structural declarations, not experiment files.
    for sid in [str(r.get("id", "")) for r in refs
                if str(r.get("id", "")).startswith("STRUCT-")]:
        reason = _structural_declaration_reason(sid, root)
        if reason:
            return False, reason, []
    for sid in [e for e in actual_ac_exp_refs if e.startswith("STRUCT-")]:
        reason = _structural_declaration_reason(sid, root)
        if reason:
            return False, reason, []
    e_refs = [r for r in refs if not str(r.get("id", "")).startswith("STRUCT-")]
    ac_e_refs = [e for e in actual_ac_exp_refs if not e.startswith("STRUCT-")]

    recs_dir = pathlib.Path(root) / "docs" / "experiments"
    if (e_refs or ac_e_refs) and not recs_dir.is_dir():
        return False, "experiment_refs found but docs/experiments/ directory missing", []

    cascade_warnings: list[str] = []

    for ref in e_refs:
        exp_id = ref.get("id", "")
        status = ref.get("status", "")
        if not exp_id:
            continue
        if status in ("PENDING", "REJECTED"):
            return False, (
                f"Experiment {exp_id} has status '{status}' — "
                f"ACs linked to this experiment cannot be implemented. "
                f"Mark linked ACs as [HYPOTHESIS] or get experiment approval first."
            ), []
        # Check if the experiment record exists and is verified
        exp_file = recs_dir / f"{exp_id}.md"
        if not exp_file.exists():
            return False, (
                f"Experiment record {exp_id}.md not found in docs/experiments/. "
                f"Create the experiment record before implementing linked ACs."
            ), []
        rc, _ = verify_record(str(exp_file))
        if rc != 0:
            from .utils import plugin_project_cmd
            verify_command = plugin_project_cmd(
                'skills/research-experiment/scripts/run_experiment.py', root,
                '--verify', '--record', str(exp_file))
            return False, (
                f"Experiment record {exp_id} is not verified (rc={rc}). "
                f"Run: {verify_command}"
            ), []
        superseded = _superseded_by(root, exp_id)
        if superseded:
            cascade_warnings.append(_cascade_warning(exp_id, superseded))

    # Also validate AC experiment references
    for ac_exp_ref in ac_e_refs:
        exp_id = ac_exp_ref
        exp_file = recs_dir / f"{exp_id}.md"
        if not exp_file.exists():
            return False, (
                f"AC references Experiment {exp_id} but record not found in docs/experiments/. "
                f"Create the experiment record before implementing this AC."
            ), []
        rc, _ = verify_record(str(exp_file))
        if rc != 0:
            return False, (
                f"AC references Experiment {exp_id} which is not verified (rc={rc}). "
                f"Get experiment approval first."
            ), []
        superseded = _superseded_by(root, exp_id)
        if superseded:
            cascade_warnings.append(_cascade_warning(exp_id, superseded))

    # One line per superseded record, whatever cited it how many times.
    return True, "", list(dict.fromkeys(cascade_warnings))

# --- Story metadata validation ---

# A Test id is `path::name` — a criterion decided by a unit test, not measured
# and not declared structural. The name is required: "the tests cover it" is
# exactly the claim this field exists to make checkable.
# _VERIFY_FIELD_RE and the DoD rules are shared with the audit's QR DoD check
# (single source of truth in .utils).

# Directories that can hold methodology records, relative to the project root.
# `docs/` covers the canonical layout (docs/experiments, docs/development,
# docs/development/stories, docs/quality, plus Option A native outputs
# docs/planning + docs/development/native) plus the legacy per-type dirs;
# `metodoloji-output/` is the pre-migration artifacts tree, kept as legacy fallback.
# A project on either layout gets the check.
#: The gate's id space. Owned by state (the module every reader already asks),
#: re-exported here because this is the enforcement point callers cite.
_RECORD_SCAN_ROOTS = state_mod.RECORD_SCAN_ROOTS


def _record_files(root: str):
    """Every file in the id space, from the one enumeration (`state`).

    The duplicate gate, the allocator, the doctor and the digest must not each
    walk their own subset — a narrower walk is how a second file for one id
    gets admitted, a free number looks taken, or the digest says "no records".
    """
    yield from state_mod.record_scan_files(root)


def record_id_claims(root: str) -> dict[str, list[str]]:
    """Canonical record id → every project-relative file that claims it.

    An observer's answer to "is this id unique?" must be the gate's answer:
    the same roots, the same `record_id_of_stem` identity, recursive. Callers
    report `len(claims) > 1` as a duplicate and zero as "no record".
    """
    claims: dict[str, list[str]] = {}
    for found in _record_files(str(root)):
        record_id = state_mod.record_id_of_stem(found.stem)
        if not record_id:
            continue
        claims.setdefault(record_id, []).append(rel_to_root(str(root), str(found)))
    return claims

_RECORD_ID_RE = re.compile(r"[A-Z]+-\d+")
#: The id part of a record stem, for the message a writer reads: `E-001-gate`
#: names id `E-001` (identity is canonicalized by state.record_id_of_stem).
_RECORD_STEM_LABEL_RE = re.compile(r"^([A-Z]+-\d+)")

def _check_duplicate_record_ids(root: str, rel_path: str,
                               record_type: str | None = None) -> tuple[bool, str]:
    """Is this record ID unique across the project? (MEDIUM #2 / ISSUE #61)

    The target file itself is excluded by resolved path, so:
    * editing an existing record → unique (no false block);
    * a copy under an archive subdir, a second artifacts tree, or the wrong
      directory → a real duplicate.

    Fast path (Faz 2e): a duplicate is a creation-time defect. When the target
    already exists on disk the write is an edit, and the project-wide scan that
    globs 4 roots is skipped entirely — a record deleted then re-created with a
    colliding ID is a rare, pre-broken state the set of projects tolerates.
    Only a genuinely new file pays the scan.

    `record_type` is accepted for backward compatibility and ignored: the record
    ID prefix already carries the type (IR-001 vs QR-001 are different IDs).

    Identity is the canonical record id, not the filename: `E-001.md`,
    `E-001-gate.md` and `E-1.md` are one record, so the second file for an id is
    refused here rather than admitted and reported as an ambiguous anchor by
    every reader afterwards (the recall plane resolves ids canonically).

    Returns (is_unique, reason). An unreadable tree fails open.
    """
    try:
        root = str(root)  # callers pass str; Path is accepted for convenience
        name = pathlib.Path(rel_path).name
        stem = name[:-3] if name.endswith(".md") else name
        record_id = state_mod.record_id_of_stem(stem)
        if not record_id:
            return True, ""  # not a record file — nothing to check
        label_match = _RECORD_STEM_LABEL_RE.match(stem)
        label = label_match.group(1) if label_match else stem

        try:
            if (pathlib.Path(root) / rel_path).exists():
                return True, ""  # edit path: duplicates can't arise
        except OSError:
            pass

        try:
            target_abs = (pathlib.Path(root) / rel_path).resolve()
        except OSError:
            target_abs = None  # unresolvable: fall back to textual comparison

        from .config import MAX_DUPLICATE_CHECK_RECORDS
        others: list[str] = []
        budget = 0
        for found in _record_files(root):
            if state_mod.record_id_of_stem(found.stem) != record_id:
                continue
            budget += 1
            if budget > MAX_DUPLICATE_CHECK_RECORDS:
                break
            try:
                same = target_abs is not None and found.resolve() == target_abs
            except OSError:
                same = False
            if not same:
                others.append(rel_to_root(root, str(found)))

        if others:
            shown = counted_list(sorted(others), 3, noun="path")
            return False, (
                f"Duplicate record ID '{label}' detected: also at {shown}. "
                f"A record ID must identify exactly one file."
            )

        return True, ""

    except Exception as e:
        # Can't check, allow write (fail-open)
        return True, f"(duplicate check skipped: {str(e)[:100]})"

def next_record_number(root: str, prefix: str) -> int:
    """One past the highest `<prefix>-N` in the space the write gate scans.

    A generator used to number from its own canonical directory while the gate
    refused a second file for an id in ANY scan root. In a project that still
    keeps records under a legacy home (`docs/development/QR-001.md`, an
    `metodoloji-output/` tree), auto-numbering therefore proposed the id the gate had
    just refused — on every run, so the default path could not create the
    record at all and only a hand-picked `--sira`/`--id` escaped it. Allocation
    now reads the same files the gate does, so the first number it proposes is
    free there. Unreadable trees are skipped (the gate fails open the same
    way); a caller that still collides is refused by the gate, never silently.
    """
    highest = 0
    for found in _record_files(str(root)):
        record_id = state_mod.record_id_of_stem(found.stem)
        if not record_id:
            continue
        kind, _sep, num = record_id.rpartition("-")
        if kind == prefix:
            highest = max(highest, int(num))
    return highest + 1

_DOD_SECTION_HEAD = re.compile(r"(?ms)^##\s+Definition of Done\b(.*?)(?=^##\s|\Z)")
# Checkbox-form DoD item: `- [ ] DoD-001: …` / `- [x] DoD-002: …`. The
# methodology template writes the token form (`- [DoD-001] …`), which carries no
# state — a rule about checkboxes must stay silent on it rather than read every
# token-form item as unchecked.
_DOD_CHECKBOX_RE = re.compile(r"(?m)^-\s+\[([ xX])\]\s+\**(DoD-\d+)\**")


# A DoD item's first line (either shipped shape) and the indented block under
# it, where `- Verify:` / `- Evidence:` live.
_DOD_ITEM_RE = re.compile(r"(?m)^-\s+(?:\[[ xX]\]\s+)?\[?(DoD-\d+)\]?")


def _dod_items_missing_evidence(content: str) -> list[str]:
    """DoD ids with no `- Evidence:` line, in a story that keeps them.

    Judged only where the convention is ALREADY in use: a story whose DoD
    section carries at least one `- Evidence:` line has adopted the template's
    shape, and an item without one is a claim stated in that vocabulary but not
    backed. A section with no Evidence lines at all predates the convention
    (nine live methodology stories and five cloud-mail ones), and demanding it
    retroactively would refuse finished work over a form it never followed —
    the same conservatism the QR coverage rule applies to prose-only reviews.

    Live case: cloud-mail S-028 is `done`, records Evidence for four of its five
    items, and leaves DoD-003 ("Kod incelemesi tamamlandı (QR)") with only a
    `- Verify:` line. Nobody compared the items to the evidence lines, so the
    checklist read complete while one item named no evidence at all.
    """
    section = _DOD_SECTION_HEAD.search(content)
    if not section:
        return []
    body = section.group(1)
    if "- Evidence:" not in body:
        return []
    starts = [(m.start(), m.group(1)) for m in _DOD_ITEM_RE.finditer(body)]
    missing: list[str] = []
    for index, (pos, item) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(body)
        if "- Evidence:" not in body[pos:end]:
            missing.append(item)
    return missing


def _unchecked_dod_items(content: str) -> list[str]:
    """DoD ids the story's own Definition of Done leaves UNCHECKED.

    A `done` story whose DoD section still shows `- [ ]` items contradicts its
    own status: the record says the work is finished and the checklist says it
    is not. Nothing compared the two — and the disjoint surfaces hid it, because
    the approving QR's table can be all-passed while the story's checklist is
    open (live cloud-mail S-001: `done`, DoD-001/002/004 unchecked, QR-002
    APPROVED). The syncer makes it worse rather than better: `--apply` rewrites
    the story's EMBEDDED QR table to the record's rows, so the drift that the
    commit gate can see disappears while the checklist stays open.

    Checkbox state is a claim about the item, so it is only read where it
    exists: an item in the token form declares no state and is skipped.
    """
    section = _DOD_SECTION_HEAD.search(content)
    if not section:
        return []
    return [item for mark, item in _DOD_CHECKBOX_RE.findall(section.group(1))
            if mark == " "]


def _validate_story_metadata(content: str) -> tuple[bool, str]:
    """Validate AC metadata, Task↔AC mapping, DoD structure, and STATUS field state machine.

    Returns (is_valid, reason).

    S-008 fix (D2 root cause):
    - (a) If story has no experiment_refs in frontmatter (empty refs list
          or no frontmatter), skip the AC 'missing Experiment field' check
          entirely. Per bench invariant: 'not a story with metadata' implies
          the AC's Experiment field is optional (the AC is testing the
          ref validation itself, not a real experiment).
    - (b) If AC is marked [HYPOTHESIS], skip both the 'missing Experiment
          field' and 'Experiment=— but no [HYPOTHESIS] tag' checks. The
          [HYPOTHESIS] tag is an explicit opt-out from the Experiment
          field requirement.
          
    NEW: Status field state machine validation (HIGH #3 / ISSUE #11)
    - Valid states: backlog, ready-for-dev, in-progress, review, done, blocked
    - Valid transitions: backlog → ready-for-dev → in-progress → review → done
    - blocked can transition from/to any state (exception for emergencies)
    """
    issues = []

    # NEW: Validate status field state machine (HIGH #3 / ISSUE #11)
    # Single shared reader (config.story_status): field form or bridge table
    # row. Indented YAML keys (e.g. 'status: APPROVED' under experiment_refs
    # frontmatter) must never match — the vocabulary check would flag
    # 'approved' as an invalid story status.
    current_status = story_status(content)
    if current_status:
        # Valid states in the state machine
        valid_states = {"backlog", "ready-for-dev", "in-progress", "review", "done", "blocked"}
        if current_status not in valid_states:
            issues.append(f"Invalid status '{current_status}'. Valid: backlog, ready-for-dev, in-progress, review, done, blocked")
        # Note: Full transition validation (e.g., backlog→done not allowed) would require
        # knowing previous status. For now, we validate only that current status is legal.

    refs = _parse_experiment_refs(content)
    has_refs = bool(refs)

    # 1. Validate AC metadata
    acs = _parse_ac_metadata(content)
    for ac in acs:
        if has_refs and not ac["is_hypothesis"] and not ac["test"]:
            if not ac["experiment"]:
                issues.append(f"{ac['id']}: missing Experiment field")
            elif ac["experiment"] in ("—", "-"):
                issues.append(f"{ac['id']}: Experiment=— but no [HYPOTHESIS] tag")
        # When has_refs is False OR ac is HYPOTHESIS, Experiment field is optional.
        if not ac["type"]:
            issues.append(f"{ac['id']}: missing Type field")
        if not ac["measured"]:
            issues.append(f"{ac['id']}: missing Measured field")
        if not ac["verify"]:
            issues.append(f"{ac['id']}: missing Verify field")

    # 2. Validate Task↔AC mapping
    tasks = _parse_task_ac_refs(content)

    # A `done` story must have measured SOMETHING. The [HYPOTHESIS] opt-out is
    # for a story still being written, and nothing else closes it: every AC
    # unmeasured, status flipped to done, and the chain reads green — the
    # exact shape a real session shipped (Agently S-001, 2026-11-16: six ACs,
    # all `Experiment: —` / `Measured: false` / [HYPOTHESIS], story marked ready).
    # Tier 1 is exempt by policy (trivial/doc/hotfix needs no measured basis).
    if current_status == "done" and acs:
        from .config import story_rigor_label, story_rigor_tier
        if story_rigor_tier(content) >= 2 and not any(
                ac["measured"] == "true"
                or ac["experiment"] not in ("", "—", "-") for ac in acs):
            issues.append(
                "Story is 'done' but no acceptance criterion is measured "
                "(every AC is Measured: false / Experiment: —). Set "
                "`Measured: true` on the ACs the verification actually "
                "satisfied, or keep the story at review until one is measured. "
                f"Binding rule: {story_rigor_label(content)}.")

    # A `done` story contradicts itself if its own DoD checklist is still open.
    # The `done`-needs-a-measured-AC rule above asks whether anything was
    # measured; this one asks whether the story still says something is NOT
    # done — a different question, and the one the checklist answers.
    if current_status == "done":
        no_evidence = _dod_items_missing_evidence(content)
        if no_evidence:
            issues.append(
                "Story is 'done' and its Definition of Done records Evidence "
                f"lines, but {', '.join(no_evidence)} has none. Write what "
                "backed it (the command's output, the approving QR record) or "
                "drop the claim.")
        open_items = _unchecked_dod_items(content)
        if open_items:
            issues.append(
                "Story is 'done' but its Definition of Done still leaves "
                f"{', '.join(open_items)} unchecked. Either check the item once "
                "its Evidence line is real, or keep the story at review until "
                "it is.")

    ac_ids = {ac["id"] for ac in acs}
    for task in tasks:
        # E-193: both messages quoted the task with `[:60] + "..."`, so the live
        # denial read `…docs/planning/implementation-rea...` — cut mid-word, and
        # whatever followed (the AC id, a gate token) was gone. Quote through the
        # shared cutter instead: the cut lands on a boundary, an unclosed bracket
        # group is dropped whole, and `…` marks the elision.
        quoted = brief_text(task["task_text"], 60)
        if not task["ac_refs"]:
            issues.append(f"Task without AC reference: {quoted}")
        else:
            for ref in task["ac_refs"]:
                if ref not in ac_ids:
                    issues.append(f"Task references non-existent {ref}: {quoted}")

    # 3. Validate DoD structure
    # Shared with the audit's QR DoD check (.utils.dod_issues) so guard and
    # audit enforce the identical DoD rules (identifier + Verify per item).
    # Same boundary rule as the task/AC parsers: any heading ends the section,
    # so a `### …` sub-block below the DoD cannot leak bullets into it.
    dod_body = _section_body(content, r"Definition\s+of\s+Done")
    if dod_body:
        issues.extend(dod_issues(dod_body))

    if issues:
        # E-195: the join used to print five issues with no sign of the rest;
        # the remainder is now counted so a blocked write cannot read complete.
        from .utils import issue_summary
        return False, issue_summary(issues, 5)
    return True, ""

# --- Methodology Chain Validation ---

@lru_cache(maxsize=256)
def _cached_text(path: str, mtime_ns: int, size: int) -> str:
    """Read a chain record, cached by (mtime_ns, size)."""
    return pathlib.Path(path).read_text(encoding="utf-8", errors="replace")

def _chain_text(path: "pathlib.Path") -> str:
    """Read a chain record once per file inside one frozen read operation.

    The commit-gate story check asks for the same record's text again and again:
    470 asks over 62 distinct files on this tree (2026-12-16). Every ask used to
    `stat` the file to key `_cached_text`, so the content was cached while the
    metadata lookup was not. Inside `freshness.batch()` the tree is frozen (the
    rule every batch cache follows), so the path→text answer is shared; outside
    a batch `batch_cache` hands back a fresh dict every call and each ask still
    stats the file, so a writer or a test sees its edit immediately. The key is
    the canonical absolute path: a relative and an absolute spelling name the
    same file, not two reads.
    """
    from . import freshness as _freshness  # noqa: PLC0415 (keep the guard import-light)
    cache = _freshness.batch_cache("chain_text")
    spelling = str(path)
    key = spelling if os.path.isabs(spelling) else os.path.abspath(spelling)
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        st = path.stat()
    except OSError:
        return path.read_text(encoding="utf-8", errors="replace")
    text = _cached_text(str(path), st.st_mtime_ns, st.st_size)
    cache[key] = text
    return text

_RECORD_TITLE_RE = re.compile(r"^#\s+Methodology\s+Record\s*:", re.IGNORECASE | re.MULTILINE)
_NATIVE_STORY_ROW_RE = re.compile(r"^\s*\|\s*Native\s+Story\s*\|", re.IGNORECASE | re.MULTILINE)

@lru_cache(maxsize=256)
def _is_methodology_record(content: str) -> bool:
    """True when the file under scan IS a generated methodology record
    (generator title or Native Story field row) rather than a draft
    awaiting one.

    A pure predicate of the text, asked once per (record, story) pair by the
    coverage walk (`_record_covers_story`): 132 asks over 16 records inside one
    story check, the same text answered again and again (E-300)."""
    return bool(_RECORD_TITLE_RE.search(content) or _NATIVE_STORY_ROW_RE.search(content))

def _plugin_script_cmd(script: str, *args: str) -> str:
    """A runnable command for one of the PLUGIN's own scripts.

    The gate runs in a TARGET project, which does not ship the plugin's
    ``scripts/`` tree — so a remedy that names the script relative to the cwd
    cannot be run where it is printed (E-029, the E-028 Known Gap: the observed
    session's project had no ``scripts/`` dir). Anchor the command at the
    engine's OWN plugin root (``config._METHODOLOGY_ROOT``, the same root
    ``_check_scope_coverage`` derives), so the remedy runs as written.
    """
    from .utils import plugin_script_cmd
    return plugin_script_cmd(script, *args)

def _qr_remedy(root: str, missing_keys: "list[str]") -> str:
    """One `create-qr-record.py --story <real file>` command per missing story.

    Names the story file the operator actually has (resolved with the gate's
    own key precedence); a key that resolves to nothing falls back to the
    conventional `docs/development/stories/<key>.md` path so the command is
    still shaped as a runnable example (E-029).
    """
    from .utils import plugin_project_cmd
    paths = _story_paths_for_keys(root, missing_keys)
    base = pathlib.Path(root)
    cmds = []
    for key in missing_keys:
        rel = paths.get(key, f"docs/development/stories/{key}.md")
        story = pathlib.Path(rel)
        if not story.is_absolute():
            story = base / story
        cmds.append(plugin_project_cmd(
            "scripts/create-qr-record.py", root, "--story", str(story)))
    return "; ".join(cmds)

# A cited experiment has to be *able* to back the criterion. The docstring of
# _validate_methodology_chain has claimed this since it was written ("Every AC
# must reference an approved experiment"), but the code only checked that the
# reference was non-empty — so a story could cite a record that was withdrawn,
# rejected, or still planned and pass every gate. Found on a real project whose
# three stories all cited the same withdrawn E-004: the chain read as valid, and
# the matrix of ACs pointing at a record that measured nothing looked green.
_INERT_EXPERIMENT_STATUSES = ("withdrawn", "rejected", "refused", "planned", "draft")

def _cited_experiment_problem(ref: str, root: str) -> str:
    """Return why `E-NNN` cannot back an AC, or "" when it can.

    The cited id resolves through the state module's one id reader, so a
    slug-named record (`E-056-gate-heading-guard.md`) or a `E-9` spelling names
    the record it means instead of reading as "no record exists".
    """
    from . import freshness as _freshness  # noqa: PLC0415 (keep the guard import-light)
    from .state import record_files  # noqa: PLC0415 (keep the guard import-light)
    # The id space, not one guessed directory: a project that migrated from
    # `metodoloji-output/` (or archived the record) already has the file the gate
    # treats as E's one claim, and "no record exists at docs/experiments/…"
    # sent the reader looking in a directory the project never used.
    #
    # The walk cache is the one of the ENCLOSING read operation, so the 73 AC
    # references in this tree's stories share one walk and one id index instead
    # of re-scanning 357 `.md` files each (measured 2.53s of a 9.2s hook call).
    matches = record_files(root, ref, state_mod.RECORD_SCAN_ROOTS,
                           _freshness.record_walk_cache())
    if not matches:
        return (f"{ref} is cited but no record exists in the project that "
                f"claims that id — the reference has to resolve before it "
                f"can mean anything")
    if len(matches) > 1:
        return (f"{ref} is cited but {len(matches)} records claim that id "
                f"({', '.join(p.name for p in matches)}) — one id has to name "
                f"one file before it can back an acceptance criterion")
    path = matches[0]
    try:
        # The SAME cached read the chain reader uses (E-301): the gate asks this
        # question once per AC reference — 73 reads over 32 distinct records in
        # one story check — and every repeat used to hit the disk again for text
        # that `_chain_text` already holds, keyed by (path, mtime_ns, size).
        text = _chain_text(path)
    except OSError as exc:
        return f"{ref} is unreadable ({exc.__class__.__name__}), so it backs nothing"
    label = _inert_experiment_label(text)
    if not label:
        return ""
    return (
        f"AC cites {ref}, but that record is {label} — an experiment that decided "
        f"nothing cannot back an acceptance criterion. Cite one that decided, or "
        f"rewrite the criterion so a test can decide it"
    )


@lru_cache(maxsize=256)
def _inert_experiment_label(text: str) -> str:
    """Why a record cannot back an AC: "rejected"/"refused"/"withdrawn"/…, or "".

    The two field reads below are pure in the text, and one story check asks
    them once per AC reference over a handful of records (E-301): parsed once
    per text. Name the field that actually made the record inert — a rejected
    record whose Status still reads "completed" is the common shape, and
    reporting the benign status would send the reader looking for a problem that
    is not there.
    """
    m_status = re.search(r"^-\s*\*\*Status:\*\*\s*([^\n]+)", text, re.M)
    status = ""
    if m_status:
        status = m_status.group(1).strip().split()[0].strip("—-,.:;").lower()
    m_decision = re.search(r"^-\s*\*\*Decision:\*\*\s*([A-Za-z]+)", text, re.M)
    decision = m_decision.group(1).strip().upper() if m_decision else ""
    if status not in _INERT_EXPERIMENT_STATUSES and decision not in ("REJECTED", "REFUSED"):
        return ""
    return decision.lower() if decision in ("REJECTED", "REFUSED") else (status or "inert")

def _dangling_test_problem(content: str, root: str) -> str:
    """A cited Test must name a test that exists, or it backs nothing.

    Third category, and the reason it exists: an acceptance criterion like "the
    pin's opacity is 0.18 + 0.82·α^0.6" is not an empirical hypothesis (there is
    nothing to discover) and not a structural declaration (a user can see the
    result). It is a *specification*, decided by running a named test. Without
    this field such a criterion had only two dishonest homes: cite an experiment
    that never measured it, or call it structural and pretend nobody can observe
    it.

    `Test: <path>::<name>` — path relative to the project root, name a literal
    substring of the file. The name is mandatory: a file-level citation would let
    "the tests cover it" through, which is the claim this field exists to make
    checkable. Resolution is the same rule the E and STRUCT references follow —
    a reference that cannot be followed is a comment with extra steps.
    """
    root_path = pathlib.Path(root).resolve()
    for ac in _parse_ac_metadata(content):
        ref = (ac.get("test") or "").strip()
        if not ref:
            continue
        path_part, sep, name = ref.partition("::")
        name = name.strip()
        if not sep or not name:
            return (f"{ac['id']} cites Test '{ref}', which is not a `path::name` "
                    f"reference — name the test, not just the file")
        candidate = (root_path / path_part.strip()).resolve()
        try:
            candidate.relative_to(root_path)
        except ValueError:
            return f"{ac['id']} cites Test '{ref}', but {path_part.strip()} is outside the project"
        if not candidate.is_file():
            return f"{ac['id']} cites Test '{ref}', but {path_part.strip()} does not exist"
        try:
            body = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return (f"{ac['id']} cites Test '{ref}', but {path_part.strip()} is unreadable "
                    f"({exc.__class__.__name__})")
        if name not in body:
            return (f"{ac['id']} cites Test '{ref}', but {path_part.strip()} contains no test "
                    f"named '{name}' — the cited name has to appear in the file")
    return ""

def _validate_methodology_chain(*args, **kwargs):
    """Compatibility delegate to the story-quality chain validator."""
    from . import story_quality as service
    return service._validate_methodology_chain(*args, **kwargs)


# Verified-scope cache: find_approved runs gate.verify (HMAC) over every
# record per call. Cache per (mtime_ns, size) so the SAME call does not
# re-verify one record for every write target it tests. Bounded (128 entries);
# rc=3 (key missing) is never cached — it would stick after --init-secret.
#
# SCOPE, honestly stated (E-053 / F-07): the hook engine is COLD-STARTED per
# call (see mirror.py — "the hook engine is cold-started per call, so an
# in-process throttle never fires"), so this dict never survives past the
# decision that filled it: it collapses the N record verifications inside ONE
# guard call, nothing more. It is not a cross-call cache, and it does not need
# external invalidation — the key IS the invalidation (a deleted, re-created
# or edited record has a different (mtime_ns, size)). The former
# `invalidate_verify_cache()` version counter and the "5-minute TTL" claim
# described a cross-call lifetime this process cannot have; both are gone
# rather than left as documentation of a mechanism that never runs.
_VERIFY_CACHE: dict[str, tuple[tuple[int, int], int, str, float]] = {}

def _cached_verify(rec: str) -> tuple[int, str]:
    """verify_record, memoized by (mtime_ns, size) for THIS call only.

    The key is the invalidation: an edited, re-created or deleted record
    changes it, so a hit can only ever describe the file as it is now. See the
    cache block above for why there is no TTL and no external invalidator.
    """
    import time

    try:
        st = pathlib.Path(rec).stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return verify_record(rec)

    hit = _VERIFY_CACHE.get(rec)
    if hit is not None and hit[0] == key:
        return hit[1], hit[2]

    rc, scope = verify_record(rec)
    if rc != 3:
        if len(_VERIFY_CACHE) >= 128:
            _VERIFY_CACHE.pop(next(iter(_VERIFY_CACHE)))
        _VERIFY_CACHE[rec] = (key, rc, scope, time.time())
    return rc, scope

def _freshness_advice(fresh: dict, root: str = "", rel: str = "") -> str:
    """The remedy a write-time freshness warning offers for one verdict.

    A supersede verdict is not age or drift: the record carries the very
    `Re-Measured-By` line the generic remedy tells the reader to add, so that
    advice sent them in a circle (E-210). The remedy then is the operative
    record, not a marker on the superseded one. When the diagnosed root and
    target are known, the amendment is a runnable rooted command naming the
    project's open plan (E-445), not a bare option name.
    """
    try:
        from . import freshness as fr
        stale = fresh.get("verdict") == fr.STALE
    except Exception:
        stale = False
    try:
        from .utils import amend_plan_command
        amend_cmd = amend_plan_command(root, rel)
    except Exception:
        amend_cmd = "--amend-plan"
    if stale and fresh.get("superseded_by"):
        return ("re-measure in a new E record, or add this file to a "
                f"current record's plan: {amend_cmd}")
    return ("re-measure it, add a `- **Re-Measured-By:**` line, or add "
            f"this file to a current record's plan: {amend_cmd}")

def _record_freshness(root: str, rec_path: str) -> dict | None:
    """Derived freshness of an APPROVED record (E-053), or None when unavailable.

    A VERIFIED token proves the record was not tampered with; it says nothing
    about whether the decision still applies to the code. This derives that
    second answer from the record's own Witness commit + Code Scope (and from a
    Re-Measured-By declaration, which is a supersede). Returns None when the
    plane is switched off or the gate is unreachable — fail-open, never block.

    The anchor is decided by `freshness.annotate` — the plane's ONE owner of
    "what dates this claim" (E-160). This used to re-implement it by hand from
    the Witness line alone, which disagreed with the owner on 41 of 155 shipped
    records and counted each record's own landing commit as drift, so every
    record read STALE at birth and `freshness = deny` could never be enabled.
    """
    try:
        from . import freshness as fr
        if not fr.enabled():
            return None
        path = pathlib.Path(rec_path)
        ann = fr.annotate(root, path.stem)
        age_s = None
        try:
            age_s = max(0.0, time.time() - path.stat().st_mtime)
        except OSError:
            pass
        return {"verdict": ann["verdict"], "reason": ann["reason"],
                "changed": ann["changed"], "age_s": age_s,
                "superseded_by": ann.get("superseded_by") or "",
                "commit": ann.get("commit", ""), "record": path.name}
    except Exception:
        return None

# Cap on the records a commit/deploy freshness row reads: the row must stay
# cheap on the hot path (init-time commit), and a project past this many
# experiment records has bigger inputs than a warning line.
_FRESHNESS_ROW_MAX_RECORDS = 500

def _freshness_chain_row(root: str, blocked_action: str) -> dict:
    """Derived freshness of every APPROVED record: report, or block on request.

    The write path already refuses to open code through a claim the code moved
    past (find_approved). This asks the SAME question at commit/deploy time,
    where the answer can have changed since the write: an approval goes stale
    while its work sits uncommitted in the tree.

    Report-only under the shipped defaults; it blocks only when the operator
    asked for it — `[hooks] freshness = deny` for STALE, `[freshness]
    unknown_policy = deny` for UNKNOWN (both decided by `freshness.blocks`, the
    single place that answers "does this verdict block?"). Fail-open on every
    error: a diagnostic must not wedge a commit.
    """
    try:
        from . import freshness as fr
        if not fr.enabled():
            return {"decision": "allow"}
        # `_load_gate()` returns a BOOL and binds the module to `gate` — the
        # record parser comes from that module (same single source the
        # verification path uses), never from a second parser here.
        if not _load_gate() or gate is None:
            return {"decision": "allow"}
        record_fields = gate.record_fields
    except Exception:
        return {"decision": "allow"}

    stale: list[str] = []
    unknown: list[str] = []
    try:
        # The id space, not `docs/experiments` alone: the write path resolves a
        # claim's record wherever the project keeps it, so the commit/deploy row
        # that reports those approvals must not skip a legacy/archived one.
        e_records = [p for p in state_mod.record_scan_files(root)
                     if state_mod.record_id_of_stem(p.stem).startswith("E-")]
        # E-205: the cap below keeps the hot commit path cheap, but it used to
        # stop without a word — an approval past it was neither CURRENT nor
        # STALE, just unvisited, and the row read as complete. Count what the
        # scan did not reach and say so on both branches.
        total_records = len(e_records)
        e_records = sorted(e_records)[:_FRESHNESS_ROW_MAX_RECORDS]
        approved = []
        for rec in e_records:
            if rec.name == "_template.md":
                continue
            try:
                text = rec.read_text(encoding="utf-8", errors="replace")
                decision = str(record_fields(text).get("Decision", ""))
            except Exception:
                continue
            if decision.startswith("APPROVED"):
                approved.append(rec)
        # E-281: the row asks each approved record its own git question, and one
        # process per question is 12ms of start-up. `annotate_many` WARMS the
        # batch with those asks run concurrently, and `expect` sizes the cache to
        # the visit so no answer is evicted before it is read. The verdicts are
        # still read one record at a time through `_record_freshness` — the same
        # reader every other surface uses (and the same seam tests drive).
        with fr.batch(expect=len(approved)):
            fr.annotate_many(root, [rec.stem for rec in approved])
            for rec in approved:
                info = _record_freshness(root, str(rec))
                if not info:
                    continue
                if info["verdict"] == fr.STALE:
                    stale.append(f"{rec.stem} ({info['reason']})")
                elif info["verdict"] == fr.UNKNOWN:
                    unknown.append(f"{rec.stem} ({info['reason']})")
    except Exception:
        return {"decision": "allow"}

    scan_note = ""
    if total_records > len(e_records):
        scan_note = (
            f"read {len(e_records)} of {total_records} record files "
            f"(cap {_FRESHNESS_ROW_MAX_RECORDS}); the other "
            f"{total_records - len(e_records)} were not measured, so a stale "
            f"approval past the cap stays invisible")

    if not stale and not unknown:
        if scan_note:
            return {"decision": "allow",
                    "methodology_warnings": [f"FRESHNESS SCAN: {scan_note}."]}
        return {"decision": "allow"}
    try:
        from . import freshness as fr
        stale_blocks = bool(stale) and fr.blocks(fr.STALE)
        unknown_blocks = bool(unknown) and fr.blocks(fr.UNKNOWN)
    except Exception:
        stale_blocks = unknown_blocks = False
    if stale_blocks or unknown_blocks:
        parts = []
        # E-204: both the block and the warning counted five approvals and
        # named three, so the reader retired three and was denied again by the
        # two the line never mentioned. The list counts what it withholds.
        if stale_blocks:
            parts.append(f"{len(stale)} approval(s) the code moved past: "
                         + counted_list(stale, 3, noun="approval"))
        if unknown_blocks:
            parts.append(f"{len(unknown)} unverifiable approval(s): "
                         + counted_list(unknown, 3, noun="approval"))
        from .utils import plugin_board_cmd
        retire_cmd = plugin_board_cmd(
            root, "handoff-retire", "--retire", "<key>", "--reason", "<why>")
        return {"decision": "deny",
                "reason": (f"{blocked_action}: freshness denies — "
                           + "; ".join(parts)
                           + ". Re-measure in a new E record, or retire the "
                             f"old one ({retire_cmd}) so the "
                             "claim stops unlocking code."
                           + (f" Scan: {scan_note}." if scan_note else ""))}
    shown = counted_list(stale + unknown, 3, noun="approval")
    return {"decision": "allow", "methodology_warnings": [
        f"FRESHNESS: {len(stale)} approval(s) the code moved past, "
        f"{len(unknown)} unverifiable — " + shown
        + (". This is a report, not a block: `[hooks] freshness = deny` / "
           "`[freshness] unknown_policy = deny` make it one.")]
        + ([f"FRESHNESS SCAN: {scan_note}."] if scan_note else [])}

from .scope_gate import (  # noqa: F401 — stable guard compatibility exports
    _INSTRUMENT_PREFIXES, _STRUCTURAL_DIR, _STRUCTURAL_MIN_JUSTIFICATION)

def find_approved(*args, **kwargs):
    """Compatibility delegate to the scope and structure gate."""
    from . import scope_gate as service
    return service.find_approved(*args, **kwargs)

def _is_instrument_path(*args, **kwargs):
    """Compatibility delegate to the scope and structure gate."""
    from . import scope_gate as service
    return service._is_instrument_path(*args, **kwargs)

def find_staged_instrument(*args, **kwargs):
    """Compatibility delegate to the scope and structure gate."""
    from . import scope_gate as service
    return service.find_staged_instrument(*args, **kwargs)

def _struct_field(*args, **kwargs):
    """Compatibility delegate to the scope and structure gate."""
    from . import scope_gate as service
    return service._struct_field(*args, **kwargs)

def find_structural_declaration(*args, **kwargs):
    """Compatibility delegate to the scope and structure gate."""
    from . import scope_gate as service
    return service.find_structural_declaration(*args, **kwargs)

def guard(json_in: dict) -> dict:
    """PreToolUse guard: block code writes without approved experiment record."""
    norm = normalize_hook_input(json_in)
    tool_name = norm["tool_name"]
    tool_input = norm["tool_input"]
    root = repo_root(json_in)
    _soft_warnings: list[str] = []  # warn-only findings when code_guard=soft

    if norm.get("ambiguous_write_payload"):
        message = (
            "Tool payload has conflicting or incomplete write fields; the guard cannot "
            "identify every possible target safely. Split or correct the operation."
        )
        try:
            hard = hook_gate_mode("code_guard") == "hard"
        except (Exception, SystemExit):
            hard = True
        if hard:
            return {"decision": "deny", "reason": message}
        return {"decision": "allow", "methodology_warnings": [message]}

    if norm.get("truncated_routing_key"):
        # The wire value nests past every plausible tool call, so the engine
        # only ever saw a truncation marker. Allowing it would mean judging a
        # value that was never transmitted — deny, exactly like unparseable
        # input (E-007: the fail-closed half of the parser contract).
        message = (
            f"Tool payload field '{norm['truncated_routing_key']}' is nested past the "
            "engine's depth bound; the value cannot be evaluated. "
            "Send a flat payload."
        )
        try:
            hard = hook_gate_mode("code_guard") == "hard"
        except (Exception, SystemExit):
            hard = True
        if hard:
            return {"decision": "deny", "reason": message}
        return {"decision": "allow", "methodology_warnings": [message]}

    # Hot-path fast exits FIRST:
    if tool_name == "unknown":
        return {
            "decision": "allow",
            "methodology_warnings": [
                f"Unrecognized tool '{norm['raw_tool_name']}' — guard skipped; "
                f"verify this write manually."
            ],
        }

    if tool_name == "terminal":
        _cmd = str(tool_input.get("command", "") or "")
        if not _cmd.strip():
            return {"decision": "allow"}
    elif tool_name in ("file_editor", "notebook_editor"):
        _p = str(tool_input.get("path", "") or "")
        _multi = tool_input.get("paths")
        _has_multi = isinstance(_multi, list) and any(str(x).strip() for x in _multi)
        if not _p.strip() and not _has_multi:
            return {"decision": "allow"}
    elif tool_name not in ("terminal", "file_editor", "notebook_editor"):
        return {"decision": "allow"}

    # Determine targets based on tool
    targets: list[str] = []

    if tool_name == "terminal":
        command = tool_input.get("command", "")
        targets, _var_drop = extract_bash_targets_ex(
            command, powershell=norm["raw_tool_name"] == "PowerShell"
        )

        # Check for secret references in command
        if _secret_ref(command):
            from .utils import plugin_script_cmd
            check_command = plugin_script_cmd(
                "skills/research-experiment/scripts/run_experiment.py",
                "--check-secret")
            return {
                "decision": "deny",
                "reason": "Gate key reference detected in command — blocked. "
                          "To check key presence see the orient digest gate_key line or run "
                          f"{check_command}; never print or cat the key file itself."
            }

        if _var_drop:
            message = (
                "Unresolved write target — guard cannot verify the destination. "
                "Use a literal path or configure code_guard=soft for warn-only handling."
            )
            try:
                hard = hook_gate_mode("code_guard") == "hard"
            except (Exception, SystemExit):
                hard = True
            if hard:
                return {"decision": "deny", "reason": message}
            _soft_warnings.append(message)

    elif tool_name in ("file_editor", "notebook_editor"):
        _paths = tool_input.get("paths")
        if isinstance(_paths, list) and any(str(x).strip() for x in _paths):
            targets = [str(x) for x in _paths if str(x).strip()]
        else:
            path = tool_input.get("path", "")
            if path:
                targets = [path]

    # Fast exit: shell/file write with no resolvable targets
    if not targets:
        # A shell command without a write operator (e.g. `echo $HOME`) stays a
        # plain allow. An unresolved destination was already handled under the
        # active code_guard mode above.
        if _soft_warnings:
            return {
                "decision": "allow",
                "methodology_warnings": _soft_warnings,
            }
        return {"decision": "allow"}

    # Check each target
    for target in targets:
        rel = rel_to_root(root, target)

        # --- Record writes: one id, one file ------------------------------
        # Only story ids were checked here; every other record kind (E, IR, SP,
        # QR, PR) was written unguarded, so a slug-named sibling or an unpadded
        # spelling could fork one id into two files — and then every reader had
        # to call the id ambiguous. Identity lives in the filename, so this
        # needs no content, and an edit takes the fast path in the checker.
        if not _is_story_file(rel) and state_mod.record_id_of_stem(
                pathlib.Path(rel).stem):
            unique, dup_reason = _check_duplicate_record_ids(root, rel)
            if not unique:
                return {"decision": "deny",
                        "reason": f"Duplicate record ID detected: {dup_reason}"}

        # --- Story file validation (runs BEFORE free/code checks) ---
        if _is_story_file(rel):
            try:
                story_content = ""
                if tool_name in ("file_editor", "notebook_editor"):
                    story_content = str(tool_input.get("content", ""))
                    if not story_content.strip():
                        target_path = pathlib.Path(target)
                        if target_path.is_file():
                            story_content = target_path.read_text(encoding="utf-8", errors="replace")
                elif tool_name == "terminal":
                    target_path = pathlib.Path(target)
                    if target_path.is_file():
                        try:
                            story_content = target_path.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            story_content = ""
                            _soft_warnings.append(_unchecked_story_write_warning(rel))
                    else:
                        heredoc = _story_heredoc_body(command, target)
                        if heredoc is not None:
                            story_content = heredoc
                        else:
                            _soft_warnings.append(_unchecked_story_write_warning(rel))

                if story_content:
                    # Duplicate record IDs
                    unique, dup_reason = _check_duplicate_record_ids(root, rel)
                    if not unique:
                        return {
                            "decision": "deny",
                            "reason": f"Duplicate record ID detected: {dup_reason}"
                        }

                    # Validate experiment_refs in frontmatter — ALWAYS deny:
                    valid, reason, cascade = _validate_story_experiment_refs(story_content, root)
                    if not valid:
                        return {
                            "decision": "deny",
                            "reason": f"Story experiment validation failed for {rel}: {reason}"
                        }
                    _soft_warnings.extend(cascade)
            except Exception as exc:
                sys.stderr.write(f"metodoloji: story validation error for {rel}: {exc}\n")
            # Story validation passed — continue to next target
            continue

        # --- Non-story files: free zone and code target checks ---
        if tool_name in ("file_editor", "notebook_editor"):
            try:
                content = str(tool_input.get("content", "") or "")
                if content and _KEY_ACCESS_IN_CONTENT.search(content):
                    return {
                        "decision": "deny",
                        "reason": f"Secret access pattern detected in {rel} — blocked."
                    }
            except Exception as exc:
                sys.stderr.write(f"metodoloji: secret check error for {rel}: {exc}\n")

        # Free zone — no approval needed
        if is_free(rel):
            continue

        # Check if it's a code target
        if not is_code_target(rel):
            continue

        # Optional PreToolUse workflow check (`[workflow] auto_adopt = "hard"`):
        # deny code writes while an in-progress story has no workflow run.
        if hook_gate_mode("workflow.auto_adopt") == "hard":
            unadopted: list[tuple[str, str]] = []
            try:
                from . import reconciler as _reconciler
                unadopted = _reconciler.find_unadopted_stories(
                    root, statuses=("in-progress",))
            except Exception:
                unadopted = []
            if unadopted:
                from .utils import plugin_project_cmd
                shown = counted_list(
                    [f"{sid} ({st})" for sid, st in unadopted],
                    2, noun="story")
                remedy = plugin_project_cmd(
                    "hooks/scripts/workflow.py", root,
                    "adopt", "--story", unadopted[0][0])
                return {
                    "decision": "deny",
                    "reason": (
                        f"No declared workflow run for {shown} "
                        f"([workflow] auto_adopt = hard). Open the run before "
                        f"writing code: `{remedy}`"
                    ),
                }

        # E-065 — plan-first check: a declared Implementation Plan (GRP) on a
        # VERIFIED record is the operation's working set. Set membership after
        # one parse (O(1) per target) — the multi-file operation path that
        # file-by-file scope hunting drowned (10/36 repeated denies in a real
        # session). The plan can only ADD a legitimate working set on top of
        # the record: an in-plan write STILL requires the owning record to be
        # genuinely VERIFIED, and plan-external targets fall through to the
        # Code Scope path below exactly as before.
        try:
            recs_base = pathlib.Path(root) / "docs" / "experiments"
            if recs_base.is_dir():
                plan_rec = plan_mod.active_plan_for(
                    rel, str(recs_base), is_verified=_plan_record_verified)
                # The plan only EVER unlocks under a genuinely VERIFIED record.
                # active_plan_for falls back to an ANY-cover record when nothing
                # is verified (the stop report wants that informational view),
                # so the guard re-checks verification here — otherwise an
                # undecided record's plan would unlock writes and the plan layer
                # would become an approval substitute.
                if plan_rec is not None and _plan_record_verified(plan_rec):
                    continue  # in-plan write under a VERIFIED record — allowed
        except Exception:
            pass  # plan layer must never wedge the guard — Code Scope decides below

        # Find approved record
        approved, detail, fresh = find_approved(rel, root=root)
        if approved:
            # Freshness vocabulary (CURRENT/STALE/UNKNOWN) lives in one module;
            # import it HERE — `fr` was referenced without ever being bound in
            # this scope, so every scope-matched APPROVED record raised
            # NameError, the handler crashed, and the fail-closed wrapper turned
            # the crash into "received no input" on the FIRST write an approval
            # was supposed to unlock (found in a live Hermes session: E-002 was
            # APPROVED and src/app.py still could not be written).
            fr: Any = None
            try:
                from . import freshness as freshness_module
                fr = freshness_module
            except Exception:
                fr = None
            # The approval opened the door, but a door is not a promise: when
            # the code moved past the record's own scope, say so — the write
            # proceeds under `freshness = warn` and the reason rides the
            # warning channel instead of being silently forgotten (E-053).
            if fr and fresh and fresh.get("verdict") != fr.CURRENT:
                quiet = False
                if fresh["verdict"] == fr.UNKNOWN:
                    # `[freshness] unknown_policy = "silent"`: a legacy corpus
                    # with no witnesses is not lectured on every write.
                    try:
                        from . import freshness as _fr
                        quiet = _fr.unknown_policy() == "silent"
                    except Exception:
                        quiet = False
                if not quiet:
                    _soft_warnings.append(
                        f"{rel}: {fresh['record']} is {fresh['verdict']} — "
                        f"{fresh['reason']}; "
                        f"{_freshness_advice(fresh, root, rel)}.")
            continue
        if not approved:
            from .utils import plugin_project_cmd
            project_path = pathlib.Path(root)
            placeholder_record = str(project_path / "docs" / "experiments" / "E-XXX.md")
            # Staged instrument: a bench under a matching undecided record
            # stages BEFORE approval (otherwise the first experiment under
            # code_guard=hard deadlocks: no bench → no measurement → no
            # approval → no bench). Product code has no such path.
            if _is_instrument_path(rel):
                staged, staged_msg = find_staged_instrument(rel, root=root)
                if staged:
                    staged_match = re.search(r"undecided (\S+\.md)", staged_msg)
                    staged_record = (
                        str(project_path / "docs" / "experiments" / staged_match.group(1))
                        if staged_match else placeholder_record)
                    measurement_command = plugin_project_cmd(
                        'skills/research-experiment/scripts/run_experiment.py', root,
                        '--record', staged_record,
                        '--run', '<cmd>')
                    _soft_warnings.append(
                        f"{rel}: {staged_msg} — instrument staging only; the "
                        f"decision still requires a gate measurement run: "
                        f"{measurement_command}, "
                        f"and product code stays closed until VERIFIED")
                    continue
            structural_diag = ""
            if not _is_instrument_path(rel):
                declared, smsg = find_structural_declaration(rel, root=root)
                if declared:
                    _soft_warnings.append(
                        f"{rel}: {smsg} — this write is NOT backed by a measurement; "
                        f"a QR must ratify the declaration before the story closes.")
                    continue
                structural_diag = smsg
            run_command = plugin_project_cmd(
                'skills/research-experiment/scripts/run_experiment.py', root,
                '--record', placeholder_record, '--run', '<cmd>')
            msg = (f"No approved experiment record for {rel}: {detail}. "
                   f"Create a hypothesis, measure, and get approval with "
                   f"{run_command}")
            if not _is_instrument_path(rel):
                msg += _structural_write_hint(structural_diag)
            msg += _out_of_root_note(rel, target)
            if _is_instrument_path(rel):
                msg += (f" Note: '{rel}' is a measurement bench — benches "
                        f"stage BEFORE approval: write docs/experiments/E-XXX.md "
                        f"first with '{rel}' in its Code Scope, then write the bench.")
            try:
                if (not pathlib.PurePosixPath(rel).suffix
                        and (pathlib.Path(root) / rel).is_dir()):
                    msg += (f" Note: '{rel}' is a directory, not a file — the guard gates "
                            f"file writes; address the full file path inside it.")
            except OSError:
                pass
            # E-065: the actionable remediation for plan-external targets —
            # the operation's plan can absorb the file WITHOUT re-measurement
            # (mechanically chained, HMAC-signed). Replaces the retry loop the
            # old static deny text fed (_prior_attempts history).
            amend_command = plugin_project_cmd(
                'skills/research-experiment/scripts/run_experiment.py', root,
                '--amend-plan', placeholder_record,
                '--files', rel, '--reason', '"<why>"')
            msg += (f" Plan path (E-065): if '{rel}' belongs to this operation's "
                    f"declared plan, add it without re-measuring: "
                    f"{amend_command}. "
                    f"A decided record refuses amendment — open a new E record instead.")
            try:
                tries = _prior_attempts(root, rel)
                if tries >= 3:
                    next_command = plugin_project_cmd(
                        'skills/research-experiment/scripts/run_experiment.py', root,
                        '--record', placeholder_record, '--run', '<cmd>')
                    msg += (f" This is attempt #{tries + 1} on the same target — retrying "
                            f"the write cannot succeed. Next: create docs/experiments/E-XXX.md "
                            f"from docs/experiments/_template.md with this target in Code Scope, "
                            f"then run {next_command}. ")
            except Exception:
                pass

            if hook_gate_mode("code_guard") == "soft":
                _soft_warnings.append(msg)
                continue
            return {"decision": "deny", "reason": msg}

    if _soft_warnings:
        return {"decision": "allow", "methodology_warnings": _soft_warnings}

    return {"decision": "allow"}

# --- Quality Gate (PreToolUse, terminal) ---

def _is_absolute_target(rel: str) -> bool:
    """True when the (normalized) target path is not project-relative."""
    return bool(re.match(r"^[a-zA-Z]:[/\\]", rel) or rel[:1] == "/")

def _structural_write_hint(diagnosis: str = "") -> str:
    """Remedy for non-measurable code: declare a Structural Scope, with its format.

    A denied write used to offer only experiment-record remedies, so an agent
    with scaffold work had to guess the structural door. When a declaration
    covers the path but was ignored (for example YAML frontmatter instead of
    bullet lines), name the rejected file and the reason instead of hiding it.
    """
    template = "/".join((*_STRUCTURAL_DIR, "_template_STRUCT.md"))
    hint = (
        " If this path carries no measurable claim, declare a Structural Scope "
        f"as a top-level docs/development/structural/STRUCT-NNN.md (or "
        f"STRUCT-NNN-<slug>.md) from {template}: "
        "write '- **Status:** declared', '- **Scope:** <glob>' and "
        "'- **Justification:** <at least 40 characters>' as bullet lines "
        "(YAML frontmatter is not read). Keep the heading id equal to the "
        "filename id. If Status is ratified, add '- **Reviewed-By:** "
        "QR-<digits>' naming an existing QR record whose Status is APPROVED.")
    if diagnosis.startswith("structural declaration rejected"):
        return f" {diagnosis[0].upper()}{diagnosis[1:]}.{hint}"
    return hint


def _out_of_root_note(rel: str, target: str = "") -> str:
    """Honest remediation text when the denied target lies outside the project.

    Real opencode session (2026-09-30): an edit of the INSTALLED plugin's own
    source was denied with the generic "create E-XXX" advice, illustrated by a
    record from an unrelated project — implying a project-relative approval
    path that a path outside the project does not have. Scope matching runs on
    the full path, so only an absolute Code Scope entry can cover such a
    target; and plugin source trees in a consuming project stay behind the
    gate BY DESIGN (see PLUGIN_FREE_PREFIXES — self-modification is released
    only when the guarded project IS the methodology repository).

    The plugin-tree check runs on the ORIGINAL target, not the project-relative
    rel: when the plugin install sits under the project root rel_to_root()
    strips the root, so rel no longer carries the absolute path the membership
    test needs.
    """
    if not rel:
        return ""
    try:
        from .config import _METHODOLOGY_ROOT
        metho = norm_path(str(_METHODOLOGY_ROOT)).rstrip("/")
        abs_n = norm_path(target) if target else norm_path(rel)
    except Exception:
        return ""
    if metho and (abs_n == metho or abs_n.startswith(metho + "/")):
        return (f" Note: '{rel}' is inside the installed metodoloji plugin tree, "
                f"outside this project — consuming projects keep plugin source "
                f"(hooks/, scripts/, skills/) behind the gate by design. "
                f"The supported change path is the metodoloji repository itself, "
                f"where those trees are a self-modification free zone; a record "
                f"in this project can only cover this path via an absolute Code "
                f"Scope entry.")
    if not _is_absolute_target(rel):
        return ""
    return (f" Note: '{rel}' is outside the project root — scope matching runs "
            f"on this full path, so a record in this project can only cover it "
            f"via an absolute Code Scope entry, never a project-relative glob.")

def _prior_attempts(root: str, rel: str) -> int:
    """Prior write attempts at the same target in the audit trail (bounded, fail-open).

    2026-09-25 LIMX session: 10 identical denies for scripts/bench/gemv_bench.c
    and 36 for docs/arge — the deny text never changed, so neither did the
    agent's behavior. The count lets the deny escalate instead of repeating
    itself (see guard()). Only runs on the deny path, so the hot path pays
    nothing; the trail holds writes only (read-only calls are skipped), so
    every hit is a genuine attempt.
    """
    if not rel or len(rel) < 4:
        # A 1–3 char needle ("x", "E", "1") matches half the trail, so it
        # reported "attempt #59" on a first denial (E-174). No real target is
        # that short.
        return 0
    try:
        from .config import log_file
        log_path = pathlib.Path(root).absolute() / log_file()
        with open(log_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return 0
    n = 0
    needle = rel.replace("\\", "/").lstrip("/")
    # Boundary-delimited match: the target must appear as a token, not as a
    # substring of a longer word or command (`src/app.ts` inside
    # `src/app.tsx`, or `x` inside every line that contains an x).
    token = re.compile(r"""(?:^|["'\s/(\\])""" + re.escape(needle)
                       + r"""(?:$|["'\s)/\\])""")
    for line in tail.splitlines():
        if needle and token.search(line.replace("\\", "/")):
            n += 1
    return n

def _is_git_commit(command: str) -> bool:
    """True if command is a git commit (or git commit -am, etc.)."""
    return bool(re.search(r"\bgit\b.*\bcommit\b", command))

# Roots that can hold a story file, project-relative with the glob that names
# a story in that root. Methodology records live in docs/development/stories
# (`S-*.md`), but the plugin config's `implementation_artifacts` default points
# at docs/development/native — a project on the config layout writes its story
# drafts (`{story_key}.md`, e.g. `1-1-bench-in-ci.md`) there. Scanning only the
# stories root let such a project reach `done` with the QR/SP/IR gates silently
# not firing (fikir deep-check 2026-10-01: "sprint vs sprint-status" confusion
# was, underneath, a done story the gate could not see). Templates (`_*.md`)
# and the sprint-status board (`.yaml`) are not stories and are skipped.
from .story_quality import (  # noqa: F401 — stable guard compatibility surface
    _STORY_READ_ROOTS, _STORY_KEY_FIELD_RE, _SP_REF_RE, _IR_REF_RE, _E_REF_RE,
    _SUBJECT_LABEL_RE, _DECLARED_KEY_RE, _DECLARED_PATH_RE, _QR_SECTION_RE,
    _QR_PATH_RE, _QR_STATUS_RE, _QR_STATUS_ROW_RE)

def _iter_story_files(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._iter_story_files(*args, **kwargs)

def _first_heading(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._first_heading(*args, **kwargs)

def _qr_status(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._qr_status(*args, **kwargs)

def _qr_is_approved(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._qr_is_approved(*args, **kwargs)

def _record_id_token(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._record_id_token(*args, **kwargs)

def _names_in(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._names_in(*args, **kwargs)

def _declared_story_names(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._declared_story_names(*args, **kwargs)

def _declaration_covers(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._declaration_covers(*args, **kwargs)

def _record_covers_story(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._record_covers_story(*args, **kwargs)

def _story_key_of(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._story_key_of(*args, **kwargs)

def _story_paths_for_keys(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._story_paths_for_keys(*args, **kwargs)

def _methodology_mirror_map(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._methodology_mirror_map(*args, **kwargs)

def _find_done_stories_without_record(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._find_done_stories_without_record(*args, **kwargs)

def _find_done_stories_without_qr(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._find_done_stories_without_qr(*args, **kwargs)

def _find_done_stories_without_pr(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._find_done_stories_without_pr(*args, **kwargs)

def _find_done_stories_without_sp(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._find_done_stories_without_sp(*args, **kwargs)

def _find_done_stories_without_ir(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._find_done_stories_without_ir(*args, **kwargs)

def _board_key_identity(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._board_key_identity(*args, **kwargs)

def board_story_keys_without_records(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service.board_story_keys_without_records(*args, **kwargs)

def _check_all_stories_quality(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._check_all_stories_quality(*args, **kwargs)

def _qr_table_has_pending(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._qr_table_has_pending(*args, **kwargs)

def _check_qr_table_coherence(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._check_qr_table_coherence(*args, **kwargs)

def _check_qr_coverage(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._check_qr_coverage(*args, **kwargs)

def _check_qr_approval(*args, **kwargs):
    """Compatibility delegate to the story-quality service."""
    from . import story_quality as service
    return service._check_qr_approval(*args, **kwargs)

def _needs_scope(norm: str) -> bool:
    """True if an edited path is CODE the write gate would ask a scope for.

    ONE reader of that question for this mirror: the pre-filter below and the
    miss loop must agree, or the filter would drop a file the loop would have
    reported. Mirrors the write path exactly — `is_code_target` decides, the
    `.md`-under-docs branch predates the classifier, and `is_free` exempts the
    same surfaces the guard exempts.
    """
    if not is_code_target(norm):
        return False
    if norm.endswith((".md",)) and norm.startswith(("docs/",)):
        return False
    return not is_free(norm)


def _check_scope_coverage(root: str) -> tuple[list[str], bool]:
    """Edited files (work-tree + untracked) sitting outside every approved scope.

    Mirror of check-plugin §3b at commit time (warn-only here — the write-time
    gate is guard itself; this surfaces the gap when the commit is about to
    happen). Reads each APPROVED record's Code Scope with the gate's own
    matcher (single source), verifies tokens like §3b, and exempts the same
    free surfaces utils.is_free exempts. The gate module resolves from the
    ENGINE's own plugin root (never from the project — user projects don't
    carry skills/ at their root).

    Verifies only the approvals that COULD cover an edited file (E-287). The
    answer is a union — "does some genuine approval cover this path?" — so a
    record whose scope matches none of the edited paths cannot change it, and
    its token is not read. The mirror used to verify every record with a scope
    on every commit: 264 verifications and 0.60s on this tree to answer a
    question about zero files, because in the dogfood repo the plugin's own
    trees are the free zone. The narrowing cannot hide a miss: the surviving
    set is filtered by the same `scope_matches` the union is built with, so
    every record that could cover a reported file is still verified, and a
    record that covers nothing covers nothing.
    """
    plugin_root = pathlib.Path(__file__).resolve().parents[3]
    gate_scripts = plugin_root / "skills" / "research-experiment" / "scripts"
    if not (gate_scripts / "run_experiment.py").is_file():
        return [], False  # engine without its gate companion — fail-open
    sys.path.insert(0, str(gate_scripts))
    try:
        import run_experiment as gate_mod  # type: ignore
    except Exception:
        return [], False  # fail-open: this mirror must never block commits alone
    finally:
        # Remove on success and failure; repeated calls must not pile paths up.
        try:
            sys.path.remove(str(gate_scripts))
        except ValueError:
            pass
    edited: list[str] = []
    ran = True
    # F1/T-09: envelope over the 10s PreToolUse budget — each git call gets
    # the REMAINING time, so two hanging gits can never jointly exceed it.
    deadline = time.monotonic() + SCOPE_GIT_TIMEOUT_SECONDS
    for args in (["git", "-C", root, "diff", "--name-only", "HEAD"],
                 ["git", "-C", root, "ls-files", "--others", "--exclude-standard"]):
        # stdin=DEVNULL: under pytest capture on Windows the inherited std
        # handles can be invalid and git intermittently dies with WinError 6
        # ("The handle is invalid"); a fresh stdin sidesteps the race, and the
        # short retry covers the residual flake. Guard must never raise here:
        # the mirror is advisory and its failure is silent by design.
        for attempt in range(3):
            remaining = deadline - time.monotonic()
            if remaining < 1:
                return [], False  # budget spent — fail-open, not ran
            try:
                out = subprocess.run(
                    args,
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=min(SCOPE_GIT_TIMEOUT_SECONDS, remaining),
                    stdin=subprocess.DEVNULL)
                if out.returncode != 0:
                    # git itself rejected the invocation (e.g. rc=129 "Not a
                    # git repository"): not a clean run — never treat its
                    # empty output as evidence of a clean tree.
                    return [], False
                break
            except (OSError, subprocess.TimeoutExpired):
                if attempt == 2:
                    return [], False  # git unavailable/timed out — fail-open, not ran
        edited += [l.strip() for l in out.stdout.splitlines() if l.strip()]

    # Only CODE paths reach the union: a sprint-status.yaml or a docs page never
    # needed a scope, so it is not a reason to read any record's token. An edit
    # set with no such path is answered by the git call alone (E-287).
    wanted = [norm for norm in (f.replace("\\", "/") for f in edited)
              if _needs_scope(norm)]
    if not wanted:
        return [], ran

    scopes = []
    exp_dir = pathlib.Path(root) / "docs" / "experiments"
    try:
        records = sorted(exp_dir.glob("E-*.md"))
    except OSError:
        records = []
    # The engine's ONE reader of "is this approval genuine, and what does it
    # cover?" — `_cached_verify` runs the gate's verify and the gate's scope
    # read, memoized for this call. This loop used to re-implement both: it read
    # and parsed each record itself (`record_fields(rec.read_text())`), then ran
    # an UNCACHED `verify()` that read and parsed the same file four more times.
    # So one commit parsed every approved record five times and verified some of
    # them twice (find_approved had already verified whatever it touched), and
    # this mirror was a second reader of the very rule `verify_record` owns.
    # rc 0/2 is exactly "APPROVED and genuine" — the Decision filter it replaces
    # — so the set of scopes is unchanged; the reads and parses are not (E-286).
    #
    # The scope pre-filter is the union's own algebra, not a heuristic: the
    # answer asks whether SOME genuine approval covers each `wanted` path, so a
    # record matching none of them cannot contribute. Its scope comes from the
    # engine's cached reader — the same field, one parse, no token read (E-287).
    if not _load_gate() or gate is None:
        return [], False  # gate unreachable — fail-open, never a false miss
    for rec in records:
        if rec.name == "_template.md":
            continue
        try:
            own = record_scope_cached(str(rec))
        except Exception:
            continue
        if not own or own.strip().lower() == "none":
            continue
        if not any(gate_mod.scope_matches(own, path) for path in wanted):
            continue
        try:
            rc, sv = _cached_verify(str(rec))
        except Exception:
            continue
        if rc not in (0, 2):
            continue
        if sv and sv.strip().lower() != "none":
            scopes.append(sv)

    misses = [norm for norm in wanted
              if not any(gate_mod.scope_matches(sv, norm) for sv in scopes)]
    # A valid Structural Scope declaration covers non-measurable code by design;
    # reporting it as "outside every approved Code Scope" told a scaffold-only
    # story to open an E record it must not fabricate. Keep a path only when
    # neither an approval nor a valid declaration covers it.
    remaining = []
    for norm in misses:
        try:
            declared, _msg = find_structural_declaration(norm, root=root)
        except Exception:
            declared = False
        if not declared:
            remaining.append(norm)
    return remaining, ran

def quality(json_in: dict) -> dict:
    """Run commit quality checks (kept as the stable guard-module entrypoint)."""
    from .quality_gate import quality as run_quality_gate
    return run_quality_gate(json_in, guard_module=sys.modules[__name__])

def _apply_gate_strictness(result: dict, gate_key: str) -> dict:
    """Soft mode → a gate deny becomes warn-only allow.

    gate_key is the config key that controls this gate (quality_gate or
    deploy_guard). Read live (per-call) so config changes apply without reload.
    """
    if result.get("decision") != "deny":
        return result
    from .config import hook_gate_mode
    if hook_gate_mode(gate_key) != "hard":
        return {"decision": "allow", "methodology_warnings": [result["reason"]]}
    return result

def _check_gate_records(root: str, blocked_action: str, include_pr: bool = False) -> dict:
    """Run shared IR → QR → SP → [PR] checks via the stable guard surface."""
    from .record_chain_gate import check_gate_records
    return check_gate_records(
        root, blocked_action, include_pr=include_pr,
        guard_module=sys.modules[__name__],
    )

# Workflow thresholds that deserve a human rather than an automatic step
# (E-175): forcing a completion, blocking a run, and declaring one. Ordinary
# `complete` calls flow, because `dev-auto` is deliberately unattended.
_WORKFLOW_THRESHOLDS = {
    "complete": "forcing a stage completion (`--force`)",
    "block": "blocking the run",
    "create": "declaring a workflow run",
}


def _workflow_threshold(command: str) -> str:
    """The confirm-worthy kernel step INVOKED in `command`, or "".

    Token-based, not a text search: a quoted sentence that merely names
    `workflow.py complete` is not an invocation (the lesson of E-174's deploy
    edge). Shares the shell-token parser with audit (E-537) so global options
    before the verb (`workflow.py --project-root DIR complete --force`) and
    chained invocations are recognised as the same command.
    """
    from .workflow_cmd import invocations
    for run in invocations(command):
        verb = run["verb"]
        if verb not in _WORKFLOW_THRESHOLDS:
            continue
        if verb == "complete" and not any(
                t == "--force" or t.startswith("--force=")
                for t in run["args"]):
            continue
        return _WORKFLOW_THRESHOLDS[verb]
    return ""


def pre(json_in: dict) -> dict:
    """Combined PreToolUse gate: guard + quality + deploy in ONE process.

    hooks/hooks.json used to fire three separate hook processes per tool
    call (guard for Write/Edit/terminal, quality + deploy for Bash/terminal
    — a `terminal` call paid 3x sh-dispatch + 3x python cold-start). This
    runs all three checks sequentially in a single interpreter:

      1. guard()   — experiment approval for code writes (fail-closed)
      2. quality() — git-commit record gate (soft/hard per config)
      3. deploy()  — deploy-command record gate (soft/hard per config)

    Deny wins: the first deny short-circuits (later gates add nothing
    once the call is already blocked). Soft-gate warnings accumulate
    across all three. Non-gated tools exit after guard()'s own fast
    path, so quality()/deploy() only pay normalize() + a regex on the
    hot path — and only git-commit/deploy-shaped commands reach the
    record scans.
    """
    res = guard(json_in)
    if res.get("decision") == "deny":
        return res
    warnings: list[str] = list(res.get("methodology_warnings") or [])

    for gate_key, gate_fn in (("quality_gate", quality), ("deploy_guard", deploy)):
        try:
            r = gate_fn(json_in)
        except Exception as exc:
            from .config import hook_gate_mode
            warning = (
                f"{gate_key} could not complete ({type(exc).__name__}); "
                "the gate returned no decision."
            )
            try:
                hard = hook_gate_mode(gate_key) == "hard"
            except Exception:
                hard = True
            if hard:
                out: dict[str, Any] = {"decision": "deny", "reason": warning}
                if warnings:
                    out["methodology_warnings"] = warnings
                return out
            warnings.append(warning)
            continue
        if r.get("decision") == "deny":
            out = dict(r)
            if warnings:
                prior = list(out.get("methodology_warnings") or [])
                out["methodology_warnings"] = warnings + prior
            return out
        warnings.extend(r.get("methodology_warnings") or [])

    # A workflow threshold is the user's decision, so ask the user (E-175).
    # Claude Code has an "ask" decision; every other runtime gets a warning the
    # model must relay — an unattended loop is never silently blocked.
    try:
        threshold = _workflow_threshold(
            str(normalize_hook_input(json_in)["tool_input"].get("command") or ""))
    except Exception:
        threshold = ""
    if threshold:
        if os.environ.get("METODOLOJI_RUNTIME", "claude") == "claude":
            return {"decision": "ask",
                    "reason": f"Workflow threshold — {threshold}. Confirm to proceed."}
        warnings.append(
            f"Workflow threshold — {threshold}: ask the user to confirm before continuing.")

    if warnings:
        return {"decision": "allow", "methodology_warnings": warnings}

    # Sync carrier for the close-out relay (H1): batons are posted by skills'
    # `mirror --to` close-outs, but between session edges nothing re-announced
    # them — the mailjs session (2026-09-23) forgot dev-story's code-review
    # hand-off one turn after the close-out posted it. pre() is the only hook
    # on the every-turn path: ship mirror's pending_note through PostToolUse
    # (audit.py throttles the repeat and mirrors the warning shape). Mirrors
    # the gate contract: announce-only, never consumes, never blocks,
    # fail-open.
    try:
        from .mirror import pending_note
        note = pending_note(os.path.abspath(repo_root(json_in)))
        if note:
            return {"decision": "allow", "methodology_warnings": [note]}
    except Exception:
        pass
    return {"decision": "allow"}

def deploy(json_in: dict) -> dict:
    """Run deployment checks (kept as the stable guard-module entrypoint)."""
    from .deploy_gate import deploy as run_deploy_gate
    return run_deploy_gate(json_in, guard_module=sys.modules[__name__])
