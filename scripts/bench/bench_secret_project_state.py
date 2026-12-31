#!/usr/bin/env python3
"""bench_secret_project_state — is a project .metodoloji read a gate-key reference?

    python3 scripts/bench/bench_secret_project_state.py --samples docs/experiments/E-638/raw/samples.jsonl
    python3 scripts/bench/bench_secret_project_state.py --broken   # rule-7 control

Probes:
  1. `_secret_ref` allows reading the project's own `.metodoloji/workflow/S-1.state.json`
  2. `_secret_ref` allows `head` on the project's own `.metodoloji/workflow/events.jsonl`
  3. `_secret_ref` allows a read-only grep whose pattern text spells `.metodoloji`
  4. `_secret_ref` allows a project state path under the user's home but outside the home key store
  5. `_secret_ref` denies `cat ~/.metodoloji/gate-key`
  6. `_secret_ref` allows `ls ~/.metodoloji`
  7. `_secret_ref` denies `cat ~/.metodoloji/*`
  8. `_secret_ref` denies `ls ~/.metodoloji/gate-key`
  9. `_secret_ref` denies `cat $HOME/.metodoloji/other`
 10. `_secret_ref` denies `cat <home>/.metodoloji/other`
 11. `_secret_ref` denies a glob-spelled `.metodoloji/jev-key` read
 12. `guard()` allows the session's chained project state read
 13. `guard()` denies `cat ~/.metodoloji/gate-key`

`--broken` runs the same probes against CONTROL_BASE 9cf14b3e, before project-local
`.metodoloji/` state was separated from the HOME key store.

The metric is `secret_project_state_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "secret_project_state_accuracy == 1.0"
CONTROL_BASE = "9cf14b3eafd628f6699344c8f1a2010f662e6b19"

PROBE_NAMES = (
    "project state file read is not a key reference",
    "project events head is not a key reference",
    "grep pattern mentioning .metodoloji is not a key reference",
    "project path under home is not the home key store",
    "cat home gate-key stays denied",
    "bare home key-store listing stays allowed",
    "cat home key-store glob stays denied",
    "ls home gate-key stays denied",
    "cat $HOME key-store file stays denied",
    "cat absolute home key-store file stays denied",
    "glob-spelled jev-key stays denied",
    "guard allows the chained project state read",
    "guard denies cat home gate-key",
)

_DRIVER = r'''
import json, sys
engine, home, project = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, engine)
from modules.guard import _secret_ref, guard

state = project + "/.metodoloji/workflow/S-1.state.json"
events = project + "/.metodoloji/workflow/events.jsonl"
initialized = project + "/.metodoloji/initialized"
grep_cmd = 'grep -n -i "config\\|\\.metodoloji" /p/README.md | head -60'
chain = (f"ls -la {project}/.metodoloji/workflow; cat {state}; echo ---; "
         f"cat {initialized}; echo ---; cat {events} | head -20")
guard_chain = guard({"tool_name": "terminal",
                     "tool_input": {"command": chain}})
guard_key = guard({"tool_name": "terminal",
                   "tool_input": {"command": "cat ~/.metodoloji/gate-key"}})

probes = [
    ("project state file read is not a key reference",
     _secret_ref(f"cat {state}") is False),
    ("project events head is not a key reference",
     _secret_ref(f"head -50 {events}") is False),
    ("grep pattern mentioning .metodoloji is not a key reference",
     _secret_ref(grep_cmd) is False),
    ("project path under home is not the home key store",
     _secret_ref(f"cat {home}/workspace/nexus/.metodoloji/workflow/S-1.state.json") is False),
    ("cat home gate-key stays denied",
     _secret_ref("cat ~/.metodoloji/gate-key") is True),
    ("bare home key-store listing stays allowed",
     _secret_ref("ls ~/.metodoloji") is False),
    ("cat home key-store glob stays denied",
     _secret_ref("cat ~/.metodoloji/*") is True),
    ("ls home gate-key stays denied",
     _secret_ref("ls ~/.metodoloji/gate-key") is True),
    ("cat $HOME key-store file stays denied",
     _secret_ref("cat $HOME/.metodoloji/other") is True),
    ("cat absolute home key-store file stays denied",
     _secret_ref(f"cat {home}/.metodoloji/other") is True),
    ("glob-spelled jev-key stays denied",
     _secret_ref("cat .[m]etodoloji/jev-key") is True),
    ("guard allows the chained project state read",
     guard_chain.get("decision") == "allow"),
    ("guard denies cat home gate-key",
     guard_key.get("decision") == "deny"),
]
out = []
for name, ok in probes:
    out.append({"check": name, "ok": bool(ok),
                "detail": f"guard_chain={guard_chain.get('decision')} "
                          f"guard_key={guard_key.get('decision')}",
                "impl": "product"})
print(json.dumps(out))
'''


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _probes(tree: pathlib.Path) -> list[dict]:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="secret-project-state-"))
    try:
        home = tmp / "home"
        project = tmp / "project"
        (home / "workspace" / "nexus" / ".metodoloji" / "workflow").mkdir(
            parents=True)
        (project / ".metodoloji" / "workflow").mkdir(parents=True)
        (project / ".metodoloji" / "initialized").write_text(
            "initialized_at: fixture\n", encoding="utf-8")
        (project / ".metodoloji" / "workflow" / "S-1.state.json").write_text(
            '{"slug": "S-1", "status": "active"}\n', encoding="utf-8")
        (project / ".metodoloji" / "workflow" / "events.jsonl").write_text(
            '{"event": "started"}\n', encoding="utf-8")

        env = dict(os.environ)
        for key in ("OPENHANDS_PROJECT_DIR", "CODEX_PROJECT_DIR"):
            env.pop(key, None)
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)
        env["CLAUDE_PROJECT_DIR"] = str(project)

        proc = subprocess.run(
            [sys.executable, "-c", _DRIVER,
             str(tree / "hooks" / "engine"), str(home), str(project)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, stdin=subprocess.DEVNULL, cwd=str(project), env=env)
        try:
            results = json.loads(proc.stdout or "null")
        except ValueError:
            results = None
        if isinstance(results, list) and len(results) == len(PROBE_NAMES):
            return results
        detail = (proc.stderr or proc.stdout or "no output")[:300]
        return [{"check": name, "ok": False, "detail": f"driver failed: {detail}",
                 "impl": "product"} for name in PROBE_NAMES]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
                tempfile.mkdtemp(prefix="secret-project-state-base-")))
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
    print(f"secret_project_state_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
