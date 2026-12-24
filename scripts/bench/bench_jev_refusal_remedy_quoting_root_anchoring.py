#!/usr/bin/env python3
"""bench_jev_refusal_remedy_quoting_root_anchoring — do Jev refusals quote runnable commands?

    python3 scripts/bench/bench_jev_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-501/raw/samples.jsonl
    python3 scripts/bench/bench_jev_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check-source with an empty --claim on a spaced/apostrophe project prints the exact quoted anchored jev.py command with a fillable claim placeholder, preserves every other flag and the resolved --project-root, drops the legacy bare wording, and leaves the caller cwd empty
  2. check-source with an invalid --source-type on a spaced/apostrophe project prints the exact quoted anchored jev.py command replacing only that value with a fillable source-type placeholder, preserves every other flag, drops the legacy bare wording, and leaves the caller cwd empty
  3. substituting the placeholders and executing the printed claim and source-type commands from another spaced cwd yields successful dry-run JSON with the expected source_type and leaves caller cwds empty
  4. all six judged commands with --json and --note-out - print exact quoted anchored jev.py commands that drop only the conflicting --note-out - pair, preserve every other flag and required argument, drop the legacy pick-one wording, and leave caller cwds empty
  5. executing the printed conflict remedy for check-source from another spaced cwd succeeds as dry-run JSON with no --note-out flag and leaves caller cwds empty
  6. a copied jev.py plugin at a spaced/apostrophe path quotes its own script path in all three refusals and executes its printed conflict remedy; live source keeps the remedy helper and drops the legacy bare lines; benign status JSON stays command-free
  7. repeated empty-claim refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's check-source and stdout-conflict refusal
blocks back to the legacy bare error lines with no anchored command.

The metric is `jev_refusal_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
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
SCRIPTS = ROOT / "hooks" / "scripts"
SCRIPT = SCRIPTS / "jev.py"

THRESHOLD = "jev_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check-source with an empty --claim on a spaced/apostrophe project prints the exact quoted anchored jev.py command with a fillable claim placeholder, preserves every other flag and the resolved --project-root, drops the legacy bare wording, and leaves the caller cwd empty",
    "check-source with an invalid --source-type on a spaced/apostrophe project prints the exact quoted anchored jev.py command replacing only that value with a fillable source-type placeholder, preserves every other flag, drops the legacy bare wording, and leaves the caller cwd empty",
    "substituting the placeholders and executing the printed claim and source-type commands from another spaced cwd yields successful dry-run JSON with the expected source_type and leaves caller cwds empty",
    "all six judged commands with --json and --note-out - print exact quoted anchored jev.py commands that drop only the conflicting --note-out - pair, preserve every other flag and required argument, drop the legacy pick-one wording, and leave caller cwds empty",
    "executing the printed conflict remedy for check-source from another spaced cwd succeeds as dry-run JSON with no --note-out flag and leaves caller cwds empty",
    "a copied jev.py plugin at a spaced/apostrophe path quotes its own script path in all three refusals and executes its printed conflict remedy; live source keeps the remedy helper and drops the legacy bare lines; benign status JSON stays command-free",
    "repeated empty-claim refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--claim and --quote must both be non-empty",
    "--source-type must be one of",
    "both write stdout; pick one",
)
LEGACY_SOURCE = (
    'print("jev: --claim and --quote must both be non-empty", file=sys.stderr)',
    'print(f"jev: --source-type must be one of {\', \'.join(_SOURCE_TYPES)}",',
    'print("jev: --json and --note-out - both write stdout; pick one",',
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE",
                "METODOLOJI_GATE_KEY"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _copy_plugin(root, broken: bool = False) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a jev plugin").resolve()
    scripts = plugin / "hooks" / "scripts"
    scripts.mkdir(parents=True)
    for name in ("jev.py", "jev_questions.py", "jev_runtime.py",
                 "resolve_config.py", "resolve_customization.py"):
        shutil.copy2(SCRIPTS / name, scripts / name)
    if (ROOT / "config.toml").is_file():
        shutil.copy2(ROOT / "config.toml", plugin / "config.toml")
    text = (scripts / "jev.py").read_text(encoding="utf-8")
    if broken:
        old_claim = (
            '    if not claim or not quote:\n'
            '        replace = {}\n'
            '        if not claim:\n'
            '            replace["--claim"] = "<claim>"\n'
            '        if not quote:\n'
            '            replace["--quote"] = "<quote>"\n'
            '        command = _remedy_command(argv, root, replace=replace)\n'
            '        print("jev: --claim and --quote are required to be non-empty — "\n'
            '              f"run `{command}`", file=sys.stderr)\n'
            '        return EXIT_USAGE\n')
        new_claim = (
            '    if not claim or not quote:\n'
            '        print("jev: --claim and --quote must both be non-empty", file=sys.stderr)\n'
            '        return EXIT_USAGE\n')
        old_type = (
            '    if args.source_type and args.source_type not in _SOURCE_TYPES:\n'
            '        command = _remedy_command(\n'
            '            argv, root, replace={"--source-type": "<source-type>"})\n'
            '        print(f"jev: --source-type {args.source_type!r} is not one of "\n'
            '              f"{\', \'.join(_SOURCE_TYPES)} — run `{command}`", file=sys.stderr)\n'
            '        return EXIT_USAGE\n')
        new_type = (
            '    if args.source_type and args.source_type not in _SOURCE_TYPES:\n'
            '        print(f"jev: --source-type must be one of {\', \'.join(_SOURCE_TYPES)}",\n'
            '              file=sys.stderr)\n'
            '        return EXIT_USAGE\n')
        old_conflict = (
            '    command = _remedy_command(\n'
            '        raw_argv, project_root, drop_value=("--note-out", "-"))\n'
            '    print("jev: --json and --note-out - both write stdout — "\n'
            '          f"run `{command}`", file=sys.stderr)\n')
        new_conflict = (
            '    print("jev: --json and --note-out - both write stdout; pick one",\n'
            '          file=sys.stderr)\n')
        for current, legacy in ((old_claim, new_claim), (old_type, new_type),
                                (old_conflict, new_conflict)):
            if current not in text:
                raise AssertionError("jev refusal block changed; update bench control")
            text = text.replace(current, legacy, 1)
    target = scripts / "jev.py"
    target.write_text(text, encoding="utf-8")
    return target


def _script(root) -> pathlib.Path:
    return _copy_plugin(root, True) if _BROKEN else SCRIPT


def _without_root(args: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for token in args:
        if skip:
            skip = False
            continue
        if token == "--project-root":
            skip = True
            continue
        if token.startswith("--project-root="):
            continue
        out.append(token)
    return out


def _without_note_out(args: list[str]) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--note-out" and index + 1 < len(args) and args[index + 1] == "-":
            index += 2
            continue
        if token == "--note-out=-":
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def _expected(script: pathlib.Path, project: pathlib.Path,
              args_without_root: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in args_without_root]
        + ["--project-root", shlex.quote(str(project.resolve()))])


def _cli(script: pathlib.Path, args: list[str],
         cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str]) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*jev\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _probe_exact_empty_claim(root):
    script = _script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "claim cwd")
    args = [
        "check-source", "--claim", "", "--quote", "a quoted passage",
        "--source-type", "docs", "--dry-run", "--json",
        "--project-root", str(project),
    ]
    proc = _cli(script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected_args = _without_root(args)
    expected_args[expected_args.index("--claim") + 1] = "<claim>"
    expected = _expected(script, project, expected_args)
    legacy = _legacy(out)
    ok = (proc.returncode == 4 and len(cmds) == 1
          and cmds[0] == expected
          and "--quote 'a quoted passage'" in cmds[0]
          and "--source-type docs" in cmds[0]
          and "--dry-run" in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_invalid_source_type(root):
    script = _script(root)
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "type cwd")
    args = [
        "check-source", "--claim", "a claim", "--quote", "a quote",
        "--source-type", "bogus", "--dry-run", "--json", "--no-cache",
        "--project-root", str(project),
    ]
    proc = _cli(script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected_args = _without_root(args)
    expected_args[expected_args.index("--source-type") + 1] = "<source-type>"
    expected = _expected(script, project, expected_args)
    legacy = _legacy(out)
    ok = (proc.returncode == 4 and len(cmds) == 1
          and cmds[0] == expected
          and "bogus" not in cmds[0]
          and "--claim 'a claim'" in cmds[0]
          and "--no-cache" in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    script = _script(root)
    cwd = _cwd(root, "exec refusal cwd")
    project_a = (pathlib.Path(root) / "exec claim it's project").resolve()
    claim_args = [
        "check-source", "--claim", "", "--quote", "a quoted passage",
        "--source-type", "docs", "--dry-run", "--json",
        "--project-root", str(project_a),
    ]
    claim_proc = _cli(script, claim_args, cwd)
    claim_cmds = _commands(claim_proc.stdout + claim_proc.stderr)
    project_b = (pathlib.Path(root) / "exec type it's project").resolve()
    type_args = [
        "check-source", "--claim", "a claim", "--quote", "a quote",
        "--source-type", "bogus", "--dry-run", "--json",
        "--project-root", str(project_b),
    ]
    type_proc = _cli(script, type_args, cwd)
    type_cmds = _commands(type_proc.stdout + type_proc.stderr)
    if len(claim_cmds) != 1 or len(type_cmds) != 1:
        return False, f"claim={claim_cmds!r} type={type_cmds!r}"
    call_cwd = _cwd(root, "other refusal call cwd")
    claim_run = _run_printed(claim_cmds[0], call_cwd, {"<claim>": "claim text"})
    type_run = _run_printed(type_cmds[0], call_cwd, {"<source-type>": "repo"})
    try:
        claim_payload = json.loads(claim_run.stdout)
        type_payload = json.loads(type_run.stdout)
    except Exception:
        claim_payload = {}
        type_payload = {}
    ok = (claim_run.returncode == 0 and type_run.returncode == 0
          and claim_payload.get("schema") == "metodoloji.jev-dry-run/v1"
          and claim_payload.get("target", {}).get("source_type") == "docs"
          and type_payload.get("schema") == "metodoloji.jev-dry-run/v1"
          and type_payload.get("target", {}).get("source_type") == "repo"
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"claim_rc={claim_run.returncode} type_rc={type_run.returncode} "
                f"claim_type={claim_payload.get('target', {}).get('source_type')!r} "
                f"type_type={type_payload.get('target', {}).get('source_type')!r} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


_COMMAND_ARGS = {
    "check-record": ["--record", "docs/experiments/E-001.md"],
    "check-story": ["--story", "docs/stories/S-001.md"],
    "review": ["--findings", "findings.json"],
    "dedupe": ["--entries", "docs/deferred-work.md"],
    "check-source": ["--claim", "a claim", "--quote", "a quote"],
    "grade": ["--cases", "cases.json"],
}


def _probe_all_conflict_commands(root):
    script = _script(root)
    project = (pathlib.Path(root) / "conflict it's project").resolve()
    cwd = _cwd(root, "conflict cwd")
    failures = []
    for command, required in _COMMAND_ARGS.items():
        args = [
            command, *required, "--json", "--note-out", "-", "--dry-run",
            "--project-root", str(project),
        ]
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        expected = _expected(script, project, _without_note_out(_without_root(args)))
        tokens = shlex.split(cmds[0]) if len(cmds) == 1 else []
        legacy = _legacy(out)
        ok = (proc.returncode == 4 and len(cmds) == 1
              and cmds[0] == expected
              and "--note-out" not in tokens and "-" not in tokens
              and "--json" in tokens and "--dry-run" in tokens
              and not legacy and "traceback" not in out.lower())
        if not ok:
            failures.append({"command": command, "rc": proc.returncode,
                             "cmds": cmds, "expected": expected,
                             "legacy": legacy})
    ok = not failures and not list(cwd.iterdir())
    return ok, (f"checked={len(_COMMAND_ARGS)} failures={failures!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_conflict_remedy(root):
    script = _script(root)
    project = (pathlib.Path(root) / "exec conflict it's project").resolve()
    cwd = _cwd(root, "exec conflict cwd")
    args = [
        "check-source", "--claim", "a claim", "--quote", "a quote",
        "--json", "--note-out", "-", "--dry-run",
        "--project-root", str(project),
    ]
    proc = _cli(script, args, cwd)
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    call_cwd = _cwd(root, "other conflict call cwd")
    run = _run_printed(cmds[0], call_cwd, {})
    try:
        payload = json.loads(run.stdout)
    except Exception:
        payload = {}
    tokens = shlex.split(cmds[0])
    ok = (proc.returncode == 4 and run.returncode == 0
          and payload.get("schema") == "metodoloji.jev-dry-run/v1"
          and "--note-out" not in tokens
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"refusal_rc={proc.returncode} run_rc={run.returncode} "
                f"schema={payload.get('schema')!r} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    plugin_script = _copy_plugin(root, _BROKEN)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    claim = _cli(plugin_script, [
        "check-source", "--claim", "", "--quote", "q", "--dry-run",
        "--project-root", str(project),
    ], cwd)
    source = _cli(plugin_script, [
        "check-source", "--claim", "c", "--quote", "q",
        "--source-type", "bogus", "--dry-run",
        "--project-root", str(project),
    ], cwd)
    conflict = _cli(plugin_script, [
        "check-source", "--claim", "c", "--quote", "q",
        "--json", "--note-out", "-", "--dry-run",
        "--project-root", str(project),
    ], cwd)
    claim_cmds = _commands(claim.stdout + claim.stderr)
    source_cmds = _commands(source.stdout + source.stderr)
    conflict_cmds = _commands(conflict.stdout + conflict.stderr)
    if len(claim_cmds) != 1 or len(source_cmds) != 1 or len(conflict_cmds) != 1:
        return False, (f"claim={claim_cmds!r} source={source_cmds!r} "
                       f"conflict={conflict_cmds!r}")
    script_path = str(plugin_script.resolve())
    quoted = all(script_path in shlex.split(cmd)
                 for cmd in (claim_cmds[0], source_cmds[0], conflict_cmds[0]))
    call_cwd = _cwd(root, "other copied cwd")
    run = _run_printed(conflict_cmds[0], call_cwd, {})
    try:
        payload = json.loads(run.stdout)
    except Exception:
        payload = {}
    live = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(literal in live for literal in LEGACY_SOURCE)
    helpers = all(token in live for token in (
        "def _remedy_command(",
        "def _stdout_conflict(",
        'replace["--claim"] = "<claim>"',
        'replace={"--source-type": "<source-type>"}',
        'drop_value=("--note-out", "-")',
    ))
    benign = _cli(SCRIPT, [
        "status", "--json", "--project-root", str(project),
    ], cwd)
    benign_out = benign.stdout + benign.stderr
    benign_clean = (benign.returncode == 0 and "`" not in benign_out
                    and "python3" not in benign_out
                    and "traceback" not in benign_out.lower())
    ok = (claim.returncode == source.returncode == conflict.returncode == 4
          and quoted and run.returncode == 0
          and payload.get("schema") == "metodoloji.jev-dry-run/v1"
          and legacy_absent and helpers and benign_clean
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rcs={claim.returncode}/{source.returncode}/{conflict.returncode} "
                f"quoted={quoted} run_rc={run.returncode} "
                f"legacy_absent={legacy_absent} helpers={helpers} "
                f"benign_clean={benign_clean} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    args_a = [
        "check-source", "--claim", "", "--quote", "q", "--dry-run",
        "--project-root", str(project_a),
    ]
    args_b = [
        "check-source", "--claim", "", "--quote", "q", "--dry-run",
        "--project-root", str(project_b),
    ]
    first = _cli(script, args_a, cwd)
    second = _cli(script, args_a, cwd)
    third = _cli(script, args_b, cwd)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmd_a = _commands(first_out)
    cmd_b = _commands(third_out)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    script_path = str(script.resolve())
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and root_a in tokens_a and root_b in tokens_b
                and root_a not in tokens_b and root_b not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 4
          and first_out == second_out
          and first_out != third_out
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_empty_claim,
    _probe_exact_invalid_source_type,
    _probe_execute_printed,
    _probe_all_conflict_commands,
    _probe_execute_conflict_remedy,
    _probe_copied_plugin_and_source,
    _probe_two_roots_deterministic,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e501-jev-remedy-"))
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
    print("jev_refusal_remedy_quoting_root_anchoring_accuracy="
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
