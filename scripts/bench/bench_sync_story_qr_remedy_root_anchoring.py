#!/usr/bin/env python3
"""bench_sync_story_qr_remedy_root_anchoring — does sync-story-qr name runnable rooted apply/check remedies?

    python3 scripts/bench/bench_sync_story_qr_remedy_root_anchoring.py --samples docs/experiments/E-452/raw/samples.jsonl
    python3 scripts/bench/bench_sync_story_qr_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. --check on a pending embedded QR table names an anchored rooted --apply command
  2. --dry-run prints the same anchored rooted --apply command and writes nothing
  3. running the printed --apply command from another cwd rewrites the story table and prints an anchored rooted --check command
  4. the printed --check command runs from another cwd, exits 0, and prints no further remedy
  5. dangling, unowned and uncovered-only runs print no --apply command (apply cannot fix them) yet still exit 1 under --check
  6. clean trees stay command-free under --check/--dry-run, and a repeated --apply is a no-op that stays rooted
  7. no legacy bare "--apply"/"--check" option spelling remains and repeated calls are deterministic
  8. the caller cwd stays empty and nonexistent project roots still fail cleanly without a traceback

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare option spelling, restoring the non-runnable remedy.

The metric is `sync_story_qr_remedy_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sync-story-qr.py"

THRESHOLD = "sync_story_qr_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check on a pending embedded QR table names an anchored rooted --apply command",
    "dry-run prints the same anchored rooted --apply command and writes nothing",
    "running the printed --apply command from another cwd rewrites the story table and prints an anchored rooted --check command",
    "the printed --check command runs from another cwd, exits 0, and prints no further remedy",
    "dangling, unowned and uncovered-only runs print no --apply command yet still exit 1 under --check",
    "clean trees stay command-free under check/dry-run, and a repeated --apply is a no-op that stays rooted",
    "no legacy bare option spelling remains and repeated calls are deterministic",
    "the caller cwd stays empty and nonexistent project roots still fail cleanly without a traceback",
)

LEGACY = ("`--apply`", "`--check`", "--apply`", "--check`")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(root, *args):
            return " ".join(args) if args else "--apply"
        module._self_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _pending_project(root) -> pathlib.Path:
    project = pathlib.Path(root) / "project"
    stories = project / "docs" / "development" / "stories"
    quality = project / "docs" / "quality"
    stories.mkdir(parents=True, exist_ok=True)
    quality.mkdir(parents=True, exist_ok=True)
    (stories / "S-021.md").write_text(
        "# Methodology Record: S-021\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u23f3 pending | \u2014 | \u2014 |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-018.md\n",
        encoding="utf-8")
    (quality / "QR-018.md").write_text(
        "# Quality Record: QR-018\n\n- **Status:** APPROVED\n- **Story:** S-021\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u2705 passed | bench | 2026-12-03 |\n",
        encoding="utf-8")
    return project


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_cwd = os.getcwd()
    old_argv = sys.argv
    sys.argv = ["sync-story-qr.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main()
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 \S+sync-story-qr\.py [^`\n]+?)`", text)]


def _anchored(command: str, root, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + str(SCRIPT) + " ")
            and command.endswith(f"--project-root {root}")
            and all(needle in command for needle in needles))


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _probe_check_pending(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    module = _load(f"sync_qr_check_{_BROKEN}")
    _install_control(module, _BROKEN)
    resolved = project.resolve()
    rc, out, err = _call(module, ["--check", "--project-root", str(project)], cwd)
    command = _first(out)
    ok = (rc == 1 and "needing sync: 1" in out
          and _anchored(command, resolved, "--apply")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_dry_run(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    story = project / "docs/development/stories/S-021.md"
    before = story.read_text(encoding="utf-8")
    module = _load(f"sync_qr_dry_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--dry-run", "--project-root", str(project)], cwd)
    command = _first(out)
    ok = (rc == 0 and "needing sync: 1" in out
          and _anchored(command, project.resolve(), "--apply")
          and story.read_text(encoding="utf-8") == before
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r} unchanged={story.read_text(encoding='utf-8') == before}"


def _probe_apply_from_elsewhere(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    resolved = project.resolve()
    story = project / "docs/development/stories/S-021.md"
    module = _load(f"sync_qr_apply_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["--dry-run", "--project-root", str(project)], cwd)
    apply_cmd = _first(out)
    proc = _run(apply_cmd, cwd) if _anchored(apply_cmd, resolved, "--apply") else {"rc": -1, "out": "", "err": ""}
    check_cmd = _first(proc["out"])
    text = story.read_text(encoding="utf-8")
    ok = (rc == 0 and _anchored(apply_cmd, resolved, "--apply")
          and proc["rc"] == 0 and "rewrote 1 file(s)" in proc["out"]
          and "DoD-001 | \u2705 passed" in text
          and _anchored(check_cmd, resolved, "--check")
          and not list(cwd.iterdir()))
    return ok, f"apply={apply_cmd!r} run={proc!r} check={check_cmd!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_followup_check(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    resolved = project.resolve()
    module = _load(f"sync_qr_follow_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["--apply", "--project-root", str(project)], cwd)
    check_cmd = _first(out)
    proc = _run(check_cmd, cwd) if _anchored(check_cmd, resolved, "--check") else {"rc": -1, "out": ""}
    ok = (rc == 0 and _anchored(check_cmd, resolved, "--check")
          and proc["rc"] == 0 and "needing sync: 0" in proc["out"]
          and not _commands(proc["out"])
          and not list(cwd.iterdir()))
    return ok, f"apply_rc={rc} out={out!r} check={check_cmd!r} run={proc!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_non_fixable(root):
    cwd = _cwd_of(root)
    results = []
    ok = True
    for kind in ("dangling", "unowned"):
        project = pathlib.Path(root) / kind
        stories = project / "docs" / "development" / "stories"
        stories.mkdir(parents=True, exist_ok=True)
        if kind == "dangling":
            (stories / "S-090.md").write_text(
                "# Methodology Record: S-090\n\n| Field | Value |\n|------|-------|\n"
                "| Status | done |\n\n"
                "## Quality Record (QR)\n\n"
                "- **QR Record Path**: docs/quality/QR-090.md\n",
                encoding="utf-8")
        else:
            (stories / "S-091.md").write_text(
                "# Story: S-091\n- **Status:** done\n", encoding="utf-8")
        module = _load(f"sync_qr_{kind}_{_BROKEN}")
        _install_control(module, _BROKEN)
        rc, out, err = _call(module, ["--check", "--project-root", str(project)], cwd)
        marker = "DANGLING" if kind == "dangling" else "UNOWNED"
        ok = ok and rc == 1 and marker in out and not _commands(out + err)
        results.append((kind, rc, marker in out, bool(_commands(out + err))))

    project = pathlib.Path(root) / "uncovered"
    stories = project / "docs" / "development" / "stories"
    quality = project / "docs" / "quality"
    stories.mkdir(parents=True, exist_ok=True)
    quality.mkdir(parents=True, exist_ok=True)
    (stories / "S-092.md").write_text(
        "# Methodology Record: S-092\n\n| Field | Value |\n|------|-------|\n"
        "| Status | done |\n\n## Definition of Done\n\n- [x] DoD-001: one\n"
        "- [x] DoD-002: two\n\n"
        "## Quality Record (QR)\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u2705 passed | ok | 2026-12-03 |\n"
        "### QR Summary\n- **QR Record Path**: docs/quality/QR-092.md\n",
        encoding="utf-8")
    (quality / "QR-092.md").write_text(
        "# Quality Record: QR-092\n\n- **Status:** APPROVED\n- **Story:** S-092\n\n"
        "| DoD Item | Status | Evidence | Date |\n"
        "|----------|--------|----------|------|\n"
        "| DoD-001 | \u2705 passed | ok | 2026-12-03 |\n",
        encoding="utf-8")
    module = _load(f"sync_qr_uncovered_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc_u, out_u, err_u = _call(module, ["--check", "--project-root", str(project)], cwd)
    ok = ok and rc_u == 1 and "COVERAGE" in out_u and not _commands(out_u + err_u)
    results.append(("uncovered", rc_u, "COVERAGE" in out_u, bool(_commands(out_u + err_u))))
    ok = ok and not list(cwd.iterdir())
    return ok, f"results={results!r} cwd={sorted(p.name for p in cwd.iterdir())}"


def _probe_clean_and_repeat(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    resolved = project.resolve()
    module = _load(f"sync_qr_clean_{_BROKEN}")
    _install_control(module, _BROKEN)
    rc_a, out_a, _ = _call(module, ["--apply", "--project-root", str(project)], cwd)
    story = project / "docs/development/stories/S-021.md"
    after_first = story.read_text(encoding="utf-8")
    rc_b, out_b, _ = _call(module, ["--apply", "--project-root", str(project)], cwd)
    second_rooted = _anchored(_first(out_b), resolved, "--check")
    rc_c, out_c, _ = _call(module, ["--check", "--project-root", str(project)], cwd)
    rc_d, out_d, _ = _call(module, ["--dry-run", "--project-root", str(project)], cwd)
    ok = (rc_a == 0 and "rewrote 1 file(s)" in out_a
          and rc_b == 0 and "rewrote 0 file(s)" in out_b and second_rooted
          and story.read_text(encoding="utf-8") == after_first
          and rc_c == 0 and "needing sync: 0" in out_c and not _commands(out_c)
          and rc_d == 0 and not _commands(out_d)
          and not list(cwd.iterdir()))
    return ok, f"first={out_a!r} second={out_b!r} check={out_c!r} dry={out_d!r}"


def _probe_legacy_and_deterministic(root):
    project = _pending_project(root)
    cwd = _cwd_of(root)
    module = _load(f"sync_qr_legacy_{_BROKEN}")
    _install_control(module, _BROKEN)
    first = _call(module, ["--check", "--project-root", str(project)], cwd)
    second = _call(module, ["--check", "--project-root", str(project)], cwd)
    legacy = [phrase for phrase in LEGACY
              if phrase in (first[1] + first[2])]
    ok = (first == second and first[0] == 1
          and not legacy and not list(cwd.iterdir()))
    return ok, f"deterministic={first == second} legacy={legacy!r} out={first[1]!r}"


def _probe_cwd_and_missing_root(root):
    cwd = _cwd_of(root)
    module = _load(f"sync_qr_missing_{_BROKEN}")
    _install_control(module, _BROKEN)
    missing = pathlib.Path(root) / "does-not-exist"
    rc, out, err = _call(module, ["--check", "--project-root", str(missing)], cwd)
    ok = (rc == 0 and "stories scanned: 0" in out
          and not _commands(out + err) and "Traceback" not in err
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} err={err!r} cwd={sorted(p.name for p in cwd.iterdir())}"


PROBES = (
    _probe_check_pending,
    _probe_dry_run,
    _probe_apply_from_elsewhere,
    _probe_followup_check,
    _probe_non_fixable,
    _probe_clean_and_repeat,
    _probe_legacy_and_deterministic,
    _probe_cwd_and_missing_root,
)


_BROKEN = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="sync-qr-remedy-"))
        try:
            ok, detail = probe(root)
            records.append({"check": name, "ok": bool(ok), "detail": detail,
                            "impl": "broken" if _BROKEN else "product"})
        except Exception as exc:
            records.append({"check": name, "ok": False,
                            "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                            "impl": "broken" if _BROKEN else "product"})
        finally:
            shutil.rmtree(root, ignore_errors=True)
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print(f"sync_story_qr_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
