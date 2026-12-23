"""E-472: check-plugin provenance remedies and gate print commands quote anchored runnable paths.

The bench `scripts/bench/bench_check_plugin_provenance_and_gate_commands_root_anchoring.py`
is the measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
BENCH_DIR = PLUGIN / "scripts" / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

import bench_check_plugin_provenance_and_gate_commands_root_anchoring as bench  # noqa: E402


def test_check_plugin_provenance_remedies_are_quoted_and_anchored(tmp_path):
    fx = bench._fixture(tmp_path)
    cwd = tmp_path / "caller place"
    cwd.mkdir()
    rc, out = bench._run_check_plugin(fx, [], cwd)
    fake_gate = fx["fake_gate"]
    project = fx["project"]
    expected_import = bench._expected_import(fake_gate)
    assert rc != 0
    assert bench._extract_commands(bench._entry_block(out, "E-901")) == [
        expected_import,
        bench._expected_run(
            fake_gate, project / "docs/experiments/E-999.md", project),
    ]
    assert bench._extract_commands(bench._entry_block(out, "E-902")) == [
        expected_import,
        bench._expected_run(
            fake_gate, project / "docs/experiments/E-911.md", project),
    ]
    assert bench._extract_commands(bench._entry_block(out, "E-903")) == [
        expected_import,
    ]
    assert bench._extract_commands(bench._entry_block(out, "E-904")) == [
        expected_import,
        bench._expected_verify(
            fake_gate, project / "docs/experiments/E-904.md", project),
    ]
    assert bench._extract_commands(bench._evidence_block(out)) == [
        bench._expected_verify(
            fake_gate, project / "docs/experiments/E-905.md",
            project, strict=True),
    ]
    for phrase in bench.LEGACY_OUTPUT:
        assert phrase not in out
    assert not list(cwd.iterdir())


def test_fallback_commands_parse_and_repair(tmp_path):
    ok, detail = bench._probe_fallback_commands(tmp_path)
    assert ok, detail


def test_print_flags_quote_spaced_apostrophe_roots_and_execute(tmp_path):
    ok, detail = bench._probe_print_flags_spaced(tmp_path)
    assert ok, detail


def test_helpers_repeat_and_sources_drop_legacy_remedies(tmp_path):
    ok, detail = bench._probe_determinism_sources(tmp_path)
    assert ok, detail
    plugin_src = (PLUGIN / "scripts/check-plugin.sh").read_text(encoding="utf-8")
    for phrase in bench.LEGACY_OUTPUT:
        assert phrase not in plugin_src
    for token in ("--print-import-key-command", "--print-verify-command",
                  "--print-run-command", "gate_verify_cmd", "gate_run_cmd",
                  "_sq()"):
        assert token in plugin_src
