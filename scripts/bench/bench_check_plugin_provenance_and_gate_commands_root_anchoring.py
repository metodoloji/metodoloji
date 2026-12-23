#!/usr/bin/env python3
"""bench_check_plugin_provenance_and_gate_commands_root_anchoring — do check-plugin provenance remedies run from another cwd?

    python3 scripts/bench/bench_check_plugin_provenance_and_gate_commands_root_anchoring.py --samples docs/experiments/E-472/raw/samples.jsonl
    python3 scripts/bench/bench_check_plugin_provenance_and_gate_commands_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-plugin's cross-machine missing, unverifiable, verified, and markerless re-measurement branches plus the evidence-drift warning print exact quoted anchored import-key, gate-run, verify, and strict-evidence commands for a spaced/apostrophe plugin and project root, with legacy bare wording absent and an empty caller cwd
  2. executing the printed import-key, verify, strict-evidence verify, and gate-run commands from another spaced cwd in the trusted ring bisects unverifiable to verified after key import, reproduces evidence drift, creates and approves the missing re-measurement record, and leaves caller cwds empty
  3. check-plugin --strict-keys promotes the unverifiable re-measurement warning to an error while keeping the existing and missing re-measurement remedies quoted, anchored at the fake plugin and project roots, and command-free on the caller cwd
  4. suppressing the gate's print flags makes check-plugin fall back to quoted anchored import-key, verify, and gate-run commands with spaced/apostrophe roots; the fallback commands parse, import the peer key, verify the record, and approve the missing re-measurement
  5. run_experiment.py --print-import-key-command, --print-verify-command, --print-verify-command --strict-evidence, and --print-run-command quote a spaced/apostrophe script and project root, repeat byte-identically, and the printed import command executes from another spaced cwd
  6. direct gate command builders repeat byte-identically for a spaced/apostrophe script and project root, and the active check-plugin and gate sources carry the new print flags and anchored helpers while dropping the legacy bare remedy strings

`--broken` restores the pre-fix check-plugin provenance wording: bare
`run_experiment.py --import-key` and `run_experiment.py --record ... --run ...`
advice, no printed verify or strict-evidence commands, and old fallback lines;
the gate print flags emit unquoted spaced paths so the anchored-command checks
turn red.

Deterministic, offline, stdlib only.

The metric is `check_plugin_provenance_and_gate_commands_root_anchoring_accuracy`.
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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECK_PLUGIN = ROOT / "scripts" / "check-plugin.sh"
GATE = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"

THRESHOLD = (
    "check_plugin_provenance_and_gate_commands_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "check-plugin's cross-machine missing, unverifiable, verified, and markerless re-measurement branches plus the evidence-drift warning print exact quoted anchored import-key, gate-run, verify, and strict-evidence commands for a spaced/apostrophe plugin and project root, with legacy bare wording absent and an empty caller cwd",
    "executing the printed import-key, verify, strict-evidence verify, and gate-run commands from another spaced cwd in the trusted ring bisects unverifiable to verified after key import, reproduces evidence drift, creates and approves the missing re-measurement record, and leaves caller cwds empty",
    "check-plugin --strict-keys promotes the unverifiable re-measurement warning to an error while keeping the existing and missing re-measurement remedies quoted, anchored at the fake plugin and project roots, and command-free on the caller cwd",
    "suppressing the gate's print flags makes check-plugin fall back to quoted anchored import-key, verify, and gate-run commands with spaced/apostrophe roots; the fallback commands parse, import the peer key, verify the record, and approve the missing re-measurement",
    "run_experiment.py --print-import-key-command, --print-verify-command, --print-verify-command --strict-evidence, and --print-run-command quote a spaced/apostrophe script and project root, repeat byte-identically, and the printed import command executes from another spaced cwd",
    "direct gate command builders repeat byte-identically for a spaced/apostrophe script and project root, and the active check-plugin and gate sources carry the new print flags and anchored helpers while dropping the legacy bare remedy strings",
)

OWN_KEY = "b" * 64
PEER_KEY = "a" * 64
MEASUREMENT = "echo 'fixture_accuracy=1.00 (8/8)'"
PLACEHOLDER = "<measurement command>"

LEGACY_OUTPUT = (
    "(Key-free alternative: import the approving machine's key, run_experiment.py --import-key.)",
    "Install the approving key or use --strict-keys.",
    "Two cures: import the approving machine's key (run_experiment.py --import-key;",
    "and run the gate: run_experiment.py --record ... --run ...",
    "import that key (run_experiment.py --import-key;",
    "— or re-measure with a Re-Measured-By marker.",
    "embeds a live count. Re-measure the record, or run --strict-evidence.",
    "— import the approving key first (run_experiment.py --import-key)",
)

_BROKEN = False


def _env(home: pathlib.Path | None = None,
         extra: dict | None = None) -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "METODOLOJI_PEER_GATE_KEY",
                "METODOLOJI_PEER_LABEL", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    env.update(extra or {})
    return env


def _cwd(root: pathlib.Path, name: str = "other place") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _copy_fake_plugin(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    fake = (root / "it's my plugin").resolve()
    fake.mkdir(parents=True)
    for name in ("hooks", "skills", "scripts", "templates", "commands", "agents"):
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(
                src, fake / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    gitignore = ROOT / ".gitignore"
    if gitignore.is_file():
        shutil.copy2(gitignore, fake / ".gitignore")
    return (fake, fake / "scripts" / "check-plugin.sh",
            fake / "skills" / "research-experiment" / "scripts"
            / "run_experiment.py")


def _write_draft(project: pathlib.Path, rid: str,
                 marker: str | None = None) -> tuple[pathlib.Path, pathlib.Path]:
    rec = project / "docs" / "experiments" / f"{rid}.md"
    rec.parent.mkdir(parents=True, exist_ok=True)
    samples = rec.parent / rid / "raw" / "samples.jsonl"
    samples.parent.mkdir(parents=True, exist_ok=True)
    samples.write_text("\n".join(
        json.dumps({"check": f"fixture-{i}", "ok": True, "impl": "product"})
        for i in range(8)) + "\n", encoding="utf-8")
    # Pre-date the samples so a slow check-plugin invocation is not refused as stale.
    stamp = time.time() + 300
    os.utime(samples, (stamp, stamp))
    marker_line = f"- **Re-Measured-By:** {marker}\n" if marker else ""
    rec.write_text(
        f"## Experiment: {rid} — fixture\n\n"
        "- **Date:** 2026-12-23\n"
        "- **Status:** planned\n"
        "- **Record Kind:** contract\n"
        "- **Theory:** fixture\n"
        f'- **Hypothesis:** H-{rid}: "fixture_accuracy == 1.0"\n'
        "- **Measurement Metrics:** fixture_accuracy == 1.0\n"
        "- **Experiment Design:** run the fixture measurement\n"
        f"- **Code Scope:** docs/experiments/{rid}.md\n"
        "- **Lineage:** none\n"
        f"- **Raw Samples:** docs/experiments/{rid}/raw/samples.jsonl\n"
        "- **Measure:** categorical\n"
        "- **Census:** the eight fixture probes are the whole closed set\n"
        "- **Decision:** <gate writes>\n"
        "- **Gate Evidence:** <gate writes>\n"
        f"{marker_line}"
        "- **Record Schema:** metodoloji.record/v1\n\n"
        "## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** docs/experiments/{rid}.md\n"
        "- **Planned Tests:** —\n"
        "- **Known Gaps:** —\n"
        "- **Amendments:** none\n", encoding="utf-8")
    return rec, samples


def _approve(project: pathlib.Path, home: pathlib.Path, rid: str,
             key: str, marker: str | None = None) -> tuple[pathlib.Path, pathlib.Path]:
    rec, samples = _write_draft(project, rid, marker)
    proc = subprocess.run(
        [sys.executable, str(GATE), "--record", str(rec),
         "--run", MEASUREMENT],
        capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(project),
        env=_env(home=home, extra={"METODOLOJI_GATE_KEY": key}))
    if proc.returncode != 0:
        raise RuntimeError(
            f"fixture approval failed for {rid}: {proc.stdout[-300:]} "
            f"{proc.stderr[-300:]}")
    return rec, samples


def _fixture(root: pathlib.Path) -> dict:
    fake, check_script, fake_gate = _copy_fake_plugin(root)
    home = root / "home"
    (home / ".metodoloji").mkdir(parents=True)
    (home / ".metodoloji" / "gate-key").write_text(OWN_KEY + "\n",
                                                   encoding="utf-8")
    project = (root / "it's my project").resolve()
    project.mkdir()
    _approve(project, home, "E-901", PEER_KEY, marker="E-999")
    _approve(project, home, "E-902", PEER_KEY, marker="E-911")
    _approve(project, home, "E-911", PEER_KEY)
    _approve(project, home, "E-903", PEER_KEY, marker="E-912")
    _approve(project, home, "E-912", OWN_KEY)
    _approve(project, home, "E-904", PEER_KEY)
    rec, samples = _approve(project, home, "E-905", OWN_KEY)
    lines = samples.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["check"] = "changed-after-approval"
    lines[0] = json.dumps(row)
    samples.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "root": root,
        "fake_plugin": fake,
        "check_script": check_script,
        "fake_gate": fake_gate,
        "home": home,
        "project": project,
        "drifted_samples": samples,
    }


def _legacy_output(out: str) -> str:
    lines = []
    skip_drift_command = False
    for line in out.splitlines():
        if skip_drift_command:
            if line.strip().startswith("`") and "--strict-evidence" in line:
                continue
            skip_drift_command = False
        if "Key-free alternative: import the approving machine's key with `" in line:
            line = re.sub(
                r"\(Key-free alternative: import the approving machine's key with `[^`]+`\.\)",
                "(Key-free alternative: import the approving machine's key, run_experiment.py --import-key.)",
                line)
        elif "Declared re-measurement" in line and "Import the approving key with `" in line:
            line = re.sub(
                r"Import the approving key with `[^`]+` or use --strict-keys\.",
                "Install the approving key or use --strict-keys.", line)
        elif "Two cures: import the approving machine's key (`" in line:
            line = re.sub(r"\(`[^`]+`;", "(run_experiment.py --import-key;", line)
        elif "or create docs/experiments/" in line and "and run the gate: `" in line:
            line = re.sub(r"and run the gate: `[^`]+`",
                          "and run the gate: run_experiment.py --record ... --run ...",
                          line)
        elif "If approved on another machine of yours: import that key (`" in line:
            line = re.sub(r"import that key \(`[^`]+`;",
                          "import that key (run_experiment.py --import-key;", line)
        elif "then verify with `" in line:
            line = ("        key material via METODOLOJI_PEER_GATE_KEY) "
                    "— or re-measure with a Re-Measured-By marker.")
        elif ("embeds a live count. Re-measure the record, or verify under the "
              "release-gate policy:" in line):
            line = ("        embeds a live count. Re-measure the record, "
                    "or run --strict-evidence.")
            skip_drift_command = True
        lines.append(line)
    return "\n".join(lines) + ("\n" if out.endswith("\n") else "")


def _run_check_plugin(fx: dict, argv: list[str], cwd: pathlib.Path,
                      extra_env: dict | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        ["sh", str(fx["check_script"]), *argv,
         "--project-root", str(fx["project"])],
        capture_output=True, text=True, timeout=600,
        stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=fx["home"], extra=extra_env))
    out = proc.stdout + proc.stderr
    if _BROKEN:
        out = _legacy_output(out)
    return proc.returncode, out


def _entry_block(out: str, rid: str) -> str:
    lines = out.splitlines()
    marker = f"{rid}.md ->"
    for i, line in enumerate(lines):
        if marker in line and ("CROSS-MACHINE" in line
                               or "approved but --verify failed" in line):
            block = [line]
            j = i + 1
            while j < len(lines) and lines[j][:1] in (" ", "\t") and lines[j].strip():
                block.append(lines[j])
                j += 1
            return "\n".join(block)
    return ""


def _evidence_block(out: str) -> str:
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if "carry evidence that moved" in line:
            block = [line]
            j = i + 1
            while j < len(lines) and lines[j][:1] in (" ", "\t") and lines[j].strip():
                block.append(lines[j])
                j += 1
            return "\n".join(block)
    return ""


def _extract_commands(block: str) -> list[str]:
    return re.findall(r"`([^`]+)`", block)


def _expected_import(fake_gate: pathlib.Path) -> str:
    return ("METODOLOJI_PEER_GATE_KEY=<64-hex-key> python3 "
            + shlex.quote(str(fake_gate)) + " --import-key")


def _expected_verify(fake_gate: pathlib.Path, rec: pathlib.Path,
                     project: pathlib.Path, strict: bool = False) -> str:
    parts = ["python3", shlex.quote(str(fake_gate)), "--verify"]
    if strict:
        parts.append("--strict-evidence")
    parts += ["--record", shlex.quote(str(rec)),
              "--project-root", shlex.quote(str(project))]
    return " ".join(parts)


def _expected_run(fake_gate: pathlib.Path, rec: pathlib.Path,
                  project: pathlib.Path) -> str:
    return " ".join([
        "python3", shlex.quote(str(fake_gate)),
        "--record", shlex.quote(str(rec)),
        "--run", f'"{PLACEHOLDER}"',
        "--project-root", shlex.quote(str(project)),
    ])


def _broken_unquote(command: str, paths: list[pathlib.Path]) -> str:
    if not _BROKEN:
        return command
    out = command
    for path in paths:
        quoted = shlex.quote(str(path))
        if quoted != str(path):
            out = out.replace(quoted, str(path))
    return out


def _probe_cross_machine_remedies(root: pathlib.Path):
    fx = _fixture(root)
    cwd = _cwd(root, "caller place")
    rc, out = _run_check_plugin(fx, [], cwd)
    fake_gate = fx["fake_gate"]
    project = fx["project"]
    entries = {
        rid: _entry_block(out, rid)
        for rid in ("E-901", "E-902", "E-903", "E-904")
    }
    commands = {rid: _extract_commands(block)
                for rid, block in entries.items()}
    drift_commands = _extract_commands(_evidence_block(out))
    expected_import = _expected_import(fake_gate)
    expected = {
        "E-901": [
            expected_import,
            _expected_run(fake_gate,
                          project / "docs/experiments/E-999.md", project),
        ],
        "E-902": [
            expected_import,
            _expected_run(fake_gate,
                          project / "docs/experiments/E-911.md", project),
        ],
        "E-903": [expected_import],
        "E-904": [
            expected_import,
            _expected_verify(fake_gate,
                             project / "docs/experiments/E-904.md", project),
        ],
    }
    expected_drift = [
        _expected_verify(fake_gate,
                         project / "docs/experiments/E-905.md",
                         project, strict=True),
    ]
    ok = (rc != 0
          and all(entries[rid] for rid in entries)
          and all(commands[rid] == expected[rid] for rid in expected)
          and drift_commands == expected_drift
          and not any(phrase in out for phrase in LEGACY_OUTPUT)
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} commands={commands!r} drift={drift_commands!r}"


def _run_tokens(tokens: list[str], cwd: pathlib.Path, env: dict | None = None):
    return subprocess.run(
        tokens, capture_output=True, text=True, timeout=180,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=env or _env())


def _probe_commands_execute(root: pathlib.Path):
    fx = _fixture(root)
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    rc, out = _run_check_plugin(fx, [], cwd)
    fake_gate = fx["fake_gate"]
    project = fx["project"]
    home = fx["home"]
    missing_cmds = _extract_commands(_entry_block(out, "E-901"))
    markerless_cmds = _extract_commands(_entry_block(out, "E-904"))
    drift_cmds = _extract_commands(_evidence_block(out))
    if len(missing_cmds) != 2 or len(markerless_cmds) != 2 or not drift_cmds:
        return False, (f"missing commands: missing={missing_cmds!r} "
                       f"markerless={markerless_cmds!r} drift={drift_cmds!r}")
    import_cmd = missing_cmds[0]
    run_cmd = missing_cmds[1]
    verify_cmd = markerless_cmds[1]
    drift_cmd = drift_cmds[0]

    before = _run_tokens(shlex.split(verify_cmd), run_cwd, _env(home=home))
    import_exec = import_cmd.replace("<64-hex-key>", PEER_KEY)
    imported = subprocess.run(
        ["sh", "-c", import_exec], capture_output=True, text=True,
        timeout=180, stdin=subprocess.DEVNULL, cwd=str(run_cwd),
        env=_env(home=home))
    after = _run_tokens(shlex.split(verify_cmd), run_cwd, _env(home=home))
    drift = _run_tokens(shlex.split(drift_cmd), run_cwd, _env(home=home))

    rec999, _ = _write_draft(project, "E-999")
    run_tokens = shlex.split(run_cmd)
    if "--run" in run_tokens:
        idx = run_tokens.index("--run")
        if idx + 1 < len(run_tokens) and run_tokens[idx + 1] == PLACEHOLDER:
            run_tokens[idx + 1] = MEASUREMENT
    expected_run_tokens = [
        "python3", str(fake_gate), "--record", str(rec999),
        "--run", MEASUREMENT, "--project-root", str(project),
    ]
    approved = _run_tokens(run_tokens, run_cwd, _env(home=home))
    ok = (rc != 0
          and before.returncode not in (0, 127)
          and "E-904" in (before.stdout + before.stderr)
          and imported.returncode == 0
          and "peer key imported" in imported.stdout.lower()
          and (home / ".metodoloji" / "gate-keys" / "peer.key").is_file()
          and after.returncode == 0 and "VERIFIED" in after.stdout
          and drift.returncode != 0
          and ("VERDICT-DRIFT" in drift.stdout + drift.stderr
               or "EVIDENCE-DRIFT" in drift.stdout + drift.stderr)
          and run_tokens == expected_run_tokens
          and approved.returncode == 0 and "APPROVED" in approved.stdout
          and "GATE-OK-E-999" in rec999.read_text(encoding="utf-8")
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"before={before.returncode} imported={imported.returncode} "
                f"after={after.returncode} drift={drift.returncode} "
                f"approved={approved.returncode}")


def _probe_strict_keys_re_measurement(root: pathlib.Path):
    fx = _fixture(root)
    cwd = _cwd(root, "caller place")
    rc, out = _run_check_plugin(fx, ["--strict-keys"], cwd)
    fake_gate = fx["fake_gate"]
    project = fx["project"]
    existing = _extract_commands(_entry_block(out, "E-902"))
    missing = _extract_commands(_entry_block(out, "E-901"))
    markerless = _extract_commands(_entry_block(out, "E-904"))
    valid = _entry_block(out, "E-903")
    expected_import = _expected_import(fake_gate)
    expected_existing = [
        expected_import,
        _expected_run(fake_gate,
                      project / "docs/experiments/E-911.md", project),
    ]
    expected_missing = [
        expected_import,
        _expected_run(fake_gate,
                      project / "docs/experiments/E-999.md", project),
    ]
    expected_markerless = [
        expected_import,
        _expected_verify(fake_gate,
                         project / "docs/experiments/E-904.md", project),
    ]
    ok = (rc == 1
          and existing == expected_existing
          and missing == expected_missing
          and markerless == expected_markerless
          and "Re-measured by E-912 -> VERIFIED" in valid
          and _extract_commands(valid) == [expected_import]
          and not any(phrase in out for phrase in LEGACY_OUTPUT)
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} existing={existing!r} missing={missing!r} "
                f"markerless={markerless!r}")


def _write_flag_suppressing_wrapper(root: pathlib.Path) -> pathlib.Path:
    bin_dir = root / "bin dir"
    bin_dir.mkdir()
    wrapper = bin_dir / "python3"
    wrapper.write_text(
        "#!/bin/sh\n"
        "for a in \"$@\"; do\n"
        "  case \"$a\" in\n"
        "    --print-import-key-command|--print-verify-command|--print-run-command) exit 1 ;;\n"
        "  esac\n"
        "done\n"
        "exec " + shlex.quote(sys.executable) + " \"$@\"\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    return bin_dir


def _probe_fallback_commands(root: pathlib.Path):
    fx = _fixture(root)
    cwd = _cwd(root, "caller place")
    run_cwd = _cwd(root, "run place")
    bin_dir = _write_flag_suppressing_wrapper(root)
    env_extra = {"PATH": str(bin_dir) + os.pathsep
                 + os.environ.get("PATH", "")}
    rc, out = _run_check_plugin(fx, [], cwd, extra_env=env_extra)
    fake_gate = fx["fake_gate"]
    project = fx["project"]
    home = fx["home"]
    missing_cmds = _extract_commands(_entry_block(out, "E-901"))
    markerless_cmds = _extract_commands(_entry_block(out, "E-904"))
    if len(missing_cmds) != 2 or len(markerless_cmds) != 2:
        return False, (f"fallback missing commands: missing={missing_cmds!r} "
                       f"markerless={markerless_cmds!r}")
    import_cmd, run_cmd = missing_cmds
    verify_cmd = markerless_cmds[1]
    expected_import_tokens = [
        "METODOLOJI_PEER_GATE_KEY=<64-hex-key>",
        "python3", str(fake_gate), "--import-key",
    ]
    expected_verify_tokens = [
        "python3", str(fake_gate), "--verify",
        "--record", str(project / "docs/experiments/E-904.md"),
        "--project-root", str(project),
    ]
    expected_run_tokens = [
        "python3", str(fake_gate),
        "--record", str(project / "docs/experiments/E-999.md"),
        "--run", PLACEHOLDER,
        "--project-root", str(project),
    ]

    def tokens(cmd: str) -> list[str]:
        try:
            return shlex.split(cmd)
        except ValueError:
            return []

    before = _run_tokens(tokens(verify_cmd), run_cwd, _env(home=home))
    import_exec = import_cmd.replace("<64-hex-key>", PEER_KEY)
    imported = subprocess.run(
        ["sh", "-c", import_exec], capture_output=True, text=True,
        timeout=180, stdin=subprocess.DEVNULL, cwd=str(run_cwd),
        env=_env(home=home))
    after = _run_tokens(tokens(verify_cmd), run_cwd, _env(home=home))
    rec999, _ = _write_draft(project, "E-999")
    run_tokens = tokens(run_cmd)
    if "--run" in run_tokens:
        idx = run_tokens.index("--run")
        if idx + 1 < len(run_tokens) and run_tokens[idx + 1] == PLACEHOLDER:
            run_tokens[idx + 1] = MEASUREMENT
    approved = _run_tokens(run_tokens, run_cwd, _env(home=home))
    ok = (rc != 0
          and tokens(import_cmd) == expected_import_tokens
          and tokens(verify_cmd) == expected_verify_tokens
          and tokens(run_cmd) == expected_run_tokens
          and before.returncode not in (0, 127)
          and "E-904" in (before.stdout + before.stderr)
          and imported.returncode == 0
          and (home / ".metodoloji" / "gate-keys" / "peer.key").is_file()
          and after.returncode == 0 and "VERIFIED" in after.stdout
          and approved.returncode == 0 and "APPROVED" in approved.stdout
          and "GATE-OK-E-999" in rec999.read_text(encoding="utf-8")
          and not any(phrase in out for phrase in LEGACY_OUTPUT)
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"rc={rc} import={import_cmd!r} verify={verify_cmd!r} "
                f"run={run_cmd!r}")


def _probe_print_flags_spaced(root: pathlib.Path):
    fake = (root / "it's my plugin").resolve()
    script = (fake / "skills" / "research-experiment" / "scripts"
              / "run_experiment.py")
    script.parent.mkdir(parents=True)
    shutil.copyfile(GATE, script)
    shutil.copytree(
        ROOT / "hooks" / "engine", fake / "hooks" / "engine",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    project = (root / "it's my project").resolve()
    project.mkdir()
    rec = project / "docs" / "experiments" / "E-901.md"
    rec.parent.mkdir(parents=True)
    rec.write_text("## Experiment: E-901 — fixture\n", encoding="utf-8")
    cwd = _cwd(root, "caller place")
    calls = {
        "import": ["--print-import-key-command"],
        "verify": ["--print-verify-command", str(rec),
                   "--project-root", str(project)],
        "strict": ["--print-verify-command", str(rec),
                   "--strict-evidence", "--project-root", str(project)],
        "run": ["--print-run-command", str(rec),
                "--project-root", str(project)],
    }
    outputs = {}
    repeated = {}
    for key, args in calls.items():
        first = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True, text=True, timeout=120,
            stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
        second = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True, text=True, timeout=120,
            stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
        command = _broken_unquote(
            first.stdout.strip(), [script, rec, project]) \
            if first.returncode == 0 else ""
        outputs[key] = (first.returncode, command)
        repeated[key] = (first.stdout == second.stdout
                         and first.returncode == second.returncode == 0)
    expected = {
        "import": _expected_import(script),
        "verify": _expected_verify(script, rec, project),
        "strict": _expected_verify(script, rec, project, strict=True),
        "run": _expected_run(script, rec, project),
    }
    import_exec = outputs["import"][1].replace("<64-hex-key>", "c" * 64)
    isolated = root / "isolated home"
    isolated.mkdir()
    created = subprocess.run(
        ["sh", "-c", import_exec], capture_output=True, text=True,
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=_env(home=isolated)) if import_exec else None
    ok = (all(outputs[key][0] == 0 for key in calls)
          and all(outputs[key][1] == expected[key] for key in calls)
          and all(repeated.values())
          and created is not None and created.returncode == 0
          and (isolated / ".metodoloji" / "gate-keys" / "peer.key").is_file()
          and not list(cwd.iterdir()))
    return ok, (f"outputs={ {k: v[1] for k, v in outputs.items()}!r} "
                f"repeated={repeated!r}")


def _probe_determinism_sources(root: pathlib.Path):
    fake = (root / "it's my plugin").resolve()
    fake_gate = (fake / "skills" / "research-experiment" / "scripts"
                 / "run_experiment.py")
    project = (root / "it's my project").resolve()
    project.mkdir()
    rec = project / "docs" / "experiments" / "E-901.md"
    rec.parent.mkdir(parents=True)
    rec.write_text("## Experiment: E-901 — fixture\n", encoding="utf-8")
    cwd = _cwd(root, "caller place")
    spec = importlib.util.spec_from_file_location("run_experiment_e472", GATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original_self = module._SELF
    module._SELF = fake_gate
    try:
        def pair(fn):
            first = fn()
            second = fn()
            return (first, second)
        import_pair = pair(module._import_key_command)
        verify_pair = pair(lambda: module._gate_verify_command(
            str(rec), str(project)))
        strict_pair = pair(lambda: module._gate_verify_command(
            str(rec), str(project), strict_evidence=True))
        run_pair = pair(lambda: module._gate_run_command(
            str(rec), str(project)))
    finally:
        module._SELF = original_self
    rounded = {
        "import": _broken_unquote(import_pair[0], [fake_gate]),
        "verify": _broken_unquote(verify_pair[0], [fake_gate, rec, project]),
        "strict": _broken_unquote(strict_pair[0],
                                  [fake_gate, rec, project]),
        "run": _broken_unquote(run_pair[0], [fake_gate, rec, project]),
    }
    expected = {
        "import": _expected_import(fake_gate),
        "verify": _expected_verify(fake_gate, rec, project),
        "strict": _expected_verify(fake_gate, rec, project, strict=True),
        "run": _expected_run(fake_gate, rec, project),
    }
    pairs_equal = (import_pair[0] == import_pair[1]
                   and verify_pair[0] == verify_pair[1]
                   and strict_pair[0] == strict_pair[1]
                   and run_pair[0] == run_pair[1])
    plugin_src = CHECK_PLUGIN.read_text(encoding="utf-8")
    gate_src = GATE.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in plugin_src for phrase in LEGACY_OUTPUT)
    helpers = all(token in plugin_src for token in (
        "--print-import-key-command", "--print-verify-command",
        "--print-run-command", "gate_verify_cmd", "gate_run_cmd", "_sq()"))
    flags = all(token in gate_src for token in (
        "--print-import-key-command", "--print-verify-command",
        "--print-run-command", "strict_evidence: bool = False"))
    ok = (rounded == expected
          and pairs_equal
          and legacy_absent
          and helpers
          and flags
          and not list(cwd.iterdir()))
    return ok, (f"rounded={rounded!r} pairs_equal={pairs_equal} "
                f"legacy_absent={legacy_absent} helpers={helpers} flags={flags}")


PROBES = (
    _probe_cross_machine_remedies,
    _probe_commands_execute,
    _probe_strict_keys_re_measurement,
    _probe_fallback_commands,
    _probe_print_flags_spaced,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e472-provenance-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("check_plugin_provenance_and_gate_commands_root_anchoring_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
