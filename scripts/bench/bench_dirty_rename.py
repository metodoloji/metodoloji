#!/usr/bin/env python3
"""bench_dirty_rename — does an UNCOMMITTED move name the path a claim covers?

    python3 scripts/bench/bench_dirty_rename.py --samples docs/experiments/E-296/raw/samples.jsonl
    python3 scripts/bench/bench_dirty_rename.py --broken   # rule-7 control

E-294 closed this blind spot for COMMITTED diffs (`--no-renames`), where the
same move is still visible through the pathspec ask. The dirty work tree had no
such fallback: `dirty_files` parsed `git status --porcelain` by splitting the
line on `" -> "` and keeping the destination, so

    git mv src/old.py src/new.py      (staged, never committed)
    claim scoping src/old.py          read CURRENT

and the reason said "work tree moved, but outside the claim's scope" — the false
CURRENT E-052 exists to prevent, with a misleading explanation on top of it.

Two guesses were being made at once, and `-z` removes both:

  * which side of a move matters — from each PATH's own viewpoint a move is a
    deletion plus an addition, so BOTH sides belong in the answer;
  * where the path ends — git quotes a path it considers unusual, so a name with
    a non-ASCII character arrived wrapped in quotes, and a file literally named
    `a -> b.py` was split at its own arrow and reported as `b.py`.

Closed set — eight probes:

  1. a staged move names the OLD path in `dirty_files`
  2. and the NEW path
  3. a claim scoping the old path reads STALE, naming it (witness older than HEAD)
  4. a claim scoping the new path reads STALE
  5. a path containing ` -> ` stays one path
  6. a plain modification appears exactly once
  7. an untracked file appears as itself
  8. warm == cold, and both STALE, for the old-path claim (the prefetch appends
     the dirty set to every ask, so this is also the grouped-prefetch question)

`--broken` runs the same probes against CONTROL_BASE, which splits the porcelain
line on the arrow: probes 1, 3, 5 and 8 fail there (2, 4, 6 and 7 pass on both,
because the destination is named under either parser).

The metric is `dirty_rename_rate`. `_rate` is stripped once by the gate's stem
vocabulary, so `dirty_rename` survives unchanged.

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
THRESHOLD = "dirty_rename_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "a29cf8a"

PROBE_NAMES = (
    "a staged move names the OLD path",
    "a staged move names the NEW path",
    "a claim scoping the old path reads STALE, naming it",
    "a claim scoping the new path reads STALE",
    "a path containing ` -> ` stays one path",
    "a plain modification appears exactly once",
    "an untracked file appears as itself",
    "warm and cold agree, and both read STALE",
)

#: A file name that contains the porcelain arrow. Under the old parser it was
#: reported as `notes -> final.md`.
ARROW_NAME = "notes -> final.md"


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


def _git(repo: pathlib.Path, *args: str) -> None:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=180)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr[:160]!r}")


def _commit(repo: pathlib.Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=bench@example.invalid",
         "-c", "user.name=bench", "commit", "-q", "-m", message)


def _record(repo: pathlib.Path, record_id: str, scope: str) -> None:
    path = repo / "docs" / "experiments" / f"{record_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {record_id} — bench fixture\n\n"
        f"- **Status:** completed\n- **Code Scope:** {scope}\n",
        encoding="utf-8")


def _fixture(prefix: str) -> pathlib.Path:
    """Witness at commit one, HEAD at commit two, then an uncommitted move.

    The move must stay UNCOMMITTED: `changed_since` appends the dirty set to its
    diff, so this is exactly the case where the dirty parser decides the answer.
    """
    repo = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _git(repo, "init", "-q")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "old.py").write_text("a\nb\nc\n", encoding="utf-8")
    (repo / "src" / "keep.py").write_text("k\n", encoding="utf-8")
    _record(repo, "E-900", "src/old.py")   # the path that will be moved away
    _record(repo, "E-901", "src/new.py")   # the destination
    _commit(repo, "fixture: sources and records")
    (repo / "src" / "keep.py").write_text("k2\n", encoding="utf-8")
    _commit(repo, "fixture: an unrelated commit moves HEAD past the witness")
    (repo / "src" / "keep.py").write_text("k3\n", encoding="utf-8")  # plain edit
    _git(repo, "mv", "src/old.py", "src/new.py")
    (repo / "src" / ARROW_NAME).write_text("notes\n", encoding="utf-8")
    (repo / "src" / "fresh.txt").write_text("untracked\n", encoding="utf-8")
    return repo


def _answers(fr, repo: pathlib.Path, keys):
    fr.reset_cache()
    with fr.batch(expect=len(keys) * 2):
        warm = fr.annotate_many(str(repo), list(keys))
    fr.reset_cache()
    cold = {key: fr.annotate(str(repo), key) for key in keys}
    return warm, cold


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    repo = None
    try:
        repo = _fixture("dirty-rename-")
        dirty = fr.dirty_files(str(repo)) or []
        add(PROBE_NAMES[0], "src/old.py" in dirty, f"dirty={sorted(dirty)}")
        add(PROBE_NAMES[1], "src/new.py" in dirty, f"dirty={sorted(dirty)}")

        warm, cold = _answers(fr, repo, ["E-900", "E-901"])

        old = cold["E-900"]
        add(PROBE_NAMES[2],
            old["verdict"] == fr.STALE and "src/old.py" in old["changed"],
            f"verdict={old['verdict']} changed={old['changed']} scope=src/old.py")

        new = cold["E-901"]
        add(PROBE_NAMES[3],
            new["verdict"] == fr.STALE and "src/new.py" in new["changed"],
            f"verdict={new['verdict']} changed={new['changed']}")

        add(PROBE_NAMES[4], f"src/{ARROW_NAME}" in dirty,
            f"arrow-named file reported as "
            f"{[p for p in dirty if 'final' in p or 'notes' in p]}")

        add(PROBE_NAMES[5], dirty.count("src/keep.py") == 1,
            f"src/keep.py appears {dirty.count('src/keep.py')} time(s)")
        add(PROBE_NAMES[6], "src/fresh.txt" in dirty,
            f"untracked listed: {'src/fresh.txt' in dirty}")

        same = (warm["E-900"]["verdict"] == cold["E-900"]["verdict"]
                and sorted(warm["E-900"]["changed"]) == sorted(cold["E-900"]["changed"]))
        add(PROBE_NAMES[7],
            same and warm["E-900"]["verdict"] == fr.STALE,
            f"warm={warm['E-900']['verdict']}{warm['E-900']['changed']} "
            f"cold={cold['E-900']['verdict']}{cold['E-900']['changed']}")
    except Exception as exc:
        message = f"fixture failed: {type(exc).__name__}: {exc}"
        for name in PROBE_NAMES[len(results):]:
            results.append({"check": name, "ok": False, "detail": message,
                            "impl": "product"})
    finally:
        if repo is not None:
            shutil.rmtree(repo, ignore_errors=True)
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """CONTROL_BASE's code in a tree with resolvable history (`git archive` has none)."""
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        tar.extractall(dest)  # noqa: S202 — our own commit's archive
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.email=bench@example.invalid",
                  "-c", "user.name=bench", "commit", "-q", "-m", "control"]):
        done = subprocess.run(["git", "-C", str(dest), *args],
                              capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=300)
        if done.returncode != 0:
            raise RuntimeError(f"cannot date the control tree: {done.stderr[:160]!r}")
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
        temp = tempfile.mkdtemp(prefix="dirty-rename-base-")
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
    print(f"dirty_rename_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
