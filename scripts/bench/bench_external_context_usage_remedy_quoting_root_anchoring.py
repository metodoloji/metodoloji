#!/usr/bin/env python3
"""bench_external_context_usage_remedy_quoting_root_anchoring — does external-context quote anchored usage remedies?

    python3 scripts/bench/bench_external_context_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-508/raw/samples.jsonl
    python3 scripts/bench/bench_external_context_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. no subcommand and an unknown subcommand print the exact quoted anchored check command with a project-root placeholder, keep the required/choice diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty
  2. missing required values across prepare, finalize, refresh, discard and check print exact anchored commands with fillable placeholders, preserve supplied flags, drop legacy usage text, exit 2 and leave caller cwds empty
  3. blank --source on prepare and blank --slug on finalize print exact anchored commands with fillable placeholders preserving sibling flags and the resolved root, drop the legacy usage block, exit 2 and leave caller cwds empty
  4. invalid, equals-syntax and dangling --today values on list print exact anchored commands with a fillable date placeholder, keep the --today diagnosis, exit 2, and the filled command executes from another spaced cwd
  5. filling placeholders and executing printed prepare and missing-root list commands from another spaced cwd creates the draft and lists entries while leaving caller cwds empty
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in the no-subcommand refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign list output stays command-free
  7. repeated invalid --today refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate the roots, and leave caller cwds empty

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser and its blank-value pre-validation back to a bare ERROR
line with no anchored command.

The metric is `external_context_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "external-context.py"
COMMON = ROOT / "scripts" / "external_context_common.py"
TEMPLATES = ROOT / "templates"
README_TEMPLATE = TEMPLATES / "external-context-README.md"
CONTEXT_TEMPLATE = TEMPLATES / "external-context.md"
URL = "https://github.com/mastra-ai/mastra"

THRESHOLD = "external_context_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "no subcommand and an unknown subcommand print the exact quoted anchored check command with a project-root placeholder, keep the required/choice diagnosis, drop the legacy usage block, exit 2, and leave the caller cwd empty",
    "missing required values across prepare, finalize, refresh, discard and check print exact anchored commands with fillable placeholders, preserve supplied flags, drop legacy usage text, exit 2 and leave caller cwds empty",
    "blank --source on prepare and blank --slug on finalize print exact anchored commands with fillable placeholders preserving sibling flags and the resolved root, drop the legacy usage block, exit 2 and leave caller cwds empty",
    "invalid, equals-syntax and dangling --today values on list print exact anchored commands with a fillable date placeholder, keep the --today diagnosis, exit 2, and the filled command executes from another spaced cwd",
    "filling placeholders and executing printed prepare and missing-root list commands from another spaced cwd creates the draft and lists entries while leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the no-subcommand refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign list output stays command-free",
    "repeated invalid --today refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate the roots, and leave caller cwds empty",
)

LEGACY_USAGE = ("usage: external-context.py",)
PLACEHOLDER_ROOT = "<project-root>"
PLACEHOLDER_SOURCE = "<source>"
PLACEHOLDER_SLUG = "<slug>"
PLACEHOLDER_TODAY = "<YYYY-MM-DD>"

LEGACY_PREVALIDATE = '''def _usage_refuse(message: str, raw_argv: list[str],
                  replacements: dict[str, str]) -> None:
    command = _usage_remedy(raw_argv, replacements)
    print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
    raise SystemExit(2)'''
BROKEN_PREVALIDATE = '''def _usage_refuse(message: str, raw_argv: list[str],
                  replacements: dict[str, str]) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(2)'''

_BROKEN = False


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _project(root, name: str) -> pathlib.Path:
    project = (pathlib.Path(root) / name).resolve()
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True, exist_ok=True)
    (registry / "_template.md").write_text(
        CONTEXT_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    (registry / "README.md").write_text(
        README_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    return project


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's an external contexts plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    old = "    parser = _AnchoredParser("
    if old not in text:
        raise AssertionError("top-level parser changed; update the bench control")
    text = text.replace(old, "    parser = argparse.ArgumentParser(", 1)
    if LEGACY_PREVALIDATE not in text:
        raise AssertionError("usage pre-validation changed; update the bench control")
    text = text.replace(LEGACY_PREVALIDATE, BROKEN_PREVALIDATE, 1)
    (scripts / "external-context.py").write_text(text, encoding="utf-8")
    shutil.copy2(COMMON, scripts / "external_context_common.py")
    shutil.copytree(TEMPLATES, plugin / "templates",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return scripts / "external-context.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _expected(script: pathlib.Path, parts: list[str], root: str) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(part) for part in parts]
        + ["--project-root", shlex.quote(root)])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*external-context\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_USAGE if phrase in text]


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_missing_command(root):
    script = _script(root)
    cwd = _cwd(root, "missing command it's cwd")
    expected = _expected(script, ["check"], PLACEHOLDER_ROOT)
    details = []
    all_ok = True
    for args, marker in (([], "required: command"),
                         (["nope"], "invalid choice")):
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args or ['<none>']}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_missing_required(root):
    script = _script(root)
    cwd = _cwd(root, "missing required it's cwd")
    project = _project(root, "required it's project")
    cases = (
        (["prepare"], ["prepare", "--source", PLACEHOLDER_SOURCE],
         PLACEHOLDER_ROOT, "required: --project-root, --source"),
        (["prepare", "--project-root", str(project)],
         ["prepare", "--source", PLACEHOLDER_SOURCE], str(project),
         "required: --source"),
        (["finalize", "--project-root", str(project)],
         ["finalize", "--slug", PLACEHOLDER_SLUG], str(project),
         "required: --slug"),
        (["refresh", "--project-root", str(project), "--json"],
         ["refresh", "--json", "--slug", PLACEHOLDER_SLUG], str(project),
         "required: --slug"),
        (["discard", "--project-root", str(project), "--force"],
         ["discard", "--force", "--slug", PLACEHOLDER_SLUG], str(project),
         "required: --slug"),
        (["check"], ["check"], PLACEHOLDER_ROOT,
         "required: --project-root"),
    )
    details = []
    all_ok = True
    for args, parts, root_text, marker in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        expected = _expected(script, parts, root_text)
        ok = (proc.returncode == 2 and cmds == [expected]
              and marker in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args[0]}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_blank_required(root):
    script = _script(root)
    cwd = _cwd(root, "blank required it's cwd")
    project = _project(root, "blank required it's project")
    details = []
    all_ok = True
    slug = "draft it's slug"
    args_a = ["prepare", "--project-root", str(project), "--source", "",
              "--slug", slug, "--json"]
    expected_a = _expected(
        script, ["prepare", "--source", PLACEHOLDER_SOURCE, "--slug", slug,
                 "--json"], str(project))
    proc_a = _cli(script, args_a, cwd)
    out_a = proc_a.stderr + proc_a.stdout
    cmds_a = _commands(out_a)
    ok_a = (proc_a.returncode == 2 and cmds_a == [expected_a]
            and "--source is required" in out_a and not _legacy(out_a))
    all_ok = all_ok and ok_a
    details.append(f"source:rc={proc_a.returncode} exact={cmds_a == [expected_a]}")

    args_b = ["finalize", "--project-root", str(project), "--slug", "   ",
              "--today", "2026-12-24"]
    expected_b = _expected(
        script, ["finalize", "--slug", PLACEHOLDER_SLUG,
                 "--today", "2026-12-24"], str(project))
    proc_b = _cli(script, args_b, cwd)
    out_b = proc_b.stderr + proc_b.stdout
    cmds_b = _commands(out_b)
    ok_b = (proc_b.returncode == 2 and cmds_b == [expected_b]
            and "--slug is required" in out_b and not _legacy(out_b))
    all_ok = all_ok and ok_b
    details.append(f"slug:rc={proc_b.returncode} exact={cmds_b == [expected_b]}")
    all_ok = all_ok and not list(cwd.iterdir())
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_today(root):
    script = _script(root)
    cwd = _cwd(root, "invalid today it's cwd")
    project = _project(root, "invalid today it's project")
    cases = (
        (["list", "--project-root", str(project), "--today",
          "release 2026-01-01", "--json"],
         ["list", "--today", PLACEHOLDER_TODAY, "--json"]),
        (["list", "--project-root", str(project), "--today=2026-1-1",
          "--json"],
         ["list", "--today", PLACEHOLDER_TODAY, "--json"]),
        (["list", "--project-root", str(project), "--json", "--today"],
         ["list", "--json", "--today", PLACEHOLDER_TODAY]),
    )
    details = []
    all_ok = True
    for args, parts in cases:
        expected_case = _expected(script, parts, str(project))
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        ok = (proc.returncode == 2 and cmds == [expected_case]
              and "--today" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected_case]}")
    if all_ok:
        expected = _expected(
            script, ["list", "--today", PLACEHOLDER_TODAY, "--json"], str(project))
        run_cwd = _cwd(root, "invalid today run it's cwd")
        run = _run_printed(expected, {PLACEHOLDER_TODAY: "2026-12-24"}, run_cwd)
        try:
            payload = json.loads(run.stdout)
        except ValueError:
            payload = {}
        all_ok = (run.returncode == 0 and payload.get("count") == 0
                  and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_placeholder_execution(root):
    script = _script(root)
    cwd = _cwd(root, "exec placeholders it's cwd")
    project = _project(root, "exec placeholders it's project")
    proc = _cli(script, ["prepare"], cwd)
    cmds = _commands(proc.stderr + proc.stdout)
    expected = _expected(
        script, ["prepare", "--source", PLACEHOLDER_SOURCE], PLACEHOLDER_ROOT)
    ok = proc.returncode == 2 and cmds == [expected]
    detail = [f"prepare:exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "exec prepare run it's cwd")
        run = _run_printed(cmds[0], {PLACEHOLDER_SOURCE: URL,
                                     PLACEHOLDER_ROOT: str(project)}, run_cwd)
        entry = project / "docs/research/external/mastra/context.md"
        ok = (run.returncode == 0 and entry.is_file()
              and "etag/status" not in entry.read_text(encoding="utf-8")
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"prepare_run={run.returncode} entry={entry.is_file()}")

    prep2 = _project(root, "equals prepare it's project")
    proc2 = _cli(script, ["prepare", f"--project-root={prep2}"], cwd)
    cmds2 = _commands(proc2.stderr + proc2.stdout)
    expected2 = _expected(
        script, ["prepare", "--source", PLACEHOLDER_SOURCE], str(prep2))
    ok2 = proc2.returncode == 2 and cmds2 == [expected2]
    detail.append(f"equals:exact={cmds2 == [expected2]}")
    if ok2:
        run_cwd2 = _cwd(root, "equals prepare run it's cwd")
        run2 = _run_printed(cmds2[0], {PLACEHOLDER_SOURCE: URL}, run_cwd2)
        entry2 = prep2 / "docs/research/external/mastra/context.md"
        ok2 = (run2.returncode == 0 and entry2.is_file()
               and not list(run_cwd2.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"equals_run={run2.returncode} entry={entry2.is_file()}")

    proc3 = _cli(script, ["list"], cwd)
    cmds3 = _commands(proc3.stderr + proc3.stdout)
    expected3 = _expected(script, ["list"], PLACEHOLDER_ROOT)
    ok3 = proc3.returncode == 2 and cmds3 == [expected3]
    if ok3:
        run_cwd3 = _cwd(root, "list run it's cwd")
        run3 = _run_printed(cmds3[0], {PLACEHOLDER_ROOT: str(project)}, run_cwd3)
        ok3 = (run3.returncode == 0 and "mastra" in run3.stdout
               and not list(run_cwd3.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"list_run={run3.returncode}")
    return ok and ok2 and ok3, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    project = _project(root, "copied usage it's project")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    quoted = (len(cmds) == 1
              and shlex.quote(str(script.resolve())) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {PLACEHOLDER_ROOT: str(project)}, run_cwd)
        executed = (run.returncode == 0
                    and "External context registry: 0 entries" in run.stdout)
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]," in live
              and "parser = _AnchoredParser(" in live)
    legacy_absent = "parser = argparse.ArgumentParser(" not in live
    benign = _cli(script, ["list", "--project-root", str(project)], cwd)
    benign_json = _cli(script, ["list", "--project-root", str(project),
                                "--json"], cwd)
    clean = (benign.returncode == 0 and "0 external context" in benign.stdout
             and benign_json.returncode == 0
             and json.loads(benign_json.stdout).get("count") == 0
             and "`" not in benign.stdout + benign.stderr + benign_json.stdout
             and not list(cwd.iterdir())
             and not list(run_cwd.iterdir()))
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and clean and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"clean={clean} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism usage it's cwd")
    project_a = _project(root, "first usage it's project")
    project_b = _project(root, "second usage it's project")
    args_a = ["list", "--project-root", str(project_a), "--today",
              "not-a-date", "--json"]
    args_b = ["list", "--project-root", str(project_b), "--today",
              "not-a-date", "--json"]
    a1 = _cli(script, args_a, cwd)
    a2 = _cli(script, args_a, cwd)
    b1 = _cli(script, args_b, cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, ["list", "--today", PLACEHOLDER_TODAY,
                               "--json"], str(project_a))
    exp_b = _expected(script, ["list", "--today", PLACEHOLDER_TODAY,
                               "--json"], str(project_b))
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a, root_b = str(project_a), str(project_b)
    isolated = (root_a in tok_a and root_b not in tok_a
                and root_b in tok_b and root_a not in tok_b)
    ok = (a1.returncode == a2.returncode == b1.returncode == 2
          and out_a1 == out_a2 and out_a1 != out_b1
          and cmd_a == [exp_a] and cmd_b == [exp_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={out_a1 == out_a2} differs={out_a1 != out_b1} "
                f"exact_a={cmd_a == [exp_a]} exact_b={cmd_b == [exp_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_missing_command,
    _probe_missing_required,
    _probe_blank_required,
    _probe_invalid_today,
    _probe_placeholder_execution,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e508-external-usage-"))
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
    print("external_context_usage_remedy_quoting_root_anchoring_accuracy="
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
