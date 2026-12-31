"""Tests for hooks/scripts/resolve_config.py.

Run standalone: python3 -m pytest hooks/scripts/tests/test_resolve_config.py -q
Also registered under scripts/tests in pyproject.toml via this sibling path.
"""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[3]
    / "hooks" / "scripts" / "resolve_config.py"
)
_spec = importlib.util.spec_from_file_location("resolve_config", _SCRIPT)
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)
# Pure-function tests below use `rc`; resolver invocations load a fresh copy
# per call via _fresh_resolver (correct {metodoloji-root} per fake plugin).


def _write_toml(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_yaml(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def plugin(tmp_path):
    """A minimal fake plugin root with the required base config."""
    root = tmp_path / "plugin"
    _write_toml(
        root / "config.toml",
        """
[core]
project_name = "base-project"
output_folder = "{project-root}/docs"
document_output_language = "English"

[modules.sample]
risk_threshold = "p1"
test_stack_type = "auto"

[agents]
""",
    )
    # The resolver locates the plugin layers relative to its own path — copy it in.
    dest = root / "hooks" / "scripts"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(_SCRIPT, dest / "resolve_config.py")
    return root


def _make_project(tmp_path: Path) -> Path:
    return tmp_path / "project"


def _in_process_argv(script: Path, project_root: Path, extra: tuple) -> list[str]:
    """Build argv for an in-process resolve_config.main() call.

    Single constructor: every test funnels through here, so a future CLI
    change touches one place instead of N subprocess command builders.
    """
    return [str(script), "--project-root", str(project_root), *extra]


def _run(plugin_root: Path, project_root: Path, *extra: str) -> dict:
    """Run the resolver IN-PROCESS (no subprocess).

    The plugin fixture copies resolve_config.py next to the fake plugin root
    so {metodoloji-root} derivation matches production. The copy is loaded
    FRESH per call (own namespace, own __file__) — a shared module import
    would pin {metodoloji-root} to the real repo and leak layers between
    tests. subprocess is deliberately avoided: repeated capture_output pipes
    exhaust inheritable handles on Windows (DuplicateHandle → WinError 6).
    """
    script = plugin_root / "hooks" / "scripts" / "resolve_config.py"
    assert script.is_file(), f"fixture copy missing: {script}"
    out = _run_argv(_fresh_resolver(script), _in_process_argv(script, project_root, extra))
    assert out["returncode"] == 0, out["stderr"]
    return json.loads(out["stdout"])


def _fresh_resolver(script: Path):
    """Load a FRESH resolve_config module from `script` (isolated namespace).

    main() derives {metodoloji-root} from its OWN __file__ — the fake plugin
    copy (fixture) vs the selfhost root must each resolve to their own tree.
    A shared module-level import would pin __file__ to the real repo for every
    test, so each call gets its own namespace (no sys.modules pollution —
    subprocess parity: a fresh interpreter per invocation).
    """
    import importlib.util

    name = f"resolve_config_{abs(hash(str(script))) % 10**8}"
    spec = importlib.util.spec_from_file_location(name, script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_argv(mod, argv: list[str]) -> dict:
    """Invoke mod.main() with argv, capturing stdout/stderr/exit code.

    main() calls parser.parse_args() (reads sys.argv) and sys.exit() on
    error — both are emulated: sys.argv is swapped, SystemExit is caught,
    stdout/stderr are captured. Returns
    {"returncode", "stdout", "stderr"}.
    """
    import contextlib
    import io

    old_argv = sys.argv
    sys.argv = list(argv)
    stdout, stderr = io.StringIO(), io.StringIO()
    returncode = 0
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            mod.main()
    except SystemExit as exc:
        returncode = exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = old_argv
    return {"returncode": returncode, "stdout": stdout.getvalue(), "stderr": stderr.getvalue()}


# ── Legacy YAML parser ───────────────────────────────────────────────

def test_parse_legacy_yaml_scalars_and_lists(tmp_path):
    f = tmp_path / "config.yaml"
    _write_yaml(f, """
# comment
test_artifacts: "{project-root}/metodoloji-output/test-artifacts"
sample_use_playwright_utils: true
sample_use_pactjs_utils: false
risk_threshold: p1
count: 3
ratio: 1.5
product_languages:
  - en
  - tr
empty_list:
""")
    data = rc.load_legacy_yaml(f)
    assert data["test_artifacts"] == "{project-root}/metodoloji-output/test-artifacts"
    assert data["sample_use_playwright_utils"] is True
    assert data["sample_use_pactjs_utils"] is False
    assert data["risk_threshold"] == "p1"
    assert data["count"] == 3
    assert data["ratio"] == 1.5
    assert data["product_languages"] == ["en", "tr"]
    assert data["empty_list"] == []


def test_parse_legacy_yaml_with_bom(tmp_path):
    f = tmp_path / "config.yaml"
    _write_yaml(f, "\ufeffuser_name: BOMUser\nrisk_threshold: p2\n")
    data = rc.load_legacy_yaml(f)
    assert data == {"user_name": "BOMUser", "risk_threshold": "p2"}


def test_split_legacy_core():
    data = {
        "user_name": "Yunus",
        "output_folder": "{project-root}/metodoloji-output",
        "risk_threshold": "p1",
    }
    core, module = rc._split_legacy_core(data)
    assert core == {"user_name": "Yunus", "output_folder": "{project-root}/metodoloji-output"}
    assert module == {"risk_threshold": "p1"}


# ── Legacy bridge behavior ───────────────────────────────────────────

def test_legacy_yaml_overrides_plugin_default(plugin, tmp_path):
    project = _make_project(tmp_path)
    # A project-root legacy config.yaml is a PROJECT setting: it must beat the
    # plugin's installer defaults even though it is YAML and they are TOML.
    _write_yaml(
        project / "metodoloji" / "sample" / "config.yaml",
        "risk_threshold: p0\ntest_stack_type: playwright\n",
    )
    out = _run(plugin, project, "--key", "modules.sample.risk_threshold")
    assert out == {"modules.sample.risk_threshold": "p0"}


def test_project_toml_beats_legacy_yaml(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_yaml(project / "metodoloji" / "sample" / "config.yaml", "risk_threshold: p0\n")
    _write_toml(project / "docs" / "config.toml", '[modules.sample]\nrisk_threshold = "p2"\n')
    out = _run(plugin, project, "--key", "modules.sample.risk_threshold")
    assert out == {"modules.sample.risk_threshold": "p2"}


def test_legacy_yaml_and_plugin_toml_deep_merge(plugin, tmp_path):
    project = _make_project(tmp_path)
    # YAML overrides one key; the other plugin key survives.
    _write_yaml(project / "metodoloji" / "sample" / "config.yaml", "risk_threshold: p0\n")
    out = _run(plugin, project, "--key", "modules.sample")
    assert out["modules.sample"]["risk_threshold"] == "p0"
    assert out["modules.sample"]["test_stack_type"] == "auto"


def test_legacy_yaml_fills_missing_module_section(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_yaml(
        project / "metodoloji" / "demo" / "config.yaml",
        """
flavor: intermediate
user_name: Yunus
output_folder: "{project-root}/metodoloji-output"
""",
    )
    out = _run(plugin, project, "--key", "modules.demo", "--key", "core.user_name")
    assert out["modules.demo"]["flavor"] == "intermediate"
    # Core keys stamped by the legacy installer are routed to the CORE merge,
    # NOT kept in the module section — stale stamps must never shadow live core.
    assert "user_name" not in out["modules.demo"]
    assert out["core.user_name"] == "Yunus"


def test_legacy_core_fills_missing_core_section(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_yaml(
        project / "metodoloji" / "core" / "config.yaml",
        "user_name: Legacy\ncommunication_language: Turkish\n",
    )
    out = _run(plugin, project, "--key", "core")
    assert out["core"]["user_name"] == "Legacy"


def test_core_only_legacy_file_still_registers_module(plugin, tmp_path):
    project = _make_project(tmp_path)
    # legacy module file: ONLY core stamps, no module-specific keys.
    # The module must still resolve (flat = core keys), not error.
    _write_yaml(
        project / "metodoloji" / "legacy" / "config.yaml",
        'user_name: Yunus\noutput_folder: "{project-root}/metodoloji-output"\n',
    )
    out = _run(plugin, project, "--module", "legacy")
    assert out["legacy"]["user_name"] == "Yunus"
    assert out["legacy"]["output_folder"] == "{project-root}/metodoloji-output"


def test_legacy_core_yaml_authority_over_module_stamps(plugin, tmp_path):
    project = _make_project(tmp_path)
    # Conflicting stamps: core/config.yaml is the authority for core keys;
    # per-module stamps only fill gaps.
    _write_yaml(project / "metodoloji" / "core" / "config.yaml", "user_name: CoreAuthority\n")
    _write_yaml(project / "metodoloji" / "sample" / "config.yaml", "user_name: StaleStamp\n")
    out = _run(plugin, project, "--key", "core.user_name")
    assert out == {"core.user_name": "CoreAuthority"}
def test_docs_output_layer_wins_over_legacy_metodoloji_output(plugin, tmp_path):
    # Option A canonical: docs/ beats legacy metodoloji-output/ when both present.
    project = _make_project(tmp_path)
    _write_toml(project / "metodoloji-output" / "config.toml", '[core]\noutput_folder = "legacy"\n')
    _write_toml(project / "docs" / "config.toml", '[core]\noutput_folder = "canonical"\n')
    out = _run(plugin, project, "--key", "core.output_folder")
    assert out == {"core.output_folder": "canonical"}


def test_legacy_metodoloji_output_fallback_when_docs_absent(plugin, tmp_path):
    # Only legacy present → still honored (migration grace period).
    project = _make_project(tmp_path)
    _write_toml(project / "metodoloji-output" / "config.toml", '[core]\noutput_folder = "legacy-only"\n')
    out = _run(plugin, project, "--key", "core.output_folder")
    assert out == {"core.output_folder": "legacy-only"}


def test_project_user_output_beats_everything(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_toml(project / "metodoloji-output" / "config.toml", '[core]\nlanguage = "tr"\n')
    _write_toml(project / "docs" / "config.user.toml", '[core]\nlanguage = "de"\n')
    out = _run(plugin, project, "--key", "core.language")
    assert out == {"core.language": "de"}

def test_project_layers_absent_is_fine(plugin, tmp_path):
    project = _make_project(tmp_path)  # no project files at all
    out = _run(plugin, project, "--key", "modules.sample.risk_threshold")
    assert out == {"modules.sample.risk_threshold": "p1"}


# ── --module flat output ─────────────────────────────────────────────

def test_module_flat_output_merges_core(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_toml(
        project / "docs" / "config.toml",
        '[modules.alt]\nproduct_type = "digital_product"\n',
    )
    out = _run(plugin, project, "--module", "alt")
    flat = out["alt"]
    assert flat["product_type"] == "digital_product"
    # core keys included (from plugin base)
    assert flat["output_folder"] == "{project-root}/docs"
    assert flat["project_name"] == "base-project"


def test_module_output_project_override_applies(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_toml(
        project / "docs" / "config.toml",
        '[modules.sample]\nrisk_threshold = "p0"\n',
    )
    out = _run(plugin, project, "--module", "sample")
    assert out["sample"]["risk_threshold"] == "p0"


def test_module_unknown_module_errors(plugin, tmp_path):
    project = _make_project(tmp_path)
    script = plugin / "hooks" / "scripts" / "resolve_config.py"
    out = _run_argv(_fresh_resolver(script), _in_process_argv(script, project, ("--module", "nope")))
    assert out["returncode"] == 1
    assert "unknown module" in out["stderr"]


def test_module_via_legacy_yaml(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_yaml(
        project / "metodoloji" / "sample" / "config.yaml",
        "risk_threshold: p0\nuser_name: Yunus\n",
    )
    out = _run(plugin, project, "--module", "sample")
    assert out["sample"]["risk_threshold"] == "p0"
    assert out["sample"]["user_name"] == "Yunus"


# ── deep_merge sanity (unchanged semantics) ──────────────────────────

def test_deep_merge_tables_and_scalars():
    base = {"a": {"b": 1, "c": 2}, "list": [1, 2]}
    over = {"a": {"b": 10}, "list": [3]}
    assert rc.deep_merge(base, over) == {"a": {"b": 10, "c": 2}, "list": [1, 2, 3]}


def test_bridge_arrays_replace_not_append(plugin, tmp_path):
    project = _make_project(tmp_path)
    # Installer YAML carries the FULL value of a key, not a delta: the legacy
    # bridge must REPLACE arrays, not append ("en" + ["tr"] must not become
    # ["en", "tr"] — the real repo duplicated every list that way).
    _write_toml(plugin / "config.toml", '[modules.alt]\nproduct_languages = ["en"]\n')
    _write_yaml(project / "metodoloji" / "alt" / "config.yaml", "product_languages:\n  - tr\n")
    out = _run(plugin, project, "--module", "alt")
    assert out["alt"]["product_languages"] == ["tr"]


def test_same_file_layers_not_double_applied(tmp_path):
    # When the methodology runs AS its own project, {metodoloji-root} ==
    # {project-root} and plugin/project layers point at the SAME files.
    # Double-applying append-merged arrays duplicated every list (4 → 8).
    import shutil

    root = tmp_path / "selfhost"
    root.mkdir()
    _write_toml(
        root / "config.toml",
        '[modules.demo]\nplatforms = ["unity", "unreal", "godot", "other"]\n',
    )
    dest = root / "hooks" / "scripts"
    dest.mkdir(parents=True)
    shutil.copy(_SCRIPT, dest / "resolve_config.py")
    out = _run_argv(_fresh_resolver(dest / "resolve_config.py"), _in_process_argv(dest / "resolve_config.py", root, ("--module", "demo")))
    assert out["returncode"] == 0, out["stderr"]
    assert json.loads(out["stdout"])["demo"]["platforms"] == ["unity", "unreal", "godot", "other"]


def test_keyed_array_merge_by_code():
    base = {"agents": [{"code": "x", "name": "A"}, {"code": "y", "name": "B"}]}
    over = {"agents": [{"code": "y", "name": "B2"}]}
    merged = rc.deep_merge(base, over)
    assert merged["agents"] == [
        {"code": "x", "name": "A"},
        {"code": "y", "name": "B2"},
    ]


def test_modules_from_key_paths():
    assert rc._modules_from_key_paths(["modules.sample.risk_threshold", "core"]) == ["sample"]
    assert rc._modules_from_key_paths([]) == []


# --- undecodable layer (E-009) ------------------------------------------------
# UnicodeDecodeError is a ValueError but NOT a TOMLDecodeError: a BINARY layer
# escaped load_toml's handler and tracebacks. Same policy, codec message.

def test_load_toml_binary_layer_warns_not_crash(tmp_path, capsys):
    f = tmp_path / "config.toml"
    f.write_bytes(b"\xff\xfe\x00 broken")
    assert rc.load_toml(f) == {}
    err = capsys.readouterr().err
    assert "failed to parse" in err and str(f) in err


def test_load_toml_binary_required_layer_exits_one(tmp_path, capsys):
    f = tmp_path / "config.toml"
    f.write_bytes(b"\xff\xfe\x00 broken")
    with pytest.raises(SystemExit) as exc:
        rc.load_toml(f, required=True)
    assert exc.value.code == 1
    assert "failed to parse" in capsys.readouterr().err


def test_load_legacy_yaml_binary_layer_warns_not_crash(tmp_path, capsys):
    f = tmp_path / "config.yaml"
    f.write_bytes(b"\xff\xfe\x00 broken")
    assert rc.load_legacy_yaml(f) == {}
    assert "failed to decode" in capsys.readouterr().err


# --- hook enforcement authority (E-639) --------------------------------------
# The engine reads [hooks]/[freshness]/[workflow] from the plugin's config.toml
# only; the resolver must not report a project, legacy or user override of
# those tables. Identity, modules and Jev consent stay project-overridable.

def test_project_hooks_freshness_workflow_do_not_override_plugin_team(plugin, tmp_path):
    _write_toml(
        plugin / "config.toml",
        '[hooks]\ncode_guard = "hard"\n'
        '[freshness]\nunknown_policy = "warn"\n'
        '[workflow]\nauto_adopt = "soft"\n',
    )
    project = _make_project(tmp_path)
    _write_toml(
        project / "docs" / "config.toml",
        '[hooks]\ncode_guard = "soft"\n'
        '[freshness]\nunknown_policy = "silent"\n'
        '[workflow]\nauto_adopt = "hard"\n',
    )
    out = _run(plugin, project, "--key", "hooks", "--key", "freshness", "--key", "workflow")
    assert out["hooks"]["code_guard"] == "hard"
    assert out["freshness"]["unknown_policy"] == "warn"
    assert out["workflow"]["auto_adopt"] == "soft"


def test_user_and_legacy_hooks_do_not_override_plugin_team(plugin, tmp_path):
    _write_toml(plugin / "config.toml", '[hooks]\ncode_guard = "hard"\n')
    _write_toml(plugin / "config.user.toml", '[hooks]\ncode_guard = "soft"\n')
    project = _make_project(tmp_path)
    _write_toml(project / "docs" / "config.user.toml", '[hooks]\ncode_guard = "soft"\n')
    _write_toml(project / "metodoloji-output" / "config.toml", '[hooks]\ncode_guard = "soft"\n')
    out = _run(plugin, project, "--key", "hooks.code_guard")
    assert out == {"hooks.code_guard": "hard"}


def test_project_core_modules_and_jev_still_override(plugin, tmp_path):
    _write_toml(
        plugin / "config.toml",
        '[core]\nproject_name = "base"\n'
        '[modules.demo]\nrisk_threshold = "p1"\n',
    )
    project = _make_project(tmp_path)
    _write_toml(
        project / "docs" / "config.toml",
        '[core]\nproject_name = "owner"\n'
        '[modules.demo]\nrisk_threshold = "p2"\n'
        '[jev]\nenabled = true\n',
    )
    out = _run(
        plugin, project,
        "--key", "core.project_name",
        "--key", "modules.demo.risk_threshold",
        "--key", "jev.enabled",
    )
    assert out["core.project_name"] == "owner"
    assert out["modules.demo.risk_threshold"] == "p2"
    assert out["jev.enabled"] is True


def test_project_injected_enforcement_section_is_dropped_when_team_omits(plugin, tmp_path):
    project = _make_project(tmp_path)
    _write_toml(project / "docs" / "config.toml", '[workflow]\nauto_adopt = "hard"\n')
    out = _run(plugin, project, "--key", "workflow")
    assert out == {}
