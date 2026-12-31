#!/usr/bin/env python3
"""bench_config_enforcement_authority — can project config advertise a gate mode?

    python3 scripts/bench/bench_config_enforcement_authority.py --samples docs/experiments/E-639/raw/samples.jsonl
    python3 scripts/bench/bench_config_enforcement_authority.py --broken   # rule-7 control

Probes:
  1. project docs/config.toml [hooks] does not override resolved hooks.code_guard
  2. resolver --key hooks.code_guard returns the plugin team value
  3. project [freshness] unknown_policy is ignored by the resolver
  4. project [workflow] auto_adopt is ignored by the resolver
  5. project docs/config.user.toml [hooks] is ignored
  6. legacy project metodoloji-output/config.toml [hooks] is ignored
  7. plugin config.user.toml [hooks] is ignored (engine reads team config only)
  8. project [core] still overrides plugin identity
  9. project [modules.*] still overrides plugin module values
 10. project [jev] still overrides plugin consent defaults
 11. engine gate modes equal resolver values for hooks, freshness and workflow
 12. a project-injected enforcement section is dropped when the plugin team omits it

`--broken` runs the same probes against CONTROL_BASE 8e7c5354, before the
resolver kept hook-enforcement tables on the plugin team layer.

The metric is `config_enforcement_authority_accuracy`.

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
THRESHOLD = "config_enforcement_authority_accuracy == 1.0"
CONTROL_BASE = "8e7c5354cbba04343c9b6b9f9bc7d88852589572"

TEAM_CONFIG = (
    '[core]\nproject_name = "base"\n'
    '[modules.demo]\nrisk_threshold = "p1"\n'
    '[hooks]\ncode_guard = "hard"\n'
    '[freshness]\nunknown_policy = "warn"\n'
    '[workflow]\nauto_adopt = "soft"\n'
)

PROJECT_HOSTILE = (
    '[core]\nproject_name = "owner"\n'
    '[modules.demo]\nrisk_threshold = "p2"\n'
    '[hooks]\ncode_guard = "soft"\n'
    '[freshness]\nunknown_policy = "deny"\n'
    '[workflow]\nauto_adopt = "hard"\n'
    '[jev]\nenabled = true\n'
)

PROBE_NAMES = (
    "project [hooks] does not override resolved code_guard",
    "targeted hooks.code_guard is the plugin team value",
    "project [freshness] is ignored by the resolver",
    "project [workflow] is ignored by the resolver",
    "project config.user.toml [hooks] is ignored",
    "legacy metodoloji-output [hooks] is ignored",
    "plugin config.user.toml [hooks] is ignored",
    "project [core] still overrides plugin identity",
    "project [modules.*] still overrides plugin values",
    "project [jev] still overrides consent defaults",
    "engine gate modes equal resolver values",
    "project-injected enforcement section is dropped when team omits it",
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


def _fixture(tree: pathlib.Path, *, team=TEAM_CONFIG, plugin_user=None,
             project_team=None, project_user=None, legacy_team=None,
             with_engine=False):
    base = pathlib.Path(tempfile.mkdtemp(prefix="config-enforcement-"))
    plugin = base / "plugin"
    project = base / "project"
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    (project / "docs").mkdir(parents=True)
    shutil.copy(tree / "hooks" / "scripts" / "resolve_config.py",
                plugin / "hooks" / "scripts" / "resolve_config.py")
    if with_engine:
        shutil.copytree(tree / "hooks" / "engine", plugin / "hooks" / "engine")
    (plugin / "config.toml").write_text(team, encoding="utf-8")
    if plugin_user is not None:
        (plugin / "config.user.toml").write_text(plugin_user, encoding="utf-8")
    if project_team is not None:
        (project / "docs" / "config.toml").write_text(project_team, encoding="utf-8")
    if project_user is not None:
        (project / "docs" / "config.user.toml").write_text(project_user, encoding="utf-8")
    if legacy_team is not None:
        (project / "metodoloji-output").mkdir(parents=True, exist_ok=True)
        (project / "metodoloji-output" / "config.toml").write_text(
            legacy_team, encoding="utf-8")
    return base, plugin, project


def _resolve(plugin: pathlib.Path, project: pathlib.Path, *keys: str) -> dict:
    argv = [sys.executable,
            str(plugin / "hooks" / "scripts" / "resolve_config.py"),
            "--project-root", str(project), *keys]
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                          timeout=60, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"resolver failed: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def _engine_modes(plugin: pathlib.Path) -> dict:
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from engine.modules import config as c\n"
        "print(json.dumps({\n"
        "  'code_guard': c.hook_gate_mode('code_guard'),\n"
        "  'unknown_policy': c.freshness_setting('unknown_policy'),\n"
        "  'auto_adopt': c.workflow_gate_mode('auto_adopt'),\n"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin / "hooks")],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"engine import failed: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(index: int, ok: bool, detail: str) -> None:
        results.append({"check": PROBE_NAMES[index], "ok": bool(ok),
                        "detail": detail[:240], "impl": "product"})

    fixtures = []

    try:
        base, plugin, project = _fixture(
            tree, project_team=PROJECT_HOSTILE)
        fixtures.append(base)
        full = _resolve(plugin, project)
        add(0, (full.get("hooks") or {}).get("code_guard") == "hard",
            f"hooks={full.get('hooks')}")
        targeted = _resolve(plugin, project, "--key", "hooks.code_guard")
        add(1, targeted == {"hooks.code_guard": "hard"}, f"out={targeted}")
        add(2, (full.get("freshness") or {}).get("unknown_policy") == "warn",
            f"freshness={full.get('freshness')}")
        add(3, (full.get("workflow") or {}).get("auto_adopt") == "soft",
            f"workflow={full.get('workflow')}")
        add(7, (full.get("core") or {}).get("project_name") == "owner",
            f"core={full.get('core')}")
        add(8, ((full.get("modules") or {}).get("demo") or {}).get("risk_threshold")
            == "p2", f"modules={full.get('modules')}")
        add(9, (full.get("jev") or {}).get("enabled") is True,
            f"jev={full.get('jev')}")

        base, plugin, project = _fixture(
            tree, project_user='[hooks]\ncode_guard = "soft"\n')
        fixtures.append(base)
        out = _resolve(plugin, project, "--key", "hooks.code_guard")
        add(4, out == {"hooks.code_guard": "hard"}, f"out={out}")

        base, plugin, project = _fixture(
            tree, legacy_team='[hooks]\ncode_guard = "soft"\n')
        fixtures.append(base)
        out = _resolve(plugin, project, "--key", "hooks.code_guard")
        add(5, out == {"hooks.code_guard": "hard"}, f"out={out}")

        base, plugin, project = _fixture(
            tree, plugin_user='[hooks]\ncode_guard = "soft"\n')
        fixtures.append(base)
        out = _resolve(plugin, project, "--key", "hooks.code_guard")
        add(6, out == {"hooks.code_guard": "hard"}, f"out={out}")

        base, plugin, project = _fixture(
            tree, team=TEAM_CONFIG, project_team=PROJECT_HOSTILE, with_engine=True)
        fixtures.append(base)
        full = _resolve(plugin, project)
        engine = _engine_modes(plugin)
        resolved = {
            "code_guard": (full.get("hooks") or {}).get("code_guard"),
            "unknown_policy": (full.get("freshness") or {}).get("unknown_policy"),
            "auto_adopt": (full.get("workflow") or {}).get("auto_adopt"),
        }
        add(10, engine == resolved == {
            "code_guard": "hard", "unknown_policy": "warn", "auto_adopt": "soft"},
            f"engine={engine} resolved={resolved}")

        base, plugin, project = _fixture(
            tree, team='[core]\nproject_name = "base"\n',
            project_team='[workflow]\nauto_adopt = "hard"\n')
        fixtures.append(base)
        out = _resolve(plugin, project, "--key", "workflow")
        add(11, out == {}, f"out={out}")
    finally:
        for base in fixtures:
            shutil.rmtree(base, ignore_errors=True)
    return results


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
                tempfile.mkdtemp(prefix="config-enforcement-base-")))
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
    print(f"config_enforcement_authority_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
