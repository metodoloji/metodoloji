#!/usr/bin/env python3
"""bench_workflow_cli_refusal_remedy_quoting_root_anchoring — do workflow CLI refusals print runnable remedies?

    python3 scripts/bench/bench_workflow_cli_refusal_remedy_quoting_root_anchoring.py --samples docs/experiments/E-492/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_cli_refusal_remedy_quoting_root_anchoring.py --broken   # rule-7 control

Probes:
  1. create and validate refusals for a missing spec source on a spaced/apostrophe project print exact quoted anchored workflow.py remedies preserving <id>/<spec file> placeholders, drop the old command-free wording, and leave the caller cwd empty
  2. a malformed --flag refusal prints the exact quoted anchored create command preserving valid flags, slug, force, and a <KEY=VALUE> placeholder; substituting the placeholder and running it from another spaced cwd creates the run
  3. missing-slug refusals for status, next, resume, and history print exact quoted anchored pick and list commands preserving <slug>; the pick command with a real slug executes from another spaced cwd
  4. adopt malformed and missing-story refusals print the exact quoted anchored adopt command with the <S-NNN> placeholder and keep the refusal semantics
  5. a copied plugin at a spaced/apostrophe path prints remedies anchored at its own quoted workflow.py path and runs its own list/status commands from another spaced cwd, while clean success output stays command-free and source keeps the anchored helper calls
  6. repeated missing-source and missing-slug refusals across two spaced/apostrophe projects are byte-identical per project, differ between projects, anchor each at its own root, and leave caller cwds empty

`--broken` restores the pre-fix command-free refusal wording by replacing
`engine.cli_command` with a bare `workflow.py <args> --project-root <root>`
join in-process and in the copied plugin.

The metric is `workflow_cli_refusal_remedy_quoting_root_anchoring_accuracy`.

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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ["METODOLOJI_BLACKBOARD_BACKEND"] = "json"

from hooks.workflow import engine as engine_mod  # noqa: E402

WORKFLOW = ROOT / "hooks" / "scripts" / "workflow.py"
THRESHOLD = "workflow_cli_refusal_remedy_quoting_root_anchoring_accuracy == 1.0"

PROBE_NAMES = (
    "create and validate refusals for a missing spec source on a spaced/apostrophe project print exact quoted anchored workflow.py remedies preserving <id>/<spec file> placeholders, drop the old command-free wording, and leave the caller cwd empty",
    "a malformed --flag refusal prints the exact quoted anchored create command preserving valid flags, slug, force, and a <KEY=VALUE> placeholder; substituting the placeholder and running it from another spaced cwd creates the run",
    "missing-slug refusals for status, next, resume, and history print exact quoted anchored pick and list commands preserving <slug>; the pick command with a real slug executes from another spaced cwd",
    "adopt malformed and missing-story refusals print the exact quoted anchored adopt command with the <S-NNN> placeholder and keep the refusal semantics",
    "a copied plugin at a spaced/apostrophe path prints remedies anchored at its own quoted workflow.py path and runs its own list/status commands from another spaced cwd, while clean success output stays command-free and source keeps the anchored helper calls",
    "repeated missing-source and missing-slug refusals across two spaced/apostrophe projects are byte-identical per project, differ between projects, anchor each at its own root, and leave caller cwds empty",
)

LEGACY_SOURCE = (
    'raise spec_mod.SpecError("provide --spec FILE or --builtin ID")',
    '"error": "no --slug given and no single run to resolve"})',
    '"error": f"--flag must be KEY=VALUE, got {raw!r}"})',
)

_BROKEN = False
_ORIG_CLI_COMMAND = engine_mod.cli_command


def _legacy_cli_command(project_root: str, *args: str) -> str:
    return "workflow.py " + " ".join(
        [*args, "--project-root", str(project_root)])


def _install_control() -> None:
    engine_mod.cli_command = (
        _legacy_cli_command if _BROKEN else _ORIG_CLI_COMMAND)


def _load_cli():
    spec = importlib.util.spec_from_file_location(
        "e492_workflow_cli", WORKFLOW)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _spec(spec_id: str = "demo") -> dict:
    return {
        "id": spec_id,
        "title": spec_id,
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _env() -> dict:
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1"}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _cwd(root, name: str) -> pathlib.Path:
    path = pathlib.Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _quote(arg: str) -> str:
    text = str(arg)
    if ("<" in text and ">" in text
            and re.fullmatch(r"[A-Za-z0-9_.:/=|<>-]+", text) is not None):
        return text
    return shlex.quote(text)


def _expected(script: pathlib.Path, project_root, *args: str) -> str:
    return " ".join([
        "python3", shlex.quote(str(script)),
        *[_quote(a) for a in args],
        "--project-root", shlex.quote(str(project_root)),
    ])


def _commands(text: str) -> list[str]:
    return [m.rstrip(".,;") for m in re.findall(r"`(python3 [^`\n]+?)`", text)]


def _call(cli, argv: list[str]) -> tuple[int, dict, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(argv)
    raw = out.getvalue()
    try:
        data = json.loads(raw)
    except Exception:
        data = {}
    return rc, data, raw, err.getvalue()


def _run(command: str, cwd: pathlib.Path) -> subprocess.CompletedProcess:
    tokens = shlex.split(command)
    if tokens and tokens[0] == "python3":
        tokens = [sys.executable, *tokens[1:]]
    return subprocess.run(tokens, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _run_argv(argv: list[str], cwd: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=120,
                          stdin=subprocess.DEVNULL, cwd=str(cwd), env=_env())


def _copy_plugin(root) -> tuple[pathlib.Path, pathlib.Path]:
    plugin = (pathlib.Path(root) / "it's my plugin").resolve()
    (plugin / "hooks" / "scripts").mkdir(parents=True)
    shutil.copytree(
        ROOT / "hooks" / "engine" / "modules",
        plugin / "hooks" / "engine" / "modules",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(
        ROOT / "hooks" / "workflow",
        plugin / "hooks" / "workflow",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    script = plugin / "hooks" / "scripts" / "workflow.py"
    shutil.copy2(WORKFLOW, script)
    if _BROKEN:
        engine_py = plugin / "hooks" / "workflow" / "engine.py"
        with engine_py.open("a", encoding="utf-8") as fh:
            fh.write(
                "\n\ndef cli_command(project_root, *args):\n"
                "    return 'workflow.py ' + ' '.join("
                "[*args, '--project-root', str(project_root)])\n")
    return plugin, script


def _probe_missing_source(root):
    cli = _load_cli()
    project = (pathlib.Path(root) / "first it's project").resolve()
    project.mkdir(parents=True)
    cwd = _cwd(root, "missing source cwd")
    rc_c, data_c, raw_c, _ = _call(
        cli, ["create", "--project-root", str(project)])
    rc_v, data_v, raw_v, _ = _call(
        cli, ["validate", "--project-root", str(project)])
    err_c = data_c.get("error", "")
    err_v = data_v.get("error", "")
    cmd_c = _expected(WORKFLOW, project, "create", "--builtin", "<id>")
    cmd_v = _expected(WORKFLOW, project, "validate", "--spec", "<spec file>")
    ok = (rc_c == rc_v == 1
          and cmd_c in err_c and cmd_v in err_v
          and _commands(err_c) == [cmd_c]
          and _commands(err_v) == [cmd_v]
          and "provide --spec FILE or --builtin ID" in err_c
          and "provide --spec FILE or --builtin ID" in err_v
          and "<id>" in err_c and "'<id>'" not in err_c
          and "<spec file>" in err_v
          and shlex.split(cmd_v) == [
              "python3", str(WORKFLOW), "validate", "--spec",
              "<spec file>", "--project-root", str(project)]
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc_c}/{rc_v} cmds_c={_commands(err_c)!r} "
                f"cmds_v={_commands(err_v)!r} expected_c={cmd_c!r} "
                f"expected_v={cmd_v!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_malformed_flag(root):
    cli = _load_cli()
    project = (pathlib.Path(root) / "flag it's project").resolve()
    project.mkdir(parents=True)
    cwd = _cwd(root, "flag call cwd")
    rc, data, _, _ = _call(cli, [
        "create", "--builtin", "seo-visibility", "--slug", "S-001",
        "--flag", "regressed=true", "--flag", "broken", "--force",
        "--project-root", str(project)])
    error = data.get("error", "")
    expected = _expected(
        WORKFLOW, project, "create", "--builtin", "seo-visibility",
        "--flag", "regressed=true", "--slug", "S-001", "--force",
        "--flag", "<KEY=VALUE>")
    commands = _commands(error)
    fixed = commands[0].replace("<KEY=VALUE>", "regressed=false") if len(commands) == 1 else ""
    other = _cwd(root, "flag run cwd")
    proc = _run(fixed, other) if fixed else None
    created = {}
    if proc is not None and proc.returncode == 0:
        try:
            created = json.loads(proc.stdout)
        except Exception:
            created = {}
    bad_ok = (proc is not None and proc.returncode == 0
              and created.get("ok") is True
              and created.get("slug") == "S-001"
              and created.get("state", {}).get("flags", {}).get("regressed") == "false"
              and not list(other.iterdir()))
    ok = (rc == 1 and "--flag must be KEY=VALUE" in error
          and expected in error and commands == [expected]
          and "broken" not in commands[0]
          and "<KEY=VALUE>" in error and "'<KEY=VALUE>'" not in error
          and bad_ok and not list(cwd.iterdir()))
    return ok, (f"rc={rc} error={error!r} commands={commands!r} "
                f"expected={expected!r} run_rc={proc.returncode if proc else None} "
                f"created={bool(created.get('ok'))} cwd_empty={not list(cwd.iterdir())}")


def _probe_missing_slug(root):
    cli = _load_cli()
    project = (pathlib.Path(root) / "slug it's project").resolve()
    project.mkdir(parents=True)
    engine_mod.create(str(project), _spec("a"), slug="run-a")
    engine_mod.create(str(project), _spec("b"), slug="run-b")
    cwd = _cwd(root, "slug call cwd")
    expected_list = _expected(WORKFLOW, project, "list")
    details = []
    ok = True
    for verb in ("status", "next", "resume", "history"):
        rc, data, _, _ = _call(
            cli, [verb, "--project-root", str(project)])
        error = data.get("error", "")
        expected_pick = _expected(
            WORKFLOW, project, verb, "--slug", "<slug>")
        cmds = _commands(error)
        ok = ok and (rc == 1
                     and "no --slug given and no single run to resolve" in error
                     and expected_pick in error and expected_list in error
                     and cmds == [expected_pick, expected_list]
                     and "<slug>" in error and "'<slug>'" not in error)
        details.append((verb, rc, cmds))
    other = _cwd(root, "slug run cwd")
    pick = _expected(WORKFLOW, project, "status", "--slug", "run-a")
    proc = _run(pick, other)
    data = json.loads(proc.stdout) if proc.returncode == 0 else {}
    ok = (ok and proc.returncode == 0 and data.get("ok") is True
          and data.get("slug") == "run-a"
          and not list(other.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"details={details!r} pick_rc={proc.returncode} "
                f"slug={data.get('slug')!r} cwd_empty={not list(cwd.iterdir())}")


def _probe_adopt_refusals(root):
    cli = _load_cli()
    project = (pathlib.Path(root) / "adopt it's project").resolve()
    project.mkdir(parents=True)
    cwd = _cwd(root, "adopt call cwd")
    expected = _expected(WORKFLOW, project, "adopt", "--story", "<S-NNN>")
    rc_bad, bad_data, _, _ = _call(
        cli, ["adopt", "--story", "nope", "--project-root", str(project)])
    rc_missing, miss_data, _, _ = _call(
        cli, ["adopt", "--story", "S-777", "--project-root", str(project)])
    bad_error = bad_data.get("error", "")
    miss_error = miss_data.get("error", "")
    ok = (rc_bad == rc_missing == 1
          and "--story must name a story id (S-NNN)" in bad_error
          and "no story record for S-777" in miss_error
          and expected in bad_error and expected in miss_error
          and _commands(bad_error) == [expected]
          and _commands(miss_error) == [expected]
          and "<S-NNN>" in bad_error and "'<S-NNN>'" not in bad_error
          and shlex.split(expected) == [
              "python3", str(WORKFLOW), "adopt", "--story", "<S-NNN>",
              "--project-root", str(project)]
          and not list(cwd.iterdir()))
    return ok, (f"rc={rc_bad}/{rc_missing} expected={expected!r} "
                f"bad={_commands(bad_error)!r} missing={_commands(miss_error)!r} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_copied_plugin_and_source(root):
    cli = _load_cli()
    plugin, script = _copy_plugin(root)
    project = (pathlib.Path(root) / "copied it's project").resolve()
    project.mkdir(parents=True)
    cwd = _cwd(root, "copied call cwd")
    proc_missing = _run_argv(
        [sys.executable, str(script), "create", "--project-root", str(project)],
        cwd)
    try:
        miss_data = json.loads(proc_missing.stdout)
    except Exception:
        miss_data = {}
    expected_missing = _expected(
        script, project, "create", "--builtin", "<id>")
    rc_slug, data_slug, _, _ = _call(
        cli, ["status", "--project-root", str(project)])
    # Run the copied plugin's own missing-slug refusal through the subprocess.
    proc_slug = _run_argv(
        [sys.executable, str(script), "status", "--project-root", str(project)],
        cwd)
    try:
        slug_data = json.loads(proc_slug.stdout)
    except Exception:
        slug_data = {}
    slug_error = slug_data.get("error", "")
    expected_pick = _expected(script, project, "status", "--slug", "<slug>")
    expected_list = _expected(script, project, "list")
    other = _cwd(root, "copied run cwd")
    listing = _run(expected_list, other) if expected_list in slug_error else None
    list_ok = (listing is not None and listing.returncode == 0
               and json.loads(listing.stdout).get("ok") is True)
    create = _run_argv(
        [sys.executable, str(script), "create", "--builtin", "seo-visibility",
         "--project-root", str(project)], other)
    status = _run_argv(
        [sys.executable, str(script), "status", "--slug", "seo-visibility",
         "--project-root", str(project)], other)
    clean_combined = create.stdout + create.stderr + status.stdout + status.stderr
    clean = (create.returncode == 0 and status.returncode == 0
             and "`" not in clean_combined
             and "python3 " not in clean_combined
             and "--project-root" not in status.stdout)
    source = WORKFLOW.read_text(encoding="utf-8")
    tokens = (
        "_load_spec_arg(args, root)",
        "engine.cli_command(root, *remedy_args)",
        'engine.cli_command(root, args.cmd, "--slug", "<slug>")',
        'engine.cli_command(root, "adopt", "--story", "<S-NNN>")',
    )
    invariants = (all(token in source for token in tokens)
                  and not any(line in source for line in LEGACY_SOURCE))
    ok = (proc_missing.returncode == 1
          and expected_missing in miss_data.get("error", "")
          and _commands(miss_data.get("error", "")) == [expected_missing]
          and str(WORKFLOW) not in miss_data.get("error", "")
          and proc_slug.returncode == 1
          and expected_pick in slug_error and expected_list in slug_error
          and _commands(slug_error) == [expected_pick, expected_list]
          and str(WORKFLOW) not in slug_error
          and list_ok and clean and invariants
          and rc_slug == 1
          and not list(other.iterdir()) and not list(cwd.iterdir()))
    return ok, (f"missing={miss_data.get('error','')!r} "
                f"expected_missing={expected_missing!r} "
                f"slug_cmds={_commands(slug_error)!r} list_ok={list_ok} "
                f"clean={clean} invariants={invariants} "
                f"cwd_empty={not list(cwd.iterdir())}")


def _probe_two_roots(root):
    cli = _load_cli()
    project_a = (pathlib.Path(root) / "first it's project").resolve()
    project_b = (pathlib.Path(root) / "second it's project").resolve()
    project_a.mkdir(parents=True)
    project_b.mkdir(parents=True)
    cwd = _cwd(root, "determinism cwd")

    def outputs(project):
        rc1, _, raw1, _ = _call(
            cli, ["create", "--project-root", str(project)])
        rc2, _, raw2, _ = _call(
            cli, ["status", "--project-root", str(project)])
        return rc1, rc2, raw1, raw2

    a1 = outputs(project_a)
    a2 = outputs(project_a)
    b1 = outputs(project_b)
    a_cmds = _commands(json.loads(a1[2]).get("error", "")) + \
        _commands(json.loads(a1[3]).get("error", ""))
    b_cmds = _commands(json.loads(b1[2]).get("error", "")) + \
        _commands(json.loads(b1[3]).get("error", ""))
    tokens_a = [shlex.split(c) for c in a_cmds]
    tokens_b = [shlex.split(c) for c in b_cmds]
    root_a = str(project_a)
    root_b = str(project_b)
    isolated = (all(root_a in t and root_b not in t for t in tokens_a)
                and all(root_b in t and root_a not in t for t in tokens_b))
    anchored = (all(str(WORKFLOW) in t for t in tokens_a + tokens_b)
                and len(tokens_a) == 3 and len(tokens_b) == 3)
    ok = (a1[0] == a1[1] == b1[0] == b1[1] == 1
          and a1[2:] == a2[2:] and a1[2:] != b1[2:]
          and isolated and anchored
          and not list(cwd.iterdir()))
    return ok, (f"repeat_equal={a1[2:] == a2[2:]} "
                f"differs={a1[2:] != b1[2:]} isolated={isolated} "
                f"anchored={anchored} cwd_empty={not list(cwd.iterdir())}")


PROBES = (
    _probe_missing_source,
    _probe_malformed_flag,
    _probe_missing_slug,
    _probe_adopt_refusals,
    _probe_copied_plugin_and_source,
    _probe_two_roots,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broken", action="store_true")
    ap.add_argument("--samples", default="")
    args = ap.parse_args()
    global _BROKEN
    _BROKEN = args.broken
    _install_control()
    records = []
    try:
        for name, probe in zip(PROBE_NAMES, PROBES):
            root = pathlib.Path(tempfile.mkdtemp(prefix="e492-wf-cli-"))
            try:
                ok, detail = probe(root)
                records.append({"check": name, "ok": bool(ok),
                                "detail": detail,
                                "impl": "broken" if _BROKEN else "product"})
            except Exception as exc:
                records.append({"check": name, "ok": False,
                                "detail": f"probe crashed: {type(exc).__name__}: {exc}",
                                "impl": "broken" if _BROKEN else "product"})
            finally:
                shutil.rmtree(root, ignore_errors=True)
    finally:
        engine_mod.cli_command = _ORIG_CLI_COMMAND
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("workflow_cli_refusal_remedy_quoting_root_anchoring_accuracy="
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
