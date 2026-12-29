#!/usr/bin/env python3
"""bench_workflow_builtin_containment_guard — can --builtin read arbitrary spec paths?

    python3 scripts/bench/bench_workflow_builtin_containment_guard.py --samples docs/experiments/E-597/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_builtin_containment_guard.py --broken   # rule-7 control

Probes:
  1. an absolute `--builtin` path outside the builtin directory is refused for validate and create without writing state or tracebacking
  2. traversal, dot, separator, drive, extension and dot spellings of `--builtin` are all refused for validate and create with no run written
  3. a safe unknown builtin id is refused naming the shipped builtins, leaks no plugin path, writes no state and prints no traceback
  4. valid shipped builtins still validate, create and report their full stage counts on a spaced apostrophe root while a traversal id is refused
  5. invalid builtin refusals are deterministic and path-free across sibling roots with spaces and apostrophes while a valid sibling run is created
  6. the refused create stays command-free and traceback-free, leaves no state or events, and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-597 workflow CLI without the builtin containment guard.

The metric is `workflow_builtin_containment_guard_accuracy`.

Deterministic, offline, stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

_BROKEN = False

_OLD_WORKFLOW_SOURCE = r'''#!/usr/bin/env python3
"""workflow.py — CLI for the methodology's dynamic workflow kernel.

A workflow is a declared spec; the kernel owns ordering. This CLI is the
executor's single entry point: it validates specs, creates runs, reports what
to do now, and — only with real evidence — records a stage complete and
computes the next one.

Usage:
    python3 hooks/scripts/workflow.py validate --spec FILE
    python3 hooks/scripts/workflow.py create  (--spec FILE | --builtin ID) [--slug S] [--force]
    python3 hooks/scripts/workflow.py adopt   --story S-005
    python3 hooks/scripts/workflow.py list
    python3 hooks/scripts/workflow.py status   [--slug S]
    python3 hooks/scripts/workflow.py next      [--slug S]
    python3 hooks/scripts/workflow.py complete --stage ID [--note TEXT] [--force] [--slug S]
    python3 hooks/scripts/workflow.py block    --reason TEXT [--slug S]
    python3 hooks/scripts/workflow.py resume    [--slug S]
    python3 hooks/scripts/workflow.py flag     --key K --value V [--slug S]
    python3 hooks/scripts/workflow.py history   [--slug S]

Every command prints JSON and exits 0 on success, 1 on a refusal. All commands
accept --project-root R (default: cwd).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))  # repo root
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from hooks.workflow import engine  # noqa: E402
from hooks.workflow import spec as spec_mod  # noqa: E402
from hooks.workflow import store  # noqa: E402


def _emit(obj: dict) -> int:
    print(json.dumps(obj, ensure_ascii=False, indent=1))
    return 0 if obj.get("ok") else 1


def _builtin_dir() -> str:
    return os.path.join(_ROOT, "hooks", "workflow", "builtin")


def _resolve_slug(root: str, slug: str | None) -> str | None:
    """Explicit slug, or the single existing run; None when ambiguous/absent.

    Delegates to the kernel: a name question is answered from names, never by
    classifying every run (E-068).
    """
    return engine.resolve_slug(root, slug)


def _load_spec_arg(args, root: str) -> dict:
    path = args.spec
    if not path and getattr(args, "builtin", None):
        path = os.path.join(_builtin_dir(), f"{args.builtin}.json")
    if not path:
        if getattr(args, "cmd", "") == "validate":
            remedy = engine.cli_command(root, "validate", "--spec", "<spec file>")
        else:
            remedy = engine.cli_command(root, "create", "--builtin", "<id>")
        raise spec_mod.SpecError(
            f"provide --spec FILE or --builtin ID — run `{remedy}`")
    return spec_mod.load(path)


def _story_record(root: str, story: str):
    """Resolve `S-005` to THE story record, or name why it cannot be.

    Identity goes through the state module's one id reader (E-074/E-170), so
    `S-5` and `S-005.md` name the same story; a zero-match and a two-match id
    are different refusals and neither is guessed from a filename. The walk is
    returned, not repeated by the caller.
    """
    from hooks.engine.modules import state as state_mod
    sid = state_mod.canonical_record_id(story.strip())
    if not re.fullmatch(r"S-\d+", sid):
        return sid, None, f"--story must name a story id (S-NNN), got {story!r}"
    matches = state_mod.record_files(root, sid, ("docs/development/stories",))
    if not matches:
        return sid, None, (f"no story record for {sid} under "
                           f"docs/development/stories — create the story record first")
    if len(matches) > 1:
        names = ", ".join(p.name for p in matches)
        return sid, None, f"story id {sid} is ambiguous: {names} — one id, one file"
    return sid, matches[0], ""


def _story_unit(root: str, sid: str, path, text: str) -> dict:
    """Resolve the one work unit a story id names.

    A generated methodology record and the native story it mirrors are one
    work unit: the record's `| Native Story |` row names the story, while the
    run belongs to the native id the agent works with. The identity rule lives
    in `story_quality._story_units` so this command and the session offer
    cannot disagree about which unit an id names (E-008/E-062/E-252). The
    requested file is already read, so its copy wins when it IS the lifecycle
    file — a concurrent edit cannot make the unit disagree with the status
    this command just checked. A record mirroring an Option A native draft
    keeps its own id as the run key, but the draft still owns the lifecycle.
    """
    from hooks.engine.modules.config import story_status
    from hooks.engine.modules.guard import _is_methodology_record
    from hooks.engine.modules.story_quality import _story_units

    requested = (path, text, sid, _is_methodology_record(text))
    units = _story_units(root)
    run_id = units["unit_of"].get(sid.lower(), sid)
    lifecycle = units["unit_entry"].get(run_id.lower())
    if lifecycle is None or lifecycle[0] == path:
        lifecycle = requested

    ids = {sid.lower(), path.stem.lower(), run_id.lower()}
    ids |= units["unit_ids"].get(run_id.lower(), set())

    return {
        "sid": run_id,
        "name": lifecycle[2],
        "path": lifecycle[0],
        "text": lifecycle[1],
        "status": story_status(lifecycle[1]),
        "mirror": None if lifecycle[0] == path else path,
        "ids": ids,
    }


def _adopt(root: str, story: str) -> dict:
    """Open the methodology-chain run a story already implies.

    `create --builtin methodology-chain` makes the caller remember two things
    the story record already declares: its id (the run's slug) and its `Rigor
    Tier` (the branch flag that decides whether IR/SP are required). Forgetting
    the flag turned a Tier 1 story into the full chain and made the run demand
    planning records its own tier says it does not need. This command derives
    both from the record, then hands the validated builtin spec to `create` —
    the kernel still decides everything after the first stage.

    A methodology record resolves to the native story it mirrors: the run and
    its tier/status belong to that story, and a unit that already has a run
    under either id is refused instead of being opened twice.
    """
    sid, path, problem = _story_record(root, story)
    if problem:
        if problem.startswith("--story must name"):
            remedy = engine.cli_command(root, "adopt", "--story", "<S-NNN>")
            problem = f"{problem} — run `{remedy}`"
        elif problem.startswith("no story record for"):
            remedy = engine.cli_command(root, "adopt", "--story", "<S-NNN>")
            problem = f"{problem} — after creating it, run `{remedy}`"
        return {"ok": False, "error": problem}
    from hooks.engine.modules import state as state_mod
    from hooks.engine.modules.config import story_rigor_tier
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": f"cannot read {sid}: {exc}"}

    unit = _story_unit(root, sid, path, text)
    status = unit["status"]
    if status == "done":
        if unit["mirror"] is not None:
            return {"ok": False,
                    "error": (f"{sid} mirrors {unit['name']}, which is done — "
                              f"a finished story has no run to open")}
        return {"ok": False,
                "error": (f"{sid} is done — a finished story has no run to open; "
                          f"adopt the next story instead")}

    try:
        existing = [str(s) for s in store.list_slugs(root)]
    except Exception as exc:
        return {"ok": False, "error": f"cannot read workflow runs: {exc}"}
    for run_slug in existing:
        run_key = state_mod.canonical_record_id(run_slug).lower()
        if run_key not in unit["ids"]:
            continue
        # The exact-slug duplicate keeps `engine.create`'s established
        # "already exists" refusal; this guard exists for the MIRROR clash
        # (a run under the other id of the same unit).
        if unit["sid"] == sid and run_key == sid.lower():
            continue
        return {"ok": False,
                "error": (f"workflow '{run_slug}' already covers {sid} — "
                          f"one work unit, one run")}

    tier = story_rigor_tier(unit["text"])
    spec = spec_mod.load(os.path.join(_builtin_dir(), "methodology-chain.json"))
    result = engine.create(root, spec, slug=unit["sid"],
                           flags={"tier": str(tier)})
    if not result.get("ok"):
        return result
    result.update({
        "story": unit["sid"],
        "tier": tier,
        "story_status": status,
        "record": os.path.relpath(str(unit["path"]), root).replace(os.sep, "/"),
    })
    if unit["mirror"] is not None:
        result["mirror"] = os.path.relpath(
            str(unit["mirror"]), root).replace(os.sep, "/")
    return result


def _add_root(p) -> None:
    """Accept --project-root after the subcommand, the form every doc example uses.

    argparse only knew the global position, so the documented
    `create --builtin X --project-root .` exited 2 ("unrecognized arguments").
    SUPPRESS keeps a value given before the subcommand intact.
    """
    p.add_argument("--project-root", default=argparse.SUPPRESS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Dynamic workflow kernel CLI")
    ap.add_argument("--project-root", default=".")
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate")
    v.add_argument("--spec")
    v.add_argument("--builtin")
    _add_root(v)

    c = sub.add_parser("create")
    c.add_argument("--spec")
    c.add_argument("--builtin")
    c.add_argument("--slug")
    c.add_argument("--flag", action="append", default=[], metavar="KEY=VALUE",
                   help="branch flag read by a conditional edge (e.g. tier=1)")
    c.add_argument("--force", action="store_true")
    _add_root(c)

    a = sub.add_parser("adopt")
    a.add_argument("--story", required=True,
                   help="story id whose record declares the run (e.g. S-005)")
    _add_root(a)

    _add_root(sub.add_parser("list"))

    for name in ("status", "next", "resume", "history"):
        p = sub.add_parser(name)
        p.add_argument("--slug")
        if name == "history":
            p.add_argument("--limit", type=int, default=50)
        _add_root(p)

    comp = sub.add_parser("complete")
    comp.add_argument("--slug", required=True)
    comp.add_argument("--stage", required=True)
    comp.add_argument("--note", default="")
    comp.add_argument("--force", action="store_true")
    _add_root(comp)

    blk = sub.add_parser("block")
    blk.add_argument("--slug", required=True)
    blk.add_argument("--reason", required=True)
    _add_root(blk)

    flg = sub.add_parser("flag")
    flg.add_argument("--slug", required=True)
    flg.add_argument("--key", required=True)
    flg.add_argument("--value", required=True)
    _add_root(flg)

    args = ap.parse_args(argv)
    root = os.path.abspath(args.project_root)

    try:
        if args.cmd == "validate":
            data = _load_spec_arg(args, root)
            problems = spec_mod.validate(data)
            if problems:
                return _emit({"ok": False, "error": "spec invalid", "problems": problems})
            return _emit({"ok": True, "id": data.get("id"),
                          "stages": [s["id"] for s in data["stages"]]})
        if args.cmd == "create":
            data = _load_spec_arg(args, root)
            flags = {}
            for index, raw in enumerate(args.flag):
                if "=" not in raw:
                    remedy_args = ["create"]
                    if args.spec:
                        remedy_args += ["--spec", args.spec]
                    elif args.builtin:
                        remedy_args += ["--builtin", args.builtin]
                    for valid in args.flag[:index]:
                        if "=" in valid:
                            remedy_args += ["--flag", valid]
                    if args.slug:
                        remedy_args += ["--slug", args.slug]
                    if args.force:
                        remedy_args.append("--force")
                    remedy_args += ["--flag", "<KEY=VALUE>"]
                    remedy = engine.cli_command(root, *remedy_args)
                    return _emit({"ok": False,
                                  "error": (f"--flag must be KEY=VALUE, got {raw!r} "
                                            f"— run `{remedy}`")})
                key, value = raw.split("=", 1)
                key = key.strip()
                value = value.strip()
                if key and key in flags:
                    if flags[key] == value:
                        continue
                    return _emit({"ok": False,
                                  "error": (
                                      f"branch flag '{key}' was given more than "
                                      f"once with different values (first "
                                      f"{flags[key]!r}, then {value!r}) — set "
                                      f"each branch flag key once")})
                flags[key] = value
            return _emit(engine.create(root, data, slug=args.slug,
                                       force=args.force, flags=flags))
        if args.cmd == "adopt":
            return _emit(_adopt(root, args.story))
        if args.cmd == "list":
            return _emit(engine.list_runs(root))
        if args.cmd in ("status", "next", "resume", "history"):
            slug = _resolve_slug(root, args.slug)
            if not slug:
                pick = engine.cli_command(root, args.cmd, "--slug", "<slug>")
                listing = engine.cli_command(root, "list")
                return _emit({"ok": False,
                              "error": (f"no --slug given and no single run to resolve "
                                        f"— run `{pick}` or list runs with `{listing}`")})
            args.slug = slug
        if args.cmd == "status":
            return _emit(engine.status(root, args.slug))
        if args.cmd == "next":
            return _emit(engine.next_stage(root, args.slug))
        if args.cmd == "complete":
            return _emit(engine.complete(root, args.slug, args.stage,
                                         note=args.note, force=args.force))
        if args.cmd == "block":
            return _emit(engine.block(root, args.slug, args.reason))
        if args.cmd == "resume":
            return _emit(engine.resume(root, args.slug))
        if args.cmd == "flag":
            return _emit(engine.flag(root, args.slug, args.key, args.value))
        if args.cmd == "history":
            return _emit(engine.history(root, args.slug, limit=args.limit))
    except spec_mod.SpecError as exc:
        return _emit({"ok": False, "error": str(exc)})
    except engine.store.WorkflowStoreError as exc:
        return _emit({"ok": False, "error": str(exc)})
    except OSError as exc:
        return _emit({"ok": False, "error": f"workflow storage error: {exc}"})
    return _emit({"ok": False, "error": f"unknown command {args.cmd}"})


if __name__ == "__main__":
    sys.exit(main())
'''


def _env(root: pathlib.Path) -> dict:
    home = pathlib.Path(root) / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "METODOLOJI_BLACKBOARD_BACKEND": "json",
           "METODOLOJI_NO_BLACKBOARD": "1",
           "HOME": str(home)}
    for key in ("CLAUDE_PROJECT_DIR", "OPENHANDS_PROJECT_DIR", "HOOK_TYPE",
                "METODOLOJI_RUNTIME", "METODOLOJI_GATE_KEY", "TYPESAFE_API_KEY",
                "TYPESAFE_API_KEY_FILE"):
        env.pop(key, None)
    return env


def _project(root: pathlib.Path, name: str) -> pathlib.Path:
    path = (pathlib.Path(root) / name).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _caller(root: pathlib.Path) -> pathlib.Path:
    path = (pathlib.Path(root) / "caller it's cwd").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_file(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _copy_plugin(dest: pathlib.Path, *, broken: bool) -> pathlib.Path:
    plugin = pathlib.Path(dest).resolve()
    hooks = plugin / "hooks"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(ROOT / "hooks" / "engine", hooks / "engine", ignore=ignore)
    shutil.copytree(ROOT / "hooks" / "workflow", hooks / "workflow", ignore=ignore)
    scripts = hooks / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "hooks" / "scripts").glob("*.py"):
        shutil.copy2(path, scripts / path.name)
    for config_name in ("config.toml", "config.user.toml"):
        config_path = ROOT / config_name
        if config_path.is_file():
            shutil.copy2(config_path, plugin / config_name)
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    if manifest.is_file():
        target = plugin / ".claude-plugin" / "plugin.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, target)
    if broken:
        workflow_script = scripts / "workflow.py"
        text = workflow_script.read_text(encoding="utf-8")
        if "E-597" not in text:
            raise AssertionError("workflow CLI changed; update the bench control")
        workflow_script.write_text(_OLD_WORKFLOW_SOURCE, encoding="utf-8")
    return plugin


def _plugin_for(root: pathlib.Path) -> pathlib.Path:
    if not _BROKEN:
        return ROOT
    return _copy_plugin(pathlib.Path(root) / "plugin it's broken", broken=True)


def _workflow(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "scripts" / "workflow.py"),
         *args, "--project-root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(root), env=env)


def _workflow_json(plugin: pathlib.Path, root: pathlib.Path, *args: str):
    proc = _workflow(plugin, root, *args)
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return proc, data


def _audit(plugin: pathlib.Path, root: pathlib.Path, payload: dict):
    env = _env(root)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    proc = subprocess.run(
        [sys.executable, str(plugin / "hooks" / "engine" / "main.py"),
         "audit", "--runtime=claude"],
        input=json.dumps(payload), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30,
        cwd=str(_caller(root)), env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {}
    return proc, data


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _state_path(project: pathlib.Path, slug: str) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _spec() -> dict:
    return {
        "id": "evil",
        "title": "Evil",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _not_traceback(proc) -> bool:
    return "Traceback" not in proc.stderr and "Traceback" not in proc.stdout


def _outside_spec(root: pathlib.Path) -> pathlib.Path:
    outside = _project(root, "outside it's dir")
    return _write_file(outside / "evil.json",
                       json.dumps(_spec(), ensure_ascii=False))


def _no_runs(project: pathlib.Path) -> bool:
    base = project / ".metodoloji" / "workflow"
    if not base.exists():
        return True
    return not any(base.rglob("*.state.json"))


def _probe_absolute_path_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "first it's project")
    evil = _outside_spec(root)
    bare = str(evil.with_suffix(""))
    results = []
    for argv in (("validate", "--builtin", bare),
                 ("create", "--builtin", bare, "--slug", "evil")):
        proc, data = _workflow_json(plugin, project, *argv)
        error = str(data.get("error") or "")
        results.append(
            proc.returncode == 1 and data.get("ok") is False
            and "unknown builtin workflow" in error
            and "not a path" in error
            and _not_traceback(proc))
    ok = (all(results) and _no_runs(project)
          and not list(_caller(root).iterdir()))
    return ok, (f"validate_create_refused={results} no_runs={_no_runs(project)} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_traversal_and_path_spellings_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "spelling project")
    cases = (
        "../builtin/methodology-chain",
        "../seo-visibility",
        "./methodology-chain",
        "sub/../methodology-chain",
        "..\\builtin\\methodology-chain",
        "C:\\evil",
        "methodology-chain.json",
        "..",
        ".",
    )
    details = []
    ok = True
    for index, bad in enumerate(cases):
        for verb in ("validate", "create"):
            args = [verb, "--builtin", bad]
            if verb == "create":
                args += ["--slug", f"bad-{index}"]
            proc, data = _workflow_json(plugin, project, *args)
            error = str(data.get("error") or "")
            case_ok = (
                proc.returncode == 1 and data.get("ok") is False
                and "unknown builtin workflow" in error
                and _not_traceback(proc))
            ok = ok and case_ok
            details.append(f"{bad}:{verb}:{case_ok}")
    ok = ok and _no_runs(project) and not list(_caller(root).iterdir())
    return ok, f"cases={len(cases)} all_refused={ok} sample={details[:4]}"


def _probe_unknown_id_clean_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "unknown id project")
    results = []
    errors = []
    for argv in (("validate", "--builtin", "nope"),
                 ("create", "--builtin", "nope", "--slug", "n")):
        proc, data = _workflow_json(plugin, project, *argv)
        error = str(data.get("error") or "")
        errors.append(error)
        results.append(
            proc.returncode == 1 and data.get("ok") is False
            and "unknown builtin workflow 'nope'" in error
            and "methodology-chain" in error
            and "seo-visibility" in error
            and "cannot read spec" not in error
            and str(plugin) not in error
            and "builtin/" not in error
            and "builtin\\" not in error
            and _not_traceback(proc))
    ok = (all(results) and _no_runs(project)
          and not list(_caller(root).iterdir()))
    return ok, (f"refusals={results} errors={errors[:1]} "
                f"path_free={str(plugin) not in ''.join(errors)}")


def _probe_valid_builtins_and_invalid_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "valid it's builtins")
    expected = {"methodology-chain": 7, "seo-visibility": 6}
    checks = []
    for builtin, stages in expected.items():
        vp, v = _workflow_json(plugin, project, "validate", "--builtin", builtin)
        good_validate = (vp.returncode == 0 and v.get("ok") is True
                         and v.get("id") == builtin
                         and len(v.get("stages") or []) == stages)
        cp, c = _workflow_json(plugin, project, "create", "--builtin", builtin)
        good_create = (cp.returncode == 0 and c.get("ok") is True
                       and (c.get("state") or {}).get("spec_id") == builtin)
        sp, s = _workflow_json(plugin, project, "status", "--slug", builtin)
        good_status = (sp.returncode == 0 and s.get("ok") is True
                       and s.get("total_stages") == stages)
        checks.append((builtin, good_validate, good_create, good_status,
                       all(_not_traceback(p) for p in (vp, cp, sp))))
    lp, listing = _workflow_json(plugin, project, "list")
    runs = sorted(str(r.get("slug")) for r in (listing.get("runs") or []))
    bad_p, bad = _workflow_json(plugin, project, "validate", "--builtin",
                                "../builtin/seo-visibility")
    good_bad = (bad_p.returncode == 1 and bad.get("ok") is False
                and "not a path" in str(bad.get("error") or "")
                and _not_traceback(bad_p))
    ok = (all(all(c[1:]) for c in checks)
          and lp.returncode == 0 and listing.get("ok") is True
          and runs == sorted(expected)
          and good_bad and not list(_caller(root).iterdir()))
    return ok, (f"valid={checks} runs={runs} "
                f"traversal_refused={good_bad} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    bad = "../builtin/methodology-chain"
    a1p, a1 = _workflow_json(plugin, project_a, "validate", "--builtin", bad)
    a2p, a2 = _workflow_json(plugin, project_a, "create", "--builtin", bad,
                             "--slug", "x")
    bp, b = _workflow_json(plugin, project_b, "create", "--builtin", bad,
                           "--slug", "y")
    error_blob = json.dumps([a1.get("error"), a2.get("error"), b.get("error")],
                            ensure_ascii=False)
    refusals_ok = (
        a1p.returncode == 1 and a2p.returncode == 1 and bp.returncode == 1
        and a1.get("ok") is False and a2.get("ok") is False
        and b.get("ok") is False
        and a1.get("error") == a2.get("error") == b.get("error")
        and "not a path" in str(a1.get("error") or "")
        and all(_not_traceback(p) for p in (a1p, a2p, bp)))
    path_free = (str(project_a) not in error_blob
                 and str(project_b) not in error_blob
                 and str(plugin) not in error_blob)
    cp, c = _workflow_json(plugin, project_b, "create", "--builtin",
                           "seo-visibility")
    sibling_ok = (cp.returncode == 0 and c.get("ok") is True
                  and (c.get("state") or {}).get("spec_id") == "seo-visibility"
                  and _no_runs(project_a)
                  and _state_path(project_b, "seo-visibility").is_file())
    ok = (refusals_ok and path_free and sibling_ok
          and not list(_caller(root).iterdir()))
    return ok, (f"refusals={refusals_ok} path_free={path_free} "
                f"sibling={sibling_ok} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_audit_and_command_free_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit builtin project")
    evil = _outside_spec(root)
    bare = str(evil.with_suffix(""))
    before_state = _bytes(_state_path(project, "evil"))
    proc, data = _workflow_json(plugin, project, "create", "--builtin", bare,
                                "--slug", "evil")
    after_state = _bytes(_state_path(project, "evil"))
    events = project / ".metodoloji" / "workflow" / "events.jsonl"
    script = _script(plugin)
    command = (f"python3 {script} --project-root {shlex.quote(str(project))} "
               f"create --builtin {shlex.quote(bare)} --slug evil")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(data.get("error") or "")
    ok = (proc.returncode == 1 and data.get("ok") is False
          and "not a path" in error and _not_traceback(proc)
          and before_state == after_state and not events.exists()
          and _no_runs(project)
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} error={error!r} "
                f"state_unchanged={before_state == after_state} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_absolute_path_refused,
    _probe_traversal_and_path_spellings_refused,
    _probe_unknown_id_clean_refusal,
    _probe_valid_builtins_and_invalid_refusal,
    _probe_deterministic_isolated,
    _probe_audit_and_command_free_refusal,
)

PROBE_NAMES = (
    "an absolute --builtin path outside the builtin directory is refused for validate and create without writing state or tracebacking",
    "traversal, dot, separator, drive, extension and dot spellings of --builtin are all refused for validate and create with no run written",
    "a safe unknown builtin id is refused naming the shipped builtins, leaks no plugin path, writes no state and prints no traceback",
    "valid shipped builtins still validate, create and report their full stage counts on a spaced apostrophe root while a traversal id is refused",
    "invalid builtin refusals are deterministic and path-free across sibling roots with spaces and apostrophes while a valid sibling run is created",
    "the refused create stays command-free and traceback-free, leaves no state or events, and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e597-builtin-"))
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
    if args.samples:
        out = pathlib.Path(args.samples)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    passed = sum(1 for r in records if r["ok"])
    total = len(records)
    for r in records:
        print(f"  {'ok  ' if r['ok'] else 'FAIL'}  {r['check']}: {r['detail']}")
    print("workflow_builtin_containment_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
