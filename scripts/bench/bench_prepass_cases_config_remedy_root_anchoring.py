#!/usr/bin/env python3
"""bench_prepass_cases_config_remedy_root_anchoring — does prepass_cases' ambiguous-config remedy run from another cwd?

    python3 scripts/bench/bench_prepass_cases_config_remedy_root_anchoring.py --samples docs/experiments/E-461/raw/samples.jsonl
    python3 scripts/bench/bench_prepass_cases_config_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an ambiguous run.json refusal prints one anchored command per config, names no legacy wording, writes nothing, and leaves the caller cwd empty
  2. the first printed config command runs from another cwd and writes the default grade-cases.json
  3. the second printed config command runs from another cwd and writes its own grade-cases.json
  4. relative --cases and --run-dir inputs resolve into the printed commands and running them from another cwd works
  5. paths with spaces round-trip quoted through the printed commands and run from another cwd
  6. an explicit --out is preserved as a resolved quoted option and the printed command writes there
  7. single-config inference and explicit --config stay silent about remedies, malformed cases errors stay command-free, and an ambiguous refusal still prints anchored commands
  8. a run.json with no configs refuses factually with no command, repeated ambiguous refusals are byte-identical with anchored commands, and the caller cwd stays empty

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare `--config <name>` advice, restoring the non-runnable remedies.

The metric is `prepass_cases_config_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "skills" / "eval-runner" / "scripts" / "prepass_cases.py"

THRESHOLD = "prepass_cases_config_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "an ambiguous run.json refusal prints one anchored command per config, names no legacy wording, writes nothing, and leaves the caller cwd empty",
    "the first printed config command runs from another cwd and writes the default grade-cases.json",
    "the second printed config command runs from another cwd and writes its own grade-cases.json",
    "relative --cases and --run-dir inputs resolve into the printed commands and running them from another cwd works",
    "paths with spaces round-trip quoted through the printed commands and run from another cwd",
    "an explicit --out is preserved as a resolved quoted option and the printed command writes there",
    "single-config inference and explicit --config stay silent about remedies, malformed cases errors stay command-free, and an ambiguous refusal still prints anchored commands",
    "a run.json with no configs refuses factually with no command, repeated ambiguous refusals are byte-identical with anchored commands, and the caller cwd stays empty",
)

LEGACY = "pass --config"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(cases, run_dir, config, out=None):
            return f"--config {config}"
        module._self_command = fake


def _write_json(path: pathlib.Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _make_run(base: pathlib.Path, configs=("quality", "baseline"),
              with_transcripts: bool = True) -> pathlib.Path:
    cases = {
        "cases": [
            {"id": "c1", "input": "do the thing",
             "rubric": ["names the file", "reports the count"],
             "state_prefix": "[turn 2]"},
        ]
    }
    _write_json(base / "cases.json", cases)
    run = base / "run"
    _write_json(run / "run.json", {"configs": list(configs)})
    if with_transcripts:
        for config in configs:
            case = run / config / "c1"
            case.mkdir(parents=True)
            (case / "transcript.jsonl").write_text(
                "{\"type\":\"message\"}\n", encoding="utf-8")
            (case / "prompt.txt").write_text(
                "[turn 2]\n\ndo the thing", encoding="utf-8")
    return run


def _cwd_of(root: pathlib.Path) -> pathlib.Path:
    path = root / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _call(module, argv: list[str], cwd: pathlib.Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_cwd = os.getcwd()
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main(argv)
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*prepass_cases\.py [^`\n]+?)`", text)]


def _anchored(command: str, cases: pathlib.Path, run: pathlib.Path,
              config: str, out: pathlib.Path | None = None) -> bool:
    if not (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and f"--cases {shlex.quote(str(cases.resolve()))}" in command
            and f"--run-dir {shlex.quote(str(run.resolve()))}" in command
            and f"--config {shlex.quote(config)}" in command):
        return False
    if out is not None:
        return command.endswith(" --out " + shlex.quote(str(out.resolve())))
    return "--out" not in command


def _run(command: str, cwd: pathlib.Path) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd))
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_ambiguous_refusal(root):
    module = _load(f"prepass_ambiguous_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root)
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["--cases", str(cases),
                                  "--run-dir", str(run)], cwd)
    commands = _commands(err)
    want = [_anchored(c, cases, run, name)
            for name in ("quality", "baseline")
            for c in commands if f"--config {shlex.quote(name)}" in c]
    ok = (rc == 4 and "2 configs" in err and LEGACY not in err
          and len(commands) == 2 and all(want)
          and not (run / "grade-cases.json").exists()
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} commands={commands!r} cwd={list(cwd.iterdir())}"


def _probe_first_config_runs(root):
    module = _load(f"prepass_first_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root)
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["--cases", str(cases),
                                  "--run-dir", str(run)], cwd)
    command = next((c for c in _commands(err)
                    if f"--config {shlex.quote('quality')}" in c), "")
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    written = run / "grade-cases.json"
    payload = (json.loads(written.read_text(encoding="utf-8"))
               if written.is_file() else {})
    ok = (rc == 4 and command and result["rc"] == 0
          and "wrote " in result["out"]
          and [c["id"] for c in payload.get("cases", [])] == ["c1"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={result!r} payload={payload!r}"


def _probe_second_config_runs(root):
    module = _load(f"prepass_second_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root, configs=("quality", "baseline"))
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["--cases", str(cases),
                                  "--run-dir", str(run)], cwd)
    command = next((c for c in _commands(err)
                    if f"--config {shlex.quote('baseline')}" in c), "")
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    written = run / "grade-cases.json"
    payload = (json.loads(written.read_text(encoding="utf-8"))
               if written.is_file() else {})
    transcript = payload.get("cases", [{}])[0].get("transcript_path", "")
    ok = (rc == 4 and command and result["rc"] == 0
          and "/baseline/" in transcript and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={result!r} transcript={transcript!r}"


def _probe_relative_paths(root):
    module = _load(f"prepass_relative_{_BROKEN}")
    _install_control(module, _BROKEN)
    _make_run(root)
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["--cases", "cases.json",
                                  "--run-dir", "run"], root)
    commands = _commands(err)
    quality = next((c for c in commands
                    if f"--config {shlex.quote('quality')}" in c), "")
    baseline = next((c for c in commands
                     if f"--config {shlex.quote('baseline')}" in c), "")
    result = _run(quality, cwd) if quality else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 4 and quality and baseline
          and _anchored(quality, root / "cases.json", root / "run", "quality")
          and _anchored(baseline, root / "cases.json", root / "run", "baseline")
          and " --cases cases.json " not in err
          and " --run-dir run " not in err
          and result["rc"] == 0
          and (root / "run" / "grade-cases.json").is_file()
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} quality={quality!r} run={result!r}"


def _probe_spaces(root):
    module = _load(f"prepass_spaces_{_BROKEN}")
    _install_control(module, _BROKEN)
    base = root / "my workspace"
    cases = base / "cases file.json"
    run = base / "run dir"
    _write_json(cases, {"cases": [{"id": "c1", "input": "do it",
                                   "rubric": ["r"]}]})
    _write_json(run / "run.json", {"configs": ["quality", "baseline"]})
    for name in ("quality", "baseline"):
        case = run / name / "c1"
        case.mkdir(parents=True)
        (case / "transcript.jsonl").write_text("{}", encoding="utf-8")
    cwd = root / "other place"
    cwd.mkdir()
    rc, out, err = _call(module, ["--cases", "my workspace/cases file.json",
                                  "--run-dir", "my workspace/run dir"], root)
    commands = _commands(err)
    quality = next((c for c in commands
                    if f"--config {shlex.quote('quality')}" in c), "")
    result = _run(quality, cwd) if quality else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 4 and quality and len(commands) == 2
          and _anchored(quality, cases, run, "quality")
          and " --run-dir my workspace/run dir " not in err
          and result["rc"] == 0
          and (run / "grade-cases.json").is_file()
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} quality={quality!r} run={result!r}"


def _probe_out_preserved(root):
    module = _load(f"prepass_out_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root)
    out_file = root / "output dir" / "custom cases.json"
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["--cases", str(cases),
                                  "--run-dir", str(run),
                                  "--out", str(out_file)], cwd)
    commands = _commands(err)
    quality = next((c for c in commands
                    if f"--config {shlex.quote('quality')}" in c), "")
    result = _run(quality, cwd) if quality else {"rc": -1, "out": "", "err": ""}
    payload = (json.loads(out_file.read_text(encoding="utf-8"))
               if out_file.is_file() else {})
    ok = (rc == 4 and command_ok(quality, cases, run, "quality", out_file)
          and len(commands) == 2 and result["rc"] == 0
          and payload.get("cases", [{}])[0].get("id") == "c1"
          and not (run / "grade-cases.json").exists()
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} quality={quality!r} run={result!r}"


def command_ok(command: str, cases, run, config, out=None) -> bool:
    return _anchored(command, cases, run, config, out)


def _probe_single_and_invalid(root):
    module = _load(f"prepass_single_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root, configs=("quality",))
    cwd = _cwd_of(root)
    inferred = _call(module, ["--cases", str(cases),
                              "--run-dir", str(run)], cwd)
    explicit = _call(module, ["--cases", str(cases),
                              "--run-dir", str(run), "--config", "quality"], cwd)
    bad = root / "bad.json"
    bad.write_text("{\"cases\": \"nope\"}", encoding="utf-8")
    malformed = _call(module, ["--cases", str(bad),
                               "--run-dir", str(run)], cwd)
    ambiguous_run = root / "ambiguous"
    _make_run(ambiguous_run, configs=("quality", "baseline"))
    ambiguous = _call(module, ["--cases", str(ambiguous_run / "cases.json"),
                               "--run-dir", str(ambiguous_run / "run")], cwd)
    anchored = [c for c in _commands(ambiguous[2])
                if _anchored(c, ambiguous_run / "cases.json",
                             ambiguous_run / "run", "quality")]
    ok = (inferred[0] == 0 and explicit[0] == 0
          and not _commands(inferred[1] + inferred[2])
          and not _commands(explicit[1] + explicit[2])
          and LEGACY not in inferred[2]
          and malformed[0] == 4 and "cases file must be" in malformed[2]
          and not _commands(malformed[1] + malformed[2])
          and ambiguous[0] == 4 and len(anchored) == 1
          and not list(cwd.iterdir()))
    return ok, (f"inferred={inferred[0]} explicit={explicit[0]} "
                f"malformed={malformed!r} ambiguous={ambiguous!r}")


def _probe_no_configs_and_deterministic(root):
    module = _load(f"prepass_empty_{_BROKEN}")
    _install_control(module, _BROKEN)
    cases = root / "cases.json"
    run = _make_run(root, configs=(), with_transcripts=False)
    cwd = _cwd_of(root)
    first = _call(module, ["--cases", str(cases),
                           "--run-dir", str(run)], cwd)
    second = _call(module, ["--cases", str(cases),
                            "--run-dir", str(run)], cwd)
    _write_json(run / "run.json", {"configs": ["quality", "baseline"]})
    third = _call(module, ["--cases", str(cases),
                           "--run-dir", str(run)], cwd)
    fourth = _call(module, ["--cases", str(cases),
                            "--run-dir", str(run)], cwd)
    anchored = [c for c in _commands(third[2])
                if _anchored(c, cases, run, "quality")]
    ok = (first == second and first[0] == 4
          and "declares no configs" in first[2]
          and LEGACY not in first[2]
          and not _commands(first[1] + first[2])
          and not (run / "grade-cases.json").exists()
          and third == fourth and third[0] == 4 and len(anchored) == 1
          and not list(cwd.iterdir()))
    return ok, (f"first={first!r} deterministic={first == second} "
                f"repeated={third == fourth} anchored={anchored!r}")


PROBES = (
    _probe_ambiguous_refusal,
    _probe_first_config_runs,
    _probe_second_config_runs,
    _probe_relative_paths,
    _probe_spaces,
    _probe_out_preserved,
    _probe_single_and_invalid,
    _probe_no_configs_and_deterministic,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="prepass-config-remedy-"))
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
    print(f"prepass_cases_config_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
