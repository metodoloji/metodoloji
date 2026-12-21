"""Contract test for scripts/check-methodology.sh record-status classification.

CHECK 4 (experiments) and CHECK 5 (QR) classify each record as
APPROVED / REJECTED / PENDING. Those patterns must match the CANONICAL field
forms the gate and the templates actually write:

  experiments  - **Status:** completed | REJECTED   (gate-written)
               - **Decision:** APPROVED | REJECTED  (gate-written)
  QR           - **Status:** in-review | APPROVED | REJECTED | REVISED

A pattern that cannot match those forms silently reports every record as
"status unknown" — drift that already shipped once (the old greps looked for
`Status: APPROVED`, which the gate never writes, and `QR Status: pass`, which
the QR template never had). These tests read the shipped script and run its
real patterns against canonical sample lines and the shipped records.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "scripts" / "check-methodology.sh"
TEMPLATES = PLUGIN / "templates"


def _awk_binary() -> str:
    """Resolve awk: PATH first, then Git-for-Windows MSYS dirs (F5/T-08).

    The epic-lag logic lives in awk because check-methodology.sh runs it;
    the tests must run the SAME program, not a reimplementation.
    """
    found = shutil.which("awk")
    if found:
        return found
    for cand in (
        r"C:\Program Files\Git\usr\bin\awk.exe",
        r"C:\Program Files (x86)\Git\usr\bin\awk.exe",
    ):
        if os.path.isfile(cand):
            return cand
    pytest.skip("no awk available (PATH or Git-for-Windows MSYS)")
    raise AssertionError("unreachable")


def _section(start: str, end: str) -> str:
    text = SCRIPT.read_text(encoding="utf-8", errors="replace")
    i = text.index(start)
    j = text.index(end, i)
    return text[i:j]


def _pending_vocabulary() -> str:
    """The audit's PENDING alternation, as the owner emits it (DW-9).

    `check-methodology.sh` no longer restates the pending status words: it asks
    `scripts/create-record.py --status-regex experiment`, because the schema in
    that CLI is the canonical vocabulary. A shell variable carries the result,
    so reading the script source alone would see `$EXP_PENDING_RE` and not the
    words — the tests ask the same owner the audit asks.
    """
    out = subprocess.run(
        [sys.executable, str(PLUGIN / "scripts" / "create-record.py"),
         "--status-regex", "experiment"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def _patterns(section: str) -> list[str]:
    """grep patterns in source order (partial-match grep; -qE/-q alike).

    A pattern that interpolates a shell variable is resolved from its owner, so
    the tests exercise the words the audit will actually use.
    """
    patterns = re.findall(r'grep -qE? "([^"]+)"', section)
    return [p.replace("$EXP_PENDING_RE", _pending_vocabulary()) for p in patterns]


def _branch(patterns: list[str], text: str):
    """First matching pattern's index (the script's elif order), else None."""
    for i, p in enumerate(patterns):
        if re.search(p, text):
            return i
    return None


CHECK4 = _patterns(_section("CHECK 4: Experiment Records",
                           "CHECK 5: Quality Records"))


def test_check4_has_the_four_classification_branches():
    """approved, rejected, pending and retired — every state a record can hold."""
    assert len(CHECK4) == 4, CHECK4


def test_check4_patterns_match_canonical_gate_written_fields():
    approved, rejected, pending = 0, 1, 2
    # the exact shape the gate writes on approval (a real shipped record)
    gate_line = "- **Decision:** APPROVED — H-011: measured=1.0 >= threshold=0.9"
    assert _branch(CHECK4, gate_line) == approved
    # the exact shape the gate writes on rejection
    assert _branch(CHECK4, "- **Status:** REJECTED") == rejected
    assert _branch(CHECK4, "- **Decision:** REJECTED — threshold not met") == rejected
    # never-run / pending records
    assert _branch(CHECK4, "- **Status:** planned") == pending
    assert _branch(CHECK4, "- **Status:** PENDING") == pending


def test_check4_classifies_every_shipped_record():
    """No shipped experiment record may fall through to 'status unknown'.

    Record-less plugin repo (records pruned 2026-10-06): when nothing ships, run
    the classifier over the canonical written forms instead, so the contract
    ("every canonical record classifies") still runs and is not vacuous.
    """
    records = sorted((PLUGIN / "docs" / "experiments").glob("E-*.md"))
    if records:
        bodies = [rec.read_text(encoding="utf-8", errors="replace") for rec in records]
    else:
        bodies = [
            "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9",
            "- **Status:** REJECTED",
            "- **Status:** planned",
        ]
    assert bodies, "no experiment record forms to classify"
    unknown = [b.splitlines()[0] for b in bodies if _branch(CHECK4, b) is None]
    assert not unknown, f"status unknown for: {unknown}"


def test_check4_reads_the_shipped_records_correctly():
    """An approved record classifies as passed (0); a planned one as pending (2).

    Anchored on what the repo actually ships: the old E-011 (approved) /
    E-008 (planned) pair was pruned along with the historical record set
    (`clean`, 2026-09-26), so the approved anchor comes from any shipped record
    carrying a gate Decision and the pending anchor from the shipped template —
    the exact shape a record is in before its gate runs, and the one
    `research-experiment` writes the record from.
    """
    exp = PLUGIN / "docs" / "experiments"

    def _read(path: Path) -> str:
        return path.read_text(encoding="utf-8", errors="replace")

    approved = [p for p in sorted(exp.glob("E-*.md"))
                if re.search(r"^\s*-\s*\*\*Decision:\*\*\s*APPROVED\b", _read(p), re.M)]
    # Record-less plugin repo: fall back to the canonical APPROVED line so the
    # classification contract still runs against a real approved shape.
    approved_body = (_read(approved[0]) if approved
                     else "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9")
    assert _branch(CHECK4, approved_body) == 0
    assert _branch(CHECK4, _read(TEMPLATES / "_template_E.md")) == 2


def test_check5_asks_the_qr_owner_instead_of_grepping_its_own_vocabulary():
    """CHECK 5 must not keep a second QR-status spelling list.

    It used to grep `Status:[* ]*APPROVED` / `...REJECTED`, so the canonical
    lowercase `- **Status:** approved` (live cloud-mail wrote it in 12 records)
    and the bridge `| Status | approved |` row both read as "status unknown",
    while `| QR Status | pass |` — a different field the engine refuses to read
    as the verdict — was read as a failure. The audit now asks
    `create-qr-record.py --status`, which delegates to
    `story_quality.qr_verdict_kind` (E-278).
    """
    section = _section("CHECK 5: Quality Records", "CHECK 6:")
    assert _patterns(section) == [], _patterns(section)
    assert "create-qr-record.py" in section and "--status" in section


def test_qr_verdict_kind_classifies_every_canonical_form():
    sys.path.insert(0, str(PLUGIN / "hooks" / "engine"))
    from modules import story_quality

    assert story_quality.qr_verdict_kind("APPROVED") == "approved"
    assert story_quality.qr_verdict_kind("approved") == "approved"
    assert story_quality.qr_verdict_kind(" REJECTED ") == "rejected"
    assert story_quality.qr_verdict_kind("✗ FAIL") == "rejected"
    assert story_quality.qr_verdict_kind("in-review") == "pending"
    assert story_quality.qr_verdict_kind("REVISED") == "pending"
    # the unfilled template line names several alternatives: no verdict yet
    assert story_quality.qr_verdict_kind(
        "in-review | APPROVED | REJECTED | REVISED") == "unknown"
    assert story_quality.qr_verdict_kind("") == "unknown"
    # approval and rejection are one classification, not two spellings
    assert story_quality._verdict_is_approved("approved") is True
    assert story_quality._verdict_is_approved("REJECTED") is False


def test_qr_status_cli_reads_lowercase_and_table_rows(tmp_path):
    """The audit's reader: bullet lowercase and the `| Status |` row both count."""
    bullet = tmp_path / "QR-001.md"
    bullet.write_text("# Quality Record: QR-001\n- **Status:** approved\n",
                      encoding="utf-8")
    row = tmp_path / "QR-002.md"
    row.write_text("# Quality Record: QR-002\n\n| Status | approved |\n",
                   encoding="utf-8")
    other_field = tmp_path / "QR-003.md"
    other_field.write_text("# Quality Record: QR-003\n\n| QR Status | pass |\n",
                           encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(PLUGIN / "scripts" / "create-qr-record.py"),
         "--status", "-"],
        input=f"{bullet}\n{row}\n{other_field}\n", capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60)
    assert out.returncode == 0, out.stderr
    kinds = {line.split("\t")[0].rsplit("/", 1)[1]: line.split("\t")[1]
             for line in out.stdout.splitlines()}
    assert kinds == {"QR-001.md": "approved", "QR-002.md": "approved",
                     "QR-003.md": "unknown"}


def test_check5_counts_lowercase_approved_as_passed(tmp_path):
    """End-to-end: the audit's own CHECK 5 read the 12 live records as unknown.

    The fixtures hold the record body fixed and move only the `Status` form:
    a lowercase bullet and a `| Status |` row are approvals, `REJECTED` is a
    failure, `in-review` is pending, and a `| QR Status | pass |` row is a
    different field — no verdict at all.
    """
    quality = tmp_path / "docs" / "quality"
    quality.mkdir(parents=True)
    forms = {
        "QR-001.md": "- **Status:** approved\n",
        "QR-002.md": "\n| Status | approved |\n",
        "QR-003.md": "- **Status:** REJECTED\n",
        "QR-004.md": "- **Status:** in-review\n",
        "QR-005.md": "\n| QR Status | pass |\n",
    }
    for name, body in forms.items():
        (quality / name).write_text(f"# Quality Record: {name[:-3]}\n{body}",
                                    encoding="utf-8")
    section = _run_check(tmp_path, "5", "CHECK 5: Quality Records")
    assert "Passed: 2" in section and "Failed: 1" in section
    assert "Pending: 1" in section and "Unknown: 1" in section
    # the different field is never read as a verdict: it is the unknown one
    assert "QR-005.md status unknown" in section
    assert "QR-001.md" not in section and "QR-002.md" not in section


def test_templates_carry_the_fields_the_patterns_expect():
    e_tmpl = (TEMPLATES / "_template_E.md").read_text(encoding="utf-8")
    assert "- **Decision:**" in e_tmpl and "- **Status:**" in e_tmpl
    qr_tmpl = (TEMPLATES / "_template_QR.md").read_text(encoding="utf-8")
    assert "**Status:**" in qr_tmpl


# ─── CHECK 6: story-entry counting ───
#
# CHECK 6 counts sprint-status entries by grep. Two drifts met there: a bare
# `grep -c in-progress` counted the template's own vocabulary legend as
# stories, and a generic `<key>: <status>` pattern counted non-story keys
# (`epic-1: in-progress`). The engine (hooks/engine/modules/stop.py) matches
# the story-key form `N-N-slug`; the check must count exactly the same lines.

def _shipped_sprint_status() -> Path:
    # Option A dual-read: canonical docs/ first, legacy metodoloji-output/ fallback.
    canonical = PLUGIN / "docs" / "development" / "native" / "sprint-status.yaml"
    if canonical.is_file():
        return canonical
    return PLUGIN / "metodoloji-output" / "implementation-artifacts" / "sprint-status.yaml"


SPRINT_STATUS = _shipped_sprint_status()


def _story_entry_pattern() -> str:
    section = _section("CHECK 6: Methodology Chain Completeness", "SUMMARY")
    m = re.search(r"_STATUS_ENTRY='([^']+)'", section)
    assert m, "CHECK 6 must define the story-entry pattern once"
    return m.group(1)


def _count(text: str, status: str) -> int:
    entry = _story_entry_pattern().replace("[[:space:]]", r"[ \t]")
    pattern = re.compile(entry + status + r"[ \t]*$")
    return sum(1 for line in text.splitlines() if pattern.search(line))


def test_check6_ignores_the_vocabulary_legend():
    legend = ("# Story Status:\n"
              "#   - in-progress: Developer actively working\n"
              "#   - done: Story completed\n")
    assert _count(legend, "in-progress") == 0
    assert _count(legend, "done") == 0


def test_check6_counts_story_entries_not_epic_keys():
    text = ("development_status:\n"
            "  epic-1: in-progress\n"
            "  1-1-bench-in-ci: in-progress\n"
            "  1-2-canvas-feed: done\n"
            "  1-3-pending-one: ready-for-dev\n")
    assert _count(text, "in-progress") == 1
    assert _count(text, "done") == 1


def test_check6_needs_an_indented_story_key():
    assert _count("1-1-bench-in-ci: in-progress\n", "in-progress") == 0
    assert _count("  bench-in-ci: in-progress\n", "in-progress") == 0


# ─── CHECK 6b: epic lag + retrospective signal ───
#
# The mailjs session (2026-09-23) worked from "epic-6: in-progress" in stale
# memory while every member story read done — the completion roll-up and the
# pending retrospective were invisible to every mechanical check. CHECK 6 now
# runs an awk pass that pairs each epic's claimed status with its member
# stories' real statuses, and counts open retros.

def _awk_section() -> str:
    return _section("CHECK 6: Methodology Chain Completeness", "SUMMARY")


def _run_lag_awk(text: str) -> list[str]:
    """Run CHECK 6's epic-lag awk program against *text* (extracted by name)."""
    section = _awk_section()
    m = re.search(r"EPIC_LAG=\$\(awk '(.*?)' \"\$SPRINT_STATUS\"", section, re.DOTALL)
    assert m, "CHECK 6 must run the epic-lag awk program on the sprint file"
    program = m.group(1).replace("\\", "")
    import subprocess
    r = subprocess.run([_awk_binary(), program], input=text, capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def test_check6_lag_flags_epic_in_progress_with_all_stories_done():
    rows = _run_lag_awk(
        "development_status:\n"
        "  epic-1: in-progress\n"
        "  1-1-a: done\n"
        "  1-2-b: done\n"
        "  epic-2: in-progress\n"
        "  2-1-x: done\n"
        "  2-2-y: in-progress\n")
    assert any(ln.startswith("epic-1|") and "retrospective" in ln for ln in rows)
    # epic-2 has a genuinely in-progress story — NOT lag.
    assert not any(ln.startswith("epic-2|") for ln in rows)


def test_check6_lag_flags_epic_done_with_open_stories():
    rows = _run_lag_awk(
        "development_status:\n"
        "  epic-3: done\n"
        "  3-1-a: done\n"
        "  3-2-b: review\n")
    assert any(ln.startswith("epic-3|") and "not done" in ln for ln in rows)


def test_check6_lag_respects_the_digit_boundary():
    rows = _run_lag_awk(
        "development_status:\n"
        "  epic-1: in-progress\n"
        "  1-1-a: done\n"
        "  epic-10: in-progress\n"
        "  10-1-x: done\n")
    assert any(ln.startswith("epic-1|") for ln in rows)   # 1-1 only
    assert any(ln.startswith("epic-10|") for ln in rows)  # 10-1 only


def test_check6_counts_open_retrospectives():
    section = _awk_section()
    m = re.search(r"RETRO_OPEN=\$\(grep -cE '([^']+)'", section)
    assert m, "CHECK 6 must count open retrospectives"
    pattern = re.compile(m.group(1).replace("[[:space:]]", r"[ \t]"))
    text = ("  epic-1-retrospective: optional\n"
            "  epic-2-retrospective: done\n")
    assert sum(1 for ln in text.splitlines() if pattern.search(ln)) == 1


def test_check6_reads_the_shipped_sprint_status():
    """The counter must agree with the LIVING sprint file. The frozen numbers
    below advance WITH the sprint on purpose: any story-status change must
    touch this test in the same change (the same drift rule the bench applies
    to doc counts).

    The plugin repo ships its own board again (SP-001,
    docs/development/native/sprint-status.yaml): a repo that carries SP records
    must carry the living state next to them, otherwise CHECK 6's pointer
    contract and this counter have nothing to agree with. The record-less
    fallback from the 2026-10-06 pruning stays below for a tree that ships no
    board at all.
    """
    if SPRINT_STATUS.is_file():
        text = SPRINT_STATUS.read_text(encoding="utf-8")
        keys = re.findall(r"^\s+(\d+-\d+-[a-z][a-z0-9-]*):", text, re.MULTILINE)
        assert keys, "the shipped sprint status must track story keys"
        # SP-001 done: 1-1-change-radar-contract-measured (S-001) landed under
        # E-043, was reviewed (QR-026) and its guard findings closed by E-107 —
        # no story is at review and none in-progress.
        # SP-005 done: 2-1-stale-context-freshness-plane (S-002) landed under
        # E-053 (APPROVED) and is CLOSED by QR-017.
        # SP-006 done: 3-1-workflow-evidence-freshness (S-003) landed under
        # E-056 (APPROVED, baseline E-055 REJECTED) and is CLOSED by QR-018.
        # SP-007 done: 4-1-evidence-read-budget (S-004) landed under E-058
        # (APPROVED, baseline E-057 REJECTED) and is CLOSED by QR-019.
        # SP-008 done: 5-1-evidence-root-containment (S-005) landed under E-060
        # (APPROVED, baseline E-059 REJECTED) and is CLOSED by QR-020.
        # SP-009 done: 6-1-storage-spec-containment (S-006) landed under E-062
        # (APPROVED, baseline E-061 REJECTED) and is CLOSED by QR-021.
        # SP-010 done: 7-1-command-evidence-dating (S-007) landed under E-064
        # (APPROVED, baseline E-063 REJECTED) and is CLOSED by QR-022.
        # SP-011 done: 8-1-declared-artifact-containment (S-008) landed under
        # E-067 (APPROVED, baseline E-066 REJECTED) and is CLOSED by QR-023.
        # SP-012 done: 9-1-slug-resolve-names-only (S-009) landed under E-069
        # (APPROVED, baseline E-068 REJECTED) and is CLOSED by QR-024.
        # SP-013 done: 10-1-forced-completion-honest (S-010) landed under E-071
        # (APPROVED, baseline E-070 REJECTED) and is CLOSED by QR-025.
        # SP-014 done: 11-1/11-2/11-3 (S-011/012/013) landed under
        # E-105/E-106/E-108 (all APPROVED) and are CLOSED by QR-027/028/029.
        # SP-015 done: 12-1-subscription-cap-observability (S-014) landed under
        # E-113 (APPROVED) and is CLOSED by QR-030.
        # SP-016 done: 13-1-tech-debt-ledger-shape (S-015) landed under E-116
        # (APPROVED) and is CLOSED by QR-031.
        # SP-017 done: 14-1-board-drift-ttl (S-016) landed under E-117
        # (APPROVED) and is CLOSED by QR-032.
        # SP-018 done: 15-1-jev-activation-readiness (S-017) landed under
        # E-322 (APPROVED) and is CLOSED by QR-033 — exactly seventeen stories are done.
        assert _count(text, "in-progress") == 0
        assert _count(text, "review") == 0
        assert _count(text, "done") == 17
        return
    text = ("development_status:\n"
            "  epic-1: in-progress\n"
            "  1-1-bench-in-ci: done\n"
            "  1-2-canvas-feed: in-progress\n"
            "  1-3-pending-one: ready-for-dev\n")
    assert _count(text, "in-progress") == 1
    assert _count(text, "done") == 1


def test_check6_prefers_canonical_docs_path():
    # CHECK 6 must list docs/development/native/sprint-status.yaml BEFORE legacy.
    section = _section("CHECK 6: Methodology Chain Completeness", "SUMMARY")
    candidates = re.findall(r'"\$PROJECT_ROOT/([^"]+sprint-status\.yaml)"', section)
    assert candidates, "CHECK 6 must enumerate sprint-status candidates"
    assert candidates[0] == "docs/development/native/sprint-status.yaml"


# ─── CHECK 6c: sprint-record pointer list ───
#
# The file's "# Methodology record:" comment named ONE record, so after a second
# sprint the board stopped naming the first (2026-10-01 second-sprint run).
# It is now one line per sprint record, and the check must run the SED THE
# SCRIPT RUNS against the forms the writers actually produce.

def _pointer_sed() -> str:
    section = _section("CHECK 6: Methodology Chain Completeness", "SUMMARY")
    m = re.search(r"POINTERS=\$\(sed -nE '([^']+)'", section)
    assert m, "CHECK 6 must extract the sprint-record pointer list with sed"
    return m.group(1)


def _run_pointer_sed(text: str) -> list[str]:
    import subprocess
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False,
                                     encoding="utf-8") as fh:
        fh.write(text)
        path = fh.name
    try:
        # stdin=DEVNULL: the inherited pytest capture handle is not a valid
        # handle for a native child on Windows (WinError 6).
        r = subprocess.run(["sed", "-nE", _pointer_sed(), path],
                           capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stderr
        return [ln for ln in r.stdout.splitlines() if ln.strip()]
    finally:
        os.unlink(path)


def test_check6c_pointer_pattern_reads_one_line_per_sprint_record():
    text = ("# Sprint status — acme\n"
            "# Methodology record: docs/development/SP-001.md\n"
            "# Methodology record: docs/development/SP-002.md\n"
            "development_status:\n"
            "  1-1-a: done\n")
    assert _run_pointer_sed(text) == ["docs/development/SP-001.md",
                                      "docs/development/SP-002.md"]


def test_check6c_pointer_pattern_ignores_prose_and_body_lines():
    # Only the comment form counts: a body mention of another sprint's record
    # (or prose about it) must not enter the list.
    text = ("# See Methodology record: docs/development/SP-999.md for the format\n"
            "# Methodology record: docs/development/SP-001.md\n")
    assert _run_pointer_sed(text) == ["docs/development/SP-001.md"]


# ─── CHECK 7: development gate records (IR / SP / PR) ───
#
# CHECK 3/4/5 looked at stories, experiments and QR records; the IR gate — the
# one that decides whether a sprint may start — had NO check, so a project could
# sit on an INCOMPLETE readiness record with an unchecked mandatory item and
# still read "0 issues / 0 warnings" (graph-engineering-arge design-wing
# session, 2026-10-01). These tests run the REAL script against a throwaway
# project root: the check is bash, so the only honest test is the program the
# project runs.


def _run_gate_check(project_root: Path):
    env = dict(os.environ)
    env["OPENHANDS_PROJECT_DIR"] = str(project_root)
    # Pin plugin-root resolution to this checkout (env vars would win over it).
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env.pop("METODOLOJI_PLUGIN_ROOT", None)
    # Scoped run: the assertion is about CHECK 7, so the other nine blocks (and
    # the 161-record corpus scan) are skipped. A scoped run is marked PARTIAL by
    # the script itself (E-124); the full end-to-end scan lives in
    # test_check_methodology_full_run.py, once per session.
    r = subprocess.run(["sh", str(SCRIPT), "--only", "7"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300, env=env,
                       cwd=str(PLUGIN), stdin=subprocess.DEVNULL)
    out = (r.stdout or "") + (r.stderr or "")
    i = out.find("CHECK 7: Development Gate Records")
    assert i != -1, out
    # Only the CHECK 7 slice is asserted on: the exit code is global, and a
    # throwaway root legitimately fails earlier checks (no story template).
    return out[i:out.find("SUMMARY", i)]


def _write_ir(root: Path, body: str, name: str = "IR-001.md") -> None:
    dev = root / "docs" / "development"
    dev.mkdir(parents=True, exist_ok=True)
    (dev / name).write_text(body, encoding="utf-8")


_IR_CLEAN_READY = (
    "# Implementation Readiness: IR-001 — judged\n"
    "- **Date:** 2026-10-01\n"
    "- **Status:** READY\n"
    "- **Success criteria:**\n"
    "  - Triage latency — Metric: triage latency; Source: revisions.createdAt; Target: < 1 day\n"
    "- **Decision:** READY → design wing complete\n"
    "## Checklist (Gate 1 Check)\n"
    "- [x] Success criteria clear and measurable\n"
)


def test_check7_clean_ready_record_passes_quietly(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY)
    section = _run_gate_check(tmp_path)
    assert "IR-001" not in section, section


def test_check7_fails_ready_with_unchecked_mandatory_item(tmp_path):
    # The exact shape the session shipped: Status READY while the checklist
    # still says the criterion was never judged.
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "- [x] Success criteria clear and measurable",
        "- [ ] Success criteria clear and measurable"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" in section
    assert "checklist item(s) are unchecked" in section, section


def test_check7_warns_on_qualitative_only_criteria(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "  - Triage latency — Metric: triage latency; Source: revisions.createdAt; Target: < 1 day\n",
        "  - The client feels informed and the product feels trustworthy\n"))
    section = _run_gate_check(tmp_path)
    # unfalsifiable criteria are a warning, not a broken record
    assert "❌ ISSUE" not in section, section
    assert "qualitative-only" in section, section


def test_check7_requires_a_gap_plan_on_incomplete(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "- **Status:** READY", "- **Status:** INCOMPLETE").replace(
        "- **Decision:** READY → design wing complete",
        "- **Decision:** INCOMPLETE → design wing not done"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" in section
    assert "without a 'Gaps' field" in section, section


def test_check7_flags_an_open_gate_as_a_warning(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "- **Status:** READY", "- **Status:** INCOMPLETE").replace(
        "- **Decision:** READY → design wing complete",
        "- **Decision:** INCOMPLETE → design wing not done").replace(
        "- **Date:** 2026-10-01",
        "- **Date:** 2026-10-01\n"
        "- **Gaps:**\n  - UX spec → Mode C → next session\n"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" not in section, section
    assert "Gate 1 is OPEN (INCOMPLETE)" in section, section


def test_check7_flags_dangling_design_input(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "- **Status:** READY",
        "- **Status:** READY\n"
        "- **Design documents:**\n"
        "  - PRD: docs/design/prds/prd-workpanel-2026-10-01/PRD.md"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" in section
    assert "names a design input not on disk" in section, section


def test_check7_flags_status_decision_disagreement(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace(
        "- **Decision:** READY → design wing complete",
        "- **Decision:** INCOMPLETE → design wing not done"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" in section
    assert "Status and Decision disagree" in section, section


def test_check7_tolerates_the_draft_preparing_state(tmp_path):
    _write_ir(tmp_path, _IR_CLEAN_READY.replace("READY", "preparing"))
    section = _run_gate_check(tmp_path)
    assert "❌ ISSUE" not in section, section
    assert "no verdict yet" in section, section


def test_plugin_base_config_is_neutral_and_the_project_layer_names_the_repo():
    """A real project name in the shipped base layer leaks into every install."""
    base = (PLUGIN / "config.toml").read_text(encoding="utf-8")
    m = re.search(r'^project_name\s*=\s*"([^"]*)"', base, re.MULTILINE)
    assert m, "config.toml must declare project_name"
    assert m.group(1).strip().lower() in {"", "unconfigured", "project", "project"}
    layer = PLUGIN / "docs" / "config.toml"
    assert layer.is_file(), "this repo must carry its identity in a project layer"
    assert re.search(r'project_name\s*=\s*"metodoloji"',
                     layer.read_text(encoding="utf-8"))


def test_check6c_shipped_sprint_status_names_every_sprint_record():
    """The living board must name every SP record it sits next to.

    Advances WITH the sprints on purpose — a new SP record must add its pointer
    line in the same change (the drift rule the bench applies to doc counts).
    Record-less plugin repo (records pruned 2026-10-06): when no SP records
    ship, a canonical board naming two synthesized records keeps the pointer
    contract running.
    """
    records = sorted(p.name for p in (PLUGIN / "docs" / "development").glob("SP-*.md"))
    if records:
        text = SPRINT_STATUS.read_text(encoding="utf-8")
    else:
        records = ["SP-001.md", "SP-002.md"]
        text = ("# Sprint status — dogfood\n"
                "# Methodology record: docs/development/SP-001.md\n"
                "# Methodology record: docs/development/SP-002.md\n"
                "development_status:\n  1-1-bench-in-ci: done\n")
    pointers = _run_pointer_sed(text)
    named = [p.rsplit("/", 1)[-1] for p in pointers]
    assert len(named) == len(set(named)), f"duplicate pointer lines: {named}"
    assert named == records, f"board names {named}, records on disk {records}"


def test_check6_board_keys_must_resolve_to_a_story_record(tmp_path):
    """E-046: a board key with no story behind it is work that does not exist.

    Every engine chain gate walks story FILES and looks outward, so a phantom
    board key is invisible to all of them: on a board carrying
    `9-9-ghost-story-with-no-record` the gates returned nothing and the audit
    printed the key nowhere — the only trace was an in-progress count one too
    high, i.e. a nudge to go verify records for a story that is not there. CHECK
    6's opening comment had promised this hunt since the counting was written.
    The resolution vocabulary is the ENGINE's, so a key resolves when a story
    file carries it or when a record DECLARES it — a prose mention does not.
    """
    import importlib.util
    import sys

    sys.path.insert(0, str(PLUGIN / "hooks" / "engine"))
    from modules import guard

    spec = importlib.util.spec_from_file_location(
        "check6_board_bench", PLUGIN / "scripts" / "bench" / "bench_consistency.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    ghost = "9-9-ghost-story-with-no-record"
    board = ("development_status:\n"
             "  epic-1: in-progress\n"
             "  1-1-real-story: review\n"
             f"  {ghost}: in-progress\n")
    native_story = "# Story: 1-1-real-story\n\n- **Status:** review\n"

    backlog_board = ("development_status:\n"
                     "  epic-1: in-progress\n"
                     "  1-1-real-story: review\n"
                     "  1-2-planned-only-in-epic: backlog\n")

    def _project(name, files, board_body=board):
        root = tmp_path / name
        (root / "docs" / "development" / "native").mkdir(parents=True)
        (root / "docs" / "development" / "stories").mkdir(parents=True)
        if board_body is not None:
            (root / "docs" / "development" / "native"
             / "sprint-status.yaml").write_text(board_body, encoding="utf-8")
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return root

    # The phantom is reported; the story with a file behind it is not.
    assert guard.board_story_keys_without_records(str(_project("phantom", {
        "docs/development/native/1-1-real-story.md": native_story,
    }))) == [ghost]

    # A record that DECLARES the key resolves it (the engine's own vocabulary).
    assert guard.board_story_keys_without_records(str(_project("declared", {
        "docs/development/native/1-1-real-story.md": native_story,
        "docs/development/stories/S-001.md":
            "# Methodology Record: S-001\n\n| Field | Value |\n|---|---|\n"
            f"| Story | {ghost} |\n",
    }))) == []

    # A native file carrying the key resolves it without any declaration.
    assert guard.board_story_keys_without_records(str(_project("native", {
        "docs/development/native/1-1-real-story.md": native_story,
        f"docs/development/native/{ghost}.md":
            "# Story\n\n- **Status:** in-progress\n",
    }))) == []

    # A prose mention is NOT a record (the 2026-10-01 looseness, kept closed).
    assert guard.board_story_keys_without_records(str(_project("mention", {
        "docs/development/native/1-1-real-story.md": native_story,
        "docs/development/stories/S-001.md":
            "# Methodology Record: S-001\n\n| Field | Value |\n|---|---|\n"
            "| Story | S-001 |\n\n"
            f"Regression note: {ghost} was renamed last sprint.\n",
    }))) == [ghost]

    # A backlog key lives only in the epic by definition; it is not a phantom.
    assert guard.board_story_keys_without_records(str(_project("backlog", {
        "docs/development/native/1-1-real-story.md": native_story,
    }, backlog_board))) == []

    # No board: there is nothing to resolve.
    assert guard.board_story_keys_without_records(
        str(_project("no-board", {}, None))) == []

    # The shipped tree resolves, and the bench check owns the rule (it also
    # drives the audit script against the phantom fixture).
    assert guard.board_story_keys_without_records(str(PLUGIN)) == []
    assert bench._check_board_story_keys_resolve() is None


# ─── CHECK 9: the deferred-work ledger ───

def _run_ledger_check(project_root: Path):
    env = dict(os.environ)
    env["OPENHANDS_PROJECT_DIR"] = str(project_root)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env.pop("METODOLOJI_PLUGIN_ROOT", None)
    r = subprocess.run(["sh", str(SCRIPT), "--only", "9"],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300, env=env,
                       cwd=str(PLUGIN), stdin=subprocess.DEVNULL)
    out = (r.stdout or "") + (r.stderr or "")
    i = out.find("CHECK 9: Deferred-Work Ledger")
    assert i != -1, out
    return out[i:out.find("SUMMARY", i)]


def _write_ledger(root: Path, body: str) -> None:
    native = root / "docs" / "development" / "native"
    native.mkdir(parents=True, exist_ok=True)
    (native / "deferred-work.md").write_text(body, encoding="utf-8")


def test_check9_names_open_entries_without_severity(tmp_path):
    """The audit reports the number `--check` acts on, not a stored one.

    `severity_unspecified` counted every entry and no surface read it, so a
    live ledger with 16 terminal entries carrying no severity read "canonical
    and sound" (E-276). Severity orders triage over OPEN work only.
    """
    _write_ledger(tmp_path,
                  "# Deferred Work\n\n"
                  "### DW-1: open, none\norigin: review, 2026-12-01\n"
                  "location: src/a.py:1\nreason: later\nstatus: open\n\n"
                  "### DW-2: closed, none\norigin: review, 2026-11-01\n"
                  "location: src/b.py:2\nreason: later\n"
                  "status: done 2026-11-02\n")
    section = _run_ledger_check(tmp_path)
    assert "DW-1" in section and "without severity" in section
    assert "DW-2" not in section


def test_check9_stays_quiet_when_open_entries_carry_severity(tmp_path):
    _write_ledger(tmp_path,
                  "# Deferred Work\n\n"
                  "### DW-1: open, severe\norigin: review, 2026-12-01\n"
                  "location: src/a.py:1\nseverity: high\nreason: later\n"
                  "status: open\n")
    section = _run_ledger_check(tmp_path)
    assert "without severity" not in section
    assert "deferred-work: 1 open / 1 total (0 done)" in section


# ─── CHECK 10: schema attestation state ───

def _run_check(project_root: Path, only: str, title: str) -> str:
    """The named CHECK's slice of a real scoped audit run against `project_root`."""
    env = dict(os.environ)
    env["OPENHANDS_PROJECT_DIR"] = str(project_root)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env.pop("METODOLOJI_PLUGIN_ROOT", None)
    r = subprocess.run(["sh", str(SCRIPT), "--only", only],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300, env=env,
                       cwd=str(PLUGIN), stdin=subprocess.DEVNULL)
    out = (r.stdout or "") + (r.stderr or "")
    i = out.find(title)
    assert i != -1, out
    return out[i:out.find("SUMMARY", i)]


def _run_schema_check(project_root: Path):
    return _run_check(project_root, "10", "CHECK 10: Schema-Attested Records")


def _write(tmp_path: Path, rel: str, body: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_check10_reads_the_sprint_date_dialect_instead_of_skipping_it(tmp_path):
    """A whole record kind used to escape the check without a word.

    The shell regex only read `- **Date:** YYYY-MM-DD`; the sprint template
    writes `Start: X — End: Y`, so every SP record was skipped as undated.
    A post-cut-off unattested SP therefore has to be named (E-277).
    """
    _write(tmp_path, "docs/development/SP-001.md",
           "# Sprint: SP-001 — x\n"
           "- **Date:** Start: 2026-12-08 — End: 2026-12-09\n"
           "- **Status:** completed\n")
    section = _run_schema_check(tmp_path)
    assert "SP-001.md" in section and "no schema attestation" in section


def test_check10_treats_a_retired_tombstone_as_deliberate(tmp_path):
    """The warning's remedy cannot reproduce a tombstone; re-signing is forgery."""
    _write(tmp_path, "docs/experiments/E-054.md",
           "## Experiment: E-054 — x (retired)\n"
           "- **Date:** 2026-12-04\n- **Status:** retired\n"
           "- **Retired-By:** E-253 (2026-12-04)\n")
    section = _run_schema_check(tmp_path)
    assert "E-054.md" not in section
    assert "retired tombstones: 1" in section


def test_check10_names_an_undated_record(tmp_path):
    _write(tmp_path, "docs/development/IR-001.md",
           "# Implementation Readiness: IR-001 — x\n- **Status:** READY\n")
    section = _run_schema_check(tmp_path)
    assert "no readable Date" in section and "IR-001.md" in section


def test_check10_still_reports_an_attested_record_that_fails_its_schema(tmp_path):
    _write(tmp_path, "docs/experiments/E-003.md",
           "## Experiment: E-003 — broken\n- **Date:** 2026-12-09\n"
           "- **Record Schema:** metodoloji.record/v1\n")
    section = _run_schema_check(tmp_path)
    assert "failed validation" in section and "ISSUE" in section


# ─── Dispatch: the --only selector and the one full scan ───
#
# E-124: this module used to run the WHOLE checker once per CHECK 7 assertion
# (8 times), and the template-leak module 8 more — ~17 × 2 minutes of a
# 161-record scan under Git Bash. The selector runs one block; the full scan is
# still exercised, once per session, by the tests at the bottom of this file,
# so the cheap tests do not cost the operator's gate its evidence.


def _run_script(args, project_root: Path, timeout: int = 180):
    env = dict(os.environ)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env.pop("METODOLOJI_PLUGIN_ROOT", None)
    env["OPENHANDS_PROJECT_DIR"] = str(project_root)
    r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=env, cwd=str(PLUGIN),
                       stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def test_unknown_check_is_rejected_before_any_block_runs(tmp_path):
    rc, out = _run_script(["--only", "99"], tmp_path)
    assert rc == 2, out
    assert "unknown check '99'" in out, out
    assert "CHECK 1:" not in out, out


def test_only_without_a_value_is_rejected(tmp_path):
    rc, out = _run_script(["--only"], tmp_path)
    assert rc == 2, out
    assert "--only needs a value" in out, out


def test_unknown_flag_is_rejected_not_ignored(tmp_path):
    rc, out = _run_script(["--onyl", "7"], tmp_path)
    assert rc == 2, out
    assert "unknown argument: --onyl" in out, out


def test_scoped_run_names_every_skipped_block(tmp_path):
    rc, out = _run_script(["--only", "8"], tmp_path)
    assert rc == 0, out
    assert "CHECK 8: Record Template Hygiene" in out, out
    assert "CHECK 3: Story Files" not in out, out
    for skipped in (1, 2, 3, 4, 5, 6, 7, 9, 10):
        assert f"SKIP: CHECK {skipped} not selected" in out, out


def test_scoped_run_is_marked_partial_and_never_reads_as_a_gate(tmp_path):
    _, out = _run_script(["--only", "8"], tmp_path)
    assert "PARTIAL RUN (--only 8)" in out, out
    assert "not a gate result" in out, out


def test_scoping_skips_the_corpus_scan_it_did_not_ask_for(tmp_path):
    # CHECK 10 is the corpus scan. It must not run when only CHECK 8 was
    # requested — that is the whole point of the selector.
    _, out = _run_script(["--only", "8"], tmp_path)
    assert "CHECK 10: Schema-Attested Records" not in out, out
    assert "schema-attested records:" not in out, out


def test_scoped_run_still_reports_the_issue_in_its_own_block(tmp_path):
    # Scoping is not a mute button: a template leak is still an ISSUE.
    clean = (PLUGIN / "templates" / "_template_SP.md").read_text(encoding="utf-8")
    target = tmp_path / "docs" / "development" / "_template_SP.md"
    target.parent.mkdir(parents=True)
    target.write_text(clean + "\n> This template is used for Sprint (SP) records.\n",
                      encoding="utf-8")
    rc, out = _run_script(["--only", "8"], tmp_path)
    assert rc == 1, out
    assert "❌ ISSUE" in out, out


def test_only_10_scans_the_project_root_not_the_callers_cwd(tmp_path):
    # CHECK 10 used to glob `docs/...` relative to the CWD, so a run against a
    # throwaway root silently validated the checkout instead. Rooted at
    # $PROJECT_ROOT, an empty root scans nothing and reports exactly that.
    _, out = _run_script(["--only", "10"], tmp_path)
    assert "CHECK 10: Schema-Attested Records" in out, out
    assert "schema-attested records: 0" in out, out


@pytest.fixture(scope="session")
def full_scan():
    """The operator's run: the whole checker against this checkout, once."""
    env = dict(os.environ)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env.pop("METODOLOJI_PLUGIN_ROOT", None)
    env["OPENHANDS_PROJECT_DIR"] = str(PLUGIN)
    r = subprocess.run(["sh", str(SCRIPT)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900, env=env,
                       cwd=str(PLUGIN), stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def test_full_run_passes_with_no_issues(full_scan):
    rc, out = full_scan
    assert rc == 0, out[-4000:]
    assert "Issues:  0" in out, out[-4000:]


def test_full_run_is_not_a_partial_run(full_scan):
    _, out = full_scan
    assert "PARTIAL RUN" not in out, out[-2000:]


# --- DW-9: a draft word may not make a record unmeasurable -------------------
# CHECK 4 used to carry its own hand-typed alternation (`planned|PENDING|
# BEKLİYOR`), a second copy of the vocabulary `create-record.py` owns. E-110's
# record opened with `proposed`, a word neither copy knew: the record classified
# as "status unknown", which failed `test_check4_classifies_every_shipped_record`
# — and the gate runs pytest as its falsifier, so the record rejected itself
# while it was being measured. A record that cannot be measured cannot be fixed.

def test_check4_pending_vocabulary_is_the_owner_s():
    """One vocabulary, not two: the audit asks the schema owner (DW-9)."""
    script = SCRIPT.read_text(encoding="utf-8")
    section = _section("CHECK 4: Experiment Records", "CHECK 5: Quality Records")
    assert "$EXP_PENDING_RE" in section, (
        "CHECK 4 restates the pending words instead of asking create-record.py")
    assert '--status-regex' in section
    # And the fallback (no interpreter) is a superset of the derived words, so a
    # check that cannot derive still classifies every draft synonym.
    fallback = re.search(r'^EXP_PENDING_RE="([^"]+)"', section, re.M)
    assert fallback, "CHECK 4 has no fallback vocabulary"
    derived = set(_pending_vocabulary().split("|"))
    missing = sorted(w for w in derived if w not in fallback.group(1).split("|"))
    # `NOT-READY` is the IR schema's word and never appears in an E record.
    missing = [w for w in missing if w != "NOT-READY"]
    assert not missing, f"fallback vocabulary is missing {missing}"


def test_every_schema_status_classifies():
    """Whatever the owner calls a status must classify — that is the contract."""
    spec = _pending_vocabulary().split("|")
    for word in ("planned", "proposed", "draft", "PENDING", "BEKLİYOR",
                 "in-progress"):
        line = f"- **Status:** {word}"
        branch = _branch(CHECK4, line)
        assert branch is not None, f"{word!r} falls through to 'status unknown'"
    # A terminal word must NOT be read as pending: `completed` is what the gate
    # writes on approval, and REJECTED has its own branch. `Status: completed`
    # WITHOUT a Decision line is deliberately unclassifiable — the honest answer
    # is "cannot tell", and calling it pending would invent open work.
    assert _branch(CHECK4, "- **Status:** REJECTED") == 1
    assert _branch(CHECK4, "- **Status:** completed") != 2
    assert _branch(CHECK4, "- **Status:** completed") is None
    assert spec, "the owner emitted no vocabulary"


def test_unknown_stays_reachable_and_diagnostic():
    """The fix must not turn the classifier into 'everything is pending'.

    A typo still has to be visible: silently classifying it as pending would
    hide a record whose status is not a status at all.
    """
    for junk in ("- **Status:** compleeted", "- **Status:** ???", "- **Status:**"):
        assert _branch(CHECK4, junk) is None, junk


def test_a_proposed_record_classifies_before_its_gate_runs():
    """The E-110 shape: a draft word must not block the record's own measurement."""
    assert _branch(CHECK4, "- **Status:** proposed") == 2
    assert _branch(CHECK4, "- **Status:** draft") == 2


# --- CHECK 7: a record has one value per field -------------------------------

def _run_check7(root):
    return _run_script(["--only", "7"], root)

def test_check7_flags_a_duplicated_field(tmp_path):
    """A regenerated record that keeps the old block must not pass.

    Real Agently session (2026-11-16): SP-001 was written three times in one
    session and every section ended up twice — two Sprint goals, two capacity
    blocks, two Blockers blocks whose file counts disagreed ("34 files" vs
    "7 files"). Every single-value reader takes the first copy, so the record
    said two different things and the checker reported 0 issues.
    """
    sp = tmp_path / "docs" / "development" / "SP-001.md"
    sp.parent.mkdir(parents=True)
    sp.write_text(
        "# Sprint: SP-001 — X\n\n"
        "- **Date:** Start: 2026-11-16 — End: 2026-11-30\n"
        "- **Status:** planned\n"
        "- **Sprint goal:** first goal\n"
        "- **Sprint goal:** second goal\n",
        encoding="utf-8")
    rc, out = _run_check7(tmp_path)
    assert rc == 1, out
    assert "duplicated field" in out, out
    assert "Sprint goal" in out, out

def test_check7_flags_a_story_listed_twice(tmp_path):
    sp = tmp_path / "docs" / "development" / "SP-001.md"
    sp.parent.mkdir(parents=True)
    sp.write_text(
        "# Sprint: SP-001 — X\n\n"
        "- **Date:** Start: 2026-11-16 — End: 2026-11-30\n"
        "- **Status:** planned\n"
        "- **Sprint goal:** one goal\n"
        "- **Stories:**\n"
        "  - S-001: A — Priority: High — 5 story points\n"
        "  - S-001: A — Priority: High — 5 story points\n",
        encoding="utf-8")
    rc, out = _run_check7(tmp_path)
    assert rc == 1, out
    assert "story listed twice" in out, out

def test_check7_does_not_mistake_the_review_for_scope(tmp_path):
    """The Sprint Review names every story again — that is a verdict, not scope."""
    sp = tmp_path / "docs" / "development" / "SP-001.md"
    sp.parent.mkdir(parents=True)
    sp.write_text(
        "# Sprint: SP-001 — X\n\n"
        "- **Date:** Start: 2026-11-16 — End: 2026-11-30\n"
        "- **Status:** planned\n"
        "- **Sprint goal:** one goal\n"
        "- **Stories:**\n"
        "  - S-001: A — Priority: High — 5 story points\n"
        "- **Capacity:**\n"
        "  - Team velocity: none\n"
        "\n---\n\n"
        "## Sprint Review (End of Sprint)\n\n"
        "- **Completed stories:**\n"
        "  - S-001: ✗ NOT COMPLETED (reason)\n"
        "- **Reasons (for incomplete):**\n"
        "  - S-001: the QR record is the open link\n",
        encoding="utf-8")
    rc, out = _run_check7(tmp_path)
    assert "story listed twice" not in out, out
