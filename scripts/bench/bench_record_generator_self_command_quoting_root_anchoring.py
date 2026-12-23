#!/usr/bin/env python3
"""bench_record_generator_self_command_quoting_root_anchoring — do generator remedies quote anchored paths?

    python3 scripts/bench/bench_record_generator_self_command_quoting_root_anchoring.py --samples docs/experiments/E-480/raw/samples.jsonl
    python3 scripts/bench/bench_record_generator_self_command_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. QR and S generator refusals in spaced/apostrophe project and story roots print exact shlex-quoted anchored commands whose tokens match the diagnosed script, story, sira and resolved root, with the caller cwd empty
  2. the printed next-free-sira refusal commands execute from another spaced cwd and create the expected new record without touching the claimed one
  3. sync-story-qr --check on a spaced/apostrophe project prints the exact quoted anchored --apply command and executing it from another spaced cwd clears pending work and leaves a clean command-free follow-up
  4. clean generator and sync outputs stay command-free while all three live helpers quote script, arguments and root with shlex.quote and drop raw joins
  5. a copied plugin at a spaced/apostrophe path emits and executes quoted refusal and sync commands anchored at its own script paths from another spaced cwd
  6. repeated runs across two spaced/apostrophe roots are byte-identical, anchor each command at its own root, and leave caller cwds empty

`--broken` rewrites the copied generators' `_self_command` helpers back to
raw unquoted string joins.

The metric is `record_generator_self_command_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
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
SYNC_SCRIPT = ROOT / "scripts" / "sync-story-qr.py"
FIXTURE = ROOT / "scripts" / "tests" / "fixtures" / "example-1-1-bench-in-ci.md"

THRESHOLD = "record_generator_self_command_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "QR and S generator refusals in spaced/apostrophe project and story roots print exact shlex-quoted anchored commands whose tokens match the diagnosed script, story, sira and resolved root, with the caller cwd empty",
    "the printed next-free-sira refusal commands execute from another spaced cwd and create the expected new record without touching the claimed one",
    "sync-story-qr --check on a spaced/apostrophe project prints the exact quoted anchored --apply command and executing it from another spaced cwd clears pending work and leaves a clean command-free follow-up",
    "clean generator and sync outputs stay command-free while all three live helpers quote script, arguments and root with shlex.quote and drop raw joins",
    "a copied plugin at a spaced/apostrophe path emits and executes quoted refusal and sync commands anchored at its own script paths from another spaced cwd",
    "repeated runs across two spaced/apostrophe roots are byte-identical, anchor each command at its own root, and leave caller cwds empty",
)

_BROKEN = False


def _sq(text) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _expected(script, project, story, sira, *extra: str) -> str:
    return " ".join([
        "python3", shlex.quote(str(script)),
        "--story", shlex.quote(str(story)),
        "--sira", shlex.quote(str(sira)),
        *[shlex.quote(str(part)) for part in extra],
        "--project-root", shlex.quote(str(project)),
    ])


def _expected_sync(script, project, *args: str) -> str:
    return " ".join([
        "python3", shlex.quote(str(script)),
        *[shlex.quote(str(part)) for part in args],
        "--project-root", shlex.quote(str(project)),
    ])


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd(root, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _story(project, name: str = "story.md") -> pathlib.Path:
    path = pathlib.Path(project) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def _run_cli(script, argv: list[str], cwd) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv], capture_output=True, text=True,
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _first(text: str) -> str:
    found = _commands(text)
    return found[0] if len(found) == 1 else ""


def _pending_project(root, name: str = "sync it's project") -> pathlib.Path:
    project = pathlib.Path(root) / name
    stories = project / "docs" / "development" / "stories"
    quality = project / "docs" / "quality"
    stories.mkdir(parents=True, exist_ok=True)
    quality.mkdir(parents=True, exist_ok=True)
    (stories / "S-021.md").write_text(
        "# Methodology Record: S-021\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u23f3 pending | \u2014 | \u2014 |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-018.md\n",
        encoding="utf-8")
    (quality / "QR-018.md").write_text(
        "# Quality Record: QR-018\n\n- **Status:** APPROVED\n- **Story:** S-021\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u2705 passed | bench | 2026-12-03 |\n",
        encoding="utf-8")
    return project


def _build_plugin_copy(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "scripts").mkdir(parents=True)
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("create-qr-record.py", "create-methodology-record.py",
                 "sync-story-qr.py"):
        target = plugin / "scripts" / name
        source = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        if _BROKEN:
            if name == "sync-story-qr.py":
                pattern = re.compile(
                    r'    return " "\.join\(\[\n'
                    r'        "python3", shlex\.quote\(str\(Path\(__file__\)\.resolve\(\)\)\),\n'
                    r'        \*\[shlex\.quote\(str\(part\)\) for part in args\],\n'
                    r'        "--project-root", shlex\.quote\(str\(Path\(root\)\.resolve\(\)\)\),\n'
                    r'    \]\)')
                replacement = (
                    '    return " ".join([\n'
                    '        "python3", str(Path(__file__).resolve()), *args,\n'
                    '        "--project-root", str(Path(root).resolve()),\n'
                    '    ])')
            else:
                pattern = re.compile(
                    r'    return " "\.join\(\[\n'
                    r'        "python3", shlex\.quote\(str\(Path\(__file__\)\.resolve\(\)\)\),\n'
                    r'        "--story", shlex\.quote\(str\(Path\(story_path\)\.resolve\(\)\)\),\n'
                    r'        "--sira", shlex\.quote\(str\(sira\)\),\n'
                    r'        \*\[shlex\.quote\(str\(part\)\) for part in extra\],\n'
                    r'        "--project-root", shlex\.quote\(str\(Path\(project_root\)\.resolve\(\)\)\),\n'
                    r'    \]\)')
                replacement = (
                    '    return " ".join([\n'
                    '        "python3", str(Path(__file__).resolve()),\n'
                    '        "--story", str(Path(story_path).resolve()),\n'
                    '        "--sira", str(sira), *extra,\n'
                    '        "--project-root", str(Path(project_root).resolve()),\n'
                    '    ])')
            source, count = pattern.subn(replacement, source, count=1)
            if count != 1:
                raise AssertionError(f"could not rewrite {name} for --broken")
        target.write_text(source, encoding="utf-8")
    return plugin


def _scripts(root):
    if not _BROKEN:
        return QR_SCRIPT, S_SCRIPT, SYNC_SCRIPT
    plugin = _build_plugin_copy(root)
    return (plugin / "scripts" / "create-qr-record.py",
            plugin / "scripts" / "create-methodology-record.py",
            plugin / "scripts" / "sync-story-qr.py")


def _probe_exact_refusals(root):
    qr_script, s_script, _ = _scripts(root)
    cwd = _cwd(root, "exact cwd")
    details = []
    ok = True
    for script, rel, extra in (
        (qr_script, "docs/quality/QR-001.md", ("--force",)),
        (s_script, "docs/development/stories/S-001.md", ("--force",)),
    ):
        project = (pathlib.Path(root) / "first it's project").resolve()
        project.mkdir(parents=True, exist_ok=True)
        story = _story(project, "docs/development/stories/it's story.md").resolve()
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        proc = _run_cli(script, ["--story", str(story), "--sira", "1",
                                 "--project-root", str(project)], cwd)
        command = _first(proc.stderr)
        expected = _expected(script, project, story, "1", *extra)
        item_ok = (proc.returncode == 2 and command == expected
                   and (target.read_text(encoding="utf-8") == "sentinel\n")
                   and not list(cwd.iterdir()))
        ok = ok and item_ok
        details.append(f"{script.name}:rc={proc.returncode} equal={command == expected}")
        shutil.rmtree(project, ignore_errors=True)
    return ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_refusal_commands_execute(root):
    qr_script, s_script, _ = _scripts(root)
    cwd = _cwd(root, "refusal cwd")
    run_cwd = _cwd(root, "other call cwd")
    details = []
    ok = True
    for script, legacy_rel, new_rel in (
        (qr_script, "docs/development/QR-001.md", "docs/quality/QR-002.md"),
        (s_script, "docs/development/stories/S-001-gate.md",
         "docs/development/stories/S-002.md"),
    ):
        project = (pathlib.Path(root) / "exec it's project").resolve()
        project.mkdir(parents=True, exist_ok=True)
        story = _story(project, "docs/development/stories/exec it's story.md").resolve()
        legacy = project / legacy_rel
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("claimed legacy\n", encoding="utf-8")
        proc = _run_cli(script, ["--story", str(story), "--sira", "1",
                                 "--project-root", str(project)], cwd)
        command = _first(proc.stderr)
        expected = _expected(script, project, story, "2")
        run = _run_printed(command, run_cwd) if command else None
        item_ok = (proc.returncode == 2 and command == expected
                   and run is not None and run.returncode == 0
                   and (project / new_rel).is_file()
                   and legacy.read_text(encoding="utf-8") == "claimed legacy\n"
                   and not list(run_cwd.iterdir()))
        ok = ok and item_ok
        details.append(
            f"{script.name}:cmd_ok={command == expected} "
            f"run_rc={run.returncode if run else None} "
            f"created={(project / new_rel).is_file()}")
        shutil.rmtree(project, ignore_errors=True)
    return ok, " ".join(details) + (
        f" run_cwd_empty={not list(run_cwd.iterdir())}")


def _probe_sync_check_apply(root):
    _, _, sync_script = _scripts(root)
    project = _pending_project(root).resolve()
    cwd = _cwd(root, "sync cwd")
    run_cwd = _cwd(root, "sync run cwd")
    proc = _run_cli(sync_script, ["--check", "--project-root", str(project)], cwd)
    out = proc.stdout + proc.stderr
    command = _first(out)
    expected = _expected_sync(sync_script, project, "--apply")
    run = _run_printed(command, run_cwd) if command else None
    follow = _run_cli(sync_script, ["--check", "--project-root", str(project)], cwd)
    follow_out = follow.stdout + follow.stderr
    ok = (proc.returncode == 1 and command == expected
          and run is not None and run.returncode == 0
          and follow.returncode == 0
          and not _commands(follow_out)
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"check_rc={proc.returncode} equal={command == expected} "
                f"apply_rc={run.returncode if run else None} "
                f"follow_rc={follow.returncode} "
                f"follow_cmds={_commands(follow_out)!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_benign_and_source(root):
    qr_script, s_script, sync_script = _scripts(root)
    cwd = _cwd(root, "benign cwd")
    project = (pathlib.Path(root) / "benign it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    story = _story(project, "docs/development/stories/benign it's story.md").resolve()
    qr = _run_cli(qr_script, ["--story", str(story), "--sira", "7",
                              "--project-root", str(project)], cwd)
    s_proj = (pathlib.Path(root) / "benign it's s project").resolve()
    s_proj.mkdir(parents=True, exist_ok=True)
    s_story = _story(s_proj, "docs/development/stories/benign it's s-story.md").resolve()
    s = _run_cli(s_script, ["--story", str(s_story), "--sira", "7",
                            "--project-root", str(s_proj)], cwd)
    sync_project = _pending_project(root, "clean it's project").resolve()
    story_file = sync_project / "docs/development/stories/S-021.md"
    qr_file = sync_project / "docs/quality/QR-018.md"
    qr_file.write_text(
        qr_file.read_text(encoding="utf-8").replace("\u23f3 pending", "\u2705 passed"),
        encoding="utf-8")
    story_file.write_text(
        story_file.read_text(encoding="utf-8").replace("\u23f3 pending", "\u2705 passed"),
        encoding="utf-8")
    sync = _run_cli(sync_script, ["--check", "--project-root",
                                  str(sync_project)], cwd)
    clean = all(
        proc.returncode == 0
        and "`" not in (proc.stdout + proc.stderr)
        and "python3" not in (proc.stdout + proc.stderr)
        for proc in (qr, s, sync))
    source_ok = True
    for script in (qr_script, s_script, sync_script):
        text = script.read_text(encoding="utf-8")
        if "shlex.quote" not in text:
            source_ok = False
        if '"python3", str(Path(__file__).resolve())' in text:
            source_ok = False
        if '"--project-root", str(Path(' in text:
            source_ok = False
    ok = (clean and source_ok and not list(cwd.iterdir())
          and story_file.is_file())
    return ok, (f"clean={clean} source_ok={source_ok} "
                f"rcs={qr.returncode},{s.returncode},{sync.returncode} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin(root):
    plugin = _build_plugin_copy(root)
    cwd = _cwd(root, "copied cwd")
    run_cwd = _cwd(root, "copied run cwd")
    project = (pathlib.Path(root) / "copied it's project").resolve()
    project.mkdir(parents=True, exist_ok=True)
    other = (pathlib.Path(root) / "copied it's other project").resolve()
    other.mkdir(parents=True, exist_ok=True)
    qr_script = plugin / "scripts" / "create-qr-record.py"
    sync_script = plugin / "scripts" / "sync-story-qr.py"
    story = _story(project, "docs/development/stories/copied it's story.md").resolve()
    target = project / "docs" / "quality" / "QR-001.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("sentinel\n", encoding="utf-8")
    proc = _run_cli(qr_script, ["--story", str(story), "--sira", "1",
                                "--project-root", str(project)], cwd)
    command = _first(proc.stderr)
    expected = _expected(qr_script, project, story, "1", "--force")
    run = _run_printed(command, run_cwd) if command else None
    replacement_ok = (proc.returncode == 2 and command == expected
                      and run is not None and run.returncode == 0
                      and "sentinel" not in target.read_text(encoding="utf-8"))
    sync_project = _pending_project(other, "copied sync it's project").resolve()
    sync = _run_cli(sync_script, ["--check", "--project-root",
                                  str(sync_project)], cwd)
    sync_cmd = _first(sync.stdout + sync.stderr)
    expected_sync = _expected_sync(sync_script, sync_project, "--apply")
    sync_run = _run_printed(sync_cmd, run_cwd) if sync_cmd else None
    sync_ok = (sync.returncode == 1 and sync_cmd == expected_sync
               and sync_run is not None and sync_run.returncode == 0)
    ok = (replacement_ok and sync_ok
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"replacement_ok={replacement_ok} sync_ok={sync_ok} "
                f"cmd={command!r} sync_cmd={sync_cmd!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    cwd = _cwd(root, "determinism cwd")
    script = _scripts(root)[0]
    outputs = []
    roots = []
    for name in ("first it's project", "second it's project"):
        project = (pathlib.Path(root) / name).resolve()
        project.mkdir(parents=True, exist_ok=True)
        story = _story(project, "docs/development/stories/" + name + " story.md").resolve()
        target = project / "docs" / "quality" / "QR-001.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        proc = _run_cli(script, ["--story", str(story), "--sira", "1",
                                 "--project-root", str(project)], cwd)
        outputs.append(proc.stderr)
        roots.append((project, story))
    again = _run_cli(script, ["--story", str(roots[0][1]), "--sira", "1",
                              "--project-root", str(roots[0][0])], cwd)
    cmd_a = _first(outputs[0])
    cmd_b = _first(outputs[1])
    tokens_a = shlex.split(cmd_a) if cmd_a else []
    tokens_b = shlex.split(cmd_b) if cmd_b else []
    script_token = str(script.resolve())
    isolated = (str(roots[0][0]) in tokens_a and str(roots[1][0]) not in tokens_a
                and str(roots[1][0]) in tokens_b and str(roots[0][0]) not in tokens_b)
    quoted = script_token in tokens_a and script_token in tokens_b
    ok = (outputs[0] == again.stderr
          and outputs[0] != outputs[1]
          and isolated and quoted
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={outputs[0] == again.stderr} "
                f"differs={outputs[0] != outputs[1]} isolated={isolated} "
                f"quoted={quoted} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_refusals,
    _probe_refusal_commands_execute,
    _probe_sync_check_apply,
    _probe_benign_and_source,
    _probe_copied_plugin,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e480-generator-quote-"))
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
    print("record_generator_self_command_quoting_root_anchoring_accuracy="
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
