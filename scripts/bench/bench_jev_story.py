#!/usr/bin/env python3
"""Story-advisory bench: tier understatement recall and false-positive rate.

Fixtures carry a declared tier and a labelled implied tier. A story is
understated when `implied > declared`; the field-presence/keyword control is
the `--broken` arm.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402
import jev_questions as q  # noqa: E402
import jev_runtime as runtime  # noqa: E402

DEFAULT_FIXTURES = ROOT / "scripts" / "bench" / "fixtures" / "jev" / "stories.jsonl"
# Bare, this bench refused to run ("no recorded implied_tier answer") and CI
# called the refusal red. E-258 approved this fixture at recall 1.0 / fpr 0.0.
BENCH_ARGS = ["--answers", "scripts/bench/fixtures/jev/story-answers.jsonl"]
BENCH_SELF_JUDGED = True

DEFAULT_THRESHOLDS = {"recall": 0.85, "fpr": 0.10}
_KEYWORD_TIER = re.compile(r"security|auth|payment|token", re.I)


def load(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def synthetic_answer(implied: int) -> dict:
    other = 0.05
    return {"type": "choice", "choice": str(implied),
            "probabilities": {str(level): (0.90 if level == implied else other)
                              for level in (1, 2, 3)}}


def keyword_tier(text: str, declared: int) -> int:
    return 3 if _KEYWORD_TIER.search(text) else declared


def confusion(rows: list[tuple[bool, bool]]) -> dict:
    tp = sum(1 for truth, pred in rows if truth and pred)
    fp = sum(1 for truth, pred in rows if not truth and pred)
    tn = sum(1 for truth, pred in rows if not truth and not pred)
    fn = sum(1 for truth, pred in rows if truth and not pred)
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "recall": tp / (tp + fn) if tp + fn else None,
            "fpr": fp / (fp + tn) if fp + tn else None}


def run(entries, mode: str, project_root: pathlib.Path,
        answers_map: dict | None, record_answers: pathlib.Path | None,
        case_sink: list | None = None) -> dict:
    config = None
    if mode == "live":
        config, _warnings = runtime.load_config(project_root)
        if config is None or config.error:
            raise SystemExit("live transport needs a valid [jev] config")
    rows = []
    recorded = []
    for entry in entries:
        story, _error = cli.story_from_text(entry["text"],
                                            pathlib.Path(f"{entry['id']}.md"),
                                            project_root)
        truth = entry["implied_tier"] > entry["declared_tier"]
        if mode == "synthetic":
            answer = synthetic_answer(entry["implied_tier"])
        elif mode == "fixture":
            record = (answers_map or {}).get(entry["id"]) or {}
            answer = record.get("implied_tier")
            if not isinstance(answer, dict):
                raise SystemExit(f"{entry['id']}: no recorded implied_tier answer")
        elif mode == "live":
            result = runtime.ask(
                surface="story-advisory", state=cli.story_state(story),
                questions={"implied_tier": q.question_payload(
                    q.spec_for("implied_tier"))},
                config=config, project_root=project_root, no_cache=True)
            if not result["ok"]:
                raise SystemExit(f"{entry['id']}: {result['error']}")
            answer = result["answers"]["implied_tier"]
            recorded.append({"id": entry["id"],
                             "answers": {"implied_tier": answer}})
        else:
            raise AssertionError(mode)
        signals = cli.evaluate_story({"implied_tier": answer}, story)
        predicted = any(signal["code"] == "tier_understated"
                        for signal in signals)
        rows.append((truth, predicted))
        if case_sink is not None:
            case_sink.append({"draft": entry["id"], "truth_bad": truth,
                              "predicted_bad": predicted})
    if recorded and record_answers:
        record_answers.parent.mkdir(parents=True, exist_ok=True)
        record_answers.write_text("".join(
            json.dumps(row, ensure_ascii=False) + "\n" for row in recorded),
            encoding="utf-8")
    return confusion(rows)


def control(entries, case_sink: list | None = None) -> dict:
    rows = []
    for entry in entries:
        truth = entry["implied_tier"] > entry["declared_tier"]
        predicted = keyword_tier(entry["text"], entry["declared_tier"]) > entry["declared_tier"]
        rows.append((truth, predicted))
        if case_sink is not None:
            case_sink.append({"draft": entry["id"], "truth_bad": truth,
                              "predicted_bad": predicted})
    return confusion(rows)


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
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    entries = load(pathlib.Path(args.fixtures))
    cases: list[dict] = []
    if args.broken:
        metrics = control(entries, cases)
        mode = "control"
    else:
        answers_map = None
        if args.answers:
            answers_map = {row["id"]: row["answers"]
                           for row in load(pathlib.Path(args.answers))}
        metrics = run(entries, args.transport, pathlib.Path(args.project_root),
                      answers_map,
                      pathlib.Path(args.record_answers) if args.record_answers else None,
                      cases)
        mode = args.transport

    if args.gate:
        defects = [case for case in cases if case["truth_bad"]]
        ok = sum(1 for case in defects if case["predicted_bad"])
        if args.samples:
            path = pathlib.Path(args.samples)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(
                json.dumps({"i": index, "ok": bool(case["predicted_bad"]),
                            "impl": "product", "story": case["draft"]}) + "\n"
                for index, case in enumerate(defects)), encoding="utf-8")
        print(f"tier_understatement_rate={ok / len(defects):.2f} "
              f"({ok}/{len(defects)})")
        return 0

    passed = (metrics["recall"] is not None
              and metrics["recall"] >= DEFAULT_THRESHOLDS["recall"]
              and metrics["fpr"] is not None
              and metrics["fpr"] <= DEFAULT_THRESHOLDS["fpr"])
    payload = {"mode": mode, "fixtures": len(entries), **metrics,
               "thresholds": DEFAULT_THRESHOLDS, "control": args.broken,
               "passed": None if args.broken else passed}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"{mode} · {len(entries)} stories")
        print(f"  recall={metrics['recall']} fpr={metrics['fpr']} "
              f"(tp={metrics['tp']} fp={metrics['fp']} "
              f"tn={metrics['tn']} fn={metrics['fn']})")
        if args.broken:
            print("  control must stay below the recall threshold")
        else:
            print("  PASS" if passed else "  FAIL")
    if args.broken:
        control_passed = (metrics["recall"] is not None
                          and metrics["recall"] >= DEFAULT_THRESHOLDS["recall"])
        return 3 if control_passed else 0
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
