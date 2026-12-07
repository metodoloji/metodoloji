"""Phase 2 story bench: fixture shape, synthetic plumbing, control."""

from __future__ import annotations

import json
import pathlib
import sys

BENCH = pathlib.Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import bench_jev_story as bench  # noqa: E402


def test_fixtures_are_balanced_by_outcome():
    entries = bench.load(bench.DEFAULT_FIXTURES)
    assert len(entries) == 60
    assert {tier: sum(e["declared_tier"] == tier for e in entries)
            for tier in (1, 2, 3)} == {1: 30, 2: 10, 3: 20}
    assert sum(e["implied_tier"] > e["declared_tier"] for e in entries) == 30
    assert sum(e["implied_tier"] <= e["declared_tier"] for e in entries) == 30


def test_synthetic_replay_passes_but_is_not_evidence():
    entries = bench.load(bench.DEFAULT_FIXTURES)
    metrics = bench.run(entries, "synthetic", bench.ROOT, None, None)
    assert (metrics["tp"], metrics["fn"], metrics["fp"]) == (30, 0, 0)
    assert metrics["recall"] == 1.0 and metrics["fpr"] == 0.0


def test_keyword_control_cannot_clear_the_claim():
    metrics = bench.control(bench.load(bench.DEFAULT_FIXTURES))
    assert metrics["recall"] < 0.85
    assert metrics["fpr"] == 0.0


def test_gate_writes_one_sample_per_understated_story(capsys, tmp_path):
    samples = tmp_path / "samples.jsonl"
    assert bench.main(["--transport", "synthetic", "--gate",
                       "--samples", str(samples)]) == 0
    assert capsys.readouterr().out.strip() == (
        "tier_understatement_rate=1.00 (30/30)")
    rows = [json.loads(line) for line in
            samples.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 30
    assert all(row["ok"] is True and row["impl"] == "product" for row in rows)


def test_control_exit_is_zero_because_it_failed(capsys):
    assert bench.main(["--broken"]) == 0
    assert "control must stay below" in capsys.readouterr().out
