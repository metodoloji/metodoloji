#!/usr/bin/env python3
"""bench_bash_inline_var_write_targets — are inline variable paths resolved safely?

    python3 scripts/bench/bench_bash_inline_var_write_targets.py --samples docs/experiments/E-515/raw/samples.jsonl
    python3 scripts/bench/bench_bash_inline_var_write_targets.py --broken   # rule-7 control

Probes:
  1. an inline literal variable doc write resolves its destination
  2. an inline Path variable write beside string .replace calls resolves only the destination
  3. a read-only inline string .replace is not an opaque write
  4. a dynamic base/slug join stays unresolved and reports no basename
  5. a static base / literal join resolves the full destination
  6. a mixed static and dynamic write program fails closed
  7. a direct Path('...').write_text write resolves its destination
  8. a write_text content literal is not a write destination
  9. a write_text join content is not a write destination
 10. preserved invariant: open(..., 'w') is still a write target

`--broken` runs the same probes against HEAD/9ca236c9, where inline variable
destinations were not resolved, dynamic joins collapsed to their last literal
and write_text content literals were read as destinations.

The metric is `bash_inline_var_write_target_rate`.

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
THRESHOLD = "bash_inline_var_write_target_rate == 1.0"
CONTROL_BASE = "9ca236c9"

PROBE_NAMES = (
    "an inline literal variable doc write resolves its destination",
    "an inline Path variable write beside string .replace calls resolves only the destination",
    "a read-only inline string .replace is not an opaque write",
    "a dynamic base/slug join stays unresolved and reports no basename",
    "a static base / literal join resolves the full destination",
    "a mixed static and dynamic write program fails closed",
    "a direct Path('...').write_text write resolves its destination",
    "a write_text content literal is not a write destination",
    "a write_text join content is not a write destination",
    "preserved invariant: open(..., 'w') is still a write target",
)

DOC_VAR_CMD = """python3 - <<'PY'
p = 'docs/design/EXPERIENCE.md'
s = open(p, encoding='utf-8').read()
open(p, 'w', encoding='utf-8').write(s)
PY
"""

REPLACE_VAR_CMD = """python3 - <<'PY'
import pathlib
p = pathlib.Path('src/agent_layer/api/main.py')
s = p.read_text(encoding='utf-8')
s = s.replace(
    '"subject_version": 1,',
    '"subject_version": 2,',
)
p.write_text(s, encoding='utf-8')
PY
"""

READONLY_REPLACE_CMD = (
    'curl -s https://example.test | python3 -c '
    '"import sys; t=sys.stdin.read(); print(t.replace(\'a\',\'b\'))"'
)

DYNAMIC_JOIN_CMD = """python3 - <<'PY'
import pathlib
base = pathlib.Path('docs/research/external')
for slug in ['apollo-io']:
    p = base/slug/'context.md'
    p.write_text('x', encoding='utf-8')
PY
"""

STATIC_JOIN_CMD = """python3 - <<'PY'
import pathlib
events = pathlib.Path('src/agent_layer/contracts/events')
catalog_path = events / 'catalog.yaml'
catalog_path.write_text('x', encoding='utf-8')
PY
"""

MIXED_CMD = """python3 - <<'PY'
import pathlib
events = pathlib.Path('src/agent_layer/contracts/events')
catalog_path = events / 'catalog.yaml'
for name in ['order.created']:
    schema_name = f'{name}.schema.json'
    path = events / schema_name
    path.write_text('{}', encoding='utf-8')
catalog_path.write_text('x', encoding='utf-8')
PY
"""

DIRECT_LITERAL_CMD = """python3 - <<'PY'
from pathlib import Path
Path('docs/a.md').write_text('hi')
PY
"""

CONTENT_LITERAL_CMD = "python3 -c \"Path('src/gen.py').write_text('code')\""

CONTENT_JOIN_CMD = """python3 - <<'PY'
from pathlib import Path
p = Path('src/a.py')
p.write_text('\\n'.join(['x']))
PY
"""

OPEN_WRITE_CMD = "python3 -c \"open('src/config.ts','w').write('x')\""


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

        targets, dropped = bt.extract_bash_targets_ex(DOC_VAR_CMD)
        add(PROBE_NAMES[0],
            targets == ["docs/design/EXPERIENCE.md"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(REPLACE_VAR_CMD)
        add(PROBE_NAMES[1],
            targets == ["src/agent_layer/api/main.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(READONLY_REPLACE_CMD)
        add(PROBE_NAMES[2], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(DYNAMIC_JOIN_CMD)
        add(PROBE_NAMES[3], targets == [] and dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(STATIC_JOIN_CMD)
        add(PROBE_NAMES[4],
            "src/agent_layer/contracts/events/catalog.yaml" in targets
            and "catalog.yaml" not in targets and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(MIXED_CMD)
        add(PROBE_NAMES[5],
            "src/agent_layer/contracts/events/catalog.yaml" in targets
            and dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(DIRECT_LITERAL_CMD)
        add(PROBE_NAMES[6],
            targets == ["docs/a.md"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(CONTENT_LITERAL_CMD)
        add(PROBE_NAMES[7],
            targets == ["src/gen.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(CONTENT_JOIN_CMD)
        add(PROBE_NAMES[8],
            targets == ["src/a.py"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, dropped = bt.extract_bash_targets_ex(OPEN_WRITE_CMD)
        add(PROBE_NAMES[9],
            "src/config.ts" in targets and not dropped,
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
                tempfile.mkdtemp(prefix="bash-inline-var-base-")))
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
    print(f"bash_inline_var_write_target_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
