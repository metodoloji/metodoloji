"""E-440: the deferred-work migrate remedy is runnable, rooted and lossless on mixed ledgers.

The bench `scripts/bench/bench_deferred_work_remedy_root_anchoring.py` is the
measured contract; these tests pin the same rule on the live surfaces.
"""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
ANCHOR = str(PLUGIN / "skills" / "code-review" / "scripts" / "deferred-work.py")
LEDGER_REL = "docs/development/native/deferred-work.md"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import quality_gate  # noqa: E402

LEGACY = """# Deferred Work

## Deferred from: code review

- legacy item worth migrating
"""

MIXED = """# Deferred Work

### DW-1: early canonical
origin: quick-dev, 2026-11-02
location: src/early.py:1
severity: high
reason: already canonical
status: open

## Deferred from: code review

- legacy item worth migrating

### DW-5: late canonical
origin: quick-dev, 2026-11-03
location: src/late.py:1
severity: low
reason: keep me intact
status: open
"""


def _ledger(root: pathlib.Path, text: str) -> pathlib.Path:
    path = root / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_legacy_warning_command_is_anchored_rooted_and_migrates_from_elsewhere(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    ledger = _ledger(root, LEGACY)
    warning = quality_gate.deferred_work_warning(str(root))
    assert "{metodoloji-root}" not in warning
    assert ANCHOR in warning
    assert f"--project-root {root}" in warning
    match = re.search(r"migrate them: (.+)$", warning, re.M)
    assert match, warning
    command = match.group(1).strip()
    assert ANCHOR in command and f"--project-root {root}" in command
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd),
                          env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = ledger.read_text(encoding="utf-8")
    assert "### DW-1: legacy item worth migrating" in text
    assert "## Deferred from:" not in text
    assert not list(cwd.iterdir())
    after = quality_gate.deferred_work_warning(str(root))
    assert "migrate them:" not in after and "close them in a later story" in after


def test_mixed_ledger_migration_preserves_canonical_entries_on_both_sides(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    ledger = _ledger(root, MIXED)
    command = [sys.executable, ANCHOR, "--migrate", "--write",
               "--project-root", str(root)]
    first = subprocess.run(command, capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL,
                           env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert first.returncode == 0, first.stdout + first.stderr
    text = ledger.read_text(encoding="utf-8")
    assert "### DW-1: early canonical" in text
    assert "### DW-5: late canonical" in text
    assert "### DW-6: legacy item worth migrating" in text
    assert "reason: already canonical" in text
    assert "reason: keep me intact" in text
    assert "## Deferred from:" not in text
    second = subprocess.run(command, capture_output=True, text=True, timeout=60,
                            stdin=subprocess.DEVNULL,
                            env={**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"})
    assert second.returncode == 0, second.stdout + second.stderr
    assert ledger.read_text(encoding="utf-8") == text


def test_canonical_open_warning_has_no_command_and_absent_is_silent(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _ledger(root, "# Deferred Work\n\n### DW-1: open\nseverity: low\n"
                   "reason: later\nstatus: open\n")
    warning = quality_gate.deferred_work_warning(str(root))
    assert "migrate them:" not in warning and "python3" not in warning
    assert "close them in a later story" in warning
    absent = tmp_path / "absent"
    absent.mkdir()
    assert quality_gate.deferred_work_warning(str(absent)) == ""
