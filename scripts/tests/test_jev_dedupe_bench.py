"""Deferred-dedupe bench plumbing (offline)."""

from __future__ import annotations

import io
import json
import pathlib
import sys
from contextlib import redirect_stdout

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts" / "bench"))

import bench_jev_dedupe as bench  # noqa: E402


def test_synthetic_answers_reach_the_ceiling():
    pairs = bench.load_pairs(bench.DEFAULT_FIXTURES)
    metrics = bench.score(pairs, bench.synthetic_answers(pairs))
    assert metrics["duplicate_accuracy"] == 1.0
    assert metrics["precision"] == 1.0 and metrics["recall"] == 1.0


def test_exact_title_control_stays_below_the_gate():
    pairs = bench.load_pairs(bench.DEFAULT_FIXTURES)
    metrics = bench.control(pairs)
    assert metrics["duplicate_accuracy"] < bench.DEFAULT_THRESHOLDS["duplicate_accuracy"]
    assert metrics["fp"] == 0 and metrics["tp"] == 0


def test_gate_prints_a_parseable_accuracy_line(tmp_path):
    samples = tmp_path / "samples.jsonl"
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--transport", "synthetic", "--gate",
                         "--samples", str(samples)])
    assert rc == 0
    assert buffer.getvalue().strip() == "duplicate_accuracy=1.00 (16/16)"
    rows = [json.loads(line) for line in samples.read_text().splitlines()]
    assert len(rows) == 16 and all(row["ok"] for row in rows)


def test_fixture_answers_drive_the_score(tmp_path):
    pairs = bench.load_pairs(bench.DEFAULT_FIXTURES)
    answers = {bench.pair_key(pair): {"type": "noul",
                                      "noul": 0.9 if pair["same_work"] else 0.1}
               for pair in pairs}
    answers_path = tmp_path / "answers.jsonl"
    answers_path.write_text(json.dumps({"id": "dedupe-pairs",
                                        "answers": answers}) + "\n")
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--transport", "fixture",
                         "--answers", str(answers_path)])
    assert rc == 0
    assert "duplicate_accuracy=1.0" in buffer.getvalue()


def test_broken_arm_is_not_a_pass():
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--broken"])
    assert rc == 0  # a control that stays below the gate is the healthy result
    assert "0.5" in buffer.getvalue()
