#!/usr/bin/env python3
"""bench_gate_validate_and_trust_remedy_root_anchoring — do the gate's key/validate/trust remedies run from another cwd?

    python3 scripts/bench/bench_gate_validate_and_trust_remedy_root_anchoring.py --samples docs/experiments/E-466/raw/samples.jsonl
    python3 scripts/bench/bench_gate_validate_and_trust_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. missing-key verify/check-secret refusals name an anchored quoted init-secret command, and the helper quotes a spaced script path
  2. check-secret with an own key reports the ring without any command or bare --import-key advice
  3. --validate on a Mod A record names an anchored verify command carrying the resolved record and derived project root, which verifies the record from another cwd
  4. --validate on a Mod A record outside docs/experiments with spaces and an apostrophe falls back to its parent root and executes from another spaced cwd
  5. --import-key with missing material names an anchored env command whose execution imports the peer key; malformed material stays exit 2 and writes nothing
  6. UNVERIFIABLE names anchored import and verify commands carrying the exact record and root, and executing them in order verifies the peer-approved record
  7. UNVERIFIABLE with an explicit relative --project-root resolves the root absolutely in the printed verify command
  8. repeated refusals are byte-identical, legacy bare phrasing is gone, and every caller cwd stays empty

`--broken` monkeypatches the module's `_init_secret_command`,
`_import_key_command` and `_gate_verify_command` helpers to return the
pre-fix bare option spellings, restoring the non-runnable remedies.

The metric is `gate_validate_and_trust_remedy_root_anchoring_accuracy`.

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
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills" / "research-experiment" / "scripts" / "run_experiment.py"
PEER = "a" * 64
OWN = "b" * 64
FIXTURE_METRIC = "fixture_accuracy"
MEASUREMENT = f"echo '{FIXTURE_METRIC}=1.00 (8/8)'"

THRESHOLD = "gate_validate_and_trust_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "missing-key verify/check-secret refusals name an anchored quoted init-secret command, and the helper quotes a spaced script path",
    "check-secret with an own key reports the ring without any command or bare --import-key advice",
    "--validate on a Mod A record names an anchored verify command carrying the resolved record and derived project root, which verifies the record from another cwd",
    "--validate on a Mod A record outside docs/experiments with spaces and an apostrophe falls back to its parent root and executes from another spaced cwd",
    "--import-key with missing material names an anchored env command whose execution imports the peer key; malformed material stays exit 2 and writes nothing",
    "UNVERIFIABLE names anchored import and verify commands carrying the exact record and root, and executing them in order verifies the peer-approved record",
    "UNVERIFIABLE with an explicit relative --project-root resolves the root absolutely in the printed verify command",
    "repeated refusals are byte-identical, legacy bare phrasing is gone, and every caller cwd stays empty",
)

LEGACY = (
    "Run first: python3 ",
    "import that key: --import-key",
    "use --verify for Mod A.",
    "import peers with --import-key",
    "Run: python3 ",
)

_BROKEN = False


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        module._init_secret_command = lambda: "--init-secret"
        module._import_key_command = lambda: "--import-key"
        module._gate_verify_command = lambda path, project_root=None: "--verify"


def _env(home: pathlib.Path, extra: dict | None = None) -> dict:
    env = {**os.environ,
           "HOME": str(home),
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("METODOLOJI_GATE_KEY", "METODOLOJI_PEER_GATE_KEY",
                "METODOLOJI_PEER_LABEL", "CLAUDE_PROJECT_DIR",
                "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    env.update(extra or {})
    return env


_LOAD_COUNTER = 0


class _Result:
    def __init__(self, returncode: int, stdout: str, stderr: str):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _cli(home: pathlib.Path, argv: list[str], cwd: pathlib.Path,
         extra: dict | None = None) -> _Result:
    """Run the gate in-process with a fresh module, so --broken can patch it."""
    global _LOAD_COUNTER
    _LOAD_COUNTER += 1
    saved = dict(os.environ)
    old_cwd = os.getcwd()
    old_argv = sys.argv
    out, err = io.StringIO(), io.StringIO()
    try:
        for key in ("METODOLOJI_GATE_KEY", "METODOLOJI_PEER_GATE_KEY",
                    "METODOLOJI_PEER_LABEL", "CLAUDE_PROJECT_DIR",
                    "OPENHANDS_PROJECT_DIR"):
            os.environ.pop(key, None)
        os.environ.update(_env(home, extra))
        module = _load(f"gate_bench_{_LOAD_COUNTER}_{_BROKEN}")
        _install_control(module, _BROKEN)
        sys.argv = ["run_experiment.py", *argv]
        os.chdir(str(cwd))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main()
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
        return _Result(int(rc), out.getvalue(), err.getvalue())
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
        os.environ.clear()
        os.environ.update(saved)


def _sh(home: pathlib.Path, command: str, cwd: pathlib.Path,
        extra: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", command], capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env(home, extra))


def _cwd_of(root: pathlib.Path, name: str = "elsewhere") -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _draft_record(project: pathlib.Path, rid: str = "E-901") -> pathlib.Path:
    record = project / "docs" / "experiments" / f"{rid}.md"
    record.parent.mkdir(parents=True, exist_ok=True)
    samples = record.parent / rid / "raw" / "samples.jsonl"
    samples.parent.mkdir(parents=True, exist_ok=True)
    samples.write_text("\n".join(
        json.dumps({"check": f"fixture-{i}", "ok": True, "impl": "product"})
        for i in range(8)) + "\n", encoding="utf-8")
    # Pre-date the fixture's samples so a slow CLI invocation is not refused as stale.
    stamp = time.time() + 60
    os.utime(samples, (stamp, stamp))
    record.write_text(
        f"## Experiment: {rid} — remedy fixture\n\n"
        "- **Date:** 2026-12-23\n"
        "- **Status:** planned\n"
        "- **Record Kind:** contract\n"
        f"- **Theory:** fixture for {FIXTURE_METRIC}\n"
        f'- **Hypothesis:** H-901: "{FIXTURE_METRIC} == 1.0"\n'
        f"- **Measurement Metrics:** {FIXTURE_METRIC} == 1.0\n"
        "- **Experiment Design:** run the measurement command\n"
        f"- **Code Scope:** docs/experiments/{rid}.md\n"
        "- **Lineage:** none\n"
        f"- **Raw Samples:** docs/experiments/{rid}/raw/samples.jsonl\n"
        "- **Measure:** categorical\n"
        "- **Census:** the eight fixture probes are the whole closed set\n"
        "- **Decision:** <gate writes>\n"
        "- **Gate Evidence:** <gate writes>\n"
        "- **Record Schema:** metodoloji.record/v1\n\n"
        "## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** docs/experiments/{rid}.md\n"
        "- **Planned Tests:** —\n"
        "- **Known Gaps:** —\n"
        "- **Amendments:** none\n",
        encoding="utf-8")
    return record


def _approve(home: pathlib.Path, record: pathlib.Path, cwd: pathlib.Path,
             key: str, project_root: pathlib.Path | None = None) -> _Result:
    argv = ["--record", str(record), "--run", MEASUREMENT]
    if project_root is not None:
        argv += ["--project-root", str(project_root)]
    return _cli(home, argv, cwd, {"METODOLOJI_GATE_KEY": key})


def _init_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py --init-secret)`", text)]


def _import_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(METODOLOJI_PEER_GATE_KEY=[^`\n]+ python3 [^`\n]*"
        r"run_experiment\.py --import-key)`", text)]


def _verify_commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*run_experiment\.py --verify --record [^`\n]+)`",
        text)]


def _init_anchored(command: str) -> bool:
    return (bool(command)
            and command == "python3 " + shlex.quote(str(SCRIPT))
            + " --init-secret")


def _import_anchored(command: str) -> bool:
    return (bool(command)
            and command == "METODOLOJI_PEER_GATE_KEY=<64-hex-key> python3 "
            + shlex.quote(str(SCRIPT)) + " --import-key")


def _verify_anchored(command: str, record: pathlib.Path,
                     root: pathlib.Path) -> bool:
    return (bool(command)
            and command.startswith("python3 " + shlex.quote(str(SCRIPT))
                                   + " --verify --record ")
            and f" --record {shlex.quote(str(record.resolve()))} " in command
            and command.endswith(
                f"--project-root {shlex.quote(str(root.resolve()))}"))


def _run_verify(command: str, home: pathlib.Path, cwd: pathlib.Path,
                extra: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=120, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env(home, extra))


def _first(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ""


def _no_legacy(text: str) -> bool:
    return not any(phrase in text for phrase in LEGACY)


def _probe_missing_key_commands(root):
    home = root / "home"
    home.mkdir()
    project = root / "my project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    verify = _cli(home, ["--verify", "--record", str(record)], cwd)
    check = _cli(home, ["--check-secret"], cwd)
    v_cmd = _first(_init_commands(verify.stdout + verify.stderr))
    c_cmd = _first(_init_commands(check.stdout + check.stderr))

    module = _load(f"gate_init_quote_{_BROKEN}")
    module._SELF = pathlib.Path(root) / "my plugin dir" / "run_experiment.py"
    quoted = module._init_secret_command()

    ok = (verify.returncode == 3 and "SECRET-MISSING" in verify.stderr
          and check.returncode == 1 and "[ERROR]" in check.stderr
          and _init_anchored(v_cmd) and _init_anchored(c_cmd)
          and _no_legacy(verify.stderr + check.stderr)
          and quoted.startswith("python3 '")
          and str(module._SELF.parent) in quoted
          and not list(cwd.iterdir()))
    return ok, (f"v={verify.returncode} c={check.returncode} "
                f"v_cmd={v_cmd!r} c_cmd={c_cmd!r} quoted={quoted!r}")


def _probe_check_secret_own_key_quiet(root):
    home = root / "home"
    key_file = home / ".metodoloji" / "gate-key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text(OWN + "\n", encoding="utf-8")
    cwd = _cwd_of(root)
    res = _cli(home, ["--check-secret"], cwd)
    text = res.stdout + res.stderr
    ok = (res.returncode == 0 and "own key only" in res.stdout
          and str(key_file.parent / "gate-keys") in res.stdout
          and "--import-key" not in text
          and not _init_commands(text) and not _verify_commands(text)
          and "`" not in text
          and not list(cwd.iterdir()))
    return ok, f"rc={res.returncode} out={res.stdout!r} err={res.stderr!r}"


def _probe_validate_mod_a_runs(root):
    home = root / "home"
    home.mkdir()
    project = root / "project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    approved = _approve(home, record, cwd, OWN)
    validate = _cli(home, ["--validate", str(record)], cwd,
                    {"METODOLOJI_GATE_KEY": OWN})
    command = _first(_verify_commands(validate.stderr))
    verified = (_run_verify(command, home, cwd,
                            {"METODOLOJI_GATE_KEY": OWN})
                if _verify_anchored(command, record, project) else None)
    ok = (approved.returncode == 0 and validate.returncode == 2
          and _verify_anchored(command, record, project)
          and _no_legacy(validate.stderr)
          and verified is not None and verified.returncode == 0
          and "VERIFIED" in verified.stdout
          and not list(cwd.iterdir()))
    return ok, (f"approve={approved.returncode} validate={validate.returncode} "
                f"command={command!r} verify={getattr(verified, 'returncode', None)} "
                f"err={validate.stderr!r}")


def _probe_validate_outside_spaced(root):
    home = root / "home"
    home.mkdir()
    folder = root / "it's my project" / "loose place"
    folder.mkdir(parents=True)
    record = _draft_record(folder, "E-904")
    # Move the record out of docs/experiments (samples stay in place) so the
    # printed project root falls back to the record's parent.
    loose = folder / "E-904.md"
    record.rename(loose)
    cwd = root / "other place"
    cwd.mkdir()
    approved = _approve(home, loose, cwd, OWN, project_root=folder)
    validate = _cli(home, ["--validate", str(loose)], cwd,
                    {"METODOLOJI_GATE_KEY": OWN})
    command = _first(_verify_commands(validate.stderr))
    verified = (_run_verify(command, home, cwd,
                            {"METODOLOJI_GATE_KEY": OWN})
                if _verify_anchored(command, loose, folder) else None)
    ok = (approved.returncode == 0 and validate.returncode == 2
          and _verify_anchored(command, loose, folder)
          and "loose place" in command
          and verified is not None and verified.returncode == 0
          and "VERIFIED" in verified.stdout
          and not list(cwd.iterdir()))
    return ok, (f"approve={approved.returncode} validate={validate.returncode} "
                f"command={command!r} verify={getattr(verified, 'returncode', None)}")


def _probe_import_key_command_runs(root):
    home = root / "home"
    home.mkdir()
    cwd = _cwd_of(root)
    missing = _cli(home, ["--import-key"], cwd)
    command = _first(_import_commands(missing.stderr))
    malformed = _cli(home, ["--import-key"], cwd,
                     {"METODOLOJI_PEER_GATE_KEY": "zzz-not-hex"})
    ring = home / ".metodoloji" / "gate-keys"
    before = sorted(p.name for p in ring.glob("*.key")) if ring.exists() else []
    concrete = command.replace("<64-hex-key>", PEER) if _import_anchored(command) else ""
    imported = (_sh(home, concrete, cwd,
                    {"METODOLOJI_PEER_LABEL": "laptop"})
                if concrete else None)
    after = sorted(p.name for p in ring.glob("*.key")) if ring.exists() else []
    ok = (missing.returncode == 2 and _import_anchored(command)
          and "<64-hex-key>" in command
          and malformed.returncode == 2 and before == []
          and imported is not None and imported.returncode == 0
          and after == ["laptop.key"]
          and (ring / "laptop.key").read_text(encoding="utf-8").strip() == PEER
          and not list(cwd.iterdir()))
    return ok, (f"missing={missing.returncode} command={command!r} "
                f"malformed={malformed.returncode} imported={getattr(imported, 'returncode', None)} "
                f"after={after!r} err={missing.stderr!r}")


def _unverifiable_fixture(root):
    home = root / "home"
    key_file = home / ".metodoloji" / "gate-key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text(OWN + "\n", encoding="utf-8")
    project = root / "project"
    record = _draft_record(project)
    cwd = _cwd_of(root)
    approved = _approve(home, record, cwd, PEER)
    return home, project, record, cwd, approved


def _probe_unverifiable_commands_run(root):
    home, project, record, cwd, approved = _unverifiable_fixture(root)
    res = _cli(home, ["--verify", "--record", str(record)], cwd)
    text = res.stdout + res.stderr
    import_cmd = _first(_import_commands(text))
    verify_cmd = _first(_verify_commands(text))
    concrete = (import_cmd.replace("<64-hex-key>", PEER)
                if _import_anchored(import_cmd) else "")
    imported = (_sh(home, concrete, cwd) if concrete else None)
    verified = (_run_verify(verify_cmd, home, cwd)
                if _verify_anchored(verify_cmd, record, project) else None)
    ok = (approved.returncode == 0 and res.returncode == 1
          and "UNVERIFIABLE" in res.stdout
          and _import_anchored(import_cmd)
          and _verify_anchored(verify_cmd, record, project)
          and _no_legacy(text)
          and imported is not None and imported.returncode == 0
          and verified is not None and verified.returncode == 0
          and "VERIFIED" in verified.stdout
          and "Re-Measured-By" in res.stdout
          and not list(cwd.iterdir()))
    return ok, (f"rc={res.returncode} import={import_cmd!r} "
                f"verify={verify_cmd!r} imported={getattr(imported, 'returncode', None)} "
                f"verified={getattr(verified, 'returncode', None)}")


def _probe_unverifiable_relative_root(root):
    home, project, record, cwd, approved = _unverifiable_fixture(root)
    sub = project / "nested" / "place"
    sub.mkdir(parents=True)
    res = _cli(home, ["--verify", "--record", str(record),
                      "--project-root", "../.."], sub)
    command = _first(_verify_commands(res.stdout + res.stderr))
    ok = (approved.returncode == 0 and res.returncode == 1
          and _verify_anchored(command, record, project)
          and f"--project-root {shlex.quote(str(project.resolve()))}" in command
          and " --project-root ../.." not in command
          and not list(sub.iterdir()))
    return ok, f"rc={res.returncode} command={command!r}"


def _probe_determinism_legacy_and_cwd(root):
    home, project, record, cwd, approved = _unverifiable_fixture(root)
    first = _cli(home, ["--verify", "--record", str(record)], cwd)
    second = _cli(home, ["--verify", "--record", str(record)], cwd)
    validate_a = _cli(home, ["--validate", str(record)], cwd)
    validate_b = _cli(home, ["--validate", str(record)], cwd)
    import_a = _cli(home, ["--import-key"], cwd)
    import_b = _cli(home, ["--import-key"], cwd)
    text = (first.stdout + first.stderr + validate_a.stderr + import_a.stderr)
    ok = (approved.returncode == 0
          and first.returncode == second.returncode == 1
          and first.stdout == second.stdout and first.stderr == second.stderr
          and validate_a.returncode == validate_b.returncode == 2
          and validate_a.stderr == validate_b.stderr
          and import_a.returncode == import_b.returncode == 2
          and import_a.stderr == import_b.stderr
          and _no_legacy(text)
          and not re.search(r"`--(?:init-secret|import-key|verify)\b", text)
          and not list(cwd.iterdir()))
    return ok, (f"verify_eq={first.stdout == second.stdout} "
                f"validate_eq={validate_a.stderr == validate_b.stderr} "
                f"import_eq={import_a.stderr == import_b.stderr} legacy={not _no_legacy(text)}")


PROBES = (
    _probe_missing_key_commands,
    _probe_check_secret_own_key_quiet,
    _probe_validate_mod_a_runs,
    _probe_validate_outside_spaced,
    _probe_import_key_command_runs,
    _probe_unverifiable_commands_run,
    _probe_unverifiable_relative_root,
    _probe_determinism_legacy_and_cwd,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="gate-remedy-"))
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
    print(f"gate_validate_and_trust_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
