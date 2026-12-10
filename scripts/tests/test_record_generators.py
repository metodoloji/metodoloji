"""Contract tests for the record generators' story parsing.

`scripts/create-methodology-record.py` (bridge #1: the S record) and
`scripts/create-qr-record.py` (bridge #3: the QR record) both parse the same
story fields: AC metadata, Technical Tasks, Definition of Done. The engine
parses those fields too, and its DoD scanner is the single source of truth
shared by guard and audit (`hooks/engine/modules/utils.py:scan_dod_items`).

The generators had drifted from it: they recognised only the checkbox bullet
(`- [ ] DoD-001: …`), while the shipped story template writes the token form
(`- [DoD-001] …`). A story written from that template therefore produced an S
record AND a QR record with ZERO DoD items — the record that is supposed to
carry the evidence silently dropped the items it evidences, and "0 DoD items"
then read as a clean result. That is the same defect class as the removed eval
suite and the Stop claim: a tool disagreeing with the shipped behaviour it
describes.

These tests pin both generators to the engine's own scanner — on synthetic
fragments, on the shipped template, and on the shipped story.
"""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

from hooks.engine.modules.utils import (  # noqa: E402
    extract_story_key_from_content,
    scan_dod_items,
)


def _load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S_GEN = _load_module("create_methodology_record", "create-methodology-record.py")
QR_GEN = _load_module("create_qr_record", "create-qr-record.py")
SYNC = _load_module("sync_story_qr_test", "sync-story-qr.py")

TEMPLATE = PLUGIN / "docs" / "development" / "stories" / "_template_S.md"

# The reference story ships as a test fixture: the plugin repo no longer ships
# a native story tree (the record set was pruned 2026-10-06), so the same
# implemented example lives here and the generators keep a real story to
# round-trip.
FIXTURE_STORY = Path(__file__).resolve().parent / "fixtures" / "example-1-1-bench-in-ci.md"


def _shipped_story() -> Path:
    # Option A dual-read: canonical docs/development/native/ first, legacy
    # fallback, then the fixture. The canonical copy carries the `_` prefix: it
    # is the plugin's reference example, so the story scanner skips it (an
    # example is not a story that can reach `done` without a record chain).
    canonical = (PLUGIN / "docs" / "development" / "native"
                 / "_example-1-1-bench-in-ci.md")
    if canonical.is_file():
        return canonical
    legacy = PLUGIN / "metodoloji-output" / "implementation-artifacts" / "1-1-bench-in-ci.md"
    if legacy.is_file():
        return legacy
    return FIXTURE_STORY


SHIPPED_STORY = _shipped_story()


def _unstarted_story() -> str:
    """The shipped story reset to its pre-implementation state.

    The shipped file is LIVING: S-001 has moved ready-for-dev → review, its
    DoD boxes record the implementation, and its Dev Agent Record is filled.
    The generator contracts below are about the UNSTARTED shape (a fresh
    record must report pending work, never failure) — so those tests read
    this controlled reset, not the live file. Built by replaying the exact
    edits implementation made; kept aligned with the template.
    """
    text = SHIPPED_STORY.read_text(encoding="utf-8")
    # reset the status the implementation advanced (status-agnostic: the story
    # keeps moving ready-for-dev → review → done as the chain progresses)
    text = re.sub(r"^Status: .*$", "Status: ready-for-dev", text, count=1,
                  flags=re.M)
    # reset every checkbox the implementation checked (tasks AND DoD)
    text = text.replace("- [x] ", "- [ ] ")
    # drop the Dev Agent Record body implementation filled
    text = re.sub(
        r"## Dev Agent Record\n.*?(?=\n## Quality Record \(QR\))",
        "## Dev Agent Record\n\n### Agent Model Used\n\n(not yet run — this record is `ready-for-dev`)\n\n### Debug Log References\n\n### Completion Notes List\n\n### File List\n\n### Change Log\n\n",
        text, flags=re.S)
    # reset the QR section the QR generator rewrote
    text = re.sub(
        r"## Quality Record \(QR\).*",
        "## Quality Record (QR)\n\n<!-- Filled in after implementation is complete. -->\n",
        text, flags=re.S)
    assert "- [x]" not in text, "fixture must be fully unstarted"
    assert "ready-for-dev" in text
    return text

# The two canonical bullet forms. The engine accepts both; so must the records.
CHECKBOX_DOD = """\
## Definition of Done

- [ ] DoD-001: All acceptance criteria met (AC: AC-001)
  - Verify: pytest
- [x] DoD-002: Code review done
  - Verify: QR-001 record exists
"""

TOKEN_DOD = """\
## Definition of Done

- [DoD-001] All acceptance criteria met (AC: AC-001)
  - Verify: pytest
- [DoD-002] Code review done
  - Verify: QR-001 record exists
"""


def _dod_section(text: str) -> str:
    m = re.search(
        r"##\s+Definition\s+of\s+Done\s*\n(.*?)(?=\n##\s|\Z)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    return m.group(1) if m else ""


def _engine_dod_ids(text: str) -> list[str]:
    """The items the engine itself sees — the reference the generators must meet."""
    return [re.search(r"DoD-\d+", item["first"]).group(0)
            for item in scan_dod_items(_dod_section(text))]


def test_matrix_covers_the_two_canonical_forms():
    """Guard against a fix that only ever sees one form."""
    assert _engine_dod_ids(CHECKBOX_DOD) == ["DoD-001", "DoD-002"]
    assert _engine_dod_ids(TOKEN_DOD) == ["DoD-001", "DoD-002"]


def test_s_generator_reads_both_canonical_dod_forms():
    for text in (CHECKBOX_DOD, TOKEN_DOD):
        items = S_GEN.extract_story_metadata(text)["dod"]
        assert [i["id"] for i in items] == ["DoD-001", "DoD-002"], text
        assert items[0]["verify"] == "pytest", text
        assert items[0]["ac_refs"] == ["AC-001"], text
    # the checkbox is the ONLY place a done-state lives: the token form has
    # none, so it must read as not-yet-done rather than "passed"
    assert [i["checked"] for i in S_GEN.extract_story_metadata(CHECKBOX_DOD)["dod"]] == [False, True]
    assert [i["checked"] for i in S_GEN.extract_story_metadata(TOKEN_DOD)["dod"]] == [False, False]


def test_qr_generator_reads_both_canonical_dod_forms():
    for text in (CHECKBOX_DOD, TOKEN_DOD):
        items = QR_GEN.extract_dod_items(text)
        assert [i["id"] for i in items] == ["DoD-001", "DoD-002"], text
        assert items[0]["verify"] == "pytest", text
        assert items[0]["ac_refs"] == ["AC-001"], text
    assert [i["status"] for i in QR_GEN.extract_dod_items(CHECKBOX_DOD)] == ["pending", "passed"]
    assert [i["status"] for i in QR_GEN.extract_dod_items(TOKEN_DOD)] == ["pending", "pending"]


def test_qr_generator_reads_every_shipped_story_title_form():
    """The QR must DECLARE the story it was generated for (E-028).

    Three title forms ship — the template `# Story: S-XXX — Title`, a native
    `# Story: 1-2-slug`, and a generated `# Methodology Record: S-NNN`. The
    generator's old pattern matched ONLY the legacy prose form (`# Story 1.1:
    Title`), so a QR for a template story or a methodology record carried an
    EMPTY `| Story |` row — a declaration covering nothing, which left the
    guard denying the very story the record was made for.
    """
    forms = {
        "# Story: S-002 — Resolve cyan alias\n": "S-002",
        "# Story: 1-2-resolve-cyan-accent-alias\n": "1-2-resolve-cyan-accent-alias",
        "# Story 1.1: Consistency bench runs in CI\n": "1.1",
        "# Methodology Record: S-002\n\n"
        "| Native Story | docs/development/native/1-2-resolve-cyan-accent-alias.md |\n":
            "S-002",
    }
    for text, expected in forms.items():
        assert QR_GEN.extract_story_metadata(text)["story_key"] == expected, text
    # the explicit native field wins over the prose heading
    explicit = ("- **Story key:** 1-1-bench-in-ci\n"
                "# Story 1.1: Consistency bench runs in CI\n")
    assert QR_GEN.extract_story_metadata(explicit)["story_key"] == "1-1-bench-in-ci"
    # the shipped fixture resolves to its own declared key, never "1.1" prose
    assert (QR_GEN.extract_story_metadata(SHIPPED_STORY.read_text(encoding="utf-8"))
            ["story_key"] == "1-1-bench-in-ci")


def test_generators_agree_with_the_engine_on_the_story_key():
    """The engine and the QR generator must read the same key (E-028).

    The engine's `extract_story_key_from_content` matched the colon into the
    key (`# Story S-002: Title` -> `S-002:`); the generator matched only the
    legacy form. Both now agree on the shipped `# Story: <key>` forms.
    """
    for text in ("# Story: S-002 — Title\n",
                 "# Story: 1-2-resolve-cyan-accent-alias\n"):
        assert (QR_GEN.extract_story_metadata(text)["story_key"]
                == extract_story_key_from_content(text)), text
    assert extract_story_key_from_content("# Story S-002: Title\n") == "S-002"


def test_s_generator_reads_the_template_title_form():
    """A story from the shipped template must not yield an empty title (E-028)."""
    assert S_GEN.extract_story_metadata(
        "# Story: S-002 — Resolve cyan alias\n")["title"] == "Resolve cyan alias"
    assert S_GEN.extract_story_metadata(
        "# Story 1.1: Legacy prose title\n")["title"] == "Legacy prose title"


def test_generators_agree_with_the_engine_on_the_shipped_template():
    """The shipped template is the form every real story is written from."""
    text = TEMPLATE.read_text(encoding="utf-8")
    expected = _engine_dod_ids(text)
    assert len(expected) >= 5, expected
    assert [i["id"] for i in S_GEN.extract_story_metadata(text)["dod"]] == expected
    assert [i["id"] for i in QR_GEN.extract_dod_items(text)] == expected


def test_story_fields_lose_their_markdown_decoration():
    """`- **Epic:** epic-1` must not become `** epic-1` in the record."""
    text = _unstarted_story()
    meta = S_GEN.extract_story_metadata(text)
    assert meta["title"] == "Consistency bench runs in CI"
    assert meta["status"] == "ready-for-dev"
    assert meta["epic"] == "epic-1"
    assert meta["sprint"].startswith("SP-001")


def test_s_generator_reads_the_tier_with_the_engine_rule():
    """The S record's tier is read back by the gate, so it is the SAME reader.

    The generator's own single-digit pattern read `Rigor Tier: 12` as Tier 1
    and wrote that claim into the record the gate then trusts (E-125).
    """
    from hooks.engine.modules.config import story_rigor_tier
    for tier in ("1", "2", "3", "12", "2.5", "2x", "two", ""):
        text = f"- **Rigor Tier:** {tier}\n"
        assert S_GEN.extract_story_metadata(text)["rigor_tier"] == str(
            story_rigor_tier(text)), text
    assert S_GEN.extract_story_metadata("| Rigor Tier | 2 |\n")["rigor_tier"] == "2"
    assert S_GEN.extract_story_metadata("| Rigor Tier | 12 |\n")["rigor_tier"] == "3"


def test_s_generator_keeps_every_ac_metadata_field():
    meta = S_GEN.extract_story_metadata(SHIPPED_STORY.read_text(encoding="utf-8"))
    acs = meta["acceptance_criteria"]
    assert [ac["id"] for ac in acs] == ["AC-001", "AC-002", "AC-003"]
    assert all(ac["experiment"] == "E-013" for ac in acs)
    assert all(ac["type"] == "agent-verifiable" for ac in acs)
    assert all(ac["measured"] == "true" for ac in acs)
    assert all(ac["verify"] for ac in acs)


def test_s_generator_keeps_tasks_verbatim():
    """No double bullet, and the AC binding survives into the record."""
    meta = S_GEN.extract_story_metadata(SHIPPED_STORY.read_text(encoding="utf-8"))
    assert meta["tasks"]
    # top-level lines keep column 0, subtasks keep their indentation
    assert all(t.lstrip().startswith("- [") for t in meta["tasks"])
    assert any(t.startswith("- [") for t in meta["tasks"])
    assert any(t[:1].isspace() for t in meta["tasks"])
    assert not any(t.lstrip().startswith("- - ") for t in meta["tasks"])
    assert any("AC: AC-001" in t for t in meta["tasks"])


def test_generators_agree_with_the_engine_on_the_shipped_story():
    text = SHIPPED_STORY.read_text(encoding="utf-8")
    expected = _engine_dod_ids(text)
    assert expected, "the shipped story must declare DoD items"
    assert [i["id"] for i in S_GEN.extract_story_metadata(text)["dod"]] == expected
    assert [i["id"] for i in QR_GEN.extract_dod_items(text)] == expected


def test_generated_record_carries_the_bridge_fields_and_the_structure(tmp_path):
    """Round-trip the shipped story through the real generator."""
    text = _unstarted_story()
    meta = S_GEN.extract_story_metadata(text)
    meta["native_story_path"] = SHIPPED_STORY.relative_to(PLUGIN).as_posix()
    record = S_GEN.create_methodology_record(meta, 1, tmp_path).read_text(encoding="utf-8")

    # bridge §2.3 field list
    for field in ("Date", "Status", "Story Title", "Epic", "Acceptance Criteria",
                  "Experiment Refs", "File List", "Sprint Ref", "Native Story"):
        assert re.search(rf"^\|\s*{field}\s*\|", record, re.MULTILINE), field

    assert "| Status | ready-for-dev |" in record
    assert "| Epic | epic-1 |" in record
    assert "| Acceptance Criteria | AC-001, AC-002, AC-003 |" in record
    assert "E-013" in record and "agent-verifiable" in record
    assert "|- - " not in record

    # one DoD row per item, with the item's own text
    rows = re.findall(r"^\|\s*(DoD-\d+)\b.*?\|", record, re.MULTILINE)
    assert len(rows) == 2 * len(_engine_dod_ids(text)), "DoD rows must appear in both tables"
    assert "DoD-001 — All acceptance criteria met" in record
    assert f"- **Total DoD Items**: {len(_engine_dod_ids(text))}" in record
    # An unstarted record reports PENDING work, never failed work.
    assert "- **Failed**: 0" in record
    assert f"- **Pending**: {len(_engine_dod_ids(text))}" in record


def test_story_reference_comment_is_posix_and_idempotent(tmp_path):
    """The pointer bridge §2.3 specifies, never a Windows path, written once."""
    story = tmp_path / "native.md"
    story.write_text("# Story 1.1: Title\n\nStatus: ready-for-dev\n", encoding="utf-8")
    record = tmp_path / "docs" / "development" / "stories" / "S-001.md"
    record.parent.mkdir(parents=True)
    record.write_text("# Methodology Record: S-001\n", encoding="utf-8")

    S_GEN.update_story_with_reference(story, record, tmp_path)
    S_GEN.update_story_with_reference(story, record, tmp_path)
    text = story.read_text(encoding="utf-8")
    assert "<!-- Methodology record: docs/development/stories/S-001.md -->" in text
    assert "docs\\development" not in text
    assert text.count("Methodology record:") == 1, text


def test_qr_story_section_reports_pending_not_failed(tmp_path):
    """The QR generator rewrites the story's QR section after implementation."""
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    qr = tmp_path / "docs" / "quality" / "QR-001.md"
    qr.parent.mkdir(parents=True)
    qr.write_text("# Quality Record: QR-001\n", encoding="utf-8")

    items = QR_GEN.extract_dod_items(story.read_text(encoding="utf-8"))
    QR_GEN.update_story_qr_section(story, qr, items, tmp_path)
    updated = story.read_text(encoding="utf-8")

    assert "| DoD Item | Status | Evidence | Date |" in updated
    assert "| Durum |" not in updated, "the record set is English"
    assert "- **Failed**: 0" in updated
    assert f"- **Pending**: {len(items)}" in updated
    assert "✅ passed" not in updated, "nothing is implemented yet"


# --- producer-side relay (2026-09-23 fix) ------------------------------------------
# The generators' mirror call used to be heartbeat-only: when a session created
# the record through the guard-approved script path, the downstream baton was
# never posted — the code-review signal was then forgotten one turn after the
# close-out. The script IS the close-out point now; mirror dedup keeps the
# skill-side close-out safe either way.


def _bb_pending(board, skill):
    from hooks.engine.modules import blackboard as bb
    return bb.pending_handoffs(str(board), skill)


def test_qr_mirror_posts_downstream_baton(tmp_path):
    """The QR heartbeat hands off to production-readiness (dedup on re-post)."""
    board = tmp_path / "proj"
    board.mkdir()
    QR_GEN._mirror_heartbeat(
        board, "QR-001", "QR record created — demo (3/3 DoD passed)",
        to="production-readiness", sender="quality-record",
        note="QR-001 ready for the production readiness check.")
    waiting = [a["text"] for a in _bb_pending(board, "production-readiness")]
    assert any(t.startswith("QR-001:") for t in waiting), waiting
    # idempotent: re-running the generator never floods the channel
    QR_GEN._mirror_heartbeat(
        board, "QR-001", "QR record created — demo (3/3 DoD passed)",
        to="production-readiness", sender="quality-record",
        note="QR-001 ready for the production readiness check.")
    assert len(_bb_pending(board, "production-readiness")) == 1


def test_story_mirror_posts_dev_story_baton(tmp_path):
    """The S heartbeat hands off to dev-story (the guard's pre() then
    re-announces it every turn until the dev run consumes it)."""
    board = tmp_path / "proj"
    board.mkdir()
    S_GEN._mirror_heartbeat(
        board, "S-001", "story record created — demo",
        to="dev-story", sender="create-story",
        note="story record S-001 ready-for-dev — open it with dev-story.")
    assert any(a["text"].startswith("S-001:")
               for a in _bb_pending(board, "dev-story"))


def test_qr_baton_gated_on_full_dod_pass():
    """The baton claims readiness — the call site must gate it on every DoD
    item passing (a pending QR must heartbeat, never hand off)."""
    src = (PLUGIN / "scripts" / "create-qr-record.py").read_text(encoding="utf-8")
    gate = src.find("passed == total")
    handoff = src.find('to="production-readiness"')
    assert gate != -1 and handoff != -1 and gate < handoff


def test_mirror_heartbeat_honors_kill_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_NO_BLACKBOARD", "1")
    board = tmp_path / "proj"
    board.mkdir()
    QR_GEN._mirror_heartbeat(
        board, "QR-001", "v", to="production-readiness",
        sender="quality-record", note="n")
    assert _bb_pending(board, "production-readiness") == []


# --- E-016: a non-UTF-8 record is an honest refusal, never a traceback ---------
# The record tooling reads a story/record that any editor or tool may corrupt;
# a UnicodeDecodeError (a ValueError, not OSError) used to escape as a crash.

def _run_script(script: str, *args: str,
                env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(PLUGIN / "scripts" / script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env,
        stdin=subprocess.DEVNULL)  # pytest's fd capture leaves stdin unusable on Windows


def _project_env(tmp_path: Path) -> dict:
    """The ambient env without the project override the QR CLI prefers."""
    env = {k: v for k, v in os.environ.items() if k != "OPENHANDS_PROJECT_DIR"}
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    return env


def test_qr_generator_refuses_a_non_utf8_story(tmp_path):
    story = tmp_path / "bin.md"
    story.write_bytes(b"\xff\xfe\x00 binary \x80 junk")
    r = _run_script("create-qr-record.py", "--story", str(story),
                    "--project-root", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "not valid UTF-8" in r.stderr and "Traceback" not in r.stderr


def test_s_generator_refuses_a_non_utf8_story(tmp_path):
    story = tmp_path / "bin.md"
    story.write_bytes(b"\xff\xfe\x00 binary \x80 junk")
    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "not valid UTF-8" in r.stderr and "Traceback" not in r.stderr


def test_qr_generator_refuses_to_replace_an_existing_record(tmp_path):
    """A QR is evidence: a re-run never silently replaces the record."""
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    qr = tmp_path / "docs" / "quality" / "QR-001.md"
    qr.parent.mkdir(parents=True)
    qr.write_text("# Quality Record: QR-001\n\nsentinel\n", encoding="utf-8")
    r = _run_script("create-qr-record.py", "--story", str(story),
                    "--project-root", str(tmp_path), "--sira", "1",
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "already exists" in r.stderr
    assert "sentinel" in qr.read_text(encoding="utf-8")


def test_qr_generator_refuses_a_legacy_home_fork(tmp_path):
    """`docs/development/QR-001.md` is the legacy home of the same id; the
    local glob never saw it, so the generator could fork one id into two files."""
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    legacy = tmp_path / "docs" / "development" / "QR-001.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# Quality Record: QR-001\n", encoding="utf-8")
    r = _run_script("create-qr-record.py", "--story", str(story),
                    "--project-root", str(tmp_path), "--sira", "1",
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Duplicate record ID 'QR-001'" in r.stderr
    assert not (tmp_path / "docs" / "quality" / "QR-001.md").exists()


def test_s_generator_refuses_to_replace_or_fork_a_record(tmp_path):
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    record = stories / "S-001.md"
    record.write_text("# Methodology Record: S-001\n\nsentinel\n", encoding="utf-8")

    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path), "--sira", "1",
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "already exists" in r.stderr
    assert "sentinel" in record.read_text(encoding="utf-8")

    record.unlink()
    (stories / "S-001-gate.md").write_text("# Methodology Record: S-001\n",
                                           encoding="utf-8")
    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path), "--sira", "1",
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Duplicate record ID 'S-001'" in r.stderr
    assert not record.exists()


def test_qr_generator_skips_a_number_the_gate_already_owns(tmp_path):
    """Auto-numbering reads the legacy home too, so it never proposes an id
    the write gate just refused (the old glob counted only docs/quality, so
    every run proposed QR-001 and exited 2 until a human passed --sira)."""
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    legacy = tmp_path / "docs" / "development" / "QR-001.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# Quality Record: QR-001\n", encoding="utf-8")
    r = _run_script("create-qr-record.py", "--story", str(story),
                    "--project-root", str(tmp_path),
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "docs" / "quality" / "QR-002.md").is_file()
    assert not (tmp_path / "docs" / "quality" / "QR-001.md").exists()


def test_s_generator_skips_a_number_the_gate_already_owns(tmp_path):
    """`docs/development/S-001.md` (an S home the gate scans) moves numbering
    to S-002 instead of proposing the refused S-001 on every run."""
    story = tmp_path / "1-1-bench-in-ci.md"
    story.write_text(_unstarted_story(), encoding="utf-8")
    legacy = tmp_path / "docs" / "development" / "S-001.md"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("# Methodology Record: S-001\n", encoding="utf-8")
    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path),
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    stories = tmp_path / "docs" / "development" / "stories"
    assert (stories / "S-002.md").is_file()
    assert not (stories / "S-001.md").exists()


def test_s_generator_cites_experiments_declared_only_in_the_acs(tmp_path):
    """No frontmatter `experiment_refs` must not print `Experiment Refs | —`.

    A story may declare its experiment in the AC metadata instead; the record's
    own AC table then cited E-079 while the refs row said `0` (the live
    session's "Experiment Refs: 0").
    """
    story = tmp_path / "1-1-bench-in-ci.md"
    text = _unstarted_story()
    text = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
    text = text.replace("   - Experiment: E-013", "   - Experiment: E-079")
    story.write_text(text, encoding="utf-8")
    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path),
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    record = (tmp_path / "docs" / "development" / "stories" / "S-001.md")
    body = record.read_text(encoding="utf-8")
    assert "E-079 (cited by AC)" in body, body


def test_s_generator_stops_a_section_at_any_heading(tmp_path):
    """An H3 inside a section ends it. The section regexes only stopped at
    `##`, so an `### Evidence` block under ACs leaked its bullets into the
    record as extra ACs/tasks - the same boundary bug the engine's parser had."""
    story = tmp_path / "1-1-bench-in-ci.md"
    text = _unstarted_story()
    text = text.replace("## Technical Tasks",
                        "### Leaked\n\n- [ ] not a task\n\n## Technical Tasks")
    text = re.sub(r"(## Definition of Done)",
                  "### Leaked AC\n\n- [AC-999] not an AC\n\n\\1", text, count=1)
    story.write_text(text, encoding="utf-8")
    r = _run_script("create-methodology-record.py", "--story", str(story),
                    "--project-root", str(tmp_path),
                    "--no-blackboard", env=_project_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    body = (tmp_path / "docs" / "development" / "stories" / "S-001.md").read_text(encoding="utf-8")
    assert "not a task" not in body
    assert "AC-999" not in body


def test_sync_story_qr_resolves_a_qr_that_names_the_native_slug(tmp_path):
    """A QR's `| Story |` cell may name the sprint's native key, not S-002.

    The owner was resolved by `Path(value).name` only, so a record naming
    `2-1-tenants-json` was read as "no owner" and the session had to repair
    the table by hand. The S record's own `Story key:` and `Native Story`
    row now supply the aliases.
    """
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-002.md").write_text(
        "# Methodology Record: S-002\n\n- **Story key:** S-002\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Native Story | docs/development/native/2-1-tenants-json-load.md |\n"
        "- **QR Record Path:** docs/quality/QR-002.md\n", encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-002.md").write_text(
        "# Quality Record: QR-002\n\n| Story | 2-1-tenants-json-load |\n"
        "| Status | APPROVED |\n", encoding="utf-8")
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr


def _sync_mirror_project(tmp_path: Path, *, native_decl: str, qr_decl: str) -> None:
    """A record whose `| Native Story |` row and a QR's `| Story |` row name
    the SAME unit with different spellings."""
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-056-config-alias.md").write_text(
        "# Story: S-056\n- **Status:** done\n", encoding="utf-8")
    (stories / "S-057.md").write_text(
        "# Methodology Record: S-057\n\n| Field | Value |\n|------|-------|\n"
        f"| Status | done |\n| Native Story | {native_decl} |\n\n"
        "## Quality Record (QR)\n\n| DoD Item | Status | Evidence | Date |\n"
        "|---|---|---|---|\n| DoD-001 | ⏳ pending | — | — |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-057.md\n",
        encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-014.md").write_text(
        f"# Quality Record: QR-014\n\n| Story | {qr_decl} |\n"
        "- **Status:** APPROVED\n\n| DoD Item | Status | Evidence | Date |\n"
        "|---|---|---|---|\n| DoD-001 | ✅ passed | ok | 2026-12-07 |\n",
        encoding="utf-8")


def test_sync_story_qr_matches_a_bare_id_to_a_titled_stem(tmp_path):
    """The record names the native as bare `S-056`; the QR names its titled
    stem. The commit gate treats those as one unit, so the reconciler must
    resolve the same QR instead of reporting the real record as DANGLING."""
    _sync_mirror_project(tmp_path, native_decl="S-056",
                         qr_decl="S-056-config-alias")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    row = rows["S-057.md"]
    assert row["dangling"] == "", row
    assert row["qr"] == "docs/quality/QR-014.md", row


def test_sync_story_qr_matches_a_titled_stem_to_a_bare_id(tmp_path):
    """The mirror image: the record names the path/stem, the QR names the
    bare id. Either spelling must index every alias of the unit."""
    _sync_mirror_project(
        tmp_path,
        native_decl="docs/development/stories/S-056-config-alias.md",
        qr_decl="S-056")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    row = rows["S-057.md"]
    assert row["dangling"] == "", row
    assert row["qr"] == "docs/quality/QR-014.md", row


def test_sync_story_qr_still_reports_a_genuinely_dangling_qr(tmp_path):
    """The control: a QR that names no story must not be papered over."""
    _sync_mirror_project(tmp_path, native_decl="S-056", qr_decl="S-999")
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "DANGLING" in r.stdout


def _native_plus_record(tmp_path: Path, *, qr_decl: str) -> None:
    """The mirror in the direction cloud-mail ships: a NATIVE story and the
    methodology record that mirrors it, with the QR declaring the RECORD.

    `| Native Story |` is written on the record (S-056) and
    `<!-- Methodology record: … -->` on the native (S-055); the QR names the
    record. The reconciler used to read only record → native, so the native row
    found no owner and reported a positional guess (`QR-055`) as DANGLING.
    """
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-055.md").write_text(
        "# Story 5.1\n\n- **Status:** done\n\n"
        "<!-- Methodology record: docs/development/stories/S-056.md -->\n",
        encoding="utf-8")
    (stories / "S-056.md").write_text(
        "# Methodology Record: S-056\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n"
        "| Native Story | docs/development/stories/S-055.md |\n",
        encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-038.md").write_text(
        f"# Quality Record: QR-038\n\n| Story | {qr_decl} |\n"
        "- **Status:** APPROVED\n", encoding="utf-8")


def test_sync_story_qr_resolves_a_native_story_through_its_mirror_record(tmp_path):
    """The native side must see the QR that declares its mirror record.

    Measured live on cloud-mail 2026-12-10: S-055/S-057 were `done`, their
    operative QR (QR-038/QR-039) declared the record (S-056/S-058), and
    `--check` failed forever with `DANGLING: S-055 names QR-055, which does not
    exist` — a file S-055 never names — while `chain-gate.py --stage
    quality-review` answered QR-038 APPROVED for the same story.
    """
    _native_plus_record(tmp_path, qr_decl="S-056")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    native = rows["S-055.md"]
    assert native["dangling"] == "", native
    assert native["unowned"] == "", native
    assert native["qr"] == "docs/quality/QR-038.md", native
    assert native["qr_status"] == "APPROVED", native
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr


def test_sync_story_qr_reports_an_unowned_story_as_unowned_not_dangling(tmp_path):
    """A story that names nothing gets its own verdict, not a guessed path.

    The old line said `names docs/quality/QR-055.md` about a story that never
    named it — a false statement about what the record said, and one that sent
    the reader to create the wrong record.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-055.md").write_text(
        "# Story 5.1\n\n- **Status:** done\n", encoding="utf-8")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    row = rows["S-055.md"]
    assert row["unowned"] == "docs/quality/QR-055.md", row
    assert row["dangling"] == "", row
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "UNOWNED" in r.stdout and "DANGLING" not in r.stdout


def test_a_story_that_claims_no_review_owes_no_record(tmp_path):
    """A draft is not a gap: `--check` stays green until the story says review.

    The shipped create-story template writes `Status: backlog` plus a
    `QR Record Path` placeholder. `--check` demanded a record for every story
    whatever its status, so creating one story from the template turned the
    check red on the whole project — permanently, about a record nothing had
    claimed yet (measured 2026-12-10 on a backlog fixture: HEAD rc=1,
    `DANGLING: … names docs/quality/QR-090.md`).
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-090.md").write_text(
        "# Story 9.1\n\n- **Status:** backlog\n", encoding="utf-8")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    row = rows["S-090.md"]
    assert row["unowned"] == "" and row["dangling"] == "", row
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_same_pointer_is_silent_at_draft_and_dangling_at_review(tmp_path):
    """Everything but the status is fixed, so the cell measures the rule.

    A draft that has pre-written its QR path is not claiming the record exists;
    the same file at `review` is claiming exactly that, and a missing record is
    then a real gap.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    pointer = "docs/quality/QR-090.md"
    body = ("# Story 9.1\n\n- **Status:** {s}\n\n### QR Summary\n\n"
            f"- **QR Record Path**: {pointer}\n")
    (stories / "S-090.md").write_text(body.format(s="in-progress"),
                                      encoding="utf-8")
    draft = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-090.md"]
    assert draft["dangling"] == "", draft
    (stories / "S-090.md").write_text(body.format(s="review"), encoding="utf-8")
    review = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-090.md"]
    assert review["dangling"] == pointer, review
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 1 and "DANGLING" in r.stdout, r.stdout


def test_story_units_closes_the_mirror_edge_both_ways(tmp_path):
    """One unit answers to both names, whichever side asks (engine reader)."""
    _native_plus_record(tmp_path, qr_decl="S-056")
    units = SYNC.story_units(tmp_path)
    assert {"s-055", "s-056"} <= units["S-055.md"], units
    assert {"s-055", "s-056"} <= units["S-056.md"], units


def test_sync_story_qr_resolves_the_qr_template_bullet_field(tmp_path):
    """The shipped QR template declares `- **Story:** S-XXX`, not a table row.

    `sync-story-qr.py` read only the `| Story |` table form, so a QR written
    from `templates/_template_QR.md` had "no owner": its embedded table could
    never sync, and a real session added a table row by hand to make the gate
    happy. Both declaration forms name the same story.
    """
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-002.md").write_text(
        "# Methodology Record: S-002\n\n- **Story key:** S-002\n\n"
        "- **QR Record Path:** docs/quality/QR-002.md\n", encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-002.md").write_text(
        "# Quality Review: QR-002 — probe\n\n"
        "- **Date:** 2026-12-03\n- **Status:** APPROVED\n"
        "- **Story:** S-002\n", encoding="utf-8")
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr


def test_sync_story_qr_reports_a_non_utf8_record_and_check_fails(tmp_path):
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (tmp_path / "docs" / "development" / "stories").mkdir(parents=True)
    (tmp_path / "docs" / "quality" / "QR-001.md").write_bytes(b"b \xff\xfe junk")
    (tmp_path / "docs" / "development" / "stories" / "S-001.md").write_bytes(
        b"b \xff\xfe junk")
    r = _run_script("sync-story-qr.py", "--check", "--project-root", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "UNREADABLE" in r.stdout and "Traceback" not in (r.stdout + r.stderr)


def test_sync_treats_a_lowercase_approval_as_approved(tmp_path):
    """`approved` is an approval; the syncer compared the exact string.

    Measured live: QR-018 writes `- **Status:** approved`, so `needs_sync`
    stayed False and `--apply` never repaired S-021's pending embedded table.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-021.md").write_text(
        "# Methodology Record: S-021\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ⏳ pending | — | — |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-018.md\n",
        encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-018.md").write_text(
        "# Quality Record: QR-018\n\n- **Status:** approved\n- **Story:** S-021\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ✅ passed | bench | 2026-12-03 |\n", encoding="utf-8")
    rows = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}
    assert rows["S-021.md"]["qr_status"] == "approved"
    assert rows["S-021.md"]["needs_sync"] is True


def _qr_project(tmp_path, qr_files):
    """A minimal tree: story files plus QR records written verbatim."""
    stories = tmp_path / "docs" / "development" / "stories"
    quality = tmp_path / "docs" / "quality"
    stories.mkdir(parents=True)
    quality.mkdir(parents=True)
    for name in qr_files:
        (quality / name).write_text(qr_files[name], encoding="utf-8")
    return stories, quality


def test_qr_index_reads_a_heading_only_review(tmp_path):
    """A review whose only subject line is its heading still owns the story.

    Live shape: `# QR-002 — S-001 yeniden inceleme (…)`, no `| Story |` row and
    no `- **Story:**` bullet. The first-match index read QR-001 (REJECTED) as
    S-001's operative record while QR-002 said `- **Previous:** QR-001`.
    """
    stories, _ = _qr_project(tmp_path, {
        "QR-001.md": "# Quality Record: QR-001\n\n- **Status:** REJECTED\n"
                     "- **Story:** S-001\n",
        "QR-002.md": "# QR-002 — S-001 yeniden inceleme\n\n"
                     "- **Previous:** QR-001 — REJECTED\n"
                     "- **Status:** APPROVED\n",
    })
    (stories / "S-001.md").write_text(
        "# Story: S-001\n- **Status:** done\n", encoding="utf-8")
    assert SYNC.qr_index(tmp_path)["S-001.md"] == "docs/quality/QR-002.md"


def test_qr_heading_owns_every_named_story(tmp_path):
    """`# QR-011 — S-001, S-003, S-004` is one review of several subjects."""
    _qr_project(tmp_path, {
        "QR-011.md": "# QR-011 — S-003, S-004, S-005 kod incelemesi\n\n"
                     "- **Status:** APPROVED\n",
    })
    index = SYNC.qr_index(tmp_path)
    for story in ("S-003", "S-004", "S-005"):
        assert index.get(story) == "docs/quality/QR-011.md", story


def test_supersede_is_scoped_to_the_story_it_reviews(tmp_path):
    """Another story's `Previous:` must not retire this story's own review.

    `QR-003` names `QR-002` as the review it replaces, but QR-003 reviews other
    stories. Reading that globally retired S-001's approved QR-002, and the
    index then offered the Epic-closing QR-011 instead of the re-review that
    actually speaks for S-001.
    """
    _qr_project(tmp_path, {
        "QR-001.md": "# QR-001 — S-001\n\n- **Status:** REJECTED\n",
        "QR-002.md": "# QR-002 — S-001\n\n- **Previous:** QR-001\n"
                     "- **Status:** APPROVED\n",
        "QR-003.md": "# QR-003 — S-003\n\n- **Previous:** QR-002\n"
                     "- **Status:** APPROVED\n",
        "QR-011.md": "# QR-011 — S-001, S-003\n\n"
                     "- **Previous:** QR-003\n- **Status:** APPROVED\n",
    })
    assert SYNC.qr_index(tmp_path)["S-001"] == "docs/quality/QR-002.md"


def test_a_parenthetical_native_is_a_note_not_a_second_subject(tmp_path):
    """`- **Story:** S-021 (native: S-015)` must not give QR-018 S-015.

    Reading the parenthetical as a declaration made an unrelated review the
    native story's operative one, so S-015's real re-review (QR-017) lost.
    """
    stories, _ = _qr_project(tmp_path, {
        "QR-018.md": "# Quality Record: QR-018\n\n- **Status:** approved\n"
                     "- **Story:** S-021 (native: S-015)\n",
    })
    (stories / "S-021.md").write_text(
        "# Story: S-021\n- **Status:** done\n", encoding="utf-8")
    assert SYNC.qr_story_owners(
        (tmp_path / "docs" / "quality" / "QR-018.md").read_text(encoding="utf-8")
    ) == ["S-021"]


def test_the_qr_fact_outranks_the_story_pointer(tmp_path):
    """The pointer is a prediction; the record that declares the story is fact.

    Live: S-022 pointed at `QR-020` (which reviews S-017) while its native S-016
    was declared by `QR-019`. Honouring the pointer made `--apply` rewrite the
    pointer back to a review of a different story.
    """
    stories, _ = _qr_project(tmp_path, {
        "QR-019.md": "# Quality Record: QR-019\n\n| Story | S-016 |\n"
                     "- **Status:** APPROVED\n",
        "QR-020.md": "# QR-020 — S-017\n\n- **Status:** APPROVED\n",
    })
    (stories / "S-016.md").write_text(
        "# Story: S-016\n- **Status:** done\n", encoding="utf-8")
    (stories / "S-022.md").write_text(
        "# Methodology Record: S-022\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Native Story | docs/development/stories/S-016.md |\n"
        "- **QR Record Path:** docs/quality/QR-020.md\n", encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-022.md"]
    assert row["qr"] == "docs/quality/QR-019.md"
    assert row["repair"] == "docs/quality/QR-019.md"


def test_qr_path_row_is_read_with_either_colon_placement(tmp_path):
    """`**QR Record Path**: x` and `**QR Record Path:** x` name one field.

    The reader required the colon outside the bold, the generators write it
    outside, and the live S-042 wrote it inside. That story's pointer was
    therefore invisible — it fell back to the positional guess, and a repair
    would have rewritten a correct pointer to the guessed record.
    """
    stories, _ = _qr_project(tmp_path, {
        "QR-030.md": "# Quality Record: QR-030\n\n| Story | S-042 |\n"
                     "- **Status:** APPROVED\n",
    })
    (stories / "S-042.md").write_text(
        "# Methodology Record: S-042\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n"
        "- **QR Record Path:** docs/quality/QR-030.md\n", encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-042.md"]
    assert row["declared"] == "docs/quality/QR-030.md"
    assert row["dangling"] == ""


def test_sync_reads_the_field_status_dialect(tmp_path):
    """A native-draft story writes `- **Status:** done`, not a table row.

    The syncer matched only `| Status | done |`, so the field form read as ""
    and a done story with pending embedded rows was never reported: live
    cloud-mail S-001 (field status, three pending rows, QR-002 APPROVED) was
    invisible to `--check` and `--apply`, while the commit gate read it as done.
    Both readers must resolve the same record to the same status.
    """
    stories, quality = _qr_project(tmp_path, {
        "QR-002.md": "# QR-002 — S-001\n\n- **Status:** APPROVED\n"
                     "- **Story:** S-001\n\n"
                     "| DoD Item | Status | Evidence | Date |\n"
                     "|----------|--------|----------|------|\n"
                     "| DoD-001 | ✅ passed | bench | 2026-12-02 |\n",
    })
    (stories / "S-001.md").write_text(
        "# Story: S-001\n\n- **Status:** done\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ⏳ pending | — | — |\n"
        "\n### QR Summary\n- **QR Record Path**: docs/quality/QR-002.md\n",
        encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-001.md"]
    assert row["s_status"] == "done"
    assert row["needs_sync"] is True


def test_sync_leaves_a_field_status_review_alone(tmp_path):
    """The control: the same shape at `review` is not yet a sync target."""
    stories, _ = _qr_project(tmp_path, {
        "QR-002.md": "# QR-002 — S-001\n\n- **Status:** APPROVED\n"
                     "- **Story:** S-001\n\n"
                     "| DoD Item | Status | Evidence | Date |\n"
                     "|----------|--------|----------|------|\n"
                     "| DoD-001 | ✅ passed | bench | 2026-12-02 |\n",
    })
    (stories / "S-001.md").write_text(
        "# Story: S-001\n\n- **Status:** review\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ⏳ pending | — | — |\n"
        "\n### QR Summary\n- **QR Record Path**: docs/quality/QR-002.md\n",
        encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-001.md"]
    assert row["s_status"] == "review"
    assert row["needs_sync"] is False


def _coverage_project(tmp_path, *, qr_dod_rows, story_extra="DoD-002", status="done"):
    stories, _ = _qr_project(tmp_path, {
        "QR-002.md": "# Quality Record: QR-002\n\n- **Status:** APPROVED\n"
                     "- **Story:** S-002\n\n"
                     "| DoD Item | Status | Evidence | Date |\n"
                     "|----------|--------|----------|------|\n"
                     + qr_dod_rows,
    })
    (stories / "S-002.md").write_text(
        "# Story: S-002\n\n- **Status:** " + status + "\n\n"
        "## Definition of Done\n\n"
        "- [x] DoD-001: first\n  - Verify: `pytest -q`\n"
        "- [x] " + story_extra + ": second\n  - Verify: `pytest -q`\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | ⏳ pending | — | — |\n"
        "\n### QR Summary\n- **QR Record Path**: docs/quality/QR-002.md\n",
        encoding="utf-8")
    return stories


def test_sync_reports_a_dod_item_the_qr_never_evidenced(tmp_path):
    """An approval must cover the DoD items the story declares.

    Live: cloud-mail S-025 (DoD-005/006), S-026 (DoD-004), S-028 (DoD-005) —
    all `done` under APPROVED QRs whose tables simply stop short of the story's
    Definition of Done. No gate compared the two item sets, so the missing
    items were approved unverified.
    """
    _coverage_project(
        tmp_path,
        qr_dod_rows="| DoD-001 | ✅ passed | pytest | 2026-12-05 |\n")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-002.md"]
    assert row["uncovered"] == ["DoD-002"]


def test_sync_coverage_reads_bullet_style_qr_items(tmp_path):
    """QR-030..QR-036 record DoD as bullets; that is the same evidence."""
    _coverage_project(
        tmp_path,
        qr_dod_rows="", story_extra="DoD-001")
    (tmp_path / "docs" / "quality" / "QR-002.md").write_text(
        "# Quality Record: QR-002\n\n- **Status:** APPROVED\n- **Story:** S-002\n\n"
        "- DoD-001: first — Verify: `pytest -q`\n", encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-002.md"]
    assert row["uncovered"] == []


def test_sync_coverage_is_silent_on_a_prose_only_qr(tmp_path):
    """A review that records no item set declares none — not an empty claim."""
    _coverage_project(tmp_path, qr_dod_rows="")
    (tmp_path / "docs" / "quality" / "QR-002.md").write_text(
        "# Quality Record: QR-002\n\n- **Status:** APPROVED\n- **Story:** S-002\n\n"
        "Reviewed by reading the diff; no DoD table was kept.\n",
        encoding="utf-8")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-002.md"]
    assert row["uncovered"] == []


def test_sync_coverage_waits_for_done(tmp_path):
    """At `review` the QR is still being written; the gap is not yet a defect."""
    _coverage_project(
        tmp_path, status="review",
        qr_dod_rows="| DoD-001 | ✅ passed | pytest | 2026-12-05 |\n")
    row = {r["story"]: r for r in SYNC.compute_sync_rows(tmp_path)}["S-002.md"]
    assert row["uncovered"] == []
