#!/usr/bin/env python3
"""bench_workflow_saved_start_guard — can a malformed saved start bypass saved deadlock guards?

    python3 scripts/bench/bench_workflow_saved_start_guard.py --samples docs/experiments/E-605/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_saved_start_guard.py --broken   # rule-7 control

Probes:
  1. saved snapshots whose `start` is missing, null, blank, padded, non-string, undeclared, the `end` sentinel or a terminal end marker are unresolvable while ordinary starts and a terminal-with-evidence start still load
  2. complete refuses a snapshot with a malformed start that hid a reachability deadlock or a start-stage requirement in normal and --force modes without state or event writes while a restored valid snapshot completes both stages
  3. CLI read and mutation surfaces emit no traceback for the malformed-start snapshot, report the missing spec, and leave state unchanged
  4. a malformed-start primary snapshot falls back to the valid spec_file, and a malformed-start fallback makes the run unresolvable
  5. valid starts, a terminal-with-evidence one-stage start and a healthy sibling still work beside a malformed-start run on a spaced apostrophe root
  6. malformed-start refusals are deterministic and path-free across sibling roots while the audit hook stays silent and logs the call

`--broken` copies the plugin and restores the pre-E-605 workflow store module that accepted missing or malformed `start` in saved specs and skipped the saved requires reachability guards when `start` was not a declared stage.

The metric is `workflow_saved_start_guard_accuracy`.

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

_OLD_STORE_SOURCE = r'''"""Workflow state store — self-contained, atomic, event-sourced.

The kernel owns its storage so it does not depend on any legacy subsystem:
one JSON state file per run, one append-only event log per project, an
exclusive advisory lock around every mutation, and atomic replace on write.
Reads of missing or corrupt state degrade to "empty"; a failed mutation lock
is an error and never grants permission to write without serialization.

Layout (project-relative)::

    .metodoloji/workflow/
        specs/<slug>.json      # the workflow definition, versioned with the project
        <slug>.state.json      # current run state (single source of truth)
        events.jsonl           # append-only audit of every transition
        workflow.lock          # cross-process advisory lock (mutations fail closed)
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager

from . import spec as spec_mod
from .paths import outside, root_of

_DEFAULT_DIR = os.path.join(".metodoloji", "workflow")


class WorkflowStoreError(RuntimeError):
    """A workflow mutation could not be serialized or persisted safely."""


class WorkflowConflictError(WorkflowStoreError):
    """The state changed after a caller read it; its stale write was refused."""


_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock(lock_path: str) -> threading.Lock:
    key = os.path.abspath(lock_path)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


_STORY_RUN_RE = re.compile(r"^[Ss]-(\d+)((?:-\d+)*)$")


def canonical_run_slug(slug: str) -> str:
    """One spelling per story run: `S-013` and `S-13` name the same run.

    `adopt` stores a story run under the record's canonical id (E-186:
    `S-001.md` -> `S-1`), but every read built the state filename from the
    spelling the caller typed, so the run `adopt` created was invisible to the
    very next `status --slug S-013` — the printed remedy could never clear the
    condition it named (E-252). Identity is decided here, once, and
    :func:`safe_slug` applies it to every filename a run reads or writes.

    Only a story-shaped slug is folded (case and leading zeros); the sub-story
    suffix is kept, and any other slug — `demo`, `test-007`, a spec id — is
    returned untouched, because those are not record ids.
    """
    m = _STORY_RUN_RE.fullmatch(str(slug))
    return f"S-{int(m.group(1))}{m.group(2)}" if m else str(slug)


def _sanitize(slug: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(slug))


def safe_slug(slug: str) -> str:
    """The ONE sanitizer every filename built from a slug must go through.

    A slug reaches the kernel from the CLI (or from the spec id), so it must be
    treated as a string the operator wrote, not as a path. Letters, digits and
    `.` `_` `-` survive; every separator or drive marker becomes `_` — which is
    what makes a traversal impossible rather than merely unlikely, since a `..`
    is then left with no separator to follow.

    E-008 extracted this rule for the STATE file; E-062 found the spec path and
    the stored `spec_file` still building filenames from raw input, so the rule
    now has one name and every caller uses it (a second copy is how the two
    paths disagreed in the first place). E-252 folded run identity into the same
    seam: the writer canonicalized a story id while the readers did not, so one
    run had two filenames.
    """
    return _sanitize(canonical_run_slug(slug))


def _state_candidates(project_root: str, slug: str) -> list[str]:
    """The filenames a run may live under, canonical spelling first.

    A run written before E-252 (a direct `create --slug S-013`, or an
    `adopt`-created run read back by typed spelling) sits under a spelling the
    canonical form no longer builds. Those files must stay readable rather than
    turn into "no workflow", so the typed and zero-padded spellings are tried
    after the canonical one.
    """
    base = paths(project_root)["base"]
    names = [safe_slug(slug), _sanitize(slug)]
    m = _STORY_RUN_RE.fullmatch(str(slug))
    if m:
        names.append(f"S-{int(m.group(1)):03d}{m.group(2)}")
    out: list[str] = []
    for name in names:
        path = os.path.join(base, f"{name}.state.json")
        if path not in out:
            out.append(path)
    return out


def paths(project_root: str) -> dict:
    base = os.path.join(project_root, _DEFAULT_DIR)
    return {
        "base": base,
        "specs": os.path.join(base, "specs"),
        "events": os.path.join(base, "events.jsonl"),
        "lock": os.path.join(base, "workflow.lock"),
    }


def state_path(project_root: str, slug: str) -> str:
    """The run's state file — THE one path every reader must agree on (E-008).

    The slug is sanitized through :func:`safe_slug` so a slug with a space or
    slash cannot escape the base dir. The corrupt-state detector must build its
    probe path with THIS function: a raw-slug probe checks a file that never
    exists, so a corrupt run is reported as missing (`no workflow ...`) while
    `list` names it corrupt.

    E-252: an existing file wins over the canonical name, so a run stored under
    the typed spelling keeps being read AND updated in place — no run is
    orphaned by the identity fold.
    """
    candidates = _state_candidates(project_root, slug)
    for path in candidates:
        if os.path.exists(path):
            return path
    return candidates[0]


# Internal name kept: read_state/write_state and any existing readers use it.
_state_path = state_path


# --- locking (cross-platform, fail-closed for mutations) ----------------------

def _acquire_lock(lock_path: str):
    try:
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        f = open(lock_path, "a+")
    except OSError as exc:
        raise WorkflowStoreError(f"cannot open workflow lock: {exc}") from exc
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if fcntl is not None:
        for attempt in range(100):
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except BlockingIOError:
                time.sleep(min(0.01 * (2 ** attempt), 0.1))
            except OSError as exc:
                f.close()
                raise WorkflowStoreError(f"cannot acquire workflow lock: {exc}") from exc
        f.close()
        raise WorkflowStoreError("workflow lock is busy; mutation was not written")
    try:
        import msvcrt
    except ImportError:
        f.close()
        raise WorkflowStoreError("no supported workflow lock is available")
    f.seek(0)
    for attempt in range(100):
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            time.sleep(min(0.01 * (2 ** attempt), 0.1))
    f.close()
    raise WorkflowStoreError("workflow lock is busy; mutation was not written")


def _release_lock(f) -> None:
    if f is None:
        return
    try:
        if os.name == "nt":
            try:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except (ImportError, OSError):
                pass
        else:
            try:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
    finally:
        try:
            f.close()
        except OSError:
            pass


@contextmanager
def _mutation_lock(lock_path: str):
    """Serialize threads first, then processes, for one workflow store.

    OS advisory-lock behavior differs for threads on Windows and POSIX. The
    local mutex gives same-process callers one ordering before the file lock
    coordinates independent processes.
    """
    local = _thread_lock(lock_path)
    with local:
        file_lock = _acquire_lock(lock_path)
        try:
            yield
        finally:
            _release_lock(file_lock)


# --- atomic IO ----------------------------------------------------------------

def _atomic_write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.",
                               suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _append_event(project_root: str, event: dict) -> str | None:
    p = paths(project_root)
    try:
        os.makedirs(p["base"], exist_ok=True)
        with open(p["events"], "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        # State is already committed at this point. Keep it authoritative, but
        # return a warning so the caller can report the missing audit event.
        return f"workflow state was saved, but its audit event could not be written: {exc}"
    return None


# --- public API ---------------------------------------------------------------

def _witness_shape_error(witness: dict) -> str:
    """Describe a malformed inner field of a recorded evidence witness (E-592)."""
    if "kind" in witness and not isinstance(witness["kind"], str):
        return "'kind' must be a string"
    if "path" in witness and not isinstance(witness["path"], str):
        return "'path' must be a string"
    if "contains" in witness and not (
            isinstance(witness["contains"], list)
            and all(isinstance(t, str) for t in witness["contains"])):
        return "'contains' must be a list of strings"
    if "argv" in witness and not (
            isinstance(witness["argv"], list)
            and all(isinstance(a, str) for a in witness["argv"])):
        return "'argv' must be a list of strings"
    for key in ("min", "rc"):
        if key in witness and (isinstance(witness[key], bool)
                               or not isinstance(witness[key], int)):
            return f"'{key}' must be an integer"
    if "code_state" in witness:
        code_state = witness["code_state"]
        if code_state is not None and not isinstance(code_state, str):
            return "'code_state' must be a string or null"
    if "forced" in witness and not isinstance(witness["forced"], bool):
        return "'forced' must be a boolean"
    if "forced_detail" in witness and not isinstance(witness["forced_detail"], str):
        return "'forced_detail' must be a string"
    if "ts" in witness and (isinstance(witness["ts"], bool)
                            or not isinstance(witness["ts"], (int, float))):
        return "'ts' must be a number"
    return ""


def state_shape_error(data) -> str:
    """Return a description when a parsed state object has malformed fields.

    E-588: E-585 made a non-object state corrupt, but a valid state OBJECT with
    wrong field types (`completed: 5`, `flags: "x"`, `history: null`,
    `evidence: "x"`, `current: 5`, non-object witnesses) reached the engine and
    crashed list/status/next/complete/flag/block/resume/history/advisory with
    TypeError/AttributeError/ValueError. Missing fields stay valid (partial
    states are written by tests and older trees); only a present field of the
    wrong shape makes the state corrupt.
    """
    if not isinstance(data, dict):
        return "state is not an object"
    surrogate = spec_mod.surrogate_problem(data)
    if surrogate:
        # E-594: a hand-edited state carrying a lone surrogate parsed as JSON
        # but crashed status/history/resume on UTF-8 output and write_state on
        # serialization; treat it as corrupt like any other unreadable field.
        return surrogate
    if "completed" in data and not (
            isinstance(data["completed"], list)
            and all(isinstance(v, str) for v in data["completed"])):
        return "'completed' must be a list of stage ids"
    # E-604: the engine never records a stage twice (complete guards the
    # append), but a hand-edited state with duplicate completed entries passed
    # E-588's shape check: status reported the duplicate list, list counted the
    # run as further along than it was, advisory showed the wrong "stage N/M"
    # position, and evidence.verify double-counted the stage in its tally.
    # Treat a repeated completed stage id as corrupt like every other
    # malformed state field.
    if "completed" in data and len(set(data["completed"])) != len(data["completed"]):
        return "'completed' must not repeat stage ids"
    if "flags" in data and not isinstance(data["flags"], dict):
        return "'flags' must be an object"
    if "history" in data and not (
            isinstance(data["history"], list)
            and all(isinstance(v, str) for v in data["history"])):
        return "'history' must be a list of strings"
    if "evidence" in data:
        evidence = data["evidence"]
        if not isinstance(evidence, dict):
            return "'evidence' must be an object"
        for stage_id, witness in evidence.items():
            if not isinstance(witness, dict):
                return (f"evidence witness for {stage_id!r} must be an object")
            # E-592: a witness object with wrong inner field types (`argv: 5`,
            # `contains: 5`, a list path, ...) passed E-588's object check and
            # crashed status/next/list/complete/advisory in evidence.classify
            # with TypeError. A present malformed witness field makes the state
            # corrupt; absent fields stay valid for witnesses written by older
            # trees.
            problem = _witness_shape_error(witness)
            if problem:
                return f"evidence witness for {stage_id!r}: {problem}"
    current = data.get("current")
    if current is not None and not isinstance(current, str):
        return "'current' must be a string or null"
    if "status" in data and not isinstance(data["status"], str):
        return "'status' must be a string"
    blocked = data.get("blocked")
    if blocked is not None and not isinstance(blocked, dict):
        return "'blocked' must be an object or null"
    spec_file = data.get("spec_file")
    if spec_file is not None and not isinstance(spec_file, str):
        return "'spec_file' must be a string"
    if "slug" in data and not isinstance(data["slug"], str):
        return "'slug' must be a string"
    return ""


def read_state(project_root: str, slug: str) -> dict:
    """The run's state, or {} when missing/corrupt (fail-open).

    Undecodable bytes count as corrupt (E-009): UnicodeDecodeError is a
    ValueError but NOT a JSONDecodeError, so a binary state file used to escape
    this handler and traceback — `state_is_corrupt` (the honest detector)
    reports such a file as CORRUPT, never as "no such workflow".
    """
    try:
        with open(_state_path(project_root, slug), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) and not state_shape_error(data) else {}


def read_state_for_update(project_root: str, slug: str) -> dict:
    """Read state with an opaque revision token for safe read-modify-write.

    The token hashes the exact bytes on disk, so older states without an
    ``updated_at`` field receive the same lost-update protection as new ones.
    It is transient and is removed before any state is serialized.
    """
    path = _state_path(project_root, slug)
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(data, dict) or state_shape_error(data):
        return {}
    data["_store_revision"] = hashlib.sha256(raw).hexdigest()
    return data


def write_state(project_root: str, slug: str, state: dict, *,
                allow_overwrite: bool = False) -> dict:
    """Persist state atomically and return any secondary audit-log warning."""
    with _mutation_lock(paths(project_root)["lock"]):
        target = _state_path(project_root, slug)
        expected_revision = state.get("_store_revision")
        if os.path.exists(target):
            try:
                with open(target, "rb") as fh:
                    current_raw = fh.read()
                current = json.loads(current_raw.decode("utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise WorkflowStoreError(
                    f"workflow state is unreadable; refusing to overwrite {target}: {exc}"
                ) from exc
            if not isinstance(current, dict):
                raise WorkflowStoreError(
                    f"workflow state is not an object; refusing to overwrite {target}"
                )
            shape_problem = state_shape_error(current)
            if shape_problem:
                raise WorkflowStoreError(
                    f"workflow state is corrupt ({shape_problem}); refusing to "
                    f"overwrite {target}"
                )
            if expected_revision is None:
                if not allow_overwrite:
                    raise WorkflowConflictError(
                        f"workflow '{slug}' already exists; refusing a concurrent create"
                    )
            elif hashlib.sha256(current_raw).hexdigest() != expected_revision:
                raise WorkflowConflictError(
                    f"workflow '{slug}' changed since it was read; reload it before retrying"
                )
        elif expected_revision is not None:
            raise WorkflowConflictError(
                f"workflow '{slug}' was removed since it was read; mutation was not written"
            )
        state = dict(state)
        state.pop("_store_revision", None)
        shape_problem = state_shape_error(state)
        if shape_problem:
            raise WorkflowStoreError(
                f"workflow state to write is corrupt ({shape_problem}); refusing "
                f"to persist {target}"
            )
        canonical_slug = canonical_run_slug(str(slug))
        # E-252 folded story identity for filenames; the state payload and the
        # audit log kept the caller's typed spelling (`S-001` vs `S-1`), so one
        # run produced two identities and `read_events(slug=...)` missed half
        # its own history (harbor session state).
        if state.get("slug") is not None:
            state["slug"] = canonical_run_slug(str(state.get("slug")))
        state["updated_at"] = time.time()
        _atomic_write(target, json.dumps(state, ensure_ascii=False, indent=1))
        warning = _append_event(project_root, {
            "ts": time.time(), "event": "state", "slug": canonical_slug,
            "status": state.get("status"), "current": state.get("current"),
            "completed": state.get("completed", []),
        })
    if warning:
        state["_store_warning"] = warning
    return state


def list_slugs(project_root: str) -> list[str]:
    base = paths(project_root)["base"]
    try:
        names = os.listdir(base)
    except OSError:
        return []
    return sorted(n[: -len(".state.json")] for n in names if n.endswith(".state.json"))


def save_spec(project_root: str, spec: dict, *,
              allow_overwrite: bool = False, slug: str | None = None) -> str:
    """Copy a workflow definition into the project so the run is reproducible.

    The id is already refused outside `[a-z0-9._-]` by `spec.validate`, so this
    sanitization is the same belt-and-braces E-008 asked of the state path: the
    file this writes must be reachable by the sanitized name every reader uses.

    ``slug`` scopes the snapshot to ONE run. Without it, two runs of the same
    spec share `specs/<spec-id>.json`, so creating the second with a newer spec
    either conflicts or (with --force) rewrites the first run's definition.
    """
    surrogate = spec_mod.surrogate_problem(spec)
    if surrogate:
        raise WorkflowStoreError(f"workflow spec is malformed: {surrogate}")
    name = safe_slug(slug if slug is not None else spec["id"])
    dest = os.path.join(paths(project_root)["specs"], f"{name}.json")
    with _mutation_lock(paths(project_root)["lock"]):
        if os.path.exists(dest) and not allow_overwrite:
            try:
                with open(dest, encoding="utf-8") as fh:
                    existing = json.load(fh)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise WorkflowStoreError(
                    f"workflow spec is unreadable; refusing to overwrite {dest}: {exc}"
                ) from exc
            if existing != spec:
                raise WorkflowConflictError(
                    f"workflow spec '{spec['id']}' already exists with different content"
                )
        _atomic_write(dest, json.dumps(spec, ensure_ascii=False, indent=2))
    return dest


def _expand_usable_spec(raw, project_root: str, slug: str) -> dict | None:
    """Return the expanded spec when ``raw`` has a workflow shape, else None.

    E-587: unreadable JSON already degraded to the unresolvable-spec path
    (`{}`), but valid JSON that is not an object — or an object whose
    stages/evidence/next/requires have the wrong shape — reached
    ``spec.expand`` and crashed every read and mutation surface with
    AttributeError or TypeError. Such a spec is unresolvable, exactly like an
    undecodable file: None lets ``load_spec`` try its next candidate and end at
    `{}` (the existing "spec missing" path from E-062), never a traceback.
    """
    if not isinstance(raw, dict):
        return None
    if spec_mod.surrogate_problem(raw):
        # E-594: a saved spec with a lone surrogate in any string (stage title,
        # evidence path, command argv, ...) reached UTF-8 output/subprocess and
        # raised UnicodeEncodeError instead of degrading like every other
        # unresolvable saved spec.
        return None
    # E-596: a saved spec with an explicit `"stages": null` skipped this
    # check because `raw.get("stages")` returned None, then `engine.status`
    # called len(None) and status/next/list/advisory tracebacked. An absent
    # `stages` key stays tolerated (an older shape only names the spec), but a
    # present non-list value — null included — is unresolvable like every
    # other malformed structural shape (E-587).
    if "stages" in raw:
        stages = raw.get("stages")
        if not isinstance(stages, list):
            return None
        for stage in stages:
            if not isinstance(stage, dict):
                return None
        # E-601: authored specs require every stage id to be a unique bare id
        # and reserve `end` as the edge sentinel that finishes a run. A saved
        # snapshot edited on disk skipped that rule: a stage named `end` loaded
        # and an edge to it ended the run early without ever checking that
        # stage's evidence, duplicate ids made `stage_by_id` pick an arbitrary
        # definition, and malformed/non-string ids still loaded. Treat a saved
        # snapshot with a missing, malformed, duplicate or `end` stage id as
        # unresolvable like every other malformed saved shape.
        stage_ids: set[str] = set()
        for stage in stages:
            st_id = stage.get("id")
            if not isinstance(st_id, str) or not spec_mod.valid_id(st_id):
                return None
            if st_id == "end" or st_id in stage_ids:
                return None
            stage_ids.add(st_id)
        stages_by_id = {stage["id"]: stage for stage in stages}
        # E-602: authored specs refuse malformed `requires` entries (non-string
        # or blank), self-requirements, unknown stage targets, terminal stage
        # targets and require cycles. A saved snapshot edited on disk skipped
        # that rule: `requires: ["ghost"]` or `["b"]` on stage `b` loaded and
        # then wedged `complete` forever ("requires ['ghost'] first"), and a
        # cycle left every member waiting for another member. Treat such a
        # snapshot as unresolvable like every other malformed saved shape.
        requires_graph: dict[str, list[str]] = {}
        for stage in stages:
            st_id = stage["id"]
            requires = stage.get("requires")
            if requires is None:
                requires_graph[st_id] = []
                continue
            if not isinstance(requires, list):
                return None
            for req in requires:
                if not isinstance(req, str) or not req:
                    return None
                if req == st_id or req not in stage_ids:
                    return None
                if stages_by_id[req].get("terminal") is True:
                    return None
            requires_graph[st_id] = list(requires)
        color: dict[str, int] = {}
        for start_id in stage_ids:
            if color.get(start_id):
                continue
            color[start_id] = 1
            stack = [(start_id, iter(requires_graph[start_id]))]
            while stack:
                node, deps = stack[-1]
                for req in deps:
                    mark = color.get(req, 0)
                    if mark == 1:
                        return None
                    if mark == 0:
                        color[req] = 1
                        stack.append((req, iter(requires_graph[req])))
                        break
                else:
                    color[node] = 2
                    stack.pop()
        # E-603: E-602 refused malformed, self, unknown, terminal and cyclic
        # requires but not the reachability deadlocks authored validation also
        # refuses: a start stage that requires another stage wedges its first
        # complete forever, a terminal end marker (no evidence) that requires
        # another stage silently finishes the run without checking them, and a
        # requirement reachable only THROUGH the requiring stage (b requires c
        # while c is only entered after b) deadlocks at b. Treat all three as
        # unresolvable in the saved snapshot like every other malformed shape.
        start = raw.get("start")
        if isinstance(start, str) and start in stage_ids:
            if requires_graph.get(start):
                return None
            reachable = spec_mod._reachable(raw, start)
            for stage in stages:
                if (stage.get("terminal") is True
                        and not stage.get("evidence")
                        and requires_graph.get(stage["id"])):
                    return None
            for stage in stages:
                st_id = stage["id"]
                for req in requires_graph.get(st_id, []):
                    if req not in reachable:
                        continue
                    if req not in spec_mod._reachable(raw, start, blocked=st_id):
                        return None
        # E-600: an edge target in an authored spec must name a declared stage
        # or `end`; a saved snapshot edited on disk could still point at an
        # undeclared stage, and `complete` then advanced the run into a stage
        # that does not exist (current became `ghost`, every later complete
        # refused "unknown stage"). Treat a missing, non-string, empty or
        # unknown edge target as unresolvable like every other malformed saved
        # shape.
        for stage in stages:
            evidence = stage.get("evidence")
            if evidence is not None:
                if not isinstance(evidence, dict):
                    return None
                contains = evidence.get("contains")
                if contains is not None and not (
                        isinstance(contains, list)
                        and all(isinstance(t, str) for t in contains)):
                    return None
                # E-599: authored specs refuse a malformed artifact predicate
                # (blank/non-string path, empty or duplicate `contains` token,
                # a token list past MAX_CONTAINS, `min` below 1, or `min > 1`
                # with no tokens so the matcher only checks existence). A
                # saved snapshot edited on disk skipped validation: `[""]`
                # matched every existing file, duplicates double-counted
                # toward min, trailing tokens past the bound were silently
                # dropped, and `min > 1` without tokens was never enforced.
                # Treat that snapshot as unresolvable like every other
                # malformed saved shape.
                if evidence.get("kind") == "artifact":
                    path = evidence.get("path")
                    if not isinstance(path, str) or not path.strip():
                        return None
                    if isinstance(contains, list):
                        if any(t == "" for t in contains):
                            return None
                        if len(contains) > spec_mod.MAX_CONTAINS:
                            return None
                        if len(set(contains)) != len(contains):
                            return None
                    minimum = evidence.get("min", 1)
                    if (isinstance(minimum, bool)
                            or not isinstance(minimum, int)):
                        return None
                    if minimum < 1:
                        return None
                    if (minimum > 1
                            and (not isinstance(contains, list) or not contains)):
                        return None
                argv = evidence.get("argv")
                if argv is not None and not (
                        isinstance(argv, list)
                        and all(isinstance(a, str) for a in argv)):
                    return None
                # E-593: authored specs already refuse a NUL byte in any argv
                # entry (E-580), but a saved spec edited on disk could still
                # carry one; subprocess.run then raised ValueError ("embedded
                # null byte") out of complete instead of degrading to the
                # missing-spec path every other unresolvable spec takes.
                if isinstance(argv, list) and any("\x00" in a for a in argv):
                    return None
                for key in ("min", "rc", "timeout"):
                    if key in evidence and (
                            isinstance(evidence[key], bool)
                            or not isinstance(evidence[key], int)):
                        return None
                if "retry_delay" in evidence:
                    delay = evidence["retry_delay"]
                    if (isinstance(delay, bool)
                            or not isinstance(delay, (int, float))
                            or delay < 0
                            or (isinstance(delay, float)
                                and not math.isfinite(delay))):
                        return None
            nxt = stage.get("next")
            if nxt is not None:
                if not isinstance(nxt, list):
                    return None
                if any(not isinstance(edge, dict) for edge in nxt):
                    return None
                # E-589: E-587 checked only that an edge is an object, so a
                # malformed `when` (`{"all": 5}`, a list key) still reached
                # evaluate_when/condition_keys and crashed next/complete/flag.
                for edge in nxt:
                    when = edge.get("when")
                    if when is not None and not spec_mod._valid_when(when):
                        return None
                    to = edge.get("to")
                    if (not isinstance(to, str) or not to
                            or (to != "end" and to not in stage_ids)):
                        return None
    return spec_mod.expand(raw, project_root=project_root, slug=slug)


def load_spec(project_root: str, slug: str) -> dict:
    """Read the run's spec — from the project's own copy, and only from inside it.

    Two candidates, both confined to the project root (E-062): the spec file the
    slug names, and the `spec_file` the state recorded. The slug goes through
    :func:`safe_slug` first — E-008 sanitized the state path but this one joined
    the RAW slug, so `../../../../loaded` used to read a JSON file beside the
    project and hand it to every read surface as the run's workflow definition.
    The stored path is checked, not sanitized: it is a real path the kernel wrote
    itself, so what matters is that it still resolves inside the root (an older
    tree, or a hand edit, can leave one that does not).

    Fail-open stays fail-open: an unresolvable spec is `{}`, which the callers
    already report as "no spec" — the refusal names the missing spec, and nothing
    outside the project is ever read. A non-object or malformed JSON spec is
    unresolvable too (E-587), never a crash.
    """
    base = paths(project_root)["specs"]
    root_real = root_of(project_root)
    for candidate in (os.path.join(base, f"{safe_slug(slug)}.json"),):
        if outside(root_real, candidate):
            continue
        try:
            with open(candidate, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        expanded = _expand_usable_spec(raw, project_root, slug)
        if expanded is not None:
            return expanded
    state = read_state(project_root, slug)
    spec_file = state.get("spec_file")
    if spec_file and not outside(root_real, str(spec_file)):
        try:
            with open(spec_file, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            raw = None
        if raw is not None:
            expanded = _expand_usable_spec(raw, project_root, slug)
            if expanded is not None:
                return expanded
    return {}


def read_events(project_root: str, slug: str | None = None, limit: int = 100) -> list[dict]:
    try:
        with open(paths(project_root)["events"], encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    out: list[dict] = []
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        # E-591: an event log line holding valid JSON that is not an object
        # (`[]`, `null`, `"text"`, `42`, `true`) reached `ev.get` for slug
        # filters and crashed with AttributeError; without a filter it leaked a
        # non-dict into the list[dict] result. Skip it like a malformed line,
        # and bound `limit` over the surviving events so trailing junk cannot
        # hide a real event.
        if not isinstance(ev, dict):
            continue
        if slug and canonical_run_slug(str(ev.get("slug", ""))) != canonical_run_slug(str(slug)):
            continue
        out.append(ev)
    return out[-max(1, limit):]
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
        store_mod_path = hooks / "workflow" / "store.py"
        if "E-605" not in store_mod_path.read_text(encoding="utf-8"):
            raise AssertionError("workflow store changed; update the bench control")
        store_mod_path.write_text(_OLD_STORE_SOURCE, encoding="utf-8")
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


def _snapshot_path(project: pathlib.Path, slug: str) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "specs" / f"{slug}.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _spec(sid: str = "demo") -> dict:
    return {
        "id": sid,
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _sole_terminal_payload(sid: str = "solo") -> dict:
    return {
        "id": sid, "title": "Solo", "start": "solo",
        "stages": [
            {"id": "solo", "title": "Solo", "terminal": True,
             "evidence": {"kind": "note"}},
        ],
    }


def _deadlock_payload(start_marker=..., sid: str = "x") -> dict:
    payload = {
        "id": sid, "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["c"], "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    if start_marker is ...:
        payload.pop("start", None)
    else:
        payload["start"] = start_marker
    return payload


def _start_requires_payload(start_marker=..., sid: str = "x") -> dict:
    payload = {
        "id": sid, "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "requires": ["b"], "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    if start_marker is ...:
        payload.pop("start", None)
    else:
        payload["start"] = start_marker
    return payload


def _poison_start_payloads() -> list[dict]:
    payloads = []
    for marker in (..., None, "", " a ", 5, ["a"], "ghost", "end"):
        payload = _spec("x")
        if marker is ...:
            payload.pop("start", None)
        else:
            payload["start"] = marker
        payloads.append(payload)
    end_marker = _spec("x")
    end_marker["start"] = "done"
    payloads.append(end_marker)
    return payloads


def _valid_start_payloads() -> list[dict]:
    return [_spec("x"), _sole_terminal_payload("x")]


def _poison_snapshot(project: pathlib.Path, slug: str, kind: str) -> None:
    if kind == "deadlock-missing":
        payload = _deadlock_payload(..., sid=slug)
    elif kind == "deadlock-unknown":
        payload = _deadlock_payload("ghost", sid=slug)
    elif kind == "start-requires-missing":
        payload = _start_requires_payload(..., sid=slug)
    else:
        payload = _start_requires_payload("ghost", sid=slug)
    _write_file(_snapshot_path(project, slug),
                json.dumps(payload, ensure_ascii=False))


def _not_traceback(proc) -> bool:
    return "Traceback" not in proc.stderr and "Traceback" not in proc.stdout


def _probe_load_spec_rejects_malformed_start(root):
    plugin = _plugin_for(root)
    project = _project(root, "spec it's project")
    poison = _poison_start_payloads()
    valid = _valid_start_payloads()
    script = [
        "import json, pathlib, sys",
        "sys.path.insert(0, sys.argv[1])",
        "from hooks.workflow import store",
        "root = sys.argv[2]",
        "poison = json.loads(sys.argv[3])",
        "valid = json.loads(sys.argv[4])",
        "base = pathlib.Path(store.paths(root)['specs'])",
        "base.mkdir(parents=True, exist_ok=True)",
        "out = {'poison': [], 'valid': []}",
        "for payload in poison:",
        "    (base / 'x.json').write_text(json.dumps(payload), encoding='utf-8')",
        "    out['poison'].append(store.load_spec(root, 'x') == {})",
        "for payload in valid:",
        "    (base / 'x.json').write_text(json.dumps(payload), encoding='utf-8')",
        "    out['valid'].append(store.load_spec(root, 'x').get('id') == 'x')",
        "print(json.dumps(out))",
    ]
    proc = subprocess.run(
        [sys.executable, "-c", "\n".join(script), str(plugin),
         str(project), json.dumps(poison), json.dumps(valid)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = {}
    poison_results = out.get("poison") or []
    valid_results = out.get("valid") or []
    ok = (proc.returncode == 0
          and len(poison_results) == len(poison)
          and all(poison_results)
          and len(valid_results) == len(valid)
          and all(valid_results)
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} poison={sum(poison_results)}/"
                f"{len(poison)} valid={sum(valid_results)}/{len(valid)} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_malformed_start_refused_without_writes(root):
    plugin = _plugin_for(root)
    project = _project(root, "first it's project")
    created, data = _workflow_json(
        plugin, project, "create", "--spec",
        str(_write_file(project / "spec.json", json.dumps(_spec()))),
        "--slug", "demo")
    if created.returncode != 0 or data.get("ok") is not True:
        return False, f"create failed rc={created.returncode}"
    state = _state_path(project, "demo")
    events = _events_path(project)
    details = []
    ok = True
    kinds = ("deadlock-missing", "deadlock-unknown",
             "start-requires-missing", "start-requires-unknown")
    for name in kinds:
        _poison_snapshot(project, "demo", name)
        before_state = _bytes(state)
        before_events = _bytes(events)
        for extra in ((), ("--force",)):
            argv = ["complete", "--slug", "demo", "--stage", "a"]
            if not extra:
                argv += ["--note", "ok"]
            proc, result = _workflow_json(plugin, project, *argv, *extra)
            error = str(result.get("error") or "")
            case_ok = (proc.returncode == 1 and result.get("ok") is False
                       and "spec for 'demo' is missing" in error
                       and _not_traceback(proc)
                       and _bytes(state) == before_state
                       and _bytes(events) == before_events)
            ok = ok and case_ok
            details.append(f"{name}{'force' if extra else ''}:{case_ok}")
    _write_file(_snapshot_path(project, "demo"), json.dumps(_spec()))
    first_proc, first = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "a",
        "--note", "ok")
    second_proc, second = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "b",
        "--note", "ok")
    healthy_ok = (first_proc.returncode == 0 and first.get("ok") is True
                  and first.get("current") == "b"
                  and second_proc.returncode == 0 and second.get("ok") is True
                  and second.get("status") == "completed")
    ok = ok and healthy_ok and not list(_caller(root).iterdir())
    return ok, (f"cases={details} all_refused="
                f"{all(d.endswith('True') for d in details)} "
                f"healthy={healthy_ok} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_cli_surfaces_no_traceback_and_missing_spec(root):
    plugin = _plugin_for(root)
    project = _project(root, "cli it's project")
    _write_file(project / "spec.json", json.dumps(_spec()))
    created, data = _workflow_json(
        plugin, project, "create", "--spec", str(project / "spec.json"),
        "--slug", "demo")
    if created.returncode != 0 or data.get("ok") is not True:
        return False, f"create failed rc={created.returncode}"
    _poison_snapshot(project, "demo", "deadlock-missing")
    state = _state_path(project, "demo")
    events = _events_path(project)
    before_state = _bytes(state)
    before_events = _bytes(events)
    cases = [
        ("status", ["status", "--slug", "demo"], 0, True),
        ("next", ["next", "--slug", "demo"], 0, True),
        ("list", ["list"], 0, True),
        ("history", ["history", "--slug", "demo"], 0, True),
        ("complete", ["complete", "--slug", "demo", "--stage", "a",
                      "--note", "ok"], 1, False),
        ("flag", ["flag", "--slug", "demo", "--key", "go", "--value", "yes"],
         1, False),
    ]
    details = []
    ok = True
    for name, argv, want_rc, want_ok in cases:
        proc, result = _workflow_json(plugin, project, *argv)
        case_ok = (proc.returncode == want_rc and result.get("ok") is want_ok
                   and _not_traceback(proc))
        if name == "status":
            case_ok = (case_ok and result.get("stage") is None
                       and result.get("total_stages") == 0)
        if name == "next":
            case_ok = (case_ok and result.get("stage") is None
                       and (result.get("after") or {}).get("decision") == "blocked")
        if name in ("complete", "flag"):
            case_ok = (case_ok and "spec for 'demo' is missing"
                       in str(result.get("error") or ""))
        ok = ok and case_ok
        details.append(f"{name}:{case_ok}")
    ok = (ok and _bytes(state) == before_state
          and _bytes(events) == before_events
          and not list(_caller(root).iterdir()))
    return ok, (f"cases={details} state_unchanged="
                f"{_bytes(state) == before_state} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_poisoned_primary_falls_back_to_valid_spec_file(root):
    plugin = _plugin_for(root)
    project = _project(root, "fallback it's project")
    _write_file(project / "spec.json", json.dumps(_spec()))
    created, data = _workflow_json(
        plugin, project, "create", "--spec", str(project / "spec.json"),
        "--slug", "demo")
    if created.returncode != 0 or data.get("ok") is not True:
        return False, f"create failed rc={created.returncode}"
    fallback_spec = _spec("fallback")
    fallback = _write_file(project / "fallback.json",
                           json.dumps(fallback_spec))
    state_path = _state_path(project, "demo")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state, ensure_ascii=False),
                          encoding="utf-8")
    _poison_snapshot(project, "demo", "deadlock-missing")
    proc, status = _workflow_json(plugin, project, "status", "--slug", "demo")
    fallback_used = (proc.returncode == 0 and status.get("ok") is True
                     and status.get("total_stages") == 3)
    comp, result = _workflow_json(plugin, project, "complete", "--slug",
                                  "demo", "--stage", "a", "--note", "ok")
    advanced = (comp.returncode == 0 and result.get("ok") is True
                and result.get("current") == "b")
    poisoned_fallback = _deadlock_payload(..., sid="fallback")
    _write_file(fallback, json.dumps(poisoned_fallback))
    next_proc, refused = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "b",
        "--note", "ok")
    refused_ok = (next_proc.returncode == 1 and refused.get("ok") is False
                  and "spec for 'demo' is missing"
                  in str(refused.get("error") or "")
                  and _not_traceback(next_proc))
    ok = (fallback_used and advanced and refused_ok
          and not list(_caller(root).iterdir()))
    return ok, (f"fallback_used={fallback_used} advanced={advanced} "
                f"fallback_poison_refused={refused_ok} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_valid_starts_and_healthy_sibling(root):
    plugin = _plugin_for(root)
    project = _project(root, "valid it's project")
    _write_file(project / "health.json", json.dumps(_spec("healthy")))
    h_create, hc = _workflow_json(plugin, project, "create", "--spec",
                                  str(project / "health.json"),
                                  "--slug", "healthy")
    healthy_created = h_create.returncode == 0 and hc.get("ok") is True
    h_a, ha = _workflow_json(plugin, project, "complete", "--slug", "healthy",
                             "--stage", "a", "--note", "ok")
    h_b, hb = _workflow_json(plugin, project, "complete", "--slug", "healthy",
                             "--stage", "b", "--note", "ok")
    healthy_ok = (h_a.returncode == 0 and ha.get("ok") is True
                  and ha.get("current") == "b"
                  and h_b.returncode == 0 and hb.get("status") == "completed")
    _write_file(project / "solo.json", json.dumps(_sole_terminal_payload("solo")))
    s_create, sc = _workflow_json(plugin, project, "create", "--spec",
                                  str(project / "solo.json"),
                                  "--slug", "solo")
    s_done, sd = _workflow_json(plugin, project, "complete", "--slug", "solo",
                                "--stage", "solo", "--note", "ok")
    solo_ok = (s_create.returncode == 0 and sc.get("ok") is True
               and s_done.returncode == 0 and sd.get("ok") is True
               and sd.get("status") == "completed")
    _write_file(project / "poison.json", json.dumps(_spec("poison")))
    p_create, pc = _workflow_json(plugin, project, "create", "--spec",
                                  str(project / "poison.json"),
                                  "--slug", "poison")
    p_created = p_create.returncode == 0 and pc.get("ok") is True
    _poison_snapshot(project, "poison", "start-requires-missing")
    poison_state = _state_path(project, "poison")
    before = _bytes(poison_state)
    p_comp, pr = _workflow_json(plugin, project, "complete", "--slug",
                                "poison", "--stage", "a", "--note", "ok")
    refused = (p_comp.returncode == 1 and pr.get("ok") is False
               and "spec for 'poison' is missing"
               in str(pr.get("error") or "")
               and _bytes(poison_state) == before
               and _not_traceback(p_comp))
    ok = (healthy_created and healthy_ok and solo_ok and p_created and refused
          and not list(_caller(root).iterdir()))
    return ok, (f"healthy={healthy_created and healthy_ok} solo={solo_ok} "
                f"poison_refused={refused} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_deterministic_path_free_and_audit_silent(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    spec_path_a = _write_file(project_a / "spec.json", json.dumps(_spec()))
    spec_path_b = _write_file(project_b / "spec.json", json.dumps(_spec()))
    a_create, _ = _workflow_json(plugin, project_a, "create", "--spec",
                                 str(spec_path_a), "--slug", "demo")
    b_create, _ = _workflow_json(plugin, project_b, "create", "--spec",
                                 str(spec_path_b), "--slug", "demo")
    created = a_create.returncode == 0 and b_create.returncode == 0
    _poison_snapshot(project_a, "demo", "deadlock-missing")
    _poison_snapshot(project_b, "demo", "deadlock-unknown")
    state_a = _state_path(project_a, "demo")
    state_b = _state_path(project_b, "demo")
    before_a = _bytes(state_a)
    before_b = _bytes(state_b)
    first_proc, first = _workflow_json(
        plugin, project_a, "complete", "--slug", "demo", "--stage", "a",
        "--note", "ok")
    second_proc, second = _workflow_json(
        plugin, project_a, "complete", "--slug", "demo", "--stage", "a",
        "--note", "ok")
    b_proc, b = _workflow_json(
        plugin, project_b, "complete", "--slug", "demo", "--stage", "a",
        "--note", "ok")
    err_a = str(first.get("error") or "")
    err_b = str(b.get("error") or "")
    refused = (
        created and first_proc.returncode == 1 and second_proc.returncode == 1
        and b_proc.returncode == 1
        and first.get("ok") is False and second.get("ok") is False
        and b.get("ok") is False
        and err_a == str(second.get("error") or "") == err_b
        and "spec for 'demo' is missing" in err_a
        and all(_not_traceback(p) for p in (first_proc, second_proc, b_proc))
        and _bytes(state_a) == before_a and _bytes(state_b) == before_b)
    blob = json.dumps([err_a, err_b], ensure_ascii=False)
    path_free = (str(project_a) not in blob and str(project_b) not in blob
                 and str(plugin) not in blob)
    script = _script(plugin)
    command = (f"python3 {script} --project-root {shlex.quote(str(project_a))} "
               f"complete --slug demo --stage a --note ok")
    payload = {
        "cwd": str(project_a), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": first_proc.stdout,
                          "exit_code": first_proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project_a, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    audit_ok = (hook_proc.returncode == 0 and _sys(hook_data) == ""
                and "workflow" not in str(hso.get("additionalContext") or "").lower()
                and _log_path(project_a).is_file())
    ok = (refused and path_free and audit_ok
          and not list(_caller(root).iterdir()))
    return ok, (f"refused={refused} path_free={path_free} audit={audit_ok} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


PROBES = (
    _probe_load_spec_rejects_malformed_start,
    _probe_malformed_start_refused_without_writes,
    _probe_cli_surfaces_no_traceback_and_missing_spec,
    _probe_poisoned_primary_falls_back_to_valid_spec_file,
    _probe_valid_starts_and_healthy_sibling,
    _probe_deterministic_path_free_and_audit_silent,
)

PROBE_NAMES = (
    "saved snapshots whose `start` is missing, null, blank, padded, non-string, undeclared, the `end` sentinel or a terminal end marker are unresolvable while ordinary starts and a terminal-with-evidence start still load",
    "complete refuses a snapshot with a malformed start that hid a reachability deadlock or a start-stage requirement in normal and --force modes without state or event writes while a restored valid snapshot completes both stages",
    "CLI read and mutation surfaces emit no traceback for the malformed-start snapshot, report the missing spec, and leave state unchanged",
    "a malformed-start primary snapshot falls back to the valid spec_file, and a malformed-start fallback makes the run unresolvable",
    "valid starts, a terminal-with-evidence one-stage start and a healthy sibling still work beside a malformed-start run on a spaced apostrophe root",
    "malformed-start refusals are deterministic and path-free across sibling roots while the audit hook stays silent and logs the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e605-starts-"))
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
    print("workflow_saved_start_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
