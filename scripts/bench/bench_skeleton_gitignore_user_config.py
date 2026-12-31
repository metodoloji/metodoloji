#!/usr/bin/env python3
"""bench_skeleton_gitignore_user_config — does install ignore the personal config layer?

    python3 scripts/bench/bench_skeleton_gitignore_user_config.py --samples docs/experiments/E-640/raw/samples.jsonl
    python3 scripts/bench/bench_skeleton_gitignore_user_config.py --broken   # rule-7 control

Probes:
  1. fresh install adds `.metodoloji/` to .gitignore
  2. fresh install adds `docs/config.user.toml` to .gitignore
  3. fresh install leaves `docs/config.toml` trackable (not ignored)
  4. second install does not duplicate either ignore line
  5. existing `.gitignore` rules survive and both lines are appended
  6. a pre-existing `docs/config.user.toml` line is not duplicated
  7. a pre-existing `.metodoloji` line is not duplicated (the docs line is still added)
  8. install reports gitignore_written true on the first run and false on the second

`--broken` runs the same probes against CONTROL_BASE 8e7c5354, before install
wrote the personal-config ignore rule.

The metric is `skeleton_personal_config_ignore_accuracy`.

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
THRESHOLD = "skeleton_personal_config_ignore_accuracy == 1.0"
CONTROL_BASE = "8e7c5354cbba04343c9b6b9f9bc7d88852589572"

PROBE_NAMES = (
    "fresh install adds the runtime state ignore line",
    "fresh install adds the personal config ignore line",
    "fresh install leaves docs/config.toml trackable",
    "second install does not duplicate ignore lines",
    "existing gitignore rules survive and both lines append",
    "existing personal config ignore line is not duplicated",
    "existing runtime ignore line is not duplicated",
    "install reports whether it wrote .gitignore",
)

_INSTALL = (
    "import json, pathlib, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import skeleton\n"
    "res = skeleton.install(pathlib.Path(sys.argv[2]))\n"
    "print(json.dumps({'ok': res.get('ok'),\n"
    "                  'gitignore_written': res.get('gitignore_written')}))\n"
)


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    return dest


def _install(tree: pathlib.Path, project: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _INSTALL,
         str(tree / "hooks" / "scripts"), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL)
    try:
        return json.loads(proc.stdout or "null") or {}
    except ValueError:
        return {"ok": False, "error": (proc.stderr or proc.stdout)[:200]}


def _lines(project: pathlib.Path) -> list[str]:
    path = project / ".gitignore"
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8").splitlines()


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(index: int, ok: bool, detail: str) -> None:
        results.append({"check": PROBE_NAMES[index], "ok": bool(ok),
                        "detail": detail[:240], "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="skeleton-gitignore-"))
    try:
        fresh = tmp / "fresh"
        fresh.mkdir()
        first = _install(tree, fresh)
        lines = _lines(fresh)
        add(0, ".metodoloji/" in lines, f"lines={lines}")
        add(1, "docs/config.user.toml" in lines, f"lines={lines}")
        add(2, "docs/config.toml" not in lines, f"lines={lines}")

        second = _install(tree, fresh)
        lines2 = _lines(fresh)
        add(3, lines2.count(".metodoloji/") == 1
            and lines2.count("docs/config.user.toml") == 1,
            f"lines={lines2}")
        add(7, first.get("ok") is True
            and first.get("gitignore_written") is True
            and second.get("gitignore_written") is False,
            f"first={first} second={second}")

        existing = tmp / "existing"
        existing.mkdir()
        (existing / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        _install(tree, existing)
        lines3 = _lines(existing)
        add(4, "node_modules/" in lines3 and ".metodoloji/" in lines3
            and "docs/config.user.toml" in lines3, f"lines={lines3}")

        personal = tmp / "personal"
        personal.mkdir()
        (personal / ".gitignore").write_text("docs/config.user.toml\n",
                                             encoding="utf-8")
        _install(tree, personal)
        lines4 = _lines(personal)
        add(5, lines4.count("docs/config.user.toml") == 1
            and ".metodoloji/" in lines4, f"lines={lines4}")

        state = tmp / "state"
        state.mkdir()
        (state / ".gitignore").write_text(".metodoloji\n", encoding="utf-8")
        _install(tree, state)
        lines5 = _lines(state)
        add(6, lines5.count(".metodoloji") == 1
            and "docs/config.user.toml" in lines5, f"lines={lines5}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return results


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
                tempfile.mkdtemp(prefix="skeleton-gitignore-base-")))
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
    print(f"skeleton_personal_config_ignore_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
