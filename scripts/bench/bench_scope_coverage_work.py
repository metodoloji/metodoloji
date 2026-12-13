#!/usr/bin/env python3
"""The coverage mirror does the work its question needs — no more (E-287).

    python3 scripts/bench/bench_scope_coverage_work.py --samples docs/experiments/E-287/raw/samples.jsonl
    python3 scripts/bench/bench_scope_coverage_work.py --broken   # rule-7 control

The mirror answers one union question: "does SOME genuine approval cover each
edited code path?" It had two ways of paying for answers nobody asked for.

  * It verified every record that declares a scope, on every commit, before
    knowing whether any of them could cover an edited file. On this tree
    (2026-12-13) that is 264 verifications and 0.60s to answer a question about
    ZERO files, because in the dogfood repo the plugin's own trees are the free
    zone and nothing under them needs a scope.
  * The matcher memoised the glob PARSE (`_glob_regex`, E-140) but every
    comparison asked the interpreter's 512-entry pattern cache to compile the
    string. This corpus' 264 scopes carry 868 distinct globs, so one check
    compiled all of them — 0.34s of a 0.76s profile (45%).

Both repairs are the same rule: the work follows the question. A record whose
scope matches none of the edited paths cannot change a union answer, so its
token is not read; the compiled pattern is as pure as the parsed one, so it is
kept. Measured cold (`re.purge()` between runs, one gated edit on the live
tree): 0.753s -> 0.388s, and 0.60s -> 0.075s when no edited path needs a scope.

Closed set — eight probes, every branch of both rules:

  1. no gated edit path -> zero verifications, zero misses, ran=True
  2. a gated path no scope covers -> zero verifications, the miss reported
  3. a gated path one record covers -> that record verified, no other
  4. a forged record whose scope covers -> verified, excluded, still a miss
  5. each distinct glob compiles once across repeated matches
  6. both matchers (gate and engine) answer the same table (parity kept)
  7. the miss set equals the pre-fix rule's on a mixed edit set
  8. an unreadable tree (no repo) -> ([], False), never a false miss

The fixture is a throwaway git project the driver builds: a genuine approval
scoping `src/**`, a forged one (signed for `lib/**`, widened to `lib/**, src/**`
after signing), a non-code artifact path, and one uncovered code path. `--broken`
runs the same driver against `CONTROL_BASE`, which verifies every scoped record
and has no compiled-pattern memo: probes 1-5 fail for those reasons.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "scope_coverage_work_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "d5b2fb7"

TEST_KEY = "scope-coverage-work-key"
CLAIM = "fixture_metric >= 0.9"

COVERED = "src/app.py"          # E-001, genuine, scope src/**
FORGED = "lib/x.py"             # E-002, signed for lib/**, widened after
UNCOVERED = "zz/loose.py"       # no record scopes zz/
NONCODE = "docs/development/native/sprint-status.yaml"   # never needs a scope

PROBE_NAMES = (
    "no gated edit path -> zero verifications, zero misses",
    "a gated path no scope covers -> zero verifications, the miss reported",
    "a gated path one record covers -> that record only is verified",
    "a forged record whose scope covers -> excluded, still a miss",
    "each distinct glob compiles once across repeated matches",
    "the gate and the engine matchers answer the same table",
    "the miss set equals the pre-fix rule's on a mixed set",
    "an unreadable tree -> ([], False)",
)


def _git(root: pathlib.Path, *args: str) -> None:
    env = dict(os.environ, METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="bench", GIT_AUTHOR_EMAIL="b@x.invalid",
               GIT_COMMITTER_NAME="bench", GIT_COMMITTER_EMAIL="b@x.invalid")
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _record_body(did: str, scope: str, token: str) -> str:
    return (
        f"## Experiment: {did} — fixture\n"
        "- **Status:** completed\n"
        "- **Theory:** hermetic scope-coverage fixture\n"
        f'- **Hypothesis:** H-001: "{CLAIM}"\n'
        f"- **Measurement Metrics:** {CLAIM}\n"
        "- **Experiment Design:** test fixture\n"
        f"- **Code Scope:** {scope}\n"
        "- **Measurement Command:** run fixture\n"
        "- **Raw Results:** measured=1.0; n=40\n"
        "- **Uncertainty:** none (adequate)\n"
        "- **Metric:** consistent\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {token}\n'
        "- **Next Step:** Proceed to Code\n"
    )


def _write_record(gate_mod, path: pathlib.Path, did: str, scope: str,
                  *, wide_scope: str | None = None) -> None:
    tok = gate_mod.gate_token(CLAIM, 1.0, did, TEST_KEY.encode("utf-8"),
                              "run fixture", scope)
    text = _record_body(did, scope, tok)
    if wide_scope is not None:
        text = text.replace(f"- **Code Scope:** {scope}",
                            f"- **Code Scope:** {wide_scope}")
    path.write_text(text, encoding="utf-8")


def _build_project(root: pathlib.Path, gate_mod) -> pathlib.Path:
    for sub in ("src", "lib", "docs/experiments"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "baseline")
    exp = root / "docs" / "experiments"
    _write_record(gate_mod, exp / "E-001.md", "E-001", "src/**")
    _write_record(gate_mod, exp / "E-002.md", "E-002", "lib/**",
                  wide_scope="lib/**, tools/**")  # forged: widened after signing
    return root


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    gate_scripts = root / "skills" / "research-experiment" / "scripts"
    if not (engine / "modules" / "guard.py").is_file():
        raise RuntimeError(f"no guard module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.modules.pop("run_experiment", None)
    for path in (str(engine), str(gate_scripts)):
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    import modules.guard as guard  # noqa: PLC0415 — the tree under test
    import modules.freshness as freshness  # noqa: PLC0415
    import run_experiment as gate_mod  # noqa: PLC0415
    guard._load_gate()
    return guard, gate_mod, freshness


def _reset(guard, gate_mod, freshness) -> None:
    """A cold mirror: every per-call cache dropped, as a new hook process has it."""
    re.purge()
    guard._VERIFY_CACHE.clear()
    guard._cached_scope.cache_clear()
    freshness.reset_cache()
    for module in (gate_mod, freshness):
        for name in ("_compiled_glob", "compiled_glob"):
            fn = getattr(module, name, None)
            if fn is not None and hasattr(fn, "cache_clear"):
                fn.cache_clear()


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        guard, gate_mod, freshness = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's engine: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    os.environ["METODOLOJI_GATE_KEY"] = TEST_KEY
    with tempfile.TemporaryDirectory(prefix="scope-work-") as td:
        project = _build_project(pathlib.Path(td) / "project", gate_mod)

        def run(*edited: str) -> tuple[list[str], bool, list[str]]:
            """Place exactly `edited` as untracked files, then run the mirror."""
            for rel in (COVERED, FORGED, UNCOVERED, NONCODE):
                target = project / rel
                if target.exists():
                    target.unlink()
            for rel in edited:
                target = project / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("# probe\n", encoding="utf-8")
            _reset(guard, gate_mod, freshness)
            seen: list[str] = []
            original = gate_mod.verify

            def spy(path, *a, **k):
                seen.append(pathlib.Path(path).stem)
                return original(path, *a, **k)

            gate_mod.verify = spy
            try:
                misses, ran = guard._check_scope_coverage(str(project))
            finally:
                gate_mod.verify = original
            return misses, ran, seen

        # --- 1. no gated edit path -------------------------------------------
        misses, ran, seen = run(NONCODE)
        add(PROBE_NAMES[0], ran is True and not misses and not seen,
            f"ran={ran} misses={misses} verifications={len(seen)}")

        # --- 2. a gated path no scope covers ---------------------------------
        misses, ran, seen = run(UNCOVERED)
        add(PROBE_NAMES[1], UNCOVERED in misses and not seen,
            f"misses={misses} verifications={len(seen)}")

        # --- 3. a gated path one record covers -------------------------------
        misses, ran, seen = run(COVERED)
        add(PROBE_NAMES[2], not misses and seen == ["E-001"],
            f"misses={misses} verified={seen} (expected ['E-001'])")

        # --- 4. a forged record whose scope covers ---------------------------
        misses, ran, seen = run(FORGED)
        add(PROBE_NAMES[3], FORGED in misses and "E-002" in seen,
            f"misses={misses} verified={seen}")

        # --- 5. each distinct glob compiles once -----------------------------
        compiled = getattr(gate_mod, "_compiled_glob", None)
        if compiled is None:
            add(PROBE_NAMES[4], False, "the tree has no compiled-pattern memo")
        else:
            _reset(guard, gate_mod, freshness)
            patterns = ["src/**", "lib/*.py", "**/deep/*.py", "a?c.py"]
            for _ in range(20):
                for pat in patterns:
                    gate_mod.scope_matches(pat, "src/a/b.py")
            info = compiled.cache_info()
            add(PROBE_NAMES[4], info.misses == len(patterns),
                f"{info.misses} compile(s) for {len(patterns)} distinct glob(s), "
                f"{info.hits} hit(s)")

        # --- 6. the two matchers agree ---------------------------------------
        table = ["src/**", "lib/*.py", "docs/*.md", "**/*.py", "a?c.py",
                 ".github/workflows/**", "hooks/engine/modules/*.py", "zz/**"]
        targets = ["src/a.py", "src/deep/b.py", "docs/x.md", "abc.py", "axc.py",
                   ".github/workflows/ci.yml", "hooks/engine/modules/guard.py",
                   "other/c.py", ".gitignore"]
        disagreements = [(pat, tgt)
                         for pat in table for tgt in targets
                         if gate_mod.scope_matches(pat, tgt)
                         != freshness.scope_matches(pat, tgt)]
        add(PROBE_NAMES[5], not disagreements,
            f"{len(disagreements)} disagreement(s)"
            + (f", first={disagreements[0]}" if disagreements else ""))

        # --- 7. the miss set is the rule's ------------------------------------
        misses, ran, seen = run(COVERED, FORGED, UNCOVERED)
        add(PROBE_NAMES[6], set(misses) == {FORGED, UNCOVERED},
            f"misses={sorted(misses)} expected={sorted([FORGED, UNCOVERED])}")

        # --- 8. an unreadable tree -------------------------------------------
        bare = pathlib.Path(td) / "bare"
        bare.mkdir()
        add(PROBE_NAMES[7], guard._check_scope_coverage(str(bare)) == ([], False),
            "a tree without a repo answers ([], False)")
    return results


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
        temp = tempfile.mkdtemp(prefix="scope-work-base-")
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
    print(f"scope_coverage_work_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
