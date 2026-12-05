"""Tests for the reproduce plane (retro.3): chain-gate re-runs E records.

S-028 closed a story on an APPROVED contract whose value came back different
on a rerun (450.3 MB vs 450). Nothing ran the command, so nothing noticed
(E-098). The story stage now re-runs each declared record — off by default
because a bench can take minutes, `warn` to report, `deny` to block.
"""

import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[3]
SCRIPT = PLUGIN / "hooks" / "scripts" / "chain-gate.py"

_spec = importlib.util.spec_from_file_location("chain_gate", SCRIPT)
chain_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chain_gate)

# A story naming E-900 in an AC. The section header is load-bearing: the shared
# AC parser only reads metadata under `## Acceptance Criteria`, so a bare
# `- **Experiment:**` line parses to no refs and every test below would pass
# against an empty list.
_AC_WITH_E900 = "## Acceptance Criteria\n\n1. [AC-001] **Given** x **Then** y\n   - Experiment: E-900\n"


def test_mode_is_off_by_default():
    """A multi-minute bench must not run on every story close unasked."""
    from hooks.engine.modules.config import reproduce_mode
    assert reproduce_mode() == "off"


def test_mode_rejects_an_unknown_value(monkeypatch):
    """A typo reads as off, never as deny-by-accident."""
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "_read_hooks_section", lambda: {"reproduce": "denny"})
    assert config.reproduce_mode() == "off"


def test_mode_reads_each_valid_value(monkeypatch):
    from hooks.engine.modules import config
    for value in ("off", "warn", "deny"):
        monkeypatch.setattr(config, "_read_hooks_section",
                            lambda v=value: {"reproduce": v})
        assert config.reproduce_mode() == value


def test_off_mode_runs_nothing(tmp_path, monkeypatch):
    """Off means no subprocess at all — the check must be free when disabled."""
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "reproduce_mode", lambda: "off")
    calls = []
    monkeypatch.setattr(chain_gate, "_run", lambda *a, **k: calls.append(a) or (0, ""))
    story = tmp_path / "S-001.md"
    story.write_text("# S-001", encoding="utf-8")
    assert chain_gate._reproduce_check(tmp_path, _AC_WITH_E900, story) == 0
    assert calls == []


def _story_with_record(tmp_path, reproduce_rc):
    """A project holding one E record, with the verifier stubbed to `reproduce_rc`."""
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    (exp / "E-900.md").write_text("# E-900", encoding="utf-8")


def test_warn_mode_reports_and_lets_the_stage_complete(tmp_path, monkeypatch):
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "reproduce_mode", lambda: "warn")
    _story_with_record(tmp_path, 1)
    monkeypatch.setattr(chain_gate, "_run",
                        lambda *a, **k: (1, "NOT REPRODUCED — 450.3 != 450"))
    story = tmp_path / "S-001.md"
    story.write_text("# S-001", encoding="utf-8")
    assert chain_gate._reproduce_check(tmp_path, _AC_WITH_E900, story) == 0


def test_deny_mode_blocks_a_record_that_does_not_reproduce(tmp_path, monkeypatch):
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "reproduce_mode", lambda: "deny")
    _story_with_record(tmp_path, 1)
    monkeypatch.setattr(chain_gate, "_run",
                        lambda *a, **k: (1, "NOT REPRODUCED — 450.3 != 450"))
    story = tmp_path / "S-001.md"
    story.write_text("# S-001", encoding="utf-8")
    assert chain_gate._reproduce_check(tmp_path, _AC_WITH_E900, story) == 1


def test_deny_mode_passes_when_the_value_comes_back(tmp_path, monkeypatch):
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "reproduce_mode", lambda: "deny")
    _story_with_record(tmp_path, 0)
    monkeypatch.setattr(chain_gate, "_run",
                        lambda *a, **k: (0, "REPRODUCED — the command still yields 1.0"))
    story = tmp_path / "S-001.md"
    story.write_text("# S-001", encoding="utf-8")
    assert chain_gate._reproduce_check(tmp_path, _AC_WITH_E900, story) == 0


def test_a_record_with_no_command_is_skipped_not_failed(tmp_path, monkeypatch):
    """rc 2 = never re-runnable. A finding, but not evidence the number is wrong."""
    from hooks.engine.modules import config
    monkeypatch.setattr(config, "reproduce_mode", lambda: "deny")
    _story_with_record(tmp_path, 2)
    monkeypatch.setattr(chain_gate, "_run",
                        lambda *a, **k: (2, "the record names no Measurement Command"))
    story = tmp_path / "S-001.md"
    story.write_text("# S-001", encoding="utf-8")
    assert chain_gate._reproduce_check(tmp_path, _AC_WITH_E900, story) == 0


def test_timeout_is_clamped_so_a_run_cannot_hang_the_gate(monkeypatch):
    monkeypatch.setenv("METODOLOJI_REPRODUCE_TIMEOUT", "999999")
    assert chain_gate._reproduce_timeout() == chain_gate._MAX_REPRODUCE_TIMEOUT
    monkeypatch.setenv("METODOLOJI_REPRODUCE_TIMEOUT", "1")
    assert chain_gate._reproduce_timeout() == chain_gate._DEFAULT_REPRODUCE_TIMEOUT_MIN
    monkeypatch.setenv("METODOLOJI_REPRODUCE_TIMEOUT", "not-a-number")
    assert chain_gate._reproduce_timeout() == chain_gate._DEFAULT_REPRODUCE_TIMEOUT
