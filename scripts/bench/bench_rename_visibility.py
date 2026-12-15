#!/usr/bin/env python3
"""bench_rename_visibility — does a move hide the path a claim covers?

    python3 scripts/bench/bench_rename_visibility.py --samples docs/experiments/E-294/raw/samples.jsonl
    python3 scripts/bench/bench_rename_visibility.py --broken   # rule-7 control

`git diff --name-only` detects renames by default and reports a moved file ONCE,
under its DESTINATION. A claim whose Code Scope names the old path therefore
heard nothing about the commit that moved the file it covers: it read CURRENT.
Measured on a two-commit fixture (2026-12-14):

    E-900  scope src/old.py   after `git mv src/old.py src/new.py`
           before: CURRENT   after: STALE ['src/old.py']

Two properties make that worse than a plain miss. It depended on git's
similarity heuristic, so a move with edits could flip the answer either way, and
it disagreed between the two ways the same question is asked: a pathspec ask
(`git diff … -- src/old.py`) reports the deletion, while the whole-tree ask
reports only the destination. The grouped prefetch asks the whole tree whenever
any claim in its commit group has no literal prefix, so one scopeless claim made
its neighbours read CURRENT on a move (measured: E-900 CURRENT through the
prefetch, STALE asked directly — the E-293 defect class, on renames).

The fix is `--no-renames` on both asks: a move is then a deletion plus an
addition, which is what it is from each PATH's own viewpoint, and both asks name
the old path. It is also cheaper — no rename detection to run: the grouped
prefetch of this repository's 84-commit row measured 592ms -> 532ms (three runs
each, median), while the row's own clock did not move measurably (1052ms ->
1082ms). Wall time is stated, not claimed (E-280); what the claim measures is
whether a move is visible.

Closed set — eight probes:

  1. a scope naming the OLD path reads STALE after a move (asked directly)
  2. a scope naming the NEW path reads STALE after the same move
  3. the whole-tree answer names BOTH sides of the move
  4. warm == cold for a scopeless claim grouped with an old-path claim
  5. a move git's heuristic would not pair (heavy edit) answers the same
  6. a copy leaves the source untouched, so a scope on it stays CURRENT
  7. the pathspec ask and the whole-tree ask agree on the claim's changed paths
  8. the live corpus: every warm answer equals its cold answer

`--broken` runs the same probes against CONTROL_BASE, which runs git's rename
detection: probes 1, 3, 4 and 7 fail there (2, 5 and 6 pass on both, because the
destination is visible under either rule).

The metric is `rename_visibility_rate`. `_rate` is stripped once by the gate's
stem vocabulary, so `rename_visibility` survives unchanged.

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
THRESHOLD = "rename_visibility_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "d462bda"

PROBE_NAMES = (
    "a scope naming the OLD path reads STALE after a move",
    "a scope naming the NEW path reads STALE after the same move",
    "the whole-tree answer names both sides of the move",
    "warm equals cold for a scopeless claim grouped with an old-path claim",
    "a move the heuristic would not pair answers the same",
    "a copy leaves the source CURRENT",
    "the pathspec ask and the whole-tree ask agree",
    "the live corpus: every warm answer equals its cold answer",
)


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


def _record(repo: pathlib.Path, record_id: str, scope: str | None) -> None:
    body = f"## Experiment: {record_id} — bench fixture\n\n- **Status:** completed\n"
    if scope is not None:
        body += f"- **Code Scope:** {scope}\n"
    path = repo / "docs" / "experiments" / f"{record_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


#: The fixture's claims. E-900 and E-901 share a witness commit on purpose: the
#: scopeless one empties the union pathspec, which is how one claim's question
#: used to decide another's answer.
FIXTURE_SCOPES = {
    "E-900": "src/old.py",     # the path that is moved away
    "E-901": None,             # no scope: asks the whole tree
    "E-902": "src/new.py",     # the destination
    "E-903": "src/copy_src.py",  # a copy's source, which does not change
}

MOVED_BODY = "line one\nline two\nline three\n"
HEAVY_BODY = "".join(f"row {index}\n" for index in range(40))


def _fixture(prefix: str) -> pathlib.Path:
    repo = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _git(repo, "init", "-q")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "old.py").write_text(MOVED_BODY, encoding="utf-8")
    (repo / "src" / "copy_src.py").write_text("copy me\n", encoding="utf-8")
    (repo / "src" / "heavy.py").write_text(HEAVY_BODY, encoding="utf-8")
    for record_id, scope in FIXTURE_SCOPES.items():
        _record(repo, record_id, scope)
    _record(repo, "E-904", "src/heavy.py")
    _commit(repo, "fixture: sources and records")
    _git(repo, "mv", "src/old.py", "src/new.py")
    # A move git's similarity heuristic would not pair: the file changes as it
    # moves. The rule must not depend on how much of the file survived.
    (repo / "src" / "heavy.py").unlink()
    (repo / "src" / "heavy_moved.py").write_text(
        "".join(f"different {index}\n" for index in range(40)), encoding="utf-8")
    shutil.copyfile(repo / "src" / "copy_src.py", repo / "src" / "copy_dst.py")
    _commit(repo, "fixture: a move, an unpairable move, and a copy")
    return repo


def _answers(fr, repo: pathlib.Path, keys) -> tuple[dict, dict]:
    fr.reset_cache()
    with fr.batch(expect=len(keys) * 2):
        warm = fr.annotate_many(str(repo), list(keys))
    fr.reset_cache()
    cold = {key: fr.annotate(str(repo), key) for key in keys}
    return warm, cold


def _verdict_and_set(info: dict) -> tuple[str, list[str]]:
    return info.get("verdict", ""), sorted(info.get("changed") or [])


def _same(warm: dict, cold: dict, key: str) -> bool:
    return _verdict_and_set(warm.get(key) or {}) == _verdict_and_set(cold.get(key) or {})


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
        repo = _fixture("rename-visibility-")
        keys = list(FIXTURE_SCOPES) + ["E-904"]
        warm, cold = _answers(fr, repo, keys)

        # 1 — the old path.
        ok = (_same(warm, cold, "E-900")
              and cold["E-900"]["verdict"] == fr.STALE
              and "src/old.py" in cold["E-900"]["changed"])
        add(PROBE_NAMES[0], ok,
            f"verdict={cold['E-900']['verdict']} changed={cold['E-900']['changed']} "
            f"warm={warm['E-900']['verdict']}")

        # 2 — the destination.
        ok = _same(warm, cold, "E-902") and cold["E-902"]["verdict"] == fr.STALE
        add(PROBE_NAMES[1], ok,
            f"verdict={cold['E-902']['verdict']} changed={cold['E-902']['changed']}")

        # 3 — the whole-tree answer names both sides.
        whole = fr.changed_since(str(repo), cold["E-900"]["commit"]) or []
        ok = "src/old.py" in whole and "src/new.py" in whole
        add(PROBE_NAMES[2], ok,
            f"{len(whole)} path(s); old={'src/old.py' in whole} new={'src/new.py' in whole}")

        # 4 — the mixed group: the scopeless claim must not decide its neighbour.
        ok = _same(warm, cold, "E-900") and warm["E-900"]["verdict"] == fr.STALE
        add(PROBE_NAMES[3], ok,
            f"warm={warm['E-900']['verdict']} cold={cold['E-900']['verdict']} "
            f"warm_changed={warm['E-900']['changed']}")

        # 5 — an unpairable move.
        ok = (_same(warm, cold, "E-904")
              and cold["E-904"]["verdict"] == fr.STALE
              and "src/heavy.py" in cold["E-904"]["changed"])
        add(PROBE_NAMES[4], ok,
            f"verdict={cold['E-904']['verdict']} changed={cold['E-904']['changed']}")

        # 6 — a copy's source is untouched.
        ok = _same(warm, cold, "E-903") and cold["E-903"]["verdict"] == fr.CURRENT
        add(PROBE_NAMES[5], ok,
            f"verdict={cold['E-903']['verdict']} changed={cold['E-903']['changed']}")

        # 7 — the two asks agree: the scoped answer is the whole-tree answer
        #     filtered to what the scope covers. A move must not be visible in
        #     one and invisible in the other.
        scoped = set(fr.changed_since(str(repo), cold["E-900"]["commit"],
                                      fr.record_scope(str(repo), "E-900")) or [])
        covered = {p for p in whole if fr.scope_matches("src/old.py", p)}
        ok = scoped == covered and scoped
        add(PROBE_NAMES[6], ok,
            f"scoped={sorted(scoped)} whole∩scope={sorted(covered)}")
    except Exception as exc:
        message = f"fixture failed: {type(exc).__name__}: {exc}"
        for name in PROBE_NAMES[:7]:
            results.append({"check": name, "ok": False, "detail": message,
                            "impl": "product"})
    finally:
        if repo is not None:
            shutil.rmtree(repo, ignore_errors=True)

    # 8 — the live corpus.
    try:
        keys = sorted(p.stem for p in (root / "docs" / "experiments").glob("E-*.md"))
        if not keys:
            keys = ["E-999999"]
        warm, cold = _answers(fr, root, keys)
        diffs = [key for key in keys if not _same(warm, cold, key)]
        detail = f"{len(keys)} claim(s), {len(diffs)} difference(s)"
        if diffs:
            key = diffs[0]
            detail += (f"; first {key}: warm={warm.get(key, {}).get('verdict')}"
                       f" cold={cold.get(key, {}).get('verdict')}")
        add(PROBE_NAMES[7], not diffs, detail)
    except Exception as exc:
        add(PROBE_NAMES[7], False,
            f"corpus probe crashed: {type(exc).__name__}: {exc}")
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """CONTROL_BASE's code in a tree with resolvable history.

    `git archive` carries no `.git`, and this bench dates claims to commits: with
    no history no claim is anchored and the corpus probe compares two empty rows.
    """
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
        temp = tempfile.mkdtemp(prefix="rename-visibility-base-")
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
    print(f"rename_visibility_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
