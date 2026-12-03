"""The doctor must not call a board HEALTHY while it names records that are gone.

`guard.record_id_claims` promises that a caller reports zero claims as "no
record"; only the duplicate half had one. These pins hold the board side of that
contract: a key that names a record is a claim the record exists.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
if str(PLUGIN / "hooks") not in sys.path:
    sys.path.insert(0, str(PLUGIN / "hooks"))

from engine.modules import blackboard as bb  # noqa: E402


def test_orphan_record_key_is_reported_with_a_remedy(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    bb.write_key(str(tmp_path), "E-999", "APPROVED: evidence with no record")
    report = bb.doctor(str(tmp_path))
    hits = [w for w in report["warnings"]
            if "'E-999'" in w and "no file on disk" in w]
    assert hits, report["warnings"]
    assert "unset --key E-999" in hits[0]
    assert report["checks"]["records"]["orphans_total"] == 1
    assert report["verdict"] == "NEEDS ATTENTION"


def test_key_with_a_record_on_disk_is_not_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    home = tmp_path / "docs" / "experiments"
    home.mkdir(parents=True)
    (home / "E-001.md").write_text("# record\n", encoding="utf-8")
    bb.write_key(str(tmp_path), "E-001", "APPROVED: evidence on disk")
    report = bb.doctor(str(tmp_path))
    assert report["checks"]["records"]["orphans"] == []


def test_non_record_keys_are_never_record_claims(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_BLACKBOARD_BACKEND", "json")
    for key in ("methodology.last_experiment", "status",
                "workflow.S-016.status", "prd.acme"):
        bb.write_key(str(tmp_path), key, "x")
    report = bb.doctor(str(tmp_path))
    assert report["checks"]["records"]["orphans"] == []
    assert not any("no file on disk" in w for w in report["warnings"])
