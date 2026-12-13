"""The coverage mirror pays only for the question it is asked (E-287).

Two rules, both pinned here:

  * a record whose scope matches none of the edited paths cannot change the
    union answer, so the mirror does not read its token — an edit set with no
    gated code path answers from the git call alone;
  * the scope matcher keeps the COMPILED glob, not just the parsed string, so a
    corpus with more distinct globs than the interpreter's 512-entry pattern
    cache holds does not recompile on every comparison.

`bench_scope_coverage_work.py` carries the closed set.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
GATE_SCRIPTS = ROOT / "skills" / "research-experiment" / "scripts"
for _path in (str(ENGINE), str(GATE_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import modules.freshness as freshness  # noqa: E402
import modules.guard as guard  # noqa: E402
import modules.utils as utils  # noqa: E402
import run_experiment as gate  # noqa: E402

TEST_KEY = "scope-coverage-work-test"
CLAIM = "fixture_metric >= 0.9"

COVERED = "src/app.py"
FORGED = "lib/x.py"
UNCOVERED = "zz/loose.py"
NONCODE = "docs/development/native/sprint-status.yaml"


# --------------------------------------------------------------------- fixtures

def _record_text(did: str, scope: str, token: str) -> str:
    return (
        f"## Experiment: {did} — fixture\n"
        "- **Status:** completed\n"
        "- **Theory:** hermetic scope-coverage fixture\n"
        f'- **Hypothesis:** H-001: "{CLAIM}"\n'
        f"- **Measurement Metrics:** {CLAIM}\n"
        "- **Experiment Design:** test fixture\n"
        f"- **Code Scope:** {scope}\n"
        "- **Measurement Command:** run fixture\n"
        "- **Raw Results:** measured=1.0; n=40\n"
        "- **Uncertainty:** none (adequate)\n"
        "- **Metric:** consistent\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {token}\n'
        "- **Next Step:** Proceed to Code\n"
    )


def _write(gate_mod, path: pathlib.Path, did: str, scope: str,
           wide: str | None = None) -> None:
    tok = gate_mod.gate_token(CLAIM, 1.0, did, TEST_KEY.encode("utf-8"),
                              "run fixture", scope)
    text = _record_text(did, scope, tok)
    if wide is not None:
        text = text.replace(f"- **Code Scope:** {scope}", f"- **Code Scope:** {wide}")
    path.write_text(text, encoding="utf-8")


def _git(root: pathlib.Path, *args: str) -> None:
    env = dict(os.environ, METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _project(tmp_path: pathlib.Path, monkeypatch, *, with_forged: bool = True):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    root = tmp_path / "project"
    for sub in ("src", "lib", "docs/experiments"):
        (root / sub).mkdir(parents=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "baseline")
    exp = root / "docs" / "experiments"
    _write(gate, exp / "E-001.md", "E-001", "src/**")
    if with_forged:
        _write(gate, exp / "E-002.md", "E-002", "lib/**",
               wide="lib/**, tools/**")   # widened after signing
    return root


def _reset() -> None:
    re.purge()
    guard._VERIFY_CACHE.clear()
    guard._cached_scope.cache_clear()
    freshness.reset_cache()
    for module in (gate, freshness):
        for name in ("_compiled_glob", "compiled_glob"):
            fn = getattr(module, name, None)
            if fn is not None and hasattr(fn, "cache_clear"):
                fn.cache_clear()


def _run(root: pathlib.Path, *edited: str, monkeypatch=None):
    """Place exactly `edited` as untracked files, run the mirror, report verifies."""
    for rel in (COVERED, FORGED, UNCOVERED, NONCODE):
        target = root / rel
        if target.exists():
            target.unlink()
    for rel in edited:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# probe\n", encoding="utf-8")
    _reset()
    seen: list[str] = []
    original = gate.verify

    def spy(path, *a, **k):
        seen.append(pathlib.Path(path).stem)
        return original(path, *a, **k)

    gate.verify = spy
    try:
        misses, ran = guard._check_scope_coverage(str(root))
    finally:
        gate.verify = original
    return misses, ran, seen


# ------------------------------------------------------------ the work budget

def test_an_edit_set_with_no_gated_path_reads_no_token(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    misses, ran, seen = _run(root, NONCODE)
    assert ran is True
    assert misses == []
    assert seen == [], f"verified {seen} to answer a question about no code path"


def test_a_path_no_scope_covers_does_not_read_any_token(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    misses, ran, seen = _run(root, UNCOVERED)
    assert misses == [UNCOVERED]
    assert seen == [], f"verified {seen} for a path no record could cover"


def test_only_the_record_that_covers_is_verified(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    misses, _ran, seen = _run(root, COVERED)
    assert misses == []
    assert seen == ["E-001"], f"verified {seen}, expected only the covering record"


def test_a_forged_covering_record_is_verified_then_excluded(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    misses, _ran, seen = _run(root, FORGED)
    assert "E-002" in seen, "a record that could cover must still be verified"
    assert misses == [FORGED], "a forged approval must not cover"


def test_the_miss_set_is_the_rules_on_a_mixed_edit_set(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    misses, _ran, _seen = _run(root, COVERED, FORGED, UNCOVERED)
    assert set(misses) == {FORGED, UNCOVERED}


def test_an_unreadable_tree_still_fails_open(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    bare = tmp_path / "bare"
    bare.mkdir()
    assert guard._check_scope_coverage(str(bare)) == ([], False)


def test_the_gated_path_classifier_is_one_reader(tmp_path, monkeypatch):
    """The pre-filter and the miss loop must answer "needs a scope?" alike."""
    for path in ("src/a.py", "docs/notes.md", "docs/x/raw/run.py",
                 "uv.lock", "README.md", "hooks/engine/modules/guard.py"):
        norm = path.replace("\\", "/")
        expected = (utils.is_code_target(norm)
                    and not (norm.endswith(".md") and norm.startswith("docs/"))
                    and not utils.is_free(norm))
        assert guard._needs_scope(norm) is expected, path


# ------------------------------------------------------- the compiled matcher

def test_each_distinct_glob_compiles_once():
    _reset()
    patterns = ["src/**", "lib/*.py", "**/deep/*.py", "a?c.py", ".github/workflows/**"]
    for _ in range(25):
        for pattern in patterns:
            gate.scope_matches(pattern, "src/a/b.py")
    info = gate._compiled_glob.cache_info()
    assert info.misses == len(patterns), \
        f"{info.misses} compiles for {len(patterns)} distinct globs"
    assert info.hits >= 25 * len(patterns) - len(patterns)


def test_the_compiled_answer_equals_the_recompiled_answer():
    """The memo must not change a verdict — the property that licenses it."""
    targets = ["src/a.py", "src/deep/b.py", "docs/x.md", "abc.py", "axc.py",
               "axc.py/", ".github/workflows/ci.yml", "other/c.py"]
    patterns = ["src/**", "src/*.py", "docs/*.md", "**/*.py", "a?c.py",
                ".github/workflows/**", "*", "*.py"]
    for pattern in patterns:
        gate._compiled_glob.cache_clear()
        first = [gate.scope_matches(pattern, t) for t in targets]
        warm = [gate.scope_matches(pattern, t) for t in targets]
        reference = [bool(re.fullmatch(gate.glob_to_regex(pattern), t, re.IGNORECASE))
                     for t in targets]
        assert first == warm == reference, pattern


def test_the_engine_matcher_agrees_with_the_gates():
    table = ["src/**", "lib/*.py", "docs/*.md", "**/*.py", "a?c.py",
             ".github/workflows/**", "hooks/engine/modules/*.py", "zz/**", "*"]
    targets = ["src/a.py", "src/deep/b.py", "docs/x.md", "abc.py", "axc.py",
               ".github/workflows/ci.yml", "hooks/engine/modules/guard.py",
               "other/c.py", ".gitignore"]
    for pattern in table:
        for target in targets:
            assert gate.scope_matches(pattern, target) == \
                freshness.scope_matches(pattern, target), (pattern, target)


def test_reset_cache_clears_the_compiled_memo():
    gate.scope_matches("src/**", "src/a.py")
    assert gate._compiled_glob.cache_info().misses >= 1
    freshness.reset_cache()
    assert freshness.compiled_glob.cache_info().misses == 0, \
        "a test that counts compiles must start where it counts parses"
