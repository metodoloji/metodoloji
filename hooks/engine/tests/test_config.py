"""Tests for hooks/engine/modules/config.py — constants + invariants."""

import sys
from pathlib import Path

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.config import (  # noqa: E402
    _AGENT_ZONES,
    _first_existing,
    _HOOKS_CFG,
    _METHODOLOGY_ROOT,
    CODE_DIRS,
    FREE_PREFIXES,
    NON_CODE_EXTS,
    PLUGIN_FREE_FILES,
    PLUGIN_FREE_PREFIXES,
    TAR_ARG_OPTS,
)


def test_methodology_root_is_repo_root():
    # config.py is at <root>/hooks/engine/modules/config.py → root is 4 parents up.
    # The checkout directory may be named after the repo ("metodoloji")
    # or by a local clone (e.g. "metodoloji") — pin the structural identity instead
    # of the directory's literal name.
    assert (_METHODOLOGY_ROOT / "hooks" / "engine").is_dir()
    assert (_METHODOLOGY_ROOT / "hooks" / "workflow").is_dir()
    assert (_METHODOLOGY_ROOT / "config.toml").is_file()


def test_hooks_cfg_is_pinned_to_plugin_root():
    # F3 authority separation: hook enforcement reads the PLUGIN's own
    # config.toml — never the target project's layers and never cwd-relative.
    # A target project must not be able to silently relax the guard that
    # watches it; personal *.user.toml layers don't apply.
    assert _HOOKS_CFG.is_absolute()
    assert _HOOKS_CFG.parent == _METHODOLOGY_ROOT
    assert _HOOKS_CFG.name == "config.toml"


def test_free_prefixes_are_slashed():
    for p in FREE_PREFIXES:
        assert p.endswith("/"), f"free prefix should end with /: {p!r}"
    for p in PLUGIN_FREE_PREFIXES:
        assert p.endswith("/"), f"plugin free prefix should end with /: {p!r}"


def test_plugin_free_files_are_root_level_and_conditional():
    # The Hermes entry modules live at the repo root (plugin.yaml loads the
    # repository as the package), so no prefix can name them. They are plugin
    # SOURCE, not plain free files: an ordinary project's root `hermes_adapter.py`
    # is ordinary code and must stay behind the experiment gate.
    assert PLUGIN_FREE_FILES, "the root-level plugin source set is empty"
    for name in PLUGIN_FREE_FILES:
        assert name == name.strip() and "/" not in name and "\\" not in name, (
            f"plugin-free file must be a bare root name: {name!r}")
    for name in ("__init__.py", "hermes_adapter.py", "hermes_tools.py"):
        assert name in PLUGIN_FREE_FILES
        assert name not in FREE_PREFIXES


def test_plugin_trees_not_in_plain_free_prefixes():
    # Plugin source trees must NOT be unconditionally free: in ordinary projects
    # they stay behind the experiment gate. utils.is_free() releases them only
    # when the project root IS the methodology root (self-modification).
    for tree in ("hooks/", "scripts/", "skills/"):
        assert tree not in FREE_PREFIXES, f"{tree} must be a conditional plugin-free prefix"
        assert tree in PLUGIN_FREE_PREFIXES
    # E-149: metodoloji/ retired, so no gated plugin tree remains. hooks/ carries
    # the moved kernel and the gate's own tests.
    assert "hooks/" in PLUGIN_FREE_PREFIXES


def test_agent_zones_are_free_prefixes():
    # Every agent zone (scratch/tmp/temp) must also be a free prefix, so free-zone
    # files are always exempt from approval.
    for z in _AGENT_ZONES:
        zone = z if z.endswith("/") else z + "/"
        assert zone in FREE_PREFIXES, f"agent zone {zone} not free"


def test_bench_zone_covers_free_prefixes_and_explore_files():
    """The gate's bench refusal must cover the guard's free surfaces.

    bench_in_free_zone is a standalone regex (the gate script runs without the
    engine), so this pins the parity contract directly on the modules it must
    mirror: every FREE_PREFIX (except VCS-internal .git/) plus the root-level
    explore_* file doctrine from utils.is_free. bench_consistency carries the
    same check as a counted live-doc problem; this unit test fails the suite
    itself on drift.
    """
    gate_scripts = _HOOKS.parents[1] / "skills" / "research-experiment" / "scripts"
    sys.path.insert(0, str(gate_scripts))
    import run_experiment as gate  # noqa: E402

    from modules.utils import is_free  # noqa: E402
    for prefix in FREE_PREFIXES:
        if prefix == ".git/":
            continue  # VCS-internal; not an agent-writable measurement vector
        assert gate.bench_in_free_zone(f"python3 {prefix}bench_probe.py") is True, (
            f"guard-free {prefix} hosts a gate-accepted bench")
    assert is_free("explore_probe.py") is True
    assert gate.bench_in_free_zone("python3 explore_probe.py") is True
    assert gate.bench_in_free_zone("python3 ./explore_probe.py") is True
    assert is_free("explore_dir/bench_probe.py") is False
    assert gate.bench_in_free_zone("python3 explore_dir/bench_probe.py") is False
    # E-035: FREE_PREFIXES is not the whole free surface — the docs surfaces
    # (docs/*.md documents, docs/*/raw/ raw data) are guard-free too, so the
    # parity set must cover them or a fabricated bench slips through there.
    for probe in ("docs/e_surface/raw/bench_probe.py",
                  "docs/e_surface/raw/nested/bench_probe.py",
                  "docs/e_surface.md"):
        assert is_free(probe) is True, f"{probe} should be guard-free"
        assert gate.bench_in_free_zone(f"python3 {probe}") is True, (
            f"guard-free {probe} hosts a gate-accepted bench")
    # ...and the gate must NOT refuse what the guard gates (docs code).
    assert is_free("docs/e_surface/bench_probe.py") is False
    assert gate.bench_in_free_zone("python3 docs/e_surface/bench_probe.py") is False


def test_code_dirs_do_not_collide_with_non_code_exts():
    # CODE_DIRS are directory names, NON_CODE_EXTS are extensions — they should
    # never overlap in a way that misclassifies.
    assert "md" not in CODE_DIRS
    assert "src" not in NON_CODE_EXTS


def test_tar_arg_opts_is_frozenset():
    assert isinstance(TAR_ARG_OPTS, frozenset)
    assert "-f" in TAR_ARG_OPTS and "--directory" in TAR_ARG_OPTS


def test_first_existing():
    from modules.config import _first_existing
    assert _first_existing([Path("/nonexistent-a"), Path("/nonexistent-b")]) is None
    # With a real file, returns it.
    import tempfile
    with tempfile.NamedTemporaryFile() as f:
        assert _first_existing([Path(f.name)]) == Path(f.name)


def _clear_hooks_cache():
    from modules import config
    config._HOOKS_CACHE = None
    config._HOOKS_CACHE_KEY = None


def test_hook_gate_mode_caches_until_mtime_changes(tmp_path, monkeypatch):
    """_read_hooks_section caches per (path, mtime_ns, size): a rewrite that
    changes the file invalidates the cache, so config edits apply live."""
    import time
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\nquality_gate = "soft"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    _clear_hooks_cache()
    assert config.hook_gate_mode("quality_gate") == "soft"
    # Rewrite with a different size (cache key includes size); mtime
    # granularity alone must not be trusted on coarse filesystems.
    cfg.write_text('[hooks]\nquality_gate = "hard"\ndeploy_guard = "hard"\n',
                   encoding="utf-8")
    assert config.hook_gate_mode("quality_gate") == "hard"
    assert config.hook_gate_mode("deploy_guard") == "hard"
    _clear_hooks_cache()


def test_blackboard_enabled_uses_cache(tmp_path, monkeypatch):
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\nblackboard = "off"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    _clear_hooks_cache()
    assert config.blackboard_enabled() is False
    _clear_hooks_cache()


def test_hook_gate_mode_parses_hard_with_comment(tmp_path, monkeypatch):
    from modules import config
    # A [hooks] quality_gate = "hard" value followed by a # comment must parse.
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\nquality_gate = "hard"   # "soft" (default) | "hard"\n',
                   encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    assert config.hook_gate_mode("quality_gate") == "hard"


def test_hook_gate_mode_default_soft(tmp_path, monkeypatch):
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\nquality_gate = "soft"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    assert config.hook_gate_mode("quality_gate") == "soft"


def test_binary_hooks_config_stays_fail_closed(tmp_path, monkeypatch):
    """A non-UTF-8 config.toml must not kill the decision path (E-017).

    UnicodeDecodeError is a ValueError, not OSError, so it used to escape both
    `_read_hooks_section` and `_validate_hooks_config` — leaving the guard with
    NO decision, which a runner may read as an allow. The defaults must win so
    the code gate stays `hard` (fail-closed) and the audit still parses.
    """
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_bytes(b"\xff\xfe binary junk")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    _clear_hooks_cache()
    assert config.hook_gate_mode("code_guard") == "hard"
    assert config.hook_gate_mode("quality_gate") == "soft"
    assert config._validate_hooks_config() == (True, "")
    _clear_hooks_cache()


def test_hook_gate_values_read_independently(tmp_path, monkeypatch):
    """quality_gate and deploy_guard are independent — hard on one must not
    leak to the other."""
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[hooks]\nquality_gate = "soft"\ndeploy_guard = "hard"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    assert config._hook_gate_value("quality_gate") == "soft"
    assert config._hook_gate_value("deploy_guard") == "hard"
    # hook_gate_mode is the public accessor — same independent semantics.
    assert config.hook_gate_mode("quality_gate") == "soft"
    assert config.hook_gate_mode("deploy_guard") == "hard"




def test_non_code_exts_includes_markup_and_assets():
    for ext in (".md", ".json", ".yaml", ".png", ".pdf", ".zip", ".sqlite"):
        assert ext in NON_CODE_EXTS, ext


def test_gate_defaults_code_stop_hard_quality_deploy_soft(tmp_path, monkeypatch):
    """New gates default safe: code/stop hard, quality/deploy soft."""
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    assert config.hook_gate_mode("code_guard") == "hard"
    assert config.hook_gate_mode("stop_guard") == "hard"
    assert config.hook_gate_mode("quality_gate") == "soft"
    assert config.hook_gate_mode("deploy_guard") == "soft"


def test_gate_explicit_soft_code_guard(tmp_path, monkeypatch):
    """Brownfield adoption: code_guard=soft parses and is independent."""
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\ncode_guard = "soft"\nstop_guard = "hard"\n',
                   encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    assert config.hook_gate_mode("code_guard") == "soft"
    assert config.hook_gate_mode("stop_guard") == "hard"


def test_every_invalid_key_is_accounted_for(tmp_path, monkeypatch):
    """E-197: a config with five typos named three of them.

    Live stderr from a scratch tree on 2026-11-22: `Invalid [hooks] keys in
    ...: line 2: 'code_gard' ...; line 3: 'blackbord' ...; line 4: 'stop_gard'
    ...` — `qualty_gate` (line 5) and `freshnes` (line 6) were dropped with no
    marker, so the message read as the complete list of what to fix.
    """
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        "[hooks]\n"
        'code_gard = "hard"\n'
        "blackbord = true\n"
        'stop_gard = "soft"\n'
        'qualty_gate = "soft"\n'
        'freshnes = "warn"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    ok, error = config._validate_hooks_config()
    assert not ok
    assert "line 2: 'code_gard'" in error and "line 4: 'stop_gard'" in error
    assert "… (+2 more keys)" in error
    # the valid-key list is stated once, not repeated on every line
    assert error.count("(valid: ") == 1


def test_invalid_key_message_counts_the_last_hidden_key(tmp_path, monkeypatch):
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text("[hooks]\n" + "".join(
        f'typo{n} = "x"\n' for n in range(1, 5)), encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    _, error = config._validate_hooks_config()
    assert error.endswith("; … (+1 more key) (valid: blackboard, "
                          "blackboard_backend, code_guard, deploy_guard, "
                          "freshness, quality_gate, reproduce, stop_guard)")


def test_invalid_key_list_fits_without_a_marker(tmp_path, monkeypatch):
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text('[hooks]\na = "x"\nb = "x"\nc = "x"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    _, error = config._validate_hooks_config()
    assert "more key" not in error and error.count("line ") == 3


def test_freshness_keys_count_their_remainder_too(tmp_path, monkeypatch):
    from modules import config
    cfg = tmp_path / "config.toml"
    cfg.write_text("[freshness]\n" + "".join(
        f'typo{n} = "x"\n' for n in range(1, 6)), encoding="utf-8")
    monkeypatch.setattr(config, "_HOOKS_CFG", cfg)
    ok, error = config._validate_freshness_config()
    assert not ok and "[freshness]" in error
    assert "… (+2 more keys)" in error


def test_story_status_ignores_a_nested_quality_record_verdict():
    """A `## Quality Record` status field is that record's verdict, not the story's.

    Measured live on cloud-mail S-042: frontmatter `Status: done` and
    `| Status | done |`, plus `- **Status:** approved` inside
    `## Quality Record`. The story stage's own reader took the nested bullet and
    refused a finished story as "Status 'approved'" while the commit gate read
    "done" — two answers to one question.
    """
    from modules.config import story_status
    content = (
        "---\nStory: S-037\nStatus: done\n---\n\n"
        "| Field | Value |\n|------|-------|\n| Status | done |\n\n"
        "## Dev Agent Record\n\n## Quality Record\n\n"
        "- **QR Record Path:** docs/quality/QR-030.md\n"
        "- **Status:** approved\n"
    )
    assert story_status(content) == "done"


def test_story_status_falls_back_to_the_nested_section_when_alone():
    """A file with no status of its own still reports what it has."""
    from modules.config import story_status
    content = "# Story\n\n## Quality Record\n\n- **Status:** approved\n"
    assert story_status(content) == "approved"
