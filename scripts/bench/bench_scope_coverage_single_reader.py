#!/usr/bin/env python3
"""One approval's provenance and scope are read once, by the reader that owns them (E-286).

    python3 scripts/bench/bench_scope_coverage_single_reader.py --samples docs/experiments/E-286/raw/samples.jsonl
    python3 scripts/bench/bench_scope_coverage_single_reader.py --broken   # rule-7 control

Two questions about a record — "is its APPROVED genuine?" and "what does it
cover?" — have one owner each: `run_experiment.verify` (the HMAC/binding check)
and `run_experiment.record_scope` (the Code Scope field), both reached through
the engine's `guard._cached_verify`, which memoizes the pair by (mtime, size) for
the call. `guard._check_scope_coverage` re-implemented both instead of asking
them: it read and parsed every record itself (`record_fields(rec.read_text())`)
for the Decision/Scope filter, then ran an UNCACHED `gate_mod.verify()` that read
and parsed the same file four more times.

Measured on this tree 2026-12-13: one commit-time coverage check parsed the 279
records 985 times (3.53 per record); `verify()` alone called `record_fields(text)`
four times on the SAME text (main parse, `record_kind`, `record_kind_issue`,
`witness_commit`). `verify()` now parses once and passes that parse to those three
helpers, and the mirror asks `_cached_verify` instead of re-reading the record:
558 parses (2.00 per record — one in `verify`, one in `record_scope`, the floor
without threading the text through a third API) and no second reader of the
verdict. Live census over all 279 records: 0 differences in (genuine?, scope),
so no coverage answer moves.

Closed set — eight probes, every branch the mirror reads:

  1. a genuine approval's scope covers its file (baseline)
  2. a forged approval covers nothing (the scope was widened after signing)
  3. a non-APPROVED record covers nothing
  4. an ADVISORY (rc=2) approval covers — parity with §3b's `rc in (0, 2)`
  5. at most two field parses per record (the reader's floor; was 3.53)
  6. a verification `find_approved` already did is not repeated
  7. an edited record is verified again (the (mtime, size) key is the invalidation)
  8. the mirror's miss set is what the pre-fix rule reports on the same tree

Probes run the tree's OWN `guard` and `run_experiment` against a throwaway git
project the driver builds (four records: genuine, forged, undecided, advisory),
so no answer depends on this checkout's contents. `--broken` runs the same
driver against `CONTROL_BASE`, whose mirror reads and parses each record itself
and whose `verify` parses four times: probes 5 and 6 fail for that reason.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "single_reader_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "acf2e9f"

#: The hermetic test key the shipped guard fixture uses — never the real one.
TEST_KEY = "scope-single-reader-key"

CLAIM = "fixture_metric >= 0.9"

PROBE_NAMES = (
    "a genuine approval's scope covers its file",
    "a forged approval covers nothing",
    "a non-APPROVED record covers nothing",
    "an ADVISORY approval covers its file (parity with the audit)",
    "the mirror parses each record at most twice",
    "a verification find_approved already did is not repeated",
    "an edited record is verified again",
    "the mirror's miss set is the pre-fix rule's miss set",
)

#: Paths the fixture edits, each covered by exactly one record.
COVERED = "src/app.py"          # E-001 genuine, scope src/**
FORGED = "lib/x.py"             # E-002 genuine token, scope widened after signing
UNDECIDED = "app/main.py"       # E-003 carries no Decision
ADVISORY = "tools/t.py"         # E-004 APPROVED, small sample -> rc 2


def _git(root: pathlib.Path, *args: str) -> None:
    env = dict(os.environ,
               METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="bench", GIT_AUTHOR_EMAIL="b@x.invalid",
               GIT_COMMITTER_NAME="bench", GIT_COMMITTER_EMAIL="b@x.invalid")
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _record_text(did: str, scope: str, token: str, *, decision: bool = True,
                 uncertainty: str = "none (adequate)") -> str:
    """The record body, with `token` already in its Gate Evidence line."""
    lines = [
        f"## Experiment: {did} — fixture",
        "- **Status:** completed",
        "- **Theory:** hermetic scope-coverage fixture",
        f'- **Hypothesis:** H-001: "{CLAIM}"',
        f"- **Measurement Metrics:** {CLAIM}",
        "- **Experiment Design:** test fixture",
        f"- **Code Scope:** {scope}",
        "- **Measurement Command:** run fixture",
        "- **Raw Results:** measured=1.0; n=40",
        f"- **Uncertainty:** {uncertainty}",
        "- **Metric:** consistent",
    ]
    if decision:
        lines += [
            "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9",
            f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {token}',
        ]
    lines.append("- **Next Step:** Proceed to Code")
    return "\n".join(lines) + "\n"


def _write_record(gate_mod, path: pathlib.Path, did: str, scope: str, *,
                  decision: bool = True, uncertainty: str = "none (adequate)",
                  wide_scope: str | None = None) -> None:
    """Write an APPROVED record signed with TEST_KEY, optionally widened after.

    `wide_scope` rewrites the Code Scope AFTER the token is computed — the
    forged shape the mirror must not trust.
    """
    # Sign WITH the Measurement Command and the Code Scope: a scope-bound token
    # is what makes a post-approval widening a forgery (the probe below).
    tok = gate_mod.gate_token(CLAIM, 1.0, did, TEST_KEY.encode("utf-8"),
                              "run fixture", scope)
    text = _record_text(did, scope, tok, decision=decision,
                        uncertainty=uncertainty)
    if wide_scope is not None:
        text = text.replace(f"- **Code Scope:** {scope}",
                            f"- **Code Scope:** {wide_scope}")
    path.write_text(text, encoding="utf-8")


def _build_project(root: pathlib.Path, gate_mod) -> pathlib.Path:
    for sub in ("src", "lib", "app", "tools", "docs/experiments"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    (root / "src" / "app.py").write_text("# baseline\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "baseline")
    exp = root / "docs" / "experiments"
    _write_record(gate_mod, exp / "E-001.md", "E-001", "src/**")
    _write_record(gate_mod, exp / "E-002.md", "E-002", "lib/**",
                  wide_scope="lib/**, app/**")   # forged: widened after signing
    _write_record(gate_mod, exp / "E-003.md", "E-003", "app/**", decision=False)
    _write_record(gate_mod, exp / "E-004.md", "E-004", "tools/**",
                  uncertainty="small sample (n=3)")   # ADVISORY-BLOCK
    for rel in (COVERED, FORGED, UNDECIDED, ADVISORY):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# probe\n", encoding="utf-8")
    return root


def _load(root: pathlib.Path):
    """The tree's OWN engine modules, loaded fresh from `root`."""
    engine = root / "hooks" / "engine"
    gate_scripts = root / "skills" / "research-experiment" / "scripts"
    if not (engine / "modules" / "guard.py").is_file():
        raise RuntimeError(f"no guard module under {engine}")
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    sys.modules.pop("run_experiment", None)
    for path in (str(engine), str(gate_scripts)):
        if path not in sys.path:
            sys.path.insert(0, path)
    import modules.guard as guard  # noqa: PLC0415 — the tree under test
    import run_experiment as gate_mod  # noqa: PLC0415
    guard._load_gate()
    return guard, gate_mod


class _Counted:
    """Wrap one callable for the duration of a block and count its calls."""

    def __init__(self, owner, name):
        self.owner = owner
        self.name = name
        self.original = getattr(owner, name, None)
        self.available = self.original is not None
        self.n = 0

    def __enter__(self):
        if not self.available:
            return self
        original = self.original

        def wrapped(*a, **k):
            self.n += 1
            return original(*a, **k)
        setattr(self.owner, self.name, wrapped)
        return self

    def __exit__(self, *exc):
        if self.available:
            setattr(self.owner, self.name, self.original)
        return False


def _reset(guard) -> None:
    """Drop every per-call cache the mirror may consult."""
    cache = getattr(guard, "_VERIFY_CACHE", None)
    if cache is not None:
        cache.clear()
    scope_cache = getattr(guard, "_cached_scope", None)
    if scope_cache is not None and hasattr(scope_cache, "cache_clear"):
        scope_cache.cache_clear()
    try:
        from modules import freshness as fr  # noqa: PLC0415
        fr.reset_cache()
    except Exception:
        pass


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        guard, gate_mod = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's engine: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    os.environ["METODOLOJI_GATE_KEY"] = TEST_KEY
    with tempfile.TemporaryDirectory(prefix="scope-reader-") as td:
        project = _build_project(pathlib.Path(td) / "project", gate_mod)
        _reset(guard)
        misses, ran = guard._check_scope_coverage(str(project))
        recorded = set(misses)
        expected = {FORGED, UNDECIDED}

        add("a genuine approval's scope covers its file",
            ran is True and COVERED not in recorded,
            f"ran={ran} covered={COVERED in recorded}")
        add("a forged approval covers nothing",
            FORGED in recorded, f"missed={FORGED in recorded}")
        add("a non-APPROVED record covers nothing",
            UNDECIDED in recorded, f"missed={UNDECIDED in recorded}")
        add("an ADVISORY approval covers its file (parity with the audit)",
            ADVISORY not in recorded, f"covered={ADVISORY not in recorded}")

        # --- 5. at most two field parses per record --------------------------
        _reset(guard)
        with _Counted(gate_mod, "record_fields") as parses:
            guard._check_scope_coverage(str(project))
        records = len(list((project / "docs" / "experiments").glob("E-*.md")))
        add("the mirror parses each record at most twice",
            parses.n <= 2 * records,
            f"{parses.n} parse(s) for {records} record(s) "
            f"({parses.n / max(records, 1):.2f}/record)")

        # --- 6. a verification find_approved already did is not repeated -----
        _reset(guard)
        guard.find_approved(COVERED, root=str(project))
        seen: list[str] = []
        original_verify = gate_mod.verify

        def spy(path, *a, **k):
            seen.append(str(path))
            return original_verify(path, *a, **k)

        gate_mod.verify = spy
        try:
            guard._check_scope_coverage(str(project))
        finally:
            gate_mod.verify = original_verify
        repeated = [p for p in seen if pathlib.Path(p).stem == "E-001"]
        add("a verification find_approved already did is not repeated",
            not repeated,
            f"{len(seen)} verification(s) in the mirror, "
            f"{len(repeated)} of them re-doing E-001")

        # --- 7. an edited record is verified again ---------------------------
        _reset(guard)
        guard._check_scope_coverage(str(project))
        rec = project / "docs" / "experiments" / "E-001.md"
        rec.write_text(rec.read_text(encoding="utf-8").replace("src/**", "src/**"),
                       encoding="utf-8")
        # A same-content rewrite may keep (mtime, size); force a visible edit.
        rec.write_text(rec.read_text(encoding="utf-8") + "\n- **Note:** edited\n",
                       encoding="utf-8")
        with _Counted(gate_mod, "verify") as reverify:
            guard._check_scope_coverage(str(project))
        add("an edited record is verified again",
            reverify.n >= 1, f"{reverify.n} re-verification(s) after the edit")

        # --- 8. the miss set is the rule's miss set --------------------------
        add("the mirror's miss set is the pre-fix rule's miss set",
            recorded == expected,
            f"misses={sorted(recorded)} expected={sorted(expected)}")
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
        temp = tempfile.mkdtemp(prefix="scope-reader-base-")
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
    print(f"single_reader_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
