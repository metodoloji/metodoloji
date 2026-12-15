"""One freshness diff per witness commit, split back exactly (E-283).

The row's asks are `(witness commit, Code Scope)` and a single commit dates many
records, so a diff per record asks the same tree comparison many times. Grouping
by commit is only safe if the split back to records is exact, which is what these
tests pin: one process per commit, the same paths per record, a tree diff (a
revert is not a move) and a failed ask that stays None rather than `[]`.

`bench_freshness_commit_grouping.py` carries the closed set.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)


def _repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, str]:
    """Two records on ONE commit, then an in-scope and an out-of-scope move."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("# b\n", encoding="utf-8")
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "E-900.md").write_text(
        "- **Code Scope:** src/a.py\n", encoding="utf-8")
    (repo / "docs" / "experiments" / "E-901.md").write_text(
        "- **Code Scope:** src/b.py\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "baseline")
    witness = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                             check=True, capture_output=True, text=True,
                             stdin=subprocess.DEVNULL).stdout.strip()
    (repo / "src" / "a.py").write_text("# a moved\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a moves")
    fr.reset_cache()
    return repo, witness


def test_the_pathspec_matcher_uses_gits_component_boundary():
    assert fr._pathspec_covers("docs/x/a.md", ("docs/x",))
    assert fr._pathspec_covers("docs/x/a.md", ("docs/x/a.md",))
    assert not fr._pathspec_covers("docs/xy.md", ("docs/x",)), \
        "a literal pathspec does not match a partial path component"
    assert not fr._pathspec_covers("src/mod-001.py", ("src/mod",)), \
        "git treated the mid-component prefix as no match at all"
    assert fr._pathspec_covers("anything/at/all.py", ()), \
        "an empty pathspec is the whole tree"


def test_prefetch_asks_one_diff_per_commit_and_splits_exactly(tmp_path):
    repo, witness = _repo(tmp_path)
    calls: list[tuple] = []
    original = fr._git

    def spy(root, *args):
        if args and args[0] == "diff":
            calls.append(args)
        return original(root, *args)

    fr._git = spy
    try:
        with fr.batch(expect=2):
            fr.prefetch_changes(str(repo), [(witness, "src/a.py"), (witness, "src/b.py")])
            grouped = {key: fr.changed_since(str(repo), witness, scope)
                       for key, scope in (("a", "src/a.py"), ("b", "src/b.py"))}
            grouped_calls = list(calls)
            fr._CHANGED_CACHE.clear()
            ungrouped = {key: fr.changed_since(str(repo), witness, scope)
                         for key, scope in (("a", "src/a.py"), ("b", "src/b.py"))}
    finally:
        fr._git = original
        fr.reset_cache()
    assert len(grouped_calls) == 1, \
        f"two records on one commit asked {len(grouped_calls)} diff(s)"
    assert f"{witness}..HEAD" in grouped_calls[0]
    assert "--no-renames" in grouped_calls[0], \
        "rename detection hides the old side of a move from a scope that names it"
    assert sorted(grouped["a"] or []) == sorted(ungrouped["a"] or []) == ["src/a.py"]
    assert sorted(grouped["b"] or []) == sorted(ungrouped["b"] or []) == []


def test_an_empty_scope_in_the_group_widens_the_diff_but_not_the_split(tmp_path):
    repo, witness = _repo(tmp_path)
    with fr.batch(expect=2):
        fr.prefetch_changes(str(repo), [(witness, "src/a.py"), (witness, "")])
        scoped = fr.changed_since(str(repo), witness, "src/a.py")
        whole = fr.changed_since(str(repo), witness, "")
    fr.reset_cache()
    assert scoped == ["src/a.py"], "the whole-tree ask leaked into the scoped answer"
    assert whole == ["src/a.py"]


def test_a_reverted_file_is_not_reported(tmp_path):
    repo, witness = _repo(tmp_path)
    original = "# a\n"                  # the witness commit's content
    (repo / "src" / "a.py").write_text("# reverted\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a changes again")
    (repo / "src" / "a.py").write_text(original, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a back")
    with fr.batch(expect=1):
        fr.prefetch_changes(str(repo), [(witness, "src/a.py")])
        answer = fr.changed_since(str(repo), witness, "src/a.py")
    fr.reset_cache()
    assert answer == [], "a tree diff must not report a file restored to its witness state"


def test_a_failed_commit_stores_none_not_an_empty_diff(tmp_path):
    repo, _ = _repo(tmp_path)
    ghost = "deadbeef" * 5
    with fr.batch(expect=1):
        fr.prefetch_changes(str(repo), [(ghost, "src/a.py")])
        answer = fr.changed_since(str(repo), ghost, "src/a.py")
    fr.reset_cache()
    assert answer is None, "an unreadable witness must stay UNKNOWN, never 'nothing moved'"


def test_the_prefetch_leaves_nothing_after_the_batch(tmp_path):
    repo, witness = _repo(tmp_path)
    with fr.batch(expect=1):
        fr.prefetch_changes(str(repo), [(witness, "src/a.py")])
        assert fr._CHANGED_CACHE
    assert fr._CHANGED_CACHE == {}
