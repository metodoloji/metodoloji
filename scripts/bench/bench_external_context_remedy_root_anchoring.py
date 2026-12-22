#!/usr/bin/env python3
"""bench_external_context_remedy_root_anchoring — do external-context's remedies run from another cwd?

    python3 scripts/bench/bench_external_context_remedy_root_anchoring.py --samples docs/experiments/E-458/raw/samples.jsonl
    python3 scripts/bench/bench_external_context_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. prepare's Next footer names an anchored finalize command carrying the resolved root and slug
  2. running prepare's printed finalize command from another cwd registers the completed entry
  3. a failed finalize prints an anchored finalize command and running it after the fix registers the entry
  4. refresh's Next footer names an anchored finalize command that completes revalidation from another cwd
  5. check's index-drift finding names an anchored rebuild-index command that repairs the index from another cwd
  6. discard's reviewed refusal names an anchored discard --force command that archives the entry from another cwd
  7. a relative project root and a path with spaces round-trip through the printed command
  8. legacy bare wording is gone, invalid input stays command-free, --json carries the anchored command, and repeats are deterministic

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare subcommand advice, restoring the non-runnable remedy.

The metric is `external_context_remedy_root_anchoring_accuracy`.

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
SCRIPT = ROOT / "scripts" / "external-context.py"
TEMPLATE = ROOT / "templates" / "external-context.md"
README_TEMPLATE = ROOT / "templates" / "external-context-README.md"
URL = "https://github.com/mastra-ai/mastra"

THRESHOLD = "external_context_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "prepare's Next footer names an anchored finalize command carrying the resolved root and slug",
    "running prepare's printed finalize command from another cwd registers the completed entry",
    "a failed finalize prints an anchored finalize command and running it after the fix registers the entry",
    "refresh's Next footer names an anchored finalize command that completes revalidation from another cwd",
    "check's index-drift finding names an anchored rebuild-index command that repairs the index from another cwd",
    "discard's reviewed refusal names an anchored discard --force command that archives the entry from another cwd",
    "a relative project root and a path with spaces round-trip through the printed command",
    "legacy bare wording is gone, invalid input stays command-free, --json carries the anchored command, and repeats are deterministic",
)

LEGACY = (
    "then run finalize",
    "re-run finalize",
    "`rebuild-index`",
    "pass --force to archive it",
)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        def fake(project_root, *args):
            return args[0] if args else "external-context"
        module._self_command = fake


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


def _project(root) -> pathlib.Path:
    project = pathlib.Path(root) / "project"
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True)
    (registry / "_template.md").write_text(
        TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    (registry / "README.md").write_text(
        README_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    return project


def _complete(root: pathlib.Path, module, name: str = "Mastra") -> pathlib.Path:
    entry = root / "docs" / "research" / "external" / module.slugify(name) / "context.md"
    if not entry.exists():
        prepared = module.prepare(root, URL, name=name)
        entry = root / prepared["entry"]
    text = entry.read_text(encoding="utf-8")
    values = {
        "Status": "reviewed",
        "Analyzed version/ref": "v0.31.0",
        "Revalidate when": "a new minor release is published",
        "Revalidate after": "2099-01-01",
        "Last reviewed on": "2026-10-30",
        "Reviewer": "bench-reviewer",
        "Project relevance": "AI agent runtime for the research workflow",
        "Aliases": "mastra-ai",
    }
    for label, value in values.items():
        text = module._set_field(text, label, value)
    for label in module.INTEGRATION_BULLETS:
        text = module._set_field(text, label, "observed in the upstream documentation")
    text = module._set_field(text, "Known gaps", "none observed")
    text = text.replace("| <ref>; ", "| v0.31.0; ").replace(
        "| <what was inspected> |", "| README, docs and examples |")
    text = text.replace(
        "| YYYY-MM-DD | <ref> | initial analysis | <reviewer> |",
        "| 2026-10-30 | v0.31.0 | initial analysis | bench-reviewer |")
    filler = ("Observed evidence recorded during the analysis pass; "
              "see docs/research/external for the registry.")
    text = re.sub(r"<[^<>\n]+>", filler, text)
    entry.write_text(text, encoding="utf-8")
    return entry


def _cwd_of(root) -> pathlib.Path:
    path = pathlib.Path(root) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def _call(module, argv: list[str], cwd) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    old_cwd = os.getcwd()
    sys.argv = ["external-context.py", *argv]
    os.chdir(str(cwd))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = module.main(argv)
            except SystemExit as exc:
                rc = 0 if exc.code is None else int(exc.code)
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def _commands(text: str) -> list[str]:
    return [m.rstrip("`.,;") for m in re.findall(
        r"`(python3 [^`\n]*external-context\.py [^`\n]+?)`", text)]


def _anchored(command: str, root: pathlib.Path, *needles: str) -> bool:
    return (bool(command)
            and command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and all(needle in command for needle in needles))


def _first(text: str) -> str:
    commands = _commands(text)
    return commands[0] if len(commands) == 1 else ""


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_prepare_footer(root):
    module = _load(f"external_prepare_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", URL, "--name", "Mastra"], cwd)
    command = _first(out)
    ok = (rc == 0 and "Next:" in out
          and _anchored(command, project, " finalize ", "--slug mastra")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} command={command!r}"


def _probe_prepare_finalize_runs(root):
    module = _load(f"external_prepare_run_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["prepare", "--project-root", str(project),
                                "--source", URL, "--name", "Mastra"], cwd)
    command = _first(out)
    _complete(project, module)
    proc = _run(command, cwd) if _anchored(
        command, project, " finalize ", "--slug mastra") else {
        "rc": -1, "out": "", "err": ""}
    readme = (project / "docs" / "research" / "external" / "README.md").read_text(
        encoding="utf-8")
    ok = (rc == 0 and proc["rc"] == 0 and "Registered" in proc["out"]
          and "(mastra/context.md)" in readme
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r}"


def _probe_finalize_failure_runs(root):
    module = _load(f"external_finalize_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _call(module, ["prepare", "--project-root", str(project),
                   "--source", URL, "--name", "Mastra"], cwd)
    rc, out, err = _call(module, ["finalize", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    command = _first(out)
    _complete(project, module)
    proc = _run(command, cwd) if _anchored(
        command, project, " finalize ", "--slug mastra") else {
        "rc": -1, "out": "", "err": ""}
    ok = (rc == 1 and "Not registered" in out and "Next:" in out
          and proc["rc"] == 0 and "Registered" in proc["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} out={out!r}"


def _probe_refresh_footer_runs(root):
    module = _load(f"external_refresh_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    entry = _complete(project, module)
    _call(module, ["finalize", "--project-root", str(project),
                   "--slug", "mastra"], cwd)
    rc, out, err = _call(module, ["refresh", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    command = _first(out)
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Status", "reviewed")
    entry.write_text(text, encoding="utf-8")
    proc = _run(command, cwd) if _anchored(
        command, project, " finalize ", "--slug mastra") else {
        "rc": -1, "out": "", "err": ""}
    ok = (rc == 0 and "Next:" in out and "revalidating" in out
          and proc["rc"] == 0 and "Registered" in proc["out"]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r}"


def _probe_check_drift_runs(root):
    module = _load(f"external_check_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _complete(project, module)
    _call(module, ["finalize", "--project-root", str(project),
                   "--slug", "mastra"], cwd)
    readme = project / "docs" / "research" / "external" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace(
        "[Mastra](mastra/context.md)", "[Broken](mastra/context.md)"),
        encoding="utf-8")
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    command = _first(out)
    proc = _run(command, cwd) if _anchored(
        command, project, " rebuild-index ") else {"rc": -1, "out": "", "err": ""}
    after = _run(" ".join(["python3", str(SCRIPT), "check", "--project-root",
                           str(project)]), cwd)
    ok = (rc == 1 and "generated index block does not match" in out
          and proc["rc"] == 0 and after["rc"] == 0
          and not _commands(after["out"] + after["err"])
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} after={after!r}"


def _probe_discard_refusal_runs(root):
    module = _load(f"external_discard_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _complete(project, module)
    _call(module, ["finalize", "--project-root", str(project),
                   "--slug", "mastra"], cwd)
    rc, out, err = _call(module, ["discard", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    command = _first(err)
    proc = _run(command, cwd) if _anchored(
        command, project, " discard ", "--slug mastra", "--force") else {
        "rc": -1, "out": "", "err": ""}
    readme = project / "docs" / "research" / "external" / "README.md"
    ok = (rc == 2 and "ERROR:" in err and proc["rc"] == 0
          and "Archived" in proc["out"]
          and "(mastra/context.md)" not in readme.read_text(encoding="utf-8")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_relative_and_spaces(root):
    module = _load(f"external_spaces_{_BROKEN}")
    holder = pathlib.Path(root) / "my workspace"
    project = _project(holder)
    cwd = pathlib.Path(root) / "other place"
    cwd.mkdir()
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["prepare", "--project-root", "my workspace/project",
                                  "--source", URL, "--name", "Mastra"], root)
    command = _first(out)
    _complete(project, module)
    proc = _run(command, cwd) if _anchored(
        command, project, " finalize ", "--slug mastra") else {
        "rc": -1, "out": "", "err": ""}
    ok = (rc == 0 and _anchored(command, project, " finalize ", "--slug mastra")
          and proc["rc"] == 0 and "Registered" in proc["out"]
          and " --project-root my workspace/project" not in command
          and " --project-root 'my workspace/project'" not in command
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r}"


def _probe_legacy_json_errors(root):
    module = _load(f"external_legacy_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc_bad, out_bad, err_bad = _call(
        module, ["prepare", "--project-root", str(project), "--source",
                 str(project / "missing.md")], cwd)
    rc_ok, out_ok, err_ok = _call(
        module, ["prepare", "--project-root", str(project), "--source", URL,
                 "--name", "Mastra", "--json"], cwd)
    payload = json.loads(out_ok)
    command = _first(payload.get("next", ""))
    legacy = []
    for text in (out_ok, err_ok, out_bad, err_bad):
        legacy.extend(phrase for phrase in LEGACY if phrase in text)
    entry = _complete(project, module)
    _call(module, ["finalize", "--project-root", str(project),
                   "--slug", "mastra"], cwd)
    readme = project / "docs" / "research" / "external" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace(
        "[Mastra](mastra/context.md)", "[Broken](mastra/context.md)"),
        encoding="utf-8")
    first = _call(module, ["check", "--project-root", str(project)], cwd)
    second = _call(module, ["check", "--project-root", str(project)], cwd)
    after_json = _call(module, ["check", "--project-root", str(project),
                                "--json"], cwd)
    after_payload = json.loads(after_json[1])
    ok = (rc_bad == 2 and "ERROR:" in err_bad and not _commands(out_bad + err_bad)
          and rc_ok == 0
          and _anchored(command, project, " finalize ", "--slug mastra")
          and not legacy
          and first == second and first[0] == 1
          and after_payload["ok"] is False
          and any(_anchored(_first(finding), project, " rebuild-index")
                  for finding in after_payload["index_findings"])
          and entry.is_file() and not list(cwd.iterdir()))
    return ok, (f"bad=({rc_bad},{err_bad!r}) json_cmd={command!r} "
                f"legacy={legacy!r} deterministic={first == second}")


PROBES = (
    _probe_prepare_footer,
    _probe_prepare_finalize_runs,
    _probe_finalize_failure_runs,
    _probe_refresh_footer_runs,
    _probe_check_drift_runs,
    _probe_discard_refusal_runs,
    _probe_relative_and_spaces,
    _probe_legacy_json_errors,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="external-context-remedy-"))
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
    print(f"external_context_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
