#!/usr/bin/env python3
"""bench_prefetch_parity — does the warm answer equal the answer asked cold?

    python3 scripts/bench/bench_prefetch_parity.py --samples docs/experiments/E-293/raw/samples.jsonl
    python3 scripts/bench/bench_prefetch_parity.py --broken   # rule-7 control

`annotate_many` warms `_CHANGED_CACHE` with ONE `git diff` per witness commit and
splits the result back to records. That split is a second reader of the question
"did anything in this claim's scope move", and it can disagree with the answer
`changed_since` would have produced for the same record. Two spellings made it
disagree, both measured on fixtures (2026-12-14):

  * `./src/x.py` — the pathspec was forwarded verbatim, git answered with the
    normalized name `src/x.py`, and the split compared that name against the raw
    entry and dropped it. The prefetched verdict was CURRENT while the direct
    answer was STALE.
  * `/src/x.py` — git refuses a pathspec outside the repository with a fatal
    error, so the whole GROUP's diff failed and every claim sharing that witness
    commit read UNKNOWN — though `changed_since` would have answered the healthy
    ones, and the scope matcher says such an entry covers nothing anyway.

Both are the same defect: the warm path answers questions it cannot attribute.
The spelling now comes from `scopeglob.normalize` (the one owner of what a scope
entry means, E-291), and an entry that is not repo-relative is kept OUT of the
git question instead of being handed to git: widening the question is safe (the
exact scope filter runs afterwards), and one record's spelling can no longer
silence the claims it shares a witness commit with.

Closed set — eight probes:

  1. a `./`-spelled scope: prefetched answer == direct answer, and STALE
  2. a healthy claim grouped with a non-repo-relative entry still answers
  3. the claim with the non-repo-relative entry answers the same both ways
  4. `_scope_pathspec` emits the owner's spelling and keeps git-proof entries
  5. a wildcard scope (`src/*.py`) answers the same both ways
  6. an uncommitted edit in scope answers the same both ways
  7. a claim with no Code Scope answers the same both ways
  8. the live corpus: every claim's warm answer == its cold answer

`--broken` runs the same probes against CONTROL_BASE, which neither normalizes
the pathspec nor keeps a non-repo-relative entry out of the ask: probes 1, 2, 3
and 4 fail there.

The metric is `prefetch_parity_rate`. `_rate` is stripped once by the gate's
stem vocabulary, so `prefetch_parity` survives unchanged.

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
THRESHOLD = "prefetch_parity_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "6558fd8"

PROBE_NAMES = (
    "a `./`-spelled scope answers the same both ways",
    "a healthy claim grouped with a non-repo-relative entry still answers",
    "the claim with the non-repo-relative entry answers the same both ways",
    "`_scope_pathspec` emits the owner's spelling",
    "a wildcard scope answers the same both ways",
    "an uncommitted in-scope edit answers the same both ways",
    "a claim with no Code Scope answers the same both ways",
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


#: The fixture's claims, all dated to ONE commit so they share a witness and are
#: therefore grouped into one diff — which is exactly where one bad pathspec used
#: to silence the rest.
FIXTURE_SCOPES = {
    "E-901": "./src/a.py",     # the `./` spelling
    "E-902": "/src/a.py",      # git refuses it: outside the repository
    "E-903": "src/b.py",       # healthy, same witness commit as the other two
    "E-904": "src/*.py",       # a wildcard scope (pathspec `src`)
}

#: A claim with no Code Scope, in a commit of its own: a whole-tree ask in the
#: same group would empty the union pathspec and hide the poisoned group below.
SCOPLESS_ID = "E-905"


def _fixture(prefix: str) -> pathlib.Path:
    repo = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _git(repo, "init", "-q")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("y = 1\n", encoding="utf-8")
    for record_id, scope in FIXTURE_SCOPES.items():
        _record(repo, record_id, scope)
    _commit(repo, "fixture: records and sources")
    (repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
    _commit(repo, "fixture: both sources move")
    _record(repo, SCOPLESS_ID, None)
    _commit(repo, "fixture: a claim with no scope")
    return repo


def _answers(fr, repo: pathlib.Path, keys) -> tuple[dict, dict]:
    """The warm row and the cold answers, each in its own read operation."""
    fr.reset_cache()
    with fr.batch(expect=len(keys) * 2):
        warm = fr.annotate_many(str(repo), list(keys))
    fr.reset_cache()
    cold = {key: fr.annotate(str(repo), key) for key in keys}
    return warm, cold


def _same(warm: dict, cold: dict, key: str) -> bool:
    """Equal verdict AND equal changed set — a coincidentally equal verdict is not parity."""
    a, b = warm.get(key) or {}, cold.get(key) or {}
    return (a.get("verdict") == b.get("verdict")
            and sorted(a.get("changed") or []) == sorted(b.get("changed") or []))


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
        repo = _fixture("prefetch-parity-")
        keys = [*FIXTURE_SCOPES, SCOPLESS_ID]
        warm, cold = _answers(fr, repo, keys)

        # 1 — the `./` spelling.
        ok = _same(warm, cold, "E-901") and cold["E-901"]["verdict"] == fr.STALE
        add(PROBE_NAMES[0], ok,
            f"warm={warm['E-901']['verdict']} cold={cold['E-901']['verdict']} "
            f"changed={cold['E-901']['changed']}")

        # 2 — a healthy claim grouped with the non-repo-relative entry.
        ok = _same(warm, cold, "E-903") and cold["E-903"]["verdict"] == fr.STALE
        add(PROBE_NAMES[1], ok,
            f"warm={warm['E-903']['verdict']} cold={cold['E-903']['verdict']} "
            f"changed={cold['E-903']['changed']}")

        # 3 — that entry covers nothing, so this claim has nothing to stale: the
        #     answer is CURRENT both ways, never the UNKNOWN a failed pathspec made.
        ok = _same(warm, cold, "E-902") and cold["E-902"]["verdict"] == fr.CURRENT
        add(PROBE_NAMES[2], ok,
            f"warm={warm['E-902']['verdict']} cold={cold['E-902']['verdict']}")

        # 4 — the spelling is the owner's, and git is never handed an entry it
        #     would refuse wholesale.
        dotted = fr._scope_pathspec("./src/a.py")
        absolute = fr._scope_pathspec("/src/a.py")
        add(PROBE_NAMES[3], dotted == ["src/a.py"] and absolute == [],
            f"'./src/a.py' -> {dotted}; '/src/a.py' -> {absolute}")

        # 5 — a wildcard scope.
        ok = _same(warm, cold, "E-904")
        add(PROBE_NAMES[4], ok,
            f"warm={warm['E-904']['verdict']} cold={cold['E-904']['verdict']} "
            f"pathspec={fr._scope_pathspec('src/*.py')}")

        # 7 — a claim with no scope.
        ok = _same(warm, cold, SCOPLESS_ID)
        add(PROBE_NAMES[6], ok,
            f"warm={warm[SCOPLESS_ID]['verdict']} cold={cold[SCOPLESS_ID]['verdict']}")

        # 6 — an UNCOMMITTED edit in scope: the dirty set is appended on both paths.
        (repo / "src" / "b.py").write_text("y = 3\n", encoding="utf-8")
        warm_dirty, cold_dirty = _answers(fr, repo, ["E-903"])
        ok = (_same(warm_dirty, cold_dirty, "E-903")
              and cold_dirty["E-903"]["verdict"] == fr.STALE)
        add(PROBE_NAMES[5], ok,
            f"warm={warm_dirty['E-903']['verdict']} cold={cold_dirty['E-903']['verdict']} "
            f"changed={cold_dirty['E-903']['changed']}")
    except Exception as exc:
        message = f"fixture failed: {type(exc).__name__}: {exc}"
        for name in PROBE_NAMES[:7]:
            results.append({"check": name, "ok": False, "detail": message,
                            "impl": "product"})
    finally:
        if repo is not None:
            shutil.rmtree(repo, ignore_errors=True)

    # 8 — the live corpus: the same question, asked warm and cold.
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
    no history `derived_witness` answers None for every claim and the corpus probe
    would compare two empty rows. The archive is committed once — the identity is
    irrelevant to parity, only that an anchor exists.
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
        temp = tempfile.mkdtemp(prefix="prefetch-parity-base-")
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
    print(f"prefetch_parity_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
