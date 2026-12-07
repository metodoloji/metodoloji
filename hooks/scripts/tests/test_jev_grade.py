"""Eval-grading (grade) questions, evaluation and CLI (phase 4, offline)."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402

INPUT = "Run the code-review skill on the story."
RUBRIC = ["The report names the failing test.",
          "The report does not rewrite the artifact."]


def write_case(tmp_path: pathlib.Path, *, rubric=None, transcript="ok\n",
               artifacts=True) -> pathlib.Path:
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "transcript.jsonl").write_text(transcript, encoding="utf-8")
    if artifacts:
        cwd = run / "cwd"
        cwd.mkdir(exist_ok=True)
        (cwd / "report.md").write_text("artifact body", encoding="utf-8")
    payload = {
        "schema": cli._GRADE_CASES_SCHEMA,
        "cases": [{
            "id": "case-1",
            "input": INPUT,
            "rubric": RUBRIC if rubric is None else rubric,
            "transcript_path": "run/transcript.jsonl",
            "artifacts_dir": "run/cwd",
        }],
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def load(path: pathlib.Path, tmp_path: pathlib.Path):
    return cli.grade_cases_from_text(path.read_text(encoding="utf-8"), path,
                                     tmp_path)


def chat_answer(choice: str, confidence: float) -> dict:
    options = ("pass", "fail", "unclear")
    return {"type": "choice", "choice": choice,
            "probabilities": {option: (confidence if option == choice else 1.0 - confidence)
                              for option in options}}


def fake_result(answers: dict, ok: bool = True, error: str | None = None) -> dict:
    return {"ok": ok, "answers": answers, "model": "jev-test",
            "model_requested": "jev-1.14.0", "usage": {},
            "request_sha256": "a" * 64, "state_sha256": "b" * 64,
            "elapsed_ms": 1, "prompt_version": q.PROMPT_VERSION,
            "state_truncated": False, "partial": False, "batches": 1,
            "error": error, "detail": ""}


def test_questions_are_wired_to_the_surface():
    spec = q.spec_for("expectation_result")
    assert spec["surface"] == "eval-grading"
    assert "expectation_result" not in q.RESERVED_QUESTION_KEYS
    assert spec["options"] == ("pass", "fail", "unclear")
    # G-02 was retired after E-267 (no positive) and E-269 (0.30, inverted).
    assert q.spec_for("would_wrong_output_pass") is None
    assert "would_wrong_output_pass" in q.RESERVED_QUESTION_KEYS


def test_parser_reads_evidence_but_never_artifact_contents(tmp_path):
    cases, error = load(write_case(tmp_path), tmp_path)
    assert error is None
    case = cases[0]
    assert case["id"] == "case-1"
    assert case["expectations"] == RUBRIC
    assert case["artifacts"] == ["report.md"]
    state = cli.grade_state(case)
    assert state["case"]["input"] == INPUT
    assert "artifact body" not in json.dumps(state)
    assert state["expectations"][0]["id"] == "1"


def test_transcript_is_capped_to_its_tail(tmp_path):
    cases, error = load(write_case(tmp_path, transcript="x" * 5000 + "TAIL"),
                        tmp_path)
    assert error is None
    tail = cases[0]["transcript_tail"]
    assert len(tail) == cli._GRADE_TRANSCRIPT_CHARS
    assert tail.endswith("TAIL")


def test_malformed_cases_exit_before_any_call(tmp_path):
    path = write_case(tmp_path)
    base = json.loads(path.read_text(encoding="utf-8"))

    bad_schema = dict(base, schema="metodoloji.other/v1")
    duplicate = json.loads(json.dumps(base))
    duplicate["cases"].append(dict(duplicate["cases"][0]))
    empty_rubric = json.loads(json.dumps(base))
    empty_rubric["cases"][0]["rubric"] = []
    no_transcript = json.loads(json.dumps(base))
    no_transcript["cases"][0]["transcript_path"] = "run/missing.jsonl"

    for payload in (bad_schema, duplicate, empty_rubric, no_transcript):
        path.write_text(json.dumps(payload), encoding="utf-8")
        cases, error = load(path, tmp_path)
        assert cases is None or error, payload
        assert error


def test_suggestions_escalate_uncertainty_and_flag_weak_assertions():
    case = {"id": "case-1", "input": INPUT, "transcript_tail": "",
            "artifacts": [], "expectations": ["met", "absent", "maybe"]}
    answers = {
        "expectation_result.1": chat_answer("pass", 0.94),
        "expectation_result.2": chat_answer("fail", 0.88),
        "expectation_result.3": chat_answer("unclear", 0.91),
    }
    rows = cli.grade_suggestions(case, answers)
    assert [row["suggestion"] for row in rows] == [
        "pass", "check-evidence", "escalate-to-grader"]
    assert rows[1]["escalate"] is False
    assert "weak_assertion" not in rows[1]
    doubt = [signal["code"] for signal in cli.evaluate_grade(case, answers)]
    assert doubt == ["expectation_doubted"]


def test_low_confidence_escalates_without_a_signal():
    case = {"id": "case-1", "input": INPUT, "transcript_tail": "",
            "artifacts": [], "expectations": ["met"]}
    answers = {"expectation_result.1": chat_answer("pass", 0.55)}
    rows = cli.grade_suggestions(case, answers)
    assert rows[0]["escalate"] is True
    assert rows[0]["suggestion"] == "escalate-to-grader"
    assert cli.evaluate_grade(case, answers) == []


def test_dry_run_needs_no_network_or_key(tmp_path):
    path = write_case(tmp_path)
    assert cli.main(["grade", "--cases", str(path),
                     "--project-root", str(tmp_path), "--dry-run"]) == cli.EXIT_OK


def test_live_path_writes_an_advisory_sidecar_and_note(tmp_path, monkeypatch):
    path = write_case(tmp_path)
    note = tmp_path / "note.md"
    seen = {}

    def fake_ask(**kwargs):
        assert kwargs["surface"] == "eval-grading"
        seen.update(kwargs["state"])
        return fake_result({
            "expectation_result.1": chat_answer("pass", 0.93),
            "expectation_result.2": chat_answer("pass", 0.81),
        })

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    rc = cli.main(["grade", "--cases", str(path),
                   "--project-root", str(tmp_path),
                   "--note-out", str(note)])
    assert rc == cli.EXIT_OK
    assert seen["case"]["input"] == INPUT
    assert seen["case"]["artifacts"] == ["report.md"]
    assert "artifact body" not in json.dumps(seen)
    sidecars = list((tmp_path / "docs" / "quality" / ".semantic").glob("grade-*.json"))
    assert len(sidecars) == 1
    sidecar = json.loads(sidecars[0].read_text(encoding="utf-8"))
    assert sidecar["schema"] == "metodoloji.grade-prepass/v1"
    assert sidecar["case"]["id"] == "case-1"
    assert "weak_assertion" not in sidecar["case"]["expectations"][1]
    assert not (tmp_path / "grading.json").exists()
    text = note.read_text(encoding="utf-8")
    assert "Grade pre-pass" in text
    assert "weak assertion" not in text


def test_unavailable_case_is_reported_and_exits_three(tmp_path, monkeypatch):
    path = write_case(tmp_path)
    monkeypatch.setattr(cli.runtime, "ask",
                        lambda **kwargs: fake_result({}, ok=False,
                                                     error="disabled"))
    rc = cli.main(["grade", "--cases", str(path),
                   "--project-root", str(tmp_path), "--note-out", "-"])
    assert rc == cli.EXIT_UNAVAILABLE
    assert not list((tmp_path / "docs" / "quality" / ".semantic")
                    .glob("grade-*.json"))


def test_output_directory_can_be_overridden(tmp_path, monkeypatch):
    path = write_case(tmp_path)
    monkeypatch.setattr(cli.runtime, "ask", lambda **kwargs: fake_result({
        "expectation_result.1": chat_answer("pass", 0.90),
        "expectation_result.2": chat_answer("pass", 0.90),
    }))
    rc = cli.main(["grade", "--cases", str(path),
                   "--project-root", str(tmp_path), "--out", "custom/dir"])
    assert rc == cli.EXIT_OK
    assert list((tmp_path / "custom" / "dir").glob("grade-*.json"))


def test_json_and_stdout_note_collide(tmp_path):
    path = write_case(tmp_path)
    assert cli.main(["grade", "--cases", str(path),
                     "--project-root", str(tmp_path),
                     "--json", "--note-out", "-"]) == cli.EXIT_USAGE
