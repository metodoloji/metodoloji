#!/usr/bin/env python3
"""bench_path_standards_shipped — does path lint read the shipped home and path shape?

    python3 scripts/bench/bench_path_standards_shipped.py --samples docs/experiments/E-321/raw/samples.jsonl
    python3 scripts/bench/bench_path_standards_shipped.py --broken   # rule-7 control

E-320 made the path scanner accept the shipped `triggers` frontmatter field.
The scanner still reported 70 high-severity findings on the 48 shipped skills:
13 `~/` paths that are part of the documented contract (the gate key, plugin
install locations, eval output), 8 cross-directory `./references|assets|agents`
references in prfaq, and 12 parent-directory references -- eight real skill
references in step/workflow files and four illustrative project-path examples.
The scanner now allows the documented machine-local home prefixes and still
flags any other home path. prfaq uses bare skill-root paths, the real stage and
workflow references use bare skill-root paths, and the illustrative examples no
longer spell parent-directory paths. No shipped skill reports an absolute-path,
relative-prefix or cross-dir-dot-slash finding.

Closed set — three probes:

  1. a documented home-path fixture and all 48 shipped skills produce no
     absolute-path finding, while an arbitrary home path is still flagged
  2. no shipped skill produces a relative-prefix or cross-dir-dot-slash
     finding, while fixtures with `../` and `./references/` are still flagged
  3. preserved invariants: no shipped skill has a frontmatter finding, an
     unknown frontmatter key is still flagged, a root prompt file still gets a
     structure finding, and all 48 shipped skills pass quick_validate.py

`--broken` runs the same probes against CONTROL_BASE 52f6e3e, which has the
E-320 trigger fix but not this home/path fix: probes 1 and 2 fail there, while
the preserved invariant probe 3 passes on both arms.

The metric is `path_standards_shipped_precision`.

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
THRESHOLD = "path_standards_shipped_precision == 1.0"
CONTROL_BASE = "52f6e3e"

PROBE_NAMES = (
    "documented home paths pass and other home paths are flagged on shipped and fixture skills",
    "shipped skills have no relative or cross-dir finding and violation fixtures are still flagged",
    "preserved invariants: frontmatter, root prompt and quick_validate checks still hold",
)

PATH_STANDARDS_REL = pathlib.Path("skills/workflow-builder/scripts/scan-path-standards.py")
QUICK_VALIDATE_REL = pathlib.Path("skills/workflow-builder/scripts/quick_validate.py")

ALLOWED_HOME_FIXTURE = """---
name: allowed-home-fixture
description: 'Allowed home fixture. Use when testing.'
---

# Allowed Home Fixture

The gate key is `~/.metodoloji/gate-key`, plugin cache
`~/.claude/plugins/cache/x`, Home install `~/.openhands/plugins/installed/x`, and eval output `~/evals/out`.
"""

BAD_HOME_FIXTURE = """---
name: bad-home-fixture
description: 'Bad home fixture. Use when testing.'
---

# Bad Home Fixture

Read `~/secret/file`.
"""

BAD_PATH_FIXTURE = """---
name: bad-path-fixture
description: 'Bad path fixture. Use when testing.'
---

# Bad Path Fixture

Read `./references/guide.md` and `../templates/guide.md`.
"""

UNKNOWN_FIELD_FIXTURE = """---
name: unknown-field-fixture
description: 'Unknown field fixture. Use when testing.'
unknown_field: value
---

# Unknown Field Fixture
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


def _findings(tree: pathlib.Path, skill: pathlib.Path) -> list[dict]:
    return list(_run_json(tree, PATH_STANDARDS_REL, skill).get("findings", []))


def _by_category(findings: list[dict], category: str) -> list[dict]:
    return [f for f in findings if f.get("category") == category]


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok), "detail": detail,
                        "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="path-standards-shipped-"))
    try:
        allowed_home = _write_skill(tmp / "allowed-home", "allowed-home-fixture",
                                    ALLOWED_HOME_FIXTURE)
        bad_home = _write_skill(tmp / "bad-home", "bad-home-fixture", BAD_HOME_FIXTURE)
        bad_path = _write_skill(tmp / "bad-path", "bad-path-fixture", BAD_PATH_FIXTURE)
        unknown_field = _write_skill(tmp / "unknown", "unknown-field-fixture",
                                     UNKNOWN_FIELD_FIXTURE)
        root_prompt = _write_skill(tmp / "root-prompt", "root-prompt-fixture",
                                   "---\nname: root-prompt-fixture\n"
                                   "description: 'Root prompt fixture. Use when testing.'\n"
                                   "---\n\n# Root Prompt Fixture\n")
        (root_prompt / "extra-prompt.md").write_text("Extra.\n", encoding="utf-8")

        shipped = sorted((tree / "skills").glob("*/SKILL.md"))
        shipped_findings = {path.parent.name: _findings(tree, path.parent)
                            for path in shipped}
        shipped_abs_bad = sorted(name for name, fs in shipped_findings.items()
                                 if _by_category(fs, "absolute-path"))
        allowed_home_bad = _by_category(_findings(tree, allowed_home), "absolute-path")
        bad_home_flagged = _by_category(_findings(tree, bad_home), "absolute-path")
        add(PROBE_NAMES[0],
            not shipped_abs_bad and not allowed_home_bad and bool(bad_home_flagged)
            and len(shipped) == 48,
            f"shipped_abs_bad={shipped_abs_bad[:4]} shipped_n={len(shipped)} "
            f"fixture_allowed_bad={len(allowed_home_bad)} "
            f"bad_home_flagged={len(bad_home_flagged)}")

        shipped_path_bad = sorted(
            name for name, fs in shipped_findings.items()
            if _by_category(fs, "relative-prefix")
            or _by_category(fs, "cross-dir-dot-slash"))
        bad_path_findings = _findings(tree, bad_path)
        bad_rel = _by_category(bad_path_findings, "relative-prefix")
        bad_cross = _by_category(bad_path_findings, "cross-dir-dot-slash")
        add(PROBE_NAMES[1],
            not shipped_path_bad and bool(bad_rel) and bool(bad_cross)
            and len(shipped) == 48,
            f"shipped_path_bad={shipped_path_bad[:4]} shipped_n={len(shipped)} "
            f"fixture_rel_flagged={len(bad_rel)} fixture_cross_flagged={len(bad_cross)}")

        shipped_fm_bad = sorted(
            name for name, fs in shipped_findings.items()
            if _by_category(fs, "frontmatter"))
        unknown_flagged = _by_category(_findings(tree, unknown_field), "frontmatter")
        root_flagged = _by_category(_findings(tree, root_prompt), "structure")
        quick_bad = sorted(
            path.parent.name for path in shipped
            if not _run_json(tree, QUICK_VALIDATE_REL, path.parent).get("ok"))
        add(PROBE_NAMES[2],
            not shipped_fm_bad and bool(unknown_flagged) and bool(root_flagged)
            and not quick_bad and len(shipped) == 48,
            f"shipped_fm_bad={shipped_fm_bad[:4]} unknown_flagged={len(unknown_flagged)} "
            f"root_flagged={len(root_flagged)} quick_bad={quick_bad[:4]}")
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
                tempfile.mkdtemp(prefix="path-standards-shipped-base-")))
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
    print(f"path_standards_shipped_precision={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
