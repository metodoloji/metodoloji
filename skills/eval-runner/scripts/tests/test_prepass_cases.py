"""Tests for prepass_cases.py — grade cases are read from a completed run."""

from __future__ import annotations

import json
import pathlib
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import prepass_cases as pc  # noqa: E402


def write_json(path: pathlib.Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def make_run(tmp_path: pathlib.Path, *, configs=("quality",)) -> pathlib.Path:
    cases = {
        "cases": [
            {"id": "c1", "input": "do the thing",
             "rubric": ["names the file", "reports the count"],
             "state_prefix": "[turn 2]"},
            {"id": "c2", "input": "no transcript", "rubric": ["anything"]},
            {"id": "c3", "input": "no rubric"},
        ]
    }
    write_json(tmp_path / "cases.json", cases)
    run = tmp_path / "run"
    write_json(run / "run.json", {"configs": list(configs)})
    case = run / "quality" / "c1"
    case.mkdir(parents=True)
    (case / "transcript.jsonl").write_text("{\"type\":\"message\"}\n",
                                           encoding="utf-8")
    (case / "prompt.txt").write_text("[turn 2]\n\ndo the thing",
                                     encoding="utf-8")
    (case / "cwd").mkdir()
    (case / "cwd" / "out.txt").write_text("body", encoding="utf-8")
    (run / "quality" / "c3").mkdir(parents=True)
    (run / "quality" / "c3" / "transcript.jsonl").write_text("", encoding="utf-8")
    return run


def read_out(run: pathlib.Path) -> dict:
    return json.loads((run / "grade-cases.json").read_text(encoding="utf-8"))


def test_builds_only_gradeable_cases(tmp_path):
    run = make_run(tmp_path)
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run), "--config", "quality"]) == 0
    payload = read_out(run)
    assert payload["schema"] == pc.SCHEMA
    assert [case["id"] for case in payload["cases"]] == ["c1"]
    entry = payload["cases"][0]
    assert entry["input"] == "[turn 2]\n\ndo the thing"
    assert entry["rubric"] == ["names the file", "reports the count"]
    assert pathlib.Path(entry["transcript_path"]).is_file()
    assert pathlib.Path(entry["artifacts_dir"]).name == "cwd"


def test_single_config_is_inferred_from_run_json(tmp_path):
    run = make_run(tmp_path)
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run)]) == 0
    assert read_out(run)["cases"][0]["id"] == "c1"


def test_multiple_configs_need_an_explicit_one(tmp_path):
    run = make_run(tmp_path, configs=("quality", "baseline"))
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run)]) == 4
    assert not (run / "grade-cases.json").exists()


def test_prompt_file_wins_over_the_raw_input(tmp_path):
    run = make_run(tmp_path)
    (run / "quality" / "c1" / "prompt.txt").write_text("recorded prompt",
                                                       encoding="utf-8")
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run), "--config", "quality"]) == 0
    assert read_out(run)["cases"][0]["input"] == "recorded prompt"


def test_repeated_runs_use_the_first_run_folder(tmp_path):
    run = make_run(tmp_path)
    base = run / "quality" / "c1"
    first = base / "run-1"
    first.mkdir()
    (base / "transcript.jsonl").rename(first / "transcript.jsonl")
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run), "--config", "quality"]) == 0
    assert "run-1" in read_out(run)["cases"][0]["transcript_path"]


def test_nothing_gradeable_writes_no_file(tmp_path):
    run = make_run(tmp_path)
    cases = tmp_path / "none.json"
    write_json(cases, {"cases": [{"id": "x", "input": "i"}]})
    assert pc.main(["--cases", str(cases), "--run-dir", str(run),
                    "--config", "quality"]) == 0
    assert not (run / "grade-cases.json").exists()


def test_out_path_can_be_overridden(tmp_path):
    run = make_run(tmp_path)
    out = tmp_path / "elsewhere" / "cases.json"
    assert pc.main(["--cases", str(tmp_path / "cases.json"),
                    "--run-dir", str(run), "--config", "quality",
                    "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["cases"][0]["id"] == "c1"
