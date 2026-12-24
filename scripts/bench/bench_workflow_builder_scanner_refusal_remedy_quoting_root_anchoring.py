#!/usr/bin/env python3
"""bench_workflow_builder_scanner_refusal_remedy_quoting_root_anchoring — do workflow-builder scanner refusals quote runnable commands?

    python3 scripts/bench/bench_workflow_builder_scanner_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-495/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_builder_scanner_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the four workflow-builder scanners refuse a missing skill directory on spaced/apostrophe roots with exact quoted anchored commands that preserve --output and --include-fenced, drop the bare refusal wording, and leave the caller cwd empty
  2. the printed refusal commands execute from another spaced cwd once the placeholder points at a real skill directory, producing JSON or the requested output file and leaving caller cwds empty
  3. a copied plugin at a spaced/apostrophe path quotes its own scanner script paths for every refusal and the printed commands run from another spaced cwd
  4. valid invocations emit command-free output while the active source keeps the quoting helper and drops the bare refusal strings
  5. repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own script and output paths, and leave caller cwds empty

`--broken` restores the pre-fix bare refusal messages without quoted
anchored commands.

The metric is `workflow_builder_scanner_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPTS = ROOT / "skills" / "workflow-builder" / "scripts"

THRESHOLD = (
    "workflow_builder_scanner_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"
)

PROBE_NAMES = (
    "the four workflow-builder scanners refuse a missing skill directory on spaced/apostrophe roots with exact quoted anchored commands that preserve --output and --include-fenced, drop the bare refusal wording, and leave the caller cwd empty",
    "the printed refusal commands execute from another spaced cwd once the placeholder points at a real skill directory, producing JSON or the requested output file and leaving caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own scanner script paths for every refusal and the printed commands run from another spaced cwd",
    "valid invocations emit command-free output while the active source keeps the quoting helper and drops the bare refusal strings",
    "repeated refusals across two spaced/apostrophe roots are byte-identical, anchor each command at its own script and output paths, and leave caller cwds empty",
)

SCANNERS = (
    "prepass-prompt-metrics.py",
    "prepass-workflow-integrity.py",
    "scan-path-standards.py",
    "scan-scripts.py",
)

VALID_SKILL = """---
name: demo
description: demo skill
---

# Demo

A small skill used by the deterministic workflow-builder scanner bench.
"""

_BROKEN = False

NEW_BLOCKS = {
    "prepass-prompt-metrics.py": (
        '    if not args.skill_path.is_dir():\n'
        '        remedy = _remedy_command(args)\n'
        '        print(f"error: {args.skill_path} is not a directory — run `{remedy}`",\n'
        '              file=sys.stderr)\n'
        '        return 2',
        '    if not args.skill_path.is_dir():\n'
        '        print(f"error: {args.skill_path} is not a directory", file=sys.stderr)\n'
        '        return 2',
    ),
    "prepass-workflow-integrity.py": (
        '    if not args.skill_path.is_dir():\n'
        '        remedy = _remedy_command(args)\n'
        '        print(f"Error: {args.skill_path} is not a directory — run `{remedy}`",\n'
        '              file=sys.stderr)\n'
        '        return 2',
        '    if not args.skill_path.is_dir():\n'
        '        print(f"Error: {args.skill_path} is not a directory", file=sys.stderr)\n'
        '        return 2',
    ),
    "scan-path-standards.py": (
        '    if not args.skill_path.is_dir():\n'
        '        remedy = _remedy_command(args)\n'
        '        print(f"Error: {args.skill_path} is not a directory — run `{remedy}`",\n'
        '              file=sys.stderr)\n'
        '        return 2',
        '    if not args.skill_path.is_dir():\n'
        '        print(f"Error: {args.skill_path} is not a directory", file=sys.stderr)\n'
        '        return 2',
    ),
    "scan-scripts.py": (
        '    if not args.skill_path.is_dir():\n'
        '        remedy = _remedy_command(args)\n'
        '        print(f"Error: {args.skill_path} is not a directory — run `{remedy}`",\n'
        '              file=sys.stderr)\n'
        '        return 2',
        '    if not args.skill_path.is_dir():\n'
        '        print(f"Error: {args.skill_path} is not a directory", file=sys.stderr)\n'
        '        return 2',
    ),
}


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT", "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    return env


def _scripts(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPTS
    dest = (pathlib.Path(root) / "it's my plugin" / "skills"
            / "workflow-builder" / "scripts")
    if not dest.exists():
        shutil.copytree(SCRIPTS, dest,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name, (new, old) in NEW_BLOCKS.items():
            path = dest / name
            source = path.read_text(encoding="utf-8")
            if new not in source:
                raise AssertionError(f"could not locate refusal block for --broken: {name}")
            path.write_text(source.replace(new, old, 1), encoding="utf-8")
    return dest


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _skill(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(VALID_SKILL, encoding="utf-8")
    return path


def _run(script: pathlib.Path, argv: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _expected(name: str, scripts_dir: pathlib.Path, output: pathlib.Path,
              *, include_fenced: bool = False) -> str:
    parts = ["python3", shlex.quote(str((scripts_dir / name).resolve())),
             '"<skill directory>"',
             "--output", shlex.quote(str(output.resolve()))]
    if include_fenced:
        parts.append("--include-fenced")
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


def _missing_result(scripts_dir: pathlib.Path, name: str,
                    missing: pathlib.Path, out: pathlib.Path,
                    cwd: pathlib.Path, *extra: str) -> tuple[bool, str, str]:
    script = scripts_dir / name
    argv = [str(missing), "--output", str(out), *extra]
    p = _run(script, argv, cwd)
    text = p.stdout + p.stderr
    cmds = _commands(text)
    exp = _expected(name, scripts_dir, out,
                    include_fenced="--include-fenced" in extra)
    legacy = any(phrase in text for phrase in (
        f"Error: {missing} is not a directory ",
        f"error: {missing} is not a directory ",
    )) and " — run `" not in text
    ok = (p.returncode == 2 and cmds == [exp]
          and "is not a directory — run `" in text
          and text.count(" — run `") == 1
          and not legacy
          and not list(cwd.iterdir()))
    return ok, f"rc={p.returncode} cmds={cmds!r} exp={exp!r}", (cmds[0] if len(cmds) == 1 else "")


def _probe_exact(root):
    scripts_dir = _scripts(root)
    missing = (pathlib.Path(root) / "missing it's skill").resolve()
    out = (pathlib.Path(root) / "out it's").resolve()
    cwd = _cwd(root, "exact it's cwd")
    results = []
    for name in SCANNERS:
        extra = ("--include-fenced",) if name == "scan-path-standards.py" else ()
        ok, detail, _cmd = _missing_result(
            scripts_dir, name, missing, out, cwd, *extra)
        results.append((ok, f"{name}: {detail}"))
    return all(item[0] for item in results), " | ".join(item[1] for item in results)


def _probe_execute(root):
    scripts_dir = _scripts(root)
    cwd = _cwd(root, "exec it's cwd")
    results = []
    for name in SCANNERS:
        missing = (pathlib.Path(root) / f"later it's skill {name}").resolve()
        out = (pathlib.Path(root) / f"exec out it's {name}").resolve()
        run_cwd = _cwd(root, f"run cwd it's {name}")
        p = _run(scripts_dir / name,
                 [str(missing), "--output", str(out)], cwd)
        cmds = _commands(p.stdout + p.stderr)
        if len(cmds) != 1:
            results.append((False, f"{name}: cmds={cmds!r}"))
            continue
        _skill(missing)
        proc = _run_command(cmds[0], run_cwd,
                            {"<skill directory>": str(missing)})
        produced = out.is_file()
        parsed = False
        if produced:
            try:
                parsed = isinstance(json.loads(out.read_text(encoding="utf-8")), dict)
            except ValueError:
                parsed = False
        ok = (proc.returncode in (0, 1)
              and produced and parsed
              and not list(cwd.iterdir())
              and not list(run_cwd.iterdir()))
        results.append((ok, f"{name}: rc={proc.returncode} produced={produced} "
                            f"parsed={parsed} cwd_empty={not list(cwd.iterdir())}"))
    return all(item[0] for item in results), " | ".join(item[1] for item in results)


def _copied_scripts(root: pathlib.Path) -> pathlib.Path:
    dest = (pathlib.Path(root) / "it's my copied plugin" / "skills"
            / "workflow-builder" / "scripts")
    if not dest.exists():
        shutil.copytree(SCRIPTS, dest,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if _BROKEN:
            for name, (new, old) in NEW_BLOCKS.items():
                path = dest / name
                source = path.read_text(encoding="utf-8")
                if new not in source:
                    raise AssertionError(f"could not locate refusal block for --broken: {name}")
                path.write_text(source.replace(new, old, 1), encoding="utf-8")
    return dest


def _probe_copied_plugin(root):
    scripts_dir = _copied_scripts(root)
    cwd = _cwd(root, "copy cwd it's")
    run_cwd = _cwd(root, "copy run cwd it's")
    missing = (pathlib.Path(root) / "copy missing it's skill").resolve()
    skill = (pathlib.Path(root) / "copy real it's skill").resolve()
    _skill(skill)
    results = []
    for name in SCANNERS:
        out = (pathlib.Path(root) / f"copy out it's {name}").resolve()
        p = _run(scripts_dir / name,
                 [str(missing), "--output", str(out)], cwd)
        cmds = _commands(p.stdout + p.stderr)
        exp = _expected(name, scripts_dir, out)
        proc = (_run_command(cmds[0], run_cwd,
                             {"<skill directory>": str(skill)})
                if len(cmds) == 1 else subprocess.CompletedProcess([], 1, "", ""))
        parsed = False
        if out.is_file():
            try:
                parsed = isinstance(json.loads(out.read_text(encoding="utf-8")), dict)
            except ValueError:
                parsed = False
        ok = (p.returncode == 2 and cmds == [exp]
              and str(scripts_dir / name) in shlex.split(cmds[0])
              and proc.returncode in (0, 1) and parsed
              and not list(cwd.iterdir()) and not list(run_cwd.iterdir()))
        results.append((ok, f"{name}: rc={p.returncode} cmds={cmds!r} "
                            f"exp={exp!r} run_rc={proc.returncode} parsed={parsed}"))
    return all(item[0] for item in results), " | ".join(item[1] for item in results)


def _probe_benign_and_source(root):
    scripts_dir = _scripts(root)
    skill = (pathlib.Path(root) / "benign skill it's").resolve()
    _skill(skill)
    cwd = _cwd(root, "benign cwd it's")
    benign = True
    details = []
    for name in SCANNERS:
        p = _run(scripts_dir / name, [str(skill)], cwd)
        text = p.stdout + p.stderr
        ok = (p.returncode in (0, 1)
              and "`" not in text
              and "python3" not in text
              and "--output" not in text
              and not list(cwd.iterdir()))
        benign = benign and ok
        details.append(f"{name}:rc={p.returncode},clean={ok}")
    legacy_absent = True
    helpers = True
    for name in SCANNERS:
        source = (scripts_dir / name).read_text(encoding="utf-8")
        new, old = NEW_BLOCKS[name]
        if old in source:
            legacy_absent = False
        if new not in source:
            legacy_absent = False
        if not all(tok in source for tok in (
                "import shlex", "def _remedy_command(",
                '"<skill directory>"', "--output")):
            helpers = False
    ok = benign and legacy_absent and helpers
    return ok, (f"benign={benign} legacy_absent={legacy_absent} "
                f"helpers={helpers} {';'.join(details)}")


def _probe_two_roots_deterministic(root):
    scripts_dir = _scripts(root)
    cwd = _cwd(root, "determinism cwd it's")
    missing_a = (pathlib.Path(root) / "first it's missing").resolve()
    missing_b = (pathlib.Path(root) / "second it's missing").resolve()
    out_a = (pathlib.Path(root) / "first out it's").resolve()
    out_b = (pathlib.Path(root) / "second out it's").resolve()

    def call(name, missing, out):
        p = _run(scripts_dir / name,
                 [str(missing), "--output", str(out)], cwd)
        return p.stdout + p.stderr

    all_ok = True
    details = []
    for name in SCANNERS:
        first = call(name, missing_a, out_a)
        second = call(name, missing_a, out_a)
        third = call(name, missing_b, out_b)
        cmds_a = _commands(first)
        cmds_b = _commands(third)
        tokens_a = shlex.split(cmds_a[0]) if len(cmds_a) == 1 else []
        tokens_b = shlex.split(cmds_b[0]) if len(cmds_b) == 1 else []
        script_path = str((scripts_dir / name).resolve())
        isolated = (script_path in tokens_a and script_path in tokens_b
                    and str(out_a) in tokens_a and str(out_b) not in tokens_a
                    and str(out_b) in tokens_b and str(out_a) not in tokens_b
                    and str(missing_a) not in tokens_a
                    and "<skill directory>" in tokens_a)
        ok = (bool(tokens_a) and bool(tokens_b)
              and first == second and first != third
              and isolated and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"{name}:repeat={first == second},differs={first != third},"
                       f"isolated={isolated}")
    return all_ok, " | ".join(details)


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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e495-wb-scan-"))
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
    print("workflow_builder_scanner_refusal_remedy_quoting_root_anchoring_accuracy="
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
