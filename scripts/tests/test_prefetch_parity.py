"""E-293: the warm freshness answer equals the answer asked cold.

`prefetch_changes` splits one commit-wide diff into per-record answers. These
tests hold the contract that split must not break: a claim's verdict may not
depend on whether a prefetch happened before it, and one record's spelling may
not decide another record's answer.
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
    body = f"## Experiment: {record_id} — fixture\n\n- **Status:** completed\n"
    if scope is not None:
        body += f"- **Code Scope:** {scope}\n"
    path = repo / "docs" / "experiments" / f"{record_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.fixture()
def repo(tmp_path):
    """E-901 `./src/a.py`, E-902 `/src/a.py`, E-903 `src/b.py`, one witness commit."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("y = 1\n", encoding="utf-8")
    _record(root, "E-901", "./src/a.py")
    _record(root, "E-902", "/src/a.py")
    _record(root, "E-903", "src/b.py")
    _commit(root, "one")
    (root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    (root / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
    _commit(root, "two")
    return root


def _answers(root, keys):
    fr.reset_cache()
    with fr.batch(expect=len(keys) * 2):
        warm = fr.annotate_many(str(root), list(keys))
    fr.reset_cache()
    cold = {key: fr.annotate(str(root), key) for key in keys}
    return warm, cold


def test_a_dot_slash_entry_is_matched_not_just_forward_slashed():
    """`./src/a.py` used to reach git as `./src/a.py`; git answers `src/a.py`."""
    assert fr._scope_pathspec("./src/a.py") == ["src/a.py"]
    assert fr.scope_matches("./src/a.py", "src/a.py") is True


def test_an_entry_git_would_refuse_never_joins_the_question():
    assert fr._scope_pathspec("/src/a.py") == []
    assert fr._scope_pathspec("../src/a.py") == []


def test_warm_and_cold_agree_on_a_dot_slash_scope(repo):
    warm, cold = _answers(repo, ["E-901"])
    assert cold["E-901"]["verdict"] == fr.STALE
    assert warm["E-901"] == cold["E-901"]


def test_one_records_spelling_cannot_silence_its_neighbours(repo):
    keys = ["E-901", "E-902", "E-903"]
    warm, cold = _answers(repo, keys)
    assert cold["E-903"]["verdict"] == fr.STALE
    assert warm["E-903"]["changed"] == cold["E-903"]["changed"]
    assert cold["E-902"]["verdict"] == fr.CURRENT
    assert warm["E-902"] == cold["E-902"]


def test_the_live_corpus_answers_the_same_warm_and_cold():
    keys = sorted(p.stem for p in (PLUGIN / "docs" / "experiments").glob("E-*.md"))
    assert keys, "the corpus must contribute claims"
    warm, cold = _answers(PLUGIN, keys)
    for key in keys:
        assert warm[key]["verdict"] == cold[key]["verdict"], key
        assert sorted(warm[key]["changed"] or []) == sorted(cold[key]["changed"] or []), key
