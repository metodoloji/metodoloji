"""Two benches measured nothing while printing a number.

Both defects are the same shape (E-166): the instrument kept running, the code
it measures was correct, and the claim it reported described a world that no
longer existed. Neither bench could say so, because both compared against a
constant captured at authoring time instead of deriving the fact.

  * `bench_quality_gate_scope_count` built its fixture from `.txt` files. The
    scope mirror reports CODE targets only, and E-248 (2026-12-04) stopped
    calling `.txt` code — so every probe produced an empty warning and reported
    0/5 with a blank detail for four days. Nothing distinguished "the message
    lost its unit" from "the fixture never reached the mirror".

  * `bench_gate_excerpt_bound` asserted `source.count("_excerpt(out)") == 2`.
    A third failure path (`_reproduce_check`) later gained the excerpt, so the
    count became 3 and the probe read 9/10 while every path was right.

These tests pin the repairs: the fixture asks the classifier, and the excerpt
probe reads each interpolation instead of counting sites.
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import re
import sys
import tempfile

BENCH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_scope_fixture_uses_a_code_target():
    """The fixture's file must be a file the mirror actually reports."""
    bench = _load("bench_quality_gate_scope_count")
    ext = bench._code_extension(bench.ROOT)
    engine = str(bench.ROOT / "hooks" / "engine")
    sys.path.insert(0, engine)
    try:
        from modules.utils import is_code_target  # noqa: PLC0415
    finally:
        sys.path.remove(engine)
    assert is_code_target(f"src/probe{ext}"), (
        f"the bench's fixture extension {ext} is not a code target, so the "
        f"probes measure an empty warning")
    assert not is_code_target("src/probe.txt")


def test_the_scope_probe_reaches_the_mirror():
    """One end-to-end probe: the warning is produced at all.

    The old fixture produced no warning and reported a blank detail, which read
    exactly like a message that had lost its unit.
    """
    bench = _load("bench_quality_gate_scope_count")
    ok, detail = bench._probe("four_files_singular", bench.ROOT)
    assert ok, detail
    assert detail, "a failed probe must say what it saw, not print nothing"


def test_the_excerpt_probe_accepts_every_path_that_quotes_output():
    bench = _load("bench_gate_excerpt_bound")
    ok, raw, total = bench._excerpt_sites(
        'a = f"x — {_excerpt(out)}"\n'
        'b = f"y — {_excerpt(out)}"\n'
        'c = f"z — {_excerpt(out)}"\n')
    assert ok and total == 3 and raw == []


def test_the_excerpt_probe_still_refuses_a_raw_slice():
    bench = _load("bench_gate_excerpt_bound")
    ok, raw, _total = bench._excerpt_sites(
        'a = f"x — {_excerpt(out)}"\n'
        'b = f"y — {out[:300]}"\n')
    assert not ok and raw == ["{out[:300]}"]


def test_a_defect_rate_bench_declares_that_lower_is_better():
    """`foo_over_budget_rate=1.0` must not read green.

    E-247 taught the runner to read a bench's declared direction; a bench that
    prints a DEFECT rate without declaring one falls back to "1.0 is the claim",
    so a fully broken instrument reports a perfect score. Measured 2026-12-09:
    `bench_freshness_budget` printed 1.0000 (4/4 probes over the 10s budget) and
    the runner called it ok; after the repair it printed 0.0000 and would have
    been called red. The label is the evidence — a rate whose name is a defect is
    a "lower is better" claim, and the set is derived by scanning, not listed.
    """
    defect_tokens = ("over_budget", "waste", "disagreement", "false_alarm")
    silent = []
    for path in sorted(BENCH.glob("bench_*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        labels = set(re.findall(r'print\(f"([a-z_]+(?:accuracy|rate))=', text))
        if not any(tok in label for label in labels for tok in defect_tokens):
            continue
        if 'BENCH_VERDICT = "all-lower"' in text or 'BENCH_VERDICT = "all-higher"' in text:
            continue
        if "BENCH_SELF_JUDGED = True" in text:
            continue
        silent.append(f"{path.name}: {sorted(labels)}")
    assert not silent, (
        "a bench prints a defect rate but declares no direction, so the runner "
        f"judges it as '1.0 is the claim': {silent}")


def test_a_source_that_quotes_no_output_is_not_a_pass():
    """No site at all means the probe measured nothing — not "all clean"."""
    bench = _load("bench_gate_excerpt_bound")
    ok, _raw, total = bench._excerpt_sites("print('nothing quoted')\n")
    assert not ok and total == 0


def test_sample_rows_carry_the_measured_outcome():
    """A sample row whose `ok` is a literal can never contradict the claim.

    E-168 fixed WHERE a bench writes its samples; three freshness benches still
    wrote `"ok": True` for every row, so the gate's recount of `Raw Sample
    Evidence` restated the bench's own numerator instead of checking it. The
    check is derived by glob: every `json.dumps` of a sample ROW (a dict pairing
    `ok` with a cell name) must take `ok` from the probe it just ran.
    """
    offenders = []
    for path in sorted(BENCH.glob("bench_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "dumps" and node.args
                    and isinstance(node.args[0], ast.Dict)):
                continue
            row = node.args[0]
            keys = [k.value for k in row.keys if isinstance(k, ast.Constant)]
            if not ({"ok"} & set(keys) and {"route", "probe", "cell"} & set(keys)):
                continue  # not a sample row (a fixture payload, a report dict)
            for key, value in zip(row.keys, row.values):
                if isinstance(key, ast.Constant) and key.value == "ok" \
                        and isinstance(value, ast.Constant):
                    offenders.append(f"{path.name}: ok={value.value!r}")
    assert not offenders, (
        "a sample row's `ok` is a constant, so the evidence cannot contradict "
        f"the claim: {offenders}")
