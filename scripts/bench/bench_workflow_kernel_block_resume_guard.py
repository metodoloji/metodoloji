#!/usr/bin/env python3
"""bench_workflow_kernel_block_resume_guard — does resume lift a kernel no-transition block?

    python3 scripts/bench/bench_workflow_kernel_block_resume_guard.py --samples docs/experiments/E-549/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_kernel_block_resume_guard.py --broken   # rule-7 control

Probes:
  1. `resume` refuses a run the kernel blocked for lack of a matching transition, leaves state and events byte-identical, and names the stage, no-edge reason and declared flags; fixing the flag then makes resume succeed
  2. a user-directed block before the current stage is completed still resumes even when that stage's outgoing edges are conditional
  3. the audit hook stays silent on the human channel for a refused workflow CLI resume and leaves the run state unchanged
  4. the advisory and human lines for a kernel-blocked run name the no-transition flag fix instead of promising resume, then name resume once the flag makes a transition match
  5. kernel-block refusal is isolated from a sibling user block, and active-run and missing-run resume refusals keep their existing contract
  6. kernel-blocked resume refusals are deterministic per project, isolated across sibling roots with distinct flag vocabularies, command-free, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-549 workflow engine and advisory without the kernel-block resume guard.

The metric is `workflow_kernel_block_resume_guard_accuracy`.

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
    declared = str((spec or {}).get("artifact") or "").strip()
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
    slug = (slug or spec_mod.spec_id(spec)).strip()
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
    flag_error = _validate_branch_flags(slug, spec, list((flags or {}).keys()))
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
        "flags": {str(k): str(v) for k, v in (flags or {}).items()},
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
    return {"ok": True, "slug": slug, "history": state.get("history", [])[-limit:]}


# --- mutation -----------------------------------------------------------------

def _validate_branch_flags(slug: str, spec: dict, keys: list[str]) -> dict | None:
    """Refuse a flag key no conditional edge reads — it would steer nothing."""
    declared = spec_mod.declared_flag_keys(spec)
    undeclared: list[str] = []
    for key in keys:
        text = str(key)
        if text not in declared and text not in undeclared:
            undeclared.append(text)
    if not undeclared:
        return None
    names = ", ".join(repr(key) for key in undeclared)
    noun = "flag" if len(undeclared) == 1 else "flags"
    if declared:
        available = ", ".join(declared)
        return _fail(f"workflow '{slug}' has no conditional edge reading {noun} "
                     f"{names} — declared branch flags: {available}")
    return _fail(f"workflow '{slug}' declares no branch flags — {noun} {names} "
                 f"would be read by no transition")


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
    flag_error = _validate_branch_flags(slug, spec, [key])
    if flag_error:
        return flag_error
    flags = dict(state.get("flags", {}))
    flags[key] = str(value)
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
        if (target_stage is not None and target_stage.get("terminal")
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
    state["status"] = "blocked"
    state["blocked"] = {"stage": state.get("current"), "reason": reason, "ts": _now()}
    state.setdefault("history", []).append(
        _history_line(state.get("current") or "-", "block", reason))
    warnings = _save_state(project_root, slug, state)
    _notify_blackboard(project_root, slug, "blocked", state.get("current") or "")
    return {"ok": True, "slug": slug, "blocked": state["blocked"],
            **_warnings_field(warnings)}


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

_OLD_ADVISORY_SOURCE = r'''"""Workflow advisory — the read-only one-liner the session edge injects.

The kernel already knows where a run stands; this module turns that computed
position into one bounded sentence, so a resumed session continues the declared
workflow instead of re-deriving the plan from chat. The advisory is read-only by
construction — it never writes state, never advances a stage and never consumes
a flag — and fail-open: any problem yields "" and the session opens with the
fixed sentence alone.

Why the position, not just the name: `next` is *computed* from the spec and the
recorded flags, so the sentence can state where the run goes after the current
stage without the model choosing it. That is the whole point of the kernel, so
the place the agent looks first (session start) shows it.
"""

from __future__ import annotations

from . import engine as engine_mod
from . import evidence as evidence_mod
from . import spec as spec_mod
from . import store

# Bounded by design: one session-edge line, never a run inventory dump.
MAX_RUNS = 2
MAX_BROKEN_FOUNDATION = 2  # E-056: bounded, like everything else on this line
_TITLE_LEN = 70


def _counted_list(items, limit: int, *, noun: str) -> str:
    """The repo's bounded-list join, reached lazily to keep `peek` fail-open.

    This module is imported by `hooks.workflow`, which the session edge reaches
    from its own lazy import. A module-scope `hooks.engine.modules.utils`
    import would drag the whole engine package (audit/guard/stop/config, whose
    config validates itself) into that path, so a broken engine would cost the
    whole workflow line instead of just its remainder marker. `orient._named`
    makes the same choice for the same reason: fall back to a local marker
    rather than go silent.
    """
    try:
        from hooks.engine.modules.utils import counted_list  # noqa: PLC0415
        return counted_list(items, limit, noun=noun)
    except Exception:
        pass
    shown = ", ".join(str(item) for item in items[:limit])
    rest = len(items) - limit
    if rest <= 0:
        return shown
    return f"{shown}, … (+{rest} more {noun}{'' if rest == 1 else 's'})"


def _clip(text: str, limit: int = _TITLE_LEN) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _evidence_hint(stage: dict) -> str:
    """What has to exist before this stage may complete, in a few words."""
    ev = (stage or {}).get("evidence") or {}
    kind = ev.get("kind")
    if kind == "artifact":
        tokens = ", ".join(str(t) for t in (ev.get("contains") or []))
        base = f"artifact {ev.get('path')}"
        return f"{base} needs {tokens}" if tokens else base
    if kind == "command":
        # E-208: `argv[:3]` printed `chain-gate.py --stage` for every builtin
        # stage — a dangling flag, no slug, no project root, and identical for
        # six different stages. The hint exists to tell the agent what to run;
        # a command elided in the middle is a different command. argv is
        # authored by the spec, so it prints whole.
        argv = " ".join(str(a) for a in (ev.get("argv") or []))
        return f"command `{argv}` (rc={ev.get('rc', 0)})"
    if kind == "note":
        return "a --note statement"
    return "none (end marker)"


def _describe(slug: str, state: dict, spec: dict, project_root: str) -> str:
    current = state.get("current")
    status = state.get("status")
    completed = list(state.get("completed", []))
    stage = spec_mod.stage_by_id(spec, current) if (spec and current) else None
    total = len(spec.get("stages", [])) if spec else 0

    parts = [f"WORKFLOW '{slug}' is {status}"]
    if status == "blocked":
        reason = (state.get("blocked") or {}).get("reason") or "unspecified"
        parts.append(f"stopped at '{current}': {_clip(reason)} — "
                     f"`{engine_mod.cli_command(project_root, 'resume', '--slug', slug)}` "
                     f"to lift it")
    elif stage:
        parts.append(f"stage {len(completed) + 1}/{total} '{current}' "
                     f"({_clip(stage.get('title', ''))})")
        parts.append(f"completes with {_evidence_hint(stage)}")
        decision = spec_mod.compute_next(
            spec, current=current, completed=set(completed),
            ctx=state.get("flags", {}))
        if decision.get("decision") == "advance":
            parts.append(f"then the kernel computes '{decision['stage']}'")
        elif decision.get("decision") == "end":
            parts.append("then the run ends")
        else:
            parts.append("no transition matches the current state")
    elif current:
        parts.append(f"at unknown stage '{current}' (spec missing?)")
    else:
        parts.append("with no current stage")

    # E-056: the session edge is where stale context gets obeyed, so a run whose
    # completed stage no longer carries its evidence must not read as a clean
    # position. Report-only (like the board plane at `freshness = warn`): the
    # kernel refuses the advance at `complete`, and this line says why before
    # the agent plans its next move.
    if project_root:
        try:
            broken = evidence_mod.verify(project_root, state, spec)["stale"]
        except Exception:
            broken = []
        if broken:
            # E-215: the broken-foundation list printed at most two stages and
            # then a bare `(+N more)`, so a run with five stale stages read as
            # three and the reader could not tell withdrawn stages from withdrawn
            # runs. counted_list names the unit (stage) and the true count.
            shown = _counted_list(
                [f"'{s}'" for s in broken],
                MAX_BROKEN_FOUNDATION, noun="stage")
            parts.append(f"FOUNDATION MOVED: completed {shown} no longer "
                         f"carries its evidence — re-complete it, do not trust "
                         f"the position above")

    # E-067: this line is context an agent obeys, so the declared pointer is
    # delivered only when the run owns it — otherwise the sentence says what the
    # spec declares and that it is outside, which is the honest half.
    field = engine_mod.declared_artifact(project_root, spec)
    if field["artifact"]:
        parts.append(f"tracked in {field['artifact']}")
    elif field["artifact_note"]:
        parts.append(f"{field['artifact_note']} — fix the spec")
    return "; ".join(parts)


def peek(project_root: str, limit: int = MAX_RUNS) -> str:
    """A bounded sentence about unfinished runs, or "" (fail-open, read-only)."""
    try:
        runs: list[tuple[str, dict]] = []
        for slug in store.list_slugs(project_root):
            state = store.read_state(project_root, slug)
            if not state or state.get("status") == "completed":
                continue
            runs.append((slug, state))
        lines = [_describe(slug, state, store.load_spec(project_root, slug),
                           project_root)
                 for slug, state in runs[:max(1, limit)]]
    except Exception:
        return ""
    skipped = len(runs) - len(lines)
    if not lines:
        return ""
    # E-215: `run(s)` is the only place in the tree that still uses the
    # parenthesised plural; the withheld count names its unit instead.
    if skipped == 1:
        tail = " (+1 more run)"
    elif skipped > 1:
        tail = f" (+{skipped} more runs)"
    else:
        tail = ""
    drive_slug = runs[0][0] if len(runs) == 1 and lines else "<slug>"
    root = project_root
    drive = ", ".join(
        f"`{engine_mod.cli_command(root, verb, '--slug', drive_slug, *extra)}`"
        for verb, extra in (("status", ()), ("next", ()),
                            ("complete", ("--stage", "<id>"))))
    return (" ".join(lines) + tail +
            " — the order is computed, not chosen: drive it with " + drive + ".")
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
        engine_mod = hooks / "workflow" / "engine.py"
        advisory_mod = hooks / "workflow" / "advisory.py"
        if "_kernel_block_reason" not in engine_mod.read_text(encoding="utf-8"):
            raise AssertionError("workflow engine changed; update the bench control")
        if "_kernel_block_reason" not in advisory_mod.read_text(encoding="utf-8"):
            raise AssertionError("workflow advisory changed; update the bench control")
        engine_mod.write_text(_OLD_ENGINE_SOURCE, encoding="utf-8")
        advisory_mod.write_text(_OLD_ADVISORY_SOURCE, encoding="utf-8")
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


def _advisory(plugin: pathlib.Path, project: pathlib.Path) -> str:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from hooks.workflow import advisory, notice;"
        "print(advisory.peek(sys.argv[2]));"
        "print('---');"
        "print(notice.session_line(sys.argv[2]));"
        "print('---');"
        "print(notice.turn_line(sys.argv[2], result={'advanced': []}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(project.parent)),
        env=_env(project.parent))
    lines = proc.stdout.split("\n---\n")
    if len(lines) != 3:
        return ""
    return proc.stdout


def _sys(data: dict) -> str:
    return str(data.get("systemMessage") or "")


def _script(plugin: pathlib.Path) -> str:
    return shlex.quote(str(plugin / "hooks" / "scripts" / "workflow.py"))


def _branch_only_spec(flag: str = "go") -> dict:
    return {
        "id": "blocked-path",
        "title": "Blocked path demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": flag, "equals": "true"}}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _create_custom(plugin: pathlib.Path, project: pathlib.Path,
                   slug: str, spec: dict):
    spec_path = _write_file(project / "spec.json",
                            json.dumps(spec, ensure_ascii=False))
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _state_path(project: pathlib.Path, slug: str = "blocked-path") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _drive_to_kernel_block(plugin: pathlib.Path, project: pathlib.Path,
                           slug: str = "blocked-path", flag: str = "go"):
    _create_custom(plugin, project, slug, _branch_only_spec(flag))
    return _workflow_json(plugin, project, "complete", "--slug", slug,
                          "--stage", "a", "--note", "done")


def _probe_resume_refuses_kernel_block(root):
    plugin = _plugin_for(root)
    project = _project(root, "kernel blocked resume project")
    block_proc, block_data = _drive_to_kernel_block(plugin, project)
    state_path = _state_path(project)
    before_state = state_path.read_bytes()
    before_events = _bytes(_events_path(project))
    proc, data = _workflow_json(plugin, project, "resume",
                                "--slug", "blocked-path")
    after_state = state_path.read_bytes()
    after_events = _bytes(_events_path(project))
    status = _workflow_json(plugin, project, "status",
                            "--slug", "blocked-path")[1]
    error = str(data.get("error") or "")
    flag_proc, flag_data = _workflow_json(
        plugin, project, "flag", "--slug", "blocked-path",
        "--key", "go", "--value", "true")
    lifted_proc, lifted = _workflow_json(
        plugin, project, "resume", "--slug", "blocked-path")
    moved_proc, moved = _workflow_json(
        plugin, project, "complete", "--slug", "blocked-path",
        "--stage", "a", "--note", "done")
    ok = (block_proc.returncode == 0 and block_data.get("status") == "blocked"
          and proc.returncode == 1 and data.get("ok") is False
          and "blocked by the kernel" in error
          and "'a'" in error and "no 'next' edge" in error
          and "declared branch flags: go" in error
          and before_state == after_state
          and before_events == after_events
          and status.get("status") == "blocked"
          and status.get("current") == "a"
          and flag_proc.returncode == 0 and flag_data.get("ok") is True
          and lifted_proc.returncode == 0 and lifted.get("status") == "active"
          and moved_proc.returncode == 0 and moved.get("ok") is True
          and moved.get("current") == "b"
          and not list(_caller(root).iterdir()))
    return ok, (f"block={block_data.get('status')} rc={proc.returncode} "
                f"error={error!r} state_same={before_state == after_state} "
                f"events_same={before_events == after_events} "
                f"lifted={lifted.get('status')} moved={moved.get('current')}")


def _probe_user_block_still_resumes(root):
    plugin = _plugin_for(root)
    project = _project(root, "user blocked resume project")
    _create_custom(plugin, project, "blocked-path", _branch_only_spec("go"))
    block_proc, block_data = _workflow_json(
        plugin, project, "block", "--slug", "blocked-path", "--reason",
        "waiting on access")
    state_path = _state_path(project)
    before_state = state_path.read_bytes()
    proc, data = _workflow_json(plugin, project, "resume",
                                "--slug", "blocked-path")
    status = _workflow_json(plugin, project, "status",
                            "--slug", "blocked-path")[1]
    ok = (block_proc.returncode == 0
          and block_data.get("blocked", {}).get("reason") == "waiting on access"
          and proc.returncode == 0 and data.get("ok") is True
          and data.get("status") == "active"
          and data.get("current") == "a"
          and status.get("status") == "active"
          and status.get("blocked") is None
          and before_state != state_path.read_bytes()
          and not list(_caller(root).iterdir()))
    return ok, (f"block_rc={block_proc.returncode} rc={proc.returncode} "
                f"status={status.get('status')} current={status.get('current')}")


def _probe_audit_refused_resume_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit refused resume project")
    _drive_to_kernel_block(plugin, project)
    state_path = _state_path(project)
    before = state_path.read_bytes()
    script = _script(plugin)
    quoted_project = shlex.quote(str(project))
    command = (f"python3 {script} --project-root {quoted_project} resume "
               f"--slug blocked-path")
    proc, data = _workflow_json(plugin, project, "resume",
                                "--slug", "blocked-path")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    status = _workflow_json(plugin, project, "status",
                            "--slug", "blocked-path")[1]
    hso = hook_data.get("hookSpecificOutput") or {}
    ok = (proc.returncode == 1 and data.get("ok") is False
          and state_path.read_bytes() == before
          and hook_proc.returncode == 0
          and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and status.get("status") == "blocked"
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} "
                f"bytes_same={state_path.read_bytes() == before} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"ctx={hso.get('additionalContext')!r} "
                f"logged={_log_path(project).is_file()}")


def _probe_advisory_and_notice_kernel_block(root):
    plugin = _plugin_for(root)
    project = _project(root, "kernel block advisory project")
    _drive_to_kernel_block(plugin, project)
    raw = _advisory(plugin, project)
    parts = raw.split("\n---\n")
    if len(parts) != 3:
        return False, f"advisory probe failed: {raw!r}"
    advisory_line, session_line, turn_line = parts
    before_ok = ("no transition matches" in advisory_line
                 and "declared branch flags: go" in advisory_line
                 and "to lift it" not in advisory_line
                 and "to lift it" not in session_line
                 and "no transition matches" in session_line
                 and len(session_line) <= 300
                 and turn_line != "" and len(turn_line) <= 300
                 and not list(_caller(root).iterdir()))
    _workflow_json(plugin, project, "flag", "--slug", "blocked-path",
                   "--key", "go", "--value", "true")
    after = _advisory(plugin, project).split("\n---\n")
    after_ok = (len(after) == 3
                and "to lift it" in after[0]
                and "resume" in after[0]
                and "declared branch flags" not in after[0])
    ok = before_ok and after_ok
    return ok, (f"before_ok={before_ok} after_ok={after_ok} "
                f"advisory={advisory_line!r} session={session_line!r}")


def _probe_isolation_and_existing_refusals(root):
    plugin = _plugin_for(root)
    project = _project(root, "isolation resume project")
    _create_custom(plugin, project, "kernel-run",
                   dict(_branch_only_spec("go"), id="blocked-path"))
    _workflow_json(plugin, project, "complete", "--slug", "kernel-run",
                   "--stage", "a", "--note", "done")
    _create_custom(plugin, project, "user-run",
                   dict(_branch_only_spec("go"), id="blocked-path"))
    _workflow_json(plugin, project, "block", "--slug", "user-run",
                   "--reason", "hold")
    _create_custom(plugin, project, "active-run",
                   dict(_branch_only_spec("go"), id="blocked-path"))
    kernel_state = _state_path(project, "kernel-run").read_bytes()
    kernel_events = _bytes(_events_path(project))
    kernel_proc, kernel = _workflow_json(plugin, project, "resume",
                                         "--slug", "kernel-run")
    kernel_same = (_state_path(project, "kernel-run").read_bytes() == kernel_state
                   and _bytes(_events_path(project)) == kernel_events)
    user_proc, user = _workflow_json(plugin, project, "resume",
                                     "--slug", "user-run")
    active_before = _state_path(project, "active-run").read_bytes()
    active_proc, active = _workflow_json(plugin, project, "resume",
                                         "--slug", "active-run")
    active_same = (_state_path(project, "active-run").read_bytes() == active_before)
    missing_proc, missing = _workflow_json(plugin, project, "resume",
                                           "--slug", "absent")
    missing_error = str(missing.get("error") or "")
    ok = (kernel_proc.returncode == 1 and kernel.get("ok") is False
          and "blocked by the kernel" in str(kernel.get("error") or "")
          and kernel_same
          and user_proc.returncode == 0 and user.get("status") == "active"
          and active_proc.returncode == 1 and active.get("ok") is False
          and "already active" in str(active.get("error") or "")
          and active_same
          and missing_proc.returncode == 1
          and "no workflow 'absent'" in missing_error
          and "declared branch flags" not in missing_error
          and not list(_caller(root).iterdir()))
    return ok, (f"kernel_rc={kernel_proc.returncode} kernel_same={kernel_same} "
                f"user_rc={user_proc.returncode} active_rc={active_proc.returncode} "
                f"active_same={active_same} missing={missing_error!r}")


def _probe_refusals_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _drive_to_kernel_block(plugin, project_a, flag="alpha")
    _drive_to_kernel_block(plugin, project_b, flag="beta")
    errors = []
    for project in (project_a, project_b):
        state_path = _state_path(project)
        before_state = state_path.read_bytes()
        before_events = _bytes(_events_path(project))
        first = _workflow_json(plugin, project, "resume",
                               "--slug", "blocked-path")[1]
        second = _workflow_json(plugin, project, "resume",
                                "--slug", "blocked-path")[1]
        error = str(first.get("error") or "")
        if (error != str(second.get("error") or "")
                or "blocked by the kernel" not in error
                or "declared branch flags" not in error
                or "`" in error
                or state_path.read_bytes() != before_state
                or _bytes(_events_path(project)) != before_events):
            return False, (f"root={project.name} deterministic="
                           f"{error == str(second.get('error') or '')} "
                           f"error={error!r}")
        errors.append(error)
    isolated = ("declared branch flags: alpha" in errors[0]
                and "beta" not in errors[0]
                and "declared branch flags: beta" in errors[1]
                and "alpha" not in errors[1]
                and errors[0] != errors[1]
                and not list(_caller(root).iterdir()))
    return isolated, (f"isolated={isolated} a_error={errors[0]!r} "
                      f"b_error={errors[1]!r}")


PROBES = (
    _probe_resume_refuses_kernel_block,
    _probe_user_block_still_resumes,
    _probe_audit_refused_resume_silent,
    _probe_advisory_and_notice_kernel_block,
    _probe_isolation_and_existing_refusals,
    _probe_refusals_deterministic_isolated,
)

PROBE_NAMES = (
    "`resume` refuses a run the kernel blocked for lack of a matching transition, leaves state and events byte-identical, and names the stage, no-edge reason and declared flags; fixing the flag then makes resume succeed",
    "a user-directed block before the current stage is completed still resumes even when that stage's outgoing edges are conditional",
    "the audit hook stays silent on the human channel for a refused workflow CLI resume and leaves the run state unchanged",
    "the advisory and human lines for a kernel-blocked run name the no-transition flag fix instead of promising resume, then name resume once the flag makes a transition match",
    "kernel-block refusal is isolated from a sibling user block, and active-run and missing-run resume refusals keep their existing contract",
    "kernel-blocked resume refusals are deterministic per project, isolated across sibling roots with distinct flag vocabularies, command-free, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e549-kernel-block-"))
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
    print("workflow_kernel_block_resume_guard_accuracy="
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
