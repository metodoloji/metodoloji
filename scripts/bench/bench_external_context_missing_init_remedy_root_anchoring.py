#!/usr/bin/env python3
"""bench_external_context_missing_init_remedy_root_anchoring — do external-context's missing-skeleton remedies run from another cwd?

    python3 scripts/bench/bench_external_context_missing_init_remedy_root_anchoring.py --samples docs/experiments/E-462/raw/samples.jsonl
    python3 scripts/bench/bench_external_context_missing_init_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. check on an uninitialized project names an anchored skeleton install command with the resolved root and drops the bare /metodoloji:init wording
  2. running that printed install command from another cwd creates the registry template and README and makes check clean
  3. check with a missing registry README names an anchored rebuild-index command, and running it seeds the README and makes check clean
  4. check with an entry missing from the generated index names anchored rebuild-index commands, and running one repairs the index
  5. a template-missing prepare refusal names an anchored skeleton install command (also in --json), and running it from another cwd lets prepare succeed
  6. a relative project root with spaces resolves and round-trips through both the check and template-missing commands
  7. check --json carries the anchored init command, a clean check and a missing-entry refusal stay command-free, and invalid input stays command-free
  8. repeated refusals and checks are byte-identical, legacy /metodoloji:init wording is absent, and the caller cwd stays empty

`--broken` monkeypatches the module's `_skeleton_install_command` helper to
return the pre-fix bare `/metodoloji:init` pointer and `_self_command` to return
the bare `rebuild-index` subcommand, restoring the non-runnable remedies.

The metric is `external_context_missing_init_remedy_root_anchoring_accuracy`.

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
SKELETON = ROOT / "hooks" / "scripts" / "skeleton.py"
TEMPLATE = ROOT / "templates" / "external-context.md"
README_TEMPLATE = ROOT / "templates" / "external-context-README.md"
URL = "https://github.com/mastra-ai/mastra"

THRESHOLD = "external_context_missing_init_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "check on an uninitialized project names an anchored skeleton install command with the resolved root and drops the bare /metodoloji:init wording",
    "running that printed install command from another cwd creates the registry template and README and makes check clean",
    "check with a missing registry README names an anchored rebuild-index command, and running it seeds the README and makes check clean",
    "check with an entry missing from the generated index names anchored rebuild-index commands, and running one repairs the index",
    "a template-missing prepare refusal names an anchored skeleton install command (also in --json), and running it from another cwd lets prepare succeed",
    "a relative project root with spaces resolves and round-trips through both the check and template-missing commands",
    "check --json carries the anchored init command, a clean check and a missing-entry refusal stay command-free, and invalid input stays command-free",
    "repeated refusals and checks are byte-identical, legacy /metodoloji:init wording is absent, and the caller cwd stays empty",
)

LEGACY = "/metodoloji:init"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_control(module, broken: bool) -> None:
    if broken:
        module._skeleton_install_command = lambda root: LEGACY
        module._self_command = lambda root, *args: (args[0] if args else "external-context")


def _env() -> dict:
    env = {**os.environ, "METODOLOJI_BLACKBOARD_BACKEND": "json"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    return env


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
        r"`(python3 [^`\n]+\.py [^`\n]+?)`", text)]


def _install_anchored(command: str, root: pathlib.Path) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SKELETON)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and " --install " in command)


def _self_anchored(command: str, root: pathlib.Path, *needles: str) -> bool:
    return (command.startswith("python3 " + shlex.quote(str(SCRIPT)) + " ")
            and command.endswith(
                "--project-root " + shlex.quote(str(root.resolve())))
            and all(needle in command for needle in needles))


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _complete(root: pathlib.Path, module, slug: str = "mastra") -> pathlib.Path:
    entry = root / "docs" / "research" / "external" / slug / "context.md"
    if not entry.exists():
        module.prepare(root, URL, name="Mastra", slug=slug)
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


def _probe_registry_missing_remedy(root):
    module = _load(f"ec_init_missing_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [c for c in _commands(out + err) if _install_anchored(c, project)]
    legacy = LEGACY in (out + err)
    ok = (rc == 1 and "registry is missing" in out and len(commands) == 1
          and not legacy and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} err={err!r} commands={commands!r}"


def _probe_registry_missing_runs(root):
    module = _load(f"ec_init_missing_run_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    command = next((c for c in _commands(out + err)
                    if _install_anchored(c, project)), "")
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    registry = project / "docs" / "research" / "external"
    after = _call(module, ["check", "--project-root", str(project)], cwd)
    ok = (rc == 1 and command and result["rc"] == 0
          and (registry / "_template.md").is_file()
          and (registry / "README.md").is_file()
          and after[0] == 0 and not _commands(after[1] + after[2])
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} command={command!r} run={result!r} after={after!r}"


def _probe_missing_readme_runs(root):
    module = _load(f"ec_init_readme_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    registry = project / "docs" / "research" / "external"
    registry.mkdir(parents=True)
    (registry / "_template.md").write_text(
        TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [c for c in _commands(out + err)
                if _self_anchored(c, project, " rebuild-index ")]
    result = _run(commands[0], cwd) if len(commands) == 1 else {"rc": -1, "out": "", "err": ""}
    after = _call(module, ["check", "--project-root", str(project)], cwd)
    ok = (rc == 1 and "registry README is missing" in out and len(commands) == 1
          and result["rc"] == 0 and (registry / "README.md").is_file()
          and after[0] == 0 and not list(cwd.iterdir()))
    return ok, f"rc={rc} out={out!r} commands={commands!r} run={result!r} after={after!r}"


def _probe_index_drift_runs(root):
    module = _load(f"ec_init_drift_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    init_rc, init_out, init_err = _call(
        module, ["check", "--project-root", str(project)], cwd)
    init = next((c for c in _commands(init_out + init_err)
                 if _install_anchored(c, project)), "")
    if not init or _run(init, cwd)["rc"] != 0:
        return False, f"init command failed: {init!r} {init_out!r} {init_err!r}"
    _complete(project, module)
    finalize = _call(module, ["finalize", "--project-root", str(project),
                              "--slug", "mastra"], cwd)
    readme = project / "docs" / "research" / "external" / "README.md"
    text = readme.read_text(encoding="utf-8")
    corrupted = re.sub(r"- \[Mastra\].*\n", "", text)
    readme.write_text(corrupted, encoding="utf-8")
    rc, out, err = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [c for c in _commands(out + err)
                if _self_anchored(c, project, " rebuild-index ")]
    result = _run(commands[0], cwd) if commands else {"rc": -1, "out": "", "err": ""}
    after = _call(module, ["check", "--project-root", str(project)], cwd)
    ok = (init_rc == 1 and finalize[0] == 0 and rc == 1
          and "entries missing from the index" in out
          and len(commands) >= 1 and result["rc"] == 0
          and after[0] == 0 and not list(cwd.iterdir()))
    return ok, (f"finalize={finalize[0]} rc={rc} out={out!r} "
                f"commands={commands!r} run={result!r} after={after!r}")


def _probe_template_missing_remedy(root):
    module = _load(f"ec_init_template_{_BROKEN}")
    _install_control(module, _BROKEN)
    module.PLUGIN_TEMPLATE_REL = "templates/__missing_external_context_template__.md"
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", URL, "--name", "Mastra"], cwd)
    commands = [c for c in _commands(out + err) if _install_anchored(c, project)]
    machine = _call(module, ["prepare", "--project-root", str(project),
                             "--source", URL, "--name", "Mastra", "--json"], cwd)
    payload = json.loads(machine[1])
    json_commands = [c for c in _commands(payload.get("error", ""))
                     if _install_anchored(c, project)]
    result = _run(commands[0], cwd) if len(commands) == 1 else {"rc": -1, "out": "", "err": ""}
    retry = module.prepare(project, URL, name="Mastra")
    ok = (rc == 2 and "no external-context template found" in err and len(commands) == 1
          and LEGACY not in err and not LEGACY in (out + err)
          and machine[0] == 2 and json_commands == commands
          and result["rc"] == 0 and retry["ok"] is True
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} err={err!r} commands={commands!r} json={json_commands!r} "
                f"run={result!r} retry={retry!r}")


def _probe_relative_and_spaces(root):
    module = _load(f"ec_init_spaces_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "my workspace" / "project"
    project.mkdir(parents=True)
    cwd = pathlib.Path(root) / "other place"
    cwd.mkdir()
    rc, out, err = _call(module, ["check", "--project-root",
                                  "my workspace/project"], pathlib.Path(root))
    command = next((c for c in _commands(out + err) if _install_anchored(c, project)), "")
    result = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    after = _call(module, ["check", "--project-root", str(project)], cwd)
    module.PLUGIN_TEMPLATE_REL = "templates/__missing_external_context_template__.md"
    second = pathlib.Path(root) / "my workspace" / "template-only"
    second.mkdir(parents=True)
    rc2, out2, err2 = _call(module, ["prepare", "--project-root",
                                     "my workspace/template-only",
                                     "--source", URL, "--name", "Mastra"],
                            pathlib.Path(root))
    command2 = next((c for c in _commands(out2 + err2)
                     if _install_anchored(c, second)), "")
    result2 = _run(command2, cwd) if command2 else {"rc": -1, "out": "", "err": ""}
    retry2 = module.prepare(second, URL, name="Mastra")
    ok = (rc == 1 and command and result["rc"] == 0 and after[0] == 0
          and " --project-root my workspace/project " not in (out + err)
          and rc2 == 2 and command2 and result2["rc"] == 0 and retry2["ok"] is True
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} command={command!r} run={result!r} after={after!r} "
                f"rc2={rc2} command2={command2!r} run2={result2!r} retry2={retry2!r}")


def _probe_json_clean_and_invalid(root):
    module = _load(f"ec_init_json_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    machine = _call(module, ["check", "--project-root", str(project), "--json"], cwd)
    payload = json.loads(machine[1])
    commands = [c for finding in payload.get("index_findings", [])
                for c in _commands(finding) if _install_anchored(c, project)]
    init = next((c for finding in payload.get("index_findings", [])
                 for c in _commands(finding) if _install_anchored(c, project)), "")
    installed = _run(init, cwd) if init else {"rc": -1, "out": "", "err": ""}
    clean = _call(module, ["check", "--project-root", str(project)], cwd)
    machine_clean = _call(module, ["check", "--project-root", str(project), "--json"], cwd)
    clean_payload = json.loads(machine_clean[1])

    missing = _call(module, ["refresh", "--project-root", str(project),
                             "--slug", "ghost"], cwd)
    invalid = _call(module, ["prepare", "--project-root", str(project),
                             "--source", "", "--name", "X"], cwd)
    ok = (machine[0] == 1 and len(commands) == 1
          and installed["rc"] == 0
          and clean[0] == 0 and not _commands(clean[1] + clean[2])
          and clean_payload["ok"] is True
          and not _commands(json.dumps(clean_payload))
          and missing[0] == 2 and not _commands(missing[1] + missing[2])
          and invalid[0] == 2 and not _commands(invalid[1] + invalid[2])
          and not list(cwd.iterdir()))
    return ok, (f"machine={machine[0]} commands={commands!r} installed={installed!r} "
                f"clean={clean!r} missing={missing!r} invalid={invalid!r}")


def _probe_deterministic(root):
    module = _load(f"ec_init_deterministic_{_BROKEN}")
    _install_control(module, _BROKEN)
    project = pathlib.Path(root) / "project"
    project.mkdir()
    cwd = _cwd_of(root)
    first = _call(module, ["check", "--project-root", str(project)], cwd)
    second = _call(module, ["check", "--project-root", str(project)], cwd)
    commands = [c for c in _commands(first[1] + first[2])
                if _install_anchored(c, project)]
    module.PLUGIN_TEMPLATE_REL = "templates/__missing_external_context_template__.md"
    third = _call(module, ["prepare", "--project-root", str(project),
                           "--source", URL, "--name", "Mastra"], cwd)
    fourth = _call(module, ["prepare", "--project-root", str(project),
                            "--source", URL, "--name", "Mastra"], cwd)
    template_commands = [c for c in _commands(third[1] + third[2])
                         if _install_anchored(c, project)]
    ok = (first == second and third == fourth
          and first[0] == 1 and len(commands) == 1
          and third[0] == 2 and len(template_commands) == 1
          and LEGACY not in (first[1] + first[2] + third[1] + third[2])
          and not list(cwd.iterdir()))
    return ok, (f"first={first[0]} second={second[0]} equal={first == second} "
                f"third={third[0]} fourth={fourth[0]} template_equal={third == fourth} "
                f"commands={commands!r} template_commands={template_commands!r}")


PROBES = (
    _probe_registry_missing_remedy,
    _probe_registry_missing_runs,
    _probe_missing_readme_runs,
    _probe_index_drift_runs,
    _probe_template_missing_remedy,
    _probe_relative_and_spaces,
    _probe_json_clean_and_invalid,
    _probe_deterministic,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="external-context-init-"))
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
    print(f"external_context_missing_init_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
