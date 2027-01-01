#!/usr/bin/env python3
"""bench_guides_theme — do the hosted guides use the landing page theme?

    python3 scripts/bench/bench_guides_theme.py --samples docs/experiments/E-649/raw/samples.jsonl
    python3 scripts/bench/bench_guides_theme.py --broken   # rule-7 control

Probes:
  1. site/assets/guides.css maps every guide variable to the exact landing token in
     site/assets/styles.css :root
  2. every CSS variable the ten guides reference is defined in guides.css
  3. guides.css sets color-scheme dark and keeps colour literals inside :root
  4. scripts/build-guides.py copies the five guides unchanged except the stylesheet
     link inserted before </head>
  5. the Pages workflow builds the guides with build-guides.py, triggers on the guide
     sources and no longer copies them with cp
  6. the landing page footer links all five local guides

`--broken` runs the same probes against CONTROL_BASE 872c0a50, where the guide
theme stylesheet and builder scripts did not exist yet.

The metric is `guides_theme_contract_accuracy`. Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "guides_theme_contract_accuracy == 1.0"
CONTROL_BASE = "872c0a50"

GUIDES = (
    "chain-guide.html",
    "blackboard-guide.html",
    "handoff-guide.html",
    "workflow-guide.html",
    "skills-guide.html",
)

# guide variable -> landing token in site/assets/styles.css
TOKEN_MAP = {
    "background": "bg",
    "foreground": "ink",
    "card": "panel",
    "card-foreground": "ink",
    "muted": "panel-2",
    "muted-foreground": "muted",
    "border": "line-strong",
    "primary": "cyan",
    "primary-foreground": "ink-on-accent",
    "secondary": "panel-3",
    "secondary-foreground": "ink",
    "accent": "panel-3",
    "accent-foreground": "ink",
    "destructive": "red",
    "chart-1": "cyan",
    "chart-2": "green",
    "chart-3": "amber",
    "chart-4": "cyan-bright",
    "chart-5": "red",
    "font-sans": "sans",
    "font-mono": "mono",
    "radius": "radius",
}

THEME_LINK = '<link rel="stylesheet" href="../assets/guides.css" />\n'


def _base_tree(dest: pathlib.Path) -> pathlib.Path:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", CONTROL_BASE],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"cannot archive {CONTROL_BASE}: {out.stderr[:200]!r}")
    with tarfile.open(fileobj=__import__("io").BytesIO(out.stdout)) as archive:
        archive.extractall(dest)
    return dest


def _root_vars(text: str) -> dict[str, str]:
    match = re.search(r":root\s*\{(.*?)\n\}", text, re.S)
    if not match:
        return {}
    pairs = re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", match.group(1))
    return {name: " ".join(value.split()) for name, value in pairs}


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(index: int, ok: bool, detail: str) -> None:
        results.append({"check": PROBE_NAMES[index], "ok": bool(ok), "detail": detail})

    theme_path = tree / "site" / "assets" / "guides.css"
    styles_path = tree / "site" / "assets" / "styles.css"
    theme_text = theme_path.read_text(encoding="utf-8", errors="replace") if theme_path.is_file() else ""
    styles_text = styles_path.read_text(encoding="utf-8", errors="replace") if styles_path.is_file() else ""

    # 1. Every guide variable equals the landing token it mirrors.
    site = _root_vars(styles_text)
    theme = _root_vars(theme_text)
    mismatches = {}
    for guide_var, token in TOKEN_MAP.items():
        expected = site.get(f"--{token}")
        actual = theme.get(f"--{guide_var}")
        if expected is None or actual != expected:
            mismatches[guide_var] = (actual, expected)
    add(0, theme_path.is_file() and not mismatches, f"mismatches={mismatches}")

    # 2. Every variable referenced by the ten guides is defined.
    readme = tree / "docs" / "assets" / "readme"
    used: set[str] = set()
    for path in sorted(readme.glob("*.html")):
        used.update(re.findall(r"var\((--[a-z0-9-]+)", path.read_text(
            encoding="utf-8", errors="replace")))
    missing = sorted(used - set(theme))
    add(1, bool(used) and not missing, f"used={len(used)} missing={missing}")

    # 3. Dark scheme and no colour literal outside :root.
    root_match = re.search(r":root\s*\{.*?\n\}", theme_text, re.S)
    outside = theme_text
    if root_match:
        outside = theme_text[:root_match.start()] + theme_text[root_match.end():]
    literals = re.findall(
        r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)", outside)
    dark = re.search(r"color-scheme\s*:\s*dark\s*;", theme_text) is not None
    add(2, bool(theme_text) and root_match is not None and dark and not literals,
        f"root={root_match is not None} dark={dark} literals={len(literals)}")

    # 4. Builder copies the five guides with only the theme link added.
    builder = tree / "scripts" / "build-guides.py"
    build_ok = False
    build_detail = "missing builder"
    if builder.is_file() and theme_path.is_file() and readme.is_dir():
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="guides-theme-"))
        try:
            (tmp / "scripts").mkdir(parents=True)
            (tmp / "site" / "assets").mkdir(parents=True)
            shutil.copy2(builder, tmp / "scripts" / "build-guides.py")
            shutil.copy2(theme_path, tmp / "site" / "assets" / "guides.css")
            shutil.copytree(readme, tmp / "docs" / "assets" / "readme")
            proc = subprocess.run(
                [sys.executable, str(tmp / "scripts" / "build-guides.py")],
                capture_output=True, text=True, timeout=60,
                cwd=str(tmp), stdin=subprocess.DEVNULL)
            problems = []
            if proc.returncode != 0:
                problems.append((proc.stderr or proc.stdout).strip()[:160])
            for name in GUIDES:
                source = (readme / name).read_text(encoding="utf-8", errors="replace")
                expected = source.replace("</head>", THEME_LINK + "</head>", 1)
                out = tmp / "site" / "guides" / name
                if not out.is_file():
                    problems.append(f"{name}: not built")
                    continue
                actual = out.read_text(encoding="utf-8", errors="replace")
                if actual != expected:
                    problems.append(f"{name}: content differs")
            if (tmp / "site" / "guides").is_dir():
                extra = sorted(p.name for p in (tmp / "site" / "guides").iterdir()
                               if p.name not in GUIDES)
                if extra:
                    problems.append(f"extra outputs: {extra}")
            build_ok = not problems
            build_detail = f"problems={problems}" if problems else "5 guides themed"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    add(3, build_ok, build_detail)

    # 5. Pages workflow uses the builder and triggers on its inputs.
    workflow = tree / ".github" / "workflows" / "pages.yml"
    wf_text = workflow.read_text(encoding="utf-8", errors="replace") if workflow.is_file() else ""
    wf_problems = []
    if "python3 scripts/build-guides.py" not in wf_text:
        wf_problems.append("builder step missing")
    if "cp docs/assets/readme" in wf_text:
        wf_problems.append("old cp step still present")
    for name in GUIDES:
        if f"docs/assets/readme/{name}" not in wf_text:
            wf_problems.append(f"path trigger missing {name}")
    if '"scripts/build-guides.py"' not in wf_text:
        wf_problems.append("path trigger missing builder")
    add(4, not wf_problems, f"problems={wf_problems}")

    # 6. Landing footer links the five local guides.
    index_path = tree / "site" / "index.html"
    index_text = index_path.read_text(encoding="utf-8", errors="replace") if index_path.is_file() else ""
    missing_links = [n for n in GUIDES if f'href="guides/{n}"' not in index_text]
    add(5, not missing_links, f"missing={missing_links}")

    return results


PROBE_NAMES = (
    "guides.css maps guide variables to the landing tokens",
    "every variable used by the ten guides is defined",
    "guides.css sets dark scheme and keeps colour literals in :root",
    "build-guides.py copies the five guides with only the theme link added",
    "Pages workflow builds guides with build-guides.py and triggers on sources",
    "landing footer links the five local guides",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", default=None,
                        help="write one JSON object per line here")
    parser.add_argument("--broken", action="store_true",
                        help="rule-7 control: run the probes against CONTROL_BASE")
    parser.add_argument("--skip-suite", action="store_true",
                        help="accepted for the runner; this bench runs no pytest suite")
    args = parser.parse_args()

    base_root = None
    try:
        if args.broken:
            base_root = _base_tree(pathlib.Path(
                tempfile.mkdtemp(prefix="guides-theme-base-")))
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
        with path.open("w", encoding="utf-8") as handle:
            for item in results:
                handle.write(json.dumps(
                    {**item, "impl": "product"}, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"guides_theme_contract_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
