#!/usr/bin/env python3
"""A missing story run names the command that opens it (E-252).

    python3 scripts/bench/bench_missing_run_hint.py --samples docs/experiments/E-252/raw/samples.jsonl
    python3 scripts/bench/bench_missing_run_hint.py --broken   # rule-7 control

A session ran `complete --slug S-017` with no run open and read a bare
"no workflow 'S-017'". It did not know `adopt` existed, so it skipped the kernel
instead of opening the run the story implied. The refusal now keeps its stable
phrase and names the command.

The probes drive the shipped kernel and the shipped CLI. The non-vacuity
probes are the non-story slug (no hint) and the corrupt state file (its own
refusal), so the hint cannot leak into messages that must stay bare.

`--broken` extracts HEAD's `hooks/` tree, where the refusal names nothing.
Rule 7: the control must score below the threshold.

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
THRESHOLD = "missing_run_hint_accuracy == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "hooks"))

from hooks.workflow import engine as kernel  # noqa: E402

CLI = TREE / "hooks" / "scripts" / "workflow.py"


def _story(root: pathlib.Path, key: str = "S-017") -> None:
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    (stories / f"{key}.md").write_text(
        f"---\nstory_key: {key}\n---\n\n# Story: {key} — probe\n\n"
        "- **Status:** in-progress\n- **Rigor Tier:** 3\n",
        encoding="utf-8")


def _status(root: pathlib.Path, slug: str) -> str:
    return str(kernel.status(str(root), slug).get("error") or "")


def _probe_non_story_gets_no_hint() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="hint-") as td:
        err = _status(pathlib.Path(td), "ghost")
    ok = "no workflow 'ghost'" in err and "adopt" not in err
    return ok, f"error={err[:100]!r}"


def _probe_story_names_adopt() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="hint-") as td:
        root = pathlib.Path(td)
        _story(root)
        err = _status(root, "S-017")
    ok = "no workflow 'S-017'" in err and "adopt --story S-017" in err
    return ok, f"error={err[:130]!r}"


def _probe_cli_accepts_adopt() -> tuple[bool, str]:
    proc = subprocess.run([sys.executable, str(CLI), "adopt", "--help"],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)
    return proc.returncode == 0, f"rc={proc.returncode}"


def _probe_running_adopt_opens_the_run() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="hint-") as td:
        root = pathlib.Path(td)
        _story(root)
        proc = subprocess.run(
            [sys.executable, str(CLI), "adopt", "--story", "S-017",
             "--project-root", str(root)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL)
        # Both spellings must find the ONE run `adopt` created: the writer
        # canonicalizes the id (E-186), so a reader that used the typed
        # spelling would report "no workflow" for a run that exists (E-252).
        typed = kernel.status(str(root), "S-017")
        canonical = kernel.status(str(root), "S-17")
        files = sorted(p.name for p in
                       (root / ".metodoloji" / "workflow").glob("*.state.json"))
    ok = (proc.returncode == 0 and typed.get("ok") is True
          and canonical.get("ok") is True and len(files) == 1)
    return ok, (f"rc={proc.returncode} typed_ok={typed.get('ok')} "
                f"canonical_ok={canonical.get('ok')} files={files}")


def _probe_corrupt_state_keeps_its_refusal() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="hint-") as td:
        root = pathlib.Path(td)
        state = root / ".metodoloji" / "workflow"
        state.mkdir(parents=True)
        (state / "S-017.state.json").write_text("{not json", encoding="utf-8")
        err = _status(root, "S-017")
    ok = "corrupt" in err.lower()
    return ok, f"error={err[:110]!r}"


PROBES = [
    ("a non-story slug gets no hint", _probe_non_story_gets_no_hint),
    ("a story slug names adopt", _probe_story_names_adopt),
    ("the shipped CLI accepts adopt", _probe_cli_accepts_adopt),
    ("running adopt opens the run", _probe_running_adopt_opens_the_run),
    ("a corrupt state keeps its own refusal",
     _probe_corrupt_state_keeps_its_refusal),
]


def run() -> list[dict]:
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="hint-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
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
        if line.startswith("missing_run_hint_accuracy="):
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
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"missing_run_hint_accuracy={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
