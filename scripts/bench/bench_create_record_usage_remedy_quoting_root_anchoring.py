#!/usr/bin/env python3
"""bench_create_record_usage_remedy_quoting_root_anchoring — do create-record usage refusals print runnable remedies?

    python3 scripts/bench/bench_create_record_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-526/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an unrecognized flag refusal on a spaced/apostrophe project prints the exact quoted anchored create-record command preserving supplied flags, repeated --field values, --force and the resolved project root, drops the bare usage block, and leaves the caller cwd empty
  2. dangling values for --title, --raw-samples and --field print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis, and leave the caller cwd empty
  3. invalid choices for --kind and --status-regex (including equals syntax) print exact quoted anchored commands with a kind placeholder, resolve a relative --project-root, preserve sibling fields and leave the caller cwd empty
  4. filling printed placeholders and running the command from another spaced cwd creates the IR record while the caller cwd stays empty, including a command whose --project-root placeholder must be filled
  5. a copied plugin at a spaced/apostrophe path quotes its own create-record.py in a usage refusal and executes its filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, keeps benign output command-free and keeps the E-453 missing-title refusal command-free
  6. omitted, relative and spaced/apostrophe --project-root values become a quoted placeholder or the resolved quoted root, with equals-syntax flags normalized and the exact anchored command printed
  7. repeated unknown-kind refusals across two spaced/apostrophe project roots are byte-identical per project, differ between projects, anchor each at its own resolved root, and leave caller cwds empty

`--broken` copies the script with its top-level parser restored to plain
`argparse.ArgumentParser`, reproducing the pre-fix bare usage block and
command-free refusal.

The metric is `create_record_usage_remedy_quoting_root_anchoring_accuracy`.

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

PLACEHOLDER_ROOT = "<project-root>"
PLACEHOLDER_KIND = "<kind>"
PLACEHOLDER_TITLE = "<title>"
PLACEHOLDER_SAMPLES = "<samples.jsonl>"
PLACEHOLDER_FIELD = "<NAME=VALUE>"

PRODUCT_PARSER = (
    '    ap = _AnchoredParser(description="Schema-validated methodology record CLI")'
)
LEGACY_PARSER = (
    '    ap = argparse.ArgumentParser(description="Schema-validated methodology record CLI")'
)

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _project(root, name: str) -> pathlib.Path:
    path = (pathlib.Path(root) / name).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _quote(arg) -> str:
    return shlex.quote(str(arg))


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", _quote(script.resolve())]
        + [_quote(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]*create-record\.py[^`\n]+?)`", text)]


def _legacy(text: str) -> bool:
    return ("usage: create-record.py" in text
            or "create-record.py: error:" in text)


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run(command: str, cwd: pathlib.Path):
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())


def _copied_script(root, *, broken: bool) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a copied create-record plugin").resolve()
    dest = plugin / "scripts" / "create-record.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        if PRODUCT_PARSER not in text:
            raise AssertionError("create-record parser changed; update the bench control")
        text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    dest.write_text(text, encoding="utf-8")
    return dest


def _script(root=None) -> pathlib.Path:
    if _BROKEN:
        return _copied_script(root, broken=True)
    return SCRIPT


def _expected_command(script: pathlib.Path, project: pathlib.Path,
                      parts: list[str]) -> str:
    return _expected(script, [*parts, "--project-root", str(project.resolve())])


def _ir_args(rid: str) -> list[str]:
    return [
        "--kind", "ir", "--id", rid, "--title", "readiness",
        "--field", "Research inputs=E-900",
        "--field", "Success criteria=usage remedy runs",
        "--field", "Decision=READY",
        "--field", "Next step=sprint planning",
    ]


def _probe_unknown_flag(root):
    script = _script(root)
    project = _project(root, "project it's spaced")
    cwd = _cwd(root, "caller it's cwd")
    args = [
        "--project-root", str(project), "--kind", "ir", "--id", "IR-901",
        "--title", "demo", "--field", "Research inputs=E-1",
        "--field", "Success criteria=kept", "--bogus", "--force",
    ]
    proc = _cli(script, args, cwd)
    out = proc.stderr + proc.stdout
    commands = _commands(out)
    expected = _expected_command(script, project, [
        "--kind", "ir", "--id", "IR-901", "--title", "demo",
        "--field", "Research inputs=E-1",
        "--field", "Success criteria=kept", "--force",
    ])
    ok = (proc.returncode == 2 and commands == [expected]
          and "unrecognized arguments: --bogus" in out
          and not _legacy(out) and not list(cwd.iterdir())
          and not (project / "docs").exists())
    return ok, (f"rc={proc.returncode} exact={commands == [expected]} "
                f"legacy={_legacy(out)} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_and_dangling(root):
    script = _script(root)
    project = _project(root, "dangling it's project")
    cwd = _cwd(root, "dangling caller it's cwd")
    cases = (
        (["--project-root", str(project), "--kind", "experiment",
          "--title", "--force"],
         ["--kind", "experiment", "--title", PLACEHOLDER_TITLE, "--force"]),
        (["--project-root", str(project), "--kind=experiment",
          "--id=E-950", "--title"],
         ["--kind", "experiment", "--id", "E-950", "--title", PLACEHOLDER_TITLE]),
        (["--project-root", str(project), "--kind", "ir",
          "--title", "readiness", "--raw-samples"],
         ["--kind", "ir", "--title", "readiness",
          "--raw-samples", PLACEHOLDER_SAMPLES]),
        (["--project-root", str(project), "--kind", "ir",
          "--field", "--force"],
         ["--kind", "ir", "--field", PLACEHOLDER_FIELD, "--force"]),
    )
    details = []
    all_ok = True
    for args, parts in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected_command(script, project, parts)
        ok = (proc.returncode == 2 and commands == [expected]
              and "expected one argument" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_choices(root):
    script = _script(root)
    project = _project(root, "relative it's project")
    cwd = project / "nested caller"
    cwd.mkdir(parents=True, exist_ok=True)
    cases = (
        (["--project-root", "..", "--kind", "galaxy", "--id", "E-950",
          "--title", "demo", "--field", "Status=planned",
          "--field", "Status=completed"],
         ["--kind", PLACEHOLDER_KIND, "--id", "E-950", "--title", "demo",
          "--field", "Status=planned", "--field", "Status=completed"]),
        (["--project-root", "..", "--status-regex=galaxy", "--force"],
         ["--status-regex", PLACEHOLDER_KIND, "--force"]),
        (["--project-root=..", "--kind=galaxy", "--title=demo"],
         ["--kind", PLACEHOLDER_KIND, "--title", "demo"]),
    )
    details = []
    all_ok = True
    for args, parts in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected_command(script, project, parts)
        ok = (proc.returncode == 2 and commands == [expected]
              and "invalid choice" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_placeholders(root):
    script = _script(root)
    project = _project(root, "filled it's project")
    project2 = _project(root, "root placeholder it's project")
    cwd = _cwd(root, "execute it's cwd")
    cwd2 = _cwd(root, "execute second it's cwd")

    first = _cli(script, [
        "--project-root", str(project), *_ir_args("IR-901"), "--bogus",
    ], cwd)
    out1 = first.stderr + first.stdout
    commands1 = _commands(out1)
    run1 = _run(commands1[0], cwd) if len(commands1) == 1 else None
    first_ok = (
        first.returncode == 2 and len(commands1) == 1
        and run1 is not None and run1.returncode == 0
        and (project / "docs" / "development" / "IR-901.md").is_file()
        and not list(cwd.iterdir())
    )

    second = _cli(script, [*_ir_args("IR-902"), "--bogus"], cwd)
    out2 = second.stderr + second.stdout
    commands2 = _commands(out2)
    filled = ""
    if len(commands2) == 1:
        filled = commands2[0].replace(
            _quote(PLACEHOLDER_ROOT), _quote(str(project2)))
    run2 = _run(filled, cwd2) if filled else None
    second_ok = (
        second.returncode == 2 and len(commands2) == 1
        and _quote(PLACEHOLDER_ROOT) in commands2[0]
        and run2 is not None and run2.returncode == 0
        and (project2 / "docs" / "development" / "IR-902.md").is_file()
        and not list(cwd2.iterdir())
    )
    ok = first_ok and second_ok
    return ok, (f"first={first_ok} second={second_ok} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(cwd2.iterdir())}")


def _probe_copied_plugin(root):
    copied = _copied_script(root, broken=_BROKEN)
    cwd = _cwd(root, "copied caller it's cwd")
    refusal = _cli(copied, ["--status-regex", "galaxy"], cwd)
    out = refusal.stderr + refusal.stdout
    commands = _commands(out)
    expected = _expected(copied, [
        "--status-regex", PLACEHOLDER_KIND,
        "--project-root", PLACEHOLDER_ROOT,
    ])
    quoted = (refusal.returncode == 2 and commands == [expected]
              and "invalid choice" in out and not _legacy(out)
              and not list(cwd.iterdir()))

    executed = False
    if len(commands) == 1:
        filled = (commands[0]
                  .replace(_quote(PLACEHOLDER_KIND), _quote("experiment"))
                  .replace(_quote(PLACEHOLDER_ROOT), _quote(str(root))))
        run_cwd = _cwd(root, "copied execute it's cwd")
        run = _run(filled, run_cwd)
        executed = (run.returncode == 0 and "planned" in run.stdout
                    and not list(run_cwd.iterdir()))

    live = SCRIPT.read_text(encoding="utf-8")
    helper = (
        "class _AnchoredParser(argparse.ArgumentParser):" in live
        and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
        and PRODUCT_PARSER in live
    )
    legacy_absent = LEGACY_PARSER not in live

    benign = _cli(copied, ["--status-regex", "experiment"], cwd)
    clean = (benign.returncode == 0
             and "`" not in benign.stdout + benign.stderr
             and not _commands(benign.stdout + benign.stderr)
             and not list(cwd.iterdir()))

    project = _project(root, "missing title project")
    missing = _cli(copied, [
        "--project-root", str(project), "--kind", "experiment",
        "--id", "E-912", "--title", " ",
    ], cwd)
    missing_quiet = (
        missing.returncode == 2 and "--title is required" in missing.stderr
        and not _commands(missing.stdout + missing.stderr)
    )

    ok = (quoted and executed and helper and legacy_absent and clean
          and missing_quiet and not list(cwd.iterdir()))
    return ok, (f"quoted={quoted} executed={executed} helper={helper} "
                f"legacy_absent={legacy_absent} clean={clean} "
                f"missing_quiet={missing_quiet}")


def _probe_project_root_forms(root):
    script = _script(root)
    project = _project(root, "project with space and it's")
    cwd = project / "sub dir"
    cwd.mkdir(parents=True, exist_ok=True)
    cases = (
        (["--kind", "galaxy"], cwd,
         ["--kind", PLACEHOLDER_KIND, "--project-root", PLACEHOLDER_ROOT], False),
        (["--project-root", "..", "--kind=galaxy", "--title=demo"], cwd,
         ["--kind", PLACEHOLDER_KIND, "--title", "demo",
          "--project-root", str(project.resolve())], True),
        (["--project-root", str(project), "--status-regex=galaxy"], cwd,
         ["--status-regex", PLACEHOLDER_KIND,
          "--project-root", str(project.resolve())], True),
    )
    details = []
    all_ok = True
    for args, run_cwd, parts, has_concrete_root in cases:
        proc = _cli(script, args, run_cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        if has_concrete_root:
            expected = _expected(script, parts)
        else:
            expected = _expected(script, [
                "--kind", PLACEHOLDER_KIND,
                "--project-root", PLACEHOLDER_ROOT,
            ])
        ok = (proc.returncode == 2 and commands == [expected]
              and not _legacy(out) and not list(run_cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_determinism(root):
    script = _script(root)
    project_a = _project(root, "first usage it's project")
    project_b = _project(root, "second usage it's project")
    cwd_a = _cwd(root, "first usage it's cwd")
    cwd_b = _cwd(root, "second usage it's cwd")

    def argv(project):
        return ["--project-root", str(project), "--kind", "galaxy",
                "--id", "E-999"]

    first_a = _cli(script, argv(project_a), cwd_a)
    second_a = _cli(script, argv(project_a), cwd_a)
    first_b = _cli(script, argv(project_b), cwd_b)
    out_a1 = first_a.stderr + first_a.stdout
    out_a2 = second_a.stderr + second_a.stdout
    out_b1 = first_b.stderr + first_b.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    expected_a = _expected_command(script, project_a, [
        "--kind", PLACEHOLDER_KIND, "--id", "E-999"])
    expected_b = _expected_command(script, project_b, [
        "--kind", PLACEHOLDER_KIND, "--id", "E-999"])
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (
        str(project_a.resolve()) in tokens_a
        and str(project_b.resolve()) not in tokens_a
        and str(project_b.resolve()) in tokens_b
        and str(project_a.resolve()) not in tokens_b
        and not _legacy(out_a1) and not _legacy(out_b1)
    )
    deterministic = (
        first_a.returncode == second_a.returncode == first_b.returncode == 2
        and out_a1 == out_a2 and out_a1 != out_b1
        and cmd_a == [expected_a] and cmd_b == [expected_b]
        and isolated
        and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())
    )
    return deterministic, (
        f"deterministic={deterministic} isolated={isolated} "
        f"cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (
    _probe_unknown_flag,
    _probe_missing_and_dangling,
    _probe_invalid_choices,
    _probe_execute_placeholders,
    _probe_copied_plugin,
    _probe_project_root_forms,
    _probe_determinism,
)

PROBE_NAMES = (
    "an unrecognized flag refusal on a spaced/apostrophe project prints the exact quoted anchored create-record command preserving supplied flags, repeated --field values, --force and the resolved project root, drops the bare usage block, and leaves the caller cwd empty",
    "dangling values for --title, --raw-samples and --field print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis, and leave the caller cwd empty",
    "invalid choices for --kind and --status-regex (including equals syntax) print exact quoted anchored commands with a kind placeholder, resolve a relative --project-root, preserve sibling fields and leave the caller cwd empty",
    "filling printed placeholders and running the command from another spaced cwd creates the IR record while the caller cwd stays empty, including a command whose --project-root placeholder must be filled",
    "a copied plugin at a spaced/apostrophe path quotes its own create-record.py in a usage refusal and executes its filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, keeps benign output command-free and keeps the E-453 missing-title refusal command-free",
    "omitted, relative and spaced/apostrophe --project-root values become a quoted placeholder or the resolved quoted root, with equals-syntax flags normalized and the exact anchored command printed",
    "repeated unknown-kind refusals across two spaced/apostrophe project roots are byte-identical per project, differ between projects, anchor each at its own resolved root, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e526-create-record-usage-"))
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
    print("create_record_usage_remedy_quoting_root_anchoring_accuracy="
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
