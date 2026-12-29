#!/usr/bin/env python3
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
from hooks.workflow import paths as paths_mod  # noqa: E402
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


def _builtin_spec_path(builtin) -> str:
    """Resolve `--builtin ID` to a shipped builtin spec, never a path (E-597).

    The value was joined onto the builtin directory unchecked, so an absolute
    path replaced the directory (os.path.join drops the prefix) and `../`
    traversal resolved elsewhere: `--builtin /tmp/evil` read any JSON spec path
    while `--builtin ../builtin/methodology-chain` bypassed the id grammar. The
    option names a shipped workflow id, so reject path spellings and targets
    outside the builtin directory, and name an unknown id instead of leaking a
    filesystem read error.
    """
    base = _builtin_dir()
    if not spec_mod.valid_id(builtin):
        raise spec_mod.SpecError(
            f"unknown builtin workflow {builtin!r} — --builtin takes a shipped "
            f"id, not a path; use --spec FILE for your own spec")
    candidate = os.path.join(base, f"{builtin}.json")
    if paths_mod.outside(os.path.realpath(base), candidate):
        raise spec_mod.SpecError(
            f"unknown builtin workflow {builtin!r} — it resolves outside the "
            f"shipped builtin directory; use --spec FILE for your own spec")
    if not os.path.isfile(candidate):
        try:
            names = sorted(
                entry[:-5] for entry in os.listdir(base)
                if entry.endswith(".json")
                and os.path.isfile(os.path.join(base, entry)))
        except OSError:
            names = []
        available = ", ".join(names) if names else "none"
        raise spec_mod.SpecError(
            f"unknown builtin workflow {builtin!r} — shipped builtins: "
            f"{available}; use --spec FILE for your own spec")
    return candidate


def _load_spec_arg(args, root: str) -> dict:
    path = args.spec
    if not path and getattr(args, "builtin", None):
        path = _builtin_spec_path(args.builtin)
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
