#!/usr/bin/env python3
"""One owner for what a Code Scope / Plan entry means (E-291).

    python3 scripts/bench/bench_scope_owner.py --samples docs/experiments/E-291/raw/samples.jsonl
    python3 scripts/bench/bench_scope_owner.py --broken   # rule-7 control

Three readers answered "does this entry cover this path?" and each carried its own
copy of the answer: `run_experiment.scope_matches` (the gate's, authority for a
Code Scope), `freshness.scope_matches` (the read path, copied so it never pays a
gate import) and `plan.compile_plan` / `plan_match` (the plan layer's). The glob
dialect — one `*` segment, `**` any depth, `?` one char, backslash
normalization — was written out three times.

Measured 2026-12-13 over a 17 x 10 pattern/target probe, the copies did not agree
on 5 pairs, and the reason was a spelling, not a policy:

  * `./` on the ENTRY — `./src/a.py` and `./src/**` — was stripped from the
    TARGET by every reader but from the entry only by the gate. The freshness
    plane and the plan layer refused a file the gate had just approved.

The dialect now lives once in `hooks/engine/modules/scopeglob.py`; each reader
keeps its own memoised compile so the benches that read its cost counters still
see that surface's traffic.

The gate also gains the literal fast path E-290 gave the read path. Over the
live corpus (268 scopes x 1,426 tracked files) the gate used to compile one
regex PER COMPARISON: 1,864,107 compilations and 1,864,107 evaluations, of which
1,814,833 (97.4%) were string equality between two literal paths. It now compiles
one pattern per DISTINCT GLOB — 15 — and evaluates 49,274 times.

The claim is the count and the agreement, not wall time (E-280): a sweep whose
answer is a union is dominated by how many scopes a file matches, and the host
was under load 4.0 while these numbers were taken.

Closed set — eight probes:

  1. the three readers delegate to one owner (identity, not resemblance)
  2. the shared dialect is byte-identical to the pre-fix reference for every
     entry in the corpus
  3. `./` on the ENTRY resolves the same file for both scope readers (the drift)
  4. a literal-only scope in the gate compiles no pattern at all
  5. the gate compiles one pattern per distinct glob over the live corpus (15),
     not one per comparison (1.86M)
  6. the gate's answer over every tracked file equals the pre-fix rule's answer
  7. a non-ASCII pair keeps the compiled owner's answer (E-290's guard)
  8. case policy is named, not inherited: a scope is case-insensitive and a plan
     literal is exact

`--broken` runs the same probes against `CONTROL_BASE` (the E-290 commit, before
this owner existed): probes 1, 2, 3, 4, 5, 6 and 8 fail there.

The metric is `scope_owner_rate`. `_scope` is in the gate's stem vocabulary, so
a name like `literal_scope_rate` is stemmed twice and MISMATCHes a passing bench
(E-290); `scope_owner` survives both stempls unchanged.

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
THRESHOLD = "scope_owner_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "4b2ccff"

PROBE_NAMES = (
    "the three readers delegate to one owner",
    "the shared dialect is byte-identical to the pre-fix reference",
    "`./` on the entry names the same file for both scope readers",
    "a literal-only scope in the gate compiles no pattern",
    "the gate compiles one pattern per distinct glob",
    "the gate answers every tracked file as the pre-fix rule did",
    "a non-ASCII pair keeps the compiled owner's answer",
    "case policy is named: a scope is insensitive, a plan literal exact",
)


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    """(gate module, freshness module, plan module) from the tree under test."""
    engine = root / "hooks" / "engine"
    gate_dir = root / "skills" / "research-experiment" / "scripts"
    for path in (str(engine), str(gate_dir)):
        if path in sys.path:
            sys.path.remove(path)
    _reset_modules()
    sys.path.insert(0, str(engine))
    sys.path.insert(0, str(gate_dir))
    import run_experiment as gate  # noqa: PLC0415
    import modules.freshness as freshness  # noqa: PLC0415
    import modules.plan as plan_mod  # noqa: PLC0415
    return gate, freshness, plan_mod


def _corpus(root: pathlib.Path) -> tuple[list[str], list[str]]:
    """(scope entries, tracked files) from the tree — no fixed stand-in."""
    entries: set[str] = set()
    for rec in sorted((root / "docs" / "experiments").glob("*.md")):
        if rec.name == "_template.md":
            continue
        text = rec.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if line.strip().lower().startswith("- **code scope:**"):
                value = line.split(":**", 1)[-1].strip()
                entries.update(e for e in value.replace(",", " ").split() if e)
                break
    # The tracked set is always READ FROM ROOT (the repo), even when the code
    # under test is a `git archive` of an older commit: the control must run the
    # old matcher over the same population, or probe 5 compares two corpora and
    # its count means nothing.
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files"],
                         capture_output=True, stdin=subprocess.DEVNULL, text=True,
                         timeout=120)
    files = [f for f in out.stdout.splitlines() if f]
    if not entries:
        entries = {"src/app.py", "src/**", "docs/?.md", "a/b[1].py"}
    if not files:
        files = ["README.md", "src/app.py", "src/deep/app.py", "docs/a.md"]
    return sorted(entries), files


def _literal(entry: str) -> bool:
    return "*" not in entry and "?" not in entry


def _old_rule(gate, gate_patterns, scope: str, target: str) -> bool:
    """The gate's pre-E-291 matcher: compile each entry, normalize target only."""
    if not scope or not target:
        return False
    stripped = target.replace("\\", "/")
    while stripped.startswith("./"):
        stripped = stripped[2:]
    return any(gate._compiled_glob(pat).fullmatch(stripped)
               for pat in gate_patterns(scope))


def _count_compiles(gate, fn) -> tuple[int, int, object]:
    """Run `fn`; return (compiles, evaluations, answer) on the gate's own memo."""
    gate._compiled_glob.cache_clear()
    gate._glob_regex.cache_clear()
    gate._scope_patterns.cache_clear()
    before = gate._compiled_glob.cache_info().misses
    answer = fn()
    info = gate._compiled_glob.cache_info()
    return info.misses - before, info.hits + info.misses, answer


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        gate, fr, plan_mod = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's readers: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    owner = getattr(sys.modules.get("modules"), "scopeglob", None) or \
        sys.modules.get("modules.scopeglob")

    # 1 — one owner, by identity.
    if owner is None:
        add(PROBE_NAMES[0], False, "no modules.scopeglob in the tree")
    else:
        checks = {
            "gate strip": gate._strip_dot_prefix is owner.normalize,
            "fresh strip": fr._strip_dot_prefix is owner.normalize,
            "plan strip": plan_mod._strip_dot_prefix is owner.normalize,
        }
        gate_src = getattr(gate, "glob_to_regex", None)
        checks["gate dialect"] = gate_src is not None and \
            gate_src("a/**/b?.py") == owner.glob_to_regex("a/**/b?.py")
        checks["plan dialect"] = plan_mod._glob_to_regex is not None and \
            plan_mod._glob_to_regex("a/**/b?.py") == owner.glob_to_regex("a/**/b?.py")
        bad = [k for k, v in checks.items() if not v]
        add(PROBE_NAMES[0], not bad, f"{len(checks)} delegation(s), not delegating={bad}")

    entries, files = _corpus(root)

    # 2 — the dialect source is unchanged for every corpus entry.
    reference = getattr(gate, "_glob_to_regex_reference", None)
    if reference is None or owner is None:
        add(PROBE_NAMES[1], False,
            "no uncached pre-fix reference in the tree to compare against")
    else:
        diffs = [e for e in entries if owner.glob_to_regex(e) != reference(e)]
        add(PROBE_NAMES[1], not diffs,
            f"{len(entries)} corpus entr(y/ies), {len(diffs)} source difference(s)"
            + (f"; first {diffs[0]!r}" if diffs else ""))

    # 3 — `./` on the ENTRY (the drift that motivated the owner).
    cases = [
        ("./src/a.py", "src/a.py"),
        ("./src/**", "src/a.py"),
        ("./src/**", "src/deep/b.py"),
        ("src/**", "./src/a.py"),
    ]
    bad = [f"{p!r} vs {t!r}" for p, t in cases
           if not (gate.scope_matches(p, t) and fr.scope_matches(p, t))]
    add(PROBE_NAMES[2], not bad,
        f"{len(cases)} pair(s), refused by a reader={bad}")

    # 4 — a literal-only scope compiles nothing in the GATE.
    compiles, evaluations, matched = _count_compiles(
        gate, lambda: gate.scope_matches(
            "hooks/engine/modules/freshness.py, README.md, docs/experiments/E-290.md",
            "README.md"))
    add(PROBE_NAMES[3], compiles == 0 and matched is True,
        f"compiled={compiles} evaluated={evaluations} matched={matched}")

    # 5 — one compile per distinct glob over the live corpus.
    scopes = [e for e in entries if e]
    globs = {e for e in scopes if not _literal(e)}

    def sweep():
        covered = 0
        for target in files:
            for entry in scopes:
                if gate.scope_matches(entry, target):
                    covered += 1
                    break
        return covered

    compiles, evaluations, covered = _count_compiles(gate, sweep)
    add(PROBE_NAMES[4],
        compiles == len(globs) and compiles > 0 and evaluations > compiles,
        f"compiled={compiles} distinct_globs={len(globs)} "
        f"evaluations={evaluations} files={len(files)} covered={covered}")

    # 6 — the sweep's answer equals the pre-fix rule's answer, every file.
    diffs = 0
    first = ""
    for target in files:
        for entry in scopes:
            if gate.scope_matches(entry, target) != _old_rule(
                    gate, gate._scope_patterns, entry, target):
                diffs += 1
                if not first:
                    first = f"{entry!r} vs {target!r}"
    add(PROBE_NAMES[5], diffs == 0,
        f"{len(scopes)} entries x {len(files)} files = "
        f"{len(scopes) * len(files)} pair(s), {diffs} difference(s)"
        + (f"; first {first}" if first else ""))

    # 7 — the non-ASCII guard: same answer as the compiled owner gives.
    dotted = gate.scope_matches("docs/i.md", "docs/İ.md")
    plain = gate.scope_matches("docs/i.md", "docs/i.md")
    oracle = _old_rule(gate, gate._scope_patterns, "docs/i.md", "docs/İ.md")
    add(PROBE_NAMES[6], dotted == oracle and plain is True,
        f"İ_match={dotted} oracle={oracle} plain={plain}")

    # 8 — case policy is named at the call site, not left to a copy.
    scope_insensitive = gate.scope_matches("README.md", "readme.md") is True
    plan_exact = plan_mod.plan_match(
        {"planned_exact": {plan_mod._strip_dot_prefix("README.md")},
         "planned_patterns": []}, "readme.md") is False
    add(PROBE_NAMES[7], scope_insensitive and plan_exact,
        f"scope_insensitive={scope_insensitive} plan_exact={plan_exact}")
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
        temp = tempfile.mkdtemp(prefix="scope-owner-base-")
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
    print(f"scope_owner_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
