#!/usr/bin/env python3
"""bench_chain_gate_usage_remedy_quoting_root_anchoring — do chain-gate usage refusals print runnable remedies?

    python3 scripts/bench/bench_chain_gate_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-527/raw/samples.jsonl
    python3 scripts/bench/bench_chain_gate_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a no-argument refusal prints the exact quoted anchored chain-gate command with stage and project-root placeholders, keeps the required-stage diagnosis, drops the bare usage block, and leaves the caller cwd empty
  2. an unrecognized flag refusal on a spaced/apostrophe project preserves the supplied stage, slug and resolved project root, drops the unknown flag and the bare usage block, and leaves the caller cwd empty
  3. invalid stage choices (direct, equals syntax and with equals-syntax slug) print exact quoted anchored commands with a stage placeholder, resolve a relative project root, preserve siblings and leave the caller cwd empty
  4. dangling --stage, --slug and --project-root values print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis and leave the caller cwd empty
  5. filling the printed stage and project-root placeholders and running the command from another spaced cwd passes the implementation-readiness gate on a valid fixture while caller cwds stay empty; a complete command with a dropped unknown flag also runs
  6. a copied plugin at a spaced/apostrophe path quotes its own chain-gate.py and executes its filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, and benign valid output stays command-free
  7. repeated invalid-stage refusals across two spaced/apostrophe project roots are byte-identical per project, differ between projects, anchor each at its own resolved root, and leave caller cwds empty

`--broken` copies the script with its top-level parser restored to plain
`argparse.ArgumentParser`, reproducing the pre-fix bare usage block and
command-free refusal.

The metric is `chain_gate_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "hooks" / "scripts" / "chain-gate.py"
CREATE_RECORD = ROOT / "scripts" / "create-record.py"

PLACEHOLDER_STAGE = "<stage>"
PLACEHOLDER_SLUG = "<slug>"
PLACEHOLDER_ROOT = "<project-root>"

PRODUCT_PARSER = (
    '    ap = _AnchoredParser(description="Chain stage gate (dispatches to the owners)")'
)
LEGACY_PARSER = (
    '    ap = argparse.ArgumentParser(description="Chain stage gate (dispatches to the owners)")'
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
        r"`(python3 [^`\n]*chain-gate\.py[^`\n]+?)`", text)]


def _legacy(text: str) -> bool:
    return ("usage: chain-gate.py" in text
            or "chain-gate.py: error:" in text)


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


def _copied_plugin(root, *, broken: bool, fixture_root=None) -> pathlib.Path:
    base = fixture_root if fixture_root is not None else root
    plugin = (pathlib.Path(base) / "it's a copied chain-gate plugin").resolve()
    hooks_scripts = plugin / "hooks" / "scripts"
    hooks_scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if broken:
        if PRODUCT_PARSER not in text:
            raise AssertionError("chain-gate parser changed; update the bench control")
        text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (hooks_scripts / "chain-gate.py").write_text(text, encoding="utf-8")
    modules_src = ROOT / "hooks" / "engine" / "modules"
    modules_dst = plugin / "hooks" / "engine" / "modules"
    modules_dst.mkdir(parents=True, exist_ok=True)
    for src in modules_src.glob("*.py"):
        shutil.copy2(src, modules_dst / src.name)
    (plugin / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(CREATE_RECORD, plugin / "scripts" / "create-record.py")
    return hooks_scripts / "chain-gate.py"


def _script(root=None) -> pathlib.Path:
    if _BROKEN:
        return _copied_plugin(root, broken=True)
    return SCRIPT


def _make_fixture(root, name: str) -> pathlib.Path:
    project = _project(root, name)
    stories = project / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    (stories / "S-001.md").write_text(
        "# Story: S-001 — demo\n\n"
        "- **Status:** in-progress\n"
        "- **Rigor Tier:** 2\n\n"
        "Sprint: SP-001\n",
        encoding="utf-8",
    )
    env = _env()
    for args in (
        [
            "--kind", "sp", "--id", "SP-001", "--title", "demo",
            "--field", "Readiness input=IR-001",
            "--field", "Sprint goal=fixture goal",
            "--field", "Stories=S-001",
        ],
        [
            "--kind", "ir", "--id", "IR-001", "--title", "readiness",
            "--field", "Research inputs=E-900",
            "--field", "Success criteria=fixture readiness",
            "--field", "Decision=READY",
            "--field", "Next step=sprint planning",
            "--field", "Status=READY",
        ],
    ):
        proc = subprocess.run(
            [sys.executable, str(CREATE_RECORD), "--project-root", str(project), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, stdin=subprocess.DEVNULL, cwd=str(project), env=env,
        )
        if proc.returncode != 0:
            raise AssertionError(f"fixture create-record failed: {proc.stderr}")
    return project


def _probe_missing_stage(root):
    script = _script(root)
    cwd = _cwd(root, "caller it's cwd")
    proc = _cli(script, [], cwd)
    out = proc.stderr + proc.stdout
    commands = _commands(out)
    expected = _expected(script, [
        "--stage", PLACEHOLDER_STAGE,
        "--project-root", PLACEHOLDER_ROOT,
    ])
    ok = (proc.returncode == 2 and commands == [expected]
          and "required: --stage" in out and not _legacy(out)
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={commands == [expected]} "
                f"legacy={_legacy(out)} cwd_empty={not list(cwd.iterdir())}")


def _probe_unknown_flag(root):
    script = _script(root)
    project = _project(root, "project it's spaced")
    cwd = _cwd(root, "caller it's cwd")
    args = [
        "--stage", "story", "--slug", "S-001",
        "--project-root", str(project), "--bogus",
    ]
    proc = _cli(script, args, cwd)
    out = proc.stderr + proc.stdout
    commands = _commands(out)
    expected = _expected(script, [
        "--stage", "story", "--slug", "S-001",
        "--project-root", str(project.resolve()),
    ])
    ok = (proc.returncode == 2 and commands == [expected]
          and "unrecognized arguments: --bogus" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={commands == [expected]} "
                f"legacy={_legacy(out)} cwd_empty={not list(cwd.iterdir())}")


def _probe_invalid_choices(root):
    script = _script(root)
    project = _project(root, "relative it's project")
    cwd = project / "nested caller"
    cwd.mkdir(parents=True, exist_ok=True)
    cases = (
        (["--project-root", "..", "--stage", "galaxy", "--slug", "S-042"],
         ["--stage", PLACEHOLDER_STAGE, "--slug", "S-042"]),
        (["--project-root=..", "--stage=galaxy"],
         ["--stage", PLACEHOLDER_STAGE]),
        (["--project-root", "..", "--stage=galaxy", "--slug=S-009"],
         ["--stage", PLACEHOLDER_STAGE, "--slug", "S-009"]),
    )
    details = []
    all_ok = True
    for args, parts in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected(script, [
            *parts, "--project-root", str(project.resolve())])
        ok = (proc.returncode == 2 and commands == [expected]
              and "invalid choice" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_dangling_values(root):
    script = _script(root)
    project = _project(root, "dangling it's project")
    cwd = _cwd(root, "dangling caller it's cwd")
    cases = (
        (["--stage"],
         ["--stage", PLACEHOLDER_STAGE, "--project-root", PLACEHOLDER_ROOT]),
        (["--stage", "story", "--slug"],
         ["--stage", "story", "--slug", PLACEHOLDER_SLUG,
          "--project-root", PLACEHOLDER_ROOT]),
        (["--stage", "story", "--slug", "S-001", "--project-root"],
         ["--stage", "story", "--slug", "S-001",
          "--project-root", PLACEHOLDER_ROOT]),
        (["--stage", "story", "--slug", "S-001",
          "--project-root", str(project), "--project-root"],
         ["--stage", "story", "--slug", "S-001",
          "--project-root", PLACEHOLDER_ROOT]),
    )
    details = []
    all_ok = True
    for args, parts in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        commands = _commands(out)
        expected = _expected(script, parts)
        ok = (proc.returncode == 2 and commands == [expected]
              and "expected one argument" in out and not _legacy(out)
              and not list(cwd.iterdir()))
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={commands == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_placeholders(root):
    script = _script(root)
    fixture = _make_fixture(root, "filled it's fixture")
    cwd = _cwd(root, "execute it's cwd")
    cwd2 = _cwd(root, "execute second it's cwd")

    refusal = _cli(script, [], cwd)
    commands = _commands(refusal.stderr + refusal.stdout)
    filled = ""
    if len(commands) == 1:
        filled = (
            commands[0]
            .replace(_quote(PLACEHOLDER_STAGE), _quote("implementation-readiness"))
            .replace(_quote(PLACEHOLDER_ROOT), _quote(str(fixture)))
        )
    run1 = _run(filled, cwd2) if filled else None
    first_ok = (
        refusal.returncode == 2 and run1 is not None and run1.returncode == 0
        and "pass the schema check" in run1.stdout
        and not list(cwd.iterdir()) and not list(cwd2.iterdir())
    )

    complete = _cli(script, [
        "--stage", "implementation-readiness", "--slug", "S-001",
        "--project-root", str(fixture), "--bogus",
    ], cwd)
    complete_commands = _commands(complete.stderr + complete.stdout)
    run2 = _run(complete_commands[0], cwd2) if len(complete_commands) == 1 else None
    second_ok = (
        complete.returncode == 2 and run2 is not None and run2.returncode == 0
        and "pass the schema check" in run2.stdout
        and not list(cwd.iterdir()) and not list(cwd2.iterdir())
    )
    ok = first_ok and second_ok
    return ok, (f"first={first_ok} second={second_ok} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(cwd2.iterdir())}")


def _probe_copied_plugin(root):
    copied = _copied_plugin(root, broken=_BROKEN)
    fixture = _make_fixture(root, "copied fixture it's project")
    cwd = _cwd(root, "copied caller it's cwd")
    refusal = _cli(copied, ["--stage", "galaxy"], cwd)
    out = refusal.stderr + refusal.stdout
    commands = _commands(out)
    expected = _expected(copied, [
        "--stage", PLACEHOLDER_STAGE,
        "--project-root", PLACEHOLDER_ROOT,
    ])
    quoted = (refusal.returncode == 2 and commands == [expected]
              and "invalid choice" in out and not _legacy(out)
              and not list(cwd.iterdir()))

    executed = False
    if len(commands) == 1:
        filled = (
            commands[0]
            .replace(_quote(PLACEHOLDER_STAGE), _quote("implementation-readiness"))
            .replace(_quote(PLACEHOLDER_ROOT), _quote(str(fixture)))
        )
        run_cwd = _cwd(root, "copied execute it's cwd")
        run = _run(filled, run_cwd)
        executed = (run.returncode == 0
                    and "pass the schema check" in run.stdout
                    and not list(run_cwd.iterdir()))

    live = SCRIPT.read_text(encoding="utf-8")
    helper = (
        "class _AnchoredParser(argparse.ArgumentParser):" in live
        and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
        and PRODUCT_PARSER in live
    )
    legacy_absent = LEGACY_PARSER not in live

    benign = _cli(SCRIPT, [
        "--stage", "implementation-readiness",
        "--project-root", str(fixture),
    ], cwd)
    clean = (
        benign.returncode == 0
        and "pass the schema check" in benign.stdout
        and "`" not in benign.stdout + benign.stderr
        and not _commands(benign.stdout + benign.stderr)
        and not list(cwd.iterdir())
    )
    ok = (quoted and executed and helper and legacy_absent and clean)
    return ok, (f"quoted={quoted} executed={executed} helper={helper} "
                f"legacy_absent={legacy_absent} clean={clean}")


def _probe_determinism(root):
    script = _script(root)
    project_a = _project(root, "first usage it's project")
    project_b = _project(root, "second usage it's project")
    cwd_a = _cwd(root, "first usage it's cwd")
    cwd_b = _cwd(root, "second usage it's cwd")

    def argv(project):
        return ["--project-root", str(project), "--stage", "galaxy",
                "--slug", "S-777"]

    first_a = _cli(script, argv(project_a), cwd_a)
    second_a = _cli(script, argv(project_a), cwd_a)
    first_b = _cli(script, argv(project_b), cwd_b)
    out_a1 = first_a.stderr + first_a.stdout
    out_a2 = second_a.stderr + second_a.stdout
    out_b1 = first_b.stderr + first_b.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    expected_a = _expected(script, [
        "--stage", PLACEHOLDER_STAGE, "--slug", "S-777",
        "--project-root", str(project_a.resolve())])
    expected_b = _expected(script, [
        "--stage", PLACEHOLDER_STAGE, "--slug", "S-777",
        "--project-root", str(project_b.resolve())])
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
    _probe_missing_stage,
    _probe_unknown_flag,
    _probe_invalid_choices,
    _probe_dangling_values,
    _probe_execute_placeholders,
    _probe_copied_plugin,
    _probe_determinism,
)

PROBE_NAMES = (
    "a no-argument refusal prints the exact quoted anchored chain-gate command with stage and project-root placeholders, keeps the required-stage diagnosis, drops the bare usage block, and leaves the caller cwd empty",
    "an unrecognized flag refusal on a spaced/apostrophe project preserves the supplied stage, slug and resolved project root, drops the unknown flag and the bare usage block, and leaves the caller cwd empty",
    "invalid stage choices (direct, equals syntax and with equals-syntax slug) print exact quoted anchored commands with a stage placeholder, resolve a relative project root, preserve siblings and leave the caller cwd empty",
    "dangling --stage, --slug and --project-root values print exact quoted anchored commands with fillable placeholders, preserve sibling flags in order, keep the expected-one-argument diagnosis and leave the caller cwd empty",
    "filling the printed stage and project-root placeholders and running the command from another spaced cwd passes the implementation-readiness gate on a valid fixture while caller cwds stay empty; a complete command with a dropped unknown flag also runs",
    "a copied plugin at a spaced/apostrophe path quotes its own chain-gate.py and executes its filled command; live source keeps the anchored parser and remedy helper, drops the legacy parser literal, and benign valid output stays command-free",
    "repeated invalid-stage refusals across two spaced/apostrophe project roots are byte-identical per project, differ between projects, anchor each at its own resolved root, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e527-chain-gate-usage-"))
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
    print("chain_gate_usage_remedy_quoting_root_anchoring_accuracy="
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
