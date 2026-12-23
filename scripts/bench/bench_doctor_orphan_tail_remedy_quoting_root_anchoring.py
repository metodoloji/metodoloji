#!/usr/bin/env python3
"""bench_doctor_orphan_tail_remedy_quoting_root_anchoring — is the orphan tail remedy runnable?

    python3 scripts/bench/bench_doctor_orphan_tail_remedy_quoting_root_anchoring.py --samples docs/experiments/E-483/raw/samples.jsonl
    python3 scripts/bench/bench_doctor_orphan_tail_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a board with more than eight orphan record keys on a spaced/apostrophe plugin and project prints an exact quoted anchored tail unset command carrying repeated --key flags before --project-root, names every remaining key, drops the legacy `--key …` ellipsis, and leaves the caller cwd empty
  2. executing the printed tail command from another spaced cwd clears every remaining orphan key while preserving the first eight warnings, leaves both caller cwds empty, and a follow-up individual remedy clears its own key
  3. the live plugin source carries the multi-key tail remedy, drops the malformed legacy tail, and the live doctor on a spaced/apostrophe project prints the exact live anchored quoted command
  4. a healthy board emits command-free warnings while the live source keeps the anchored first-eight remedy and multi-key tail invariant
  5. repeated doctor runs across two spaced/apostrophe roots are byte-identical, anchor every tail command at its own quoted root and plugin script path, and leave caller cwds empty

`--broken` restores the pre-fix malformed tail warning
(`same remedy` with an ellipsis placeholder) that duplicates --key after --project-root and
carries an ellipsis placeholder instead of the remaining keys.

The metric is `doctor_orphan_tail_remedy_quoting_root_anchoring_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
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
DIAG = ROOT / "hooks" / "engine" / "modules" / "blackboard_diagnostics.py"
BB_SCRIPT = ROOT / "hooks" / "scripts" / "blackboard.py"
ORPHAN_KEYS = tuple(f"E-{n:03d}" for n in range(901, 912))

THRESHOLD = "doctor_orphan_tail_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a board with more than eight orphan record keys on a spaced/apostrophe plugin and project prints an exact quoted anchored tail unset command carrying repeated --key flags before --project-root, names every remaining key, drops the legacy `--key …` ellipsis, and leaves the caller cwd empty",
    "executing the printed tail command from another spaced cwd clears every remaining orphan key while preserving the first eight warnings, leaves both caller cwds empty, and a follow-up individual remedy clears its own key",
    "the live plugin source carries the multi-key tail remedy, drops the malformed legacy tail, and the live doctor on a spaced/apostrophe project prints the exact live anchored quoted command",
    "a healthy board emits command-free warnings while the live source keeps the anchored first-eight remedy and multi-key tail invariant",
    "repeated doctor runs across two spaced/apostrophe roots are byte-identical, anchor every tail command at its own quoted root and plugin script path, and leave caller cwds empty",
)

LEGACY_SOURCE = "same remedy (`{_unset} --key …`); {len(record_orphans)} in total"
LEGACY_OUTPUT = "--key …"

_BROKEN = False


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT", "METODOLOJI_PLUGIN_ROOT"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _build_plugin(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    shutil.copy2(BB_SCRIPT, plugin / "hooks" / "scripts" / "blackboard.py")
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    diag_copy = (plugin / "hooks" / "engine" / "modules"
                 / "blackboard_diagnostics.py")
    source = diag_copy.read_text(encoding="utf-8")
    if _BROKEN:
        pattern = re.compile(
            r"        if len\(record_orphans\) > 8:\n.*?"
            r"                f\"remedy \(`\{_unset_rest\}`\); \{len\(record_orphans\)\} in total\"\n"
            r"            \)\n", re.S)
        replacement = (
            "        if len(record_orphans) > 8:\n"
            "            warnings.append(\n"
            "                f\"{len(record_orphans) - 8} more board key(s) name records with \"\n"
            "                f\"no file on disk ({', '.join(record_orphans[8:])}) — same \"\n"
            "                f\"remedy (`{_unset} --key …`); {len(record_orphans)} in total\"\n"
            "            )\n")
        source, count = pattern.subn(lambda _m: replacement, source, count=1)
        if count != 1:
            raise AssertionError("could not rewrite blackboard_diagnostics.py for --broken")
        diag_copy.write_text(source, encoding="utf-8")
    return plugin


def _doctor(plugin: pathlib.Path, project: pathlib.Path,
            cwd: pathlib.Path, keys: tuple[str, ...] = ORPHAN_KEYS) -> dict:
    script = (
        "import json, os, sys\n"
        "plugin, project = sys.argv[1], sys.argv[2]\n"
        "keys = sys.argv[3:]\n"
        "sys.path.insert(0, os.path.join(plugin, 'hooks', 'engine'))\n"
        "os.environ['METODOLOJI_BLACKBOARD_BACKEND'] = 'json'\n"
        "os.environ['METODOLOJI_NO_BLACKBOARD'] = '1'\n"
        "from modules import blackboard as bb\n"
        "for key in keys:\n"
        "    bb.write_key(project, key, 'APPROVED: evidence with no record')\n"
        "print(json.dumps(bb.doctor(project), ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(plugin), str(project), *keys],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    if proc.returncode != 0:
        raise AssertionError(f"doctor subprocess failed: {proc.stderr}")
    return json.loads(proc.stdout)


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _orphan_warnings(report: dict) -> list[str]:
    return [w for w in report.get("warnings") or [] if "no file on disk" in w]


def _tail_warning(report: dict) -> str:
    hits = [w for w in _orphan_warnings(report) if "more board key(s)" in w]
    return hits[0] if len(hits) == 1 else ""


def _sq(text: str) -> str:
    return shlex.quote(str(text))


def _expected_tail(plugin: pathlib.Path, project: pathlib.Path,
                   keys: tuple[str, ...]) -> str:
    script = plugin / "hooks" / "scripts" / "blackboard.py"
    parts = ["python3", _sq(str(script)), "unset"]
    for key in keys:
        parts += ["--key", _sq(key)]
    parts += ["--project-root", _sq(str(project.resolve()))]
    return " ".join(parts)


def _run_printed(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(
        tokens, capture_output=True, text=True, encoding="utf-8", timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_exact_tail(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "first it's project").resolve()
    cwd = _cwd(root, "exact cwd")
    report = _doctor(plugin, project, cwd)
    warnings = _orphan_warnings(report)
    tail = _tail_warning(report)
    commands = _commands(tail)
    remaining = ORPHAN_KEYS[8:]
    expected = _expected_tail(plugin, project, remaining)
    tokens = shlex.split(commands[0]) if len(commands) == 1 else []
    key_flags = tokens.count("--key") if tokens else 0
    root_index = tokens.index("--project-root") if "--project-root" in tokens else -1
    keys_before_root = (root_index > 0 and all(
        tokens[i] == "--key" and tokens[i + 1] in remaining
        for i in range(3, root_index, 2)))
    ok = (len(warnings) == 9
          and len(commands) == 1
          and commands[0] == expected
          and key_flags == len(remaining)
          and keys_before_root
          and tokens[root_index + 1:] == [str(project)]
          and LEGACY_OUTPUT not in tail
          and all(key in tail for key in remaining)
          and "3 more board key(s)" in tail
          and "11 in total" in tail
          and not list(cwd.iterdir()))
    return ok, (f"warnings={len(warnings)} commands={commands!r} "
                f"expected={expected!r} key_flags={key_flags} "
                f"keys_before_root={keys_before_root} "
                f"legacy={LEGACY_OUTPUT in tail} cwd_empty={not list(cwd.iterdir())}")


def _probe_execute_tail(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "exec it's project").resolve()
    cwd = _cwd(root, "exec cwd")
    report = _doctor(plugin, project, cwd)
    tail = _tail_warning(report)
    commands = _commands(tail)
    if len(commands) != 1:
        return False, f"commands={commands!r}"
    run_cwd = (pathlib.Path(root) / "other call cwd").resolve()
    run_cwd.mkdir()
    proc = _run_printed(commands[0], run_cwd)
    follow = _doctor(plugin, project, cwd, keys=())
    follow_warnings = _orphan_warnings(follow)
    first_cmd = _commands(follow_warnings[0]) if follow_warnings else []
    cleared_first = False
    if len(first_cmd) == 1:
        first_run = _run_printed(first_cmd[0], run_cwd)
        after = _doctor(plugin, project, cwd, keys=())
        cleared_first = (first_run.returncode == 0
                         and len(_orphan_warnings(after)) == 7)
    seen = " ".join(follow_warnings)
    ok = (proc.returncode == 0
          and '"ok": true' in proc.stdout
          and len(follow_warnings) == 8
          and "more board key(s)" not in seen
          and all(key not in seen for key in ORPHAN_KEYS[8:])
          and cleared_first
          and not list(run_cwd.iterdir())
          and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} follow_warnings={len(follow_warnings)} "
                f"remaining_tail={'more board key(s)' in seen} "
                f"cleared_first={cleared_first} "
                f"cwd_empty={not list(cwd.iterdir()) and not list(run_cwd.iterdir())}")


def _probe_live_source_and_plugin(root):
    cwd = _cwd(root, "live cwd")
    project = (pathlib.Path(root) / "live it's project").resolve()
    script = (
        "import json, os, sys\n"
        "project = sys.argv[1]\n"
        "sys.path.insert(0, sys.argv[2])\n"
        "os.environ['METODOLOJI_BLACKBOARD_BACKEND'] = 'json'\n"
        "os.environ['METODOLOJI_NO_BLACKBOARD'] = '1'\n"
        "from modules import blackboard as bb\n"
        "for key in sys.argv[3:]:\n"
        "    bb.write_key(project, key, 'APPROVED: evidence with no record')\n"
        "print(json.dumps(bb.doctor(project), ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(project),
         str(ROOT / "hooks" / "engine"), *ORPHAN_KEYS],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())
    if proc.returncode != 0:
        return False, f"doctor failed: {proc.stderr}"
    report = json.loads(proc.stdout)
    tail = _tail_warning(report)
    commands = _commands(tail)
    expected = _expected_tail(ROOT, project, ORPHAN_KEYS[8:])
    source = DIAG.read_text(encoding="utf-8")
    ok = (len(commands) == 1
          and commands[0] == expected
          and LEGACY_SOURCE not in source
          and "same remedy (`{_unset} --key …`)" not in source
          and "_rest_args += [\"--key\", _key]" in source
          and "record_orphans[8:]" in source
          and "--key …" not in proc.stdout
          and not list(cwd.iterdir()))
    return ok, (f"commands={commands!r} expected={expected!r} "
                f"legacy_source={LEGACY_SOURCE in source} "
                f"legacy_output={'--key …' in proc.stdout} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_healthy_and_source(root):
    plugin = _build_plugin(root)
    project = (pathlib.Path(root) / "healthy it's project").resolve()
    cwd = _cwd(root, "healthy cwd")
    report = _doctor(plugin, project, cwd, keys=("k",))
    warnings = report.get("warnings") or []
    commands = [c for w in warnings for c in _commands(w)]
    source = DIAG.read_text(encoding="utf-8")
    first_anchor = (
        "for _key in record_orphans[:8]:\n"
        "            _unset = _doctor_board_cmd(\"unset\", \"--key\", _key,"
    )
    ok = (report.get("verdict") == "HEALTHY"
          and not warnings
          and not commands
          and first_anchor in source
          and "_doctor_board_cmd(\n                \"unset\", *_rest_args, project_root=project_root)" in source
          and "--key …" not in source
          and not list(cwd.iterdir()))
    return ok, (f"verdict={report.get('verdict')} warnings={warnings!r} "
                f"commands={commands!r} first_anchor={first_anchor in source} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    plugin = _build_plugin(root)
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    cwd = _cwd(root, "determinism cwd")
    first = _doctor(plugin, project_a, cwd)
    second = _doctor(plugin, project_a, cwd, keys=())
    third = _doctor(plugin, project_b, cwd)
    first_tail = _tail_warning(first)
    second_tail = _tail_warning(second)
    third_tail = _tail_warning(third)
    cmd_a = _commands(first_tail)
    cmd_b = _commands(third_tail)
    tokens_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tokens_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    root_a = str(project_a)
    root_b = str(project_b)
    script_path = str(plugin / "hooks" / "scripts" / "blackboard.py")
    isolated = (root_a in tokens_a and root_b not in tokens_a
                and root_b in tokens_b and root_a not in tokens_b)
    quoted = script_path in tokens_a and script_path in tokens_b
    ok = (first_tail == second_tail
          and first_tail != third_tail
          and isolated and quoted
          and LEGACY_OUTPUT not in first_tail
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={first_tail == second_tail} "
                f"differs={first_tail != third_tail} isolated={isolated} "
                f"quoted={quoted} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_exact_tail,
    _probe_execute_tail,
    _probe_live_source_and_plugin,
    _probe_healthy_and_source,
    _probe_two_roots_deterministic,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    records = []
    for name, probe in zip(PROBE_NAMES, PROBES):
        root = pathlib.Path(tempfile.mkdtemp(prefix="e483-doctor-tail-"))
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
    print("doctor_orphan_tail_remedy_quoting_root_anchoring_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
