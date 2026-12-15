#!/usr/bin/env python3
"""bench_instrument_argv — does a probe read a command's meaning, or its slots?

    python3 scripts/bench/bench_instrument_argv.py --samples docs/experiments/E-295/raw/samples.jsonl
    python3 scripts/bench/bench_instrument_argv.py --broken   # rule-7 control

Two benches watched the freshness prefetch by spying on `fr._git` and asking
"which commit, which pathspec?" of the captured argv. Both answered
POSITIONALLY (`args[2]`, `args[4:]`), so the day a flag joined the ask
(`--no-renames`, E-294) every slot moved and both went RED on a healthy tree:

    RED bench_freshness_commit_grouping.py: commit_grouping_rate=0.86 (6/7)
    RED bench_freshness_row_prefetch.py: freshness_row_prefetch_rate=0.86 (6/7)

Neither number was measuring the code. They were measuring the SPELLING of the
command, and a spelling is free to change; the question it asks is not. The fix
is one reader (`scripts/bench/_prefetch_args.py`) that derives the answer from
the tokens — the range is the token holding `..HEAD`, the pathspec is what
follows `--` — and both benches now delegate to it.

Closed set — eight probes:

  1. a flag before the range does not change the commit read from it
  2. a flag before the range does not change the pathspec read from it
  3. an argv with no `--` asks the whole tree (empty pathspec)
  4. `--` with several paths returns all of them, in order
  5. the same question in a 4-token and a 6-token argv reads the same
  6. an argv naming no range answers nothing (empty commit)
  7. both benches read the argv through this one owner, not a copy
  8. the owner's answers are the ones the live row's argvs deserve

`--broken` runs the same probes against CONTROL_BASE, which has no
`_prefetch_args` at all and reads positionally: probes 1, 2, 5 and 7 fail there
(4/8 = 0.50). Probes 3 and 4 pass on both — a positional reader happens to be
right when nothing precedes the range — and probe 6 passes on both because
`args[2]` of a rangeless argv is empty too. Probe 8 is a live-corpus identity
check, not a falsifier: it passes on both arms by construction.

The metric is `instrument_argv_rate`. `_rate` is stripped once by the gate's
stem vocabulary, so `instrument_argv` survives unchanged.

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
BENCH_DIR = pathlib.Path(__file__).resolve().parent
THRESHOLD = "instrument_argv_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "d462bda"

PROBE_NAMES = (
    "a flag before the range does not change the commit",
    "a flag before the range does not change the pathspec",
    "an argv with no `--` asks the whole tree",
    "`--` with several paths returns all of them, in order",
    "4-token and 6-token spellings of one question agree",
    "an argv naming no range answers nothing",
    "both benches read the argv through this one owner",
    "the owner answers the live row's argvs correctly",
)

#: The two benches that watch the prefetch, and the reader they must share.
WATCHERS = ("bench_freshness_row_prefetch.py", "bench_freshness_commit_grouping.py")


def _load_owner(root: pathlib.Path):
    path = root / "scripts" / "bench" / "_prefetch_args.py"
    if not path.is_file():
        raise RuntimeError("no _prefetch_args.py under scripts/bench")
    import importlib.util  # noqa: PLC0415 — the tree under test

    spec = importlib.util.spec_from_file_location("_argv_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _positional_commit(args) -> str:
    """What the pre-fix probes did: read slot 2 and hope it is the range."""
    try:
        return str(args[2]).split("..", 1)[0]
    except IndexError:
        return ""


def _positional_pathspec(args) -> tuple:
    return tuple(args[4:]) if len(args) > 3 and args[3] == "--" else ()


def _reads_source(path: pathlib.Path) -> tuple[bool, bool]:
    """(imports the owner, carries its own `args[N]` arithmetic).

    Asked of the SYNTAX TREE, not the text: a docstring that mentions the old
    defect (`args[2]`) is documentation, not an instrument, and a substring
    search cannot tell the two apart — the first draft of this probe read
    bench_freshness_commit_grouping's comment as a live bug.
    """
    import ast  # noqa: PLC0415 — only this probe needs the parser

    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False, False
    uses_owner = any(
        "_prefetch_args" in (getattr(node, "module", "") or "")
        or any(alias.name == "_prefetch_args" for alias in getattr(node, "names", []))
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom)))
    slots = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript):
            continue
        if not (isinstance(node.value, ast.Name) and node.value.id == "args"):
            continue
        index = node.slice
        # `args[0]` names the SUBCOMMAND (`args[0] == "diff"` is dispatch, not
        # the question); the defect was reading the commit or the pathspec by
        # position, which is slot 2 and later.
        if isinstance(index, ast.Constant) and isinstance(index.value, int) \
                and index.value >= 2:
            slots = True
            break
    return uses_owner, slots


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    load_error = ""
    try:
        owner = _load_owner(root)
    except Exception as exc:
        owner = None
        load_error = f"{type(exc).__name__}: {exc}"
    if owner is not None:
        read = getattr(owner, "diff_key", None) or (
            lambda a: (owner.diff_commit(a), owner.diff_pathspec(a)))
    else:
        # No owner: measure what the tree's probes actually do. Falling back to
        # the positional reading is not a kindness to the control — it is the
        # defect, reproduced, and the probes below then report WHICH questions it
        # gets wrong instead of all eight failing on a missing import.
        read = lambda a: (_positional_commit(a), _positional_pathspec(a))

    bare = ("diff", "--name-only", "abc123..HEAD")
    flat = ("diff", "--no-renames", "--name-only", "abc123..HEAD")
    flagged_scoped = ("diff", "--no-renames", "--name-only", "abc123..HEAD",
                      "--", "src")
    two = ("diff", "--name-only", "abc123..HEAD", "--", "src", "docs")

    # 1 — a flag must not move the commit.
    got = read(flat)[0]
    add(PROBE_NAMES[0], got == "abc123",
        f"6-token argv -> commit {got!r} (positional reader says "
        f"{_positional_commit(flat)!r})")

    # 2 — nor the pathspec.
    got_flags = read(flagged_scoped)[1]
    add(PROBE_NAMES[1], got_flags == ("src",),
        f"flagged argv -> pathspec {got_flags!r} (positional reader says "
        f"{_positional_pathspec(flagged_scoped)!r})")

    # 3 — no separator means the whole tree.
    got = read(bare)[1]
    add(PROBE_NAMES[2], got == (),
        f"bare argv -> pathspec {got!r} (expected the whole tree)")

    # 4 — several paths, in order.
    got = read(two)[1]
    add(PROBE_NAMES[3], got == ("src", "docs"),
        f"two paths -> {got!r}")

    # 5 — the same question, two spellings.
    same = read(bare) == read(flat) and read(bare)[0] == "abc123"
    add(PROBE_NAMES[4], same,
        f"bare={read(bare)!r} flagged={read(flat)!r}")

    # 6 — nothing to answer.
    got = read(("diff", "--name-only"))[0]
    add(PROBE_NAMES[5], got == "",
        f"rangeless argv -> commit {got!r}")

    # 7 — the watchers delegate. Read their source: a copy would carry its own
    #     slot arithmetic, and that is exactly what broke.
    delegates = []
    for name in WATCHERS:
        path = root / "scripts" / "bench" / name
        if not path.is_file():
            delegates.append((name, False, "missing"))
            continue
        uses_owner, slots = _reads_source(path)
        delegates.append((name, uses_owner and not slots,
                          "delegates" if uses_owner and not slots else
                          ("own slot arithmetic" if slots else "no owner import")))
    add(PROBE_NAMES[6], all(ok for _n, ok, _d in delegates),
        "; ".join(f"{n}: {d}" for n, _ok, d in delegates)
        + (f" (owner absent: {load_error})" if load_error else ""))

    # 8 — the live row's own argvs: every diff the freshness module asks is a
    #     question this reader answers consistently, whatever flags it grows.
    try:
        engine = root / "hooks" / "engine"
        sys.path.insert(0, str(engine))
        for module_name in [n for n in list(sys.modules)
                            if n == "modules" or n.startswith("modules.")]:
            del sys.modules[module_name]
        import modules.freshness as fr  # noqa: PLC0415 — the tree under test

        captured: list[tuple] = []
        original = fr._git

        def spy(_root, *args):
            if args and args[0] == "diff":
                captured.append(args)
            return original(_root, *args)

        fr._git = spy
        try:
            keys = sorted(p.stem for p in (root / "docs" / "experiments").glob("E-*.md"))
            fr.reset_cache()
            with fr.batch(expect=max(2, len(keys) * 2)):
                fr.annotate_many(str(root), keys[:40] or ["E-999999"])
        finally:
            fr._git = original
            fr.reset_cache()
        # The argv carries its own ground truth: the caller built the range as
        # `f"{commit}..HEAD"`, so the reader's commit must be that token's
        # prefix. Comparing against it (rather than against "looks like a hash")
        # is what makes this probe able to fail.
        mismatches = []
        for args in captured:
            ranges = [str(tok) for tok in args if "..HEAD" in str(tok)]
            got = read(args)[0]
            if not ranges or ranges[0].split("..", 1)[0] != got:
                mismatches.append({"argv_range": ranges[:1], "read": got})
        add(PROBE_NAMES[7], bool(captured) and not mismatches,
            f"{len(captured)} diff ask(s), {len(mismatches)} mismatch(es) "
            f"between the argv's range and the reader's commit"
            + (f"; first={mismatches[0]}" if mismatches else ""))
    except Exception as exc:
        add(PROBE_NAMES[7], False,
            f"live-argv probe crashed: {type(exc).__name__}: {exc}")
    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    """CONTROL_BASE's code in a tree with resolvable history.

    `git archive` carries no `.git`; the live-argv probe dates claims to commits,
    so without history `annotate_many` asks nothing and the probe would "pass" by
    measuring zero questions. The archive is committed once.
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
        temp = tempfile.mkdtemp(prefix="instrument-argv-base-")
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
    print(f"instrument_argv_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
