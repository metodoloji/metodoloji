#!/usr/bin/env python3
"""bench_jev_config_contract — do shipped Jev config blocks state the active contract?

    python3 scripts/bench/bench_jev_config_contract.py --samples docs/experiments/E-351/raw/samples.jsonl
    python3 scripts/bench/bench_jev_config_contract.py --broken   # rule-7 control

E-348 aligned the guide, README and plan prose with the required-when-active
Jev call-site contract, but the shipped default config comments and the plan's
README row still called Jev "optional semantic review" or "the optional tool".
This bench pins the shipped config blocks, the plan row, the guide/plan
agreement and the boundary guard.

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
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "jev_config_contract_accuracy == 1.0"
CONTROL_BASE = "bdc13e8"


def _read(tree: pathlib.Path, rel: str) -> str:
    return (tree / rel).read_text(encoding="utf-8")


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "ok": bool(ok),
                        "detail": detail, "impl": "product"})

    for rel in ("config.toml", "docs/config.toml"):
        text = _read(tree, rel)
        lowered = text.lower()
        add(f"{rel} default block keeps opt-in advisory wording and states the required call site",
            "opt-in advisory semantic review" in lowered
            and "off by default" in lowered
            and "call site is required" in lowered
            and "optional semantic review" not in lowered,
            "config block aligned")

    plan = _read(tree, "docs/specs/spec-jev-integration/implementation.md")
    plan_lower = plan.lower()
    add("implementation plan default block comment matches the active-call contract",
        "opt-in advisory semantic review" in plan_lower
        and "call site is required" in plan_lower
        and "optional semantic review" not in plan_lower,
        "plan config block aligned")

    add("implementation plan file table no longer calls the tool optional",
        "optional tool" not in plan_lower
        and "whose listed call sites are required" in plan_lower,
        "plan README row aligned")

    guide = _read(tree, "docs/JEV.md").lower()
    readme = _read(tree, "README.md").lower()
    add("guide, README and plan still agree the listed surface's call site is required",
        "required call site when listed" in guide
        and "call site is required" in readme
        and "makes the call required when the surface is active"
        in " ".join(plan_lower.split()),
        "guide/README/plan coherent")

    boundary = _read(tree, "hooks/scripts/tests/test_jev_boundary.py")
    add("boundary tests pin the stale config and plan phrases",
        "config.toml" in boundary
        and "optional semantic review" in boundary
        and "call site is required" in boundary
        and "optional tool" in boundary,
        "boundary guard extended")

    plugin_cfg = tomllib.loads(_read(tree, "config.toml"))
    project_cfg = tomllib.loads(_read(tree, "docs/config.toml"))
    jev = project_cfg.get("jev") or {}
    add("preserved invariant: default configs still parse and keep Jev off by default",
        "jev" not in plugin_cfg
        and jev.get("enabled") is False
        and jev.get("egress") == "off"
        and jev.get("surfaces") == [],
        "configs parse with Jev disabled")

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
                tempfile.mkdtemp(prefix="jev-config-contract-base-")))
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
    print(f"jev_config_contract_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
