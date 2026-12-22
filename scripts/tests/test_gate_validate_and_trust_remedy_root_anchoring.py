"""E-466: run_experiment key, --validate and trust remedies name runnable rooted commands.

The bench `scripts/bench/bench_gate_validate_and_trust_remedy_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live CLI.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = PLUGIN / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
PEER = "a" * 64
OWN = "b" * 64
FIXTURE_METRIC = "fixture_accuracy"
MEASUREMENT = f"echo '{FIXTURE_METRIC}=1.00 (8/8)'"

LEGACY = (
    "Run first: python3 ",
    "import that key: --import-key",
    "use --verify for Mod A.",
    "import peers with --import-key",
    "Run: python3 ",
)


def _env(home: pathlib.Path, extra: dict | None = None) -> dict:
    env = {**os.environ,
           "HOME": str(home),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("METODOLOJI_GATE_KEY", "METODOLOJI_PEER_GATE_KEY",
                "METODOLOJI_PEER_LABEL", "CLAUDE_PROJECT_DIR",
                "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    env.update(extra or {})
    return env


def _cli(home: pathlib.Path, argv: list[str], cwd: pathlib.Path,
         extra: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *argv],
                          capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env=_env(home, extra))


def _draft(project: pathlib.Path, rid: str = "E-901") -> pathlib.Path:
    record = project / "docs" / "experiments" / f"{rid}.md"
    record.parent.mkdir(parents=True, exist_ok=True)
    samples = record.parent / rid / "raw" / "samples.jsonl"
    samples.parent.mkdir(parents=True, exist_ok=True)
    samples.write_text("\n".join(
        json.dumps({"check": f"fixture-{i}", "ok": True, "impl": "product"})
        for i in range(8)) + "\n", encoding="utf-8")
    # Pre-date the fixture's samples so a slow CLI invocation is not refused as stale.
    stamp = time.time() + 60
    os.utime(samples, (stamp, stamp))
    record.write_text(
        f"## Experiment: {rid} — remedy fixture\n\n"
        "- **Date:** 2026-12-23\n"
        "- **Status:** planned\n"
        "- **Record Kind:** contract\n"
        f"- **Theory:** fixture for {FIXTURE_METRIC}\n"
        f'- **Hypothesis:** H-901: "{FIXTURE_METRIC} == 1.0"\n'
        f"- **Measurement Metrics:** {FIXTURE_METRIC} == 1.0\n"
        "- **Experiment Design:** run the measurement command\n"
        f"- **Code Scope:** docs/experiments/{rid}.md\n"
        "- **Lineage:** none\n"
        f"- **Raw Samples:** docs/experiments/{rid}/raw/samples.jsonl\n"
        "- **Measure:** categorical\n"
        "- **Census:** the eight fixture probes are the whole closed set\n"
        "- **Decision:** <gate writes>\n"
        "- **Gate Evidence:** <gate writes>\n"
        "- **Record Schema:** metodoloji.record/v1\n\n"
        "## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** docs/experiments/{rid}.md\n"
        "- **Planned Tests:** —\n"
        "- **Known Gaps:** —\n"
        "- **Amendments:** none\n",
        encoding="utf-8")
    return record


def _one(pattern: str, text: str) -> str:
    found = [m.rstrip("`.,;") for m in re.findall(pattern, text)]
    assert len(found) == 1, (pattern, found, text)
    return found[0]


def _verify_cmd(text: str) -> str:
    return _one(r"`(python3 [^`\n]*run_experiment\.py --verify --record [^`\n]+)`",
                text)


def test_missing_key_and_validate_commands_are_anchored_and_runnable(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "it's my project" / "project"
    record = _draft(project)
    cwd = tmp_path / "other place"
    cwd.mkdir()

    missing = _cli(home, ["--verify", "--record", str(record)], cwd)
    check = _cli(home, ["--check-secret"], cwd)
    init = "python3 " + shlex.quote(str(SCRIPT)) + " --init-secret"
    assert missing.returncode == 3 and f"`{init}`" in missing.stderr
    assert check.returncode == 1 and f"`{init}`" in check.stderr
    assert not any(phrase in missing.stderr + check.stderr for phrase in LEGACY)

    # Approve the record, then ask --validate for the Mod A remedy.
    approved = _cli(home, ["--record", str(record), "--run", MEASUREMENT],
                    cwd, {"METODOLOJI_GATE_KEY": OWN})
    assert approved.returncode == 0, approved.stderr
    validate = _cli(home, ["--validate", str(record)], cwd,
                    {"METODOLOJI_GATE_KEY": OWN})
    assert validate.returncode == 2
    assert not any(phrase in validate.stderr for phrase in LEGACY)
    command = _verify_cmd(validate.stderr)
    assert command.startswith("python3 " + shlex.quote(str(SCRIPT))
                              + " --verify --record ")
    assert command.endswith(
        f"--project-root {shlex.quote(str(project.resolve()))}")
    verified = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home, {"METODOLOJI_GATE_KEY": OWN}))
    assert verified.returncode == 0, verified.stdout + verified.stderr
    assert "VERIFIED" in verified.stdout
    assert not list(cwd.iterdir())


def test_validate_outside_experiments_with_spaced_root_verifies_from_elsewhere(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    folder = tmp_path / "it's my project" / "loose place"
    folder.mkdir(parents=True)
    record = _draft(folder, "E-904")
    loose = folder / "E-904.md"
    record.rename(loose)
    cwd = tmp_path / "other place"
    cwd.mkdir()
    approved = _cli(home, ["--record", str(loose), "--run", MEASUREMENT,
                           "--project-root", str(folder)], cwd,
                    {"METODOLOJI_GATE_KEY": OWN})
    assert approved.returncode == 0, approved.stderr
    validate = _cli(home, ["--validate", str(loose)], cwd,
                    {"METODOLOJI_GATE_KEY": OWN})
    command = _verify_cmd(validate.stderr)
    assert command.endswith(
        f"--project-root {shlex.quote(str(folder.resolve()))}")
    verified = subprocess.run(
        shlex.split(command), capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home, {"METODOLOJI_GATE_KEY": OWN}))
    assert verified.returncode == 0, verified.stdout + verified.stderr
    assert "VERIFIED" in verified.stdout
    assert not list(cwd.iterdir())


def test_import_key_and_unverifiable_remedies_run_end_to_end(tmp_path):
    home = tmp_path / "home"
    key_file = home / ".metodoloji" / "gate-key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text(OWN + "\n", encoding="utf-8")
    project = tmp_path / "project"
    record = _draft(project)
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    approved = _cli(home, ["--record", str(record), "--run", MEASUREMENT],
                    cwd, {"METODOLOJI_GATE_KEY": PEER})
    assert approved.returncode == 0, approved.stderr

    missing = _cli(home, ["--import-key"], cwd)
    assert missing.returncode == 2
    import_cmd = _one(
        r"`(METODOLOJI_PEER_GATE_KEY=[^`\n]+ python3 [^`\n]*"
        r"run_experiment\.py --import-key)`", missing.stderr)
    assert import_cmd == ("METODOLOJI_PEER_GATE_KEY=<64-hex-key> python3 "
                          + shlex.quote(str(SCRIPT)) + " --import-key")
    assert _cli(home, ["--import-key"], cwd,
                {"METODOLOJI_PEER_GATE_KEY": "zzz-not-hex"}).returncode == 2

    unknown = _cli(home, ["--verify", "--record", str(record)], cwd)
    assert unknown.returncode == 1 and "UNVERIFIABLE" in unknown.stdout
    assert "Re-Measured-By" in unknown.stdout
    text = unknown.stdout + unknown.stderr
    assert not any(phrase in text for phrase in LEGACY)
    unv_import = _one(
        r"`(METODOLOJI_PEER_GATE_KEY=[^`\n]+ python3 [^`\n]*"
        r"run_experiment\.py --import-key)`", text)
    assert unv_import == import_cmd
    verify_cmd = _verify_cmd(text)
    assert verify_cmd.endswith(
        f"--project-root {shlex.quote(str(project.resolve()))}")

    imported = subprocess.run(
        ["sh", "-c", import_cmd.replace("<64-hex-key>", PEER)],
        capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home, {"METODOLOJI_PEER_LABEL": "laptop"}))
    assert imported.returncode == 0, imported.stderr
    assert (home / ".metodoloji" / "gate-keys" / "laptop.key").read_text(
        encoding="utf-8").strip() == PEER
    verified = subprocess.run(
        shlex.split(verify_cmd), capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(home))
    assert verified.returncode == 0, verified.stdout + verified.stderr
    assert "VERIFIED" in verified.stdout
    assert not list(cwd.iterdir())


def test_check_secret_ok_output_is_command_free(tmp_path):
    home = tmp_path / "home"
    key_file = home / ".metodoloji" / "gate-key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text(OWN + "\n", encoding="utf-8")
    res = _cli(home, ["--check-secret"], tmp_path)
    assert res.returncode == 0 and "own key only" in res.stdout
    assert "--import-key" not in res.stdout
    assert "`" not in res.stdout
    assert not (home / ".metodoloji" / "gate-keys").exists() or not list(
        (home / ".metodoloji" / "gate-keys").iterdir())
