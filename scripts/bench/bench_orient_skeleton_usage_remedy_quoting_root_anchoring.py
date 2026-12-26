#!/usr/bin/env python3
"""bench_orient_skeleton_usage_remedy_quoting_root_anchoring — do orient/skeleton usage refusals print runnable remedies?

    python3 scripts/bench/bench_orient_skeleton_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-530/raw/samples.jsonl
    python3 scripts/bench/bench_orient_skeleton_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an unrecognized-flag refusal on both hooks scripts keeps the supplied action/--json flags and resolved spaced/apostrophe root, drops the unknown flag, prints the exact quoted anchored command, keeps the unrecognized-arguments diagnosis, drops the bare usage block, exits 2, and leaves caller cwds empty
  2. dangling --project-root and -p values on both scripts print exact quoted anchored commands with a fillable project-root placeholder, preserve sibling flags in order, keep the expected-one-argument diagnosis, drop the bare usage block, and leave caller cwds empty
  3. equals-syntax --project-root values relative to a spaced/apostrophe caller cwd resolve to the absolute project path in both exact quoted anchored commands while caller cwds stay empty
  4. conflicting skeleton actions keep the first supplied action, drop later actions, preserve --force/--json and the resolved root, print the exact quoted anchored command, keep the mutually-exclusive diagnosis, drop the bare usage block, and leave caller cwds empty
  5. filling the printed project-root placeholder and executing each printed command from another spaced cwd gives orient JSON naming the diagnosed project and installs the skeleton marker into the skeleton target while every caller cwd stays empty
  6. a copied plugin at a spaced/apostrophe path quotes its own orient/skeleton script path and executes each printed command; live source keeps the anchored parser and remedy helpers, drops the legacy parser literals, keeps existing install/board helpers, leaves help and probe-paths output free of anchored error remedies, and leaves caller cwds empty
  7. repeated unknown-flag refusals across two spaced/apostrophe project roots are byte-identical per root for both scripts, differ between roots, anchor each command at its own script and root, and leave caller cwds empty

`--broken` copies the hooks scripts with their top-level parsers restored to
plain `argparse.ArgumentParser`, reproducing the pre-fix bare usage blocks and
command-free refusals.

The metric is `orient_skeleton_usage_remedy_quoting_root_anchoring_accuracy`.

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
ORIENT = ROOT / "hooks" / "scripts" / "orient.py"
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
ENGINE = ROOT / "hooks" / "engine" / "modules"

PRODUCT_PARSER = "    parser = _AnchoredParser(\n"
LEGACY_PARSER = "    parser = argparse.ArgumentParser(\n"

LEGACY_PHRASES = (
    "usage: orient.py",
    "usage: skeleton.py",
    "orient.py: error:",
    "skeleton.py: error:",
)

_BROKEN = False


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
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


def _copy_plugin(root, *, broken: bool) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's an orient and skeleton plugin").resolve()
    scripts = plugin / "hooks" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        ENGINE, plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ROOT / "hooks" / "scripts" / "resolve_config.py",
                 scripts / "resolve_config.py")
    for config_name in ("config.toml", "config.user.toml"):
        config_path = ROOT / config_name
        if config_path.is_file():
            shutil.copy2(config_path, plugin / config_name)
    shutil.copytree(ROOT / "templates", plugin / "templates")
    help_csv = ROOT / "skills" / "help" / "references" / "help.csv"
    if help_csv.is_file():
        target = plugin / "skills" / "help" / "references" / "help.csv"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(help_csv, target)
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        target = plugin / ".claude-plugin" / "plugin.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)
    for name in ("orient.py", "skeleton.py"):
        text = (ROOT / "hooks" / "scripts" / name).read_text(encoding="utf-8")
        if PRODUCT_PARSER not in text:
            raise AssertionError(f"{name} parser changed; update the bench control")
        if broken:
            text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
        (scripts / name).write_text(text, encoding="utf-8")
    return plugin


def _scripts(root):
    if not _BROKEN:
        return ORIENT, SKELETON
    plugin = _copy_plugin(root, broken=True)
    return (plugin / "hooks" / "scripts" / "orient.py",
            plugin / "hooks" / "scripts" / "skeleton.py")


def _expected(script: pathlib.Path, parts: list[str]) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts])


def _commands(text: str, script: pathlib.Path) -> list[str]:
    pattern = (r"`(python3 [^`\n]*" + re.escape(script.name)
               + r"[^`\n]*)`")
    return [m.rstrip("`.,;") for m in re.findall(pattern, text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path,
         root: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env(root))


def _run_printed(command: str, cwd: pathlib.Path, root: pathlib.Path,
                 replacements: dict[str, str] | None = None):
    tokens = shlex.split(command)
    if replacements:
        tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env(root))


def _probe_unknown_flag(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script, supplied in (
        (scripts[0], ["--json"]),
        (scripts[1], ["--install", "--json"]),
    ):
        project = _project(root, "unknown it's " + script.stem)
        cwd = _cwd(root, "unknown caller it's " + script.stem)
        args = [*supplied, "--project-root", str(project), "--bogus"]
        proc = _cli(script, args, cwd, root)
        out = proc.stdout + proc.stderr
        commands = _commands(out, script)
        expected = _expected(script, [
            *supplied, "--project-root", str(project.resolve()),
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
    for script, base in (
        (scripts[0], ["--json"]),
        (scripts[1], ["--status", "--json"]),
    ):
        cwd = _cwd(root, "dangling caller it's " + script.stem)
        cases = [
            [*base, "--project-root"],
            [*base, "-p"],
        ]
        for args in cases:
            proc = _cli(script, args, cwd, root)
            out = proc.stdout + proc.stderr
            commands = _commands(out, script)
            expected = _expected(script, [
                *base, "--project-root", "<project-root>",
            ])
            ok = (proc.returncode == 2 and commands == [expected]
                  and "expected one argument" in out
                  and not _legacy(out) and not list(cwd.iterdir()))
            all_ok = all_ok and ok
            details.append(f"{script.name}:exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_equals_relative_root(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script, action_flags in (
        (scripts[0], ["--json"]),
        (scripts[1], ["--status", "--json"]),
    ):
        project = _project(root, "relative it's " + script.stem)
        cwd = _cwd(root, "equals caller it's " + script.stem)
        relative = os.path.relpath(project, cwd)
        args = [*action_flags, f"--project-root={relative}", "--bogus"]
        proc = _cli(script, args, cwd, root)
        out = proc.stdout + proc.stderr
        commands = _commands(out, script)
        expected = _expected(script, [
            *action_flags, "--project-root", str(project.resolve()),
        ])
        ok = (proc.returncode == 2 and commands == [expected]
              and "unrecognized arguments: --bogus" in out
              and not _legacy(out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{script.name}:exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_skeleton_conflict(root):
    skeleton = _scripts(root)[1]
    project = _project(root, "conflict it's project")
    cwd = _cwd(root, "conflict caller it's cwd")
    cases = [
        (["--status", "--install", "--json", "--project-root", str(project)],
         ["--status", "--json", "--project-root", str(project.resolve())]),
        (["--force", "--install", "--status", "--project-root", str(project)],
         ["--force", "--install", "--project-root", str(project.resolve())]),
    ]
    details = []
    all_ok = True
    for args, expected_parts in cases:
        proc = _cli(skeleton, args, cwd, root)
        out = proc.stdout + proc.stderr
        commands = _commands(out, skeleton)
        expected = _expected(skeleton, expected_parts)
        ok = (proc.returncode == 2 and commands == [expected]
              and "not allowed with argument" in out
              and not _legacy(out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"exact={commands == [expected]} "
                       f"legacy={_legacy(out)}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_printed(root):
    scripts = _scripts(root)
    details = []
    all_ok = True

    orient = scripts[0]
    project = _project(root, "execute orient it's project")
    cwd = _cwd(root, "execute orient caller it's cwd")
    proc = _cli(orient, ["--json", "--project-root", str(project), "--bogus"],
                cwd, root)
    commands = _commands(proc.stdout + proc.stderr, orient)
    exec_cwd = _cwd(root, "execute orient other cwd")
    run = (_run_printed(commands[0], exec_cwd, root)
           if len(commands) == 1 else None)
    digest = {}
    if run is not None and run.returncode == 0:
        try:
            digest = json.loads(run.stdout)
        except ValueError:
            digest = {}
    ok = (proc.returncode == 2 and run is not None and run.returncode == 0
          and digest.get("project_root") == str(project.resolve())
          and not list(cwd.iterdir()) and not list(exec_cwd.iterdir()))
    all_ok = all_ok and ok
    details.append(f"orient:run={None if run is None else run.returncode} "
                   f"root_ok={digest.get('project_root') == str(project.resolve())}")

    skeleton = scripts[1]
    target = _project(root, "execute skeleton it's project")
    cwd = _cwd(root, "execute skeleton caller it's cwd")
    proc = _cli(skeleton, ["--install", "--project-root", str(target),
                           "--bogus"], cwd, root)
    commands = _commands(proc.stdout + proc.stderr, skeleton)
    exec_cwd = _cwd(root, "execute skeleton other cwd")
    run = (_run_printed(commands[0], exec_cwd, root)
           if len(commands) == 1 else None)
    installed = ((target / ".metodoloji" / "initialized").is_file()
                 and (target / "docs" / "experiments" / "_template.md").is_file())
    ok = (proc.returncode == 2 and run is not None and run.returncode == 0
          and installed and not list(cwd.iterdir())
          and not list(exec_cwd.iterdir()))
    all_ok = all_ok and ok
    details.append(f"skeleton:run={None if run is None else run.returncode} "
                   f"installed={installed}")

    # The placeholder form must execute after filling the root token.
    placeholder_ok = True
    for script, action_flags in (
        (orient, ["--json"]),
        (skeleton, ["--status", "--json"]),
    ):
        project = _project(root, "placeholder execute it's " + script.stem)
        cwd = _cwd(root, "placeholder caller it's " + script.stem)
        proc = _cli(script, [*action_flags, "--project-root"], cwd, root)
        commands = _commands(proc.stdout + proc.stderr, script)
        run_cwd = _cwd(root, "placeholder run it's " + script.stem)
        run = (_run_printed(commands[0], run_cwd, root,
                            {"<project-root>": str(project.resolve())})
               if len(commands) == 1 else None)
        data = {}
        if run is not None and run.returncode == 0:
            try:
                data = json.loads(run.stdout)
            except ValueError:
                data = {}
        ok = (proc.returncode == 2 and run is not None and run.returncode == 0
              and data.get("project_root") == str(project.resolve())
              and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
        placeholder_ok = placeholder_ok and ok
        details.append(f"{script.name}:placeholder={ok}")
    all_ok = all_ok and placeholder_ok
    return all_ok, " ".join(details) + f" cwd_empty={not list(exec_cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    plugin = _copy_plugin(root, broken=_BROKEN)
    scripts = (
        plugin / "hooks" / "scripts" / "orient.py",
        plugin / "hooks" / "scripts" / "skeleton.py",
    )
    details = []
    all_ok = True
    for script, supplied, target_rel in (
        (scripts[0], ["--json"], "docs/experiments/_template.md"),
        (scripts[1], ["--install"], "docs/experiments/_template.md"),
    ):
        project = _project(root, "copied it's " + script.stem)
        cwd = _cwd(root, "copied caller it's " + script.stem)
        proc = _cli(script, [*supplied, "--project-root", str(project),
                             "--bogus"], cwd, root)
        out = proc.stdout + proc.stderr
        commands = _commands(out, script)
        tokens = shlex.split(commands[0]) if len(commands) == 1 else []
        own_path = str(script.resolve()) in tokens
        run_cwd = _cwd(root, "copied execute it's " + script.stem)
        run = (_run_printed(commands[0], run_cwd, root) if own_path else None)
        target = project / target_rel
        target_ok = (target.is_file() if script.name == "skeleton.py"
                     else not target.exists())
        ok = (proc.returncode == 2 and own_path
              and run is not None and run.returncode == 0
              and target_ok
              and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
        if script.name == "orient.py" and run is not None and run.returncode == 0:
            try:
                ok = ok and json.loads(run.stdout).get("project_root") == str(project.resolve())
            except ValueError:
                ok = False
        all_ok = all_ok and ok
        details.append(f"{script.name}:own_path={own_path} "
                       f"run={None if run is None else run.returncode} "
                       f"target_ok={target_ok}")

    orient_live = ORIENT.read_text(encoding="utf-8")
    skeleton_live = SKELETON.read_text(encoding="utf-8")
    orient_helper = (
        "def _usage_remedy(raw_argv: list[str]) -> str:" in orient_live
        and "class _AnchoredParser(argparse.ArgumentParser):" in orient_live
        and PRODUCT_PARSER in orient_live
        and "def _plugin_script_cmd(" in orient_live
        and "def _board_cmd(" in orient_live
    )
    skeleton_helper = (
        "def _usage_remedy(raw_argv: list[str]) -> str:" in skeleton_live
        and "class _AnchoredParser(argparse.ArgumentParser):" in skeleton_live
        and PRODUCT_PARSER in skeleton_live
        and "def install_command(" in skeleton_live
        and "def audit_command(" in skeleton_live
    )
    legacy_absent = (LEGACY_PARSER not in orient_live
                     and LEGACY_PARSER not in skeleton_live)

    help_ok = True
    help_details = []
    for script in (ORIENT, SKELETON):
        cwd = _cwd(root, "help caller it's " + script.stem)
        proc = _cli(script, ["--help"], cwd, root)
        clean = (proc.returncode == 0 and "usage:" in proc.stdout
                 and "ERROR:" not in (proc.stdout + proc.stderr)
                 and "`python3 " not in proc.stdout
                 and not list(cwd.iterdir()))
        help_ok = help_ok and clean
        help_details.append(f"{script.name}:help={clean}")
    probe_cwd = _cwd(root, "probe paths caller it's cwd")
    probe_run = _cli(SKELETON, ["--probe-paths"], probe_cwd, root)
    probe_ok = (probe_run.returncode == 0
                and probe_run.stdout.count("\n") == 3
                and "python3" not in probe_run.stdout
                and "`" not in probe_run.stdout
                and not list(probe_cwd.iterdir()))
    ok = (all_ok and orient_helper and skeleton_helper and legacy_absent
          and help_ok and probe_ok)
    return ok, (" ".join(details) + f" orient_helper={orient_helper} "
                f"skeleton_helper={skeleton_helper} "
                f"legacy_absent={legacy_absent} "
                + " ".join(help_details) + f" probe_paths={probe_ok}")


def _probe_determinism(root):
    scripts = _scripts(root)
    details = []
    all_ok = True
    for script, base in (
        (scripts[0], ["--json"]),
        (scripts[1], ["--status", "--json"]),
    ):
        project_a = _project(root, "first usage it's " + script.stem)
        project_b = _project(root, "second usage it's " + script.stem)
        cwd_a = _cwd(root, "first usage caller it's " + script.stem)
        cwd_b = _cwd(root, "second usage caller it's " + script.stem)

        def argv(project):
            return [*base, "--project-root", str(project), "--bogus"]

        first_a = _cli(script, argv(project_a), cwd_a, root)
        second_a = _cli(script, argv(project_a), cwd_a, root)
        first_b = _cli(script, argv(project_b), cwd_b, root)
        out_a1 = first_a.stderr + first_a.stdout
        out_a2 = second_a.stderr + second_a.stdout
        out_b1 = first_b.stderr + first_b.stdout
        cmd_a = _commands(out_a1, script)
        cmd_b = _commands(out_b1, script)
        expected_a = _expected(script, [
            *base, "--project-root", str(project_a.resolve()),
        ])
        expected_b = _expected(script, [
            *base, "--project-root", str(project_b.resolve()),
        ])
        tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
        tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
        root_a = str(project_a.resolve())
        root_b = str(project_b.resolve())
        isolated = (
            str(script.resolve()) in tokens_a and str(script.resolve()) in tokens_b
            and root_a in tokens_a and root_b in tokens_b
            and root_a not in tokens_b and root_b not in tokens_a
            and root_a not in out_b1 and root_b not in out_a1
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
    return all_ok, (" ".join(details)
                    + f" cwd_empty={not list(cwd_a.iterdir()) and not list(cwd_b.iterdir())}")


PROBES = (
    _probe_unknown_flag,
    _probe_dangling_values,
    _probe_equals_relative_root,
    _probe_skeleton_conflict,
    _probe_execute_printed,
    _probe_copied_plugin_and_source,
    _probe_determinism,
)

PROBE_NAMES = (
    "an unrecognized-flag refusal on both hooks scripts keeps the supplied action/--json flags and resolved spaced/apostrophe root, drops the unknown flag, prints the exact quoted anchored command, keeps the unrecognized-arguments diagnosis, drops the bare usage block, exits 2, and leaves caller cwds empty",
    "dangling --project-root and -p values on both scripts print exact quoted anchored commands with a fillable project-root placeholder, preserve sibling flags in order, keep the expected-one-argument diagnosis, drop the bare usage block, and leave caller cwds empty",
    "equals-syntax --project-root values relative to a spaced/apostrophe caller cwd resolve to the absolute project path in both exact quoted anchored commands while caller cwds stay empty",
    "conflicting skeleton actions keep the first supplied action, drop later actions, preserve --force/--json and the resolved root, print the exact quoted anchored command, keep the mutually-exclusive diagnosis, drop the bare usage block, and leave caller cwds empty",
    "filling the printed project-root placeholder and executing each printed command from another spaced cwd gives orient JSON naming the diagnosed project and installs the skeleton marker into the skeleton target while every caller cwd stays empty",
    "a copied plugin at a spaced/apostrophe path quotes its own orient/skeleton script path and executes each printed command; live source keeps the anchored parser and remedy helpers, drops the legacy parser literals, keeps existing install/board helpers, leaves help and probe-paths output free of anchored error remedies, and leaves caller cwds empty",
    "repeated unknown-flag refusals across two spaced/apostrophe project roots are byte-identical per root for both scripts, differ between roots, anchor each command at its own script and root, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e530-orient-skeleton-usage-"))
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
    print("orient_skeleton_usage_remedy_quoting_root_anchoring_accuracy="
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
