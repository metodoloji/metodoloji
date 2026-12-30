"""Structural scope — the third category in guard.py.

Product code needs a VERIFIED experiment; measurement benches stage under an
undecided record; code that carries no empirical claim had neither, so the first
`src/` write of any greenfield project was blocked and the cheapest way through
was a fabricated hypothesis (a subagent in a consuming project wrote a fake E-001
for exactly that reason).

A structural declaration is the honest door: scoped, justified, warned on every
write, and never able to downgrade a measured claim. These tests pin that shape.
"""

import sys
from pathlib import Path

import pytest

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.guard import guard  # noqa: E402
from modules import config  # noqa: E402


VALID = """# Structural Scope: STRUCT-001 — Application skeleton

- **Status:** declared
- **Justification:** Scaffold only: manifest, TypeScript config and an app root that renders
  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.
- **Scope:** src/**, package.json, tsconfig.json
- **Declared:** 21.10.2026
- **Reviewed-By:**
"""


def _project(tmp_path, declaration=VALID, name="STRUCT-001.md"):
    d = tmp_path / "docs/development/structural"
    d.mkdir(parents=True)
    if declaration is not None:
        (d / name).write_text(declaration, encoding="utf-8")
    return tmp_path


def _hard(monkeypatch, root):
    monkeypatch.setattr(config, "hook_gate_mode", lambda key: "hard")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)


def _write(path):
    return guard({"tool_name": "file_editor",
                  "tool_input": {"path": path, "content": "export const x = 1;\n"}})


def test_declared_scope_allows_the_write_with_a_warning(tmp_path, monkeypatch):
    """1. A valid declaration unlocks the path and says so out loud."""
    _hard(monkeypatch, _project(tmp_path))
    res = _write("src/app.ts")
    assert res["decision"] == "allow"
    assert any("structural scope declared in STRUCT-001" in w
               for w in res.get("methodology_warnings", [])), res


def test_status_draft_is_not_a_declaration(tmp_path, monkeypatch):
    """2. Only declared|ratified counts — a draft is someone thinking aloud."""
    _hard(monkeypatch, _project(tmp_path, VALID.replace("**Status:** declared",
                                                        "**Status:** draft")))
    assert _write("src/app.ts")["decision"] == "deny"


def test_short_justification_is_refused(tmp_path, monkeypatch):
    """3. An unexplained exemption is the abuse case."""
    short = VALID.replace(
        "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
        "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
        "**Justification:** scaffold")
    _hard(monkeypatch, _project(tmp_path, short))
    assert _write("src/app.ts")["decision"] == "deny"


def test_benches_are_never_structural(monkeypatch, tmp_path):
    """4. A measurement bench still needs a real experiment — the exemption
    must not become a way around the instrument rule."""
    _hard(monkeypatch, _project(tmp_path, VALID.replace(
        "**Scope:** src/**, package.json, tsconfig.json",
        "**Scope:** scripts/bench/**")))
    assert _write("scripts/bench/bench_x.mjs")["decision"] == "deny"


def test_approved_record_wins_over_a_declaration(tmp_path, monkeypatch):
    """5. A declaration can never downgrade a measured claim: the approval path
    is evaluated first, so the structural warning must not appear."""
    _hard(monkeypatch, _project(tmp_path))

    import modules.guard as g

    monkeypatch.setattr(g, "find_approved",
                        lambda rel, root="": (True, "approved by E-004", None))
    res = _write("src/app.ts")
    assert res["decision"] == "allow"
    assert not any("structural scope" in w for w in res.get("methodology_warnings", [])), res


def test_no_structural_directory_behaves_as_before(tmp_path, monkeypatch):
    """6. A project that never declares anything sees today's behaviour."""
    _hard(monkeypatch, tmp_path)
    assert _write("src/app.ts")["decision"] == "deny"


FRONTMATTER = """---
id: STRUCT-005
status: declared
scope: src/**
justification: "Deterministic signal models and freshness policy; pure domain, no I/O."
declared: 2026-12-28
---
"""


def test_frontmatter_declaration_denied_with_format_diagnostic(tmp_path, monkeypatch):
    """7. YAML frontmatter is not read: the deny names the file and the format."""
    _hard(monkeypatch, _project(tmp_path, FRONTMATTER))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    reason = res["reason"]
    assert "STRUCT-001.md" in reason, reason
    assert "YAML frontmatter" in reason and "bullet lines" in reason, reason
    assert "_template_STRUCT.md" in reason, reason


def test_draft_declaration_is_reported_with_its_status(tmp_path, monkeypatch):
    """8. A rejected declaration names itself and the field that failed."""
    _hard(monkeypatch, _project(tmp_path, VALID.replace("**Status:** declared",
                                                        "**Status:** draft")))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "STRUCT-001.md" in res["reason"] and "draft" in res["reason"], res["reason"]


def test_short_justification_reports_the_length(tmp_path, monkeypatch):
    """9. A short justification says how many characters it found."""
    short = VALID.replace(
        "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
        "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
        "**Justification:** scaffold")
    _hard(monkeypatch, _project(tmp_path, short))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "STRUCT-001.md" in res["reason"], res["reason"]
    assert "8 character(s)" in res["reason"], res["reason"]


def test_deny_offers_the_structural_format_when_none_exists(tmp_path, monkeypatch):
    """10. Non-measurable code gets the structural remedy, not only E records."""
    _hard(monkeypatch, tmp_path)
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    reason = res["reason"]
    for token in ("Structural Scope", "_template_STRUCT.md",
                  "- **Status:**", "- **Scope:**", "- **Justification:**"):
        assert token in reason, (token, reason)


def test_unrelated_malformed_declaration_is_not_named(tmp_path, monkeypatch):
    """11. Only a declaration that claims this path is reported."""
    _hard(monkeypatch, _project(tmp_path, FRONTMATTER.replace("scope: src/**",
                                                              "scope: other/**")))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "STRUCT-001.md" not in res["reason"], res["reason"]
    assert "_template_STRUCT.md" in res["reason"], res["reason"]


def test_bench_deny_does_not_offer_structural_scope(monkeypatch, tmp_path):
    """12. A measurement bench still has no structural exit."""
    _hard(monkeypatch, _project(tmp_path, VALID.replace(
        "**Scope:** src/**, package.json, tsconfig.json",
        "**Scope:** scripts/bench/**")))
    res = _write("scripts/bench/bench_x.mjs")
    assert res["decision"] == "deny"
    assert "Structural Scope" not in res["reason"], res["reason"]
    assert "_template_STRUCT.md" not in res["reason"], res["reason"]


WRAPPED_JUSTIFICATION = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** Scaffold only.\n"
    "  Manifest, TypeScript config and an app root that render nothing measurable; claims live in E-004.")

WRAPPED_SCOPE = VALID.replace(
    "**Scope:** src/**, package.json, tsconfig.json",
    "**Scope:** other/**, package.json,\n  src/**, tsconfig.json")

WRAPPED_SHORT = VALID.replace(
    "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
    "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
    "**Justification:** Scaffold\n  only.")


def test_stray_markdown_file_is_not_a_structural_declaration(tmp_path, monkeypatch):
    """20. Only STRUCT-NNN record files can unlock code, not any notes file."""
    root = _project(tmp_path, None)
    (root / "docs" / "development" / "structural" / "notes.md").write_text(
        VALID, encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "notes.md" in res["reason"], res["reason"]
    assert "not a STRUCT-NNN declaration" in res["reason"], res["reason"]


def test_malformed_struct_filename_is_not_a_declaration(tmp_path, monkeypatch):
    """21. A STRUCT-like name without a numeric id is not a record."""
    root = _project(tmp_path, None)
    (root / "docs" / "development" / "structural" / "STRUCT-abc.md").write_text(
        VALID, encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "STRUCT-abc.md" in res["reason"], res["reason"]


def test_duplicate_declaration_ids_refuse_the_write(tmp_path, monkeypatch):
    """22. One id, one declaration — the write gate agrees with the story gate."""
    root = _project(tmp_path, VALID)
    (root / "docs" / "development" / "structural" /
     "STRUCT-001-copy.md").write_text(VALID, encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "2 declarations claim id STRUCT-1" in res["reason"], res["reason"]
    assert "STRUCT-001.md" in res["reason"] and "STRUCT-001-copy.md" in res["reason"]


def test_slugged_declaration_still_allows(tmp_path, monkeypatch):
    """23. A slugged STRUCT-NNN-<slug>.md file is still a valid declaration."""
    _hard(monkeypatch, _project(tmp_path, VALID, name="STRUCT-001-scaffold.md"))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")
    assert any("STRUCT-001-scaffold.md" in w
               for w in res.get("methodology_warnings", [])), res


def test_ratified_status_requires_a_qr_id(tmp_path, monkeypatch):
    """17. A declaration cannot call itself ratified without naming its QR."""
    ratified = VALID.replace("**Status:** declared", "**Status:** ratified")
    _hard(monkeypatch, _project(tmp_path, ratified))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "Reviewed-By" in res["reason"] and "ratified" in res["reason"], res["reason"]


def test_ratified_status_refuses_a_non_qr_reviewer(tmp_path, monkeypatch):
    """18. 'approved' is not a QR id; the value must name the review."""
    bad = VALID.replace("**Status:** declared", "**Status:** ratified").replace(
        "- **Reviewed-By:**", "- **Reviewed-By:** approved")
    _hard(monkeypatch, _project(tmp_path, bad))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "QR id" in res["reason"], res["reason"]


def test_ratified_status_with_a_qr_id_allows(tmp_path, monkeypatch):
    """19. The real ratification shape with a QR record still unlocks the path."""
    good = VALID.replace("**Status:** declared", "**Status:** ratified").replace(
        "- **Reviewed-By:**", "- **Reviewed-By:** QR-001")
    root = _project(tmp_path, good)
    quality = root / "docs" / "quality"
    quality.mkdir(parents=True)
    (quality / "QR-001.md").write_text("- **Status:** APPROVED\n", encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")
    assert any("STRUCT-001" in w for w in res.get("methodology_warnings", [])), res


def test_ratified_status_requires_the_qr_record_to_exist(tmp_path, monkeypatch):
    """24. A QR id that resolves to no record is a review nobody can read."""
    good = VALID.replace("**Status:** declared", "**Status:** ratified").replace(
        "- **Reviewed-By:**", "- **Reviewed-By:** QR-001")
    _hard(monkeypatch, _project(tmp_path, good))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "QR-001" in res["reason"] and "no QR record" in res["reason"], res["reason"]


def test_ratified_status_requires_the_qr_to_be_approved(tmp_path, monkeypatch):
    """25. An existing QR record that rejected or never ruled cannot ratify."""
    good = VALID.replace("**Status:** declared", "**Status:** ratified").replace(
        "- **Reviewed-By:**", "- **Reviewed-By:** QR-001")
    root = _project(tmp_path, good)
    quality = root / "docs" / "quality"
    quality.mkdir(parents=True)
    (quality / "QR-001.md").write_text("- **Status:** REJECTED\n", encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "QR-001" in res["reason"] and "not APPROVED" in res["reason"], res["reason"]


def test_ratified_status_accepts_lowercase_approved_qr(tmp_path, monkeypatch):
    good = VALID.replace("**Status:** declared", "**Status:** ratified").replace(
        "- **Reviewed-By:**", "- **Reviewed-By:** QR-001")
    root = _project(tmp_path, good)
    quality = root / "docs" / "quality"
    quality.mkdir(parents=True)
    (quality / "QR-001.md").write_text("- **Status:** approved\n", encoding="utf-8")
    _hard(monkeypatch, root)
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")


def test_structural_hint_names_qr_and_heading_rules(tmp_path, monkeypatch):
    _hard(monkeypatch, tmp_path)
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    reason = res["reason"]
    assert "QR-<digits>" in reason and "APPROVED" in reason, reason
    assert "heading id equal to the filename id" in reason, reason


def test_heading_id_must_match_filename(tmp_path, monkeypatch):
    swapped = VALID.replace("# Structural Scope",
                            "# Structural Scope: STRUCT-002 — other")
    _hard(monkeypatch, _project(tmp_path, swapped))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "STRUCT-002" in res["reason"] and "STRUCT-001" in res["reason"], res["reason"]


def test_wrapped_justification_counts_continuation_lines(tmp_path, monkeypatch):
    """13. The template wraps Justification: continuation lines are the field."""
    _hard(monkeypatch, _project(tmp_path, WRAPPED_JUSTIFICATION))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")
    assert any("STRUCT-001" in w for w in res.get("methodology_warnings", [])), res


def test_wrapped_scope_globs_on_continuation_lines_cover(tmp_path, monkeypatch):
    """14. A glob on the next line still declares its path."""
    _hard(monkeypatch, _project(tmp_path, WRAPPED_SCOPE))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")


def test_wrapped_short_field_reports_the_whole_field_length(tmp_path, monkeypatch):
    """15. A genuinely short wrapped field reports the joined length."""
    _hard(monkeypatch, _project(tmp_path, WRAPPED_SHORT))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "14 character(s)" in res["reason"], res["reason"]


def test_unindented_line_does_not_join_the_field(tmp_path, monkeypatch):
    """16. An unindented line ends the field; it is not part of Justification."""
    broken = VALID.replace(
        "**Justification:** Scaffold only: manifest, TypeScript config and an app root that renders\n"
        "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
        "**Justification:** scaffold\nSome long unindented sentence that should not count.")
    _hard(monkeypatch, _project(tmp_path, broken))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "8 character(s)" in res["reason"], res["reason"]


def test_scope_claiming_a_bench_is_not_a_declaration(tmp_path, monkeypatch):
    """25. A declaration that also covers scripts/bench/** is invalid for any path."""
    bench = VALID.replace("- **Scope:** src/**, package.json, tsconfig.json",
                          "- **Scope:** src/**, scripts/bench/**")
    _hard(monkeypatch, _project(tmp_path, bench))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "scripts/bench/**" in res["reason"] and "bench" in res["reason"], res["reason"]


def test_multiline_comment_in_scope_is_ignored(tmp_path, monkeypatch):
    commented = VALID.replace(
        "- **Scope:** src/**, package.json, tsconfig.json",
        "- **Scope:** src/** <!-- docs only\n  scripts/bench/**\n  never a scope -->")
    _hard(monkeypatch, _project(tmp_path, commented))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")


def test_multiline_comment_does_not_pad_justification(tmp_path, monkeypatch):
    padded = VALID.replace(
        "Scaffold only: manifest, TypeScript config and an app root that renders\n"
        "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
        "Scaffold x. <!-- filler filler filler filler filler filler\n"
        "  filler filler filler filler filler filler filler filler filler filler -->")
    _hard(monkeypatch, _project(tmp_path, padded))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "11 character(s)" in res["reason"], res["reason"]


def test_template_placeholder_justification_is_not_a_declaration(tmp_path, monkeypatch):
    placeholder = VALID.replace(
        "Scaffold only: manifest, TypeScript config and an app root that renders\n"
        "  an empty map. None of this asserts anything measurable; the measurable claims live in E-004.",
        "<at least 40 characters. What makes these paths non-empirical?>")
    _hard(monkeypatch, _project(tmp_path, placeholder))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "Justification" in res["reason"] and "placeholder" in res["reason"], res["reason"]


def test_template_placeholder_scope_is_not_a_declaration(tmp_path, monkeypatch):
    placeholder = VALID.replace(
        "- **Scope:** src/**, package.json, tsconfig.json",
        "- **Scope:** <globs, comma or space separated, e.g. src/**, package.json>")
    _hard(monkeypatch, _project(tmp_path, placeholder))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "Scope" in res["reason"] and "placeholder" in res["reason"], res["reason"]


def test_nested_bench_glob_is_not_a_declaration(tmp_path, monkeypatch):
    """A glob under scripts/bench/foo/** claims a bench in a subdirectory."""
    bench = VALID.replace("- **Scope:** src/**, package.json, tsconfig.json",
                          "- **Scope:** src/**, scripts/bench/foo/**")
    _hard(monkeypatch, _project(tmp_path, bench))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "scripts/bench/foo/**" in res["reason"] and "bench" in res["reason"], res["reason"]


def test_literal_bench_path_is_not_a_declaration(tmp_path, monkeypatch):
    bench = VALID.replace("- **Scope:** src/**, package.json, tsconfig.json",
                          "- **Scope:** src/**, scripts/bench/foo/bench_x.py")
    _hard(monkeypatch, _project(tmp_path, bench))
    res = _write("src/app.ts")
    assert res["decision"] == "deny", res
    assert "scripts/bench/foo/bench_x.py" in res["reason"], res["reason"]


def test_scope_covering_benches_via_wider_glob_is_not_a_declaration(tmp_path, monkeypatch):
    """26. scripts/** includes scripts/bench/**; the bench rule still applies."""
    bench = VALID.replace("- **Scope:** src/**, package.json, tsconfig.json",
                          "- **Scope:** src/**, scripts/**")
    _hard(monkeypatch, _project(tmp_path, bench))
    res = _write("src/app.ts")
    assert res["decision"] == "deny"
    assert "scripts/**" in res["reason"] and "bench" in res["reason"], res["reason"]


def _coverage_repo(tmp_path, declaration=None, name="STRUCT-001.md"):
    """A git repo with one edited code file, plus an optional declaration."""
    import subprocess
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "b@e"],
                   check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "b"],
                   check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)
    (root / "src" / "app.ts").write_text("export const x = 2;\n", encoding="utf-8")
    if declaration is not None:
        d = root / "docs" / "development" / "structural"
        d.mkdir(parents=True)
        (d / name).write_text(declaration, encoding="utf-8")
    return root


def test_scope_coverage_does_not_miss_structurally_declared_code(tmp_path):
    """27. A valid STRUCT declaration covers the path at commit time too."""
    from modules import guard as guard_mod
    root = _coverage_repo(tmp_path, VALID)
    misses, ran = guard_mod._check_scope_coverage(str(root))
    assert ran is True
    assert "src/app.ts" not in misses, misses


def test_scope_coverage_still_misses_under_invalid_declaration(tmp_path):
    """28. An invalid declaration hides nothing: the path is still a miss."""
    from modules import guard as guard_mod
    root = _coverage_repo(
        tmp_path, VALID.replace("**Status:** declared", "**Status:** draft"))
    misses, ran = guard_mod._check_scope_coverage(str(root))
    assert ran is True
    assert "src/app.ts" in misses, misses


def test_template_comments_do_not_break_a_declaration(tmp_path, monkeypatch):
    """29. The shipped template's indented HTML comments are not field value."""
    templated = VALID.replace(
        "- **Status:** declared",
        "- **Status:** declared\n  <!-- 'declared' = someone asserts it. -->") \
        .replace(
            "- **Reviewed-By:**",
            "- **Reviewed-By:**\n  <!-- Never scripts/bench/** -->")
    _hard(monkeypatch, _project(tmp_path, templated))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")


def test_inline_html_comment_on_status_is_ignored(tmp_path, monkeypatch):
    """30. A comment on the Status line itself is documentation too."""
    inline = VALID.replace(
        "- **Status:** declared",
        "- **Status:** declared   <!-- declared | ratified -->")
    _hard(monkeypatch, _project(tmp_path, inline))
    res = _write("src/app.ts")
    assert res["decision"] == "allow", res.get("reason")
