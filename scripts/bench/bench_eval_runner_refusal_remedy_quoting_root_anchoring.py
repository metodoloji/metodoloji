#!/usr/bin/env python3
"""bench_eval_runner_refusal_remedy_quoting_root_anchoring — do run_evals refusals print runnable remedies?

    python3 scripts/bench/bench_eval_runner_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-491/raw/samples.jsonl
    python3 scripts/bench/bench_eval_runner_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. run_evals.py missing cases, missing SKILL.md, missing --variant-path, and missing variant SKILL.md refusals on spaced/apostrophe paths print exact quoted anchored run_evals.py commands carrying the resolved cases/skill/output/project paths, preserving the variant placeholder and dropping the old bare wording, with the caller cwd empty
  2. after supplying each diagnosed missing file, executing all four printed remedies from another spaced cwd completes cleanly with empty caller cwds
  3. a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted run_evals.py path, and the remedy executes from another spaced cwd
  4. a clean quality run stays command-free while the live source keeps shlex, _quote_arg, _remedy_command, the quoted remedies, and drops the old bare refusals
  5. repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own resolved paths and quoted script path, and leave caller cwds empty

`--broken` restores a raw unquoted command join (absolute script path and raw
paths) so spaced or apostrophe paths split into wrong arguments.

The metric is `eval_runner_refusal_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "run_evals.py"

THRESHOLD = "eval_runner_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "run_evals.py missing cases, missing SKILL.md, missing --variant-path, and missing variant SKILL.md refusals on spaced/apostrophe paths print exact quoted anchored run_evals.py commands carrying resolved paths, preserving the variant placeholder and dropping old bare wording with empty caller cwds",
    "after supplying each diagnosed missing file, executing all four printed remedies from another spaced cwd completes cleanly with empty caller cwds",
    "a copied plugin at a spaced/apostrophe path prints exact remedies anchored at its own quoted run_evals.py path and executes the remedy from another spaced cwd",
    "a clean quality run stays command-free while the live source keeps quoting helpers and quoted remedies and drops the old bare refusals",
    "repeated refusals across two spaced/apostrophe project roots are byte-identical, anchor each remedy at its own resolved paths and quoted script path, and leave caller cwds empty",
)

REQUIRED_TOKENS = (
    "import shlex",
    "def _quote_arg(",
    "def _remedy_command(",
    "return shlex.quote(text)",
    '_quote_arg("<variant skill directory>")',
    "— run `{remedy}`",
)

LEGACY_BARE = (
    'print(f"cases file not found: {cases_file}", file=sys.stderr)',
    'print(f"skill path has no SKILL.md: {skill_path}", file=sys.stderr)',
    'print("--mode variant requires --variant-path", file=sys.stderr)',
    'print(f"variant path has no SKILL.md: {variant_path}",',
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


def _build_plugin_copy(root: pathlib.Path) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    copied = plugin / "skills" / "eval-runner" / "scripts" / "run_evals.py"
    copied.parent.mkdir(parents=True)
    source = SCRIPT.read_text(encoding="utf-8")
    if _BROKEN:
        pattern = re.compile(r"def _quote_arg\(.*?(?=\ndef main\()", re.S)
        replacement = (
            'def _remedy_command(args, *, cases=None, skill_path=None, '
            'variant_path=None):\n'
            '    cases_path = (cases if cases is not None else args.cases).resolve()\n'
            '    skill_dir = (skill_path if skill_path is not None '
            'else args.skill_path).resolve()\n'
            '    out_dir = args.output_dir.resolve()\n'
            '    project_root = (args.project_root.resolve() '
            'if args.project_root else cases_path.parent)\n'
            '    parts = ["python3", str(Path(__file__).resolve()), '
            '"--cases", str(cases_path), "--skill-path", str(skill_dir), '
            '"--output-dir", str(out_dir)]\n'
            '    if args.mode != "quality":\n'
            '        parts += ["--mode", args.mode]\n'
            '    if variant_path is not None:\n'
            '        parts += ["--variant-path", str(variant_path.resolve())]\n'
            '    elif args.mode == "variant":\n'
            '        parts += ["--variant-path", "<variant skill directory>"]\n'
            '    parts += ["--project-root", str(project_root)]\n'
            '    return " ".join(parts)\n\n\n')
        source, count = pattern.subn(replacement, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite copied script for --broken")
    copied.write_text(source, encoding="utf-8")
    return copied


def _active_script(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return SCRIPT
    return _build_plugin_copy(root)


def _run(script: pathlib.Path, argv: list[str], cwd: pathlib.Path,
         env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL, cwd=str(cwd),
        env=env if env is not None else _env())


def _sq(text: object) -> str:
    return shlex.quote(str(text))


def _expected_cmd(script: pathlib.Path, cases: pathlib.Path,
                  skill: pathlib.Path, out: pathlib.Path,
                  project_root: pathlib.Path, *extra: str) -> str:
    parts = [
        "python3", _sq(script.resolve()),
        "--cases", _sq(cases.resolve()),
        "--skill-path", _sq(skill.resolve()),
        "--output-dir", _sq(out.resolve()),
        *extra,
        "--project-root", _sq(project_root.resolve()),
    ]
    return " ".join(parts)


def _commands(stderr: str) -> list[str]:
    return re.findall(r"`(python3 [^`\n]+?)`", stderr)


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens[0] = sys.executable
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120, stdin=subprocess.DEVNULL,
        cwd=str(cwd), env=_env())


def _paths(root: pathlib.Path, label: str):
    project = (pathlib.Path(root) / f"{label} it's project").resolve()
    out = project / "eval output"
    cases = project / "cases it's file.json"
    skill = project / "skill it's dir"
    variant = project / "variant it's dir"
    project.mkdir(parents=True, exist_ok=True)
    return project, cases, skill, variant, out


def _base_args(cases, skill, out, *extra):
    return ["--cases", str(cases), "--skill-path", str(skill),
            "--output-dir", str(out), *extra]


def _probe_exact_refusal(root):
    script = _active_script(root)
    project, cases, skill, variant, out = _paths(root, "first")
    cwd = _cwd(root, "exact cwd")
    skill.mkdir(parents=True, exist_ok=True)

    missing_cases = _run(script, _base_args(cases, skill, out), cwd)
    cmds_cases = _commands(missing_cases.stderr)
    expected_cases = _expected_cmd(script, cases, skill, out, project)

    cases.write_text("[]", encoding="utf-8")
    missing_skill = _run(script, _base_args(cases, skill, out), cwd)
    cmds_skill = _commands(missing_skill.stderr)
    expected_skill = _expected_cmd(script, cases, skill, out, project)

    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    missing_variant = _run(
        script, _base_args(cases, skill, out, "--mode", "variant"), cwd)
    cmds_variant = _commands(missing_variant.stderr)
    expected_variant = _expected_cmd(
        script, cases, skill, out, project, "--mode", "variant",
        "--variant-path", '"<variant skill directory>"')

    variant.mkdir(parents=True, exist_ok=True)
    bad_variant = _run(
        script, _base_args(cases, skill, out, "--mode", "variant",
                           "--variant-path", str(variant)), cwd)
    cmds_bad_variant = _commands(bad_variant.stderr)
    expected_bad_variant = _expected_cmd(
        script, cases, skill, out, project, "--mode", "variant",
        "--variant-path", _sq(variant.resolve()))

    refusal_lines = [
        missing_cases.stderr, missing_skill.stderr,
        missing_variant.stderr, bad_variant.stderr,
    ]
    old_exact = (
        f"cases file not found: {cases.resolve()}",
        f"skill path has no SKILL.md: {skill.resolve()}",
        "--mode variant requires --variant-path",
        f"variant path has no SKILL.md: {variant.resolve()}",
    )
    bare_absent = all(
        phrase not in text
        for text, old in zip(refusal_lines, old_exact)
        for phrase in (old + "\n",))
    quoted = _sq(script.resolve())
    expected_all = (expected_cases, expected_skill, expected_variant,
                    expected_bad_variant)
    cmds_all = (cmds_cases, cmds_skill, cmds_variant, cmds_bad_variant)
    ok = (
        all(p.returncode == 2 and p.stdout == "" for p in
            (missing_cases, missing_skill, missing_variant, bad_variant))
        and all(len(cmds) == 1 and cmds[0] == expected
                for cmds, expected in zip(cmds_all, expected_all))
        and all(quoted in expected for expected in expected_all)
        and '"<variant skill directory>"' in expected_variant
        and bare_absent
        and not list(cwd.iterdir()))
    return ok, (f"rc={[p.returncode for p in (missing_cases, missing_skill, missing_variant, bad_variant)]} "
                f"cmds={cmds_all!r} expected={expected_all!r} "
                f"bare_absent={bare_absent} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_refusal(root):
    script = _active_script(root)
    project, cases, skill, variant, out = _paths(root, "exec")
    cwd = _cwd(root, "exec cwd")
    other = _cwd(root, "other call cwd")
    skill.mkdir(parents=True, exist_ok=True)

    missing_cases = _run(script, _base_args(cases, skill, out), cwd)
    cmds_cases = _commands(missing_cases.stderr)
    cases.write_text("[]", encoding="utf-8")

    missing_skill = _run(script, _base_args(cases, skill, out), cwd)
    cmds_skill = _commands(missing_skill.stderr)
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")

    missing_variant = _run(
        script, _base_args(cases, skill, out, "--mode", "variant"), cwd)
    cmds_variant = _commands(missing_variant.stderr)
    variant.mkdir(parents=True, exist_ok=True)
    (variant / "SKILL.md").write_text("# variant\n", encoding="utf-8")

    bad_variant_dir = project / "broken variant it's dir"
    bad_variant_dir.mkdir(parents=True, exist_ok=True)
    bad_variant = _run(
        script, _base_args(cases, skill, out, "--mode", "variant",
                           "--variant-path", str(bad_variant_dir)), cwd)
    cmds_bad_variant = _commands(bad_variant.stderr)
    (bad_variant_dir / "SKILL.md").write_text("# variant\n", encoding="utf-8")

    if not (len(cmds_cases) == len(cmds_skill) == len(cmds_variant)
            == len(cmds_bad_variant) == 1):
        return False, (f"cmds missing: {cmds_cases!r} {cmds_skill!r} "
                       f"{cmds_variant!r} {cmds_bad_variant!r}")

    commands = [
        cmds_cases[0],
        cmds_skill[0],
        cmds_variant[0].replace('"<variant skill directory>"', _sq(variant)),
        cmds_bad_variant[0],
    ]
    results = [_run_printed(command, other) for command in commands]
    results_ok = all(r.returncode == 0 for r in results)
    out_has_runs = out.is_dir() and any(out.iterdir())
    ok = (results_ok and out_has_runs
          and not list(other.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={[r.returncode for r in results]} "
                f"stderr={[r.stderr[:120] for r in results]!r} "
                f"out_has_runs={out_has_runs} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_copied_plugin(root):
    copied = _build_plugin_copy(root)
    project, cases, skill, _variant, out = _paths(root, "copied")
    cwd = _cwd(root, "copied cwd")
    other = _cwd(root, "copied call cwd")
    skill.mkdir(parents=True, exist_ok=True)
    refusal = _run(copied, _base_args(cases, skill, out), cwd)
    cmds = _commands(refusal.stderr)
    expected = _expected_cmd(copied, cases, skill, out, project)
    cases.write_text("[]", encoding="utf-8")
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    executes = False
    if len(cmds) == 1:
        proc = _run_printed(cmds[0], other)
        executes = proc.returncode == 0 and out.is_dir() and any(out.iterdir())
    quoted = _sq(copied.resolve())
    ok = (refusal.returncode == 2 and cmds == [expected]
          and quoted in expected and executes
          and not list(other.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={refusal.returncode} cmds={cmds!r} "
                f"expected={expected!r} quoted={quoted!r} "
                f"executes={executes} "
                f"cwd_empty={not list(other.iterdir())}")


def _probe_benign_and_source(root):
    script = _active_script(root)
    project, cases, skill, _variant, out = _paths(root, "benign")
    cwd = _cwd(root, "benign cwd")
    cases.write_text("[]", encoding="utf-8")
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    proc = _run(script, _base_args(cases, skill, out, "--quiet"), cwd)
    text = proc.stdout + proc.stderr
    benign = (
        proc.returncode == 0
        and "`" not in text
        and "python3" not in text
        and "run_evals.py" not in text
        and "--cases" not in text
        and "--skill-path" not in text
        and "--output-dir" not in text
        and "--project-root" not in text
        and not list(cwd.iterdir()))
    source = script.read_text(encoding="utf-8")
    missing = [token for token in REQUIRED_TOKENS if token not in source]
    legacy_absent = all(phrase not in source for phrase in LEGACY_BARE)
    ok = benign and not missing and legacy_absent
    return ok, (f"benign={benign} rc={proc.returncode} "
                f"missing={missing!r} legacy_absent={legacy_absent} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _active_script(root)
    cwd = _cwd(root, "determinism cwd")
    project_a, cases_a, skill_a, _variant_a, out_a = _paths(root, "first")
    project_b, cases_b, skill_b, _variant_b, out_b = _paths(root, "second")
    skill_a.mkdir(parents=True, exist_ok=True)
    skill_b.mkdir(parents=True, exist_ok=True)
    a1 = _run(script, _base_args(cases_a, skill_a, out_a), cwd)
    a2 = _run(script, _base_args(cases_a, skill_a, out_a), cwd)
    b = _run(script, _base_args(cases_b, skill_b, out_b), cwd)
    cmd_a = _commands(a1.stderr)
    cmd_b = _commands(b.stderr)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a = str(project_a)
    root_b = str(project_b)
    script_text = str(script.resolve())
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b)
    quoted = script_text in tokens_a and script_text in tokens_b
    ok = (a1.returncode == a2.returncode == b.returncode == 2
          and a1.stderr == a2.stderr
          and a1.stderr != b.stderr
          and isolated and quoted
          and not list(cwd.iterdir()))
    return ok, (f"rc={[a1.returncode, a2.returncode, b.returncode]} "
                f"repeat_equal={a1.stderr == a2.stderr} "
                f"differs={a1.stderr != b.stderr} "
                f"isolated={isolated} quoted={quoted} "
                f"cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_refusal,
    _probe_execute_refusal,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e491-eval-remedy-"))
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
    print("eval_runner_refusal_remedy_quoting_root_anchoring_accuracy="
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
