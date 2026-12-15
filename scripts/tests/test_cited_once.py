"""E-301: a cited experiment record is read and classified once per operation.

`_cited_experiment_problem` asks "can this record back an acceptance criterion?"
for every AC reference; on this tree one story check asks it 73 times over 16
distinct experiment files. It used to re-read and re-search the file per ask;
it now reads through the chain reader's cached read (`_chain_text`) and derives
the inert verdict once per text (`_inert_experiment_label`).
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.guard as guard  # noqa: E402

ACTIVE = """## Experiment: E-910 — fixture

- **Status:** completed
- **Decision:** APPROVED — H-910: measured=1.0
"""


def _project(tmp_path, records):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    for rid, text in records.items():
        (exp / f"{rid}.md").write_text(text, encoding="utf-8")
    return tmp_path


def test_an_active_record_backs_a_criterion(tmp_path):
    root = _project(tmp_path, {"E-910": ACTIVE})
    assert guard._cited_experiment_problem("E-910", str(root)) == ""


def test_withdrawn_rejected_and_refused_are_named(tmp_path):
    root = _project(tmp_path, {
        "E-911": ACTIVE.replace("completed", "withdrawn"),
        "E-912": ACTIVE.replace("APPROVED", "REJECTED"),
        "E-913": ACTIVE.replace("APPROVED", "REFUSED"),
    })
    assert "withdrawn" in guard._cited_experiment_problem("E-911", str(root))
    assert "rejected" in guard._cited_experiment_problem("E-912", str(root))
    assert "refused" in guard._cited_experiment_problem("E-913", str(root))


def test_a_missing_record_still_says_so(tmp_path):
    root = _project(tmp_path, {"E-910": ACTIVE})
    assert "no record exists" in guard._cited_experiment_problem("E-999", str(root))


def test_repeated_asks_read_the_file_once(tmp_path):
    root = _project(tmp_path, {"E-920": ACTIVE.replace("E-910", "E-920")})
    original = pathlib.Path.read_text
    reads = {"n": 0}

    def counting(self, *args, **kwargs):
        if "experiments" in str(self):
            reads["n"] += 1
        return original(self, *args, **kwargs)

    pathlib.Path.read_text = counting
    try:
        for _ in range(4):
            assert guard._cited_experiment_problem("E-920", str(root)) == ""
    finally:
        pathlib.Path.read_text = original
    assert reads["n"] == 1, reads


def test_repeated_asks_classify_the_text_once(tmp_path):
    root = _project(tmp_path, {"E-921": ACTIVE.replace("E-910", "E-921")})
    before = guard._inert_experiment_label.cache_info()
    for _ in range(4):
        guard._cited_experiment_problem("E-921", str(root))
    after = guard._inert_experiment_label.cache_info()
    assert after.misses - before.misses <= 1, (before, after)
    assert after.hits >= before.hits + 3, (before, after)


def test_an_edited_record_answers_with_its_new_verdict(tmp_path):
    """The cached read is keyed by mtime/size, so a changed file is re-read."""
    root = _project(tmp_path, {"E-910": ACTIVE})
    assert guard._cited_experiment_problem("E-910", str(root)) == ""
    target = root / "docs" / "experiments" / "E-910.md"
    new_text = ACTIVE.replace("APPROVED", "REJECTED")
    assert len(new_text) == len(ACTIVE)
    target.write_text(new_text, encoding="utf-8")
    st = target.stat()
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert "rejected" in guard._cited_experiment_problem("E-910", str(root))


@pytest.mark.parametrize("text,expected", [
    (ACTIVE, ""),
    (ACTIVE.replace("completed", "withdrawn"), "withdrawn"),
    (ACTIVE.replace("APPROVED", "REJECTED"), "rejected"),
    (ACTIVE.replace("APPROVED", "REFUSED"), "refused"),
])
def test_the_label_is_pure_in_the_text(text, expected):
    assert guard._inert_experiment_label(text) == expected
