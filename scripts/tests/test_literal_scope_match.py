"""A scope entry that names one path is matched, not compiled (E-290).

`freshness.scope_matches` compiled a regex for every `Code Scope` entry — 845 of
this tree's 860 distinct entries are literal file paths, so one commit row
compiled 410 regexes to test string equality. These tests pin the two cases and
the boundary between them:

  * a literal entry (no `*`, no `?`) is answered by comparison — no compile;
  * a glob keeps its compiled form, unchanged;
  * the two cases are ONE matcher: every non-ASCII pair defers to `compiled_glob`
    rather than forking `re.IGNORECASE`'s answer with `str.lower()`;
  * the result never moves — parity with the pre-fix rule, and with the gate's
    own matcher, over the tree's whole pattern space.

`bench_literal_scope_match.py` carries the closed set and the control.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
GATE_SCRIPTS = ROOT / "skills" / "research-experiment" / "scripts"
BENCH_DIR = ROOT / "scripts" / "bench"
for _path in (str(ENGINE), str(GATE_SCRIPTS), str(BENCH_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import modules.freshness as fr  # noqa: E402
import bench_literal_scope_match as bench  # noqa: E402


def _compiles(fn) -> tuple[int, object]:
    fr.compiled_glob.cache_clear()
    fr.glob_to_regex.cache_clear()
    fr.is_literal_pattern.cache_clear()
    before = fr.compiled_glob.cache_info().misses
    answer = fn()
    return fr.compiled_glob.cache_info().misses - before, answer


# --- the claim -----------------------------------------------------------------

def test_a_literal_scope_compiles_nothing():
    compiled, answer = _compiles(
        lambda: fr.scope_matches("hooks/engine/modules/freshness.py",
                                 "hooks/engine/modules/freshness.py"))
    assert answer is True
    assert compiled == 0, f"{compiled} regex compile(s) for one literal path"


def test_a_mixed_scope_compiles_only_its_globs():
    scope = ("README.md, src/app.py, hooks/engine/modules/guard.py, "
             "docs/**/*.md, scripts/bench/*.py")
    compiled, answer = _compiles(
        lambda: fr.scope_matches(scope, "scripts/bench/anything.py"))
    assert answer is True
    assert compiled == 2, f"{compiled} compile(s) for 3 literal + 2 glob entries"


# --- the semantics the branches must not change --------------------------------

def test_a_literal_names_exactly_one_path():
    assert fr.scope_matches("docs/development", "docs/development") is True
    assert fr.scope_matches("docs/development", "docs/development/IR-001.md") is False


def test_an_ascii_literal_matches_case_insensitively():
    assert fr.scope_matches("README.md", "readme.md") is True
    assert fr.scope_matches("readme.md", "README.MD") is True
    assert fr.scope_matches("README.md", "README.md.bak") is False


def test_a_non_ascii_pair_defers_to_the_regex_owner():
    """`re.IGNORECASE` folds İ/i and ı/I; `str.lower()` does not. Defer, never fork."""
    assert fr.scope_matches("docs/i.md", "docs/İ.md") is True
    assert fr._literal_matches("docs/i.md", "docs/İ.md") is None
    assert fr.scope_matches("docs/ı.md", "docs/I.md") is True


def test_globs_keep_their_meaning():
    assert fr.scope_matches("hooks/engine/*/freshness.py",
                            "hooks/engine/modules/freshness.py") is True
    assert fr.scope_matches("hooks/engine/*/freshness.py",
                            "hooks/engine/a/b/freshness.py") is False
    assert fr.scope_matches("hooks/engine/**", "hooks/engine/a/b/c.py") is True
    assert fr.scope_matches("docs/?.md", "docs/a.md") is True
    assert fr.scope_matches("docs/?.md", "docs/ab.md") is False


def test_the_leading_dot_slash_is_still_stripped_before_the_literal_compare():
    assert fr.scope_matches("src/app.py", "./src/app.py") is True


# --- the class, and the safety nets -------------------------------------------

def test_is_literal_pattern_follows_the_pattern_language():
    assert fr.is_literal_pattern("hooks/engine/modules/freshness.py") is True
    # `[` is escaped by the owner, so a bracketed filename is a literal path.
    assert fr.is_literal_pattern("a/b[1].py") is True
    assert fr.is_literal_pattern("docs/*.md") is False
    assert fr.is_literal_pattern("docs/**") is False
    assert fr.is_literal_pattern("docs/?.md") is False


def test_parity_with_the_pre_fix_rule_over_the_trees_pattern_space():
    patterns, targets = bench._population(fr, ROOT)
    assert len(patterns) > 100, f"population is {len(patterns)} pattern(s)"
    diffs = [(p, t) for p in patterns for t in targets
             if fr.scope_matches(p, t) != bench._old_rule(fr, p, t)]
    assert not diffs, f"{len(diffs)} difference(s), first {diffs[0]}"


def test_parity_with_the_gate_matcher():
    import run_experiment as gate

    scopes = ["hooks/engine/modules/freshness.py", "README.md", "docs/İ.md",
              "src/**", "docs/?.md", "a/b[1].py", "C:\\\\proj\\\\src\\\\**"]
    targets = ["hooks/engine/modules/freshness.py", "hooks/engine/modules/GUARD.py",
               "readme.md", "docs/İ.md", "docs/i.md", "src/a/b.py", "a/b[1].py",
               "a/b1.py", "proj/src/x.py"]
    for scope in scopes:
        for target in targets:
            assert fr.scope_matches(scope, target) == gate.scope_matches(scope, target), \
                f"matcher drift on scope={scope!r} target={target!r}"
