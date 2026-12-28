#!/usr/bin/env python3
"""bench_workflow_malformed_state_fields_guard — does a state object with wrong field types crash the kernel?

    python3 scripts/bench/bench_workflow_malformed_state_fields_guard.py --samples docs/experiments/E-588/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_malformed_state_fields_guard.py --broken   # rule-7 control

Probes:
  1. `list` marks states whose fields have wrong shapes (`completed`, `flags`, `history`, `evidence`, `current`, `status`, `blocked`, `spec_file`, `slug`) corrupt while a healthy sibling stays a normal row, and `status` refuses each naming the corrupt file without a traceback
  2. `status`, `next`, `history`, `flag`, `block`, `resume` and `complete` refuse a malformed-field state naming the corrupt file and never say "no workflow", leaving its bytes unchanged
  3. `create` refuses a malformed-field state both without and with `--force`, leaves bytes and events untouched and writes no new spec snapshot, while a sibling run creates normally
  4. `store.write_state` refuses to overwrite a malformed state and refuses to persist a malformed state, while a partial state object and explicit null `current`/`blocked` stay valid and writable
  5. malformed-field refusals are deterministic per root and isolated across sibling roots with different malformed fields, no project path leaked and empty caller cwds
  6. CLI refusals on a malformed-field state are command-free, emit no traceback, create no marker, the audit hook stays silent while logging the call, and the workflow advisory stays fail-open while still describing a healthy sibling

`--broken` copies the plugin and restores the pre-E-588 workflow store and engine without the state field shape guard.

The metric is `workflow_malformed_state_fields_guard_accuracy`.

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
    return data if isinstance(data, dict) else {}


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
    if not isinstance(data, dict):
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
    for line in lines[-max(1, limit):]:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if slug and canonical_run_slug(str(ev.get("slug", ""))) != canonical_run_slug(str(slug)):
            continue
        out.append(ev)
    return out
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
        value_text = str(raw_value).strip()
        if key_text in normalized_flags:
            if normalized_flags[key_text] == value_text:
                continue
            return _fail(
                f"branch flag '{key_text}' was given more than once with "
                f"different values (first {normalized_flags[key_text]!r}, then "
                f"{value_text!r}) — set each branch flag key once")
        normalized_flags[key_text] = value_text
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
            data = _json.load(fh)
    except (OSError, _json.JSONDecodeError, UnicodeDecodeError):
        # UnicodeDecodeError (E-009): a BINARY state file is unreadable JSON
        # too — without it the detector itself raised and the CLI tracebacks
        # instead of naming the corrupt file.
        return True
    # E-585: valid JSON that is not an object is corrupt too — read_state already
    # degrades it to {} and write_state refuses to overwrite it, so calling it
    # missing let create crash on the store guard (and status claim "no workflow").
    return not isinstance(data, dict)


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
        store_mod_path = hooks / "workflow" / "store.py"
        engine_mod_path = hooks / "workflow" / "engine.py"
        if ("state_shape_error" not in store_mod_path.read_text(encoding="utf-8")
                or "state_shape_error"
                not in engine_mod_path.read_text(encoding="utf-8")):
            raise AssertionError("workflow store/engine changed; update the bench control")
        store_mod_path.write_text(_OLD_STORE_SOURCE, encoding="utf-8")
        engine_mod_path.write_text(_OLD_ENGINE_SOURCE, encoding="utf-8")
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


def _state_path(project: pathlib.Path, slug: str = "demo") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _specs_dir(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "specs"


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


def _spec_file(project: pathlib.Path, name: str = "spec.json") -> pathlib.Path:
    return _write_file(project / name, json.dumps(_spec(), ensure_ascii=False))


def _create(plugin: pathlib.Path, project: pathlib.Path, slug: str):
    spec_path = _spec_file(project, f"spec-{slug}.json")
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _poison(project: pathlib.Path, slug: str, field: str, value) -> tuple[pathlib.Path, bytes]:
    path = _state_path(project, slug)
    data = json.loads(path.read_text(encoding="utf-8"))
    data[field] = value
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path, path.read_bytes()


def _no_tb(proc) -> bool:
    return "Traceback" not in proc.stdout and "Traceback" not in proc.stderr


MALFORMED = (
    ("completed-int", "completed", 5),
    ("completed-str", "completed", "a"),
    ("completed-int-item", "completed", [1]),
    ("flags-str", "flags", "x"),
    ("flags-list", "flags", []),
    ("history-null", "history", None),
    ("history-str", "history", "x"),
    ("evidence-str", "evidence", "x"),
    ("evidence-list", "evidence", []),
    ("evidence-witness", "evidence", {"a": "x"}),
    ("current-int", "current", 5),
    ("status-int", "status", 5),
    ("blocked-str", "blocked", "x"),
    ("spec-file-int", "spec_file", 5),
    ("slug-int", "slug", 5),
)


def _probe_list_marks_malformed_corrupt(root):
    plugin = _plugin_for(root)
    project = _project(root, "malformed fields list project")
    for slug, field, value in MALFORMED:
        _create(plugin, project, slug)
        _poison(project, slug, field, value)
    _create(plugin, project, "healthy")
    list_proc, listing = _workflow_json(plugin, project, "list")
    rows = {r.get("slug"): r for r in listing.get("runs") or []}
    bad_rows = all(
        (rows.get(slug) or {}).get("corrupt") is True
        and "unreadable" in str((rows.get(slug) or {}).get("error") or "")
        for slug, _field, _value in MALFORMED)
    statuses = []
    for slug, _field, _value in MALFORMED:
        proc, data = _workflow_json(plugin, project, "status", "--slug", slug)
        error = str(data.get("error") or "")
        statuses.append(proc.returncode == 1 and data.get("ok") is False
                        and "corrupt" in error and f"{slug}.state.json" in error
                        and "no workflow" not in error and _no_tb(proc))
    healthy_row = rows.get("healthy") or {}
    ok = (list_proc.returncode == 0 and listing.get("ok") is True
          and _no_tb(list_proc)
          and bad_rows and all(statuses)
          and healthy_row.get("corrupt") is None
          and healthy_row.get("status") == "active"
          and not list(_caller(root).iterdir()))
    return ok, (f"list_rc={list_proc.returncode} bad_rows={bad_rows} "
                f"statuses={sum(statuses)}/{len(statuses)} "
                f"healthy={healthy_row.get('status')!r}/{healthy_row.get('corrupt')!r}")


def _probe_commands_refuse_naming_corrupt_file(root):
    plugin = _plugin_for(root)
    project = _project(root, "commands malformed fields project")
    _create(plugin, project, "bad")
    path, before = _poison(project, "bad", "completed", 5)
    commands = [
        ("status", "--slug", "bad"),
        ("next", "--slug", "bad"),
        ("history", "--slug", "bad"),
        ("flag", "--slug", "bad", "--key", "k", "--value", "v"),
        ("block", "--slug", "bad", "--reason", "why"),
        ("resume", "--slug", "bad"),
        ("complete", "--slug", "bad", "--stage", "a"),
    ]
    results = []
    for command in commands:
        proc, data = _workflow_json(plugin, project, *command)
        error = str(data.get("error") or "")
        results.append((command[0], proc.returncode, data.get("ok") is False,
                        "corrupt" in error, "bad.state.json" in error,
                        "no workflow" not in error, _no_tb(proc)))
    ok = (all(r[1] == 1 and r[2] and r[3] and r[4] and r[5] and r[6]
              for r in results)
          and path.read_bytes() == before
          and not list(_caller(root).iterdir()))
    return ok, f"commands={results} bytes_same={path.read_bytes() == before}"


def _probe_create_refuses_even_with_force(root):
    plugin = _plugin_for(root)
    project = _project(root, "create malformed fields project")
    _create(plugin, project, "alpha")
    path, before = _poison(project, "alpha", "history", None)
    spec_snapshot = _specs_dir(project) / "alpha.json"
    before_spec = spec_snapshot.read_bytes()
    spec_path = _spec_file(project, "new-spec.json")
    events_before = _bytes(_events_path(project))
    attempts = []
    for extra in ((), ("--force",)):
        proc, data = _workflow_json(
            plugin, project, "create", "--spec", str(spec_path),
            "--slug", "alpha", *extra)
        error = str(data.get("error") or "")
        attempts.append((extra, proc.returncode, data.get("ok") is False,
                         "corrupt" in error, "alpha.state.json" in error,
                         _no_tb(proc)))
    after_refusals_events = _bytes(_events_path(project))
    good_proc, good = _workflow_json(
        plugin, project, "create", "--spec", str(spec_path), "--slug", "good")
    ok = (all(a[1] == 1 and a[2] and a[3] and a[4] and a[5] for a in attempts)
          and path.read_bytes() == before
          and spec_snapshot.read_bytes() == before_spec
          and after_refusals_events == events_before
          and good_proc.returncode == 0 and good.get("ok") is True
          and (_specs_dir(project) / "good.json").is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"attempts={attempts} bytes_same={path.read_bytes() == before} "
                f"spec_same={spec_snapshot.read_bytes() == before_spec} "
                f"events_same={after_refusals_events == events_before} "
                f"good={good_proc.returncode}")


def _probe_write_state_guard_and_partial_valid(root):
    plugin = _plugin_for(root)
    project = _project(root, "store malformed fields project")
    _create(plugin, project, "corrupt")
    corrupt_path, corrupt_before = _poison(project, "corrupt", "flags", "x")
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import engine, store\n"
        "root = sys.argv[2]\n"
        "out = {'corrupt_flag': engine.state_is_corrupt(root, 'corrupt')}\n"
        "try:\n"
        "    store.write_state(root, 'corrupt', {'slug': 'corrupt', "
        "'status': 'active'})\n"
        "    out['blocked'] = False\n"
        "    out['error'] = ''\n"
        "except Exception as exc:\n"
        "    out['blocked'] = True\n"
        "    out['error'] = f'{type(exc).__name__}: {exc}'\n"
        "store.write_state(root, 'partial', {'slug': 'partial'})\n"
        "out['partial'] = store.read_state(root, 'partial').get('slug')\n"
        "store.write_state(root, 'partial', {'slug': 'partial', "
        "'current': None, 'blocked': None}, allow_overwrite=True)\n"
        "out['partial_corrupt'] = engine.state_is_corrupt(root, 'partial')\n"
        "try:\n"
        "    store.write_state(root, 'partial', {'slug': 'partial', "
        "'history': None}, allow_overwrite=True)\n"
        "    out['bad_write_blocked'] = False\n"
        "    out['bad_write_error'] = ''\n"
        "except Exception as exc:\n"
        "    out['bad_write_blocked'] = True\n"
        "    out['bad_write_error'] = f'{type(exc).__name__}: {exc}'\n"
        "print(json.dumps(out))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = {}
    ok = (proc.returncode == 0 and out.get("corrupt_flag") is True
          and out.get("blocked") is True
          and "corrupt" in str(out.get("error") or "")
          and out.get("partial") == "partial"
          and out.get("partial_corrupt") is False
          and out.get("bad_write_blocked") is True
          and "corrupt" in str(out.get("bad_write_error") or "")
          and corrupt_path.read_bytes() == corrupt_before
          and not list(_caller(root).iterdir()))
    return ok, f"rc={proc.returncode} out={out!r}"


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _create(plugin, project_a, "alpha")
    _create(plugin, project_b, "beta")
    _poison(project_a, "alpha", "completed", 5)
    _poison(project_b, "beta", "evidence", "x")
    errors = []
    for project, slug in ((project_a, "alpha"), (project_b, "beta")):
        first_proc, first = _workflow_json(plugin, project, "status", "--slug", slug)
        second_proc, second = _workflow_json(plugin, project, "status", "--slug", slug)
        error = str(first.get("error") or "")
        if (first_proc.returncode != 1 or second_proc.returncode != 1
                or error != str(second.get("error") or "")
                or "corrupt" not in error or str(project) in error):
            return False, (f"root={project.name} deterministic="
                           f"{error == str(second.get('error') or '')} "
                           f"error={error!r}")
        errors.append(error)
    ok = ("alpha.state.json" in errors[0] and "beta.state.json" in errors[1]
          and errors[0] != errors[1]
          and not list(_caller(root).iterdir()))
    return ok, f"isolated={errors[0] != errors[1]} errors={errors!r}"


def _probe_command_free_advisory_and_healthy_sibling(root):
    plugin = _plugin_for(root)
    project = _project(root, "advisory malformed fields project")
    marker = project / "ran.marker"
    _create(plugin, project, "bad")
    _poison(project, "bad", "completed", 5)
    _create(plugin, project, "good")
    list_proc, listing = _workflow_json(plugin, project, "list")
    status_proc, status = _workflow_json(
        plugin, project, "complete", "--slug", "bad", "--stage", "a", "--force")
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
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": status_proc.stdout,
                          "exit_code": status_proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(status.get("error") or "")
    ok = (list_proc.returncode == 0 and listing.get("ok") is True
          and status_proc.returncode == 1 and status.get("ok") is False
          and "corrupt" in error and "`" not in error and _no_tb(status_proc)
          and adv_proc.returncode == 0
          and "WORKFLOW 'good' is active" in peek
          and "WORKFLOW 'bad'" not in peek
          and not marker.exists()
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"list={list_proc.returncode} status={status_proc.returncode} "
                f"error={error!r} adv_rc={adv_proc.returncode} "
                f"peek_good={'WORKFLOW \'good\' is active' in peek} "
                f"peek={peek[:100]!r} marker={marker.exists()} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_list_marks_malformed_corrupt,
    _probe_commands_refuse_naming_corrupt_file,
    _probe_create_refuses_even_with_force,
    _probe_write_state_guard_and_partial_valid,
    _probe_deterministic_isolated,
    _probe_command_free_advisory_and_healthy_sibling,
)

PROBE_NAMES = (
    "`list` marks states whose fields have wrong shapes (`completed`, `flags`, `history`, `evidence`, `current`, `status`, `blocked`, `spec_file`, `slug`) corrupt while a healthy sibling stays a normal row, and `status` refuses each naming the corrupt file without a traceback",
    "`status`, `next`, `history`, `flag`, `block`, `resume` and `complete` refuse a malformed-field state naming the corrupt file and never say \"no workflow\", leaving its bytes unchanged",
    "`create` refuses a malformed-field state both without and with `--force`, leaves bytes and events untouched and writes no new spec snapshot, while a sibling run creates normally",
    "`store.write_state` refuses to overwrite a malformed state and refuses to persist a malformed state, while a partial state object and explicit null `current`/`blocked` stay valid and writable",
    "malformed-field refusals are deterministic per root and isolated across sibling roots with different malformed fields, no project path leaked and empty caller cwds",
    "CLI refusals on a malformed-field state are command-free, emit no traceback, create no marker, the audit hook stays silent while logging the call, and the workflow advisory stays fail-open while still describing a healthy sibling",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e588-malformed-state-"))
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
    print("workflow_malformed_state_fields_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
