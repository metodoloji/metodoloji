#!/usr/bin/env python3
"""bench_workflow_malformed_spec_guard — does a non-object or malformed spec crash the kernel?

    python3 scripts/bench/bench_workflow_malformed_spec_guard.py --samples docs/experiments/E-587/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_malformed_spec_guard.py --broken   # rule-7 control

Probes:
  1. `list` and `status` survive saved specs holding `[]`, `null`, `"text"`, `42` and `true`: malformed runs stay active rows with total_stages 0 and stage null while a healthy sibling shows its real stage
  2. malformed structural fields (stages, evidence, next edges, requires, contains, argv, min, rc) across `status`, `next`, `list`, `history` and `complete` never traceback: reads stay ok and complete refuses naming the missing spec
  3. mutations on a run whose saved spec is `[]` degrade to the existing missing-spec path: `complete` and `flag` refuse without touching state, `block`/`resume` lift and record normally, `history` still answers
  4. a malformed slug snapshot falls back to a valid in-root `spec_file`; when both sources are malformed the spec is `{}` and surfaces still degrade
  5. malformed specs are deterministic and isolated across sibling roots with spaces and apostrophes: one healthy sibling completes while the malformed root refuses, with no project path leaked and empty caller cwds
  6. the session advisory stays fail-open and still describes a healthy sibling beside a malformed run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-587 workflow store without the spec shape guard.

The metric is `workflow_malformed_spec_guard_accuracy`.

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
    outside the project is ever read.
    """
    base = paths(project_root)["specs"]
    root_real = root_of(project_root)
    for candidate in (os.path.join(base, f"{safe_slug(slug)}.json"),):
        if outside(root_real, candidate):
            continue
        try:
            with open(candidate, encoding="utf-8") as fh:
                return spec_mod.expand(json.load(fh), project_root=project_root,
                                       slug=slug)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
    state = read_state(project_root, slug)
    spec_file = state.get("spec_file")
    if spec_file and not outside(root_real, str(spec_file)):
        try:
            with open(spec_file, encoding="utf-8") as fh:
                return spec_mod.expand(json.load(fh), project_root=project_root,
                                       slug=slug)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            pass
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
        if "_expand_usable_spec" not in store_text:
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


def _probe_list_and_status_survive_non_object_specs(root):
    plugin = _plugin_for(root)
    project = _project(root, "non object spec project")
    payloads = [("bad-array", "[]"), ("bad-null", "null"),
                ("bad-string", '"text"'), ("bad-number", "42"),
                ("bad-bool", "true")]
    for slug, payload in payloads:
        _create(plugin, project, slug)
        _write_file(_spec_path(project, slug), payload)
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
                f"statuses={statuses} good={good_proc.returncode}/"
                f"{good.get('total_stages')}/{(good.get('stage') or {}).get('title')!r}")


def _probe_malformed_structural_fields_no_tracebacks(root):
    plugin = _plugin_for(root)
    project = _project(root, "malformed structure project")
    _create(plugin, project, "demo")
    payloads = [
        '{"stages": "x"}', '{"stages": [1]}', '{"stages": 5}',
        '{"stages": [{"id": "a", "evidence": "x"}]}',
        '{"stages": [{"id": "a", "next": "x"}]}',
        '{"stages": [{"id": "a", "next": [1]}]}',
        '{"stages": [{"id": "a", "requires": "b"}]}',
        '{"stages": [{"id": "a", "evidence": {"kind": "artifact", "contains": 5}}]}',
        '{"stages": [{"id": "a", "evidence": {"kind": "command", "argv": "true"}}]}',
        '{"stages": [{"id": "a", "evidence": {"kind": "command", "argv": ["true"], "rc": "x"}}]}',
    ]
    failures = []
    for payload in payloads:
        _write_file(_spec_path(project, "demo"), payload)
        s_proc, s_data = _workflow_json(plugin, project, "status", "--slug", "demo")
        n_proc, n_data = _workflow_json(plugin, project, "next", "--slug", "demo")
        l_proc, l_data = _workflow_json(plugin, project, "list")
        h_proc, h_data = _workflow_json(plugin, project, "history", "--slug", "demo")
        c_proc, c_data = _workflow_json(plugin, project, "complete", "--slug",
                                        "demo", "--stage", "a", "--force")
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
        no_tb = all(_not_traceback(p) for p in (s_proc, n_proc, l_proc, h_proc, c_proc))
        if not (reading_ok and complete_ok and no_tb):
            failures.append(payload)
    ok = not failures and not list(_caller(root).iterdir())
    return ok, f"payloads={len(payloads)} failures={failures!r}"


def _probe_mutations_degrade_to_missing_spec(root):
    plugin = _plugin_for(root)
    project = _project(root, "mutations missing spec project")
    _create(plugin, project, "demo")
    _write_file(_spec_path(project, "demo"), "[]")
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    before = _bytes(state_path)
    comp_proc, comp = _workflow_json(plugin, project, "complete", "--slug", "demo",
                                     "--stage", "a", "--force")
    flag_proc, flg = _workflow_json(plugin, project, "flag", "--slug", "demo",
                                    "--key", "k", "--value", "v")
    unchanged = _bytes(state_path) == before
    hist_proc, hist = _workflow_json(plugin, project, "history", "--slug", "demo")
    block_proc, block = _workflow_json(plugin, project, "block", "--slug", "demo",
                                       "--reason", "waiting")
    resume_proc, resume = _workflow_json(plugin, project, "resume", "--slug", "demo")
    ok = (comp_proc.returncode == 1 and comp.get("ok") is False
          and "spec for 'demo' is missing" in str(comp.get("error") or "")
          and flag_proc.returncode == 1 and flg.get("ok") is False
          and "spec for 'demo' is missing" in str(flg.get("error") or "")
          and unchanged
          and hist_proc.returncode == 0 and hist.get("ok") is True
          and bool(hist.get("history"))
          and block_proc.returncode == 0 and block.get("ok") is True
          and resume_proc.returncode == 0 and resume.get("ok") is True
          and resume.get("status") == "active"
          and all(_not_traceback(p) for p in
                  (comp_proc, flag_proc, hist_proc, block_proc, resume_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"complete={comp_proc.returncode}/{comp.get('error')!r} "
                f"flag={flag_proc.returncode} unchanged={unchanged} "
                f"history={hist_proc.returncode} block={block_proc.returncode} "
                f"resume={resume_proc.returncode}/{resume.get('status')}")


def _probe_fallback_and_both_sources_malformed(root):
    plugin = _plugin_for(root)
    project = _project(root, "fallback spec project")
    _create(plugin, project, "demo")
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = _write_file(project / "fallback.json",
                           json.dumps(_spec(), ensure_ascii=False))
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    _write_file(_spec_path(project, "demo"), "[]")
    fb_proc, fb = _workflow_json(plugin, project, "status", "--slug", "demo")
    _write_file(fallback, '{"stages": [1]}')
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
    _create(plugin, project_a, "alpha")
    _create(plugin, project_b, "beta")
    _write_file(_spec_path(project_a, "alpha"), "[]")
    _write_file(_spec_path(project_b, "beta"), '{"stages": [1]}')
    for project, slug in ((project_a, "alpha"), (project_b, "beta")):
        first_proc, first = _workflow_json(plugin, project, "status", "--slug", slug)
        second_proc, second = _workflow_json(plugin, project, "status", "--slug", slug)
        if (first_proc.returncode != 0 or second_proc.returncode != 0
                or first != second or first.get("ok") is not True
                or first.get("total_stages") != 0):
            return False, f"root={project.name} deterministic={first == second} first={first!r}"
    good_a = _write_file(project_a / "good.json",
                         json.dumps({"id": "good", "title": "Good", "start": "a",
                                     "stages": [{"id": "a", "title": "A",
                                                 "evidence": {"kind": "note"},
                                                 "next": [{"to": "done"}]},
                                                {"id": "done", "title": "Done",
                                                 "terminal": True}]}))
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
    project = _project(root, "advisory spec project")
    marker = project / "ran.marker"
    _create(plugin, project, "bad")
    _write_file(_spec_path(project, "bad"), "[]")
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
    spec_bad = _spec_path(project, "bad")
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
                f"{'WORKFLOW \'bad\' is active' in peek} peek={peek[:140]!r} "
                f"rc={proc.returncode} error={error!r} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_list_and_status_survive_non_object_specs,
    _probe_malformed_structural_fields_no_tracebacks,
    _probe_mutations_degrade_to_missing_spec,
    _probe_fallback_and_both_sources_malformed,
    _probe_deterministic_isolated,
    _probe_advisory_and_command_free_refusal,
)

PROBE_NAMES = (
    "`list` and `status` survive saved specs holding `[]`, `null`, `\"text\"`, `42` and `true`: malformed runs stay active rows with total_stages 0 and stage null while a healthy sibling shows its real stage",
    "malformed structural fields (stages, evidence, next edges, requires, contains, argv, min, rc) across `status`, `next`, `list`, `history` and `complete` never traceback: reads stay ok and complete refuses naming the missing spec",
    "mutations on a run whose saved spec is `[]` degrade to the existing missing-spec path: `complete` and `flag` refuse without touching state, `block`/`resume` lift and record normally, `history` still answers",
    "a malformed slug snapshot falls back to a valid in-root `spec_file`; when both sources are malformed the spec is `{}` and surfaces still degrade",
    "malformed specs are deterministic and isolated across sibling roots with spaces and apostrophes: one healthy sibling completes while the malformed root refuses, with no project path leaked and empty caller cwds",
    "the session advisory stays fail-open and still describes a healthy sibling beside a malformed run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e587-malformed-spec-"))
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
    print("workflow_malformed_spec_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
