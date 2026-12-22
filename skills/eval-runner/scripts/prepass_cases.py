#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# ///
"""Build a `metodoloji.grade-cases/v1` file from a completed eval run.

The Jev `grade` pre-pass needs one entry per case with the input, the rubric,
the transcript path, and the artifacts directory. This script reads those from
the run folder `run_evals.py` already wrote; it never invents a case and never
writes `grading.json`.

Run:
    python3 prepass_cases.py --cases evals/cases.json --run-dir ~/evals/2026...
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

SCHEMA = "metodoloji.grade-cases/v1"


def load_cases(path: pathlib.Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("cases")
    if not isinstance(data, list):
        raise ValueError("cases file must be a list or {'cases': [...]}")
    return [case for case in data if isinstance(case, dict)]


def compose_prompt(case: dict) -> str:
    """Mirror run_evals.compose_prompt: state_prefix, then the input."""
    text = str(case.get("input") or "")
    prefix = case.get("state_prefix")
    if isinstance(prefix, str) and prefix.strip():
        return f"{prefix}\n\n{text}"
    return text


def _self_command(cases: pathlib.Path, run_dir: pathlib.Path,
                  config: str, out: pathlib.Path | None = None) -> str:
    """Runnable re-invocation of this script for one config choice (E-461).

    The ambiguous-config refusal printed bare option advice (`pass --config;
    run.json configs: ...`) with no script path, no resolved input paths, and
    no concrete config name, so a caller in another cwd had to rebuild the
    whole invocation. Anchor the script at its absolute path and quote the
    resolved inputs (plus --out when the caller supplied one).
    """
    import shlex
    parts = ["python3", shlex.quote(str(pathlib.Path(__file__).resolve())),
             "--cases", shlex.quote(str(cases)),
             "--run-dir", shlex.quote(str(run_dir)),
             "--config", shlex.quote(str(config))]
    if out is not None:
        parts += ["--out", shlex.quote(str(out))]
    return " ".join(parts)


def resolve_config(run_dir: pathlib.Path, config: str | None, *,
                   remedy=None) -> str:
    if config:
        return config
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    configs = [name for name in (run.get("configs") or []) if name]
    if len(configs) == 1:
        return configs[0]
    if not configs:
        raise ValueError("run.json declares no configs; cannot infer --config")
    if remedy is None:
        raise ValueError("run.json configs: " + ", ".join(configs))
    commands = " or ".join(f"`{remedy(name)}`" for name in configs)
    raise ValueError(
        f"run.json declares {len(configs)} configs ({', '.join(configs)}); "
        f"choose one with: {commands}")


def case_dir_for(run_dir: pathlib.Path, config: str,
                 case_id: str) -> pathlib.Path | None:
    base = run_dir / config / case_id
    if (base / "transcript.jsonl").is_file():
        return base
    first = base / "run-1"
    if (first / "transcript.jsonl").is_file():
        return first
    return None


def build(run_dir: pathlib.Path, config: str,
          cases: list[dict]) -> tuple[dict, list[str]]:
    entries = []
    skipped = []
    for case in cases:
        case_id = str(case.get("id") or "").strip()
        rubric = case.get("rubric")
        if not case_id:
            skipped.append("(case without id)")
            continue
        if not isinstance(rubric, list) or not rubric:
            skipped.append(f"{case_id}: no rubric")
            continue
        case_dir = case_dir_for(run_dir, config, case_id)
        if case_dir is None:
            skipped.append(f"{case_id}: no transcript")
            continue
        prompt_file = case_dir / "prompt.txt"
        text = (prompt_file.read_text(encoding="utf-8")
                if prompt_file.is_file() else compose_prompt(case))
        entry = {
            "id": case_id,
            "input": text,
            "rubric": [str(item) for item in rubric],
            "transcript_path": str((case_dir / "transcript.jsonl").resolve()),
        }
        cwd = case_dir / "cwd"
        if cwd.is_dir():
            entry["artifacts_dir"] = str(cwd.resolve())
        entries.append(entry)
    return {"schema": SCHEMA, "cases": entries}, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=pathlib.Path)
    parser.add_argument("--run-dir", required=True, type=pathlib.Path)
    parser.add_argument("--config", default=None,
                        help="config name; inferred when run.json has one")
    parser.add_argument("--out", default=None, type=pathlib.Path,
                        help="output path (default <run-dir>/grade-cases.json)")
    args = parser.parse_args(argv)

    try:
        cases = load_cases(args.cases)
        cases_path = args.cases.resolve()
        run_dir = args.run_dir.resolve()
        out_path = args.out.resolve() if args.out else None
        config = resolve_config(
            args.run_dir, args.config,
            remedy=lambda name: _self_command(cases_path, run_dir, name,
                                              out_path))
    except (OSError, ValueError) as exc:
        print(f"prepass_cases: {exc}", file=sys.stderr)
        return 4

    payload, skipped = build(args.run_dir, config, cases)
    for reason in skipped:
        print(f"prepass_cases: skipped {reason}", file=sys.stderr)
    if not payload["cases"]:
        print("prepass_cases: no gradeable cases; nothing written",
              file=sys.stderr)
        return 0

    out = pathlib.Path(args.out) if args.out else args.run_dir / "grade-cases.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    expectations = sum(len(case["rubric"]) for case in payload["cases"])
    print(f"wrote {out}: {len(payload['cases'])} case(s), "
          f"{expectations} expectation(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
