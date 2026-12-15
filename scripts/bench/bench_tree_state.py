#!/usr/bin/env python3
"""bench_tree_state — does a witness digest name the CODE, or only the file names?

    python3 scripts/bench/bench_tree_state.py --samples docs/experiments/E-298/raw/samples.jsonl
    python3 scripts/bench/bench_tree_state.py --broken   # rule-7 control

A record's Witness line carries a digest of the dirty work tree it was measured
on, and `classify` compares it against the tree NOW. The digest used to hash the
sorted porcelain PATH SET — so it answered "which files are dirty" and was read
as "is the code the same as when we measured". Measured on a fixture
(2026-12-15), two false CURRENTs followed:

    measure at HEAD with src/a.py dirty (v2)      witness tree = D
    edit src/a.py again            (v3)           digest(D) == D  -> CURRENT
    discard the edits              (clean tree)   digest(clean) != D -> CURRENT

The first hands back a claim whose evidence is about different bytes; the second
hands back a claim whose evidence is about a tree state that no longer exists.
Both read "code state unchanged since the witness", the one verdict a freshness
plane must never invent (E-052).

The digest now hashes each dirty path WITH its bytes (a per-path sha256 of the
files themselves, so the cost follows the change and not the repository), keeps
the free zones out (E-174: scratch is not code a claim authorizes), and carries
a scheme marker so a digest written before this repair is never compared against
one it cannot mean.

Closed set — nine probes:

  1. the digest changes when the CONTENT of an already-dirty path changes
  2. that second edit reads STALE, naming the path
  3. a change to an untracked file's content reads STALE too
  4. discarding the measured edits reads STALE (nothing in scope is dirty, but
     the measured state is gone) with no path named
  5. re-asking with the tree untouched reads CURRENT (the repair must not stale
     a claim that is still exactly what was measured)
  6. a claim measured on a clean tree that is still clean reads CURRENT
  7. a free-zone edit neither changes the digest nor stales the claim
  8. a bare path-set digest from before this repair is not compared as content
     (an old record on a clean tree stays CURRENT — the migration hazard)
  9. warm == cold for probe 2's ask (the stored digest must decide the same way
     inside a batch as outside it)
 10. a scope-narrowed digest ignores a dirty path the claim does not cover (a
     digest over the whole tree answered "your state is gone" for it, which
     `bench_freshness` scenario B caught on a claim scoping lib/** while only
     src/** was dirty)

`--broken` runs the same probes against CONTROL_BASE, whose digest is the path
set: probes 1, 2, 3, 4 and 9 fail there, and the answer-shaped probes (5-8) pass
on both arms — the correct shape for a repair that must only remove false
CURRENTs.

The metric is `tree_state_rate`. `_rate` is stripped once by the gate's stem
vocabulary, so `tree_state` survives unchanged.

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
THRESHOLD = "tree_state_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "35a9855"

PROBE_NAMES = (
    "the digest changes when an already-dirty file's content changes",
    "that second edit reads STALE, naming the path",
    "an untracked file's content change reads STALE",
    "discarding the measured edits reads STALE, naming nothing",
    "an untouched dirty tree still reads CURRENT",
    "a clean tree measured clean reads CURRENT",
    "a free-zone edit neither moves the digest nor the verdict",
    "a pre-repair path-set digest is not compared as content",
    "warm == cold for the second-edit ask",
    "a dirty path outside the claim's scope does not move its digest",
)

#: A digest written by the pre-E-298 scheme: a bare path-set hash.
LEGACY_TREE = "4cb4854bf9d4ea6b"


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


def _fixture(prefix: str) -> pathlib.Path:
    repo = pathlib.Path(tempfile.mkdtemp(prefix=prefix))
    _git(repo, "init", "-q")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "scratch").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "a.py").write_text("v1\n", encoding="utf-8")
    (repo / "src" / "keep.py").write_text("k\n", encoding="utf-8")
    record = repo / "docs" / "experiments" / "E-900.md"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("## Experiment: E-900 — bench fixture\n\n"
                      "- **Status:** completed\n- **Code Scope:** src/**\n",
                      encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=bench@example.invalid",
         "-c", "user.name=bench", "commit", "-q", "-m", "fixture")
    return repo


def _write(repo: pathlib.Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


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
        repo = _fixture("tree-state-")
        spot = str(repo)
        head = fr.head(spot)

        # --- 1, 2, 5, 9: content of an already-dirty path -------------------
        _write(repo, "src/a.py", "v2\n")
        witness = fr.witness_of(spot, scope="src/**")
        first = witness["tree"]

        fr.reset_cache()
        same = fr.annotate(spot, "E-900", stored={"commit": head, "tree": first})
        add(PROBE_NAMES[4], same["verdict"] == fr.CURRENT,
            f"verdict={same['verdict']} reason={same['reason']}")

        _write(repo, "src/a.py", "v3\n")
        fr.reset_cache()
        moved = fr.witness_of(spot, scope="src/**")["tree"]
        add(PROBE_NAMES[0], moved != first, f"digest v2={first} v3={moved}")

        fr.reset_cache()
        second = fr.annotate(spot, "E-900", stored={"commit": head, "tree": first})
        add(PROBE_NAMES[1],
            second["verdict"] == fr.STALE and second["changed"] == ["src/a.py"],
            f"verdict={second['verdict']} changed={second['changed']} "
            f"reason={second['reason']}")

        fr.reset_cache()
        with fr.batch(expect=4):
            warm = fr.classify(spot, commit=head, scope="src/**", tree=first)
            warm_again = fr.classify(spot, commit=head, scope="src/**", tree=first)
        add(PROBE_NAMES[8],
            warm[0] == warm_again[0] == second["verdict"],
            f"warm={warm[0]}/{warm_again[0]} cold={second['verdict']}")

        # --- 4: the measured edits are discarded ----------------------------
        _write(repo, "src/a.py", "v1\n")
        fr.reset_cache()
        gone = fr.annotate(spot, "E-900", stored={"commit": head, "tree": first})
        add(PROBE_NAMES[3],
            gone["verdict"] == fr.STALE and not gone["changed"],
            f"verdict={gone['verdict']} changed={gone['changed']} "
            f"reason={gone['reason']}")

        # --- 6: measured clean, still clean ---------------------------------
        fr.reset_cache()
        clean = fr.witness_of(spot, scope="src/**")
        fr.reset_cache()
        add(PROBE_NAMES[5],
            fr.classify(spot, commit=head, scope="src/**",
                        tree=clean["tree"])[0] == fr.CURRENT,
            f"digest={clean['tree']}")

        # --- 10: a dirty path outside the claim's scope --------------------
        fr.reset_cache()
        narrow_before = fr.witness_of(spot, scope="lib/**")
        _write(repo, "src/aged.py", "outside\n")
        fr.reset_cache()
        narrow_after = fr.witness_of(spot, scope="lib/**")
        add(PROBE_NAMES[9],
            narrow_after["tree"] == narrow_before["tree"],
            f"digest before={narrow_before['tree']} after={narrow_after['tree']} "
            f"while src/aged.py is dirty")
        (repo / "src" / "aged.py").unlink()
        fr.reset_cache()

        # --- 8: a digest from before this repair, on the clean tree --------
        fr.reset_cache()
        legacy = fr.classify(spot, commit=head, scope="src/**", tree=LEGACY_TREE)
        add(PROBE_NAMES[7], legacy[0] == fr.CURRENT,
            f"verdict={legacy[0]} reason={legacy[1].get('reason')}")

        # --- 3: an untracked file's content ---------------------------------
        _write(repo, "src/new.py", "x\n")
        fr.reset_cache()
        untracked_first = fr.witness_of(spot, scope="src/**")["tree"]
        _write(repo, "src/new.py", "y\n")
        fr.reset_cache()
        untracked = fr.annotate(spot, "E-900",
                                stored={"commit": head, "tree": untracked_first})
        add(PROBE_NAMES[2],
            untracked["verdict"] == fr.STALE
            and untracked["changed"] == ["src/new.py"],
            f"verdict={untracked['verdict']} changed={untracked['changed']}")

        # --- 7: a free zone is not code a claim authorizes ------------------
        fr.reset_cache()
        before_free = fr.witness_of(spot, scope="src/**")
        _write(repo, "scratch/notes.txt", "prototype\n")
        fr.reset_cache()
        after_free = fr.witness_of(spot, scope="src/**")
        free_verdict = fr.annotate(spot, "E-900",
                                   stored={"commit": head, "tree": before_free["tree"]})
        add(PROBE_NAMES[6],
            after_free["tree"] == before_free["tree"]
            and free_verdict["verdict"] == fr.CURRENT,
            f"digest before={before_free['tree']} after={after_free['tree']} "
            f"verdict={free_verdict['verdict']}")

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
        temp = tempfile.mkdtemp(prefix="tree-state-base-")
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
    print(f"tree_state_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
