"""E-471: remaining engine and audit remedies quote anchored runnable commands.

The bench `scripts/bench/bench_remaining_remedy_quoting_root_anchoring.py` is
the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import config  # noqa: E402
from modules import guard  # noqa: E402

GATE = PLUGIN / "skills/research-experiment/scripts/run_experiment.py"
CREATE = PLUGIN / "scripts/create-record.py"
SYNC = PLUGIN / "scripts/sync-hooks-json.py"
SKELETON = PLUGIN / "hooks/scripts/skeleton.py"
CHECK_METHODOLOGY = PLUGIN / "scripts/check-methodology.sh"
CHECK_PLUGIN = PLUGIN / "scripts/check-plugin.sh"
HOOKS = PLUGIN / "hooks/hooks.json"

def _sq(text: object) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


_spec = importlib.util.spec_from_file_location("run_experiment_e471_test", GATE)
gate_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_mod)


def _env(home: pathlib.Path | None = None,
         project: pathlib.Path | None = None,
         extra: dict | None = None) -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE", "METODOLOJI_NO_BLACKBOARD"):
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    env.update(extra or {})
    return env


def _run(command: str, cwd: pathlib.Path, env: dict | None = None):
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=300, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=env or _env())


def test_schema_attestation_remedy_quotes_spaced_plugin_and_runs(tmp_path):
    fake_plugin = tmp_path / "it's my plugin"
    (fake_plugin / "scripts").mkdir(parents=True)
    generator = fake_plugin / "scripts/create-record.py"
    generator.write_bytes(CREATE.read_bytes())
    original = gate_mod._SELF
    gate_mod._SELF = (fake_plugin / "skills/research-experiment/scripts"
                      / "run_experiment.py")
    try:
        text = ("## Experiment: E-001 — new draft\n"
                "- **Date:** 2026-12-09\n"
                "- **Hypothesis:** H-001: \"x >= 0.9\"\n")
        message = gate_mod.schema_attestation_issue(text, "E-001.md")
    finally:
        gate_mod._SELF = original
    assert message and "|" not in message and "/metodoloji:" not in message
    experiment = message.split("CLI: ", 1)[1].split(
        " (experiment records)", 1)[0].strip()
    contract = message.split("(experiment records) or ", 1)[1].split(
        " (contract records)", 1)[0].strip()
    assert experiment == ("python3 " + shlex.quote(str(generator))
                          + " --kind experiment --help")
    assert contract == ("python3 " + shlex.quote(str(generator))
                        + " --kind contract --help")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    for command in (experiment, contract):
        proc = _run(command, cwd)
        assert proc.returncode == 0, proc.stderr
        assert "usage:" in proc.stdout.lower()
    assert not list(cwd.iterdir())


def test_guard_secret_ref_denial_names_anchored_check_secret(tmp_path):
    fake_plugin = tmp_path / "it's my plugin"
    script = (fake_plugin / "skills/research-experiment/scripts"
              / "run_experiment.py")
    script.parent.mkdir(parents=True)
    script.write_bytes(GATE.read_bytes())
    project = tmp_path / "it's my project"
    project.mkdir()
    old_env = dict(os.environ)
    original_root = config._METHODOLOGY_ROOT
    try:
        config._METHODOLOGY_ROOT = fake_plugin
        os.environ.clear()
        os.environ.update(_env(project=project))
        res = guard.guard({"tool_name": "terminal",
                           "tool_input": {"command": "cat ~/.metodoloji/gate-key"}})
    finally:
        config._METHODOLOGY_ROOT = original_root
        os.environ.clear()
        os.environ.update(old_env)
    assert res["decision"] == "deny"
    reason = res["reason"]
    assert "/metodoloji:verify" not in reason
    command = reason.split("or run ", 1)[1].split("; never", 1)[0].strip()
    assert command == ("python3 " + shlex.quote(str(script))
                       + " --check-secret")

    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "other place"
    cwd.mkdir()
    old_env = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(_env(home=home, project=project))
        real = guard.guard({"tool_name": "terminal",
                            "tool_input": {"command": "cat ~/.metodoloji/gate-key"}})
    finally:
        os.environ.clear()
        os.environ.update(old_env)
    real_command = real["reason"].split("or run ", 1)[1].split(
        "; never", 1)[0].strip()
    missing = _run(real_command, cwd, _env(home=home))
    assert missing.returncode == 1
    assert "--init-secret" in missing.stderr
    created = _run("python3 " + shlex.quote(str(GATE)) + " --init-secret",
                   cwd, _env(home=home))
    assert created.returncode == 0, created.stderr
    assert (home / ".metodoloji/gate-key").is_file()
    present = _run(real_command, cwd, _env(home=home))
    assert present.returncode == 0
    assert "gate key present" in present.stdout.lower()
    assert not list(cwd.iterdir())


def test_check_methodology_check10_remedies_quote_root_and_record(tmp_path):
    project = tmp_path / "it's my project"
    (project / "docs/experiments").mkdir(parents=True)
    (project / "docs/development").mkdir(parents=True)
    broken = project / "docs/experiments/E-003.md"
    broken.write_text("## Experiment: E-003 — broken\n- **Date:** 2026-12-09\n"
                      "- **Record Schema:** metodoloji.record/v1\n",
                      encoding="utf-8")
    (project / "docs/experiments/E-004.md").write_text(
        "## Experiment: E-004 — unattested\n- **Date:** 2026-12-09\n",
        encoding="utf-8")
    (project / "docs/development/IR-001.md").write_text(
        "# Implementation Readiness: IR-001 — x\n- **Status:** READY\n",
        encoding="utf-8")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    env = {**os.environ, "OPENHANDS_PROJECT_DIR": str(project)}
    env.pop("CLAUDE_PROJECT_DIR", None)
    proc = subprocess.run(
        ["sh", str(CHECK_METHODOLOGY), "--only", "10"],
        capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)
    out = proc.stdout + proc.stderr
    unattested = next(ln for ln in out.splitlines()
                      if "no schema attestation" in ln)
    undated = next(ln for ln in out.splitlines() if "no readable Date" in ln)
    failed = next(ln for ln in out.splitlines() if "failed validation" in ln)
    unattested_cmd = unattested.split("(generate with ", 1)[1][:-1]
    undated_cmd = undated.split("regenerate with ", 1)[1].split(
        ", or add the field", 1)[0]
    failed_cmd = failed.split("(run: ", 1)[1][:-1]
    expected_help = ["python3", str(CREATE), "--project-root",
                     str(project), "--help"]
    assert shlex.split(unattested_cmd) == expected_help
    assert shlex.split(undated_cmd) == expected_help
    assert shlex.split(failed_cmd) == [
        "python3", str(CREATE), "--check", str(broken)]
    assert f"--project-root {project}" not in unattested + undated
    assert f"--check {broken}" not in failed
    for command in (unattested_cmd, undated_cmd):
        check = _run(command, cwd)
        assert check.returncode == 0, check.stderr
        assert "usage:" in check.stdout.lower()
    schema = _run(failed_cmd, cwd)
    assert schema.returncode != 0 and schema.returncode != 127
    assert not list(cwd.iterdir())


def test_check_plugin_fallback_remedies_are_quoted_and_repair(tmp_path):
    original = HOOKS.read_bytes()
    drifted = original.replace(b'\\"/workspace\\"', b'\\"/bogus\\"', 1)
    assert drifted != original
    bin_dir = tmp_path / "bin dir"
    bin_dir.mkdir()
    wrapper = bin_dir / "python3"
    wrapper.write_text(
        "#!/bin/sh\n"
        "for a in \"$@\"; do\n"
        "  case \"$a\" in\n"
        "    --print-init-secret-command|--print-remedy|--print-install-command) exit 1 ;;\n"
        "  esac\n"
        "done\n"
        "exec " + shlex.quote(sys.executable) + " \"$@\"\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "it's my project"
    template = project / "docs/development/_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    cwd = tmp_path / "other place"
    cwd.mkdir()
    env = _env(home=home, project=project,
               extra={"PATH": str(bin_dir) + os.pathsep
                      + os.environ.get("PATH", "")})
    try:
        HOOKS.write_bytes(drifted)
        proc = subprocess.run(
            ["sh", str(CHECK_PLUGIN), "--strict-keys",
             "--project-root", str(project)],
            capture_output=True, text=True, timeout=300,
            stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)
    finally:
        HOOKS.write_bytes(original)
    out = proc.stdout + proc.stderr
    key_line = next(ln for ln in out.splitlines()
                    if "gate key MISSING. Run: " in ln)
    sync_line = next(ln for ln in out.splitlines()
                     if "hooks.json locator drifted" in ln)
    init_line = next(ln for ln in out.splitlines() if "→ run: " in ln)
    key_cmd = key_line.split("gate key MISSING. Run: ", 1)[1].strip()
    sync_cmd = sync_line.split("— run: ", 1)[1].strip()
    init_cmd = init_line.split("→ run: ", 1)[1].strip()
    assert key_cmd == f'python3 {_sq(GATE)} --init-secret'
    assert sync_cmd == f'python3 {_sq(SYNC)} --write {_sq(HOOKS.resolve())}'
    assert init_cmd == (f'python3 {_sq(SKELETON)} --install --project-root '
                        f'{_sq(project)}')
    isolated = tmp_path / "isolated home"
    isolated.mkdir()
    created = _run(key_cmd, cwd, _env(home=isolated))
    assert created.returncode == 0, created.stderr
    assert (isolated / ".metodoloji/gate-key").is_file()
    try:
        HOOKS.write_bytes(drifted)
        repaired = _run(sync_cmd, cwd)
        assert repaired.returncode == 0, repaired.stdout + repaired.stderr
        check = subprocess.run(
            [sys.executable, str(SYNC), "--check", str(HOOKS)],
            capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
        assert check.returncode == 0
    finally:
        HOOKS.write_bytes(original)
    installed = _run(init_cmd, cwd)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert (project / ".metodoloji/initialized").is_file()
    assert template.read_text(encoding="utf-8") == "keep me\n"
    assert not list(cwd.iterdir())


def test_skeleton_help_has_no_bare_slash_init_and_sources_drop_legacy():
    help_proc = subprocess.run(
        [sys.executable, str(SKELETON), "--help"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, env=_env())
    assert help_proc.returncode == 0
    assert "/metodoloji:init" not in help_proc.stdout + help_proc.stderr
    assert "/metodoloji:verify" not in (
        ENGINE / "modules/guard.py").read_text(encoding="utf-8")
    gate_src = GATE.read_text(encoding="utf-8")
    assert "--kind experiment|contract" not in gate_src
    methodology_src = CHECK_METHODOLOGY.read_text(encoding="utf-8")
    assert "create-record.py --check $rec_rel" not in methodology_src
    assert "python3 $SCRIPT_DIR/create-record.py" not in methodology_src
    plugin_src = CHECK_PLUGIN.read_text(encoding="utf-8")
    assert 'INIT_SECRET_CMD="python3 $GATE' not in plugin_src
    assert 'SYNC_REPAIR_CMD="python3 $PLUGIN_ROOT' not in plugin_src
    assert re.search(r'_sq\(\) \{', methodology_src)
