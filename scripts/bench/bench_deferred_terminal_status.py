#!/usr/bin/env python3
"""A closed entry is terminal whichever word closed it — reader and writer agree.

    python3 scripts/bench/bench_deferred_terminal_status.py --samples docs/experiments/E-275/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_terminal_status.py --broken   # rule-7 control

The deferred-work format says an entry is `status: open` until it is closed and
then carries `status: done <date>`; the same document calls the outcome "why the
entry was closed". A hand edit therefore wrote `status: closed`, and a live
ledger carried ten of them (cloud-mail 2026-12-10, 36 entries). The parser only
knew `done`, so it counted every one as MALFORMED — a healthy ledger reporting
ten defects and a `done` count ten short — while the writer, which also only
knew `done`, rewrote a `status: closed` block as `done <today>` and left it with
TWO `resolution:` lines, the newer outcome shadowed by the older one.

Both halves now ask `state.deferred_status_kind`, the ledger's one status
vocabulary. The probes hold the block fixed and move only the status token, the
way E-274 held everything but the lifecycle status.

`--broken` runs the same probes against HEAD's parser and CLI.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "deferred_terminal_status_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)
LEDGER_REL = "docs/development/native/deferred-work.md"

_ENTRY = """# Deferred Work

### DW-1: bir bulgu
origin: code review, 2026-11-03
location: src/a.py:10
severity: low
reason: ertelendi
status: {status}
resolution: 2026-11-04 — kabul edilmedi, gerekçe aşağıda
"""

#: The reader probe runs in a child process so the TREE under test supplies the
#: module, never the one this bench imported.
_READ = (
    "import json,sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import state\n"
    "info = state.deferred_work_inventory(sys.argv[2])\n"
    "print(json.dumps({k: info[k] for k in "
    "('total','open','done','malformed','open_total')}))\n"
)


def _write(root: pathlib.Path, status: str) -> pathlib.Path:
    path = root / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_ENTRY.format(status=status), encoding="utf-8")
    return path


def _inventory(root: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _READ, str(TREE / "hooks" / "engine"), str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"inventory failed: {proc.stderr.strip()[-200:]}")
    return json.loads(proc.stdout)


def _close(root: pathlib.Path, resolution: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TREE / "skills" / "code-review" / "scripts"
                             / "deferred-work.py"),
         "--close", "--id", "DW-1", "--resolution", resolution,
         "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)


def _probe_closed_is_terminal(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "closed")
    info = _inventory(root)
    ok = (info["done"] == 1 and info["malformed"] == 0 and info["open"] == 0
          and info["open_total"] == 0)
    return ok, f"{info}"


def _probe_closed_with_reason_is_terminal(root: pathlib.Path) -> tuple[bool, str]:
    """The live shape carries a date and a parenthetical, not a bare word."""
    _write(root, "closed 2026-12-08 (düzeltme yapılmadı — gerekçe aşağıda)")
    info = _inventory(root)
    ok = info["done"] == 1 and info["malformed"] == 0
    return ok, f"{info}"


def _probe_done_still_terminal(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "done 2026-12-08")
    info = _inventory(root)
    ok = info["done"] == 1 and info["malformed"] == 0
    return ok, f"{info}"


def _probe_open_still_open(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "open")
    info = _inventory(root)
    ok = info["open"] == 1 and info["done"] == 0 and info["malformed"] == 0
    return ok, f"{info}"


def _probe_unknown_token_is_still_malformed(root: pathlib.Path) -> tuple[bool, str]:
    """Control: the vocabulary must not swallow a token nobody defined."""
    _write(root, "maybe")
    info = _inventory(root)
    ok = info["malformed"] == 1 and info["done"] == 0 and info["open"] == 0
    return ok, f"{info}"


def _probe_missing_status_is_still_malformed(root: pathlib.Path) -> tuple[bool, str]:
    path = root / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Deferred Work\n\n### DW-1: no status\norigin: x\n",
                    encoding="utf-8")
    info = _inventory(root)
    ok = info["malformed"] == 1
    return ok, f"{info}"


def _probe_close_refuses_a_closed_entry(root: pathlib.Path) -> tuple[bool, str]:
    """Re-closing must refuse AND leave the block byte-identical.

    The old writer rewrote `status: closed` to `done <today>` and appended a
    second `resolution:` line, so the hand-written outcome was shadowed.
    """
    path = _write(root, "closed 2026-11-04")
    before = path.read_bytes()
    proc = _close(root, "yeni bir kapanış")
    after = path.read_bytes()
    ok = (proc.returncode == 1 and before == after
          and "already closed" in (proc.stdout + proc.stderr))
    return ok, (f"rc={proc.returncode} unchanged={before == after} "
                f"out={(proc.stdout or proc.stderr).strip()[:90]}")


def _probe_close_same_resolution_is_idempotent(root: pathlib.Path) -> tuple[bool, str]:
    path = _write(root, "closed 2026-11-04")
    before = path.read_bytes()
    proc = _close(root, "2026-11-04 — kabul edilmedi, gerekçe aşağıda")
    after = path.read_bytes()
    ok = (proc.returncode == 0 and before == after
          and after.count(b"resolution:") == 1)
    return ok, (f"rc={proc.returncode} unchanged={before == after} "
                f"resolution_lines={after.count(b'resolution:')}")


def _probe_shipped_ledger_has_no_false_malformed(root: pathlib.Path) -> tuple[bool, str]:
    """Census over this repo's own ledger: every entry is accounted for.

    `total == open + done + malformed` is the invariant that makes the counts
    readable; a terminal entry hiding in `malformed` breaks it invisibly because
    the totals still add up.
    """
    info = _inventory(ROOT)
    ok = (info["total"] == info["open"] + info["done"] + info["malformed"]
          and info["malformed"] == 0)
    return ok, f"{info}"


PROBES = [
    ("`status: closed` is terminal, not malformed",
     _probe_closed_is_terminal),
    ("`status: closed <date> (reason)` is terminal",
     _probe_closed_with_reason_is_terminal),
    ("`status: done <date>` is unchanged",
     _probe_done_still_terminal),
    ("`status: open` still counts as open",
     _probe_open_still_open),
    ("an undefined token is still malformed",
     _probe_unknown_token_is_still_malformed),
    ("a status-less entry is still malformed",
     _probe_missing_status_is_still_malformed),
    ("`--close` refuses a closed entry and leaves it untouched",
     _probe_close_refuses_a_closed_entry),
    ("`--close` with the same resolution is a no-op",
     _probe_close_same_resolution_is_idempotent),
    ("the shipped ledger has no false malformed entry",
     _probe_shipped_ledger_has_no_false_malformed),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="dw-terminal-") as td:
            root = pathlib.Path(td)
            try:
                ok, detail = probe(root)
            except Exception as exc:  # a crash is a failed probe, not an abort
                ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="dw-terminal-head-") as td:
        archive = subprocess.run(
            ["git", "archive", "HEAD", "hooks", "skills/code-review"],
            cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("deferred_terminal_status_rate="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()
    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}, ensure_ascii=False) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"deferred_terminal_status_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
