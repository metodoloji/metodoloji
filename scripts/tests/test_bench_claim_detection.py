"""A scored aggregate is a claim whatever its label suffix (E-247).

`run_all.py` matched only `_accuracy`, so six approved contract benches that
print `_rate` were classified "diagnostic" and a 0.00 verdict read green.
"""

from __future__ import annotations

import pathlib
import sys

BENCH_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import run_all  # noqa: E402


def test_rate_label_is_a_claim(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text("print('probe_rate=1.00 (4/4)')\n", encoding="utf-8")
    v = run_all.run_one(probe, tmp_path / "s.jsonl")
    assert v["status"] == "ok"


def test_rate_label_below_one_is_red(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text("print('probe_rate=0.00 (0/4)')\n", encoding="utf-8")
    v = run_all.run_one(probe, tmp_path / "s.jsonl")
    assert v["status"] == "fail"


def test_no_aggregate_is_still_diagnostic(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text("print('elapsed=1.2s')\n", encoding="utf-8")
    v = run_all.run_one(probe, tmp_path / "s.jsonl")
    assert v["status"] == "diagnostic"
