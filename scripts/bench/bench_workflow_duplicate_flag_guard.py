#!/usr/bin/env python3
"""bench_workflow_duplicate_flag_guard — can a repeated --flag key silently overwrite?

    python3 scripts/bench/bench_workflow_duplicate_flag_guard.py --samples docs/experiments/E-582/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_duplicate_flag_guard.py --broken   # rule-7 control

Probes:
  1. CLI `create` refuses a repeated --flag key with different values (or a whitespace-variant spelling) naming the normalized key and both trimmed values, while an identical repeat and distinct keys create runs whose first edge reads the flags
  2. a duplicate --flag refusal writes no state/spec/events, and `--force` with a duplicate key leaves an existing sibling run's state, events and flags byte-identical; a malformed flag still keeps the KEY=VALUE refusal
  3. a direct engine `create` call refuses two dict keys that trim to the same flag key before writing, while distinct trimmed keys succeed
  4. duplicate refusals leave blank-key refusal precedence and the malformed-flag remedy intact, and a repeated flag on a later separate command is unrelated (one `flag` write still works)
  5. duplicate refusals are deterministic and isolated across sibling roots with no project path leaked and empty caller cwds
  6. duplicate refusals are command-free, create no workflow directory or marker file, and emit no workflow system message through the audit hook

`--broken` copies the plugin and restores the pre-E-582 workflow CLI and engine without the conflicting-duplicate guard.

The metric is `workflow_duplicate_flag_guard_accuracy`.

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
                flags[key.strip()] = value.strip()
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

_OLD_ENGINE_SOURCE = r'''"""Workflow engine — deterministic stage state machine over a declared spec.

Every function returns a JSON-friendly dict. The engine is the ONLY thing that
decides whether a stage may be completed and where the run goes next; the model
supplies work and evidence, never ordering. A stage cannot be completed without
its declared evidence, and a run cannot advance past a stage whose
preconditions are unmet — those are hard refusals, not warnings.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time

from . import evidence as evidence_mod
from . import paths as paths_mod
from . import spec as spec_mod
from . import store

MAX_HISTORY = 200


def _now() -> float:
    return time.time()


def _fail(msg: str, **extra) -> dict:
    return {"ok": False, "error": msg, **extra}


def _save_state(project_root: str, slug: str, state: dict, *,
               allow_overwrite: bool = False) -> list[str]:
    """Save a state and return non-fatal warnings for the response surface."""
    saved = store.write_state(project_root, slug, state,
                              allow_overwrite=allow_overwrite)
    warning = saved.pop("_store_warning", None)
    return [warning] if warning else []


def _warnings_field(warnings: list[str]) -> dict:
    return {"warnings": warnings} if warnings else {}


def _notify_blackboard(project_root: str, slug: str, event: str,
                       stage_id: str = "") -> None:
    """Fail-open notification to the project blackboard context.

    Only the run's own `workflow.<slug>.*` keys are written here. The
    methodology relay (`methodology.last_*`) belongs to the record producers:
    each writes its own record id (E-001, IR-…, SP-…, story.…, QR-…, PR-…) and
    the board stamps the relay from that prefix. The kernel also minted
    `<bridge><slug>`, which made a run named `methodology-chain` write
    `E-methodology-chain` — a fake experiment heartbeat on the chain line.
    """
    try:
        root_dir = str(pathlib.Path(__file__).resolve().parents[2])
        if root_dir not in sys.path:
            sys.path.insert(0, root_dir)
        from hooks.engine.modules import blackboard
        blackboard.write_key(project_root, f"workflow.{slug}.status", event, type_="status")
        if stage_id:
            blackboard.write_key(project_root, f"workflow.{slug}.current", stage_id, type_="stage")
    except Exception as exc:
        # The board is an advisory integration, so it must not undo a workflow
        # transition. Make the loss visible to CLI users instead of hiding it.
        sys.stderr.write(f"workflow: blackboard notification failed ({type(exc).__name__}): {exc}\n")


def _history_line(stage: str, event: str, detail: str = "") -> str:
    return f"{int(_now())}|{stage}|{event}|{detail}"[:300]


def resolve_slug(project_root: str, slug: str | None = None) -> str | None:
    """Which run the operator meant: the explicit name, or the project's only one.

    A question about NAMES is answered from the names the store already lists
    (:func:`store.list_slugs`). It used to be answered through the inventory,
    which derives an evidence verdict for every run it describes — bounded
    artifact reads, a code-state probe, a spec parse — so the CLI paid for the
    whole evidence plane to learn a filename, and then `status` classified the
    answered run a second time (E-068). The store lists a run per state file,
    corrupt ones included, so the inventory's own one-row-per-file count is what
    this keeps; only the verdicts are dropped.

    None means "no single run to resolve": no runs at all, or several. That is
    the same answer the inventory produced, and the CLI's refusal is unchanged.
    """
    if slug:
        return slug
    slugs = store.list_slugs(project_root)
    return slugs[0] if len(slugs) == 1 else None


def declared_artifact(project_root: str, spec: dict) -> dict:
    """The spec's declared `artifact`, delivered only when the run owns it.

    The top-level `artifact` names the run's durable source of truth and is the
    one spec field the read surfaces hand over verbatim — `status.artifact`
    returns it and the session advisory says "tracked in <it>". That makes it a
    pointer an agent ACTS on, not documentation: E-060 stopped the plane from
    READING an outside artifact and E-062 stopped it from RESOLVING an outside
    spec, and this is the third way a spec can name a file the run does not own
    — by handing the pointer over (E-067, measured by E-066).

    A contained pointer is delivered unchanged. An outside one is not delivered
    at all: `artifact` is None and `artifact_note` names what the spec declares
    and why it was withheld, so nothing is hidden and nothing is trusted.
    """
    raw = (spec or {}).get("artifact")
    if raw is None:
        return {"artifact": None, "artifact_note": ""}
    if not isinstance(raw, str):
        return {"artifact": None,
                "artifact_note": (f"spec 'artifact' must be a string "
                                  f"(got {raw!r}) — a run's artifact is a "
                                  f"project-relative path")}
    declared = raw.strip()
    if not declared:
        return {"artifact": None, "artifact_note": ""}
    root_real = paths_mod.root_of(project_root)
    if paths_mod.outside(root_real, os.path.join(str(project_root), declared)):
        return {"artifact": None,
                "artifact_note": (f"spec 'artifact' resolves outside the project "
                                  f"root: {declared} — a run's artifact lives "
                                  f"inside {root_real}")}
    return {"artifact": declared, "artifact_note": ""}


# --- create / load ------------------------------------------------------------

def create(project_root: str, spec: dict, *, slug: str | None = None,
           force: bool = False, flags: dict | None = None) -> dict:
    """Instantiate a run from a validated spec. Refuses to clobber by default."""
    problems = spec_mod.validate(spec)
    if problems:
        return _fail("spec is invalid", problems=problems)
    # E-067: the write that PLANTS an out-of-root pointer is refused here, the
    # same asymmetry the evidence plane keeps (gate refuses, view reports).
    outside_artifact = declared_artifact(project_root, spec)
    if outside_artifact["artifact_note"]:
        return _fail(outside_artifact["artifact_note"], artifact=outside_artifact)
    slug = (slug if slug is not None else spec_mod.spec_id(spec)).strip()
    if not any(ch.isalnum() for ch in slug):
        return _fail("workflow slug must be a non-empty name with at least "
                     f"one letter or digit (got {slug!r})")
    if state_is_corrupt(project_root, slug):
        # E-008: read_state degrades a corrupt file to {} (the documented
        # fail-open storage contract), so `existing` alone read "no run here"
        # and create OVERWROTE the broken-but-possibly-recoverable state with
        # ok:true — without --force. The corrupt predicate gates creation the
        # same way every read path refuses; --force does not override it
        # (the refusal names repair-or-remove as the only remedy).
        return _missing_or_corrupt(project_root, slug)
    existing = store.read_state(project_root, slug)
    if existing and not force:
        reset = cli_command(project_root, "create", "--spec",
                            _spec_snapshot(project_root, existing, slug),
                            "--slug", slug, "--force")
        return _fail(f"workflow '{slug}' already exists — reset it with "
                     f"`{reset}`", slug=slug)
    normalized_flags: dict[str, str] = {}
    for raw_key, raw_value in (flags or {}).items():
        key_text = str(raw_key).strip()
        if not key_text:
            return _fail("branch flag key must be a non-empty name "
                         f"(got {raw_key!r})")
        normalized_flags[key_text] = str(raw_value).strip()
    flag_error = _validate_branch_flags(slug, spec, normalized_flags)
    if flag_error:
        return flag_error
    # Per-run snapshot: two stories run the same builtin spec at once, and a
    # spec edited mid-run must not rewrite the other run's definition.
    spec_file = store.save_spec(project_root, spec, allow_overwrite=force,
                                slug=slug)
    state = {
        "slug": slug,
        "spec_id": spec_mod.spec_id(spec),
        "spec_file": spec_file,
        "status": "active",
        "current": spec["start"],
        "completed": [],
        # Branch flags arrive with creation so the first transition can read
        # them without a separate write.
        "flags": normalized_flags,
        "blocked": None,
        "history": [_history_line(spec["start"], "start")],
        "created_at": _now(),
    }
    warnings = _save_state(project_root, slug, state, allow_overwrite=force)
    _notify_blackboard(project_root, slug, "created", spec["start"])
    return {"ok": True, "slug": slug, "state": state,
            **_warnings_field(warnings)}


def load(project_root: str, slug: str) -> tuple[dict, dict]:
    """Return (state, spec); both {} when missing (callers check for emptiness)."""
    state = store.read_state_for_update(project_root, slug)
    if not state:
        return {}, {}
    spec = store.load_spec(project_root, slug)
    return state, spec


def state_is_corrupt(project_root: str, slug: str) -> bool:
    """True when the run has a state file but it fails to parse (E-005).

    store.read_state() degrades a corrupt file to {} by design (fail-open);
    this predicate recovers the distinction so callers can tell a missing run
    from one whose state cannot be read.
    """
    import json as _json
    import os as _os
    # E-008: probe THE storage path (slug sanitized), never a raw-slug join —
    # "my run" lives at my_run.state.json, and a raw probe would miss it,
    # report the corrupt run as missing, and lose its event trail.
    path = store.state_path(project_root, slug)
    if not _os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            _json.load(fh)
    except (OSError, _json.JSONDecodeError, UnicodeDecodeError):
        # UnicodeDecodeError (E-009): a BINARY state file is unreadable JSON
        # too — without it the detector itself raised and the CLI tracebacks
        # instead of naming the corrupt file.
        return True
    return False


def _spec_snapshot(project_root: str, state: dict, slug: str) -> str:
    """The project-local spec file a rooted create remedy reuses (E-448)."""
    stored = state.get("spec_file") if isinstance(state, dict) else None
    if isinstance(stored, str) and stored:
        return stored
    return os.path.join(store.paths(project_root)["specs"],
                        f"{store.safe_slug(slug)}.json")


def _fallback_cli_command(project_root: str, *args: str) -> str:
    """Quoted, script-anchored workflow.py command for the import-failure path (E-478).

    The fallback is the one surface that cannot delegate to
    ``utils.plugin_project_cmd``, so it must still resolve the plugin's own
    ``hooks/scripts/workflow.py`` from this file, quote the script path and
    the diagnosed project root, and keep ``<placeholder>`` tokens readable.
    """
    import re
    import shlex
    workflow = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "workflow.py"

    def _quote(arg: str) -> str:
        text = str(arg)
        if ("<" in text and ">" in text
                and re.fullmatch(r"[A-Za-z0-9_.:/=|<>-]+", text) is not None):
            return text
        return shlex.quote(text)

    return " ".join([
        "python3", shlex.quote(str(workflow)),
        *[_quote(a) for a in args],
        "--project-root", shlex.quote(str(project_root)),
    ])


def cli_command(project_root: str, *args: str) -> str:
    """Runnable workflow.py command anchored at the plugin and the project (E-447).

    Advisory and refusal messages are read from another cwd as often as not;
    a bare ``workflow.py <verb>`` cannot be pasted and leaves the reader to
    derive the script location and target project. The fallback keeps these
    fail-open surfaces from raising if the engine modules are unavailable.
    """
    try:
        from hooks.engine.modules.utils import plugin_project_cmd
        return plugin_project_cmd("hooks/scripts/workflow.py", project_root, *args)
    except Exception:
        return _fallback_cli_command(project_root, *args)


def _missing_or_corrupt(project_root: str, slug: str) -> dict:
    """The honest refusal for an unreadable run (E-005).

    A corrupt state file used to masquerade as "no workflow 'slug'" — the
    operator's next move (re-create with --force) would silently overwrite
    the broken-but-possibly-recoverable file and its event trail.
    """
    if state_is_corrupt(project_root, slug):
        # E-008: name the file storage actually wrote ("my run" ->
        # my_run.state.json), not a raw-slug path that does not exist.
        fname = store.state_path(project_root, slug).replace("\\", "/").rsplit("/", 1)[-1]
        rel = f".metodoloji/workflow/{fname}"
        return {"ok": False,
                "error": (f"workflow '{slug}' state file is corrupt (unreadable JSON): "
                          f"{rel} — repair or remove it; do NOT re-create over it")}
    # A bare "no workflow" left a real session guessing: the run it tried to
    # advance was never opened, and nothing named the supported way to open one.
    # Keep the stable phrase (callers and tests key on it) and add the next step.
    hint = ""
    if slug.startswith("S-") and slug[2:].isdigit():
        hint = (f" Open the run this story implies with "
                f"`{cli_command(project_root, 'adopt', '--story', slug)}` "
                f"(a finished story has no run to open; its records stand on "
                f"their own), or list runs with "
                f"`{cli_command(project_root, 'list')}`.")
    return _fail(f"no workflow '{slug}'." + hint)


# --- inspection ---------------------------------------------------------------

def status(project_root: str, slug: str) -> dict:
    state, spec = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    current = state.get("current")
    stage = spec_mod.stage_by_id(spec, current) if (spec and current) else None
    health = evidence_mod.verify(project_root, state, spec)
    artifact = declared_artifact(project_root, spec)
    return {
        "ok": True,
        "slug": slug,
        "status": state.get("status"),
        "current": current,
        "completed": state.get("completed", []),
        "flags": state.get("flags", {}),
        "blocked": state.get("blocked"),
        "stage": stage,
        # E-067: the declared durable pointer, confined like everything else this
        # plane hands over — an outside one arrives as None plus the reason.
        "artifact": artifact["artifact"],
        "artifact_note": artifact["artifact_note"],
        "total_stages": len(spec.get("stages", [])) if spec else 0,
        # E-056: a recorded completion is a claim about the workspace, so the
        # two read surfaces carry whether it still holds — derived here, never
        # stored. `evidence` is keyed by stage id; `stale_evidence` names the
        # completed stages whose artifact no longer satisfies its predicate.
        "evidence": health["stages"],
        "evidence_health": health["tally"],
        "stale_evidence": health["stale"],
    }


def next_stage(project_root: str, slug: str) -> dict:
    """What to do now, and (deterministically) where the run goes after it."""
    state, spec = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    current = state.get("current")
    stage = spec_mod.stage_by_id(spec, current) if current else None
    decision = spec_mod.compute_next(
        spec, current=current or "",
        completed=set(state.get("completed", [])),
        ctx=state.get("flags", {}),
    ) if (spec and current) else {"decision": "blocked", "reason": "no current stage"}
    # E-056: `next` is the surface an agent drives a run from, so it must not
    # present the computed step as if the completed foundation still held.
    health = evidence_mod.verify(project_root, state, spec)
    return {"ok": True, "slug": slug, "status": state.get("status"),
            "current": current, "stage": stage, "after": decision,
            "evidence": health["stages"],
            "evidence_health": health["tally"],
            "stale_evidence": health["stale"]}


def list_runs(project_root: str) -> dict:
    runs = []
    probe = evidence_mod.CodeStateProbe(project_root)
    for slug in store.list_slugs(project_root):
        if state_is_corrupt(project_root, slug):
            # A corrupt state file used to appear as a ghost row of nulls,
            # indistinguishable from a real run (E-005). Name it.
            runs.append({"slug": slug, "corrupt": True,
                         "error": "state file unreadable — repair or remove it, do not re-create over it"})
            continue
        state = store.read_state(project_root, slug)
        # E-058: the inventory is a READ SURFACE — an operator picks the run to
        # continue from it, so a run whose foundation moved must not be listed
        # as merely "completed". The verdict is derived on a bounded read
        # (evidence.verify -> artifact_matches(bounded=True)), which is what
        # makes classifying every run here affordable.
        # E-064: `command` witnesses are dated to the tracked code state, and the
        # inventory classifies EVERY run — so the pass shares ONE probe instead
        # of running the oracle once per row (the probe is lazy: a project whose
        # completions are all artifacts pays nothing).
        health = evidence_mod.verify(project_root, state,
                                     store.load_spec(project_root, slug),
                                     code_state_now=probe)
        runs.append({
            "slug": slug,
            "status": state.get("status"),
            "current": state.get("current"),
            "completed": len(state.get("completed", [])),
            "updated_at": state.get("updated_at"),
            "evidence": health["stages"],
            "evidence_health": health["tally"],
            "stale_evidence": health["stale"],
        })
    return {"ok": True, "runs": runs}


def history(project_root: str, slug: str, limit: int = 50) -> dict:
    state = store.read_state(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return _fail(f"history --limit must be a positive integer (got {limit!r})")
    return {"ok": True, "slug": slug, "history": state.get("history", [])[-limit:]}


# --- mutation -----------------------------------------------------------------

def _validate_branch_flags(slug: str, spec: dict,
                           flags: dict[str, str]) -> dict | None:
    """Refuse a flag key or value no conditional edge can match.

    A key no conditional edge reads steers nothing (E-548), and so does a value
    no condition for that key compares against: the condition is an exact
    string comparison, so `--flag tier=7` on a spec declaring tiers 1-3 reports
    success while matching no edge. A blank value is still accepted because it
    clears the flag.
    """
    declared = spec_mod.declared_flag_keys(spec)
    undeclared: list[str] = []
    for key in flags:
        text = str(key)
        if text not in declared and text not in undeclared:
            undeclared.append(text)
    if undeclared:
        names = ", ".join(repr(key) for key in undeclared)
        noun = "flag" if len(undeclared) == 1 else "flags"
        if declared:
            available = ", ".join(declared)
            return _fail(f"workflow '{slug}' has no conditional edge reading {noun} "
                         f"{names} — declared branch flags: {available}")
        return _fail(f"workflow '{slug}' declares no branch flags — {noun} {names} "
                     f"would be read by no transition")
    values = spec_mod.declared_flag_values(spec)
    for key, raw_value in flags.items():
        value = str(raw_value)
        if value == "":
            continue
        allowed = values.get(str(key), [])
        if value not in allowed:
            choices = ", ".join(repr(v) for v in allowed)
            return _fail(
                f"workflow '{slug}' has no conditional edge matching flag "
                f"'{key}' value {value!r} — declared values: {choices}")
    return None


def flag(project_root: str, slug: str, key: str, value: str) -> dict:
    """Set a branch flag a conditional edge reads (e.g. regressed=true).

    A finished run has no edge left to read one, so accepting the write would
    report success for a value nothing consumes — the silent half of the
    deploy-branch defect (the other half was `resume` on a completed run).
    """
    state, _ = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    if state.get("status") == "completed":
        return _fail(f"workflow '{slug}' is completed — '{key}' would be read by "
                     f"no transition; set a branch flag before the stage that "
                     f"reads it")
    spec = store.load_spec(project_root, slug)
    if not spec:
        return _fail(f"spec for '{slug}' is missing — cannot validate branch "
                     f"flag '{key}'")
    key_text = str(key).strip()
    if not key_text:
        return _fail("branch flag key must be a non-empty name "
                     f"(got {key!r})")
    value_text = str(value).strip()
    flag_error = _validate_branch_flags(slug, spec, {key_text: value_text})
    if flag_error:
        return flag_error
    flags = dict(state.get("flags", {}))
    flags[key_text] = value_text
    state["flags"] = flags
    warnings = _save_state(project_root, slug, state)
    return {"ok": True, "slug": slug, "flags": flags,
            **_warnings_field(warnings)}


def complete(project_root: str, slug: str, stage_id: str, *,
             note: str = "", force: bool = False) -> dict:
    """Validate the current stage's evidence, record it, and advance."""
    state, spec = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    if not spec:
        return _fail(f"spec for '{slug}' is missing — cannot advance")
    if state.get("status") == "completed":
        # `resume` cannot help here: a finished run has no current stage, and the
        # old "resume/force first" advice sent the operator to a command that
        # returned `current: None`. Name the remedy that exists.
        reset = cli_command(project_root, "create", "--spec",
                            _spec_snapshot(project_root, state, slug),
                            "--slug", slug, "--force")
        return _fail(f"workflow '{slug}' is completed — a finished run has no "
                     f"stage to advance; re-open it with `{reset}`")
    if state.get("status") != "active":
        kernel_refusal = _kernel_block_refusal(slug, state, spec)
        if kernel_refusal:
            return kernel_refusal
        resume_cmd = cli_command(project_root, "resume", "--slug", slug)
        return _fail(f"workflow '{slug}' is {state.get('status')}; resume it "
                     f"with `{resume_cmd}` first")

    current = state.get("current")
    if stage_id != current and not force:
        return _fail(f"stage '{stage_id}' is not the current stage '{current}' "
                     f"(ordering is computed, not chosen)")

    stage = spec_mod.stage_by_id(spec, stage_id)
    if stage is None:
        return _fail(f"unknown stage '{stage_id}'")

    completed = list(state.get("completed", []))
    unmet = [r for r in (stage.get("requires") or []) if r not in completed]
    if unmet and not force:
        return _fail(f"stage '{stage_id}' requires {unmet} first", unmet=unmet)

    # E-056: an advance must not rest on evidence the workspace has moved past.
    # Derived on every attempt (never stored). UNKNOWN is deliberately NOT a
    # refusal — a legacy run with no witness stays advanceable — while a
    # completed stage whose predicate no longer holds (STALE) is, and --force
    # remains the kernel's documented escape hatch.
    health = evidence_mod.verify(project_root, state, spec)
    foundation = evidence_mod.foundation_of(state, stage)
    broken = [s for s in health["stale"] if s in foundation]
    if broken and not force:
        force_cmd = cli_command(project_root, "complete", "--slug", slug,
                                "--stage", stage_id, "--force")
        return _fail(
            f"stage '{stage_id}' rests on evidence that no longer holds: "
            f"{broken} — re-complete it, or accept it with `{force_cmd}`",
            stale_evidence=broken)

    ok, detail = _check_evidence(project_root, stage, spec, note)
    if not ok and not force:
        return _fail(f"evidence for '{stage_id}' is not satisfied: {detail}",
                     evidence=detail)

    notifications: list[tuple[str, str, str]] = []

    if stage_id not in completed:
        completed.append(stage_id)
    state["completed"] = completed

    # Date the completion to the predicate that satisfied it (E-056). Stored,
    # because the spec can be edited afterwards; the VERDICT is still derived
    # from the artifact on every read.
    # E-070: a completion accepted with `--force` satisfied NOTHING, so the
    # witness must say so. Recorded without that marker it was indistinguishable
    # from a real one, and the plane then either blamed the workspace for the
    # kernel's own claim (STALE, which also blocked the next advance on it) or
    # vouched for a command that never passed (CURRENT).
    witness = evidence_mod.witness_for(stage, project_root=project_root)
    if witness:
        if not ok:
            witness["forced"] = True
            witness["forced_detail"] = detail
        state.setdefault("evidence", {})[stage_id] = witness

    decision = spec_mod.compute_next(spec, current=stage_id,
                                     completed=set(completed),
                                     ctx=state.get("flags", {}))
    history = list(state.get("history", []))
    history.append(_history_line(stage_id, "complete", detail))

    # A taken conditional edge consumes its flag(s) so the default edge wins
    # next time — that is what makes a branch able to fire once without looping.
    if decision.get("decision") == "advance":
        flags = dict(state.get("flags", {}))
        for key in decision.get("cleared", []):
            flags[key] = ""
        state["flags"] = flags
        target = decision["stage"]
        target_stage = spec_mod.stage_by_id(spec, target)
        history.append(_history_line(target, "enter"))
        if (target_stage is not None and target_stage.get("terminal") is True
                and not target_stage.get("evidence")):
            # A terminal stage with no evidence is a pure end marker: entering it
            # finishes the run instead of demanding a no-op completion.
            if target not in completed:
                completed.append(target)
            state["completed"] = completed
            state["current"] = None
            state["status"] = "completed"
            history.append(_history_line(target, "done"))
            notifications.append(("completed", target, detail))
        else:
            state["current"] = target
            state["status"] = "active"
            notifications.append(("advanced", target, detail))
    elif decision.get("decision") == "end":
        state["current"] = None
        state["status"] = "completed"
        history.append(_history_line(stage_id, "done"))
        notifications.append(("completed", stage_id, detail))
    else:  # blocked transition — the spec has no matching edge
        state["status"] = "blocked"
        state["blocked"] = {"stage": stage_id, "reason": decision.get("reason", ""),
                            "ts": _now()}
        notifications.append(("blocked", stage_id,
                              decision.get("reason", "")))

    state["history"] = history[-MAX_HISTORY:]
    warnings = _save_state(project_root, slug, state)
    for event, notified_stage, _detail in notifications:
        _notify_blackboard(project_root, slug, event, notified_stage)
    return {"ok": True, "slug": slug, "completed": completed,
            "next": decision, "status": state["status"],
            "current": state.get("current"),
            "evidence_health": evidence_mod.verify(project_root, state, spec)["tally"],
            **_warnings_field(warnings)}


def block(project_root: str, slug: str, reason: str) -> dict:
    state, _ = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    if state.get("status") == "completed":
        reset = cli_command(project_root, "create", "--spec",
                            _spec_snapshot(project_root, state, slug),
                            "--slug", slug, "--force")
        return _fail(f"workflow '{slug}' is completed — a finished run has no "
                     f"block to record; re-open it with `{reset}`")
    reason_text = str(reason or "").strip()
    if not reason_text:
        return _fail("block --reason must be a non-empty explanation "
                     f"(got {reason!r})")
    state["status"] = "blocked"
    state["blocked"] = {"stage": state.get("current"), "reason": reason_text,
                        "ts": _now()}
    state.setdefault("history", []).append(
        _history_line(state.get("current") or "-", "block", reason_text))
    warnings = _save_state(project_root, slug, state)
    _notify_blackboard(project_root, slug, "blocked", state.get("current") or "")
    return {"ok": True, "slug": slug, "blocked": state["blocked"],
            **_warnings_field(warnings)}


def _kernel_block_reason(state: dict, spec: dict) -> str:
    """Why the kernel itself blocked the run, or "" when it did not.

    A user-directed `block` stops before the current stage is completed, so
    `resume` can always lift it. A completion with no matching edge instead
    leaves the current stage in `completed` and the run blocked — reactivating
    that state changes nothing (the next completion blocks again). Derive the
    distinction from spec, completed stages and flags, never a stored marker.
    """
    current = state.get("current")
    completed = state.get("completed") or []
    if not current or current not in completed or not spec:
        return ""
    decision = spec_mod.compute_next(
        spec, current=current, completed=set(completed),
        ctx=state.get("flags", {}))
    if decision.get("decision") != "blocked":
        return ""
    return decision.get("reason") or "no transition matches the current state"


def _kernel_block_refusal(slug: str, state: dict, spec: dict) -> dict | None:
    """The shared refusal for a kernel no-transition block, or None.

    Both `resume` and a retried `complete` refuse this state: reactivating it
    changes nothing, and the remedy is the branch flag or the spec. Command-free
    because the run refuses every verb until a transition matches again.
    """
    kernel_reason = _kernel_block_reason(state, spec)
    if not kernel_reason:
        return None
    declared = spec_mod.declared_flag_keys(spec)
    hint = (f" (declared branch flags: {', '.join(declared)})"
            if declared else "")
    return _fail(f"workflow '{slug}' is blocked by the kernel at "
                 f"'{state.get('current')}' — {kernel_reason}; fix the "
                 f"branch flags{hint} or the spec, then resume")


def resume(project_root: str, slug: str) -> dict:
    """Lift a block — and nothing else.

    A `completed` run has no current stage to return to, so "resuming" it left
    `current: None` and every later `complete` refused with "not the current
    stage 'None'". That was the shape a run reached by finishing without a
    branch flag it should have carried (`deploy` set after quality-review), and
    the refusal it produced named an escape hatch that did not work. A
    finished run is a finished run: the operator starts the next one, or
    `create --force` re-opens this one. An active run has no block to lift
    either, so `resume` refuses instead of appending a phantom history event.
    """
    state, _ = load(project_root, slug)
    if not state:
        return _missing_or_corrupt(project_root, slug)
    if state.get("status") == "completed":
        reset = cli_command(project_root, "create", "--spec",
                            _spec_snapshot(project_root, state, slug),
                            "--slug", slug, "--force")
        return _fail(f"workflow '{slug}' is completed — re-open it with "
                     f"`{reset}`")
    if state.get("status") == "active":
        return _fail(f"workflow '{slug}' is already active — there is no block "
                     f"to lift")
    spec = store.load_spec(project_root, slug)
    kernel_refusal = _kernel_block_refusal(slug, state, spec)
    if kernel_refusal:
        return kernel_refusal
    state["status"] = "active"
    state["blocked"] = None
    state.setdefault("history", []).append(
        _history_line(state.get("current") or "-", "resume"))
    warnings = _save_state(project_root, slug, state)
    _notify_blackboard(project_root, slug, "resumed", state.get("current") or "")
    return {"ok": True, "slug": slug, "status": "active",
            "current": state.get("current"), **_warnings_field(warnings)}


# --- evidence -----------------------------------------------------------------

def _check_evidence(project_root: str, stage: dict, spec: dict,
                    note: str) -> tuple[bool, str]:
    """True only when the stage's declared evidence actually exists/ran."""
    ev = stage.get("evidence") or {}
    kind = ev.get("kind")
    if kind == "artifact":
        # E-056: ONE matcher, shared with the re-derivation the read surfaces
        # run — a second copy would be a second opinion on the same predicate.
        # The check and the witness are the same code, so a completion cannot
        # be recorded under a predicate the plane would later score differently.
        found, found_detail = evidence_mod.artifact_matches(
            project_root, str(ev.get("path", "")),
            [str(t) for t in (ev.get("contains") or [])], ev.get("min", 1),
            bounded=False)  # E-058: accepting a stage reads its artifact once
        # None = cannot establish (unreadable artifact): fail-explicit, the
        # same refusal the missing-file case gets — never a silent pass.
        return (found is True), found_detail
    if kind == "command":
        argv = [str(a) for a in (ev.get("argv") or [])]
        if not argv:
            return False, "command evidence has no argv"
        want = int(ev.get("rc", 0))
        delay = float(ev.get("retry_delay", 0.3))
        # stdin=DEVNULL: under pytest capture on Windows the inherited std
        # handles can be invalid and the child dies with WinError 6 ("The
        # handle is invalid"); a fresh stdin sidesteps it, and the retry covers
        # the residual race. Without this a green test can be read as a failed
        # stage — a false refusal, which is worse than a slow one.
        proc = None
        for attempt in range(3):
            try:
                proc = subprocess.run(argv, cwd=project_root, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace",
                                      timeout=int(ev.get("timeout", 600)),
                                      stdin=subprocess.DEVNULL)
                break
            except subprocess.TimeoutExpired as exc:
                return False, f"command timed out: {exc}"
            except OSError as exc:
                if attempt == 2:
                    return False, f"command failed to run: {exc}"
                time.sleep(delay * (attempt + 1))
        if proc is None:  # unreachable, but never advance on a missing result
            return False, "command did not run"
        if proc.returncode != want:
            tail = (proc.stdout or proc.stderr or "")[-200:].strip()
            return False, f"command exit {proc.returncode} != {want}: {tail}"
        return True, f"command exit {proc.returncode}"
    if kind == "note":
        if not note.strip():
            return False, "note evidence requires --note"
        return True, f"note: {note.strip()[:120]}"
    if kind is None:
        return False, "stage declares no evidence"
    return False, f"unknown evidence kind {kind!r}"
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
        wf_cli = hooks / "scripts" / "workflow.py"
        if "different values" not in wf_cli.read_text(encoding="utf-8"):
            raise AssertionError("workflow CLI changed; update the bench control")
        wf_cli.write_text(_OLD_WORKFLOW_SOURCE, encoding="utf-8")
        engine_mod = hooks / "workflow" / "engine.py"
        if "different values" not in engine_mod.read_text(encoding="utf-8"):
            raise AssertionError("workflow engine changed; update the bench control")
        engine_mod.write_text(_OLD_ENGINE_SOURCE, encoding="utf-8")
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


def _run_engine_create(plugin: pathlib.Path, root: pathlib.Path,
                       spec_path: pathlib.Path, flags: dict):
    script = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import engine\n"
        "spec = json.loads(open(sys.argv[2], encoding='utf-8').read())\n"
        "flags = json.loads(sys.argv[3])\n"
        "print(json.dumps(engine.create(sys.argv[4], spec, slug='direct', "
        "flags=flags), ensure_ascii=False))\n"
    )
    env = _env(root)
    proc = subprocess.run(
        [sys.executable, "-c", script, str(plugin), str(spec_path),
         json.dumps(flags, ensure_ascii=False), str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, stdin=subprocess.DEVNULL, cwd=str(_caller(root)), env=env)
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


def _branch_spec() -> dict:
    return {
        "id": "dup-flag",
        "title": "Duplicate flag demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": "tier", "equals": "1"}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _multi_spec() -> dict:
    return {
        "id": "multi-flag",
        "title": "Multi flag demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"key": "go", "equals": "true"}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _spec_file(project: pathlib.Path, name: str, spec: dict) -> pathlib.Path:
    return _write_file(project / name,
                       json.dumps(spec, ensure_ascii=False))


def _state_path(project: pathlib.Path, slug: str) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _probe_cli_refuses_duplicate_flags(root):
    plugin = _plugin_for(root)
    project = _project(root, "duplicate flag project")
    branch = _spec_file(project, "branch.json", _branch_spec())
    multi = _spec_file(project, "multi.json", _multi_spec())
    cases = [
        ("different", ["tier=1", "tier=2"], "'1'", "'2'"),
        ("spaced", ["tier=1", " tier =2"], "'1'", "'2'"),
    ]
    details = []
    ok = True
    for name, flags, first, second in cases:
        args = ["create", "--spec", str(branch), "--slug", f"dup-{name}"]
        for flag in flags:
            args += ["--flag", flag]
        proc, data = _workflow_json(plugin, project, *args)
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "branch flag 'tier' was given more than once with "
                       "different values" in error
                   and f"first {first}, then {second}" in error
                   and "set each branch flag key once" in error
                   and not _state_path(project, f"dup-{name}").exists())
        ok = ok and case_ok
        details.append(f"{name}={case_ok}")
    same_proc, same = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "same",
        "--flag", "tier=1", "--flag", " tier =1")
    valid_proc, valid = _workflow_json(
        plugin, project, "create", "--spec", str(multi), "--slug", "valid",
        "--flag", "tier=2", "--flag", "go=true")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "valid", "--stage", "a",
        "--note", "a")
    ok = (ok and same_proc.returncode == 0 and same.get("ok") is True
          and same.get("state", {}).get("flags") == {"tier": "1"}
          and valid_proc.returncode == 0 and valid.get("ok") is True
          and valid.get("state", {}).get("flags") == {"tier": "2",
                                                       "go": "true"}
          and comp_proc.returncode == 0 and comp.get("ok") is True
          and comp.get("current") == "b"
          and not list(_caller(root).iterdir()))
    return ok, (f"cases={','.join(details)} "
                f"same_rc={same_proc.returncode} valid_rc={valid_proc.returncode} "
                f"flags={valid.get('state', {}).get('flags')!r} "
                f"complete={comp_proc.returncode}/{comp.get('current')}")


def _probe_refusal_preserves_sibling_and_malformed(root):
    plugin = _plugin_for(root)
    project = _project(root, "sibling preserve project")
    branch = _spec_file(project, "branch.json", _branch_spec())
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "keep",
        "--flag", "tier=1")
    state_path = _state_path(project, "keep")
    events_path = _events_path(project)
    before_state = state_path.read_bytes()
    before_events = _bytes(events_path)
    dup_proc, dup = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "dup",
        "--flag", "tier=1", "--flag", "tier=2")
    force_proc, force = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "keep",
        "--force", "--flag", "tier=1", "--flag", "tier=2")
    malformed_proc, malformed = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "keep",
        "--force", "--flag", "tier", "--flag", "tier=2")
    status_proc, status = _workflow_json(
        plugin, project, "status", "--slug", "keep")
    wf_dir = project / ".metodoloji" / "workflow"
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and dup_proc.returncode == 1 and dup.get("ok") is False
          and "was given more than once with different values"
              in str(dup.get("error") or "")
          and force_proc.returncode == 1 and force.get("ok") is False
          and "was given more than once with different values"
              in str(force.get("error") or "")
          and malformed_proc.returncode == 1
          and malformed.get("ok") is False
          and "--flag must be KEY=VALUE" in str(malformed.get("error") or "")
          and not (wf_dir / "dup.state.json").exists()
          and not (wf_dir / "specs" / "dup.json").exists()
          and state_path.read_bytes() == before_state
          and _bytes(events_path) == before_events
          and status_proc.returncode == 0
          and status.get("status") == "active"
          and status.get("current") == "a"
          and status.get("flags") == {"tier": "1"}
          and not list(_caller(root).iterdir()))
    return ok, (f"dup={dup_proc.returncode} force={force_proc.returncode} "
                f"malformed={malformed_proc.returncode} "
                f"state_same={state_path.read_bytes() == before_state} "
                f"events_same={_bytes(events_path) == before_events} "
                f"flags={status.get('flags')!r}")


def _probe_engine_refuses_trimmed_key_collision(root):
    plugin = _plugin_for(root)
    project = _project(root, "engine collision project")
    spec_path = _spec_file(project, "multi.json", _multi_spec())
    proc, data = _run_engine_create(plugin, project, spec_path,
                                    {"tier": "2", " tier ": "1"})
    error = str(data.get("error") or "")
    wf_dir = project / ".metodoloji" / "workflow"
    ok = (proc.returncode == 0 and data.get("ok") is False
          and "branch flag 'tier' was given more than once with different "
              "values" in error
          and "first '2', then '1'" in error
          and "set each branch flag key once" in error
          and not wf_dir.exists()
          and not list(_caller(root).iterdir()))
    if ok:
        good_proc, good = _run_engine_create(
            plugin, project, spec_path, {"tier": "2", " go ": "true"})
        ok = (good_proc.returncode == 0 and good.get("ok") is True
              and good.get("state", {}).get("flags") == {"tier": "2",
                                                         "go": "true"})
    if ok:
        same_project = _project(root, "engine same project")
        same_spec = _spec_file(same_project, "multi.json", _multi_spec())
        same_proc, same = _run_engine_create(
            plugin, same_project, same_spec, {"tier": "2", " tier ": "2"})
        ok = (same_proc.returncode == 0 and same.get("ok") is True
              and same.get("state", {}).get("flags") == {"tier": "2"})
    return ok, (f"rc={proc.returncode} ok={data.get('ok')} error={error!r} "
                f"wf_dir={wf_dir.exists()}")


def _probe_precedence_and_separate_flag_write(root):
    plugin = _plugin_for(root)
    project = _project(root, "precedence project")
    branch = _spec_file(project, "branch.json", _branch_spec())
    blank_proc, blank = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "blank",
        "--flag", "=1", "--flag", "=2")
    malformed_proc, malformed = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "bad",
        "--flag", "bad", "--flag", "tier=1", "--flag", "tier=2")
    proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "run",
        "--flag", "tier=1")
    flag_proc, flagged = _workflow_json(
        plugin, project, "flag", "--slug", "run", "--key", "tier",
        "--value", "1")
    ok = (blank_proc.returncode == 1 and blank.get("ok") is False
          and "non-empty name" in str(blank.get("error") or "")
          and malformed_proc.returncode == 1
          and malformed.get("ok") is False
          and "--flag must be KEY=VALUE, got 'bad'" in str(
              malformed.get("error") or "")
          and proc.returncode == 0 and created.get("ok") is True
          and flag_proc.returncode == 0 and flagged.get("ok") is True
          and flagged.get("flags") == {"tier": "1"}
          and not list(_caller(root).iterdir()))
    return ok, (f"blank={blank_proc.returncode}/"
                f"{str(blank.get('error') or '')!r} "
                f"malformed={malformed_proc.returncode} "
                f"create={proc.returncode} flag={flag_proc.returncode}/"
                f"{flagged.get('flags')!r}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    branch_a = _spec_file(project_a, "branch.json", _branch_spec())
    branch_b = _spec_file(project_b, "branch.json", _branch_spec())
    errors = []
    for project, spec_path in ((project_a, branch_a), (project_b, branch_b)):
        args = ["create", "--spec", str(spec_path), "--slug", "dup",
                "--flag", "tier=1", "--flag", "tier=2"]
        first = _workflow_json(plugin, project, *args)[1]
        second = _workflow_json(plugin, project, *args)[1]
        error = str(first.get("error") or "")
        if (error != str(second.get("error") or "")
                or "was given more than once with different values"
                not in error):
            return False, (f"root={project.name} deterministic="
                           f"{error == str(second.get('error') or '')} "
                           f"error={error!r}")
        errors.append(error)
    a_proc, a_data = _workflow_json(
        plugin, project_a, "create", "--spec", str(branch_a), "--slug", "ok",
        "--flag", "tier=1")
    b_dup = _workflow_json(
        plugin, project_b, "create", "--spec", str(branch_b), "--slug", "ok",
        "--flag", "tier=1", "--flag", "tier=2")[0]
    ok = (errors[0] == errors[1]
          and str(project_a) not in errors[0]
          and str(project_b) not in errors[1]
          and a_proc.returncode == 0 and a_data.get("ok") is True
          and _state_path(project_a, "ok").is_file()
          and b_dup.returncode == 1
          and not _state_path(project_b, "ok").exists()
          and not list(_caller(root).iterdir()))
    return ok, (f"equal={errors[0] == errors[1]} a_rc={a_proc.returncode} "
                f"b_dup_rc={b_dup.returncode} error={errors[0]!r}")


def _probe_refusals_command_free(root):
    plugin = _plugin_for(root)
    project = _project(root, "command free project")
    marker = project / "ran.marker"
    branch = _spec_file(project, "branch.json", _branch_spec())
    script = _script(plugin)
    quoted_project = shlex.quote(str(project))
    quoted_spec = shlex.quote(str(branch))
    command = (f"python3 {script} --project-root {quoted_project} create "
               f"--spec {quoted_spec} --slug dup --flag tier=1 --flag tier=2")
    proc, data = _workflow_json(
        plugin, project, "create", "--spec", str(branch), "--slug", "dup",
        "--flag", "tier=1", "--flag", "tier=2")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(data.get("error") or "")
    ok = (proc.returncode == 1 and data.get("ok") is False
          and "was given more than once with different values" in error
          and "`" not in error
          and not (project / ".metodoloji" / "workflow").exists()
          and not marker.exists()
          and hook_proc.returncode == 0
          and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} error={error!r} wf_dir="
                f"{(project / '.metodoloji' / 'workflow').exists()} "
                f"marker={marker.exists()} hook_rc={hook_proc.returncode} "
                f"sys={_sys(hook_data)!r} ctx={hso.get('additionalContext')!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_cli_refuses_duplicate_flags,
    _probe_refusal_preserves_sibling_and_malformed,
    _probe_engine_refuses_trimmed_key_collision,
    _probe_precedence_and_separate_flag_write,
    _probe_deterministic_isolated,
    _probe_refusals_command_free,
)

PROBE_NAMES = (
    "CLI `create` refuses a repeated --flag key with different values (or a whitespace-variant spelling) naming the normalized key and both trimmed values, while an identical repeat and distinct keys create runs whose first edge reads the flags",
    "a duplicate --flag refusal writes no state/spec/events, and `--force` with a duplicate key leaves an existing sibling run's state, events and flags byte-identical; a malformed flag still keeps the KEY=VALUE refusal",
    "a direct engine `create` call refuses two dict keys that trim to the same flag key with different values before writing, while identical repeats and distinct trimmed keys succeed",
    "duplicate refusals leave blank-key refusal precedence and the malformed-flag remedy intact, and a repeated flag on a later separate command is unrelated (one `flag` write still works)",
    "duplicate refusals are deterministic and isolated across sibling roots with no project path leaked and empty caller cwds",
    "duplicate refusals are command-free, create no workflow directory or marker file, and emit no workflow system message through the audit hook",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e582-duplicate-flags-"))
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
    print("workflow_duplicate_flag_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
