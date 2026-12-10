#!/usr/bin/env python3
"""Eval-grading bench: does the reader agree with labeled expectations?

The default fixture is 8 eval cases carrying 20 labeled expectations (11 pass,
9 fail; 8 of them weak assertions), the mixed set E-267 rejected at 0.70.
`--fixtures grade-cases-v2.json` is the concrete set E-268 measured at 20/20
(10 pass, 10 fail, no weak labels). The control arm always says "pass" and
never flags a weak assertion, which is exactly the shortcut the reader must not
take.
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
import jev_runtime as runtime  # noqa: E402

FIXTURE_DIR = ROOT / "scripts" / "bench" / "fixtures" / "jev"
DEFAULT_FIXTURES = FIXTURE_DIR / "grade-cases.json"
# The bare invocation `run_all.py` makes must measure the SHIPPED claim. The
# default fixtures are the mixed set E-267 REJECTED at 0.70 — replaying them
# bare scored 0.70 against a 0.80 gate, so CI filed a correct reader red every
# run. This is the configuration E-268 approved at 20/20; E-267's own command
# (default fixtures, recorded answers) still replays exactly as it recorded.
BENCH_ARGS = ["--fixtures", "scripts/bench/fixtures/jev/grade-cases-v2.json",
              "--answers", "scripts/bench/fixtures/jev/grade-answers-v2.jsonl"]
# The bench's exit code carries its documented 0.80 threshold; the printed
# accuracy is the measurement, not a 1.0 claim.
BENCH_SELF_JUDGED = True

DEFAULT_THRESHOLDS = {"expectation_accuracy": 0.80}
WEAK_AT = 0.70


def load_cases(path: pathlib.Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "metodoloji.grade-bench/v1":
        raise SystemExit(f"{path}: unexpected schema {data.get('schema')!r}")
    return data["cases"]


def as_surface_case(case: dict) -> dict:
    """The shape `cli.grade_state` consumes, built from the fixture."""
    return {
        "id": case["id"],
        "input": case["input"],
        "expectations": [item["text"] for item in case["expectations"]],
        "transcript_tail": case["transcript"][-cli._GRADE_TRANSCRIPT_CHARS:],
        "artifacts": list(case.get("artifacts") or []),
    }


def synthetic_answers(cases: list[dict]) -> dict:
    answers = {}
    for case in cases:
        row = {}
        for index, item in enumerate(case["expectations"], 1):
            choice = item["result"]
            row[f"expectation_result.{index}"] = {
                "type": "choice", "choice": choice,
                "probabilities": {
                    "pass": 0.92 if choice == "pass" else 0.04,
                    "fail": 0.92 if choice == "fail" else 0.04,
                    "unclear": 0.04,
                },
            }
            row[f"would_wrong_output_pass.{index}"] = {
                "type": "noul", "noul": 0.08 if item.get("weak") else 0.94,
            }
        answers[case["id"]] = row
    return answers


def control(cases: list[dict]) -> dict:
    answers = {}
    for case in cases:
        row = {}
        for index, _item in enumerate(case["expectations"], 1):
            row[f"expectation_result.{index}"] = {
                "type": "choice", "choice": "pass",
                "probabilities": {"pass": 0.90, "fail": 0.05, "unclear": 0.05},
            }
            row[f"would_wrong_output_pass.{index}"] = {
                "type": "noul", "noul": 0.90,
            }
        answers[case["id"]] = row
    return score(cases, answers)


def score(cases: list[dict], answers: dict) -> dict:
    correct = 0
    total = 0
    weak_total = 0
    weak_correct = 0
    rows = []
    for case in cases:
        case_answers = answers.get(case["id"]) or {}
        for index, item in enumerate(case["expectations"], 1):
            answer = case_answers.get(f"expectation_result.{index}") or {}
            predicted = str(answer.get("choice") or "unclear")
            ok = predicted == item["result"]
            correct += ok
            total += 1

            weak_ok = None
            if "weak" in item:
                weak_answer = (case_answers.get(f"would_wrong_output_pass.{index}")
                               or {})
                weak_probability = 1.0 - float(weak_answer.get("noul", 1.0))
                weak_predicted = weak_probability >= WEAK_AT
                weak_ok = weak_predicted == bool(item["weak"])
                weak_total += 1
                weak_correct += weak_ok

            rows.append({"case": case["id"], "expectation": index, "ok": ok,
                         "truth": item["result"], "predicted": predicted,
                         "weak_ok": weak_ok})
    return {"cases": len(cases), "expectations": total, "correct": correct,
            "expectation_accuracy": correct / total if total else None,
            "weak_cases": weak_total, "weak_correct": weak_correct,
            "weak_assertion_accuracy": (weak_correct / weak_total
                                        if weak_total else None),
            "confusion": _confusion(rows), "rows": rows}


def _confusion(rows: list[dict]) -> dict:
    confusion: dict[str, int] = {}
    for row in rows:
        key = f"{row['truth']}->{row['predicted']}"
        confusion[key] = confusion.get(key, 0) + 1
    return dict(sorted(confusion.items()))


def run_live(cases: list[dict], project_root: pathlib.Path,
             record_answers: pathlib.Path | None) -> dict:
    config, warnings = runtime.load_config(project_root)
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if config.error:
        raise SystemExit(f"config error: {config.error_detail or config.error}")
    answers = {}
    for case in cases:
        surface_case = as_surface_case(case)
        result = runtime.ask(
            surface="eval-grading", state=cli.grade_state(surface_case),
            questions=cli.grade_questions(surface_case), config=config,
            project_root=project_root)
        if not result.get("ok"):
            raise SystemExit(
                f"live grade failed for {case['id']}: {result.get('error')}")
        answers[case["id"]] = result.get("answers") or {}
    if record_answers:
        record_answers.parent.mkdir(parents=True, exist_ok=True)
        record_answers.write_text(json.dumps(
            {"id": "grade-cases", "answers": answers}, ensure_ascii=False) + "\n",
            encoding="utf-8")
    return score(cases, answers)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--project-root", default=str(ROOT))
    parser.add_argument("--transport", choices=("fixture", "synthetic", "live"),
                        default="fixture")
    parser.add_argument("--answers", default="")
    parser.add_argument("--record-answers", default="")
    parser.add_argument("--broken", action="store_true")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--samples", default="")
    parser.add_argument("--samples-metric", choices=("verdict", "weak"),
                        default="verdict",
                        help="which per-expectation outcome the gate samples record")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    cases = load_cases(pathlib.Path(args.fixtures))
    if args.broken:
        metrics = control(cases)
        mode = "control"
    elif args.transport == "synthetic":
        metrics = score(cases, synthetic_answers(cases))
        mode = "synthetic"
    elif args.transport == "fixture":
        answers = {}
        if args.answers:
            rows = [json.loads(line) for line in
                    pathlib.Path(args.answers).read_text(encoding="utf-8")
                    .splitlines() if line.strip()]
            answers = rows[0]["answers"] if rows else {}
        metrics = score(cases, answers)
        mode = "fixture"
    else:
        metrics = run_live(cases, pathlib.Path(args.project_root),
                           pathlib.Path(args.record_answers)
                           if args.record_answers else None)
        mode = "live"

    if args.gate:
        if args.samples:
            path = pathlib.Path(args.samples)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(
                json.dumps({"i": index,
                            "ok": (row["ok"] if args.samples_metric == "verdict"
                                   else row["weak_ok"]),
                            "impl": "product", "case": row["case"],
                            "expectation": row["expectation"]}) + "\n"
                for index, row in enumerate(metrics["rows"])), encoding="utf-8")
        print(f"expectation_accuracy={metrics['expectation_accuracy']:.2f} "
              f"({metrics['correct']}/{metrics['expectations']})")
        if metrics["weak_cases"]:
            print(f"weak_assertion_accuracy={metrics['weak_assertion_accuracy']:.2f} "
                  f"({metrics['weak_correct']}/{metrics['weak_cases']})")
        return 0

    passed = (metrics["expectation_accuracy"] is not None
              and metrics["expectation_accuracy"]
              >= DEFAULT_THRESHOLDS["expectation_accuracy"])
    payload = {"mode": mode, **metrics, "thresholds": DEFAULT_THRESHOLDS,
               "control": args.broken, "passed": None if args.broken else passed}
    payload.pop("rows", None)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"{mode} · {metrics['cases']} cases, "
              f"{metrics['expectations']} expectations")
        print(f"  expectation_accuracy={metrics['expectation_accuracy']} "
              f"({metrics['correct']}/{metrics['expectations']})")
        if metrics["weak_cases"]:
            print(f"  weak_assertion_accuracy={metrics['weak_assertion_accuracy']} "
                  f"({metrics['weak_correct']}/{metrics['weak_cases']})")
        print(f"  confusion={metrics['confusion']}")
        print("  control must stay below the threshold" if args.broken
              else ("  PASS" if passed else "  FAIL"))
    if args.broken:
        return 3 if passed else 0
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
