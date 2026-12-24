#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# ///
"""Bounded auto-iterate loop: scan → eval → propose → apply/revert.

Turns the self-improvement.md 4-beat loop into a runnable harness. The loop's
MECHANICS are enforced in code: round bound, one change per round, revert on
regression, and a full typed trail file. The CONTENT of each proposed fix is
delegated to an external "improver" command (an LLM invocation) because writing
a skill fix is a language act, not a mechanical one — the harness guarantees the
discipline around it.

The evaluator is a command that, given a skill path, prints a JSON score:
  {"score": 0.0..1.0, "modes": {...}}   higher is better.

Usage:
  python3 auto_iterate.py --skill SKILL.md --eval CMD --improve CMD \\
      --rounds 5 --pass-threshold 0.9 --trail PATH

  --eval CMD      shell command; {skill} is substituted with the skill path
  --improve CMD   shell command; {skill} is substituted, receives the finding
                  on stdin, and must write the improved skill to stdout (or to
                  a path printed on stdout). The harness applies it.
  --rounds N      hard stop (default 5)
  --pass-threshold F  stop early when score >= F (default 0.9)
  --trail PATH    where to write the typed trail (default: run dir)

Exit: 0 when the pass condition was met, 1 when rounds ran out without passing,
2 on usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path


def _log(trail: Path, entry_type: str, text: str) -> None:
    """Append a typed line to the trail (append-only, plain markdown)."""
    trail.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%dT%H:%M")
    with open(trail, "a", encoding="utf-8") as fh:
        fh.write(f"- ({entry_type}) {text}  ({stamp})\n")


_SELF = Path(__file__).resolve()


def _remedy_command(args) -> str:
    """Anchored, shell-safe invocation with the skill path left as a placeholder."""
    parts = [
        "python3", shlex.quote(str(_SELF)),
        "--skill", '"<skill directory>"',
        "--eval", shlex.quote(str(args.eval)),
        "--improve", shlex.quote(str(args.improve)),
        "--rounds", shlex.quote(str(args.rounds)),
        "--pass-threshold", shlex.quote(str(args.pass_threshold)),
    ]
    if args.trail is not None:
        parts += ["--trail", shlex.quote(str(args.trail))]
    if args.finding != "improve the skill":
        parts += ["--finding", shlex.quote(str(args.finding))]
    return " ".join(parts)


_USAGE_REQUIRED = ("--skill", "--eval", "--improve")
_USAGE_PATHS = ("--skill", "--trail")
_USAGE_VALUES = (
    "--skill", "--eval", "--improve", "--rounds", "--pass-threshold",
    "--trail", "--finding",
)
_USAGE_PLACEHOLDERS = {
    "--skill": "<skill directory>",
    "--eval": "<eval command>",
    "--improve": "<improve command>",
    "--rounds": "<N>",
    "--pass-threshold": "<0.0-1.0>",
    "--trail": "<trail path>",
    "--finding": "<finding>",
}


def _usage_parse(raw_argv: list[str]) -> list[tuple[str, str | None]]:
    """Ordered supplied value flags (E-514)."""
    ordered: list[tuple[str, str | None]] = []
    by_flag: dict[str, int] = {}
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        flag = None
        value = None
        if token in _USAGE_VALUES:
            flag = token
            if index + 1 < len(raw_argv) and not raw_argv[index + 1].startswith("-"):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
        elif token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in _USAGE_VALUES:
                flag = name
                value = candidate
            index += 1
        else:
            index += 1
            continue
        if flag in by_flag:
            ordered[by_flag[flag]] = (flag, value)
        else:
            by_flag[flag] = len(ordered)
            ordered.append((flag, value))
    return ordered


def _quote_usage_arg(arg: object) -> str:
    text = str(arg)
    if text.startswith("<") and text.endswith(">"):
        return f'"{text}"'
    return shlex.quote(text)


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-514).

    argparse printed a bare `usage: auto_iterate.py` block plus required,
    invalid-int, invalid-float, unrecognized or expected-one-argument errors
    with no script path and no fillable invocation. Rebuild supplied flags in
    order, resolve supplied paths, insert quoted placeholders for missing,
    blank, dangling or invalid values, anchor at this script's absolute path,
    and drop the bare usage block.
    """
    ordered = _usage_parse(raw_argv)
    supplied = dict(ordered)
    parts: list[str] = []
    for flag, value in ordered:
        clean = value.strip() if isinstance(value, str) else ""
        invalid = False
        if flag == "--rounds" and value is not None:
            try:
                int(clean)
            except ValueError:
                invalid = True
        elif flag == "--pass-threshold" and value is not None:
            try:
                float(clean)
            except ValueError:
                invalid = True
        if invalid:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
        elif clean:
            if flag in _USAGE_PATHS:
                parts += [flag, str(Path(value).resolve())]
            else:
                parts += [flag, value]
        else:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
    for flag in _USAGE_REQUIRED:
        if flag not in supplied:
            parts += [flag, _USAGE_PLACEHOLDERS[flag]]
    return " ".join(
        ["python3", _quote_usage_arg(_SELF)]
        + [_quote_usage_arg(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-514)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def _render_command(cmd: str, skill: str) -> str:
    """Substitute {skill} as one shell-safe argument."""
    return cmd.replace("{skill}", shlex.quote(str(skill)))


def _run(cmd: str, skill: str, stdin_text: str = "") -> tuple[int, str]:
    """Run a command with {skill} substituted. Returns (rc, stdout)."""
    real = _render_command(cmd, skill)
    try:
        proc = subprocess.run(
            real, shell=True, input=stdin_text,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=600,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def _parse_score(stdout: str) -> float:
    """Best-effort parse of a score from eval stdout (JSON or bare float)."""
    stdout = stdout.strip()
    try:
        return float(stdout)
    except ValueError:
        pass
    try:
        data = json.loads(stdout)
        if isinstance(data, dict):
            return float(data.get("score", 0.0))
        return float(data)
    except (ValueError, json.JSONDecodeError):
        return 0.0


def _apply_improvement(skill: Path, improve_cmd: str) -> tuple[bool, str]:
    """Run the improver; apply its stdout as the new skill. Returns (ok, detail)."""
    rc, out = _run(improve_cmd, str(skill))
    if rc != 0 or not out.strip():
        return False, f"improver failed (rc={rc})"
    # The improver may print a path (to a file it wrote) or the content directly.
    maybe_path = out.strip().splitlines()[-1].strip()
    candidate = Path(maybe_path)
    if candidate.is_file() and ".md" in maybe_path.lower():
        content = candidate.read_text(encoding="utf-8")
    else:
        content = out
    skill.write_text(content, encoding="utf-8")
    return True, f"applied (len={len(content)})"


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _AnchoredParser._raw_argv = raw_argv
    p = _AnchoredParser(description=__doc__)
    p.add_argument("--skill", required=True, type=Path)
    p.add_argument("--eval", required=True, help="shell cmd; {skill} substituted; prints score")
    p.add_argument("--improve", required=True, help="shell cmd; {skill} substituted; reads finding on stdin, writes new skill to stdout")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--pass-threshold", type=float, default=0.9)
    p.add_argument("--trail", type=Path, default=None)
    p.add_argument("--finding", default="improve the skill",
                   help="finding passed to the improver each round")
    args = p.parse_args(raw_argv)

    if not args.skill.is_file():
        print(f"skill not found: {args.skill} — run `{_remedy_command(args)}`",
              file=sys.stderr)
        return 2
    trail = args.trail or Path(f".auto-iterate-{args.skill.stem}.trail.md")

    _log(trail, "event", f"auto-iterate start: skill={args.skill}, rounds={args.rounds}, threshold={args.pass_threshold}")

    best_score = -1.0
    best_content = args.skill.read_text(encoding="utf-8")
    for rnd in range(1, args.rounds + 1):
        # Beat 1: eval the CURRENT skill.
        rc, out = _run(args.eval, str(args.skill))
        score = _parse_score(out) if rc == 0 else 0.0
        _log(trail, "event", f"round {rnd}: eval score={score} (rc={rc})")
        if score >= args.pass_threshold:
            _log(trail, "decision", f"round {rnd}: PASS (score {score} >= {args.pass_threshold}) — stop")
            print(f"PASS at round {rnd} (score {score})")
            return 0
        if score > best_score:
            best_score = score
            best_content = args.skill.read_text(encoding="utf-8")

        # Beat 2: propose + apply ONE change.
        _log(trail, "decision", f"round {rnd}: propose fix — {args.finding}")
        ok, detail = _apply_improvement(args.skill, args.improve)
        if not ok:
            _log(trail, "note", f"round {rnd}: improver failed ({detail}) — revert")
            args.skill.write_text(best_content, encoding="utf-8")
            continue

        # Beat 3: re-eval; revert if regression.
        rc2, out2 = _run(args.eval, str(args.skill))
        new_score = _parse_score(out2) if rc2 == 0 else 0.0
        _log(trail, "event", f"round {rnd}: re-eval score={new_score} (was {score})")
        if new_score < score:
            _log(trail, "note", f"round {rnd}: regression ({new_score} < {score}) — revert")
            args.skill.write_text(best_content, encoding="utf-8")
            continue
        # Improved: keep, continue to next round.
        best_score = new_score
        best_content = args.skill.read_text(encoding="utf-8")
        _log(trail, "direction", f"round {rnd}: kept improvement (score {new_score})")

    _log(trail, "direction",
         f"auto-iterate end: rounds exhausted, best score {best_score}, "
         f"threshold {args.pass_threshold} NOT met")
    print(f"ROUNDS EXHAUSTED (best {best_score})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
