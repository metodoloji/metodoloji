#!/usr/bin/env python3
"""The chain fixture must measure the gate that ships (E-250).

    python3 scripts/bench/bench_chain_fixture_currency.py --samples docs/experiments/E-250/raw/samples.jsonl
    python3 scripts/bench/bench_chain_fixture_currency.py --broken   # rule-7 control

Commit 7e81439 made the experiment gate refuse a raw sample with no declared
arm. The chain fixture still wrote samples without `impl`, so six tests fail at
HEAD with "REFUSED — the value is not backed by samples": the fixture no longer
closes the chain, so it no longer measures the chain.

The probes drive the SHIPPED fixture (`_write_minimal_chain`) through the
shipped kernel and gate, and — for the non-vacuity probe — a sample file with
the arm removed, which the gate must refuse.

`--broken` extracts HEAD's test tree, where the fixture has no arm. Rule 7: the
control must score below the threshold.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "chain_fixture_currency_accuracy == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "hooks"))
sys.path.insert(0, str(TREE / "skills" / "bmad-research-experiment" / "scripts"))

FIXTURE = TREE / "hooks" / "workflow" / "tests" / "test_chain_spec.py"
STAGES = ("experiment", "implementation-readiness", "sprint-planning",
          "story", "quality-review")


def _fixture_module():
    """Load the shipped test module under a minimal pytest stub.

    The module imports pytest only to decorate its own test functions, which
    this bench never calls. The stub satisfies those three attribute uses
    (`fixture`, `mark.parametrize`) so the SHIPPED fixture helper executes
    unchanged under any python — including a system interpreter without pytest.
    """
    if "pytest" not in sys.modules:
        try:
            import pytest  # noqa: F401
        except ImportError:
            stub = types.ModuleType("pytest")

            def fixture(*a, **k):
                return a[0] if a and callable(a[0]) else (lambda f: f)

            stub.fixture = fixture
            stub.mark = types.SimpleNamespace(parametrize=lambda *a, **k: (lambda f: f))
            sys.modules["pytest"] = stub
    spec = importlib.util.spec_from_file_location("chain_fixture_bench", FIXTURE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _gate_module():
    import run_experiment as gate_mod  # type: ignore
    return gate_mod


def _arm_probe() -> tuple[bool, str]:
    src = FIXTURE.read_text(encoding="utf-8")
    product = "'impl': 'product'" in src
    reference = "'impl': 'reference'" in src
    return product and reference, f"product={product} reference={reference}"


def _run_chain(td: pathlib.Path) -> dict:
    """Drive the shipped fixture through the shipped kernel; return the results."""
    from hooks.workflow import engine as kernel
    from hooks.workflow import spec as spec_mod

    # The throw-away key the fixture's own test signs with, named through the
    # gate module's constant so this file never spells the variable itself.
    os.environ[_gate_module().SECRET_ENV] = "00" * 32
    fixture_mod = _fixture_module()
    root = td / "proj"
    root.mkdir()
    fixture_mod._write_minimal_chain(root)
    data = spec_mod.load(fixture_mod.CHAIN)
    kernel.create(str(root), data, slug="S-001", flags={"tier": "3"})
    stages = {}
    for stage in STAGES:
        res = kernel.complete(str(root), "S-001", stage)
        stages[stage] = bool(res.get("ok"))
    state = kernel.status(str(root), "S-001")
    return {"stages": stages, "status": state.get("status"),
            "current": state.get("current")}


def _probe_fixture_declares_arms() -> tuple[bool, str]:
    return _arm_probe()


def _probe_every_stage_completes() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="chain-currency-") as td:
        out = _run_chain(pathlib.Path(td))
    bad = [s for s, ok in out["stages"].items() if not ok]
    return not bad, f"refused_stages={bad or 'none'}"


def _probe_chain_closes() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="chain-currency-") as td:
        out = _run_chain(pathlib.Path(td))
    return out["status"] == "completed", f"status={out['status']} current={out['current']}"


def _probe_armless_fixture_is_refused() -> tuple[bool, str]:
    """Non-vacuity: the gate really does refuse an arm-less sample file."""
    with tempfile.TemporaryDirectory(prefix="chain-currency-") as td:
        raw = pathlib.Path(td) / "docs" / "experiments" / "E-001" / "raw"
        raw.mkdir(parents=True)
        (raw / "samples.jsonl").write_text(
            "\n".join(json.dumps({"i": i, "ok": True}) for i in range(3)) + "\n",
            encoding="utf-8")
        refusal = _gate_module()._sample_impl_refusal(
            raw / "samples.jsonl", ("product", "reference"))
    return bool(refusal), f"refusal={refusal[:80]!r}"


PROBES = [
    ("the fixture declares both arms", _probe_fixture_declares_arms),
    ("every stage completes", _probe_every_stage_completes),
    ("the chain closes end to end", _probe_chain_closes),
    ("an arm-less fixture is refused by the gate",
     _probe_armless_fixture_is_refused),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="chain-currency-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks", "skills"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("chain_fixture_currency_accuracy="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()
    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"chain_fixture_currency_accuracy={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
