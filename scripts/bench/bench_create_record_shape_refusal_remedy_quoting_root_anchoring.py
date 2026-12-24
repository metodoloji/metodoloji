#!/usr/bin/env python3
"""bench_create_record_shape_refusal_remedy_quoting_root_anchoring — do malformed id/field refusals quote runnable commands?

    python3 scripts/bench/bench_create_record_shape_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-499/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_shape_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a malformed --id on a spaced/apostrophe project prints the exact quoted anchored create-record.py command with the kind's id placeholder, preserves every other flag, drops the legacy bare wording, and leaves the caller cwd empty
  2. a malformed --field on a spaced/apostrophe project prints the exact quoted anchored create-record.py command replacing only that field value with NAME=VALUE, preserves other valid fields and flags, drops the legacy bare wording, and leaves the caller cwd empty
  3. substituting the id placeholder and executing the printed malformed-id command from another spaced cwd creates the record at the diagnosed root with the resolved root, and leaves caller cwds empty
  4. substituting the field placeholder and executing the printed malformed-field command from another spaced cwd creates the record carrying the valid custom field and the preserved sibling field, and leaves caller cwds empty
  5. a copied create-record.py at a spaced/apostrophe plugin path quotes its own script path in both refusals and executes the printed malformed-id command; live source keeps the placeholder helper and drops the legacy bare lines; a successful non-gate record generation stays command-free
  6. repeated malformed-id refusals across two spaced/apostrophe roots are byte-identical per root, anchor the command at each own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied script's malformed --id and --field refusal
blocks back to the legacy bare error lines with no anchored command and no
placeholder.

The metric is `create_record_shape_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "create-record.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"

THRESHOLD = "create_record_shape_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a malformed --id on a spaced/apostrophe project prints the exact quoted anchored create-record.py command with the kind's id placeholder, preserves every other flag, drops the legacy bare wording, and leaves the caller cwd empty",
    "a malformed --field on a spaced/apostrophe project prints the exact quoted anchored create-record.py command replacing only that field value with NAME=VALUE, preserves other valid fields and flags, drops the legacy bare wording, and leaves the caller cwd empty",
    "substituting the id placeholder and executing the printed malformed-id command from another spaced cwd creates the record at the diagnosed root with the resolved root, and leaves caller cwds empty",
    "substituting the field placeholder and executing the printed malformed-field command from another spaced cwd creates the record carrying the valid custom field and the preserved sibling field, and leaves caller cwds empty",
    "a copied create-record.py at a spaced/apostrophe plugin path quotes its own script path in both refusals and executes the printed malformed-id command; live source keeps the placeholder helper and drops the legacy bare lines; a successful non-gate record generation stays command-free",
    "repeated malformed-id refusals across two spaced/apostrophe roots are byte-identical per root, anchor the command at each own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--id must look like",
    "--field must be NAME=VALUE",
)
LEGACY_SOURCE = (
    'print(f"ERROR: --id must look like {spec[\'prefix\']}-<number>", file=sys.stderr)',
    'print(f"ERROR: --field must be NAME=VALUE, got {raw!r}", file=sys.stderr)',
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _copy_plugin(root, broken: bool = False) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a record plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        old_id = (
            '        command = self_command(\n'
            '            root, _placehold_arg(sys.argv[1:], "--id",\n'
            '                                 f"{spec[\'prefix\']}-<number>"))\n'
            '        print(f"ERROR: --id {args.id!r} is not {spec[\'prefix\']}-<number> — "\n'
            '              f"run `{command}`", file=sys.stderr)\n')
        new_id = (
            '        print(f"ERROR: --id must look like {spec[\'prefix\']}-<number>", file=sys.stderr)\n')
        old_field = (
            '            command = self_command(\n'
            '                root, _placehold_arg(sys.argv[1:], "--field", "NAME=VALUE",\n'
            '                                     occurrence=field_index))\n'
            '            print(f"ERROR: --field {raw!r} is not NAME=VALUE — "\n'
            '                  f"run `{command}`", file=sys.stderr)\n')
        new_field = (
            '            print(f"ERROR: --field must be NAME=VALUE, got {raw!r}", file=sys.stderr)\n')
        for current, legacy in ((old_id, new_id), (old_field, new_field)):
            if current not in text:
                raise AssertionError("create-record refusal block changed; update bench control")
            text = text.replace(current, legacy, 1)
    target = scripts / "create-record.py"
    target.write_text(text, encoding="utf-8")
    return target


def _script(root) -> pathlib.Path:
    return _copy_plugin(root, True) if _BROKEN else SCRIPT


def _experiment_args(project, rid="E-901", *, title="demo",
                     extra_field: str | None = None) -> list[str]:
    args = [
        "--project-root", str(project), "--kind", "experiment", "--id", rid,
        "--title", title, "--theory", "closed fixture",
        "--hypothesis", f'H-{rid.split("-")[-1] if rid.startswith("E-") else "901"}: "x >= 0.90"',
        "--metrics", "x >= 0.90", "--design", "run the bench",
        "--scope", "src/**", "--lineage", "none",
        "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl",
    ]
    if extra_field is not None:
        args += ["--field", extra_field]
    return args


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


def _expected(script: pathlib.Path, project: pathlib.Path,
              args_without_root: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in args_without_root]
        + ["--project-root", shlex.quote(str(project.resolve()))])


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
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
        r"`(python3 [^`\n]*create-record\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _probe_exact_id(root):
    script = _script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "id cwd")
    args = _experiment_args(project, "bad-id")
    proc = _cli(script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    args_no_root = _without_root(args)
    id_index = args_no_root.index("--id") + 1
    args_no_root[id_index] = "E-<number>"
    expected = _expected(script, project, args_no_root)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--title demo" in cmds[0]
          and "--project-root" in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_field(root):
    script = _script(root)
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "field cwd")
    args = _experiment_args(project, "E-902", extra_field="Owner=ops")
    args += ["--field", "broken-field"]
    proc = _cli(script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    args_no_root = _without_root(args)
    bad_index = len(args_no_root) - 1
    args_no_root[bad_index] = "NAME=VALUE"
    expected = _expected(script, project, args_no_root)
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "Owner=ops" in cmds[0]
          and "NAME=VALUE" in cmds[0]
          and "broken-field" not in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_id(root):
    script = _script(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec id cwd")
    proc = _cli(script, _experiment_args(project, "bad-id"), cwd)
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    call_cwd = _cwd(root, "other id call cwd")
    run = _run_printed(cmds[0], call_cwd, {"E-<number>": "E-903"})
    record = project / "docs" / "experiments" / "E-903.md"
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    ok = (run.returncode == 0 and record.is_file()
          and "## Experiment: E-903" in text
          and "metodoloji.record/v1" in text
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"run_rc={run.returncode} record={record.is_file()} "
                f"cwd_empty={not list(call_cwd.iterdir())} err={run.stderr[:120]!r}")


def _probe_execute_field(root):
    script = _script(root)
    project = (pathlib.Path(root) / "exec field it's project").resolve()
    cwd = _cwd(root, "exec field cwd")
    args = _experiment_args(project, "E-904", extra_field="Owner=ops")
    args += ["--field", "broken-field"]
    proc = _cli(script, args, cwd)
    cmds = _commands(proc.stdout + proc.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    call_cwd = _cwd(root, "other field call cwd")
    run = _run_printed(cmds[0], call_cwd, {"NAME=VALUE": "Reviewer=alice"})
    record = project / "docs" / "experiments" / "E-904.md"
    text = record.read_text(encoding="utf-8") if record.is_file() else ""
    ok = (run.returncode == 0 and record.is_file()
          and "- **Owner:** ops" in text
          and "- **Reviewer:** alice" in text
          and "broken-field" not in text
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"run_rc={run.returncode} record={record.is_file()} "
                f"owner={'- **Owner:** ops' in text} "
                f"reviewer={'- **Reviewer:** alice' in text} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    plugin_script = _copy_plugin(root, _BROKEN)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    cwd = _cwd(root, "copied cwd")
    id_proc = _cli(plugin_script, _experiment_args(project, "bad-id"), cwd)
    id_cmds = _commands(id_proc.stdout + id_proc.stderr)
    field_args = _experiment_args(project, "E-905", extra_field="Owner=ops")
    field_args += ["--field", "bad"]
    field_proc = _cli(plugin_script, field_args, cwd)
    field_cmds = _commands(field_proc.stdout + field_proc.stderr)
    if len(id_cmds) != 1 or len(field_cmds) != 1:
        return False, f"id={id_cmds!r} field={field_cmds!r}"
    script_path = str(plugin_script.resolve())
    call_cwd = _cwd(root, "other copied cwd")
    run = _run_printed(id_cmds[0], call_cwd, {"E-<number>": "E-906"})
    record = project / "docs" / "experiments" / "E-906.md"
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(phrase in source for phrase in LEGACY_SOURCE)
    helpers = all(token in source for token in (
        "def _placehold_arg(",
        '_placehold_arg(sys.argv[1:], "--id"',
        '_placehold_arg(sys.argv[1:], "--field", "NAME=VALUE"',
    ))
    ir_args = [
        "--project-root", str(project), "--kind", "ir", "--id", "IR-020",
        "--title", "readiness", "--field", "Research inputs=E-901",
        "--field", "Success criteria=command free",
        "--field", "Decision=READY", "--field", "Next step=planning",
    ]
    ir = _cli(plugin_script, ir_args, cwd)
    ir_out = ir.stdout + ir.stderr
    benign = (ir.returncode == 0 and "`" not in ir_out
              and "python3" not in ir_out)
    ok = (id_proc.returncode == 2 and field_proc.returncode == 2
          and script_path in shlex.split(id_cmds[0])
          and script_path in shlex.split(field_cmds[0])
          and run.returncode == 0 and record.is_file()
          and legacy_absent and helpers and benign
          and not list(call_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"id_rc={id_proc.returncode} field_rc={field_proc.returncode} "
                f"script_quoted={script_path in shlex.split(id_cmds[0])} "
                f"run_rc={run.returncode} legacy_absent={legacy_absent} "
                f"helpers={helpers} benign={benign} "
                f"cwd_empty={not list(call_cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    first = _cli(script, _experiment_args(project_a, "bad-id"), cwd)
    second = _cli(script, _experiment_args(project_a, "bad-id"), cwd)
    third = _cli(script, _experiment_args(project_b, "bad-id"), cwd)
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
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out
          and first_out != third_out
          and isolated
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_out == second_out} "
                f"differs={first_out != third_out} isolated={isolated} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_id,
    _probe_exact_field,
    _probe_execute_id,
    _probe_execute_field,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e499-create-shape-"))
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
    print("create_record_shape_refusal_remedy_quoting_root_anchoring_accuracy="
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
