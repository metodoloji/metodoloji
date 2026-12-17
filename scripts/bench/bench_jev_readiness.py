#!/usr/bin/env python3
"""bench_jev_readiness — does orientation report Jev readiness like the runtime?

    python3 scripts/bench/bench_jev_readiness.py --samples docs/experiments/E-322/raw/samples.jsonl
    python3 scripts/bench/bench_jev_readiness.py --broken   # rule-7 control

The Jev operator guide asks projects to enable a surface allowlist, but a
project can enable Jev and still be unable to make a single call (missing key,
world-readable key, egress off, no valid surface, invalid config). The digest
must surface those blockers in NEXT instead of reading as active, and its
readiness check must agree with `jev.py status`: runtime owns the config/key
rules (env vs file precedence, TYPESAFE_API_KEY_FILE, stripping, key
permissions, key validity).

The closed fixture set walks every readiness branch through the shipped CLI,
plus the two guide regressions: skill instructions must name the plugin guide
path, and the operator guide must carry the activation checklist.

`--broken` runs the same probes against CONTROL_BASE 29b8229, which has the
pre-fix orient (no Jev readiness) and the stale project guide paths.

The metric is `jev_readiness_accuracy`.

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
THRESHOLD = "jev_readiness_accuracy == 1.0"
CONTROL_BASE = "29b8229"

DISABLED = (
    '[jev]\nenabled = false\negress = "off"\nsurfaces = []\n'
)
ENABLED = (
    '[jev]\nenabled = true\negress = "redacted"\n'
    'surfaces = ["record-preflight"]\n'
)

PROBE_NAMES = (
    "disabled config stays silent",
    "enabled without a key warns in NEXT with key absent",
    "world-readable key is reported as key-permissions",
    "owner-readable key is ready and quiet",
    "TYPESAFE_API_KEY env overrides the file",
    "invalid TYPESAFE_API_KEY env is reported as key-invalid",
    "TYPESAFE_API_KEY_FILE external key is accepted",
    "missing TYPESAFE_API_KEY_FILE is reported as key-missing",
    "egress whitespace-off is normalized and reported",
    "invalid egress is reported as config-error",
    "unknown-only surface list is reported as no surfaces listed",
    "surface names are normalized case-insensitively",
    "skill and command Jev mentions use the plugin guide path",
    "operator guide carries the activation checklist",
)


def _project(tmp: pathlib.Path, name: str, jev_block: str,
             key_mode: int | None = None) -> pathlib.Path:
    root = tmp / name
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "config.toml").write_text(
        '[core]\nproject_name = "p"\n' + jev_block, encoding="utf-8")
    if key_mode is not None:
        key = root / ".metodoloji" / "jev-key"
        key.parent.mkdir(parents=True)
        key.write_text("apikey_test\n", encoding="utf-8")
        key.chmod(key_mode)
    return root


def _run_orient(tree: pathlib.Path, project: pathlib.Path,
                env_extra: dict[str, str] | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("TYPESAFE_API_KEY", "TYPESAFE_API_KEY_FILE")}
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, str(tree / "hooks" / "scripts" / "orient.py"),
         "--json", "--project-root", str(project)],
        capture_output=True, stdin=subprocess.DEVNULL, text=True,
        encoding="utf-8", cwd=str(tree), env=env, timeout=120)
    try:
        return json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {}


def _jev(digest: dict) -> dict:
    value = digest.get("jev")
    return value if isinstance(value, dict) else {}


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(index: int, ok: bool, detail: str) -> None:
        results.append({"check": PROBE_NAMES[index], "ok": bool(ok),
                        "detail": detail, "impl": "product"})

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="jev-readiness-"))
    try:
        project = _project(tmp, "disabled", DISABLED)
        digest = _run_orient(tree, project)
        jev = _jev(digest)
        add(0, jev.get("enabled") is False
            and not any("Jev is enabled" in s for s in digest.get("next_steps", [])),
            f"jev={jev}")

        project = _project(tmp, "missing-key", ENABLED)
        digest = _run_orient(tree, project)
        jev = _jev(digest)
        add(1, jev.get("enabled") is True and jev.get("ready") is False
            and "key absent" in (jev.get("issues") or [])
            and any("Jev is enabled" in s and "jev.py status" in s
                    for s in digest.get("next_steps", [])),
            f"jev={jev}")

        project = _project(tmp, "key-644", ENABLED, key_mode=0o644)
        jev = _jev(_run_orient(tree, project))
        add(2, jev.get("ready") is False
            and "key-permissions" in (jev.get("issues") or []),
            f"jev={jev}")

        project = _project(tmp, "key-600", ENABLED, key_mode=0o600)
        digest = _run_orient(tree, project)
        jev = _jev(digest)
        add(3, jev.get("ready") is True and not (jev.get("issues") or [])
            and not any("Jev is enabled" in s for s in digest.get("next_steps", [])),
            f"jev={jev}")

        project = _project(tmp, "env-key", ENABLED)
        jev = _jev(_run_orient(tree, project,
                               {"TYPESAFE_API_KEY": "apikey_test"}))
        add(4, jev.get("ready") is True, f"jev={jev}")

        project = _project(tmp, "env-key-invalid", ENABLED)
        jev = _jev(_run_orient(tree, project,
                               {"TYPESAFE_API_KEY": "x" * 513}))
        add(5, jev.get("ready") is False
            and "key-invalid" in (jev.get("issues") or []), f"jev={jev}")

        project = _project(tmp, "env-key-file", ENABLED)
        external = tmp / "external-key"
        external.write_text("apikey_external\n", encoding="utf-8")
        external.chmod(0o600)
        jev = _jev(_run_orient(tree, project,
                               {"TYPESAFE_API_KEY_FILE": str(external)}))
        add(6, jev.get("ready") is True, f"jev={jev}")

        project = _project(tmp, "env-key-file-missing", ENABLED)
        jev = _jev(_run_orient(
            tree, project,
            {"TYPESAFE_API_KEY_FILE": str(tmp / "no-such-key")}))
        add(7, jev.get("ready") is False
            and "key-missing" in (jev.get("issues") or []), f"jev={jev}")

        project = _project(
            tmp, "egress-space",
            '[jev]\nenabled = true\negress = " off "\n'
            'surfaces = ["record-preflight"]\n',
            key_mode=0o600)
        jev = _jev(_run_orient(tree, project))
        add(8, jev.get("ready") is False
            and "egress is off" in (jev.get("issues") or []), f"jev={jev}")

        project = _project(
            tmp, "egress-invalid",
            '[jev]\nenabled = true\negress = "sideways"\n'
            'surfaces = ["record-preflight"]\n',
            key_mode=0o600)
        jev = _jev(_run_orient(tree, project))
        add(9, jev.get("ready") is False
            and "config-error" in (jev.get("issues") or []), f"jev={jev}")

        project = _project(
            tmp, "unknown-surface",
            '[jev]\nenabled = true\negress = "redacted"\n'
            'surfaces = ["unknown-surface"]\n',
            key_mode=0o600)
        jev = _jev(_run_orient(tree, project))
        add(10, jev.get("ready") is False
            and "no surfaces listed" in (jev.get("issues") or []), f"jev={jev}")

        project = _project(
            tmp, "normalized-surface",
            '[jev]\nenabled = true\negress = "redacted"\n'
            'surfaces = [" RECORD-PREFLIGHT "]\n',
            key_mode=0o600)
        jev = _jev(_run_orient(tree, project))
        add(11, jev.get("ready") is True, f"jev={jev}")

        jev_mention = re.compile(r"\bjev\b|JEV\.md", re.IGNORECASE)
        offenders = []
        for root in (tree / "skills", tree / "commands"):
            for path in root.rglob("*.md"):
                rel = path.relative_to(tree).as_posix()
                text = path.read_text(encoding="utf-8")
                if not jev_mention.search(text):
                    continue
                if "{metodoloji-root}/docs/JEV.md" not in text:
                    offenders.append(f"{rel}: missing")
                for match in re.finditer(r"docs/JEV\.md", text):
                    prefix = text[
                        max(0, match.start() - len("{metodoloji-root}/")):
                        match.start()]
                    if prefix != "{metodoloji-root}/":
                        offenders.append(f"{rel}: stale")
        add(12, not offenders, f"offenders={offenders[:4]}")

        guide = (tree / "docs" / "JEV.md").read_text(encoding="utf-8")
        checklist = ("Project activation checklist" in guide
                     and "chmod 600 .metodoloji/jev-key" in guide
                     and "--dry-run" in guide
                     and "--note-out -" in guide)
        add(13, checklist, f"checklist={checklist}")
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
                tempfile.mkdtemp(prefix="jev-readiness-base-")))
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
    print(f"jev_readiness_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
