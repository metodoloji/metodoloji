#!/usr/bin/env python3
"""bench_external_context_finding_remedy_root_anchoring — do external-context's validation remedies run from another cwd?

    python3 scripts/bench/bench_external_context_finding_remedy_root_anchoring.py --samples docs/experiments/E-459/raw/samples.jsonl
    python3 scripts/bench/bench_external_context_finding_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check on a schema-1 entry names an anchored migrate command with the resolved root and no legacy wording
  2. running that printed migrate command from another cwd upgrades the entry schema
  3. finalize on a reviewed pending-date entry names an anchored finalize --slug command and none of the legacy wording
  4. running that printed finalize command from another cwd registers the entry
  5. a stale entry warning names anchored refresh and finalize commands, and both run from another cwd
  6. validate_report on a pending-date entry reports the same anchored finalize command derived from the entry folder
  7. a relative project root and a path with spaces round-trip through the printed finding command
  8. check --json carries the anchored commands, clean and outside-entry output stays command-free, and repeats are deterministic

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare subcommand advice, restoring the non-runnable remedies.

The metric is `external_context_finding_remedy_root_anchoring_accuracy`.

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

THRESHOLD = "external_context_finding_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check on a schema-1 entry names an anchored migrate command with the resolved root and no legacy wording",
    "running that printed migrate command from another cwd upgrades the entry schema",
    "finalize on a reviewed pending-date entry names an anchored finalize --slug command and none of the legacy wording",
    "running that printed finalize command from another cwd registers the entry",
    "a stale entry warning names anchored refresh and finalize commands, and both run from another cwd",
    "validate_report on a pending-date entry reports the same anchored finalize command derived from the entry folder",
    "a relative project root and a path with spaces round-trip through the printed finding command",
    "check --json carries the anchored commands, clean and outside-entry output stays command-free, and repeats are deterministic",
)

LEGACY = (
    "run `migrate` for",
    "run finalize",
    "refresh and finalize it",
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


def _legacy(project: pathlib.Path, slug: str = "alpha") -> pathlib.Path:
    entry = project / "docs" / "research" / "external" / slug / "context.md"
    entry.parent.mkdir(parents=True)
    entry.write_text(
        f"# {slug.title()} Context\n\n"
        "- **Schema:** 1\n"
        "- **Status:** reviewed\n"
        "- **Analyzed on:** 2026-09-01\n"
        "- **Analyzed version/ref:** 1.0\n"
        "- **Revalidate when:** 2026-12-01\n"
        "- **Project relevance:** agents\n\n"
        "## Summary\n\nObserved evidence recorded for the legacy entry.\n",
        encoding="utf-8")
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


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_schema_finding(root):
    module = _load(f"ec_finding_schema_{_BROKEN}")
    project = _project(root)
    _legacy(project)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [command for command in _commands(out)
                if _anchored(command, project, " migrate ")]
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    ok = (rc == 1 and len(commands) == 1 and "Schema must be 2" in out
          and not legacy and not list(cwd.iterdir()))
    return ok, f"rc={rc} commands={commands!r} legacy={legacy!r} out={out!r}"


def _probe_schema_migrate_runs(root):
    module = _load(f"ec_finding_migrate_{_BROKEN}")
    project = _project(root)
    entry = _legacy(project)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    before = entry.read_bytes()
    rc, out, _ = _call(module, ["check", "--project-root", str(project)], cwd)
    command = next((c for c in _commands(out)
                    if _anchored(c, project, " migrate ")), "")
    after = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    text = entry.read_text(encoding="utf-8")
    ok = (rc == 1 and entry.read_bytes() != before
          and after["rc"] == 0 and "Migrate changed 1 entr" in after["out"]
          and "- **Schema:** 2" in text and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={after!r} schema2={'- **Schema:** 2' in text}"


def _probe_pending_finalize_finding(root):
    module = _load(f"ec_finding_pending_{_BROKEN}")
    project = _project(root)
    _complete(project, module)
    entry = project / "docs" / "research" / "external" / "mastra" / "context.md"
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Last reviewed on", "pending")
    entry.write_text(text, encoding="utf-8")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [command for command in _commands(out)
                if _anchored(command, project, " finalize ", "--slug mastra")]
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    ok = (rc == 1 and len(commands) == 1
          and "Last reviewed on: pending" in out
          and not legacy and not list(cwd.iterdir()))
    return ok, f"rc={rc} commands={commands!r} legacy={legacy!r} out={out!r}"


def _probe_pending_finalize_runs(root):
    module = _load(f"ec_finding_pending_run_{_BROKEN}")
    project = _project(root)
    _complete(project, module)
    entry = project / "docs" / "research" / "external" / "mastra" / "context.md"
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Last reviewed on", "pending")
    entry.write_text(text, encoding="utf-8")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, _ = _call(module, ["check", "--project-root", str(project)], cwd)
    command = next((c for c in _commands(out)
                    if _anchored(c, project, " finalize ", "--slug mastra")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    after = _call(module, ["check", "--project-root", str(project)], cwd)
    ok = (rc == 1 and proc["rc"] == 0 and "Registered" in proc["out"]
          and "pending" not in after[1]
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r} after={after[1]!r}"


def _probe_stale_warning_runs(root):
    module = _load(f"ec_finding_stale_{_BROKEN}")
    project = _project(root)
    entry = _complete(project, module)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    _call(module, ["finalize", "--project-root", str(project),
                   "--slug", "mastra"], cwd)
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Status", "stale")
    entry.write_text(text, encoding="utf-8")
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    refresh = next((c for c in _commands(out)
                    if _anchored(c, project, " refresh ", "--slug mastra")), "")
    finalize = next((c for c in _commands(out)
                     if _anchored(c, project, " finalize ", "--slug mastra")), "")
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    first = _run(refresh, cwd) if refresh else {"rc": -1, "out": "", "err": ""}
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Status", "reviewed")
    entry.write_text(text, encoding="utf-8")
    second = _run(finalize, cwd) if finalize else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 0 and "explicitly marked stale" in out
          and refresh and finalize and not legacy
          and first["rc"] == 0 and "Started revalidation" in first["out"]
          and second["rc"] == 0 and "Registered" in second["out"]
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} refresh={refresh!r} finalize={finalize!r} "
                f"first={first!r} second={second!r} legacy={legacy!r}")


def _probe_validate_report_slug(root):
    module = _load(f"ec_finding_validate_{_BROKEN}")
    project = _project(root)
    _complete(project, module)
    entry = project / "docs" / "research" / "external" / "mastra" / "context.md"
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Last reviewed on", "pending")
    entry.write_text(text, encoding="utf-8")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    report = module.validate_report(project, entry)
    messages = [item["message"] for item in report
                if item["severity"] == "error"]
    commands = [c for message in messages for c in _commands(message)
                if _anchored(c, project, " finalize ", "--slug mastra")]
    legacy = [phrase for message in messages for phrase in LEGACY
              if phrase in message]
    mixed = module._entry_report_text(project, text)
    mixed_commands = [c for item in mixed for c in _commands(item["message"])
                      if _anchored(c, project, " finalize ")]
    ok = (len(commands) == 1 and not legacy and mixed_commands
          and " " not in shlex.split(mixed_commands[0])[-1]
          and not list(cwd.iterdir()))
    return ok, f"commands={commands!r} legacy={legacy!r} mixed={mixed_commands!r}"


def _probe_relative_and_spaces(root):
    module = _load(f"ec_finding_spaces_{_BROKEN}")
    project = _project(pathlib.Path(root) / "my workspace")
    entry = _legacy(project)
    cwd = pathlib.Path(root) / "other place"
    cwd.mkdir()
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["check", "--project-root",
                                  "my workspace/project"], pathlib.Path(root))
    command = next((c for c in _commands(out)
                    if _anchored(c, project, " migrate ")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 1 and command and proc["rc"] == 0
          and "- **Schema:** 2" in entry.read_text(encoding="utf-8")
          and " --project-root my workspace/project " not in out
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={proc!r}"


def _probe_json_clean_and_deterministic(root):
    module = _load(f"ec_finding_json_{_BROKEN}")
    project = _project(root)
    entry = _complete(project, module)
    text = module._set_field(entry.read_text(encoding="utf-8"),
                             "Last reviewed on", "pending")
    entry.write_text(text, encoding="utf-8")
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    first = _call(module, ["check", "--project-root", str(project), "--json"], cwd)
    second = _call(module, ["check", "--project-root", str(project), "--json"], cwd)
    payload = json.loads(first[1])
    findings = [message for item in payload["findings"]
                for message in item["findings"]]
    commands = [c for message in findings for c in _commands(message)
                if _anchored(c, project, " finalize ", "--slug mastra")]

    clean = _project(pathlib.Path(root) / "clean")
    _complete(clean, module)
    _call(module, ["finalize", "--project-root", str(clean),
                   "--slug", "mastra"], cwd)
    clean_rc, clean_out, clean_err = _call(
        module, ["check", "--project-root", str(clean)], cwd)

    outside = pathlib.Path(root) / "outside.md"
    outside.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    outside_report = module.validate_report(project, outside)
    outside_commands = [c for item in outside_report
                        for c in _commands(item["message"])]
    ok = (first == second and first[0] == 1 and len(commands) == 1
          and clean_rc == 0 and not _commands(clean_out + clean_err)
          and outside_commands == [] and not list(cwd.iterdir()))
    return ok, (f"deterministic={first == second} commands={commands!r} "
                f"clean={clean_rc} outside={outside_report!r}")


PROBES = (
    _probe_schema_finding,
    _probe_schema_migrate_runs,
    _probe_pending_finalize_finding,
    _probe_pending_finalize_runs,
    _probe_stale_warning_runs,
    _probe_validate_report_slug,
    _probe_relative_and_spaces,
    _probe_json_clean_and_deterministic,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="external-context-finding-"))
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
    print(f"external_context_finding_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
