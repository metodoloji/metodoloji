"""E-299: a bounded suite run reports a timeout, not a red suite.

`bench_consistency`'s falsifier bounds the whole pytest run. The bound was a
bare `timeout=900`, below this tree's measured suite runtime (2881 tests,
1057.7s), so the falsifier went RED on the clock and the escaped
`TimeoutExpired` reached the check runner as a raised error — read downstream as
"the suite is red". The bound is now one named constant, and a run that outlives
it answers with the bound and the elapsed time.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH = PLUGIN / "scripts" / "bench" / "bench_consistency.py"


def _load():
    spec = importlib.util.spec_from_file_location("bench_consistency_under_test", BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def bc():
    module = _load()
    saved = module._pytest_interpreter
    yield module
    module._pytest_interpreter = saved


def _fake(tmp_path, name, body):
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def test_the_bound_is_one_named_constant(bc):
    assert isinstance(bc.PYTEST_TIMEOUT_SECONDS, int)
    assert bc.PYTEST_TIMEOUT_SECONDS > 0
    source = pathlib.Path(bc.__file__).read_text(encoding="utf-8")
    start = source.index("def _run_pytest")
    body = source[start:source.index("\ndef ", start + 10)]
    assert "PYTEST_TIMEOUT_SECONDS" in body
    assert "timeout=900" not in body


def test_a_run_past_the_bound_returns_a_timeout_message(bc, tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "PYTEST_TIMEOUT_SECONDS", 1)
    bc._pytest_interpreter = lambda: _fake(tmp_path, "slow.sh", "sleep 30\n")
    answer = bc._run_pytest()          # must not raise
    assert isinstance(answer, str), answer
    assert "did not finish within 1s" in answer, answer
    assert "hung" in answer, answer


def test_the_bound_in_the_message_is_the_patched_one(bc, tmp_path, monkeypatch):
    """One owner: the number the message names comes from the constant."""
    monkeypatch.setattr(bc, "PYTEST_TIMEOUT_SECONDS", 2)
    bc._pytest_interpreter = lambda: _fake(tmp_path, "slow.sh", "sleep 30\n")
    answer = bc._run_pytest()
    assert "did not finish within 2s" in answer, answer


def test_a_red_suite_still_reports_its_exit_code_and_tail(bc, tmp_path):
    bc._pytest_interpreter = lambda: _fake(
        tmp_path, "red.sh", "printf 'boom\\nassert 1 == 2\\n'\nexit 1\n")
    answer = bc._run_pytest()
    assert "exited 1" in answer, answer
    assert "assert 1 == 2" in answer, answer


def test_a_suite_that_only_spoke_on_stderr_still_reports_why(bc, tmp_path):
    bc._pytest_interpreter = lambda: _fake(
        tmp_path, "red_stderr.sh", "printf 'collect error\\n' >&2\nexit 2\n")
    answer = bc._run_pytest()
    assert "exited 2" in answer, answer
    assert "collect error" in answer, answer


def test_a_green_suite_still_reports_nothing(bc, tmp_path):
    bc._pytest_interpreter = lambda: _fake(tmp_path, "green.sh", "exit 0\n")
    assert bc._run_pytest() is None