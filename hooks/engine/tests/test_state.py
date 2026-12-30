"""Tests for hooks/engine/modules/state.py — the single read-only state source.

Three surfaces used to answer "where are we" from three parsers (the
mailjs OpenHands session, 2026-09-23, grounded in the model's memory
instead and re-derived its whole state): record counting, sprint-status
parsing and the session-start sentence now all delegate here. These tests
falsify the ways a single source can still lie: epic keys read as stories,
`10-…` joining epic 1, absent files claimed as found, and the inject line
overflowing its bounded budget.
"""

import json
import os
import sys
import time
from pathlib import Path

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules import state  # noqa: E402


# --- record_inventory ----------------------------------------------------------

def test_record_inventory_counts_kinds_and_skips_other_files(tmp_path):
    dev = tmp_path / "docs" / "development"
    dev.mkdir(parents=True)
    (dev / "IR-001.md").write_text("x", encoding="utf-8")
    (dev / "SP-001.md").write_text("x", encoding="utf-8")
    (dev / "SP-002.md").write_text("x", encoding="utf-8")
    (dev / "QR-009.md").write_text("x", encoding="utf-8")  # legacy QR home
    (dev / "README.md").write_text("x", encoding="utf-8")  # not a record
    inv = state.record_inventory(tmp_path)
    assert inv["IR"]["count"] == 1 and inv["IR"]["newest"] == "IR-001.md"
    assert inv["SP"]["count"] == 2 and inv["SP"]["newest"] == "SP-002.md"
    assert inv["QR"]["count"] == 1
    assert inv["QR"]["dirs"] == ["docs/development"]  # legacy home named
    assert "S" not in inv and "E" not in inv  # nothing invented


def test_record_inventory_empty_project_is_empty_dict(tmp_path):
    assert state.record_inventory(tmp_path) == {}


def test_record_inventory_counts_title_slugged_records(tmp_path):
    """Slugged records are records: the gate writes `E-056-gate-heading.md`.

    A bare `^E-N.md$` pattern made every slugged record invisible to routing
    (five E records reported as "none yet" on the plugin's own repo).
    """
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-056-gate-heading-guard.md").write_text("x", encoding="utf-8")
    (exp / "E-001.md").write_text("x", encoding="utf-8")
    (exp / "_template.md").write_text("x", encoding="utf-8")  # not a record
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (stories / "S-056-gate-id-guard.md").write_text("x", encoding="utf-8")
    inv = state.record_inventory(tmp_path)
    assert inv["E"]["count"] == 2
    assert "S" in inv and inv["S"]["count"] == 1


def test_record_id_keeps_numeric_segments_and_drops_a_title_slug():
    """A date-named record's segments are identity; a title slug is not.

    Reading only the leading number gave every date-named record of one year
    the same id (`SP-2026`), so two distinct records read as a duplicate pair
    and the board could not tell which one a run named.
    """
    assert state.record_id_of_stem("SP-2026-01-15") == "SP-2026-1-15"
    assert state.record_id_of_stem("SP-2026-1-5") == "SP-2026-1-5"
    assert state.record_id_of_stem("SP-2026-01-15") != state.record_id_of_stem("SP-2026-11-02")
    # the title-slug contract is unchanged
    assert state.record_id_of_stem("E-009-title") == "E-9"
    assert state.record_id_of_stem("E-056-gate-heading-guard") == "E-56"
    assert state.record_id_of_stem("note-1") == ""


def test_record_files_finds_a_record_in_an_archive_subdir(tmp_path):
    """A home is a tree: a superseded record moved to `archive/` is still that
    record, not "no record" (the write gate already treats the id as claimed)."""
    archive = tmp_path / "docs" / "development" / "stories" / "archive"
    archive.mkdir(parents=True)
    rec = archive / "S-004-done.md"
    rec.write_text("x", encoding="utf-8")
    assert state.record_files(
        tmp_path, "S-4", ("docs/development/stories",)) == [rec]


def test_record_files_still_ignores_a_note_in_a_nested_dir(tmp_path):
    nested = tmp_path / "docs" / "experiments" / "raw"
    nested.mkdir(parents=True)
    (nested / "notes.md").write_text("x", encoding="utf-8")
    assert state.record_files(
        tmp_path, "E-001", ("docs/experiments",)) == []


def test_record_inventory_counts_structural_declarations(tmp_path):
    """STRUCT-NNN is a record the digest must show, and its template is not."""
    struct = tmp_path / "docs" / "development" / "structural"
    struct.mkdir(parents=True)
    (struct / "STRUCT-001.md").write_text("x", encoding="utf-8")
    (struct / "STRUCT-002-scaffold.md").write_text("x", encoding="utf-8")
    (struct / "_template_STRUCT.md").write_text("x", encoding="utf-8")
    inv = state.record_inventory(tmp_path)
    assert inv["STRUCT"]["count"] == 2
    assert inv["STRUCT"]["dirs"] == ["docs/development/structural"]
    assert not any("template" in name.lower()
                   for name in [inv["STRUCT"]["newest"]])


def test_record_inventory_reads_the_id_space_the_gate_enforces(tmp_path):
    """Legacy/archived/nested homes count, like they do for the write gate.

    Counting only the canonical flat directories told a pre-migration project
    "no E records" while the gate refused `E-001` because a file in
    `metodoloji-output/` already claimed it — the digest and the gate disagreed
    about whether the project had records at all.
    """
    (tmp_path / "docs" / "experiments" / "archive").mkdir(parents=True)
    (tmp_path / "docs" / "experiments" / "archive" / "E-001.md").write_text(
        "x", encoding="utf-8")
    legacy = tmp_path / "metodoloji-output" / "docs" / "experiments"
    legacy.mkdir(parents=True)
    (legacy / "E-002.md").write_text("x", encoding="utf-8")
    (legacy / "notes.md").write_text("x", encoding="utf-8")  # not a record
    inv = state.record_inventory(tmp_path)
    assert inv["E"]["count"] == 2
    assert inv["E"]["dirs"] == ["docs/experiments/archive",
                                "metodoloji-output/docs/experiments"]


# --- sprint_summary -------------------------------------------------------------

def _write_sprint(tmp_path, body):
    d = tmp_path / "docs" / "development" / "native"
    d.mkdir(parents=True, exist_ok=True)
    (d / "sprint-status.yaml").write_text(body, encoding="utf-8")


def test_sprint_summary_absent_file_says_so(tmp_path):
    s = state.sprint_summary(tmp_path)
    assert s["found"] is False
    assert s["reason"] == "no sprint-status file"
    assert "docs/development/native/sprint-status.yaml" in s["paths_checked"]


def test_sprint_summary_empty_file_reports_no_entries(tmp_path):
    _write_sprint(tmp_path, "generated: 2026-09-23\nproject: x\n")
    s = state.sprint_summary(tmp_path)
    assert s["found"] is False
    assert "no development_status entries" in s["reason"]


def test_sprint_summary_separates_story_and_epic_keys(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-6: in-progress\n"
                  "  6-1-sec: done\n"
                  "  6-3-quar: in-progress\n")
    s = state.sprint_summary(tmp_path)
    assert s["found"] is True
    assert s["epics"] == {"epic-6": "in-progress"}
    assert s["stories"] == {"6-1-sec": "done", "6-3-quar": "in-progress"}
    assert s["epic_progress"]["epic-6"] == {"done": 1, "total": 2, "started": 2}


def test_sprint_summary_digit_boundary_ten_never_joins_epic_one(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: done\n"
                  "  1-1-a: done\n"
                  "  epic-10: done\n"
                  "  10-1-x: done\n")
    s = state.sprint_summary(tmp_path)
    assert s["epic_progress"]["epic-1"] == {"done": 1, "total": 1, "started": 1}
    assert s["epic_progress"]["epic-10"] == {"done": 1, "total": 1, "started": 1}


def test_sprint_summary_comment_legend_lines_are_not_entries(tmp_path):
    # The shipped template's legend documented the vocabulary in comments;
    # a bare grep counted those as stories (check-methodology §6 drift bug #1).
    _write_sprint(tmp_path,
                  "#   - in-progress: Developer actively working\n"
                  "#   - done: Story completed\n"
                  "development_status:\n"
                  "  1-1-a: done\n")
    s = state.sprint_summary(tmp_path)
    assert s["stories"] == {"1-1-a": "done"}
    assert "in-progress" not in s["counts"]


# --- epic plan (the ledger the sprint file is a subset of) ---------------------
#
# A sprint-status file lists only the stories that already have a draft; epic
# status is computed over the full plan. Counting membership alone made the
# digest tell a project with three planned, unwritten slices to roll an epic up
# to done (m-tesil EP-1, 2026-11-06). These tests pin the plan reader that
# lets the advice name what the sprint file cannot see.

def _write_plan(tmp_path, body):
    d = tmp_path / "docs" / "planning"
    d.mkdir(parents=True, exist_ok=True)
    (d / "epics.md").write_text(body, encoding="utf-8")
    return d / "epics.md"


def test_epic_plan_slices_counts_only_headings_inside_their_epic(tmp_path):
    _write_plan(tmp_path,
                "## EP-1 — Audit trail\n\n"
                "### S-101 — a\n\n### S-102 — b\n\n"
                "## EP-5 — Tenant isolation\n\n"
                "### S-501 — c\n")
    plan = state.epic_plan_slices(tmp_path)
    assert plan["epic-1"]["slices"] == 2
    assert plan["epic-5"]["slices"] == 1
    assert plan["epic-1"]["path"].endswith("epics.md")


def test_epic_plan_slices_is_unknown_not_zero(tmp_path):
    # Absence must never read as "the plan has no slices" — that would let the
    # caller claim completion it never checked.
    assert state.epic_plan_slices(tmp_path) == {}
    _write_plan(tmp_path, "# Plan\n\nNo epic headings.\n")
    assert state.epic_plan_slices(tmp_path) == {}


def test_sprint_summary_carries_the_plan_alongside_membership(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: in-progress\n"
                  "  1-1-a: done\n")
    _write_plan(tmp_path, "## EP-1 — x\n\n### S-101 — a\n### S-102 — b\n### S-103 — c\n")
    s = state.sprint_summary(tmp_path)
    # The subset says 1/1; the plan says three slices were promised.
    assert s["epic_progress"]["epic-1"]["total"] == 1
    assert s["epic_plan"]["epic-1"]["slices"] == 3


def test_sprint_line_asks_for_the_mapping_instead_of_claiming_completion(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: in-progress\n"
                  "  1-1-a: done\n")
    _write_plan(tmp_path, "## EP-1 — x\n\n### S-101 — a\n### S-102 — b\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "stories all done" not in line
    assert "plan has 2 slices" in line
    assert "verify mapping" in line


def test_sprint_line_keeps_the_plain_roll_up_when_no_plan_exists(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: in-progress\n"
                  "  1-1-a: done\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "stories all done" in line and "roll up" in line


def test_sprint_summary_epic_lag_flags_are_in_the_line(tmp_path):
    # The mailjs shape: epic claimed in-progress while every story is done.
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: in-progress\n"
                  "  1-1-a: done\n"
                  "  1-2-b: done\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "epic-1" in line and "roll up to done" in line


def test_sprint_line_planned_sprint_is_not_flagged(tmp_path):
    # The sprint-planning close (2026-10-01 scratch run): every epic reads
    # `backlog` — the template default, correct until the first story lands —
    # while their stories are listed. That is a planned sprint, not a lag, so
    # no epic may be flagged (the story counts themselves stay).
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: backlog\n"
                  "  1-1-a: backlog\n"
                  "  1-2-b: backlog\n"
                  "  epic-1-retrospective: optional\n"
                  "  epic-2: backlog\n"
                  "  2-1-c: backlog\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "⚠" not in line
    assert "backlog" in line


def test_sprint_line_flags_epic_backlog_with_started_story(tmp_path):
    # Same shape, one story advanced: now the epic container really is behind.
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  epic-1: backlog\n"
                  "  1-1-a: ready-for-dev\n"
                  "  1-2-b: backlog\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "epic-1" in line and "bump the epic" in line


# --- mcp_inventory ------------------------------------------------------------


def _home(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path


def test_mcp_inventory_reads_project_and_user_sources(tmp_path, monkeypatch):
    _home(tmp_path / "home", monkeypatch)
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {
            "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
            "broken": {"command": "x", "disabled": True},
        }}), encoding="utf-8")
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "config.toml").write_text(
        "[mcp_servers.docs]\ncommand = \"python\"\nargs = [\"-m\", \"mcp_server_docs\"]\n",
        encoding="utf-8")
    (home / ".openhands").mkdir(parents=True)
    (home / ".openhands" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"browser": {"url": "http://127.0.0.1:8931/mcp"}}}),
        encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    names = [s["name"] for s in inv["servers"]]
    assert "github" in names and "broken" in names and "docs" in names
    assert "browser" in names  # the first-class runtime's user-level file
    oh = next(s for s in inv["servers"] if s["name"] == "browser")
    assert oh["harness"] == "openhands" and oh["source"].endswith(".openhands/mcp.json")
    assert inv["count"] == 4
    gh = next(s for s in inv["servers"] if s["name"] == "github")
    assert gh["enabled"] is True and gh["transport"] == ""  # never invented
    assert "github" in gh["target"] or "npx" in gh["target"]
    assert inv["sources_checked"] == ["./.mcp.json", "./.vscode/mcp.json",
                                      "./.cursor/mcp.json", "~/.claude.json",
                                      "~/.codex/config.toml", "~/.openhands/mcp.json",
                                      "~/.cursor/mcp.json"]


def test_mcp_inventory_disabled_last_and_flagged(tmp_path, monkeypatch):
    _home(tmp_path / "home", monkeypatch)
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "zeta": {"command": "a"}, "beta": {"command": "b", "disabled": True},
        "alpha": {"command": "c"},
    }}), encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    order = [(s["name"], s["enabled"]) for s in inv["servers"]]
    assert order == [("alpha", True), ("zeta", True), ("beta", False)]


def test_mcp_inventory_vscode_servers_shape_and_malformed_json(tmp_path, monkeypatch):
    _home(tmp_path / "home", monkeypatch)
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "mcp.json").write_text(
        json.dumps({"servers": {"fs": {"command": "mcp-server-fs"}}}), encoding="utf-8")
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".cursor" / "mcp.json").write_text("{not json", encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    assert [s["name"] for s in inv["servers"]] == ["fs"]  # malformed source hides only itself
    assert inv["count"] == 1


def test_mcp_inventory_empty_project_names_sources_checked(tmp_path, monkeypatch):
    _home(tmp_path / "home", monkeypatch)
    inv = state.mcp_inventory(tmp_path)
    assert inv == {"servers": [], "count": 0,
                   "sources_checked": ["./.mcp.json", "./.vscode/mcp.json",
                                       "./.cursor/mcp.json", "~/.claude.json",
                                       "~/.codex/config.toml", "~/.openhands/mcp.json",
                                       "~/.cursor/mcp.json"]}


def test_mcp_inventory_reads_claude_local_scope_for_this_project_only(tmp_path, monkeypatch):
    """`claude mcp add` (default local scope) writes under ~/.claude.json
    'projects'.{path}.mcpServers — reachable for THIS project, invisible for
    every other project's session."""
    home = _home(tmp_path / "home", monkeypatch)
    home.mkdir(parents=True, exist_ok=True)
    other = tmp_path / "other-repo"
    other.mkdir()
    (home / ".claude.json").write_text(json.dumps({"projects": {
        str(tmp_path).replace("\\", "/"): {"mcpServers": {
            "local-dev": {"command": "npx", "args": ["local-mcp"]}}},
        str(other).replace("\\", "/"): {"mcpServers": {
            "not-mine": {"command": "x"}}},
    }}), encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    names = [s["name"] for s in inv["servers"]]
    assert names == ["local-dev"]  # this project's local scope, not the other's
    assert inv["servers"][0]["source"].endswith("(this project)")
    other_inv = state.mcp_inventory(other)
    assert [s["name"] for s in other_inv["servers"]] == ["not-mine"]


def test_mcp_inventory_project_scope_wins_over_user_scope(tmp_path, monkeypatch):
    """The same name declared at two scopes: the closest declaration wins and
    the server is listed ONCE — the session runs the project's version."""
    home = _home(tmp_path / "home", monkeypatch)
    home.mkdir(parents=True, exist_ok=True)
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "exa": {"command": "project-version"}}}), encoding="utf-8")
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {
        "exa": {"command": "user-version"},
        "only-user": {"command": "u"},
    }}), encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    by_name = {s["name"]: s for s in inv["servers"]}
    assert inv["count"] == 2  # deduped, not listed twice
    assert by_name["exa"]["target"] == "project-version"
    assert by_name["exa"]["source"].startswith("project:")
    assert by_name["only-user"]["source"].startswith("user:")


def test_mcp_inventory_local_scope_beats_user_global_in_same_file(tmp_path, monkeypatch):
    """The same name at ~/.claude.json's user-global level AND this project's
    local scope: the closer local entry wins (harness precedence), listed once."""
    home = _home(tmp_path / "home", monkeypatch)
    home.mkdir(parents=True, exist_ok=True)
    (home / ".claude.json").write_text(json.dumps({
        "mcpServers": {"dup": {"command": "user-global-version"}},
        "projects": {
            str(tmp_path).replace("\\", "/"): {"mcpServers": {
                "dup": {"command": "local-version"}}},
        },
    }), encoding="utf-8")
    inv = state.mcp_inventory(tmp_path)
    assert inv["count"] == 1
    assert inv["servers"][0]["target"] == "local-version"
    assert inv["servers"][0]["source"].endswith("(this project)")


def test_mcp_steering_line_bounded_and_empty(tmp_path):
    assert state.mcp_steering_line({"servers": []}) == ""
    servers = [{"name": f"s{i}", "enabled": True} for i in range(6)]
    line = state.mcp_steering_line({"servers": servers})
    # E-200: the withheld servers are counted, not hidden behind a bare `, …`.
    assert line == "mcp: 6 active server(s) — s0, s1, s2, s3, s4, s5"
    assert len(line) <= 200


def test_mcp_steering_line_counts_what_it_withholds():
    """E-200: seven enabled servers read as four and `, …`; count the rest.

    The line was `line[:200]` as well, so a long name could be cut in half and
    take the marker (the only admission of shortening) with it.
    """
    names = [
        "claude.ai Atlassian Jira Cloud (production instance)",
        "claude.ai Figma Context Server (design workspace)",
        "claude.ai Google Drive (shared drives only)",
        "claude.ai Slack Workspace (engineering org)",
        "claude.ai Playwright Browser Automation",
        "claude.ai Sentry Production Errors",
    ]
    line = state.mcp_steering_line(
        {"servers": [{"name": n, "enabled": True} for n in names]})
    assert len(line) <= 200
    assert line.endswith("… (+3 more servers)")
    assert "claude.ai Google Drive (shared drives only)" in line  # whole, not sliced
    assert ", …" not in line.replace(", … (+3 more servers)", "")


def test_mcp_steering_line_keeps_an_oversized_name_marked():
    line = state.mcp_steering_line({"servers": [{"name": "x" * 400, "enabled": True}]})
    assert len(line) == 200
    assert line.endswith("…")
    assert line.startswith("mcp: 1 active server(s) — x")
    disabled_only = state.mcp_steering_line(
        {"servers": [{"name": "x", "enabled": False}]})
    assert disabled_only == ""


def test_sprint_line_empty_project_is_empty(tmp_path):
    assert state.format_sprint_line(state.sprint_summary(tmp_path)) == ""


def test_sprint_line_is_bounded(tmp_path):
    keys = "\n".join(f"  1-{i}-story-{i}: done" for i in range(1, 60))
    _write_sprint(tmp_path, f"development_status:\n{keys}\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert len(line) <= 200


def test_sprint_line_cuts_on_a_part_boundary_and_counts_what_it_withheld(tmp_path):
    """A live line ended `⚠ epic-2: stories all done — epic …` (E-198).

    The character bound kept the finding and cut its action, so the reader was
    told an epic lags but not what to do; further warnings after the cut
    disappeared behind one `…` with no count.
    """
    lines = ["development_status:"]
    lines += [f"  1-{i}-story-{i}: in-progress" for i in range(1, 9)]
    lines += [f"  1-{i}-story-{i}: review" for i in range(11, 16)]
    lines += ["  2-1-hero: done", "  2-2-nav: done", "  2-3-foot: done",
              "  epic-2: in-progress"]
    _write_sprint(tmp_path, "\n".join(lines) + "\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert len(line) <= 200
    # The warning is whole: finding AND the action it names.
    assert "⚠ epic-2: stories all done — epic still in-progress" in line
    assert "roll up to done + run the retro" in line
    # and the parts that did not fit are counted, not implied away.
    assert "… (+2 more entries)" in line
    assert not line.endswith("epic …")


def test_sprint_line_leading_warnings_survive_a_wide_board(tmp_path):
    lines = ["development_status:"]
    lines += [f"  1-{i}-story-{i}: in-progress" for i in range(1, 9)]
    lines += [f"  1-{i}-story-{i}: review" for i in range(11, 16)]
    lines += ["  2-1-hero: done", "  epic-2: in-progress",
              "  3-1-a: done", "  epic-3: in-progress"]
    _write_sprint(tmp_path, "\n".join(lines) + "\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert len(line) <= 200
    # Both discrepancies lead, so neither is behind the count of dropped parts.
    assert line.startswith("sprint: ⚠ epic-2:")
    assert "⚠ epic-3:" in line
    assert line.count("roll up to done") == 2
    assert "… (+3 more entries)" in line


def test_sprint_line_that_fits_has_no_remainder_marker(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  1-1-login: in-progress\n"
                  "  1-2-out: done\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "…" not in line and "more" not in line


def test_sprint_line_counts_the_stories_a_status_group_withholds(tmp_path):
    """E-211: live on this tree, sixteen done stories read
    `16 done (1-1-…, 10-1-…, 11-1-…, …)` — a bare ellipsis, so thirteen were
    indistinguishable from one, on the line every session opener injects."""
    _write_sprint(tmp_path,
                  "development_status:\n"
                  + "\n".join(f"  1-{i}-story-{i}: done" for i in range(1, 17))
                  + "\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "16 done (" in line
    assert "(+13 more stories)" in line
    assert ", …)" not in line


def test_sprint_line_prints_a_small_status_group_whole(tmp_path):
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  1-1-a: done\n"
                  "  1-2-b: done\n"
                  "  1-3-c: done\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert "3 done (1-1-a, 1-2-b, 1-3-c)" in line
    assert "more" not in line


def test_sprint_line_keeps_the_identity_of_a_lone_oversized_part(tmp_path):
    """A giant single key keeps its status and prefix, not just the status name.

    The word-boundary cut landed right after `in-progress:`, so the line named
    no story at all (`sprint: in-progress…`).
    """
    long_key = "9-1-" + "slug" * 60
    _write_sprint(tmp_path,
                  "development_status:\n"
                  f"  {long_key}: in-progress\n"
                  "  1-1-a: done\n")
    line = state.format_sprint_line(state.sprint_summary(tmp_path))
    assert len(line) <= 200
    assert line.endswith("; … (+1 more entry)")
    first = line.split(";")[0]
    assert first.startswith("sprint: in-progress: 9-1-")
    assert first.endswith("…")


# --- stop.py delegation ---------------------------------------------------------

def test_stop_in_progress_scan_uses_the_same_parser(tmp_path, monkeypatch):
    """stop's stale-safety wraps state.sprint_summary — same keys, same file."""
    import importlib
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    from modules import stop as stop_mod
    importlib.reload(stop_mod)
    _write_sprint(tmp_path,
                  "development_status:\n"
                  "  1-2-login: in-progress\n"
                  "  1-3-out: done\n"
                  "  epic-1: in-progress\n")
    assert stop_mod._in_progress_stories(str(tmp_path)) == ["1-2-login"]
    # The epic key must never surface as a story (the mailjs mis-read).
    assert "epic-1" not in stop_mod._in_progress_stories(str(tmp_path))


def test_stop_stale_leftover_still_ignored_after_delegation(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    from modules import stop as stop_mod
    importlib.reload(stop_mod)
    _write_sprint(tmp_path, "development_status:\n  1-2-login: in-progress\n")
    old = time.time() - 3600
    os.utime(tmp_path / "docs/development/native/sprint-status.yaml", (old, old))
    log = tmp_path / ".metodoloji/logs/hook-audit.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('{"type": "session_start", "timestamp": ' + str(time.time()) + "}\n",
                   encoding="utf-8")
    assert stop_mod._in_progress_stories(str(tmp_path)) == []


# --- record_files: one answer to "is this file a record?" ----------------------
# The write gate reads a filename as a record only under `record_id_of_stem`
# (uppercase kind prefix, digits, optional title slug). Recall used the
# permissive id reader on stems, so it could hand back a file the gate never
# protected — a lowercase `e-001.md` or `notes-1.md` — and a second file for the
# same id could be created behind the duplicate check.

def test_record_files_reads_a_slug_and_an_unpadded_id_as_one_record(tmp_path):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-009-gate.md").write_text("x", encoding="utf-8")
    assert state.record_files(tmp_path, "E-9", ("docs/experiments",)) == [
        exp / "E-009-gate.md"]


def test_record_files_ignores_a_stem_the_write_gate_does_not_read_as_a_record(tmp_path):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-001.md").write_text("x", encoding="utf-8")
    (exp / "e-002.md").write_text("x", encoding="utf-8")
    (exp / "notes-3.md").write_text("x", encoding="utf-8")
    assert state.record_files(tmp_path, "E-001", ("docs/experiments",)) == [
        exp / "E-001.md"]
    assert state.record_files(tmp_path, "E-002", ("docs/experiments",)) == []
    assert state.record_files(tmp_path, "NOTES-3", ("docs/experiments",)) == []
