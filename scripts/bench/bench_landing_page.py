#!/usr/bin/env python3
"""bench_landing_page — does the metodoloji landing page stay real and self-contained?

    python3 scripts/bench/bench_landing_page.py --samples docs/experiments/E-648/raw/samples.jsonl
    python3 scripts/bench/bench_landing_page.py --broken   # rule-7 control

Probes:
  1. the page declares language, viewport, title and software metas
  2. the page loads only local scripts, styles and assets
  3. the required sections and exactly one h1 exist
  4. every in-page anchor resolves to an element
  5. every element id used by app.js exists in the page
  6. app.js passes a node syntax check
  7. the stylesheet carries responsive, focus and reduced-motion rules
  8. embedded corpus stats match the repository records
  9. embedded monthly, control and bench data match the repository records
 10. scripts/build-landing-data.py --check regenerates the current data file
 11. all four runtimes and their exact install commands appear
 12. chain stages, tiers, the honesty note and no placeholder text appear
 13. interactive controls are wired with explicit button types and labels
 14. the stylesheet routes every colour through :root and animates only compositor properties
 15. the page clears the Hallmark floor: stamp, no eyebrows, no tracked caps, no middots, tight hero

`--broken` runs the same probes against CONTROL_BASE 22290b2f, before the site and
its data builder existed.

The metric is `landing_page_contract_accuracy`. Deterministic, offline, stdlib only
(plus `node --check` when node is available).

The page must never show a number the repository cannot back: probes 8 and 9
recompute the counts from docs/experiments, scripts/bench and skills/ themselves.
"""

from __future__ import annotations

import argparse
import calendar
import html
import io
import json
import pathlib
import re
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
THRESHOLD = "landing_page_contract_accuracy == 1.0"
CONTROL_BASE = "22290b2f203e72777c405f982a63e4074c4f24c5"

PROBE_NAMES = (
    "page declares language, viewport, title and software metas",
    "page loads only local scripts, styles and assets",
    "required sections and one h1 exist",
    "every in-page anchor resolves to an element",
    "every element id used by app.js exists in the page",
    "app.js passes node syntax check",
    "stylesheet carries responsive, focus and reduced-motion rules",
    "embedded corpus stats match repository records",
    "embedded monthly, control and bench data match records",
    "build script regenerates the current data file",
    "all four runtimes and exact install commands appear",
    "chain stages, tiers, honesty note and no placeholders appear",
    "interactive controls are wired with explicit types and labels",
    "stylesheet routes every colour through :root and animates transform only",
    "page clears the Hallmark floor: stamp, no eyebrows, no tracked caps, tight hero",
)

REQUIRED_SECTIONS = (
    "top", "gates", "chain", "session", "evidence", "guarantees",
    "skills", "install",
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


def _field(text: str, name: str) -> str:
    match = re.search(r"^- \*\*" + re.escape(name) + r":\*\* (.+)$", text,
                      re.MULTILINE)
    return match.group(1).strip() if match else ""


def _normalize_date(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"\d\d\.\d\d\.\d{4}", value):
        day, month, year = value.split(".")
        return f"{year}-{month}-{day}"
    return value


def _load_data(text: str) -> dict:
    match = re.search(r"window\.METODOLOJI_DATA\s*=\s*(\{.*\})\s*;\s*$",
                      text, re.DOTALL)
    if not match:
        raise ValueError("window.METODOLOJI_DATA assignment not found")
    return json.loads(match.group(1))


def _repo_facts(tree: pathlib.Path) -> dict:
    experiments_dir = tree / "docs" / "experiments"
    records = []
    if experiments_dir.is_dir():
        for path in sorted(experiments_dir.glob("E-*.md")):
            if not re.fullmatch(r"E-\d+", path.stem):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            decision = _field(text, "Decision")
            if decision.startswith("APPROVED"):
                verdict = "APPROVED"
            elif decision.startswith("REJECTED"):
                verdict = "REJECTED"
            else:
                verdict = "DRAFT"
            raw = _field(text, "Raw Results")
            measured = re.search(r"measured=([0-9.]+)", raw)
            control_match = re.search(r"measured\s+([0-9.]+)",
                                      _field(text, "Falsifiability"))
            records.append({
                "id": path.stem,
                "verdict": verdict,
                "date": _normalize_date(_field(text, "Date")),
                "measured": float(measured.group(1)) if measured else None,
                "control": float(control_match.group(1))
                if control_match else None,
            })

    months: dict[str, int] = {}
    controls: list[float] = []
    latest = ""
    for row in records:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", row["date"]):
            months[row["date"][:7]] = months.get(row["date"][:7], 0) + 1
            if row["date"] > latest:
                latest = row["date"]
        if row["control"] is not None:
            controls.append(row["control"])
    partial_months = {}
    for month in months:
        year, number = (int(part) for part in month.split("-"))
        partial_months[month] = (
            month == latest[:7]
            and int(latest[8:10]) < calendar.monthrange(year, number)[1])

    histogram = [0] * 10
    for value in controls:
        histogram[min(9, max(0, int(value * 10)))] += 1

    skills_dir = tree / "skills"
    skills = sorted(skills_dir.glob("*/SKILL.md")) if skills_dir.is_dir() else []
    tomls = sorted(skills_dir.rglob("customize.toml")) if skills_dir.is_dir() else []
    benches_dir = tree / "scripts" / "bench"
    benches = sorted(benches_dir.glob("bench_*.py")) if benches_dir.is_dir() else []

    return {
        "records": {row["id"]: row for row in records},
        "experiments": len(records),
        "approved": sum(1 for r in records if r["verdict"] == "APPROVED"),
        "rejected": sum(1 for r in records if r["verdict"] == "REJECTED"),
        "draft": sum(1 for r in records if r["verdict"] == "DRAFT"),
        "months": months,
        "partial_months": partial_months,
        "controls": len(controls),
        "median": round(statistics.median(controls), 2) if controls else 0.0,
        "control_zero": sum(1 for v in controls if v == 0.0),
        "histogram": histogram,
        "skills": len(skills),
        "tomls": len(tomls),
        "benches": len(benches),
    }


def _probes(tree: pathlib.Path) -> list[dict]:
    results: list[dict] = []

    def add(index: int, ok: bool, detail: str) -> None:
        results.append({"check": PROBE_NAMES[index], "ok": bool(ok),
                        "detail": detail[:300], "impl": "product"})

    site = tree / "site"
    index_path = site / "index.html"
    app_path = site / "assets" / "app.js"
    css_path = site / "assets" / "styles.css"
    data_path = site / "assets" / "data.js"

    if not index_path.is_file():
        for index in range(len(PROBE_NAMES)):
            add(index, False, f"site/index.html missing under {tree}")
        return results

    raw_html = index_path.read_text(encoding="utf-8", errors="replace")
    page = html.unescape(raw_html)
    app = app_path.read_text(encoding="utf-8", errors="replace") \
        if app_path.is_file() else ""
    css = css_path.read_text(encoding="utf-8", errors="replace") \
        if css_path.is_file() else ""
    ids = set(re.findall(r'\bid="([^"]+)"', page))

    # 1. Document contract and software page metas.
    checks = [
        '<html lang="en"' in page,
        'name="viewport"' in page and "width=device-width" in page,
        "<title>" in page and "metodoloji" in page.split("<title>", 1)[1].split("</title>", 1)[0],
        'name="description"' in page,
        'name="page-type" content="software"' in page,
        'name="site-kind" content="software"' in page,
    ]
    add(0, all(checks), f"checks={checks}")

    # 2. Self-contained: no remote script/style/font loads; local assets exist.
    remote = re.findall(
        r'<(?:script|link|img)\b[^>]*\b(?:src|href)="(https?://[^"]+)"', raw_html)
    local_assets = re.findall(r'\b(?:src|href)="(assets/[^"]+)"', raw_html)
    missing_assets = [ref for ref in local_assets
                      if not (site / ref.split("?", 1)[0]).is_file()]
    fonts_css = "fonts.googleapis" in css or "@import url(http" in css
    add(1, not remote and not missing_assets and not fonts_css
        and app_path.is_file() and css_path.is_file() and data_path.is_file(),
        f"remote={remote} missing_assets={missing_assets} fonts={fonts_css}")

    # 3. Required sections, one h1, section labels.
    missing_sections = [sid for sid in REQUIRED_SECTIONS if f'id="{sid}"' not in page]
    h1_count = len(re.findall(r"<h1\b", page))
    add(2, not missing_sections and h1_count == 1,
        f"missing_sections={missing_sections} h1_count={h1_count}")

    # 4. Every in-page anchor resolves.
    anchors = set(re.findall(r'href="#([^"]+)"', page))
    add(3, anchors <= ids, f"missing={sorted(anchors - ids)}")

    # 5. Every DOM id app.js looks up exists in the page.
    app_ids = set(re.findall(r'\$\("([^"]+)"\)', app))
    app_ids |= set(re.findall(r'getElementById\("([^"]+)"\)', app))
    add(4, bool(app_ids) and app_ids <= ids,
        f"missing={sorted(app_ids - ids)} referenced={len(app_ids)}")

    # 6. app.js syntax check through node.
    node = shutil.which("node")
    if not app_path.is_file() or node is None:
        add(5, False, f"app.js={app_path.is_file()} node={node}")
    else:
        proc = subprocess.run([node, "--check", str(app_path)],
                              capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)
        add(5, proc.returncode == 0, (proc.stderr or "syntax ok")[:200])

    # 7. Stylesheet contract.
    css_checks = [
        "@media" in css,
        "max-width: 560px" in css or "max-width: 860px" in css,
        "prefers-reduced-motion" in css,
        ":focus-visible" in css,
        re.search(r"html\s*\{[^}]*overflow-x:\s*clip", css) is not None,
        re.search(r"body\s*\{[^}]*overflow-x:\s*clip", css) is not None,
    ]
    add(6, all(css_checks), f"checks={css_checks}")

    data = None
    try:
        data = _load_data(data_path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001 — probe reports the failure
        data_error = str(exc)
    else:
        data_error = ""

    facts = _repo_facts(tree)

    # 8. Corpus stats.
    if data is None:
        add(7, False, f"data.js unreadable: {data_error}")
        add(8, False, f"data.js unreadable: {data_error}")
    else:
        stats = data.get("stats", {})
        expected = {
            "experiments": facts["experiments"],
            "approved": facts["approved"],
            "rejected": facts["rejected"],
            "draft": facts["draft"],
            "benches": facts["benches"],
            "skills": facts["skills"],
            "tomls": facts["tomls"],
            "controls": facts["controls"],
            "medianControl": facts["median"],
            "controlZero": facts["control_zero"],
            "runtimes": 4,
        }
        mismatches = {key: (stats.get(key), value)
                      for key, value in expected.items()
                      if stats.get(key) != value}
        add(7, not mismatches, f"mismatches={mismatches}")

        # 9. Charts and selected bench records.
        month_mismatch = {}
        monthly_items = {item.get("month"): item
                         for item in data.get("monthly", [])}
        for month, count in facts["months"].items():
            item = monthly_items.get(month)
            if item is None:
                month_mismatch[month] = (None, count)
            elif item.get("count") != count:
                month_mismatch[month] = (item.get("count"), count)
            elif bool(item.get("partial")) != facts["partial_months"][month]:
                month_mismatch[month] = ("partial", item.get("partial"),
                                         facts["partial_months"][month])
        for month, item in monthly_items.items():
            if month not in facts["months"]:
                month_mismatch[month] = (item.get("count"), None)
        hist_actual = [bin_.get("count") for bin_ in data.get("histogram", [])]
        bench_mismatch = {}
        for bench in data.get("benches", []):
            row = facts["records"].get(bench.get("id"))
            if row is None:
                bench_mismatch[bench.get("id")] = "missing record"
                continue
            if (bench.get("measured") != row["measured"]
                    or bench.get("control") != row["control"]
                    or bench.get("verdict") != row["verdict"]):
                bench_mismatch[bench.get("id")] = (
                    bench.get("measured"), bench.get("control"),
                    row["measured"], row["control"])
        add(8, not month_mismatch and hist_actual == facts["histogram"]
            and not bench_mismatch,
            f"months={month_mismatch} hist={hist_actual == facts['histogram']} "
            f"benches={bench_mismatch}")

    # 10. Builder regenerates the checked-in data file.
    builder = tree / "scripts" / "build-landing-data.py"
    if not builder.is_file() or data_path.parent.parent != site:
        add(9, False, f"builder={builder.is_file()}")
    else:
        proc = subprocess.run(
            [sys.executable, str(builder), "--check"],
            capture_output=True, text=True, timeout=120,
            cwd=str(tree), stdin=subprocess.DEVNULL)
        add(9, proc.returncode == 0,
            (proc.stderr or proc.stdout or "current").strip()[:200])

    # 11. Four runtimes and their exact install commands.
    required_snippets = (
        "Claude Code",
        "OpenHands",
        "OpenCode",
        "Hermes",
        "/plugin marketplace add https://github.com/metodoloji/metodoloji",
        "/plugin install metodoloji@metodoloji",
        'install_plugin("github:metodoloji/metodoloji")',
        "./opencode-plugin",
        "hermes plugins install metodoloji/metodoloji",
        "hermes plugins enable metodoloji",
    )
    missing_snippets = [s for s in required_snippets if s not in page]
    add(10, not missing_snippets, f"missing={missing_snippets}")

    # 12. Chain stages, three tiers, honesty copy and no placeholder text.
    stage_ids = all(re.search(r'id:\s*"' + sid + r'"', app)
                    for sid in ("E", "IR", "SP", "S", "QR", "PR"))
    tiers = all(f'data-tier="{tier}"' in page for tier in ("1", "2", "3"))
    honesty = ("What a gate cannot do" in page
               and "Records rejected" in page
               and 'data-stat="controls"' in page)
    haystack = (raw_html + "\n" + app + "\n" + css).lower()
    placeholder = next((word for word in ("lorem", "todo", "tbd", "coming soon",
                                          "insert here", "sample text")
                        if re.search(r"\b" + re.escape(word) + r"\b", haystack)), "")
    add(11, stage_ids and tiers and honesty and not placeholder,
        f"stages={stage_ids} tiers={tiers} honesty={honesty} "
        f"placeholder={placeholder!r}")

    # 13. Controls carry explicit types and the page exposes its interactive hooks.
    buttons = re.findall(r"<button\b([^>]*)>", raw_html)
    untyped = [attrs for attrs in buttons if "type=" not in attrs]
    hooks = ("gate-next", "chain-next", "session-next", "skill-search",
             "bench-list", "fresh-btn", "data-runtime")
    missing_hooks = [hook for hook in hooks if hook not in page]
    add(12, not untyped and bool(buttons) and not missing_hooks,
        f"buttons={len(buttons)} untyped={len(untyped)} hooks={missing_hooks}")

    # 14. Token discipline and compositor-only motion.
    css_wo_root = css
    root_match = re.search(r":root\s*\{.*?\n\}", css, re.S)
    if root_match:
        css_wo_root = css[:root_match.start()] + css[root_match.end():]
    color_literals = re.findall(
        r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|oklch\([^)]*\)",
        css_wo_root)
    banned_motion = re.findall(
        r"transition:\s*(?:all|width|height|top|left)\b", css)
    viewport_units = re.findall(r"\b100vh\b", css)
    add(13, root_match is not None and not color_literals
        and not banned_motion and not viewport_units,
        f"root={root_match is not None} colour_literals={len(color_literals)} "
        f"banned_motion={banned_motion} vh={viewport_units}")

    # 15. Hallmark floor: stamp, no eyebrows, no tracked caps, no middots, short hero.
    first_line = next((line.strip() for line in css.splitlines() if line.strip()), "")
    h1_match = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, re.S)
    h1_text = re.sub(r"<[^>]+>", " ", h1_match.group(1)) if h1_match else ""
    h1_words = len(h1_text.split())
    lede_match = re.search(r'<p class="hero-lede">(.*?)</p>', raw_html, re.S)
    lede_words = len(re.sub(r"<[^>]+>", " ", lede_match.group(1)).split()) if lede_match else 99
    no_eyebrow = (not re.search(r'class="[^"]*\b(?:eyebrow|kicker)\b', raw_html)
                  and not re.search(r"\.(?:eyebrow|kicker|pulse-dot)\b", css))
    no_tracked_caps = (
        "text-transform: uppercase" not in css
        and re.search(r"letter-spacing:\s*(?!-)[0-9.]+(?:em|px)", css) is None)
    no_middot = "·" not in raw_html and "—" not in raw_html
    floor = (first_line.startswith("/* Hallmark")
             and no_eyebrow and no_tracked_caps and no_middot
             and 0 < h1_words <= 7 and 0 < lede_words <= 12
             and "text-wrap: balance" in css
             and "scaleX" in css
             and "backdrop-filter" not in css
             and re.search(r"\.btn\.secondary\s*\{[^}]*background:\s*transparent", css) is not None
             and "--dim: #64748b" not in css)
    add(14, floor,
        f"stamp={first_line.startswith('/* Hallmark')} eyebrow={no_eyebrow} "
        f"tracked_caps={no_tracked_caps} middot={no_middot} "
        f"h1_words={h1_words} lede_words={lede_words}")

    return results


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
                tempfile.mkdtemp(prefix="landing-page-base-")))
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
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    ok = sum(1 for r in results if r["ok"])
    n = len(results)
    for r in results:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"landing_page_contract_accuracy={ok / n:.2f} ({ok}/{n})")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
