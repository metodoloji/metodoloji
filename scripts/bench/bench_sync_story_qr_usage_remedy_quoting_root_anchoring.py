#!/usr/bin/env python3
"""bench_sync_story_qr_usage_remedy_quoting_root_anchoring — does sync-story-qr quote anchored usage remedies?

    python3 scripts/bench/bench_sync_story_qr_usage_remedy_quoting_root_anchoring.py --samples docs/experiments/E-511/raw/samples.jsonl
    python3 scripts/bench/bench_sync_story_qr_usage_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. an unrecognized flag with no root prints the exact quoted anchored sync-story-qr.py command with a project-root placeholder, keeps the unrecognized-arguments diagnosis, drops the legacy usage block, exits 2, and leaves the caller cwd empty
  2. a dangling --project-root and an empty equals-syntax root print exact anchored commands with a quoted placeholder, keep the expected-one-argument or empty-root diagnosis, drop legacy usage, exit 2 and leave caller cwds empty
  3. an extra flag with a spaced/apostrophe root supplied directly or via equals keeps the supplied boolean flags once, drops the extra flag, resolves the root, drops legacy usage, exits 2, and leaves caller cwds empty
  4. filling the project-root placeholder and executing the printed command from another spaced cwd on a clean tree lists stories, writes nothing, and leaves caller cwds empty
  5. a copied plugin at a spaced/apostrophe path quotes its own script path in the unrecognized-flag refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign clean output stays command-free
  6. repeated unrecognized-flag refusals against two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate the roots, and leave caller cwds empty
  7. an apostrophe-and-space root passed via equals round-trips quoted through the printed command and executes from another apostrophe cwd without writing anything

`--broken` rewrites the copied plugin's top-level parser back to plain
argparse.ArgumentParser, restoring the legacy bare usage block.

The metric is `sync_story_qr_usage_remedy_quoting_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "sync-story-qr.py"
ENGINE_MODULES = ROOT / "hooks" / "engine" / "modules"

THRESHOLD = "sync_story_qr_usage_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "an unrecognized flag with no root prints the exact quoted anchored sync-story-qr.py command with a project-root placeholder, keeps the unrecognized-arguments diagnosis, drops the legacy usage block, exits 2, and leaves the caller cwd empty",
    "a dangling --project-root and an empty equals-syntax root print exact anchored commands with a quoted placeholder, keep the expected-one-argument or empty-root diagnosis, drop legacy usage, exit 2 and leave caller cwds empty",
    "an extra flag with a spaced/apostrophe root supplied directly or via equals keeps the supplied boolean flags once, drops the extra flag, resolves the root, drops legacy usage, exits 2, and leaves caller cwds empty",
    "filling the project-root placeholder and executing the printed command from another spaced cwd on a clean tree lists stories, writes nothing, and leaves caller cwds empty",
    "a copied plugin at a spaced/apostrophe path quotes its own script path in the unrecognized-flag refusal and executes its filled command; the live source keeps the anchored parser and remedy helper while dropping the legacy parser literal, and benign clean output stays command-free",
    "repeated unrecognized-flag refusals against two spaced/apostrophe roots are byte-identical per root, anchor each command at its own root, isolate the roots, and leave caller cwds empty",
    "an apostrophe-and-space root passed via equals round-trips quoted through the printed command and executes from another apostrophe cwd without writing anything",
)

LEGACY_USAGE = ("usage: sync-story-qr.py",)
PLACEHOLDER_ROOT = "'<project-root>'"
LEGACY_PARSER = "    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])"
PRODUCT_PARSER = "    ap = _AnchoredParser(description=__doc__.splitlines()[0])"

_BROKEN = False


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _project(root, name: str) -> pathlib.Path:
    project = (pathlib.Path(root) / name).resolve()
    (project / "docs" / "development" / "stories").mkdir(parents=True)
    (project / "docs" / "quality").mkdir(parents=True)
    return project


def _broken_script(root) -> pathlib.Path:
    plugin = (pathlib.Path(root) / "it's a sync plugin").resolve()
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    text = SCRIPT.read_text(encoding="utf-8")
    if PRODUCT_PARSER not in text:
        raise AssertionError("sync-story-qr parser changed; update the bench control")
    text = text.replace(PRODUCT_PARSER, LEGACY_PARSER, 1)
    (scripts / "sync-story-qr.py").write_text(text, encoding="utf-8")
    shutil.copytree(ROOT / "hooks" / "engine", plugin / "hooks" / "engine",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return scripts / "sync-story-qr.py"


def _script(root=None) -> pathlib.Path:
    return _broken_script(root) if _BROKEN else SCRIPT


def _cli(script: pathlib.Path, args: list[str], cwd: pathlib.Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _expected(script: pathlib.Path, flags: list[str], root_text: str) -> str:
    return " ".join(
        ["python3", shlex.quote(str(script.resolve()))]
        + [shlex.quote(flag) for flag in flags]
        + ["--project-root", shlex.quote(root_text)])


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*sync-story-qr\.py[^`\n]*)`", text)]


def _legacy(text: str) -> list[str]:
    return [phrase for phrase in LEGACY_USAGE if phrase in text]


def _run_printed(command: str, replacements: dict[str, str],
                 cwd: pathlib.Path):
    tokens = shlex.split(command)
    tokens = [replacements.get(token, token) for token in tokens]
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _probe_unknown_no_root(root):
    script = _script(root)
    cwd = _cwd(root, "unknown no root it's cwd")
    proc = _cli(script, ["--bogus"], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(script, [], "<project-root>")
    ok = (proc.returncode == 2 and cmds == [expected]
          and "unrecognized arguments: --bogus" in out
          and not _legacy(out) and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} exact={cmds == [expected]} "
                f"legacy={_legacy(out)!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_dangling_root(root):
    script = _script(root)
    cwd = _cwd(root, "dangling root it's cwd")
    proc_a = _cli(script, ["--project-root"], cwd)
    out_a = proc_a.stderr + proc_a.stdout
    cmds_a = _commands(out_a)
    expected = _expected(script, [], "<project-root>")
    ok_a = (proc_a.returncode == 2 and cmds_a == [expected]
            and "expected one argument" in out_a and not _legacy(out_a))
    proc_b = _cli(script, ["--project-root="], cwd)
    out_b = proc_b.stderr + proc_b.stdout
    cmds_b = _commands(out_b)
    ok_b = (proc_b.returncode == 2 and cmds_b == [expected]
            and "--project-root must not be empty" in out_b
            and not _legacy(out_b))
    ok = ok_a and ok_b and not list(cwd.iterdir())
    return ok, (f"dangling={ok_a} empty_equals={ok_b} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_unknown_with_root(root):
    script = _script(root)
    cwd = _cwd(root, "unknown root it's cwd")
    project = _project(root, "unknown root it's project")
    cases = (
        (["--check", "--dry-run", "--bogus", "--project-root", str(project)],
         ["--check", "--dry-run"], str(project)),
        (["--check", "--check", f"--project-root={project}", "--bogus"],
         ["--check"], str(project)),
    )
    details = []
    all_ok = True
    for args, flags, root_text in cases:
        proc = _cli(script, args, cwd)
        out = proc.stderr + proc.stdout
        cmds = _commands(out)
        expected = _expected(script, flags, root_text)
        ok = (proc.returncode == 2 and cmds == [expected]
              and "unrecognized arguments: --bogus" in out
              and "--bogus" not in cmds[0] if cmds else False)
        ok = ok and not _legacy(out) and not list(cwd.iterdir())
        all_ok = all_ok and ok
        details.append(f"rc={proc.returncode} exact={cmds == [expected]}")
    return all_ok, " ".join(details) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_execute_placeholder(root):
    script = _script(root)
    cwd = _cwd(root, "execute placeholder it's cwd")
    project = _project(root, "execute placeholder it's project")
    proc = _cli(script, ["--bogus"], cwd)
    cmds = _commands(proc.stderr + proc.stdout)
    expected = _expected(script, [], "<project-root>")
    ok = proc.returncode == 2 and cmds == [expected]
    detail = [f"exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "execute placeholder run it's cwd")
        run = _run_printed(cmds[0], {"<project-root>": str(project)}, run_cwd)
        ok = (run.returncode == 0
              and "stories scanned: 0, needing sync: 0" in run.stdout
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"run={run.returncode}")
    return ok, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


def _probe_copied_plugin_and_source(root):
    script = _script(root)
    cwd = _cwd(root, "copied usage it's cwd")
    project = _project(root, "copied usage it's project")
    proc = _cli(script, ["--bogus"], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    quoted = (len(cmds) == 1
              and shlex.quote(str(script.resolve())) in cmds[0])
    executed = False
    run_cwd = _cwd(root, "copied usage run it's cwd")
    if len(cmds) == 1:
        run = _run_printed(cmds[0], {"<project-root>": str(project)}, run_cwd)
        executed = (run.returncode == 0
                    and "stories scanned: 0" in run.stdout
                    and not list(run_cwd.iterdir()))
    live = SCRIPT.read_text(encoding="utf-8")
    helper = ("class _AnchoredParser(argparse.ArgumentParser):" in live
              and "def _usage_remedy(raw_argv: list[str]) -> str:" in live
              and PRODUCT_PARSER in live)
    legacy_absent = LEGACY_PARSER not in live
    benign = _cli(script, ["--check", "--project-root", str(project)], cwd)
    clean = (benign.returncode == 0
             and "stories scanned: 0" in benign.stdout
             and "`" not in benign.stdout + benign.stderr
             and not list(cwd.iterdir()))
    ok = (proc.returncode == 2 and quoted and executed and helper
          and legacy_absent and clean and not list(cwd.iterdir()))
    return ok, (f"rc={proc.returncode} quoted={quoted} executed={executed} "
                f"helper={helper} legacy_absent={legacy_absent} "
                f"clean={clean} cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots_deterministic(root):
    script = _script(root)
    cwd = _cwd(root, "determinism usage it's cwd")
    project_a = _project(root, "first usage it's project")
    project_b = _project(root, "second usage it's project")
    args_a = ["--bogus", "--project-root", str(project_a)]
    args_b = ["--bogus", "--project-root", str(project_b)]
    a1 = _cli(script, args_a, cwd)
    a2 = _cli(script, args_a, cwd)
    b1 = _cli(script, args_b, cwd)
    out_a1 = a1.stderr + a1.stdout
    out_a2 = a2.stderr + a2.stdout
    out_b1 = b1.stderr + b1.stdout
    cmd_a = _commands(out_a1)
    cmd_b = _commands(out_b1)
    exp_a = _expected(script, [], str(project_a))
    exp_b = _expected(script, [], str(project_b))
    tok_a = shlex.split(cmd_a[0]) if len(cmd_a) == 1 else []
    tok_b = shlex.split(cmd_b[0]) if len(cmd_b) == 1 else []
    isolated = (str(project_a) in tok_a and str(project_b) not in tok_a
                and str(project_b) in tok_b and str(project_a) not in tok_b)
    ok = (a1.returncode == a2.returncode == b1.returncode == 2
          and out_a1 == out_a2 and out_a1 != out_b1
          and cmd_a == [exp_a] and cmd_b == [exp_b]
          and isolated and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={out_a1 == out_a2} differs={out_a1 != out_b1} "
                f"exact_a={cmd_a == [exp_a]} exact_b={cmd_b == [exp_b]} "
                f"isolated={isolated} cwd_empty={not list(cwd.iterdir())}")


def _probe_apostrophe_equals_execution(root):
    script = _script(root)
    cwd = _cwd(root, "apostrophe equals it's cwd")
    project = _project(root, "it's apostrophe project")
    proc = _cli(script, [f"--project-root={project}", "--bogus"], cwd)
    out = proc.stderr + proc.stdout
    cmds = _commands(out)
    expected = _expected(script, [], str(project))
    ok = (proc.returncode == 2 and cmds == [expected] and not _legacy(out))
    detail = [f"exact={cmds == [expected]}"]
    if ok:
        run_cwd = _cwd(root, "it's apostrophe run cwd")
        run = _run_printed(cmds[0], {}, run_cwd)
        ok = (run.returncode == 0
              and "stories scanned: 0" in run.stdout
              and not list(run_cwd.iterdir()) and not list(cwd.iterdir()))
        detail.append(f"run={run.returncode}")
    return ok, " ".join(detail) + f" cwd_empty={not list(cwd.iterdir())}"


PROBES = (
    _probe_unknown_no_root,
    _probe_dangling_root,
    _probe_unknown_with_root,
    _probe_execute_placeholder,
    _probe_copied_plugin_and_source,
    _probe_two_roots_deterministic,
    _probe_apostrophe_equals_execution,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e511-sync-story-usage-"))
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
    print("sync_story_qr_usage_remedy_quoting_root_anchoring_accuracy="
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
