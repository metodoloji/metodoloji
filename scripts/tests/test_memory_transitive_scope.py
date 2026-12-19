"""E-346: linked-memory scope travels through live memory nodes.

The bench `scripts/bench/bench_memory_transitive_scope.py` is the measured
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

from modules import blackboard as bb  # noqa: E402
from modules import freshness as fr  # noqa: E402


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=30,
                   stdin=subprocess.DEVNULL, check=False)


def _commit(root, message):
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@e.invalid", "-c", "user.name=t",
         "commit", "-q", "-m", message)


def _record(root, key, scope):
    path = root / "docs" / "experiments" / f"{key}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {key} — fixture\n"
        f"- **Status:** completed\n"
        f"- **Code Scope:** {scope}\n"
        f"- **Decision:** APPROVED — fixture\n", encoding="utf-8")


def _verdict(root, key):
    fr.reset_cache()
    ctx = bb.compact_context(str(root))
    for rows in ctx["memory"].values():
        for item in rows:
            if item.get("key") == key:
                return item.get("verdict")
    return None


def test_transitive_memory_key_inherits_scope(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _record(tmp_path, "E-900", "src/**")
    _commit(tmp_path, "baseline")
    bb.write_key(str(tmp_path), "decision.scoped", "uses src", type_="decision")
    bb.write_key(str(tmp_path), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(tmp_path), "decision.scoped", "E-900", relation="informs")
    bb.link(str(tmp_path), "fix.port_in_use", "decision.scoped",
            relation="informs")
    (tmp_path / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    assert _verdict(tmp_path, "fix.port_in_use") == fr.CURRENT


def test_retired_intermediary_does_not_supply_scope(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("# a\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _record(tmp_path, "E-900", "src/**")
    _commit(tmp_path, "baseline")
    bb.write_key(str(tmp_path), "decision.old", "old", type_="decision")
    bb.write_key(str(tmp_path), "fix.port_in_use", "kill port", type_="fix")
    bb.link(str(tmp_path), "decision.old", "E-900", relation="informs")
    bb.link(str(tmp_path), "fix.port_in_use", "decision.old",
            relation="informs")
    bb.retire(str(tmp_path), "decision.old", reason="superseded")
    (tmp_path / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    assert _verdict(tmp_path, "fix.port_in_use") == fr.STALE
