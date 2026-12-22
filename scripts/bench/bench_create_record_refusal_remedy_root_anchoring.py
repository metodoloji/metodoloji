#!/usr/bin/env python3
"""bench_create_record_refusal_remedy_root_anchoring — do create-record's refusal remedies run from another cwd?

    python3 scripts/bench/bench_create_record_refusal_remedy_root_anchoring.py --samples docs/experiments/E-453/raw/samples.jsonl
    python3 scripts/bench/bench_create_record_refusal_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd
  2. the non-gate kind (IR) existing-record refusal names the same anchored rooted command with its --field argv preserved
  3. the claimed-id refusal names an anchored rooted next-free --id command that creates one file from another cwd without touching the legacy claim
  4. the printed force command actually overwrites the target record and drops the legacy bare option wording
  5. a relative --project-root is resolved, and paths/titles with spaces and quotes round-trip through the printed command
  6. refusals leave the existing and legacy records byte-identical, exit 2, and keep an explicit --id on the force remedy
  7. fresh gate drafts print only the preview/verify hints, non-gate kinds stay quiet, and missing-title refusals stay command-free
  8. repeated refusals are deterministic across calls and the caller cwd stays empty

`--broken` monkeypatches the module's `self_command` helper to return the
pre-fix bare option spelling, restoring the non-runnable remedy.

The metric is `create_record_refusal_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "create-record.py"

THRESHOLD = "create_record_refusal_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd",
    "the non-gate kind (IR) existing-record refusal names the same anchored rooted command with its --field argv preserved",
    "the claimed-id refusal names an anchored rooted next-free --id command that creates one file from another cwd without touching the legacy claim",
    "the printed force command actually overwrites the target record and drops the legacy bare option wording",
    "a relative --project-root is resolved, and paths/titles with spaces and quotes round-trip through the printed command",
    "refusals leave the existing and legacy records byte-identical, exit 2, and keep an explicit --id on the force remedy",
    "fresh gate drafts print only the preview/verify hints, non-gate kinds stay quiet, and missing-title refusals stay command-free",
    "repeated refusals are deterministic across calls and the caller cwd stays empty",
)

LEGACY = (
    "use --force to overwrite",
    "Pick a free id with --id",
    "`--force`",
    "`--id`",
)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(root, argv, *, force=False, free_id=""):
            if free_id:
                return f"--id {free_id}"
            if force:
                return "--force"
            return ""
        module.self_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _experiment_argv(project, rid="E-901", *, title="demo") -> list[str]:
    return [
        "--project-root", str(project), "--kind", "experiment", "--id", rid,
        "--title", title, "--theory", "closed fixture",
        "--hypothesis", f'H-{rid.split("-")[-1]}: "x >= 0.90"',
        "--metrics", "x >= 0.90", "--design", "run the bench",
        "--scope", "src/**", "--lineage", "none",
        "--raw-samples", f"docs/experiments/{rid}/raw/samples.jsonl",
    ]


def _ir_argv(project, rid="IR-001") -> list[str]:
    return [
        "--project-root", str(project), "--kind", "ir", "--id", rid,
        "--title", "readiness", "--field", "Research inputs=E-901",
        "--field", "Success criteria=runnable remedy",
        "--field", "Decision=READY", "--field", "Next step=sprint planning",
    ]


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    old_env = {k: os.environ.get(k) for k in
               ("METODOLOJI_NO_BLACKBOARD", "METODOLOJI_BLACKBOARD_BACKEND")}
    os.environ["METODOLOJI_NO_BLACKBOARD"] = "1"
    os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
    sys.argv = ["create-record.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main()
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*create-record\.py [^`\n]+?)`", text)]


def _anchored(command: str, root, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT) + " ")
            and command.endswith(f"--project-root {shlex.quote(str(root))}")
            and all(needle in command for needle in needles))


def _gate_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py [^`\n]+?)`", text)]


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _existing(module, project, argv):
    return _call(module, argv, _cwd_of(project.parent))


def _probe_existing_experiment(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_existing_exp_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _experiment_argv(project)
    first = _call(module, argv, cwd)
    record = project / "docs/experiments/E-901.md"
    before = record.read_text(encoding="utf-8")
    rc, out, err = _call(module, argv, cwd)
    command = _first(err)
    ok = (first[0] == 0 and rc == 2 and "already exists" in err
          and record.read_text(encoding="utf-8") == before
          and _anchored(command, project.resolve(), "--id E-901", "--force")
          and not list(cwd.iterdir()))
    return ok, f"first={first[0]} rc={rc} err={err!r} command={command!r}"


def _probe_existing_ir(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_existing_ir_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _ir_argv(project, "IR-001")
    first = _call(module, argv, cwd)
    record = project / "docs/development/IR-001.md"
    before = record.read_text(encoding="utf-8")
    rc, out, err = _call(module, argv, cwd)
    command = _first(err)
    ok = (first[0] == 0 and rc == 2 and "already exists" in err
          and record.read_text(encoding="utf-8") == before
          and _anchored(command, project.resolve(), "--kind ir", "--id IR-001",
                        "--field", "Decision=READY", "--force")
          and "create-methodology-record" not in err
          and not list(cwd.iterdir()))
    return ok, f"first={first[0]} rc={rc} err={err!r} command={command!r}"


def _probe_claimed_free_id(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_claimed_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _experiment_argv(project, "E-901")
    legacy = project / "docs/experiments/E-901-gate.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("legacy claim\n", encoding="utf-8")
    rc, out, err = _call(module, argv, cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(
        command, project.resolve(), "--id E-902") else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 2 and "Duplicate record ID" in err
          and not (project / "docs/experiments/E-901.md").exists()
          and legacy.read_text(encoding="utf-8") == "legacy claim\n"
          and _anchored(command, project.resolve(), "--id E-902")
          and "--force" not in command
          and proc["rc"] == 0
          and (project / "docs/experiments/E-902.md").is_file()
          and legacy.read_text(encoding="utf-8") == "legacy claim\n"
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_force_executes_and_legacy_absent(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_force_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _experiment_argv(project)
    _call(module, argv, cwd)
    record = project / "docs/experiments/E-901.md"
    record.write_text("sentinel\n", encoding="utf-8")
    rc, out, err = _call(module, argv, cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(
        command, project.resolve(), "--force") else {"rc": -1, "out": "", "err": ""}
    text = record.read_text(encoding="utf-8")
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    ok = (rc == 2 and proc["rc"] == 0 and "sentinel" not in text
          and "metodoloji.record/v1" in text
          and not legacy and not list(cwd.iterdir()))
    return ok, f"rc={rc} run={proc!r} legacy={legacy!r} replaced={'sentinel' not in text}"


def _probe_relative_and_quoted(root):
    project = pathlib.Path(root) / "my project"
    cwd = project / "elsewhere"
    cwd.mkdir(parents=True)
    module = _load(f"create_relative_{_BROKEN}")
    _install_control(module, _BROKEN)
    title = 'demo "quoted" title'
    argv = _experiment_argv("..", title=title)
    first = _call(module, argv, cwd)
    record = project / "docs/experiments/E-901.md"
    record.write_text("sentinel\n", encoding="utf-8")
    rc, out, err = _call(module, argv, cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(
        command, project.resolve(), "--force") else {"rc": -1, "out": "", "err": ""}
    text = record.read_text(encoding="utf-8")
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    ok = (first[0] == 0 and rc == 2 and proc["rc"] == 0
          and "sentinel" not in text and title in text
          and f"--project-root {shlex.quote(str(project.resolve()))}" in command
          and " --project-root ." not in command
          and not legacy and not list(cwd.iterdir()))
    return ok, f"first={first[0]} rc={rc} command={command!r} run={proc!r} legacy={legacy!r}"


def _probe_preservation_and_explicit_id(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_preserve_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _experiment_argv(project)
    first = _call(module, argv, cwd)
    record = project / "docs/experiments/E-901.md"
    before = record.read_text(encoding="utf-8")
    dup = _call(module, argv, cwd)
    dup_cmd = _first(dup[2])
    ok = (first[0] == 0 and dup[0] == 2
          and record.read_text(encoding="utf-8") == before
          and _anchored(dup_cmd, project.resolve(), "--id E-901", "--force")
          and dup_cmd.count("--id") == 1)

    legacy_project = pathlib.Path(root) / "legacy"
    legacy = legacy_project / "docs/experiments/E-901-gate.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("legacy claim\n", encoding="utf-8")
    claim = _call(module, _experiment_argv(legacy_project), cwd)
    command = _first(claim[2])
    ok = ok and claim[0] == 2 and legacy.read_text(encoding="utf-8") == "legacy claim\n" \
        and _anchored(command, legacy_project.resolve(), "--id E-902") \
        and not (legacy_project / "docs/experiments/E-901.md").exists() \
        and not list(cwd.iterdir())
    return ok, f"dup={dup[0]} dup_cmd={dup_cmd!r} claim={claim[0]} command={command!r}"


def _probe_benign_and_missing_title(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_benign_{_BROKEN}")
    _install_control(module, _BROKEN)
    exp = _call(module, _experiment_argv(project, "E-910"), cwd)
    contract_argv = _experiment_argv(project, "E-911")
    contract_argv[contract_argv.index("--kind") + 1] = "contract"
    contract_argv[contract_argv.index("--hypothesis") + 1] = 'H-911: "x == 1.0"'
    contract_argv[contract_argv.index("--metrics") + 1] = "x == 1.0"
    contract_argv += ["--census", "the closed fixture cases are the whole set"]
    contract = _call(module, contract_argv, cwd)
    ir = _call(module, _ir_argv(project, "IR-010"), cwd)
    missing = _call(module, ["--project-root", str(project), "--kind", "experiment",
                             "--id", "E-912", "--title", " "], cwd)
    exp_hints = _gate_commands(exp[1]) + _gate_commands(exp[2])
    contract_hints = _gate_commands(contract[1]) + _gate_commands(contract[2])
    ok = (exp[0] == 0 and contract[0] == 0 and ir[0] == 0
          and len(exp_hints) == 2 and len(contract_hints) == 2
          and not _commands(exp[1] + exp[2])
          and not _commands(contract[1] + contract[2])
          and not _gate_commands(ir[1] + ir[2])
          and not _commands(ir[1] + ir[2])
          and "next:" not in ir[1]
          and missing[0] == 2 and "--title is required" in missing[2]
          and not _commands(missing[1] + missing[2])
          and not list(cwd.iterdir()))
    return ok, f"exp={exp[0]} hints={len(exp_hints)} contract={contract[0]} chints={len(contract_hints)} ir={ir[0]} missing={missing[0]} err={missing[2]!r}"


def _probe_deterministic(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    module = _load(f"create_deterministic_{_BROKEN}")
    _install_control(module, _BROKEN)
    argv = _experiment_argv(project)
    _call(module, argv, cwd)
    first = _call(module, argv, cwd)
    second = _call(module, argv, cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (first[1] + first[2])]
    ok = first == second and first[0] == 2 and not legacy and not list(cwd.iterdir())
    return ok, f"deterministic={first == second} rc={first[0]} legacy={legacy!r} stderr={first[2]!r} cwd={sorted(p.name for p in cwd.iterdir())}"


PROBES = (
    _probe_existing_experiment,
    _probe_existing_ir,
    _probe_claimed_free_id,
    _probe_force_executes_and_legacy_absent,
    _probe_relative_and_quoted,
    _probe_preservation_and_explicit_id,
    _probe_benign_and_missing_title,
    _probe_deterministic,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="create-record-remedy-"))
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
    print(f"create_record_refusal_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
