#!/usr/bin/env python3
"""bench_jev_call_sites — do enabled Jev surfaces have required call sites?

    python3 scripts/bench/bench_jev_call_sites.py --samples docs/experiments/E-347/raw/samples.jsonl
    python3 scripts/bench/bench_jev_call_sites.py --broken   # rule-7 control

A project can enable Jev and list a surface, yet every skill still called the
call site "Optional" while orientation never showed which surfaces were active.
The fix keeps Jev advisory but makes an enabled surface a required workflow
call site: the digest exposes `jev.surfaces` (JSON and human text), every
owning skill says the call is required when active, and the operator guide maps
each surface to its caller. The review triage step also pins the findings
schema and CLI flags so a checker cannot drift from `jev.py review`.

The metric is `jev_call_sites_accuracy`.

Deterministic, offline, stdlib only.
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
THRESHOLD = "jev_call_sites_accuracy == 1.0"
CONTROL_BASE = "02c4724"

DISABLED = (
    '[core]\nproject_name = "p"\n'
    '[jev]\nenabled = false\negress = "off"\n'
    'surfaces = ["record-preflight"]\n'
)
ENABLED = (
    '[core]\nproject_name = "p"\n'
    '[jev]\nenabled = true\negress = "redacted"\n'
    'surfaces = ["record-preflight", "review-second-opinion"]\n'
)

SURFACES = (
    ("record-preflight", "jev.py check-record",
     "skills/research-experiment/SKILL.md"),
    ("review-second-opinion", "jev.py review",
     "skills/code-review/steps/step-03-triage.md"),
    ("deferred-dedupe", "jev.py dedupe",
     "skills/code-review/steps/step-04-present.md"),
    ("eval-grading", "jev.py grade", "skills/eval-runner/SKILL.md"),
)

NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+"
    r"(requests|httpx|aiohttp|urllib3|urllib\.request|urllib\.error|"
    r"http\.client|socket)\b")


def _write_project(tmp: pathlib.Path, name: str, config: str,
                   key_mode: int | None = None) -> pathlib.Path:
    root = tmp / name
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "config.toml").write_text(config, encoding="utf-8")
    if key_mode is not None:
        key = root / ".metodoloji" / "jev-key"
        key.parent.mkdir(parents=True)
        key.write_text("apikey_test\n", encoding="utf-8")
        key.chmod(key_mode)
    return root


def _orient(tree: pathlib.Path, project: pathlib.Path,
            json_mode: bool = True) -> tuple[str, dict]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE")}
    cmd = [sys.executable, str(tree / "hooks" / "scripts" / "orient.py"),
           "--project-root", str(project)]
    if json_mode:
        cmd.insert(2, "--json")
    proc = subprocess.run(
        cmd, capture_output=True, stdin=subprocess.DEVNULL, text=True,
        encoding="utf-8", cwd=str(tree), env=env, timeout=120)
    if not json_mode:
        return proc.stdout, {}
    try:
        data = json.loads(proc.stdout)
    except (ValueError, TypeError):
        data = {}
    return proc.stdout, data


def _jev(digest: dict) -> dict:
    value = digest.get("jev")
    return value if isinstance(value, dict) else {}


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok),
                        "detail": detail, "impl": "product"})

    guide = (tree / "docs" / "JEV.md").read_text(encoding="utf-8")
    lowered = guide.lower()
    add("operator guide states active surfaces are required call sites while advisory",
        "required workflow step" in lowered
        and "never changes a decision" in lowered
        and "not optional once a project lists a surface" in lowered,
        "required workflow call site contract present")

    missing = []
    for surface, command, owner in SURFACES:
        table_row = re.search(
            rf"^\|\s*`{re.escape(surface)}`\s*\|\s*`{re.escape(command)}`\s*\|"
            rf"[^\n]*`{re.escape(owner)}`", guide, re.MULTILINE)
        if table_row is None:
            missing.append(f"{surface}->{owner}")
    add("operator guide maps every shipped surface to command and owning skill",
        not missing, f"missing={missing}")

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="jev-call-sites-"))
    try:
        project = _write_project(tmp, "ready", ENABLED, key_mode=0o600)
        _, digest = _orient(tree, project)
        jev = _jev(digest)
        add("orient JSON exposes active jev.surfaces when ready",
            jev.get("enabled") is True and jev.get("ready") is True
            and jev.get("surfaces") == [
                "record-preflight", "review-second-opinion"],
            f"jev={jev}")

        project = _write_project(tmp, "disabled", DISABLED)
        _, digest = _orient(tree, project)
        jev = _jev(digest)
        add("orient JSON reports an empty surface list when disabled",
            jev.get("enabled") is False and jev.get("surfaces") == [],
            f"jev={jev}")

        project = _write_project(tmp, "missing-key", ENABLED)
        _, digest = _orient(tree, project)
        jev = _jev(digest)
        add("orient JSON still exposes surfaces when readiness is blocked",
            jev.get("enabled") is True and jev.get("ready") is False
            and "key absent" in (jev.get("issues") or [])
            and jev.get("surfaces") == [
                "record-preflight", "review-second-opinion"],
            f"jev={jev}")

        project = _write_project(tmp, "human-ready", ENABLED, key_mode=0o600)
        out, _ = _orient(tree, project, json_mode=False)
        expected = ("jev             : enabled (ready) — surfaces: "
                    "record-preflight, review-second-opinion")
        add("orient human digest prints configured surfaces when enabled",
            expected in out and "surfaces:" in out, f"line={expected!r}")

        project = _write_project(tmp, "human-disabled", DISABLED)
        out, _ = _orient(tree, project, json_mode=False)
        add("orient human digest omits surfaces when Jev is disabled",
            "surfaces:" not in out and "jev             : enabled" not in out,
            "disabled digest has no surface suffix")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    skill = (tree / "skills" / "research-experiment" / "SKILL.md").read_text(
        encoding="utf-8")
    add("research-experiment requires active record-preflight before measurement",
        "required when active" in skill.lower()
        and "record-preflight" in skill
        and "jev.py check-record" in skill
        and "{metodoloji-root}/docs/JEV.md" in skill
        and "Semantic Review: unavailable" in skill
        and "optional semantic pre-flight" not in skill.lower(),
        "record-preflight call site required")

    triage = (tree / "skills" / "code-review" / "steps" /
              "step-03-triage.md").read_text(encoding="utf-8")
    add("code-review triage requires active review-second-opinion with schema/flags",
        "required when active" in triage.lower()
        and "review-second-opinion" in triage
        and "jev.py review" in triage
        and "metodoloji.findings/v1" in triage
        and all(field in triage for field in (
            "triage_severity", "review_mode", "review_id"))
        and "--findings" in triage and "--out" in triage
        and "review-findings-<story-key>.json" in triage
        and "review-findings-<story-key>.jev.json" in triage
        and "optional second opinion" not in triage.lower(),
        "review-second-opinion call site/schema coherent")

    present = (tree / "skills" / "code-review" / "steps" /
               "step-04-present.md").read_text(encoding="utf-8")
    add("code-review presentation requires active deferred-dedupe",
        "required when active" in present.lower()
        and "deferred-dedupe" in present
        and "jev.py dedupe" in present
        and "{metodoloji-root}/docs/JEV.md" in present
        and "Deferred dedupe: unavailable" in present
        and "optional duplicate check" not in present.lower(),
        "deferred-dedupe call site required")

    runner = (tree / "skills" / "eval-runner" / "SKILL.md").read_text(
        encoding="utf-8")
    add("eval-runner requires active eval-grading and roots resolve_config",
        "required when active" in runner.lower()
        and "eval-grading" in runner
        and "jev.py grade" in runner
        and "{metodoloji-root}/docs/JEV.md" in runner
        and "{metodoloji-root}/hooks/scripts/resolve_config.py --key jev"
        in runner
        and "--key jev" in runner
        and "grade pre-pass: unavailable" in runner
        and "optional jev pre-pass" not in runner.lower(),
        "eval-grading call site required with rooted helper")

    review = (tree / "skills" / "code-review" / "SKILL.md").read_text(
        encoding="utf-8")
    add("code-review orient step reads jev.surfaces as required-when-active",
        "jev.surfaces" in review
        and "required" in review.lower()
        and "never a gate" in review.lower()
        and "{metodoloji-root}/docs/JEV.md" in review,
        "orient digest guidance present")

    unrooted = []
    for rel in ("skills/research-experiment/SKILL.md",
                "skills/code-review/SKILL.md",
                "skills/code-review/steps/step-03-triage.md",
                "skills/code-review/steps/step-04-present.md",
                "skills/eval-runner/SKILL.md"):
        text = (tree / rel).read_text(encoding="utf-8")
        for match in re.finditer(
                r"python3\s+(\S*(?:hooks/scripts/(?:jev|resolve_config)\.py|"
                r"scripts/prepass_cases\.py))", text):
            target = match.group(1)
            if not target.startswith(("{metodoloji-root}/", "{skill-root}/")):
                unrooted.append(f"{rel}: {target}")
    add("shipped Jev call-site commands use rooted script paths",
        not unrooted, f"unrooted={unrooted}")

    network = []
    hooks = tree / "hooks"
    for path in hooks.rglob("*.py"):
        if "tests" in path.parts or path.name == "jev_runtime.py":
            continue
        for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            if NETWORK_IMPORT.match(line):
                network.append(
                    f"{path.relative_to(tree).as_posix()}:{number}")
    invariant = (not network
                 and "not a gate, not a check, not an approval" in lowered
                 and "advisory" in lowered)
    add("Jev stays advisory and hooks import no network client",
        invariant, f"network={network[:4]}")

    return results


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(
            f"cannot archive {CONTROL_BASE[:12]}: {out.stderr[:160]!r}")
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
                tempfile.mkdtemp(prefix="jev-call-sites-base-")))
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
    print(f"jev_call_sites_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
