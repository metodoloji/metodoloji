"""E-305: a record directory is listed once per frozen read operation.

The chain validator lists `docs/quality/QR-*.md`, `docs/development/SP-*.md`
and `docs/development/IR-*.md` for every story it checks: on this tree one
commit-gate story check ran 48 `Path.glob` calls over three directory/pattern
pairs (2026-12-16). `_record_glob` caches the listing inside
`freshness.batch()` keyed by directory and pattern, and hands every caller its
own list; outside a batch every ask lists the directory again.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402
import modules.story_quality as sq  # noqa: E402


def _fixture(tmp_path):
    qr = tmp_path / "docs" / "quality"
    qr.mkdir(parents=True)
    for name in ("QR-001.md", "QR-002.md", "QR-003.md"):
        (qr / name).write_text(f"# {name}\n", encoding="utf-8")
    (qr / "QR-009.md").mkdir()
    (qr / "notes.md").write_text("not a QR\n", encoding="utf-8")
    other = tmp_path / "docs" / "other"
    other.mkdir(parents=True)
    (other / "QR-001.md").write_text("# another directory\n", encoding="utf-8")
    return qr, other


def _count_globs(monkeypatch, fn):
    original = pathlib.Path.glob
    calls = {"n": 0}

    def counting(path, pattern, *args, **kwargs):
        calls["n"] += 1
        return original(path, pattern, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "glob", counting)
    try:
        answer = fn()
    finally:
        monkeypatch.setattr(pathlib.Path, "glob", original)
    return answer, calls["n"]


def test_repeated_asks_inside_a_batch_return_the_same_paths(tmp_path):
    qr, _ = _fixture(tmp_path)
    oracle = list(qr.glob("QR-*.md"))
    fr.reset_cache()
    with fr.batch():
        first = sq._record_glob(qr, "QR-*.md")
        second = sq._record_glob(qr, "QR-*.md")
    assert first == second == oracle


def test_each_caller_gets_its_own_list_copy(tmp_path):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        first = sq._record_glob(qr, "QR-*.md")
        first.append(pathlib.Path("sentinel"))
        second = sq._record_glob(qr, "QR-*.md")
    assert pathlib.Path("sentinel") not in second


def test_four_asks_in_one_batch_glob_once(tmp_path, monkeypatch):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        answers, calls = _count_globs(
            monkeypatch,
            lambda: [sq._record_glob(qr, "QR-*.md") for _ in range(4)])
    assert len({tuple(a) for a in answers}) == 1
    assert calls == 1, calls


def test_outside_a_batch_every_ask_globs(tmp_path, monkeypatch):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    answers, calls = _count_globs(
        monkeypatch,
        lambda: [sq._record_glob(qr, "QR-*.md") for _ in range(4)])
    assert len({tuple(a) for a in answers}) == 1
    assert calls == 4, calls


def test_a_new_file_written_after_the_batch_is_seen(tmp_path):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        before = sq._record_glob(qr, "QR-*.md")
    new_file = qr / "QR-004.md"
    new_file.write_text("# QR-004\n", encoding="utf-8")
    with fr.batch():
        after = sq._record_glob(qr, "QR-*.md")
    assert new_file not in before
    assert new_file in after


def test_an_edit_outside_a_batch_is_seen_at_once(tmp_path):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    assert (qr / "QR-004.md") not in sq._record_glob(qr, "QR-*.md")
    (qr / "QR-004.md").write_text("# QR-004\n", encoding="utf-8")
    assert (qr / "QR-004.md") in sq._record_glob(qr, "QR-*.md")


def test_a_non_matching_pattern_returns_an_empty_list(tmp_path):
    qr, _ = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        answer = sq._record_glob(qr, "NOPE-*.md")
    assert isinstance(answer, list)
    assert answer == []


def test_the_answer_matches_path_glob_on_a_mixed_fixture(tmp_path):
    qr, _ = _fixture(tmp_path)
    oracle = list(qr.glob("QR-*.md"))
    fr.reset_cache()
    with fr.batch():
        mine = sq._record_glob(qr, "QR-*.md")
    assert mine == oracle
    assert (qr / "QR-009.md") in mine
    assert (qr / "notes.md") not in mine


def test_the_key_separates_directories_and_patterns(tmp_path):
    qr, other = _fixture(tmp_path)
    fr.reset_cache()
    with fr.batch():
        in_qr = sq._record_glob(qr, "QR-*.md")
        in_other = sq._record_glob(other, "QR-*.md")
        only_qr = sq._record_glob(qr, "QR-00[12].md")
    assert len(in_qr) == len(list(qr.glob("QR-*.md")))
    assert [p.parent for p in in_other] == [other]
    assert {p.name for p in only_qr} == {"QR-001.md", "QR-002.md"}
    assert in_qr != only_qr
