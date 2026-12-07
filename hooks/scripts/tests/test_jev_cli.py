"""CLI contract tests for `hooks/scripts/jev.py` (phase 0).

`--json` must be machine-parseable on its own; diagnostics belong on stderr.
No test starts a network request.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = PLUGIN / "hooks" / "scripts" / "jev.py"


def _env(**overrides) -> dict:
    env = {key: value for key, value in os.environ.items()
           if key not in ("TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE")}
    env.update(overrides)
    return env


def run(*args, project, **env) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args, "--project-root", str(project)],
        capture_output=True, text=True, encoding="utf-8", cwd=str(PLUGIN),
        env=_env(**env), stdin=subprocess.DEVNULL)


def test_status_json_defaults(tmp_path):
    (tmp_path / "docs").mkdir()
    proc = run("status", "--json", project=tmp_path)
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["schema"] == "metodoloji.jev-status/v1"
    assert payload["config"]["enabled"] is False
    assert payload["config"]["egress"] == "off"
    assert payload["key"]["present"] is False
    assert payload["budget"]["calls"] == 0
    assert payload["cache_entries"] == 0
    assert all(row["effective"] is False for row in payload["surfaces"])
    # status is read-only: it must not create the state directory it inspects.
    assert not (tmp_path / ".metodoloji").exists()


def test_status_sees_enabled_project(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "config.toml").write_text("""
[jev]
enabled = true
egress = "redacted"
surfaces = ["record-preflight"]
""", encoding="utf-8")
    proc = run("status", "--json", project=tmp_path,
               TYPESAFE_API_KEY="test-key")
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["config"]["enabled"] is True
    assert payload["key"] == {"present": True, "source": "env", "error": None}
    record = next(row for row in payload["surfaces"]
                  if row["id"] == "record-preflight")
    assert record["effective"] is True
    story = next(row for row in payload["surfaces"]
                 if row["id"] == "story-advisory")
    assert story["effective"] is False
    assert story["reason"] == "surface-not-allowed"


def test_status_lists_the_built_phase4_surfaces(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "config.toml").write_text("""
[jev]
enabled = true
egress = "redacted"
surfaces = ["eval-grading"]
""", encoding="utf-8")
    proc = run("status", "--json", project=tmp_path,
               TYPESAFE_API_KEY="test-key")
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    grade = next(row for row in payload["surfaces"]
                 if row["id"] == "eval-grading")
    assert grade["configured"] is True
    assert grade["effective"] is True
    assert grade["phase"] == 4
    source = next(row for row in payload["surfaces"]
                  if row["id"] == "external-claims")
    assert source["effective"] is False
    assert source["reason"] == "surface-not-allowed"


def test_status_human_output(tmp_path):
    (tmp_path / "docs").mkdir()
    proc = run("status", project=tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.startswith("Jev · ")
    assert "enabled     false" in proc.stdout
    assert "surfaces:" in proc.stdout


def test_cache_purge_all(tmp_path):
    cache_dir = tmp_path / ".metodoloji" / "jev-cache" / "ab"
    cache_dir.mkdir(parents=True)
    (cache_dir / "abcd.json").write_text(json.dumps({
        "schema": "metodoloji.jev-cache/v1", "cache_key": "abcd",
        "created_at": 1, "ttl_hours": 168, "model": "jev-1.14.0",
        "answers": {"a": {"type": "noul", "noul": 0.5}}, "usage": {},
    }), encoding="utf-8")
    proc = run("cache", "purge", "--all", "--json", project=tmp_path)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["removed"] == 1
    assert not list((tmp_path / ".metodoloji" / "jev-cache").rglob("*.json"))


def test_usage_error_is_exit_4(tmp_path):
    proc = subprocess.run([sys.executable, str(SCRIPT)],
                          capture_output=True, text=True, cwd=str(PLUGIN),
                          env=_env(), stdin=subprocess.DEVNULL)
    assert proc.returncode == 4
