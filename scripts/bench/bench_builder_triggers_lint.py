#!/usr/bin/env python3
"""bench_builder_triggers_lint — does the builder lint gate accept the shipped trigger field?

    python3 scripts/bench/bench_builder_triggers_lint.py --samples docs/experiments/E-320/raw/samples.jsonl
    python3 scripts/bench/bench_builder_triggers_lint.py --broken   # rule-7 control

The build-process lint gate runs quick_validate.py and scan-path-standards.py.
E-318 and E-319 made the workflow-integrity pre-pass accept the `triggers`
field that all 48 shipped SKILL.md files carry, and standard-fields.md already
lists it. But both lint tools still allowed only `name` and `description`:
quick_validate.py rejected all 48 shipped skills and scan-path-standards.py
reported a high-severity frontmatter finding on each of them. Both tools now
accept `triggers`, while an unknown frontmatter key is still flagged by each.

Closed set — three probes:

  1. quick_validate.py accepts all 48 shipped skills and a triggers fixture,
     and reports no frontmatter error for them
  2. scan-path-standards.py reports no frontmatter finding for all 48 shipped
     skills or a triggers fixture
  3. preserved invariants: both tools still flag an extra frontmatter key,
     quick_validate still rejects an invalid skill name, and
     scan-path-standards still flags a `./references/` cross-directory path

`--broken` runs the same probes against CONTROL_BASE da9e4e6, which has the
E-319 pre-pass fix but not this lint-gate fix: probes 1 and 2 fail there, while
the preserved invariant probe 3 passes on both arms.

The metric is `builder_triggers_lint_precision`.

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
THRESHOLD = "builder_triggers_lint_precision == 1.0"
CONTROL_BASE = "da9e4e6"

PROBE_NAMES = (
    "quick_validate accepts shipped skills and a triggers fixture",
    "scan-path-standards reports no frontmatter finding on shipped skills or a triggers fixture",
    "preserved invariants: extra frontmatter key, invalid name and ./references path are still flagged",
)

QUICK_VALIDATE_REL = pathlib.Path("skills/workflow-builder/scripts/quick_validate.py")
PATH_STANDARDS_REL = pathlib.Path("skills/workflow-builder/scripts/scan-path-standards.py")

TRIGGERS_FIXTURE = """---
name: triggers-fixture
description: 'Triggers fixture. Use when testing the shipped trigger field.'
triggers: ["triggers-fixture", "/triggers-fixture"]
---

# Triggers Fixture

## Progress Visibility

Progress updates are notifications, not pauses.

- `▶️` start
- `✅` done
- 10 or more consecutive tool calls: emit a summary.

## Overview

Body.

## On Activation

1. Run.
"""

EXTRA_FIELD_FIXTURE = """---
name: extra-field-fixture
description: 'Extra field fixture. Use when testing.'
unknown_field: value
---

# Extra Field Fixture
"""

BAD_NAME_FIXTURE = """---
name: Not_Kebab_Case
description: 'Bad name fixture. Use when testing.'
---

# Bad Name Fixture
"""

PATH_FIXTURE = """---
name: path-fixture
description: 'Path fixture. Use when testing.'
triggers: ["path-fixture"]
---

# Path Fixture

Read `./references/guide.md` before running.
"""


def _write_skill(dest: pathlib.Path, name: str, body: str) -> pathlib.Path:
    skill = dest / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    return skill


def _run_json(tree: pathlib.Path, rel: pathlib.Path, skill: pathlib.Path) -> dict:
    proc = subprocess.run(
        [sys.executable, str(tree / rel), str(skill)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=60)
    if not proc.stdout.strip():
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}


def _path_frontmatter(tree: pathlib.Path, skill: pathlib.Path) -> list[dict]:
    data = _run_json(tree, PATH_STANDARDS_REL, skill)
    return [f for f in data.get("findings", []) if f.get("category") == "frontmatter"]


def _path_findings(tree: pathlib.Path, skill: pathlib.Path) -> list[dict]:
    data = _run_json(tree, PATH_STANDARDS_REL, skill)
    return list(data.get("findings", []))


def _quick_ok(tree: pathlib.Path, skill: pathlib.Path) -> bool:
    return bool(_run_json(tree, QUICK_VALIDATE_REL, skill).get("ok"))


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="builder-triggers-lint-"))
    try:
        triggers = _write_skill(tmp / "triggers", "triggers-fixture", TRIGGERS_FIXTURE)
        extra = _write_skill(tmp / "extra", "extra-field-fixture", EXTRA_FIELD_FIXTURE)
        bad_name = _write_skill(tmp / "bad-name", "bad-name-fixture", BAD_NAME_FIXTURE)
        bad_path = _write_skill(tmp / "bad-path", "path-fixture", PATH_FIXTURE)

        shipped = sorted((tree / "skills").glob("*/SKILL.md"))
        quick_bad = sorted(path.parent.name for path in shipped
                           if not _quick_ok(tree, path.parent))
        triggers_quick_bad = not _quick_ok(tree, triggers)
        add(PROBE_NAMES[0],
            not quick_bad and not triggers_quick_bad and len(shipped) == 49,
            f"shipped_quick_bad={quick_bad[:4]} shipped_n={len(shipped)} "
            f"fixture_quick_bad={int(triggers_quick_bad)}")

        shipped_fm_bad = sorted(path.parent.name for path in shipped
                                if _path_frontmatter(tree, path.parent))
        triggers_fm_bad = len(_path_frontmatter(tree, triggers))
        add(PROBE_NAMES[1],
            not shipped_fm_bad and not triggers_fm_bad and len(shipped) == 49,
            f"shipped_fm_bad={shipped_fm_bad[:4]} shipped_n={len(shipped)} "
            f"fixture_fm_bad={triggers_fm_bad}")

        extra_quick_flagged = not _quick_ok(tree, extra)
        extra_path_flagged = bool(_path_frontmatter(tree, extra))
        bad_name_flagged = not _quick_ok(tree, bad_name)
        bad_path_flagged = [f for f in _path_findings(tree, bad_path)
                            if f.get("category") == "cross-dir-dot-slash"]
        add(PROBE_NAMES[2],
            extra_quick_flagged and extra_path_flagged and bad_name_flagged
            and bool(bad_path_flagged),
            f"extra_quick_flagged={int(extra_quick_flagged)} "
            f"extra_path_flagged={int(extra_path_flagged)} "
            f"bad_name_flagged={int(bad_name_flagged)} "
            f"bad_path_flagged={len(bad_path_flagged)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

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

    base_root = None
    try:
        if args.broken:
            base_root = _base_tree(pathlib.Path(
                tempfile.mkdtemp(prefix="builder-triggers-lint-base-")))
            target = base_root
        else:
            target = ROOT
        results = _probes(target)
    finally:
        if base_root is not None:
            shutil.rmtree(base_root, ignore_errors=True)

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
    print(f"builder_triggers_lint_precision={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
