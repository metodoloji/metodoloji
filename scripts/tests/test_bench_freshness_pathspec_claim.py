"""`bench_freshness_pathspec` must score what the store was ASKED, not a wall ratio.

E-134 measured the narrowing as `wide_seconds / narrow_seconds >= 2` per cell and
read 0.999 on 74 cells. The rate had a resolution floor nobody could remove: a
`git` spawn costs ~12 ms before it reads anything, so a record whose witness sits
one commit behind HEAD can never show 2x no matter how well narrowing works. As
the corpus grew to 196 such records the rate fell to 0.93 while the shipped
narrowing was doing exactly the right thing — a stored threshold answering a
question about the machine's spawn latency.

E-272 re-measures on the exact property: the pathspec selects exactly the changed
paths inside the record's literal scope prefixes, so the store is never asked for
an out-of-scope path. Path sets are deterministic for a revision, so there is no
floor. These tests pin the three parts that make that true and falsifiable:
  * the scope filter is applied to real changed sets (in-scope/out-of-scope both);
  * the control (no narrowing) fails the same equality;
  * samples carry each cell's numbers, so the gate's recount can disagree.
"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess

BENCH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"
ROOT = BENCH.parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("bench_freshness_pathspec", BENCH / "bench_freshness_pathspec.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_claim_is_the_selection_equality_not_a_wall_ratio():
    bench = _load()
    source = pathlib.Path(bench.__file__).read_text(encoding="utf-8")
    assert "freshness_pathspec_fidelity_rate" in source
    assert "WASTE_RATIO" not in source, (
        "a per-cell wall ratio scores git spawn latency, not the repair")
    assert bench.BENCH_VERDICT == "all-higher"


def test_in_scope_accepts_prefix_boundaries_only():
    """`hooks/engine` must not match `hooks/engineer.py` — a prefix is a directory."""
    bench = _load()
    prefixes = ["hooks/engine"]
    assert bench._in_scope("hooks/engine/main.py", prefixes)
    assert not bench._in_scope("hooks/engineer.py", prefixes)
    assert not bench._in_scope("hooks", prefixes)


def test_a_globs_literal_prefix_is_a_directories_not_a_stem():
    bench = _load()
    assert bench._literal_prefix("hooks/engine/modules/*.py") == "hooks/engine/modules"
    assert bench._literal_prefix("config.toml") == "config.toml"
    assert bench._literal_prefix("**/*.py") == ""


def test_the_narrowed_call_returns_exactly_the_in_scope_changes():
    """A real diff, two ways: the pathspec must select what the filter would keep."""
    bench = _load()
    prefixes = ["hooks/engine"]
    _s, wide = bench._diff(ROOT, "HEAD~40", [])
    assert wide, "the fixture needs a witness with real changes"
    _s2, narrow = bench._diff(ROOT, "HEAD~40", prefixes)
    expected = sorted(p for p in wide if bench._in_scope(p, prefixes))
    assert sorted(narrow) == expected
    assert 0 < len(narrow) < len(wide), "the probe must have out-of-scope changes too"


def test_without_narrowing_the_equality_fails():
    """The control shape: the store asked for the whole tree keeps out-of-scope paths."""
    bench = _load()
    prefixes = ["hooks/engine"]
    _s, wide = bench._diff(ROOT, "HEAD~40", [])
    expected = sorted(p for p in wide if bench._in_scope(p, prefixes))
    assert sorted(wide) != expected, (
        "if the tree had no out-of-scope change, the control would not discriminate")


def test_scope_parsing_reads_the_records_own_fields():
    bench = _load()
    text = ("- **Code Scope:** hooks/engine/modules/*.py, config.toml\n"
            "- **Witness:** commit=abc1234 tree=def scope=001\n")
    scope, witness = bench._scope_and_witness(text)
    assert scope == "hooks/engine/modules/*.py, config.toml"
    assert witness == "abc1234"


def test_samples_record_each_cells_numbers():
    source = pathlib.Path(_load().__file__).read_text(encoding="utf-8")
    assert '"narrow_n"' in source and '"expected_n"' in source, (
        "a sample carrying only ok=True makes the gate's recount unfalsifiable")


def test_the_bench_has_a_real_repository_to_measure():
    """Guards the fixture assumption above against a shallow clone."""
    out = subprocess.run(["git", "-C", str(ROOT), "rev-list", "--count", "HEAD"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert int(out.stdout.strip() or 0) > 41
