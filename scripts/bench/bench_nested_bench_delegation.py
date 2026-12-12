#!/usr/bin/env python3
"""A bench that spawns another bench inherits the runner's suite delegation.

    python3 scripts/bench/bench_nested_bench_delegation.py --samples docs/experiments/E-279/raw/samples.jsonl
    python3 scripts/bench/bench_nested_bench_delegation.py --broken   # rule-7 control

`scripts/bench/run_all.py` already leaves the whole pytest suite to the
dedicated test job: a bench that declares `--skip-suite` is run with it. A bench
that SPAWNS another bench kept its own invocation and passed no flag, so the
nested call re-ran the suite the runner itself skips. Measured 2026-12-12:

    bench_rename_retirement.py standalone        816.0s
      of which bench_consistency.py (full suite) 689.4s
    bench_rename_retirement.py after delegation   42.7s   (5/5, same verdicts)

One `run_all` under load therefore crossed the runner's 900s budget and reported
RED while every claim was green. Duration is the diagnosis, never the claim: the
measurement below asserts the deterministic invariant that a nested run does not
execute a whole-suite pytest at all, and that the repair moved no verdict.

The rule has ONE owner — `run_all.delegation_args` — which asks the TARGET's own
argparse declaration (never a hand list, E-039). The probes hold the tree fixed
and move one thing: whether the target declares the flag, whether the spawner
consults the owner, or whether the nested consistency run takes the suite path.

`--broken` runs the same probes against the revision this repair replaces, named
by `CONTROL_BASE`: a control pinned to moving HEAD stops falsifying the moment
the fix is committed (HEAD already carried the retirement, so the old
`git archive HEAD` control could not fail).

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "scripts" / "bench"
THRESHOLD = "nested_bench_delegation_rate == 1.0"

#: The revision this repair replaces (the last commit before the delegation
#: landed). Pinned, not `HEAD`: a control that follows HEAD stops falsifying
#: once the fix is committed.
CONTROL_BASE = "3da35809915c544ebaa0edb3b411fc9e9993287e"

FLAG = "--skip-suite"

_SKIP_TARGET = '''\
import argparse, json, os, sys
p = argparse.ArgumentParser()
p.add_argument("--skip-suite", action="store_true")
args = p.parse_args()
if os.environ.get("ARGV_LOG"):
    with open(os.environ["ARGV_LOG"], "w", encoding="utf-8") as fh:
        fh.write(json.dumps(sys.argv[1:]))
'''

_PLAIN_TARGET = '''\
import argparse
p = argparse.ArgumentParser()
p.add_argument("--other", action="store_true")
p.parse_args()
'''

_FALLBACK = "delegation_args"


def _load_run_all(root: pathlib.Path):
    """`run_all.py` AS `root` SHIPS IT (the pre-fix tree may have no rule)."""
    path = root / "scripts" / "bench" / "run_all.py"
    spec = importlib.util.spec_from_file_location("spawn_rule", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rule(root: pathlib.Path):
    """The tree's delegation rule, or None when the tree does not carry it."""
    return getattr(_load_run_all(root), _FALLBACK, None)


def _sandbox(root: pathlib.Path, tmp: pathlib.Path) -> pathlib.Path:
    """A throwaway tree holding `root`'s spawner, runner and two fake targets."""
    bench = tmp / "scripts" / "bench"
    bench.mkdir(parents=True)
    for name in ("run_all.py", "bench_rename_retirement.py"):
        source = root / "scripts" / "bench" / name
        if source.is_file():
            shutil.copy2(source, bench / name)
    (bench / "zz_declaring_target.py").write_text(_SKIP_TARGET, encoding="utf-8")
    (bench / "zz_plain_target.py").write_text(_PLAIN_TARGET, encoding="utf-8")
    return tmp


def _sandbox_rule(root: pathlib.Path, tmp: pathlib.Path):
    tree = _sandbox(root, tmp)
    return _rule(tree), tree


def _probe_declaring_target_gets_the_flag(root: pathlib.Path) -> tuple[bool, str]:
    """A target that declares the flag is spawned WITH it."""
    with tempfile.TemporaryDirectory(prefix="spawn-decl-") as td:
        rule, tree = _sandbox_rule(root, pathlib.Path(td))
        if rule is None:
            return False, "the tree has no delegation rule for a spawner to consult"
        args = rule(tree / "scripts" / "bench" / "zz_declaring_target.py")
        return args == [FLAG], f"args={args}"


def _probe_plain_target_gets_no_flag(root: pathlib.Path) -> tuple[bool, str]:
    """A target that does not declare the flag is never handed one it rejects."""
    with tempfile.TemporaryDirectory(prefix="spawn-plain-") as td:
        rule, tree = _sandbox_rule(root, pathlib.Path(td))
        if rule is None:
            return False, "the tree has no delegation rule for a spawner to consult"
        args = rule(tree / "scripts" / "bench" / "zz_plain_target.py")
        return args == [], f"args={args}"


def _probe_census_agrees_with_every_declaration(root: pathlib.Path) -> tuple[bool, str]:
    """Every shipped bench: the flag iff its own argparse declares it."""
    rule = _rule(root)
    if rule is None:
        return False, "the tree has no delegation rule"
    wrong = []
    population = sorted((root / "scripts" / "bench").glob("bench_*.py"))
    for path in population:
        declared = FLAG in path.read_text(encoding="utf-8", errors="replace")
        given = rule(path) == [FLAG]
        if declared != given:
            wrong.append(path.name)
    return (not wrong and bool(population),
            f"{len(population)} bench(es); mismatched: {wrong}" if wrong
            else f"{len(population)} bench(es) agree with their own declaration")


def _probe_retirement_spawner_delegates(root: pathlib.Path) -> tuple[bool, str]:
    """The real spawn path (`bench_rename_retirement._run`) hands the flag over."""
    with tempfile.TemporaryDirectory(prefix="spawn-real-") as td:
        tree = _sandbox(root, pathlib.Path(td))
        spec = importlib.util.spec_from_file_location(
            "retire_spawner", tree / "scripts" / "bench" / "bench_rename_retirement.py")
        if spec is None:
            return False, "the tree has no bench_rename_retirement.py"
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as exc:  # the pre-fix file may not import
            return False, f"cannot load the tree's spawner: {type(exc).__name__}"
        log = tree / "argv.json"
        os.environ["ARGV_LOG"] = str(log)
        try:
            module._run(tree, "zz_declaring_target.py")
        finally:
            os.environ.pop("ARGV_LOG", None)
        try:
            argv = json.loads(log.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False, "the spawned target did not run (no argv log)"
        return argv == [FLAG], f"spawned with {argv}"


def _shim(directory: pathlib.Path) -> pathlib.Path:
    """An interpreter that records every whole-suite `-m pytest` and exits green.

    The trap: it makes the suite cost nothing, so whether the nested run TAKES
    the suite path is measured deterministically instead of by clock. Interpreter
    and collection probes (`--version`, `--collect-only`) are handed to the real
    interpreter, so the checks that DERIVE from them (the documented test count)
    still measure the real suite and only the suite RUN is trapped.
    """
    path = directory / "fake_pytest_python"
    real = json.dumps(sys.executable)
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "if '--version' in args or '--collect-only' in args:\n"
        f"    os.execv({real}, [{real}, *args])\n"
        "with open(os.environ['PYTEST_LOG'], 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps(args) + '\\n')\n"
        "sys.exit(0)\n",
        encoding="utf-8")
    path.chmod(0o755)
    return path


def _whole_suite_entries(log: pathlib.Path) -> list[list[str]]:
    """Logged invocations that are the WHOLE suite (no file target)."""
    out = []
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            argv = json.loads(line)
        except ValueError:
            continue
        if not isinstance(argv, list):
            continue
        words = [str(w) for w in argv]
        has_module = "-m" in words and "pytest" in words
        scoped = any(w.endswith(".py") or "::" in w for w in words)
        if has_module and not scoped:
            out.append(words)
    return out


def _probe_nested_consistency_runs_no_whole_suite(root: pathlib.Path) -> tuple[bool, str]:
    """The delegated consistency run measures 119 checks and never the suite.

    On the pre-fix tree the rule is absent, so this probe reproduces the old
    spawn (no flag): the trap records a whole-suite invocation and the probe
    fails for exactly the defect the repair removes.
    """
    rule = _rule(root)
    target = root / "scripts" / "bench" / "bench_consistency.py"
    if not target.is_file():
        return False, "the tree has no bench_consistency.py"
    with tempfile.TemporaryDirectory(prefix="spawn-trap-") as td:
        directory = pathlib.Path(td)
        log = directory / "pytest.log"
        env = dict(os.environ)
        env["METODOLOJI_PYTEST_PYTHON"] = str(_shim(directory))
        env["PYTEST_LOG"] = str(log)
        cmd = [sys.executable, str(target), *(rule(target) if rule else [])]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=600, env=env, cwd=str(root),
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return False, "the consistency run did not finish within 600s"
        out = (proc.stdout or "") + (proc.stderr or "")
        suite = _whole_suite_entries(log)
        measured = "consistency_accuracy=" in out
        ok = (rule is not None) and not suite and measured
        return ok, (f"rule={'yes' if rule else 'NO'} "
                    f"whole_suite_runs={len(suite)} measured={measured}")


def _probe_baseline_still_names_the_same_claims(root: pathlib.Path) -> tuple[bool, str]:
    """The repair moved no verdict: the sealed baseline's five cells still pass.

    E-253's raw samples are the committed evidence for the retirement. If the
    repair redefined a probe, renamed one, or flipped one, this cell would say
    so — a speed repair may not buy time with a weaker claim.
    """
    path = root / "scripts" / "bench" / "bench_rename_retirement.py"
    spec = importlib.util.spec_from_file_location("retire_names", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        return False, f"cannot load the retirement bench: {type(exc).__name__}"
    names = [name for name, _ in module.PROBES]
    baseline = root / "docs" / "experiments" / "E-253" / "raw" / "samples.jsonl"
    if not baseline.is_file():
        return False, "E-253's sealed baseline is missing"
    cells = []
    for line in baseline.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cells.append(json.loads(line))
    sealed = [c.get("check") for c in cells]
    all_ok = all(c.get("ok") is True for c in cells)
    ok = sealed == names and all_ok and len(names) == 5
    return ok, (f"probes={names} sealed={sealed} all_ok={all_ok}" if not ok
                else "5 probes, names and verdicts unchanged")


def _probe_runner_keeps_the_bench(root: pathlib.Path) -> tuple[bool, str]:
    """The benches job must still run this instrument (its unique probes).

    Delegation buys the suite back; it must not buy it by dropping the bench
    from CI — the retirement probes run nowhere else.
    """
    runner = root / "scripts" / "bench" / "run_all.py"
    proc = subprocess.run(
        [sys.executable, str(runner), "--skip-full-suite", "--list"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=str(root), stdin=subprocess.DEVNULL)
    out = (proc.stdout or "") + (proc.stderr or "")
    listed = "bench_rename_retirement.py" in out
    return listed, f"listed={listed} exit={proc.returncode}"


PROBES = (
    ("a target that declares the suite skip is spawned with it",
     _probe_declaring_target_gets_the_flag),
    ("a target that does not declare it is never handed the flag",
     _probe_plain_target_gets_no_flag),
    ("every shipped bench agrees with its own declaration",
     _probe_census_agrees_with_every_declaration),
    ("the retirement spawner consults the rule end to end",
     _probe_retirement_spawner_delegates),
    ("a delegated consistency run executes no whole-suite pytest",
     _probe_nested_consistency_runs_no_whole_suite),
    ("the sealed retirement baseline still names the same five claims",
     _probe_baseline_still_names_the_same_claims),
    ("the benches job still runs the retirement instrument",
     _probe_runner_keeps_the_bench),
)


def run(root: pathlib.Path) -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe(root)
        except Exception as exc:  # a probe that cannot answer is a failure
            ok, detail = False, f"probe error: {type(exc).__name__}: {exc}"
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """`CONTROL_BASE`'s tree — the revision the repair replaces."""
    import io

    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: "
                           f"{out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument(FLAG, action="store_true",
                    help="accepted for the runner; this bench always delegates "
                         "the suite, so the flag changes nothing")
    args = ap.parse_args()

    if args.broken:
        with tempfile.TemporaryDirectory(prefix="nested-delegation-head-") as td:
            try:
                root = _base_tree(pathlib.Path(td))
            except RuntimeError as exc:
                print(f"control unavailable: {exc}")
                return 0
            results = run(root)
    else:
        results = run(ROOT)

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"nested_bench_delegation_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
