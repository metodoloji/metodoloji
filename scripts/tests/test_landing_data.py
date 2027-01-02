"""Landing data honesty: every record counts, months follow the records."""

from __future__ import annotations

import importlib.util
import pathlib

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "build_landing_data", PLUGIN / "scripts" / "build-landing-data.py")
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)


def _write_record(root: pathlib.Path, eid: str, date: str, scope: str) -> None:
    path = root / "docs" / "experiments" / f"{eid}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"## Experiment: {eid} - probe\n\n"
        f"- **Date:** {date}\n"
        "- **Decision:** APPROVED: measured=1.0\n"
        "- **Falsifiability:** control measured 0.1\n"
        f"- **Code Scope:** {scope}\n", encoding="utf-8")


def test_landing_page_records_are_counted(tmp_path, monkeypatch):
    """No hidden exclusion: a record whose scope names the page still counts."""
    _write_record(tmp_path, "E-001", "05.01.2027", "site/index.html")
    _write_record(tmp_path, "E-002", "06.01.2027", "scripts/build-landing-data.py")
    _write_record(tmp_path, "E-003", "07.01.2027", "src/app.py")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "metodoloji"\nversion = "1.2.3"\n', encoding="utf-8")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    data = builder.build_data()
    assert data["stats"]["experiments"] == 3
    assert data["monthly"] == [{"month": "2027-01", "label": "Jan 2027",
                                "count": 3, "partial": True}]
    assert data["version"] == "1.2.3"


def test_month_labels_and_partial_follow_the_record_dates():
    series = builder._monthly_series([
        {"date": "2026-12-31"}, {"date": "2027-02-27"}])
    assert [(m["label"], m["count"], m["partial"]) for m in series] == [
        ("Dec 2026", 1, False), ("Feb 2027", 1, True)]
    finished = builder._monthly_series([
        {"date": "2027-02-27"}, {"date": "2027-02-28"}])
    assert [(m["label"], m["partial"]) for m in finished] == [("Feb 2027", False)]
