#!/usr/bin/env python3
"""bench_declaration_once — is a record's declaration parsed once per operation?

    python3 scripts/bench/bench_declaration_once.py --samples docs/experiments/E-297/raw/samples.jsonl
    python3 scripts/bench/bench_declaration_once.py --broken   # rule-7 control

`_record_covers_story` asks "does this record DECLARE that story?" by parsing the
record's declaration block — and the chain gate asks it once per (story, record)
pair. On this project that is 136 asks over 16 records inside one commit gate:
the same block parsed eight times over, because the answer depends on the text
and nothing about the text changed.

The parse is now memoised on the text itself, which makes the key exact: there is
no mtime to go stale, and an edited record is a different key. The memo returns a
FROZEN set and every caller gets its own copy, because handing one mutable set to
eight callers would let the first caller's `|=` rewrite every later answer — the
subtle way a cache breaks a pure function.

Closed set — eight probes:

  1. the same text asked twice answers the same
  2. each answer is a fresh set (mutating one does not change the next)
  3. a repeated ask does not re-parse (the parse counter does not grow)
  4. a different text is parsed separately and answers for itself
  5. a text edited between two asks answers with the NEW declaration
  6. the live corpus: every story's chain verdict equals CONTROL_BASE's
  7. eight asks over one record cost one parse
  8. the per-story verdicts do not depend on the order the stories are asked in

`--broken` runs the same probes against CONTROL_BASE, which parses per ask: probes
3 and 7 fail there (the rest measure answers, which are correct on both arms).

The metric is `declaration_once_rate`. `_rate` is stripped once by the gate's
stem vocabulary, so `declaration_once` survives unchanged.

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
THRESHOLD = "declaration_once_rate == 1.0"

#: The revision this repair replaces. Pinned, not `HEAD`, so the control still
#: falsifies after the merge.
CONTROL_BASE = "72fec19"

PROBE_NAMES = (
    "the same text asked twice answers the same",
    "each answer is a fresh set",
    "a repeated ask does not re-parse",
    "a different text is parsed separately",
    "an edited text answers with the new declaration",
    "the live corpus: every story verdict equals CONTROL_BASE's",
    "eight asks over one record cost one parse",
    "the verdicts do not depend on ask order",
)

SAMPLE = """# Quality Record: QR-900

| Story | S-901 |
| Story | S-902-title |
| Native Story | S-903 |

Body prose naming S-904 is a mention, not a declaration.
"""


def _reset_modules():
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]


def _load(root: pathlib.Path):
    engine = root / "hooks" / "engine"
    if not (engine / "modules" / "story_quality.py").is_file():
        raise RuntimeError(f"no story_quality module under {engine}")
    if str(engine) in sys.path:
        sys.path.remove(str(engine))
    _reset_modules()
    sys.path.insert(0, str(engine))
    import modules.story_quality as story_quality  # noqa: PLC0415 — the tree under test
    return story_quality


def _names_in_calls(sq, text: str, asks: int) -> int:
    """`_names_in` calls made by `asks` passes of one record's declaration.

    The counter sits on `guard._names_in`, which the parser binds per call, so
    this measures the WORK of parsing rather than whether a particular tree
    happens to expose a cache object. `_record_covers_story` is not used here on
    purpose: it also reads the heading and the file name on every ask, which is
    per-call work by design and would hide the declaration half.
    """
    import modules.guard as guard_module  # noqa: PLC0415 — the shared seam

    original = guard_module._names_in
    calls = {"n": 0}

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    guard_module._names_in = counting
    try:
        for _ in range(asks):
            sq._declared_story_names(text)
    finally:
        guard_module._names_in = original
    return calls["n"]


def _verdicts(sq, root: pathlib.Path) -> dict[str, tuple]:
    """Every story's chain verdict, keyed by file name."""
    out: dict[str, tuple] = {}
    stories = root / "docs" / "development" / "stories"
    if not stories.is_dir():
        return out
    for story in sorted(stories.glob("S-*.md")):
        if story.name.startswith("_"):
            continue
        text = story.read_text(encoding="utf-8", errors="replace")
        rel = str(story.relative_to(root)).replace("\\", "/")
        out[story.name] = sq._validate_methodology_chain(text, rel, str(root))
    return out


def _probes(root: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, detail):
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    try:
        sq = _load(root)
    except Exception as exc:
        message = f"cannot load the tree's story_quality module: {type(exc).__name__}: {exc}"
        return [{"check": name, "ok": False, "detail": message, "impl": "product"}
                for name in PROBE_NAMES]

    declared = getattr(sq, "_declared_story_names", None)
    if declared is None:
        return [{"check": name, "ok": False,
                 "detail": "the tree has no _declared_story_names", "impl": "product"}
                for name in PROBE_NAMES]

    try:
        first = declared(SAMPLE)
        second = declared(SAMPLE)
        add(PROBE_NAMES[0], first == second and "s-901" in first,
            f"first==second: {first == second}; names={sorted(first)}")

        first.add("mutated-by-the-caller")
        after = declared(SAMPLE)
        add(PROBE_NAMES[1], "mutated-by-the-caller" not in after,
            f"after mutating the first answer: {sorted(after)[:4]}… "
            f"({'leaked' if 'mutated-by-the-caller' in after else 'isolated'})")

        # Measured through the PUBLIC ask, so the control is judged by the work it
        # actually does rather than by the absence of a cache object: one parse of
        # this record reads five name lists (three label lines, the heading and the
        # file name), so five asks cost one parse when they share it and five when
        # they do not.
        one_ask = _names_in_calls(sq, SAMPLE, asks=1)
        five_asks = _names_in_calls(sq, SAMPLE, asks=5)
        add(PROBE_NAMES[2], five_asks == one_ask,
            f"1 ask reads {one_ask} name list(s), 5 asks read {five_asks} "
            f"({'one parse' if five_asks == one_ask else 're-parsed'})")

        other = SAMPLE.replace("S-901", "S-911")
        add(PROBE_NAMES[3],
            "s-911" in declared(other) and "s-901" not in declared(other),
            f"other text declares {sorted(declared(other))}")

        edited = SAMPLE.replace("S-902-title", "S-912-renamed")
        add(PROBE_NAMES[4],
            "s-912-renamed" in declared(edited) and "s-902-title" not in declared(edited),
            f"edited text declares {sorted(declared(edited))}")

        # Two texts no earlier probe used, so neither measurement rides a warm
        # cache: the question is what ONE ask costs versus EIGHT over one record.
        one = _names_in_calls(sq, SAMPLE.replace("S-901", "S-931"), asks=1)
        eight = _names_in_calls(sq, SAMPLE.replace("S-901", "S-932"), asks=8)
        add(PROBE_NAMES[6], eight == one,
            f"1 ask reads {one} name list(s), 8 asks read {eight}")
    except Exception as exc:
        for name in PROBE_NAMES[:5] + (PROBE_NAMES[6],):
            if not any(r["check"] == name for r in results):
                results.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "product"})

    # 6 — the live corpus against the control's verdicts.
    control_verdicts = _CONTROL_VERDICTS.get("value")
    mine = _verdicts(sq, root)
    if control_verdicts is None:
        add(PROBE_NAMES[5], False, "the control tree could not be measured")
    else:
        diffs = sorted(name for name in set(mine) | set(control_verdicts)
                       if mine.get(name) != control_verdicts.get(name))
        add(PROBE_NAMES[5], bool(mine) and not diffs,
            f"{len(mine)} story verdict(s), {len(diffs)} difference(s)"
            + (f"; first={diffs[0]}" if diffs else ""))

    # 8 — order independence, measured on the same stories asked in reverse.
    stories = root / "docs" / "development" / "stories"
    if not stories.is_dir():
        add(PROBE_NAMES[7], bool(mine), "no stories dir; nothing to order")
    else:
        forward = _verdicts(sq, root)
        reverse: dict[str, tuple] = {}
        files = [p for p in sorted(stories.glob("S-*.md")) if not p.name.startswith("_")]
        for story in reversed(files):
            text = story.read_text(encoding="utf-8", errors="replace")
            rel = str(story.relative_to(root)).replace("\\", "/")
            reverse[story.name] = sq._validate_methodology_chain(text, rel, str(root))
        add(PROBE_NAMES[7], forward == reverse,
            f"{len(forward)} story verdict(s) equal in both orders")
    return results


#: Filled in by `main` before the probes run (the control's verdicts live in the
#: control tree, not in the shipped one).
_CONTROL_VERDICTS: dict[str, object] = {"value": None}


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

    # The parity probe compares the shipped answers with the control's, so the
    # control verdicts are measured in a tree of their own — in BOTH arms.
    base_root = None
    try:
        base_root = _base_tree(pathlib.Path(tempfile.mkdtemp(prefix="decl-base-")))
        base_sq = _load(base_root)
        _CONTROL_VERDICTS["value"] = _verdicts(base_sq, base_root)
    except Exception:
        _CONTROL_VERDICTS["value"] = None

    temp = None
    if args.broken:
        temp = base_root or tempfile.mkdtemp(prefix="decl-once-base-")
        root = pathlib.Path(temp)
    else:
        root = ROOT
    try:
        results = _probes(root)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)
        if temp and temp != base_root:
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
    print(f"declaration_once_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
