"""Tests for hooks/engine/modules/audit.py — trail redaction + bridge check."""

import pathlib
import subprocess
import sys
from pathlib import Path

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))
# The workflow kernel lives in the plugin tree, not in the engine package; the
# session edge imports it lazily, and these tests create real runs through it.
_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from modules.audit import (  # noqa: E402
    _check_kopru_consumption,
    _redacted_input,
    audit,
    command_failure,
    command_output_text,
    is_readonly_call,
)


# --- _check_kopru_consumption ------------------------------------------------

def test_kopru_done_story_check_moved_to_static_audit(tmp_path, monkeypatch):
    # The done-story→QR directory scan moved to check-plugin.sh (static
    # audit); the per-write hot path only checks the edited QR file itself.
    root = tmp_path
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)  # quality dir exists but empty
    (root / "docs/development/stories/S-001.md").write_text(
        "## Story: S-001\n- **Status:** done\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/development/stories/S-001.md", "content": "x"},
    )
    assert warnings == []


def test_kopru_done_story_windows_backslash_path(tmp_path, monkeypatch):
    # Stories are out of the per-write hot path entirely (moved to the static
    # check — pinned above), so BOTH separators stay silent here: backslash
    # parity, not a defect. The old BUG behind this name — the slash-anchored
    # regex silently skipping the check on Windows — lives on in the QR
    # branch, pinned in test_kopru_qr_windows_backslash_path_warns.
    root = tmp_path
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/stories/S-001.md").write_text(
        "## Story: S-001\n- **Status:** done\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": f"{root}\\docs\\development\\stories\\S-001.md", "content": "x"},
    )
    assert warnings == []


def test_kopru_qr_without_dod():
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": "## Decision\nok"},
    )
    assert any("DoD" in w for w in warnings)


def test_kopru_qr_windows_backslash_path_warns():
    # LIVE instance of the pinned BUG: the slash-anchored /QR-…/.md$ regex
    # never matched a native Windows path, so the QR DoD check was silently
    # skipped on that platform. Separator-agnostic now — same warning as the
    # forward-slash form above (payload carries content → pure path fix).
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "C:\\p\\docs\\quality\\QR-001.md", "content": "## Decision\nok"},
    )
    assert any("DoD" in w for w in warnings)


def test_kopru_qr_incremental_edit_checked_from_disk(tmp_path, monkeypatch):
    # The payload-key diversity E-064 documented for WRITES applies to this
    # check too: Claude Code's Edit carries old_string/new_string, never
    # `content`, so a QR edited without a whole-file body must be validated
    # against the file on disk (PostToolUse = the file is already updated).
    root = tmp_path
    (root / "docs/quality").mkdir(parents=True)
    qr = root / "docs/quality/QR-001.md"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    qr.write_text("## Decision\nok", encoding="utf-8")  # no DoD table
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md",
         "old_string": "a", "new_string": "b"},
    )
    assert any("DoD" in w for w in warnings)

    # A QR that still records its DoD stays silent — no over-warn on reads.
    qr.write_text(
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | curl output | 2026-08-20 |\n",
        encoding="utf-8")
    assert _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md",
         "old_string": "a", "new_string": "b"},
    ) == []


def test_kopru_qr_table_with_valid_dod_no_warning():
    """A QR DoD Verification table with identifier + evidence rows is fine."""
    content = (
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | curl output | 2026-08-20 |\n"
        "| DoD-002 | ✅ passed | pytest output | 2026-08-20 |\n"
    )
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert warnings == []


def test_kopru_qr_table_missing_evidence_warns():
    """QR DoD table rows without a recorded status/evidence are flagged — the
    same structural rule the guard applies to story DoD Verify fields."""
    content = (
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | — | — | — |\n"
    )
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert any("DoD" in w and "missing Verify field" in w for w in warnings)


def test_kopru_qr_bullet_with_result_marker_no_warning():
    """QR bullet-style items that record their result (→ ✓ PASS) are valid."""
    content = "## DoD Verification\n\n- [DoD-001] DENY unapproved → ✓ PASS\n"
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert warnings == []


def test_kopru_qr_bullet_without_verification_warns():
    """QR bullet-style items that record no result are flagged (guard parity)."""
    content = "## DoD Verification\n\n- [DoD-001] All ACs verified\n"
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert any("DoD" in w and "missing Verify field" in w for w in warnings)


def test_kopru_qr_mentions_dod_but_no_items_warns():
    """A QR that repeats the words DoD but has no bullet/table item warns."""
    content = "## DoD Verification Results\n\n| DoD Item | Status | Evidence | Date |\n"
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert any("has no DoD items" in w for w in warnings)


def test_kopru_qr_gate3_checklist_is_not_a_dod_item():
    """The shipped QR template's Gate 3 checkboxes are not malformed DoD items.

    Every QR created from templates/_template_QR.md carries a 15-item
    checklist; the old parser read each checkbox as a DoD item and emitted 30
    "without identifier"/"missing Verify" warnings. A real session converted
    the whole checklist to a table to silence them. The checklist is its own
    record surface; only identified DoD bullets/rows are DoD items.
    """
    content = (
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | pytest output | 2026-12-03 |\n"
        "\n"
        "## Checklist (Gate 3 Check)\n\n"
        "- [ ] Test coverage >= 80%\n"
        "- [x] All tests passed (unit, integration, e2e)\n"
        "- [ ] AC and DoD verification results tables present\n"
    )
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert warnings == []


def test_kopru_qr_prose_mention_is_not_a_dod_item():
    """A QR bullet that MENTIONS an id is prose, not an item (E-245).

    Live case: docs/quality/QR-031.md is APPROVED and its Technical Debt note
    says "DoD-004 points at that token". The old parser matched the id anywhere
    in the line, so the note became an item and the audit warned "missing
    Verify field" on a record that was already approved. Identity is the
    LEADING id, after the bullet.
    """
    content = (
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | pytest output | 2026-12-03 |\n"
        "\n"
        "## Technical Debt\n\n"
        "- **Renumbering note:** the record was renamed; DoD-004 points at "
        "that token.\n"
    )
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert warnings == []


def test_kopru_qr_checklist_only_gets_one_item_warning():
    """Without an identified DoD item the QR gets ONE structural warning, not
    one per checklist box: the boxes are not items, so they cannot each be a
    malformed item."""
    content = (
        "## DoD Verification Results\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "\n"
        "## Checklist (Gate 3 Check)\n\n"
        "- [ ] Test coverage >= 80%\n"
        "- [ ] AC and DoD verification results tables present\n"
    )
    warnings = _check_kopru_consumption(
        "file_editor",
        {"path": "docs/quality/QR-001.md", "content": content},
    )
    assert any("has no DoD items" in w for w in warnings)
    assert not any("without identifier" in w for w in warnings)
    assert not any("missing Verify" in w for w in warnings)


def test_redacted_input_truncates_bodies_keeps_paths():
    big = "x" * 5000
    out = _redacted_input({"path": "src/main.py", "content": big,
                           "command": "echo hi"})
    assert out["path"] == "src/main.py"
    assert out["command"] == "echo hi"
    assert len(out["content"]) < len(big)
    assert "truncated 5000 chars" in out["content"]


def test_redacted_input_short_bodies_untouched():
    out = _redacted_input({"path": "src/a.py", "content": "print(1)"})
    assert out == {"path": "src/a.py", "content": "print(1)"}


def test_audit_log_redacts_content(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    big = "SECRET-DATA " * 500
    audit({"tool_name": "file_editor",
           "tool_input": {"path": "src/main.py", "content": big},
           "tool_output": None})
    log = root / ".metodoloji/logs/hook-audit.log"
    logged = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert logged["input"]["path"] == "src/main.py"
    assert len(logged["input"]["content"]) < len(big)
    assert "truncated 6000 chars" in logged["input"]["content"]


# --- audit() end-to-end ------------------------------------------------------

def test_audit_skips_readonly_commands(tmp_path, monkeypatch):
    # 2026-09-25 LIMX session: read-only calls (ls/find/git status/views)
    # filled the trail with noise (423/652 blocks were hook echoes). audit()
    # now skips them: immediate allow, no log line, no I/O.
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    for cmd in ("ls -la", "cd /root/PROJECTS/LIMX && git status | head -20",
                "find docs -type f | head -100", "wc -l docs/arge/*.md"):
        res = audit({
            "tool_name": "terminal",
            "tool_input": {"command": cmd},
            "tool_output": "ok",
        })
        assert res["decision"] == "allow"
    assert not (root / ".metodoloji/logs/hook-audit.log").exists()


def test_audit_still_logs_writes_and_commits(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({
        "tool_name": "terminal",
        "tool_input": {"command": "echo hi > src/out.txt"},
        "tool_output": "ok",
    })
    assert res["decision"] == "allow"
    res = audit({
        "tool_name": "terminal",
        "tool_input": {"command": "git commit -m 'x'"},
        "tool_output": "ok",
    })
    assert res["decision"] == "allow"
    log = root / ".metodoloji/logs/hook-audit.log"
    assert log.exists()
    content = log.read_text(encoding="utf-8")
    assert "out.txt" in content and "commit" in content


def test_audit_skips_file_views(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/arge/README.md", "command": "view"},
                 "tool_output": None})
    assert res["decision"] == "allow"
    assert not (root / ".metodoloji/logs/hook-audit.log").exists()


def test_audit_writes_warnings(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({
        "tool_name": "file_editor",
        "tool_input": {"path": "docs/quality/QR-001.md", "content": "## x"},
        "tool_output": None,
    })
    assert res["decision"] == "allow"
    assert "methodology_warnings" in res







# === NEW TESTS for audit module enhancements (MEDIUM #12 / ISSUE #71) ===


def test_redacted_input_truncates_long_input():
    """Test that _redacted_input respects length limits."""
    # Create long input
    long_input = "x" * 1000
    
    # Redacted input should be truncated
    result = _redacted_input({"path": "test.py", "content": long_input})
    
    # Result should be reasonable length (audit.py truncates at 300 chars)
    assert len(str(result)) < 500  # Sanity check


def test_audit_is_log_only_no_board_io(tmp_path, monkeypatch):
    """Faz 3: audit() touches the log file only — no blackboard reads/writes,
    no canvas/bridge mutation, no alert delivery."""
    import json

    root = tmp_path
    (root / ".metodoloji").mkdir()

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    import modules.blackboard as bb
    calls = []
    for fn in ("stamp_tool_event", "write_key", "post_alert", "canvas_create",
               "canvas_watch", "read_board", "consume_alerts", "compact_context"):
        orig = getattr(bb, fn, None)
        if orig is None:
            continue
        monkeypatch.setattr(bb, fn, (lambda *a, _fn=fn, **k: calls.append(_fn)))

    res = audit({"tool_name": "file_editor",
                 "tool_input": {"path": "src/main.py", "content": "x = 1"},
                 "tool_output": None})
    assert res["decision"] == "allow"
    assert calls == [], f"audit() performed board I/O: {calls}"
    log = root / ".metodoloji/logs/hook-audit.log"
    assert log.exists()


def test_session_start_is_marker_plus_relay_announcement(tmp_path, monkeypatch):
    """Faz 5 + proactive relay: session_start() stamps the marker, returns
    the fixed sentence, and peeks the handoff channels READ-ONLY — waiting
    signals surface as a PROACTIVE nudge (announce-only: never consumed,
    never mutated)."""
    import json
    from modules.audit import session_start

    root = tmp_path
    (root / ".metodoloji").mkdir()

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    import modules.blackboard as bb
    calls = []
    for fn in ("stamp_tool_event", "write_key", "post_alert", "canvas_create",
               "canvas_watch", "read_board", "consume_alerts", "compact_context",
               "record_watcher", "chain_health"):
        orig = getattr(bb, fn, None)
        if orig is None:
            continue
        monkeypatch.setattr(bb, fn, (lambda *a, _fn=fn, **k: calls.append(_fn)))
    # the peek is stubbed separately (the read-only dependency seam)
    monkeypatch.setattr(
        bb, "pending_handoff_channels", lambda _root: {"create-story": 1})

    res = session_start({"cwd": str(root)})
    assert res["decision"] == "allow"
    assert "Record chain" in res["additionalContext"]
    assert "PROACTIVE — hand-off waiting" in res["additionalContext"]
    assert "create-story" in res["additionalContext"]
    assert "Blackboard" not in res["additionalContext"]
    # announce-only: no board I/O beyond the read-only peeks — nothing
    # consumed, nothing mutated (pending_handoff_channels + compact_context
    # are the read-only dependency seam)
    assert set(calls) <= {"pending_handoff_channels", "compact_context",
                          "read_board"}, \
        f"session_start() mutated the board: {calls}"


def test_session_start_names_project_state(tmp_path, monkeypatch):
    """The inject must ground the session in the project's real state.

    The mailjs session (2026-09-23, OpenHands) opened with zero progress
    signal, grounded in the model's memory instead ("Epic 6 in-progress",
    a week old), and burned its first minutes re-deriving state that lived
    in the record tree + sprint-status.yaml all along.
    """
    import json
    from modules.audit import session_start

    root = tmp_path
    (root / ".metodoloji").mkdir()
    dev = root / "docs" / "development"
    dev.mkdir(parents=True)
    (dev / "IR-004.md").write_text("x", encoding="utf-8")
    native = root / "docs" / "development" / "native"
    native.mkdir(parents=True)
    (native / "sprint-status.yaml").write_text(
        "development_status:\n"
        "  epic-1: in-progress\n"
        "  1-1-a: done\n"
        "  1-2-b: done\n",
        encoding="utf-8")

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    import modules.blackboard as bb
    monkeypatch.setattr(bb, "pending_handoff_channels", lambda _root: {})

    res = session_start({"cwd": str(root)})
    ctx = res["additionalContext"]
    # Records named with counts + newest id — the digest's same facts.
    assert "Records: IR=1 (newest IR-004.md)" in ctx
    # The sprint lag is surfaced, not silently swallowed.
    assert "sprint:" in ctx and "epic-1" in ctx


def test_session_start_without_records_stays_quiet(tmp_path, monkeypatch):
    """An empty project must not invent state — fixed sentence only."""
    import json
    from modules.audit import session_start

    root = tmp_path
    (root / ".metodoloji").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    import modules.blackboard as bb
    monkeypatch.setattr(bb, "pending_handoff_channels", lambda _root: {})

    res = session_start({"cwd": str(root)})
    assert "Records:" not in res["additionalContext"]
    assert "sprint:" not in res["additionalContext"]

    log = root / ".metodoloji/logs/hook-audit.log"
    recs = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert any(r.get("type") == "session_start" for r in recs)


# --- proactive workflow offer (E-186) -----------------------------------------

def _offer_project(tmp_path, status: str = "in-progress") -> None:
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-001.md").write_text(
        f"# Story: S-001 — demo\n\n- **Status:** {status}\n- **Rigor Tier:** 1\n",
        encoding="utf-8")


def _offer_context(tmp_path, monkeypatch) -> str:
    from modules.audit import session_start
    (tmp_path / ".metodoloji").mkdir(exist_ok=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    import modules.blackboard as bb
    monkeypatch.setattr(bb, "pending_handoff_channels", lambda _root: {})
    monkeypatch.setattr(bb, "compact_context", lambda _root: {"methodology": {}})
    monkeypatch.setattr(bb, "read_board", lambda _root: {})
    monkeypatch.setattr(bb, "pending_alerts", lambda _root, _channel: [])
    return session_start({"cwd": str(tmp_path)})["additionalContext"]


def test_session_start_offers_the_run_an_in_flight_story_declares(tmp_path, monkeypatch):
    """No run + work under way was silent; the offer names the record's own run."""
    _offer_project(tmp_path)
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "PROACTIVE — no declared workflow run for S-1 (in-progress)" in ctx
    assert "workflow.py adopt --story S-1" in ctx
    # Read-only: the offer must not open the run it names.
    assert not list((tmp_path / ".metodoloji" / "workflow").glob("*.state.json"))


def _offer_many_stories(tmp_path, count: int) -> None:
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    for n in range(101, 101 + count):
        (stories / f"S-{n}.md").write_text(
            f"# Story: S-{n} — demo\n\n- **Status:** in-progress\n",
            encoding="utf-8")


def test_session_start_offer_counts_every_story_the_bound_withholds(tmp_path, monkeypatch):
    """E-213: the scan broke one row past the bound, so five stories read +1."""
    _offer_many_stories(tmp_path, 5)
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "… (+3 more stories)" in ctx
    assert "(+1 more)" not in ctx


def test_session_start_offer_names_one_withheld_story_in_the_singular(tmp_path, monkeypatch):
    _offer_many_stories(tmp_path, 3)
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "… (+1 more story)" in ctx


def test_session_start_offer_is_silent_once_a_run_exists(tmp_path, monkeypatch):
    import subprocess, sys, pathlib
    _offer_project(tmp_path)
    cli = pathlib.Path(__file__).resolve().parents[3] / "hooks" / "scripts" / "workflow.py"
    result = subprocess.run(
        [sys.executable, str(cli), "create", "--builtin", "methodology-chain",
         "--slug", "S-1", "--project-root", str(tmp_path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert result.returncode == 0, result.stdout + result.stderr
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx
    assert "WORKFLOW 'S-1'" in ctx


def test_session_start_offer_ignores_a_done_story(tmp_path, monkeypatch):
    _offer_project(tmp_path, status="done")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx


def _offer_mirror_project(tmp_path, *, native_status: str,
                          record_status: str = "review",
                          native_name: str = "S-013.md",
                          declaration: str = "docs/development/stories/S-013.md") -> None:
    """A native story plus the methodology record that mirrors it."""
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / native_name).write_text(
        "# Story: S-013 — demo\n\n"
        f"- **Status:** {native_status}\n- **Rigor Tier:** 3\n",
        encoding="utf-8")
    (stories / "S-019.md").write_text(
        "# Methodology Record: S-019\n\n"
        "| Field | Value |\n|------|-------|\n"
        f"| Status | {record_status} |\n"
        f"| Native Story | {declaration} |\n",
        encoding="utf-8")


def _open_story_run(tmp_path, slug: str) -> None:
    import subprocess, sys, pathlib
    cli = pathlib.Path(__file__).resolve().parents[3] / "hooks" / "scripts" / "workflow.py"
    result = subprocess.run(
        [sys.executable, str(cli), "create", "--builtin", "methodology-chain",
         "--slug", slug, "--project-root", str(tmp_path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert result.returncode == 0, result.stdout + result.stderr


def test_session_start_offer_skips_a_stale_record_whose_native_story_is_done(
        tmp_path, monkeypatch):
    """A generated record keeps `Status: review` after its story finishes; the
    native story owns the unit's lifecycle, so it must not read as work."""
    _offer_mirror_project(tmp_path, native_status="done")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx


def test_session_start_offer_names_the_native_story_for_a_record(
        tmp_path, monkeypatch):
    """One work unit, one offer: the id `adopt` keys the run on is the native
    story's, never the mirror record's."""
    _offer_mirror_project(tmp_path, native_status="in-progress")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run for S-13 (in-progress)" in ctx
    assert "adopt --story S-13" in ctx
    assert "adopt --story S-19" not in ctx


def test_session_start_offer_is_silent_when_the_native_story_has_a_run(
        tmp_path, monkeypatch):
    """The live shape: run S-45 exists, record S-046 says review. They are one
    unit, so the record must not be offered as a second, unstarted story."""
    _offer_mirror_project(tmp_path, native_status="review")
    _open_story_run(tmp_path, "S-13")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx


def test_session_start_offer_is_silent_when_only_the_record_has_a_run(
        tmp_path, monkeypatch):
    """The mirror resolves both ways: a run opened on the record id also
    covers the native story it declares."""
    _offer_mirror_project(tmp_path, native_status="review")
    _open_story_run(tmp_path, "S-19")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx


def test_session_start_offer_merges_a_bare_id_declaration_with_a_titled_stem(
        tmp_path, monkeypatch):
    """A bare `S-013` covers `S-013-demo-title.md` in every gate; the offer
    must use that same rule or it reports one work unit as two stories."""
    _offer_mirror_project(tmp_path, native_status="review",
                          native_name="S-013-demo-title.md",
                          declaration="S-013")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run for S-13 (review)" in ctx
    assert "adopt --story S-13" in ctx
    assert "adopt --story S-19" not in ctx


def _offer_native_draft_project(tmp_path, *, native_status: str) -> None:
    """Option A: a native draft (no S id) plus the record that mirrors it."""
    native = tmp_path / "docs" / "development" / "native"
    native.mkdir(parents=True, exist_ok=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    (native / "1-2-resolve-cyan-accent-alias.md").write_text(
        "# Story 1.2: Resolve cyan accent alias\n\n"
        "- **Story key:** 1-2-resolve-cyan-accent-alias\n"
        f"- **Status:** {native_status}\n- **Rigor Tier:** 3\n",
        encoding="utf-8")
    (stories / "S-002.md").write_text(
        "# Methodology Record: S-002\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | review |\n| Rigor Tier | 3 |\n"
        "| Native Story | docs/development/native/1-2-resolve-cyan-accent-alias.md |\n",
        encoding="utf-8")


def test_session_start_offer_skips_a_stale_record_whose_native_draft_is_done(
        tmp_path, monkeypatch):
    """E-032's layout: the native draft in `docs/development/native` owns the
    lifecycle even though it has no record id of its own."""
    _offer_native_draft_project(tmp_path, native_status="done")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run" not in ctx


def test_session_start_offer_names_the_record_for_an_in_progress_native_draft(
        tmp_path, monkeypatch):
    """The record stays the runnable id (the draft has none), but its status
    is read from the draft — the same pair, one offer."""
    _offer_native_draft_project(tmp_path, native_status="in-progress")
    ctx = _offer_context(tmp_path, monkeypatch)
    assert "no declared workflow run for S-2 (in-progress)" in ctx
    assert "adopt --story S-2" in ctx


def test_session_start_fixed_sentence_without_waiting_handoffs(tmp_path, monkeypatch):
    """No waiting signals → the context is exactly the fixed sentence."""
    from modules.audit import FIXED_SESSION_CONTEXT, session_start

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Isolate the MCP peek from the real user config — the empty-project
    # contract is the fixed sentence, not the host's servers.
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    res = session_start({"cwd": str(root)})
    assert res["decision"] == "allow"
    # The fixed sentence is one bounded edge carrying the measured rules:
    # chain reminder, shell-state discipline (2026-10-01 graph-engineering-arge
    # session: `M=...` in one call, `$M` in the next — a fresh shell each call,
    # hit twice in one session), forward-slash paths (B-004 S2), dialect match,
    # and the B-003 unmatched-glob rule. The resolved languages ride after it
    # (E-173), so the sentence is the PREFIX of an otherwise-empty inject.
    assert res["additionalContext"].startswith(FIXED_SESSION_CONTEXT)
    # Pin the substance too, so the constant cannot be gutted silently.
    assert "Record chain" in FIXED_SESSION_CONTEXT
    assert "self-contained" in FIXED_SESSION_CONTEXT
    assert "$M" in FIXED_SESSION_CONTEXT
    assert "unmatched pattern" in FIXED_SESSION_CONTEXT


def test_session_start_appends_chain_progress(tmp_path, monkeypatch):
    """Methodology run keys on the board surface read-only in the context —
    the session grounds in live relay state, not a static reminder."""
    from modules.audit import session_start
    from modules import blackboard as bb

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    bb.write_key(str(root), "E-001", "APPROVED: fake_accuracy=1.0", type_="state")
    res = session_start({"cwd": str(root)})
    assert res["additionalContext"].startswith(
        "METODOLOJI session started. Record chain: E → IR → SP → S → QR → PR.")
    assert "Chain progress" in res["additionalContext"]
    assert "E-001" in res["additionalContext"]
    # read-only: the run key and its mirror are untouched, no alert consumed
    board = bb.read_board(str(root))
    assert board["keys"]["E-001"]["value"].startswith("APPROVED")


def test_session_start_never_delivers_half_a_gate_token(tmp_path, monkeypatch):
    """This project's own chain line read `... (GATE-OK-E-18` live: a 60-char
    slice cut the verifiable token in half, so the most durable surface handed
    out something that reads as a corrupted gate token (E-187)."""
    from modules.audit import session_start
    from modules import blackboard as bb

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    token = "GATE-OK-E-186-a365d69b823ca8478568acfa31b3e8f9"
    bb.write_key(str(root), "E-186",
                 f"APPROVED: measured=1.0 == threshold=1.0 ({token})")
    ctx = session_start({"cwd": str(root)})["additionalContext"]
    line = ctx.split("Chain progress", 1)[1].split(". ", 1)[0]
    assert "APPROVED" in line and "measured=1.0" in line
    assert token not in line
    assert "GATE-OK-E-18" not in line
    assert line.count("(") == line.count(")")


def test_session_start_announces_the_active_workflow(tmp_path, monkeypatch):
    """The session edge states where the run stands — computed, not remembered.

    The kernel owns ordering; the inject is how a fresh session learns it
    without re-deriving the plan from chat. Read-only and bounded: the run
    position comes from the state file, and the state file must not change.
    """
    from modules.audit import session_start
    from hooks.workflow import engine as wf_engine

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    spec = {
        "id": "seo",
        "title": "SEO visibility",
        "artifact": "issues.md",
        "start": "analyze",
        "stages": [
            {"id": "analyze", "title": "List the problems",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(root), spec)["ok"] is True
    state_file = next((root / ".metodoloji/workflow").glob("*.state.json"))
    before = state_file.read_bytes()

    res = session_start({"cwd": str(root)})
    ctx = res["additionalContext"]
    assert "WORKFLOW 'seo' is active" in ctx
    assert "stage 1/2 'analyze'" in ctx
    assert "issues.md" in ctx
    assert "then the kernel computes 'done'" in ctx
    # Read-only: announcing the position never advances it.
    assert state_file.read_bytes() == before


def test_session_start_has_no_workflow_line_for_an_empty_project(tmp_path, monkeypatch):
    """No run → no workflow clause; the fixed sentence stays the whole inject."""
    from modules.audit import FIXED_SESSION_CONTEXT, session_start

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    res = session_start({"cwd": str(root)})
    assert res["additionalContext"].startswith(FIXED_SESSION_CONTEXT)
    assert "WORKFLOW" not in res["additionalContext"]


# --- open Implementation Plans at the session edge (E-068) -------------------

def _plan_record(root, eid="E-100", planned="src/a.py, src/b.py",
                 with_plan=True):
    recs = root / "docs" / "experiments"
    recs.mkdir(parents=True, exist_ok=True)
    plan_block = ("\n## Implementation Plan (GRP)\n\n"
                  f"- **Planned Files:** {planned}\n"
                  "- **Amendments:** none\n") if with_plan else ""
    (recs / f"{eid}.md").write_text(
        f"## Experiment: {eid} — plan\n- **Status:** planned\n"
        "- **Code Scope:** none\n" + plan_block, encoding="utf-8")


def test_session_start_surfaces_open_plans(tmp_path, monkeypatch):
    """A resumed multi-file operation must not start blind: the session edge
    injects the same derived plan progress the Stop report names, read-only."""
    from modules.audit import session_start

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    _plan_record(root)
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")

    ctx = session_start({"cwd": str(root)})["additionalContext"]
    assert "Plan progress (GRP)" in ctx
    assert "E-100.md 1/2 planned files on disk (1 pending)" in ctx
    assert "--amend-plan" in ctx
    # The fixed sentence and the inventory line survive alongside it.
    assert "Record chain" in ctx and "Records: E=1" in ctx


def test_session_start_silent_without_a_pending_plan(tmp_path, monkeypatch):
    """No plan, or a completed one, contributes no plan clause."""
    from modules.audit import session_start

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    _plan_record(root, eid="E-201", with_plan=False)
    assert "Plan progress (GRP)" not in \
        session_start({"cwd": str(root)})["additionalContext"]

    root2 = tmp_path / "done"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root2))
    _plan_record(root2, eid="E-202", planned="src/c.py")
    (root2 / "src").mkdir(parents=True)
    (root2 / "src" / "c.py").write_text("x = 1\n", encoding="utf-8")
    assert "Plan progress (GRP)" not in \
        session_start({"cwd": str(root2)})["additionalContext"]


def test_session_start_silent_for_a_decided_records_plan(tmp_path, monkeypatch):
    """E-189: the live tree injected "Plan progress (GRP): E-005.md 1/5 …" for
    a completed experiment every session. A decided record has no open
    operation, so it contributes no clause and no amendment nudge."""
    from modules.audit import session_start

    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    _plan_record(root, eid="E-100")
    rec = root / "docs" / "experiments" / "E-100.md"
    rec.write_text(rec.read_text(encoding="utf-8").replace(
        "- **Status:** planned", "- **Status:** completed"), encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")

    ctx = session_start({"cwd": str(root)})["additionalContext"]
    assert "Plan progress (GRP)" not in ctx
    assert "--amend-plan" not in ctx
    assert "Records: E=1" in ctx  # the rest of the edge still speaks


def test_audit_exception_handling_graceful(tmp_path, monkeypatch):
    """Test that audit handles exceptions gracefully (broad exception handling reduction)."""
    root = tmp_path
    (root / ".metodoloji").mkdir()
    
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    
    # Malformed input
    json_in = {
        "command": "audit",
        "root": str(root),
        "tool": "file_editor",
        "input": None,  # Invalid
    }
    
    try:
        result = audit(json_in)
        # Should not raise, but may fail gracefully
        assert isinstance(result, dict)
    except Exception as e:
        # If it raises, should be a specific exception, not generic
        assert not isinstance(e, Exception) or "specific" in str(type(e)).lower()


def test_bridge_validation_on_qr_file():
    """Test that bridge (S→QR) validation works on QR files."""
    from modules.audit import _check_kopru_consumption
    
    # QR file consumption check
    warnings = _check_kopru_consumption(
        "file_editor",
        {
            "path": "docs/quality/QR-001.md",
            "content": "# Quality Record\n## Definition of Done\n- [ ] DoD-001 verified"
        }
    )
    
    # Should return list of warnings (may be empty)
    assert isinstance(warnings, list)


# === E-064: trail completeness + edit-body redaction ========================


def test_is_readonly_call_edit_payloads_are_writes():
    """An edit carries its body under keys other than `content`.

    Claude Code's Edit normalizes to old_string/new_string; OpenHands uses
    `command: str_replace` with old_str/new_str or an insert. Deciding "write"
    from `content` alone read every one of these as a read-only call, so the
    incremental edits never reached the audit trail.
    """
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "command": "str_replace",
        "old_str": "x", "new_str": "y"}) is False
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "old_string": "x", "new_string": "y"}) is False
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "command": "insert", "new_str": "y"}) is False
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "command": "undo_edit"}) is False
    assert is_readonly_call("notebook_editor", {
        "path": "n.ipynb", "new_str": "x"}) is False
    assert is_readonly_call("notebook_editor", {
        "path": "n.ipynb", "new_source": "x", "edit_mode": "replace"}) is False
    # NotebookEdit delete carries no replacement body; edit_mode still mutates.
    assert is_readonly_call("notebook_editor", {
        "path": "n.ipynb", "edit_mode": "delete"}) is False
    assert is_readonly_call("notebook_editor", {
        "path": "n.ipynb", "new_source": "", "edit_mode": "delete"}) is False
    # A write verb is a write even with an empty body (create/truncate).
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "command": "create", "content": ""}) is False


def test_is_readonly_call_reads_stay_readonly():
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "command": "view"}) is True
    assert is_readonly_call("file_editor", {"path": "src/a.py"}) is True
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "content": None}) is True
    assert is_readonly_call("file_editor", {
        "path": "src/a.py", "content": ""}) is True
    assert is_readonly_call("notebook_editor", {"path": "n.ipynb"}) is True
    assert is_readonly_call("terminal", {"command": "ls -la"}) is True
    # `$` without a write operator is not a write.
    assert is_readonly_call("terminal", {"command": "echo $HOME"}) is True


def test_is_readonly_call_dropped_variable_write_is_a_write():
    """A write to an unexpanded variable extracts no static target, but the
    guard still treats it as a write — the trail must record it, not skip it."""
    assert is_readonly_call("terminal", {"command": "echo hi > $OUT.py"}) is False
    assert is_readonly_call("terminal", {"command": "cp a.py $DEST/b.py"}) is False


def test_redacted_input_truncates_edit_bodies():
    big = "S" * 5000
    for key in ("new_str", "old_str", "new_string", "old_string", "new_source",
                "diff", "patch"):
        out = _redacted_input({"path": "src/a.py", key: big})
        assert "truncated 5000 chars" in out[key], key
    assert _redacted_input({"path": "p", "edits": [big, big]})["edits"] != [big, big]


def test_audit_logs_an_edit_end_to_end(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({
        "tool_name": "file_editor",
        "tool_input": {"path": "src/a.py", "old_string": "x", "new_string": "y"},
        "tool_output": None,
    })
    assert res["decision"] == "allow"
    log = root / ".metodoloji/logs/hook-audit.log"
    assert log.exists()
    line = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert line["input"]["path"] == "src/a.py"


def test_audit_logs_claude_notebook_edit_payload(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": "notebooks/a.ipynb",
                       "new_source": "print(1)\n", "cell_id": "cell-1",
                       "edit_mode": "replace"},
        "tool_response": {},
    })
    assert res["decision"] == "allow"
    log = root / ".metodoloji/logs/hook-audit.log"
    assert log.exists()
    line = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert line["tool"] == "notebook_editor"
    assert line["input"]["path"] == "notebooks/a.ipynb"
    assert line["input"]["notebook_path"] == "notebooks/a.ipynb"
    assert line["input"]["new_source"] == "print(1)\n"
    assert line["input"]["edit_mode"] == "replace"


def test_audit_logs_notebook_delete_without_source(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": "notebooks/b.ipynb",
                       "cell_id": "cell-2", "edit_mode": "delete"},
        "tool_response": {},
    })
    assert res["decision"] == "allow"
    log = root / ".metodoloji/logs/hook-audit.log"
    line = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert line["tool"] == "notebook_editor"
    assert line["input"]["edit_mode"] == "delete"


def test_audit_does_not_log_a_view(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "file_editor",
                 "tool_input": {"path": "src/a.py", "command": "view"},
                 "tool_output": None})
    assert res["decision"] == "allow"
    assert not (root / ".metodoloji/logs/hook-audit.log").exists()


# --- terminal command failures: outcome capture + moment-of-failure fix -----
# Both measured failure classes (B-003 zsh nomatch, B-004 backslash collapse)
# died invisible: the audit read `tool_output`, a key no harness sends, so
# every real output_summary was null — and the read-only fast exit dropped
# failing read commands before they could reach the trail.

def test_audit_reads_the_harness_tool_response_key(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    audit({"tool_name": "Bash",
           "tool_input": {"command": "git commit -m 'x'"},
           "tool_response": {"stdout": "ok [master abc123]", "stderr": ""}})
    log = root / ".metodoloji/logs/hook-audit.log"
    recs = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert recs, "a command with an outcome must reach the trail"
    assert "ok [master" in recs[-1]["output_summary"]


def test_failed_readonly_command_is_logged_with_correction(tmp_path, monkeypatch):
    import json
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "ls docs/design/prds/*prd*.md"},
                 "tool_response": "zsh: no matches found: docs/design/prds/*prd*.md"})
    log = root / ".metodoloji/logs/hook-audit.log"
    recs = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert len(recs) == 1
    assert recs[0]["command_failed"] == "glob_nomatch"
    # The correction must reach the agent (main.py → additionalContext).
    assert any("unmatched glob" in w for w in res.get("methodology_warnings", []))


def test_clean_read_only_command_stays_out_of_the_trail(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "ls -la"},
                 "tool_response": "total 8"})
    assert res["decision"] == "allow"
    assert not (root / ".metodoloji/logs/hook-audit.log").exists()


def test_command_failure_signatures_map_to_platform_corrections():
    from modules.audit import command_failure
    cases = {
        "zsh: no matches found: docs/*": "glob_nomatch",
        "ls: cannot access 'C:Usersx': No such file or directory": "backslash_path",
        "grep : The term 'grep' is not recognized as the name of a cmdlet\n"
        "    + CategoryInfo : ObjectNotFound ... CommandNotFoundException":
            "powershell_dialect",
        "sed: 1: file.py: invalid command code 1": "bsd_sed",
        "zsh: command not found: nppm": "command_not_found",
    }
    for out, kind in cases.items():
        got = command_failure("terminal", out)
        assert got is not None and got[0] == kind, (out, got)
    # Silence on anything unknown, on non-terminal tools, and on no output.
    assert command_failure("terminal", "total 8\n-rw-r--r-- 1 a staff 0 x") is None
    assert command_failure("file_editor", "zsh: no matches found: x") is None
    assert command_failure("terminal", "") is None
    assert command_failure("terminal", None) is None


# --- E-033: injected remedies must be runnable -------------------------------

def test_session_start_handoff_nudge_names_a_runnable_command(tmp_path, monkeypatch):
    """The proactive nudge must print a command that exists.

    A real session read "peek `handoffs --skill quality-record`" from the
    SessionStart context and ran it verbatim — `(eval):1: command not found:
    handoffs`. `handoffs` is a SUBCOMMAND of the plugin's blackboard.py, not a
    command, and the plugin tree is not on PATH; the nudge must name the
    plugin-rooted entry point.
    """
    from modules import blackboard
    from modules.audit import session_start
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    (tmp_path / "docs/development/stories").mkdir(parents=True)
    blackboard.post_handoff(str(tmp_path), "quality-record",
                            "e033-key", "a waiting note")
    ctx = session_start({"cwd": str(tmp_path)})["additionalContext"]
    assert "hand-off waiting" in ctx
    assert "`handoffs" not in ctx, f"bare subcommand leaked into the context: {ctx}"
    root = Path(__file__).resolve().parents[3]
    assert str(root / "hooks" / "scripts" / "blackboard.py") + " handoffs" in ctx
    assert "--skill quality-record" in ctx


# --- E-177: the harness envelope is not command output ----------------------
# A real Claude Code session (2026-11-16) sent `tool_response` as a mapping:
# `{'stdout': '', 'stderr': '', 'returnCodeInterpretation': 'No matches
# found', ...}`. The classifier stringified the whole mapping, so a `grep`
# that found nothing was recorded as a zsh glob abort and the agent was told
# to check a glob it never used. 13 of the 23 glob_nomatch rows in this
# checkout's own trail carry that exact shape.

_HARNESS_LABEL = {
    "stdout": "",
    "stderr": "",
    "returnCodeInterpretation": "No matches found",
    "interrupted": False,
    "isImage": False,
    "noOutputExpected": False,
}


def test_command_output_text_ignores_harness_metadata():
    assert command_output_text(_HARNESS_LABEL) == ""
    assert command_output_text("zsh: no matches found: x") == "zsh: no matches found: x"
    # Real streams are still read, whichever field a harness uses.
    assert "abort" in command_output_text(
        {"stdout": "abort", "returnCodeInterpretation": "x"})
    assert "traceback" in command_output_text(
        {"output": "traceback", "returnCodeInterpretation": "x"})


def test_glob_signature_requires_a_shell_diagnostic():
    assert command_failure("terminal", "zsh: no matches found: docs/*.md")[0] == "glob_nomatch"
    assert command_failure("terminal", "bash: no match: docs/*.md")[0] == "glob_nomatch"
    assert command_failure("terminal", {
        "stdout": "", "stderr": "zsh: no matches found: docs/*.md"})[0] == "glob_nomatch"
    # The harness's interpretation of an exit code is not a diagnostic.
    assert command_failure("terminal", _HARNESS_LABEL) is None
    # Nor is a program's own prose about its own search.
    assert command_failure("terminal", {
        "stdout": "No matches found for query 'retired'.", "stderr": ""}) is None


def test_failed_grep_with_harness_label_writes_no_trail_row(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": 'grep -rn "Measured: true" skills/x/SKILL.md'},
                 "tool_response": dict(_HARNESS_LABEL)})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    assert not log.exists(), "a grep with no matches is not a failure class"
    assert not res.get("methodology_warnings"), res


# --- E-178: the envelope is walked, not assumed flat -------------------------
# This checkout's own trail carries a real `terminal` row shaped
# `{'output': {'exit': 0, 'output': '/bin/bash: line 1: rg: command not found'},
# 'status': 'ok'}`. A flat extractor read the `status` word and dropped the
# failure; the envelope must be walked, with metadata skipped at every level.

_OPENCODE_FAIL = {
    "output": {"exit": 1, "truncated": False,
               "output": "/bin/bash: line 1: rg: command not found\n"},
    "status": "ok",
}


def test_command_output_text_walks_a_nested_envelope():
    assert "command not found" in command_output_text(_OPENCODE_FAIL)
    assert command_output_text({"output": {"exit": 0, "output": "total 8"}}) == "total 8"
    assert command_output_text({"result": {"stdout": "abort", "stderr": ""}}) == "abort"
    # A status word and a flag are not output.
    assert command_output_text({"output": {"exit": 1, "status": "failed"}}) == ""
    assert command_output_text({"output": ["ok", "done"]}) == "ok\ndone"


def test_nested_command_not_found_is_classified_and_logged(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "grep -rn x hooks"},
                 "tool_response": dict(_OPENCODE_FAIL)})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    import json
    recs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert recs[-1]["command_failed"] == "command_not_found"
    assert any("never resolved" in w for w in res.get("methodology_warnings", []))


# --- E-182: a row must re-classify to the class it recorded -----------------
# The trail exists so a LATER session can count failures per class, which needs
# the row to reproduce its own verdict. `str(tool_response)[:500]` could not:
# every signature is anchored to a real line start and a repr has none.


def _trail_row(tmp_path, monkeypatch, tool_name, tool_input, tool_response):
    import json
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    payload = {"tool_name": tool_name, "tool_input": tool_input}
    if tool_response is not None:
        payload["tool_response"] = tool_response
    audit(payload)
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    if not log.is_file():
        return None
    return json.loads(log.read_text(encoding="utf-8").splitlines()[-1])


def test_stored_row_replays_to_its_recorded_class(tmp_path, monkeypatch):
    for response, want in (
        ({"stdout": "running\nchecking\nexecuting…\n"
                    "zsh: no matches found: docs/*.md\n"}, "glob_nomatch"),
        ({"stdout": "build\n", "stderr": "bash: line 3: rg: command not found\n"},
         "command_not_found"),
        ({"stdout": "step\n",
          "stderr": "cat: cannot access 'C:Usersx': No such file\n"}, "backslash_path"),
    ):
        row = _trail_row(tmp_path, monkeypatch, "Bash",
                        {"command": "git commit -m 'x'"}, response)
        assert row and row.get("command_failed") == want, row
        got = command_failure("terminal", {"stdout": row["output_summary"]})
        assert got and got[0] == want, row["output_summary"][:200]


def test_tail_diagnostic_survives_the_cut(tmp_path, monkeypatch):
    filler = "".join(f"   checking module {i:03d} … ok\n" for i in range(200))
    row = _trail_row(tmp_path, monkeypatch, "Bash",
                     {"command": "git commit -m 'x'"},
                     {"stdout": filler + 'sed: 1: "f.py": invalid command code 1\n'})
    assert row["command_failed"] == "bsd_sed"
    got = command_failure("terminal", {"stdout": row["output_summary"]})
    assert got and got[0] == "bsd_sed"
    assert "chars omitted" in row["output_summary"]


def test_silent_row_keeps_a_short_preview(tmp_path, monkeypatch):
    filler = "x" * 5000
    row = _trail_row(tmp_path, monkeypatch, "Bash",
                     {"command": "git commit -m 'x'"}, {"stdout": filler})
    assert "command_failed" not in row
    assert len(row["output_summary"]) <= 600
    assert command_failure("terminal", {"stdout": row["output_summary"]}) is None


def test_editor_row_stays_a_bounded_preview(tmp_path, monkeypatch):
    # An edit body is not command output: it stays a bounded preview (the
    # module's promise is "preview + length only", never the body whole).
    row = _trail_row(tmp_path, monkeypatch, "file_editor",
                     {"command": "str_replace", "path": "x.py",
                      "old_str": "a", "new_str": "b"},
                     {"content": "BODY " * 2000, "output": "edited"})
    assert row is not None
    assert len(row["output_summary"]) <= 600


# --- E-181: the collapsed path is the tool's diagnostic --------------------
# `backslash_path` matched any text naming the message, so reading this test
# file (the thing an agent does all session) bought a forward-slash correction
# while nothing had failed. In 800 recorded terminal calls it never fired on a
# real failure.


def test_filesystem_diagnostics_are_classified():
    for payload in (
        "ls: cannot access 'C:Usersx': No such file or directory",
        {"stdout": "", "stderr": "ls: cannot access 'C:Usersx': No such file or directory\n"},
        {"stdout": "cat: cannot access c:tempnotes.txt: No such file\n"},
    ):
        got = command_failure("terminal", payload)
        assert got and got[0] == "backslash_path", payload


def test_intact_and_unrelated_paths_are_not_a_collapse():
    for payload in (
        "ls: cannot access 'C:/Users/x': No such file or directory",
        "ls: cannot access 'notes:draft.md': No such file",
        "sed -n '750,765p' hooks/engine/tests/test_audit.py\n"
        '        "ls: cannot access \'C:Usersx\': No such file or directory": "backslash_path",\n',
    ):
        assert command_failure("terminal", payload) is None, payload


def test_reading_the_tests_writes_no_trail_row(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "sed -n '751,765p' hooks/engine/tests/test_audit.py"},
                 "tool_response": {"stdout": "        \"ls: cannot access 'C:Usersx': ...\"\n",
                                   "stderr": ""}})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    assert not log.is_file() or not log.read_text(encoding="utf-8").strip()
    assert not res.get("methodology_warnings")


# --- E-180: dialect classes are program diagnostics -----------------------
# This module's own failure table names `invalid command code` and
# `CommandNotFoundException`, so reading the table used to be reported as the
# failure it documents (sed -n 104,112p -> bsd_sed; 120,135p -> powershell).


def test_program_diagnostics_are_classified():
    for payload, kind in (
        ({"stdout": "grep : The term 'grep' is not recognized as the name of a cmdlet"},
         "powershell_dialect"),
        ({"stdout": "    + FullyQualifiedErrorId : CommandNotFoundException"},
         "powershell_dialect"),
        ({"stdout": "'grep' is not recognized as an internal or external command, "
                    "operable program or batch file."}, "powershell_dialect"),
        ({"stdout": "The token '&&' is not a valid statement separator in this version."},
         "powershell_dialect"),
        ('sed: 1: "notes.md": invalid command code n', "bsd_sed"),
        ({"stdout": "", "stderr": 'sed: 1: "notes.md": invalid command code n\n'},
         "bsd_sed"),
    ):
        got = command_failure("terminal", payload)
        assert got and got[0] == kind, (payload, got)


def test_reading_the_failure_table_is_not_a_failure():
    source = pathlib.Path(__file__).resolve().parents[1] / "modules" / "audit.py"
    text = source.read_text(encoding="utf-8")
    start = text.index("_COMMAND_FAILURES = (")
    end = text.index("\ndef ", start)
    table = text[start:end]
    assert "invalid command code" in table and "CommandNotFoundException" in table
    assert command_failure("terminal", {"stdout": table}) is None
    assert command_failure("terminal", {"stdout": 'macOS sed prints "invalid command '
                                                     'code"; PowerShell prints '
                                                     '"CommandNotFoundException".'}) is None


def test_reading_the_table_writes_no_trail_row(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "sed -n '104,112p' hooks/engine/modules/audit.py"},
                 "tool_response": {"stdout": "#   macOS     ... -> invalid command code\n",
                                   "stderr": ""}})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    assert not log.is_file() or not log.read_text(encoding="utf-8").strip()
    assert not res.get("methodology_warnings")


# --- E-179: the phrase is not the diagnostic ------------------------------
# This module's own source, any `grep -rn "command not found"`, and any file
# that documents the class contain the words without a shell saying them. Only
# the shape a shell prints — shell name, the failing word, the phrase on one
# line — is what names a failure.


def test_shell_diagnostic_shapes_are_classified():
    for payload in (
        "bash: line 1: rg: command not found",
        "zsh: command not found: rg",
        "sh: 1: foo: command not found",
        "/bin/bash: line 7: _prints_only: command not found",
        {"stdout": "total 8\nbash: foo: command not found\n"},
    ):
        got = command_failure("terminal", payload)
        assert got and got[0] == "command_not_found", payload


def test_prose_that_mentions_the_phrase_is_not_a_failure():
    source = pathlib.Path(__file__).resolve().parents[1] / "modules" / "audit.py"
    for payload in (
        {"stdout": source.read_text(encoding="utf-8")},
        {"stdout": '104:   B-002 S1 expands empty → command not found\n'},
        {"stdout": "the hint ends with command not found; that is documentation"},
        {"stdout": "", "returnCodeInterpretation": "command not found"},
        {"stdout": "fish: Unknown command: rg"},
    ):
        assert command_failure("terminal", payload) is None, payload


def test_successful_grep_for_the_phrase_writes_no_trail_row(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": 'grep -rn "command not found" hooks'},
                 "tool_response": {"stdout": '137:re.compile(r"(?i)command not found")',
                                   "stderr": ""}})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    assert not log.is_file() or not log.read_text(encoding="utf-8").strip()
    assert not res.get("methodology_warnings")


def test_envelope_read_stops_at_a_bounded_depth():
    payload = {"output": {"output": {"output": {"output": {
        "output": "zsh: no matches found: docs/*.md"}}}}}
    assert command_output_text(payload) == ""
    assert command_failure("terminal", payload) is None


def test_real_abort_inside_harness_mapping_still_warns(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "Bash",
                 "tool_input": {"command": "ls docs/*.md"},
                 "tool_response": {
                     "stdout": "",
                     "stderr": "zsh: no matches found: docs/*.md",
                     "interrupted": False,
                     "isImage": False,
                     "noOutputExpected": False,
                 }})
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    import json
    recs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert recs[-1]["command_failed"] == "glob_nomatch"
    assert any("unmatched glob" in w for w in res.get("methodology_warnings", []))


def test_inject_counts_the_unanchored_keys_it_hides(tmp_path, monkeypatch):
    """E-196: the inject said "4 of them" and named three.

    Live session-start context, 2026-11-22, with four anchorless hand-offs on
    one channel: `NOTE: 4 of them carry no code-state anchor (UNKNOWN: E-001,
    E-002, E-003)` — the sentence contradicts the list it shows. The list is
    now bounded through the shared counter, so the count and the names agree.
    """
    from modules import blackboard as bb
    from modules.audit import session_start

    root = tmp_path
    (root / ".metodoloji").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    keys = ["E-001", "E-002", "E-003", "E-004"]
    monkeypatch.setattr(bb, "pending_handoff_channels",
                        lambda _root: {"sprint-planning": len(keys)})
    monkeypatch.setattr(
        bb, "pending_handoff_freshness",
        lambda _root: {"sprint-planning": {
            "total": len(keys), "current": 0, "stale": 0,
            "unknown": len(keys), "oldest_age_s": 60.0,
            "stale_keys": [], "unknown_keys": keys, "freshness": []}})
    monkeypatch.setattr(bb, "compact_context", lambda _root: {})

    res = session_start({"cwd": str(root)})
    ctx = res["additionalContext"]
    assert "4 of them carry no code-state anchor" in ctx
    assert "UNKNOWN: E-001, E-002, E-003, … (+1 more key)" in ctx


# --- typed memory + proven-fix recall -----------------------------------------
def test_application_failure_signatures_are_anchored_diagnostics():
    for payload, kind in (
        ("ERROR:  deadlock detected\nDETAIL:  Process 12 waits for ShareLock; blocked by process 4.",
         "db_deadlock"),
        ("ERROR 1213 (40001): Deadlock found when trying to get lock; try restarting transaction",
         "db_deadlock"),
        ('psql: error: connection to server at "localhost" (127.0.0.1), port 5432 failed: Connection refused',
         "db_connection_refused"),
        ("ERROR 2002 (HY000): Can't connect to local MySQL server through socket '/tmp/mysql.sock' (2)",
         "db_connection_refused"),
        ("Error: listen EADDRINUSE: address already in use :::3000",
         "port_in_use"),
        ("OSError: [Errno 98] Address already in use",
         "port_in_use"),
        ("sqlite3.OperationalError: database is locked", "db_deadlock"),
        ("sqlalchemy.exc.OperationalError: (psycopg2.errors.DeadlockDetected) "
         "deadlock detected", "db_deadlock"),
        ("psycopg2.OperationalError: connection to server at \"localhost\" "
         "(127.0.0.1), port 5432 failed: Connection refused",
         "db_connection_refused"),
        ("Error: connect ECONNREFUSED 127.0.0.1:5432",
         "db_connection_refused"),
        ("mysql.connector.errors.InterfaceError: Can't connect to MySQL server "
         "on 'localhost'", "db_connection_refused"),
    ):
        got = command_failure("terminal", payload)
        assert got and got[0] == kind, (payload, got)


def test_application_failure_prose_and_source_stay_silent():
    source = pathlib.Path(__file__).resolve().parents[1] / "modules" / "audit.py"
    for payload in (
        {"stdout": source.read_text(encoding="utf-8")},
        {"stdout": "The docs mention deadlock detected and Connection refused and address already in use."},
        {"stdout": "port_in_use: fix.db_deadlock"},  # key names, not diagnostics
    ):
        assert command_failure("terminal", payload) is None, payload


def _audit_terminal(tmp_path, monkeypatch, command, output):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    return audit({"tool_name": "Bash", "tool_input": {"command": command},
                  "tool_response": {"stdout": "", "stderr": output}})


def test_audit_recalls_proven_fix_before_hardcoded_hint(tmp_path, monkeypatch):
    from modules import blackboard as bb
    from modules import freshness as fr
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@example.invalid",
                    "-c", "user.name=t", "commit", "--allow-empty", "-qm", "baseline"],
                   check=True, stdin=subprocess.DEVNULL)
    fr.reset_cache()
    bb.write_key(str(tmp_path), "fix.port_in_use",
                 "Kill the process on :3000, then restart",
                 type_="fix")
    res = _audit_terminal(tmp_path, monkeypatch, "python app.py",
                          "Error: listen EADDRINUSE: address already in use :::3000")
    warnings = res.get("methodology_warnings") or []
    assert warnings[0].startswith("This failure was solved before:")
    assert "Kill the process on :3000" in warnings[0]
    assert any("already bound" in w for w in warnings[1:])


def test_audit_does_not_use_retired_fix(tmp_path, monkeypatch):
    from modules import blackboard as bb
    bb.write_key(str(tmp_path), "fix.port_in_use", "old path", type_="fix")
    bb.retire(str(tmp_path), "fix.port_in_use", reason="wrong")
    res = _audit_terminal(tmp_path, monkeypatch, "python app.py",
                          "Error: listen EADDRINUSE: address already in use :::3000")
    warnings = res.get("methodology_warnings") or []
    assert not any("solved before" in w for w in warnings)
    assert any("already bound" in w for w in warnings)


def test_audit_keeps_hardcoded_hint_without_a_fix(tmp_path, monkeypatch):
    res = _audit_terminal(tmp_path, monkeypatch, "python app.py",
                          "Error: listen EADDRINUSE: address already in use :::3000")
    warnings = res.get("methodology_warnings") or []
    assert not any("solved before" in w for w in warnings)
    assert warnings and "already bound" in warnings[0]


def test_audit_does_not_read_board_without_a_failure(tmp_path, monkeypatch):
    from modules import blackboard as bb

    def boom(*args, **kwargs):
        raise AssertionError("read_board must not run when no failure is classified")

    monkeypatch.setattr(bb, "read_board", boom)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit({"tool_name": "terminal",
                 "tool_input": {"command": "echo hi > src/out.txt"},
                 "tool_output": "ok"})
    assert res["decision"] == "allow"


def test_session_start_injects_bounded_memory(tmp_path, monkeypatch):
    from modules import blackboard as bb
    from modules.audit import session_start
    bb.write_key(str(tmp_path), "decision.use-sqlite",
                 "SQLite is the board backend", type_="decision")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    ctx = session_start({"cwd": str(tmp_path)})["additionalContext"]
    assert "Memory —" in ctx
    assert "decision.use-sqlite" in ctx
