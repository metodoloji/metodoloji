#!/usr/bin/env python3
"""The ledger's severity signal is scoped to open work and read by a surface.

    python3 scripts/bench/bench_deferred_severity_signal.py --samples docs/experiments/E-276/raw/samples.jsonl
    python3 scripts/bench/bench_deferred_severity_signal.py --broken   # rule-7 control

`severity_unspecified` was computed over EVERY entry and read by NO surface: a
live ledger reported 16 unspecified severities, all 16 of them terminal
(cloud-mail 2026-12-10, 36 entries), while `deferred-work.py --check` printed
"ledger is canonical and sound". A number about triage that (a) includes work
nobody can triage any more and (b) no reader ever shows is a measurement that
never ran.

The probes hold the entry block fixed and move only the field the claim is
about — the severity value, the lifecycle status, and the writer's vocabulary —
the way E-274 held everything but the status and E-275 held everything but the
terminal spelling.

`--broken` runs the same probes against HEAD's parser, CLI and audit.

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
THRESHOLD = "deferred_severity_signal_rate == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)
LEDGER_REL = "docs/development/native/deferred-work.md"

_OPEN_NO_SEVERITY = """# Deferred Work

### DW-1: bir bulgu
origin: code review, 2026-12-01
location: src/a.py:1
reason: ertelendi
status: open
"""

_OPEN_WITH_SEVERITY = """# Deferred Work

### DW-1: bir bulgu
origin: code review, 2026-12-01
location: src/a.py:1
severity: high
reason: ertelendi
status: open
"""

_TERMINAL_NO_SEVERITY = """# Deferred Work

### DW-1: kapanmış bulgu
origin: code review, 2026-11-01
location: src/a.py:1
reason: ertelendi
status: done 2026-11-02
"""

_HAND_CLOSED_NO_SEVERITY = """# Deferred Work

### DW-1: bilinçli kapatıldı
origin: code review, 2026-11-01
location: src/a.py:1
reason: ertelendi
status: closed 2026-11-04 (düzeltme yapılmadı)
"""

_READ = (
    "import json,sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from modules import state\n"
    "info = state.deferred_work_inventory(sys.argv[2])\n"
    "print(json.dumps(info))\n"
)


def _write(root: pathlib.Path, text: str) -> pathlib.Path:
    path = root / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _inventory(root: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _READ, str(TREE / "hooks" / "engine"), str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"inventory failed: {proc.stderr.strip()[-200:]}")
    return json.loads(proc.stdout)


def _cli(*argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TREE / "skills" / "code-review" / "scripts"
                             / "deferred-work.py"), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)


def _severity_words() -> tuple[str, ...]:
    """The owner's vocabulary, asked of the module the writer reads."""
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys;sys.path.insert(0, sys.argv[1]);from modules import state;"
         "print('\\n'.join(sorted(state.DW_SEVERITIES)))",
         str(TREE / "hooks" / "engine")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"vocabulary unreadable: {proc.stderr.strip()[-160:]}")
    return tuple(w for w in proc.stdout.split() if w)


def _probe_check_names_an_open_entry(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, _OPEN_NO_SEVERITY)
    proc = _cli("--check", "--project-root", str(root))
    out = proc.stdout + proc.stderr
    ok = (proc.returncode == 0 and "DW-1" in out
          and "no severity" in out and "canonical and sound" not in out)
    return ok, f"rc={proc.returncode} out={out.strip().splitlines()[-1][:110]}"


def _probe_unknown_severity_is_named(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, _OPEN_NO_SEVERITY.replace("reason: ertelendi",
                                           "severity: urgent\nreason: ertelendi"))
    proc = _cli("--check", "--project-root", str(root))
    out = proc.stdout + proc.stderr
    ok = "DW-1" in out and "no severity" in out
    return ok, f"rc={proc.returncode} mentions={('DW-1' in out)}"


def _probe_terminal_entries_stay_silent(root: pathlib.Path) -> tuple[bool, str]:
    """A finished entry's severity cannot order triage; it is history."""
    _write(root, _TERMINAL_NO_SEVERITY)
    info = _inventory(root)
    proc = _cli("--check", "--project-root", str(root))
    ok = (info["severity_unspecified"] == 0
          and info["severity_unspecified_seqs"] == []
          and "no severity" not in (proc.stdout + proc.stderr))
    return ok, (f"unspecified={info['severity_unspecified']} "
                f"seqs={info['severity_unspecified_seqs']}")


def _probe_hand_closed_entries_stay_silent(root: pathlib.Path) -> tuple[bool, str]:
    """The `closed` spelling E-275 admitted must meet the same scope rule."""
    _write(root, _HAND_CLOSED_NO_SEVERITY)
    info = _inventory(root)
    ok = (info["done"] == 1 and info["open"] == 0
          and info["severity_unspecified"] == 0)
    return ok, f"done={info['done']} unspecified={info['severity_unspecified']}"


def _probe_writer_and_reader_share_the_vocabulary(root: pathlib.Path) -> tuple[bool, str]:
    """Every word the writer accepts is a word the reader counts."""
    bad: list[str] = []
    for word in _severity_words():
        _write(root, "# Deferred Work\n")
        proc = _cli("--add", "--title", f"t-{word}", "--origin", "review, 2026-12-10",
                    "--severity", word, "--project-root", str(root))
        if proc.returncode != 0:
            bad.append(f"{word}: writer refused (rc={proc.returncode})")
            continue
        info = _inventory(root)
        if info["severity_unspecified"] != 0:
            bad.append(f"{word}: reader counts it as unspecified")
    return not bad, f"words={len(_severity_words())} bad={bad or 'none'}"


def _probe_writer_refuses_a_word_outside_the_vocabulary(root: pathlib.Path) -> tuple[bool, str]:
    path = _write(root, "# Deferred Work\n")
    before = path.read_bytes()
    proc = _cli("--add", "--title", "t", "--origin", "review, 2026-12-10",
                "--severity", "urgent", "--project-root", str(root))
    after = path.read_bytes()
    ok = proc.returncode != 0 and before == after
    return ok, f"rc={proc.returncode} unchanged={before == after}"


def _probe_count_matches_the_named_ids(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, "# Deferred Work\n\n"
                 "### DW-1: open, none\nreason: later\nstatus: open\n\n"
                 "### DW-2: open, severe\nseverity: low\nreason: later\n"
                 "status: open\n\n"
                 "### DW-3: open, none\nreason: later\nstatus: open\n\n"
                 "### DW-4: closed, none\nreason: y\nstatus: done 2026-11-02\n")
    info = _inventory(root)
    ok = (info["severity_unspecified"] == 2
          and info["severity_unspecified_seqs"] == [1, 3]
          and info["severity_unspecified"] == len(info["severity_unspecified_seqs"]))
    return ok, (f"count={info['severity_unspecified']} "
                f"seqs={info['severity_unspecified_seqs']}")


def _probe_a_complete_ledger_is_quiet(root: pathlib.Path) -> tuple[bool, str]:
    _write(root, _OPEN_WITH_SEVERITY)
    proc = _cli("--check", "--project-root", str(root))
    out = proc.stdout + proc.stderr
    ok = proc.returncode == 0 and "no severity" not in out
    return ok, f"rc={proc.returncode} quiet={'no severity' not in out}"


def _probe_shipped_ledger_agrees_with_itself(root: pathlib.Path) -> tuple[bool, str]:
    """Census over this repo's own ledger: the count names exactly its ids."""
    info = _inventory(ROOT)
    ok = (info["severity_unspecified"] == len(info["severity_unspecified_seqs"])
          and info["severity_unspecified"] <= info["open"])
    return ok, (f"open={info['open']} unspecified={info['severity_unspecified']} "
                f"seqs={info['severity_unspecified_seqs']}")


PROBES = [
    ("`--check` names an open entry that carries no severity",
     _probe_check_names_an_open_entry),
    ("an unrecognized severity on an open entry is named",
     _probe_unknown_severity_is_named),
    ("a terminal entry with no severity is not counted",
     _probe_terminal_entries_stay_silent),
    ("a hand-closed (`closed`) entry with no severity is not counted",
     _probe_hand_closed_entries_stay_silent),
    ("every word `--add --severity` accepts, the reader counts",
     _probe_writer_and_reader_share_the_vocabulary),
    ("`--add` refuses a severity outside the vocabulary, writing nothing",
     _probe_writer_refuses_a_word_outside_the_vocabulary),
    ("the count equals the ids it names",
     _probe_count_matches_the_named_ids),
    ("a ledger whose open entries all carry severity is quiet",
     _probe_a_complete_ledger_is_quiet),
    ("the shipped ledger's count agrees with its own ids",
     _probe_shipped_ledger_agrees_with_itself),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        with tempfile.TemporaryDirectory(prefix="dw-severity-") as td:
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
    with tempfile.TemporaryDirectory(prefix="dw-severity-head-") as td:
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
        if line.startswith("deferred_severity_signal_rate="):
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
    print(f"deferred_severity_signal_rate={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
