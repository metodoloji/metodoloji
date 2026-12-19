"""E-327: audit recalls a proven fix only while its freshness verdict is current.

The bench `scripts/bench/bench_fix_recall_freshness.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import audit as audit_mod  # noqa: E402
from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402

FAILURE_OUTPUT = "Error: listen EADDRINUSE: address already in use :::3000"


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=30, stdin=subprocess.DEVNULL)


def _commit(root, message):
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _record(root, key, scope):
    path = root / "docs" / "experiments" / f"{key}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {key} — fixture\n"
        f"- **Status:** completed\n"
        f"- **Code Scope:** {scope}\n"
        f"- **Decision:** APPROVED — fixture\n", encoding="utf-8")


def _repo(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    return tmp_path


def _audit(root, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    res = audit_mod.audit({
        "tool_name": "Bash",
        "tool_input": {"command": "python app.py"},
        "tool_response": {"stdout": "", "stderr": FAILURE_OUTPUT},
    })
    return res.get("methodology_warnings") or []


def test_current_fix_is_recalled(tmp_path, monkeypatch):
    fr.reset_cache()
    root = _repo(tmp_path)
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use", "Kill the process on :3000",
                 type_="fix")
    warnings = _audit(root, monkeypatch)
    assert warnings[0].startswith("This failure was solved before:")


def test_stale_fix_is_not_recalled(tmp_path, monkeypatch):
    fr.reset_cache()
    root = _repo(tmp_path)
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use", "old scoped fix", type_="fix")
    bb.link(str(root), "fix.port_in_use", "E-900", relation="informs")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "engine moves on")
    fr.reset_cache()
    warnings = _audit(root, monkeypatch)
    assert not any(w.startswith("This failure was solved before:") for w in warnings)
    assert warnings and "already bound" in warnings[0]


def test_unknown_fix_is_not_recalled(tmp_path, monkeypatch):
    fr.reset_cache()
    root = _repo(tmp_path)
    _commit(root, "baseline")
    bb.write_key(str(root), "fix.port_in_use", "unscoped old fix", type_="fix")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    _commit(root, "engine moves on")
    fr.reset_cache()
    warnings = _audit(root, monkeypatch)
    assert not any(w.startswith("This failure was solved before:") for w in warnings)
    assert warnings and "already bound" in warnings[0]
