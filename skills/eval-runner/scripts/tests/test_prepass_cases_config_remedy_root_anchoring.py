"""E-461: prepass_cases' ambiguous-config remedy names runnable anchored commands.

The bench `scripts/bench/bench_prepass_cases_config_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import json
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[4]
SCRIPT = PLUGIN / "skills" / "eval-runner" / "scripts" / "prepass_cases.py"


def _write_json(path: pathlib.Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _make_run(base: pathlib.Path, configs=("quality", "baseline")) -> pathlib.Path:
    cases = base / "cases.json"
    _write_json(cases, {"cases": [{"id": "c1", "input": "do it",
                                   "rubric": ["names the file"]}]})
    run = base / "run"
    _write_json(run / "run.json", {"configs": list(configs)})
    for name in configs:
        case = run / name / "c1"
        case.mkdir(parents=True)
        (case / "transcript.jsonl").write_text("{}", encoding="utf-8")
    return run


def _cli(args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd))


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd))


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*prepass_cases\.py [^`\n]+?)`", text)]


def _anchored(command: str, cases: pathlib.Path, run: pathlib.Path,
              config: str, out: pathlib.Path | None = None) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and f"--cases {shlex.quote(str(cases.resolve()))}" in command
            and f"--run-dir {shlex.quote(str(run.resolve()))}" in command
            and f"--config {shlex.quote(config)}" in command
            and ((out is not None and command.endswith(
                " --out " + shlex.quote(str(out.resolve()))))
                 or (out is None and "--out" not in command)))


def test_ambiguous_config_remedy_runs_rooted_from_elsewhere(tmp_path):
    cases = tmp_path / "cases.json"
    run = _make_run(tmp_path)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    res = _cli(["--cases", str(cases), "--run-dir", str(run)], cwd)
    assert res.returncode == 4
    assert "pass --config" not in res.stderr
    assert "2 configs" in res.stderr
    assert not (run / "grade-cases.json").exists()
    commands = _commands(res.stderr)
    assert len(commands) == 2, res.stderr
    quality = next(c for c in commands if "--config quality" in c)
    baseline = next(c for c in commands if "--config baseline" in c)
    assert _anchored(quality, cases, run, "quality")
    assert _anchored(baseline, cases, run, "baseline")

    first = _run(quality, cwd)
    assert first.returncode == 0 and "wrote " in first.stdout
    payload = json.loads((run / "grade-cases.json").read_text(encoding="utf-8"))
    assert [case["id"] for case in payload["cases"]] == ["c1"]

    (run / "grade-cases.json").unlink()
    second = _run(baseline, cwd)
    assert second.returncode == 0
    payload = json.loads((run / "grade-cases.json").read_text(encoding="utf-8"))
    assert "/baseline/" in payload["cases"][0]["transcript_path"]
    assert not list(cwd.iterdir())


def test_relative_spaces_out_and_quiet_paths(tmp_path):
    base = tmp_path / "my workspace"
    cases = base / "cases file.json"
    run = base / "run dir"
    _write_json(cases, {"cases": [{"id": "c1", "input": "do it",
                                   "rubric": ["names the file"]}]})
    _write_json(run / "run.json", {"configs": ["quality", "baseline"]})
    for name in ("quality", "baseline"):
        case = run / name / "c1"
        case.mkdir(parents=True)
        (case / "transcript.jsonl").write_text("{}", encoding="utf-8")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    out = base / "output dir" / "custom cases.json"
    res = _cli(["--cases", "my workspace/cases file.json",
                "--run-dir", "my workspace/run dir",
                "--out", str(out)], tmp_path)
    assert res.returncode == 4
    assert " --run-dir my workspace/run dir " not in res.stderr
    commands = _commands(res.stderr)
    assert len(commands) == 2, res.stderr
    quality = next(c for c in commands if "--config quality" in c)
    assert _anchored(quality, cases, run, "quality", out)
    assert _run(quality, cwd).returncode == 0
    assert out.is_file() and not (run / "grade-cases.json").exists()

    single = tmp_path / "single"
    single_run = _make_run(single, configs=("quality",))
    inferred = _cli(["--cases", str(single / "cases.json"),
                     "--run-dir", str(single_run)], cwd)
    assert inferred.returncode == 0
    assert not _commands(inferred.stdout + inferred.stderr)

    bad = tmp_path / "bad.json"
    bad.write_text('{"cases": "nope"}', encoding="utf-8")
    malformed = _cli(["--cases", str(bad), "--run-dir", str(single_run)], cwd)
    assert malformed.returncode == 4
    assert "cases file must be" in malformed.stderr
    assert not _commands(malformed.stdout + malformed.stderr)

    empty = tmp_path / "empty"
    empty_run = _make_run(empty, configs=())
    empty_res = _cli(["--cases", str(empty / "cases.json"),
                      "--run-dir", str(empty_run)], cwd)
    assert empty_res.returncode == 4
    assert "declares no configs" in empty_res.stderr
    assert "pass --config" not in empty_res.stderr
    assert not _commands(empty_res.stdout + empty_res.stderr)
    assert not list(cwd.iterdir())
