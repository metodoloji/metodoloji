#!/usr/bin/env python3
"""bench_spawn_stdin_contract — does every test spawn pin an explicit stdin?

    python3 scripts/bench/bench_spawn_stdin_contract.py --samples docs/experiments/E-349/raw/samples.jsonl
    python3 scripts/bench/bench_spawn_stdin_contract.py --broken   # rule-7 control

E-045 made explicit stdin an invariant for every subprocess spawn under hooks,
scripts and skills. Five test files added later reintroduced bare
`subprocess.run` git calls, so the full suite fails `test_every_spawn_hands_its_child_an_explicit_stdin`.
This bench pins the checker result, each regressed file, and proves the checker
was not weakened by exempting tests.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "spawn_stdin_contract_accuracy == 1.0"
CONTROL_BASE = "903d217"

FILES = (
    "hooks/engine/tests/test_audit.py",
    "scripts/tests/test_alert_removal_metadata.py",
    "scripts/tests/test_cli_read_freshness_planes.py",
    "scripts/tests/test_eviction_freshness_cleanup.py",
    "scripts/tests/test_forget_retired_markers.py",
)


def _load_bench(tree: pathlib.Path):
    path = tree / "scripts" / "bench" / "bench_consistency.py"
    spec = importlib.util.spec_from_file_location(
        "bench_spawn_consistency_probe", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bare_spawns(tree: pathlib.Path, rel: str) -> int:
    source = (tree / rel).read_text(encoding="utf-8")
    tree_ast = ast.parse(source)
    count = 0
    for node in ast.walk(tree_ast):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not isinstance(fn, ast.Attribute):
            continue
        if fn.attr not in ("run", "Popen", "call", "check_call", "check_output"):
            continue
        base = fn.value
        if not (isinstance(base, ast.Name) and base.id == "subprocess"):
            continue
        keywords = {kw.arg for kw in node.keywords}
        if "stdin" not in keywords and "input" not in keywords:
            count += 1
    return count


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok),
                        "detail": detail, "impl": "product"})

    bench = _load_bench(tree)
    reported = bench._check_every_spawn_hands_stdin()
    add("consistency checker reports no spawn without explicit stdin",
        reported is None, f"reported={reported}")

    for rel in FILES:
        bare = _bare_spawns(tree, rel)
        add(f"{rel} has no bare subprocess spawn",
            bare == 0, f"bare={bare}")

    bare = 'subprocess.run(["git", "status"], capture_output=True)'
    hidden = bench._spawn_calls_without_stdin("subprocess.run(**kw)", "x.py")
    accepted = all(
        bench._spawn_calls_without_stdin(source, "x.py") == []
        for source in ('subprocess.run(cmd, stdin=subprocess.DEVNULL)',
                       'subprocess.run(cmd, input=text)'))
    add("checker still flags bare and hidden spawns and accepts stdin/input",
        bench._spawn_calls_without_stdin(bare, "x.py") == ["x.py:1"]
        and bool(hidden) and accepted,
        "checker not weakened")

    roots = tuple(getattr(bench, "SPAWN_ROOTS", ()))
    scanned = 0
    for root in roots:
        for path in (tree / root).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            if "subprocess." in path.read_text(encoding="utf-8",
                                               errors="replace"):
                scanned += 1
    add("scan still covers hooks, scripts and skills over a non-empty set",
        set(roots) == {"hooks", "scripts", "skills"} and scanned > 0,
        f"roots={roots} scanned={scanned}")

    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(
            f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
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
                tempfile.mkdtemp(prefix="spawn-stdin-base-")))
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
    print(f"spawn_stdin_contract_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
