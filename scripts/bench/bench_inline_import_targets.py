#!/usr/bin/env python3
"""bench_inline_import_targets — are inline import paths kept out of write targets?

    python3 scripts/bench/bench_inline_import_targets.py --samples docs/experiments/E-325/raw/samples.jsonl
    python3 scripts/bench/bench_inline_import_targets.py --broken   # rule-7 control

Probes:
  1. a Python heredoc adding a src/ directory to sys.path yields no write target
  2. a Python heredoc importing a module by file path through importlib yields no target
  3. a Node heredoc static import path yields no write target
  4. a Node heredoc require path yields no write target
  5. a Python heredoc keeps its real open(..., 'w') target beside an import path
  6. a Node heredoc keeps its real write target beside an import path
  7. an inline python -c sys.path insert yields no write target
  8. preserved invariant: open(..., 'w') is still a write target
  9. preserved invariant: a read-only open(..., 'r') is still not a target
 10. preserved invariant: shutil.copy still names its destination

`--broken` runs the same probes against HEAD/c514058, where the broad
inline-eval scan reads import path literals as write destinations.

The metric is `bash_inline_import_target_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "bash_inline_import_target_rate == 1.0"
CONTROL_BASE = "c514058"

PROBE_NAMES = (
    "a Python heredoc adding a src/ directory to sys.path yields no write target",
    "a Python heredoc importing a module by file path through importlib yields no target",
    "a Node heredoc static import path yields no write target",
    "a Node heredoc require path yields no write target",
    "a Python heredoc keeps its real open(..., 'w') target beside an import path",
    "a Node heredoc keeps its real write target beside an import path",
    "an inline python -c sys.path insert yields no write target",
    "preserved invariant: open(..., 'w') is still a write target",
    "preserved invariant: a read-only open(..., 'r') is still not a target",
    "preserved invariant: shutil.copy still names its destination",
)

PY_SYSPATH_CMD = """python3 - <<'PY'
import sys
sys.path.insert(0, "src/app")
from package import module
print(module)
PY
"""

PY_LOADER_CMD = """python3 - <<'PY'
import importlib.util
spec = importlib.util.spec_from_file_location("mod", "scripts/foo.py")
print(spec)
PY
"""

JS_IMPORT_CMD = """node - <<'JS'
import { thing } from './src/foo.ts'
console.log(thing)
JS
"""

JS_REQUIRE_CMD = """node - <<'JS'
const thing = require('./src/foo.ts')
console.log(thing)
JS
"""

PY_MIXED_CMD = """python3 - <<'PY'
import sys
sys.path.insert(0, "src/app")
open('src/out.py', 'w').write('x')
PY
"""

JS_MIXED_CMD = """node - <<'JS'
import { thing } from './src/foo.ts'
import fs from 'node:fs'
fs.writeFileSync('./src/out.ts', 'x')
JS
"""

PY_C_SYSPATH_CMD = (
    'python3 -c "import sys; sys.path.insert(0, \'src/app\'); '
    'from package import module; print(module)"'
)

PY_WRITE_CMD = """python3 - <<'PY'
open('src/x.py', 'w').write('x')
PY
"""

PY_READ_CMD = """python3 - <<'PY'
print(open('src/client.ts').read())
PY
"""

COPY_CMD = 'python3 -c "import shutil; shutil.copy(\'a\', \'src/a.ts\')"'


def _load(tree: pathlib.Path):
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    engine = str(tree / "hooks" / "engine")
    if engine in sys.path:
        sys.path.remove(engine)
    sys.path.insert(0, engine)
    import modules.bash_targets as bt
    return bt


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    try:
        bt = _load(tree)

        def add(name: str, ok: bool, detail: str) -> None:
            results.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "product"})

        targets, dropped = bt.extract_bash_targets_ex(PY_SYSPATH_CMD)
        add(PROBE_NAMES[0], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(PY_LOADER_CMD)
        add(PROBE_NAMES[1], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(JS_IMPORT_CMD)
        add(PROBE_NAMES[2], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(JS_REQUIRE_CMD)
        add(PROBE_NAMES[3], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, _ = bt.extract_bash_targets_ex(PY_MIXED_CMD)
        add(PROBE_NAMES[4], targets == ["src/out.py"],
            f"targets={targets}")

        targets, _ = bt.extract_bash_targets_ex(JS_MIXED_CMD)
        add(PROBE_NAMES[5], targets == ["./src/out.ts"],
            f"targets={targets}")

        targets, dropped = bt.extract_bash_targets_ex(PY_C_SYSPATH_CMD)
        add(PROBE_NAMES[6], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, _ = bt.extract_bash_targets_ex(PY_WRITE_CMD)
        add(PROBE_NAMES[7], targets == ["src/x.py"],
            f"targets={targets}")

        targets, dropped = bt.extract_bash_targets_ex(PY_READ_CMD)
        add(PROBE_NAMES[8], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, _ = bt.extract_bash_targets_ex(COPY_CMD)
        add(PROBE_NAMES[9], targets == ["src/a.ts"],
            f"targets={targets}")
    except Exception as exc:
        while len(results) < len(PROBE_NAMES):
            results.append({"check": PROBE_NAMES[len(results)], "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "product"})
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    base_root = None
    try:
        if args.broken:
            base_root = _base_tree(pathlib.Path(
                tempfile.mkdtemp(prefix="bash-import-base-")))
            target = base_root
        else:
            target = ROOT
        results = _probes(target)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)

    if args.samples:
        path = pathlib.Path(args.samples)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"bash_inline_import_target_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
