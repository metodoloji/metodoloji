#!/usr/bin/env python3
"""Copy the five interactive guides into site/guides with the site theme.

The guides in docs/assets/readme are single-sourced, themeable through CSS
variables (`var(--background, #ffffff)` and friends), and kept out of site/ so
the landing folder stays Hallmark-clean. This script writes the deploy copies
and links site/assets/guides.css into each head, so every colour, font and
radius follows the landing page theme instead of the light fallbacks.

    python3 scripts/build-guides.py
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "assets" / "readme"
DEST = ROOT / "site" / "guides"
GUIDES = (
    "chain-guide.html",
    "blackboard-guide.html",
    "handoff-guide.html",
    "workflow-guide.html",
    "skills-guide.html",
)
THEME_LINK = '<link rel="stylesheet" href="../assets/guides.css" />\n'


def main() -> int:
    missing = [name for name in GUIDES if not (SOURCE / name).is_file()]
    if missing:
        print(f"ERROR: missing guide sources: {', '.join(missing)}", file=sys.stderr)
        return 1
    if not (ROOT / "site" / "assets" / "guides.css").is_file():
        print("ERROR: site/assets/guides.css is missing", file=sys.stderr)
        return 1
    DEST.mkdir(parents=True, exist_ok=True)
    for name in GUIDES:
        text = (SOURCE / name).read_text(encoding="utf-8")
        if "</head>" not in text:
            print(f"ERROR: {name} has no </head>", file=sys.stderr)
            return 1
        if "assets/guides.css" not in text:
            text = text.replace("</head>", THEME_LINK + "</head>", 1)
        (DEST / name).write_text(text, encoding="utf-8")
        print(f"built site/guides/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
