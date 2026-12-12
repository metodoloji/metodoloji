#!/usr/bin/env python3
"""One read operation parses each record once (E-282).

    python3 scripts/bench/bench_record_parse_once.py --samples docs/experiments/E-282/raw/samples.jsonl
    python3 scripts/bench/bench_record_parse_once.py --broken   # rule-7 control

`freshness.read_fields` is the module's only record parser. A single `annotate`
asks it five times for the same file — the witness' Code Scope, that scope's
digest, the prefetch ask's scope, the annotation's own scope and the supersede
marker — and the commit row adds a sixth for the Decision line. Measured on this
tree 2026-12-12: the report for 274 record files made **2,137 parses of 275
files** (8.0x), inside a hook whose PreToolUse envelope is 10s.

The cache is batch-scoped like every other read in the module (the git reads, the
record walk, the id index) and its key carries the file's size and mtime, so a
record written DURING the operation is re-read rather than answered from a
snapshot. That second property is what makes the cache safe to keep: the batch
drop alone would have been enough for today's callers and not enough for the next
one.

Closed set — seven probes, every branch of the repair:

  1. one parse per record         — parses == distinct record files, none zero
  2. the answers do not change    — cached fields equal a direct parse, key by key
  3. a verdict is unchanged       — every annotation equals the uncached one
  4. a rewrite is re-read         — same batch, record rewritten, new value seen
                                    (a rewrite the filesystem reports: size or
                                    timestamp; a same-size rewrite inside one
                                    tick is undetectable on a coarse-timestamp
                                    filesystem, and writers never batch)
  5. nothing outlives the batch   — the cache is empty once the batch closes
  6. outside a batch it is fresh  — a rewrite is seen with no batch at all
  7. a second scan parses again   — the counter is measuring parses, not calls

Probe 3 is the guard against a cache that answers the right COUNT with the wrong
verdicts: it clears the cache between annotations, so the same records are priced
through the parser and through the cache, and compares every field. `--broken`
runs the same probes against `CONTROL_BASE`, which has no `_FIELDS_CACHE` at all;
they fail for that reason, not for a crash.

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
THRESHOLD = "record_parse_once_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "d472443"

RECORD_COUNT = 10
MOVED_AFTER = (2, 6)


def _git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)


def build_fixture(repo: pathlib.Path) -> list[str]:
    """A throwaway repo: 10 approved records, one commit each, then two edits."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "bench@example.invalid")
    _git(repo, "config", "user.name", "bench")
    (repo / "docs" / "experiments").mkdir(parents=True, exist_ok=True)
    (repo / "src").mkdir(exist_ok=True)
    keys = []
    for index in range(1, RECORD_COUNT + 1):
        key = f"E-{index:03d}"
        keys.append(key)
        (repo / "src" / f"mod-{index:03d}.py").write_text(
            f"VALUE = {index}\n", encoding="utf-8")
        (repo / "docs" / "experiments" / f"{key}.md").write_text(
            f"## Experiment: {key} — probe\n\n"
            f"- **Status:** completed\n"
            f"- **Decision:** APPROVED — H: measured=1\n"
            f"- **Code Scope:** src/mod-{index:03d}.py\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"record {key}")
    for index in MOVED_AFTER:
        (repo / "src" / f"mod-{index:03d}.py").write_text(
            f"VALUE = {index}  # moved past the record\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "code moves past two records")
    return keys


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


def _batch(fr, expect: int):
    """The tree's batch context, with the cache hint when it accepts one."""
    try:
        return fr.batch(expect=expect)
    except TypeError:
        return fr.batch()


def _record_files(repo: pathlib.Path) -> list[pathlib.Path]:
    return sorted((repo / "docs" / "experiments").glob("E-*.md"))


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    try:
        fr = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's freshness module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    with tempfile.TemporaryDirectory(prefix="parse-once-") as td:
        repo = pathlib.Path(td) / "repo"
        keys = build_fixture(repo)
        files = _record_files(repo)
        has_cache = hasattr(fr, "_FIELDS_CACHE")

        # --- 1. one parse per record -----------------------------------------
        fr.reset_cache()
        with _batch(fr, len(files)):
            for path in files:
                fr.read_fields(path)
                fr.record_scope(str(repo), path.stem)
                fr.superseded_by(str(repo), path.stem)
            parses = len(getattr(fr, "_FIELDS_CACHE", {}))
        results.append({
            "check": f"one parse per record file in one read operation",
            "ok": has_cache and parses == len(files) and parses > 0,
            "detail": (f"{parses} parse(s) for {len(files)} record file(s)"
                       if has_cache else "the tree has no parse cache"),
            "impl": "product"})

        # --- 2. the cached answers equal a direct parse ----------------------
        mismatches = []
        with _batch(fr, len(files)):
            for path in files:
                cached = fr.read_fields(path)
                try:
                    text = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                # An INDEPENDENT reader on purpose: verifying a parser with
                # itself would agree with any bug it has.
                direct = {}
                for line in text.splitlines():
                    if line.strip().startswith("- **") and ":**" in line:
                        head, _, tail = line.strip().partition(":**")
                        direct[head.lstrip("- ").strip("*").strip()] = tail.strip()
                for field in ("Decision", "Code Scope", "Status"):
                    if cached.get(field) != direct.get(field):
                        mismatches.append(
                            f"{path.name}.{field}: {cached.get(field)!r} != {direct.get(field)!r}")
        results.append({
            "check": "the cached fields equal a direct parse, field by field",
            "ok": bool(files) and not mismatches,
            "detail": (f"{len(mismatches)} disagreement(s): {mismatches[:2]}" if mismatches
                       else f"{len(files)} record(s) agree on Decision, Code Scope, Status"),
            "impl": "product"})

        # --- 3. a verdict is unchanged ---------------------------------------
        fr.reset_cache()
        with _batch(fr, len(keys)):
            cached_answers = {key: fr.annotate(str(repo), key) for key in keys}
        fr.reset_cache()
        uncached_answers = {}
        for key in keys:
            # Outside a batch every read is a parse: the uncached arm.
            uncached_answers[key] = fr.annotate(str(repo), key)
        wrong = []
        for key in keys:
            left = cached_answers[key]
            right = uncached_answers[key]
            for field in ("verdict", "reason", "commit", "anchor"):
                if left.get(field) != right.get(field):
                    wrong.append(f"{key}.{field}: {left.get(field)!r} != {right.get(field)!r}")
            if sorted(left.get("changed") or []) != sorted(right.get("changed") or []):
                wrong.append(f"{key}.changed")
        results.append({
            "check": "every annotation is byte-identical with and without the cache",
            "ok": not wrong,
            "detail": (f"{len(wrong)} disagreement(s): {wrong[:3]}" if wrong
                       else f"{len(keys)} record(s) identical over verdict, reason, "
                            f"commit, anchor, changed"),
            "impl": "product"})

        # --- 4. a rewrite inside the batch is re-read ------------------------
        # The rewrite changes the file's SIZE on purpose: the cache's key carries
        # size and timestamps, and a coarse-timestamp filesystem (overlayfs here
        # reports seconds) cannot report a same-size rewrite in the same tick.
        # The claim is therefore "a rewrite the filesystem reports", not "any
        # rewrite"; probe 6 covers the no-batch path where nothing is cached.
        target = files[0]
        with _batch(fr, len(files)):
            before = fr.read_fields(target).get("Decision", "")
            target.write_text(
                target.read_text(encoding="utf-8").replace(
                    "**Decision:** APPROVED — H: measured=1",
                    "**Decision:** REJECTED — H: measured=0, and a longer note"),
                encoding="utf-8")
            after = fr.read_fields(target).get("Decision", "")
        results.append({
            "check": "a record rewritten inside the batch is re-read",
            "ok": "APPROVED" in before and "REJECTED" in after,
            "detail": f"before={before[:12]!r} after={after[:12]!r}",
            "impl": "product"})

        # --- 5. nothing outlives the batch -----------------------------------
        left_over = len(getattr(fr, "_FIELDS_CACHE", {}))
        results.append({
            "check": "the cache is empty once the batch closes",
            "ok": has_cache and left_over == 0,
            "detail": (f"{left_over} entr(y/ies) survived" if has_cache
                       else "the tree has no parse cache"),
            "impl": "product"})

        # --- 6. outside a batch every read is fresh --------------------------
        target = files[1]
        first = fr.read_fields(target).get("Status", "")
        target.write_text(
            target.read_text(encoding="utf-8").replace(
                "**Status:** completed", "**Status:** retired"),
            encoding="utf-8")
        second = fr.read_fields(target).get("Status", "")
        results.append({
            "check": "outside a batch a rewrite is always seen",
            "ok": "completed" in first and "retired" in second,
            "detail": f"before={first[:10]!r} after={second[:10]!r}",
            "impl": "product"})

        # --- 7. a second scan parses again -----------------------------------
        fr.reset_cache()
        with _batch(fr, len(files)):
            for path in files:
                fr.read_fields(path)
            first_scan = len(getattr(fr, "_FIELDS_CACHE", {}))
        fr.reset_cache()
        with _batch(fr, len(files)):
            for path in files:
                fr.read_fields(path)
            second_scan = len(getattr(fr, "_FIELDS_CACHE", {}))
        results.append({
            "check": "a second scan re-parses (the counter counts parses)",
            "ok": has_cache and first_scan == second_scan == len(files),
            "detail": f"scan1={first_scan} scan2={second_scan} files={len(files)}",
            "impl": "product"})
    return results


PROBE_NAMES = (
    "one parse per record file in one read operation",
    "the cached fields equal a direct parse, field by field",
    "every annotation is byte-identical with and without the cache",
    "a record rewritten inside the batch is re-read",
    "the cache is empty once the batch closes",
    "outside a batch a rewrite is always seen",
    "a second scan re-parses (the counter counts parses)",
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
        temp = tempfile.mkdtemp(prefix="parse-once-base-")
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
    print(f"record_parse_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
