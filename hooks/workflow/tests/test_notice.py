"""The human channel: one bounded status line per workflow edge (E-175).

Before this module the workflow kernel spoke only to the model — `advisory.peek`
rode the session context and the CLI printed JSON to the agent — so a run could
advance with nobody at the keyboard knowing. These tests pin the user-facing
line: silent when nothing runs, bounded and naming the run when something does,
and in the project's own language.
"""

import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from hooks.workflow import notice  # noqa: E402

CLI = _ROOT / "hooks" / "scripts" / "workflow.py"


def _create_run(project: Path, slug: str = "demo") -> None:
    result = subprocess.run(
        [sys.executable, str(CLI), "create", "--builtin", "methodology-chain",
         "--slug", slug, "--project-root", str(project)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert result.returncode == 0, result.stderr


def test_no_line_when_nothing_is_running(tmp_path):
    assert notice.session_line(str(tmp_path)) == ""
    assert notice.turn_line(str(tmp_path)) == ""
    assert notice.stop_line(str(tmp_path)) == ""


def test_every_edge_names_the_run_and_stays_on_one_screen_line(tmp_path):
    _create_run(tmp_path)
    for line in (notice.session_line(str(tmp_path)),
                 notice.turn_line(str(tmp_path)),
                 notice.stop_line(str(tmp_path))):
        assert "demo" in line
        assert "\n" not in line
        assert len(line) <= notice.MAX_CHARS


def test_the_line_follows_the_project_language(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "config.toml").write_text(
        '[core]\ncommunication_language = "Turkish"\n', encoding="utf-8")
    _create_run(tmp_path)
    assert notice.session_line(str(tmp_path)).startswith("Metodoloji zinciri")


def test_completed_run_turn_line_uses_reconcile_result(tmp_path):
    result = {"advanced": [
        {"slug": "seo", "stage": "analyze", "next": "map", "status": "active"},
        {"slug": "seo", "stage": "map", "next": None, "status": "completed"},
    ]}
    line = notice.turn_line(str(tmp_path), result=result)
    assert line == "Chain — workflow 'seo' completed (analyze -> map -> completed)"
    assert "\n" not in line


def test_completed_turn_line_is_bounded_and_language_aware(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "config.toml").write_text(
        '[core]\ncommunication_language = "Turkish"\n', encoding="utf-8")
    stages = [{"slug": "a-very-long-workflow-slug", "stage": f"stage-{i:02d}",
               "next": f"stage-{i + 1:02d}" if i < 24 else None,
               "status": "active" if i < 24 else "completed"}
              for i in range(25)]
    line = notice.turn_line(str(tmp_path), result={"advanced": stages})
    assert line.startswith("Zincir — ")
    assert len(line) <= notice.MAX_CHARS
    assert line.endswith("…")


def test_completed_turn_line_ignores_malformed_and_active_only_results(tmp_path):
    for bad in (None, 3, "x", [], {}, {"advanced": "nope"},
                {"advanced": [{"slug": "s", "stage": "a", "next": "b",
                               "status": "active"}]}):
        assert notice.turn_line(str(tmp_path), result=bad) == ""


def test_completed_turn_line_survives_an_active_sibling_run(tmp_path):
    _create_run(tmp_path, "active-run")
    result = {"advanced": [
        {"slug": "finished-run", "stage": "one", "next": None,
         "status": "completed"},
    ]}
    line = notice.turn_line(str(tmp_path), result=result)
    assert "workflow 'finished-run' completed (one -> completed)" in line
    assert "active-run" in line
    assert "\n" not in line
    assert len(line) <= notice.MAX_CHARS
