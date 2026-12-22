#!/usr/bin/env python3
"""bench_external_context_refusal_remedy_root_anchoring — do external-context's collision and refresh refusals run from another cwd?

    python3 scripts/bench/bench_external_context_refusal_remedy_root_anchoring.py --samples docs/experiments/E-460/raw/samples.jsonl
    python3 scripts/bench/bench_external_context_refusal_remedy_root_anchoring.py --broken   # rule-7 control

Probes:
  1. a duplicate-slug refusal names an anchored prepare with a computed free slug, and running it from another cwd creates the second entry
  2. a duplicate-name refusal names an anchored refresh on the owning entry, and running it starts revalidation from another cwd
  3. a duplicate-source refusal (including a spelling variant) names an anchored refresh on the owner, and running it starts revalidation
  4. a slug colliding with an alias names an anchored prepare whose free slug skips taken candidates and creates the entry when run
  5. an underivable name refusal names an anchored prepare with a --name placeholder, and the filled command creates the entry; --json carries it
  6. a refresh refusal on a draft names an anchored finalize that registers the completed entry from another cwd
  7. a superseded refusal names anchored refresh on a live replacement or anchored check for a dangling pointer, and both run
  8. a revalidating refusal names anchored finalize and discard --force and discard runs; legacy wording is gone, missing entries stay command-free, spaces round-trip, repeats match, and the caller cwd stays empty

`--broken` monkeypatches the module's `_self_command` helper to return the
pre-fix bare subcommand advice, restoring the non-runnable remedies.

The metric is `external_context_refusal_remedy_root_anchoring_accuracy`.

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

THRESHOLD = "external_context_refusal_remedy_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "a duplicate-slug refusal names an anchored prepare with a computed free slug, and running it from another cwd creates the second entry",
    "a duplicate-name refusal names an anchored refresh on the owning entry, and running it starts revalidation from another cwd",
    "a duplicate-source refusal (including a spelling variant) names an anchored refresh on the owner, and running it starts revalidation",
    "a slug colliding with an alias names an anchored prepare whose free slug skips taken candidates and creates the entry when run",
    "an underivable name refusal names an anchored prepare with a --name placeholder, and the filled command creates the entry; --json carries it",
    "a refresh refusal on a draft names an anchored finalize that registers the completed entry from another cwd",
    "a superseded refusal names anchored refresh on a live replacement or anchored check for a dangling pointer, and both run",
    "a revalidating refusal names anchored finalize and discard --force and discard runs; legacy wording is gone, missing entries stay command-free, spaces round-trip, repeats match, and the caller cwd stays empty",
)

LEGACY = (
    "choose --slug",
    "update that entry instead of creating a duplicate",
    "update it with refresh instead of creating a second entry",
    "choose a slug outside",
    "pass --name",
    "complete and finalize it instead of refreshing it",
    "finalize or discard it instead of restarting the pass",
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


def _complete(root: pathlib.Path, module, name: str = "Mastra",
              slug: str = "") -> pathlib.Path:
    entry = root / "docs" / "research" / "external" / (slug or module.slugify(name)) / "context.md"
    if not entry.exists():
        prepared = module.prepare(root, URL, name=name, slug=slug)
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
        "Aliases": name.lower() + "-alias",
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


def _run(command: str, cwd) -> dict:
    proc = subprocess.run(shlex.split(command), capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL,
                          cwd=str(cwd), env=_env())
    return {"rc": proc.returncode, "out": proc.stdout.strip(),
            "err": proc.stderr.strip()}


def _probe_slug_collision(root):
    module = _load(f"ec_refusal_slug_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    _complete(project, module)
    module.finalize(project, "mastra")
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", "https://mastra.ai/docs",
                                  "--name", "Docs", "--slug", "mastra"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " prepare ", "--slug mastra-2")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    second = project / "docs" / "research" / "external" / "mastra-2" / "context.md"
    ok = (rc == 2 and "already registered" in err
          and command and proc["rc"] == 0 and second.is_file()
          and "Prepared" in proc["out"] and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_name_collision(root):
    module = _load(f"ec_refusal_name_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra", slug="mastra-core")
    entry = _complete(project, module, name="Mastra", slug="mastra-core")
    module.finalize(project, "mastra-core")
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", "https://mastra.ai/docs",
                                  "--name", "Mastra"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " refresh ", "--slug mastra-core")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    text = entry.read_text(encoding="utf-8")
    ok = (rc == 2 and "already registered" in err and command
          and proc["rc"] == 0 and "Started revalidation" in proc["out"]
          and "- **Status:** revalidating" in text and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_source_collision(root):
    module = _load(f"ec_refusal_source_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    entry = _complete(project, module)
    module.finalize(project, "mastra")
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", "https://GitHub.com/mastra-ai/mastra.git",
                                  "--name", "Other"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " refresh ", "--slug mastra")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 2 and "this source is already registered" in err and command
          and proc["rc"] == 0 and "Started revalidation" in proc["out"]
          and "- **Status:** revalidating" in entry.read_text(encoding="utf-8")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_alias_collision(root):
    module = _load(f"ec_refusal_alias_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    _complete(project, module)
    module.finalize(project, "mastra")
    module.prepare(project, "https://alpha.example/docs", name="Alpha",
                   slug="mastra-2")
    _complete(project, module, name="Alpha", slug="mastra-2")
    module.finalize(project, "mastra-2")
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", "https://beta.example/docs",
                                  "--name", "Beta", "--slug", "mastra-alias"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " prepare ", "--slug mastra-alias-2")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    created = project / "docs" / "research" / "external" / "mastra-alias-2" / "context.md"
    ok = (rc == 2 and "display name or an alias" in err and command
          and proc["rc"] == 0 and created.is_file()
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_underivable_name(root):
    module = _load(f"ec_refusal_name_missing_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    rc, out, err = _call(module, ["prepare", "--project-root", str(project),
                                  "--source", "https://127.0.0.1/"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " prepare ", "--source",
                                 " --name '<display name>'")), "")
    concrete = command.replace("'<display name>'", "'Loopback'") if command else ""
    proc = _run(concrete, cwd) if concrete else {"rc": -1, "out": "", "err": ""}
    created = project / "docs" / "research" / "external" / "loopback" / "context.md"
    machine = _call(module, ["prepare", "--project-root", str(project),
                             "--source", "https://127.0.0.1/", "--json"], cwd)
    payload = json.loads(machine[1])
    json_cmd = next((c for c in _commands(payload.get("error", ""))
                     if _anchored(c, project, " prepare ")), "")
    ok = (rc == 2 and "cannot derive a name" in err and command
          and proc["rc"] == 0 and created.is_file()
          and machine[0] == 2 and json_cmd == command
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r} json={json_cmd!r}"


def _probe_draft_refresh(root):
    module = _load(f"ec_refusal_draft_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    rc, out, err = _call(module, ["refresh", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " finalize ", "--slug mastra")), "")
    entry = _complete(project, module)
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 2 and "still a draft" in err and command
          and proc["rc"] == 0 and "Registered" in proc["out"]
          and "(mastra/context.md)" in (
              project / "docs" / "research" / "external" / "README.md").read_text(
                  encoding="utf-8")
          and not list(cwd.iterdir()))
    return ok, f"rc={rc} err={err!r} command={command!r} run={proc!r}"


def _probe_superseded_refresh(root):
    module = _load(f"ec_refusal_superseded_{_BROKEN}")
    project = _project(root)
    cwd = _cwd_of(root)
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    first = _complete(project, module, name="Mastra")
    module.finalize(project, "mastra")
    module.prepare(project, "https://guide.example/docs", name="Guide")
    second = _complete(project, module, name="Guide")
    module.finalize(project, "guide")
    text = first.read_text(encoding="utf-8").replace(
        "- **Status:** reviewed", "- **Status:** superseded", 1)
    first.write_text(text + "\n- **Superseded by:** guide\n", encoding="utf-8")
    rc, out, err = _call(module, ["refresh", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    command = next((c for c in _commands(err)
                    if _anchored(c, project, " refresh ", "--slug guide")), "")
    proc = _run(command, cwd) if command else {"rc": -1, "out": "", "err": ""}

    loose = _project(pathlib.Path(root) / "loose")
    module.prepare(loose, URL, name="Mastra")
    entry = _complete(loose, module, name="Mastra")
    module.finalize(loose, "mastra")
    text = entry.read_text(encoding="utf-8").replace(
        "- **Status:** reviewed", "- **Status:** superseded", 1)
    entry.write_text(text + "\n- **Superseded by:** ghost\n", encoding="utf-8")
    rc2, out2, err2 = _call(module, ["refresh", "--project-root", str(loose),
                                     "--slug", "mastra"], cwd)
    check_cmd = next((c for c in _commands(err2)
                      if _anchored(c, loose, " check ")), "")
    check = _run(check_cmd, cwd) if check_cmd else {"rc": -1, "out": "", "err": ""}
    ok = (rc == 2 and command and proc["rc"] == 0
          and "Started revalidation" in proc["out"]
          and "- **Status:** revalidating" in second.read_text(encoding="utf-8")
          and rc2 == 2 and check_cmd and check["rc"] == 0
          and "does not name a registered entry" in check["out"]
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} command={command!r} run={proc!r} "
                f"rc2={rc2} check={check_cmd!r} check_run={check!r}")


def _probe_revalidating_and_misc(root):
    module = _load(f"ec_refusal_revalidating_{_BROKEN}")
    project = _project(pathlib.Path(root) / "my workspace")
    cwd = pathlib.Path(root) / "other place"
    cwd.mkdir()
    _install_control(module, _BROKEN)
    module.prepare(project, URL, name="Mastra")
    _complete(project, module, name="Mastra")
    module.finalize(project, "mastra")
    module.refresh(project, "mastra", today="2026-01-02")
    rc, out, err = _call(module, ["refresh", "--project-root", str(project),
                                  "--slug", "mastra"], cwd)
    legacy = [phrase for phrase in LEGACY if phrase in (out + err)]
    commands = _commands(err)
    finalize = next((c for c in commands
                     if _anchored(c, project, " finalize ", "--slug mastra")), "")
    discard = next((c for c in commands
                    if _anchored(c, project, " discard ", "--slug mastra", "--force")), "")
    repeated = _call(module, ["refresh", "--project-root", str(project),
                              "--slug", "mastra"], cwd)
    proc = _run(discard, cwd) if discard else {"rc": -1, "out": "", "err": ""}
    readme = project / "docs" / "research" / "external" / "README.md"
    missing = _call(module, ["refresh", "--project-root", str(project),
                             "--slug", "ghost"], cwd)
    ok = (rc == 2 and finalize and discard and not legacy
          and repeated == (rc, out, err)
          and proc["rc"] == 0 and "Archived" in proc["out"]
          and "(mastra/context.md)" not in readme.read_text(encoding="utf-8")
          and missing[0] == 2 and "no entry to refresh" in missing[2]
          and not _commands(missing[1] + missing[2])
          and "my workspace" in discard and " --project-root my workspace/" not in err
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc} err={err!r} finalize={finalize!r} discard={discard!r} "
                f"run={proc!r} legacy={legacy!r} missing={missing!r}")


PROBES = (
    _probe_slug_collision,
    _probe_name_collision,
    _probe_source_collision,
    _probe_alias_collision,
    _probe_underivable_name,
    _probe_draft_refresh,
    _probe_superseded_refresh,
    _probe_revalidating_and_misc,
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="external-context-refusal-"))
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
    print(f"external_context_refusal_remedy_root_anchoring_accuracy={passed / total:.2f} ({passed}/{total})")
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
