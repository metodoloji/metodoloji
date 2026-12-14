#!/usr/bin/env python3
"""A scope entry that names one path is matched, not compiled (E-290).

    python3 scripts/bench/bench_literal_scope_match.py --samples docs/experiments/E-290/raw/samples.jsonl
    python3 scripts/bench/bench_literal_scope_match.py --broken   # rule-7 control

`freshness.scope_matches` decides whether a changed file falls inside a record's
`Code Scope`. Every scope entry went through `compiled_glob` — a regex compile —
to answer what is, for almost every entry, exact string equality. On this tree
(2026-12-13) 845 of the 860 distinct scope entries carry no `*` and no `?`: they
are literal file paths. One commit row therefore compiled 410 regexes (65ms of
compilation for 826 patterns, measured) and ran 12,569 `fullmatch` calls to test
literal paths for equality.

The matcher now names the two cases. A literal entry is answered by comparison;
a glob keeps its compiled form. They are ONE matcher, not two semantics:
`_literal_matches` returns the regex owner's answer only where comparison is
provably equivalent — ASCII-only on both sides — and returns None (meaning
"defer to `compiled_glob`") otherwise. That guard is load-bearing: `re.IGNORECASE`
folds `İ`/`i` and `ı`/`I`, which `str.lower()` does not, so comparing a
non-ASCII pair would silently change what a scope means.

Parity is the safety net, not the claim: over this tree's whole pattern space
(860 patterns × 301 targets = 258,860 pairs) the new matcher agrees with the
pre-fix rule on every pair — and a manual pass over every tracked file
(`git ls-files`, 1,233,240 pairs) agreed on every pair too. The claim is the
count: a literal-only scope compiles
NOTHING, and the commit row's compiles fall from 410 to 15 (exactly the distinct
globs it still has to compile). Wall time is reported, not claimed (E-280).

Closed set — eight probes:

  1. a literal-only scope compiles nothing and matches itself
  2. a mixed scope compiles exactly its glob entries (3 literals + 2 globs → 2)
  3. a literal names exactly one path — it does not match a child path
  4. an ASCII literal matches case-insensitively, as the regex owner does
  5. a non-ASCII pair defers to the regex owner and keeps that owner's answer
  6. globs keep their meaning: `*` one segment, `**` any depth, `?` one char
  7. parity with the pre-fix rule over the tree's whole pattern space
  8. `is_literal_pattern` names the class and follows the pattern language

The driver imports the tree's own freshness module. `--broken` runs the same
probes against `CONTROL_BASE`, whose matcher compiles every entry and has no
`is_literal_pattern`: probes 1, 2 and 8 fail there.

The metric is `literal_match_rate`, NOT `literal_scope_rate`: the gate stems
metric names by stripping a suffix vocabulary that includes `_scope`, so a name
ending in `_scope` is stripped twice and the measured stem (`literal`) stops
matching the claimed one (`literal_scope`) — a MISMATCH advisory from a bench
whose every probe passed.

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
THRESHOLD = "literal_match_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "623efa7"

PROBE_NAMES = (
    "a literal-only scope compiles nothing and matches itself",
    "a mixed scope compiles exactly its glob entries",
    "a literal names exactly one path, never a child path",
    "an ASCII literal matches case-insensitively",
    "a non-ASCII pair defers to the regex owner",
    "globs keep their meaning for `*`, `**` and `?`",
    "parity with the pre-fix rule over the tree's pattern space",
    "`is_literal_pattern` follows the pattern language",
)

#: Targets the parity probe compares against. Fixed, so the population does not
#: drift with the tree; the tree contributes its own record paths on top.
EXTRA_TARGETS = (
    "README.md", "readme.md", "README.MD", "./README.md",
    "src/app.py", "src/app.pyc", "src/mod/app.py", "srcx/app.py",
    "docs/İ.md", "docs/i.md", "docs/ı.md", "docs/I.md",
    "hooks/engine/modules/freshness.py",
    "hooks/engine/modules/sub/freshness.py",
    "a/b[1].py", "a/b1.py", "build/a/b/c.py", "build/x.py",
)


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "freshness.py").is_file():
        raise RuntimeError(f"no freshness module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    sys.path.insert(0, str(engine))
    import modules.freshness as freshness  # noqa: PLC0415 — the tree under test
    return freshness


def _compiles(fr, fn) -> tuple[int, object]:
    """Run `fn`, returning (freshly compiled patterns, its answer)."""
    fr.compiled_glob.cache_clear()
    fr.glob_to_regex.cache_clear()
    if hasattr(fr, "is_literal_pattern"):
        fr.is_literal_pattern.cache_clear()
    before = fr.compiled_glob.cache_info().misses
    answer = fn()
    return fr.compiled_glob.cache_info().misses - before, answer


def _old_rule(fr, scope: str, target: str) -> bool:
    """The pre-fix matcher, kept as the parity oracle (never the product path)."""
    if not scope or not target:
        return False
    stripped = fr._strip_dot_prefix(target)
    return any(fr.compiled_glob(pat).fullmatch(stripped)
               for pat in fr.parse_scope(scope))


def _population(fr, root: pathlib.Path) -> tuple[list[str], list[str]]:
    records = sorted((root / "docs" / "experiments").glob("*.md"))
    patterns: set[str] = set()
    targets: set[str] = set(EXTRA_TARGETS)
    for rec in records:
        if rec.name == "_template.md":
            continue
        text = rec.read_text(encoding="utf-8", errors="replace")
        scope = ""
        for line in text.splitlines():
            if line.strip().lower().startswith("- **code scope:**"):
                scope = line.split(":**", 1)[-1].strip()
                break
        patterns.update(fr.parse_scope(scope))
        targets.add(str(rec.relative_to(root)).replace("\\", "/"))
    if not patterns:
        # A tree with no records still has to exercise the rule: the fixed set
        # keeps the probe population non-empty rather than vacuously passing.
        patterns = {"src/app.py", "src/**", "hooks/engine/modules/*.py",
                    "a/b[1].py", "docs/?.md"}
    return sorted(patterns), sorted(targets)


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

    literal_scope = "hooks/engine/modules/freshness.py"
    compiled, matched = _compiles(
        fr, lambda: fr.scope_matches(literal_scope, "hooks/engine/modules/freshness.py"))
    add(PROBE_NAMES[0], compiled == 0 and matched is True,
        f"compiled={compiled} matched={matched}")

    mixed = ("hooks/engine/modules/freshness.py, docs/development/**/*.md, "
             "scripts/bench/*.py, README.md, src/app.py")
    compiled, _ = _compiles(
        fr, lambda: fr.scope_matches(mixed, "hooks/engine/modules/guard.py"))
    add(PROBE_NAMES[1], compiled == 2,
        f"compiled={compiled} for 3 literal + 2 glob entries")

    _n, (parent_only, child) = _compiles(
        fr, lambda: (fr.scope_matches("docs/development", "docs/development/IR-001.md"),
                     fr.scope_matches("docs/development", "docs/development")))
    add(PROBE_NAMES[2], parent_only is False and child is True,
        f"child_match={parent_only} self_match={child}")

    upper = fr.scope_matches("README.md", "readme.md")
    lower = fr.scope_matches("readme.md", "README.MD")
    oracle = (_old_rule(fr, "README.md", "readme.md")
              and _old_rule(fr, "readme.md", "README.MD"))
    add(PROBE_NAMES[3], upper is True and lower is True and oracle,
        f"upper={upper} lower={lower} oracle={oracle}")

    dotted = fr.scope_matches("docs/i.md", "docs/İ.md")
    plain = fr.scope_matches("docs/i.md", "docs/i.md")
    oracle = _old_rule(fr, "docs/i.md", "docs/İ.md")
    add(PROBE_NAMES[4], dotted == oracle and plain is True,
        f"İ_match={dotted} oracle={oracle} plain={plain}")

    star = fr.scope_matches("hooks/engine/*/freshness.py", "hooks/engine/modules/freshness.py")
    star_deep = fr.scope_matches("hooks/engine/*/freshness.py",
                                 "hooks/engine/a/b/freshness.py")
    dstar = fr.scope_matches("hooks/engine/**", "hooks/engine/a/b/freshness.py")
    qmark = fr.scope_matches("docs/?.md", "docs/a.md")
    qmark_two = fr.scope_matches("docs/?.md", "docs/ab.md")
    add(PROBE_NAMES[5],
        star is True and star_deep is False and dstar is True
        and qmark is True and qmark_two is False,
        f"*=({star},{star_deep}) **={dstar} ?=({qmark},{qmark_two})")

    patterns, targets = _population(fr, root)
    diffs = 0
    first = ""
    for pattern in patterns:
        for target in targets:
            if fr.scope_matches(pattern, target) != _old_rule(fr, pattern, target):
                diffs += 1
                if not first:
                    first = f"{pattern!r} vs {target!r}"
    add(PROBE_NAMES[6], diffs == 0,
        f"{len(patterns)} pattern(s) x {len(targets)} target(s) = "
        f"{len(patterns) * len(targets)} pair(s), {diffs} difference(s)"
        + (f"; first {first}" if first else ""))

    probe = getattr(fr, "is_literal_pattern", None)
    if probe is None:
        add(PROBE_NAMES[7], False,
            "the tree has no `is_literal_pattern` — every entry is treated as a glob")
    else:
        cases = {
            "hooks/engine/modules/freshness.py": True,
            "docs/development/IR-001.md": True,
            "a/b[1].py": True,          # `[` is escaped by the owner, so literal
            "docs/*.md": False,
            "docs/**": False,
            "docs/?.md": False,
        }
        wrong = [p for p, expected in cases.items() if probe(p) is not expected]
        add(PROBE_NAMES[7], not wrong,
            f"{len(cases)} case(s), wrong={wrong}")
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
        temp = tempfile.mkdtemp(prefix="literal-scope-base-")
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
    print(f"literal_match_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
