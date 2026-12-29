#!/usr/bin/env python3
"""bench_workflow_saved_spec_nul_argv_guard — does a saved spec with a NUL byte in command argv crash complete?

    python3 scripts/bench/bench_workflow_saved_spec_nul_argv_guard.py --samples docs/experiments/E-593/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_saved_spec_nul_argv_guard.py --broken   # rule-7 control

Probes:
  1. `list` and `status` survive saved specs whose command `argv` carries a NUL byte in several positions: malformed runs stay active rows with total_stages 0 and stage null while a healthy sibling shows its real stage
  2. NUL-bearing saved argv across `status`, `next`, `list`, `history`, `complete` and `flag` never traceback: reads stay ok and complete/flag refuse naming the missing spec
  3. mutations on a run whose saved spec has a NUL argv degrade to the missing-spec path: `complete` (with and without force) and `flag` refuse without touching state, `block`/`resume` lift and record normally, `history` still answers
  4. a NUL-argv slug snapshot falls back to a valid in-root `spec_file`; when both sources carry NUL argv the spec is `{}` and surfaces still degrade
  5. NUL-argv specs are deterministic and isolated across sibling roots with spaces and apostrophes: one healthy sibling completes while the malformed root refuses, with no project path leaked and empty caller cwds
  6. the session advisory stays fail-open and still describes a healthy sibling beside a NUL-argv run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-593 workflow store without the saved-spec NUL argv guard.

The metric is `workflow_saved_spec_nul_argv_guard_accuracy`.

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
    if "completed" in data and not (
            isinstance(data["completed"], list)
            and all(isinstance(v, str) for v in data["completed"])):
        return "'completed' must be a list of stage ids"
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
    stages = raw.get("stages")
    if stages is not None:
        if not isinstance(stages, list):
            return None
        for stage in stages:
            if not isinstance(stage, dict):
                return None
            evidence = stage.get("evidence")
            if evidence is not None:
                if not isinstance(evidence, dict):
                    return None
                contains = evidence.get("contains")
                if contains is not None and not (
                        isinstance(contains, list)
                        and all(isinstance(t, str) for t in contains)):
                    return None
                argv = evidence.get("argv")
                if argv is not None and not (
                        isinstance(argv, list)
                        and all(isinstance(a, str) for a in argv)):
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
            requires = stage.get("requires")
            if requires is not None and not isinstance(requires, list):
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
        store_mod = hooks / "workflow" / "store.py"
        store_text = store_mod.read_text(encoding="utf-8")
        if 'any("\\x00" in a for a in argv)' not in store_text:
            raise AssertionError("workflow store changed; update the bench control")
        store_mod.write_text(_OLD_STORE_SOURCE, encoding="utf-8")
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


def _spec_path(project: pathlib.Path, slug: str) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "specs" / f"{slug}.json"


def _spec_file(project: pathlib.Path, name: str = "spec.json") -> pathlib.Path:
    return _write_file(project / name, json.dumps(_spec(), ensure_ascii=False))


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _spec() -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _create(plugin: pathlib.Path, project: pathlib.Path, slug: str):
    spec_path = _spec_file(project, f"spec-{slug}.json")
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _not_traceback(proc) -> bool:
    return "Traceback" not in proc.stderr and "Traceback" not in proc.stdout


def _branch_spec() -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _when_payload(when) -> str:
    payload = _branch_spec()
    payload["stages"][0]["next"][0]["when"] = when
    return json.dumps(payload, ensure_ascii=False)


NUL_ARGVS = (
    ["tail", "a\x00b"],
    ["\x00"],
    ["python", "\x00", "--flag"],
    ["ok", "", "tail\x00"],
)


def _command_spec(argv) -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "command", "argv": argv},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _argv_payload(argv) -> str:
    return json.dumps(_command_spec(argv), ensure_ascii=False)


def _create_poisonable(plugin: pathlib.Path, project: pathlib.Path, slug: str):
    return _create(plugin, project, slug)


def _probe_list_and_status_survive_nul_argv_specs(root):
    plugin = _plugin_for(root)
    project = _project(root, "nul argv list project")
    payloads = [(f"bad-{i}", _argv_payload(argv))
                for i, argv in enumerate(NUL_ARGVS)]
    for slug, _payload in payloads:
        _create_poisonable(plugin, project, slug)
        _write_file(_spec_path(project, slug),
                    _argv_payload(NUL_ARGVS[int(slug.split("-")[1])]))
    _create(plugin, project, "healthy")
    list_proc, listing = _workflow_json(plugin, project, "list")
    rows = {r.get("slug"): r for r in listing.get("runs") or []}
    bad_rows = all(
        (rows.get(slug) or {}).get("status") == "active"
        and (rows.get(slug) or {}).get("corrupt") is None
        for slug, _ in payloads)
    statuses = []
    for slug, _ in payloads:
        proc, data = _workflow_json(plugin, project, "status", "--slug", slug)
        statuses.append(proc.returncode == 0 and data.get("ok") is True
                        and data.get("total_stages") == 0
                        and data.get("stage") is None
                        and _not_traceback(proc))
    good_proc, good = _workflow_json(plugin, project, "status", "--slug",
                                     "healthy")
    good_row = rows.get("healthy") or {}
    ok = (list_proc.returncode == 0 and listing.get("ok") is True
          and _not_traceback(list_proc)
          and bad_rows and all(statuses)
          and good_proc.returncode == 0 and good.get("total_stages") == 2
          and (good.get("stage") or {}).get("title") == "A"
          and good_row.get("status") == "active"
          and not list(_caller(root).iterdir()))
    return ok, (f"list_rc={list_proc.returncode} bad_rows={bad_rows} "
                f"statuses={sum(statuses)}/{len(statuses)} good="
                f"{good_proc.returncode}/{good.get('total_stages')}/"
                f"{(good.get('stage') or {}).get('title')!r}")


def _probe_nul_argv_no_tracebacks(root):
    plugin = _plugin_for(root)
    project = _project(root, "nul argv surfaces project")
    _create_poisonable(plugin, project, "demo")
    failures = []
    for argv in NUL_ARGVS:
        _write_file(_spec_path(project, "demo"), _argv_payload(argv))
        s_proc, s_data = _workflow_json(plugin, project, "status", "--slug", "demo")
        n_proc, n_data = _workflow_json(plugin, project, "next", "--slug", "demo")
        l_proc, l_data = _workflow_json(plugin, project, "list")
        h_proc, h_data = _workflow_json(plugin, project, "history", "--slug", "demo")
        c_proc, c_data = _workflow_json(plugin, project, "complete", "--slug",
                                        "demo", "--stage", "a", "--force")
        f_proc, f_data = _workflow_json(plugin, project, "flag", "--slug", "demo",
                                        "--key", "go", "--value", "yes")
        reading_ok = (s_proc.returncode == 0 and s_data.get("ok") is True
                      and s_data.get("total_stages") == 0
                      and s_data.get("stage") is None
                      and n_proc.returncode == 0 and n_data.get("ok") is True
                      and (n_data.get("after") or {}).get("decision") == "blocked"
                      and l_proc.returncode == 0 and l_data.get("ok") is True
                      and h_proc.returncode == 0 and h_data.get("ok") is True
                      and bool(h_data.get("history")))
        complete_ok = (c_proc.returncode == 1 and c_data.get("ok") is False
                       and "spec for 'demo' is missing" in str(c_data.get("error") or ""))
        flag_ok = (f_proc.returncode == 1 and f_data.get("ok") is False
                   and "spec for 'demo' is missing" in str(f_data.get("error") or ""))
        no_tb = all(_not_traceback(p) for p in
                    (s_proc, n_proc, l_proc, h_proc, c_proc, f_proc))
        if not (reading_ok and complete_ok and flag_ok and no_tb):
            failures.append(repr(argv))
    ok = not failures and not list(_caller(root).iterdir())
    return ok, f"payloads={len(NUL_ARGVS)} failures={failures!r}"


def _probe_mutations_degrade_to_missing_spec(root):
    plugin = _plugin_for(root)
    project = _project(root, "nul argv mutations project")
    _create_poisonable(plugin, project, "demo")
    _write_file(_spec_path(project, "demo"), _argv_payload(["true", "a\x00b"]))
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    before = _bytes(state_path)
    comp_proc, comp = _workflow_json(plugin, project, "complete", "--slug", "demo",
                                     "--stage", "a", "--force")
    plain_proc, plain = _workflow_json(plugin, project, "complete", "--slug", "demo",
                                       "--stage", "a")
    flag_proc, flg = _workflow_json(plugin, project, "flag", "--slug", "demo",
                                    "--key", "go", "--value", "yes")
    unchanged = _bytes(state_path) == before
    hist_proc, hist = _workflow_json(plugin, project, "history", "--slug", "demo")
    block_proc, block = _workflow_json(plugin, project, "block", "--slug", "demo",
                                       "--reason", "waiting")
    resume_proc, resume = _workflow_json(plugin, project, "resume", "--slug", "demo")
    ok = (comp_proc.returncode == 1 and comp.get("ok") is False
          and "spec for 'demo' is missing" in str(comp.get("error") or "")
          and plain_proc.returncode == 1 and plain.get("ok") is False
          and "spec for 'demo' is missing" in str(plain.get("error") or "")
          and flag_proc.returncode == 1 and flg.get("ok") is False
          and "spec for 'demo' is missing" in str(flg.get("error") or "")
          and unchanged
          and hist_proc.returncode == 0 and hist.get("ok") is True
          and bool(hist.get("history"))
          and block_proc.returncode == 0 and block.get("ok") is True
          and resume_proc.returncode == 0 and resume.get("ok") is True
          and resume.get("status") == "active"
          and all(_not_traceback(p) for p in
                  (comp_proc, plain_proc, flag_proc, hist_proc, block_proc,
                   resume_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"complete={comp_proc.returncode}/{comp.get('error')!r} "
                f"plain={plain_proc.returncode} flag={flag_proc.returncode} "
                f"unchanged={unchanged} history={hist_proc.returncode} "
                f"block={block_proc.returncode} "
                f"resume={resume_proc.returncode}/{resume.get('status')}")


def _probe_fallback_and_both_sources_malformed(root):
    plugin = _plugin_for(root)
    project = _project(root, "fallback nul argv project")
    _create_poisonable(plugin, project, "demo")
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = _write_file(project / "fallback.json",
                           json.dumps(_command_spec(["true"]),
                                      ensure_ascii=False))
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    _write_file(_spec_path(project, "demo"), _argv_payload(["true", "a\x00b"]))
    fb_proc, fb = _workflow_json(plugin, project, "status", "--slug", "demo")
    _write_file(fallback, _argv_payload(["\x00"]))
    both_proc, both = _workflow_json(plugin, project, "status", "--slug", "demo")
    comp_proc, comp = _workflow_json(plugin, project, "complete", "--slug", "demo",
                                     "--stage", "a", "--force")
    ok = (fb_proc.returncode == 0 and fb.get("ok") is True
          and fb.get("total_stages") == 2
          and (fb.get("stage") or {}).get("title") == "A"
          and both_proc.returncode == 0 and both.get("ok") is True
          and both.get("total_stages") == 0 and both.get("stage") is None
          and comp_proc.returncode == 1 and comp.get("ok") is False
          and "spec for 'demo' is missing" in str(comp.get("error") or "")
          and all(_not_traceback(p) for p in (fb_proc, both_proc, comp_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"fallback={fb_proc.returncode}/{fb.get('total_stages')}/"
                f"{(fb.get('stage') or {}).get('title')!r} "
                f"both={both_proc.returncode}/{both.get('total_stages')} "
                f"complete={comp_proc.returncode}/{comp.get('error')!r}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _create_poisonable(plugin, project_a, "alpha")
    _create_poisonable(plugin, project_b, "beta")
    _write_file(_spec_path(project_a, "alpha"), _argv_payload(["tail", "a\x00b"]))
    _write_file(_spec_path(project_b, "beta"), _argv_payload(["\x00"]))
    for project, slug in ((project_a, "alpha"), (project_b, "beta")):
        first_proc, first = _workflow_json(plugin, project, "status", "--slug", slug)
        second_proc, second = _workflow_json(plugin, project, "status", "--slug", slug)
        if (first_proc.returncode != 0 or second_proc.returncode != 0
                or first != second or first.get("ok") is not True
                or first.get("total_stages") != 0
                or str(project) in json.dumps(first)):
            return False, f"root={project.name} deterministic={first == second} first={first!r}"
    good_a = _write_file(project_a / "good.json",
                         json.dumps(_spec(), ensure_ascii=False))
    a_proc, a = _workflow_json(plugin, project_a, "create", "--spec", str(good_a),
                               "--slug", "healthy-a")
    b_proc, b = _workflow_json(plugin, project_b, "create", "--spec", str(good_a),
                               "--slug", "healthy-b")
    comp_a, ca = _workflow_json(plugin, project_a, "complete", "--slug", "healthy-a",
                                "--stage", "a", "--note", "done")
    mal_proc, mal = _workflow_json(plugin, project_b, "complete", "--slug", "beta",
                                   "--stage", "a", "--force")
    error = str(mal.get("error") or "")
    ok = (a_proc.returncode == 0 and a.get("ok") is True
          and b_proc.returncode == 0 and b.get("ok") is True
          and comp_a.returncode == 0 and ca.get("ok") is True
          and mal_proc.returncode == 1 and mal.get("ok") is False
          and error == "spec for 'beta' is missing — cannot advance"
          and str(project_a) not in error and str(project_b) not in error
          and not list(_caller(root).iterdir()))
    return ok, (f"healthy_a={comp_a.returncode}/{ca.get('ok')} "
                f"malformed={mal_proc.returncode}/{error!r}")


def _probe_advisory_and_command_free_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "advisory nul argv project")
    marker = project / "ran.marker"
    _create_poisonable(plugin, project, "bad")
    _write_file(_spec_path(project, "bad"), _argv_payload(["true", "a\x00b"]))
    _create(plugin, project, "good")
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import advisory\n"
        "print(json.dumps({'peek': advisory.peek(sys.argv[2])}))\n"
    )
    adv_proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        adv = json.loads(adv_proc.stdout)
    except ValueError:
        adv = {}
    peek = str(adv.get("peek") or "")
    script = _script(plugin)
    command = (f"python3 {script} --project-root {shlex.quote(str(project))} "
               f"complete --slug bad --stage a --force")
    proc, data = _workflow_json(plugin, project, "complete", "--slug", "bad",
                                "--stage", "a", "--force")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(data.get("error") or "")
    ok = (adv_proc.returncode == 0 and "WORKFLOW 'bad' is active" in peek
          and "WORKFLOW 'good' is active" in peek
          and "stage 1/2 'a' (A)" in peek
          and proc.returncode == 1 and data.get("ok") is False
          and "spec for 'bad' is missing" in error and "`" not in error
          and _not_traceback(proc)
          and not marker.exists()
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"adv_rc={adv_proc.returncode} peek_has_bad="
                f"{'WORKFLOW \'bad\' is active' in peek} peek={peek[:160]!r} "
                f"rc={proc.returncode} error={error!r} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_list_and_status_survive_nul_argv_specs,
    _probe_nul_argv_no_tracebacks,
    _probe_mutations_degrade_to_missing_spec,
    _probe_fallback_and_both_sources_malformed,
    _probe_deterministic_isolated,
    _probe_advisory_and_command_free_refusal,
)

PROBE_NAMES = (
    "`list` and `status` survive saved specs whose command `argv` carries a NUL byte in several positions: malformed runs stay active rows with total_stages 0 and stage null while a healthy sibling shows its real stage",
    "NUL-bearing saved argv across `status`, `next`, `list`, `history`, `complete` and `flag` never traceback: reads stay ok and complete/flag refuse naming the missing spec",
    "mutations on a run whose saved spec has a NUL argv degrade to the missing-spec path: `complete` (with and without force) and `flag` refuse without touching state, `block`/`resume` lift and record normally, `history` still answers",
    "a NUL-argv slug snapshot falls back to a valid in-root `spec_file`; when both sources carry NUL argv the spec is `{}` and surfaces still degrade",
    "NUL-argv specs are deterministic and isolated across sibling roots with spaces and apostrophes: one healthy sibling completes while the malformed root refuses, with no project path leaked and empty caller cwds",
    "the session advisory stays fail-open and still describes a healthy sibling beside a NUL-argv run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e593-saved-spec-nul-argv-"))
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
    print("workflow_saved_spec_nul_argv_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
