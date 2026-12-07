"""The Jev integration contract is closed, and the P2 designs stay reserved.

The SPEC's four open questions were answered one by one (data handling, diff,
Box/image, model supersession). The P2 surfaces have designs and seeded
evidence, but their corpus gates fail, so no command ships. These assertions
keep a later edit from silently reopening a question or advertising a surface
that `status` cannot run.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = ROOT / "docs" / "specs" / "spec-jev-integration"
SPEC = SPEC_DIR / "SPEC.md"
IMPLEMENTATION = SPEC_DIR / "implementation.md"
QUESTIONS = SPEC_DIR / "questions.md"
HANDOFF_CASES = ROOT / "scripts" / "bench" / "fixtures" / "jev" / "handoff-cases.json"


def test_spec_has_no_open_questions():
    text = SPEC.read_text(encoding="utf-8")
    assert "## Open Questions" in text
    tail = text.split("## Open Questions", 1)[1]
    assert "None." in tail
    assert not re.search(r"(?m)^- ", tail), "an open question was re-added"


def test_p2_designs_are_present_and_marked_reserved():
    impl = IMPLEMENTATION.read_text(encoding="utf-8")
    for heading in ("### 14.2 `handoff-alignment`",
                    "### 14.4 `audit-batch`",
                    "### 17.3 Model supersession"):
        assert heading in impl

    for surface in ("audit-batch", "handoff-alignment"):
        row = next(line for line in impl.splitlines()
                   if f"P2 `{surface}`" in line)
        assert "reserved" in row

    questions = QUESTIONS.read_text(encoding="utf-8")
    for key in ("`failure_class`", "`semantic_alignment`"):
        row = next(line for line in questions.splitlines() if key in line)
        assert "reserved" in row


def test_handoff_seed_fixture_resolves_real_pairs():
    data = json.loads(HANDOFF_CASES.read_text(encoding="utf-8"))
    assert data["schema"] == "metodoloji.handoff-cases/v1"
    cases = data["cases"]
    assert len(cases) == 4
    labels = [case["label"] for case in cases]
    assert labels.count("aligned") == 3
    assert labels.count("drifted") == 1
    for case in cases:
        assert case["source"] == "real"
        record = ROOT / case["record_path"]
        story = ROOT / case["story_path"]
        assert record.is_file() and story.is_file()
        keys = set(re.findall(r"\b[A-Z]{1,3}-\d{3}\b", case["handoff"]))
        assert len(keys) == 1
        assert record.stem == next(iter(keys))


def test_status_does_not_list_reserved_p2(tmp_path):
    out = subprocess.run(
        [sys.executable, str(ROOT / "hooks" / "scripts" / "jev.py"),
         "status", "--json", "--project-root", str(tmp_path)],
        capture_output=True, text=True, check=True,
        stdin=subprocess.DEVNULL).stdout
    ids = {surface["id"] for surface in json.loads(out)["surfaces"]}
    assert "handoff-alignment" not in ids
    assert "audit-batch" not in ids
