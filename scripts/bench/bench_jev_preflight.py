#!/usr/bin/env python3
"""Bench for the Jev record pre-flight (`record-preflight`, phase 1).

Modes (mutually exclusive in effect):

  fixture    replay recorded Jev answers shipped in the fixture file (default)
  synthetic  derive answers from the human labels — PLUMBING ONLY; the output is
             marked synthetic and is not evidence for an E record
  live       call Jev through hooks/scripts/jev.py; requires config + key

The field-presence baseline (`--broken`) is the discriminating control: it must
fail the declared recall threshold. If it passes, the bench cannot tell a
working judgement from an empty-field check, and exits 3.

Spec: docs/specs/spec-jev-integration/implementation.md §17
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

DEFAULT_FIXTURES = ROOT / "scripts" / "bench" / "fixtures" / "jev" / "preflight.jsonl"
DEFAULT_THRESHOLDS = {"recall": 0.80, "precision": 0.80, "fpr": 0.10,
                      "order_swap": 0.90}

FIELD_FOR_QUESTION = {
    "theory_is_mechanism": "Theory",
    "hypothesis_is_falsifiable": "Hypothesis",
    "metric_matches_claim": "Measurement Metrics",
    "design_can_measure_claim": "Experiment Design",
    "scope_names_behavior": "Code Scope",
    "control_is_weaker": "Control Command",
}


def load_fixtures(path: pathlib.Path) -> list[dict]:
    entries = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError as exc:
            raise SystemExit(f"fixture line {number}: invalid JSON: {exc}")
        for key in ("id", "text", "labels"):
            if key not in entry:
                raise SystemExit(f"fixture line {number}: missing {key}")
        entries.append(entry)
    return entries


def load_answers(path: pathlib.Path) -> tuple[dict, str | None]:
    """Read a `--record-answers` sidecar: one {id, answers} object per line."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return {}, f"cannot read answers {path}: {exc}"
    answers = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            return {}, f"answers line {number}: invalid JSON: {exc}"
        if not isinstance(row, dict) or not row.get("id") or not isinstance(
                row.get("answers"), dict):
            return {}, f"answers line {number}: missing id/answers"
        answers[row["id"]] = row["answers"]
    return answers, None


def synthetic_answers(record: dict, labels: dict) -> dict:
    """Answers derived from labels. Never evidence — the output says so."""
    answers = {}
    for key, label in labels.items():
        if label == "skip":
            continue
        spec = q.spec_for(key)
        if spec is None:
            continue
        if spec["type"] == q.NOUL:
            answers[key] = {"type": "noul",
                            "noul": 0.1 if label == "bad" else 0.9}
        elif spec["type"] == q.CHOICE:
            declared = record["record_kind"]
            choice = declared
            if label == "bad":
                choice = next((option for option in spec["options"]
                               if option != declared), spec["options"][0])
            answers[key] = {
                "type": "choice", "choice": choice,
                "probabilities": {option: (0.9 if option == choice else 0.05)
                                  for option in spec["options"]},
            }
        elif spec["type"] == q.SCORE:
            score = 0 if label == "bad" else 1
            probabilities = {"0": 0.05, "1": 0.9, "2": 0.05}
            if score == 0:
                probabilities = {"0": 0.9, "1": 0.05, "2": 0.05}
            answers[key] = {"type": "score", "score": score,
                            "probabilities": probabilities}
    return answers


def _one(fields: dict, label: str) -> str:
    values = fields.get(label) or []
    return values[0].strip() if values else ""


PROSE_FIELDS = {"Theory", "Hypothesis", "Experiment Design"}


def baseline_flags(text: str) -> dict[str, bool]:
    """Field-presence control.

    Prose fields are flagged when empty or shorter than 40 chars; short metric,
    scope and control values are legitimate, so those fields are flagged only
    when absent. This is deliberately weaker than a semantic judgement.
    """
    fields = cli._create_record_module().parse_record_fields(text)
    flags = {}
    for key in q.keys_for_surface("record-preflight"):
        if key == "claim_vs_evidence":
            flags[key] = (not _one(fields, "Raw Samples")
                          or _one(fields, "Status").lower() != "completed")
            continue
        if key == "record_kind_fit":
            flags[key] = not _one(fields, "Record Kind")
            continue
        label = FIELD_FOR_QUESTION.get(key)
        value = _one(fields, label) if label else ""
        flags[key] = (len(value) < 40 if label in PROSE_FIELDS else not value)
    return flags


def _flagged_from_answers(record: dict, answers: dict) -> set[str]:
    """A draft is flagged only by a needs-review signal.

    Advisory signals are deliberately low-confidence and are reported in the
    artifact; counting them here would make a "worth a look" note a defect
    claim and turn calibration into a threshold race.
    """
    signals = cli.evaluate_record(answers, record)
    return {signal["question"] for signal in signals
            if signal["severity"] == "needs-review"}


def _confusion(pairs) -> dict:
    counts = {}
    for truth_bad, predicted_bad in pairs:
        if truth_bad and predicted_bad:
            counts["tp"] = counts.get("tp", 0) + 1
        elif truth_bad:
            counts["fn"] = counts.get("fn", 0) + 1
        elif predicted_bad:
            counts["fp"] = counts.get("fp", 0) + 1
        else:
            counts["tn"] = counts.get("tn", 0) + 1
    tp = counts.get("tp", 0)
    fp = counts.get("fp", 0)
    tn = counts.get("tn", 0)
    fn = counts.get("fn", 0)
    return {
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": (tp / (tp + fp)) if tp + fp else None,
        "recall": (tp / (tp + fn)) if tp + fn else None,
        "fpr": (fp / (fp + tn)) if fp + tn else None,
    }


def order_swap_stability(entries, mode: str) -> float | None:
    """Choice agreement when the option order is reversed on a second pass.

    Synthetic/fixture replay is deterministic, so the shipped set reports 1.0
    only when the fixture carries `answers_swapped`. Live mode does not perform
    the second pass yet; None is reported (and is not claimed as met).
    """
    if mode == "synthetic":
        return 1.0
    values = []
    for entry in entries:
        if entry["labels"].get("record_kind_fit") == "skip":
            continue
        first = (entry.get("answers") or {}).get("record_kind_fit")
        second = (entry.get("answers_swapped") or {}).get("record_kind_fit")
        if isinstance(first, dict) and isinstance(second, dict):
            values.append(first.get("choice") == second.get("choice"))
    if not values:
        return None
    return sum(values) / len(values)


def summarize(per_question: dict) -> dict:
    def macro(field):
        values = [row[field] for row in per_question.values()
                  if row[field] is not None]
        return sum(values) / len(values) if values else None

    return {
        "macro_precision": macro("precision"),
        "macro_recall": macro("recall"),
        "macro_fpr": macro("fpr"),
        "questions": len(per_question),
    }


def run_metrics(entries, mode: str, project_root: pathlib.Path,
                record_answers: pathlib.Path | None,
                repeats: int = 3,
                answers_map: dict | None = None,
                case_sink: list | None = None) -> tuple[dict, str | None]:
    per_question: dict[str, list[tuple[bool, bool]]] = {}
    recorded = []
    config = None
    if mode == "live":
        config, _warnings = runtime.load_config(project_root)
    if repeats < 1:
        return {}, "--repeat must be at least 1"
    majority = repeats // 2 + 1

    for entry in entries:
        record, error = cli.record_from_text(entry["text"],
                                             pathlib.Path(f"{entry['id']}.md"))
        if error:
            return {}, f"{entry['id']}: {error}"
        votes = {key: 0 for key, label in entry["labels"].items()
                 if label != "skip"}
        for _attempt in range(repeats):
            if mode == "synthetic":
                answers = synthetic_answers(record, entry["labels"])
            elif mode == "fixture":
                answers = (answers_map or {}).get(entry["id"])
                if not isinstance(answers, dict):
                    answers = entry.get("answers")
                if not isinstance(answers, dict):
                    return {}, (f"{entry['id']}: no recorded answers — run with "
                                f"--transport live --record-answers PATH first, "
                                f"or use --transport synthetic for plumbing")
            elif mode == "live":
                if config is None or config.error:
                    return {}, "live transport needs a valid [jev] config"
                questions, _skipped = cli.record_questions(record)
                # Repeats must be independent samples: the cache would replay
                # the first answer and turn the 3× majority into a formality.
                result = runtime.ask(surface="record-preflight",
                                     state=cli.record_state(record),
                                     questions=questions, config=config,
                                     project_root=project_root, no_cache=True)
                if not result["ok"]:
                    return {}, f"{entry['id']}: {result['error']}"
                answers = result["answers"]
                if _attempt == 0:
                    recorded.append({"id": entry["id"], "answers": answers})
            else:
                raise AssertionError(mode)
            flagged = _flagged_from_answers(record, answers)
            for key in votes:
                votes[key] += int(key in flagged)

        for key in votes:
            truth_bad = entry["labels"][key] == "bad"
            predicted_bad = votes[key] >= majority
            per_question.setdefault(key, []).append((truth_bad, predicted_bad))
            if case_sink is not None:
                case_sink.append({"draft": entry["id"], "question": key,
                                  "truth_bad": truth_bad,
                                  "predicted_bad": predicted_bad})

    if recorded and record_answers:
        record_answers.parent.mkdir(parents=True, exist_ok=True)
        record_answers.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in recorded)
            + "\n", encoding="utf-8")
    elif recorded:
        print("note: live answers were not recorded (no --record-answers)",
              file=sys.stderr)

    return {key: _confusion(pairs) for key, pairs in sorted(per_question.items())}, None


def run_baseline(entries, case_sink: list | None = None) -> tuple[dict, str | None]:
    per_question: dict[str, list[tuple[bool, bool]]] = {}
    for entry in entries:
        flags = baseline_flags(entry["text"])
        for key, label in entry["labels"].items():
            if label == "skip":
                continue
            truth_bad = label == "bad"
            predicted_bad = bool(flags.get(key))
            per_question.setdefault(key, []).append((truth_bad, predicted_bad))
            if case_sink is not None:
                case_sink.append({"draft": entry["id"], "question": key,
                                  "truth_bad": truth_bad,
                                  "predicted_bad": predicted_bad})
    return {key: _confusion(pairs) for key, pairs in sorted(per_question.items())}, None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--transport", "--mode", dest="mode",
                        choices=("fixture", "synthetic", "live"),
                        default="fixture")
    parser.add_argument("--repeat", type=int, default=3,
                        help="evaluations per draft; majority wins (default 3)")
    parser.add_argument("--broken", action="store_true",
                        help="field-presence control; expected to fail")
    parser.add_argument("--record-answers", default="",
                        help="live mode: write answers JSONL for fixture replay")
    parser.add_argument("--answers", default="",
                        help="fixture mode: read a --record-answers sidecar")
    parser.add_argument("--thresholds", default="",
                        help="JSON file overriding recall/precision/fpr")
    parser.add_argument("--gate", action="store_true",
                        help="print one semantic_flag_rate=(x/y) line for run_experiment.py")
    parser.add_argument("--samples", default="",
                        help="with --gate: write ok/impl JSONL samples here")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    path = pathlib.Path(args.fixtures)
    if not path.exists():
        print(f"bench: fixture file not found: {path}", file=sys.stderr)
        return 4
    entries = load_fixtures(path)
    thresholds = dict(DEFAULT_THRESHOLDS)
    if args.thresholds:
        try:
            thresholds.update(json.loads(
                pathlib.Path(args.thresholds).read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            print(f"bench: cannot read thresholds: {exc}", file=sys.stderr)
            return 4

    cases: list[dict] = []
    if args.broken:
        per_question, error = run_baseline(entries, case_sink=cases)
        mode = "control"
    else:
        answers_map = None
        if args.answers:
            answers_map, error = load_answers(pathlib.Path(args.answers))
            if error:
                print(f"bench: {error}", file=sys.stderr)
                return 4
        per_question, error = run_metrics(
            entries, args.mode, pathlib.Path(args.project_root),
            pathlib.Path(args.record_answers) if args.record_answers else None,
            repeats=args.repeat, answers_map=answers_map, case_sink=cases)
        mode = args.mode
    if error:
        print(f"bench: {error}", file=sys.stderr)
        return 4

    summary = summarize(per_question)
    if args.gate:
        defects = [case for case in cases if case["truth_bad"]]
        if not defects:
            print("bench: no defect samples for --gate", file=sys.stderr)
            return 4
        ok = sum(1 for case in defects if case["predicted_bad"])
        if args.samples:
            sample_path = pathlib.Path(args.samples)
            sample_path.parent.mkdir(parents=True, exist_ok=True)
            sample_path.write_text("".join(
                json.dumps({"i": index, "ok": bool(case["predicted_bad"]),
                            "impl": "product", "draft": case["draft"],
                            "question": case["question"]}, ensure_ascii=False)
                + "\n"
                for index, case in enumerate(defects)), encoding="utf-8")
        print(f"semantic_flag_rate={ok / len(defects):.2f} "
              f"({ok}/{len(defects)})")
        return 0

    if args.broken:
        control_recall = summary["macro_recall"]
        passed = control_recall is not None and control_recall >= thresholds["recall"]
        payload = {"mode": mode, "fixtures": len(entries),
                   "per_question": per_question, "summary": summary,
                   "thresholds": thresholds, "control": True,
                   "control_passed": passed,
                   "passed": None}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"CONTROL (field presence) · {len(entries)} drafts")
            print(f"  macro recall {control_recall if control_recall is not None else 'n/a'}")
            print("  " + ("FAILED TO FAIL — the bench cannot discriminate"
                          if passed else "below threshold (expected)"))
        return 3 if passed else 0

    order_swap = order_swap_stability(entries, mode)
    checks = {
        "recall": (summary["macro_recall"], ">=", thresholds["recall"]),
        "precision": (summary["macro_precision"], ">=", thresholds["precision"]),
        "fpr": (summary["macro_fpr"], "<=", thresholds["fpr"]),
    }
    if order_swap is not None:
        checks["order_swap"] = (order_swap, ">=", thresholds.get("order_swap", 0.90))
    passed = all(value is not None and (
        value >= target if operator == ">=" else value <= target)
        for value, operator, target in checks.values())
    payload = {
        "mode": mode,
        "synthetic": mode == "synthetic",
        "fixtures": len(entries),
        "repeats": args.repeat,
        "per_question": per_question,
        "summary": summary,
        "order_swap_stability": order_swap,
        "order_swap_measured": order_swap is not None,
        "thresholds": thresholds,
        "checks": {name: {"value": value, "operator": operator,
                          "target": target}
                   for name, (value, operator, target) in checks.items()},
        "control": False,
        "passed": passed,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"Jev record pre-flight · {mode} · {len(entries)} drafts")
        for key, row in per_question.items():
            print(f"  {key:<28} recall={row['recall']} precision={row['precision']} "
                  f"fpr={row['fpr']} (tp={row['tp']} fp={row['fp']} "
                  f"tn={row['tn']} fn={row['fn']})")
        print(f"  macro recall={summary['macro_recall']} "
              f"precision={summary['macro_precision']} fpr={summary['macro_fpr']}")
        print(f"  order-swap stability={order_swap if order_swap is not None else 'not measured'}")
        if mode == "synthetic":
            print("  SYNTHETIC — labels generated the answers; not evidence")
        print("  " + ("PASS" if passed else "BELOW THRESHOLD"))
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
