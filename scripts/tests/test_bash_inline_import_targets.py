"""E-325: inline import paths never become Bash write targets."""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.bash_targets as bt  # noqa: E402


def test_python_heredoc_sys_path_import_is_not_a_target():
    cmd = (
        "python3 - <<'PY'\n"
        "import sys\n"
        "sys.path.insert(0, 'src/app')\n"
        "from package import module\n"
        "print(module)\n"
        "PY\n"
    )
    assert bt.extract_bash_targets_ex(cmd) == ([], False)


def test_python_heredoc_importlib_path_is_not_a_target():
    cmd = (
        "python3 - <<'PY'\n"
        "import importlib.util\n"
        "spec = importlib.util.spec_from_file_location('mod', 'scripts/foo.py')\n"
        "print(spec)\n"
        "PY\n"
    )
    assert bt.extract_bash_targets_ex(cmd) == ([], False)


def test_node_heredoc_import_and_require_paths_are_not_targets():
    for stmt in (
        "import { thing } from './src/foo.ts'\nconsole.log(thing)\n",
        "const thing = require('./src/foo.ts')\nconsole.log(thing)\n",
    ):
        cmd = f"node - <<'JS'\n{stmt}JS\n"
        assert bt.extract_bash_targets_ex(cmd) == ([], False)


def test_mixed_heredoc_keeps_the_real_write_target():
    py = (
        "python3 - <<'PY'\n"
        "import sys\n"
        "sys.path.insert(0, 'src/app')\n"
        "open('src/out.py', 'w').write('x')\n"
        "PY\n"
    )
    assert bt.extract_bash_targets(py) == ["src/out.py"]

    js = (
        "node - <<'JS'\n"
        "import { thing } from './src/foo.ts'\n"
        "import fs from 'node:fs'\n"
        "fs.writeFileSync('./src/out.ts', 'x')\n"
        "JS\n"
    )
    assert bt.extract_bash_targets(js) == ["./src/out.ts"]


def test_inline_c_sys_path_import_is_not_a_target():
    cmd = (
        'python3 -c "import sys; sys.path.insert(0, \'src/app\'); '
        'from package import module; print(module)"'
    )
    assert bt.extract_bash_targets_ex(cmd) == ([], False)


def test_real_writes_and_reads_keep_their_existing_answer():
    assert bt.extract_bash_targets(
        "python3 - <<'PY'\nopen('src/x.py', 'w').write('x')\nPY\n"
    ) == ["src/x.py"]
    assert bt.extract_bash_targets(
        "python3 - <<'PY'\nprint(open('src/client.ts').read())\nPY\n"
    ) == []
    assert bt.extract_bash_targets(
        'python3 -c "import shutil; shutil.copy(\'a\', \'src/a.ts\')"'
    ) == ["src/a.ts"]
