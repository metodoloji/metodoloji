"""A scope's narrowed pathspec must not be narrower than the scope (E-284).

`changed_since` asks git for the literal prefix of a Code Scope. Git matches a
literal pathspec by path components, so a prefix cut mid-name (`src/mod*.py` ->
`src/mod`) selects nothing the glob matches, and the claim read CURRENT with a
real change on disk. These tests pin the component-boundary rule, the split
against git itself, and the two properties that must survive it: exact file
scopes still narrow, glob-only scopes still ask tree-wide.

`bench_freshness_pathspec_boundary.py` carries the closed set.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402

FILES = (
    "src/modA.py",
    "src/modB.py",
    "src/module/deep.py",
    "src/other.py",
    "src/notpy.txt",
    "hooks/engine/a.py",
    "hooks/engine/mod/deep.py",
)


def _git(root: pathlib.Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(root), *args], check=True,
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return out.stdout


def _repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    for path in FILES:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# {path}\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "baseline")
    witness = _git(repo, "rev-parse", "HEAD").strip()
    for path in FILES:
        (repo / path).write_text(f"# {path} moved\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "all move")
    fr.reset_cache()
    return repo, witness


def test_a_wildcard_mid_name_cuts_back_to_a_component_boundary():
    assert fr._scope_pathspec("src/mod*.py") == ["src"]
    assert fr._scope_pathspec("src/mod?.py") == ["src"]
    assert fr._scope_pathspec("src/[ab]od.py") == ["src"]
    # A wildcard in the first segment has NO component-bounded prefix at all:
    # only the tree-wide ask is safe.
    assert fr._scope_pathspec("*/other.py") == []
    assert fr._scope_pathspec("*.py") == []


def test_the_ordinary_shapes_are_unchanged():
    assert fr._scope_pathspec("hooks/engine/**") == ["hooks/engine"]
    assert fr._scope_pathspec("src/*.py") == ["src"]
    assert fr._scope_pathspec("src/other.py") == ["src/other.py"]
    assert fr._scope_pathspec("**/*.py") == []


def test_a_mid_name_wildcard_does_not_report_current(tmp_path):
    repo, witness = _repo(tmp_path)
    verdict, detail = fr.classify(str(repo), commit=witness, scope="src/mod*.py")
    fr.reset_cache()
    assert verdict == fr.STALE, "a changed file the scope matches must not read CURRENT"
    assert detail["changed"] == ["src/modA.py", "src/modB.py"], detail["changed"]


def test_the_literal_pathspec_never_omits_a_matched_file(tmp_path):
    """The invariant, against git: every matched mover is in git's answer."""
    repo, witness = _repo(tmp_path)
    for pattern in ("src/mod*.py", "src/mod?.py", "src/*.py",
                    "hooks/engine/**", "src/other.py"):
        fr._CHANGED_CACHE.clear()
        answered = set(fr.changed_since(str(repo), witness, pattern) or [])
        matched = {path for path in FILES if fr.scope_matches(pattern, path)}
        assert matched, pattern
        assert matched <= answered, (pattern, matched - answered)
    fr.reset_cache()


def test_the_split_of_a_literal_pathspec_agrees_with_git_itself(tmp_path):
    """`_pathspec_covers` must reproduce what `git diff -- <prefix>` selects."""
    repo, witness = _repo(tmp_path)
    changed = [line for line in _git(repo, "diff", "--name-only", f"{witness}..HEAD").splitlines()
               if line.strip()]
    for prefix in ("src", "src/other.py", "hooks/engine", "src/mod", "hooks"):
        from_git = set(_git(repo, "diff", "--name-only", f"{witness}..HEAD",
                            "--", prefix).splitlines())
        ours = {path for path in changed if fr._pathspec_covers(path, (prefix,))}
        assert ours == from_git, (prefix, ours ^ from_git)
    assert fr._pathspec_covers("src/modA.py", ("src/mod",)) is False, \
        "git selects no partial component; neither may the split"
