#!/usr/bin/env python3
"""bench_remaining_remedy_quoting_root_anchoring — do remaining remedies quote runnable commands?

    python3 scripts/bench/bench_remaining_remedy_quoting_root_anchoring.py --samples docs/experiments/E-471/raw/samples.jsonl
    python3 scripts/bench/bench_remaining_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. schema_attestation_issue with a spaced/apostrophe plugin root prints quoted anchored experiment and contract create-record commands with no shell pipe; both execute from another spaced cwd with usage output and empty caller cwds
  2. schema_attestation_issue on the live plugin root yields exact canonical quoted commands, runs from another spaced cwd, and leaves attested/legacy records unaffected
  3. a guard secret-ref denial on a spaced/apostrophe project and plugin root carries the quoted anchored --check-secret command, drops the bare /metodoloji:verify pointer, never echoes the key, and still allows bare directory listings
  4. the guard secret-ref check command runs from another spaced cwd in an isolated HOME: missing key exits 1 naming the anchored init-secret command, and a present key exits 0 reporting the key present
  5. check-methodology CHECK 10 undated and unattested warnings print referenced create-record commands with the quoted anchored script and quoted resolved project root, executable with --help from another spaced cwd
  6. check-methodology CHECK 10 failed-validation issues print a quoted anchored --check command naming the absolute record path; executing it from another spaced cwd reproduces the schema failure and leaves the cwd empty
  7. check-plugin.sh fallback branches (missing key, hooks drift, init repair) with canonical print flags suppressed print quoted anchored fallback commands; key creation, hooks repair, and spaced/apostrophe project repair all execute from another spaced cwd
  8. repeated schema/guard/skeleton outputs are byte-identical, legacy slash/pipe/unquoted wording is absent from sources and outputs, and every caller cwd stays empty

`--broken` simulates the pre-fix surfaces: schema attestation prints the
unquoted generator with the `experiment|contract` pipe; the guard denial goes
back to the slash-only verify pointer; CHECK 10 and check-plugin.sh fallbacks
print unquoted or missing commands; and skeleton --help advertises the bare
slash init.

The metric is `remaining_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
from modules import config as config_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402

GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
CREATE = ROOT / "scripts" / "create-record.py"
SYNC = ROOT / "scripts" / "sync-hooks-json.py"
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
CHECK_METHODOLOGY = ROOT / "scripts" / "check-methodology.sh"
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"
HOOKS = ROOT / "hooks" / "hooks.json"

_spec = importlib.util.spec_from_file_location("run_experiment_e471", GATE)
gate_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate_mod)

THRESHOLD = "remaining_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "schema_attestation_issue with a spaced/apostrophe plugin root prints quoted anchored experiment and contract create-record commands with no shell pipe; both execute from another spaced cwd with usage output and empty caller cwds",
    "schema_attestation_issue on the live plugin root yields exact canonical quoted commands, runs from another spaced cwd, and leaves attested/legacy records unaffected",
    "a guard secret-ref denial on a spaced/apostrophe project and plugin root carries the quoted anchored --check-secret command, drops the bare /metodoloji:verify pointer, never echoes the key, and still allows bare directory listings",
    "the guard secret-ref check command runs from another spaced cwd in an isolated HOME: missing key exits 1 naming the anchored init-secret command, and a present key exits 0 reporting the key present",
    "check-methodology CHECK 10 undated and unattested warnings print referenced create-record commands with the quoted anchored script and quoted resolved project root, executable with --help from another spaced cwd",
    "check-methodology CHECK 10 failed-validation issues print a quoted anchored --check command naming the absolute record path; executing it from another spaced cwd reproduces the schema failure and leaves the cwd empty",
    "check-plugin.sh fallback branches (missing key, hooks drift, init repair) with canonical print flags suppressed print quoted anchored fallback commands; key creation, hooks repair, and spaced/apostrophe project repair all execute from another spaced cwd",
    "repeated schema/guard/skeleton outputs are byte-identical, legacy slash/pipe/unquoted wording is absent from sources and outputs, and every caller cwd stays empty",
)

_BROKEN = False
_ORIG_SELF = gate_mod._SELF
_ORIG_ROOT = config_mod._METHODOLOGY_ROOT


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


def _cwd(root: pathlib.Path, name: str = "other place") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_args(args: list[str], cwd: pathlib.Path,
              env: dict | None = None) -> subprocess.CompletedProcess | None:
    if not args:
        return None
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=300,
                              stdin=subprocess.DEVNULL, cwd=str(cwd),
                              env=env or _env())
    except OSError:
        return None


def _run_command(command: str, cwd: pathlib.Path,
                 env: dict | None = None) -> subprocess.CompletedProcess | None:
    tokens = _tokens(command)
    return _run_args(tokens, cwd, env) if tokens else None


def _tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _old_schema_issue(text: str, record_path: str) -> str | None:
    if gate_mod.record_fields(text).get(
            gate_mod.SCHEMA_MARKER_FIELD, "").strip() == gate_mod.SCHEMA_MARKER:
        return None
    when = gate_mod._record_date(text)
    if when is None or when < gate_mod.SCHEMA_REQUIRED_FROM:
        return None
    generator = gate_mod._SELF.parents[3] / "scripts" / "create-record.py"
    return (f"record dated {when.isoformat()} has no "
            f"'- **{gate_mod.SCHEMA_MARKER_FIELD}:** {gate_mod.SCHEMA_MARKER}' attestation. New "
            f"records must be generated by the schema-checked CLI: "
            f"python3 {generator} --kind experiment|contract --help "
            f"(then run the gate on the generated draft). Hand-edited drafts "
            f"are refused from {gate_mod.SCHEMA_REQUIRED_FROM.isoformat()} onward; "
            f"older records remain readable.")


def _schema_issue(text: str, record_path: str) -> str | None:
    if _BROKEN:
        return _old_schema_issue(text, record_path)
    return gate_mod.schema_attestation_issue(text, record_path)


def _guard_denial(command_text: str, project: pathlib.Path) -> dict:
    old_env = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(_env(project=project))
        res = guard_mod.guard({"tool_name": "terminal",
                               "tool_input": {"command": command_text}})
    finally:
        os.environ.clear()
        os.environ.update(old_env)
    if _BROKEN and "Gate key reference detected" in res.get("reason", ""):
        res = dict(res)
        res["reason"] = (
            "Gate key reference detected in command — blocked. "
            "To check key presence see the orient digest gate_key line or run "
            "/metodoloji:verify; never print or cat the key file itself.")
    return res


def _broken_methodology(output: str, project: pathlib.Path) -> str:
    if not _BROKEN:
        return output
    lines = []
    for line in output.splitlines():
        if "no schema attestation" in line and "(generate with " in line:
            line = re.sub(r"\(generate with .*\)$",
                          f"(generate with python3 {CREATE})", line)
        elif "no readable Date" in line and "regenerate with " in line:
            line = re.sub(r"regenerate with .*?, or add the field",
                          f"regenerate with python3 {CREATE}, or add the field",
                          line)
        elif "failed validation" in line and "(run: " in line:
            line = re.sub(r"\(run: .*\)$",
                          "(run: python3 " + str(CREATE)
                          + " --check docs/experiments/E-003.md)", line)
        lines.append(line)
    return "\n".join(lines) + ("\n" if output.endswith("\n") else "")


def _check10(project: pathlib.Path, cwd: pathlib.Path) -> str:
    env = {**os.environ, "OPENHANDS_PROJECT_DIR": str(project),
           "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    proc = subprocess.run(
        ["sh", str(CHECK_METHODOLOGY), "--only", "10"],
        capture_output=True, text=True, timeout=300,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=env)
    return _broken_methodology(proc.stdout + proc.stderr, project)


def _probe_schema_spaced_plugin(root):
    fake_plugin = root / "it's my plugin"
    (fake_plugin / "scripts").mkdir(parents=True)
    generator = fake_plugin / "scripts" / "create-record.py"
    shutil.copyfile(CREATE, generator)
    text = ("## Experiment: E-001 — new draft\n"
            "- **Date:** 2026-12-09\n"
            "- **Hypothesis:** H-001: \"x >= 0.9\"\n")
    gate_mod._SELF = fake_plugin / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
    try:
        message = _schema_issue(text, "E-001.md") or ""
    finally:
        gate_mod._SELF = _ORIG_SELF
    experiment = message.split("CLI: ", 1)[1].split(" (experiment records)", 1)[0].strip() if "CLI: " in message else ""
    contract = message.split("(experiment records) or ", 1)[1].split(" (contract records)", 1)[0].strip() if "(experiment records) or " in message else ""
    expected_experiment = ("python3 " + shlex.quote(str(generator))
                           + " --kind experiment --help")
    expected_contract = ("python3 " + shlex.quote(str(generator))
                         + " --kind contract --help")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    first = _run_command(experiment, run_cwd)
    second = _run_command(contract, run_cwd)
    ok = (message and "|" not in message
          and experiment == expected_experiment
          and contract == expected_contract
          and "/metodoloji:" not in message
          and first is not None and first.returncode == 0
          and second is not None and second.returncode == 0
          and "usage:" in first.stdout.lower()
          and "usage:" in second.stdout.lower()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"experiment={experiment!r} contract={contract!r}"


def _probe_schema_live_root(root):
    text = ("## Experiment: E-002 — new draft\n"
            "- **Date:** 2026-12-09\n"
            "- **Hypothesis:** H-002: \"x >= 0.9\"\n")
    message = _schema_issue(text, "E-002.md") or ""
    experiment = message.split("CLI: ", 1)[1].split(" (experiment records)", 1)[0].strip() if "CLI: " in message else ""
    contract = message.split("(experiment records) or ", 1)[1].split(" (contract records)", 1)[0].strip() if "(experiment records) or " in message else ""
    expected_experiment = ("python3 " + shlex.quote(str(CREATE))
                           + " --kind experiment --help")
    expected_contract = ("python3 " + shlex.quote(str(CREATE))
                         + " --kind contract --help")
    run_cwd = _cwd(root, "run place")
    proc = _run_command(experiment, run_cwd)
    attested = ("## Experiment: E-003 — generated\n"
                "- **Date:** 2026-12-09\n"
                f"- **{gate_mod.SCHEMA_MARKER_FIELD}:** {gate_mod.SCHEMA_MARKER}\n")
    legacy = ("## Experiment: E-004 — old\n"
              "- **Date:** 2026-10-01\n")
    ok = (message and "experiment|contract" not in message
          and experiment == expected_experiment
          and contract == expected_contract
          and proc is not None and proc.returncode == 0
          and "usage:" in proc.stdout.lower()
          and _schema_issue(attested, "E-003.md") is None
          and _schema_issue(legacy, "E-004.md") is None
          and not list(run_cwd.iterdir()))
    return ok, f"experiment={experiment!r} rc={getattr(proc, 'returncode', None)}"


def _probe_guard_denial_quoted(root):
    fake_plugin = root / "it's my plugin"
    script = fake_plugin / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(GATE, script)
    project = root / "it's my project"
    project.mkdir()
    config_mod._METHODOLOGY_ROOT = fake_plugin
    try:
        res = _guard_denial("cat ~/.metodoloji/gate-key", project)
    finally:
        config_mod._METHODOLOGY_ROOT = _ORIG_ROOT
    reason = res.get("reason", "")
    command = reason.split("or run ", 1)[1].split("; never", 1)[0].strip() if "or run " in reason else ""
    expected = "python3 " + shlex.quote(str(script)) + " --check-secret"
    benign = _guard_denial("ls ~/.metodoloji", project)
    ok = (res.get("decision") == "deny"
          and "/metodoloji:verify" not in reason
          and command == expected
          and _tokens(command) == ["python3", str(script), "--check-secret"]
          and "gate-key" not in reason.replace("the key file", "")
          and benign.get("decision") == "allow")
    return ok, f"decision={res.get('decision')} command={command!r} benign={benign.get('decision')}"


def _probe_guard_check_command_runs(root):
    project = root / "it's my project"
    project.mkdir()
    home = root / "home"
    home.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    old_env = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(_env(home=home, project=project))
        res = guard_mod.guard({"tool_name": "terminal",
                               "tool_input": {"command": "cat ~/.metodoloji/gate-key"}})
    finally:
        os.environ.clear()
        os.environ.update(old_env)
    if _BROKEN and "Gate key reference detected" in res.get("reason", ""):
        res = dict(res)
        res["reason"] = (
            "Gate key reference detected in command — blocked. "
            "To check key presence see the orient digest gate_key line or run "
            "/metodoloji:verify; never print or cat the key file itself.")
    reason = res.get("reason", "")
    command = reason.split("or run ", 1)[1].split("; never", 1)[0].strip() if "or run " in reason else ""
    missing = _run_command(command, run_cwd, _env(home=home))
    created = subprocess.run(
        [sys.executable, str(GATE), "--init-secret"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(root), env=_env(home=home))
    present = _run_command(command, run_cwd, _env(home=home))
    key_file = home / ".metodoloji" / "gate-key"
    ok = (command and missing is not None and missing.returncode == 1
          and "--init-secret" in missing.stderr
          and "gate key not found" in missing.stderr.lower()
          and created.returncode == 0 and key_file.is_file()
          and present is not None and present.returncode == 0
          and "gate key present" in present.stdout.lower()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} missing={getattr(missing, 'returncode', None)} present={getattr(present, 'returncode', None)}"


def _probe_methodology_warnings(root):
    project = root / "it's my project"
    (project / "docs" / "experiments").mkdir(parents=True)
    (project / "docs" / "development").mkdir(parents=True)
    (project / "docs" / "experiments" / "E-004.md").write_text(
        "## Experiment: E-004 — unattested\n- **Date:** 2026-12-09\n",
        encoding="utf-8")
    (project / "docs" / "development" / "IR-001.md").write_text(
        "# Implementation Readiness: IR-001 — x\n- **Status:** READY\n",
        encoding="utf-8")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    out = _check10(project, cwd)
    unattested_line = next((ln for ln in out.splitlines()
                            if "no schema attestation" in ln), "")
    undated_line = next((ln for ln in out.splitlines()
                         if "no readable Date" in ln), "")
    unattested_cmd = (unattested_line.split("(generate with ", 1)[1][:-1]
                      if "(generate with " in unattested_line else "")
    undated_cmd = (undated_line.split("regenerate with ", 1)[1].split(", or add the field", 1)[0]
                   if "regenerate with " in undated_line else "")
    expected_tokens = ["python3", str(CREATE), "--project-root",
                       str(project), "--help"]
    first = _run_command(unattested_cmd, run_cwd)
    second = _run_command(undated_cmd, run_cwd)
    ok = (_tokens(unattested_cmd) == expected_tokens
          and _tokens(undated_cmd) == expected_tokens
          and f"--project-root {project}" not in unattested_line + undated_line
          and "E-004.md" in unattested_line and "IR-001.md" in undated_line
          and first is not None and first.returncode == 0
          and second is not None and second.returncode == 0
          and "usage:" in first.stdout.lower()
          and "usage:" in second.stdout.lower()
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"unattested={unattested_cmd!r} undated={undated_cmd!r}"


def _probe_methodology_failed_validation(root):
    project = root / "it's my project"
    rec = project / "docs" / "experiments" / "E-003.md"
    rec.parent.mkdir(parents=True)
    rec.write_text("## Experiment: E-003 — broken\n- **Date:** 2026-12-09\n"
                   "- **Record Schema:** metodoloji.record/v1\n", encoding="utf-8")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    out = _check10(project, cwd)
    line = next((ln for ln in out.splitlines()
                 if "failed validation" in ln), "")
    command = (line.split("(run: ", 1)[1][:-1]
               if "(run: " in line and line.endswith(")") else "")
    expected_tokens = ["python3", str(CREATE), "--check", str(rec)]
    proc = _run_command(command, run_cwd)
    ok = (_tokens(command) == expected_tokens
          and f"--check {rec}" not in line
          and "docs/experiments/E-003.md" in line
          and proc is not None and proc.returncode not in (0, 127)
          and "E-003.md" in (proc.stdout + proc.stderr)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, f"command={command!r} rc={getattr(proc, 'returncode', None)}"


def _probe_check_plugin_fallbacks(root):
    original = HOOKS.read_bytes()
    drifted = original.replace(b'\\"/workspace\\"', b'\\"/bogus\\"', 1)
    if drifted == original:
        return False, "could not craft a drifted hooks.json fixture"
    bin_dir = root / "bin dir"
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
    home = root / "home"
    home.mkdir()
    project = root / "it's my project"
    template = project / "docs" / "development" / "_template_IR.md"
    template.parent.mkdir(parents=True)
    template.write_text("keep me\n", encoding="utf-8")
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    env = _env(home=home, project=project,
               extra={"PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")})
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
    expected_key = "python3 \"" + str(GATE) + "\" --init-secret"
    expected_sync = ("python3 \"" + str(SYNC) + "\" --write \""
                     + str(HOOKS.resolve()) + "\"")
    expected_init = ("python3 \"" + str(SKELETON)
                     + "\" --install --project-root \"" + str(project) + "\"")
    if _BROKEN:
        out = out.replace(expected_key, "python3 " + str(GATE) + " --init-secret")
        out = out.replace(expected_sync, "python3 " + str(SYNC)
                          + " --write " + str(HOOKS.resolve()))
        out = out.replace(expected_init, "")
    key_line = next((ln for ln in out.splitlines()
                     if "gate key MISSING. Run: " in ln), "")
    sync_line = next((ln for ln in out.splitlines()
                      if "hooks.json locator drifted" in ln), "")
    init_line = next((ln for ln in out.splitlines()
                      if "→ run: " in ln), "")
    key_cmd = key_line.split("gate key MISSING. Run: ", 1)[1].strip() if key_line else ""
    sync_cmd = sync_line.split("— run: ", 1)[1].strip() if sync_line else ""
    init_cmd = init_line.split("→ run: ", 1)[1].strip() if init_line else ""

    isolated = root / "isolated home"
    isolated.mkdir()
    created = _run_command(key_cmd, run_cwd, _env(home=isolated))
    key_file = isolated / ".metodoloji" / "gate-key"

    try:
        HOOKS.write_bytes(drifted)
        repaired = _run_command(sync_cmd, run_cwd)
        check = subprocess.run(
            [sys.executable, str(SYNC), "--check", str(HOOKS)],
            capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL, cwd=str(run_cwd), env=_env())
    finally:
        HOOKS.write_bytes(original)

    installed = _run_command(init_cmd, run_cwd)
    ok = (key_cmd == expected_key and sync_cmd == expected_sync
          and init_cmd == expected_init
          and created is not None and created.returncode == 0
          and key_file.is_file()
          and repaired is not None and repaired.returncode == 0
          and check.returncode == 0
          and installed is not None and installed.returncode == 0
          and (project / ".metodoloji" / "initialized").is_file()
          and template.read_text(encoding="utf-8") == "keep me\n"
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"key={key_cmd!r} sync={sync_cmd!r} init={init_cmd!r} "
                f"key_rc={getattr(created, 'returncode', None)} "
                f"sync_rc={getattr(repaired, 'returncode', None)} "
                f"init_rc={getattr(installed, 'returncode', None)}")


def _probe_determinism_sources(root):
    text = ("## Experiment: E-005 — draft\n"
            "- **Date:** 2026-12-09\n"
            "- **Hypothesis:** H-005: \"x >= 0.9\"\n")
    first = _schema_issue(text, "E-005.md")
    second = _schema_issue(text, "E-005.md")
    project = root / "det it's project"
    project.mkdir()
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    denial_a = _guard_denial("cat ~/.metodoloji/gate-key", project)
    denial_b = _guard_denial("cat ~/.metodoloji/gate-key", project)
    help_a = subprocess.run(
        [sys.executable, str(SKELETON), "--help"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    help_b = subprocess.run(
        [sys.executable, str(SKELETON), "--help"],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    help_text = help_a.stdout + help_a.stderr
    if _BROKEN:
        help_text = help_text.replace("the executable half of init",
                                      "the executable half of /metodoloji:init")
    gate_src = GATE.read_text(encoding="utf-8")
    guard_src = (ENGINE / "modules" / "guard.py").read_text(encoding="utf-8")
    methodology_src = CHECK_METHODOLOGY.read_text(encoding="utf-8")
    plugin_src = CHECK_PLUGIN.read_text(encoding="utf-8")
    legacy_sources = (
        "--kind experiment|contract" in gate_src
        or "python3 {generator}" in gate_src
        or "/metodoloji:verify" in guard_src
        or "create-record.py --check $rec_rel" in methodology_src
        or "python3 $SCRIPT_DIR/create-record.py" in methodology_src
        or 'INIT_SECRET_CMD="python3 $GATE' in plugin_src
        or 'SYNC_REPAIR_CMD="python3 $PLUGIN_ROOT' in plugin_src
    )
    ok = (first == second and bool(first)
          and denial_a.get("reason") == denial_b.get("reason")
          and help_a.returncode == help_b.returncode == 0
          and "/metodoloji:init" not in help_text
          and not legacy_sources
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"schema_equal={first == second} deny_equal={denial_a.get('reason') == denial_b.get('reason')} "
                f"help_slash={'/metodoloji:init' in help_text} legacy_sources={legacy_sources}")


PROBES = (
    _probe_schema_spaced_plugin,
    _probe_schema_live_root,
    _probe_guard_denial_quoted,
    _probe_guard_check_command_runs,
    _probe_methodology_warnings,
    _probe_methodology_failed_validation,
    _probe_check_plugin_fallbacks,
    _probe_determinism_sources,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        gate_mod._SELF = _ORIG_SELF
        config_mod._METHODOLOGY_ROOT = _ORIG_ROOT
        root = pathlib.Path(tempfile.mkdtemp(prefix="remaining-remedy-quote-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            gate_mod._SELF = _ORIG_SELF
            config_mod._METHODOLOGY_ROOT = _ORIG_ROOT
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"remaining_remedy_quoting_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
