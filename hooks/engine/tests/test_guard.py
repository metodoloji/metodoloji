"""Tests for hooks/engine/modules/guard.py — gate record checks + story validation."""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.guard import (  # noqa: E402
    _check_gate_records,
    _find_done_stories_without_qr,
    _parse_experiment_refs,
    _parse_ac_metadata,
)


def _make_project(stories=(), records=()):
    """Create a temp project tree with stories and records.

    records is a list of (record_key, story_key) tuples; each record DECLARES the
    story it covers with the canonical `| Story | <key> |` row (what
    scripts/create-qr-record.py writes) — the gate matches that declaration, not
    any mention of the key in the record's body.
    """
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    for key, status in stories:
        (root / "docs/development/stories" / f"{key}.md").write_text(
            f"## Story: {key}\n- **Status:** {status}\n", encoding="utf-8")
    for rec_key, story_key in records:
        (root / "docs/quality" / f"{rec_key}.md").write_text(
            f"# Quality Record: {rec_key}\n\n| Field | Value |\n|------|-------|\n"
            f"| Story | {story_key} |\n| Status | APPROVED |\n", encoding="utf-8")
    return td, root


# --- hermetic commit-time fixture (TD-015) -------------------------------------
# The scope-coverage mirror reads its file set from `git -C <root> diff/ls-files`
# and its scopes from `<root>/docs/experiments/E-*.md`. Reading the plugin's own
# working tree made these tests a property of the developer's checkout: they
# passed only on a clean tree, so any uncommitted edit reported a false miss —
# and a genuine scope regression hid behind that noise. The fixture is its own
# git repo, so the verdict depends on nothing outside it.

SCOPE_FIXTURE_KEY = "scope-fixture-key"
SCOPE_FIXTURE_PROBE = "lib/scope_probe_fake.py"
SCOPE_FIXTURE_EDITED = "lib/baseline_fixture.py"


def _fixture_git(args, cwd):
    """git in the fixture with an inline identity (never global config)."""
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        stdin=subprocess.DEVNULL)


def _write_approved_scope_record(root, scope, did="E-001"):
    """An APPROVED record whose genuine token binds `scope` — no measurement run.

    The token is the gate's own HMAC computed with the key this module exports
    (`METODOLOJI_GATE_KEY`), so the record verifies without touching the developer's
    real gate key, and a record is exactly what the mirror reads.
    """
    gate_scripts = (Path(__file__).resolve().parents[3]
                    / "skills" / "research-experiment" / "scripts")
    if str(gate_scripts) not in sys.path:
        sys.path.insert(0, str(gate_scripts))
    import run_experiment as gate_mod
    claim = "fixture_metric >= 0.9"
    tok = gate_mod.gate_token(claim, 1.0, did,
                              SCOPE_FIXTURE_KEY.encode("utf-8"))
    rec = root / "docs" / "experiments" / f"{did}-scope-fixture.md"
    rec.write_text(
        f"## Experiment: {did} — scope fixture\n"
        "- **Status:** completed\n"
        "- **Theory:** hermetic scope-coverage fixture\n"
        f'- **Hypothesis:** H-001: "{claim}"\n'
        f"- **Measurement Metrics:** {claim}\n"
        "- **Experiment Design:** test fixture\n"
        f"- **Code Scope:** {scope}\n"
        "- **Raw Results:** measured=1.0; n=35\n"
        "- **Uncertainty:** none\n"
        "- **Metric:** consistent\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{claim}" {tok}\n'
        "- **Next Step:** Proceed to Code\n",
        encoding="utf-8")
    return rec


def _scope_repo(tmp_path, monkeypatch, scope=None, probe=SCOPE_FIXTURE_PROBE,
                edit_tracked=False):
    """A commit-time repo fixture: baseline commit + a deterministic edit set.

    scope: the Code Scope of an APPROVED record to plant (None -> no record at
           all, so every edit is uncovered).
    probe: path of an untracked edit to plant (None -> a clean tree).
    edit_tracked: also modify a tracked file after the baseline commit.
    """
    monkeypatch.setenv("METODOLOJI_GATE_KEY", SCOPE_FIXTURE_KEY)
    root = tmp_path / "scope-repo"
    (root / "docs" / "experiments").mkdir(parents=True)
    (root / "lib").mkdir(parents=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    (root / SCOPE_FIXTURE_EDITED).write_text("# baseline\n", encoding="utf-8")
    _fixture_git(["init", "-q"], root)
    _fixture_git(["add", "-A"], root)
    _fixture_git(["-c", "user.email=fixture@example.invalid",
                  "-c", "user.name=fixture", "commit", "-q", "-m", "baseline"],
                 root)
    if edit_tracked:
        (root / SCOPE_FIXTURE_EDITED).write_text("# baseline\n# edited\n",
                                                 encoding="utf-8")
    if probe:
        target = root / probe
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# probe\n", encoding="utf-8")
    if scope is not None:
        _write_approved_scope_record(root, scope)
    return root


def test_gate_ir_missing_denies():
    td, root = _make_project(stories=[("S-001", "done")])
    try:
        res = _check_gate_records(td.name, "git commit blocked")
        assert res["decision"] == "deny"
        assert "Implementation Readiness" in res["reason"]
    finally:
        td.cleanup()


def test_gate_qr_missing_denies():
    td, root = _make_project(stories=[("S-001", "done")])
    try:
        (root / "docs/development/IR-001.md").write_text("# IR\nready", encoding="utf-8")
        res = _check_gate_records(td.name, "git commit blocked")
        assert res["decision"] == "deny"
        assert "Quality Record" in res["reason"]
    finally:
        td.cleanup()


def test_qr_remedy_names_the_real_plugin_script_and_story():
    """E-029: the QR remedy runs where it is printed.

    The gate runs in a TARGET project, which does not ship the plugin's
    `scripts/` tree, so `python3 scripts/create-qr-record.py` fails with "No
    such file" exactly where the gate tells the operator to run it (the E-028
    Known Gap). The remedy must point at the engine's own plugin root and name
    the story file the operator actually has — not a literal `S-XXX`.
    """
    from modules import config
    td, root = _make_project(stories=[("S-001", "done")])
    try:
        (root / "docs/development/IR-001.md").write_text("# IR\nready",
                                                          encoding="utf-8")
        res = _check_gate_records(td.name, "git commit blocked")
        assert res["decision"] == "deny"
        script = config._METHODOLOGY_ROOT / "scripts" / "create-qr-record.py"
        assert str(script) in res["reason"], res["reason"]
        assert script.is_file(), "the remedy names a script that does not exist"
        assert "docs/development/stories/S-001.md" in res["reason"], res["reason"]
        assert "S-XXX" not in res["reason"], "placeholder path leaked: " + res["reason"]
    finally:
        td.cleanup()


def test_story_write_remedies_name_runnable_scripts():
    """E-029: the story-write remedies resolve to existing plugin scripts.

    Both the QR and the methodology-record remedy are printed while the guard
    runs in a target project; each must name a file that exists in the plugin
    install (so it runs as written), not a cwd-relative `scripts/…` path.
    """
    from modules import config
    from modules.guard import _validate_methodology_chain
    td, root = _make_project(stories=[])
    try:
        ok, reason = _validate_methodology_chain(
            "## Story: S-001\n- **Status:** done\n",
            "docs/development/stories/S-001.md", td.name)
        assert ok is False
        for rel in ("scripts/create-qr-record.py",
                    "scripts/create-methodology-record.py"):
            script = config._METHODOLOGY_ROOT / rel
            assert str(script) in reason, reason
            assert script.is_file(), f"remedy names a missing script: {script}"
        assert "python3 scripts/" not in reason
    finally:
        td.cleanup()


def test_plugin_script_cmd_anchors_at_the_plugin_root():
    """E-029: every plugin-script remedy goes through the anchored helper."""
    from modules import config
    from modules.guard import _plugin_script_cmd
    cmd = _plugin_script_cmd("scripts/create-qr-record.py", "--story", "x.md")
    assert cmd.startswith("python3 ")
    assert str(config._METHODOLOGY_ROOT / "scripts" / "create-qr-record.py") in cmd
    assert cmd.endswith("--story x.md")


def test_no_remedy_uses_a_bare_plugin_script_path():
    """E-029 contract: no engine/gate remedy may print `python3 scripts/<x>`.

    That form cannot be found in a target project (which has no `scripts/`
    tree); every recorded remedy must be anchored at the plugin root so the
    operator can run it as printed.
    """
    root = Path(__file__).resolve().parents[3]
    checked = [root / "hooks" / "engine" / "modules" / "guard.py",
               root / "skills" / "research-experiment" / "scripts"
               / "run_experiment.py"]
    for src_path in checked:
        src = src_path.read_text(encoding="utf-8", errors="replace")
        assert "python3 scripts/" not in src, (
            f"{src_path.name} prints a cwd-relative plugin-script remedy")
        assert "python3 run_experiment.py" not in src, (
            f"{src_path.name} prints a bare run_experiment.py remedy")


def test_emitted_remedies_are_plugin_rooted():
    """E-037: an emitted remedy naming run_experiment.py must be ROOTED.

    A real consuming-project session (2026-10-12) printed
    `run_experiment.py --record …` (bare name) and
    `python3 skills/research-experiment/scripts/run_experiment.py
    --amend-plan …` (project-relative) from the guard's deny text: neither
    path exists in the target project, so the remedy died where it was
    printed — E-029's class on the shapes its two-literal pin could not
    see. Every EMITTED string (AST: constants inside JoinedStrs, docstrings
    excluded) that names the gate script must build its command through
    `_plugin_script_cmd`, so no future message shape can reintroduce a dead
    instruction.
    """
    import ast
    root = Path(__file__).resolve().parents[3]
    # E-038: derive the list from the filesystem — the E-037 tuple was
    # hand-maintained and never contained plan.py/config.py, so the very
    # narrow-surface class this test closes could regrow behind a whitelist.
    module_paths = sorted((root / "hooks" / "engine" / "modules").glob("*.py"))
    assert module_paths, "no engine modules found to scan"
    violations = []
    for path in module_paths:
        name = path.name
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstring_lines = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                body = node.body
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    docstring_lines.update(range(body[0].lineno,
                                                 body[0].end_lineno + 1))
        # Constants the tree proves are NOT emitted text: the script argument
        # handed TO the plugin-cmd helpers (guard's _plugin_script_cmd, the
        # utils plugin_script_cmd they wrap, and the shared root-carrying
        # plugin_project_cmd/_project_cmd helpers routed through them), and
        # Path-division operands (`gate_scripts / "run_experiment.py"` — a
        # filesystem probe).
        _HELPERS = {"_plugin_script_cmd", "plugin_script_cmd",
                    "plugin_project_cmd", "_project_cmd"}
        allowed = set()
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and getattr(node.func, "id", "") in _HELPERS):
                for sub in ast.walk(node):
                    allowed.add(id(sub))
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                for sub in ast.walk(node):
                    allowed.add(id(sub))

        def scan(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if ("run_experiment.py" in node.value
                        and node.lineno not in docstring_lines
                        and id(node) not in allowed):
                    violations.append(
                        f"{name}:{node.lineno}: bare run_experiment.py in an "
                        f"emitted string")
                return
            if isinstance(node, ast.JoinedStr):
                rooted = any(
                    isinstance(part, ast.FormattedValue)
                    and isinstance(part.value, ast.Call)
                    and getattr(part.value.func, "id", "") in _HELPERS
                    for part in node.values)
                if not rooted and any(
                        isinstance(part, ast.Constant)
                        and "run_experiment.py" in str(part.value)
                        for part in node.values):
                    violations.append(
                        f"{name}:{node.lineno}: run_experiment.py not routed "
                        f"through _plugin_script_cmd")
                return  # the JoinedStr is decided; do not descend into parts
            for child in ast.iter_child_nodes(node):
                scan(child)

        scan(tree)
    assert not violations, violations


def test_gate_allow_when_records_present():
    td, root = _make_project(stories=[("S-001", "done")],
                             records=[("QR-001", "S-001")])
    try:
        (root / "docs/development/IR-001.md").write_text("# IR\nready", encoding="utf-8")
        res = _check_gate_records(td.name, "git commit blocked")
        assert res["decision"] == "allow"
    finally:
        td.cleanup()


def test_deploy_requires_pr():
    td, root = _make_project(stories=[("S-001", "done")],
                             records=[("QR-001", "S-001")])
    try:
        (root / "docs/development/IR-001.md").write_text("# IR\nready", encoding="utf-8")
        res = _check_gate_records(td.name, "Deploy blocked", include_pr=True)
        assert res["decision"] == "deny"
        assert "Production Readiness" in res["reason"]
        # adding PR (referencing the story) makes deploy pass
        (root / "docs/development/PR-001.md").write_text(
            "# Production Readiness: PR-001\n\n- **Stories:** S-001\n- **Status:** READY\n",
            encoding="utf-8")
        res2 = _check_gate_records(td.name, "Deploy blocked", include_pr=True)
        assert res2["decision"] == "allow"
    finally:
        td.cleanup()


def test_find_done_stories_without_qr():
    td, root = _make_project(stories=[("S-001", "done"), ("S-002", "in-progress")])
    try:
        missing = _find_done_stories_without_qr(td.name)
        assert "S-001" in missing
        assert "S-002" not in missing  # not done
    finally:
        td.cleanup()


def test_parse_experiment_refs():
    content = """---
id: S-001
experiment_refs:
  - id: E-001
    scope: src/**
    status: APPROVED
---
## Story
"""
    refs = _parse_experiment_refs(content)
    assert len(refs) == 1
    assert refs[0]["id"] == "E-001"
    assert refs[0]["status"] == "APPROVED"


def test_parse_experiment_refs_empty():
    assert _parse_experiment_refs("## Story\nNo frontmatter") == []


def test_parse_ac_metadata():
    content = """## Acceptance Criteria
- [AC-001] **Given** X **When** Y **Then** Z
  - Experiment: E-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: curl http://x
- [AC-002] **Given** X **When** Y **Then** Z
  - Experiment: —
  - Type: user-evaluable
  - Measured: false
  - Verify: manual
  - [HYPOTHESIS]
"""
    acs = _parse_ac_metadata(content)
    assert len(acs) == 2
    assert acs[0]["id"] == "AC-001"
    assert acs[0]["text"] == "[AC-001] **Given** X **When** Y **Then** Z"
    assert acs[0]["experiment"] == "E-001"
    assert acs[0]["type"] == "agent-verifiable"
    assert acs[1]["is_hypothesis"] is True


def test_parse_ac_metadata_no_section():
    assert _parse_ac_metadata("no ac here") == []


def test_parse_task_ac_refs():
    from modules.guard import _parse_task_ac_refs
    content = """## Technical Tasks
- [ ] implement login AC: AC-001
- [x] fix bug AC: AC-002 AC: AC-003
  - nested subtask AC: AC-999 (not a top-level task)
"""
    tasks = _parse_task_ac_refs(content)
    # Only top-level '- [ ]' / '- [x]' lines are captured; indented subtasks are not.
    assert len(tasks) == 2
    assert tasks[0]["ac_refs"] == ["AC-001"]
    assert tasks[1]["ac_refs"] == ["AC-002", "AC-003"]


def test_h3_review_findings_below_tasks_are_not_technical_tasks():
    """A `### Review Findings` block is not part of Technical Tasks.

    Real session: findings were written as `- [ ]` bullets under an H3 heading
    inside the story. The section regex stopped only at `##`, walked straight
    through the heading, and reported 22 "Task without AC reference" denials —
    the agent silenced them by demoting the heading. Any heading ends a section.
    """
    from modules.guard import _parse_task_ac_refs, _validate_story_metadata
    content = ("## Story: S-001\n"
               "## Acceptance Criteria\n"
               "- [AC-001] Given X When Y Then Z\n"
               "  - Type: agent-verifiable\n"
               "  - Measured: true\n"
               "  - Verify: pytest\n"
               "## Technical Tasks\n"
               "- [ ] implement login AC: AC-001\n"
               "### Review Findings\n"
               "- [ ] B-1: bridge token is never read\n"
               "- [ ] E-2: password change keeps bridge tokens\n"
               "## Definition of Done\n"
               "- [ ] DoD-001 Verify: pytest\n")
    tasks = _parse_task_ac_refs(content)
    assert len(tasks) == 1
    assert tasks[0]["ac_refs"] == ["AC-001"]
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_h3_findings_below_dod_do_not_leak_dod_items():
    """The DoD section ends at any heading, not only at `##`."""
    from modules.guard import _validate_story_metadata
    content = ("## Story: S-001\n"
               "## Acceptance Criteria\n"
               "- [AC-001] Given X When Y Then Z\n"
               "  - Type: agent-verifiable\n"
               "  - Measured: true\n"
               "  - Verify: pytest\n"
               "## Technical Tasks\n- [ ] task AC: AC-001\n"
               "## Definition of Done\n"
               "- [ ] DoD-001 Verify: pytest\n"
               "### Review Findings\n"
               "- [ ] DoD-999 finding without a check\n")
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_validate_story_metadata_missing_fields():
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Acceptance Criteria
- [AC-001] Given X When Y Then Z
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is False
    assert "missing Type field" in reason


def test_task_quote_is_bounded_on_a_boundary_not_mid_word():
    """E-193: the denial quoted the task with `[:60] + "..."`, so a live reason
    read `…docs/planning/implementation-rea...` — cut mid-word, dropping the AC
    id or gate token that followed. The quote now uses the shared cutter: the
    cut lands on a boundary, a token stays whole or disappears, and `…` marks
    the elision. A quote that fits prints verbatim, without a fake ellipsis."""
    from modules.guard import _validate_story_metadata
    token = "GATE-OK-E-192-02810bde1da438c02f9d1bafa129ba50"
    long_task = ("- [ ] wire the release path "
                 "docs/planning/implementation-readiness-report.md "
                 f"({token}) into the gate")
    short_task = "- [ ] second task with E-900 ref → AC-901"
    content = ("## Story: S-001\n## Technical Tasks\n"
               f"{long_task}\n{short_task}\n## Acceptance Criteria\n"
               "- [AC-001] Given X When Y Then Z\n")
    valid, reason = _validate_story_metadata(content)
    assert valid is False
    assert "implementation-rea…" not in reason        # no mid-word cut
    assert "implementation-rea..." not in reason      # old bare-dots cut gone
    assert "implementation-readi" not in reason       # path dropped whole
    assert "release path…" in reason                  # cut on a boundary, marked
    assert token[:20] not in reason                   # token never half
    assert short_task in reason                       # fits: verbatim, no "…"
    assert "AC-901..." not in reason


def test_dod_issue_quotes_are_bounded_the_same_way():
    """The DoD details share guard's message family, so they share the cutter."""
    from modules.utils import dod_issues
    issues = dod_issues("- [ ] ship the release bundle docs/planning/"
                        "implementation-readiness-report.md without identifier\n")
    assert issues
    assert all("implementation-rea" not in issue for issue in issues)
    assert all(issue.endswith("…") for issue in issues)
    assert all("bundle…" in issue for issue in issues)


def test_metadata_denial_names_the_issues_it_hid():
    """E-195: `"; ".join(issues[:5])` printed five of twenty-four with no sign
    of the rest, so a blocked write read fully explained. The remainder is now
    counted."""
    from modules.guard import _validate_story_metadata
    acs = "\n".join(f"- [AC-{i:03d}] Given X When Y Then Z" for i in range(1, 9))
    content = ("## Story: S-001\n## Technical Tasks\n- [ ] task one → AC-001\n"
               f"## Acceptance Criteria\n{acs}\n")
    valid, reason = _validate_story_metadata(content)
    assert valid is False
    shown = reason.count(": missing")
    hidden = int(reason.rsplit("(+", 1)[1].split(" ", 1)[0])
    assert shown == 5                       # the visible bound is unchanged
    assert hidden >= 19                     # 8 ACs x 3 fields, all named as hidden
    assert reason.endswith("more issues)")


def test_issue_summary_counts_the_remainder():
    from modules.utils import issue_summary
    assert issue_summary(["a", "b"], 5) == "a; b"            # nothing hidden
    assert issue_summary([f"i{n}" for n in range(5)], 5) == "i0; i1; i2; i3; i4"
    assert issue_summary([f"i{n}" for n in range(6)], 5) == \
        "i0; i1; i2; i3; i4; … (+1 more issue)"
    assert issue_summary([f"i{n}" for n in range(9)], 3).endswith("(+6 more issues)")


def test_validate_story_metadata_ok():
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
---
experiment_refs:
  - id: E-001
    status: APPROVED
---
## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Experiment: E-001
  - Type: agent-verifiable
  - Measured: true
  - Verify: curl http://x
## Technical Tasks
- [ ] do it AC: AC-001
## Definition of Done
- [ ] DoD-001 Verify: manual
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_validate_story_metadata_dod_verify_on_next_line():
    """DoD Verify may live on the indented sub-line of a checkbox item."""
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Type: agent-verifiable
  - Measured: true
  - Verify: manual
## Technical Tasks
- [ ] do it AC: AC-001
## Definition of Done
- [ ] DoD-001: All ACs satisfied (AC: AC-001)
  - Verify: pytest tests/
  - Evidence: test output
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_validate_story_metadata_dod_token_item_verify_on_next_line():
    """Template-style token items (- [DoD-001] …) with sub-line Verify pass."""
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Definition of Done
- [DoD-001] All acceptance criteria met (AC: AC-001)
  - Verify: pytest tests/
- [DoD-002] Code review done and approved
  - Verify: QR-001 record exists
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_validate_story_metadata_dod_ignores_table_rows():
    """Story-mode DoD validation does not treat QR-style markdown tables as
    DoD items (that format belongs to QR records; audit checks it instead)."""
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Definition of Done
- [ ] DoD-001 Verify: manual
| DoD-002 | ✅ passed | curl output | 2026-08-20 |
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


def test_validate_story_metadata_dod_missing_verify():
    """A DoD item with no inline or sub-line Verify field is flagged."""
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Definition of Done
- [ ] DoD-001: All ACs satisfied (AC: AC-001)
  - Evidence: test output
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is False
    assert "missing Verify field" in reason


def test_validate_story_metadata_dod_token_item_missing_verify():
    """Template-style token item without any Verify field is flagged."""
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Definition of Done
- [DoD-001] All acceptance criteria met (AC: AC-001)
- [DoD-002] Code review done and approved
  - Verify: QR-001 record exists
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is False
    assert "missing Verify field" in reason


def test_validate_story_metadata_dod_prose_mention_is_not_an_item():
    """A DoD bullet that only MENTIONS an id is prose, not a malformed item.

    E-245: the parser tested the id anywhere in the line, so a note such as
    "…DoD-001 points at that token" became an item without a Verify field and
    blocked a story write. Identity is the LEADING id, after the bullet.
    """
    from modules.guard import _validate_story_metadata
    content = """## Story: S-001
## Definition of Done
- [DoD-001] All acceptance criteria met (AC: AC-001)
  - Verify: pytest -q
- **Renumbering note:** the record was renamed; DoD-001 points at that token.
"""
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason

def test_validate_story_metadata_hypothesis_skips_experiment():
    from modules.guard import _validate_story_metadata
    content = """## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Experiment: —
  - Type: user-evaluable
  - Measured: false
  - Verify: manual
  - [HYPOTHESIS]
"""
    # With no experiment_refs and a [HYPOTHESIS] AC, the missing Experiment
    # field is not flagged.
    valid, reason = _validate_story_metadata(content)
    assert valid is True, reason


_HYP_STORY = """## Story: S-002
- **Status:** review

## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Experiment: —
  - Type: user-evaluable
  - Measured: false
  - Verify: manual
  - [HYPOTHESIS]

## Definition of Done
- [DoD-001] Done
  - Verify: manual
"""


_MIRROR_RECORD = """# Methodology Record: S-042

| Field | Value |
|------|-------|
| Status | review |
| Rigor Tier | 3 |
| Native Story | docs/development/stories/S-037.md |

## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Experiment: —
  - Type: user-evaluable
  - Measured: false
  - Verify: manual

## Definition of Done
- [DoD-001] Done
  - Verify: manual
"""


def _mirror_record_project(tmp_path: Path, record: str) -> None:
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-037.md").write_text(_HYP_STORY.replace("S-002", "S-037"),
                                      encoding="utf-8")
    (stories / "S-042.md").write_text(record, encoding="utf-8")


def test_commit_gate_does_not_validate_a_mirror_record_as_a_story(tmp_path):
    """A generated record owns no AC/orphan obligations of its own: its ACs are
    COPIES of the native story's, and the native carries the experiment links.

    Measured on cloud-mail: a commit was denied for `S-048` (a methodology
    record mirroring `S-047`) because the record's copied ACs had no
    `Experiment:` field, although the native pair was complete.
    """
    from modules.guard import _check_all_stories_quality
    _mirror_record_project(tmp_path, _MIRROR_RECORD)
    res = _check_all_stories_quality(str(tmp_path), "git commit blocked")
    assert res["decision"] == "allow", res


def test_commit_gate_still_validates_a_record_with_no_native(tmp_path):
    """The control: an orphan record that mirrors nothing is still a draft of
    its own and must keep being validated (no blanket record exemption)."""
    from modules.guard import _check_all_stories_quality
    _mirror_record_project(
        tmp_path, _MIRROR_RECORD.replace(
            "| Native Story | docs/development/stories/S-037.md |\n", ""))
    res = _check_all_stories_quality(str(tmp_path), "git commit blocked")
    assert res["decision"] == "deny", res


def test_hypothesis_story_is_not_an_orphan():
    """E-031: the documented [HYPOTHESIS] opt-out must hold at COMMIT time too.

    `_validate_story_metadata` (write time) treats `[HYPOTHESIS]` as "an
    explicit opt-out from the Experiment field requirement", but
    `_orphan_story_reason` read the raw text and filtered `Experiment: —` out —
    so a story whose ACs are all hypotheses passed the write gate and was
    denied at commit as an orphan (observed session: S-002 stuck on "the
    methodology's approved hypothesis exception").
    """
    from modules.guard import _orphan_story_reason
    assert _orphan_story_reason(_HYP_STORY) == ""


def test_unlinked_non_hypothesis_ac_is_still_an_orphan():
    """The fix must not weaken the orphan rule: a bare `Experiment: —` AC is one."""
    from modules.guard import _orphan_story_reason
    orphan = _HYP_STORY.replace("  - [HYPOTHESIS]\n", "")
    assert _orphan_story_reason(orphan), "an unlinked, non-hypothesis AC is an orphan"


def test_write_and_commit_gates_agree_on_a_hypothesis_story():
    """E-031: one parser, both gates — the two verdicts must agree."""
    from modules.guard import (_validate_story_metadata,
                               _check_all_stories_quality)
    valid, why = _validate_story_metadata(_HYP_STORY)
    assert valid is True, why
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/stories/S-002.md").write_text(_HYP_STORY,
                                                             encoding="utf-8")
    try:
        res = _check_all_stories_quality(td.name, "git commit blocked")
        reason = res.get("reason", "")
        assert "experiment validation failed" not in reason, reason
    finally:
        td.cleanup()


def test_a_draft_elsewhere_does_not_block_an_unrelated_commit():

    """Commit-time story quality is scoped to the commit.

    Live session: S-002 was still `ready-for-dev` with tasks that had no
    `AC:` references yet; every commit of finished S-001 work was denied for
    eight rounds. A draft outside the commit is skipped, while the write gate
    keeps refusing the same draft when it is written.
    """
    from modules.guard import (_validate_story_metadata,
                               _check_all_stories_quality)
    draft = ("# Methodology Record: S-002\n\n- **Status:** ready-for-dev\n\n"
             "## Acceptance Criteria\n- [AC-001] Given X When Y Then Z\n"
             "  - Type: agent-verifiable\n  - Measured: false\n"
             "  - Verify: pending\n  - [HYPOTHESIS]\n\n"
             "## Technical Tasks\n- [ ] draft task with no AC reference yet\n")
    # Strict (write-time) view still refuses the draft.
    valid, why = _validate_story_metadata(draft)
    assert valid is False and "Task without AC reference" in why

    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/stories/S-002.md").write_text(draft, encoding="utf-8")
    try:
        res = _check_all_stories_quality(td.name, "git commit blocked",
                                         changed_paths=set())
        assert res.get("decision") == "allow", res
        # Staged draft is part of the commit, so it is validated strictly.
        staged = {"docs/development/stories/S-002.md"}
        res = _check_all_stories_quality(td.name, "git commit blocked",
                                         changed_paths=staged)
        assert res.get("decision") == "deny", res
    finally:
        td.cleanup()


def test_commit_paths_counts_staged_and_tracked_edits_only(tmp_path):
    """The scope handed to story quality: staged files + tracked edits, no
    untracked ones (they are not in the commit unless `git add`-ed)."""
    import subprocess
    from modules.quality_gate import _commit_paths
    assert _commit_paths(str(tmp_path)) is None      # not a git repo
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True,
                   stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "--allow-empty", "-qm", "init"], cwd=tmp_path,
                   check=True, stdin=subprocess.DEVNULL)
    (tmp_path / "tracked.txt").write_text("a", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp_path, check=True,
                   stdin=subprocess.DEVNULL)
    (tmp_path / "staged.txt").write_text("b", encoding="utf-8")
    subprocess.run(["git", "add", "staged.txt"], cwd=tmp_path, check=True,
                   stdin=subprocess.DEVNULL)
    (tmp_path / "draft.txt").write_text("c", encoding="utf-8")
    (tmp_path / "tracked.txt").write_text("a2", encoding="utf-8")
    assert _commit_paths(str(tmp_path)) == {"tracked.txt", "staged.txt"}


def test_is_git_commit():
    from modules.guard import _is_git_commit
    assert _is_git_commit("git commit -am 'x'") is True
    assert _is_git_commit("git commit --amend") is True
    assert _is_git_commit("git status") is False
    assert _is_git_commit("ls") is False


def test_find_done_stories_without_ir():
    from modules.guard import _find_done_stories_without_ir
    td, root = _make_project(stories=[("S-001", "done")])
    try:
        missing = _find_done_stories_without_ir(td.name)
        assert "S-001" in missing
        (root / "docs/development").mkdir(exist_ok=True)
        (root / "docs/development/IR-001.md").write_text("# IR\n", encoding="utf-8")
        assert _find_done_stories_without_ir(td.name) == []
    finally:
        td.cleanup()


def _mirror_fixture(qr_story):
    """A done native story + its mirrored done methodology record + one QR."""
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development/native").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/native/1-2-resolve-cyan-accent-alias.md").write_text(
        "# Story: 1-2-resolve-cyan-accent-alias\n"
        "- **Story key:** 1-2-resolve-cyan-accent-alias\n- **Status:** done\n",
        encoding="utf-8")
    (root / "docs/development/stories/S-002.md").write_text(
        "# Methodology Record: S-002\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Story Title | Resolve cyan alias |\n"
        "| Native Story | docs/development/native/"
        "1-2-resolve-cyan-accent-alias.md |\n", encoding="utf-8")
    (root / "docs/quality/QR-002.md").write_text(
        "# Quality Record: QR-002\n\n| Field | Value |\n|------|-------|\n"
        f"| Story | {qr_story} |\n| Status | APPROVED |\n", encoding="utf-8")
    return td, root


def test_qr_declaring_the_methodology_record_covers_the_native_story():
    """E-032: the native<->methodology mirror hop must work in BOTH directions.

    A generated methodology record and its native story are ONE work unit. The
    gate already let a QR that declares the NATIVE story cover the generated
    record; the reverse — a QR that declares the METHODOLOGY record (`| Story |
    S-002 |`, exactly what `create-qr-record.py` writes) covering the mirrored
    native story — was missing, so a done native story looked unrecorded and
    the observed session's `git commit` was denied on it.
    """
    for decl in ("S-002", "1-2-resolve-cyan-accent-alias"):
        td, root = _mirror_fixture(decl)
        try:
            assert _find_done_stories_without_qr(td.name) == [], (
                f"QR declaring {decl!r} did not cover the mirrored pair")
        finally:
            td.cleanup()


def test_native_story_still_flagged_when_the_qr_is_unrelated():
    """The control: an unrelated QR must not cover the pair (no over-eager hop)."""
    td, root = _mirror_fixture("S-999")
    try:
        assert _find_done_stories_without_qr(td.name), "unrelated QR covered the pair"
    finally:
        td.cleanup()


def test_done_mirror_pair_without_qr_is_denied_once():
    """E-032's Known Gap: when neither name is covered, the done native story
    and its done methodology record are ONE work unit — one denial, not two.

    `_story_key_of` returns the native key for a generated record, so the pair
    used to appear as the same name twice and the gate counted two stories.
    """
    td, root = _mirror_fixture("S-999")
    try:
        assert _find_done_stories_without_qr(td.name) == [
            "1-2-resolve-cyan-accent-alias"]
    finally:
        td.cleanup()


def test_done_mirror_pair_is_counted_once_by_the_ir_gate():
    """The same unit rule holds for IR, the first gate a done tree reaches."""
    from modules.guard import _find_done_stories_without_ir
    td, root = _mirror_fixture("S-999")
    try:
        assert _find_done_stories_without_ir(td.name) == [
            "1-2-resolve-cyan-accent-alias"]
    finally:
        td.cleanup()


def _titled_stem_pair(qr_story, record_story="S-060"):
    """A done `S-060-slug.md` story and the record that mirrors it."""
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    stories = root / "docs/development/stories"
    stories.mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (stories / "S-060-scope-guard-hermeticity.md").write_text(
        "# Story: S-060-scope-guard-hermeticity\n"
        "- **Status:** done\n", encoding="utf-8")
    (stories / "S-019.md").write_text(
        "# Methodology Record: S-019\n\n"
        "| Field | Value |\n|------|-------|\n"
        f"| Status | done |\n| Native Story | {record_story} |\n", encoding="utf-8")
    (root / "docs/quality/QR-019.md").write_text(
        "# Quality Record: QR-019\n\n"
        f"| Story | {qr_story} |\n| Status | APPROVED |\n", encoding="utf-8")
    return td


def test_reverse_mirror_hop_accepts_a_bare_id_for_a_titled_stem():
    """`_declaration_covers` says bare `S-060` covers `S-060-slug.md`; the
    reverse hop must use the same rule or a QR covering the record false-denies
    the native story."""
    td = _titled_stem_pair("S-019")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_reverse_mirror_hop_keeps_an_unrelated_qr_red():
    """The same shape without a covering QR is still one denial for the unit."""
    td = _titled_stem_pair("S-999")
    try:
        assert len(_find_done_stories_without_qr(td.name)) == 1
    finally:
        td.cleanup()


def _record_sorts_before_native(tmp_path):
    """A generated record whose filename sorts BEFORE its native story's."""
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (stories / "S-060-config-alias.md").write_text(
        "# Story: S-060-config-alias\n- **Status:** done\n"
        "- **Rigor Tier:** 3\n", encoding="utf-8")
    (stories / "S-041.md").write_text(
        "# Methodology Record: S-041\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Rigor Tier | 3 |\n"
        "| Native Story | docs/development/stories/S-060-config-alias.md |\n",
        encoding="utf-8")


def test_denial_names_the_native_even_when_the_record_sorts_first():
    """One unit, one name — and it must not depend on filename order.

    With the record sorting first the denial used to read `S-041` (the generated
    record) and `_qr_remedy` then told the operator to create a QR for that
    record, although the QR must declare the story the record mirrors.
    """
    from modules.guard import _qr_remedy
    td = tempfile.TemporaryDirectory()
    _record_sorts_before_native(Path(td.name))
    try:
        missing = _find_done_stories_without_qr(td.name)
        assert missing == ["S-060-config-alias"], missing
        remedy = _qr_remedy(td.name, missing)
        assert "S-060-config-alias.md" in remedy, remedy
        assert "S-041.md" not in remedy, remedy
    finally:
        td.cleanup()


def test_ir_denial_names_the_native_even_when_the_record_sorts_first():
    from modules.guard import _find_done_stories_without_ir
    td = tempfile.TemporaryDirectory()
    _record_sorts_before_native(Path(td.name))
    try:
        assert _find_done_stories_without_ir(td.name) == [
            "S-060-config-alias"]
    finally:
        td.cleanup()


def test_denial_still_names_the_record_when_only_the_record_is_done():
    """The native is `review`, so the record is the denied file: keep its name."""
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/stories/S-060-config-alias.md").write_text(
        "# Story: S-060 — Gate refuses a record\n- **Status:** review\n",
        encoding="utf-8")
    (root / "docs/development/stories/S-041.md").write_text(
        "# Methodology Record: S-041\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n"
        "| Native Story | docs/development/stories/S-060-config-alias.md |\n",
        encoding="utf-8")
    try:
        assert _find_done_stories_without_qr(str(root)) == ["S-041"]
    finally:
        td.cleanup()


def test_reverse_mirror_hop_accepts_the_full_slug_against_a_bare_record_id():
    """One unit, two spellings: the record names the native as bare `S-060`
    while the QR names its full stem. The gate must treat either alias as the
    unit, not match each side literally."""
    td = _titled_stem_pair("S-060-scope-guard-hermeticity")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_reverse_mirror_hop_accepts_a_native_path_against_a_titled_record_id():
    """The mirror image: the record names the full stem and the QR names the
    native's path — still the same unit, so the record must not be denied."""
    td = _titled_stem_pair(
        "docs/development/stories/S-060-scope-guard-hermeticity.md",
        record_story="S-060-scope-guard-hermeticity")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def _declared_key_pair(qr_story):
    """cloud-mail's shipped shape: `S-003.md` declares a Turkish `Story key`
    and the record `S-009.md` mirrors that file."""
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    stories = root / "docs/development/stories"
    stories.mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (stories / "S-003.md").write_text(
        "# Story: S-003 — Parola değişince köprü token'ları da düşer\n\n"
        "- **Status:** done\n- **Rigor Tier:** 3\n"
        "- **Story key:** 1-3-parola-degisince-kopru-tokenlari-da-duser\n"
        "<!-- Methodology record: docs/development/stories/S-009.md -->\n",
        encoding="utf-8")
    (stories / "S-009.md").write_text(
        "# Methodology Record: S-009\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Rigor Tier | 3 |\n"
        "| Native Story | docs/development/stories/S-003.md |\n",
        encoding="utf-8")
    (root / "docs/quality/QR-009.md").write_text(
        "# Quality Record: QR-009\n\n"
        f"| Story | {qr_story} |\n| Status | APPROVED |\n", encoding="utf-8")
    return td


def test_declared_story_key_resolves_through_the_file_stem_to_the_record():
    """`_story_key_of` returns the declared Turkish slug while `_story_units`
    keys the unit on the file's S id. Looking up only the declared key split
    the pair and false-denied the shipped cloud-mail story."""
    td = _declared_key_pair("S-009")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_declared_story_key_stays_red_without_a_covering_qr():
    """The control: the same shape with an unrelated QR is one denial."""
    td = _declared_key_pair("S-999")
    try:
        assert _find_done_stories_without_qr(td.name) == [
            "1-3-parola-degisince-kopru-tokenlari-da-duser"]
    finally:
        td.cleanup()


def test_declared_story_key_is_an_alias_of_the_whole_unit():
    """A QR may name the native's own `Story key`; that alias must cover the
    record too, or the pair is half-covered (native clean, record denied)."""
    td = _declared_key_pair(
        "1-3-parola-degisince-kopru-tokenlari-da-duser")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


_CHAIN_AC = ("\n## Acceptance Criteria\n- [AC-001] Given X When Y Then Z\n"
             "  - Experiment: E-001\n  - Type: agent-verifiable\n"
             "  - Measured: true\n  - Verify: `node test.js`\n")


def _chain_mirror_project(tmp_path, *, qr_story: str) -> tuple[str, str]:
    """A done native + the done record mirroring it + one QR declaring `qr_story`.

    The record's notes quote an unrelated `N-N-slug`, the shape that made the
    chain read the PROSE slug as the record's identity.
    """
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    (tmp_path / "docs" / "quality").mkdir(parents=True)
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    (tmp_path / "docs" / "experiments" / "E-001.md").write_text(
        "# Experiment: E-001\n\n| Field | Value |\n|-------|-------|\n"
        "| Status | approved |\n| Decision | APPROVED |\n", encoding="utf-8")
    (stories / "S-003.md").write_text(
        "# Story: S-003 — Parola\n- **Status:** done\n- **Rigor Tier:** 3\n"
        "- **Story key:** 1-3-parola-degisince\n" + _CHAIN_AC, encoding="utf-8")
    record = (
        "# Methodology Record: S-009\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Rigor Tier | 3 |\n"
        "| Native Story | docs/development/stories/S-003.md |\n" + _CHAIN_AC +
        "\n## Notes\nRegression on 9-9-other-story-slug moved a test path.\n")
    (stories / "S-009.md").write_text(record, encoding="utf-8")
    (tmp_path / "docs" / "quality" / "QR-009.md").write_text(
        f"# Quality Record: QR-009\n\n| Story | {qr_story} |\n"
        "- **Status:** APPROVED\n", encoding="utf-8")
    return record, "docs/development/stories/S-009.md"


def test_chain_reads_a_records_unit_not_a_slug_in_its_prose(tmp_path):
    """The record gate calls the unit covered; the chain must not disagree.

    A record whose notes mention `9-9-other-story-slug` used to be validated as
    a story named after that mention, so a QR that DID cover the unit was not
    found and the commit was denied under a name no file has (E-032's doctrine:
    a slug in prose is a mention, not an identity).
    """
    from modules.guard import _validate_methodology_chain
    record, rel = _chain_mirror_project(tmp_path, qr_story="S-003")
    ok, why = _validate_methodology_chain(record, rel, str(tmp_path))
    assert ok is True, why
    assert _find_done_stories_without_qr(str(tmp_path)) == []


def test_chain_covers_a_record_through_the_native_story_key(tmp_path):
    from modules.guard import _validate_methodology_chain
    record, rel = _chain_mirror_project(
        tmp_path, qr_story="1-3-parola-degisince")
    ok, why = _validate_methodology_chain(record, rel, str(tmp_path))
    assert ok is True, why


def test_chain_still_denies_a_record_with_no_covering_qr(tmp_path):
    """The control: an unrelated QR must not be papered over by the unit hop."""
    from modules.guard import _validate_methodology_chain
    record, rel = _chain_mirror_project(tmp_path, qr_story="S-999")
    ok, why = _validate_methodology_chain(record, rel, str(tmp_path))
    assert ok is False and "no QR record found" in why, why
    assert "9-9-other-story-slug" not in why, why


def test_find_done_stories_without_qr_excludes_templates():
    from modules.guard import _find_done_stories_without_qr
    td, root = _make_project(stories=[("S-001", "done"), ("_template", "done")])
    try:
        # _template.md is not an S-NNN file; only real stories are checked.
        missing = _find_done_stories_without_qr(td.name)
        assert "S-001" in missing
        assert "_template" not in missing
    finally:
        td.cleanup()


# --- SP id matching (numeric, not substring) ----------------------------------
# A story row names its sprint by the id it was planned under (`SP-9`), while
# the record file the sprint-planning close writes is zero-padded
# (`SP-009.md`). The old string match false-denied the padded record; a bare
# substring would have been worse — `SP-12` matched `SP-123`'s name, a
# different sprint entirely. ID equality must be numeric and anchored.


def _sp_project(story_ref, record_names):
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development").mkdir(parents=True, exist_ok=True)
    (root / "docs/development/stories/S-009-foo.md").write_text(
        f"# Story: S-009\nStatus: done\nSprint: {story_ref}\n", encoding="utf-8")
    for name in record_names:
        (root / "docs/development" / name).write_text(
            f"# SP\n{name}\n", encoding="utf-8")
    return td, root


def test_sp_id_matches_zero_padded_record_name():
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-9", ["SP-009.md"])
    try:
        assert _find_done_stories_without_sp(td.name) == []
    finally:
        td.cleanup()


def test_sp_id_does_not_match_a_superset_name():
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-12", ["SP-123.md"])
    try:
        assert "S-009" in _find_done_stories_without_sp(td.name)
    finally:
        td.cleanup()


def test_sp_id_does_not_match_a_different_sprint():
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-9", ["SP-003.md"])
    try:
        assert "S-009" in _find_done_stories_without_sp(td.name)
    finally:
        td.cleanup()


def test_sp_date_named_record_does_not_satisfy_another_sprint_of_the_same_year():
    # A date-named SP record (SP-2026-01-15) shares its leading number with
    # every other sprint of that year. A leading-number-only id match let the
    # November record satisfy a story naming the January sprint, so the SP gate
    # passed with the wrong record and no January record at all (2026-10-01
    # scratch run of sprint-planning).
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-2026-01-15", ["SP-2026-11-02.md"])
    try:
        assert "S-009" in _find_done_stories_without_sp(td.name)
    finally:
        td.cleanup()


def test_sp_date_named_record_matches_its_own_sprint():
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-2026-01-15", ["SP-2026-01-15.md"])
    try:
        assert _find_done_stories_without_sp(td.name) == []
    finally:
        td.cleanup()


def test_sp_date_named_record_matches_zero_padded_segments():
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project("SP-2026-1-5", ["SP-2026-01-05.md"])
    try:
        assert _find_done_stories_without_sp(td.name) == []
    finally:
        td.cleanup()


def _sp_project_with_records(story_ref, records: dict):
    """Like _sp_project but with explicit record NAME -> CONTENT control."""
    import tempfile
    from pathlib import Path
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development/stories/S-009-foo.md").write_text(
        f"# Story: S-009\nStatus: done\nSprint: {story_ref}\n", encoding="utf-8")
    for name, content in records.items():
        (root / "docs/development" / name).write_text(content, encoding="utf-8")
    return td, root


def test_sp_id_does_not_match_a_forward_mention_in_another_record():
    # Sprint 1's record says "SP-002 opens next …". That mention is not sprint
    # 2's record: a story claiming SP-002 must still be denied until SP-002.md
    # exists (2026-10-01 second-sprint run; the shipped records really do carry
    # forward references like "carried to SP-004").
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project_with_records("SP-002", {
        "SP-001.md": "# Sprint: SP-001 — capture\n\n- **Next step:** SP-002 opens on epic-2\n",
    })
    try:
        assert "S-009" in _find_done_stories_without_sp(td.name)
    finally:
        td.cleanup()


def test_sp_id_matches_a_record_whose_heading_names_it():
    # The id may live in the record's own heading instead of its filename
    # (slug-named records). Identity still, not a body mention.
    from modules.guard import _find_done_stories_without_sp
    td, _root = _sp_project_with_records("SP-2", {
        "SP-recall-sprint.md": "# Sprint: SP-002 — recall\n\nbody\n",
    })
    try:
        assert _find_done_stories_without_sp(td.name) == []
    finally:
        td.cleanup()


def test_chain_check_rejects_a_forward_mention_in_another_record():
    from modules.guard import _validate_methodology_chain
    td, root = _sp_project_with_records("SP-002", {
        "SP-001.md": "# Sprint: SP-001 — capture\n\n- **Next step:** SP-002 opens on epic-2\n",
    })
    try:
        story = (root / "docs/development/stories/S-009-foo.md")
        _ok, reason = _validate_methodology_chain(
            story.read_text(encoding="utf-8"),
            "docs/development/stories/S-009-foo.md", td.name)
        assert "no SP record found" in reason
    finally:
        td.cleanup()


def test_chain_check_rejects_a_different_sprint_of_the_same_year():
    # guard._validate_methodology_chain matched the sprint id with a plain
    # substring test, so "SP-2026-01-15" was found "in" the November record's
    # content and the S->SP backreference passed with the wrong record. Both SP
    # matching sites must agree on what "the same sprint" means.
    from modules.guard import _validate_methodology_chain
    td, root = _sp_project("SP-2026-01-15", ["SP-2026-11-02.md"])
    try:
        story = (root / "docs/development/stories/S-009-foo.md")
        ok, reason = _validate_methodology_chain(
            story.read_text(encoding="utf-8"),
            "docs/development/stories/S-009-foo.md", td.name)
        assert ok is False and "SP-2026-01-15" in reason
    finally:
        td.cleanup()


def test_chain_check_accepts_its_own_sprint_record():
    # The fixture's SP record is deliberately bare, so the chain still fails
    # downstream (no IR backreference); what must NOT happen is the "no SP
    # record found" denial — the record named by the story's own id is accepted
    # and the validator moves on to the IR backreference.
    from modules.guard import _validate_methodology_chain
    td, root = _sp_project("SP-2026-01-15", ["SP-2026-01-15.md"])
    try:
        story = (root / "docs/development/stories/S-009-foo.md")
        _ok, reason = _validate_methodology_chain(
            story.read_text(encoding="utf-8"),
            "docs/development/stories/S-009-foo.md", td.name)
        assert "no SP record found" not in reason
        assert "does not reference any Implementation Readiness" in reason
    finally:
        td.cleanup()


def test_story_without_sp_ref_is_skipped_by_sp_gate():
    from modules.guard import _find_done_stories_without_sp
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development/stories/S-009.md").write_text(
        "# Story: S-009\nStatus: done\n", encoding="utf-8")
    try:
        assert _find_done_stories_without_sp(td.name) == []
    finally:
        td.cleanup()


# --- native story root ----------------------------------------------------------
# The plugin config's implementation_artifacts default is
# docs/development/native; a story written there must not escape the gates that
# scan docs/development/stories (fikir deep-check 2026-10-01).


def test_native_story_root_is_scanned_for_done_stories():
    from modules.guard import _find_done_stories_without_qr
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/native").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/native/1-1-bench-in-ci.md").write_text(
        "# Story 1.1: Consistency bench\n\nStatus: done\n\n"
        "- **Story key:** 1-1-bench-in-ci\n", encoding="utf-8")
    try:
        missing = _find_done_stories_without_qr(td.name)
        assert missing == ["1-1-bench-in-ci"]
    finally:
        td.cleanup()


def test_native_story_passes_when_qr_names_its_key():
    from modules.guard import _find_done_stories_without_qr
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/native").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/native/1-1-bench-in-ci.md").write_text(
        "# Story 1.1: Consistency bench\n\nStatus: done\n\n"
        "- **Story key:** 1-1-bench-in-ci\n", encoding="utf-8")
    (root / "docs/quality/QR-001.md").write_text(
        "# Quality Record: QR-001\n\n| Story | 1-1-bench-in-ci |\n| Status | APPROVED |\n",
        encoding="utf-8")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_native_root_skips_sprint_status_board():
    from modules.guard import _iter_story_files
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/native").mkdir(parents=True)
    (root / "docs/development/native/sprint-status.yaml").write_text(
        "development_status:\n  epic-1: done\n", encoding="utf-8")
    try:
        assert list(_iter_story_files(td.name)) == []
    finally:
        td.cleanup()


def test_guard_never_touches_blackboard(tmp_path, monkeypatch):
    """Faz 2b: guard() performs zero blackboard reads and zero blackboard writes.
    The write hot path is completely decoupled from the blackboard."""
    from modules.guard import guard
    from modules import config
    import modules.blackboard as bb

    monkeypatch.setattr(config, "blackboard_enabled", lambda: True)
    for fn in ("read_board", "stamp_tool_event", "post_alert", "write_key", "set_hot"):
        monkeypatch.setattr(bb, fn, lambda *a, _fn=fn, **k: pytest.fail(
            f"guard() must never call bb.{_fn}"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scratch/other.md", "content": "x"}})
    assert res["decision"] == "allow"
    assert res.get("methodology_warnings") is None


def test_guard_fast_exit_skips_board_entirely(tmp_path, monkeypatch):
    """Hot path: a terminal call with no write targets makes no board read."""
    from modules.guard import guard
    from modules import config
    import modules.blackboard as bb

    monkeypatch.setattr(config, "blackboard_enabled", lambda: True)
    monkeypatch.setattr(bb, "read_board", lambda root: pytest.fail(
        "no board read is allowed on the no-target fast path"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    # `cat` only reads: extract_bash_targets resolves no write target.
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": "cat src/app.py"}})
    assert res["decision"] == "allow"


def test_guard_unknown_tool_warns(tmp_path, monkeypatch):
    """A tool the engine does not understand warns instead of passing silently."""
    from modules.guard import guard
    res = guard({"tool_name": "SomeFutureTool", "tool_input": {}})
    assert res["decision"] == "allow"
    assert any("Unrecognized tool" in w
               for w in res.get("methodology_warnings", []))


@pytest.mark.parametrize("runtime", ["claude", "openhands"])
def test_guard_unknown_tool_warns_with_runtime(tmp_path, monkeypatch, runtime):
    """E-010: on the production runtimes (hook-entry.sh always passes one) an
    unrecognized tool must still be flagged — and only flagged: deny would
    hard-block a legitimate tool the engine simply does not model yet."""
    from modules.guard import guard
    monkeypatch.setenv("METODOLOJI_RUNTIME", runtime)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "SomeFutureTool",
                 "tool_input": {"path": "note.txt"}})
    assert res["decision"] == "allow", res
    assert any("Unrecognized tool" in w
               for w in res.get("methodology_warnings", []))


def test_guard_empty_command_allows_without_board(tmp_path, monkeypatch):
    """An empty terminal command is a no-op, not a gate subject."""
    from modules.guard import guard
    from modules import config
    import modules.blackboard as bb

    monkeypatch.setattr(config, "blackboard_enabled", lambda: True)
    monkeypatch.setattr(bb, "read_board", lambda root: pytest.fail(
        "empty command must not touch the board"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal", "tool_input": {"command": "  "}})
    assert res["decision"] == "allow"


# --- pre(): combined PreToolUse gate (one process) ---------------------------

def test_pre_allows_when_every_gate_allows(tmp_path, monkeypatch):
    """pre() runs guard + quality + deploy and returns ONE allow decision."""
    from modules.guard import pre
    from modules import config
    import modules.blackboard as bb

    monkeypatch.setattr(config, "blackboard_enabled", lambda: True)
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    monkeypatch.setattr(bb, "read_board", lambda root: {"keys": {}, "tags": []})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    res = pre({"tool_name": "terminal", "tool_input": {"command": "ls"}})
    assert res["decision"] == "allow"


def test_pre_guard_deny_short_circuits_other_gates(tmp_path, monkeypatch):
    """A guard deny wins: quality/deploy are never consulted afterwards."""
    from modules.guard import pre
    from modules import guard as guard_mod
    import modules.blackboard as bb

    monkeypatch.setattr(bb, "read_board", lambda root: {"keys": {}, "tags": []})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Gate-key reference in the command → guard denies (fail-closed path).
    monkeypatch.setattr(
        guard_mod, "quality",
        lambda payload: pytest.fail("quality() must not run after a guard deny"))
    monkeypatch.setattr(
        guard_mod, "deploy",
        lambda payload: pytest.fail("deploy() must not run after a guard deny"))

    res = pre({"tool_name": "terminal",
               "tool_input": {"command": "cat ~/.metodoloji/gate-key"}})
    assert res["decision"] == "deny"


def test_pre_merges_gate_warnings(monkeypatch):
    """Soft-gate warnings from guard and quality/deploy accumulate."""
    from modules.guard import pre
    from modules import guard as guard_mod

    monkeypatch.setattr(guard_mod, "guard",
                        lambda payload: {"decision": "allow",
                                         "methodology_warnings": ["from-guard"]})
    monkeypatch.setattr(guard_mod, "quality",
                        lambda payload: {"decision": "allow",
                                         "methodology_warnings": ["from-quality"]})
    monkeypatch.setattr(guard_mod, "deploy", lambda payload: {"decision": "allow"})

    res = pre({})
    assert res["decision"] == "allow"
    assert res["methodology_warnings"] == ["from-guard", "from-quality"]


def test_pre_later_gate_deny_carries_earlier_warnings(monkeypatch):
    """A deny from deploy still reports the warnings guard already produced."""
    from modules.guard import pre
    from modules import guard as guard_mod

    monkeypatch.setattr(guard_mod, "guard",
                        lambda payload: {"decision": "allow",
                                         "methodology_warnings": ["from-guard"]})
    monkeypatch.setattr(guard_mod, "quality", lambda payload: {"decision": "allow"})
    monkeypatch.setattr(guard_mod, "deploy",
                        lambda payload: {"decision": "deny",
                                         "reason": "deploy blocked"})

    res = pre({})
    assert res["decision"] == "deny"
    assert res["reason"] == "deploy blocked"
    assert res["methodology_warnings"] == ["from-guard"]


def test_pre_gate_crash_obeys_hard_and_soft_modes(monkeypatch):
    """A crashed quality/deploy gate denies in hard mode and warns in soft."""
    from modules.guard import pre
    from modules import guard as guard_mod
    from modules import config

    monkeypatch.setattr(guard_mod, "guard", lambda payload: {"decision": "allow"})

    def _boom(payload):
        raise RuntimeError("gate exploded")

    monkeypatch.setattr(guard_mod, "quality", _boom)
    monkeypatch.setattr(guard_mod, "deploy", lambda payload: {"decision": "allow"})
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    assert pre({})["decision"] == "deny"

    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    soft = pre({})
    assert soft["decision"] == "allow"
    assert any("quality_gate could not complete" in w
               for w in soft["methodology_warnings"])


def test_guard_soft_gate_warns_not_denies(tmp_path, monkeypatch):
    """Faz 2d: story editing in guard() is allowed; metadata gaps are enforced at commit time via quality()."""
    from modules.guard import guard, quality
    from modules import config
    # Force the soft-gate branch regardless of config.toml.
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    content = (
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"  # missing Type/Measured/Verify
        "## Technical Tasks\n"
        "- [ ] do it AC: AC-001\n"
        "## Definition of Done\n"
        "- [ ] DoD-001 Verify: manual\n"
    )
    (stories / "S-001.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # 1. Writing story is allowed without blocking
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/development/stories/S-001.md",
                                "content": content}})
    assert res["decision"] == "allow"
    # 2. At commit time, soft gate warns
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'feat'"}})
    assert res_q["decision"] == "allow"
    assert any("missing Type field" in w
               for w in res_q.get("methodology_warnings", []))


# --- guard combination matrix -------------------------------------------------

def test_guard_hard_gate_denies_metadata(tmp_path, monkeypatch):
    """quality_gate=hard → story metadata gaps deny at commit time via quality()."""
    from modules.guard import guard, quality
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    content = (
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"  # missing Type/Measured/Verify
        "## Technical Tasks\n"
        "- [ ] do it AC: AC-001\n"
        "## Definition of Done\n"
        "- [ ] DoD-001 Verify: manual\n"
    )
    (stories / "S-001.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Story writing itself allows (no interruption during typing)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/development/stories/S-001.md",
                                "content": content}})
    assert res["decision"] == "allow"
    # Commit gate denies
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'feat'"}})
    assert res_q["decision"] == "deny"
    assert "Story metadata validation failed" in res_q["reason"]


def test_guard_soft_gate_still_denies_missing_experiment(tmp_path, monkeypatch):
    """Even soft gate: a story whose frontmatter names a missing experiment is
    DENY — experiment_refs validity is strictness-independent."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    content = (
        "---\n"
        "experiment_refs:\n"
        "  - id: E-999\n"
        "    status: APPROVED\n"
        "---\n"
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"
        "  - Experiment: E-999\n"
        "  - Type: agent-verifiable\n"
        "  - Measured: true\n"
        "  - Verify: curl http://x\n"
    )
    (stories / "S-001.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/development/stories/S-001.md",
                                "content": content}})
    # E-999 record does not exist → experiment_refs invalid → DENY regardless
    # of the soft gate.
    assert res["decision"] == "deny"
    assert "Story experiment validation failed" in res["reason"]


def test_guard_mixed_gate_config_story_edit_not_blocked_by_deploy_guard(
        tmp_path, monkeypatch):
    """Regression: deploy_guard=hard must NOT block story metadata edits when
    quality_gate=soft. The story path reads quality_gate ONLY — deploy_guard
    governs deploy commands, not file writes."""
    from modules.guard import guard
    from modules import config

    def mixed_mode(key):
        return "hard" if key == "deploy_guard" else "soft"

    monkeypatch.setattr(config, "hook_gate_mode", mixed_mode)
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    content = (
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"  # missing Type/Measured/Verify
        "## Technical Tasks\n"
        "- [ ] do it AC: AC-001\n"
        "## Definition of Done\n"
        "- [ ] DoD-001 Verify: manual\n"
    )
    (stories / "S-001.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Story writing allows without blocking
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/development/stories/S-001.md",
                                "content": content}})
    assert res["decision"] == "allow"
    # quality_gate=soft → warn-only on commit, allow despite deploy_guard=hard.
    from modules.guard import quality
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"}})
    assert res_q["decision"] == "allow"
    assert any("missing Type field" in w
               for w in res_q.get("methodology_warnings", []))


def test_guard_mixed_gate_config_hard_quality_still_denies(tmp_path, monkeypatch):
    """The mirror direction: quality_gate=hard denies story metadata gaps even
    when deploy_guard=soft — the commit path follows quality_gate."""
    from modules.guard import guard, quality
    from modules import config

    def mixed_mode(key):
        return "hard" if key == "quality_gate" else "soft"

    monkeypatch.setattr(config, "hook_gate_mode", mixed_mode)
    stories = tmp_path / "docs/development/stories"
    stories.mkdir(parents=True)
    content = (
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"
        "## Technical Tasks\n"
        "- [ ] do it AC: AC-001\n"
        "## Definition of Done\n"
        "- [ ] DoD-001 Verify: manual\n"
    )
    (stories / "S-001.md").write_text(content, encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Writing allows
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/development/stories/S-001.md",
                                "content": content}})
    assert res["decision"] == "allow"
    # Commit denies
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"}})
    assert res_q["decision"] == "deny"
    assert "Story metadata validation failed" in res_q["reason"]


def _write_story(tmp_path, key="S-001", status="done"):
    """Write a done story into tmp_path's docs tree (no records)."""
    (tmp_path / "docs/development/stories").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/quality").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/development/stories" / f"{key}.md").write_text(
        f"## Story: {key}\n- **Status:** {status}\n", encoding="utf-8")


def test_quality_soft_gate_warns_not_denies(tmp_path, monkeypatch):
    """quality_gate=soft → git commit with missing IR/QR is warn-only."""
    from modules.guard import quality
    from modules import config
    monkeypatch.setattr(config, "_hook_gate_value",
                        lambda key: "soft")
    _write_story(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = quality({"tool_name": "terminal",
                   "tool_input": {"command": "git commit -m 'x'"}})
    assert res["decision"] == "allow"
    assert any("Implementation Readiness" in w
               for w in res.get("methodology_warnings", []))


def test_quality_hard_gate_denies(tmp_path, monkeypatch):
    """quality_gate=hard → git commit with missing IR/QR is DENY."""
    from modules.guard import quality
    from modules import config
    monkeypatch.setattr(config, "_hook_gate_value",
                        lambda key: "hard")
    _write_story(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = quality({"tool_name": "terminal",
                   "tool_input": {"command": "git commit -m 'x'"}})
    assert res["decision"] == "deny"


def test_deploy_soft_gate_warns_not_denies(tmp_path, monkeypatch):
    """deploy_guard=soft → deploy with missing PR is warn-only."""
    from modules.guard import deploy
    from modules import config
    monkeypatch.setattr(config, "_hook_gate_value",
                        lambda key: "soft")
    _write_story(tmp_path)
    (tmp_path / "docs/quality/QR-001.md").write_text(
        "# Quality Record: QR-001\n\n| Story | S-001 |\n| Status | APPROVED |\n",
        encoding="utf-8")
    (tmp_path / "docs/development/IR-001.md").write_text("# IR\nready", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = deploy({"tool_name": "terminal",
                  "tool_input": {"command": "git push origin main"}})
    assert res["decision"] == "allow"
    assert any("Production Readiness" in w
               for w in res.get("methodology_warnings", []))


def test_deploy_hard_gate_denies(tmp_path, monkeypatch):
    """deploy_guard=hard → deploy with missing PR is DENY."""
    from modules.guard import deploy
    from modules import config
    monkeypatch.setattr(config, "_hook_gate_value",
                        lambda key: "hard")
    _write_story(tmp_path)
    (tmp_path / "docs/quality/QR-001.md").write_text(
        "# Quality Record: QR-001\n\n| Story | S-001 |\n| Status | APPROVED |\n",
        encoding="utf-8")
    (tmp_path / "docs/development/IR-001.md").write_text("# IR\nready", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = deploy({"tool_name": "terminal",
                  "tool_input": {"command": "git push origin main"}})
    assert res["decision"] == "deny"


def test_gates_read_independent_keys(tmp_path, monkeypatch):
    """quality_gate and deploy_guard are read independently: deploy_guard=hard
    must not make the quality gate hard (and vice versa)."""
    from modules.guard import quality, deploy
    from modules import config
    # Only deploy_guard is hard.
    monkeypatch.setattr(config, "_hook_gate_value",
                        lambda key: "hard" if key == "deploy_guard" else "soft")
    _write_story(tmp_path)  # no IR record → both gates fail the IR check
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # quality gate soft → allow + warning (never deny)
    q = quality({"tool_name": "terminal",
                 "tool_input": {"command": "git commit -m 'x'"}})
    assert q["decision"] == "allow"
    assert any("Implementation Readiness" in w
               for w in q.get("methodology_warnings", []))
    # deploy gate hard → deny on the same IR gap
    d = deploy({"tool_name": "terminal",
                "tool_input": {"command": "git push origin main"}})
    assert d["decision"] == "deny"
    assert "Implementation Readiness" in d["reason"]


def test_guard_notes_story_filename_not_story(tmp_path, monkeypatch):
    """notes-S-001.md is an ordinary file, not a story — no metadata gate."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/notes-S-001.md",
                                "content": "hello"}})
    assert res["decision"] == "allow"


def test_guard_frontmatter_body_rule_not_fence(tmp_path, monkeypatch):
    """A '---' rule inside the body must not truncate the frontmatter."""
    from modules.guard import _parse_experiment_refs
    content = ("---\n"
               "experiment_refs:\n"
               "  - id: E-001\n"
               "    status: APPROVED\n"
               "---\n"
               "## Body\n---\nrest\n")
    refs = _parse_experiment_refs(content)
    assert len(refs) == 1 and refs[0]["id"] == "E-001"


def test_guard_frontmatter_top_level_key_ends_refs():
    """status: draft after the refs is frontmatter, not part of the ref."""
    from modules.guard import _parse_experiment_refs
    content = ("---\n"
               "experiment_refs:\n"
               "  - id: E-001\n"
               "    status: APPROVED\n"
               "status: draft\n"
               "---\n")
    refs = _parse_experiment_refs(content)
    assert refs == [{"id": "E-001", "status": "APPROVED"}]


def test_guard_chain_cache_avoids_reread(tmp_path, monkeypatch):
    """Unchanged QR files are read once across repeated chain checks."""
    from modules.guard import _validate_methodology_chain, _cached_text
    import pathlib
    (tmp_path / "docs/quality").mkdir(parents=True)
    (tmp_path / "docs/development/stories").mkdir(parents=True)
    qr = tmp_path / "docs/quality/QR-001.md"
    qr.write_text("# Quality Record: QR-001\n\n| Story | S-001 |\n| Status | APPROVED |\n",
                  encoding="utf-8")
    content = "## Story: S-001\n- **Status:** done\n"
    _cached_text.cache_clear()
    reads = []
    orig_read = pathlib.Path.read_text
    def counting(self, *a, **k):
        reads.append(str(self))
        return orig_read(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", counting)
    _validate_methodology_chain(content, "docs/development/stories/S-001.md",
                                root=str(tmp_path))
    _validate_methodology_chain(content, "docs/development/stories/S-001.md",
                                root=str(tmp_path))
    assert reads.count(str(qr)) == 1


def test_guard_secret_context_still_denies(tmp_path, monkeypatch):
    """Access context (call/assign) still denies — narrowing only drops prose."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scratch/notes.md",
                                "content": "x = load_secret('k')"}})
    assert res["decision"] == "deny"


def test_guard_secret_prose_no_longer_denies(tmp_path, monkeypatch):
    """Bare 'secret_env' in prose is not an access — no deny."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scratch/notes.md",
                                "content": "the secret_env carries over"}})
    assert res["decision"] == "allow"


def test_guard_verify_cache_skips_reverify(tmp_path, monkeypatch):
    """Unchanged records verify once; second find_approved hits the cache."""
    import sys
    from modules.guard import find_approved, _VERIFY_CACHE
    guard_mod = sys.modules["modules.guard"]
    (tmp_path / "docs/experiments").mkdir(parents=True)
    (tmp_path / "docs/experiments/E-001.md").write_text("# E\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(guard_mod, "verify_record",
                        lambda rec: (calls.append(rec) or (0, "src/**")))
    monkeypatch.setattr(guard_mod, "_load_gate", lambda: True)
    monkeypatch.setattr(guard_mod, "gate",
                        type("G", (), {"scope_matches": staticmethod(lambda s, t: True)})(),
                        raising=False)
    _VERIFY_CACHE.clear()
    find_approved("src/a.py", root=str(tmp_path))
    find_approved("src/b.py", root=str(tmp_path))
    assert len(calls) == 1


def _stale_scope_message(tmp_path, monkeypatch, changed, reason="5 file(s) in the claim's scope changed since it was recorded", superseded_by=""):
    """Render the shipped STALE notice find_approved hands the write path."""
    import sys
    from modules.guard import find_approved, _VERIFY_CACHE
    guard_mod = sys.modules["modules.guard"]
    (tmp_path / "docs/experiments").mkdir(parents=True)
    (tmp_path / "docs/experiments/E-001.md").write_text("# E\n", encoding="utf-8")
    monkeypatch.setattr(guard_mod, "verify_record", lambda rec: (0, "src/**"))
    monkeypatch.setattr(guard_mod, "_load_gate", lambda: True)
    monkeypatch.setattr(guard_mod, "gate",
                        type("G", (), {"scope_matches": staticmethod(lambda s, t: True)})(),
                        raising=False)
    monkeypatch.setattr(guard_mod, "record_scope_cached", lambda rec: "src/**")
    monkeypatch.setattr(guard_mod, "_record_freshness", lambda root, rec: {
        "verdict": "STALE", "reason": reason, "changed": list(changed),
        "superseded_by": superseded_by,
        "commit": "0123456789abcdef0123", "record": "E-001.md"})
    # The denial message is the `[hooks] freshness = deny` path; under `warn`
    # the write proceeds with the short "(scope matched)" line and the verdict
    # travels in the returned detail instead.
    from modules import freshness as freshness_mod
    monkeypatch.setattr(freshness_mod, "mode", lambda: "deny")
    monkeypatch.setattr(freshness_mod, "unknown_policy", lambda: "warn")
    _VERIFY_CACHE.clear()
    _ok, detail, _fresh = find_approved("src/a.py", root=str(tmp_path))
    return detail


def test_guard_stale_notice_counts_the_paths_it_withholds(tmp_path, monkeypatch):
    """E-209: `changed[:3]` named three of five paths and said nothing about the
    other two, so the denial read as the whole blast radius. The notice now
    counts the remainder in the one shared form."""
    changed = ["src/a.py", "src/b.py", "src/c.py", "src/d.py", "src/e.py"]
    detail = _stale_scope_message(tmp_path, monkeypatch, changed)
    assert "src/a.py, src/b.py, src/c.py, … (+2 more paths)" in detail
    assert "src/d.py" not in detail and "src/e.py" not in detail
    assert "0123456789ab" in detail  # the witness anchor survives


def test_guard_stale_notice_prints_a_short_list_whole(tmp_path, monkeypatch):
    detail = _stale_scope_message(
        tmp_path, monkeypatch, ["src/a.py", "src/b.py"],
        reason="2 file(s) in the claim's scope changed since it was recorded")
    assert "(src/a.py, src/b.py changed after approval" in detail
    assert "more path" not in detail


def test_guard_stale_notice_keeps_the_code_state_wording_when_nothing_moved(tmp_path, monkeypatch):
    """A supersede verdict carries no changed paths: the notice must not print
    an empty enumeration or a (+0 more paths) marker."""
    detail = _stale_scope_message(
        tmp_path, monkeypatch, [],
        reason="superseded by E-54 (cascade invalidation)")
    assert "(code state changed after approval" in detail
    assert "more path" not in detail


def test_guard_stale_notice_names_a_supersede_without_claiming_code_moved(tmp_path, monkeypatch):
    """E-210: live on E-117 the notice read "the code has moved past it:
    superseded by E-118 … (code state changed after approval)" — the tree had
    not moved, the record was re-measured — and it told the reader to add the
    Re-Measured-By line E-117 already carried."""
    detail = _stale_scope_message(
        tmp_path, monkeypatch, [],
        reason="superseded by E-118 (cascade invalidation)",
        superseded_by="E-118")
    assert "a later record supersedes it: superseded by E-118" in detail
    assert "the code has moved past it" not in detail
    assert "code state changed after approval" not in detail
    assert "Re-Measured-By:** E-NNN" not in detail
    assert "--amend-plan" in detail
    assert "0123456789ab" not in detail  # no witness claim to make


def test_guard_freshness_advice_does_not_ask_for_the_marker_that_superseded_it():
    """The warn-mode line (the shipped default) carried the same wrong advice."""
    from modules.guard import _freshness_advice
    superseded = _freshness_advice(
        {"verdict": "STALE", "reason": "superseded by E-118 (cascade invalidation)",
         "superseded_by": "E-118"})
    assert "Re-Measured-By" not in superseded
    assert "--amend-plan" in superseded
    drifted = _freshness_advice(
        {"verdict": "STALE", "reason": "2 file(s) moved", "changed": ["a", "b"]})
    assert "Re-Measured-By" in drifted and "--amend-plan" in drifted


def test_guard_code_guard_soft_warns_not_denies(tmp_path, monkeypatch):
    """code_guard=soft (brownfield): unapproved write warns, still allows."""
    from modules.guard import guard
    from modules import guard as guard_module
    from modules import config
    monkeypatch.setattr(guard_module, "hook_gate_mode",
                        lambda key: "soft" if key == "code_guard" else "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "src/main.py", "content": "print(1)"}})
    assert res["decision"] == "allow"
    assert any("No approved experiment record" in w
               for w in res.get("methodology_warnings", []))


def test_guard_code_guard_hard_still_denies(tmp_path, monkeypatch):
    """Default code_guard=hard: unapproved write still denies."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "src/main.py", "content": "print(1)"}})
    assert res["decision"] == "deny"


def test_guard_scope_inside_no_warning(tmp_path, monkeypatch):
    """A write inside the active scope gets no scope warning."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    (tmp_path / "src/auth").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "src/auth/login.py", "content": "x"}})
    # Free-zone? src/ is not free → needs approval → deny (no experiment record).
    # The scope check itself must not add a scope warning when inside scope.
    warns = res.get("methodology_warnings", [])
    assert not any("outside the active scope" in w for w in warns)


# --- out-of-project targets (2026-09-30 session regression) -------------------

def test_guard_out_of_project_target_note(tmp_path, monkeypatch):
    """A denied target outside the project root gets the honest scope note:
    scope matching runs on the full path, so only an absolute Code Scope
    entry in this project could cover it."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "D:/elsewhere/tool.py", "content": "print(1)"}})
    assert res["decision"] == "deny"
    assert "outside the project root" in res["reason"]
    assert "absolute Code Scope" in res["reason"]


def test_guard_installed_plugin_tree_note(tmp_path, monkeypatch):
    """Editing the INSTALLED plugin's own source from a consuming project is
    denied by design (plugin trees stay gated outside the methodology repo),
    but the deny must say so instead of implying a project-relative record."""
    from modules import config
    from modules.guard import guard
    plugin_root = tmp_path / "install"
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", plugin_root)
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    target = plugin_root / "hooks" / "engine" / "modules" / "bash_targets.py"
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": str(target), "content": "print(1)"}})
    assert res["decision"] == "deny"
    assert "metodoloji plugin tree" in res["reason"]
    assert "self-modification" in res["reason"]


def test_guard_board_write_command_allowed(tmp_path, monkeypatch):
    """The real session's board write (quoted script path + --value) must not
    be classified as a code write of blackboard.py."""
    from modules import config
    from modules.guard import guard
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    cmd = ('python "C:/plugins/metodoloji/1.2.4/hooks/scripts/blackboard.py" '
           'write --key prd.x.pending --value complete')
    res = guard({"tool_name": "terminal", "tool_input": {"command": cmd}})
    assert res["decision"] == "allow"


# --- terminal story writes (content visibility) -----------------------------

def _story_with_missing_fields():
    return (
        "## Story: S-001\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"  # missing Type/Measured/Verify
        "## Technical Tasks\n"
        "- [ ] do it AC: AC-001\n"
        "## Definition of Done\n"
        "- [ ] DoD-001 Verify: manual\n"
    )


def test_story_heredoc_body_extracts_payload():
    from modules.guard import _story_heredoc_body
    cmd = (
        "cat > docs/development/stories/S-002.md <<'EOF'\n"
        "## Story: S-002\n"
        "- **Status:** in-progress\n"
        "EOF\n"
    )
    body = _story_heredoc_body(cmd, "docs/development/stories/S-002.md")
    assert body == "## Story: S-002\n- **Status:** in-progress"


def test_story_heredoc_body_marker_after_redirect():
    from modules.guard import _story_heredoc_body
    cmd = (
        "cat <<'MD' > docs/development/stories/S-003.md\n"
        "## Story: S-003\n"
        "MD\n"
    )
    body = _story_heredoc_body(cmd, "docs/development/stories/S-003.md")
    assert body == "## Story: S-003"


def test_story_heredoc_body_other_target_returns_none():
    from modules.guard import _story_heredoc_body
    # Heredoc writes a DIFFERENT file; no story payload to validate.
    cmd = "cat > tmp/notes.txt <<'EOF'\nhello\nEOF\n"
    assert _story_heredoc_body(cmd, "docs/development/stories/S-002.md") is None
    # No heredoc at all.
    assert _story_heredoc_body("cp a.md b.md", "docs/x.md") is None


def _story_path(tmp_path, key):
    """Absolute path to a story inside tmp_path's docs tree."""
    d = tmp_path / "docs/development/stories"
    d.mkdir(parents=True, exist_ok=True)
    return (d / f"{key}.md").as_posix()


def test_guard_terminal_modify_existing_story_validates_content(tmp_path, monkeypatch):
    """Terminal write to existing story allows without interruption; quality() checks on commit."""
    from modules.guard import guard, quality
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    target = _story_path(tmp_path, "S-001")
    Path(target).write_text(_story_with_missing_fields(), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": f"echo x >> {target}"}})
    assert res["decision"] == "allow"
    # Commit gate catches metadata issue
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'feat'"}})
    assert res_q["decision"] == "allow"
    assert any("missing Type field" in w
               for w in res_q.get("methodology_warnings", []))


def test_guard_terminal_modify_existing_story_hard_gate_denies(tmp_path, monkeypatch):
    """quality_gate=hard: commit denies on an invalid story."""
    from modules.guard import guard, quality
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    target = _story_path(tmp_path, "S-001")
    Path(target).write_text(_story_with_missing_fields(), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Guard allows write
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": f"echo x >> {target}"}})
    assert res["decision"] == "allow"
    # Commit gate denies
    res_q = quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'feat'"}})
    assert res_q["decision"] == "deny"
    assert "Story metadata validation failed" in res_q["reason"]


def test_guard_terminal_heredoc_creation_denies_bad_experiment(tmp_path, monkeypatch):
    """A story CREATED by a terminal heredoc is validated from its payload:
    an experiment_refs pointing at a missing record denies (mode-independent)."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    target = _story_path(tmp_path, "S-002")
    cmd = (
        f"cat > {target} <<'EOF'\n"
        "---\n"
        "experiment_refs:\n"
        "  - id: E-999\n"
        "    status: APPROVED\n"
        "---\n"
        "## Story: S-002\n"
        "EOF\n"
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal", "tool_input": {"command": cmd}})
    assert res["decision"] == "deny"
    assert "Story experiment validation failed" in res["reason"]


def test_guard_terminal_heredoc_creation_valid_payload_allows(tmp_path, monkeypatch):
    """A heredoc-created story WITHOUT experiment_refs and with valid AC
    metadata passes in soft mode without the bypass warning."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "soft")
    target = _story_path(tmp_path, "S-004")
    cmd = (
        f"cat > {target} <<'EOF'\n"
        "## Story: S-004\n"
        "## Acceptance Criteria\n"
        "- [AC-001] Given X When Y Then Z\n"
        "  - Type: agent-verifiable\n"
        "  - Measured: true\n"
        "  - Verify: curl http://x\n"
        "EOF\n"
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal", "tool_input": {"command": cmd}})
    assert res["decision"] == "allow"
    assert not any("content is not visible" in w
                   for w in res.get("methodology_warnings", []))


def test_guard_terminal_opaque_creation_warns_bypass(tmp_path, monkeypatch):
    """A terminal story creation whose payload is NOT visible (no heredoc)
    allows but flags that content validation did not run here."""
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    src = _story_path(tmp_path, "_template_S")
    dst = _story_path(tmp_path, "S-005")
    Path(src).write_text("## Story: S-NEW\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": f"cp {src} {dst}"}})
    assert res["decision"] == "allow"
    assert any("content is not visible" in w
               for w in res.get("methodology_warnings", []))


def test_guard_terminal_existing_story_unreadable_warns(tmp_path, monkeypatch):
    """An existing story that cannot be read (OSError, e.g. permissions) is not
    silently skipped: guard flags it exactly like an opaque creation."""
    import sys as _sys
    from modules.guard import guard
    from modules import config
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    target = _story_path(tmp_path, "S-001")
    Path(target).write_text("## Story: S-001\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    class _Unreadable:
        """pathlib.Path stand-in: exists but its content cannot be read."""
        def __init__(self, *a, **k):
            pass
        def is_file(self):
            return True
        def read_text(self, *a, **k):
            raise OSError("permission denied")

    class _FakePathlib:
        Path = _Unreadable

    guard_mod = _sys.modules["modules.guard"]
    monkeypatch.setattr(guard_mod, "pathlib", _FakePathlib())
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": f"echo x >> {target}"}})
    assert res["decision"] == "allow"
    assert any("content is not visible" in w
               for w in res.get("methodology_warnings", []))


# === NEW TESTS for CRITICAL/HIGH/MEDIUM fixes (MEDIUM #12 / ISSUE #71) ===


def test_check_duplicate_record_ids_detects_duplicates():
    """E-011: the same record ID in a second location is a duplicate at creation.

    The pre-E-011 implementation globbed ONE directory — where a duplicate
    filename cannot exist — so this scenario was unreachable; the old test said
    as much ("filenames can't have duplicates in same dir, so this test is
    N/A") and only asserted that a lone file is unique.
    """
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        stories = root / "docs/development/stories"
        (stories / "archive").mkdir(parents=True)
        (stories / "S-001.md").write_text("# Story: S-001\n", encoding="utf-8")
        (stories / "archive" / "S-001.md").write_text("# S-001 archived copy\n", encoding="utf-8")
        unique, reason = _check_duplicate_record_ids(root, "docs/development/stories/S-001.md")
        assert unique is True  # edit path: existing file skips the scan
        assert not reason

        # A record living in the other artifacts tree is a real duplicate when
        # the file being written does not exist yet (creation path).
        other_tree = root / "metodoloji-output/implementation-artifacts"
        other_tree.mkdir(parents=True)
        (other_tree / "QR-002.md").write_text("# QR\n", encoding="utf-8")
        unique2, reason2 = _check_duplicate_record_ids(root, "docs/quality/QR-002.md")
        assert unique2 is False and "metodoloji-output" in reason2
    finally:
        td.cleanup()


def test_check_duplicate_record_ids_creation_vs_edit():
    """Edit path skips the project scan; a brand-new file still pays it."""
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        other_tree = root / "docs/development" / "archive"
        other_tree.mkdir(parents=True)
        (other_tree / "E-001.md").write_text("# E-001 archived\n", encoding="utf-8")

        # Creation: file does not exist → scan runs → duplicate caught.
        unique, reason = _check_duplicate_record_ids(root, "docs/experiments/E-001.md")
        assert unique is False

        # Edit: file now exists → scan skipped → unique.
        (root / "docs/experiments").mkdir(parents=True)
        (root / "docs/experiments" / "E-001.md").write_text("# E-001\n", encoding="utf-8")
        unique, reason = _check_duplicate_record_ids(root, "docs/experiments/E-001.md")
        assert unique is True and not reason
    finally:
        td.cleanup()


def test_check_duplicate_record_ids_unique_file_not_flagged():
    """E-011 false-block guard: a lone record file is unique."""
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        (root / "docs/experiments").mkdir(parents=True)
        (root / "docs/experiments" / "E-001.md").write_text("# E-001\n", encoding="utf-8")
        is_unique, reason = _check_duplicate_record_ids(root, "docs/experiments/E-001.md")
        assert is_unique is True and not reason
    finally:
        td.cleanup()


def test_check_duplicate_record_ids_sees_a_slug_named_claimant():
    """`E-001-gate.md` claims id E-001: creating `E-001.md` beside it is a
    duplicate, and the readers would otherwise call the id ambiguous."""
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        (root / "docs/experiments").mkdir(parents=True)
        (root / "docs/experiments" / "E-001-gate.md").write_text(
            "# E-001\n", encoding="utf-8")
        unique, reason = _check_duplicate_record_ids(root, "docs/experiments/E-001.md")
        assert unique is False and "E-001-gate.md" in reason
        # And the reverse direction: a slug-named write beside a plain record.
        unique2, reason2 = _check_duplicate_record_ids(
            root, "docs/experiments/E-002-other.md")
        assert unique2 is True
        (root / "docs/experiments" / "E-002.md").write_text("# E-002\n", encoding="utf-8")
        unique3, reason3 = _check_duplicate_record_ids(
            root, "docs/experiments/E-002-other.md")
        assert unique3 is False and "E-002.md" in reason3
    finally:
        td.cleanup()


def test_check_duplicate_record_ids_treats_padding_as_spelling():
    """`E-1` and `E-001` are one id, so the second file is refused."""
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        (root / "docs/experiments").mkdir(parents=True)
        (root / "docs/experiments" / "E-001.md").write_text("# E-001\n", encoding="utf-8")
        unique, reason = _check_duplicate_record_ids(root, "docs/experiments/E-1.md")
        assert unique is False and "E-001.md" in reason
    finally:
        td.cleanup()


def test_a_second_file_for_one_record_id_is_denied(tmp_path, monkeypatch):
    """The write gate refuses the fork itself: a non-story record id that another
    file already claims cannot be written as a new file."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-001.md").write_text("## Experiment: E-001\n", encoding="utf-8")
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "docs/experiments/E-001-gate.md",
                                "content": "## Experiment: E-001\n"}})
    assert res["decision"] == "deny"
    assert "Duplicate record ID" in res["reason"]


def test_check_duplicate_record_ids_skips_non_record_filenames():
    """Filenames that are not record IDs are never scanned or flagged."""
    from modules.guard import _check_duplicate_record_ids
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        stories = root / "docs/development/stories"
        (stories / "archive").mkdir(parents=True)
        for name in ("notes-S-001.md", "_template_S.md", "note-1.md", "README.md"):
            (stories / name).write_text("# note\n", encoding="utf-8")
            (stories / "archive" / name).write_text("# note\n", encoding="utf-8")
            is_unique, reason = _check_duplicate_record_ids(
                root, f"docs/development/stories/{name}")
            assert is_unique is True and not reason, (name, reason)
    finally:
        td.cleanup()


def test_validate_methodology_chain_bounds_limits_iterations(monkeypatch):
    """Test that _validate_methodology_chain respects MAX_STORY_COUNT bounds (MEDIUM #11)."""
    from modules.guard import _validate_methodology_chain
    from modules import config

    # The bound is what the test exercises, not its shipped size: patching it
    # down keeps the same over-limit behaviour without writing 1,100 files.
    monkeypatch.setattr(config, "MAX_STORY_COUNT", 5)

    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    try:
        # Create story with many sprint plans
        (root / "docs/development").mkdir(parents=True)
        (root / "docs/stories").mkdir(parents=True)
        
        story_content = "# Story\nStatus: review\nSP-001"
        
        # Create MAX_STORY_COUNT + 5 dummy stories (way over the patched limit)
        for i in range(config.MAX_STORY_COUNT + 5):
            (root / "docs/stories" / f"S-{i:04d}.md").write_text(
                f"# Story {i}\n", encoding="utf-8")
        
        # Validation should complete without hanging (bounds enforced)
        valid, reason = _validate_methodology_chain(story_content, "test.md", root)
        # Result depends on content, but should not error or hang
        assert isinstance(valid, bool)
    finally:
        td.cleanup()


def test_validation_bounds_defined():
    """Test that the used MAX_* validation bounds are defined in config (MEDIUM #11)."""
    from modules.config import MAX_STORY_COUNT, MAX_DUPLICATE_CHECK_RECORDS

    # All should be positive integers
    assert MAX_STORY_COUNT > 0
    assert MAX_DUPLICATE_CHECK_RECORDS > 0

    # Sanity check: limits should be reasonable
    assert MAX_STORY_COUNT >= 100


# --- scope-coverage mirror (check-plugin §3b at commit time) -------------------

def test_scope_coverage_catches_uncovered_protected_file(tmp_path, monkeypatch):
    """An edited file in a protected tree outside every approved scope is a MISS,
    and a tree git cannot answer for fails open instead of reading as clean."""
    from modules.guard import _check_scope_coverage
    bare = tmp_path / "bare"
    bare.mkdir()
    # No repo (git exits 129) -> fail-open: ran=False, no misses invented.
    assert _check_scope_coverage(str(bare)) == ([], False)
    root = _scope_repo(tmp_path, monkeypatch, scope=None)
    misses, ran = _check_scope_coverage(str(root))
    assert ran is True
    assert SCOPE_FIXTURE_PROBE in misses


def test_scope_coverage_ignores_non_code_docs_artifacts(tmp_path, monkeypatch):
    """The commit mirror reports what the write gate gates.

    `docs/development/native/sprint-status.yaml` is a methodology artifact the
    write gate never classifies as code (NON_CODE_EXTS). The mirror used to
    exempt only `docs/*.md`, so every sprint-status edit was announced as
    "outside every approved Code Scope" (cloud-mail S-017 commit). A non-code
    target is not a scope miss.
    """
    from modules.guard import _check_scope_coverage
    root = _scope_repo(
        tmp_path, monkeypatch, scope="src/**",
        probe="docs/development/native/sprint-status.yaml")
    misses, ran = _check_scope_coverage(str(root))
    assert ran is True
    assert misses == []


def test_quality_warns_on_scope_miss_at_commit_time(tmp_path, monkeypatch):
    """quality() on a git commit surfaces the uncovered file as a warn-only
    methodology_warning — announce, never block (the write gate owns blocks).
    The record-chain checks are stubbed allow: when the chain itself denies,
    that deny returns early ON PURPOSE (a blocking issue outranks the advice);
    this test isolates the scope-mirror wiring."""
    import modules.guard as g
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    # Keep the board untouched: the mirror now also posts to the "scope"
    # channel; stub both board calls so this test only pins the transcript
    # warning (the posting contract has its own dedicated tests).
    import modules.blackboard as bb
    monkeypatch.setattr(bb, "consume_alerts", lambda root, ch: [])
    monkeypatch.setattr(bb, "post_alert",
                        lambda *a, **k: {"ok": True})
    # Fixture: an APPROVED record exists, but its scope covers neither the
    # untracked probe nor the modified tracked file (both are reported).
    # E-149: the scope names a DIFFERENT protected tree than the fixture lives
    # in — a scope equal to the fixture's own tree would silently cover it.
    root = _scope_repo(tmp_path, monkeypatch, scope="src/**", edit_tracked=True)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"  # announce-only at commit time
    warn = " ".join(res.get("methodology_warnings", []))
    assert "SCOPE COVERAGE" in warn
    assert "scope_probe_fake" in warn      # untracked edit
    assert SCOPE_FIXTURE_EDITED in warn     # modified tracked edit


def test_quality_chain_deny_shadows_scope_warning(tmp_path, monkeypatch):
    """Ordering contract: a record-chain deny returns before the scope mirror —
    a blocking issue outranks the advice, and the mirror must not dilute it."""
    import modules.guard as g
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False:
                        {"decision": "deny", "reason": "chain broken"})
    from modules import config
    monkeypatch.setattr(config, "_hook_gate_value", lambda key: "soft")
    root = _scope_repo(tmp_path, monkeypatch, scope=None)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"  # soft converts the deny
    assert any("chain broken" in w for w in res.get("methodology_warnings", []))
    assert not any("SCOPE COVERAGE" in w
                   for w in res.get("methodology_warnings", []))


def test_scope_coverage_clean_tree_has_no_warning(tmp_path, monkeypatch):
    """No warning when the tree is clean, and none when every edit sits inside an
    approved scope. Hermetic (TD-015): this used to read the plugin's own working
    tree, so an uncommitted edit anywhere in the checkout turned it red."""
    import modules.guard as g
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    # (a) nothing edited at all
    clean = _scope_repo(tmp_path, monkeypatch, scope="lib/**", probe=None)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(clean)})
    assert not any("SCOPE COVERAGE" in w
                   for w in res.get("methodology_warnings", []))
    # (b) an edit inside the approved scope
    covered = _scope_repo(tmp_path / "covered", monkeypatch,
                          scope="lib/**", edit_tracked=True)
    res2 = g.quality({"tool_name": "terminal",
                      "tool_input": {"command": "git commit -m 'x'"},
                      "cwd": str(covered)})
    assert not any("SCOPE COVERAGE" in w
                   for w in res2.get("methodology_warnings", []))


def test_scope_coverage_fail_open_on_persistent_oserror(monkeypatch):
    """WinError-6 contract: if every git attempt raises OSError (the pytest
    capture + invalid-handle race on Windows), the mirror fails OPEN with an
    empty miss list — advisory code must never raise or block."""
    import modules.guard as g
    import subprocess as sp
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise OSError(6, "The handle is invalid")

    monkeypatch.setattr(sp, "run", boom)
    assert g._check_scope_coverage(".") == ([], False)
    # The first git command exhausts its 3-attempt budget, then the mirror
    # fails open immediately: it is the same git binary, so hammering the
    # second command cannot help.
    assert calls["n"] == 3


def test_scope_coverage_retry_recovers_from_transient_oserror(tmp_path, monkeypatch):
    """A transient OSError on the first attempt is retried; the next success
    still yields the correct miss list (retry does not swallow results)."""
    import modules.guard as g
    import subprocess as sp

    real_root = _scope_repo(tmp_path, monkeypatch, scope=None)
    state = {"attempts": 0, "first": True}

    def flaky(args, **k):
        if state["first"] and "diff" in args:
            state["first"] = False
            raise OSError(6, "The handle is invalid")

        class Out:
            returncode = 0

            def __init__(self, s):
                self.stdout = s
        state["attempts"] += 1
        if "diff" in args:
            return Out("lib/scope_probe_fake.py\n")
        return Out("")  # untracked: file gets added to diff below

    monkeypatch.setattr(sp, "run", flaky)
    misses, ran = g._check_scope_coverage(str(real_root))
    assert ran is True
    assert state["attempts"] >= 1
    # diff already lists the probe (untracked call returns empty); the probe
    # sits outside every approved scope -> recovered run still reports the MISS.
    assert misses == [SCOPE_FIXTURE_PROBE]


def test_scope_miss_posts_replacing_board_alert(tmp_path, monkeypatch):
    """A commit-time miss posts ONE 'scope' alert to the board, replacing any
    previous one (consume-then-post): MAX_ALERTS=32 is a shared pool, and
    repeated uncovered commits must not evict waiting hand-off signals."""
    import modules.guard as g
    import modules.blackboard as bb
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    # Board in an isolated project dir so the real repo board is untouched.
    proj = tmp_path / "proj"
    proj.mkdir()
    calls = {"consume": 0, "post": 0}
    monkeypatch.setattr(bb, "consume_alerts",
                        lambda root, ch: calls.__setitem__("consume", calls["consume"] + 1) or [])
    monkeypatch.setattr(bb, "post_alert",
                        lambda root, ch, kind, text, **k:
                        calls.__setitem__("post", calls["post"] + 1) or {"ok": True})
    root = _scope_repo(tmp_path, monkeypatch, scope=None)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"
    assert calls == {"consume": 1, "post": 1}  # replace semantics held


def test_scope_alert_skipped_when_board_disabled(tmp_path, monkeypatch):
    """blackboard=off turns the alert posting into a no-op; the transcript
    warning still fires (the hook output is the primary surface)."""
    import modules.guard as g
    import modules.config as cfg
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    monkeypatch.setattr(cfg, "blackboard_enabled", lambda: False)
    posted = []
    import modules.blackboard as bb
    monkeypatch.setattr(bb, "post_alert",
                        lambda *a, **k: posted.append(a) or {"ok": True})
    root = _scope_repo(tmp_path, monkeypatch, scope=None)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"
    assert any("SCOPE COVERAGE" in w for w in res.get("methodology_warnings", []))
    assert posted == []  # disabled board: no post, no noise


def test_scope_alert_board_failure_never_blocks_commit(tmp_path, monkeypatch):
    """A raising blackboard module is swallowed: the commit proceeds with the
    transcript warning; board failure must not break the commit path."""
    import modules.guard as g
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    # Break blackboard_enabled itself — the broad except must catch it.
    import modules.config as cfg
    def boom():
        raise RuntimeError("config explosion")
    monkeypatch.setattr(cfg, "blackboard_enabled", boom)
    root = _scope_repo(tmp_path, monkeypatch, scope=None)
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"
    assert any("SCOPE COVERAGE" in w for w in res.get("methodology_warnings", []))


def test_session_start_peeks_scope_debt_readonly(tmp_path):
    """session_start surfaces a persisted 'scope' alert as a SCOPE DEBT line
    in additionalContext — announce-only (pending, never consumed)."""
    import modules.audit as au
    import modules.blackboard as bb
    proj = tmp_path / "proj"
    proj.mkdir()
    bb.post_alert(str(proj), "scope", "warn", "SCOPE COVERAGE: x/y.py — outside every approved Code Scope",
                  sender="quality-gate")
    res = au.session_start({"cwd": str(proj)})
    ctx = res["additionalContext"]
    assert "SCOPE DEBT" in ctx
    assert "x/y.py" in ctx
    # Read-only contract: the alert must survive the peek.
    assert len(bb.pending_alerts(str(proj), "scope")) == 1


def test_session_start_no_scope_debt_line_on_clean_board(tmp_path):
    """No 'scope' alerts -> no SCOPE DEBT fragment (the fixed-sentence
    contract for fresh projects stays intact)."""
    import modules.audit as au
    proj = tmp_path / "proj"
    proj.mkdir()
    res = au.session_start({"cwd": str(proj)})
    assert "SCOPE DEBT" not in res["additionalContext"]


def test_session_start_labels_a_paid_scope_debt_stale(tmp_path, monkeypatch):
    """Live on this tree 2026-11-20: every session was told to open an E record
    for `uv.lock` while the commit gate's own coverage check answered "no
    uncovered edit". A persisted observation the tree has outgrown must read as
    STALE — and the edge still must not consume it (announce-only)."""
    import modules.audit as au
    import modules.blackboard as bb
    root = _scope_repo(tmp_path, monkeypatch, scope=None, probe=None)
    bb.post_alert(str(root), "scope", "warn",
                  "SCOPE COVERAGE: uv.lock — outside every approved Code Scope",
                  sender="quality-gate")
    ctx = au.session_start({"cwd": str(root)})["additionalContext"]
    assert "SCOPE DEBT [STALE" in ctx
    assert "consume --channel scope" in ctx
    assert len(bb.pending_alerts(str(root), "scope")) == 1


def test_session_start_keeps_a_live_scope_debt_unlabelled(tmp_path, monkeypatch):
    """An edit still outside every scope keeps the debt in the present tense:
    the label is a verdict of the coverage check, not a timeout."""
    import modules.audit as au
    import modules.blackboard as bb
    root = _scope_repo(tmp_path, monkeypatch, scope=None, probe="lib/new.py")
    bb.post_alert(str(root), "scope", "warn",
                  "SCOPE COVERAGE: lib/new.py — outside every approved Code Scope",
                  sender="quality-gate")
    ctx = au.session_start({"cwd": str(root)})["additionalContext"]
    assert "SCOPE DEBT — " in ctx
    assert "SCOPE DEBT [STALE" not in ctx


def test_session_start_never_calls_an_unverifiable_tree_clean(tmp_path):
    """A non-git directory makes the coverage check unverifiable, and an
    unverifiable tree cannot pay a debt (E-037): no STALE label."""
    import modules.audit as au
    import modules.blackboard as bb
    proj = tmp_path / "bare"
    proj.mkdir()
    bb.post_alert(str(proj), "scope", "warn",
                  "SCOPE COVERAGE: x/y.py — outside every approved Code Scope",
                  sender="quality-gate")
    ctx = au.session_start({"cwd": str(proj)})["additionalContext"]
    assert "SCOPE DEBT — " in ctx
    assert "[STALE" not in ctx


def test_clean_commit_clears_scope_debt_alert(tmp_path, monkeypatch):
    """Remediation contract: once the tree verifies clean (git answered, no
    misses), the 'scope' channel is consumed — the debt is cleared. This is
    the ONLY path that clears it besides explicit consume."""
    import modules.guard as g
    import modules.blackboard as bb
    proj = tmp_path / "proj"
    proj.mkdir()
    posted = []
    monkeypatch.setattr(bb, "post_alert",
                        lambda *a, **k: posted.append(a) or {"ok": True})
    consumed = {"n": 0}
    real_consume = bb.consume_alerts
    monkeypatch.setattr(bb, "consume_alerts",
                        lambda root, ch: consumed.__setitem__("n", consumed["n"] + 1)
                        or real_consume(root, ch))
    # A bare (non-git) directory: git exits 129 -> ran=False -> clean-clear
    # must NOT fire (an unverifiable tree is not a clean tree).
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(proj)})
    assert res["decision"] == "allow"
    assert consumed["n"] == 0  # not ran -> no clear


def test_git_outage_never_clears_scope_debt(tmp_path, monkeypatch):
    """WinError-6 contract, board side: a mirror run that never got git to
    answer (ran=False) must not consume the 'scope' channel — an
    infrastructure failure cannot silently forgive a real coverage gap."""
    import modules.guard as g
    import modules.blackboard as bb
    import subprocess as sp
    monkeypatch.setattr(g, "_check_gate_records",
                        lambda root, action, include_pr=False: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_all_stories_quality",
                        lambda root, action, **kw: {"decision": "allow"})
    monkeypatch.setattr(g, "_check_qr_table_coherence",
                        lambda root, action: {"decision": "allow"})
    # The fixture needs real git, so build it BEFORE the outage is simulated.
    root = _scope_repo(tmp_path, monkeypatch, scope=None)

    def boom(*a, **k):
        raise OSError(6, "The handle is invalid")

    monkeypatch.setattr(sp, "run", boom)
    consumed = {"n": 0}
    monkeypatch.setattr(bb, "consume_alerts",
                        lambda root, ch: consumed.__setitem__("n", consumed["n"] + 1) or [])
    res = g.quality({"tool_name": "terminal",
                     "tool_input": {"command": "git commit -m 'x'"},
                     "cwd": str(root)})
    assert res["decision"] == "allow"
    assert consumed["n"] == 0  # outage preserved the debt


def test_guard_directory_target_names_the_directory(tmp_path, monkeypatch):
    """`cp bench.c docs/arge` gates the bare dir: the deny must say it is a
    directory (2026-09-25 LIMX: 36 identical denies, agent never learned)."""
    from modules import config
    from modules.guard import guard
    monkeypatch.setattr(config, "_hook_gate_value", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    (tmp_path / "docs" / "arge").mkdir(parents=True)
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": "cp bench.c docs/arge"}})
    assert res["decision"] == "deny"
    assert "directory" in res["reason"]


def test_guard_retry_escalation_after_repeated_denies(tmp_path, monkeypatch):
    """3 prior attempts at one target → the 4th deny counts them and names the
    next step (2026-09-25 LIMX: 10 identical gemv_bench.c denies)."""
    from modules import config
    from modules.guard import guard
    monkeypatch.setattr(config, "_hook_gate_value", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    log = tmp_path / ".metodoloji" / "logs" / "hook-audit.log"
    log.parent.mkdir(parents=True)
    line = '{"tool": "terminal", "input": {"command": "cp a scripts/bench/g.c"}}\n'
    log.write_text(line * 3, encoding="utf-8")
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": "cp a scripts/bench/g.c"}})
    assert res["decision"] == "deny"
    assert "attempt #4" in res["reason"]


def test_guard_secret_deny_names_the_alternative(tmp_path, monkeypatch):
    """`ls ~/.metodoloji/gate-key` denies — but must point at the digest/verify
    instead of leaving the agent to guess (2026-09-25 LIMX secret block)."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": "ls ~/.metodoloji/gate-key"}})
    assert res["decision"] == "deny"
    assert "orient digest" in res["reason"] and "never print" in res["reason"]


def test_guard_write_path_creates_no_board_state(tmp_path, monkeypatch):
    """F2 hot-path contract: the per-write guard path (deny or allow) never
    creates or mutates board state in the project root. Board I/O lives only
    at the session edges (session_start/stop) and the commit-time scope
    mirror — between them the write path is board-free by construction."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "src/app.py", "content": "print(1)"}})
    assert res["decision"] in ("allow", "deny")
    assert not (tmp_path / ".metodoloji").exists(), \
        "guard() write path created board state in the project root"


# --- staged-instrument allowance (first-experiment deadlock) ------------------
# Under code_guard=hard with zero approved records, a bench under
# scripts/bench/ could never be written — yet the gate refuses free-zone
# benches and --run is the only measurement path (no bench → no measurement
# → no approval → no bench). Benches stage BEFORE approval under a
# well-formed undecided record whose Code Scope covers the bench path;
# product code stays closed until VERIFIED.

_STAGED_RECORD = """## Experiment: E-002 — staged fixture
- **Status:** planned
- **Theory:** fixture theory
- **Hypothesis:** H-002: "fixture_rate >= 0.90"
- **Measurement Metrics:** fixture_rate >= 0.90
- **Experiment Design:** fixture design
- **Code Scope:** scripts/bench/bench_e002_fixture.py
- **Raw Results:** <gate writes>
- **Decision:** <gate writes: APPROVED | REJECTED — reason>
"""


def _staged_project(tmp_path, record_text=_STAGED_RECORD):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-002.md").write_text(record_text, encoding="utf-8")
    return tmp_path


def test_guard_staged_bench_allowed_under_undecided_record(tmp_path, monkeypatch):
    """Bench write stages pre-approval when the undecided record covers it."""
    from modules.guard import guard
    _staged_project(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scripts/bench/bench_e002_fixture.py",
                                "content": "print(1)"}})
    assert res["decision"] == "allow"
    assert any("staged instrument" in w
               for w in res.get("methodology_warnings", []))


def test_guard_product_code_closed_with_only_staged_record(tmp_path, monkeypatch):
    """Staging never unlocks product code — apps/** still needs VERIFIED."""
    from modules.guard import guard
    _staged_project(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "apps/web/src/app.ts",
                                "content": "export const x = 1;"}})
    assert res["decision"] == "deny"


def test_guard_bench_denied_without_staged_record(tmp_path, monkeypatch):
    """No matching undecided record → bench denied with staging guidance."""
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scripts/bench/bench_e002_fixture.py",
                                "content": "print(1)"}})
    assert res["decision"] == "deny"
    assert "stage BEFORE approval" in res["reason"]


def test_guard_decided_record_does_not_stage(tmp_path, monkeypatch):
    """A REJECTED record (scope matched) stages nothing — re-open, don't reuse."""
    from modules.guard import guard
    decided = _STAGED_RECORD.replace(
        "- **Decision:** <gate writes: APPROVED | REJECTED — reason>",
        "- **Decision:** REJECTED — H-002: measured=0.10 < threshold=0.9 (gate FAIL)")
    _staged_project(tmp_path, record_text=decided)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scripts/bench/bench_e002_fixture.py",
                                "content": "print(1)"}})
    assert res["decision"] == "deny"


# --- secret guard: bare dir listing vs key access -----------------------------
# Real-session false positive: an exploration chain containing `ls .metodoloji/`
# was denied as a "gate key reference", killing the whole chained command.
# Key presence is already public (orient digest `gate_key:` line) — only
# key CONTENT is secret.

def test_secret_ref_allows_bare_metodoloji_listing():
    from modules.guard import _secret_ref
    assert not _secret_ref("ls .metodoloji/ 2>/dev/null")
    assert not _secret_ref("ls ~/.metodoloji")
    assert not _secret_ref(
        'ls -la && echo "---" && cat CLAUDE.md 2>/dev/null | head -n 100; '
        'echo "==="; ls docs/ 2>/dev/null; ls .metodoloji/ 2>/dev/null')


# --- record↔story identity: a declaration, never a body mention -----------------
# The same looseness fixed for SP ids lived in the QR/PR lookups: a story key
# ANYWHERE in a record's body counted as that record. The shipped QR-015 named
# 1-1-bench-in-ci only inside a regression note about a moved test path, and that
# mention alone stood in for the story's quality record (2026-10-01 audit).

def _record_covers_project(story_key, record_name, record_body, status="done"):
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/stories" / f"{story_key}.md").write_text(
        f"# Story: {story_key}\nStatus: {status}\n", encoding="utf-8")
    (root / "docs/quality" / record_name).write_text(record_body, encoding="utf-8")
    return td, root


def _make_native_story_project():
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/native").mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (root / "docs/development/native/1-1-bench-in-ci.md").write_text(
        "# Story 1.1: Consistency bench\n\nStatus: done\n\n"
        "- **Story key:** 1-1-bench-in-ci\n", encoding="utf-8")
    return td, root


def test_qr_body_mention_does_not_count_as_a_quality_record():
    from modules.guard import _find_done_stories_without_qr
    td, _root = _record_covers_project(
        "S-001", "QR-015.md",
        "# Quality Record: QR-015\n\n- Regression: the S-001 fixture path moved.\n")
    try:
        assert _find_done_stories_without_qr(td.name) == ["S-001"]
    finally:
        td.cleanup()


def test_qr_declaration_row_covers_the_story():
    from modules.guard import _find_done_stories_without_qr
    td, _root = _record_covers_project(
        "S-001", "QR-015.md",
        "# Quality Record: QR-015\n\n| Story | S-001 |\n| Status | APPROVED |\n")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_qr_declaration_accepts_a_story_path():
    from modules.guard import _find_done_stories_without_qr
    td, _root = _record_covers_project(
        "S-060-scope-guard-hermeticity", "QR-016.md",
        "# Quality Record: QR-016\n\n"
        "| Story | docs/development/stories/S-060-scope-guard-hermeticity.md |\n")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def _generated_record_project(qr_body):
    """A native draft, its generated methodology record, and one QR record.

    The real shape: the native story stays in `review` (it is the work item) and
    the generated record it mirrors reaches `done` — but every generator writes
    the QR against the NATIVE story (`create-qr-record.py --story <native>`), so
    the done record can only be covered through the `| Native Story |` hop.
    """
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    stories = root / "docs/development/stories"
    stories.mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (stories / "S-056-gate-id-guard.md").write_text(
        "# Story: S-056 — Gate refuses a record whose Experiment id names no run\n\n"
        "- **Status:** review\n- **Sprint:** SP-002\n", encoding="utf-8")
    (stories / "S-057.md").write_text(
        "# Methodology Record: S-057\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | done |\n"
        "| Native Story | docs/development/stories/S-056-gate-id-guard.md |\n",
        encoding="utf-8")
    (root / "docs/quality/QR-014.md").write_text(qr_body, encoding="utf-8")
    return td, root


def test_generated_record_is_covered_through_its_native_story():
    """A QR that declares S-056 covers its generated record S-057.

    scripts/sync-story-qr.py already resolves a generated record's QR through
    exactly this hop ("a methodology record owns its QR through the native story
    it names"); the gate read a different rule, so the shipped QR-014/015/016
    left S-057/S-059/S-061 looking unrecorded while the reconciler called them
    owned (2026-10-01 dogfood audit).
    """
    from modules.guard import _find_done_stories_without_qr
    td, _root = _generated_record_project(
        "# Quality Record: QR-014\n\n"
        "| Story | docs/development/stories/S-056-gate-id-guard.md |\n"
        "| Status | APPROVED |\n")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_native_story_hop_does_not_follow_a_body_mention():
    """The hop follows a DECLARATION, never a mention: a QR that merely names
    S-056 in its body must not cover the generated record either."""
    from modules.guard import _find_done_stories_without_qr
    td, _root = _generated_record_project(
        "# Quality Record: QR-014\n\n"
        "- Regression: the S-056-gate-id-guard fixture path moved.\n")
    try:
        assert _find_done_stories_without_qr(td.name) == ["S-057"]
    finally:
        td.cleanup()


def test_native_story_hop_does_not_cover_an_unrelated_record():
    """The hop reaches one story, not every record of that kind."""
    from modules.guard import _find_done_stories_without_qr
    td, _root = _generated_record_project(
        "# Quality Record: QR-014\n\n| Story | S-099 |\n| Status | APPROVED |\n")
    try:
        assert _find_done_stories_without_qr(td.name) == ["S-057"]
    finally:
        td.cleanup()


def test_native_story_hop_agrees_with_the_reconciler():
    """Contract with the shipped reader: the guard's hop and sync-story-qr.py
    must read the same `| Native Story |` row, or the gate and the reconciler
    disagree about who owns a generated record's QR."""
    import re as _re
    root = Path(__file__).resolve().parents[3]
    sync_src = (root / "scripts" / "sync-story-qr.py").read_text(
        encoding="utf-8", errors="replace")
    row_re = _re.search(r'^NATIVE_STORY_RE = re\.compile\(r"([^"]+)"',
                        sync_src, _re.MULTILINE)
    assert row_re, "sync-story-qr.py no longer declares a Native-Story reader"
    row = "| Native Story | docs/development/stories/S-056-gate-id-guard.md |"
    assert _re.search(row_re.group(1), row, _re.MULTILINE)
    from modules.guard import _declared_story_names
    assert "s-056-gate-id-guard" in _declared_story_names(row)


def test_native_story_is_denied_when_the_qr_only_mentions_it():
    from modules.guard import _find_done_stories_without_qr
    td, root = _make_native_story_project()
    try:
        (root / "docs/quality/QR-015.md").write_text(
            "# QR-015\n\n- Regression: the 1-1-bench-in-ci fixture path moved.\n",
            encoding="utf-8")
        assert _find_done_stories_without_qr(td.name) == ["1-1-bench-in-ci"]
    finally:
        td.cleanup()


def test_qr_field_declaration_covers_the_story():
    # The QR template's own form: `- **Story:** [S-id reference, e.g. S-001]`.
    from modules.guard import _find_done_stories_without_qr
    td, _root = _record_covers_project(
        "S-001", "QR-001.md",
        "# Quality Review: QR-001 — Capture box\n\n"
        "- **Date:** 2026-10-01\n- **Status:** APPROVED\n- **Story:** S-001\n")
    try:
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_wrong_declaration_does_not_cover_another_story():
    # The record declares S-002; S-001 must not be covered by it.
    from modules.guard import _find_done_stories_without_qr
    td, _root = _record_covers_project(
        "S-001", "QR-002.md",
        "# Quality Record: QR-002\n\n| Story | S-002 |\n| Status | APPROVED |\n")
    try:
        assert _find_done_stories_without_qr(td.name) == ["S-001"]
    finally:
        td.cleanup()


def test_pr_must_declare_its_stories():
    from modules.guard import _find_done_stories_without_pr
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "docs/development/stories").mkdir(parents=True)
    (root / "docs/development/stories/S-001.md").write_text(
        "# Story: S-001\nStatus: done\n", encoding="utf-8")
    pr = root / "docs/development/PR-001.md"
    try:
        pr.write_text("# Production Readiness: PR-001\n\n- Release note: ships S-001\n",
                      encoding="utf-8")
        assert _find_done_stories_without_pr(td.name) == ["S-001"]
        pr.write_text("# Production Readiness: PR-001\n\n- **Stories:** S-001\n",
                      encoding="utf-8")
        assert _find_done_stories_without_pr(td.name) == []
    finally:
        td.cleanup()


def test_declaration_reads_the_sp_template_stories_block():
    """A `- **Stories:**` label owns its indented sub-bullets.

    The SP template lists story keys exactly that way, and the record that lists
    a story is the record that covers it.
    """
    from modules.guard import _declared_story_names
    names = _declared_story_names(
        "# Sprint: SP-001 — capture\n\n"
        "- **Stories:** [S-id list + priority]\n"
        "  - S-054: Blackboard integration completion — Priority: High\n"
        "  - S-055: Methodology record for S-054 (generated) — Priority: Low\n"
        "  - **Total:** [6 story points]\n"
        "- **Capacity:** [points]\n")
    assert {"s-054", "s-055"} <= names
    # The next top-level field ends the block.
    assert "s-056" not in names


def test_qr_generator_row_is_a_declaration_the_gate_accepts():
    """Contract with the shipped writer: its `| Story | … |` row must parse.

    scripts/create-qr-record.py writes the row and scripts/sync-story-qr.py
    trusts it; if either the row's label or the engine's matcher drifts, this
    fails (the loose body match this replaced was what hid such drift).
    """
    from modules.guard import _declared_story_names
    import re as _re
    root = Path(__file__).resolve().parents[3]
    src = (root / "scripts" / "create-qr-record.py").read_text(
        encoding="utf-8", errors="replace")
    row = _re.search(r"\|\s*Story\s*\|\s*\{[^}]+\}\s*\|", src)
    assert row, "create-qr-record.py no longer writes a | Story | row"
    rendered = _re.sub(r"\{[^}]+\}", "1-1-bench-in-ci", row.group(0))
    assert _declared_story_names(rendered) == {"1-1-bench-in-ci"}
    # The sync tool's own reader must agree on the same row.
    sync_src = (root / "scripts" / "sync-story-qr.py").read_text(
        encoding="utf-8", errors="replace")
    qr_story = _re.search(r'^QR_STORY_RE = re\.compile\(r"([^"]+)"', sync_src,
                          _re.MULTILINE)
    assert qr_story, "sync-story-qr.py no longer declares a Story-row reader"
    assert _re.search(qr_story.group(1).replace('\\s', r'\s'), rendered,
                      _re.MULTILINE)


def _load_qr_generator():
    import importlib.util
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location(
        "create_qr_record_e2e", root / "scripts" / "create-qr-record.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_qr_generated_for_a_methodology_record_satisfies_the_gate():
    """E-028: the gate's own remedy must produce a record the gate accepts.

    The gate tells the operator to run
    `create-qr-record.py --story docs/development/stories/S-XXX.md`. The
    generator resolved the story key only from the legacy prose heading
    (`# Story 1.1: Title`), so for a methodology record (`# Methodology
    Record: S-NNN`) it wrote `| Story |  |` — a declaration covering nothing,
    which left the gate denying the story forever. Run the real generator, then
    the real gate.
    """
    qr_gen = _load_qr_generator()
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    stories = root / "docs/development/stories"
    stories.mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (stories / "S-002.md").write_text(
        "# Methodology Record: S-002\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | done |\n| Story Title | Resolve cyan alias |\n"
        "| Native Story | docs/development/native/1-2-resolve-cyan-accent-alias.md |\n\n"
        "## Definition of Done\n\n"
        "- [DoD-001] Alias removed\n  - Verify: bench\n",
        encoding="utf-8")
    try:
        content = (stories / "S-002.md").read_text(encoding="utf-8")
        meta = qr_gen.extract_story_metadata(content)
        items = qr_gen.extract_dod_items(content)
        assert meta["story_key"] == "S-002", meta
        qr_path = qr_gen.create_qr_record(meta, items, 1, root)
        assert "| Story | S-002 |" in qr_path.read_text(encoding="utf-8")
        from modules.guard import _find_done_stories_without_qr
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_qr_generated_for_a_template_story_covers_it():
    """E-028: a story written from the shipped template is covered too.

    The template heading is `# Story: S-XXX — Title`; the old generator's
    pattern matched none of it, so the same empty-declaration dead-end hit
    every real story.
    """
    qr_gen = _load_qr_generator()
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    stories = root / "docs/development/stories"
    stories.mkdir(parents=True)
    (root / "docs/quality").mkdir(parents=True)
    (stories / "S-003.md").write_text(
        "# Story: S-003 — Template story\n\nStatus: done\n\n"
        "- [DoD-001] Done\n  - Verify: y\n", encoding="utf-8")
    try:
        content = (stories / "S-003.md").read_text(encoding="utf-8")
        meta = qr_gen.extract_story_metadata(content)
        assert meta["story_key"] == "S-003", meta
        qr_gen.create_qr_record(meta, qr_gen.extract_dod_items(content), 1, root)
        from modules.guard import _find_done_stories_without_qr
        assert _find_done_stories_without_qr(td.name) == []
    finally:
        td.cleanup()


def test_secret_ref_denies_key_access_and_dir_consumers():
    from modules.guard import _secret_ref
    assert _secret_ref("ls ~/.metodoloji/gate-key")
    assert _secret_ref("cat ~/.metodoloji/gate-key")
    assert _secret_ref("cat ~/.metodoloji/*")
    assert _secret_ref("cp -r ~/.metodoloji /tmp/x")
    assert _secret_ref("grep -r token ~/.metodoloji/")
    assert _secret_ref("echo $(cat ~/.metodoloji/gate-key)")
    assert _secret_ref("echo $METODOLOJI_GATE_KEY")
    assert _secret_ref("cd ~/.metodoloji && ls")


def test_approved_record_unlocks_write_without_a_nameerror(monkeypatch, tmp_path):
    """The FIRST write an APPROVED record unlocks must not crash.

    guard() referenced `fr` (the freshness module) without ever binding it in
    that scope, so any scope-matched APPROVED record raised NameError. main.py
    catches handler exceptions on the fail-closed path and emits "Methodology
    hook received no input — fail-closed blocked.", so the symptom was a write
    the approval had just authorised being denied with a misleading reason.
    Found in a live Hermes session: E-002 was APPROVED and src/app.py still
    could not be written.
    """
    from modules import guard as guard_mod

    (tmp_path / "src").mkdir()
    (tmp_path / "docs" / "experiments").mkdir(parents=True)
    payload = {
        "tool_name": "file_editor",
        "tool_input": {"path": str(tmp_path / "src" / "app.py"), "content": "x"},
        "cwd": str(tmp_path),
    }
    monkeypatch.setattr(guard_mod, "find_approved", lambda *a, **k: (
        True, "record E-002 (scope matched)",
        {"verdict": "CURRENT", "record": "docs/experiments/E-002.md", "reason": "",
         "changed": [], "commit": None},
    ))

    result = guard_mod.guard(payload)
    assert result["decision"] == "allow", result


# --- E-174: the gate's own edges stop lying -------------------------------------
def test_a_deploy_path_in_a_read_only_command_is_not_a_deploy():
    """Only a deploy COMMAND is a deploy; naming deploy/ is not (E-174)."""
    from modules.deploy_gate import DEPLOY_CMD_RE

    assert not DEPLOY_CMD_RE.search(
        "python3 -c \"print('deploy/docker-compose.yml')\"")
    assert DEPLOY_CMD_RE.search("./deploy.sh")
    assert DEPLOY_CMD_RE.search("npm run deploy")


def test_short_target_earns_no_attempt_count(tmp_path):
    """A 1-char needle matched half the trail and reported 'attempt #59'."""
    from modules import guard as guard_mod
    log_dir = tmp_path / ".metodoloji" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "hook-audit.log").write_text(
        '{"tool":"Bash","input":{"command":"echo x"}}\n', encoding="utf-8")
    assert guard_mod._prior_attempts(str(tmp_path), "x") == 0


def test_attempt_count_matches_the_target_as_a_token(tmp_path):
    """Substring hits on a longer path must not inflate the count."""
    from modules import guard as guard_mod
    log_dir = tmp_path / ".metodoloji" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "hook-audit.log").write_text(
        '{"tool":"Bash","input":{"command":"echo src/app.ts"}}\n', encoding="utf-8")
    assert guard_mod._prior_attempts(str(tmp_path), "src/app.ts") == 1
    assert guard_mod._prior_attempts(str(tmp_path), "src/app.tsx") == 0


def test_workflow_threshold_only_matches_an_invocation():
    """A quoted sentence naming the command is not the command (E-174 lesson)."""
    from modules import guard as guard_mod
    forced = "python3 /x/workflow.py complete --slug demo --stage one --force"
    assert guard_mod._workflow_threshold(forced)
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py complete --slug demo --stage one") == ""
    assert guard_mod._workflow_threshold(
        'echo "workflow.py complete --force"') == ""


def test_workflow_threshold_handles_global_options_and_prose():
    from modules import guard as guard_mod
    global_force = ("python3 /x/workflow.py --project-root /p complete "
                    "--slug demo --stage one --force")
    assert guard_mod._workflow_threshold(global_force)
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py --project-root=/p block --slug demo --reason r")
    assert guard_mod._workflow_threshold(
        "cd /p && python3 /x/workflow.py --project-root /p create "
        "--builtin seo-visibility")
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py --project-root /p complete --slug demo "
        "--stage one") == ""
    assert guard_mod._workflow_threshold(
        "echo workflow.py complete --force") == ""
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py status --slug demo") == ""


def test_pre_asks_the_user_at_a_forced_completion(tmp_path, monkeypatch):
    """Claude Code gets an `ask`; an unattended runtime gets a relay warning."""
    from modules import guard as guard_mod
    cli = str(Path(__file__).resolve().parents[3] / "hooks" / "scripts" / "workflow.py")
    payload = {
        "cwd": str(tmp_path),
        "tool_name": "Bash",
        "tool_input": {"command": f"python3 {cli} complete --slug demo "
                                  "--stage one --force"},
    }
    monkeypatch.setenv("METODOLOJI_RUNTIME", "claude")
    assert guard_mod.pre(payload)["decision"] == "ask"

    monkeypatch.setenv("METODOLOJI_RUNTIME", "openhands")
    out = guard_mod.pre(payload)
    assert out["decision"] == "allow"
    assert any("ask the user" in w for w in out["methodology_warnings"])


# --- a 'done' story must have measured something ---------------------------

_DONE_UNMEASURED = """# Story: S-900 — Done but never measured
- **Status:** done

## Acceptance Criteria
- [AC-001] Given X When Y Then Z
  - Experiment: —
  - Type: agent-verifiable
  - Measured: false
  - Verify: ls -d apps
  - [HYPOTHESIS]
- [AC-002] Given X When Y Then Z
  - Experiment: —
  - Type: agent-verifiable
  - Measured: false
  - Verify: pnpm build
  - [HYPOTHESIS]

## Technical Tasks
- [ ] Task 1 (AC: AC-001)
"""

def test_done_story_with_no_measured_ac_is_rejected():
    """The [HYPOTHESIS] opt-out is for work in progress, not for closing.

    Real Agently session (2026-11-16): S-001 reached `ready-for-dev` with six
    ACs, every one `Experiment: —` / `Measured: false` / [HYPOTHESIS], and the
    chain read green. Nothing stopped that story from being flipped to `done`
    with nothing measured — the gate checked that the tag was PRESENT, never
    that the story had measured anything.
    """
    from modules.guard import _validate_story_metadata
    valid, reason = _validate_story_metadata(_DONE_UNMEASURED)
    assert valid is False, "an all-hypothesis story must not close as done"
    assert "no acceptance criterion is measured" in reason, reason

def test_unmeasured_hypotheses_are_fine_while_the_story_is_open():
    """The same story at review/in-progress stays legal — the tag is the point."""
    from modules.guard import _validate_story_metadata
    for status in ("ready-for-dev", "in-progress", "review"):
        valid, reason = _validate_story_metadata(
            _DONE_UNMEASURED.replace("- **Status:** done",
                                     f"- **Status:** {status}"))
        assert valid is True, (status, reason)

def test_one_measured_ac_is_enough_to_close():
    from modules.guard import _validate_story_metadata
    valid, reason = _validate_story_metadata(
        _DONE_UNMEASURED.replace("  - Measured: false\n  - Verify: ls -d apps",
                                 "  - Measured: true\n  - Verify: ls -d apps"))
    assert valid is True, reason

def test_tier_1_done_story_needs_no_measured_basis():
    """Tier 1 (trivial/doc/hotfix) is exempt by policy."""
    from modules.guard import _validate_story_metadata
    valid, reason = _validate_story_metadata(
        _DONE_UNMEASURED.replace("- **Status:** done",
                                 "- **Status:** done\n- **Rigor Tier:** 1"))
    assert valid is True, reason


# --- a done story cannot leave its own DoD checklist open --------------------

def _dod_story(status="done", dod="- [x] DoD-001: a\n  - Verify: `pytest -q`\n"):
    return ("## Story: S-945\n"
            f"- **Status:** {status}\n\n"
            "## Acceptance Criteria\n"
            "- [AC-001] Given X When Y Then Z\n"
            "  - Experiment: E-001\n  - Type: user-evaluable\n"
            "  - Measured: true\n  - Verify: `pytest -q`\n\n"
            "## Definition of Done\n\n" + dod)


def test_done_story_with_an_unchecked_dod_item_is_refused():
    """Measured live on cloud-mail S-001: done, QR-002 APPROVED, DoD-001/002/004
    still `- [ ]`. The story's own checklist contradicted its status and no
    surface compared them.

    `sync-story-qr.py --apply` makes it worse rather than better: it rewrites
    the story's embedded QR table from the record, so the stale-table drift the
    commit gate can see disappears while the checklist stays open.
    """
    from modules.guard import _validate_story_metadata
    valid, why = _validate_story_metadata(_dod_story(
        dod="- [ ] DoD-001: a\n  - Verify: `pytest -q`\n"
            "- [x] DoD-002: b\n  - Verify: `pytest -q`\n"))
    assert not valid
    assert "DoD-001" in why and "DoD-002" not in why


def test_all_checked_is_accepted():
    from modules.guard import _validate_story_metadata
    assert _validate_story_metadata(_dod_story())[0] is True


def test_an_open_checklist_is_normal_before_done():
    """The shipped create-story template writes every DoD item unchecked; that
    is a draft, not a defect."""
    from modules.guard import _validate_story_metadata
    for status in ("backlog", "in-progress", "review"):
        assert _validate_story_metadata(
            _dod_story(status=status,
                       dod="- [ ] DoD-001: a\n  - Verify: `pytest -q`\n"))[0] is True


def test_the_token_form_declares_no_checkbox_state():
    """`_template_S.md` writes `- [DoD-001] …`; there is no box to read."""
    from modules.guard import _unchecked_dod_items
    assert _unchecked_dod_items(_dod_story(
        dod="- [DoD-001] a\n  - Verify: `pytest -q`\n")) == []


def test_only_the_dod_section_is_read():
    """A review-patch bullet (`- [ ] [Review][Patch] DoD-002 …`) is a finding,
    not a DoD item, and a body mention is not a declaration."""
    from modules.guard import _unchecked_dod_items
    text = _dod_story() + "\n## Review Follow-ups\n\n- [ ] [Review][Patch] DoD-002 is wrong\n"
    assert _unchecked_dod_items(text) == []


# --- a done story's Evidence convention applies to every item it keeps ------

def test_a_done_story_that_keeps_evidence_lines_must_cover_every_item():
    """Measured live on cloud-mail S-028: done, four of five items carry
    `- Evidence:`, DoD-003 carries only `- Verify:`. The checklist read
    complete while one item named no evidence at all."""
    from modules.guard import _dod_items_missing_evidence, _validate_story_metadata
    text = _dod_story(dod=(
        "- [x] DoD-001: a\n  - Verify: `pytest -q`\n  - Evidence: 4/4 pass\n"
        "- [x] DoD-002: b\n  - Verify: `pytest -q`\n"))
    assert _dod_items_missing_evidence(text) == ["DoD-002"]
    valid, why = _validate_story_metadata(text)
    assert not valid and "DoD-002" in why and "DoD-001" not in why.split("DoD-002")[0]


def test_a_story_that_never_kept_evidence_is_not_judged():
    """Fourteen live done stories predate the Evidence convention; demanding it
    retroactively would refuse finished work over a form it never followed."""
    from modules.guard import _dod_items_missing_evidence, _validate_story_metadata
    text = _dod_story(dod=(
        "- [x] DoD-001: a\n  - Verify: `pytest -q`\n"
        "- [x] DoD-002: b\n  - Verify: `pytest -q`\n"))
    assert _dod_items_missing_evidence(text) == []
    assert _validate_story_metadata(text)[0] is True


def test_evidence_is_bounded_by_the_item_it_belongs_to():
    """The next item's Evidence line must not satisfy this one."""
    from modules.guard import _dod_items_missing_evidence
    text = _dod_story(dod=(
        "- [x] DoD-001: a\n  - Verify: `pytest -q`\n"
        "- [x] DoD-002: b\n  - Verify: `pytest -q`\n  - Evidence: 4/4 pass\n"))
    assert _dod_items_missing_evidence(text) == ["DoD-001"]


def test_the_token_form_is_read_for_evidence_too():
    """`_template_S.md` writes `- [DoD-001] …`; its Evidence line is the same."""
    from modules.guard import _dod_items_missing_evidence
    text = _dod_story(dod=(
        "- [DoD-001] a\n  - Verify: `pytest -q`\n  - Evidence: 4/4 pass\n"
        "- [DoD-002] b\n  - Verify: `pytest -q`\n"))
    assert _dod_items_missing_evidence(text) == ["DoD-002"]


# --- a deploy cannot ship a story whose review did not approve it ------------

def _deployable(story_status="done", qr_status="APPROVED",
                tier="1", sprint=True):
    """A tree that satisfies every OTHER deploy obligation.

    The point of the fixture is that only the QR verdict varies, so a deny can
    only come from the verdict rule and not from a missing IR/SP/PR record.
    """
    td, root = _make_project(stories=[("S-001", story_status)],
                             records=[("QR-001", "S-001")])
    story = root / "docs/development/stories/S-001.md"
    story.write_text(
        f"## Story: S-001\n- **Status:** {story_status}\n"
        f"- **Rigor Tier:** {tier}\n- **Story key:** 1-1-x\n"
        + ("- **Sprint:** SP-001\n" if sprint else ""),
        encoding="utf-8")
    if qr_status != "APPROVED":
        # Rewrite the fixture record's verdict; the canonical row form is what
        # the writer emits, so the deny exercises the real reader.
        (root / "docs/quality/QR-001.md").write_text(
            "# Quality Record: QR-001\n\n| Field | Value |\n|------|-------|\n"
            "| Story | S-001 |\n"
            f"| Status | {qr_status} |\n", encoding="utf-8")
    (root / "docs/development/IR-001.md").write_text(
        "# IR\n- **Status:** READY\n", encoding="utf-8")
    if sprint:
        (root / "docs/development/SP-001.md").write_text(
            "# Sprint Planning: SP-001\n\n- **Status:** completed\n"
            "- **Stories:** S-001\n", encoding="utf-8")
    (root / "docs/development/PR-001.md").write_text(
        "# Production Readiness: PR-001\n\n- **Status:** deployed\n"
        "- **Stories:** S-001\n", encoding="utf-8")
    return td, root


def test_deploy_refuses_a_done_story_whose_qr_rejected_it(tmp_path, monkeypatch):
    """Measured 2026-12-08: `make deploy` returned allow on this tree.

    The deploy gate asked only whether a QR EXISTED (`_find_done_stories_
    without_qr`). A record that read REJECTED satisfied that question, so a
    story marked `done` with a rejected review could ship.
    """
    from modules import config
    from modules.guard import deploy
    td, root = _deployable(qr_status="REJECTED")
    try:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
        monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
        monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
        res = deploy({"tool_name": "terminal",
                      "tool_input": {"command": "make deploy"}})
        assert res["decision"] == "deny", res.get("reason", "")
        assert "QR-001.md" in res["reason"]
        assert "REJECTED" in res["reason"]
    finally:
        td.cleanup()


def test_deploy_allows_an_approved_story(tmp_path, monkeypatch):
    from modules import config
    from modules.guard import deploy
    td, root = _deployable(qr_status="APPROVED")
    try:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
        monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
        monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
        res = deploy({"tool_name": "terminal",
                      "tool_input": {"command": "make deploy"}})
        assert res["decision"] == "allow", res.get("reason", "")
    finally:
        td.cleanup()


def test_commit_and_deploy_get_the_verdict_from_one_owner(tmp_path):
    """Both surfaces call `record_chain_gate.check_gate_records`, so neither can
    answer the verdict question on its own and drift from the other."""
    td, root = _deployable(qr_status="REJECTED")
    try:
        commit = _check_gate_records(str(root), "git commit blocked")
        ship = _check_gate_records(str(root), "Deploy blocked", include_pr=True)
        assert commit["decision"] == "deny"
        assert ship["decision"] == "deny"
        # same rule, same wording apart from the actor the caller names
        assert "QR-001.md" in commit["reason"] and "QR-001.md" in ship["reason"]
        assert "not APPROVED" in commit["reason"]
        assert "not APPROVED" in ship["reason"]
    finally:
        td.cleanup()


def test_a_review_story_may_be_deployed_without_an_approved_qr(tmp_path):
    """`review` is where an open or rejected review legitimately lives; only a
    `done` story claims approval."""
    td, root = _deployable(story_status="review", qr_status="REJECTED")
    try:
        assert _check_gate_records(str(root), "Deploy blocked",
                                   include_pr=True)["decision"] == "allow"
    finally:
        td.cleanup()


# --- harbor-session secret/free-zone signals (2026-12-26) --------------------
# `git check-ignore -v .metodoloji/initialized` killed the whole chain as a gate
# key reference while revealing no key content; `.[m]etodoloji` bypassed the
# same guard entirely via a shell character class; and prose in
# review-findings.json that merely named `.metodoloji/` was blocked as a secret
# access.

def test_secret_ref_allows_git_metadata_and_folds_glob_classes():
    from modules.guard import _secret_ref
    assert not _secret_ref("git check-ignore -v .metodoloji/initialized")
    assert not _secret_ref("git restore --staged .metodoloji")
    assert not _secret_ref("ls .[m]etodoloji/")
    assert _secret_ref("cat .[m]etodoloji/gate-key")
    assert _secret_ref("cat .[m]etodoloji/jev-key")
    assert _secret_ref("git add -f .metodoloji/gate-key")


def test_secret_ref_allows_project_state_dir_reads():
    """Real-session false positive: reading the project's own .metodoloji state
    (workflow S-1.state.json, events.jsonl) or a read-only grep whose pattern
    merely spells `.metodoloji` was denied as a gate-key reference."""
    from modules.guard import _secret_ref
    home = str(Path.home())
    assert not _secret_ref(
        "cat /root/workspace/nexus/.metodoloji/workflow/S-1.state.json")
    assert not _secret_ref(
        "head -50 /root/workspace/nexus/.metodoloji/workflow/events.jsonl")
    assert not _secret_ref(
        'grep -n -i "config\\|\\.metodoloji" /p/README.md | head -60')
    assert not _secret_ref(
        f"cat {home}/workspace/nexus/.metodoloji/workflow/S-1.state.json")
    assert not _secret_ref(
        f"ls -la {home}/workspace/nexus/.metodoloji/workflow && "
        f"cat {home}/workspace/nexus/.metodoloji/initialized")
    # The HOME key store stays closed while the project state dir is readable.
    assert _secret_ref("cat ~/.metodoloji/other")
    assert _secret_ref("cat $HOME/.metodoloji/other")
    assert _secret_ref("cat ${HOME}/.metodoloji/other")
    assert _secret_ref(f"cat {home}/.metodoloji/other")


def test_guard_secret_content_prose_metodoloji_allowed(tmp_path, monkeypatch):
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {
                     "path": "docs/development/review-findings.json",
                     "content": '{"title": "drops tracked .metodoloji/ ignore"}'}})
    assert res["decision"] == "allow"


def test_guard_secret_content_key_path_still_denies(tmp_path, monkeypatch):
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "file_editor",
                 "tool_input": {"path": "scratch/x.py",
                                "content": "open('.metodoloji/jev-key').read()"}})
    assert res["decision"] == "deny"


def test_guard_glob_spelled_state_dir_restore_is_allowed(tmp_path, monkeypatch):
    from modules.guard import guard
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = guard({"tool_name": "terminal",
                 "tool_input": {"command": "git restore --staged .[m]etodoloji"}})
    assert res["decision"] == "allow"


def test_workflow_threshold_scans_all_invocations_and_scopes_force():
    from modules import guard as guard_mod
    compound = ("python3 /x/workflow.py status --slug s && "
                "python3 /x/workflow.py complete --slug s --stage one --force")
    assert guard_mod._workflow_threshold(compound)
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py status --slug s && "
        "python3 /x/workflow.py create --builtin seo-visibility")
    assert guard_mod._workflow_threshold(
        "python3 /x/workflow.py complete --slug s --stage one && echo --force"
    ) == ""
    assert guard_mod._workflow_threshold(
        "python3 -u /x/workflow.py --project-root /p complete --slug s "
        "--stage one --force")


def test_workflow_threshold_handles_compact_commands_wrappers_and_interpreters():
    from modules import guard as guard_mod
    compact = ("python3 /x/workflow.py status --slug s&&"
               "python3 /x/workflow.py complete --slug s --stage one --force")
    assert guard_mod._workflow_threshold(compact)
    assert guard_mod._workflow_threshold(
        'bash -c "python3 workflow.py complete --slug s --stage one --force"')
    assert guard_mod._workflow_threshold(
        "sh -lc 'python3 workflow.py create --builtin seo-visibility'")
    assert guard_mod._workflow_threshold(
        "python.exe /x/workflow.py complete --slug s --stage one --force")
    assert guard_mod._workflow_threshold(
        "py -3 /x/workflow.py complete --slug s --stage one --force")
    assert guard_mod._workflow_threshold(
        "FOO=1 /x/workflow.py complete --slug s --stage one --force")


def test_workflow_threshold_ignores_prose_wrapper_prose_and_lookalike_script():
    from modules import guard as guard_mod
    assert guard_mod._workflow_threshold(
        'echo "python3 workflow.py complete --slug s --stage one --force"') == ""
    assert guard_mod._workflow_threshold(
        "bash -c 'echo workflow.py complete --slug s --stage one --force'") == ""
    assert guard_mod._workflow_threshold(
        "python3 /x/myworkflow.py complete --slug s --stage one --force") == ""


def test_workflow_threshold_resolves_the_launch_head_not_arguments():
    from modules import guard as guard_mod
    warn = guard_mod._workflow_threshold
    assert warn("echo python3 workflow.py complete --force") == ""
    assert warn("echo sudo python3 workflow.py block --slug s") == ""
    assert warn("command -v python3 workflow.py complete --force") == ""
    assert warn("python3 --version workflow.py complete --force") == ""
    assert warn("sudo bash -c 'python3 workflow.py block --slug s'")
    assert warn(
        "env FOO=1 sh -lc 'python3 workflow.py complete --force'")
    assert warn("sudo -u root python3 workflow.py complete --force")
