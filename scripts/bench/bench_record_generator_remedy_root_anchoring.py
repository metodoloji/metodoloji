#!/usr/bin/env python3
"""bench_record_generator_remedy_root_anchoring — do the S/QR generators' refusal remedies run from another cwd?

    python3 scripts/bench/bench_record_generator_remedy_root_anchoring.py --samples docs/experiments/E-451/raw/samples.jsonl
    python3 scripts/bench/bench_record_generator_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. the QR generator's existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd
  2. the S generator's existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd
  3. the QR generator's claimed-id refusal names an anchored rooted next-free --sira command that creates QR-002 from another cwd without touching the legacy file
  4. the S generator's claimed-id refusal names an anchored rooted next-free --sira command that creates S-002 from another cwd without touching the claimed file
  5. refusals leave the existing record byte-identical, exit 2, and drop the legacy bare --force / --sira wording in both generators
  6. fresh generator runs stay command-free, and missing-story / non-UTF-8 refusals stay command-free without a traceback
  7. the forced replacement command actually overwrites the target record and updates the story, with the caller cwd left empty
  8. repeated refusals are deterministic across calls and the caller cwd stays empty

`--broken` monkeypatches both generator modules' `_self_command` helper to
return the bare pre-fix option spelling, restoring the non-runnable remedy.

The metric is `record_generator_remedy_root_anchoring_accuracy`.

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
FIXTURE = ROOT / "scripts" / "tests" / "fixtures" / "example-1-1-bench-in-ci.md"

THRESHOLD = "record_generator_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "the QR generator's existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd",
    "the S generator's existing-record refusal names an anchored rooted --force command that replaces the exact file from another cwd",
    "the QR generator's claimed-id refusal names an anchored rooted next-free --sira command that creates QR-002 from another cwd without touching the legacy file",
    "the S generator's claimed-id refusal names an anchored rooted next-free --sira command that creates S-002 from another cwd without touching the claimed file",
    "refusals leave the existing record byte-identical, exit 2, and drop the legacy bare --force / --sira wording in both generators",
    "fresh generator runs stay command-free, and missing-story / non-UTF-8 refusals stay command-free without a traceback",
    "the forced replacement command actually overwrites the target record and updates the story, with the caller cwd left empty",
    "repeated refusals are deterministic across calls and the caller cwd stays empty",
)

LEGACY = (
    "use --force to replace this exact file",
    "Pick a free --sira.",
    "`--force`",
    "`--sira ",
)


def _load(script: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(project_root, story_path, sira, *extra):
            if "--force" in extra:
                return "--force"
            return f"--sira {sira}"
        module._self_command = fake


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


def _story(root) -> pathlib.Path:
    path = pathlib.Path(root) / "story.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_env = {k: os.environ.get(k) for k in
               ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "METODOLOJI_NO_BLACKBOARD", "METODOLOJI_BLACKBOARD_BACKEND")}
    os.environ["METODOLOJI_NO_BLACKBOARD"] = "1"
    os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"
    os.environ.pop("CLAUDE_PROJECT_DIR", None)
    os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    sys.argv = ["record-generator", *argv]
    old_cwd = os.getcwd()
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                module.main()
                rc = 0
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
    return [m.rstrip(".,;") for m in re.findall(
        r"`(python3 [^`\n]+?(?:create-qr-record|create-methodology-record)\.py [^`\n]+?)`",
        text)]


def _anchored(command: str, script: pathlib.Path, root, story, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(script) + " ")
            and command.endswith(f"--project-root {root}")
            and f"--story {story}" in command
            and all(needle in command for needle in needles))


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _lm(name: str):
    return _load(QR_SCRIPT if name == "qr" else S_SCRIPT,
                 f"{name}_generator_{'broken' if _BROKEN else 'product'}")


_BROKEN = False


def _probe_existing(name: str, root):
    script = QR_SCRIPT if name == "qr" else S_SCRIPT
    rel = "docs/quality/QR-001.md" if name == "qr" else \
        "docs/development/stories/S-001.md"
    prefix = "QR" if name == "qr" else "S"
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    target = project / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("sentinel\n", encoding="utf-8")
    module = _lm(name)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--story", str(story), "--sira", "1",
                                  "--project-root", str(project)], cwd)
    command = _first(err)
    expected_root = project.resolve()
    ok = (rc == 2 and "already exists" in err and out == ""
          and target.read_text(encoding="utf-8") == "sentinel\n"
          and _anchored(command, script, expected_root, story.resolve(),
                        f"--sira 1", "--force")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_claimed(name: str, root):
    script = QR_SCRIPT if name == "qr" else S_SCRIPT
    rel = "docs/quality/QR-001.md" if name == "qr" else \
        "docs/development/stories/S-001.md"
    legacy_rel = "docs/development/QR-001.md" if name == "qr" else \
        "docs/development/stories/S-001-gate.md"
    new_rel = "docs/quality/QR-002.md" if name == "qr" else \
        "docs/development/stories/S-002.md"
    module = _lm(name)
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    legacy = project / legacy_rel
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("claimed legacy\n", encoding="utf-8")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--story", str(story), "--sira", "1",
                                  "--project-root", str(project)], cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(
        command, script, project.resolve(), story.resolve(), "--sira 2") else {"rc": -1}
    ok = (rc == 2 and "Duplicate record ID" in err
          and not (project / rel).exists()
          and legacy.read_text(encoding="utf-8") == "claimed legacy\n"
          and _anchored(command, script, project.resolve(), story.resolve(),
                        "--sira 2")
          and "--force" not in command
          and proc["rc"] == 0
          and (project / new_rel).is_file()
          and legacy.read_text(encoding="utf-8") == "claimed legacy\n"
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_legacy_absence_and_preservation(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    details = []
    ok = True
    for name in ("qr", "s"):
        rel = "docs/quality/QR-001.md" if name == "qr" else \
            "docs/development/stories/S-001.md"
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        module = _lm(name)
        _install_control(module, _BROKEN)
        rc, out, err = _call(module, ["--story", str(story), "--sira", "1",
                                      "--project-root", str(project)], cwd)
        legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
        ok = ok and rc == 2 and not legacy and \
            target.read_text(encoding="utf-8") == "sentinel\n"
        details.append((name, rc, legacy))
    return ok, f"details={details!r}"


def _probe_benign_and_missing(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    results = []
    for name in ("qr", "s"):
        module = _lm(name)
        _install_control(module, _BROKEN)
        rc, out, err = _call(module, ["--story", str(story),
                                      "--project-root", str(project)], cwd)
        results.append((name, "fresh", rc, bool(_commands(out + err)),
                        "record created" in out.lower() and "Traceback" not in err))
    missing = project / "nope.md"
    binary = project / "bin.md"
    binary.write_bytes(b"\xff\xfe\x00 binary \x80 junk")
    for name in ("qr", "s"):
        module = _lm(name)
        _install_control(module, _BROKEN)
        rc_m, out_m, err_m = _call(
            module, ["--story", str(missing), "--project-root", str(project)], cwd)
        rc_b, out_b, err_b = _call(
            module, ["--story", str(binary), "--project-root", str(project)], cwd)
        results.append((name, "missing", rc_m, bool(_commands(out_m + err_m)),
                        "Traceback" not in err_m))
        results.append((name, "binary", rc_b, bool(_commands(out_b + err_b)),
                        "not valid UTF-8" in err_b and "Traceback" not in err_b))
    ok = (all(rc == 0 for _, kind, rc, _, _ in results if kind == "fresh")
          and all(not commands for _, _, _, commands, _ in results)
          and all(flag for _, kind, _, _, flag in results if kind != "fresh")
          and all(rc == 1 for _, kind, rc, _, _ in results if kind != "fresh")
          and not list(cwd.iterdir()))
    return ok, f"results={results!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_force_executes(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    details = []
    ok = True
    for name in ("qr", "s"):
        script = QR_SCRIPT if name == "qr" else S_SCRIPT
        rel = "docs/quality/QR-001.md" if name == "qr" else \
            "docs/development/stories/S-001.md"
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel\n", encoding="utf-8")
        module = _lm(name)
        _install_control(module, _BROKEN)
        rc, out, err = _call(module, ["--story", str(story), "--sira", "1",
                                      "--project-root", str(project)], cwd)
        command = _first(err)
        proc = _run(command, cwd) if _anchored(
            command, script, project.resolve(), story.resolve(), "--force") else {"rc": -1}
        replaced = target.is_file() and "sentinel" not in target.read_text(encoding="utf-8")
        ok = ok and rc == 2 and proc["rc"] == 0 and replaced
        details.append((name, rc, proc["rc"], replaced))
    ok = ok and not list(cwd.iterdir())
    return ok, f"details={details!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_deterministic(root):
    project = pathlib.Path(root) / "project"
    cwd = _cwd_of(root)
    story = _story(project)
    rel = "docs/quality/QR-001.md"
    target = project / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("sentinel\n", encoding="utf-8")
    module = _lm("qr")
    _install_control(module, _BROKEN)
    first = _call(module, ["--story", str(story), "--sira", "1",
                           "--project-root", str(project)], cwd)
    second = _call(module, ["--story", str(story), "--sira", "1",
                            "--project-root", str(project)], cwd)
    ok = first == second and first[0] == 2 and not list(cwd.iterdir())
    return ok, f"deterministic={first == second} rc={first[0]} stderr={first[2]!r} cwd={sorted(p.name for p in cwd.iterdir())}"


PROBES = (
    lambda root: _probe_existing("qr", root),
    lambda root: _probe_existing("s", root),
    lambda root: _probe_claimed("qr", root),
    lambda root: _probe_claimed("s", root),
    _probe_legacy_absence_and_preservation,
    _probe_benign_and_missing,
    _probe_force_executes,
    _probe_deterministic,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="rec-gen-remedy-"))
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
    print(f"record_generator_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
