#!/usr/bin/env python3
"""bench_bash_inline_semicolon_assignments — do semicolon-separated assignments resolve?

    python3 scripts/bench/bench_bash_inline_semicolon_assignments.py --samples docs/experiments/E-517/raw/samples.jsonl
    python3 scripts/bench/bench_bash_inline_semicolon_assignments.py --broken   # rule-7 control

Probes:
  1. a semicolon-separated Path assignment plus read resolves the write target
  2. a semicolon-separated variable chain resolves the write target
  3. a semicolon inside a quoted string does not break statement splitting
  4. a dynamic semicolon-separated assignment stays unresolved
  5. a newline-separated literal assignment still resolves the write target
  6. preserved invariant: a literal open(..., 'w') is still a write target
  7. preserved invariant: a dynamic open write still fails closed

`--broken` runs the same probes against HEAD/9ca236c9, where a heredoc line
bound the path and read on one semicolon-separated line and inline variable
destinations were not resolved, so the write was denied as unresolved.

The metric is `bash_inline_semicolon_assignment_rate`.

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
THRESHOLD = "bash_inline_semicolon_assignment_rate == 1.0"
CONTROL_BASE = "9ca236c9"

PROBE_NAMES = (
    "a semicolon-separated Path assignment plus read resolves the write target",
    "a semicolon-separated variable chain resolves the write target",
    "a semicolon inside a quoted string does not break statement splitting",
    "a dynamic semicolon-separated assignment stays unresolved",
    "a newline-separated literal assignment still resolves the write target",
    "preserved invariant: a literal open(..., 'w') is still a write target",
    "preserved invariant: a dynamic open write still fails closed",
)

BRAND_CMD = """python3 - <<'PY'
from pathlib import Path
p=Path('src/agent_layer/application/brand_extraction.py'); s=p.read_text(encoding='utf-8')
s=s.replace('a','b')
p.write_text(s, encoding='utf-8')
PY
.venv/bin/python -m ruff check src/agent_layer
"""

CHAIN_CMD = """python3 - <<'PY'
from pathlib import Path
p=Path('src/a.py'); q=p; q.write_text('x')
PY
"""

QUOTED_SEMI_CMD = """python3 - <<'PY'
from pathlib import Path
p=Path('src/a.py'); s=p.read_text(); s=s.replace('a;b','c'); p.write_text(s)
PY
"""

DYNAMIC_SEMI_CMD = """python3 - <<'PY'
from pathlib import Path
p=Path('src')/name; p.write_text('x')
PY
"""

NEWLINE_CMD = """python3 - <<'PY'
from pathlib import Path
p = Path('src/a.py')
p.write_text('x', encoding='utf-8')
PY
"""

OPEN_LITERAL_CMD = "python3 -c \"open('src/config.ts','w').write('x')\""
OPEN_DYNAMIC_CMD = "python3 -c \"p='out'; open(p+'.py','w').write('x')\""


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

        targets, dropped = bt.extract_bash_targets_ex(BRAND_CMD)
        add(PROBE_NAMES[0],
            targets == ["src/agent_layer/application/brand_extraction.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(CHAIN_CMD)
        add(PROBE_NAMES[1],
            targets == ["src/a.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(QUOTED_SEMI_CMD)
        add(PROBE_NAMES[2],
            targets == ["src/a.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(DYNAMIC_SEMI_CMD)
        add(PROBE_NAMES[3], targets == [] and dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(NEWLINE_CMD)
        add(PROBE_NAMES[4],
            targets == ["src/a.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(OPEN_LITERAL_CMD)
        add(PROBE_NAMES[5],
            "src/config.ts" in targets and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(OPEN_DYNAMIC_CMD)
        add(PROBE_NAMES[6], targets == [] and dropped,
            f"targets={targets} dropped={dropped}")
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
                tempfile.mkdtemp(prefix="bash-inline-semi-base-")))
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
    print(f"bash_inline_semicolon_assignment_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
