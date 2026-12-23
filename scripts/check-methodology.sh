#!/bin/bash
# check-methodology.sh — Methodology chain validation script
# Was referenced as INFRA_FILES in Config.py but was missing.
# Validates the whole methodology chain: E → S → QR → PR + the development
# gates (IR → SP → PR), so a closed gate can never read as "0 issues".
# CHECK 8 (template hygiene) catches a template's own guidance shipped into a
# record — see B-006/E-070.
#
# Usage: sh scripts/check-methodology.sh [--fix] [--verbose] [--only N[,N...]]
#
# --only runs the named CHECK blocks and skips the rest, printing a SKIP line
# for each skipped block and a PARTIAL RUN banner in the summary. It exists so a
# unit test can drive the ONE block it asserts on instead of paying for a full
# 161-record corpus scan: 17 tests × the whole script was ~37 minutes of suite
# time (E-124). A partial run is never a gate result — the operator/CI run is
# this script with no selector.
#
# Exit codes:
#   0 = all checks passed
#   1 = methodology violations found
#   2 = script error

set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# Project root = the target project being validated, NOT the methodology repo.
# Resolve from the standard env vars like the hook engine does.
PROJECT_ROOT="${OPENHANDS_PROJECT_DIR:-${CLAUDE_PROJECT_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}}"

# Python interpreter for the engine-backed check. CHECK 6 resolves the board's
# story keys through the ENGINE's own vocabulary (hooks/engine/modules/guard.py)
# instead of a second copy of the declared-label rule: two copies is exactly how
# the story-key grammar drifted apart before (E-028). An empty PY degrades to a
# named warning, never to a silent pass.
PY=
for cand in python3 python py; do
    if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done

# Quote one path for a printed remedy so spaces and apostrophes survive a
# copy-paste from any cwd (E-471).
_sq() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

FIX_MODE=false
VERBOSE=false

# Newest-first glob expander (mirrors run-hook.sh) — used by CHECK 1 discovery.
_join_newest_first() {
    for d in $1; do
        [ -d "$d" ] && printf '%s %s\n' "$(stat -c %Y "$d" 2>/dev/null || stat -f %m "$d" 2>/dev/null || echo 0)" "$d"
    done | sort -rn | cut -d' ' -f2-
}

ONLY=""
_expect_only=false
for arg in "$@"; do
    if [ "$_expect_only" = true ]; then
        ONLY="$arg"
        _expect_only=false
        continue
    fi
    case "$arg" in
        --fix) FIX_MODE=true ;;
        --verbose) VERBOSE=true ;;
        --only) _expect_only=true ;;
        --only=*) ONLY="${arg#--only=}" ;;
        *)
            echo "unknown argument: $arg" >&2
            echo "usage: check-methodology.sh [--fix] [--verbose] [--only N[,N...]]" >&2
            exit 2 ;;
    esac
done
if [ "$_expect_only" = true ]; then
    echo "--only needs a value (e.g. --only 7 or --only 7,8)" >&2
    exit 2
fi

# Space-delimited selection set (" 7 8 ") or empty for a full run.
ONLY_LIST=""
if [ -n "$ONLY" ]; then
    for _n in $(printf '%s' "$ONLY" | tr ',' ' '); do
        case "$_n" in
            1|2|3|4|5|6|7|8|9|10) ONLY_LIST="$ONLY_LIST $_n " ;;
            *) echo "unknown check '$_n' in --only (valid: 1..10)" >&2; exit 2 ;;
        esac
    done
fi

# 0 = run the block; 1 = skip it (and say so, so a partial run can never read
# as a clean full pass).
_want_check() {
    if [ -z "$ONLY_LIST" ]; then
        return 0
    fi
    case "$ONLY_LIST" in
        *" $1 "*) return 0 ;;
    esac
    printf 'SKIP: CHECK %s not selected (--only %s)\n' "$1" "$ONLY"
    return 1
}

ISSUES=0
WARNINGS=0

log_issue() {
    ISSUES=$((ISSUES + 1))
    echo "❌ ISSUE: $1"
}

log_warn() {
    WARNINGS=$((WARNINGS + 1))
    echo "⚠️  WARN: $1"
}

# _dup_fields FILE LABEL...
# Prints each LABEL that appears more than once at the start of a bullet
# (`- **Label:** …`). A record regenerated in place keeps the old block and
# appends the new one, so the file ends up carrying two Sprint goals, two
# capacities, two block lists — and every single-value reader silently picks
# the first (real Agently session, 2026-11-16: SP-001 was written three times
# and its Blockers block said "34 files" in one copy and "7 files" in the
# other; nothing flagged it). One field, one owner.
_dup_fields() {
    _df_file=$1; shift
    for _df_label in "$@"; do
        _df_n=$(grep -cE "^[[:space:]]*-[[:space:]]*\*\*${_df_label}:\*\*" "$_df_file" 2>/dev/null || true)
        [ "${_df_n:-0}" -gt 1 ] && printf '%s (%s×)\n' "$_df_label" "$_df_n"
    done
    return 0
}

log_ok() {
    if [ "$VERBOSE" = true ]; then
        echo "✅ OK: $1"
    fi
}

# The plugin root is identified by the hook entry points every install ships
# (*/customize.toml persistent_facts point at {metodoloji-root}/...). Resolve it
# the same way run-hook.sh does; fall back to this repo (dogfooding: repo == plugin).
#
# Resolution happens OUTSIDE the CHECK blocks: later checks (deferred-work,
# skip lines, template scope) read $METODOLOJI_ROOT, so a scoped `--only 7`
# run must still resolve it (E-124).
METODOLOJI_ROOT="${METODOLOJI_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}"
if [ -z "$METODOLOJI_ROOT" ]; then
    # Fixed candidates first, then versioned cache globs (newest first),
    # mirroring run-hook.sh's discovery list.
    for cand in "$SCRIPT_DIR/.."; do
        if [ -f "$cand/hooks/scripts/hook-entry.sh" ]; then METODOLOJI_ROOT="$cand"; break; fi
    done
fi
if [ -z "$METODOLOJI_ROOT" ]; then
    for cand in $(_join_newest_first "$HOME/.claude/plugins/marketplaces/metodoloji") \
                $(_join_newest_first "$HOME/.claude/plugins/cache/metodoloji/metodoloji/*") \
                $(_join_newest_first "$HOME/.claude/plugins/cache/metodoloji/*/*") \
                $(_join_newest_first "$HOME/.claude/plugins/cache/yunusgungor/metodoloji/*") \
                $(_join_newest_first "$HOME/.openhands/plugins/cache/*") \
                "$HOME/.openhands/plugins/installed/metodoloji"; do
        if [ -f "$cand/hooks/scripts/hook-entry.sh" ]; then METODOLOJI_ROOT="$cand"; break; fi
    done
fi
if [ -z "$METODOLOJI_ROOT" ]; then
    METODOLOJI_ROOT="$SCRIPT_DIR/.."
fi

# ─── CHECK 1: the chain spec and its dispatcher exist (plugin-canonical) ───
if _want_check 1; then
echo "═══════════════════════════════════════════════════"
echo "CHECK 1: Methodology Files"
echo "═══════════════════════════════════════════════════"

for f in hooks/workflow/builtin/methodology-chain.json hooks/scripts/chain-gate.py; do
    if [ -f "$METODOLOJI_ROOT/$f" ]; then
        log_ok "$f exists (plugin root)"
    else
        log_issue "$f is MISSING in plugin root ($METODOLOJI_ROOT) — the record chain is broken"
    fi
done
fi

# ─── CHECK 2: docs/development/ structure ───
if _want_check 2; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 2: Development Directory Structure"
echo "═══════════════════════════════════════════════════"

for d in docs/development docs/development/stories docs/quality docs/experiments; do
    if [ -d "$PROJECT_ROOT/$d" ]; then
        log_ok "$d/ exists"
    else
        log_warn "$d/ is MISSING — creating"
        if [ "$FIX_MODE" = true ]; then
            mkdir -p "$PROJECT_ROOT/$d"
            echo "  → Created $d/"
        fi
    fi
done

# Canonical story template lives in stories/ (legacy docs/development/
# _template_S.md was removed — accept it as a fallback, not a requirement).
if [ -f "$PROJECT_ROOT/docs/development/stories/_template_S.md" ]; then
    log_ok "docs/development/stories/_template_S.md exists"
elif [ -f "$PROJECT_ROOT/docs/development/_template_S.md" ]; then
    log_warn "legacy docs/development/_template_S.md in use — move to docs/development/stories/_template_S.md"
else
    log_issue "docs/development/stories/_template_S.md is MISSING — required by bridge doc §2.3"
fi
fi

# ─── CHECK 3: Story files have methodology references ───
if _want_check 3; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 3: Story Files — Methodology References"
echo "═══════════════════════════════════════════════════"

STORY_COUNT=0
STORY_WITH_REFS=0
STORY_WITHOUT_REFS=0

for story_file in "$PROJECT_ROOT"/docs/development/stories/S-*.md; do
    [ -f "$story_file" ] || continue
    STORY_COUNT=$((STORY_COUNT + 1))
    basename_story=$(basename "$story_file")

    # Check if native story reference exists
    if grep -q "Native Story\|native_story" "$story_file" 2>/dev/null; then
        STORY_WITH_REFS=$((STORY_WITH_REFS + 1))
        log_ok "$basename_story has native story reference"
    else
        STORY_WITHOUT_REFS=$((STORY_WITHOUT_REFS + 1))
        log_warn "$basename_story missing native story reference"
    fi
done

if [ "$STORY_COUNT" -eq 0 ]; then
    log_warn "No methodology story records found in docs/development/stories/"
else
    echo "  Total story records: $STORY_COUNT"
    echo "  With native refs: $STORY_WITH_REFS"
    echo "  Without native refs: $STORY_WITHOUT_REFS"
fi
fi

# ─── CHECK 4: Experiment records integrity ───
if _want_check 4; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 4: Experiment Records"
echo "═══════════════════════════════════════════════════"

EXP_COUNT=0
EXP_APPROVED=0
EXP_PENDING=0
EXP_REJECTED=0
EXP_RETIRED=0

# Canonical fields are gate-written (see templates/_template_E.md): the gate
# sets `- **Status:** completed` on approval and `- **Status:** REJECTED` on
# rejection, and always writes `- **Decision:** APPROVED|REJECTED`. The legacy
# `Status: APPROVED|PENDING` forms stay accepted for older records.
#
# The PENDING vocabulary is NOT restated here: `scripts/create-record.py` owns
# the canonical status set (`--status-regex`), and this audit asks for it. Two
# hand-kept copies only agreed by hand (E-047/E-048's class), and the drift bit
# once already — a record opened with a draft word the classifier did not know
# (E-110's `proposed`) made itself unclassifiable, so it failed the pytest
# falsifier *while its own gate was measuring* (DW-9). Fallback: when no
# interpreter is available the historical alternation is used, because a check
# that cannot run is worse than one with a stale word list.
EXP_PENDING_RE="planned|PENDING|BEKLİYOR|proposed|draft|in-progress|in progress|active"
if [ -n "$PY" ] && [ -f "$METODOLOJI_ROOT/scripts/create-record.py" ]; then
    _derived=$("$PY" "$METODOLOJI_ROOT/scripts/create-record.py" \
               --status-regex experiment 2>/dev/null)
    if [ -n "$_derived" ]; then EXP_PENDING_RE="$_derived"; fi
fi

for exp_file in "$PROJECT_ROOT"/docs/experiments/E-*.md; do
    [ -f "$exp_file" ] || continue
    EXP_COUNT=$((EXP_COUNT + 1))
    basename_exp=$(basename "$exp_file")

    if grep -qE "(Decision|Status):[* ]*APPROVED|(Decision|Status):[* ]*ONAYLANDI" "$exp_file" 2>/dev/null; then
        EXP_APPROVED=$((EXP_APPROVED + 1))
        log_ok "$basename_exp is APPROVED"
    elif grep -qE "(Decision|Status):[* ]*REJECTED|(Decision|Status):[* ]*REDDEDİLDİ" "$exp_file" 2>/dev/null; then
        EXP_REJECTED=$((EXP_REJECTED + 1))
        log_warn "$basename_exp is REJECTED"
    elif grep -qE "(Status):[* ]*($EXP_PENDING_RE)\b" "$exp_file" 2>/dev/null; then
        EXP_PENDING=$((EXP_PENDING + 1))
        log_warn "$basename_exp is PENDING"
    elif grep -qE "(Status):[* ]*retired\b" "$exp_file" 2>/dev/null; then
        # A retired record was superseded by a replacement that re-measured its
        # claim; it is neither approved nor pending, and it earns its own count
        # so the audit can tell a deliberate retirement from a lost status.
        EXP_RETIRED=$((EXP_RETIRED + 1))
        log_ok "$basename_exp is RETIRED"
    else
        log_warn "$basename_exp status unknown"
    fi
done

if [ "$EXP_COUNT" -eq 0 ]; then
    log_warn "No experiment records found in docs/experiments/"
else
    echo "  Total experiments: $EXP_COUNT"
    echo "  Approved: $EXP_APPROVED"
    echo "  Rejected: $EXP_REJECTED"
    echo "  Retired: $EXP_RETIRED"
    echo "  Pending: $EXP_PENDING"
fi
fi

# ─── CHECK 5: QR records completeness ───
if _want_check 5; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 5: Quality Records"
echo "═══════════════════════════════════════════════════"

QR_COUNT=0
QR_PASSED=0
QR_FAILED=0
QR_PENDING=0
QR_UNKNOWN=0

# WHO DECIDES a QR's verdict: `hooks/engine/modules/story_quality.py`, through
# `scripts/create-qr-record.py --status` (E-278). This block used to grep two
# UPPERCASE forms in bash, so the canonical lowercase `- **Status:** approved`
# and the bridge `| Status | approved |` row (both read by the engine) fell
# through as "status unknown" — live cloud-mail had 12 approved records read
# that way — while `| QR Status | pass |`, a DIFFERENT field the engine
# explicitly refuses to read as the verdict, was read as a failure. One owner,
# one vocabulary, one answer.
_qr_records=""
for qr_file in "$PROJECT_ROOT"/docs/quality/QR-*.md; do
    [ -f "$qr_file" ] || continue
    _qr_records="$_qr_records$qr_file
"
    QR_COUNT=$((QR_COUNT + 1))
done

if [ "$QR_COUNT" -gt 0 ]; then
    _qr_reader="$METODOLOJI_ROOT/scripts/create-qr-record.py"
    if [ -z "$PY" ] || [ ! -f "$_qr_reader" ]; then
        # Named, never silent: an empty PY degrades to a warning (the file's
        # standing contract), and the remedy names the module that owns the read.
        log_warn "QR status classification skipped: no python interpreter or $_qr_reader (the reader is hooks/engine/modules/story_quality.py)"
        QR_UNKNOWN=$QR_COUNT
    else
        printf '%s' "$_qr_records" | \
            "$PY" "$_qr_reader" --status - \
            > "${TMPDIR:-/tmp}/methodology-qr-status.$$" 2>/dev/null || true
        _qr_tab=$(printf '\t')
        while IFS= read -r line; do
            [ -n "$line" ] || continue
            qr_path="${line%%"$_qr_tab"*}"
            rest="${line#*"$_qr_tab"}"
            kind="${rest%%"$_qr_tab"*}"
            value="${rest#*"$_qr_tab"}"
            basename_qr=$(basename "$qr_path")
            case "$kind" in
                approved)
                    QR_PASSED=$((QR_PASSED + 1))
                    log_ok "$basename_qr PASSED" ;;
                rejected)
                    QR_FAILED=$((QR_FAILED + 1))
                    log_warn "$basename_qr FAILED" ;;
                pending)
                    # An in-review / revised QR carries no verdict yet: the
                    # loop's honest nag until the review lands.
                    QR_PENDING=$((QR_PENDING + 1))
                    log_warn "$basename_qr is PENDING${value:+ (status: $value)}" ;;
                *)
                    QR_UNKNOWN=$((QR_UNKNOWN + 1))
                    log_warn "$basename_qr status unknown${value:+ (status: $value)}" ;;
            esac
        done < "${TMPDIR:-/tmp}/methodology-qr-status.$$"
        rm -f "${TMPDIR:-/tmp}/methodology-qr-status.$$"
    fi
fi

if [ "$QR_COUNT" -eq 0 ]; then
    log_warn "No QR records found in docs/quality/"
else
    echo "  Total QR records: $QR_COUNT"
    echo "  Passed: $QR_PASSED"
    echo "  Failed: $QR_FAILED"
    echo "  Pending: $QR_PENDING"
    echo "  Unknown: $QR_UNKNOWN"
fi
fi

# ─── CHECK 6: Chain completeness (E → S → QR) ───
if _want_check 6; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 6: Methodology Chain Completeness"
echo "═══════════════════════════════════════════════════"

# Check if there are stories in sprint-status that lack methodology records
SPRINT_STATUS=""
for candidate in \
    "$PROJECT_ROOT/docs/development/native/sprint-status.yaml" \
    "$PROJECT_ROOT/metodoloji-output/implementation-artifacts/sprint-status.yaml" \
    "$PROJECT_ROOT/_metodoloji-output/implementation-artifacts/sprint-status.yaml"; do
    if [ -f "$candidate" ]; then
        SPRINT_STATUS="$candidate"
        break
    fi
done

if [ -n "$SPRINT_STATUS" ] && [ -f "$SPRINT_STATUS" ]; then
    # Count YAML STORY ENTRIES, not prose. Two drift bugs met here:
    # 1. The shipped sprint-status template documents its vocabulary in comments
    #    ("  - in-progress: Developer actively working"), so a bare
    #    `grep -c in-progress` reported legend lines as stories for every project
    #    generated from that template.
    # 2. A generic `<key>: <status>` form also counted the NON-story status keys
    #    ("epic-1: in-progress"), because an epic key looks exactly like a story
    #    key to a loose pattern.
    # Match the story-key form the engine itself parses
    # (hooks/engine/modules/stop.py): `N-N-slug`, indented, never a comment.
    # `|| true` (not `|| echo "0"`) keeps a zero count as "0" — the old fallback
    # appended a second line, so `[ "$N" -gt 0 ]` hit "integer expression
    # expected" whenever nothing matched.
    _STATUS_ENTRY='^[[:space:]]+[0-9]+-[0-9]+-[a-z][a-z0-9-]*:[[:space:]]*'
    IN_PROGRESS=$(grep -cE "${_STATUS_ENTRY}in-progress[[:space:]]*$" "$SPRINT_STATUS" 2>/dev/null || true)
    DONE=$(grep -cE "${_STATUS_ENTRY}done[[:space:]]*$" "$SPRINT_STATUS" 2>/dev/null || true)
    echo "  Sprint status: $SPRINT_STATUS"
    echo "  In-progress stories: $IN_PROGRESS"
    echo "  Done stories: $DONE"

    # Epic-lag (S3 signal, mailjs 2026-09-23): epics claimed in-progress while
    # EVERY member story reads done — the roll-up nobody did, so the next
    # session re-derived state from stale memory. awk because story→epic
    # grouping needs the key arithmetic, not just a grep.
    EPIC_LAG=$(awk '
        /^[[:space:]]*(epic-[0-9]+|[0-9]+-[0-9]+-[a-z][a-z0-9-]*):[[:space:]]*/ {
            line=$0; sub(/^[[:space:]]+/,"",line); sub(/[[:space:]]*$/, "",line);
            split(line, kv, ":"); key=kv[1]; st=kv[2]; gsub(/[[:space:]]/,"",st);
            if (key ~ /^epic-[0-9]+$/) epic[key]=st;
            else { split(key, parts, "-"); e="epic-" parts[1]; total[e]++; if (st=="done") done[e]++ }
        }
        END {
            for (e in epic) {
                if (total[e] > 0 && epic[e]=="in-progress" && done[e]==total[e])
                    print e "|in-progress lag: every member story done — roll the epic up to done and run the retrospective";
                else if (total[e] > 0 && epic[e]=="done" && done[e]<total[e])
                    print e "|marked done but " (total[e]-done[e]) " member story/stories not done";
            }
        }
    ' "$SPRINT_STATUS" 2>/dev/null || true)
    if [ -n "$EPIC_LAG" ]; then
        printf '%s\n' "$EPIC_LAG" | while IFS= read -r lag; do
            epic="${lag%%|*}"; msg="${lag#*|}"
            log_warn "$epic: $msg"
        done
    fi

    # Retrospective signal (S4): the mailjs session never saw its pending
    # retros — nothing counted them. Vocabulary is the shipped template's
    # (optional | done); anything not done is surfaced.
    RETRO_OPEN=$(grep -cE '^[[:space:]]+[A-Za-z0-9_-]*retrospective:[[:space:]]*(optional|open|backlog|in-progress|pending)[[:space:]]*$' "$SPRINT_STATUS" 2>/dev/null || true)
    if [ "${RETRO_OPEN:-0}" -gt 0 ]; then
        log_warn "$RETRO_OPEN retrospective(s) not done — a completed epic without its retro is closed work without the lesson record (run retrospective)"
    fi

    if [ "$IN_PROGRESS" -gt 0 ]; then
        log_warn "There are $IN_PROGRESS in-progress stories — verify methodology records exist"
    fi

    # Sprint-record pointer list (second-sprint run, 2026-10-01): this comment
    # named ONE record, so the moment a second sprint was planned the board
    # stopped naming the first — the chain looked shorter than it was. It is now
    # one line per sprint record (oldest first), and the board must name every
    # SP record it sits next to. A dangling pointer, a repeated record or a list
    # that stopped growing is chain incoherence, not cosmetics.
    POINTERS=$(sed -nE 's|^[[:space:]]*#[[:space:]]*Methodology record:[[:space:]]*([^[:space:]]+).*|\1|p' \
        "$SPRINT_STATUS" 2>/dev/null || true)
    SP_RECORDS=$( (cd "$PROJECT_ROOT/docs/development" 2>/dev/null && ls SP-*.md 2>/dev/null) || true )
    PTR_COUNT=$(printf '%s' "$POINTERS" | grep -c . || true)
    REC_COUNT=$(printf '%s' "$SP_RECORDS" | grep -c . || true)
    if [ "${REC_COUNT:-0}" -gt 0 ] && [ "${PTR_COUNT:-0}" -eq 0 ]; then
        log_warn "sprint-status.yaml names no '# Methodology record:' pointer — add one line per sprint record (${REC_COUNT} in docs/development/)"
    elif [ "${PTR_COUNT:-0}" -gt 0 ]; then
        DUPES=$(printf '%s\n' "$POINTERS" | sort | uniq -d | tr '\n' ' ' || true)
        if [ -n "${DUPES% }" ]; then
            log_issue "sprint-status.yaml names the same sprint record twice: ${DUPES% }"
        fi
        for p in $POINTERS; do
            case "$p" in
                /*|[A-Za-z]:*) abs="$p" ;;
                docs/development/*) abs="$PROJECT_ROOT/$p" ;;
                *) abs="$PROJECT_ROOT/docs/development/$p" ;;
            esac
            [ -f "$abs" ] || log_issue "sprint-status.yaml points at a missing sprint record: $p"
        done
        for f in $SP_RECORDS; do
            printf '%s\n' "$POINTERS" | grep -qE "(^|/)${f}$" || \
                log_issue "sprint record $f is named in no '# Methodology record:' line — the board forgot a sprint"
        done
    fi

    # ── Board story keys must resolve to a story record ──
    # The comment opening this check has always promised this hunt ("stories in
    # sprint-status that lack methodology records"); the counting never did it.
    # Every engine gate walks story FILES and looks outward, so a key with no
    # story behind it is invisible to all of them: measured 2026-10-15 on a board
    # carrying `9-9-ghost-story-that-does-not-exist`, this script printed the key
    # nowhere and the only trace was an in-progress count one too high — a nudge
    # to verify records for work that does not exist. Resolution is the engine's
    # (`guard.board_story_keys_without_records`), so the declared-label rule here
    # is the same one the write-time gate applies: a prose mention cannot pass.
    BOARD_KEYS=""
    BOARD_STATUS="ok"
    if [ -n "$PY" ] && [ -d "$METODOLOJI_ROOT/hooks/engine/modules" ]; then
        BOARD_KEYS=$("$PY" - "$PROJECT_ROOT" \
            "$METODOLOJI_ROOT/hooks/engine" <<'PY'
import sys

sys.path.insert(0, sys.argv[2])
from modules import guard  # noqa: E402

for key in guard.board_story_keys_without_records(sys.argv[1]):
    print(key)
PY
        ) || BOARD_STATUS="error"
    else
        BOARD_STATUS="no-engine"
    fi
    case "$BOARD_STATUS" in
        error)
            log_issue "board story keys could not be resolved (the engine call failed) — chain completeness is unverified" ;;
        no-engine)
            log_warn "board story keys not resolved — no python interpreter (\$PY) or no engine at $METODOLOJI_ROOT/hooks/engine" ;;
        *)
            if [ -z "$BOARD_KEYS" ]; then
                log_ok "every sprint board story key resolves to a story record"
            else
                for key in $BOARD_KEYS; do
                    log_issue "sprint-status.yaml names story '$key' but no story record declares it — the board tracks work that does not exist (write the story, or drop the line)"
                done
            fi ;;
    esac
else
    log_warn "No sprint-status.yaml found — chain cannot be validated"
fi
fi

# ─── CHECK 7: Development gate records (IR / SP / PR) ───
if _want_check 7; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 7: Development Gate Records (IR / SP / PR)"
echo "═══════════════════════════════════════════════════"

# CHECK 3/4/5 look at stories, experiments and QR records; the IR gate — the one
# that decides whether the sprint may start at all — had NO check. A project
# could therefore sit on an INCOMPLETE readiness record with an unchecked
# mandatory item and still read "0 issues / 0 warnings": the checker never
# looked at the gate, so it could never warn that the gate was closed
# (graph-engineering-arge design-wing session, 2026-10-01: IR-001 INCOMPLETE,
# `- [ ] Success criteria clear and measurable` unchecked, its PRD's §7 carried
# only unfalsifiable criteria).
IR_SEEN=0
IR_OPEN=0
for ir_file in "$PROJECT_ROOT"/docs/development/IR-*.md; do
    [ -f "$ir_file" ] || continue
    case "$(basename "$ir_file")" in _*) continue ;; esac
    IR_SEEN=$((IR_SEEN + 1))
    ir_base=$(basename "$ir_file")

    # Status: bold bullet or table cell, English or legacy Turkish.
    ir_status=$(grep -m1 -E '\*\*(Status|Durum):\*\*|^\| *(Status|Durum) *\|' "$ir_file" 2>/dev/null || true)
    ir_status=$(printf '%s' "$ir_status" | tr -d '\r' \
        | sed -E 's/.*\*\*(Status|Durum):\*\* *//; s/^\| *[^|]*\| *//; s/[|→—].*//; s/^ *//; s/ *$//')
    # Accepted vocabulary comes from the schema owner (create-record.py), so a
    # template/CLI/audit drift cannot hide behind a hand-kept alternation.
    case "$ir_status" in
        ""|READY|HAZIR|INCOMPLETE|EKSİK|NOT-READY|BLOCKED|preparing) : ;;
        *) log_issue "$ir_base -> unexpected Status: '$ir_status' (expected READY | NOT-READY | BLOCKED)" ;;
    esac
    if ! grep -qE '\*\*(Date|Tarih):\*\*|^\| *(Date|Tarih) *\|' "$ir_file" 2>/dev/null; then
        log_issue "$ir_base -> no Date field"
    fi

    ir_decision=$(grep -m1 -E '\*\*(Decision|Karar):\*\*|^\| *(Decision|Karar) *\|' "$ir_file" 2>/dev/null || true)
    ir_decision=$(printf '%s' "$ir_decision" | tr -d '\r' \
        | sed -E 's/.*\*\*(Decision|Karar):\*\* *//; s/^\| *[^|]*\| *//; s/[|→—].*//; s/^ *//; s/ *$//')
    if [ -z "$ir_decision" ]; then
        log_issue "$ir_base -> no Decision field (Gate 1 must state its verdict)"
    fi
    case "$ir_status:$ir_decision" in
        READY:INCOMPLETE|HAZIR:EKSİK|INCOMPLETE:READY|EKSİK:HAZIR)
            log_issue "$ir_base -> Status and Decision disagree ('$ir_status' vs '$ir_decision')" ;;
    esac

    # Success criteria must be falsifiable: a criterion naming a Metric/Source/
    # Target, or an explicit instrumentation gap. Qualitative-only criteria make
    # the gate decorative — the exact shape this check was born from.
    if ! grep -qE '\*\*(Success criteria|Başarı kriterleri):\*\*' "$ir_file" 2>/dev/null; then
        log_issue "$ir_base -> no 'Success criteria' field — Gate 1 cannot judge an unstated goal"
    elif ! grep -qE 'Metric:|Source:|Target:|Instrumentation gaps:' "$ir_file" 2>/dev/null; then
        log_warn "$ir_base -> success criteria name no metric/source/target and no instrumentation gap (qualitative-only — unfalsifiable)"
    fi

    case "$ir_status" in
        READY|HAZIR)
            # A READY verdict with an unchecked checklist item is a broken gate:
            # the record claims "cleared" while its own checklist says "not judged".
            unchecked=$(awk '/^##[[:space:]]*Checklist/ {c=1; next} /^##[[:space:]]/ {c=0} c && /^- \[ \]/ {n++} END {print n+0}' "$ir_file" 2>/dev/null || true)
            if [ "${unchecked:-0}" -gt 0 ]; then
                log_issue "$ir_base -> Status is READY but $unchecked checklist item(s) are unchecked — the verdict is INCOMPLETE, not READY"
                grep -E '^- \[ \]' "$ir_file" 2>/dev/null | sed 's/^/       /' || true
            fi
            ;;
        INCOMPLETE|EKSİK)
            IR_OPEN=$((IR_OPEN + 1))
            if ! grep -qE '\*\*(Gaps|Boşluklar):\*\*' "$ir_file" 2>/dev/null; then
                log_issue "$ir_base -> INCOMPLETE without a 'Gaps' field — an open gate must name its plan"
            fi
            log_warn "$ir_base -> Gate 1 is OPEN (INCOMPLETE): sprint planning must not start until it is READY"
            ;;
        preparing|"")
            log_warn "$ir_base -> no verdict yet (Status '$ir_status') — Gate 1 has not been judged" ;;
    esac

    # A named design input that is not on disk is a dangling reference (the
    # deleted-product-definition shape): the verdict judged an artifact nobody
    # can open now. Tokens ({planning_artifacts}/…) and "none" are skipped.
    for ir_ref in $(sed -nE 's/^[[:space:]]*-[[:space:]]*(PRD|UX Spec|Architecture Plan)[[:space:]]*:[[:space:]]*([^[:space:]]+).*/\2/p' "$ir_file" 2>/dev/null || true); do
        case "$ir_ref" in
            none|NONE|none.|'['*|'{'*|*'{'*) continue ;;
        esac
        case "$ir_ref" in
            /*|[A-Za-z]:*) ir_ref_abs="$ir_ref" ;;
            docs/*) ir_ref_abs="$PROJECT_ROOT/$ir_ref" ;;
            *) continue ;;
        esac
        [ -f "$ir_ref_abs" ] || log_issue "$ir_base -> names a design input not on disk: $ir_ref"
    done
done
if [ "$IR_SEEN" -gt 0 ]; then
    echo "  IR records: $IR_SEEN (open: $IR_OPEN)"
fi

# SP — Gate 2: status vocabulary, a date, and the single-sentence goal the
# sprint-planning contract requires. An unfilled template copy passes the
# vocabulary test but an empty goal does not.
SP_SEEN=0
for sp_file in "$PROJECT_ROOT"/docs/development/SP-*.md; do
    [ -f "$sp_file" ] || continue
    case "$(basename "$sp_file")" in _*) continue ;; esac
    SP_SEEN=$((SP_SEEN + 1))
    sp_base=$(basename "$sp_file")
    sp_status=$(grep -m1 -E '\*\*(Status|Durum):\*\*|^\| *(Status|Durum) *\|' "$sp_file" 2>/dev/null || true)
    sp_status=$(printf '%s' "$sp_status" | tr -d '\r' \
        | sed -E 's/.*\*\*(Status|Durum):\*\* *//; s/^\| *[^|]*\| *//; s/[|→—].*//; s/^ *//; s/ *$//')
    case "$sp_status" in
        planned|active|in-progress|completed|cancelled|canceled|planlandı|tamamlandı|iptal|"") : ;;
        *) log_issue "$sp_base -> unexpected Status: '$sp_status' (expected planned | active | completed | cancelled)" ;;
    esac
    if ! grep -qE '\*\*(Date|Tarih):\*\*|^\| *(Date|Tarih) *\|' "$sp_file" 2>/dev/null; then
        log_issue "$sp_base -> no Date field"
    fi
    if ! grep -qE '\*\*(Sprint goal|Sprint hedefi):\*\*' "$sp_file" 2>/dev/null; then
        log_issue "$sp_base -> no 'Sprint goal' field — Gate 2 needs a single-sentence goal"
    fi
    # A regenerated record that kept the previous block passes every
    # single-value check above while carrying two answers to the same
    # question. Name the duplicated fields instead of reading whichever
    # copy `grep -m1` happened to hit first.
    sp_dups=$(_dup_fields "$sp_file" "Date" "Status" "Readiness input" "Sprint goal" \
                "Capacity" "Technical debt" "Blockers" "Dependencies")
    if [ -n "$sp_dups" ]; then
        log_issue "$sp_base -> duplicated field(s): $(printf '%s' "$sp_dups" | tr '\n' ' ')— a record has one value per field; merge the copies"
    fi
    # The stories block is the sprint's scope: the same S-id twice inflates the
    # point total and makes the completion rate unreadable. Only the `Stories:`
    # block counts — the Sprint Review section names every story again
    # (`S-001: ✗ NOT COMPLETED`), which is a verdict, not a second scope entry.
    sp_dup_stories=$(awk '
        /^[[:space:]]*-[[:space:]]*\*\*Stories:\*\*/ {c=1; next}
        c && /^[[:space:]]*-[[:space:]]*\*\*(Capacity|Technical debt|Blockers|Dependencies|Date|Status|Sprint goal|Readiness input):\*\*/ {c=0}
        c' "$sp_file" 2>/dev/null \
        | grep -oE '^[[:space:]]*-[[:space:]]*S-[0-9]+:' \
        | sed -E 's/.*(S-[0-9]+):.*/\1/' | sort | uniq -d | tr '\n' ' ')
    if [ -n "$sp_dup_stories" ]; then
        log_issue "$sp_base -> story listed twice: $sp_dup_stories— one line per story in the sprint"
    fi
done
# PR — Gate 4: status vocabulary (the template's `preparing` included), date,
# and a stated decision.
PR_SEEN=0
for pr_file in "$PROJECT_ROOT"/docs/development/PR-*.md; do
    [ -f "$pr_file" ] || continue
    case "$(basename "$pr_file")" in _*) continue ;; esac
    PR_SEEN=$((PR_SEEN + 1))
    pr_base=$(basename "$pr_file")
    pr_status=$(grep -m1 -E '\*\*(Status|Durum):\*\*|^\| *(Status|Durum) *\|' "$pr_file" 2>/dev/null || true)
    pr_status=$(printf '%s' "$pr_status" | tr -d '\r' \
        | sed -E 's/.*\*\*(Status|Durum):\*\* *//; s/^\| *[^|]*\| *//; s/[|→—].*//; s/^ *//; s/ *$//')
    case "$pr_status" in
        preparing|ready|READY|deployed|rolled-back|WAITING|HAZIR|BEKLİYOR|"") : ;;
        *) log_issue "$pr_base -> unexpected Status: '$pr_status' (expected preparing | ready | deployed | rolled-back)" ;;
    esac
    if ! grep -qE '\*\*(Date|Tarih):\*\*|^\| *(Date|Tarih) *\|' "$pr_file" 2>/dev/null; then
        log_issue "$pr_base -> no Date field"
    fi
done
GATE_TOTAL=$((IR_SEEN + SP_SEEN + PR_SEEN))
if [ "$GATE_TOTAL" -eq 0 ]; then
    # A fresh project has judged no gate yet — one honest warning, like CHECK 4/5.
    log_warn "No development gate records (IR/SP/PR) in docs/development/ — no gate has been judged yet"
else
    # A gate that was never written while its siblings exist was skipped, not
    # passed: the chain cannot be complete with a hole in it.
    if [ "$IR_SEEN" -eq 0 ]; then
        log_warn "development records exist but no IR readiness record — Gate 1 was skipped"
    fi
    if [ "$SP_SEEN" -eq 0 ] && [ "$IR_SEEN" -gt 0 ]; then
        log_warn "IR exists but no SP sprint record — Gate 2 was skipped"
    fi
fi
fi

# ─── CHECK 8: record template hygiene (meta-text leakage) ───
if _want_check 8; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 8: Record Template Hygiene (meta-text leakage)"
echo "═══════════════════════════════════════════════════"

# A record is an artifact, not a template. When a template writes its guidance
# as visible record text — a `> This template is used for …` banner, a
# duplicated `## <kind>: <id>` title, a `**Label:** [restated label]` hint —
# an agent that copies the template ships the instructions into the record. A
# real Claude Code IR run did exactly that (IR-003, 2026-10-05; B-006).
# Severity split: a shipped or init-copied TEMPLATE with meta-text is an ISSUE
# (fix the source); a produced RECORD with it is a WARN (visible and honest,
# never silently rewritten — a written verdict is a snapshot, not a property).
LEAK_BANNER='^> (This template is used for|Represents Development Gate)'
LEAK_TITLE='^## (Implementation Readiness|Sprint|Quality Review|Production Readiness|Story): '
LEAK_PLACEHOLDER='\[(the PRD.s Success Metrics|Known risks \+ mitigation plan|If incomplete, what.s missing|PRD/UX/architecture file references|APIs, libraries, infrastructure|claims from the product definition|S-id list \+ priority|Estimated story points / team velocity|Debt addressed in this sprint|Known blockers \+ resolution plan|External team/system dependencies|What worked well, should continue|What could be better|What will change in the next sprint|How many points were completed|Which features were demoed|QR-id list|S-id / story path list|Under what conditions rollback happens|How many files|Performance of critical functions|Which APIs required|Database, queue etc|Other S-ids)'

_leak_reason() {
    if grep -qE "$LEAK_BANNER" "$1" 2>/dev/null; then printf 'template banner text'; return 0; fi
    if grep -qE "$LEAK_TITLE" "$1" 2>/dev/null; then printf 'duplicated template title heading'; return 0; fi
    if grep -qE "$LEAK_PLACEHOLDER" "$1" 2>/dev/null; then printf 'unfilled template placeholder'; return 0; fi
    return 1
}

_leak_check() {  # $1 = file, $2 = ISSUE|WARN
    [ -f "$1" ] || return 0
    _leak_why=$(_leak_reason "$1") || return 0
    if [ "$2" = ISSUE ]; then
        log_issue "$(basename "$1") -> carries template meta-text ($_leak_why) — the template shipped guidance as record content"
    else
        log_warn "$(basename "$1") -> carries template meta-text ($_leak_why) — copy a clean template when the record is next written"
    fi
    return 0
}

LEAK_TEMPLATES_CHECKED=0
for _tpl in \
    "$METODOLOJI_ROOT/templates/_template_IR.md" "$METODOLOJI_ROOT/templates/_template_SP.md" \
    "$METODOLOJI_ROOT/templates/_template_QR.md" "$METODOLOJI_ROOT/templates/_template_PR.md" \
    "$METODOLOJI_ROOT/templates/_template_S.md" "$METODOLOJI_ROOT/templates/_template_PM.md" \
    "$METODOLOJI_ROOT/templates/_template_STRUCT.md" \
    "$PROJECT_ROOT/docs/development/_template_IR.md" "$PROJECT_ROOT/docs/development/_template_SP.md" \
    "$PROJECT_ROOT/docs/development/_template_QR.md" "$PROJECT_ROOT/docs/development/_template_PR.md" \
    "$PROJECT_ROOT/docs/development/stories/_template_S.md" \
    "$PROJECT_ROOT/docs/development/structural/_template_STRUCT.md" \
    "$PROJECT_ROOT/docs/development/incidents/_template_PM.md"; do
    if [ -f "$_tpl" ]; then LEAK_TEMPLATES_CHECKED=$((LEAK_TEMPLATES_CHECKED + 1)); fi
    _leak_check "$_tpl" ISSUE
done

LEAK_RECORDS_CHECKED=0
for _rec in \
    "$PROJECT_ROOT"/docs/development/IR-*.md "$PROJECT_ROOT"/docs/development/SP-*.md \
    "$PROJECT_ROOT"/docs/development/PR-*.md "$PROJECT_ROOT"/docs/development/QR-*.md \
    "$PROJECT_ROOT"/docs/development/stories/S-*.md "$PROJECT_ROOT"/docs/quality/QR-*.md; do
    [ -f "$_rec" ] || continue
    case "$(basename "$_rec")" in _*) continue ;; esac
    LEAK_RECORDS_CHECKED=$((LEAK_RECORDS_CHECKED + 1))
    _leak_check "$_rec" WARN
done
echo "  templates checked: $LEAK_TEMPLATES_CHECKED (meta-text is an issue) · records checked: $LEAK_RECORDS_CHECKED (meta-text is a warning)"
fi

# ─── CHECK 9: Deferred-work ledger (advisory) ───
if _want_check 9; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 9: Deferred-Work Ledger"
echo "═══════════════════════════════════════════════════"

# The ledger is a core debt surface (E-108): review / quick-dev / dev-auto
# append to it in every project, and the maintainer triages it. ONE parser
# answers here — the engine's `state.deferred_work_inventory` — because a
# second copy is how the digest and the audit started disagreeing (E-108
# review: `Status: open` and `### DW-1 :` were read differently by the awk).
if [ -z "$PY" ] || [ ! -d "$METODOLOJI_ROOT/hooks/engine/modules" ]; then
    log_warn "deferred-work: not checked — no python interpreter or engine"
else
    DW_LINE=$("$PY" - "$PROJECT_ROOT" "$METODOLOJI_ROOT/hooks/engine" <<'PY'
import pathlib
import sys

sys.path.insert(0, sys.argv[2])
from modules import state

info = state.deferred_work_inventory(sys.argv[1])
if info.get("error"):
    print("error|" + str(info["error"]).replace("|", " "))
elif not info.get("path"):
    print("none|")
else:
    try:
        rel = pathlib.Path(info["path"]).relative_to(
            pathlib.Path(sys.argv[1])).as_posix()
    except ValueError:
        rel = str(info["path"])
    print("data|%s|%d|%d|%d|%d|%d|%d|%d|%d|%s" % (
        rel, info["open"], info["total"], info["done"],
        info["malformed"], info["legacy_items"], 1 if info["legacy"] else 0,
        info["open_total"], info["severity_unspecified"],
        ",".join("DW-%d" % s for s in info["severity_unspecified_seqs"][:8])))
PY
) || DW_LINE="error|the ledger could not be read"
    # A here-document, not a `<<<` herestring: this script is invoked as `sh`
    # (dash on Debian/Ubuntu), where a herestring is a syntax error that kills
    # CHECKs 9-10 and the summary after CHECK 8 (E-125).
    IFS='|' read -r DW_KIND DW_REL DW_OPEN DW_TOTAL DW_DONE DW_BAD DW_LEGACY_ITEMS DW_LEGACY DW_OPEN_ALL DW_SEV DW_SEV_IDS <<EOF
$DW_LINE
EOF
    case "$DW_KIND" in
        none)
            echo "  deferred-work: none (no writer has run in this project)" ;;
        error)
            log_warn "deferred-work: could not read the ledger — $DW_REL" ;;
        *)
            if [ "${DW_LEGACY:-0}" = "1" ] || [ "${DW_LEGACY_ITEMS:-0}" -gt 0 ]; then
                log_warn "deferred-work: ${DW_OPEN_ALL:-0} open (${DW_LEGACY_ITEMS:-0} un-migrated legacy item(s)) — migrate with \`python3 $(_sq "$METODOLOJI_ROOT/skills/code-review/scripts/deferred-work.py") --migrate --write --project-root $(_sq "$PROJECT_ROOT")\` ($DW_REL)"
            elif [ "${DW_BAD:-0}" -gt 0 ]; then
                log_warn "deferred-work: ${DW_OPEN_ALL:-0} open / ${DW_TOTAL:-0} total — ${DW_BAD} malformed entries (missing or unrecognized status) ($DW_REL)"
            elif [ "${DW_SEV:-0}" -gt 0 ]; then
                # Severity orders triage over OPEN entries; `--check` names them.
                log_warn "deferred-work: ${DW_SEV:-0} open entr(y/ies) without severity (${DW_SEV_IDS:-?}) — severity orders triage, add \`severity: <critical|high|medium|low>\` (${DW_REL})"
            else
                echo "  deferred-work: ${DW_OPEN_ALL:-0} open / ${DW_TOTAL:-0} total (${DW_DONE:-0} done) — $DW_REL"
            fi ;;
    esac
fi
fi

# ─── CHECK 10: schema-attested record integrity ───
if _want_check 10; then
echo ""
echo "═══════════════════════════════════════════════════"
echo "CHECK 10: Schema-Attested Records"
echo "═══════════════════════════════════════════════════"

# New records are produced by scripts/create-record.py, which stamps
# `- **Record Schema:** metodoloji.record/v1` after validating the kind's
# required fields. Legacy records have no marker and are deliberately skipped:
# this check must not retroactively fail the corpus. A marked record that no
# longer satisfies its schema (a hand edit removed a field) is an ISSUE.
#
# The scan is rooted at $PROJECT_ROOT, like every other check. It used to glob
# `docs/...` relative to the CALLER'S CWD, so a run against another project (or
# a test's throwaway root) validated whichever checkout happened to be current
# — a silent wrong-target read (E-124).
#
# WHO DECIDES whether a record owes attestation: `create-record.py
# --attest-state` (E-277). This block used to answer it in bash with a date
# regex that only read `- **Date:** YYYY-MM-DD`, so the sprint template's own
# dialect (`Start: X — End: Y`) was unreadable and every SP record was skipped
# without a word — the check had no reach over a whole record kind. It also
# treated every post-cut-off record as a draft, so five RETIRED tombstones were
# warned about with a remedy that cannot reproduce a tombstone and whose
# rewriting the retirement policy forbids as forging an approval.
SCHEMA_CHECKED=0
SCHEMA_FAILED=0
SCHEMA_MISSING=0
SCHEMA_SKIPPED=0
SCHEMA_RETIRED=0
SCHEMA_UNDATED=0
SCHEMA_CLI="$PY $(_sq "$SCRIPT_DIR/create-record.py")"
SCHEMA_ROOT_Q=$(_sq "$PROJECT_ROOT")
SCHEMA_CUTOFF=$("$PY" - "$SCRIPT_DIR/create-record.py" <<'PY' 2>/dev/null || echo 2026-11-10
import importlib.util, sys
spec = importlib.util.spec_from_file_location("cr", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(mod.SCHEMA_CUTOFF)
PY
)
_schema_records=""
for rec in "$PROJECT_ROOT"/docs/experiments/E-*.md \
           "$PROJECT_ROOT"/docs/development/IR-*.md \
           "$PROJECT_ROOT"/docs/development/SP-*.md \
           "$PROJECT_ROOT"/docs/development/PR-*.md; do
    [ -f "$rec" ] || continue
    case "$(basename "$rec")" in _template.md) continue ;; esac
    _schema_records="$_schema_records$rec
"
done
if [ -n "$_schema_records" ] && [ -n "$PY" ]; then
    # One interpreter start for the whole corpus: `--attest-state -` reads the
    # paths from stdin, so a path is never re-split on a space.
    _schema_states=$(printf '%s' "$_schema_records" | \
        "$PY" "$SCRIPT_DIR/create-record.py" --attest-state - 2>/dev/null) || _schema_states=""
    # A tab, not a space: the detail column is prose.
    _schema_tab=$(printf '\t')
    printf '%s\n' "$_schema_states" | while IFS= read -r line; do
        [ -n "$line" ] || continue
        rec="${line%%"$_schema_tab"*}"
        rest="${line#*"$_schema_tab"}"
        state="${rest%%"$_schema_tab"*}"
        detail="${rest#*"$_schema_tab"}"
        rec_rel="${rec#"$PROJECT_ROOT"/}"
        case "$state" in
            attested)
                echo "attested|$rec_rel|"
                ;;
            retired)
                echo "retired|$rec_rel|$detail"
                ;;
            legacy)
                echo "legacy|$rec_rel|$detail"
                ;;
            undated)
                echo "undated|$rec_rel|$detail"
                ;;
            unattested)
                echo "unattested|$rec_rel|$detail"
                ;;
            *)
                echo "unknown|$rec_rel|"
                ;;
        esac
    done > "${TMPDIR:-/tmp}/methodology-schema-states.$$"
    while IFS='|' read -r state rec_rel detail; do
        case "$state" in
            attested)
                SCHEMA_CHECKED=$((SCHEMA_CHECKED + 1)) ;;
            retired)
                # A tombstone withdraws a claim; it is deliberately not produced
                # by the CLI (re-signing would forge the withdrawn approval), so
                # it owes no attestation and gets no warning.
                SCHEMA_RETIRED=$((SCHEMA_RETIRED + 1)) ;;
            legacy)
                SCHEMA_SKIPPED=$((SCHEMA_SKIPPED + 1)) ;;
            undated)
                # The schema requires Date, so an undated record also skipped
                # the writer. Skipping it silently was the whole gap.
                log_warn "record has no readable Date: $rec_rel — the schema requires it; regenerate with $SCHEMA_CLI --project-root $SCHEMA_ROOT_Q --help, or add the field"
                SCHEMA_UNDATED=$((SCHEMA_UNDATED + 1)) ;;
            unattested)
                log_warn "record dated $detail has no schema attestation: $rec_rel (generate with $SCHEMA_CLI --project-root $SCHEMA_ROOT_Q --help)"
                SCHEMA_MISSING=$((SCHEMA_MISSING + 1)) ;;
            *)
                log_warn "record could not be classified: $rec_rel" ;;
        esac
    done < "${TMPDIR:-/tmp}/methodology-schema-states.$$"
    # Validation, in ONE interpreter start: a per-record `--check` cost 0.15s of
    # interpreter startup, and this tree has 153 attested records (23s of a 25s
    # CHECK 10 — duration is a diagnosis here, never the claim).
    if [ "$SCHEMA_CHECKED" -gt 0 ]; then
        while IFS='|' read -r state rec_rel _detail; do
            if [ "$state" = "attested" ]; then
                printf '%s/%s\n' "$PROJECT_ROOT" "$rec_rel"
            fi
        done < "${TMPDIR:-/tmp}/methodology-schema-states.$$" > "${TMPDIR:-/tmp}/methodology-schema-attested.$$"
        "$PY" "$SCRIPT_DIR/create-record.py" --check - \
            < "${TMPDIR:-/tmp}/methodology-schema-attested.$$" \
            > "${TMPDIR:-/tmp}/methodology-schema-verdicts.$$" 2>/dev/null || true
        _schema_tab=$(printf '\t')
        while IFS= read -r line; do
            [ -n "$line" ] || continue
            rec="${line%%"$_schema_tab"*}"
            rest="${line#*"$_schema_tab"}"
            rc="${rest%%"$_schema_tab"*}"
            [ "$rc" = "0" ] && continue
            rec_rel="${rec#"$PROJECT_ROOT"/}"
            log_issue "schema-attested record failed validation: $rec_rel (run: $SCHEMA_CLI --check $(_sq "$PROJECT_ROOT/$rec_rel"))"
            SCHEMA_FAILED=$((SCHEMA_FAILED + 1))
        done < "${TMPDIR:-/tmp}/methodology-schema-verdicts.$$"
        rm -f "${TMPDIR:-/tmp}/methodology-schema-attested.$$" \
              "${TMPDIR:-/tmp}/methodology-schema-verdicts.$$"
    fi
    rm -f "${TMPDIR:-/tmp}/methodology-schema-states.$$"
fi
if [ "$SCHEMA_FAILED" -eq 0 ]; then
    log_ok "$SCHEMA_CHECKED schema-attested record(s) satisfy metodoloji.record/v1"
    echo "  schema-attested records: $SCHEMA_CHECKED (new unattested: $SCHEMA_MISSING; retired tombstones: $SCHEMA_RETIRED; legacy before $SCHEMA_CUTOFF: $SCHEMA_SKIPPED; undated: $SCHEMA_UNDATED)"
fi
fi

# ─── SUMMARY ───
echo ""
echo "═══════════════════════════════════════════════════"
echo "SUMMARY"
echo "═══════════════════════════════════════════════════"
echo "  Issues:  $ISSUES"
echo "  Warnings: $WARNINGS"
if [ -n "$ONLY_LIST" ]; then
    echo ""
    echo "  PARTIAL RUN (--only $ONLY) — a scoped test run, not a gate result."
    echo "  The gate result is this script with no selector."
fi

if [ "$ISSUES" -gt 0 ]; then
    echo ""
    echo "❌ METHODOLOGY VALIDATION FAILED — $ISSUES issues found"
    echo "   Auto-create missing directories: \`OPENHANDS_PROJECT_DIR=$(_sq "$PROJECT_ROOT") sh $(_sq "$SCRIPT_DIR/check-methodology.sh") --fix\`"
    exit 1
elif [ "$WARNINGS" -gt 0 ]; then
    echo ""
    echo "⚠️  METHODOLOGY VALIDATION PASSED with $WARNINGS warnings"
    exit 0
else
    echo ""
    echo "✅ METHODOLOGY VALIDATION PASSED — all checks clean"
    exit 0
fi
