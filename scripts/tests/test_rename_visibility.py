"""E-294: a move names the path a claim covers, on both sides of the question.

git's rename detection reports a moved file only under its destination, so a
claim scoping the old path heard nothing about the commit that moved it. These
tests hold the rule that replaced it: the freshness diff runs `--no-renames`, so
a move is a deletion plus an addition and both asks (pathspec and whole-tree)
name the old path.
"""

from __future__ import annotations

import pathlib
import shutil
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
    body = f"## Experiment: {record_id} — fixture\n\n- **Status:** completed\n"
    if scope is not None:
        body += f"- **Code Scope:** {scope}\n"
    path = repo / "docs" / "experiments" / f"{record_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.fixture()
def repo(tmp_path):
    """E-900 scopes the moved path; E-901 has no scope and shares its witness."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "old.py").write_text("a\nb\nc\n", encoding="utf-8")
    (root / "src" / "copy_src.py").write_text("copy me\n", encoding="utf-8")
    _record(root, "E-900", "src/old.py")
    _record(root, "E-901", None)
    _record(root, "E-902", "src/copy_src.py")
    _commit(root, "one")
    _git(root, "mv", "src/old.py", "src/new.py")
    shutil.copyfile(root / "src" / "copy_src.py", root / "src" / "copy_dst.py")
    _commit(root, "two")
    return root


def test_a_scope_on_the_old_path_reads_stale_after_a_move(repo):
    fr.reset_cache()
    answer = fr.annotate(str(repo), "E-900")
    assert answer["verdict"] == fr.STALE
    assert "src/old.py" in answer["changed"]


def test_the_whole_tree_names_both_sides_of_a_move(repo):
    commit = fr.derived_witness(str(repo), "E-900")["commit"]
    changed = fr.changed_since(str(repo), commit) or []
    assert "src/old.py" in changed
    assert "src/new.py" in changed


def test_the_pathspec_ask_and_the_whole_tree_ask_agree(repo):
    commit = fr.derived_witness(str(repo), "E-900")["commit"]
    whole = set(fr.changed_since(str(repo), commit) or [])
    scoped = set(fr.changed_since(str(repo), commit, "src/old.py") or [])
    assert scoped == {p for p in whole if fr.scope_matches("src/old.py", p)}
    assert scoped == {"src/old.py"}


def test_a_scopeless_neighbour_cannot_hide_a_move(repo):
    fr.reset_cache()
    with fr.batch(expect=8):
        warm = fr.annotate_many(str(repo), ["E-900", "E-901"])
    fr.reset_cache()
    cold = {key: fr.annotate(str(repo), key) for key in ("E-900", "E-901")}
    for key in cold:
        assert warm[key]["verdict"] == cold[key]["verdict"], key
        assert sorted(warm[key]["changed"] or []) == sorted(cold[key]["changed"] or []), key


def test_a_copy_does_not_stale_its_source(repo):
    fr.reset_cache()
    answer = fr.annotate(str(repo), "E-902")
    assert answer["verdict"] == fr.CURRENT
    assert answer["changed"] == []


def test_the_live_corpus_answers_the_same_warm_and_cold():
    keys = sorted(p.stem for p in (PLUGIN / "docs" / "experiments").glob("E-*.md"))
    assert keys, "the corpus must contribute claims"
    fr.reset_cache()
    with fr.batch(expect=len(keys) * 2):
        warm = fr.annotate_many(str(PLUGIN), keys)
    fr.reset_cache()
    for key in keys:
        cold = fr.annotate(str(PLUGIN), key)
        assert warm[key]["verdict"] == cold["verdict"], key
        assert sorted(warm[key]["changed"] or []) == sorted(cold["changed"] or []), key
