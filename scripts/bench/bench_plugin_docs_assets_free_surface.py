#!/usr/bin/env python3
"""bench_plugin_docs_assets_free_surface — are plugin guide assets free in self-mod?

    python3 scripts/bench/bench_plugin_docs_assets_free_surface.py --samples docs/experiments/E-516/raw/samples.jsonl
    python3 scripts/bench/bench_plugin_docs_assets_free_surface.py --broken   # rule-7 control

Probes:
  1. docs/assets/ is a conditional plugin-free prefix ending with a slash
  2. self-modification frees every shipped docs/assets/readme/*.html guide
  3. self-modification frees a future guide under docs/assets/
  4. an ordinary project keeps docs/assets/readme/chain-guide.html gated
  5. self-modification still frees hooks/ and scripts/ plugin trees
  6. self-modification still gates product code under src/
  7. an ordinary project still gates the hooks/ plugin tree

`--broken` runs the same probes against HEAD/9ca236c9, where docs/assets/ was not
in PLUGIN_FREE_PREFIXES and all ten committed readme guide HTML files were
reported as code-scope misses.

The metric is `plugin_docs_assets_free_surface_rate`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "plugin_docs_assets_free_surface_rate == 1.0"
CONTROL_BASE = "9ca236c9"

PROBE_NAMES = (
    "docs/assets/ is a conditional plugin-free prefix ending with a slash",
    "self-modification frees every shipped docs/assets/readme/*.html guide",
    "self-modification frees a future guide under docs/assets/",
    "an ordinary project keeps docs/assets/readme/chain-guide.html gated",
    "self-modification still frees hooks/ and scripts/ plugin trees",
    "self-modification still gates product code under src/",
    "an ordinary project still gates the hooks/ plugin tree",
)


def _load(tree: pathlib.Path):
    for name in [n for n in sys.modules if n == "modules" or n.startswith("modules.")]:
        del sys.modules[name]
    engine = str(tree / "hooks" / "engine")
    if engine in sys.path:
        sys.path.remove(engine)
    sys.path.insert(0, engine)
    import modules.config as config
    import modules.utils as utils
    return config, utils


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []
    saved = {k: os.environ.get(k)
             for k in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR")}
    ordinary = None
    try:
        os.environ.pop("OPENHANDS_PROJECT_DIR", None)
        os.environ["CLAUDE_PROJECT_DIR"] = str(tree)
        config, utils = _load(tree)

        def add(name: str, ok: bool, detail: str) -> None:
            results.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "product"})

        prefix = "docs/assets/"
        add(PROBE_NAMES[0],
            prefix in config.PLUGIN_FREE_PREFIXES
            and prefix not in config.FREE_PREFIXES
            and prefix.endswith("/"),
            f"plugin={prefix in config.PLUGIN_FREE_PREFIXES} "
            f"plain={prefix in config.FREE_PREFIXES}")

        guides = sorted((tree / "docs" / "assets" / "readme").glob("*.html"))
        freed = [g.name for g in guides
                 if utils.is_free(str(g.relative_to(tree)))]
        add(PROBE_NAMES[1],
            len(guides) == 10 and len(freed) == len(guides),
            f"guides={len(guides)} freed={len(freed)}")

        add(PROBE_NAMES[2],
            utils.is_free("docs/assets/readme/new-guide.html") is True,
            "future guide free="
            f"{utils.is_free('docs/assets/readme/new-guide.html')}")

        ordinary = pathlib.Path(tempfile.mkdtemp(prefix="ordinary-proj-"))
        os.environ["CLAUDE_PROJECT_DIR"] = str(ordinary)
        add(PROBE_NAMES[3],
            utils.is_free("docs/assets/readme/chain-guide.html") is False,
            "ordinary guide free="
            f"{utils.is_free('docs/assets/readme/chain-guide.html')}")

        os.environ["CLAUDE_PROJECT_DIR"] = str(tree)
        add(PROBE_NAMES[4],
            utils.is_free("hooks/engine/main.py") is True
            and utils.is_free("scripts/check-plugin.sh") is True,
            f"hooks={utils.is_free('hooks/engine/main.py')} "
            f"scripts={utils.is_free('scripts/check-plugin.sh')}")

        add(PROBE_NAMES[5],
            utils.is_free("src/app.py") is False,
            f"src={utils.is_free('src/app.py')}")

        os.environ["CLAUDE_PROJECT_DIR"] = str(ordinary)
        add(PROBE_NAMES[6],
            utils.is_free("hooks/engine/main.py") is False,
            f"ordinary hooks={utils.is_free('hooks/engine/main.py')}")
    except Exception as exc:
        while len(results) < len(PROBE_NAMES):
            results.append({"check": PROBE_NAMES[len(results)], "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "product"})
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if ordinary is not None:
            shutil.rmtree(ordinary, ignore_errors=True)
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
                tempfile.mkdtemp(prefix="docs-assets-free-base-")))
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
    print(f"plugin_docs_assets_free_surface_rate={ok / n:.2f} ({ok}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
