#!/usr/bin/env python3
"""bench_record_generator_usage_remedy_quoting_root_anchoring — do record generator usage refusals print runnable remedies?

    python3 scripts/bench/bench_record_generator_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-529/raw/samples.jsonl
    python3 scripts/bench/bench_record_generator_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an unrecognized-flag refusal on both generators preserves supplied flags in order, resolves the supplied story and spaced/apostrophe project root, drops the unknown flag, prints the exact quoted anchored command, keeps the unrecognized-arguments diagnosis, drops the bare usage block, exits 2, and leaves caller cwds empty
  2. dangling --story, --sira and --project-root values (plus QR --status) print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis, drop the bare usage block, and leave caller cwds empty
  3. invalid --sira values directly and with equals syntax print exact quoted anchored commands with a number placeholder, preserved equals-syntax root, kept invalid-int diagnosis, no bare usage block, and empty caller cwds
  4. usage refusals without --story insert a front story placeholder while QR --status suppresses the inserted story and resolves its relative path, keeping the unrecognized-arguments diagnosis and dropping the bare usage block
  5. filling the printed story placeholder and executing each command from another spaced cwd creates QR-007.md and S-007.md at the diagnosed roots and leaves caller cwds empty
  6. a copied plugin at a spaced/apostrophe path quotes its own generator path and executes its printed filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literals, keeps the missing-story helper, keeps benign fresh generation command-free, and leaves caller cwds empty
  7. repeated unknown-flag refusals across two spaced/apostrophe project roots are byte-identical per root for both generators, differ between roots, anchor each command at its own script and root, and leave caller cwds empty

`--broken` copies the generators with their top-level parsers restored to plain
`argparse.ArgumentParser`, reproducing the pre-fix bare usage blocks and
command-free refusals.

The metric is `record_generator_usage_remedy_quoting_root_anchoring_accuracy`.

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

PRODUCT_QR = '    parser = _AnchoredParser(description="Create QR record from story DoD")'
LEGACY_QR = '    parser = argparse.ArgumentParser(description="Create QR record from story DoD")'
PRODUCT_S = '    parser = _AnchoredParser(description="Create methodology story record")'
LEGACY_S = '    parser = argparse.ArgumentParser(description="Create methodology story record")'

LEGACY_PHRASES = (
    "usage: create-qr-record.py",
    "usage: create-methodology-record.py",
    "create-qr-record.py: error:",
    "create-methodology-record.py: error:",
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


def _project(root, name: str, *, with_story: bool = False):
    project = (pathlib.Path(root) / name).resolve()
    project.mkdir(parents=True, exist_ok=True)
    story = project / "docs" / "development" / "stories" / "it's story.md"
    if with_story:
        story.parent.mkdir(parents=True, exist_ok=True)
        story.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return project, story


def _copy_plugin(root, *, broken: bool) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a record generator plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name, product, legacy in (
        ("create-qr-record.py", PRODUCT_QR, LEGACY_QR),
        ("create-methodology-record.py", PRODUCT_S, LEGACY_S),
    ):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        if broken:
            if product not in text:
                raise AssertionError(
                    f"{name} parser changed; update the bench control")
            text = text.replace(product, legacy, 1)
        (scripts / name).write_text(text, encoding="utf-8")
    return plugin


def _scripts(root):
    if not _BROKEN:
        return QR_SCRIPT, S_SCRIPT
    plugin = _copy_plugin(root, broken=True)
    return (plugin / "scripts" / "create-qr-record.py",
            plugin / "scripts" / "create-methodology-record.py")


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*(?:create-qr-record|create-methodology-record)\.py[^`\n]*)`",
        text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str]):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())


def _probe_unknown_flag(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script in scripts:
        project, story = _project(root, "unknown it's " + script.stem, with_story=True)
        cwd = _cwd(root, "unknown caller it's " + script.stem)
        args = [
            "--story", str(story), "--sira", "7", "--force",
            "--no-blackboard", "--project-root", str(project), "--bogus",
        ]
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        commands = _commands(out)
        expected = _expected(script, [
            "--story", str(story.resolve()), "--sira", "7", "--force",
            "--no-blackboard", "--project-root", str(project.resolve()),
        ])
        ok = (proc.returncode == 2 and commands == [expected]
              and "unrecognized arguments: --bogus" in out
              and not _legacy(out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:rc={proc.returncode} "
                       f"exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_dangling_values(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script in scripts:
        project, story = _project(root, "dangling it's " + script.stem, with_story=True)
        cwd = _cwd(root, "dangling caller it's " + script.stem)
        story_abs = str(story.resolve())
        root_abs = str(project.resolve())
        cases = [
            (["--story", "--sira", "7", "--project-root", root_abs],
             ["--story", "<story path>", "--sira", "7",
              "--project-root", root_abs]),
            (["--story", story_abs, "--sira", "--force",
              "--project-root", root_abs],
             ["--story", story_abs, "--sira", "<number>", "--force",
              "--project-root", root_abs]),
            (["--story", story_abs, "--project-root"],
             ["--story", story_abs, "--project-root", "<project-root>"]),
        ]
        if script.name == "create-qr-record.py":
            cases.append((
                ["--story", story_abs, "--status"],
                ["--story", story_abs, "--status", "<path-or-dash>",
                 "--project-root", "<project-root>"],
            ))
        for args, parts in cases:
            proc = _cli(script, args, cwd)
            out = proc.stdout + proc.stderr
            commands = _commands(out)
            expected = _expected(script, parts)
            ok = (proc.returncode == 2 and commands == [expected]
                  and "expected one argument" in out
                  and not _legacy(out) and not list(cwd.iterdir()))
            all_ok = all_ok and ok
            details.append(f"{script.name}:exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_values(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script in scripts:
        project, story = _project(root, "invalid it's " + script.stem, with_story=True)
        cwd = _cwd(root, "invalid caller it's " + script.stem)
        story_abs = str(story.resolve())
        root_abs = str(project.resolve())
        cases = [
            (["--story", story_abs, "--sira", "nope", "--force",
              "--project-root", root_abs],
             ["--story", story_abs, "--sira", "<number>", "--force",
              "--project-root", root_abs]),
            ([f"--story={story_abs}", "--sira=nope",
              f"--project-root={root_abs}"],
             ["--story", story_abs, "--sira", "<number>",
              "--project-root", root_abs]),
        ]
        for args, parts in cases:
            proc = _cli(script, args, cwd)
            out = proc.stdout + proc.stderr
            commands = _commands(out)
            expected = _expected(script, parts)
            ok = (proc.returncode == 2 and commands == [expected]
                  and "invalid int value: 'nope'" in out
                  and not _legacy(out) and not list(cwd.iterdir()))
            all_ok = all_ok and ok
            details.append(f"{script.name}:exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_story_fallback_and_status(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script in scripts:
        project, _ = _project(root, "fallback it's " + script.stem)
        cwd = _cwd(root, "fallback caller it's " + script.stem)
        root_abs = str(project.resolve())
        args = ["--bogus", "--sira", "7", "--no-blackboard",
                "--project-root", root_abs]
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        commands = _commands(out)
        expected = _expected(script, [
            "--story", "<story path>", "--sira", "7", "--no-blackboard",
            "--project-root", root_abs,
        ])
        ok = (proc.returncode == 2 and commands == [expected]
              and "unrecognized arguments: --bogus" in out
              and not _legacy(out) and not list(cwd.iterdir()))
        only_unknown = _cli(script, ["--bogus"], cwd)
        only_out = only_unknown.stdout + only_unknown.stderr
        only_expected = _expected(script, [
            "--story", "<story path>", "--project-root", "<project-root>",
        ])
        ok = ok and (only_unknown.returncode == 2
                     and _commands(only_out) == [only_expected]
                     and not _legacy(only_out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:exact={commands == [expected]} "
                       f"only_exact={_commands(only_out) == [only_expected]}")

    qr_script = scripts[0]
    project, _ = _project(root, "status fallback it's project")
    cwd = _cwd(root, "status fallback caller it's cwd")
    relative = pathlib.Path("relative it's QR.md")
    (cwd / relative).write_text("ok\n", encoding="utf-8")
    root_abs = str(project.resolve())
    proc = _cli(qr_script, [
        "--status", str(relative), "--bogus", "--project-root", root_abs,
    ], cwd)
    out = proc.stdout + proc.stderr
    commands = _commands(out)
    expected = _expected(qr_script, [
        "--status", str((cwd / relative).resolve()),
        "--project-root", root_abs,
    ])
    status_ok = (proc.returncode == 2 and commands == [expected]
                 and "unrecognized arguments: --bogus" in out
                 and not _legacy(out))
    # The status refusal must not add a story placeholder.
    status_ok = status_ok and "--story" not in " ".join(shlex.split(expected))
    ok = all_ok and status_ok
    return ok, (" ".join(details) +
                f" status_exact={commands == [expected]} "
                f"cwd_files={sorted(p.name for p in cwd.iterdir())}")


def _probe_execute_placeholders(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script, heading, rel in (
        (scripts[0], "# Quality Record: QR-007", "docs/quality/QR-007.md"),
        (scripts[1], "# Methodology Record: S-007",
         "docs/development/stories/S-007.md"),
    ):
        project, story = _project(root, "execute it's " + script.stem,
                                  with_story=True)
        cwd = _cwd(root, "execute caller it's " + script.stem)
        proc = _cli(script, [
            "--bogus", "--sira", "7", "--no-blackboard",
            "--project-root", str(project),
        ], cwd)
        commands = _commands(proc.stdout + proc.stderr)
        call_cwd = _cwd(root, "other " + script.stem + " execute cwd")
        run = (_run_printed(commands[0], call_cwd,
                            {"<story path>": str(story.resolve())})
               if len(commands) == 1 else None)
        target = project / rel
        ok = (proc.returncode == 2 and run is not None and run.returncode == 0
              and target.is_file()
              and heading in target.read_text(encoding="utf-8")
              and not list(cwd.iterdir()) and not list(call_cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:run={None if run is None else run.returncode} "
                       f"target={target.is_file()}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    if _BROKEN:
        qr_script, s_script = _scripts(root)
    else:
        plugin = _copy_plugin(root, broken=False)
        qr_script = plugin / "scripts" / "create-qr-record.py"
        s_script = plugin / "scripts" / "create-methodology-record.py"
    scripts = (qr_script, s_script)
    details = []
    all_ok = True
    for script, heading, rel in (
        (scripts[0], "# Quality Record: QR-009", "docs/quality/QR-009.md"),
        (scripts[1], "# Methodology Record: S-009",
         "docs/development/stories/S-009.md"),
    ):
        project, story = _project(root, "copied it's " + script.stem,
                                  with_story=True)
        cwd = _cwd(root, "copied caller it's " + script.stem)
        proc = _cli(script, [
            "--bogus", "--sira", "9", "--no-blackboard",
            "--project-root", str(project),
        ], cwd)
        out = proc.stdout + proc.stderr
        commands = _commands(out)
        tokens = shlex.split(commands[0]) if len(commands) == 1 else []
        own_path = str(script.resolve()) in tokens
        run_cwd = _cwd(root, "copied execute it's " + script.stem)
        run = (_run_printed(commands[0], run_cwd,
                            {"<story path>": str(story.resolve())})
               if own_path else None)
        target = project / rel
        ok = (proc.returncode == 2 and own_path
              and run is not None and run.returncode == 0
              and target.is_file()
              and heading in target.read_text(encoding="utf-8")
              and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:own_path={own_path} "
                       f"run={None if run is None else run.returncode} "
                       f"target={target.is_file()}")

    qr_live = QR_SCRIPT.read_text(encoding="utf-8")
    s_live = S_SCRIPT.read_text(encoding="utf-8")
    qr_helper = (
        "def _usage_remedy(raw_argv: list[str]) -> str:" in qr_live
        and "class _AnchoredParser(argparse.ArgumentParser):" in qr_live
        and PRODUCT_QR in qr_live
    )
    s_helper = (
        "def _usage_remedy(raw_argv: list[str]) -> str:" in s_live
        and "class _AnchoredParser(argparse.ArgumentParser):" in s_live
        and PRODUCT_S in s_live
    )
    legacy_absent = (LEGACY_QR not in qr_live and LEGACY_S not in s_live)
    missing_helper = all(
        "def _missing_story_command(" in text for text in (qr_live, s_live))

    benign_ok = True
    benign_details = []
    for script in (QR_SCRIPT, S_SCRIPT):
        project, story = _project(root, "benign it's " + script.stem,
                                  with_story=True)
        cwd = _cwd(root, "benign caller it's " + script.stem)
        proc = _cli(script, [
            "--story", str(story), "--sira", "6", "--no-blackboard",
            "--project-root", str(project),
        ], cwd)
        out = proc.stdout + proc.stderr
        clean = (proc.returncode == 0 and "`" not in out and "python3" not in out
                 and not _commands(out) and not _legacy(out)
                 and not list(cwd.iterdir()))
        benign_ok = benign_ok and clean
        benign_details.append(f"{script.name}:benign={clean}")
    ok = (all_ok and qr_helper and s_helper and legacy_absent
          and missing_helper and benign_ok)
    return ok, (" ".join(details) + f" qr_helper={qr_helper} "
                f"s_helper={s_helper} legacy_absent={legacy_absent} "
                f"missing_helper={missing_helper} "
                + " ".join(benign_details))


def _probe_determinism(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script in scripts:
        project_a, _ = _project(root, "first usage it's " + script.stem)
        project_b, _ = _project(root, "second usage it's " + script.stem)
        cwd_a = _cwd(root, "first usage caller it's " + script.stem)
        cwd_b = _cwd(root, "second usage caller it's " + script.stem)

        def argv(project):
            return ["--sira", "2", "--project-root", str(project), "--bogus"]

        first_a = _cli(script, argv(project_a), cwd_a)
        second_a = _cli(script, argv(project_a), cwd_a)
        first_b = _cli(script, argv(project_b), cwd_b)
        out_a1 = first_a.stderr + first_a.stdout
        out_a2 = second_a.stderr + second_a.stdout
        out_b1 = first_b.stderr + first_b.stdout
        cmd_a = _commands(out_a1)
        cmd_b = _commands(out_b1)
        expected_a = _expected(script, [
            "--story", "<story path>", "--sira", "2",
            "--project-root", str(project_a.resolve()),
        ])
        expected_b = _expected(script, [
            "--story", "<story path>", "--sira", "2",
            "--project-root", str(project_b.resolve()),
        ])
        tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
        tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
        root_a = str(project_a.resolve())
        root_b = str(project_b.resolve())
        isolated = (
            str(script.resolve()) in tokens_a and str(script.resolve()) in tokens_b
            and root_a in tokens_a and root_b in tokens_b
            and root_a not in tokens_b and root_b not in tokens_a
        )
        deterministic = (
            first_a.returncode == second_a.returncode == first_b.returncode == 2
            and out_a1 == out_a2 and out_a1 != out_b1
            and cmd_a == [expected_a] and cmd_b == [expected_b]
            and isolated and not _legacy(out_a1) and not _legacy(out_b1)
            and not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())
        )
        all_ok = all_ok and deterministic
        details.append(f"{script.name}:deterministic={deterministic} "
                       f"isolated={isolated}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}"


PROBES = (
    _probe_unknown_flag,
    _probe_dangling_values,
    _probe_invalid_values,
    _probe_story_fallback_and_status,
    _probe_execute_placeholders,
    _probe_copied_plugin_and_source,
    _probe_determinism,
)

PROBE_NAMES = (
    "an unrecognized-flag refusal on both generators preserves supplied flags in order, resolves the supplied story and spaced/apostrophe project root, drops the unknown flag, prints the exact quoted anchored command, keeps the unrecognized-arguments diagnosis, drops the bare usage block, exits 2, and leaves caller cwds empty",
    "dangling --story, --sira and --project-root values (plus QR --status) print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis, drop the bare usage block, and leave caller cwds empty",
    "invalid --sira values directly and with equals syntax print exact quoted anchored commands with a number placeholder, preserved equals-syntax root, kept invalid-int diagnosis, no bare usage block, and empty caller cwds",
    "usage refusals without --story insert a front story placeholder while QR --status suppresses the inserted story and resolves its relative path, keeping the unrecognized-arguments diagnosis and dropping the bare usage block",
    "filling the printed story placeholder and executing each command from another spaced cwd creates QR-007.md and S-007.md at the diagnosed roots and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own generator path and executes its printed filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literals, keeps the missing-story helper, keeps benign fresh generation command-free, and leaves caller cwds empty",
    "repeated unknown-flag refusals across two spaced/apostrophe project roots are byte-identical per root for both generators, differ between roots, anchor each command at its own script and root, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e529-record-generator-usage-"))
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
    print("record_generator_usage_remedy_quoting_root_anchoring_accuracy="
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
