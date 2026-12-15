"""E-296: an UNCOMMITTED move names the path a claim covers.

E-294 closed this blind spot for committed diffs (`--no-renames`). The dirty
work tree had no fallback: `dirty_files` split the porcelain line on `" -> "` and
kept the destination, so a staged `git mv src/old.py src/new.py` left a claim
scoping `src/old.py` reading CURRENT with the reason "work tree moved, but
outside the claim's scope". These tests hold the `-z` parser that replaced it:
both sides of a move are reported, and a path is never split at its own arrow.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402


def _git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=120)
    assert done.returncode == 0, done.stderr


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _record(repo, record_id, scope):
    path = repo / "docs" / "experiments" / f"{record_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {record_id} — fixture\n\n"
        f"- **Status:** completed\n- **Code Scope:** {scope}\n", encoding="utf-8")


@pytest.fixture()
def repo(tmp_path):
    """Witness one commit behind HEAD, then an uncommitted `git mv`."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "old.py").write_text("a\nb\nc\n", encoding="utf-8")
    (root / "src" / "keep.py").write_text("k\n", encoding="utf-8")
    _record(root, "E-900", "src/old.py")
    _record(root, "E-901", "src/new.py")
    _commit(root, "one")
    (root / "src" / "keep.py").write_text("k2\n", encoding="utf-8")
    _commit(root, "two")
    _git(root, "mv", "src/old.py", "src/new.py")
    return root


def test_a_staged_move_names_both_sides(repo):
    dirty = fr.dirty_files(str(repo)) or []
    assert "src/old.py" in dirty, dirty
    assert "src/new.py" in dirty, dirty


def test_a_claim_on_the_old_path_reads_stale(repo):
    fr.reset_cache()
    answer = fr.annotate(str(repo), "E-900")
    assert answer["verdict"] == fr.STALE, answer
    assert answer["changed"] == ["src/old.py"], answer


def test_a_name_containing_the_arrow_is_one_path(repo):
    name = "notes -> final.md"
    (repo / "src" / name).write_text("n\n", encoding="utf-8")
    dirty = fr.dirty_files(str(repo)) or []
    assert f"src/{name}" in dirty, dirty
    assert "final.md" not in dirty, dirty


def test_a_quoted_path_arrives_unquoted(repo):
    """`-z` carries no quoting, so a non-ASCII name is the name on disk."""
    name = "türkçe.py"
    (repo / "src" / name).write_text("x = 1\n", encoding="utf-8")
    dirty = fr.dirty_files(str(repo)) or []
    assert f"src/{name}" in dirty, dirty


def test_a_plain_modification_appears_once(repo):
    (repo / "src" / "keep.py").write_text("k3\n", encoding="utf-8")
    dirty = fr.dirty_files(str(repo)) or []
    assert dirty.count("src/keep.py") == 1, dirty


def test_an_untracked_file_appears_as_itself(repo):
    (repo / "src" / "fresh.txt").write_text("new\n", encoding="utf-8")
    dirty = fr.dirty_files(str(repo)) or []
    assert "src/fresh.txt" in dirty, dirty


def test_a_stored_digest_sees_the_old_side_of_an_uncommitted_move(repo):
    """The baton shape: same commit, digest says the tree moved."""
    head = fr.head(str(repo))
    verdict, detail = fr.classify(str(repo), commit=head, scope="src/old.py",
                                  tree="0000deadbeef", run_key="E-900")
    assert verdict == fr.STALE, detail
    assert detail["changed"] == ["src/old.py"], detail


def test_warm_and_cold_agree_on_an_uncommitted_move(repo):
    fr.reset_cache()
    with fr.batch(expect=4):
        warm = fr.annotate_many(str(repo), ["E-900", "E-901"])
    fr.reset_cache()
    for key in ("E-900", "E-901"):
        cold = fr.annotate(str(repo), key)
        assert warm[key]["verdict"] == cold["verdict"] == fr.STALE, (key, warm[key], cold)
        assert sorted(warm[key]["changed"]) == sorted(cold["changed"]), key
