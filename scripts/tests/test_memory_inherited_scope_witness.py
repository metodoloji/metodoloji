"""E-328: a linked memory key's stored witness is compared under its effective scope.

The bench `scripts/bench/bench_memory_inherited_scope_witness.py` is the measured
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


def _verdict(root, key):
    fr.reset_cache()
    ctx = bb.compact_context(str(root))
    for rows in ctx["memory"].values():
        for item in rows:
            if item.get("key") == key:
                return item.get("verdict")
    return None


def test_unrelated_dirty_file_does_not_stale_linked_memory_key(tmp_path):
    fr.reset_cache()
    root = _repo(tmp_path)
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")
    assert _verdict(root, "decision.scoped") == fr.CURRENT


def test_in_scope_dirty_file_still_stales_linked_memory_key(tmp_path):
    fr.reset_cache()
    root = _repo(tmp_path)
    _record(root, "E-900", "src/**")
    _commit(root, "baseline")
    (root / "other.py").write_text("# unrelated edit\n", encoding="utf-8")
    bb.write_key(str(root), "decision.scoped", "uses src", type_="decision")
    bb.link(str(root), "decision.scoped", "E-900", relation="informs")
    (root / "src" / "a.py").write_text("# a v2\n", encoding="utf-8")
    assert _verdict(root, "decision.scoped") == fr.STALE
