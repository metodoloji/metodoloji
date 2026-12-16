"""E-310: heredoc bodies never become shell write targets."""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.bash_targets as bt  # noqa: E402


def test_arrow_inside_js_heredoc_is_not_a_target():
    cmd = (
        "cat > /tmp/e186-probe.mjs <<'EOF'\n"
        "const hit = items.find(o => o.Key === key);\n"
        "EOF\n"
        "set -a; . /etc/tertemiz/live.env; node /tmp/e186-probe.mjs\n"
    )
    targets, dropped = bt.extract_bash_targets_ex(cmd)
    assert targets == ["/tmp/e186-probe.mjs"]
    assert dropped is False


def test_shell_write_inside_heredoc_body_is_ignored():
    cmd = (
        "cat > /tmp/safe.txt <<'END'\n"
        "cat > /etc/shadow\n"
        "END\n"
    )
    targets, _ = bt.extract_bash_targets_ex(cmd)
    assert targets == ["/tmp/safe.txt"]


def test_dash_heredoc_keeps_outer_targets_only():
    cmd = (
        "cat > /tmp/a.sh <<-'END'\n"
        "\tcat > /etc/passwd\n"
        "\tconst f = x => x.Key;\n"
        "END\n"
        "echo ok > /tmp/ok\n"
    )
    targets, _ = bt.extract_bash_targets_ex(cmd)
    assert targets == ["/tmp/a.sh", "/tmp/ok"]


def test_interpreter_heredoc_write_is_still_detected():
    cmd = "python3 - <<'PY'\nopen('src/x.py','w').write('x')\nPY\n"
    targets, _ = bt.extract_bash_targets_ex(cmd)
    assert targets == ["src/x.py"]
