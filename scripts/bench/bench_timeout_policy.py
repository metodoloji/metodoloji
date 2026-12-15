#!/usr/bin/env python3
"""bench_timeout_policy — a bounded suite run answers "timed out", not "red".

    python3 scripts/bench/bench_timeout_policy.py --samples docs/experiments/E-299/raw/samples.jsonl
    python3 scripts/bench/bench_timeout_policy.py --broken   # rule-7 control

`bench_consistency`'s falsifier runs the whole pytest suite. The bound it put on
that run was a bare `timeout=900`, and this tree's suite needs more than that:
measured 2026-12-15 on an idle machine, `pytest -q` at the plugin root collects
2881 tests and takes 1057.7s. So the falsifier reported RED for the clock, and
the exception text ("Command ... timed out after 900 seconds") arrived at the
check runner as a raised error — indistinguishable, downstream, from the suite
actually failing. One whole bench run was spent classifying that as drift.

The bound is now `PYTEST_TIMEOUT_SECONDS`, a named constant with the measurement
in its comment, and a run that outlives it is reported as a TIMEOUT naming both
the bound and the elapsed time. The number is a hang detector, not a performance
budget (E-280: a clock may bound a run, never judge one).

Closed set — the four answers a bounded suite run can give, and the ownership of
the bound:

  1. a run that outlives the bound returns a message (no exception escapes)
  2. that message says timeout, and names the bound
  3. a failing suite still reports its exit code and the tail of its output
  4. a green suite still reports None
  5. a failing suite that spoke ONLY on stderr still reports that tail (a red
     suite that reports an exit code with nothing after the colon says nothing
     about why it failed)
  6. the bound is READ from the module constant: patching it down changes when
     the timeout lands (one owner, not a literal at the call site)

`--broken` runs the same probes against CONTROL_BASE, whose `_run_pytest` has the
`timeout=900` literal and no handler: probes 1, 2, 5 and 6 fail there (a
TimeoutExpired escapes, there is no bound to read), while the answer-shaped
probes 3 and 4 pass on both arms — the correct shape for a repair that changes
what a timeout MEANS. Probe 5 is a different gap: the old reader took the tail
from stdout only, so a suite that failed before writing a summary reported
`pytest exited 2: ` and nothing else.

The metric is `timeout_policy_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "timeout_policy_rate == 1.0"
CONTROL_BASE = "b140aef"

PROBE_NAMES = (
    "a run that outlives the bound returns instead of raising",
    "the message says timeout and names the bound",
    "a failing suite still reports its exit code and tail",
    "a green suite still reports None",
    "a suite that failed only on stderr still reports why",
    "the bound is read from the module constant",
)


def _load_consistency(root: pathlib.Path):
    """Import the tree's own `bench_consistency` without running it."""
    path = root / "scripts" / "bench" / "bench_consistency.py"
    if not path.is_file():
        raise RuntimeError(f"no bench_consistency.py under {path.parent}")
    spec = importlib.util.spec_from_file_location(
        f"bench_consistency_under_test_{abs(hash(str(path)))}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeSuite:
    """A stand-in interpreter that answers `-m pytest -q` however we want."""

    def __init__(self, root: pathlib.Path):
        self.root = root

    def script(self, name: str, body: str) -> str:
        path = self.root / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return str(path)


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        bc = _load_consistency(root)
    except Exception as exc:
        message = f"cannot load the tree's bench_consistency: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    work = pathlib.Path(tempfile.mkdtemp(prefix="timeout-policy-"))
    try:
        fake = _FakeSuite(work)
        green = fake.script("green.sh", "exit 0\n")
        red = fake.script("red.sh", "printf 'boom\\nassert 1 == 2\\n'\nexit 1\n")
        red_stderr = fake.script("red_stderr.sh",
                                 "printf 'collect error\\n' >&2\nexit 2\n")
        slow = fake.script("slow.sh", "sleep 30\n")

        def bound_of(module):
            return getattr(module, "PYTEST_TIMEOUT_SECONDS", None)

        # --- 5 first: the bound has to be a value we can read and lower -----
        bound = bound_of(bc)
        add(PROBE_NAMES[5], isinstance(bound, int) and bound > 0,
            f"PYTEST_TIMEOUT_SECONDS={bound!r}")

        if isinstance(bound, int) and bound > 0:
            # Lower it so the "slow" suite outlives it quickly and the same
            # call answers from the constant rather than a literal.
            bc.PYTEST_TIMEOUT_SECONDS = 1
            bc._pytest_interpreter = lambda: slow
            raised = None
            try:
                answer = bc._run_pytest()
            except BaseException as exc:          # noqa: BLE001 — that IS the probe
                raised = exc
                answer = None
            add(PROBE_NAMES[0], raised is None and isinstance(answer, str),
                f"raised={type(raised).__name__ if raised else None} "
                f"answer={str(answer)[:90]!r}")
            add(PROBE_NAMES[1],
                isinstance(answer, str) and "did not finish within" in answer
                and "1s" in answer,
                f"answer={str(answer)[:140]!r}")
        else:
            add(PROBE_NAMES[0], False, "no bound to read")
            add(PROBE_NAMES[1], False, "no bound to name")

        # --- 3: a red suite is still a red suite ---------------------------
        bc._pytest_interpreter = lambda: red
        try:
            red_answer = bc._run_pytest()
        except BaseException as exc:              # noqa: BLE001
            red_answer = f"{type(exc).__name__}: {exc}"
        add(PROBE_NAMES[2],
            isinstance(red_answer, str) and "exited 1" in red_answer
            and "assert 1 == 2" in red_answer,
            f"answer={str(red_answer)[:140]!r}")

        # --- 4: green stays green ------------------------------------------
        bc._pytest_interpreter = lambda: green
        try:
            green_answer = bc._run_pytest()
        except BaseException as exc:              # noqa: BLE001
            green_answer = f"{type(exc).__name__}: {exc}"
        add(PROBE_NAMES[3], green_answer is None, f"answer={green_answer!r}")

        # --- 5: a suite that only spoke on stderr --------------------------
        bc._pytest_interpreter = lambda: red_stderr
        try:
            stderr_answer = bc._run_pytest()
        except BaseException as exc:              # noqa: BLE001
            stderr_answer = f"{type(exc).__name__}: {exc}"
        add(PROBE_NAMES[4],
            isinstance(stderr_answer, str) and "exited 2" in stderr_answer
            and "collect error" in stderr_answer,
            f"answer={str(stderr_answer)[:140]!r}")
    except Exception as exc:
        message = f"probe setup failed: {type(exc).__name__}: {exc}"
        for name in PROBE_NAMES[len(results):]:
            results.append({"check": name, "ok": False, "detail": message,
                            "impl": "product"})
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    temp = None
    if args.broken:
        temp = pathlib.Path(tempfile.mkdtemp(prefix="timeout-policy-base-"))
        try:
            root = _base_tree(temp)
        except RuntimeError as exc:
            print(f"control unavailable: {exc}")
            shutil.rmtree(temp, ignore_errors=True)
            return 0
    else:
        root = ROOT
    try:
        results = _probes(root)
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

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
    print(f"timeout_policy_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
