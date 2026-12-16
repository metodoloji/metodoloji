#!/usr/bin/env python3
"""bench_bash_heredoc_targets — do heredoc bodies stay out of the target scan?

    python3 scripts/bench/bench_bash_heredoc_targets.py --samples docs/experiments/E-310/raw/samples.jsonl
    python3 scripts/bench/bench_bash_heredoc_targets.py --broken   # rule-7 control

Probes:
  1. a JavaScript probe heredoc with `o => o.Key` yields only its redirect file
  2. a shell-looking write inside a quoted heredoc body is not a target
  3. `<<-` with a tab-indented terminator drops the body and keeps outer targets
  4. a double-quoted delimiter drops the body and keeps its header target
  5. two heredocs on one line drop both bodies
  6. an interpreter heredoc still finds its open(..., 'w') write
  7. an interpreter heredoc that only prints is not a write
  8. real writes after a heredoc body are still extracted

`--broken` runs the same probes against HEAD/6f1ed3a, where the body is folded
into shell syntax: probes 1, 2, 3, 4, 5 and 8 fail there, while the interpreter
answer-shaped probes 6 and 7 pass on both arms.

The metric is `bash_heredoc_target_rate`.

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
THRESHOLD = "bash_heredoc_target_rate == 1.0"
CONTROL_BASE = "6f1ed3a"

PROBE_NAMES = (
    "a JavaScript probe heredoc with o => o.Key yields only its redirect file",
    "a shell-looking write inside a quoted heredoc body is not a target",
    "`<<-` with a tab-indented terminator drops the body and keeps outer targets",
    "a double-quoted delimiter drops the body and keeps its header target",
    "two heredocs on one line drop both bodies",
    "an interpreter heredoc still finds its open(..., 'w') write",
    "an interpreter heredoc that only prints is not a write",
    "real writes after a heredoc body are still extracted",
)

PROBE_CMD = """cat > /tmp/e186-probe.mjs <<'EOF'
import { S3Client, ListObjectsV2Command } from '@aws-sdk/client-s3';
const hit = items.find(o => o.Key === key);
if (o.Key > lastKey) console.log(o);
EOF
set -a; . /etc/tertemiz/live.env; node /tmp/e186-probe.mjs
"""

BODY_WRITE_CMD = """cat > /tmp/safe.txt <<'END'
cat > /etc/shadow
echo "rm -rf /tmp/not-real" > /tmp/also-not-real
END
"""

DASH_CMD = """cat > /tmp/a.sh <<-'END'
\tcat > /etc/passwd
\tconst f = x => x.Key;
END
echo ok > /tmp/ok
"""

DOUBLE_QUOTE_CMD = """cat > /tmp/q.mjs <<"END"
const f = o => o.Key;
rm -rf /tmp/inside
END
"""

TWO_HEREDOCS_CMD = """cat > /tmp/two.txt <<'A' <<'B'
const a = o => o.Key;
A
cat > /tmp/inside.sh
B
"""

INTERPRETER_WRITE_CMD = """python3 - <<'PY'
open('src/x.py','w').write('x')
PY
"""

INTERPRETER_PRINT_CMD = """python3 - <<'PY'
print("ok")
PY
"""

OUTER_WRITE_CMD = """cat > /tmp/a.sh <<'EOF'
const f = o => o.Key;
EOF
echo ok > /tmp/ok
"""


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

        targets, dropped = bt.extract_bash_targets_ex(PROBE_CMD)
        add(PROBE_NAMES[0], targets == ["/tmp/e186-probe.mjs"] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, _ = bt.extract_bash_targets_ex(BODY_WRITE_CMD)
        add(PROBE_NAMES[1], targets == ["/tmp/safe.txt"],
            f"targets={targets}")

        targets, _ = bt.extract_bash_targets_ex(DASH_CMD)
        add(PROBE_NAMES[2], targets == ["/tmp/a.sh", "/tmp/ok"],
            f"targets={targets}")

        targets, _ = bt.extract_bash_targets_ex(DOUBLE_QUOTE_CMD)
        add(PROBE_NAMES[3], targets == ["/tmp/q.mjs"],
            f"targets={targets}")

        targets, _ = bt.extract_bash_targets_ex(TWO_HEREDOCS_CMD)
        add(PROBE_NAMES[4], targets == ["/tmp/two.txt"],
            f"targets={targets}")

        targets, _ = bt.extract_bash_targets_ex(INTERPRETER_WRITE_CMD)
        add(PROBE_NAMES[5], targets == ["src/x.py"],
            f"targets={targets}")

        targets, dropped = bt.extract_bash_targets_ex(INTERPRETER_PRINT_CMD)
        add(PROBE_NAMES[6], targets == [] and not dropped,
            f"targets={targets} dropped={dropped}")

        targets, _ = bt.extract_bash_targets_ex(OUTER_WRITE_CMD)
        add(PROBE_NAMES[7], targets == ["/tmp/a.sh", "/tmp/ok"],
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
                tempfile.mkdtemp(prefix="bash-heredoc-base-")))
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
    print(f"bash_heredoc_target_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
