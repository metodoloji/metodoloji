"""Bench plumbing tests for the Jev record pre-flight fixtures."""

from __future__ import annotations

import json
import pathlib
import sys

BENCH = pathlib.Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import bench_jev_preflight as bench  # noqa: E402
import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402


def fixtures():
    return bench.load_fixtures(bench.DEFAULT_FIXTURES)


def test_fixture_set_is_complete_and_labelled():
    entries = fixtures()
    assert len(entries) == 40
    assert len({entry["id"] for entry in entries}) == 40
    assert sum(1 for entry in entries if entry["defect"] is None) == 20
    keys = set(q.keys_for_surface("record-preflight"))
    for entry in entries:
        assert set(entry["labels"]) == keys, entry["id"]
        assert set(entry["labels"].values()) <= {"good", "bad", "skip"}


def test_every_fixture_parses_as_a_record():
    for entry in fixtures():
        record, error = cli.record_from_text(
            entry["text"], pathlib.Path(f"{entry['id']}.md"))
        assert error is None, f"{entry['id']}: {error}"
        assert record["id"].startswith("E-255-")


def test_synthetic_pipeline_meets_thresholds():
    per_question, error = bench.run_metrics(
        fixtures(), "synthetic", bench.ROOT, None)
    assert error is None
    summary = bench.summarize(per_question)
    assert summary["macro_recall"] == 1.0
    assert summary["macro_fpr"] == 0.0


def test_field_presence_control_fails_to_discriminate():
    per_question, error = bench.run_baseline(fixtures())
    assert error is None
    summary = bench.summarize(per_question)
    assert summary["macro_recall"] == 0.0


def test_fixture_mode_refuses_unrecorded_answers():
    _per_question, error = bench.run_metrics(
        fixtures(), "fixture", bench.ROOT, None)
    assert error is not None
    assert "no recorded answers" in error


def test_recorded_answers_replay():
    entries = []
    for entry in fixtures():
        record, _ = cli.record_from_text(
            entry["text"], pathlib.Path(f"{entry['id']}.md"))
        entries.append({**entry,
                        "answers": bench.synthetic_answers(record, entry["labels"])})
    per_question, error = bench.run_metrics(entries, "fixture", bench.ROOT, None)
    assert error is None
    assert bench.summarize(per_question)["macro_recall"] == 1.0


def test_recorded_answer_sidecar_replays(tmp_path):
    entries = fixtures()
    rows = []
    for entry in entries:
        record, _ = cli.record_from_text(
            entry["text"], pathlib.Path(f"{entry['id']}.md"))
        rows.append({"id": entry["id"],
                     "answers": bench.synthetic_answers(record, entry["labels"])})
    sidecar = tmp_path / "answers.jsonl"
    sidecar.write_text("\n".join(json.dumps(row) for row in rows) + "\n",
                       encoding="utf-8")
    answers, error = bench.load_answers(sidecar)
    assert error is None
    per_question, error = bench.run_metrics(
        entries, "fixture", bench.ROOT, None, answers_map=answers)
    assert error is None
    assert bench.summarize(per_question)["macro_recall"] == 1.0


def test_cli_synthetic_and_control_exit_codes(capsys):
    assert bench.main(["--mode", "synthetic", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["synthetic"] is True
    assert payload["passed"] is True

    assert bench.main(["--broken", "--json"]) == 0
    control = json.loads(capsys.readouterr().out)
    assert control["control_passed"] is False


def test_order_swap_is_reported_as_not_applicable():
    assert bench.order_swap_stability(
        bench.load_fixtures(bench.DEFAULT_FIXTURES), "synthetic") is None


def test_gate_output_and_samples(capsys, tmp_path):
    samples = tmp_path / "samples.jsonl"
    assert bench.main(["--transport", "synthetic", "--gate",
                       "--samples", str(samples)]) == 0
    assert capsys.readouterr().out.strip() == "semantic_flag_rate=1.00 (20/20)"
    rows = [json.loads(line) for line in
            samples.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 20
    assert all(row["ok"] is True and row["impl"] == "product" for row in rows)

    assert bench.main(["--broken", "--gate"]) == 0
    assert capsys.readouterr().out.strip() == "semantic_flag_rate=0.00 (0/20)"


def test_cli_fixture_mode_without_answers_exits_4(capsys):
    assert bench.main([]) == 4
    assert "no recorded answers" in capsys.readouterr().err
