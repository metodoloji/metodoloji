"""Phase 3 review bench: fixture shape, synthetic plumbing, control."""

from __future__ import annotations

import json
import pathlib
import sys

BENCH = pathlib.Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import bench_jev_review as bench  # noqa: E402


def _labels():
    return {row["id"]: row for row in bench.load_jsonl(bench.DEFAULT_LABELS)}


def test_fixtures_cover_severity_and_ac_cases():
    doc = bench.load_doc(bench.DEFAULT_FIXTURES)
    labels = _labels()
    assert len(doc["findings"]) == 30
    assert len(labels) == 30
    assert sum(1 for label in labels.values() if label["ac_present"]) == 15
    assert sum(1 for label in labels.values() if label["ac_insufficient"]) == 8
    mismatched = sum(1 for finding in doc["findings"]
                     if finding["triage_severity"]
                     != labels[finding["id"]]["true_severity"])
    assert mismatched == 13


def test_synthetic_replay_passes_but_is_not_evidence():
    doc = bench.load_doc(bench.DEFAULT_FIXTURES)
    metrics = bench.score(doc, _labels(), bench.synthetic_answers(doc, _labels()))
    assert metrics["severity_agreement"] == 1.0
    assert metrics["ac_recall"] == 1.0
    assert metrics["ac_fpr"] == 0.0


def test_filename_control_cannot_clear_the_thresholds():
    metrics = bench.control(bench.load_doc(bench.DEFAULT_FIXTURES), _labels())
    assert metrics["severity_agreement"] < 0.75
    assert metrics["ac_recall"] < 0.85


def test_gate_writes_one_sample_per_finding(capsys, tmp_path):
    samples = tmp_path / "samples.jsonl"
    assert bench.main(["--transport", "synthetic", "--gate",
                       "--samples", str(samples)]) == 0
    assert capsys.readouterr().out.strip() == "severity_agreement_rate=1.00 (30/30)"
    rows = [json.loads(line) for line in
            samples.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 30
    assert all(row["ok"] is True and row["impl"] == "product" for row in rows)


def test_control_exit_is_zero_because_it_failed(capsys):
    assert bench.main(["--broken"]) == 0
    assert "control must stay below" in capsys.readouterr().out
