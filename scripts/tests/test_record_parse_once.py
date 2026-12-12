"""One read operation parses each record once (E-282).

`freshness.read_fields` is the module's only record parser and its busiest: one
`annotate` asks it five times for the same file, the commit row a sixth. On
2026-12-12 the report parsed 275 record files 2,137 times inside a hook with a
10s envelope. The cache is batch-scoped like every other read in the module, and
its key carries size+mtime so a rewrite inside one operation is still seen.

These tests pin the contract; `bench_record_parse_once.py` carries the closed set.
"""

from __future__ import annotations

import pathlib
import sys

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402


def _record(path: pathlib.Path, decision: str = "APPROVED — H: m=1") -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {path.stem} — fixture\n"
        f"- **Status:** completed\n"
        f"- **Decision:** {decision}\n"
        f"- **Code Scope:** src/a.py\n", encoding="utf-8")
    return path


def test_many_reads_parse_once_inside_a_batch(tmp_path):
    path = _record(tmp_path / "docs" / "experiments" / "E-900.md")
    with fr.batch(expect=1):
        for _ in range(5):
            assert fr.read_fields(path)["Decision"].startswith("APPROVED")
        assert len(fr._FIELDS_CACHE) == 1, "the same record was parsed more than once"


def test_the_cache_carries_no_answer_past_its_batch(tmp_path):
    path = _record(tmp_path / "docs" / "experiments" / "E-900.md")
    with fr.batch(expect=1):
        fr.read_fields(path)
        assert fr._FIELDS_CACHE
    assert fr._FIELDS_CACHE == {}


def test_a_rewrite_inside_the_batch_is_seen_when_the_fs_reports_it(tmp_path):
    """The key carries size/timestamps; a coarse-timestamp fs cannot tell.

    The rewrite deliberately changes the file's SIZE, so the probe does not
    depend on timestamp granularity (overlayfs in this container reports
    seconds, where a same-size rewrite in the same tick is invisible — the same
    limit the record walk has, and why writers never batch).
    """
    path = _record(tmp_path / "docs" / "experiments" / "E-900.md")
    with fr.batch(expect=1):
        assert "APPROVED" in fr.read_fields(path)["Decision"]
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "**Decision:** APPROVED — H: m=1",
                "**Decision:** REJECTED — H: m=0, and here is a longer reason"),
            encoding="utf-8")
        assert "REJECTED" in fr.read_fields(path)["Decision"]


def test_outside_a_batch_every_read_is_fresh(tmp_path):
    path = _record(tmp_path / "docs" / "experiments" / "E-900.md")
    assert "APPROVED" in fr.read_fields(path)["Decision"]
    _record(path, decision="REJECTED — H: m=0")
    assert "REJECTED" in fr.read_fields(path)["Decision"]
    assert fr._FIELDS_CACHE == {}


def test_an_unreadable_record_answers_empty_and_is_not_cached(tmp_path):
    missing = tmp_path / "docs" / "experiments" / "E-999.md"
    with fr.batch(expect=1):
        assert fr.read_fields(missing) == {}
    assert fr._FIELDS_CACHE == {}, "a missing file must not be memoised as empty"


def test_the_scope_and_the_supersede_marker_share_one_parse(tmp_path):
    path = _record(tmp_path / "docs" / "experiments" / "E-900.md")
    with fr.batch(expect=1):
        scope = fr.read_fields(path).get("Code Scope")
        assert scope == "src/a.py"
        assert fr._FIELDS_CACHE, "the batch must hold the parse"
        first = dict(fr._FIELDS_CACHE)
        fr.read_fields(path)
        assert fr._FIELDS_CACHE == first, "a second reader re-parsed the record"


def test_the_batch_hint_sizes_the_parse_cache_too():
    """A 500-record row must not evict parses on the way to reading them."""
    assert fr._BATCH["cap"] == fr._CACHE_MAX
    with fr.batch(expect=500):
        assert fr._BATCH["cap"] == 500
    assert fr._BATCH["cap"] == fr._CACHE_MAX
