"""Review-second-opinion state, questions, evaluation and CLI (phase 3, offline)."""

from __future__ import annotations

import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402


def _finding(fid, title="A defect", detail="The value is never written.",
             triage="low", file="src/a.py", line=10, ac=None):
    finding = {"id": fid, "title": title, "detail": detail,
               "location": {"file": file, "line": line},
               "triage_severity": triage, "category": "correctness"}
    if ac is not None:
        finding["ac"] = ac
    return finding


def _doc(*findings, review_id="QR-901"):
    return {"schema": q.SCHEMA_FINDINGS, "review_id": review_id,
            "review_mode": "full", "findings": list(findings)}


def _parse(doc):
    parsed, error = cli.review_from_text(json.dumps(doc), pathlib.Path("f.json"))
    assert error is None, error
    return parsed


def test_validation_rejects_bad_documents():
    assert cli.review_from_text("not json", pathlib.Path("f.json"))[1]
    wrong = _doc(_finding("1"))
    wrong["schema"] = "other"
    assert "schema" in cli.review_from_text(json.dumps(wrong), pathlib.Path("f.json"))[1]
    assert "non-empty" in cli.review_from_text(
        json.dumps(_doc()), pathlib.Path("f.json"))[1]
    many = _doc(*[_finding(str(i)) for i in range(41)])
    assert "too many" in cli.review_from_text(
        json.dumps(many), pathlib.Path("f.json"))[1]
    duplicate = _doc(_finding("1"), _finding("1"))
    assert "duplicates" in cli.review_from_text(
        json.dumps(duplicate), pathlib.Path("f.json"))[1]
    bad_severity = _doc(_finding("1", triage="critical"))
    assert "triage_severity" in cli.review_from_text(
        json.dumps(bad_severity), pathlib.Path("f.json"))[1]


def test_long_detail_is_truncated_and_flagged():
    doc = _doc(_finding("1", detail="x" * 5000))
    parsed, error = cli.review_from_text(json.dumps(doc), pathlib.Path("f.json"))
    assert error is None and parsed["truncated"] is True
    assert len(parsed["findings"][0]["detail"]) == 4000


def test_questions_are_per_finding_and_skip_missing_ac():
    doc = _parse(_doc(
        _finding("1", ac={"id": "AC-1", "text": "it writes", "evidence": "it writes"}),
        _finding("2")))
    groups, skipped = cli.review_requests(doc)
    questions = {key: value for group in groups
                 for key, value in group["questions"].items()}
    assert {
        "severity.1", "needs_human_intent.1", "evidence_supports_ac.1",
        "severity.2", "needs_human_intent.2"} <= set(questions)
    assert "evidence_supports_ac.2" not in questions
    assert skipped == {"evidence_supports_ac.2": "no-ac"}
    assert questions["severity.1"]["instructions"].startswith(
        "For finding 1, what is the consequence")


def test_pair_prefilter_uses_overlap_and_caps_at_twenty():
    doc = _parse(_doc(*[_finding(str(i), title="same words here",
                                 detail="the same body") for i in range(1, 9)]))
    pairs = cli.review_pairs(doc)
    assert len(pairs) == 20
    assert pairs[0] == ("1", "2")

    near = _parse(_doc(_finding("1", file="src/a.py", line=10, title="one"),
                       _finding("2", file="src/a.py", line=15, title="two")))
    assert cli.review_pairs(near) == [("1", "2")]

    far = _parse(_doc(_finding("1", file="src/a.py", line=10, title="alpha",
                             detail="the cache never evicts"),
                      _finding("2", file="src/a.py", line=90, title="beta",
                             detail="the ledger rollback leaves a row")))
    assert cli.review_pairs(far) == []


def test_severity_disagreement_requires_mismatch_and_075():
    doc = _parse(_doc(_finding("1", triage="low"), _finding("2", triage="high")))
    answers = {
        "severity.1": {"type": "choice", "choice": "high",
                       "probabilities": {"low": 0.1, "medium": 0.1, "high": 0.80}},
        "severity.2": {"type": "choice", "choice": "high",
                       "probabilities": {"low": 0.05, "medium": 0.05, "high": 0.90}},
    }
    signals = cli.evaluate_review(answers, doc)
    assert [(s["code"], s["subject"], s["p"]) for s in signals] == [
        ("severity_disagreement", "1", 0.80)]
    assert signals[0]["message"] == "second reader: high (0.80) vs triage: low — re-check"

    weak = {"severity.1": {"type": "choice", "choice": "high",
                           "probabilities": {"high": 0.74}}}
    assert cli.evaluate_review(weak, doc) == []


def test_ac_bands_and_duplicate_advisory():
    doc = _parse(_doc(
        _finding("1", ac={"id": "AC-1", "text": "it writes", "evidence": "exists"}),
        _finding("2")))
    answers = {
        "evidence_supports_ac.1": {"type": "noul", "noul": 0.1},
        "needs_human_intent.2": {"type": "noul", "noul": 0.5},
        "same_defect.1.2": {"type": "noul", "noul": 0.85},
    }
    signals = cli.evaluate_review(answers, doc)
    by_code = {signal["code"]: signal for signal in signals}
    assert by_code["ac_evidence_insufficient"]["p"] == 0.9
    assert by_code["intent_unclear"]["severity"] == "advisory"
    assert by_code["possible_duplicate"]["severity"] == "advisory"
    assert by_code["possible_duplicate"]["message"] == "possible duplicate: 1 ↔ 2 (0.85)"


def test_note_line_and_enriched_findings_leave_triage_alone():
    doc = _parse(_doc(_finding("1", triage="low")))
    answers = {"severity.1": {"type": "choice", "choice": "high",
                              "probabilities": {"low": 0.1, "high": 0.9}}}
    signals = cli.evaluate_review(answers, doc)
    note = cli.review_note_line({"signals": signals, "model_answered": "jev-test",
                                 "request_sha256": "a" * 64})
    assert "advisory" in note and "re-check" in note
    enriched = cli.enriched_findings(doc, answers, signals)
    assert enriched["findings"][0]["triage_severity"] == "low"
    assert enriched["findings"][0]["jev"] == {
        "severity": "high", "p": 0.9, "flags": ["severity_disagreement"]}


def test_diff_selection_only_keeps_finding_hunks():
    diff = "\n".join([
        "+++ b/src/a.py", "@@ -1,3 +10,3 @@", " context", "-old", "+new",
        "--- a/other.py", "+++ b/other.py", "@@ -1,2 +1,2 @@", "-x", "+y",
    ])
    doc = _parse(_doc(_finding("1", file="src/a.py", line=11),
                      _finding("2", file="missing.py", line=1)))
    selected = cli.select_diff_hunks(diff, doc)
    assert set(selected) == {"1"}
    assert "src/a.py" in diff and "+new" in selected["1"]


def test_dry_run_needs_no_key_and_reports_batches(tmp_path, capsys):
    root = tmp_path
    (root / ".metodoloji").mkdir()
    (root / "findings.json").write_text(json.dumps(_doc(*[
        _finding(str(i)) for i in range(1, 31)])), encoding="utf-8")
    code = cli.main(["review", "--findings", "findings.json",
                     "--project-root", str(root), "--dry-run", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["surface"] == "review-second-opinion"
    assert payload["target"]["id"] == "QR-901"
    assert payload["findings"] == 30
    assert payload["batches"] == 2
    assert payload["questions"][0] == "severity.1"


def test_cli_writes_artifact_note_and_enriched_copy(tmp_path, monkeypatch, capsys):
    root = tmp_path
    (root / ".metodoloji").mkdir()
    doc = _doc(_finding("1", triage="low",
                        ac={"id": "AC-1", "text": "it writes", "evidence": "exists"}))
    (root / "findings.json").write_text(json.dumps(doc), encoding="utf-8")

    def fake_ask(**kwargs):
        answers = {
            "severity.1": {"type": "choice", "choice": "high",
                           "probabilities": {"low": 0.1, "high": 0.9}},
            "needs_human_intent.1": {"type": "noul", "noul": 0.9},
            "evidence_supports_ac.1": {"type": "noul", "noul": 0.1},
        }
        return {"ok": True, "answers": answers, "model": "jev-test",
                "request_sha256": "a" * 64, "state_sha256": "b" * 64,
                "state_truncated": False}

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    code = cli.main(["review", "--findings", "findings.json",
                     "--project-root", str(root), "--artifact", "auto",
                     "--out", "enriched.json", "--note-out", "-"])
    assert code == 0
    note = capsys.readouterr().out.strip()
    assert note.startswith("- **Semantic Review:** advisory — 2 signal(s)")
    artifacts = list((root / "docs" / "quality" / ".semantic").glob("review-*.json"))
    assert len(artifacts) == 1
    artifact = json.loads(artifacts[0].read_text(encoding="utf-8"))
    assert artifact["surface"] == "review-second-opinion"
    assert artifact["target"]["kind"] == "review"
    enriched = json.loads((root / "enriched.json").read_text(encoding="utf-8"))
    assert enriched["findings"][0]["jev"]["severity"] == "high"
    assert enriched["findings"][0]["triage_severity"] == "low"


def test_batch_failure_keeps_earlier_answers_and_sets_partial(tmp_path, monkeypatch):
    doc = _parse(_doc(*[_finding(str(i)) for i in range(1, 31)]))
    groups, _skipped = cli.review_requests(doc)
    calls = {"n": 0}

    def fake_ask(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"ok": True, "answers": dict.fromkeys(kwargs["questions"], {
                "type": "noul", "noul": 0.9}),
                "model": "jev-test", "request_sha256": "a" * 64,
                "state_sha256": "b" * 64, "state_truncated": False}
        return {"ok": False, "error": "timeout", "detail": "timed out"}

    monkeypatch.setattr(cli.runtime, "ask", fake_ask)
    config = cli.runtime.JevConfig(
        enabled=True, egress="redacted", surfaces=("review-second-opinion",),
        model="jev-1.14.0", timeout_ms=1000, daily_call_cap=100,
        cache_ttl_hours=24, max_state_chars=24000, error=None,
        error_detail="")
    outcome = cli._ask_review(config, groups, tmp_path, no_cache=True)
    assert outcome["ok"] is True and outcome["partial"] is True
    assert outcome["batches"] == 1 and len(outcome["answers"]) == 40
