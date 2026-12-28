#!/usr/bin/env python3
"""bench_workflow_flag_value_declaration — do branch flag values match a declared condition?

    python3 scripts/bench/bench_workflow_flag_value_declaration.py --samples docs/experiments/E-577/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_flag_value_declaration.py --broken   # rule-7 control

Probes:
  1. `flag` on an active run refuses a non-blank value no condition for the key compares against, leaves state and events byte-identical, names the key, value and declared values, while a blank value still clears
  2. `create --flag` refuses an unmatched value before writing any run or spec, while a declared value still creates and steers the first edge
  3. the audit hook stays silent on the human channel for a refused workflow CLI flag value and leaves the run state unchanged
  4. a declared value still steers its branch, clearing it with an empty value stays accepted, and completed-run flag refusal keeps precedence
  5. values nested in all/any conditions are accepted while unmatched values are refused, and missing/corrupt-run and no-branch-flags refusals stay intact
  6. value refusals are rooted, deterministic per project, isolated across sibling roots with distinct declared values, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-577 workflow engine without branch-flag value validation.

The metric is `workflow_flag_value_declaration_accuracy`.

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
    flag_error = _validate_branch_flags(slug, spec, list(normalized_flags))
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
    key_text = str(key).strip()
    if not key_text:
        return _fail("branch flag key must be a non-empty name "
                     f"(got {key!r})")
    flag_error = _validate_branch_flags(slug, spec, [key_text])
    if flag_error:
        return flag_error
    flags = dict(state.get("flags", {}))
    flags[key_text] = str(value).strip()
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
        engine_mod = hooks / "workflow" / "engine.py"
        engine_text = engine_mod.read_text(encoding="utf-8")
        if "has no conditional edge matching flag" not in engine_text:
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


def _branch_spec(flag: str = "go", value: str = "true") -> dict:
    return {
        "id": "demo",
        "title": "Branch flag demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": flag, "equals": value}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _multi_value_spec() -> dict:
    return {
        "id": "multi",
        "title": "Multi value demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"any": [
                         {"key": "state", "equals": "in progress"},
                         {"key": "state", "equals": ""}]}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _linear_spec() -> dict:
    return {
        "id": "linear",
        "title": "Linear demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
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


def _state_path(project: pathlib.Path, slug: str = "demo") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _probe_flag_bad_value_refused_preserves_state(root):
    plugin = _plugin_for(root)
    project = _project(root, "bad flag value project")
    _create_custom(plugin, project, "demo", _branch_spec("go"))
    state_path = _state_path(project)
    events_path = _events_path(project)
    before_state = state_path.read_bytes()
    before_events = _bytes(events_path)
    proc, data = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "yes")
    after_state = state_path.read_bytes()
    after_events = _bytes(events_path)
    status = _workflow_json(plugin, project, "status", "--slug", "demo")[1]
    error = str(data.get("error") or "")
    cleared_proc, cleared = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "")
    ok = (proc.returncode == 1 and data.get("ok") is False
          and "has no conditional edge matching flag 'go' value 'yes'"
          in error
          and "declared values: 'true'" in error
          and before_state == after_state
          and before_events == after_events
          and status.get("status") == "active"
          and status.get("current") == "a"
          and (status.get("flags") or {}) == {}
          and cleared_proc.returncode == 0 and cleared.get("ok") is True
          and (cleared.get("flags") or {}).get("go") == ""
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} error={error!r} "
                f"state_same={before_state == after_state} "
                f"events_same={before_events == after_events} "
                f"flags={status.get('flags')!r} "
                f"cleared={cleared_proc.returncode}/{(cleared.get('flags') or {})!r}")


def _probe_create_bad_value_before_writing(root):
    plugin = _plugin_for(root)
    project = _project(root, "create flag value project")
    spec = _branch_spec("tier")
    spec_path = _write_file(project / "spec.json",
                            json.dumps(spec, ensure_ascii=False))
    wf_dir = project / ".metodoloji" / "workflow"
    bad_proc, bad = _workflow_json(
        plugin, project, "create", "--spec", str(spec_path), "--slug",
        "bad-run", "--flag", "tier=1")
    bad_error = str(bad.get("error") or "")
    no_state = (not list(wf_dir.glob("*.state.json"))
                if wf_dir.exists() else True)
    no_specs = not (wf_dir / "specs").exists()
    good_proc, good = _workflow_json(
        plugin, project, "create", "--spec", str(spec_path), "--slug",
        "good-run", "--flag", "tier=true")
    comp_proc, comp = _workflow_json(
        plugin, project, "complete", "--slug", "good-run", "--stage", "a",
        "--note", "a")
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False
          and "has no conditional edge matching flag 'tier' value '1'"
          in bad_error
          and "declared values: 'true'" in bad_error
          and no_state and no_specs
          and good_proc.returncode == 0 and good.get("ok") is True
          and (good.get("state") or {}).get("flags") == {"tier": "true"}
          and comp_proc.returncode == 0 and comp.get("ok") is True
          and comp.get("current") == "b" and comp.get("status") == "active"
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_rc={bad_proc.returncode} bad_error={bad_error!r} "
                f"no_state={no_state} no_specs={no_specs} "
                f"good_rc={good_proc.returncode} flags="
                f"{(good.get('state') or {}).get('flags')!r} "
                f"next={comp.get('current')}/{comp.get('status')}")


def _probe_audit_refused_flag_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit refused flag project")
    _create_custom(plugin, project, "demo", _branch_spec("go"))
    state_path = _state_path(project)
    before = state_path.read_bytes()
    script = _script(plugin)
    quoted_project = shlex.quote(str(project))
    command = (f"python3 {script} --project-root {quoted_project} flag "
               f"--slug demo --key go --value yes")
    proc, data = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "yes")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    status = _workflow_json(plugin, project, "status", "--slug", "demo")[1]
    hso = hook_data.get("hookSpecificOutput") or {}
    ok = (proc.returncode == 1 and data.get("ok") is False
          and state_path.read_bytes() == before
          and hook_proc.returncode == 0
          and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and status.get("status") == "active"
          and (status.get("flags") or {}) == {}
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} "
                f"bytes_same={state_path.read_bytes() == before} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"ctx={hso.get('additionalContext')!r} "
                f"logged={_log_path(project).is_file()}")


def _probe_declared_flag_steers_and_clears(root):
    plugin = _plugin_for(root)
    project = _project(root, "declared flag project")
    _create_custom(plugin, project, "demo", _branch_spec("go"))
    state_path = _state_path(project)
    before = state_path.read_bytes()
    bad_proc, bad = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "yes")
    unchanged = state_path.read_bytes() == before
    set_proc, set_data = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "true")
    comp_a_proc, comp_a = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "a",
        "--note", "a")
    clear_proc, clear_data = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "")
    comp_b_proc, comp_b = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "b",
        "--note", "b")
    done_state = state_path.read_bytes()
    late_proc, late = _workflow_json(
        plugin, project, "flag", "--slug", "demo", "--key", "go",
        "--value", "yes")
    late_error = str(late.get("error") or "")
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False and unchanged
          and set_proc.returncode == 0
          and (set_data.get("flags") or {}).get("go") == "true"
          and comp_a_proc.returncode == 0 and comp_a.get("current") == "b"
          and clear_proc.returncode == 0
          and (clear_data.get("flags") or {}).get("go") == ""
          and comp_b_proc.returncode == 0
          and comp_b.get("status") == "completed"
          and late_proc.returncode == 1 and late.get("ok") is False
          and "completed" in late_error and "matching flag" not in late_error
          and state_path.read_bytes() == done_state
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_rc={bad_proc.returncode} unchanged={unchanged} "
                f"set={set_data.get('flags')!r} branch={comp_a.get('current')} "
                f"clear={clear_data.get('flags')!r} "
                f"final={comp_b.get('status')} "
                f"late_rc={late_proc.returncode} late_error={late_error!r}")


def _probe_nested_and_broken_runs(root):
    plugin = _plugin_for(root)
    project = _project(root, "nested value project")
    spec = _multi_value_spec()
    spec_path = _write_file(project / "nested.json",
                            json.dumps(spec, ensure_ascii=False))
    bad_proc, bad = _workflow_json(
        plugin, project, "create", "--spec", str(spec_path), "--slug",
        "bad", "--flag", "tier=1")
    bad_error = str(bad.get("error") or "")
    no_bad = not _state_path(project, "bad").exists()
    good_proc, good = _workflow_json(
        plugin, project, "create", "--spec", str(spec_path), "--slug",
        "nested", "--flag", "tier=2", "--flag", "state=in progress")
    state_path = _state_path(project, "nested")
    before_state = state_path.read_bytes()
    events_path = _events_path(project)
    before_events = _bytes(events_path)
    bad_state_proc, bad_state = _workflow_json(
        plugin, project, "flag", "--slug", "nested", "--key", "state",
        "--value", "done")
    bad_state_error = str(bad_state.get("error") or "")
    state_same = state_path.read_bytes() == before_state
    events_same = _bytes(events_path) == before_events
    clear_proc, clear = _workflow_json(
        plugin, project, "flag", "--slug", "nested", "--key", "state",
        "--value", "")
    missing_proc, missing = _workflow_json(
        plugin, project, "flag", "--slug", "absent", "--key", "tier",
        "--value", "9")
    missing_error = str(missing.get("error") or "")
    corrupt_path = _write_file(
        project / ".metodoloji" / "workflow" / "corrupt.state.json",
        "{{{corrupt")
    corrupt_proc, corrupt = _workflow_json(
        plugin, project, "flag", "--slug", "corrupt", "--key", "tier",
        "--value", "9")
    corrupt_error = str(corrupt.get("error") or "")
    linear_proc, linear = _workflow_json(
        plugin, project, "create", "--spec",
        str(_write_file(project / "linear.json",
                        json.dumps(_linear_spec(), ensure_ascii=False))),
        "--slug", "linear")
    linear_bad_proc, linear_bad = _workflow_json(
        plugin, project, "flag", "--slug", "linear", "--key", "anything",
        "--value", "true")
    linear_error = str(linear_bad.get("error") or "")
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False
          and "has no conditional edge matching flag 'tier' value '1'"
          in bad_error and no_bad
          and good_proc.returncode == 0 and good.get("ok") is True
          and (good.get("state") or {}).get("flags") == {
              "tier": "2", "state": "in progress"}
          and bad_state_proc.returncode == 1 and bad_state.get("ok") is False
          and "has no conditional edge matching flag 'state' value 'done'"
          in bad_state_error
          and state_same and events_same
          and clear_proc.returncode == 0 and clear.get("ok") is True
          and (clear.get("flags") or {}).get("state") == ""
          and missing_proc.returncode == 1
          and "no workflow 'absent'" in missing_error
          and "declared values" not in missing_error
          and corrupt_proc.returncode == 1 and "corrupt" in corrupt_error
          and corrupt_path.read_bytes() == b"{{{corrupt"
          and linear_proc.returncode == 0 and linear.get("ok") is True
          and linear_bad_proc.returncode == 1
          and "declares no branch flags" in linear_error
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_create={bad_proc.returncode}/{bad_error!r} no_bad={no_bad} "
                f"good={good_proc.returncode}/"
                f"{(good.get('state') or {}).get('flags')!r} "
                f"bad_state={bad_state_proc.returncode}/{bad_state_error!r} "
                f"state_same={state_same} events_same={events_same} "
                f"clear={(clear.get('flags') or {})!r} "
                f"missing={missing_error!r} corrupt={corrupt_error!r} "
                f"linear={linear_error!r}")


def _probe_refusals_rooted_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _create_custom(plugin, project_a, "demo", _branch_spec("alpha", "true"))
    _create_custom(plugin, project_b, "demo", _branch_spec("alpha", "ready"))
    errors = []
    for project in (project_a, project_b):
        first = _workflow_json(
            plugin, project, "flag", "--slug", "demo", "--key", "alpha",
            "--value", "false")[1]
        second = _workflow_json(
            plugin, project, "flag", "--slug", "demo", "--key", "alpha",
            "--value", "false")[1]
        error = str(first.get("error") or "")
        if (error != str(second.get("error") or "")
                or "matching flag" not in error
                or "`" in error):
            return False, (f"root={project.name} deterministic="
                           f"{error == str(second.get('error') or '')} "
                           f"error={error!r}")
        errors.append(error)
    a_state = _state_path(project_a).read_bytes()
    a_events = _bytes(_events_path(project_a))
    b_state = _state_path(project_b).read_bytes()
    b_events = _bytes(_events_path(project_b))
    a_proc, a_data = _workflow_json(
        plugin, project_a, "flag", "--slug", "demo", "--key", "alpha",
        "--value", "true")
    b_proc, b_data = _workflow_json(
        plugin, project_b, "flag", "--slug", "demo", "--key", "alpha",
        "--value", "true")
    isolated = ("declared values: 'true'" in errors[0]
                and "declared values: 'ready'" in errors[1]
                and "declared branch flags" not in errors[0]
                and "declared branch flags" not in errors[1]
                and errors[0] != errors[1])
    ok = (isolated
          and a_proc.returncode == 0 and a_data.get("ok") is True
          and b_proc.returncode == 1 and b_data.get("ok") is False
          and str(project_a) not in errors[0]
          and str(project_b) not in errors[1]
          and _state_path(project_b).read_bytes() == b_state
          and _bytes(_events_path(project_b)) == b_events
          and _state_path(project_a).read_bytes() != a_state
          and _bytes(_events_path(project_a)) != a_events
          and not list(_caller(root).iterdir()))
    return ok, (f"isolated={isolated} a_rc={a_proc.returncode} "
                f"b_rc={b_proc.returncode} "
                f"a_error={errors[0]!r} b_error={errors[1]!r}")


PROBES = (
    _probe_flag_bad_value_refused_preserves_state,
    _probe_create_bad_value_before_writing,
    _probe_audit_refused_flag_silent,
    _probe_declared_flag_steers_and_clears,
    _probe_nested_and_broken_runs,
    _probe_refusals_rooted_deterministic_isolated,
)

PROBE_NAMES = (
    "`flag` on an active run refuses a non-blank value no condition for the key compares against, leaves state and events byte-identical, names the key, value and declared values, while a blank value still clears",
    "`create --flag` refuses an unmatched value before writing any run or spec, while a declared value still creates and steers the first edge",
    "the audit hook stays silent on the human channel for a refused workflow CLI flag value and leaves the run state unchanged",
    "a declared value still steers its branch, clearing it with an empty value stays accepted, and completed-run flag refusal keeps precedence",
    "values nested in all/any conditions are accepted while unmatched values are refused, and missing/corrupt-run and no-branch-flags refusals stay intact",
    "value refusals are rooted, deterministic per project, isolated across sibling roots with distinct declared values, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e577-flag-values-"))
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
    print("workflow_flag_value_declaration_accuracy="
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
