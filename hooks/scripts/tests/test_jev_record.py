"""Phase 1 tests: record-preflight parsing, questions, evaluation, CLI.

No test calls the network. The CLI tests run with the surface disabled or
without a key, which is also the fail-open path the operator sees most often.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402
import jev_runtime as rt  # noqa: E402

RECORD = """# Experiment: E-119 — Keep-alive latency

- **Date:** 2026-12-05
- **Status:** planned
- **Record Kind:** experiment
- **Theory:** TLS setup dominates per-request latency, so reusing a connection
  should lower the p95 of the same request.
- **Hypothesis:** H-119: "p95_latency_ms <= 40"
- **Measurement Metrics:** p95_latency_ms <= 40
- **Experiment Design:** Run 200 requests with and without keep-alive against
  the same endpoint; measure p95 with the bench.
- **Code Scope:** src/http/**
- **Control Command:** node scripts/bench/bench_keepalive.mjs --broken
- **Lineage:** none
- **Raw Samples:** docs/experiments/E-119/raw/samples.jsonl
"""


def record_text(**overrides) -> str:
    text = RECORD
    for label, value in overrides.items():
        text = text.replace(f"- **{label}:**", f"- **{label}:** {value} #")
    return text


def parse(text: str = RECORD, name: str = "E-119.md"):
    return cli.record_from_text(text, pathlib.Path(name))


def test_public_record_parser_matches_schema_tool():
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location(
        "create_record_check", PLUGIN / "scripts" / "create-record.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    fields = module.parse_record_fields(RECORD)
    assert fields["Theory"][0].startswith("TLS setup")
    assert module._parse_fields(RECORD) == fields


def test_record_from_text_extracts_identity_and_fields():
    record, error = parse()
    assert error is None
    assert record["id"] == "E-119"
    assert record["record_kind"] == "experiment"
    assert record["status"] == "planned"
    assert record["control_command"].endswith("--broken")
    assert record["raw_samples_present"] is True


def test_record_id_falls_back_to_heading():
    record, error = parse(RECORD, name="draft.md")
    assert error is None
    assert record["id"] == "E-119"


def test_incomplete_record_is_refused():
    text = RECORD.replace("- **Theory:**", "- **Theory-removed:**")
    record, error = parse(text)
    assert record is None
    assert "Theory" in error


def test_invalid_record_kind_is_refused():
    text = RECORD.replace("- **Record Kind:** experiment",
                          "- **Record Kind:** benchmark")
    record, error = parse(text)
    assert record is None
    assert "Record Kind" in error


def test_questions_skip_control_scope_and_evidence():
    record, _ = parse(RECORD.replace(
        "- **Control Command:** node scripts/bench/bench_keepalive.mjs --broken\n", ""))
    questions, skipped = cli.record_questions(record)
    assert "control_is_weaker" not in questions
    assert skipped["control_is_weaker"] == "no-control"
    # status planned → the evidence question cannot be judged yet.
    assert skipped["claim_vs_evidence"] == "no-evidence"
    assert "hypothesis_is_falsifiable" in questions


def test_questions_include_evidence_when_completed():
    record, _ = parse(RECORD.replace("- **Status:** planned",
                                     "- **Status:** completed"))
    questions, skipped = cli.record_questions(record)
    assert "claim_vs_evidence" in questions
    assert "claim_vs_evidence" not in skipped


def test_evidence_not_sent_is_skipped_not_judged():
    record, _ = parse(RECORD.replace(
        "- **Status:** planned", "- **Status:** completed").replace(
        "docs/experiments/E-119/raw/samples.jsonl", "x" * 600))
    assert record["raw_samples_note"] == "(present, not sent)"
    questions, skipped = cli.record_questions(record)
    assert "claim_vs_evidence" not in questions
    assert skipped["claim_vs_evidence"] == "no-evidence"


def test_noul_bands_three_ways():
    record = {"record_kind": "experiment"}
    needs = cli.evaluate_record(
        {"hypothesis_is_falsifiable": {"type": "noul", "noul": 0.1}}, record)
    assert needs[0]["code"] == "hypothesis_not_falsifiable"
    assert needs[0]["severity"] == "needs-review"
    assert needs[0]["p"] == pytest.approx(0.9)

    advisory = cli.evaluate_record(
        {"hypothesis_is_falsifiable": {"type": "noul", "noul": 0.5}}, record)
    assert advisory[0]["code"] == "hypothesis_unclear"
    assert advisory[0]["severity"] == "advisory"

    quiet = cli.evaluate_record(
        {"hypothesis_is_falsifiable": {"type": "noul", "noul": 0.9}}, record)
    assert quiet == []


def test_choice_mismatch_uses_declared_kind():
    record = {"record_kind": "experiment"}
    signals = cli.evaluate_record({
        "record_kind_fit": {"type": "choice", "choice": "contract",
                            "probabilities": {"experiment": 0.05,
                                              "contract": 0.95}}}, record)
    assert signals[0]["code"] == "record_kind_mismatch"
    assert signals[0]["p"] == pytest.approx(0.95)
    assert "declared experiment" in signals[0]["message"]


def test_choice_agreement_is_quiet():
    record = {"record_kind": "experiment"}
    assert cli.evaluate_record({
        "record_kind_fit": {"type": "choice", "choice": "experiment",
                            "probabilities": {"experiment": 0.9,
                                              "contract": 0.1}}}, record) == []


def test_score_level_zero_is_read_but_not_interpreted():
    record = {"record_kind": "experiment"}
    signals = cli.evaluate_record({
        "claim_vs_evidence": {"type": "score", "score": 0,
                              "probabilities": {"0": 0.8, "1": 0.15, "2": 0.05}}},
        record)
    assert signals[0]["code"] == "claim_over_reaches"
    assert cli.evaluate_record({
        "claim_vs_evidence": {"type": "score", "score": 1,
                              "probabilities": {"0": 0.1, "1": 0.8, "2": 0.1}}},
        record) == []


def test_signals_are_sorted_needs_review_first():
    record = {"record_kind": "experiment"}
    signals = cli.evaluate_record({
        "theory_is_mechanism": {"type": "noul", "noul": 0.5},
        "hypothesis_is_falsifiable": {"type": "noul", "noul": 0.1},
    }, record)
    assert [signal["severity"] for signal in signals] == [
        "needs-review", "advisory"]


# ── CLI ──────────────────────────────────────────────────────────────────────

def write_project(tmp_path, *, enabled=False, egress="off",
                  surfaces=("record-preflight",)) -> pathlib.Path:
    docs = tmp_path / "docs"
    docs.mkdir()
    listed = ", ".join(f'"{name}"' for name in surfaces)
    (docs / "config.toml").write_text(
        "[jev]\n"
        f"enabled = {str(enabled).lower()}\n"
        f'egress = "{egress}"\n'
        f"surfaces = [{listed}]\n",
        encoding="utf-8")
    return tmp_path


def clean_env(**overrides) -> dict:
    env = {key: value for key, value in os.environ.items()
           if key not in ("TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE")}
    env.update(overrides)
    return env


def run(*args, project, **env) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "jev.py"), *args,
         "--project-root", str(project)],
        capture_output=True, text=True, encoding="utf-8", cwd=str(PLUGIN),
        env=clean_env(**env), stdin=subprocess.DEVNULL)


def test_dry_run_has_no_io(tmp_path):
    project = write_project(tmp_path)
    (project / "E-119.md").write_text(RECORD, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", "--dry-run", "--json",
               project=project)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["schema"] == "metodoloji.jev-dry-run/v1"
    assert payload["target"]["id"] == "E-119"
    assert "hypothesis_is_falsifiable" in payload["questions"]
    assert payload["skipped"]["claim_vs_evidence"] == "no-evidence"
    assert len(payload["request_sha256"]) == 64
    assert not (project / ".metodoloji").exists()


def test_disabled_surface_exits_3_and_writes_artifact(tmp_path):
    project = write_project(tmp_path)
    (project / "E-119.md").write_text(RECORD, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", "--json",
               "--artifact", "auto", project=project)
    assert proc.returncode == 3
    artifact = json.loads(proc.stdout)
    assert artifact["unavailable"]["reason"] == "disabled"
    assert artifact["signals"] == []
    assert rt.validate_artifact(artifact) == []
    assert (project / "docs" / "experiments" / ".semantic" / "E-119.json").exists()


def test_enabled_without_key_exits_3(tmp_path):
    project = write_project(tmp_path, enabled=True, egress="redacted")
    (project / "E-119.md").write_text(RECORD, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", "--json", project=project)
    assert proc.returncode == 3
    assert json.loads(proc.stdout)["unavailable"]["reason"] == "no-key"


def test_missing_field_exits_4_without_network(tmp_path):
    project = write_project(tmp_path, enabled=True, egress="redacted")
    broken = RECORD.replace("- **Theory:**", "- **Theory-removed:**")
    (project / "E-119.md").write_text(broken, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", project=project)
    assert proc.returncode == 4
    assert "record incomplete" in proc.stderr
    assert not (project / ".metodoloji").exists()


def test_note_out_dash_on_disabled(tmp_path):
    project = write_project(tmp_path)
    (project / "E-119.md").write_text(RECORD, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", "--note-out", "-",
               project=project)
    assert proc.returncode == 3
    assert proc.stdout.strip() == "- **Semantic Review:** not run — disabled"


def test_json_and_note_stdout_conflict(tmp_path):
    project = write_project(tmp_path)
    (project / "E-119.md").write_text(RECORD, encoding="utf-8")
    proc = run("check-record", "--record", "E-119.md", "--json",
               "--note-out", "-", project=project)
    assert proc.returncode == 4


def test_score_wire_criteria_is_an_ordered_array():
    score = q.question_payload(q.spec_for("claim_vs_evidence"))
    assert score["type"] == "score"
    assert isinstance(score["criteria"], list)
    assert score["criteria"][0].startswith("the evidence claims more")
    assert len(score["criteria"]) == 3
    choice = q.question_payload(q.spec_for("record_kind_fit"))
    assert isinstance(choice["criteria"], dict)
    assert set(choice["criteria"]) == {"experiment", "contract"}


def test_catalog_still_has_all_record_questions():
    keys = q.keys_for_surface("record-preflight")
    assert len(keys) == 8
    assert "record_kind_fit" in keys
