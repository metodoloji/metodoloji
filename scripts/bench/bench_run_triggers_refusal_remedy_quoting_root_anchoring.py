#!/usr/bin/env python3
"""bench_run_triggers_refusal_remedy_quoting_root_anchoring — do run_triggers refusals quote runnable commands?

    python3 scripts/bench/bench_run_triggers_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-494/raw/samples.jsonl
    python3 scripts/bench/bench_run_triggers_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. missing queries, missing SKILL.md, missing frontmatter, and non-list queries on spaced/apostrophe roots print exact quoted anchored run_triggers commands preserving non-default flags and placeholder tokens, with legacy bare messages absent and the caller cwd empty
  2. the printed refusal commands execute from another spaced cwd once placeholder paths point at real files/dirs, producing a skipped run directory with triggers-result.json and leaving the caller cwd empty
  3. a copied plugin at a spaced/apostrophe path quotes its own run_triggers.py path for every refusal and the printed command runs from another spaced cwd
  4. a valid invocation emits command-free output while the live source keeps the quoting helpers and drops the bare refusal strings
  5. repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own paths, and leave caller cwds empty

`--broken` restores the pre-fix bare refusal messages without quoted
anchored commands.

The metric is `run_triggers_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "run_triggers.py"

THRESHOLD = "run_triggers_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "missing queries, missing SKILL.md, missing frontmatter, and non-list queries on spaced/apostrophe roots print exact quoted anchored run_triggers commands preserving non-default flags and placeholder tokens, with legacy bare messages absent and the caller cwd empty",
    "the printed refusal commands execute from another spaced cwd once placeholder paths point at real files/dirs, producing a skipped run directory with triggers-result.json and leaving the caller cwd empty",
    "a copied plugin at a spaced/apostrophe path quotes its own run_triggers.py path for every refusal and the printed command runs from another spaced cwd",
    "a valid invocation emits command-free output while the live source keeps the quoting helpers and drops the bare refusal strings",
    "repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own paths, and leave caller cwds empty",
)

VALID_SKILL = """---
name: demo
description: demo skill
---

body
"""

VALID_QUERIES = '[{"query": "hi", "should_trigger": true}]\n'

_BROKEN = False

OLD_BLOCK = """    if not queries_file.is_file():
        remedy = _remedy_command(
            args, skill_path=skill_path,
            queries_file=Path("<queries JSON file>"))
        print(f"queries file not found: {queries_file} — run `{remedy}`",
              file=sys.stderr)
        return 2

    if not (skill_path / "SKILL.md").is_file():
        remedy = _remedy_command(
            args, skill_path=Path("<skill directory>"),
            queries_file=queries_file)
        print(f"skill path has no SKILL.md: {skill_path} — run `{remedy}`",
              file=sys.stderr)
        return 2
    try:
        skill_name, description = parse_skill_md(skill_path)
    except ValueError as exc:
        remedy = _remedy_command(
            args, skill_path=skill_path, queries_file=queries_file)
        print(f"{exc} — run `{remedy}`", file=sys.stderr)
        return 2
    queries = read_json(queries_file)
    if not isinstance(queries, list):
        remedy = _remedy_command(
            args, skill_path=skill_path, queries_file=queries_file)
        print(f"queries file must be a JSON list: {queries_file} — run `{remedy}`",
              file=sys.stderr)
        return 2
"""

NEW_BLOCK = """    if not queries_file.is_file():
        print(f"queries file not found: {queries_file}", file=sys.stderr)
        return 2

    if not (skill_path / "SKILL.md").is_file():
        print(f"skill path has no SKILL.md: {skill_path}", file=sys.stderr)
        return 2
    try:
        skill_name, description = parse_skill_md(skill_path)
    except ValueError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2
    queries = read_json(queries_file)
    if not isinstance(queries, list):
        print("queries file must be a JSON list", file=sys.stderr)
        return 2
"""


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT", "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    return env


def _script(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    path = (pathlib.Path(root) / "plugin" / "skills" / "eval-runner"
            / "scripts" / "run_triggers.py")
    path.parent.mkdir(parents=True, exist_ok=True)
    source = SCRIPT.read_text(encoding="utf-8")
    if OLD_BLOCK not in source:
        raise AssertionError("could not locate refusal block for --broken")
    path.write_text(source.replace(OLD_BLOCK, NEW_BLOCK, 1), encoding="utf-8")
    return path


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _skill(path: pathlib.Path, text: str = VALID_SKILL) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(text, encoding="utf-8")
    return path


def _queries(path: pathlib.Path, text: str = VALID_QUERIES) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _run(script: pathlib.Path, argv: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _sq(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def _expected(script: pathlib.Path, skill: str, queries: str,
              output: pathlib.Path, *, extra: list[str] | None = None) -> str:
    def _q(value: str) -> str:
        if value.startswith("<") and value.endswith(">"):
            return f'"{value}"'
        return shlex.quote(value)

    parts = ["python3", _q(str(script.resolve())),
             "--skill-path", _q(skill),
             "--queries", _q(queries),
             "--output-dir", _q(str(output.resolve()))]
    if extra:
        parts.extend(extra)
    return " ".join(parts)


def _run_command(command: str, cwd: pathlib.Path,
                 replacements: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    tokens = [replacements.get(tok, tok) if replacements else tok
              for tok in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())


def _probe_exact(root):
    script = _script(root)
    skill = (pathlib.Path(root) / "good it's skill").resolve()
    _skill(skill)
    queries = _queries((pathlib.Path(root) / "good q it's.json").resolve())
    out = (pathlib.Path(root) / "out it's").resolve()
    missing_q = (pathlib.Path(root) / "missing q it's.json").resolve()
    missing_skill = (pathlib.Path(root) / "missing it's skill").resolve()
    no_fm = (pathlib.Path(root) / "no-fm it's skill").resolve()
    _skill(no_fm, "name: broken\n")
    bad_list = _queries((pathlib.Path(root) / "bad it's list.json").resolve(), "{}\n")
    cwd = _cwd(root, "exact it's cwd")
    extra = ["--runs-per-query", "5", "--threshold", "0.7", "--timeout", "9",
             "--workers", "2", "--quiet"]
    adapter = (pathlib.Path(root) / "adapter it's.json").resolve()
    adapter.write_text("{}\n", encoding="utf-8")
    extra = ["--adapter", shlex.quote(str(adapter)), *extra]

    results = []
    # missing queries (skill valid, flags non-default)
    p = _run(script, ["--skill-path", str(skill), "--queries", str(missing_q),
                      "--output-dir", str(out), "--adapter", str(adapter),
                      "--runs-per-query", "5", "--threshold", "0.7",
                      "--timeout", "9", "--workers", "2", "--quiet"], cwd)
    text = p.stdout + p.stderr
    cmds = _commands(text)
    exp = _expected(script, str(skill), "<queries JSON file>", out, extra=extra)
    results.append((p.returncode == 2 and cmds == [exp]
                    and "queries file not found:" in text
                    and text.count(" — run `") == 1
                    and not list(cwd.iterdir()),
                    f"missing_q rc={p.returncode} cmds={cmds!r} exp={exp!r}"))

    # missing SKILL.md
    p = _run(script, ["--skill-path", str(missing_skill), "--queries", str(queries),
                      "--output-dir", str(out), "--adapter", str(adapter),
                      "--runs-per-query", "5", "--threshold", "0.7",
                      "--timeout", "9", "--workers", "2", "--quiet"], cwd)
    text = p.stdout + p.stderr
    cmds = _commands(text)
    exp = _expected(script, "<skill directory>", str(queries), out, extra=extra)
    results.append((p.returncode == 2 and cmds == [exp]
                    and "skill path has no SKILL.md:" in text
                    and not list(cwd.iterdir()),
                    f"missing_skill rc={p.returncode} cmds={cmds!r} exp={exp!r}"))

    # missing frontmatter
    p = _run(script, ["--skill-path", str(no_fm), "--queries", str(queries),
                      "--output-dir", str(out)], cwd)
    text = p.stdout + p.stderr
    cmds = _commands(text)
    exp = _expected(script, str(no_fm), str(queries), out)
    results.append((p.returncode == 2 and cmds == [exp]
                    and "missing frontmatter" in text
                    and "Traceback" not in text
                    and not list(cwd.iterdir()),
                    f"no_fm rc={p.returncode} cmds={cmds!r} exp={exp!r}"))

    # non-list queries
    p = _run(script, ["--skill-path", str(skill), "--queries", str(bad_list),
                      "--output-dir", str(out)], cwd)
    text = p.stdout + p.stderr
    cmds = _commands(text)
    exp = _expected(script, str(skill), str(bad_list), out)
    results.append((p.returncode == 2 and cmds == [exp]
                    and "must be a JSON list" in text
                    and not list(cwd.iterdir()),
                    f"bad_list rc={p.returncode} cmds={cmds!r} exp={exp!r}"))

    ok = all(item[0] for item in results)
    return ok, " | ".join(item[1] for item in results)


def _probe_execute(root):
    script = _script(root)
    out = (pathlib.Path(root) / "exec out it's").resolve()
    cwd = _cwd(root, "exec cwd it's")
    run_cwd = _cwd(root, "run cwd it's")
    missing_skill = (pathlib.Path(root) / "later skill it's").resolve()
    missing_q = (pathlib.Path(root) / "later q it's.json").resolve()

    p = _run(script, ["--skill-path", str(missing_skill), "--queries",
                      str(missing_q), "--output-dir", str(out),
                      "--threshold", "0.6"], cwd)
    cmds = _commands(p.stdout + p.stderr)
    if len(cmds) != 1:
        return False, f"cmds={cmds!r}"
    _skill(missing_skill)
    _queries(missing_q)
    proc = _run_command(cmds[0], run_cwd,
                        {"<queries JSON file>": str(missing_q)})
    runs = list(out.glob("*-demo-triggers/triggers-result.json"))
    ok = (proc.returncode == 0
          and "no runtime adapter configured" in proc.stdout
          and len(runs) == 1
          and not list(cwd.iterdir())
          and not list(run_cwd.iterdir()))
    return ok, (f"rc={proc.returncode} runs={len(runs)} "
                f"cwd_empty={not list(cwd.iterdir())} "
                f"run_cwd_empty={not list(run_cwd.iterdir())}")


def _probe_copied_plugin(root):
    plugin = (pathlib.Path(root) / "it's my eval plugin").resolve()
    scripts = plugin / "skills" / "eval-runner" / "scripts"
    scripts.mkdir(parents=True)
    copied = scripts / "run_triggers.py"
    source = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        source = source.replace(OLD_BLOCK, NEW_BLOCK, 1)
    copied.write_text(source, encoding="utf-8")
    cwd = _cwd(root, "copy cwd it's")
    run_cwd = _cwd(root, "copy run cwd it's")
    missing_q = (pathlib.Path(root) / "copy q it's.json").resolve()
    skill = (pathlib.Path(root) / "copy skill it's").resolve()
    _skill(skill)
    out = (pathlib.Path(root) / "copy out it's").resolve()
    p = _run(copied, ["--skill-path", str(skill), "--queries", str(missing_q),
                      "--output-dir", str(out)], cwd)
    cmds = _commands(p.stdout + p.stderr)
    exp = _expected(copied, str(skill), "<queries JSON file>", out)
    _queries(missing_q)
    proc = (_run_command(cmds[0], run_cwd,
                         {"<queries JSON file>": str(missing_q)})
            if len(cmds) == 1 else subprocess.CompletedProcess([], 1, "", ""))
    ok = (p.returncode == 2 and cmds == [exp]
          and proc.returncode == 0
          and len(list(out.glob("*-demo-triggers/triggers-result.json"))) == 1
          and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
    return ok, (f"rc={p.returncode} cmds={cmds!r} exp={exp!r} "
                f"run_rc={proc.returncode}")


def _probe_benign_and_source(root):
    script = _script(root)
    skill = (pathlib.Path(root) / "benign skill it's").resolve()
    _skill(skill)
    queries = _queries((pathlib.Path(root) / "benign q it's.json").resolve())
    out = (pathlib.Path(root) / "benign out it's").resolve()
    cwd = _cwd(root, "benign cwd it's")
    p = _run(script, ["--skill-path", str(skill), "--queries", str(queries),
                      "--output-dir", str(out), "--quiet"], cwd)
    benign = (p.returncode == 0 and "`" not in p.stdout + p.stderr
              and "python3" not in p.stdout + p.stderr
              and not list(cwd.iterdir())
              and len(list(out.glob("*-demo-triggers/triggers-result.json"))) == 1)
    source = SCRIPT.read_text(encoding="utf-8")
    legacy_absent = all(phrase not in source for phrase in (
        'print(f"queries file not found: {queries_file}", file=sys.stderr)',
        'print(f"skill path has no SKILL.md: {skill_path}", file=sys.stderr)',
        'print("queries file must be a JSON list", file=sys.stderr)',
    ))
    helpers = all(tok in source for tok in (
        "def _quote_arg(", "def _remedy_command(", "import shlex",
        'queries_file=Path("<queries JSON file>")',
        'skill_path=Path("<skill directory>")'))
    ok = benign and legacy_absent and helpers
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helpers={helpers} rc={p.returncode}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism cwd it's")
    skill_a = _skill((pathlib.Path(root) / "first skill it's").resolve())
    skill_b = _skill((pathlib.Path(root) / "second skill it's").resolve())
    q_a = _queries((pathlib.Path(root) / "first q it's.json").resolve())
    q_b = _queries((pathlib.Path(root) / "second q it's.json").resolve())
    out_a = (pathlib.Path(root) / "first out it's").resolve()
    out_b = (pathlib.Path(root) / "second out it's").resolve()
    missing_a = (pathlib.Path(root) / "first missing it's.json").resolve()
    missing_b = (pathlib.Path(root) / "second missing it's.json").resolve()

    def call(skill, missing, out):
        p = _run(script, ["--skill-path", str(skill), "--queries", str(missing),
                          "--output-dir", str(out)], cwd)
        return p.stdout + p.stderr

    first = call(skill_a, missing_a, out_a)
    second = call(skill_a, missing_a, out_a)
    third = call(skill_b, missing_b, out_b)
    tokens_a = shlex.split(_commands(first)[0]) if len(_commands(first)) == 1 else []
    tokens_b = shlex.split(_commands(third)[0]) if len(_commands(third)) == 1 else []
    isolated = (str(skill_a) in tokens_a and str(skill_b) not in tokens_a
                and str(skill_b) in tokens_b and str(skill_a) not in tokens_b
                and str(missing_a) not in tokens_a
                and "<queries JSON file>" in tokens_a)
    ok = (bool(tokens_a) and bool(tokens_b)
          and first == second and first != third
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first == second} differs={first != third} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact,
    _probe_execute,
    _probe_copied_plugin,
    _probe_benign_and_source,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e494-triggers-"))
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
    print("run_triggers_refusal_remedy_quoting_root_anchoring_accuracy="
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
