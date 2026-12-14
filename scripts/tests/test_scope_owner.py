"""E-291: one owner for what a Code Scope / Plan entry means.

`hooks/engine/modules/scopeglob.py` is the single definition of the glob dialect,
of path normalization and of the literal fast path. These tests hold the two
things a shared owner must guarantee, and the one policy it must NOT flatten:

  * every reader delegates to it (identity, so a future copy is a test failure);
  * the delegation changed no answer — the gate's matcher, its pre-E-291 rule,
    and the dialect's own pre-E-291 source all agree over the corpus;
  * case policy is still the caller's: a scope is an envelope and folds case, a
    plan is an authority and does not.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
GATE = PLUGIN / "skills" / "research-experiment" / "scripts"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
if str(GATE) not in sys.path:
    sys.path.insert(0, str(GATE))

import run_experiment as gate  # noqa: E402
import modules.freshness as freshness  # noqa: E402
import modules.plan as plan_mod  # noqa: E402
import modules.scopeglob as scopeglob  # noqa: E402


def _corpus_entries() -> list[str]:
    entries: set[str] = set()
    for rec in sorted((PLUGIN / "docs" / "experiments").glob("*.md")):
        if rec.name == "_template.md":
            continue
        for line in rec.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().lower().startswith("- **code scope:**"):
                value = line.split(":**", 1)[-1].strip()
                entries.update(e for e in value.replace(",", " ").split() if e)
                break
    return sorted(entries)


def test_every_reader_normalizes_through_the_one_owner():
    assert gate._strip_dot_prefix is scopeglob.normalize
    assert freshness._strip_dot_prefix is scopeglob.normalize
    assert plan_mod._strip_dot_prefix is scopeglob.normalize


def test_every_reader_speaks_the_one_dialect():
    for pattern in ("src/**", "a/**/b?.py", "docs/*.md", "./lib/**", "x[1].py"):
        source = scopeglob.glob_to_regex(pattern)
        assert gate.glob_to_regex(pattern) == source, pattern
        assert plan_mod._glob_to_regex(pattern) == source, pattern


def test_the_shared_dialect_reproduces_the_pre_fix_source_over_the_corpus():
    """Byte-identical regex sources, not just the same answers on some targets.

    A different source that happens to agree on today's files is exactly how a
    copy drifts silently: it fails on the entry nobody wrote yet. The reference
    is the gate's own pre-E-291 body, kept uncached off the product path.
    """
    entries = _corpus_entries()
    assert entries, "the corpus must contribute entries to compare"
    diffs = [e for e in entries if scopeglob.glob_to_regex(e) != gate._glob_to_regex_reference(e)]
    assert diffs == [], diffs[:5]


def test_a_leading_dot_slash_on_the_entry_names_the_same_file():
    """The drift that made the owner: only the gate stripped the ENTRY."""
    for entry, target in (("./src/a.py", "src/a.py"),
                          ("./src/**", "src/a.py"),
                          ("./src/**", "src/deep/b.py"),
                          ("src/**", "./src/a.py")):
        assert gate.scope_matches(entry, target) is True, (entry, target)
        assert freshness.scope_matches(entry, target) is True, (entry, target)


def test_a_dot_directory_survives_the_normalization():
    assert scopeglob.normalize(".github/workflows/ci.yml") == ".github/workflows/ci.yml"
    assert scopeglob.normalize("./.github/workflows/ci.yml") == ".github/workflows/ci.yml"
    assert gate.scope_matches(".github/workflows/**", ".github/workflows/ci.yml") is True


def test_the_gate_compiles_nothing_for_a_literal_only_scope():
    gate._compiled_glob.cache_clear()
    gate._glob_regex.cache_clear()
    gate._scope_patterns.cache_clear()
    before = gate._compiled_glob.cache_info().misses
    assert gate.scope_matches("README.md, docs/experiments/E-290.md", "README.md") is True
    assert gate._compiled_glob.cache_info().misses == before


def test_the_gate_compiles_one_pattern_per_distinct_glob():
    """861 literals may not become 861 compiles; 15 globs must be 15."""
    entries = _corpus_entries()
    globs = {e for e in entries if "*" in e or "?" in e}
    gate._compiled_glob.cache_clear()
    gate._glob_regex.cache_clear()
    gate._scope_patterns.cache_clear()
    labels = ["README.md", "hooks/engine/modules/freshness.py",
              ".github/workflows/ci.yml", "docs/experiments/E-290.md"]
    for target in labels:
        for entry in entries:
            gate.scope_matches(entry, target)
    assert gate._compiled_glob.cache_info().misses == len(globs), (
        gate._compiled_glob.cache_info().misses, len(globs))


def test_the_gate_answers_exactly_as_its_pre_fix_rule_did():
    entries = _corpus_entries()
    targets = ["README.md", "src/app.py", "docs/İ.md", "docs/i.md",
               ".github/workflows/ci.yml", "a/b[1].py",
               "hooks/engine/modules/freshness.py", "build/x.py"]

    def old_rule(entry: str, target: str) -> bool:
        stripped = target.replace("\\", "/")
        while stripped.startswith("./"):
            stripped = stripped[2:]
        return any(gate._compiled_glob(p).fullmatch(stripped)
                   for p in gate._scope_patterns(entry))

    diffs = [(e, t) for e in entries for t in targets
             if gate.scope_matches(e, t) != old_rule(e, t)]
    assert diffs == [], diffs[:5]


def test_a_non_ascii_pair_is_answered_by_the_compiled_owner():
    """`re.IGNORECASE` folds İ/i and ı/I; `str.lower()` does not (E-290).

    The literal fast path may not answer such a pair: it must defer, so the
    answer is the compiled pattern's. Pinned here because the fast path moved
    into a new module and the guard had to move with it.
    """
    assert scopeglob.literal_matches("docs/i.md", "docs/İ.md") is None
    assert scopeglob.literal_matches("docs/ı.md", "docs/I.md") is None
    assert scopeglob.literal_matches("docs/i.md", "docs/i.md") is True
    assert gate.scope_matches("docs/i.md", "docs/İ.md") is True


def test_case_policy_is_the_callers_and_is_named():
    # A scope is a safety envelope: it must not spuriously refuse.
    assert gate.scope_matches("README.md", "readme.md") is True
    assert freshness.scope_matches("README.md", "readme.md") is True
    # A plan is an authority: it names exactly what it means.
    compiled = {"planned_exact": {scopeglob.normalize("README.md")},
                "planned_patterns": []}
    assert plan_mod.plan_match(compiled, "readme.md") is False
    assert plan_mod.plan_match(compiled, "README.md") is True
    # ...and the policy is a parameter, not a property of a particular copy.
    assert scopeglob.matches("README.md", "readme.md", case_sensitive=True) is False
    assert scopeglob.matches("README.md", "readme.md", case_sensitive=False) is True


def test_the_entry_splitter_stays_with_its_owner():
    """The grammar is each caller's contract; the memo key must include it."""
    text = "a.py, b/**, c?.py"
    assert scopeglob.normalize_entries(text, gate._scope_patterns) == (
        "a.py", "b/**", "c?.py")
    # Two different splitters must not share one memo answer.
    other = lambda value: [value.upper()]  # noqa: E731
    assert scopeglob.normalize_entries(text, other) == (text.upper(),)
    assert scopeglob.normalize_entries(text, gate._scope_patterns) == (
        "a.py", "b/**", "c?.py")


def test_the_dialect_is_a_leaf_the_engine_can_always_import():
    source = (ENGINE / "modules" / "scopeglob.py").read_text(encoding="utf-8")
    imports = [line for line in source.splitlines()
               if line.startswith("import ") or line.startswith("from ")]
    assert not any("run_experiment" in line or "modules." in line for line in imports), imports
