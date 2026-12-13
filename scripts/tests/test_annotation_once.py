"""One record's freshness verdict is derived once per read operation (E-289).

The commit/deploy row warms a batch with `annotate_many` (E-281) and then reads
each verdict again through `_record_freshness` → `annotate`. Before this, the
second pass re-derived what the warming pass had already computed — 522
derivations for 261 records on this tree. These tests pin the memo and the three
boundaries that make it honest:

  * it lives inside a batch only — outside one the tree may have moved;
  * it answers the canonical question only — `stored=` and `now=` callers ask a
    different one and are always derived;
  * it never changes an answer (`bench_annotation_once.py` carries the closed set
    and the control).
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as freshness  # noqa: E402


class _Counter:
    """Count `classify` — the derivation — for a block."""

    def __init__(self):
        self.original = freshness.classify
        self.n = 0

    def __enter__(self):
        original = self.original

        def wrapped(*a, **k):
            self.n += 1
            return original(*a, **k)

        freshness.classify = wrapped
        return self

    def __exit__(self, *exc):
        freshness.classify = self.original
        return False


def _project(tmp_path: pathlib.Path) -> str:
    root = tmp_path / "project"
    exp = root / "docs" / "experiments"
    exp.mkdir(parents=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    for did in ("E-001", "E-002"):
        (exp / f"{did}.md").write_text(
            f"## Experiment: {did} — fixture\n"
            "- **Code Scope:** src/**\n"
            "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n",
            encoding="utf-8")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x.invalid")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "records"]):
        subprocess.run(["git", "-C", str(root), *args], check=True,
                       capture_output=True, stdin=subprocess.DEVNULL, env=env)
    freshness.reset_cache()
    return str(root)


def test_one_derivation_per_distinct_key_in_a_read_operation(tmp_path):
    root = _project(tmp_path)
    with freshness.batch(expect=2), _Counter() as c:
        freshness.annotate_many(root, ["E-001", "E-002"])
        freshness.annotate(root, "E-001")
        freshness.annotate(root, "E-002")
    assert c.n == 2, f"{c.n} derivations for 2 distinct keys"


def test_the_memoised_answer_equals_the_fresh_one(tmp_path):
    root = _project(tmp_path)
    fresh = freshness.annotate(root, "E-001")
    with freshness.batch(expect=2):
        freshness.annotate(root, "E-001")
        again = freshness.annotate(root, "E-001")
    for field in ("verdict", "reason", "changed_count", "anchor", "commit",
                  "superseded_by", "run_key"):
        assert again.get(field) == fresh.get(field), field


def test_a_supplied_witness_is_never_answered_from_the_memo(tmp_path):
    root = _project(tmp_path)
    with freshness.batch(expect=2), _Counter() as c:
        freshness.annotate(root, "E-001")
        freshness.annotate(root, "E-001",
                           stored={"commit": "0" * 40, "tree": "none"})
    assert c.n == 2


def test_a_fixed_clock_is_never_answered_from_the_memo(tmp_path):
    root = _project(tmp_path)
    with freshness.batch(expect=2), _Counter() as c:
        freshness.annotate(root, "E-001")
        freshness.annotate(root, "E-001", now=0.0)
    assert c.n == 2


def test_outside_a_batch_every_call_derives(tmp_path):
    root = _project(tmp_path)
    with _Counter() as c:
        freshness.annotate(root, "E-001")
        freshness.annotate(root, "E-001")
    assert c.n == 2, "the tree may have moved between calls outside a batch"


def test_the_memo_does_not_outlive_its_read_operation(tmp_path):
    root = _project(tmp_path)
    with freshness.batch(expect=2):
        freshness.annotate(root, "E-001")
    with freshness.batch(expect=2), _Counter() as c:
        freshness.annotate(root, "E-001")
    assert c.n == 1, "the next operation re-derived from its own snapshot"


def test_reset_cache_drops_the_memo(tmp_path):
    root = _project(tmp_path)
    with freshness.batch(expect=2):
        freshness.annotate(root, "E-001")
        freshness.reset_cache()
        with _Counter() as c:
            freshness.annotate(root, "E-001")
    assert c.n == 1
