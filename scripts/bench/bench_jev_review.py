#!/usr/bin/env python3
"""Review-second-opinion bench: severity agreement and AC-evidence recall.

Fixtures are one `metodoloji.findings/v1` document plus a parallel label file:
`true_severity` is the consequence a careful reader should assign, and
`ac_insufficient` marks evidence that only proves existence. The control arm is
the filename heuristic ("the path contains test, so the evidence passes").
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402
import jev_runtime as runtime  # noqa: E402

FIXTURE_DIR = ROOT / "scripts" / "bench" / "fixtures" / "jev"
DEFAULT_FIXTURES = FIXTURE_DIR / "findings.json"
DEFAULT_LABELS = FIXTURE_DIR / "findings-labels.jsonl"
# Bare, this bench refused to run ("no recorded review answers") and CI called
# the refusal red. E-260 approved the v2 fixture at 23/30 and 7/8.
BENCH_ARGS = ["--answers", "scripts/bench/fixtures/jev/review-answers-v2.jsonl"]
BENCH_SELF_JUDGED = True

DEFAULT_THRESHOLDS = {"severity_agreement": 0.75, "ac_recall": 0.85}


def load_jsonl(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_doc(path: pathlib.Path) -> dict:
    doc, error = cli.review_from_text(path.read_text(encoding="utf-8"), path)
    if error:
        raise SystemExit(f"{path}: {error}")
    return doc


def synthetic_answers(doc: dict, labels: dict) -> dict:
    answers = {}
    for finding in doc["findings"]:
        fid = finding["id"]
        truth = labels[fid]["true_severity"]
        answers[f"severity.{fid}"] = {
            "type": "choice", "choice": truth,
            "probabilities": {level: (0.90 if level == truth else 0.05)
                              for level in ("low", "medium", "high")}}
        answers[f"needs_human_intent.{fid}"] = {"type": "noul", "noul": 0.85}
        if labels[fid].get("ac_present"):
            answers[f"evidence_supports_ac.{fid}"] = {
                "type": "noul", "noul": 0.10 if labels[fid]["ac_insufficient"] else 0.90}
    for a, b in cli.review_pairs(doc):
        answers[f"same_defect.{a}.{b}"] = {"type": "noul", "noul": 0.05}
    return answers


def score(doc: dict, labels: dict, answers: dict) -> dict:
    findings = doc["findings"]
    cases = [{"finding": finding["id"], "ok": bool(
        (answers.get(f"severity.{finding['id']}") or {}).get("choice")
        == labels[finding["id"]]["true_severity"])} for finding in findings]
    agreed = sum(1 for case in cases if case["ok"])
    signals = cli.evaluate_review(answers, doc)
    flagged = {signal["subject"] for signal in signals
               if signal["code"] == "ac_evidence_insufficient"}
    insufficient = [f["id"] for f in findings if labels[f["id"]]["ac_insufficient"]]
    sufficient = [f["id"] for f in findings
                  if labels[f["id"]].get("ac_present")
                  and not labels[f["id"]]["ac_insufficient"]]
    hits = sum(1 for fid in insufficient if fid in flagged)
    false_hits = sum(1 for fid in sufficient if fid in flagged)
    return {
        "agreed": agreed, "findings": len(findings),
        "severity_agreement": agreed / len(findings) if findings else None,
        "ac_tp": hits, "ac_fn": len(insufficient) - hits,
        "ac_fp": false_hits, "ac_tn": len(sufficient) - false_hits,
        "ac_recall": hits / len(insufficient) if insufficient else None,
        "ac_fpr": false_hits / len(sufficient) if sufficient else None,
        "signals": signals, "cases": cases,
    }


def control(doc: dict, labels: dict) -> dict:
    findings = doc["findings"]
    agreed = sum(1 for finding in findings
                 if finding["triage_severity"] == labels[finding["id"]]["true_severity"])
    insufficient = [f for f in findings if labels[f["id"]]["ac_insufficient"]]
    sufficient = [f for f in findings
                  if labels[f["id"]].get("ac_present")
                  and not labels[f["id"]]["ac_insufficient"]]
    hits = sum(1 for finding in insufficient
               if "test" not in (finding["location"] or {}).get("file", ""))
    false_hits = sum(1 for finding in sufficient
                     if "test" not in (finding["location"] or {}).get("file", ""))
    return {
        "agreed": agreed, "findings": len(findings),
        "severity_agreement": agreed / len(findings) if findings else None,
        "ac_tp": hits, "ac_fn": len(insufficient) - hits,
        "ac_fp": false_hits, "ac_tn": len(sufficient) - false_hits,
        "ac_recall": hits / len(insufficient) if insufficient else None,
        "ac_fpr": false_hits / len(sufficient) if sufficient else None,
        "signals": [],
        "cases": [{"finding": finding["id"], "ok": bool(
            finding["triage_severity"] == labels[finding["id"]]["true_severity"])}
            for finding in findings],
    }


def run(doc: dict, labels: dict, mode: str, project_root: pathlib.Path,
        answers_map: dict | None, record_answers: pathlib.Path | None) -> dict:
    config = None
    if mode == "live":
        config, _warnings = runtime.load_config(project_root)
        if config is None or config.error:
            raise SystemExit("live transport needs a valid [jev] config")
    if mode == "synthetic":
        answers = synthetic_answers(doc, labels)
    elif mode == "fixture":
        answers = dict((answers_map or {}).get(doc["review_id"]) or {})
        if not answers:
            raise SystemExit(f"{doc['review_id']}: no recorded review answers")
    elif mode == "live":
        groups, _skipped = cli.review_requests(doc)
        outcome = cli._ask_review(config, groups, project_root, no_cache=True)
        if not outcome["ok"]:
            raise SystemExit(f"live review failed: {outcome.get('error')}")
        answers = outcome["answers"]
        if record_answers:
            record_answers.parent.mkdir(parents=True, exist_ok=True)
            record_answers.write_text(json.dumps(
                {"id": doc["review_id"], "answers": answers},
                ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        raise AssertionError(mode)
    return score(doc, labels, answers)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--labels", default=str(DEFAULT_LABELS))
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--transport", choices=("fixture", "synthetic", "live"),
                        default="fixture")
    parser.add_argument("--answers", default="")
    parser.add_argument("--record-answers", default="")
    parser.add_argument("--broken", action="store_true")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--samples", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    doc = load_doc(pathlib.Path(args.fixtures))
    labels = {row["id"]: row for row in load_jsonl(pathlib.Path(args.labels))}
    if args.broken:
        metrics = control(doc, labels)
        mode = "control"
    else:
        answers_map = None
        if args.answers:
            answers_map = {row["id"]: row["answers"]
                           for row in load_jsonl(pathlib.Path(args.answers))}
        metrics = run(doc, labels, args.transport, pathlib.Path(args.project_root),
                      answers_map,
                      pathlib.Path(args.record_answers) if args.record_answers else None)
        mode = args.transport

    if args.gate:
        if args.samples:
            path = pathlib.Path(args.samples)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(
                json.dumps({"i": index, "ok": case["ok"],
                            "impl": "product", "finding": case["finding"]}) + "\n"
                for index, case in enumerate(metrics["cases"])),
                encoding="utf-8")
        print(f"severity_agreement_rate={metrics['severity_agreement']:.2f} "
              f"({metrics['agreed']}/{metrics['findings']})")
        return 0

    passed = (metrics["severity_agreement"] is not None
              and metrics["severity_agreement"] >= DEFAULT_THRESHOLDS["severity_agreement"]
              and metrics["ac_recall"] is not None
              and metrics["ac_recall"] >= DEFAULT_THRESHOLDS["ac_recall"])
    payload = {"mode": mode, "fixtures": len(doc["findings"]), **metrics,
               "thresholds": DEFAULT_THRESHOLDS, "control": args.broken,
               "passed": None if args.broken else passed}
    payload.pop("signals", None)
    payload.pop("cases", None)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"{mode} · {len(doc['findings'])} findings")
        print(f"  severity_agreement={metrics['severity_agreement']} "
              f"({metrics['agreed']}/{metrics['findings']})")
        print(f"  ac_recall={metrics['ac_recall']} ac_fpr={metrics['ac_fpr']} "
              f"(tp={metrics['ac_tp']} fn={metrics['ac_fn']})")
        if args.broken:
            print("  control must stay below the thresholds")
        else:
            print("  PASS" if passed else "  FAIL")
    if args.broken:
        control_passed = (metrics["severity_agreement"] is not None
                          and metrics["severity_agreement"] >= DEFAULT_THRESHOLDS["severity_agreement"]
                          and metrics["ac_recall"] is not None
                          and metrics["ac_recall"] >= DEFAULT_THRESHOLDS["ac_recall"])
        return 3 if control_passed else 0
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
