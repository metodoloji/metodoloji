"""External-claims bench plumbing (offline)."""

from __future__ import annotations

import io
import json
import pathlib
import sys
from contextlib import redirect_stdout

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts" / "bench"))

import bench_jev_source as bench  # noqa: E402


def test_synthetic_answers_reach_the_ceiling():
    cases = bench.load_cases(bench.DEFAULT_FIXTURES)
    metrics = bench.score(cases, bench.synthetic_answers(cases))
    assert metrics["source_verdict_accuracy"] == 1.0
    assert sum(metrics["confusion"].values()) == 24


def test_keyword_control_stays_below_the_gate():
    cases = bench.load_cases(bench.DEFAULT_FIXTURES)
    metrics = bench.control(cases)
    assert metrics["source_verdict_accuracy"] < 0.80
    assert "contradicts->contradicts" not in metrics["confusion"]


def test_gate_prints_a_parseable_accuracy_line(tmp_path):
    samples = tmp_path / "samples.jsonl"
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--transport", "synthetic", "--gate",
                         "--samples", str(samples)])
    assert rc == 0
    assert buffer.getvalue().strip() == "source_verdict_accuracy=1.00 (24/24)"
    rows = [json.loads(line) for line in samples.read_text().splitlines()]
    assert len(rows) == 24 and all(row["ok"] for row in rows)


def test_fixture_answers_drive_the_score(tmp_path):
    cases = bench.load_cases(bench.DEFAULT_FIXTURES)
    answers = bench.synthetic_answers(cases)
    answers_path = tmp_path / "answers.jsonl"
    answers_path.write_text(json.dumps({"id": "source-cases",
                                        "answers": answers}) + "\n")
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--transport", "fixture",
                         "--answers", str(answers_path)])
    assert rc == 0
    assert "source_verdict_accuracy=1.0" in buffer.getvalue()


def test_support_band_is_configurable_without_moving_the_default():
    answer = {"supports_claim": {"type": "noul", "noul": 0.5},
              "contradicts_claim": {"type": "noul", "noul": 0.05}}
    assert bench.verdict(answer) == "unclear"
    assert bench.verdict(answer, support_at=0.35) == "supports"


def test_heldout_fixture_loads():
    cases = bench.load_cases(bench.FIXTURE_DIR / "source-heldout.json")
    assert len(cases) == 20
    counts = {}
    for case in cases:
        counts[case["verdict"]] = counts.get(case["verdict"], 0) + 1
    assert counts == {"supports": 8, "contradicts": 6, "unclear": 6}


def test_broken_arm_is_not_a_pass():
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        rc = bench.main(["--broken"])
    assert rc == 0
    assert "0.2916666666666667" in buffer.getvalue()
