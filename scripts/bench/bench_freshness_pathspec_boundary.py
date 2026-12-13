#!/usr/bin/env python3
"""The pathspec never narrows past its scope's own matches (E-284).

    python3 scripts/bench/bench_freshness_pathspec_boundary.py --samples docs/experiments/E-284/raw/samples.jsonl
    python3 scripts/bench/bench_freshness_pathspec_boundary.py --broken   # rule-7 control

`changed_since` narrows `git diff -- <pathspec>` to the literal prefix of the
claim's Code Scope (E-134: the diff price was set by repository size, not by the
claim under test). The prefix was cut at the first wildcard character:

    src/mod*.py   ->  pathspec 'src/mod'

Git matches a literal pathspec on PATH COMPONENTS, so `src/mod` selects the file
`src/mod` or the directory `src/mod/` — and nothing else. It does NOT select
`src/modA.py`, which the scope's own glob (`*` is one segment) does match. So the
diff came back empty, the exact scope filter had nothing to filter, and the claim
read CURRENT: "commits moved, none inside the claim's scope" — the false CURRENT
the whole plane exists to prevent (E-052). Measured 2026-12-13 on a fixture:

    scope src/mod*.py, src/modA.py changed after the witness
    pathspec ['src/mod']  changed_since []  classify CURRENT

The repair is one line of doctrine: a literal prefix must END ON A COMPONENT
BOUNDARY (the last `/` before the wildcard), never inside a name. `src/mod*.py`
asks for `src`, `hooks/engine/**` still asks for `hooks/engine`, an exact file
still asks for itself, and a glob with no directory part still asks for the
whole tree. The narrowed diff remains a SUPERSET of the scope's matches — which
is the only property the narrowing is allowed to have.

Closed set — seven probes, every branch of the rule:

  1. the prefix ends on a component boundary
                          — the exact pathspec table, wildcard mid-name included
  2. the false CURRENT is gone
                          — a mid-name wildcard sees its changed files (the ask
                            is a SUPERSET), and the claim reads STALE with
                            exactly the two files its glob matches, instead of
                            "nothing moved"
  3. an exact file still asks for itself
  4. a directory scope is unchanged (`hooks/engine/**` -> `hooks/engine`)
  5. a glob-only scope still asks tree-wide (no `--`, no prefix)
  6. never narrower        — for every pattern in the table, every fixture path
                            its glob matches and that moved appears in the
                            narrowed answer: the invariant, over the whole tree
  7. the narrowing survives — a pattern with a literal directory still sends a
                            pathspec, so the repair did not buy correctness by
                            deleting E-134's narrowing

Probes are run against a throwaway repo the driver builds (six library files at
several depths plus a `hooks/engine` tree), so no answer depends on this
checkout's history. `--broken` runs the same driver against `CONTROL_BASE`,
whose `_scope_pathspec` cuts mid-name; probes 1, 2 and 6 fail for that reason,
not for a crash.

Deterministic, offline, stdlib + git only.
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
THRESHOLD = "pathspec_boundary_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "d2241e4"

#: Every fixture file, at several depths and with names that share a prefix.
LIBRARY = (
    "src/modA.py",
    "src/modB.py",
    "src/module/deep.py",
    "src/other.py",
    "src/notpy.txt",
    "hooks/engine/a.py",
    "hooks/engine/mod/deep.py",
    "hooks/other/b.py",
)

#: (pattern, whether a literal directory prefix is expected)
PATTERNS = (
    "src/mod*.py",          # wildcard INSIDE a name — the defect
    "src/mod?.py",          # a character class mid-name
    "src/*.py",             # wildcard at a segment start
    "src/[mn]odA.py",       # a class at a segment start
    "hooks/engine/**",      # a plain directory
    "src/other.py",         # an exact file
    "**/*.py",              # no literal directory part at all
    "*/other.py",           # a wildcard in the FIRST segment
)


def _git(repo: pathlib.Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True,
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return out.stdout


def build_fixture(repo: pathlib.Path) -> str:
    """A throwaway repo: the library at one commit, then every file moved."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "bench@example.invalid")
    _git(repo, "config", "user.name", "bench")
    for path in LIBRARY:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# {path}\n", encoding="utf-8")
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "E-900.md").write_text(
        "- **Code Scope:** src/mod*.py\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "baseline")
    witness = _git(repo, "rev-parse", "HEAD").strip()
    for path in LIBRARY:
        (repo / path).write_text(f"# {path} — moved\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "every file moves")
    return witness


def _load(root: pathlib.Path):
    """The tree's `modules.freshness`, imported from ITS OWN hooks/engine."""
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="pathspec-boundary-") as td:
        repo = pathlib.Path(td) / "repo"
        witness = build_fixture(repo)
        fr.reset_cache()

        def pathspec(pattern: str) -> list[str]:
            return fr._scope_pathspec(pattern)

        def changed(pattern: str) -> list[str]:
            fr._CHANGED_CACHE.clear()
            return list(fr.changed_since(str(repo), witness, pattern) or [])

        # --- 1. the prefix ends on a component boundary -----------------------
        expected = {
            "src/mod*.py": ["src"],
            "src/mod?.py": ["src"],
            "src/*.py": ["src"],
            "src/[mn]odA.py": ["src"],
            "hooks/engine/**": ["hooks/engine"],
            "src/other.py": ["src/other.py"],
            "**/*.py": [],
            "*/other.py": [],
        }
        wrong = {p: (pathspec(p), want) for p, want in expected.items()
                 if pathspec(p) != want}
        results.append({
            "check": "the literal prefix ends on a path-component boundary",
            "ok": not wrong,
            "detail": (f"{len(wrong)} disagreement(s): {list(wrong.items())[:2]}" if wrong
                       else f"{len(expected)} pattern(s) map to the expected pathspec"),
            "impl": "product"})

        # --- 2. the false CURRENT is gone -------------------------------------
        # The ask is deliberately a SUPERSET (`src`), so `changed_since` returns
        # more than the scope matches; the exact filter is `classify`'s, and the
        # claim must now report exactly the two files its own glob matches.
        seen = changed("src/mod*.py")
        fr.reset_cache()
        verdict, detail = fr.classify(str(repo), commit=witness,
                                      scope="src/mod*.py", run_key="")
        results.append({
            "check": "a wildcard mid-name sees its own changed files (STALE, not CURRENT)",
            "ok": {"src/modA.py", "src/modB.py"} <= set(seen)
                  and verdict == fr.STALE
                  and sorted(detail.get("changed") or []) == ["src/modA.py", "src/modB.py"],
            "detail": f"ask={sorted(seen)[:3]} verdict={verdict} "
                      f"reported={sorted(detail.get('changed') or [])}",
            "impl": "product"})

        # --- 3. an exact file still asks for itself ---------------------------
        exact = changed("src/other.py")
        results.append({
            "check": "an exact file scope asks git only for that file",
            "ok": exact == ["src/other.py"],
            "detail": f"changed={exact}",
            "impl": "product"})

        # --- 4. a directory scope is unchanged --------------------------------
        directory = sorted(changed("hooks/engine/**"))
        results.append({
            "check": "a directory scope still narrows to that directory",
            "ok": directory == ["hooks/engine/a.py", "hooks/engine/mod/deep.py"],
            "detail": f"changed={directory}",
            "impl": "product"})

        # --- 5. a glob-only scope still asks tree-wide ------------------------
        calls: list[tuple] = []
        real = fr._git

        def spy(root_path, *args):
            calls.append(args)
            return real(root_path, *args)

        fr._git = spy
        try:
            fr._CHANGED_CACHE.clear()
            tree_wide = fr.changed_since(str(repo), witness, "**/*.py")
        finally:
            fr._git = real
        diffs = [args for args in calls if args and args[0] == "diff"]
        results.append({
            "check": "a glob with no directory part still asks for the whole tree",
            "ok": (bool(diffs) and "--" not in diffs[-1]
                   and sorted(p for p in (tree_wide or []) if p.endswith(".py"))
                   == sorted(p for p in LIBRARY if p.endswith(".py"))),
            "detail": f"ask={diffs[-1] if diffs else None}",
            "impl": "product"})

        # --- 6. never narrower (the invariant, over the whole fixture) --------
        omissions = []
        for pattern in PATTERNS:
            answered = set(changed(pattern))
            matched = {path for path in LIBRARY if fr.scope_matches(pattern, path)}
            missing = matched - answered
            if missing:
                omissions.append((pattern, sorted(missing)[:3]))
        results.append({
            "check": "every moved file the scope matches appears in the narrowed answer",
            "ok": not omissions,
            "detail": (f"{len(omissions)} omission(s): {omissions[:2]}" if omissions
                       else f"{len(PATTERNS)} pattern(s) x {len(LIBRARY)} file(s): no omission"),
            "impl": "product"})

        # --- 7. the narrowing survives ----------------------------------------
        narrowed = {p: pathspec(p) for p in ("src/mod*.py", "hooks/engine/**", "src/*.py")}
        results.append({
            "check": "a pattern with a literal directory still sends a pathspec",
            "ok": all(bool(spec) for spec in narrowed.values()),
            "detail": f"pathspecs={narrowed}",
            "impl": "product"})

    return results


PROBE_NAMES = (
    "the literal prefix ends on a path-component boundary",
    "a wildcard mid-name sees its own changed file (STALE, not CURRENT)",
    "an exact file scope asks git only for that file",
    "a directory scope still narrows to that directory",
    "a glob with no directory part still asks for the whole tree",
    "every moved file the scope matches appears in the narrowed answer",
    "a pattern with a literal directory still sends a pathspec",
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--samples", default=None,
                    help="write one JSON object per line here")
    ap.add_argument("--broken", action="store_true",
                    help="rule-7 control: run the probes against CONTROL_BASE")
    ap.add_argument("--skip-suite", action="store_true",
                    help="accepted for the runner; this bench runs no pytest suite")
    args = ap.parse_args()

    temp = None
    if args.broken:
        temp = tempfile.mkdtemp(prefix="pathspec-boundary-base-")
        try:
            root = _base_tree(pathlib.Path(temp))
        except RuntimeError as exc:
            print(f"control unavailable: {exc}")
            shutil.rmtree(temp, ignore_errors=True)
            return 0
    else:
        root = ROOT
    try:
        results = _probes(root)
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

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
    print(f"pathspec_boundary_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
