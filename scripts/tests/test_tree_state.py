"""E-298: a witness digest names the code, not just the file names.

A record's Witness line carries a digest of the dirty work tree it was measured
on, and `classify` compares it with the tree now. Hashing only the porcelain path
set made two false CURRENTs unavoidable: a second edit to an already-dirty file
left the digest identical, and discarding the edits restored a clean tree at the
same commit — both read "code state unchanged since the witness".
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


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("v1\n", encoding="utf-8")
    (root / "src" / "keep.py").write_text("k\n", encoding="utf-8")
    record = root / "docs" / "experiments" / "E-900.md"
    record.parent.mkdir(parents=True)
    record.write_text("## Experiment: E-900 — fixture\n\n"
                      "- **Status:** completed\n- **Code Scope:** src/**\n",
                      encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", "one")
    return root


def _answers(repo, tree, scope="src/**"):
    fr.reset_cache()
    head = fr.head(str(repo))
    return fr.classify(str(repo), commit=head, scope=scope, tree=tree)


def test_the_digest_changes_when_an_already_dirty_file_changes(repo):
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    first = fr.tree_digest(str(repo))
    (repo / "src" / "a.py").write_text("v3\n", encoding="utf-8")
    fr.reset_cache()
    assert fr.tree_digest(str(repo)) != first


def test_a_second_edit_to_a_dirty_file_reads_stale(repo):
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    witness = fr.witness_of(str(repo), scope="src/**")
    (repo / "src" / "a.py").write_text("v3\n", encoding="utf-8")
    verdict, detail = _answers(repo, witness["tree"])
    assert verdict == fr.STALE, detail
    assert detail["changed"] == ["src/a.py"], detail


def test_a_change_to_an_untracked_files_content_reads_stale(repo):
    (repo / "src" / "new.py").write_text("x\n", encoding="utf-8")
    witness = fr.witness_of(str(repo), scope="src/**")
    (repo / "src" / "new.py").write_text("y\n", encoding="utf-8")
    verdict, detail = _answers(repo, witness["tree"])
    assert verdict == fr.STALE, detail
    assert detail["changed"] == ["src/new.py"], detail


def test_discarding_the_measured_edits_is_not_current(repo):
    """The measured state is gone; nothing in scope is dirty now."""
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    witness = fr.witness_of(str(repo), scope="src/**")
    (repo / "src" / "a.py").write_text("v1\n", encoding="utf-8")
    verdict, detail = _answers(repo, witness["tree"])
    assert verdict == fr.STALE, detail
    assert detail["changed"] == [], detail
    assert "gone" in detail["reason"], detail


def test_an_untouched_dirty_tree_still_reads_current(repo):
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    witness = fr.witness_of(str(repo), scope="src/**")
    assert _answers(repo, witness["tree"])[0] == fr.CURRENT


def test_a_clean_tree_measured_clean_reads_current(repo):
    witness = fr.witness_of(str(repo), scope="src/**")
    assert _answers(repo, witness["tree"])[0] == fr.CURRENT


def test_a_free_zone_edit_is_not_part_of_the_measured_state(repo):
    before = fr.witness_of(str(repo), scope="src/**")
    (repo / "scratch").mkdir()
    (repo / "scratch" / "notes.txt").write_text("prototype\n", encoding="utf-8")
    fr.reset_cache()
    after = fr.witness_of(str(repo), scope="src/**")
    assert after["tree"] == before["tree"]
    assert _answers(repo, before["tree"])[0] == fr.CURRENT


def test_a_dirty_path_outside_the_scope_does_not_move_the_digest(repo):
    """A claim's digest is about the code it authorizes, not the whole tree."""
    before = fr.witness_of(str(repo), scope="lib/**")
    (repo / "src" / "aged.py").write_text("outside\n", encoding="utf-8")
    fr.reset_cache()
    after = fr.witness_of(str(repo), scope="lib/**")
    assert after["tree"] == before["tree"], (before, after)


def test_a_pre_repair_path_set_digest_is_not_compared_as_content(repo):
    """An old record's bare digest cannot speak about content, so it is not
    compared against a content digest — the clean tree still reads CURRENT."""
    assert _answers(repo, "4cb4854bf9d4ea6b")[0] == fr.CURRENT


def test_the_digest_carries_its_scheme(repo):
    digest = fr.tree_digest(str(repo))
    assert digest.startswith(fr.TREE_DIGEST_SCHEME + ":"), digest


def test_a_huge_dirty_tree_is_recorded_path_only(repo, monkeypatch):
    """Past the content bound the digest says so, instead of pretending."""
    monkeypatch.setattr(fr, "MAX_DIGEST_CONTENT_FILES", 1)
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("b\n", encoding="utf-8")
    fr.reset_cache()
    assert fr.tree_digest(str(repo)).startswith(fr.PATH_ONLY_SCHEME + ":")


def test_a_batch_answers_the_same_as_a_cold_read(repo):
    (repo / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    witness = fr.witness_of(str(repo), scope="src/**")
    (repo / "src" / "a.py").write_text("v3\n", encoding="utf-8")
    cold = _answers(repo, witness["tree"])
    fr.reset_cache()
    head = fr.head(str(repo))
    with fr.batch(expect=4):
        warm = fr.classify(str(repo), commit=head, scope="src/**", tree=witness["tree"])
    assert warm[0] == cold[0] == fr.STALE, (warm, cold)
    assert warm[1]["changed"] == cold[1]["changed"], (warm, cold)
