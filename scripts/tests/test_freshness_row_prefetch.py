"""The commit row's freshness asks run in parallel and only once each (E-281).

`_freshness_chain_row` visits every APPROVED record and asks git one question per
record — the net diff between its witness commit and HEAD. Each question is a git
process, and ~12ms of one is start-up: 252 diffs were 3.55s of a 4.4s row, against
a 10s PreToolUse envelope. The batch cache was also capped at 64 against a
500-record visit, so answers were evicted on the way to being read.

These tests pin the contract: one reader (`annotate`, unchanged) whose batch is
warmed concurrently by `annotate_many`, a cache sized by the operation, and a
producer that runs outside the lock so the parallel asks can actually overlap.
The bench `bench_freshness_row_prefetch.py` carries the full closed set.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import threading

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402


def test_batch_expect_raises_the_cap_only_for_its_scope():
    """The visit says how many answers it needs; the default returns after."""
    assert fr._BATCH["cap"] == fr._CACHE_MAX
    with fr.batch(expect=200):
        assert fr._BATCH["cap"] == 200
        with fr.batch():                    # nested: never lowers the cap
            assert fr._BATCH["cap"] == 200
    assert fr._BATCH["cap"] == fr._CACHE_MAX


def test_a_visit_sized_cache_evicts_nothing():
    """64 entries against a 200-answer visit re-asked questions it had answered."""
    cache: dict = {}
    with fr.batch(expect=200):
        for index in range(200):
            fr._cached(cache, ("key", index), lambda i=index: i)
    assert len(cache) == 200
    cache = {}
    with fr.batch():
        for index in range(200):
            fr._cached(cache, ("key", index), lambda i=index: i)
    assert len(cache) == fr._CACHE_MAX


def test_the_producer_runs_outside_the_cache_lock():
    """A lock held across a git call would serialize the parallel asks."""
    inside = threading.Event()
    release = threading.Event()

    def slow():
        inside.set()
        release.wait(5)
        return 1

    result: list = []

    def call():
        result.append(fr._cached({}, ("slow",), slow))

    with fr.batch():
        first = threading.Thread(target=call)
        first.start()
        assert inside.wait(5), "the producer never started"
        second = threading.Thread(target=call)
        second.start()
        # If `_cached` held the lock across the producer, the second thread
        # could not even reach its producer, and this wait would time out.
        release.set()
        first.join(5)
        second.join(5)
    assert result == [1, 1]


def test_annotate_many_is_the_single_reader_outside_a_batch(tmp_path):
    """No batch, no pool: the answers are exactly `annotate`'s."""
    repo = tmp_path / "repo"
    repo.mkdir()
    before = threading.active_count()
    keys = ["E-001", "E-002"]
    in_loop = {key: fr.annotate(str(repo), key) for key in keys}
    many = fr.annotate_many(str(repo), keys)
    assert threading.active_count() == before
    assert {k: v["verdict"] for k, v in many.items()} == \
           {k: v["verdict"] for k, v in in_loop.items()}


def test_the_search_derives_the_ask_from_the_owner_not_the_caller():
    """A caller that re-derives (commit, scope) is a second reader of E-160."""
    source = (ENGINE / "modules" / "guard.py").read_text(encoding="utf-8")
    row = source.split("def _freshness_chain_row", 1)[-1].split("\ndef ", 1)[0]
    assert "annotate_many(" in row
    for recollection in ("derived_witness(", "record_scope(", "_scope_pathspec("):
        assert recollection not in row, recollection


def _commit(root, message):
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid",
                    "-c", "user.name=t", "commit", "-q", "-m", message],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)


def test_annotate_many_deduplicates_its_keys(tmp_path):
    """The row may name a record twice; one git answer serves both."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "E-900.md").write_text(
        "## Experiment: E-900 — fixture\n- **Code Scope:** src/**\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)
    _commit(repo, "baseline")
    (repo / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(repo, "moved")
    fr.reset_cache()

    calls: list = []
    original = fr.changed_since

    def spy(root, commit, scope=""):
        calls.append((commit, scope))
        return original(root, commit, scope)

    fr.changed_since = spy
    try:
        with fr.batch(expect=2):
            answers = fr.annotate_many(str(repo), ["E-900", "E-900"])
    finally:
        fr.changed_since = original
        fr.reset_cache()
    assert list(answers) == ["E-900"]
    assert len(calls) == 1, calls
    assert answers["E-900"]["verdict"] == fr.STALE
