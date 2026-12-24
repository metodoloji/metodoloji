#!/usr/bin/env python3
"""bench_record_generator_missing_story_remedy_quoting_root_anchoring — do missing --story refusals quote anchored commands?

    python3 scripts/bench/bench_record_generator_missing_story_remedy_quoting_root_anchoring.py --samples docs/experiments/E-502/raw/samples.jsonl
    python3 scripts/bench/bench_record_generator_missing_story_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the QR generator with no --story on a spaced/apostrophe project prints the exact quoted anchored create-qr-record.py command with a fillable story placeholder, preserves supplied flags and resolved --project-root, drops the legacy argparse wording, exits 2, and leaves the caller cwd empty
  2. the S generator with no --story on a spaced/apostrophe project prints the exact quoted anchored create-methodology-record.py command with a fillable story placeholder, preserves supplied flags and resolved --project-root, drops the legacy argparse wording, exits 2, and leaves the caller cwd empty
  3. substituting the placeholder and executing each printed command from another spaced cwd creates QR-007.md and S-007.md at the diagnosed roots and leaves caller cwds empty
  4. empty-string and --story= syntax are both replaced by the same single anchored placeholder command while sibling flags survive, and QR --status stays command-free without requiring --story
  5. a copied plugin at a spaced/apostrophe path quotes its own script path in both refusals and executes its printed commands; live source keeps the helper and drops the legacy parser literals; fresh generator runs stay command-free
  6. repeated missing-story refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` rewrites a copied plugin's missing-story blocks back to argparse's
legacy usage errors with no anchored command and no placeholder.

The metric is `record_generator_missing_story_remedy_quoting_root_anchoring_accuracy`.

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
QR_SCRIPT = ROOT / "scripts" / "create-qr-record.py"
S_SCRIPT = ROOT / "scripts" / "create-methodology-record.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"
FIXTURE = ROOT / "scripts" / "tests" / "fixtures" / "example-1-1-bench-in-ci.md"

THRESHOLD = (
    "record_generator_missing_story_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "the QR generator with no --story on a spaced/apostrophe project prints the exact quoted anchored create-qr-record.py command with a fillable story placeholder, preserves supplied flags and resolved --project-root, drops the legacy argparse wording, exits 2, and leaves the caller cwd empty",
    "the S generator with no --story on a spaced/apostrophe project prints the exact quoted anchored create-methodology-record.py command with a fillable story placeholder, preserves supplied flags and resolved --project-root, drops the legacy argparse wording, exits 2, and leaves the caller cwd empty",
    "substituting the placeholder and executing each printed command from another spaced cwd creates QR-007.md and S-007.md at the diagnosed roots and leaves caller cwds empty",
    "empty-string and --story= syntax are both replaced by the same single anchored placeholder command while sibling flags survive, and QR --status stays command-free without requiring --story",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in both refusals and executes its printed commands; live source keeps the helper and drops the legacy parser literals; fresh generator runs stay command-free",
    "repeated missing-story refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--story is required unless --status is given",
    "the following arguments are required: --story",
)
LEGACY_SOURCE = (
    'parser.error("--story is required unless --status is given")',
    'parser.add_argument("--story", required=True, help="Path to native story file")',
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
    plugin = (pathlib.Path(root) / "it's a record generator plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("create-qr-record.py", "create-methodology-record.py"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        if broken:
            if name == "create-qr-record.py":
                old = (
                    '    _proj = os.environ.get("OPENHANDS_PROJECT_DIR") or args.project_root\n'
                    '    project_root = Path(_proj).resolve()\n'
                    '    if not args.story:\n'
                    '        command = _missing_story_command(project_root, sys.argv[1:])\n'
                    '        print(f"❌ --story is required — run `{command}`", file=sys.stderr)\n'
                    '        sys.exit(2)\n'
                    '    story_path = Path(args.story).resolve()\n')
                new = (
                    '    if not args.story:\n'
                    '        parser.error("--story is required unless --status is given")\n'
                    '\n'
                    '    _proj = os.environ.get("OPENHANDS_PROJECT_DIR") or args.project_root\n'
                    '    project_root = Path(_proj).resolve()\n'
                    '    story_path = Path(args.story).resolve()\n')
            else:
                old_arg = '    parser.add_argument("--story", help="Path to native story file")\n'
                new_arg = '    parser.add_argument("--story", required=True, help="Path to native story file")\n'
                if old_arg not in text:
                    raise AssertionError("S generator --story argument changed; update bench control")
                text = text.replace(old_arg, new_arg, 1)
                old = (
                    '    _proj = os.environ.get("OPENHANDS_PROJECT_DIR") or args.project_root\n'
                    '    project_root = Path(_proj).resolve()\n'
                    '    if not args.story:\n'
                    '        command = _missing_story_command(project_root, sys.argv[1:])\n'
                    '        print(f"❌ --story is required — run `{command}`", file=sys.stderr)\n'
                    '        sys.exit(2)\n'
                    '    story_path = Path(args.story).resolve()\n')
                new = (
                    '    _proj = os.environ.get("OPENHANDS_PROJECT_DIR") or args.project_root\n'
                    '    project_root = Path(_proj).resolve()\n'
                    '    story_path = Path(args.story).resolve()\n')
            if old not in text:
                raise AssertionError(f"{name} missing-story block changed; update bench control")
            text = text.replace(old, new, 1)
        target = scripts / name
        target.write_text(text, encoding="utf-8")
    return plugin


def _scripts(root):
    if not _BROKEN:
        return QR_SCRIPT, S_SCRIPT
    plugin = _copy_plugin(root, True)
    return (plugin / "scripts" / "create-qr-record.py",
            plugin / "scripts" / "create-methodology-record.py")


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


def _without_story(args: list[str]) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--story":
            index += 2
            continue
        if token.startswith("--story="):
            index += 1
            continue
        out.append(token)
        index += 1
    return out


def _expected(script: pathlib.Path, project: pathlib.Path,
              parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts]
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
        r"`(python3 [^`\n]*(?:create-qr-record|create-methodology-record)\.py[^`\n]*)`",
        text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _probe_exact_qr_refusal(root):
    qr_script, _ = _scripts(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "qr cwd")
    args = [
        "--sira", "7", "--force", "--no-blackboard",
        "--project-root", str(project),
    ]
    proc = _cli(qr_script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(qr_script, project,
                         ["--story", "<story path>", *_without_root(args)])
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--sira 7" in cmds[0] and "--force" in cmds[0]
          and "--no-blackboard" in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_exact_s_refusal(root):
    _, s_script = _scripts(root)
    project = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "s cwd")
    args = [
        "--sira", "7", "--force", "--no-blackboard",
        "--project-root", str(project),
    ]
    proc = _cli(s_script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(s_script, project,
                         ["--story", "<story path>", *_without_root(args)])
    legacy = _legacy(out)
    ok = (proc.returncode == 2 and len(cmds) == 1
          and cmds[0] == expected
          and "--sira 7" in cmds[0] and "--force" in cmds[0]
          and "--no-blackboard" in cmds[0]
          and not legacy and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} "
                f"legacy={legacy} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_printed(root):
    qr_script, s_script = _scripts(root)
    cwd = _cwd(root, "exec refusal cwd")
    details = []
    all_ok = True
    for script, name, rel in (
        (qr_script, "exec qr it's project", "docs/quality/QR-007.md"),
        (s_script, "exec s it's project", "docs/development/stories/S-007.md"),
    ):
        project = (pathlib.Path(root) / name).resolve()
        project.mkdir(parents=True)
        story = project / "docs" / "development" / "stories" / "it's story.md"
        story.parent.mkdir(parents=True)
        story.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        proc = _cli(script, [
            "--sira", "7", "--no-blackboard",
            "--project-root", str(project),
        ], cwd)
        cmds = _commands(proc.stdout + proc.stderr)
        if len(cmds) != 1:
            details.append(f"{script.name}: cmds={cmds!r}")
            all_ok = False
            continue
        call_cwd = _cwd(root, "other " + script.stem + " call cwd")
        run = _run_printed(cmds[0], call_cwd, {"<story path>": str(story)})
        target = project / rel
        heading = ("# Quality Record: QR-007" if script == qr_script
                   else "# Methodology Record: S-007")
        ok = (proc.returncode == 2 and run.returncode == 0
              and target.is_file()
              and heading in target.read_text(encoding="utf-8")
              and not list(call_cwd.iterdir())
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:rc={run.returncode} target={target.is_file()}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_empty_and_equals_syntax(root):
    qr_script, s_script = _scripts(root)
    cwd = _cwd(root, "syntax cwd")
    details = []
    all_ok = True
    for script in (qr_script, s_script):
        project = (pathlib.Path(root) / ("syntax it's " + script.stem)).resolve()
        project.mkdir(parents=True)
        base_args = ["--sira", "3", "--project-root", str(project)]
        expected = _expected(
            script, project,
            ["--story", "<story path>", *_without_root(base_args)])
        for argv in (
            [*base_args, "--story", ""],
            [*base_args, "--story="],
        ):
            proc = _cli(script, argv, cwd)
            out = proc.stdout + proc.stderr
            cmds = _commands(out)
            ok = (proc.returncode == 2 and len(cmds) == 1
                  and cmds[0] == expected
                  and "--story ''" not in cmds[0]
                  and "--story=" not in cmds[0]
                  and not _legacy(out))
            all_ok = all_ok and ok
            details.append(f"{script.name}:{argv[-2:]}:rc={proc.returncode} equal={cmds == [expected]}")
    status_project = (pathlib.Path(root) / "status it's project").resolve()
    status_project.mkdir(parents=True)
    qr = status_project / "docs" / "quality" / "QR-001.md"
    qr.parent.mkdir(parents=True)
    qr.write_text(
        "# Quality Record: QR-001\n\n- **Status:** APPROVED\n",
        encoding="utf-8")
    status = _cli(qr_script, [
        "--status", str(qr), "--project-root", str(status_project),
    ], cwd)
    status_out = status.stdout + status.stderr
    status_ok = (status.returncode == 0 and "approved" in status_out.lower()
                 and "`" not in status_out and "python3" not in status_out)
    all_ok = all_ok and status_ok
    details.append(f"status_ok={status_ok} status_rc={status.returncode}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    qr_script, s_script = _scripts(root)
    cwd = _cwd(root, "copied cwd")
    details = []
    all_ok = True
    for script, rel in (
        (qr_script, "docs/quality/QR-009.md"),
        (s_script, "docs/development/stories/S-009.md"),
    ):
        project = (pathlib.Path(root) / ("copied it's " + script.stem)).resolve()
        project.mkdir(parents=True)
        story = project / "story.md"
        story.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        proc = _cli(script, [
            "--sira", "9", "--no-blackboard",
            "--project-root", str(project),
        ], cwd)
        cmds = _commands(proc.stdout + proc.stderr)
        if len(cmds) != 1:
            details.append(f"{script.name}: cmds={cmds!r}")
            all_ok = False
            continue
        script_path = str(script.resolve())
        quoted = script_path in shlex.split(cmds[0])
        call_cwd = _cwd(root, "other copied " + script.stem + " cwd")
        run = _run_printed(cmds[0], call_cwd, {"<story path>": str(story)})
        target = project / rel
        fresh_project = (pathlib.Path(root) / ("fresh it's " + script.stem)).resolve()
        fresh_project.mkdir(parents=True)
        fresh_story = fresh_project / "story.md"
        fresh_story.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        fresh = _cli(script, [
            "--story", str(fresh_story), "--no-blackboard",
            "--project-root", str(fresh_project),
        ], cwd)
        fresh_out = fresh.stdout + fresh.stderr
        benign = (fresh.returncode == 0 and "`" not in fresh_out
                  and "python3" not in fresh_out)
        ok = (proc.returncode == 2 and quoted and run.returncode == 0
              and target.is_file() and benign
              and not list(call_cwd.iterdir())
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:quoted={quoted} run={run.returncode} benign={benign}")
    qr_live = QR_SCRIPT.read_text(encoding="utf-8")
    s_live = S_SCRIPT.read_text(encoding="utf-8")
    legacy_absent = not any(literal in qr_live for literal in LEGACY_SOURCE) \
        and not any(literal in s_live for literal in LEGACY_SOURCE)
    helpers = all(token in text for token in (
        "def _missing_story_command(",
        'if not args.story:',
    ) for text in (qr_live, s_live))
    ok = all_ok and legacy_absent and helpers and not list(cwd.iterdir())
    return ok, (f"{' '.join(details)} legacy_absent={legacy_absent} "
                f"helpers={helpers} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    qr_script, s_script = _scripts(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    details = []
    all_ok = True
    for script in (qr_script, s_script):
        args_a = ["--sira", "2", "--project-root", str(project_a)]
        args_b = ["--sira", "2", "--project-root", str(project_b)]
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
        ok = (first.returncode == second.returncode == third.returncode == 2
              and first_out == second_out
              and first_out != third_out
              and isolated)
        all_ok = all_ok and ok
        details.append(f"{script.name}:equal={first_out == second_out} "
                       f"differs={first_out != third_out} isolated={isolated}")
    ok = all_ok and not list(cwd.iterdir())
    return ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


PROBES = (
    _probe_exact_qr_refusal,
    _probe_exact_s_refusal,
    _probe_execute_printed,
    _probe_empty_and_equals_syntax,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e502-record-story-"))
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
    print("record_generator_missing_story_remedy_quoting_root_anchoring_accuracy="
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
