"""E-332: orient's text memory line shows non-current freshness labels.

The bench `scripts/bench/bench_orient_memory_freshness_label.py` is the measured
contract; these tests pin the same rule on the shipped formatter.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"
SCRIPTS = PLUGIN / "hooks" / "scripts"

for path in (ENGINE, SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import orient  # noqa: E402


def test_current_memory_row_has_no_label():
    memory = {"decision": [
        {"key": "decision.x", "preview": "use x", "verdict": "CURRENT",
         "label": "CURRENT (1.0h)"},
    ]}
    line = orient._memory_line(memory)
    assert line == "decision decision.x: use x"


def test_stale_and_unknown_rows_show_labels():
    memory = {
        "decision": [
            {"key": "decision.x", "preview": "use x", "verdict": "STALE",
             "label": "STALE (0.0h)"},
        ],
        "fix": [
            {"key": "fix.port_in_use", "preview": "kill port", "verdict": "UNKNOWN",
             "label": "UNKNOWN (0.0h)"},
        ],
    }
    line = orient._memory_line(memory)
    assert "decision decision.x: use x [STALE (0.0h)]" in line
    assert "fix fix.port_in_use: kill port [UNKNOWN (0.0h)]" in line


def test_memory_rows_are_bounded():
    memory = {}
    for typ in ("direction", "decision", "procedure", "fix", "idea"):
        memory[typ] = [
            {"key": f"{typ}.{i}", "preview": f"{typ} item {i}",
             "verdict": "CURRENT", "label": "CURRENT"}
            for i in range(3)
        ]
    line = orient._memory_line(memory)
    assert len(line.split(" | ")) == 8
    assert orient._memory_line({}) == ""
