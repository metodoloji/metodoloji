#!/usr/bin/env python3
"""bench_find_external_contexts_remedy_quoting_root_anchoring — does the external-context finder quote anchored usage remedies?

    python3 scripts/bench/bench_find_external_contexts_remedy_quoting_root_anchoring.py --samples docs/experiments/E-503/raw/samples.jsonl
    python3 scripts/bench/bench_find_external_contexts_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a blank --query on a spaced/apostrophe project prints the exact quoted anchored find-external-contexts.py command with a fillable query placeholder, preserves sibling flags, drops the legacy parser wording, exits 2, and leaves the caller cwd empty
  2. out-of-range, non-numeric and missing --max-results values print the exact quoted anchored command with a fillable bounds placeholder, preserve a valid query and sibling flags, and leave the caller cwd empty
  3. missing --project-root and missing or blank --query print exact anchored commands with fillable placeholders and no legacy argparse usage text, exit 2, and leave the caller cwd empty
  4. invalid --today values print the exact quoted anchored command with a fillable date placeholder, preserve sibling flags and the resolved root, drop the bare value repr, exit 2, and leave the caller cwd empty
  5. substituting the placeholders and executing each printed remedy from another spaced cwd returns the expected JSON result and leaves caller cwds empty
  6. a copied plugin at a spaced/apostrophe path quotes its own script path in refusals and executes them; the live source keeps the helper and drops the legacy parser literal; benign text/JSON/missing-registry outputs stay command-free
  7. repeated refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty

`--broken` replaces the copied plugin's main with the legacy bare argparse and
ContextError refusals.

The metric is `find_external_contexts_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "find-external-contexts.py"
COMMON = ROOT / "scripts" / "external_context_common.py"

THRESHOLD = "find_external_contexts_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a blank --query on a spaced/apostrophe project prints the exact quoted anchored find-external-contexts.py command with a fillable query placeholder, preserves sibling flags, drops the legacy parser wording, exits 2, and leaves the caller cwd empty",
    "out-of-range, non-numeric and missing --max-results values print the exact quoted anchored command with a fillable bounds placeholder, preserve a valid query and sibling flags, and leave the caller cwd empty",
    "missing --project-root and missing or blank --query print exact anchored commands with fillable placeholders and no legacy argparse usage text, exit 2, and leave the caller cwd empty",
    "invalid --today values print the exact quoted anchored command with a fillable date placeholder, preserve sibling flags and the resolved root, drop the bare value repr, exit 2, and leave the caller cwd empty",
    "substituting the placeholders and executing each printed remedy from another spaced cwd returns the expected JSON result and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in refusals and executes them; the live source keeps the helper and drops the legacy parser literal; benign text/JSON/missing-registry outputs stay command-free",
    "repeated refusals across two spaced/apostrophe roots are byte-identical per root, anchor each command at its own quoted script and root, and leave caller cwds empty",
)

LEGACY_PHRASES = (
    "--query must be non-empty and --max-results must be from 1 to 50",
    "the following arguments are required",
    "usage: find-external-contexts.py",
)
LEGACY_SOURCE = (
    'parser.error("--query must be non-empty and --max-results must be from 1 to 50")',
    'parser.add_argument("--project-root", required=True, type=Path)',
)

LEGACY_MAIN = '''def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--query", required=True, help="Technology or project topic")
    parser.add_argument("--version", default="",
                        help="Version/ref used by this project (semver range, tag or commit)")
    parser.add_argument("--max-results", type=int, default=10)
    parser.add_argument("--today", default="",
                        help="Override today's date (YYYY-MM-DD) for deterministic freshness")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args()
    if not args.query.strip() or not 1 <= args.max_results <= 50:
        parser.error("--query must be non-empty and --max-results must be from 1 to 50")
    try:
        result = find_contexts(args.project_root, args.query, args.version,
                               args.max_results, args.today or None)
    except ContextError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(result.get("message") or f"Matching external contexts for: {args.query}")
        for item in result.get("results", []):
            notes = [f"analyzed {item['analyzed_version_ref']}",
                     f"status {item['status']}",
                     f"freshness {item['freshness']}"]
            if item["version_match"] is False:
                notes.append("VERSION MISMATCH: revalidate primary sources")
            if item["needs_revalidation"]:
                notes.append("NEEDS REVALIDATION")
            print(f"- {item['path']} ({', '.join(notes)})")
            if item.get("matched_terms"):
                print(f"  matched: {', '.join(item['matched_terms'])}")
            if item.get("snippet"):
                print(f"  {item['snippet']}")
        for warning in result.get("warnings", []):
            print(f"Warning: {warning}")
    return 0
'''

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


def _break_main(text: str) -> str:
    head = text.split("def main() -> int:\n", 1)[0]
    return head + LEGACY_MAIN + '\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


def _copy_plugin(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a context plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        text = _break_main(text)
    (scripts / "find-external-contexts.py").write_text(text, encoding="utf-8")
    (scripts / "external_context_common.py").write_text(
        COMMON.read_text(encoding="utf-8"), encoding="utf-8")
    return plugin


def _script(root=None) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    plugin = _copy_plugin(root)
    return plugin / "scripts" / "find-external-contexts.py"


def _entry(root: pathlib.Path, slug: str, title: str, relevance: str,
           version: str = "1.2") -> pathlib.Path:
    path = root / "docs" / "research" / "external" / slug / "context.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        f"# {title}\n\n- **Analyzed version/ref:** {version}\n"
        f"- **Project relevance:** {relevance}\n",
        encoding="utf-8")
    return path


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
        r"`(python3 [^`\n]*find-external-contexts\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_PHRASES if phrase in text]


def _run_printed(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str] | None = None):
    replacements = replacements or {}
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_blank_query(root):
    script = _script(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "blank query cwd")
    args = ["--project-root", str(project), "--query", "  ",
            "--version", "0.11.0", "--max-results", "5", "--json"]
    proc = _cli(script, args, cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    expected = _expected(script, [
        "--query", "<query>", "--version", "0.11.0",
        "--max-results", "5", "--json"], str(project))
    ok = (proc.returncode == 2 and cmds == [expected]
          and not _legacy(out) and "traceback" not in out.lower()
          and not list(cwd.iterdir()))
    return ok, f"rc={proc.returncode} cmds={cmds!r} expected={expected!r} cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_bounds(root):
    script = _script(root)
    project = (pathlib.Path(root) / "bounds it's project").resolve()
    cwd = _cwd(root, "bounds cwd")
    details = []
    all_ok = True
    for extra in (
        ["--max-results", "0"],
        ["--max-results", "51"],
        ["--max-results", "many"],
        ["--max-results", "--json"],
    ):
        args = ["--project-root", str(project), "--query", "Mastra", *extra]
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        parts = ["--query", "Mastra", "--max-results", "<1-50>"]
        if "--json" in extra:
            parts.append("--json")
        expected = _expected(script, parts, str(project))
        ok = (proc.returncode == 2 and cmds == [expected]
              and "--max-results" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{extra}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_missing_required(root):
    script = _script(root)
    project = (pathlib.Path(root) / "required it's project").resolve()
    cwd = _cwd(root, "required cwd")
    details = []
    all_ok = True
    cases = (
        (["--query", "Mastra", "--json"],
         ["--query", "Mastra", "--json"], "<project-root>"),
        (["--project-root", str(project), "--json"],
         ["--json", "--query", "<query>"], str(project)),
        (["--project-root", str(project), "--query", "", "--json"],
         ["--query", "<query>", "--json"], str(project)),
        (["--project-root", "--query", "Mastra", "--json"],
         ["--query", "Mastra", "--json"], "<project-root>"),
    )
    for args, parts, root_text in cases:
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        expected = _expected(script, parts, root_text)
        ok = (proc.returncode == 2 and cmds == [expected]
              and not _legacy(out) and "usage:" not in out.lower()
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{args[:2]}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_invalid_today(root):
    script = _script(root)
    project = (pathlib.Path(root) / "today it's project").resolve()
    cwd = _cwd(root, "today cwd")
    details = []
    all_ok = True
    for value in ("not-a-date", "release 2026-01-01", "2026-01-01T00:00:00"):
        args = ["--project-root", str(project), "--query", "Mastra",
                "--version", "1.2", "--today", value, "--json"]
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        expected = _expected(script, [
            "--query", "Mastra", "--version", "1.2",
            "--today", "<YYYY-MM-DD>", "--json"], str(project))
        ok = (proc.returncode == 2 and cmds == [expected]
              and "--today" in out
              and f"--today must be a YYYY-MM-DD date: {value!r}" not in out
              and not _legacy(out) and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{value!r}:rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_printed(root):
    script = _script(root)
    cwd = _cwd(root, "execute refusal cwd")
    details = []
    all_ok = True
    for name, args, replacements, expectation in (
        ("blank it's project",
         lambda project: ["--project-root", str(project), "--query", " ",
                          "--max-results", "5", "--json"],
         {"<query>": "Mastra"}, "result"),
        ("bounds it's project",
         lambda project: ["--project-root", str(project), "--query", "Mastra",
                          "--max-results", "0", "--json"],
         {"<1-50>": "5"}, "result"),
        ("today it's project",
         lambda project: ["--project-root", str(project), "--query", "Mastra",
                          "--today", "nope", "--json"],
         {"<YYYY-MM-DD>": "2026-12-24"}, "result"),
        ("root it's project",
         lambda project: ["--query", "Mastra", "--json"],
         {"<project-root>": "PLACEHOLDER_ROOT"}, "result"),
        ("query it's project",
         lambda project: ["--project-root", str(project), "--json"],
         {"<query>": "Mastra"}, "result"),
    ):
        project = (pathlib.Path(root) / name).resolve()
        project.mkdir(parents=True)
        _entry(project, "mastra", "Mastra Framework", "AI agent runtime")
        args = args(project)
        proc = _cli(script, args, cwd)
        out = proc.stdout + proc.stderr
        cmds = _commands(out)
        if len(cmds) != 1:
            details.append(f"{name}: cmds={cmds!r}")
            all_ok = False
            continue
        repl = {key: (str(project) if value == "PLACEHOLDER_ROOT" else value)
                for key, value in replacements.items()}
        call_cwd = _cwd(root, "other " + name + " call cwd")
        run = _run_printed(cmds[0], call_cwd, repl)
        try:
            payload = json.loads(run.stdout)
            rows = payload.get("results", [])
        except (json.JSONDecodeError, AttributeError):
            rows = []
        ok = (proc.returncode == 2 and run.returncode == 0
              and len(rows) == 1
              and rows[0].get("path") == "docs/research/external/mastra/context.md"
              and rows[0].get("version_match") is None
              and not list(call_cwd.iterdir())
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{name}:run={run.returncode} rows={len(rows)}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied plugin cwd")
    project = (pathlib.Path(root) / "copied it's project").resolve()
    project.mkdir(parents=True)
    _entry(project, "mastra", "Mastra Framework", "AI agent runtime")
    proc = _cli(script, [
        "--project-root", str(project), "--query", "Mastra",
        "--today", "not-a-date", "--json"], cwd)
    out = proc.stdout + proc.stderr
    cmds = _commands(out)
    script_path = str(script.resolve())
    quoted = len(cmds) == 1 and script_path in shlex.split(cmds[0])
    call_cwd = _cwd(root, "other copied call cwd")
    run = (_run_printed(cmds[0], call_cwd, {"<YYYY-MM-DD>": "2026-12-24"})
           if len(cmds) == 1 else None)
    executed = (run is not None and run.returncode == 0
                and "docs/research/external/mastra/context.md" in run.stdout)
    benign = True
    benign_details = []
    empty_project = (pathlib.Path(root) / "benign it's project").resolve()
    empty_project.mkdir(parents=True)
    for extra in (["--json"], []):
        fresh = _cli(script, [
            "--project-root", str(empty_project), "--query", "Mastra", *extra], cwd)
        fresh_out = fresh.stdout + fresh.stderr
        good = (fresh.returncode == 0 and "`" not in fresh_out
                and "python3" not in fresh_out)
        benign = benign and good
        benign_details.append(f"rc={fresh.returncode} clean={good}")
    source = script.read_text(encoding="utf-8")
    legacy_absent = not any(literal in source for literal in LEGACY_SOURCE)
    helper = "def _remedy_command(" in source and "if issues:" in source
    ok = (proc.returncode == 2 and quoted and executed and benign
          and legacy_absent and helper
          and not list(call_cwd.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"quoted={quoted} executed={executed} benign={benign_details} "
                f"legacy_absent={legacy_absent} helper={helper} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    args_a = ["--project-root", str(project_a), "--query", "",
              "--max-results", "0", "--json"]
    args_b = ["--project-root", str(project_b), "--query", "",
              "--max-results", "0", "--json"]
    first = _cli(script, args_a, cwd)
    second = _cli(script, args_a, cwd)
    third = _cli(script, args_b, cwd)
    first_out = first.stdout + first.stderr
    second_out = second.stdout + second.stderr
    third_out = third.stdout + third.stderr
    cmds_a = _commands(first_out)
    cmds_b = _commands(third_out)
    tokens_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
    tokens_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
    script_path = str(script.resolve())
    root_a = str(project_a.resolve())
    root_b = str(project_b.resolve())
    isolated = (script_path in tokens_a and script_path in tokens_b
                and root_a in tokens_a and root_b in tokens_b
                and root_a not in tokens_b and root_b not in tokens_a)
    ok = (first.returncode == second.returncode == third.returncode == 2
          and first_out == second_out and first_out != third_out
          and isolated and not list(cwd.iterdir()))
    return ok, (f"equal={first_out == second_out} differs={first_out != third_out} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_blank_query,
    _probe_invalid_bounds,
    _probe_missing_required,
    _probe_invalid_today,
    _probe_execute_printed,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e503-finder-remedy-"))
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
    print("find_external_contexts_remedy_quoting_root_anchoring_accuracy="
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
