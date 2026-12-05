#!/usr/bin/env python3
"""Routing determinism over recorded Jev answers (E-256 contract).

The same recorded answers must produce the same signals on every pass. The
`--broken` arm perturbs one answer between passes, so a router that ignores the
answer (or a bench that compares nothing) cannot claim agreement.
"""

from __future__ import annotations

import argparse
import copy
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev as cli  # noqa: E402

DEFAULT_FIXTURES = ROOT / "scripts" / "bench" / "fixtures" / "jev" / "preflight.jsonl"
DEFAULT_ANSWERS = ROOT / "scripts" / "bench" / "fixtures" / "jev" / "recorded-answers.jsonl"
PASSES = 5


def load(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def signals(record: dict, answers: dict) -> str:
    return json.dumps(cli.evaluate_record(answers, record), sort_keys=True,
                      ensure_ascii=False)


def run(fixtures: list[dict], answer_map: dict, broken: bool,
        samples: pathlib.Path | None) -> tuple[int, int]:
    good = 0
    rows = []
    for entry in fixtures:
        record, error = cli.record_from_text(
            entry["text"], pathlib.Path(f"{entry['id']}.md"))
        if error:
            raise SystemExit(f"{entry['id']}: {error}")
        base = answer_map[entry["id"]]
        first = signals(record, base)
        agreed = True
        for attempt in range(1, PASSES):
            answers = copy.deepcopy(base)
            if broken and attempt > 0:
                # One draft gets a different answer after the first pass.
                if entry["id"] == fixtures[0]["id"]:
                    answers["theory_is_mechanism"] = {
                        "type": "noul", "noul": 0.0}
            if signals(record, answers) != first:
                agreed = False
        good += int(agreed)
        rows.append({"i": len(rows), "ok": agreed, "impl": "product",
                     "draft": entry["id"]})
    if samples is not None:
        samples.parent.mkdir(parents=True, exist_ok=True)
        samples.write_text("".join(json.dumps(row) + "\n" for row in rows),
                           encoding="utf-8")
    return good, len(fixtures)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--answers", default=str(DEFAULT_ANSWERS))
    parser.add_argument("--samples", default="")
    parser.add_argument("--broken", action="store_true")
    args = parser.parse_args(argv)

    fixtures = load(pathlib.Path(args.fixtures))
    answer_map = {row["id"]: row["answers"]
                  for row in load(pathlib.Path(args.answers))}
    missing = [entry["id"] for entry in fixtures
               if entry["id"] not in answer_map]
    if missing:
        print(f"routing: no recorded answers for {', '.join(missing)}",
              file=sys.stderr)
        return 4
    good, total = run(fixtures, answer_map, args.broken,
                      pathlib.Path(args.samples) if args.samples else None)
    print(f"routing_agreement_rate={good / total:.2f} ({good}/{total})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
