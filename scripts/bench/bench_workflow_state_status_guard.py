#!/usr/bin/env python3
"""bench_workflow_state_status_guard — can a state with an invented status bypass the lifecycle?

    python3 scripts/bench/bench_workflow_state_status_guard.py --samples docs/experiments/E-612/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_state_status_guard.py --broken   # rule-7 control

Probes:
  1. `list` marks states whose `status` is an invented, blank, uppercase, padded or newline string corrupt while states with active/blocked/completed or missing status stay normal rows, and `status` refuses each unknown status naming the corrupt file
  2. `status`, `next`, `history`, `flag`, `block`, `resume` and `complete` refuse an unknown-status state naming the corrupt file and never say "no workflow", leaving its bytes and events unchanged
  3. `create` refuses an unknown-status state both without and with `--force`, leaves bytes and events untouched and writes no new spec snapshot, while a sibling run creates normally
  4. `store.write_state` refuses to overwrite an unknown-status state and refuses to persist one, `resume` never silently lifts it to active, while active/blocked/completed and missing status stay valid and writable
  5. unknown-status refusals are deterministic per root and isolated across sibling roots with different invented statuses, no project path leaked and empty caller cwds
  6. CLI refusals on an unknown-status state are command-free, emit no traceback, create no marker, the audit hook stays silent while logging the call, and the workflow advisory stays fail-open while naming a healthy sibling

`--broken` copies the plugin and restores the pre-E-612 workflow store module that accepted arbitrary unknown `status` strings in state.

The metric is `workflow_state_status_guard_accuracy`.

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

_OLD_STORE_SOURCE = '"""Workflow state store — self-contained, atomic, event-sourced.\n\nThe kernel owns its storage so it does not depend on any legacy subsystem:\none JSON state file per run, one append-only event log per project, an\nexclusive advisory lock around every mutation, and atomic replace on write.\nReads of missing or corrupt state degrade to "empty"; a failed mutation lock\nis an error and never grants permission to write without serialization.\n\nLayout (project-relative)::\n\n    .metodoloji/workflow/\n        specs/<slug>.json      # the workflow definition, versioned with the project\n        <slug>.state.json      # current run state (single source of truth)\n        events.jsonl           # append-only audit of every transition\n        workflow.lock          # cross-process advisory lock (mutations fail closed)\n"""\n\nfrom __future__ import annotations\n\nimport hashlib\nimport json\nimport math\nimport os\nimport re\nimport tempfile\nimport threading\nimport time\nfrom contextlib import contextmanager\n\nfrom . import spec as spec_mod\nfrom .paths import outside, root_of\n\n_DEFAULT_DIR = os.path.join(".metodoloji", "workflow")\n\n\nclass WorkflowStoreError(RuntimeError):\n    """A workflow mutation could not be serialized or persisted safely."""\n\n\nclass WorkflowConflictError(WorkflowStoreError):\n    """The state changed after a caller read it; its stale write was refused."""\n\n\n_THREAD_LOCKS: dict[str, threading.Lock] = {}\n_THREAD_LOCKS_GUARD = threading.Lock()\n\n\ndef _thread_lock(lock_path: str) -> threading.Lock:\n    key = os.path.abspath(lock_path)\n    with _THREAD_LOCKS_GUARD:\n        lock = _THREAD_LOCKS.get(key)\n        if lock is None:\n            lock = threading.Lock()\n            _THREAD_LOCKS[key] = lock\n        return lock\n\n\n_STORY_RUN_RE = re.compile(r"^[Ss]-(\\d+)((?:-\\d+)*)$")\n\n\ndef canonical_run_slug(slug: str) -> str:\n    """One spelling per story run: `S-013` and `S-13` name the same run.\n\n    `adopt` stores a story run under the record\'s canonical id (E-186:\n    `S-001.md` -> `S-1`), but every read built the state filename from the\n    spelling the caller typed, so the run `adopt` created was invisible to the\n    very next `status --slug S-013` — the printed remedy could never clear the\n    condition it named (E-252). Identity is decided here, once, and\n    :func:`safe_slug` applies it to every filename a run reads or writes.\n\n    Only a story-shaped slug is folded (case and leading zeros); the sub-story\n    suffix is kept, and any other slug — `demo`, `test-007`, a spec id — is\n    returned untouched, because those are not record ids.\n    """\n    m = _STORY_RUN_RE.fullmatch(str(slug))\n    return f"S-{int(m.group(1))}{m.group(2)}" if m else str(slug)\n\n\ndef _sanitize(slug: str) -> str:\n    return "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in str(slug))\n\n\ndef safe_slug(slug: str) -> str:\n    """The ONE sanitizer every filename built from a slug must go through.\n\n    A slug reaches the kernel from the CLI (or from the spec id), so it must be\n    treated as a string the operator wrote, not as a path. Letters, digits and\n    `.` `_` `-` survive; every separator or drive marker becomes `_` — which is\n    what makes a traversal impossible rather than merely unlikely, since a `..`\n    is then left with no separator to follow.\n\n    E-008 extracted this rule for the STATE file; E-062 found the spec path and\n    the stored `spec_file` still building filenames from raw input, so the rule\n    now has one name and every caller uses it (a second copy is how the two\n    paths disagreed in the first place). E-252 folded run identity into the same\n    seam: the writer canonicalized a story id while the readers did not, so one\n    run had two filenames.\n    """\n    return _sanitize(canonical_run_slug(slug))\n\n\ndef _state_candidates(project_root: str, slug: str) -> list[str]:\n    """The filenames a run may live under, canonical spelling first.\n\n    A run written before E-252 (a direct `create --slug S-013`, or an\n    `adopt`-created run read back by typed spelling) sits under a spelling the\n    canonical form no longer builds. Those files must stay readable rather than\n    turn into "no workflow", so the typed and zero-padded spellings are tried\n    after the canonical one.\n    """\n    base = paths(project_root)["base"]\n    names = [safe_slug(slug), _sanitize(slug)]\n    m = _STORY_RUN_RE.fullmatch(str(slug))\n    if m:\n        names.append(f"S-{int(m.group(1)):03d}{m.group(2)}")\n    out: list[str] = []\n    for name in names:\n        path = os.path.join(base, f"{name}.state.json")\n        if path not in out:\n            out.append(path)\n    return out\n\n\ndef paths(project_root: str) -> dict:\n    base = os.path.join(project_root, _DEFAULT_DIR)\n    return {\n        "base": base,\n        "specs": os.path.join(base, "specs"),\n        "events": os.path.join(base, "events.jsonl"),\n        "lock": os.path.join(base, "workflow.lock"),\n    }\n\n\ndef state_path(project_root: str, slug: str) -> str:\n    """The run\'s state file — THE one path every reader must agree on (E-008).\n\n    The slug is sanitized through :func:`safe_slug` so a slug with a space or\n    slash cannot escape the base dir. The corrupt-state detector must build its\n    probe path with THIS function: a raw-slug probe checks a file that never\n    exists, so a corrupt run is reported as missing (`no workflow ...`) while\n    `list` names it corrupt.\n\n    E-252: an existing file wins over the canonical name, so a run stored under\n    the typed spelling keeps being read AND updated in place — no run is\n    orphaned by the identity fold.\n    """\n    candidates = _state_candidates(project_root, slug)\n    for path in candidates:\n        if os.path.exists(path):\n            return path\n    return candidates[0]\n\n\n# Internal name kept: read_state/write_state and any existing readers use it.\n_state_path = state_path\n\n\n# --- locking (cross-platform, fail-closed for mutations) ----------------------\n\ndef _acquire_lock(lock_path: str):\n    try:\n        os.makedirs(os.path.dirname(lock_path), exist_ok=True)\n        f = open(lock_path, "a+")\n    except OSError as exc:\n        raise WorkflowStoreError(f"cannot open workflow lock: {exc}") from exc\n    try:\n        import fcntl\n    except ImportError:\n        fcntl = None\n    if fcntl is not None:\n        for attempt in range(100):\n            try:\n                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n                return f\n            except BlockingIOError:\n                time.sleep(min(0.01 * (2 ** attempt), 0.1))\n            except OSError as exc:\n                f.close()\n                raise WorkflowStoreError(f"cannot acquire workflow lock: {exc}") from exc\n        f.close()\n        raise WorkflowStoreError("workflow lock is busy; mutation was not written")\n    try:\n        import msvcrt\n    except ImportError:\n        f.close()\n        raise WorkflowStoreError("no supported workflow lock is available")\n    f.seek(0)\n    for attempt in range(100):\n        try:\n            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n            return f\n        except OSError:\n            time.sleep(min(0.01 * (2 ** attempt), 0.1))\n    f.close()\n    raise WorkflowStoreError("workflow lock is busy; mutation was not written")\n\n\ndef _release_lock(f) -> None:\n    if f is None:\n        return\n    try:\n        if os.name == "nt":\n            try:\n                import msvcrt\n                f.seek(0)\n                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)\n            except (ImportError, OSError):\n                pass\n        else:\n            try:\n                import fcntl\n                fcntl.flock(f.fileno(), fcntl.LOCK_UN)\n            except (ImportError, OSError):\n                pass\n    finally:\n        try:\n            f.close()\n        except OSError:\n            pass\n\n\n@contextmanager\ndef _mutation_lock(lock_path: str):\n    """Serialize threads first, then processes, for one workflow store.\n\n    OS advisory-lock behavior differs for threads on Windows and POSIX. The\n    local mutex gives same-process callers one ordering before the file lock\n    coordinates independent processes.\n    """\n    local = _thread_lock(lock_path)\n    with local:\n        file_lock = _acquire_lock(lock_path)\n        try:\n            yield\n        finally:\n            _release_lock(file_lock)\n\n\n# --- atomic IO ----------------------------------------------------------------\n\ndef _atomic_write(path: str, text: str) -> None:\n    os.makedirs(os.path.dirname(path), exist_ok=True)\n    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.",\n                               suffix=".tmp", dir=os.path.dirname(path))\n    try:\n        with os.fdopen(fd, "w", encoding="utf-8", newline="\\n") as fh:\n            fh.write(text)\n            fh.flush()\n            os.fsync(fh.fileno())\n        os.replace(tmp, path)\n    finally:\n        try:\n            os.unlink(tmp)\n        except FileNotFoundError:\n            pass\n\n\ndef _append_event(project_root: str, event: dict) -> str | None:\n    p = paths(project_root)\n    try:\n        os.makedirs(p["base"], exist_ok=True)\n        with open(p["events"], "a", encoding="utf-8", newline="\\n") as fh:\n            fh.write(json.dumps(event, ensure_ascii=False) + "\\n")\n    except OSError as exc:\n        # State is already committed at this point. Keep it authoritative, but\n        # return a warning so the caller can report the missing audit event.\n        return f"workflow state was saved, but its audit event could not be written: {exc}"\n    return None\n\n\n# --- public API ---------------------------------------------------------------\n\ndef _witness_shape_error(witness: dict) -> str:\n    """Describe a malformed inner field of a recorded evidence witness (E-592)."""\n    if "kind" in witness and not isinstance(witness["kind"], str):\n        return "\'kind\' must be a string"\n    if "path" in witness and not isinstance(witness["path"], str):\n        return "\'path\' must be a string"\n    if "contains" in witness and not (\n            isinstance(witness["contains"], list)\n            and all(isinstance(t, str) for t in witness["contains"])):\n        return "\'contains\' must be a list of strings"\n    if "argv" in witness and not (\n            isinstance(witness["argv"], list)\n            and all(isinstance(a, str) for a in witness["argv"])):\n        return "\'argv\' must be a list of strings"\n    for key in ("min", "rc"):\n        if key in witness and (isinstance(witness[key], bool)\n                               or not isinstance(witness[key], int)):\n            return f"\'{key}\' must be an integer"\n    if "code_state" in witness:\n        code_state = witness["code_state"]\n        if code_state is not None and not isinstance(code_state, str):\n            return "\'code_state\' must be a string or null"\n    if "forced" in witness and not isinstance(witness["forced"], bool):\n        return "\'forced\' must be a boolean"\n    if "forced_detail" in witness and not isinstance(witness["forced_detail"], str):\n        return "\'forced_detail\' must be a string"\n    if "ts" in witness and (isinstance(witness["ts"], bool)\n                            or not isinstance(witness["ts"], (int, float))):\n        return "\'ts\' must be a number"\n    return ""\n\n\ndef state_shape_error(data) -> str:\n    """Return a description when a parsed state object has malformed fields.\n\n    E-588: E-585 made a non-object state corrupt, but a valid state OBJECT with\n    wrong field types (`completed: 5`, `flags: "x"`, `history: null`,\n    `evidence: "x"`, `current: 5`, non-object witnesses) reached the engine and\n    crashed list/status/next/complete/flag/block/resume/history/advisory with\n    TypeError/AttributeError/ValueError. Missing fields stay valid (partial\n    states are written by tests and older trees); only a present field of the\n    wrong shape makes the state corrupt.\n    """\n    if not isinstance(data, dict):\n        return "state is not an object"\n    surrogate = spec_mod.surrogate_problem(data)\n    if surrogate:\n        # E-594: a hand-edited state carrying a lone surrogate parsed as JSON\n        # but crashed status/history/resume on UTF-8 output and write_state on\n        # serialization; treat it as corrupt like any other unreadable field.\n        return surrogate\n    if "completed" in data and not (\n            isinstance(data["completed"], list)\n            and all(isinstance(v, str) for v in data["completed"])):\n        return "\'completed\' must be a list of stage ids"\n    # E-604: the engine never records a stage twice (complete guards the\n    # append), but a hand-edited state with duplicate completed entries passed\n    # E-588\'s shape check: status reported the duplicate list, list counted the\n    # run as further along than it was, advisory showed the wrong "stage N/M"\n    # position, and evidence.verify double-counted the stage in its tally.\n    # Treat a repeated completed stage id as corrupt like every other\n    # malformed state field.\n    if "completed" in data and len(set(data["completed"])) != len(data["completed"]):\n        return "\'completed\' must not repeat stage ids"\n    # E-607: E-604 refused duplicate completed ids but any string still passed,\n    # including blank, padded, newline, uppercase, path-like or the reserved\n    # `end` sentinel. The engine only ever records declared bare stage ids, so\n    # a hand-edited `completed: [""]` made `list` count a stage that does not\n    # exist, `advisory` print the wrong "stage N/M" position, and `evidence`\n    # report health for an unknown stage. A completed entry must be a bare\n    # stage id like the spec ids it names.\n    if "completed" in data and any(\n            not spec_mod.valid_id(stage_id) or stage_id == "end"\n            for stage_id in data["completed"]):\n        return "\'completed\' must contain bare stage ids"\n    if "flags" in data and not isinstance(data["flags"], dict):\n        return "\'flags\' must be an object"\n    if "history" in data and not (\n            isinstance(data["history"], list)\n            and all(isinstance(v, str) for v in data["history"])):\n        return "\'history\' must be a list of strings"\n    if "evidence" in data:\n        evidence = data["evidence"]\n        if not isinstance(evidence, dict):\n            return "\'evidence\' must be an object"\n        for stage_id, witness in evidence.items():\n            if not isinstance(witness, dict):\n                return (f"evidence witness for {stage_id!r} must be an object")\n            # E-592: a witness object with wrong inner field types (`argv: 5`,\n            # `contains: 5`, a list path, ...) passed E-588\'s object check and\n            # crashed status/next/list/complete/advisory in evidence.classify\n            # with TypeError. A present malformed witness field makes the state\n            # corrupt; absent fields stay valid for witnesses written by older\n            # trees.\n            problem = _witness_shape_error(witness)\n            if problem:\n                return f"evidence witness for {stage_id!r}: {problem}"\n    current = data.get("current")\n    if current is not None and not isinstance(current, str):\n        return "\'current\' must be a string or null"\n    # E-609: E-588 refused a non-string `current` but any string still passed,\n    # including blank, padded, newline, uppercase, path-like or the reserved\n    # `end` sentinel. The engine only ever records a declared bare stage id (or\n    # null when finished), so a hand-edited `current: ""` left `status` active\n    # with no stage, `next` blocked on "no current stage", and every `complete`\n    # refusing "not the current stage" with `resume` refusing "already active"\n    # — a wedged run naming no corrupt file. A non-null current must be a bare\n    # stage id like the ids the engine records.\n    if current is not None and (\n            not spec_mod.valid_id(current) or current == "end"):\n        return "\'current\' must be a bare stage id"\n    if "status" in data and not isinstance(data["status"], str):\n        return "\'status\' must be a string"\n    blocked = data.get("blocked")\n    if blocked is not None and not isinstance(blocked, dict):\n        return "\'blocked\' must be an object or null"\n    spec_file = data.get("spec_file")\n    if spec_file is not None and not isinstance(spec_file, str):\n        return "\'spec_file\' must be a string"\n    if "slug" in data and not isinstance(data["slug"], str):\n        return "\'slug\' must be a string"\n    return ""\n\n\ndef read_state(project_root: str, slug: str) -> dict:\n    """The run\'s state, or {} when missing/corrupt (fail-open).\n\n    Undecodable bytes count as corrupt (E-009): UnicodeDecodeError is a\n    ValueError but NOT a JSONDecodeError, so a binary state file used to escape\n    this handler and traceback — `state_is_corrupt` (the honest detector)\n    reports such a file as CORRUPT, never as "no such workflow".\n    """\n    try:\n        with open(_state_path(project_root, slug), encoding="utf-8") as fh:\n            data = json.load(fh)\n    except (OSError, json.JSONDecodeError, UnicodeDecodeError):\n        return {}\n    return data if isinstance(data, dict) and not state_shape_error(data) else {}\n\n\ndef read_state_for_update(project_root: str, slug: str) -> dict:\n    """Read state with an opaque revision token for safe read-modify-write.\n\n    The token hashes the exact bytes on disk, so older states without an\n    ``updated_at`` field receive the same lost-update protection as new ones.\n    It is transient and is removed before any state is serialized.\n    """\n    path = _state_path(project_root, slug)\n    try:\n        with open(path, "rb") as fh:\n            raw = fh.read()\n        data = json.loads(raw.decode("utf-8"))\n    except (OSError, json.JSONDecodeError, UnicodeDecodeError):\n        return {}\n    if not isinstance(data, dict) or state_shape_error(data):\n        return {}\n    data["_store_revision"] = hashlib.sha256(raw).hexdigest()\n    return data\n\n\ndef write_state(project_root: str, slug: str, state: dict, *,\n                allow_overwrite: bool = False) -> dict:\n    """Persist state atomically and return any secondary audit-log warning."""\n    with _mutation_lock(paths(project_root)["lock"]):\n        target = _state_path(project_root, slug)\n        expected_revision = state.get("_store_revision")\n        if os.path.exists(target):\n            try:\n                with open(target, "rb") as fh:\n                    current_raw = fh.read()\n                current = json.loads(current_raw.decode("utf-8"))\n            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:\n                raise WorkflowStoreError(\n                    f"workflow state is unreadable; refusing to overwrite {target}: {exc}"\n                ) from exc\n            if not isinstance(current, dict):\n                raise WorkflowStoreError(\n                    f"workflow state is not an object; refusing to overwrite {target}"\n                )\n            shape_problem = state_shape_error(current)\n            if shape_problem:\n                raise WorkflowStoreError(\n                    f"workflow state is corrupt ({shape_problem}); refusing to "\n                    f"overwrite {target}"\n                )\n            if expected_revision is None:\n                if not allow_overwrite:\n                    raise WorkflowConflictError(\n                        f"workflow \'{slug}\' already exists; refusing a concurrent create"\n                    )\n            elif hashlib.sha256(current_raw).hexdigest() != expected_revision:\n                raise WorkflowConflictError(\n                    f"workflow \'{slug}\' changed since it was read; reload it before retrying"\n                )\n        elif expected_revision is not None:\n            raise WorkflowConflictError(\n                f"workflow \'{slug}\' was removed since it was read; mutation was not written"\n            )\n        state = dict(state)\n        state.pop("_store_revision", None)\n        shape_problem = state_shape_error(state)\n        if shape_problem:\n            raise WorkflowStoreError(\n                f"workflow state to write is corrupt ({shape_problem}); refusing "\n                f"to persist {target}"\n            )\n        canonical_slug = canonical_run_slug(str(slug))\n        # E-252 folded story identity for filenames; the state payload and the\n        # audit log kept the caller\'s typed spelling (`S-001` vs `S-1`), so one\n        # run produced two identities and `read_events(slug=...)` missed half\n        # its own history (harbor session state).\n        if state.get("slug") is not None:\n            state["slug"] = canonical_run_slug(str(state.get("slug")))\n        state["updated_at"] = time.time()\n        _atomic_write(target, json.dumps(state, ensure_ascii=False, indent=1))\n        warning = _append_event(project_root, {\n            "ts": time.time(), "event": "state", "slug": canonical_slug,\n            "status": state.get("status"), "current": state.get("current"),\n            "completed": state.get("completed", []),\n        })\n    if warning:\n        state["_store_warning"] = warning\n    return state\n\n\ndef list_slugs(project_root: str) -> list[str]:\n    base = paths(project_root)["base"]\n    try:\n        names = os.listdir(base)\n    except OSError:\n        return []\n    return sorted(n[: -len(".state.json")] for n in names if n.endswith(".state.json"))\n\n\ndef save_spec(project_root: str, spec: dict, *,\n              allow_overwrite: bool = False, slug: str | None = None) -> str:\n    """Copy a workflow definition into the project so the run is reproducible.\n\n    The id is already refused outside `[a-z0-9._-]` by `spec.validate`, so this\n    sanitization is the same belt-and-braces E-008 asked of the state path: the\n    file this writes must be reachable by the sanitized name every reader uses.\n\n    ``slug`` scopes the snapshot to ONE run. Without it, two runs of the same\n    spec share `specs/<spec-id>.json`, so creating the second with a newer spec\n    either conflicts or (with --force) rewrites the first run\'s definition.\n    """\n    surrogate = spec_mod.surrogate_problem(spec)\n    if surrogate:\n        raise WorkflowStoreError(f"workflow spec is malformed: {surrogate}")\n    name = safe_slug(slug if slug is not None else spec["id"])\n    dest = os.path.join(paths(project_root)["specs"], f"{name}.json")\n    with _mutation_lock(paths(project_root)["lock"]):\n        if os.path.exists(dest) and not allow_overwrite:\n            try:\n                with open(dest, encoding="utf-8") as fh:\n                    existing = json.load(fh)\n            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:\n                raise WorkflowStoreError(\n                    f"workflow spec is unreadable; refusing to overwrite {dest}: {exc}"\n                ) from exc\n            if existing != spec:\n                raise WorkflowConflictError(\n                    f"workflow spec \'{spec[\'id\']}\' already exists with different content"\n                )\n        _atomic_write(dest, json.dumps(spec, ensure_ascii=False, indent=2))\n    return dest\n\n\ndef _expand_usable_spec(raw, project_root: str, slug: str) -> dict | None:\n    """Return the expanded spec when ``raw`` has a workflow shape, else None.\n\n    E-587: unreadable JSON already degraded to the unresolvable-spec path\n    (`{}`), but valid JSON that is not an object — or an object whose\n    stages/evidence/next/requires have the wrong shape — reached\n    ``spec.expand`` and crashed every read and mutation surface with\n    AttributeError or TypeError. Such a spec is unresolvable, exactly like an\n    undecodable file: None lets ``load_spec`` try its next candidate and end at\n    `{}` (the existing "spec missing" path from E-062), never a traceback.\n    """\n    if not isinstance(raw, dict):\n        return None\n    if spec_mod.surrogate_problem(raw):\n        # E-594: a saved spec with a lone surrogate in any string (stage title,\n        # evidence path, command argv, ...) reached UTF-8 output/subprocess and\n        # raised UnicodeEncodeError instead of degrading like every other\n        # unresolvable saved spec.\n        return None\n    # E-596: a saved spec with an explicit `"stages": null` skipped this\n    # check because `raw.get("stages")` returned None, then `engine.status`\n    # called len(None) and status/next/list/advisory tracebacked. An absent\n    # `stages` key stays tolerated (an older shape only names the spec), but a\n    # present non-list value — null included — is unresolvable like every\n    # other malformed structural shape (E-587).\n    # E-611: authored specs require a bare `id`, a non-blank string `title`,\n    # an optional string `intent`, an optional positive integer `version`, a\n    # non-blank string `title` on every stage, an optional string `goal` and\n    # an optional list of non-blank string `actions`. A saved snapshot edited\n    # on disk skipped those metadata rules: malformed ids and titles loaded\n    # and reached read surfaces that hand spec fields over verbatim\n    # (advisory/notice titles), and non-string goals or non-list actions\n    # bypassed the authored contract. (`artifact` keeps its E-567 contract:\n    # a non-string saved copy is withheld with an artifact_note, not treated\n    # as unresolvable.) Treat a saved snapshot with malformed metadata as\n    # unresolvable like every other malformed saved shape.\n    spec_id = raw.get("id")\n    if not spec_mod.valid_id(spec_id):\n        return None\n    title = raw.get("title")\n    if not isinstance(title, str) or not title.strip():\n        return None\n    intent = raw.get("intent")\n    if intent is not None and not isinstance(intent, str):\n        return None\n    version = raw.get("version")\n    if version is not None and (\n            isinstance(version, bool)\n            or not isinstance(version, int)\n            or version < 1):\n        return None\n    if "stages" in raw:\n        stages = raw.get("stages")\n        if not isinstance(stages, list):\n            return None\n        for stage in stages:\n            if not isinstance(stage, dict):\n                return None\n            st_title = stage.get("title")\n            if not isinstance(st_title, str) or not st_title.strip():\n                return None\n            goal = stage.get("goal")\n            if goal is not None and not isinstance(goal, str):\n                return None\n            actions = stage.get("actions")\n            if actions is not None:\n                if not isinstance(actions, list):\n                    return None\n                for action in actions:\n                    if not isinstance(action, str) or not action.strip():\n                        return None\n        # E-601: authored specs require every stage id to be a unique bare id\n        # and reserve `end` as the edge sentinel that finishes a run. A saved\n        # snapshot edited on disk skipped that rule: a stage named `end` loaded\n        # and an edge to it ended the run early without ever checking that\n        # stage\'s evidence, duplicate ids made `stage_by_id` pick an arbitrary\n        # definition, and malformed/non-string ids still loaded. Treat a saved\n        # snapshot with a missing, malformed, duplicate or `end` stage id as\n        # unresolvable like every other malformed saved shape.\n        stage_ids: set[str] = set()\n        for stage in stages:\n            st_id = stage.get("id")\n            if not isinstance(st_id, str) or not spec_mod.valid_id(st_id):\n                return None\n            if st_id == "end" or st_id in stage_ids:\n                return None\n            stage_ids.add(st_id)\n        stages_by_id = {stage["id"]: stage for stage in stages}\n        # E-605: authored specs require `start` to name a declared stage and\n        # refuse a terminal end marker (no evidence) as start. A saved snapshot\n        # edited on disk skipped that rule: missing, blank, non-string or\n        # undeclared `start` still loaded, and because the requires reachability\n        # guards only ran when `start` named a declared stage, deleting or\n        # corrupting `start` silently disabled them — complete advanced into\n        # `b` and then refused `requires [\'c\'] first` forever, or a start stage\n        # requiring another stage wedged the very first complete. Treat a\n        # missing, malformed, undeclared or end-marker `start` as unresolvable\n        # like every other malformed saved shape.\n        start = raw.get("start")\n        if not isinstance(start, str) or start not in stage_ids:\n            return None\n        start_stage = stages_by_id[start]\n        if (start_stage.get("terminal") is True\n                and not start_stage.get("evidence")):\n            return None\n        # E-606: authored specs require a boolean `terminal`, evidence with a\n        # known `kind` on every stage that has evidence, evidence on every\n        # non-terminal stage, no `next` edges on a terminal stage, and a\n        # non-empty `next` list on every non-terminal stage. A saved snapshot\n        # edited on disk skipped those rules: `terminal` as `"yes"`, `1`, `0`,\n        # `null` or `[]` loaded and `complete` advanced into the would-be end\n        # stage, which then refused "declares no evidence" forever; a terminal\n        # stage with `next` silently ignored its edges; a non-terminal stage\n        # with no `next` blocked the kernel; and an unknown or missing evidence\n        # `kind` wedged the stage on "unknown evidence kind". Treat such a\n        # snapshot as unresolvable like every other malformed saved shape.\n        for stage in stages:\n            terminal = stage.get("terminal", False)\n            if not isinstance(terminal, bool):\n                return None\n            evidence = stage.get("evidence")\n            if evidence is None:\n                if not terminal:\n                    return None\n            else:\n                if not isinstance(evidence, dict):\n                    return None\n                if evidence.get("kind") not in spec_mod.EVIDENCE_KINDS:\n                    return None\n            nxt = stage.get("next")\n            if terminal:\n                if nxt:\n                    return None\n            elif not isinstance(nxt, list) or not nxt:\n                return None\n        # E-602: authored specs refuse malformed `requires` entries (non-string\n        # or blank), self-requirements, unknown stage targets, terminal stage\n        # targets and require cycles. A saved snapshot edited on disk skipped\n        # that rule: `requires: ["ghost"]` or `["b"]` on stage `b` loaded and\n        # then wedged `complete` forever ("requires [\'ghost\'] first"), and a\n        # cycle left every member waiting for another member. Treat such a\n        # snapshot as unresolvable like every other malformed saved shape.\n        requires_graph: dict[str, list[str]] = {}\n        for stage in stages:\n            st_id = stage["id"]\n            requires = stage.get("requires")\n            if requires is None:\n                requires_graph[st_id] = []\n                continue\n            if not isinstance(requires, list):\n                return None\n            for req in requires:\n                if not isinstance(req, str) or not req:\n                    return None\n                if req == st_id or req not in stage_ids:\n                    return None\n                if stages_by_id[req].get("terminal") is True:\n                    return None\n            requires_graph[st_id] = list(requires)\n        color: dict[str, int] = {}\n        for start_id in stage_ids:\n            if color.get(start_id):\n                continue\n            color[start_id] = 1\n            stack = [(start_id, iter(requires_graph[start_id]))]\n            while stack:\n                node, deps = stack[-1]\n                for req in deps:\n                    mark = color.get(req, 0)\n                    if mark == 1:\n                        return None\n                    if mark == 0:\n                        color[req] = 1\n                        stack.append((req, iter(requires_graph[req])))\n                        break\n                else:\n                    color[node] = 2\n                    stack.pop()\n        # E-603: E-602 refused malformed, self, unknown, terminal and cyclic\n        # requires but not the reachability deadlocks authored validation also\n        # refuses: a start stage that requires another stage wedges its first\n        # complete forever, a terminal end marker (no evidence) that requires\n        # another stage silently finishes the run without checking them, and a\n        # requirement reachable only THROUGH the requiring stage (b requires c\n        # while c is only entered after b) deadlocks at b. Treat all three as\n        # unresolvable in the saved snapshot like every other malformed shape.\n        if requires_graph.get(start):\n            return None\n        reachable = spec_mod._reachable(raw, start)\n        for stage in stages:\n            if (stage.get("terminal") is True\n                    and not stage.get("evidence")\n                    and requires_graph.get(stage["id"])):\n                return None\n        for stage in stages:\n            st_id = stage["id"]\n            for req in requires_graph.get(st_id, []):\n                if req not in reachable:\n                    continue\n                if req not in spec_mod._reachable(raw, start, blocked=st_id):\n                    return None\n        # E-600: an edge target in an authored spec must name a declared stage\n        # or `end`; a saved snapshot edited on disk could still point at an\n        # undeclared stage, and `complete` then advanced the run into a stage\n        # that does not exist (current became `ghost`, every later complete\n        # refused "unknown stage"). Treat a missing, non-string, empty or\n        # unknown edge target as unresolvable like every other malformed saved\n        # shape.\n        for stage in stages:\n            evidence = stage.get("evidence")\n            if evidence is not None:\n                if not isinstance(evidence, dict):\n                    return None\n                contains = evidence.get("contains")\n                if contains is not None and not (\n                        isinstance(contains, list)\n                        and all(isinstance(t, str) for t in contains)):\n                    return None\n                # E-599: authored specs refuse a malformed artifact predicate\n                # (blank/non-string path, empty or duplicate `contains` token,\n                # a token list past MAX_CONTAINS, `min` below 1, or `min > 1`\n                # with no tokens so the matcher only checks existence). A\n                # saved snapshot edited on disk skipped validation: `[""]`\n                # matched every existing file, duplicates double-counted\n                # toward min, trailing tokens past the bound were silently\n                # dropped, and `min > 1` without tokens was never enforced.\n                # Treat that snapshot as unresolvable like every other\n                # malformed saved shape.\n                if evidence.get("kind") == "artifact":\n                    path = evidence.get("path")\n                    if not isinstance(path, str) or not path.strip():\n                        return None\n                    if isinstance(contains, list):\n                        if any(t == "" for t in contains):\n                            return None\n                        if len(contains) > spec_mod.MAX_CONTAINS:\n                            return None\n                        if len(set(contains)) != len(contains):\n                            return None\n                    minimum = evidence.get("min", 1)\n                    if (isinstance(minimum, bool)\n                            or not isinstance(minimum, int)):\n                        return None\n                    if minimum < 1:\n                        return None\n                    if (minimum > 1\n                            and (not isinstance(contains, list) or not contains)):\n                        return None\n                argv = evidence.get("argv")\n                if argv is not None and not (\n                        isinstance(argv, list)\n                        and all(isinstance(a, str) for a in argv)):\n                    return None\n                # E-608: authored specs require command evidence to carry a\n                # non-empty argv of non-empty strings whose program\n                # argv[0].strip() names a command, and a positive `timeout`\n                # when declared. A saved snapshot edited on disk skipped those\n                # rules: missing or empty argv wedged complete on "command\n                # evidence has no argv", an empty or whitespace program failed\n                # to spawn and wedged the stage forever, and `timeout` 0 or\n                # negative timed out every attempt. Treat such a snapshot as\n                # unresolvable like every other malformed saved shape.\n                if evidence.get("kind") == "command":\n                    if not (isinstance(argv, list) and argv\n                            and all(isinstance(a, str) and a for a in argv)):\n                        return None\n                    if not argv[0].strip():\n                        return None\n                    if "timeout" in evidence:\n                        timeout = evidence["timeout"]\n                        if (isinstance(timeout, bool)\n                                or not isinstance(timeout, int)\n                                or timeout < 1):\n                            return None\n                # E-593: authored specs already refuse a NUL byte in any argv\n                # entry (E-580), but a saved spec edited on disk could still\n                # carry one; subprocess.run then raised ValueError ("embedded\n                # null byte") out of complete instead of degrading to the\n                # missing-spec path every other unresolvable spec takes.\n                if isinstance(argv, list) and any("\\x00" in a for a in argv):\n                    return None\n                for key in ("min", "rc", "timeout"):\n                    if key in evidence and (\n                            isinstance(evidence[key], bool)\n                            or not isinstance(evidence[key], int)):\n                        return None\n                if "retry_delay" in evidence:\n                    delay = evidence["retry_delay"]\n                    if (isinstance(delay, bool)\n                            or not isinstance(delay, (int, float))\n                            or delay < 0\n                            or (isinstance(delay, float)\n                                and not math.isfinite(delay))):\n                        return None\n            nxt = stage.get("next")\n            if nxt is not None:\n                if not isinstance(nxt, list):\n                    return None\n                if any(not isinstance(edge, dict) for edge in nxt):\n                    return None\n                # E-589: E-587 checked only that an edge is an object, so a\n                # malformed `when` (`{"all": 5}`, a list key) still reached\n                # evaluate_when/condition_keys and crashed next/complete/flag.\n                # E-610: authored specs also refuse an edge shadowed by an\n                # earlier unconditional edge (next[j] after the first\n                # always-true `when`), because edges are evaluated in order and\n                # the shadowed branch can never fire. A saved snapshot edited on\n                # disk skipped that rule: a conditional branch after an\n                # unconditional edge loaded and `complete` silently took the\n                # first edge, ignoring the declared branch flag. Treat such a\n                # snapshot as unresolvable like every other malformed saved\n                # shape.\n                always_index = None\n                for j, edge in enumerate(nxt):\n                    when = edge.get("when")\n                    if when is not None and not spec_mod._valid_when(when):\n                        return None\n                    to = edge.get("to")\n                    if (not isinstance(to, str) or not to\n                            or (to != "end" and to not in stage_ids)):\n                        return None\n                    if always_index is not None:\n                        return None\n                    if spec_mod._always_true(when):\n                        always_index = j\n    return spec_mod.expand(raw, project_root=project_root, slug=slug)\n\n\ndef load_spec(project_root: str, slug: str) -> dict:\n    """Read the run\'s spec — from the project\'s own copy, and only from inside it.\n\n    Two candidates, both confined to the project root (E-062): the spec file the\n    slug names, and the `spec_file` the state recorded. The slug goes through\n    :func:`safe_slug` first — E-008 sanitized the state path but this one joined\n    the RAW slug, so `../../../../loaded` used to read a JSON file beside the\n    project and hand it to every read surface as the run\'s workflow definition.\n    The stored path is checked, not sanitized: it is a real path the kernel wrote\n    itself, so what matters is that it still resolves inside the root (an older\n    tree, or a hand edit, can leave one that does not).\n\n    Fail-open stays fail-open: an unresolvable spec is `{}`, which the callers\n    already report as "no spec" — the refusal names the missing spec, and nothing\n    outside the project is ever read. A non-object or malformed JSON spec is\n    unresolvable too (E-587), never a crash.\n    """\n    base = paths(project_root)["specs"]\n    root_real = root_of(project_root)\n    for candidate in (os.path.join(base, f"{safe_slug(slug)}.json"),):\n        if outside(root_real, candidate):\n            continue\n        try:\n            with open(candidate, encoding="utf-8") as fh:\n                raw = json.load(fh)\n        except (OSError, json.JSONDecodeError, UnicodeDecodeError):\n            continue\n        expanded = _expand_usable_spec(raw, project_root, slug)\n        if expanded is not None:\n            return expanded\n    state = read_state(project_root, slug)\n    spec_file = state.get("spec_file")\n    if spec_file and not outside(root_real, str(spec_file)):\n        try:\n            with open(spec_file, encoding="utf-8") as fh:\n                raw = json.load(fh)\n        except (OSError, json.JSONDecodeError, UnicodeDecodeError):\n            raw = None\n        if raw is not None:\n            expanded = _expand_usable_spec(raw, project_root, slug)\n            if expanded is not None:\n                return expanded\n    return {}\n\n\ndef read_events(project_root: str, slug: str | None = None, limit: int = 100) -> list[dict]:\n    try:\n        with open(paths(project_root)["events"], encoding="utf-8") as fh:\n            lines = fh.read().splitlines()\n    except (OSError, UnicodeDecodeError):\n        return []\n    out: list[dict] = []\n    for line in lines:\n        try:\n            ev = json.loads(line)\n        except json.JSONDecodeError:\n            continue\n        # E-591: an event log line holding valid JSON that is not an object\n        # (`[]`, `null`, `"text"`, `42`, `true`) reached `ev.get` for slug\n        # filters and crashed with AttributeError; without a filter it leaked a\n        # non-dict into the list[dict] result. Skip it like a malformed line,\n        # and bound `limit` over the surviving events so trailing junk cannot\n        # hide a real event.\n        if not isinstance(ev, dict):\n            continue\n        if slug and canonical_run_slug(str(ev.get("slug", ""))) != canonical_run_slug(str(slug)):\n            continue\n        out.append(ev)\n    return out[-max(1, limit):]\n'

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
        if "E-612" not in store_mod_path.read_text(encoding="utf-8"):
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


def _spec_file(project: pathlib.Path, name: str = "spec.json") -> pathlib.Path:
    return _write_file(project / name, json.dumps(_spec(), ensure_ascii=False))


def _create(plugin: pathlib.Path, project: pathlib.Path, slug: str):
    spec_path = _spec_file(project, f"spec-{slug}.json")
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _poison_current(project: pathlib.Path, slug: str, current):
    path = _state_path(project, slug)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["current"] = current
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path, path.read_bytes()


def _no_tb(proc) -> bool:
    return "Traceback" not in proc.stdout and "Traceback" not in proc.stderr


STATUS_POISON = (
    ("bad-banana", "banana"),
    ("bad-paused", "paused"),
    ("bad-running", "running"),
    ("bad-empty", ""),
    ("bad-upper", "ACTIVE"),
    ("bad-padded", " active"),
    ("bad-newline", "completed\n"),
    ("bad-failed", "failed"),
)

VALID_STATUS = (
    ("ok-active", "active"),
    ("ok-blocked", "blocked"),
    ("ok-completed", "completed"),
    ("ok-missing", None),
)


def _poison_status(project: pathlib.Path, slug: str, status):
    path = _state_path(project, slug)
    data = json.loads(path.read_text(encoding="utf-8"))
    if status is None:
        data.pop("status", None)
    else:
        data["status"] = status
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path, path.read_bytes()


def _probe_list_marks_unknown_status_corrupt(root):
    plugin = _plugin_for(root)
    project = _project(root, "unknown status list project")
    for slug, status in STATUS_POISON:
        _create(plugin, project, slug)
        _poison_status(project, slug, status)
    for slug, status in VALID_STATUS:
        _create(plugin, project, slug)
        _poison_status(project, slug, status)
    _create(plugin, project, "healthy")
    list_proc, listing = _workflow_json(plugin, project, "list")
    rows = {r.get("slug"): r for r in listing.get("runs") or []}
    bad_rows = all(
        (rows.get(slug) or {}).get("corrupt") is True
        and "unreadable" in str((rows.get(slug) or {}).get("error") or "")
        for slug, _status in STATUS_POISON)
    statuses = []
    for slug, _status in STATUS_POISON:
        proc, data = _workflow_json(plugin, project, "status", "--slug", slug)
        error = str(data.get("error") or "")
        statuses.append(proc.returncode == 1 and data.get("ok") is False
                        and "corrupt" in error and f"{slug}.state.json" in error
                        and "no workflow" not in error and _no_tb(proc))
    valid_ok = True
    for slug, status in VALID_STATUS:
        row = rows.get(slug) or {}
        proc, data = _workflow_json(plugin, project, "status", "--slug", slug)
        if (row.get("corrupt") is not None
                or proc.returncode != 0 or data.get("ok") is not True
                or data.get("status") != status
                or not _no_tb(proc)):
            valid_ok = False
    healthy_row = rows.get("healthy") or {}
    ok = (list_proc.returncode == 0 and listing.get("ok") is True
          and _no_tb(list_proc)
          and bad_rows and all(statuses) and valid_ok
          and healthy_row.get("corrupt") is None
          and healthy_row.get("status") == "active"
          and not list(_caller(root).iterdir()))
    return ok, (f"list_rc={list_proc.returncode} bad_rows={bad_rows} "
                f"statuses={sum(statuses)}/{len(statuses)} "
                f"valid={valid_ok} healthy="
                f"{healthy_row.get('status')!r}/{healthy_row.get('corrupt')!r}")


def _probe_commands_refuse_naming_corrupt_file(root):
    plugin = _plugin_for(root)
    project = _project(root, "commands unknown status project")
    _create(plugin, project, "bad")
    path, before = _poison_status(project, "bad", "banana")
    events = _events_path(project)
    before_events = _bytes(events)
    commands = [
        ("status", "--slug", "bad"),
        ("next", "--slug", "bad"),
        ("history", "--slug", "bad"),
        ("flag", "--slug", "bad", "--key", "k", "--value", "v"),
        ("block", "--slug", "bad", "--reason", "why"),
        ("resume", "--slug", "bad"),
        ("complete", "--slug", "bad", "--stage", "a"),
        ("complete", "--slug", "bad", "--stage", "a", "--force"),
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
          and _bytes(events) == before_events
          and not list(_caller(root).iterdir()))
    return ok, (f"commands={results} bytes_same={path.read_bytes() == before} "
                f"events_same={_bytes(events) == before_events}")


def _probe_create_refuses_even_with_force(root):
    plugin = _plugin_for(root)
    project = _project(root, "create unknown status project")
    _create(plugin, project, "alpha")
    path, before = _poison_status(project, "alpha", "banana")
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


def _probe_write_state_guard_and_valid_status(root):
    plugin = _plugin_for(root)
    project = _project(root, "store unknown status project")
    _create(plugin, project, "corrupt")
    corrupt_path, corrupt_before = _poison_status(project, "corrupt", "banana")
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import engine, store\n"
        "root = sys.argv[2]\n"
        "out = {'corrupt_flag': engine.state_is_corrupt(root, 'corrupt')}\n"
        "out['read_corrupt'] = store.read_state(root, 'corrupt') == {}\n"
        "out['resume_refused'] = engine.resume(root, 'corrupt').get('ok') is False\n"
        "try:\n"
        "    store.write_state(root, 'corrupt', {'slug': 'corrupt', "
        "'status': 'active'})\n"
        "    out['overwrite_blocked'] = False\n"
        "    out['error'] = ''\n"
        "except Exception as exc:\n"
        "    out['overwrite_blocked'] = True\n"
        "    out['error'] = f'{type(exc).__name__}: {exc}'\n"
        "try:\n"
        "    store.write_state(root, 'fresh', {'slug': 'fresh', "
        "'status': 'banana'})\n"
        "    out['unknown_blocked'] = False\n"
        "    out['unknown_error'] = ''\n"
        "except Exception as exc:\n"
        "    out['unknown_blocked'] = True\n"
        "    out['unknown_error'] = f'{type(exc).__name__}: {exc}'\n"
        "for name, status in (('active', 'active'), ('blocked', 'blocked'), "
        "('completed', 'completed')):\n"
        "    store.write_state(root, name, {'slug': name, 'status': status})\n"
        "    state = store.read_state(root, name)\n"
        "    out[name] = {'status': state.get('status'), "
        "'corrupt': engine.state_is_corrupt(root, name)}\n"
        "store.write_state(root, 'absent', {'slug': 'absent'})\n"
        "out['absent'] = {'status': store.read_state(root, 'absent').get('status'), "
        "'corrupt': engine.state_is_corrupt(root, 'absent')}\n"
        "engine.create(root, {'id': 'flow', 'title': 'Flow', 'start': 'a', "
        "'stages': [{'id': 'a', 'title': 'A', 'evidence': {'kind': 'note'}, "
        "'next': [{'to': 'b'}]}, {'id': 'b', 'title': 'B', "
        "'evidence': {'kind': 'note'}, 'requires': ['a'], "
        "'next': [{'to': 'done'}]}, {'id': 'done', 'title': 'Done', "
        "'terminal': True}]}, slug='flow')\n"
        "first = engine.complete(root, 'flow', 'a', note='ok')\n"
        "repeat = engine.complete(root, 'flow', 'a', note='ok')\n"
        "second = engine.complete(root, 'flow', 'b', note='ok')\n"
        "after = store.read_state(root, 'flow')\n"
        "out['flow'] = {'first': first.get('ok'), 'repeat': repeat.get('ok'), "
        "'second': second.get('ok'), 'current': after.get('current'), "
        "'status': after.get('status')}\n"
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
          and out.get("read_corrupt") is True
          and out.get("resume_refused") is True
          and out.get("overwrite_blocked") is True
          and "corrupt" in str(out.get("error") or "")
          and out.get("unknown_blocked") is True
          and "'status' must be active, blocked or completed"
          in str(out.get("unknown_error") or "")
          and out.get("active") == {"status": "active", "corrupt": False}
          and out.get("blocked") == {"status": "blocked", "corrupt": False}
          and out.get("completed") == {"status": "completed", "corrupt": False}
          and out.get("absent") == {"status": None, "corrupt": False}
          and out.get("flow") == {"first": True, "repeat": False,
                                  "second": True, "current": None,
                                  "status": "completed"}
          and corrupt_path.read_bytes() == corrupt_before
          and not _state_path(project, "fresh").exists()
          and not list(_caller(root).iterdir()))
    return ok, f"rc={proc.returncode} out={out!r}"


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    _create(plugin, project_a, "alpha")
    _create(plugin, project_b, "beta")
    _poison_status(project_a, "alpha", "banana")
    _poison_status(project_b, "beta", "paused")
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
    project = _project(root, "advisory unknown status project")
    marker = project / "ran.marker"
    _create(plugin, project, "bad")
    _poison_status(project, "bad", "banana")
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
    _probe_list_marks_unknown_status_corrupt,
    _probe_commands_refuse_naming_corrupt_file,
    _probe_create_refuses_even_with_force,
    _probe_write_state_guard_and_valid_status,
    _probe_deterministic_isolated,
    _probe_command_free_advisory_and_healthy_sibling,
)

PROBE_NAMES = (
    "`list` marks states whose `status` is an invented, blank, uppercase, padded or newline string corrupt while states with active/blocked/completed or missing status stay normal rows, and `status` refuses each unknown status naming the corrupt file",
    "`status`, `next`, `history`, `flag`, `block`, `resume` and `complete` refuse an unknown-status state naming the corrupt file and never say \"no workflow\", leaving its bytes and events unchanged",
    "`create` refuses an unknown-status state both without and with `--force`, leaves bytes and events untouched and writes no new spec snapshot, while a sibling run creates normally",
    "`store.write_state` refuses to overwrite an unknown-status state and refuses to persist one, `resume` never silently lifts it to active, while active/blocked/completed and missing status stay valid and writable",
    "unknown-status refusals are deterministic per root and isolated across sibling roots with different invented statuses, no project path leaked and empty caller cwds",
    "CLI refusals on an unknown-status state are command-free, emit no traceback, create no marker, the audit hook stays silent while logging the call, and the workflow advisory stays fail-open while naming a healthy sibling",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e612-state-status-"))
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
    print("workflow_state_status_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
