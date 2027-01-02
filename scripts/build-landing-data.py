#!/usr/bin/env python3
"""Build site/assets/data.js for the metodoloji GitHub Pages landing page.

The landing page must never show a number that the repository cannot back.
This script reads the live repository (experiment records, benches, skills,
customization TOMLs and the corpus controls) and writes one deterministic
JavaScript assignment. Run it after the corpus changes:

    python3 scripts/build-landing-data.py
    python3 scripts/build-landing-data.py --check   # fail if data.js is stale

Only the Python standard library is used. Output is sorted and stable, so two
runs over the same tree produce byte-identical files.
"""

from __future__ import annotations

import argparse
import calendar
import json
import pathlib
import re
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE_DATA = ROOT / "site" / "assets" / "data.js"

# Records shown in the interactive benchmark viewer. Each one has a signed
# APPROVED decision and a declared negative control measured on broken code.
SELECTED_BENCHES = ("E-150", "E-236", "E-531", "E-445", "E-214", "E-646")

SKILL_CATEGORIES = {
    "Discovery": {
        "forge-idea", "brainstorming", "prfaq", "product-brief",
        "market-research", "domain-research", "technical-research",
    },
    "Deliver": {
        "prd", "ux", "architecture", "spec", "create-epics-and-stories",
        "create-story", "dev-story", "code-review", "research-experiment",
        "check-implementation-readiness", "sprint-planning", "quality-record",
        "production-readiness", "quick-dev", "dev-auto", "retrospective",
        "correct-course", "workflow", "create-architecture", "create-prd",
        "validate-prd",
    },
    "Review": {
        "editorial-review-prose", "editorial-review-structure",
        "review-adversarial-general", "review-edge-case-hunter",
        "checkpoint-preview",
    },
    "Setup": {
        "metodoloji-init", "metodoloji-gate-setup", "metodoloji-verify",
        "metodoloji-audit", "help",
    },
    "Tools": {
        "party-mode", "advanced-elicitation", "sprint-status", "eval-runner",
        "document-project", "generate-project-context", "index-docs",
        "shard-doc", "workflow-builder", "customize", "project-memory",
    },
}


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


def _record_paths() -> list[pathlib.Path]:
    paths = []
    for path in (ROOT / "docs" / "experiments").glob("E-*.md"):
        if path.stem == "_template":
            continue
        if re.fullmatch(r"E-\d+", path.stem):
            paths.append(path)
    return sorted(paths, key=lambda p: int(p.stem.split("-")[1]))


def _experiments() -> list[dict]:
    rows = []
    for path in _record_paths():
        text = path.read_text(encoding="utf-8", errors="replace")
        heading = text.splitlines()[0] if text else ""
        title = heading.replace("## Experiment:", "").strip()
        title = re.sub(r"^E-\d+\s*[—-]\s*", "", title)
        raw = _field(text, "Raw Results")
        measured = re.search(r"measured=([0-9.]+)", raw)
        control_match = re.search(r"measured\s+([0-9.]+)",
                                  _field(text, "Falsifiability"))
        decision = _field(text, "Decision")
        if decision.startswith("APPROVED"):
            verdict = "APPROVED"
        elif decision.startswith("REJECTED"):
            verdict = "REJECTED"
        else:
            verdict = "DRAFT"
        rows.append({
            "id": path.stem,
            "title": title,
            "date": _normalize_date(_field(text, "Date")),
            "verdict": verdict,
            "kind": _field(text, "Record Kind") or "experiment",
            "hypothesis": _field(text, "Hypothesis"),
            "measured": float(measured.group(1)) if measured else None,
            "measured_n": int(re.search(r"n=(\d+)", raw).group(1))
            if re.search(r"n=(\d+)", raw) else None,
            "control": float(control_match.group(1))
            if control_match else None,
            "gate": _field(text, "Gate Evidence"),
            "control_command": _field(text, "Control Command"),
            "record": f"docs/experiments/{path.stem}.md",
        })
    return rows


def _skills() -> list[dict]:
    items = []
    for path in sorted((ROOT / "skills").glob("*/SKILL.md")):
        name = path.parent.name
        text = path.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"^description:\s*(.+)$", text, re.MULTILINE)
        description = match.group(1).strip() if match else ""
        if description.startswith("'") and description.endswith("'"):
            description = description[1:-1]
        if description.startswith('"') and description.endswith('"'):
            description = description[1:-1]
        description = re.sub(r"^\(Metodoloji\)\s*", "", description)
        short = re.split(r"\.\s+Use when|\.\s+Also|\.\s+\(Metodoloji\)", description)[0]
        short = short.strip().rstrip(".") + "."
        category = "Tools"
        for label, names in SKILL_CATEGORIES.items():
            if name in names:
                category = label
                break
        items.append({
            "name": name,
            "category": category,
            "description": short[:220],
            "full": description[:500],
            "deprecated": "DEPRECATED" in description,
        })
    return items


def _monthly_series(rows: list[dict]) -> list[dict]:
    """Monthly counts from record dates; the latest month is partial while it runs."""
    months: dict[str, int] = {}
    latest = ""
    for row in rows:
        value = row.get("date", "")
        if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
            months[value[:7]] = months.get(value[:7], 0) + 1
            if value > latest:
                latest = value
    series = []
    for month, count in sorted(months.items()):
        year, number = (int(part) for part in month.split("-"))
        last_day = calendar.monthrange(year, number)[1]
        partial = (month == latest[:7]
                   and int(latest[8:10]) < last_day)
        series.append({
            "month": month,
            "label": f"{calendar.month_abbr[number]} {year}",
            "count": count,
            "partial": partial,
        })
    return series


def build_data() -> dict:
    rows = _experiments()
    decisions = {"APPROVED": 0, "REJECTED": 0, "DRAFT": 0}
    controls: list[float] = []
    for row in rows:
        decisions[row["verdict"]] += 1
        if row["control"] is not None:
            controls.append(row["control"])

    histogram = [0] * 10
    for value in controls:
        index = min(9, max(0, int(value * 10)))
        histogram[index] += 1

    monthly = _monthly_series(rows)

    by_id = {row["id"]: row for row in rows}
    benches = []
    for record_id in SELECTED_BENCHES:
        row = by_id.get(record_id)
        if not row:
            continue
        benches.append({
            "id": row["id"],
            "title": row["title"],
            "date": row["date"],
            "verdict": row["verdict"],
            "hypothesis": row["hypothesis"],
            "measured": row["measured"],
            "measured_n": row["measured_n"],
            "control": row["control"],
            "gate": row["gate"],
            "record": row["record"],
            "control_command": row["control_command"],
            "reproduce": (
                "python3 skills/research-experiment/scripts/run_experiment.py "
                f"--reproduce --record {row['record']}"
            ),
        })
    version_match = re.search(
        r'^version\s*=\s*"([^"]+)"',
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    skills = _skills()
    data = {
        "version": version_match.group(1) if version_match else "0.0.0",
        "stats": {
            "experiments": len(rows),
            "approved": decisions["APPROVED"],
            "rejected": decisions["REJECTED"],
            "draft": decisions["DRAFT"],
            "benches": len(list((ROOT / "scripts" / "bench").glob("bench_*.py"))),
            "skills": len(skills),
            "tomls": len(list((ROOT / "skills").rglob("customize.toml"))),
            "controls": len(controls),
            "medianControl": round(statistics.median(controls), 2)
            if controls else 0.0,
            "controlZero": sum(1 for value in controls if value == 0.0),
            "controlBelowHalf": sum(1 for v in controls if v < 0.5),
            "runtimes": 4,
        },
        "decisions": decisions,
        "monthly": monthly,
        "histogram": [
            {"from": round(i / 10, 1), "to": round((i + 1) / 10, 1),
             "count": count}
            for i, count in enumerate(histogram)
        ],
        "benches": benches,
        "skills": skills,
    }
    return data


def render(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    return (
        "/* Generated by scripts/build-landing-data.py — do not edit by hand. */\n"
        "window.METODOLOJI_DATA = " + payload + ";\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="compare the generated output with site/assets/data.js")
    args = parser.parse_args()
    rendered = render(build_data())
    if args.check:
        if not SITE_DATA.is_file():
            print(f"missing {SITE_DATA}", file=sys.stderr)
            return 1
        if SITE_DATA.read_text(encoding="utf-8") != rendered:
            print(f"stale {SITE_DATA} — run scripts/build-landing-data.py",
                  file=sys.stderr)
            return 1
        print("landing data is current")
        return 0
    SITE_DATA.parent.mkdir(parents=True, exist_ok=True)
    SITE_DATA.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"wrote {SITE_DATA.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
