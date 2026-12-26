"""Tests for hooks/engine/modules/utils.py — path classification helpers."""

import os
import sys
from pathlib import Path

import pytest

_HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HOOKS))

from modules.utils import (  # noqa: E402
    extract_story_key_from_content,
    is_code_target,
    is_free,
    norm_path,
    rel_to_root,
    repo_root,
)


def test_norm_path_forward_slashes():
    assert norm_path("src\\foo.py") == "src/foo.py"
    assert norm_path("./src/foo.py") == "src/foo.py"
    assert norm_path("C:/x/src.py") == "/x/src.py"  # drive stripped, leading slash kept


def test_norm_path_repeated_dots():
    assert norm_path("././src/x.py") == "src/x.py"
    assert norm_path("") == ""


def test_norm_path_drive_variants():
    assert norm_path("c:/x.py") == "/x.py"
    assert norm_path("C:\\x\\y.py") == "/x/y.py"


def test_norm_path_msys_drive_form():
    """Git Bash '/c/Users/x' resolves to the native form on Windows.

    On POSIX '/c/Users/x' is a genuine absolute path and must stay untouched —
    the conversion is deliberately Windows-only.
    """
    if os.name == "nt":
        assert norm_path("/c/Users/x/src.py") == "/Users/x/src.py"
        assert norm_path("/cygdrive/c/Users/x/src.py") == "/Users/x/src.py"
        assert norm_path("/c") == ""
    else:
        assert norm_path("/c/Users/x/src.py") == "/c/Users/x/src.py"


def test_rel_to_root_msys_drive_form_matches_native_root():
    """Root and target must end up in the same form, or nothing relativizes."""
    if os.name == "nt":
        assert rel_to_root("C:/Users/x/proj", 
                           "/c/Users/x/proj/scratch/a.py") == "scratch/a.py"
    else:
        assert rel_to_root("/repo", "/c/Users/x/a.py") == "/c/Users/x/a.py"


def test_repo_root_normalizes_msys_drive(monkeypatch):
    """A Git Bash project root must abspath to the real drive, not 'C:\\c\\...'."""
    if os.name != "nt":
        pytest.skip("MSYS drive form only exists on Windows")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/c/proj")
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Drive-letter case is preserved from the input; Windows paths are case-insensitive.
    assert os.path.normcase(repo_root({})) == os.path.normcase(os.path.abspath("C:/proj"))


def test_is_free_free_zones():
    assert is_free("scratch/explore.py")
    assert is_free("tmp/t.txt")
    assert is_free("docs/README.md")
    assert is_free(".metodoloji/logs/hook-audit.log")
    assert is_free("_metodoloji/foo.py")
    # explore_* is free as a root-level FILE; a nested path stays gated.
    assert is_free("explore_x.py")
    assert not is_free("explore_evil/payload.py")
    assert not is_free("explore_main.py/foo")


def test_is_free_docs_raw():
    assert is_free("docs/foo/raw/data.json")


def test_free_zone_case_follows_the_filesystem():
    """Free-zone membership follows the filesystem's own case rule (E-035).

    The prefix tuples are lowercase and the docs regexes carried a blanket
    `(?i)`, so the two spellings of one surface disagreed per OS: on a
    case-SENSITIVE filesystem `DOCS/e/raw/p.py` was freed although it is a
    different directory (fail-open — a zone the doctrine never listed), while
    on a case-INSENSITIVE one `SCRATCH/p.py` was gated although it IS scratch/
    (the documented "gapless" free zone, fail-closed). is_free now folds case
    exactly the way the filesystem does: fold on nt (same physical file),
    exact on POSIX (a differently-cased name is a different file).
    """
    fold = os.name == "nt"
    # Canonical spellings stay free everywhere.
    assert is_free("scratch/explore.py") is True
    assert is_free("docs/foo/raw/data.json") is True
    assert is_free("explore_x.py") is True
    assert is_free("scripts/check-methodology.sh") is True
    # Case variants: free iff the filesystem reads them as the same file.
    assert is_free("SCRATCH/explore.py") is fold
    assert is_free("Scratch/explore.py") is fold
    assert is_free("DOCS/foo/raw/payload.py") is fold
    assert is_free("DOCS/notes.MD") is fold
    assert is_free("EXPLORE_x.py") is fold
    assert is_free("SCRIPTS/check-methodology.sh") is fold
    # A case variant of a PROTECTED tree stays gated on every filesystem
    # (protected must never widen by spelling).
    assert is_free("SRC/main.py") is False
    assert is_free("LIB/engine/core.py") is False


def test_is_free_infra_files():
    assert is_free("scripts/check-methodology.sh")
    assert is_free("skills/research-experiment/scripts/run_experiment.py")


def _mklink(link, target):
    """Build a link, falling back to a Windows junction (no privilege needed).

    Returns True when the link exists; False when the platform forbids both
    forms — the caller then skips only what it could not build, so the test
    still runs everything the host supports (E-036 must be falsifiable on a
    privilege-less Windows box too: a junction resolves exactly like a
    symlink in os.path.realpath, so it is the same escape).
    """
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt" and target.is_dir():
        import subprocess
        try:
            # stdin=DEVNULL: mklink reads nothing, and an inherited stdio
            # handle the host cannot duplicate fails the spawn (WinError 6).
            proc = subprocess.run(["cmd", "/c", "mklink", "/J",
                                   str(link), str(target)], capture_output=True,
                                  stdin=subprocess.DEVNULL)
        except OSError:
            return False
        return proc.returncode == 0 and link.exists()
    return False


def test_free_zone_symlink_escape_is_not_free(tmp_path, monkeypatch):
    """A symlink out of a free zone must not release what it points at (E-036).

    norm_path is lexical by design (E-006), so `scratch/link -> ../src`
    used to be freed as a scratch path while the OS resolves every write
    through it into the PROTECTED src/ tree — the whole protected tree
    reachable with no approval. The release decision now re-checks the
    filesystem-resolved path: only a target that is itself free keeps the
    free verdict; a resolution that fails or escapes the project is
    fail-closed (gated).
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "scratch").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Plain scratch files stay gapless (the fix must not over-block).
    assert is_free("scratch/plain.py") is True
    # The escape: a free-zone link into the protected tree.
    if not _mklink(tmp_path / "scratch" / "link", tmp_path / "src"):
        import pytest as _pytest
        _pytest.skip("no symlink/junction support on this host")
    assert is_free("scratch/link/evil.py") is False, (
        "a symlinked path out of scratch/ released the protected tree")
    # Root-level explore_* file symlinked to the protected tree (symlink
    # only — a junction cannot point at a file, so this part may skip).
    if _mklink(tmp_path / "explore_link.py", tmp_path / "src" / "main.py"):
        assert is_free("explore_link.py") is False, (
            "an explore_* symlink released the protected file it points at")
    # A symlink that ESCAPES the project is fail-closed too.
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir(exist_ok=True)
    try:
        (tmp_path / "scratch" / "out").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    else:
        assert is_free("scratch/out/x.py") is False
    # The reverse direction is unchanged: a link INTO a free zone from a
    # protected dir stays gated (the lexical prefix already gated it).
    if _mklink(tmp_path / "src" / "free_link", tmp_path / "scratch"):
        assert is_free("src/free_link/notes.py") is False


def test_free_zone_symlink_closure_wiring(monkeypatch):
    """is_free consults the filesystem-resolved spelling (E-036) — the
    wiring that closes the escape, pinned so it stays falsifiable on hosts
    that cannot build links (privilege-less Windows): the resolution helper
    is the single seam, and the release direction fails CLOSED through it.
    """
    from modules import utils
    # Resolved target is protected -> the lexical free verdict is revoked.
    monkeypatch.setattr(utils, "_resolved_project_rel", lambda p: "src/main.py")
    assert is_free("scratch/link/evil.py") is False
    # Resolved target is free -> the free verdict survives resolution.
    monkeypatch.setattr(utils, "_resolved_project_rel", lambda p: "scratch/other.py")
    assert is_free("scratch/link/evil.py") is True
    # Resolution failure is fail-closed on the release direction only.
    monkeypatch.setattr(utils, "_resolved_project_rel", lambda p: None)
    assert is_free("scratch/plain.py") is False
    # ...and a gated path stays gated whatever the resolver says.
    monkeypatch.setattr(utils, "_resolved_project_rel", lambda p: "scratch/x.py")
    assert is_free("src/main.py") is False


def test_is_free_empty():
    assert is_free("") is True
    assert is_free("/") is True


def test_is_free_not_free():
    assert not is_free("src/main.py")
    assert not is_free("lib/engine/core.py")
    # Anything starting with explore_ is free (even a plain name).
    assert is_free("explore_main.py")
    # ... but only at the root level: an explore_* directory must NOT release
    # its subtree (free-zone bypass via explore_evil/payload.py).
    assert not is_free("explore_evil/payload.py")
    assert not is_free("explore_notes/inner/deep.py")


def test_plugin_trees_protected_in_ordinary_project(monkeypatch, tmp_path):
    """hooks/, scripts/, skills/ are plugin source trees.
    When the project root is NOT the methodology root, they are NOT free —
    the experiment gate applies."""
    from modules import config, utils
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", tmp_path)
    monkeypatch.setattr(utils, "repo_root", lambda json_in: str(tmp_path / "user-project"))
    assert not is_free("scripts/tool.py")
    assert not is_free("hooks/engine/main.py")
    assert not is_free("skills/dev-story/SKILL.md")


def test_plugin_trees_free_when_project_is_methodology_root(monkeypatch, tmp_path):
    """Self-modification: when the project root IS the methodology root,
    plugin source trees are released without experiment approval."""
    from modules import config, utils
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", tmp_path)
    monkeypatch.setattr(utils, "repo_root", lambda json_in: str(tmp_path))
    assert is_free("scripts/tool.py")
    assert is_free("hooks/engine/main.py")
    assert is_free("skills/dev-story/SKILL.md")
    assert is_free("skills/dev-story/customize.toml")


def test_plugin_docs_assets_free_only_in_self_modification(monkeypatch, tmp_path):
    """Shipped HTML guides in docs/assets are plugin launch assets, not product
    code: free in this checkout, still gated in an ordinary project. The
    check-plugin scope audit had flagged the ten readme guides as uncovered
    even though every other plugin source tree was already free here."""
    from modules import config, utils
    assert "docs/assets/" in config.PLUGIN_FREE_PREFIXES
    assert "docs/assets/" not in config.FREE_PREFIXES
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", tmp_path)
    monkeypatch.setattr(utils, "repo_root", lambda json_in: str(tmp_path))
    assert is_free("docs/assets/readme/chain-guide.html") is True
    assert is_free("docs/assets/readme/new-guide.html") is True
    assert is_free("hooks/engine/main.py") is True
    assert is_free("src/app.py") is False
    monkeypatch.setattr(utils, "repo_root", lambda json_in: str(tmp_path / "ordinary"))
    assert is_free("docs/assets/readme/chain-guide.html") is False
    assert is_free("hooks/engine/main.py") is False


def test_plugin_trees_protected_when_no_project_env(monkeypatch, tmp_path):
    """Fail-closed default: with no project-root env, plugin trees stay protected
    (the check must not silently release them)."""
    from modules import config, utils
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", tmp_path)
    # repo_root falls back to os.getcwd() — pin it away from the methodology root.
    monkeypatch.setattr(utils, "repo_root", lambda json_in: "/somewhere/else")
    assert not is_free("scripts/tool.py")
    assert not is_free("skills/anything.py")


def test_plugin_checkout_is_self_modifying_with_an_installed_engine(monkeypatch, tmp_path):
    """A full plugin checkout is the methodology working on itself.

    Real dogfood session: the hook process loaded the INSTALLED engine, while
    the operator edited the checkout. Path equality said "different roots", so
    editing `hooks/engine/modules/*.py` demanded an experiment approved by the
    very gate being edited — a circular gate. The marker set identifies a
    checkout without weakening ordinary projects.
    """
    from modules import config, utils
    checkout = tmp_path / "checkout"
    for rel in utils._METHODOLOGY_CHECKOUT_MARKERS:
        path = checkout / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("marker\n", encoding="utf-8")
    monkeypatch.setattr(config, "_METHODOLOGY_ROOT", tmp_path / "installed")
    monkeypatch.setattr(utils, "repo_root", lambda json_in: str(checkout))
    assert utils._project_is_methodology_root() is True
    assert is_free("hooks/engine/modules/guard.py") is True
    assert is_free("scripts/check-plugin.sh") is True
    # Product code is still gated: the release is only for plugin trees.
    assert is_free("src/app.py") is False


def test_version_literal_is_not_a_code_target():
    """A dotted version token is not a file (E-037).

    Real session (2026-10-12): a version literal reaching the gate as a
    target was denied as code (suffix `.0` = unknown extension, fail-closed
    tail) — "No approved experiment record for 0.1.0 … attempt #19". A
    bare `v?MAJOR.MINOR(.PATCH)*` token carries version semantics, never
    file semantics; a name with a REAL extension keeps its verdict.
    """
    for token in ("0.1.0", "1.2.5", "v0.1.30", "3.11", "2026.10.12"):
        assert is_code_target(token) is False, token
    assert is_code_target("v1.2.3.py") is True   # real extension stays code
    assert is_code_target("src/foo.py") is True
    assert is_code_target("docs/report.2026.10.data") is True  # unknown ext: fail-closed
    assert is_code_target("docs/report.2026.10.md") is False  # .md is non-code by design


def test_is_code_target_classification():
    # Code: unknown/executable extensions are code
    assert is_code_target("src/foo.py")
    assert is_code_target("lib/engine.py")
    assert is_code_target("Makefile")
    assert is_code_target("Dockerfile")
    assert is_code_target(".github/workflows/ci.yml")
    # Non-code: data/markup/assets
    assert not is_code_target("README.md")
    assert not is_code_target("data.json")
    assert not is_code_target("config.yaml")
    assert not is_code_target("image.png")
    assert not is_code_target(".gitignore")
    # Environment templates are operator docs, not product code (S-017: the
    # write gate refused mail-bridge/.env.example, so HEALTH_TOKEN could not
    # be documented).
    assert not is_code_target("mail-bridge/.env.example")
    assert not is_code_target(".env.sample")
    assert not is_code_target(".env.template")


def test_is_code_target_code_dirs():
    assert is_code_target("src/deep/file.py")
    assert is_code_target("lib/helper.ts")
    assert is_code_target("tools/build.py")
    assert is_code_target("core/x.go")
    assert is_code_target("app/main.py")


def test_is_code_target_dev_null():
    assert not is_code_target("dev/null")
    assert not is_code_target("dev/null/x")


def test_is_code_target_shell_junk_is_not_a_path():
    # Redirect destinations arrive glued to their terminator: `cmd > /dev/null;.`
    # reaches the classifier as "dev/null;.". The fail-closed tail used to read
    # the junk as an unlisted extension and report the phantom as code written
    # (live Stop report: "code written this session: /dev/null;.").
    assert not is_code_target("/dev/null;.")
    assert not is_code_target("dev/null;.")
    assert not is_code_target("out/$(date).py")
    assert not is_code_target("src/a.py&&b.py")
    # Real paths (no punctuation) stay gated.
    assert is_code_target("src/new.py")


def test_is_code_target_exec_config():
    assert is_code_target(".github/workflows/ci.yml")
    assert is_code_target("docker-compose.yml")
    assert is_code_target("package.json")


def test_norm_path_dotdot_and_slashes():
    assert norm_path("src//a.py") == "src/a.py"
    assert norm_path("scratch/../src/x.py") == "src/x.py"
    assert norm_path("  src/x.py  ") == "src/x.py"
    assert norm_path("C:\\x\\y.py") == "/x/y.py"


def test_rel_to_root_sibling_prefix_not_stripped():
    # /repo-evil/x under root /repo must NOT rebase as repo-internal.
    assert rel_to_root("/repo", "/repo-evil/x.py") == "/repo-evil/x.py"
    assert rel_to_root("/repo", "/repo/src/x.py") == "src/x.py"


def test_normalize_notebook_edit():
    from modules.utils import normalize_hook_input
    # Real Claude Code NotebookEdit payload carries notebook_path/new_source.
    norm = normalize_hook_input({
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": "nb/x.ipynb", "new_source": "x = 1",
                       "cell_id": "cell-1", "edit_mode": "replace"}})
    assert norm["tool_name"] == "notebook_editor"
    assert norm["tool_input"]["path"] == "nb/x.ipynb"
    assert norm["tool_input"]["notebook_path"] == "nb/x.ipynb"
    # The older file_path spelling still maps to the same target field.
    legacy = normalize_hook_input({"tool_name": "NotebookEdit",
                                   "tool_input": {"file_path": "nb/x.ipynb"}})
    assert legacy["tool_name"] == "notebook_editor"
    assert legacy["tool_input"]["path"] == "nb/x.ipynb"


def test_normalize_hermes_notebook_edit_path(monkeypatch):
    from modules.utils import normalize_hook_input
    monkeypatch.setenv("METODOLOJI_RUNTIME", "hermes")
    norm = normalize_hook_input({
        "tool_name": "notebook_edit",
        "tool_input": {"notebook_path": "nb/y.ipynb", "new_source": "x = 1",
                       "edit_mode": "insert"}})
    assert norm["tool_name"] == "notebook_editor"
    assert norm["tool_input"]["path"] == "nb/y.ipynb"
    assert norm["tool_input"]["notebook_path"] == "nb/y.ipynb"


def test_normalize_future_tool_with_notebook_payload_infers_write():
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({
        "tool_name": "FutureNotebookTool",
        "tool_input": {"notebook_path": "nb/z.ipynb", "new_source": "x = 1",
                       "edit_mode": "replace"}})
    assert norm["tool_name"] == "file_editor"
    assert norm["tool_input"]["path"] == "nb/z.ipynb"


def test_normalize_malformed_notebook_path_is_marked_ambiguous():
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": ["nb/a.ipynb", "nb/b.ipynb"],
                       "new_source": "x", "edit_mode": "replace"}})
    assert norm["tool_name"] == "notebook_editor"
    assert norm.get("ambiguous_write_payload") is True


def test_normalize_unknown_tool_flagged():
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "FutureTool",
                                 "tool_input": {}})
    assert norm["tool_name"] == "unknown"
    assert norm["raw_tool_name"] == "FutureTool"


def test_normalize_powershell_is_a_terminal_tool():
    """Claude Code's Windows shell tool must gate like `Bash`.

    A real win32 session ran its shell work through `PowerShell`. Before this
    mapping the name fell to the "unknown" branch, where guard WARNED and
    allowed — so `Set-Content src/a.py …` bypassed the experiment gate.
    """
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "PowerShell",
                                 "tool_input": {"command": "Set-Content src/a.py 'x'"}})
    assert norm["tool_name"] == "terminal"
    assert norm["tool_input"]["command"] == "Set-Content src/a.py 'x'"
    # `cmd` alias is bridged to `command`, exactly like Bash.
    norm2 = normalize_hook_input({"tool_name": "PowerShell",
                                  "tool_input": {"cmd": "Out-File src/b.py"}})
    assert norm2["tool_name"] == "terminal"
    assert norm2["tool_input"]["command"] == "Out-File src/b.py"


@pytest.mark.parametrize("runtime", ["claude", "openhands"])
def test_normalize_unknown_tool_flagged_with_runtime(monkeypatch, runtime):
    """E-010: hook-entry.sh always passes a runtime, so the production path must
    mark an unrecognized name too — not only the runtime-less path the tests
    above exercise."""
    from modules.utils import normalize_hook_input
    monkeypatch.setenv("METODOLOJI_RUNTIME", runtime)
    norm = normalize_hook_input({"tool_name": "SomeFutureTool", "tool_input": {}})
    assert norm["tool_name"] == "unknown"
    assert norm["raw_tool_name"] == "SomeFutureTool"


@pytest.mark.parametrize("runtime", ["claude", "openhands", None])
def test_normalize_known_tools_unaffected_by_runtime(monkeypatch, runtime):
    """E-010 regression: the catch-all must not swallow known vocabularies."""
    from modules.utils import normalize_hook_input
    if runtime is None:
        monkeypatch.delenv("METODOLOJI_RUNTIME", raising=False)
    else:
        monkeypatch.setenv("METODOLOJI_RUNTIME", runtime)
    cases = {
        "Write": "file_editor",
        "Edit": "file_editor",
        "MultiEdit": "file_editor",
        "NotebookEdit": "notebook_editor",
        "Bash": "terminal",
        "PowerShell": "terminal",
        "file_editor": "file_editor",
        "terminal": "terminal",
        "notebook_editor": "notebook_editor",
    }
    for raw, expected in cases.items():
        assert normalize_hook_input({"tool_name": raw, "tool_input": {}})["tool_name"] == expected
    # Stop / SessionStart payloads carry no tool — they must stay non-tools.
    for raw in ("", None):
        assert normalize_hook_input({"tool_name": raw, "tool_input": {}})["tool_name"] in ("", None)


def test_is_code_target_src_md_not_code():
    # CODE_DIRS shortcut must not promote data files: src/*.md is docs.
    assert not is_code_target("src/README.md")
    assert not is_code_target("SRC/notes.md")
    assert not is_code_target("Src/data.json")


def test_is_code_target_toolchain_config_not_code():
    # Brownfield false-block class: bundler/ORM/TS configs are not app code.
    assert not is_code_target("prisma.config.ts")
    assert not is_code_target("backend/prisma.config.ts")
    assert not is_code_target("vite.config.ts")
    assert not is_code_target("tsconfig.json")
    assert not is_code_target("tsconfig.node.json")
    assert not is_code_target("package-lock.json")
    # Real code still gated, even next to configs.
    assert is_code_target("src/main.py")
    assert is_code_target("prisma/schema-helper.py")


def test_rel_to_root():
    assert rel_to_root("C:/proj", "C:/proj/src/x.py") == "src/x.py"
    assert rel_to_root("C:/proj", "src/x.py", "C:/proj") == "src/x.py"


def test_rel_to_root_outside_root_kept_abs():
    # A path outside the root stays as-is (normalized, not truncated).
    assert rel_to_root("C:/proj", "C:/other/x.py") == "/other/x.py"


def test_rel_to_root_empty():
    assert rel_to_root("C:/proj", "") == ""
    assert rel_to_root("C:/proj", None) == ""


def test_repo_root_env_priority(tmp_path):
    import os
    old = os.environ.pop("CLAUDE_PROJECT_DIR", None)
    envroot = str(tmp_path / "envroot")  # absolute on this platform
    os.environ["OPENHANDS_PROJECT_DIR"] = envroot
    try:
        assert repo_root({}) == os.path.abspath(envroot)
    finally:
        if old:
            os.environ["CLAUDE_PROJECT_DIR"] = old
        os.environ.pop("OPENHANDS_PROJECT_DIR", None)


def test_repo_root_json_cwd_fallback(tmp_path):
    import os
    old_c = os.environ.pop("CLAUDE_PROJECT_DIR", None)
    old_o = os.environ.pop("OPENHANDS_PROJECT_DIR", None)
    try:
        cwd = str(tmp_path / "from-json")  # absolute on this platform
        assert repo_root({"cwd": cwd}) == os.path.abspath(cwd)
    finally:
        if old_c:
            os.environ["CLAUDE_PROJECT_DIR"] = old_c
        if old_o:
            os.environ["OPENHANDS_PROJECT_DIR"] = old_o


# --- top-level payload seam (E-006) ------------------------------------------
# `cwd` arrives on the same wire channel as tool_input: a mistyped one (123,
# ["x"], {"a": 1}) must be SKIPPED, never crash repo_root — a traceback inside
# the handler is a no-decision turn the runner may read as an allow.

_NON_STRING_CWD = (123, 4.5, True, ["x"], {"a": 1}, None)


@pytest.mark.parametrize("bad_cwd", _NON_STRING_CWD)
def test_repo_root_non_string_cwd_falls_back(monkeypatch, bad_cwd):
    """A mistyped payload cwd is not a root signal: skip to process cwd (E-006)."""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    # Before E-006 every shape but None raised inside _msys_to_native()
    # (AttributeError / TypeError) — no decision on guard/audit/stop.
    assert repo_root({"cwd": bad_cwd}) == repo_root({})


def test_repo_root_env_wins_over_malformed_cwd(monkeypatch, tmp_path):
    """The type guard preserves the documented priority: env root still wins."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    assert repo_root({"cwd": 123}) == os.path.abspath(str(tmp_path))


def test_repo_root_string_cwd_still_honored(monkeypatch, tmp_path):
    """The guard must not widen: a string cwd keeps its exact behavior."""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    cwd = str(tmp_path / "from-json")
    assert repo_root({"cwd": cwd}) == os.path.abspath(cwd)


def test_extract_story_key_colon():
    assert extract_story_key_from_content("# Story: S-001\n") == "S-001"


def test_extract_story_key_space():
    assert extract_story_key_from_content("# Story S-001\n") == "S-001"


def test_extract_story_key_ignores_a_prose_word_before_the_colon():
    """`# Story Record: S-037` is a record TITLE, not `Story <key>` form.

    The loose `# Story <token>` match returned the prose word `Record`, so the
    commit gate validated cloud-mail's S-042 record as a story named "Record"
    and denied it for having no QR record for "Record". The fallback now
    requires a key-shaped token.
    """
    assert extract_story_key_from_content(
        "# Story Record: S-037 — Realtime\n") == ""
    assert extract_story_key_from_content(
        "# Story S-060-scope-guard-hermeticity\n") == "S-060-scope-guard-hermeticity"
    assert extract_story_key_from_content("# Story 1.1: prose title\n") == ""


def test_extract_story_key_no_match():
    assert extract_story_key_from_content("## Title\nbody") == ""


# --- tool_input shape hardening (E-003) --------------------------------------
# Hook input is a wire format from another process; malformed shapes must
# never crash the engine (traceback = no decision = fail-open risk).


def test_normalize_tool_input_non_object_becomes_command():
    """A scalar tool_input no longer satisfies any {path,command,content}
    contract, but it still carries one opaque 'stdin word/user typed a thing'
    value — carried as a synthetic terminal command instead of crashing on
    dict() coercion (E-003) or being dropped silently."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "terminal", "tool_input": "ls"})
    assert norm["tool_input"] == {"command": "ls"}
    # Non-code-looking values never crash either.
    norm2 = normalize_hook_input({"tool_name": "terminal", "tool_input": ["ls"]})
    assert norm2["tool_input"] == {"command": "ls"}
    assert normalize_hook_input({"tool_name": "terminal", "tool_input": None})[
        "tool_input"] == {}


def test_normalize_malformed_values_coerced_not_crashing():
    """Crash-susceptible routing coefficients are stringified defensively."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "terminal",
                                 "tool_input": {"command": ["cat", "README.md"]}})
    assert norm["tool_input"]["command"] == "cat README.md"
    # PowerShell `cmd` alias coerces the same way.
    norm2 = normalize_hook_input({"tool_name": "PowerShell",
                                  "tool_input": {"cmd": ["Out-File", "x"]}})
    assert norm2["tool_input"]["command"] == "Out-File x"
    norm3 = normalize_hook_input({"tool_name": "file_editor",
                                  "tool_input": {"path": 123}})
    assert norm3["tool_input"]["path"] == "123"
    norm4 = normalize_hook_input({"tool_name": "file_editor",
                                  "tool_input": {"path": True}})
    assert norm4["tool_input"]["path"] == "True"  # scalars coerce via str()
    # None routing key normalizes to empty ("" -> guard early-allows).
    norm5 = normalize_hook_input({"tool_name": "terminal", "tool_input": {"command": None}})
    assert norm5["tool_input"]["command"] == ""


def test_normalize_mapping_value_coerces_to_words():
    """A dict-typed routing key renders as deterministic k=v words."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "terminal",
                                 "tool_input": {"command": {"cmd": "ls"}}})
    assert norm["tool_input"]["command"] == "cmd=ls"


def test_normalize_metadata_keys_stay_native():
    """Only keys the engine routes on are coerced; the rest pass through."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "terminal",
                                 "tool_input": {"command": "ls",
                                                "timeout": 30}})
    assert norm["tool_input"]["timeout"] == 30


# --- bounded coercion (E-007) ------------------------------------------------
# A routing value nested past the recursion limit used to raise RecursionError
# inside _coerce_json_scalar (two frames per level: function + genexpr), which
# escaped main()'s handler call with NO decision — guard/pre/quality/deploy/
# audit all failed open at depth >= 500. Past _COERCE_MAX_DEPTH the subtree
# renders as a deterministic truncation marker instead of recursing.

def _deep_list(depth, leaf="x"):
    v = leaf
    for _ in range(depth):
        v = [v]
    return v


def test_coerce_json_scalar_depth_bounded_list():
    from modules.utils import _coerce_json_scalar
    out = _coerce_json_scalar(_deep_list(5000))
    assert isinstance(out, str)
    assert "truncated" in out


def test_coerce_json_scalar_depth_bounded_dict():
    from modules.utils import _coerce_json_scalar
    root: dict = {}
    cur = root
    for _ in range(5000):
        nxt: dict = {}
        cur["k"] = nxt
        cur = nxt
    out = _coerce_json_scalar(root)
    assert isinstance(out, str)
    assert "truncated" in out


def test_coerce_json_scalar_shallow_renderings_unchanged():
    """The bound must not widen: shallow shapes render byte-identically."""
    from modules.utils import _coerce_json_scalar
    assert _coerce_json_scalar(["a", "b"]) == "a b"
    assert _coerce_json_scalar({"b": 1, "a": 2}) == "a=2 b=1"
    assert _coerce_json_scalar("s") == "s"
    assert _coerce_json_scalar(None) == ""
    assert _coerce_json_scalar(5) == "5"


def test_coerce_depth_probe_matches_the_render_bound():
    """The probe and the renderer must agree on where truncation starts.

    If the probe were looser than the renderer, a marker string would pass as a
    value again (the fail-open this pins closed); if it were stricter, ordinary
    argv-form commands would be denied. Assert AGREEMENT across the boundary
    rather than a hand-counted depth: the renderer truncates a container found
    at depth >= _COERCE_MAX_DEPTH, so the nesting count that first trips either
    one is a property of both, not a literal to restate here.
    """
    from modules.utils import (_COERCE_MAX_DEPTH, _coerce_json_scalar,
                               _exceeds_coerce_depth)
    for depth in range(_COERCE_MAX_DEPTH - 2, _COERCE_MAX_DEPTH + 3):
        value = _deep_list(depth)
        assert _exceeds_coerce_depth(value) == ("truncated" in _coerce_json_scalar(value)), depth
    assert not _exceeds_coerce_depth(_deep_list(_COERCE_MAX_DEPTH - 1))
    assert _exceeds_coerce_depth(_deep_list(_COERCE_MAX_DEPTH + 1))


def test_coerce_depth_probe_handles_dicts_and_leaves():
    from modules.utils import _exceeds_coerce_depth
    assert not _exceeds_coerce_depth("git status")
    assert not _exceeds_coerce_depth(["ls", "-la"])
    assert not _exceeds_coerce_depth({"a": {"b": {"c": 1}}})
    deep_dict: dict = {}
    cur = deep_dict
    for _ in range(5000):
        nxt: dict = {}
        cur["k"] = nxt
        cur = nxt
    assert _exceeds_coerce_depth(deep_dict)


def test_normalize_marks_truncated_routing_key():
    """A truncated routing value must surface as a flag, not as its marker."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "terminal",
                                 "tool_input": {"command": _deep_list(20000)}})
    assert norm["truncated_routing_key"] == "command"
    # The marker must not also survive as a judgeable command string.
    assert "truncated at depth" in norm["tool_input"]["command"]


def test_normalize_leaves_shallow_payloads_unflagged():
    from modules.utils import normalize_hook_input
    for tool_input in ({"command": "git status"}, {"command": ["ls", "-la"]},
                       {"path": "src/a.py", "content": "x = 1\n"}):
        norm = normalize_hook_input({"tool_name": "terminal", "tool_input": tool_input})
        assert "truncated_routing_key" not in norm, tool_input



def test_normalize_deep_routing_value_decides_not_crash():
    """Through normalize (the live caller): a depth-500 path coerces, not raises."""
    from modules.utils import normalize_hook_input
    norm = normalize_hook_input({"tool_name": "file_editor",
                                 "tool_input": {"path": _deep_list(500, "docs/a.md")}})
    assert isinstance(norm["tool_input"]["path"], str)
    assert "truncated" in norm["tool_input"]["path"]


# --- brief_text: a bound that never cuts a token in half (E-187) --------------

def test_brief_text_keeps_short_values_verbatim():
    from modules.utils import brief_text
    value = "E-186: APPROVED: measured=1.0 == threshold=1.0"
    assert brief_text(value, 80) == value
    # exactly at the bound is still whole — no marker for a value that fits
    assert brief_text("x" * 60, 60) == "x" * 60


def test_brief_text_lands_on_a_boundary_and_marks_the_elision():
    from modules.utils import brief_text
    value = "APPROVED — engine changed on the shared scope " * 4
    out = brief_text(value, 40)
    assert out.endswith("…") and len(out) <= 41
    # the cut landed between words, not inside one, and left no dangling dash
    assert out[:-1] == out[:-1].rstrip()
    assert out[:-1][-1].isalnum()


def test_brief_text_never_returns_half_a_gate_token():
    from modules.utils import brief_text
    token = "GATE-OK-E-186-a365d69b823ca8478568acfa31b3e8f9"
    value = ("E-186: APPROVED: measured=1.0 == threshold=1.0 "
             f"({token}) — code landed")
    for limit in (40, 51, 60, 80, 90, 95):
        out = brief_text(value, limit)
        assert "GATE-OK-E-18" not in out, (limit, out)
        assert out.count("(") == out.count(")"), (limit, out)
        assert out.count("…") <= 1, (limit, out)
        if token in out:
            assert f"({token})" in out, (limit, out)


def test_counted_list_names_the_remainder_it_hid():
    """E-196: a bounded list is a claim about the whole list.

    Live stop report, 2026-11-22: eight flagged hand-off signals across two
    skills, five named, no marker — and the outer bound of five was reached
    only because a per-skill `[:3]` had already dropped two. The join now
    collects everything and counts the remainder in the repo's `(+N more)`
    style.
    """
    from modules.utils import counted_list
    labels = [f"E-00{n} (UNKNOWN, for s)" for n in range(1, 9)]
    out = counted_list(labels, 5, noun="signal")
    assert out.startswith("E-001 (UNKNOWN, for s), ")
    assert out.endswith("… (+3 more signals)")
    assert sum(1 for n in range(1, 9) if f"E-00{n}" in out) == 5


def test_counted_list_pluralises_a_consonant_y_noun():
    """E-211 named the sprint line's story groups; `story` + `s` is `storys`.

    The join appended a bare `s`, so the first y-noun it was asked for would
    have shipped a misspelling into every session opener.
    """
    from modules.utils import counted_list
    assert counted_list(["a", "b", "c", "d"], 2, noun="story") == \
        "a, b, … (+2 more stories)"
    # a vowel + y stays a plain plural, and a single remainder stays singular
    assert counted_list(["a", "b", "c"], 2, noun="day") == "a, b, … (+1 more day)"
    assert counted_list(["a", "b", "c", "d"], 3, noun="story") == \
        "a, b, c, … (+1 more story)"


def test_counted_list_keeps_singular_and_separator():
    from modules.utils import counted_list
    assert counted_list(["a", "b", "c"], 2, noun="signal") == "a, b, … (+1 more signal)"
    assert counted_list(["a", "b"], 3, noun="key") == "a, b"
    # at the limit there is nothing hidden, so nothing is marked
    assert counted_list(["a", "b", "c"], 3) == "a, b, c"
    # the space-joined inject keeps its separator on the marker too
    assert counted_list(["k1", "k2", "k3", "k4"], 3, noun="key", sep=" ") == \
        "k1 k2 k3 … (+1 more key)"


def test_issue_summary_is_the_semicolon_form_of_counted_list():
    """One helper behind E-195 and E-196, so the conventions cannot drift."""
    from modules.utils import issue_summary
    assert issue_summary(["a", "b"], 5) == "a; b"
    assert issue_summary([f"i{n}" for n in range(4)], 3) == "i0; i1; i2; … (+1 more issue)"
