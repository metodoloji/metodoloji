#!/usr/bin/env python3
"""The scope mirror must gate what the write gate gates (E-248).

    python3 scripts/bench/bench_scope_classification_parity.py --samples docs/experiments/E-248/raw/samples.jsonl
    python3 scripts/bench/bench_scope_classification_parity.py --broken   # rule-7 control

Two shipped surfaces answered "is this file code?" differently, and both were
wrong in the same direction — inventing work:

  * `utils.is_code_target` read a shipped `.env.example` as product code, so
    the write gate refused to document HEALTH_TOKEN in `mail-bridge/.env.example`
    (cloud-mail S-017) — an operator doc gated as application code.
  * `guard._check_scope_coverage` flagged any file outside the approved scope,
    exempting only `docs/*.md`; so `docs/development/native/sprint-status.yaml`,
    which the write gate never classifies as code, was announced as "outside
    every approved Code Scope" on every edit.

The probes call the shipped classifiers and the shipped coverage mirror. The
parity probe is the property itself: for a fixed path set, the mirror's miss
verdict must equal "is_code_target and not scope-matched".

The fixture records are planted as APPROVED with a scope but no genuine token:
this bench measures the CLASSIFICATION branch, which the token check sits
before and does not gate. Every probe below is about which files are misses.

`--broken` extracts HEAD's `hooks/` tree, where the `.env` and sprint-status
probes fail. Rule 7: the control must score below the threshold.

Deterministic, offline, stdlib + git only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "scope_classification_parity_accuracy == 1.0"
TREE = pathlib.Path(os.environ.get("BENCH_TREE") or ROOT)

sys.path.insert(0, str(TREE / "hooks"))

from engine.modules import freshness, guard, utils  # noqa: E402

SCOPE = "src/**"
# The hermetic test key the shipped guard fixture uses (never the real one).
TEST_KEY = "scope-fixture-key"
# Paths the parity probe compares the mirror against the classifier on.
PARITY_PATHS = [
    "src/main.py",                                  # code, in scope
    "lib/other.py",                                 # code, out of scope
    "docs/development/native/sprint-status.yaml",   # non-code artifact
    "mail-bridge/.env.example",                     # operator doc
    "docs/notes.md",                                # docs
]


def _git(root: pathlib.Path, *args: str) -> None:
    env = dict(os.environ,
               GIT_AUTHOR_NAME="bench", GIT_AUTHOR_EMAIL="b@x.invalid",
               GIT_COMMITTER_NAME="bench", GIT_COMMITTER_EMAIL="b@x.invalid",
               METODOLOJI_GATE_KEY=TEST_KEY)
    subprocess.run(["git", *args], cwd=str(root), check=True,
                   capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _repo(probe_paths: list[str]) -> tempfile.TemporaryDirectory:
    """A throwaway repo with an APPROVED record scoping `src/**` and edits."""
    td = tempfile.TemporaryDirectory(prefix="scope-parity-")
    root = pathlib.Path(td.name)
    (root / "docs" / "experiments").mkdir(parents=True)
    (root / "lib").mkdir(parents=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "baseline")
    for rel in probe_paths:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# probe\n", encoding="utf-8")
    # The mirror reads scopes only from records whose token verifies, so the
    # fixture plants a genuine one: the same test key the shipped guard fixture
    # uses, so this never touches the developer's real gate key.
    gate_scripts = (ROOT / "skills" / "research-experiment" / "scripts")
    if str(gate_scripts) not in sys.path:
        sys.path.insert(0, str(gate_scripts))
    import run_experiment as gate_mod  # type: ignore
    claim = "scope_fixture_metric >= 0.9"
    token = gate_mod.gate_token(claim, 1.0, "E-900", TEST_KEY.encode("utf-8"))
    (root / "docs" / "experiments" / "E-900.md").write_text(
        "## Experiment: E-900 — scope fixture\n\n- **Date:** 2026-01-01\n"
        "- **Status:** completed\n- **Theory:** hermetic scope fixture\n"
        f'- **Hypothesis:** H-900: "{claim}"\n'
        f"- **Measurement Metrics:** {claim}\n"
        "- **Experiment Design:** bench fixture\n"
        f"- **Code Scope:** {SCOPE}\n"
        "- **Raw Results:** measured=1.0; n=35\n- **Uncertainty:** none\n"
        "- **Metric:** consistent\n"
        "- **Decision:** APPROVED — H-900: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{claim}" {token}\n'
        "- **Next Step:** Proceed to Code\n",
        encoding="utf-8")
    return td


def _probe_env_templates_are_not_code() -> tuple[bool, str]:
    bad = [p for p in ("mail-bridge/.env.example", ".env.sample", ".env.template")
           if utils.is_code_target(p)]
    return not bad, f"classified as code: {bad or 'none'}"


def _probe_source_is_still_code() -> tuple[bool, str]:
    bad = [p for p in ("src/main.py", "hooks/engine/modules/guard.py")
           if not utils.is_code_target(p)]
    return not bad, f"not classified as code: {bad or 'none'}"


def _probe_mirror_ignores_non_code_artifact() -> tuple[bool, str]:
    with _repo(["docs/development/native/sprint-status.yaml"]) as td:
        misses, ran = guard._check_scope_coverage(td)
    ok = ran is True and misses == []
    return ok, f"ran={ran} misses={misses[:2]}"


def _probe_mirror_still_flags_real_code() -> tuple[bool, str]:
    with _repo(["lib/other.py"]) as td:
        misses, ran = guard._check_scope_coverage(td)
    ok = ran is True and any("lib/other.py" in m for m in misses)
    return ok, f"ran={ran} misses={[m for m in misses if 'other.py' in m][:1]}"


def _probe_mirror_and_classifier_agree() -> tuple[bool, str]:
    """The parity property: miss <=> is_code_target and not scope-matched."""
    with _repo(PARITY_PATHS) as td:
        misses, _ = guard._check_scope_coverage(td)
    missed = {m.split()[0] for m in misses}
    disagreements = []
    for rel in PARITY_PATHS:
        expected = (utils.is_code_target(rel)
                    and not freshness.scope_matches(SCOPE, rel))
        if expected != (rel in missed):
            disagreements.append(f"{rel}: expected_miss={expected} got={rel in missed}")
    return not disagreements, f"disagreements={disagreements or 'none'}"


def _probe_scope_match_boundary() -> tuple[bool, str]:
    inside = freshness.scope_matches(SCOPE, "src/main.py")
    outside = freshness.scope_matches(SCOPE, "lib/other.py")
    return inside and not outside, f"in_scope={inside} out={outside}"


PROBES = [
    ("an .env template is not a code target", _probe_env_templates_are_not_code),
    ("a real source file is still a code target", _probe_source_is_still_code),
    ("the mirror ignores a non-code artifact", _probe_mirror_ignores_non_code_artifact),
    ("the mirror still flags real out-of-scope code",
     _probe_mirror_still_flags_real_code),
    ("the mirror and the classifier agree file-for-file",
     _probe_mirror_and_classifier_agree),
    ("scope matching keeps its boundary", _probe_scope_match_boundary),
]


def run() -> list[dict]:
    # The mirror verifies tokens against the environment key; the fixture signs
    # with TEST_KEY, so point the process at it for the probes' duration.
    os.environ["METODOLOJI_GATE_KEY"] = TEST_KEY
    results = []
    for name, probe in PROBES:
        try:
            ok, detail = probe()
        except Exception as exc:
            ok, detail = False, f"crashed: {exc}"
        results.append({"probe": name, "ok": bool(ok), "detail": str(detail),
                        "impl": "product"})
    return results


def _score(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["ok"])
    return f"{passed / len(results):.2f} ({passed}/{len(results)})"


def _control_arm() -> int:
    with tempfile.TemporaryDirectory(prefix="scope-parity-head-") as td:
        archive = subprocess.run(["git", "archive", "HEAD", "hooks"],
                                 cwd=ROOT, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        if archive.returncode != 0:
            print("control unavailable: cannot read HEAD from git")
            return 0
        if subprocess.run(["tar", "-x", "-C", td], input=archive.stdout,
                          capture_output=True).returncode != 0:
            print("control unavailable: cannot unpack HEAD tree")
            return 0
        env = {k: v for k, v in os.environ.items() if k != "BENCH_TREE"}
        env["BENCH_TREE"] = td
        child = subprocess.run([sys.executable, str(pathlib.Path(__file__))],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env,
                               stdin=subprocess.DEVNULL)
    for line in child.stdout.splitlines():
        if line.startswith("scope_classification_parity_accuracy="):
            print(f"[control: HEAD] {line}")
            break
    else:
        print(f"[control: HEAD] no metric line; stdout={child.stdout[-300:]} "
              f"stderr={child.stderr[-300:]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--broken", action="store_true", help="rule-7 control arm")
    ap.add_argument("--samples", help="write one JSON object per probe here")
    args = ap.parse_args(argv)
    if args.broken:
        return _control_arm()
    results = run()
    if args.samples:
        path = pathlib.Path(args.samples)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"probe": r["probe"], "ok": r["ok"],
                                     "impl": r["impl"]}) + "\n")
    for r in results:
        print(f"[{'ok' if r['ok'] else 'FAIL'}] {r['probe']}: {r['detail']}")
    print(f"scope_classification_parity_accuracy={_score(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
