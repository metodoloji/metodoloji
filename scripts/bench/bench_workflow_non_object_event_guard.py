#!/usr/bin/env python3
"""bench_workflow_non_object_event_guard — do non-object JSON lines in events.jsonl crash read_events?

    python3 scripts/bench/bench_workflow_non_object_event_guard.py --samples docs/experiments/E-591/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_non_object_event_guard.py --broken   # rule-7 control

Probes:
  1. `read_events` skips valid-JSON non-object lines (`[]`, `null`, `"text"`, `42`, `true`) and returns only event dicts with the real events preserved
  2. slug-filtered `read_events` survives mixed malformed lines, preserves canonical `S-001`/`S-1` identity and filters other slugs without an AttributeError
  3. invalid JSON, blank lines and non-object lines mixed with real events still return the real events; an only-non-object or binary event log returns empty
  4. `limit` binds over surviving events, so trailing non-object or invalid lines never hide a real event, while the ordinary limit over valid rows is unchanged
  5. event reads are deterministic and isolated across sibling roots with spaces and apostrophes, with no project path leaked and empty caller cwds
  6. a poisoned event log does not break CLI create/complete/status/list, mutations still append a readable event dict, and read_events returns only dicts

`--broken` copies the plugin and restores the pre-E-591 workflow store without the event object guard.

The metric is `workflow_non_object_event_guard_accuracy`.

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
        if "isinstance(ev, dict)" not in store_text:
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


def _state_path(project: pathlib.Path, slug: str = "demo") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _min_spec(contains, minimum: int) -> dict:
    ev = {"kind": "artifact", "path": "log.md", "min": minimum}
    if contains is not None:
        ev["contains"] = contains
    return {
        "id": "min-demo",
        "title": "Min demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": ev,
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _spec_file(project: pathlib.Path, name: str, spec: dict) -> pathlib.Path:
    return _write_file(project / name, json.dumps(spec, ensure_ascii=False))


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
    spec_path = _write_file(project / f"spec-{slug}.json",
                            json.dumps(_spec(), ensure_ascii=False))
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


NON_OBJECT_LINES = ("[]", "null", '"text"', "42", "true")


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _read_events(plugin: pathlib.Path, root: pathlib.Path, project: pathlib.Path, *args):
    payload = {"slug": args[0] if args else None,
               "limit": int(args[1]) if len(args) > 1 else 100}
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import store\n"
        "call_args = json.loads(sys.argv[3])\n"
        "try:\n"
        "    rows = store.read_events(sys.argv[2], slug=call_args['slug'],"
        " limit=call_args['limit'])\n"
        "    print(json.dumps({'ok': True, 'rows': rows}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'ok': False, 'error':"
        " f'{type(exc).__name__}: {exc}'}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin), str(project),
         json.dumps(payload, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return proc, data


def _seed_events(project: pathlib.Path, *lines: str) -> pathlib.Path:
    path = _events_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _event_line(slug: str, event: str = "state") -> str:
    return json.dumps({"ts": 1.0, "event": event, "slug": slug,
                       "status": "active", "current": "a", "completed": []})


def _probe_read_events_skips_non_object_lines(root):
    plugin = _plugin_for(root)
    project = _project(root, "non-object events project")
    _create(plugin, project, "demo")
    events = _events_path(project)
    original = events.read_text(encoding="utf-8") if events.is_file() else ""
    events.write_text(
        "\n".join(NON_OBJECT_LINES) + "\n" + original +
        "\n".join(NON_OBJECT_LINES) + "\n", encoding="utf-8")
    proc, data = _read_events(plugin, root, project)
    rows = data.get("rows")
    ok = (proc.returncode == 0 and data.get("ok") is True
          and isinstance(rows, list) and len(rows) == 1
          and all(isinstance(row, dict) for row in rows)
          and rows[0].get("slug") == "demo"
          and "Traceback" not in proc.stderr
          and not list(_caller(root).iterdir()))
    return ok, f"rc={proc.returncode} data={data!r} err={proc.stderr[:80]!r}"


def _probe_slug_filter_preserves_identity(root):
    plugin = _plugin_for(root)
    project = _project(root, "slug events project")
    _create(plugin, project, "S-001")
    _seed_events(
        project,
        _event_line("S-1", "state"), "[]", _event_line("other"),
        "null", _event_line("S-001", "state"), '"text"',
        _event_line("other", "state"), "42", _event_line("S-1", "state"),
    )
    p1, d1 = _read_events(plugin, root, project, "S-001")
    p2, d2 = _read_events(plugin, root, project, "S-1")
    p3, d3 = _read_events(plugin, root, project, "other")
    p4, d4 = _read_events(plugin, root, project, "ghost")
    r1, r2, r3 = d1.get("rows"), d2.get("rows"), d3.get("rows")
    ok = (all(p.returncode == 0 and d.get("ok") is True
              for p, d in ((p1, d1), (p2, d2), (p3, d3), (p4, d4)))
          and isinstance(r1, list) and len(r1) == 3
          and [r["slug"] for r in r1] == ["S-1", "S-001", "S-1"]
          and r2 == r1
          and isinstance(r3, list) and [r["slug"] for r in r3] == ["other", "other"]
          and d4.get("rows") == []
          and all(isinstance(r, dict) for r in (r1 or []) + (r3 or []))
          and all("Traceback" not in p.stderr for p in (p1, p2, p3, p4))
          and not list(_caller(root).iterdir()))
    return ok, (f"s1={r1!r} s1_eq={r2 == r1} other={r3!r} "
                f"ghost={d4.get('rows')!r} errors={[d.get('error') for d in (d1,d2,d3,d4)]!r}")


def _probe_corrupt_log_shapes(root):
    plugin = _plugin_for(root)
    project = _project(root, "corrupt log shapes project")
    _seed_events(
        project,
        "", "[]", "{not json", _event_line("demo"), "null", "42", '"x"',
    )
    proc, data = _read_events(plugin, root, project)
    rows = data.get("rows")
    only_non_object = _project(root, "only non-object events project")
    _seed_events(only_non_object, *NON_OBJECT_LINES)
    p2, d2 = _read_events(plugin, root, only_non_object)
    binary = _project(root, "binary events project")
    b_path = _events_path(binary)
    b_path.parent.mkdir(parents=True, exist_ok=True)
    b_path.write_bytes(b"\xff\xfe\x00\x00")
    p3, d3 = _read_events(plugin, root, binary)
    ok = (proc.returncode == 0 and data.get("ok") is True
          and isinstance(rows, list) and len(rows) == 1
          and rows[0].get("slug") == "demo"
          and p2.returncode == 0 and d2.get("ok") is True
          and d2.get("rows") == []
          and p3.returncode == 0 and d3.get("ok") is True
          and d3.get("rows") == []
          and all("Traceback" not in p.stderr for p in (proc, p2, p3))
          and not list(_caller(root).iterdir()))
    return ok, (f"mixed={rows!r} only_non_object={d2.get('rows')!r} "
                f"binary={d3.get('rows')!r} errors="
                f"{[data.get('error'), d2.get('error'), d3.get('error')]!r}")


def _probe_limit_binds_over_surviving_events(root):
    plugin = _plugin_for(root)
    project = _project(root, "limit events project")
    _seed_events(
        project,
        _event_line("run-1", "one"), _event_line("run-2", "two"),
        _event_line("run-3", "three"), "[]", "null", "{not json", '"text"',
    )
    p1, d1 = _read_events(plugin, root, project, None, 2)
    p2, d2 = _read_events(plugin, root, project, None, 1)
    p3, d3 = _read_events(plugin, root, project, "run-1", 1)
    p4, d4 = _read_events(plugin, root, project, None, 5)
    r1, r2, r3, r4 = (d1.get("rows"), d2.get("rows"), d3.get("rows"),
                      d4.get("rows"))
    ok = (all(p.returncode == 0 and d.get("ok") is True
              for p, d in ((p1, d1), (p2, d2), (p3, d3), (p4, d4)))
          and isinstance(r1, list) and [r["slug"] for r in r1] == ["run-2", "run-3"]
          and isinstance(r2, list) and [r["slug"] for r in r2] == ["run-3"]
          and isinstance(r3, list) and [r["slug"] for r in r3] == ["run-1"]
          and isinstance(r4, list) and [r["slug"] for r in r4] == ["run-1", "run-2", "run-3"]
          and all("Traceback" not in p.stderr for p in (p1, p2, p3, p4))
          and not list(_caller(root).iterdir()))
    return ok, (f"limit2={r1!r} limit1={r2!r} slug_limit1={r3!r} "
                f"limit5={r4!r}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _seed_events(project_a, _event_line("alpha"), "[]", "null",
                 _event_line("alpha", "state"))
    _seed_events(project_b, _event_line("beta"), '"x"', "42",
                 _event_line("beta", "state"))
    results = []
    for project, slug, other in ((project_a, "alpha", "beta"),
                                 (project_b, "beta", "alpha")):
        proc1, data1 = _read_events(plugin, root, project, slug)
        proc2, data2 = _read_events(plugin, root, project, slug)
        rows = data1.get("rows")
        if (proc1.returncode != 0 or proc2.returncode != 0
                or data1.get("ok") is not True or data1 != data2
                or not isinstance(rows, list) or len(rows) != 2
                or any(row.get("slug") != slug for row in rows)
                or str(project) in json.dumps(rows)
                or str(other) in json.dumps(rows)):
            return False, (f"root={project.name} deterministic={data1 == data2} "
                           f"data={data1!r}")
        results.append(rows)
    ok = not list(_caller(root).iterdir())
    return ok, f"isolated={results[0] != results[1]} caller_empty={ok}"


def _probe_cli_survives_poisoned_events(root):
    plugin = _plugin_for(root)
    project = _project(root, "poisoned cli events project")
    spec_path = _write_file(project / "spec.json",
                            json.dumps(_spec(), ensure_ascii=False))
    events = _events_path(project)
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_text("[]\nnull\n{not json\n\"text\"\n", encoding="utf-8")
    create_proc, created = _workflow_json(plugin, project, "create", "--spec",
                                         str(spec_path), "--slug", "demo")
    complete_proc, completed = _workflow_json(plugin, project, "complete",
                                              "--slug", "demo", "--stage", "a",
                                              "--note", "done")
    status_proc, status = _workflow_json(plugin, project, "status", "--slug", "demo")
    list_proc, listing = _workflow_json(plugin, project, "list")
    read_proc, read = _read_events(plugin, root, project, "demo")
    rows = read.get("rows")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and complete_proc.returncode == 0 and completed.get("ok") is True
          and status_proc.returncode == 0 and status.get("ok") is True
          and list_proc.returncode == 0 and listing.get("ok") is True
          and read_proc.returncode == 0 and read.get("ok") is True
          and isinstance(rows, list)
          and all(isinstance(row, dict) for row in rows)
          and len(rows) >= 2 and {row.get("slug") for row in rows} == {"demo"}
          and all("Traceback" not in p.stderr for p in
                  (create_proc, complete_proc, status_proc, list_proc, read_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"create={create_proc.returncode} complete={complete_proc.returncode} "
                f"status={status_proc.returncode} list={list_proc.returncode} "
                f"read={read_proc.returncode} rows={len(rows) if isinstance(rows, list) else rows!r}")


PROBES = (
    _probe_read_events_skips_non_object_lines,
    _probe_slug_filter_preserves_identity,
    _probe_corrupt_log_shapes,
    _probe_limit_binds_over_surviving_events,
    _probe_deterministic_isolated,
    _probe_cli_survives_poisoned_events,
)

PROBE_NAMES = (
    "`read_events` skips valid-JSON non-object lines (`[]`, `null`, `\"text\"`, `42`, `true`) and returns only event dicts with the real events preserved",
    "slug-filtered `read_events` survives mixed malformed lines, preserves canonical `S-001`/`S-1` identity and filters other slugs without an AttributeError",
    "invalid JSON, blank lines and non-object lines mixed with real events still return the real events; an only-non-object or binary event log returns empty",
    "`limit` binds over surviving events, so trailing non-object or invalid lines never hide a real event, while the ordinary limit over valid rows is unchanged",
    "event reads are deterministic and isolated across sibling roots with spaces and apostrophes, with no project path leaked and empty caller cwds",
    "a poisoned event log does not break CLI create/complete/status/list, mutations still append a readable event dict, and read_events returns only dicts",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e591-non-object-event-"))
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
    print("workflow_non_object_event_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
