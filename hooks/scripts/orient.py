#!/usr/bin/env python3
"""One-command orientation digest — the small, stable context skills start from.

Why this exists: in a real session (2026-09-21, /root/mailjs, OpenHands) the
agent spent most of a run re-deriving state instead of working. It read
`skills/help/SKILL.md` 7× (the activation body arrived truncated), called
`resolve_config.py` 10× (the full dump arrived truncated/garbled, so it re-ran
"clean"), read the board 8×, the catalog 5×, catted a python binary while
looking for the interpreter, and searched the filesystem for
{metodoloji-root} — which the SessionStart line had already printed. Every
answer it needed was in three separate large dumps.

This script is the single small answer: plugin root, resolved paths, board
focus + liveness, waiting batons with age, record inventory, skeleton/gate
state and the catalog's ambiguous menu codes — one call, bounded output, no
filesystem hunting. help reads this first; `--json` serves tooling.

Read-only by construction: it never writes board events, never consumes a
hand-off.
"""

import argparse
import csv
import datetime as _dt
import importlib.util
import json
import os
import pathlib
import re
import shlex
import sys
import time

_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
_PLUGIN_ROOT = _SCRIPTS_DIR.parent.parent


def _plugin_script_cmd(script: str, *args: str) -> str:
    """Quoted, plugin-anchored command for an orient diagnostic (E-469)."""
    path = _PLUGIN_ROOT / script
    return " ".join(["python3", shlex.quote(str(path)),
                     *[shlex.quote(str(arg)) for arg in args]])


def _board_cmd(project_root, *args: str) -> str:
    """Runnable plugin-anchored blackboard command for orient next steps (E-435)."""
    return _plugin_script_cmd("hooks/scripts/blackboard.py", *args,
                              "--project-root", project_root)


def _load(name: str, path: pathlib.Path):
    """Load a sibling script by path (the repo's own import convention)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_skeleton = _load("orient_skeleton", _SCRIPTS_DIR / "skeleton.py")
_resolve_config = _load("orient_resolve_config", _SCRIPTS_DIR / "resolve_config.py")


def _state():
    """The engine's state module — the one source for records + sprint facts.

    Loaded lazily by path (same convention as _load above) so orient.py keeps
    working standalone. record_inventory() here used to duplicate that parser;
    two parsers of the same tree is how "the digest said X, the session line
    said Y" starts.
    """
    return _load("orient_state", _PLUGIN_ROOT / "hooks" / "engine" / "modules" / "state.py")


def _plan():
    """The engine's plan module (GRP) — None when it cannot be imported.

    Read-only surfacing (E-068): open Implementation Plans feed the board peek
    and build() so a resumed multi-file operation sees what its plan has left.
    The module owns the formatter, so this digest, the SessionStart context and
    the Stop report print the same sentence by construction.
    """
    try:
        sys.path.insert(0, str(_PLUGIN_ROOT / "hooks" / "engine"))
        from modules import plan as plan_mod  # noqa: PLC0415
        return plan_mod
    except Exception:
        return None


def _workflow():
    """The workflow kernel (engine, store) — None when unavailable (fail-open)."""
    try:
        root_str = str(_PLUGIN_ROOT)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)
        from hooks.workflow import engine as wf_engine  # noqa: PLC0415
        from hooks.workflow import store as wf_store  # noqa: PLC0415
        return wf_engine, wf_store
    except Exception:
        return None


def workflow_next(project_root: pathlib.Path) -> list[dict]:
    """Open kernel runs with their computed next_stage() answers (read-only)."""
    kernel = _workflow()
    if kernel is None:
        return []
    wf_engine, wf_store = kernel
    root_str = str(project_root)
    runs: list[dict] = []
    try:
        slugs = wf_store.list_slugs(root_str)
    except Exception:
        return []
    for slug in slugs:
        try:
            state = wf_store.read_state(root_str, slug)
            if not state or state.get("status") == "completed":
                continue
            info = wf_engine.next_stage(root_str, slug)
            if not info.get("ok"):
                continue
            stage = info.get("stage") or {}
            runs.append({
                "slug": slug,
                "status": info.get("status"),
                "current": info.get("current"),
                "stage_title": stage.get("title", ""),
                "after": info.get("after") or {},
                "stale_evidence": list(info.get("stale_evidence") or []),
            })
        except Exception:
            continue
    return runs

# Canonical record homes (check-methodology.sh CHECK 2 layout): one place to
# count what actually exists, instead of the `ls`/`find` hunts the session did.
RECORD_DIRS = {
    "E": ("docs/experiments",),
    "IR": ("docs/development",),
    "SP": ("docs/development",),
    "S": ("docs/development/stories",),
    "QR": ("docs/quality", "docs/development"),
    "PR": ("docs/development",),
    "STRUCT": ("docs/development/structural",),
}
_MAX_LISTED = 6
_MAX_ARTIFACT_LINES = 6
_PREVIEW_CHARS = 90
# docs_overview bounds (2026-09-25 LIMX session: the agent ran ~70 manual
# ls/find/wc/git probes because the digest said nothing about docs/ — the
# task's actual work area was docs/arge, a non-record tree orient.py never
# mentioned, so the agent concluded "no state" and re-derived everything by
# hand, then re-read README 10x and v0.2 9x because no sizes planned the
# reads). One bounded, read-only scan answers all of it: subdir inventory +
# largest text files with sizes, so windowed reads can be planned upfront.
_MAX_DOCS_SUBDIRS = 12
_MAX_DOCS_FILES = 12
_MAX_DOCS_WALK_FILES = 3000


def _age(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _resolve_tokens(value: str, project_root: pathlib.Path, output_folder: str) -> str:
    """Expand the two ${...} tokens the catalog/config use in path values."""
    text = str(value)
    text = text.replace("{project-root}", str(project_root))
    text = text.replace("{output_folder}", output_folder)
    return text


def _engine():
    """The blackboard engine (None when it cannot be imported — fail-open)."""
    try:
        sys.path.insert(0, str(_PLUGIN_ROOT / "hooks" / "engine"))
        from modules import blackboard as bb  # noqa: PLC0415
        return bb
    except Exception:
        return None


def catalog_digest() -> dict:
    """Catalog facts a router needs without reading the whole CSV."""
    path = _PLUGIN_ROOT / "skills" / "help" / "references" / "help.csv"
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
    except OSError:
        return {"path": str(path), "available": False}
    header, data = rows[0], rows[1:]
    by_code: dict = {}
    skills = []
    required = []
    modules = []
    for row in data:
        if len(row) != len(header):
            continue
        module, skill, display, code = row[0], row[1], row[2], row[3]
        if module not in modules:
            modules.append(module)
        if skill == "_meta":
            continue
        if code:
            by_code.setdefault(code, []).append(f"{module}/{skill}")
        entry = {"module": module, "skill": skill, "display": display,
                 "menu_code": code, "phase": row[7], "required": row[10] == "true",
                 "output_location": row[11], "outputs": row[12]}
        skills.append(entry)
        if entry["required"]:
            required.append(entry)
    # A menu code shared by two skills is the collision that makes a bare
    # "[SP]"/"[CS]" ambiguous (SP = spec AND sprint-planning): the
    # router must qualify those with the module.
    ambiguous = {code: owners for code, owners in sorted(by_code.items())
                 if len(owners) > 1}
    return {"path": str(path), "available": True, "modules": modules,
            "skill_count": len(skills), "ambiguous_menu_codes": ambiguous,
            "required": [{"skill": e["skill"], "display": e["display"],
                          "menu_code": e["menu_code"], "phase": e["phase"],
                          "output_location": e["output_location"],
                          "outputs": e["outputs"]} for e in required],
            "skills": skills}


def record_inventory(project_root: pathlib.Path) -> dict:
    """Count the E→IR→SP→S→QR→PR and STRUCT records that exist (newest first per type).

    Delegates to the engine's state module — the single parser shared with the
    session-start inject and stop's story scan. The fallback here keeps the
    digest alive when the engine tree is missing (standalone CLI use).
    """
    try:
        return _state().record_inventory(project_root)
    except Exception:
        # Mirrors state.RECORD_SCAN_ROOTS and state.record_id_of_stem. The
        # engine is missing — that is why this branch runs — so the roots are
        # restated rather than the digest silently counting a narrower space
        # than the write gate (a legacy/archived record would read as "none").
        roots = ("docs", "metodoloji-output", "_metodoloji-output", "design-artifacts")
        # One grammar for all kinds: a shared `^(E|IR|…)-N.md$` would count
        # SP-026.md once per kind (the first draft reported IR=52, QR=85).
        record_re = re.compile(r"^(?P<kind>[A-Z]+)-(?P<num>\d+)(?:-(?P<slug>.+))?$")
        by_kind: dict = {kind: [] for kind in RECORD_DIRS}
        for rel_root in roots:
            base = project_root / rel_root
            if not base.is_dir():
                continue
            for candidate in base.rglob("*.md"):
                match = record_re.fullmatch(candidate.stem)
                if not match or match.group("kind") not in by_kind:
                    continue
                try:
                    mtime = candidate.stat().st_mtime
                    rel = candidate.parent.relative_to(project_root).as_posix()
                except (OSError, ValueError):
                    continue
                by_kind[match.group("kind")].append((mtime, rel, candidate.name))
        inventory: dict = {}
        for kind, found in by_kind.items():
            found.sort(reverse=True)
            if found:
                inventory[kind] = {
                    "count": len(found),
                    "newest": found[0][2],
                    "dirs": sorted({rel for _ts, rel, _n in found}),
                }
        return inventory


def artifact_dirs(project_root: pathlib.Path, output_folder: str, config: dict) -> dict:
    """Top-level entries of the resolved output folders (no deep recursion)."""
    wanted = {"output_folder": output_folder}
    for module, section in (config.get("modules") or {}).items():
        if not isinstance(section, dict):
            continue
        for key in ("planning_artifacts", "implementation_artifacts",
                    "project_knowledge", "test_artifacts", "design_artifacts"):
            if isinstance(section.get(key), str):
                wanted[f"{module}.{key}"] = _resolve_tokens(
                    section[key], project_root, output_folder)
    out = {}
    seen_paths: dict = {}
    for label, raw in wanted.items():
        path = pathlib.Path(_resolve_tokens(raw, project_root, output_folder))
        resolved = str(path)
        # Every module inherits core's paths, so the same folder arrives under
        # several labels — print each folder once, naming the first label.
        if resolved in seen_paths:
            out[label] = dict(out[seen_paths[resolved]], alias_of=seen_paths[resolved])
            continue
        seen_paths[resolved] = label
        if not path.is_dir():
            out[label] = {"path": resolved, "exists": False}
            continue
        names = sorted(p.name for p in path.iterdir())
        out[label] = {"path": resolved, "exists": True,
                      "entries": names[:_MAX_LISTED], "entry_count": len(names)}
    return out


def docs_overview(project_root: pathlib.Path) -> dict:
    """Bounded docs/ inventory: subdir file counts + largest text files.

    Read-only and fail-open. Covers NON-record trees (docs/arge, docs/design,
    …) the record inventory never mentions — the exact blind spot that sent
    the LIMX session into ~70 manual ls/find/wc probes. Sizes let the agent
    plan windowed reads (offset/limit) instead of re-catting a 15 MB file.
    """
    docs = project_root / "docs"
    if not docs.is_dir():
        return {"available": False}
    try:
        try:
            dir_names = sorted(p.name for p in docs.iterdir()
                               if p.is_dir() and not p.name.startswith("."))
        except OSError:
            dir_names = []
        subdirs: list[dict] = []
        for name in dir_names:
            entry = docs / name
            count = 0
            truncated = False
            try:
                for _root, _dirs, files in os.walk(entry):
                    _dirs[:] = [d for d in _dirs
                                if d not in (".git", "node_modules", "__pycache__")]
                    count += len(files)
                    if count >= _MAX_DOCS_WALK_FILES:
                        truncated = True
                        break
            except OSError:
                continue
            subdirs.append({"name": entry.name, "files": count,
                            "truncated": truncated})
            if len(subdirs) >= _MAX_DOCS_SUBDIRS:
                break
        biggest: list[tuple[int, str]] = []
        try:
            for cand in docs.rglob("*"):
                if len(biggest) > 4000:
                    break
                try:
                    if cand.is_file() and cand.suffix.lower() in (
                            ".md", ".txt", ".mmd", ".yaml", ".yml"):
                        biggest.append((cand.stat().st_size,
                                        str(cand.relative_to(project_root))))
                except OSError:
                    continue
        except OSError:
            pass
        biggest.sort(reverse=True)
        files = [{"path": rel, "bytes": size} for size, rel in biggest[:_MAX_DOCS_FILES]]
        # E-202: the walk stopped at _MAX_DOCS_SUBDIRS with no marker, so a
        # tree with fifteen areas listed twelve and read as complete. The
        # total is counted here (names only, no walk) and rendered as `… +N`.
        return {"available": True, "path": str(docs),
                "subdirs": subdirs, "subdirs_total": len(dir_names),
                "largest": files}
    except Exception:
        return {"available": False}


def handoff_digest(project_root: pathlib.Path) -> dict:
    """Waiting batons with age + preview — read-only (never consumed)."""
    bb = _engine()
    if bb is None:
        return {"available": False}
    try:
        counts = bb.pending_handoff_channels(str(project_root))
    except Exception:
        return {"available": False}
    now = time.time()
    waiting = {}
    for skill, count in sorted(counts.items()):
        try:
            signals = bb.pending_handoffs(str(project_root), skill)
        except Exception:
            signals = []
        oldest = min((float(s.get("ts", 0.0) or 0.0) for s in signals), default=0.0)
        # Same cutter as the chain line (E-191): a hand-off preview used to be
        # a raw slice, so a path or token in it could be cut in the middle.
        text = _clip(signals[0].get("text", "")) if signals else ""
        waiting[skill] = {"count": count, "oldest_age": _age(now - oldest) if oldest else "?",
                          "preview": text,
                          "peek": _board_cmd(project_root, "handoffs", "--skill", skill)}
    return {"available": True, "waiting": waiting, "total": sum(counts.values())}


def install_digest() -> dict:
    """Installed copies of the plugin besides this checkout (duplicate hunt).

    Read-only and fail-open. A real OpenHands session (2026-09-25, LIMX) met
    TWO installs — ``~/.openhands/plugins/installed/metodoloji`` and a
    versioned ``~/.openhands/cache/extensions/metodoloji-*`` copy — and burned
    turns catting SKILL.md from each plus ``find / -name metodoloji`` hunts to
    decide which was canonical. One bounded scan answers it: the canonical
    root is always this checkout (``_PLUGIN_ROOT``); anything else found is a
    shadow candidate the agent must NOT read from.
    """
    canonical = str(_PLUGIN_ROOT)
    found: list[str] = []
    try:
        # Path.home() (not os.path.expanduser): the test seam patches
        # Path.home, and both raise on a missing home — caught below.
        home = pathlib.Path.home()
    except Exception:
        return {"available": False, "canonical": canonical,
                "found": found, "duplicate": False}
    try:
        fixed = home / ".openhands" / "plugins" / "installed" / "metodoloji"
        if fixed.is_dir():
            found.append(str(fixed))
        cache_bases = (
            home / ".claude" / "plugins" / "cache" / "yunusgungor" / "metodoloji",
            home / ".openhands" / "cache" / "extensions",
        )
        for base in cache_bases:
            try:
                if not base.is_dir():
                    continue
                for entry in sorted(base.iterdir(), key=lambda q: q.name):
                    try:
                        if entry.is_dir():
                            found.append(str(entry))
                    except OSError:
                        continue
            except OSError:
                continue
    except Exception:
        return {"available": False, "canonical": canonical,
                "found": found, "duplicate": False}
    try:
        canon_resolved = str(pathlib.Path(canonical).resolve())
    except Exception:
        canon_resolved = canonical
    shadows = []
    for f in found:
        try:
            same = str(pathlib.Path(f).resolve()) == canon_resolved
        except Exception:
            same = (f == canonical)
        if not same:
            shadows.append(f)
    return {"available": True, "canonical": canonical,
            "found": found, "duplicate": bool(shadows), "shadows": shadows,
            "shadow_count": len(shadows)}


_HOT_ID_RE = re.compile(r"^([A-Z]+)-(\d+)$")


def hot_record_dangling(project_root: pathlib.Path, hot) -> bool:
    """True when the hot key names a chain record id with no file on disk.

    Catches the reset-session shape: the board still claims E-001
    in-progress while docs/experiments/ holds no E-001*.md (record deleted
    or never created, board kept the claim). A new session reading the
    digest would otherwise believe the run is live.

    The key and the filename compare canonically through the state module's
    one id reader, so hot `E-9` is grounded by the file `E-009.md` (and a
    slug-suffixed sibling, `E-001-logger-migration.md`). The literal
    `{key}*.md` glob this replaces read a differently-padded spelling as
    "no record", which is the worst false alarm this warning can give: it
    tells a new session its evidence was deleted when it is on disk.
    """
    try:
        m = _HOT_ID_RE.match(str(hot or ""))
        if not m or m.group(1) not in RECORD_DIRS:
            return False
        kind, num = m.group(1), m.group(2)
        record_id = f"{kind}-{int(num)}"
        return not _state().record_files(project_root, record_id, RECORD_DIRS[kind])
    except (OSError, ValueError, ImportError, AttributeError):
        return False


# --- Chain verdict freshness -------------------------------------------------
# A negative gate verdict ("NOT READY", "INCOMPLETE", …) is only as good as the
# artifacts it judged. The 2026-09-30 graph-engineering-arge session showed the
# cost of believing one blindly: the board's `IR-2026-09-30` key said
# "readiness: NOT READY" because `docs/design/prds/` did not exist yet, the PRD
# landed ~30 minutes later, and the next session's digest still presented the
# old verdict as current — help had to read the readiness report and reason
# the caveat by hand (exactly the re-derivation this digest exists to prevent).
# Same family as status_stale/hot_dangling: name the stale claim and its cure
# instead of surfacing it as live fact.
_STAGE_PREFIXES = (("E-", "E"), ("IR-", "IR"), ("SP-", "SP"), ("S-", "S"),
                   ("QR-", "QR"), ("PR-", "PR"))
# The mirrored relay keys compact_context reads (same order/values it prints).
_STAGE_MIRROR_KEYS = {"E": "methodology.last_experiment",
                      "IR": "methodology.last_ir",
                      "SP": "methodology.last_sp",
                      "S": "methodology.last_story",
                      "QR": "methodology.last_qr",
                      "PR": "methodology.last_pr"}
_NEGATIVE_VERDICT_RE = re.compile(
    r"(INPUTS\s+MISSING|PROVISIONAL|NOT\s+READY|NEEDS\s+WORK|INCOMPLETE|REJECTED)",
    re.IGNORECASE)
# Which relative artifact trees a gate *judges*: IR consumes the planning set
# (PRD/UX/architecture/epics/spec), PR consumes the built set. Keeping the map
# here — not inferred from the verdict text — is what makes the check cheap and
# honest: it can only say "something it gates on changed after the verdict".
_GATE_INPUT_DIRS = {
    "IR": ("docs/design/prds", "docs/design/ux-designs",
           "docs/design/architecture", "docs/planning", "docs/specs"),
    "PR": ("docs/development/stories", "docs/quality", "docs/development"),
}
_STAGE_RERUN_SKILL = {"IR": "check-implementation-readiness",
                      "PR": "production-readiness"}
_MAX_STALE_WALK = 2000
_REPORT_REF_RE = re.compile(r"report:\s*([^\s—]+)")


def _named(items: list[str], limit: int, noun: str) -> str:
    """Name at most `limit` items and count the remainder (E-203).

    A bounded list reads as the whole list unless it says otherwise. Two
    surfaces here printed three shadow installs of however many the scan
    found, so a home with eight cache copies looked like three. The repo's
    `counted_list` owns the convention; the local fallback keeps the marker
    if the engine import fails, so a digest never goes silent.
    """
    try:
        sys.path.insert(0, str(_PLUGIN_ROOT / "hooks" / "engine"))
        from modules.utils import counted_list  # noqa: PLC0415
        return counted_list(items, limit, noun=noun)
    except Exception:
        pass
    shown = ", ".join(items[:limit])
    rest = len(items) - limit
    if rest <= 0:
        return shown
    return f"{shown}, … (+{rest} more {noun}{'' if rest == 1 else 's'})"


def _clip(text: str, limit: int = _PREVIEW_CHARS) -> str:
    """Bound a value with the engine's ONE boundary-aware cutter (E-187/E-191).

    This panel used to cut at `limit - 1` and append `…`, so its own chain line
    read `E-190: APPROVED: measured=1.0 == threshold=1.0
    (GATE-OK-E-190-c112175a6c7fee89850430f3f0f…` (observed 2026-11-21) — a gate
    token sliced mid-hash on the surface a router reads first. The bound is
    delegated to `utils.brief_text`: cut on a word boundary, drop an unclosed
    bracket group whole (a token either survives or is absent), mark the
    elision. Fail-open: an unavailable engine keeps the marked hard cut, so a
    digest never blanks because one import failed.
    """
    text = str(text)
    if len(text) <= limit:
        return text
    try:
        sys.path.insert(0, str(_PLUGIN_ROOT / "hooks" / "engine"))
        from modules.utils import brief_text  # noqa: PLC0415
        return brief_text(text, limit)
    except Exception:
        return text[:limit - 1] + "…"


def chain_runs(project_root: pathlib.Path) -> dict:
    """Newest run key per methodology stage, with its full value + timestamp.

    `compact_context` clips methodology values at 80 chars (the injected-context
    budget) — enough for a hook nudge, not enough to keep the readiness report
    path a router must name (the real digest showed
    `…report: docs/planning/implementation-readi`). Read the snapshot directly
    for the untruncated value and the key's own `updated` stamp, which is what
    the freshness check compares against.
    """
    bb = _engine()
    if bb is None:
        return {}
    try:
        board = bb.read_board(str(project_root))
    except Exception:
        return {}
    runs: dict = {}
    retired_plane = board.get("retired") or {}
    for name, entry in (board.get("keys") or {}).items():
        if name.startswith("methodology.") or not isinstance(entry, dict):
            continue
        if name in retired_plane:
            continue  # E-329: retired run key is withdrawn, not live progress
        for prefix, stage in _STAGE_PREFIXES:
            if not name.startswith(prefix):
                continue
            value = entry.get("value")
            if isinstance(value, list):
                value = f"list[{len(value)}]"
            candidate = {"key": name, "value": str(value or ""),
                         "updated": float(entry.get("updated") or 0.0)}
            current = runs.get(stage)
            if current is None or candidate["updated"] > current["updated"]:
                runs[stage] = candidate
            break
    # Prefer the mirrored relay value for display: `write_key` stamps it as
    # `<run-key>: <value>` (the identity a router must name), while the raw run
    # key holds the bare value. The mirror is written by the same call, so the
    # run key's own stamp stays the freshness reference.
    for stage, mirror_key in _STAGE_MIRROR_KEYS.items():
        entry = (board.get("keys") or {}).get(mirror_key)
        if mirror_key in retired_plane or not isinstance(entry, dict) or stage not in runs:
            continue
        mirrored = str(entry.get("value") or "").strip()
        if mirrored:
            runs[stage]["value"] = mirrored
    return runs


def _newest_input(project_root: pathlib.Path, dirs, exclude: set):
    """(relpath, mtime) of the newest file under `dirs`, or None.

    Bounded walk (same spirit as docs_overview's cap) so a huge tree cannot turn
    the digest into a crawl. `exclude` holds the verdict's own report — a gate
    writes its report and *then* its run key, so that file is never evidence
    that the verdict is out of date.
    """
    newest = None
    walked = 0
    for rel in dirs:
        base = pathlib.Path(project_root) / rel
        if not base.is_dir():
            continue
        for root_dir, _dirnames, filenames in os.walk(base):
            for fn in filenames:
                walked += 1
                if walked > _MAX_STALE_WALK:
                    return newest
                p = pathlib.Path(root_dir) / fn
                try:
                    if str(p.resolve()).replace("\\", "/").lower() in exclude:
                        continue
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                if newest is None or mtime > newest[1]:
                    try:
                        relp = p.relative_to(project_root).as_posix()
                    except ValueError:
                        relp = str(p)
                    newest = (relp, mtime)
    return newest


def gate_verdict_staleness(project_root: pathlib.Path, runs: dict) -> list:
    """Negative gate verdicts whose input artifacts changed after they were issued."""
    stale = []
    for stage, dirs in _GATE_INPUT_DIRS.items():
        run = runs.get(stage)
        if not run or not run["updated"]:
            continue
        verdict = _NEGATIVE_VERDICT_RE.search(run["value"])
        if not verdict:
            continue  # a positive verdict is superseded by a re-run, not by inputs
        exclude = set()
        for m in _REPORT_REF_RE.finditer(run["value"]):
            try:
                exclude.add(str((pathlib.Path(project_root) / m.group(1))
                                .resolve()).replace("\\", "/").lower())
            except OSError:
                continue
        newest = _newest_input(project_root, dirs, exclude)
        if not newest or newest[1] <= run["updated"]:
            continue
        stale.append({
            "stage": stage,
            "key": run["key"],
            "verdict": verdict.group(1).upper(),
            "newer_path": newest[0],
            "newer_by": _age(newest[1] - run["updated"]),
            "verdict_age": _age(time.time() - run["updated"]),
            "rerun": _STAGE_RERUN_SKILL.get(stage, ""),
        })
    return stale


def plan_digest(project_root: pathlib.Path) -> dict:
    """Open Implementation Plans (GRP) — read-only, bounded, fail-open.

    Feed of the same derived progress the guard's plan layer computes. The peek
    reads record files only and NEVER writes the board (a board export cannot
    carry plan progress; only the live digest and the SessionStart context do).
    """
    empty = {"open": [], "count": 0, "line": ""}
    mod = _plan()
    if mod is None:
        return empty
    try:
        rows = mod.open_plans(str(project_root / "docs" / "experiments"),
                              str(project_root))
    except Exception:
        return empty
    return {"open": rows, "count": len(rows),
            "line": "; ".join(row["line"] for row in rows)}


def board_digest(project_root: pathlib.Path) -> dict:
    bb = _engine()
    if bb is None:
        return {"available": False, "chain_values": {}, "verdict_stale": [],
                "plan_progress": [], "memory": {}}
    try:
        ctx = bb.compact_context(str(project_root))
    except Exception:
        return {"available": False, "chain_values": {}, "verdict_stale": [],
                "plan_progress": [], "memory": {}}
    status = str((ctx.get("focus") or {}).get("status", "")).strip()
    hot = ctx.get("hot")
    # The untruncated run-key values + their stamps: compact_context's 80-char
    # clip is right for the hook nudge and wrong for a router (see chain_runs).
    runs = chain_runs(project_root)
    return {
        "available": True,
        "hot": hot,
        "hot_preview": (ctx.get("hot_meta") or {}).get("preview"),
        "hot_updated_age": _age(time.time() - (ctx.get("hot_meta") or {}).get("updated", 0.0))
        if (ctx.get("hot_meta") or {}).get("updated") else None,
        "hot_canvas": (ctx.get("hot_canvas") or {}).get("name"),
        "focus": ctx.get("focus") or {},
        "priority": ctx.get("priority"),
        "chain_progress": ctx.get("methodology") or {},
        # Typed memory: active decisions, procedures, fixes, ideas, direction.
        "memory": ctx.get("memory") or {},
        # Open Implementation Plans (E-068): the board peek carries the same
        # derived progress the session edge does. Read-only — the peek writes
        # NOTHING to the board it peeks at.
        "plan_progress": plan_digest(project_root)["open"],
        "chain_values": {stage: run["value"] for stage, run in runs.items()},
        # The stage's actual run key (`IR-2026-09-30`) — a router must name the
        # key the board holds, not guess the record file's id (`IR-001.md`).
        "chain_keys": {stage: run["key"] for stage, run in runs.items()},
        "key_count": ctx.get("key_count"),
        "canvas_count": ctx.get("canvas_count"),
        "alerts": ctx.get("alerts"),
        # A hot run whose status still says complete is the stale hand-off that
        # misrouted help in the real session: the run is live, the claim
        # says finished.
        "status_stale": bool(hot) and status.lower() in ("complete", "done"),
        # A hot run naming a record id with no file on disk (reset session:
        # board kept E-001 in-progress, docs/experiments/ lost E-001*.md).
        "hot_dangling": hot_record_dangling(project_root, hot),
        # A negative gate verdict the artifacts have outgrown — the 2026-09-30
        # IR-2026-09-30 shape (see gate_verdict_staleness).
        "verdict_stale": gate_verdict_staleness(project_root, runs),
    }


_JEV_RUNTIME = None


def _jev_runtime():
    """Load the Jev validators lazily; orient never calls the transport.

    The readiness check must agree with `jev.py status`, so it asks the
    runtime's own config/key validators instead of mirroring their rules. The
    module is loaded only when `[jev] enabled = true`; nothing on this path
    sends a request or writes budget/cache state.
    """
    global _JEV_RUNTIME
    if _JEV_RUNTIME is None:
        _load("jev_questions", _SCRIPTS_DIR / "jev_questions.py")
        _JEV_RUNTIME = _load("orient_jev_runtime", _SCRIPTS_DIR / "jev_runtime.py")
    return _JEV_RUNTIME


def jev_readiness(project_root: pathlib.Path, config: dict) -> dict:
    """Local-only readiness of the optional Jev surface (no network, no state).

    Uses the runtime's own `config_from_raw` + `load_key` so the digest and
    `jev.py status` can never disagree about egress, surfaces, env/file key
    precedence, key permissions or key validity. Key material is never logged
    or returned; only the error code reaches the NEXT lines.
    """
    jev = config.get("jev")
    if not isinstance(jev, dict):
        return {"enabled": False, "ready": False, "issues": [], "surfaces": []}
    enabled = jev.get("enabled", False)
    if enabled is False:
        return {"enabled": False, "ready": False, "issues": [], "surfaces": []}
    runtime = _jev_runtime()
    try:
        parsed, _warnings = runtime.config_from_raw(jev)
    except runtime.ConfigError:
        return {"enabled": True, "ready": False, "issues": ["config-error"],
                "surfaces": []}
    if not parsed.enabled:
        return {"enabled": False, "ready": False, "issues": [], "surfaces": []}
    issues = []
    if parsed.egress == "off":
        issues.append("egress is off")
    if not parsed.surfaces:
        issues.append("no surfaces listed")
    key, _source, key_error = runtime.load_key(project_root)
    if not key:
        issues.append(key_error or "key absent")
    return {"enabled": True, "ready": not issues, "issues": issues,
            "surfaces": list(parsed.surfaces)}


def build(project_root: pathlib.Path) -> dict:
    """Everything an activating skill needs, in one read-only dict."""
    try:
        config = _resolve_config.resolve(project_root)
    except Exception as exc:  # config resolution must never kill orientation
        config = {"_error": f"{type(exc).__name__}: {exc}"}
    core = config.get("core") or {}
    output_folder = _resolve_tokens(core.get("output_folder", "{project-root}/docs"),
                                    project_root, str(project_root))
    skeleton_state = _skeleton.status(project_root)
    gate_key = pathlib.Path(os.path.expanduser("~")) / ".metodoloji" / "gate-key"
    board = board_digest(project_root)
    plan = plan_digest(project_root)
    handoffs = handoff_digest(project_root)
    catalog = catalog_digest()
    try:
        sprint = _state().sprint_summary(project_root)
    except Exception:
        sprint = {"found": False, "reason": "sprint summary unavailable"}
    try:
        mcp = _state().mcp_inventory(project_root)
        mcp["steering_line"] = _state().mcp_steering_line(mcp)
    except Exception:  # tool discovery must never kill orientation (fail-open)
        mcp = {"servers": [], "sources_checked": [], "count": 0, "steering_line": ""}

    try:
        docs = docs_overview(project_root)
    except Exception:  # docs peek must never kill orientation (fail-open)
        docs = {"available": False}

    try:
        installs = install_digest()
    except Exception:  # install peek must never kill orientation (fail-open)
        installs = {"available": False, "canonical": str(_PLUGIN_ROOT),
                    "found": [], "duplicate": False}

    jev = jev_readiness(project_root, config)

    next_steps = []
    if jev.get("enabled") and not jev.get("ready"):
        next_steps.append(
            f"Jev is enabled in {{project-root}}/docs/config.toml but not ready "
            f"({', '.join(jev.get('issues') or [])}) — run: "
            f"{_plugin_script_cmd('hooks/scripts/jev.py', 'status', '--project-root', project_root)}")
    # Identity, not cosmetics (2026-10-01 graph-engineering-arge session): the
    # run had to work out which name governed its record paths — the config
    # project_name (the plugin base default, itself a leaked project name) or
    # the product it was naming PRD folders after. Run folders are built from
    # {project_name}, so an unset/neutral name silently names artifacts after
    # the plugin default. Name the layer that fixes it.
    project_name = str(core.get("project_name") or "").strip()
    if project_name.lower() in ("", "unconfigured", "project", "project"):
        next_steps.append(
            f"project_name is unset (resolves to '{project_name or '(empty)'}' — the "
            f"plugin's neutral base default) — set core.project_name in "
            f"{{project-root}}/docs/config.toml so run folders and record headers "
            f"name YOUR project, not the plugin default")
    if installs.get("duplicate"):
        shadows = _named(installs.get("shadows") or [], 3, "shadow install")
        next_steps.append(
            f"duplicate plugin installs shadow this checkout: {shadows} — "
            f"use canonical {installs.get('canonical')} verbatim; never "
            f"cat skills/docs from cache paths and never `find /` for the root")
    if handoffs.get("waiting"):
        for skill, info in handoffs["waiting"].items():
            next_steps.append(
                f"unclaimed hand-off for {skill} (waiting {info['oldest_age']}) — "
                f"peek `{info['peek']}`, then consume it")
    if not skeleton_state["installed"] and not skeleton_state["problems"]:
        next_steps.append(
            f"record skeleton not installed — run: "
            f"{_skeleton.install_command(project_root)}")
    for problem in skeleton_state["problems"]:
        next_steps.append(
            f"skeleton/marker drift: {problem} — repair: "
            f"{_skeleton.install_command(project_root)}")
    if board.get("status_stale"):
        next_steps.append(
            f"board focus says '{board['focus'].get('status')}' while "
            f"'{board['hot']}' is hot — the run is live; write "
            f"`{_board_cmd(project_root, 'write', '--key', 'status', '--value', 'in-progress', '--type', 'state')}`")
    if board.get("hot_dangling"):
        next_steps.append(
            f"board hot run '{board['hot']}' names no record file — the run "
            f"was reset or its record deleted while the board kept the "
            f"claim. Either re-create the record or clear the stale focus: "
            f"`{_board_cmd(project_root, 'hot', '--clear')}`")
    for sv in board.get("verdict_stale") or []:
        # A gate verdict is a snapshot verdict, not a permanent one: name the
        # superseding artifact and the re-run so no session (and no help turn)
        # has to read the gate report to work out whether it still holds.
        next_steps.append(
            f"{sv['stage']} verdict stale — '{sv['key']}' says {sv['verdict']} "
            f"({sv['verdict_age']} ago) but {sv['newer_path']} changed "
            f"{sv['newer_by']} after it; re-run {sv['rerun']} before trusting "
            f"the {sv['stage']} verdict")

    # When open kernel workflow runs exist, derive NEXT from engine.next_stage;
    # otherwise preserve the existing sprint/record-inventory NEXT calculation.
    wf_runs = workflow_next(project_root)
    if wf_runs:
        for wr in wf_runs:
            slug = wr["slug"]
            status = wr.get("status") or "active"
            current = wr.get("current") or "(none)"
            after = wr.get("after") or {}
            if status == "blocked":
                next_steps.append(
                    f"workflow '{slug}' is blocked at '{current}' — "
                    f"resolve the block before resuming")
            elif after.get("decision") == "advance" and after.get("stage"):
                next_steps.append(
                    f"workflow '{slug}' current stage '{current}' — "
                    f"next stage from kernel: '{after['stage']}'")
            elif after.get("decision") == "end":
                next_steps.append(
                    f"workflow '{slug}' current stage '{current}' — "
                    f"final stage (kernel ends the run after it)")
            else:
                next_steps.append(
                    f"workflow '{slug}' current stage '{current}' ({status})")
            if wr.get("stale_evidence"):
                next_steps.append(
                    f"workflow '{slug}' has stale evidence on "
                    f"{', '.join(wr['stale_evidence'])} — re-verify before advancing")
    elif sprint.get("found"):
        stories = sprint.get("stories") or {}
        in_review = sorted(k for k, s in stories.items() if s == "review")
        in_prog = sorted(k for k, s in stories.items() if s == "in-progress")
        # E-201: these two lists were sliced at three with no marker, so a
        # board with five review and five in-progress stories produced three
        # steps each and read as the whole backlog (live, 2026-11-22: ten
        # stories in flight, six named). Name the three and count the rest —
        # the following step is what makes the truncation visible.
        step_limit = 3
        for k in in_review[:step_limit]:
            next_steps.append(
                f"story {k} sits in 'review' — run code-review (its "
                f"verdict is the only thing that moves it to done)")
        if len(in_review) > step_limit:
            next_steps.append(
                f"{len(in_review) - step_limit} more stories also sit in "
                f"'review' (the sprint file lists {len(in_review)}) — review "
                f"them before opening anything new")
        for k in in_prog[:step_limit]:
            next_steps.append(
                f"story {k} is in-progress — resume it or mark it honestly "
                f"before opening anything new")
        if len(in_prog) > step_limit:
            next_steps.append(
                f"{len(in_prog) - step_limit} more stories are also in-progress "
                f"(the sprint file lists {len(in_prog)}) — resume or close them "
                f"before opening anything new")
        for epic_key, prog in sorted((sprint.get("epic_progress") or {}).items()):
            epic_status = (sprint.get("epics") or {}).get(epic_key, "")
            plan_entry = (sprint.get("epic_plan") or {}).get(epic_key) or {}
            planned = plan_entry.get("slices")
            if prog["total"] and epic_status == "in-progress" and prog["done"] == prog["total"]:
                if planned:
                    # "Every story done" was measured over the sprint file's
                    # membership, which lists only stories that already have a
                    # draft. Three planned-but-unwritten slices hid behind two
                    # done ones, and the digest advised a roll-up that would
                    # have been a false claim. Name the plan instead of
                    # asserting completion from the subset.
                    next_steps.append(
                        f"{epic_key}: all {prog['total']} stories listed in "
                        f"sprint-status are done, but {plan_entry['path']} plans "
                        f"{planned} slices — resolve the plan→record mapping "
                        f"(does every slice have a record?) before rolling the "
                        f"epic up; the sprint file only lists stories with a draft")
                else:
                    next_steps.append(
                        f"{epic_key}: every story done — roll the epic up to done "
                        f"in sprint-status and run retrospective "
                        f"(no epic plan on disk — this counts the sprint file only)")
            elif prog["total"] and epic_status == "done" and prog["done"] < prog["total"]:
                next_steps.append(
                    f"{epic_key}: marked done but {prog['total'] - prog['done']} "
                    f"story/stories are not — fix the status before planning on")
        if not any(s.startswith("story ") or s.startswith("epic-")
                   for s in next_steps):
            ready = sorted(k for k, s in stories.items() if s == "ready-for-dev")
            if ready:
                next_steps.append(
                    f"next ready story: {ready[0]} — open it with dev-story")

    # MCP steering (2026-09-24 request: "metodoloji must be willing to discover
    # and route to installed, active MCP servers"). One line per case, never a
    # dump: name what exists so the run reaches for it; when nothing is
    # configured, offer to add one only if the coming work plausibly fits —
    # never as a mandatory step. Healthiness stays the harness's answer; the
    # digest only proves what is configured and enabled.
    enabled = [s for s in (mcp.get("servers") or []) if s.get("enabled")]
    disabled_count = len(mcp.get("servers") or []) - len(enabled)
    if enabled:
        # E-224: the MCP server list sliced at four with a hand-rolled
        # `… (+N more server(s))`, duplicating counted_list's job and its
        # plural rule. Route through the common limiter so the remainder
        # carries its unit and true count.
        names = _named([f"`{s['name']}`" for s in enabled], 4, "server")
        next_steps.append(
            f"mcp servers reachable this session: {names}"
            + " — prefer them for the work they serve (repo search, docs lookup, "
              "browser, issue trackers); do not re-derive by hand what a server "
              "already provides")
    elif disabled_count:
        # All configured servers are disabled: "none configured" would be false
        # and push the user into re-adding what already exists — the honest
        # signal is the enable step.
        next_steps.append(
            f"{disabled_count} MCP server(s) configured but all disabled — enable "
            "the ones the coming work needs in their harness config; they surface "
            "here once active")
    elif mcp.get("sources_checked"):
        next_steps.append(
            "no MCP servers configured — if the coming work would clearly benefit "
            "from one (docs lookup, browser automation, repo indexing), offer to "
            "add it to .mcp.json (project) or the harness's user config; otherwise "
            "proceed tool-free")

    return {
        "plugin_root": str(_PLUGIN_ROOT),
        "plugin_version": _skeleton.plugin_version(_PLUGIN_ROOT),
        "project_root": str(project_root),
        "core": core,
        # The skills' `{date}` token (frontmatter, record headers) — one source
        # for it, so a run never needs a second config read just for today.
        "today": _dt.date.today().isoformat(),
        "modules": config.get("modules") or {},
        "module_codes": sorted((config.get("modules") or {}).keys()),
        "artifacts": artifact_dirs(project_root, output_folder, config),
        "records": record_inventory(project_root),
        "chain_runs": chain_runs(project_root),
        "sprint": sprint,
        "mcp": mcp,
        "board": board,
        "workflow_runs": wf_runs,
        "plan": {"open": plan["open"], "count": plan["count"],
                 "line": plan["line"]},
        "handoffs": handoffs,
        "docs": docs,
        "installs": installs,
        "skeleton": skeleton_state,
        "gate_key": {"path": str(gate_key), "present": gate_key.is_file()},
        "catalog": catalog,
        "jev": jev,
        "next_steps": next_steps,
    }


def _memory_line(memory: dict) -> str:
    """One bounded text line for active typed memory, with non-current labels."""
    rows = []
    for typ in memory or {}:
        for item in (memory.get(typ) or [])[:2]:
            verdict = str(item.get("verdict") or "").upper()
            label = str(item.get("label") or verdict or "")
            suffix = f" [{label}]" if verdict and verdict != "CURRENT" else ""
            rows.append(f"{typ} {item.get('key')}: "
                        f"{_clip(item.get('preview', ''))}{suffix}")
    return " | ".join(rows[:8])


def _print_text(digest: dict) -> None:
    print(f"METODOLOJI orient — plugin v{digest['plugin_version']}")
    print(f"  {{metodoloji-root}}: {digest['plugin_root']}")
    print(f"  {{project-root}}  : {digest['project_root']}")
    core = digest["core"]
    if core:
        print(f"  core            : name={core.get('project_name', '?')} "
              f"lang={core.get('communication_language', '?')} "
              f"doc_lang={core.get('document_output_language', '?')} "
              f"user={core.get('user_name', '?')} date={digest['today']}")
        print(f"                    output_folder={core.get('output_folder', '?')}")
    print(f"  modules         : {', '.join(digest['module_codes']) or '(none)'}")

    printed = 0
    for label, info in digest["artifacts"].items():
        if info.get("alias_of"):
            continue  # same folder as an earlier label — already printed
        if printed >= _MAX_ARTIFACT_LINES:
            print(f"  artifacts       : … ({len(digest['artifacts'])} resolved paths; "
                  "--json for the rest)")
            break
        printed += 1
        if not info["exists"]:
            print(f"  {label:24}: (missing) {info['path']}")
            continue
        shown = ", ".join(info["entries"])
        more = "" if info["entry_count"] <= _MAX_LISTED else \
            f" … +{info['entry_count'] - _MAX_LISTED}"
        print(f"  {label:24}: {info['path']} — {shown}{more}")

    if digest["records"]:
        line = " ".join(f"{kind}={info['count']} (newest {info['newest']})"
                        for kind, info in sorted(digest["records"].items()))
        print(f"  records         : {line}")
    # SP has TWO concrete forms (the 2026-10-01 fikir session flagged the gap:
    # the agent read "SP yok" as "sprint planning skipped", then mis-read the
    # catalog's required column as a hard CS prerequisite to compensate):
    # 1. the SP-*.md gate record (quality gate 2 looks for it, §6 formats it,
    #    _template_SP.md is its template — written by the sprint-planning close
    #    since this surface's fix), and
    # 2. the sprint heartbeat `SP-<sequence>` on the board (methodology.last_sp).
    # Sprint planning legitimately produces ONLY form 2 mid-implementation when
    # it refreshes an existing sprint. Name the split so a router never has to
    # re-derive it — an SP heartbeat without a record file is a REFRESH, not a
    # skipped stage.
    sp_runs = (digest.get("chain_runs") or {}).get("SP") or {}
    sp_record = (digest.get("records") or {}).get("SP") or {}
    if sp_runs and not sp_record and digest["records"]:
        print(f"  sprint          : SP heartbeat {sp_runs.get('key', '?')} on board, "
              "no SP-*.md gate record — an existing sprint was refreshed "
              "(sprint-status.yaml is the artifact; the record is written by "
              "the sprint-planning close when scope is first cut)")
    elif not sp_record and digest["records"]:
        print("  sprint          : (no SP gate record and no SP heartbeat on the "
              "board — sprint-planning has not run yet; catalog `required` "
              "is a PHASE gate for closing phase 4, not a create-story "
              "prerequisite — CS offers a specific-story path without it)")

    sprint = digest.get("sprint") or {}
    if sprint.get("found"):
        line = _state().format_sprint_line(sprint)
        if line:
            print(f"  {line}")
    elif not digest["records"]:
        print("  records         : none yet (docs/experiments, docs/development, "
              "docs/quality)")

    board = digest["board"]
    if board.get("available"):
        focus = board.get("focus") or {}
        flag = "  ← STALE (hot run must claim in-progress)" if board["status_stale"] else ""
        if board.get("hot_dangling"):
            flag += "  ← DANGLING (hot run names no record file)"
        if board.get("verdict_stale"):
            flag += "  ← STALE VERDICT (" + ", ".join(
                sv["stage"] for sv in board["verdict_stale"]) + ")"
        print(f"  board           : hot={board['hot'] or '(none)'} "
              f"status={focus.get('status') or '(unset)'} "
              f"scope={focus.get('scope') or '(unset)'} "
              f"keys={board['key_count']} canvases={board['canvas_count']} "
              f"alerts={board['alerts']}{flag}")
        if board.get("hot_preview"):
            print(f"                    hot preview: {board['hot_preview']}")
        if board.get("hot_canvas"):
            print(f"                    hot canvas: {board['hot_canvas']}")
        # Prefer the untruncated run-key values (chain_values); fall back to the
        # 80-char compact_context view when no run key exists. Each value is
        # clipped with an explicit `…` so a mangled path is never mistaken for
        # the report path a router is asked to name.
        chain_source = board.get("chain_values") or board.get("chain_progress") or {}
        if chain_source:
            chain = " | ".join(f"{k}: {_clip(v)}" for k, v in chain_source.items())
            print(f"                    chain: {chain}")
        _mem_line = _memory_line(board.get("memory") or {})
        if _mem_line:
            print(f"                    memory: {_mem_line}")
        for sv in board.get("verdict_stale") or []:
            print(f"                    stale verdict: {sv['key']} = {sv['verdict']} "
                  f"({sv['verdict_age']} ago) but {sv['newer_path']} changed "
                  f"{sv['newer_by']} after — re-run {sv['rerun']}")
        # Open plans (E-068): the same line the session edge injects — a
        # resumed multi-file operation sees what its plan has left.
        for row in board.get("plan_progress") or []:
            print(f"                    plan: {row['line']}")
    else:
        print("  board           : (engine unavailable — no blackboard peek)")

    mcp = digest.get("mcp") or {}
    if mcp.get("steering_line"):
        print(f"  {mcp['steering_line']}")
        enabled = [s for s in (mcp.get("servers") or []) if s.get("enabled")]
        # E-212: this line named three of the enabled servers' config files with
        # no count — and five servers from one `.mcp.json` printed the same path
        # three times, so a five-server session showed one source and withheld
        # two silently. Dedupe by config source, then count what the bound cut.
        sources = list(dict.fromkeys(str(s.get("source") or "") for s in enabled))
        print("                    sources: " + _named(sources, 3, "source"))
    elif mcp.get("servers"):
        print(f"  mcp             : {len(mcp['servers'])} configured (all disabled) "
              "— enable what the work needs in the harness config")
    elif mcp.get("sources_checked"):
        print("  mcp             : none configured — offer to add one if the "
              "work fits (.mcp.json / harness user config)")

    handoffs = digest["handoffs"]
    if handoffs.get("available"):
        if handoffs["waiting"]:
            for skill, info in handoffs["waiting"].items():
                print(f"  handoff         : {skill} ({info['count']}, oldest "
                      f"{info['oldest_age']}) — {info['preview']}")
                print(f"                    peek: {info['peek']}")
        else:
            print("  handoff         : none waiting")
    docs = digest.get("docs") or {}
    if docs.get("available"):
        listed = docs.get("subdirs") or []
        subs = ", ".join(
            f"{s['name']} ({s['files']}{'+' if s['truncated'] else ''})"
            for s in listed)
        total = docs.get("subdirs_total", len(listed))
        if total > len(listed):
            # E-218: the walk stopped at _MAX_DOCS_SUBDIRS with a bare `… +N`
            # that named no unit, so a tree with fifteen areas read as twelve
            # complete. Name the unit (area) and the true count.
            extra = total - len(listed)
            marker = f"… (+{extra} more area{'s' if extra != 1 else ''})"
            subs = (subs + ", " + marker) if subs else marker
        print(f"  docs            : {docs['path']} — {subs or '(empty)'}")
        largest = docs.get("largest") or []
        for f in largest[:_MAX_LISTED]:
            kb = f["bytes"] / 1024
            size = f"{kb:.0f}KB" if kb < 1024 else f"{kb / 1024:.1f}MB"
            print(f"                    {size:>8}  {f['path']}")
        if len(largest) > _MAX_LISTED:
            print(f"                    … +{len(largest) - _MAX_LISTED} more by size "
                  f"(all {len(largest)} are in docs.largest)")
        print("                    → read large files windowed (offset/limit), "
              "never re-cat a file you already read")
    installs = digest.get("installs") or {}
    if installs.get("duplicate"):
        print(f"  installs        : DUPLICATE — shadows: "
              f"{_named(installs.get('shadows') or [], 3, 'shadow install')}")
        print(f"                    → canonical is {installs.get('canonical')}; "
              f"never read skills/docs from cache paths, never `find /`")
    skeleton = digest["skeleton"]
    print(f"  skeleton        : {'installed' if skeleton['installed'] else 'NOT installed'}"
          f" (marker {'present' if skeleton['marker_present'] else 'absent'})"
          + ("" if skeleton['installed'] else
             f" — run: {_skeleton.install_command(digest['project_root'])}"))
    print(f"  gate_key        : {'present' if digest['gate_key']['present'] else 'MISSING'}"
          f" ({digest['gate_key']['path']})")
    catalog = digest["catalog"]
    if catalog.get("available"):
        print(f"  catalog         : {catalog['skill_count']} skills / "
              f"{len(catalog['modules'])} modules — "
              f"{catalog['path']}")
        if catalog["ambiguous_menu_codes"]:
            ambiguous = catalog["ambiguous_menu_codes"]
            pairs = ", ".join(
                f"{code} ({' vs '.join(owners)})"
                for code, owners in list(ambiguous.items())[:_MAX_LISTED])
            print(f"  ambiguous codes : {pairs}")
            if len(ambiguous) > _MAX_LISTED:
                # E-219: the menu-code list sliced at _MAX_LISTED with no
                # count, so a catalog with twenty ambiguous codes read as six.
                extra = len(ambiguous) - _MAX_LISTED
                print(f"                    … (+{extra} more ambiguous "
                      f"code{'s' if extra != 1 else ''})")
            print("                    → qualify a menu code with its module when "
                  "two skills share it")
    jev = digest.get("jev") or {}
    if jev.get("enabled"):
        state = "ready" if jev.get("ready") else \
            "NOT ready — " + ", ".join(jev.get("issues") or [])
        surfaces = ", ".join(jev.get("surfaces") or [])
        print(f"  jev             : enabled ({state})"
              + (f" — surfaces: {surfaces}" if surfaces else ""))
    for step in digest["next_steps"]:
        print(f"  NEXT            : {step}")
    if not digest["next_steps"]:
        print("  NEXT            : no live signal — route from the board + catalog above")


_USAGE_VALUE_FLAGS = ("--project-root", "-p")
_USAGE_BOOL_FLAGS = ("--json",)
_USAGE_PLACEHOLDERS = {
    "--project-root": "<project-root>",
    "-p": "<project-root>",
}


def _usage_remedy(raw_argv: list[str]) -> str:
    """Anchored, runnable completion of a usage refusal (E-530).

    argparse printed a bare `usage: orient.py` block plus expected-one-argument
    or unrecognized-argument errors with no script path and no fillable
    invocation, so a caller in another cwd rebuilt the flag set. Keep supplied
    --json flags and the supplied project root in order, resolve a supplied
    root path, replace a dangling root with a quoted placeholder, drop unknown
    flags, anchor at this script's absolute path and drop the bare usage block.
    """
    value_flags = set(_USAGE_VALUE_FLAGS)
    bool_flags = set(_USAGE_BOOL_FLAGS)
    parts: list[str] = []
    root_seen = False
    root_value: str | None = None
    index = 0
    while index < len(raw_argv):
        token = raw_argv[index]
        flag = ""
        value: str | None = None
        if token in value_flags:
            flag = token
            if (index + 1 < len(raw_argv)
                    and (not raw_argv[index + 1].startswith("-")
                         or raw_argv[index + 1] == "-")):
                value = raw_argv[index + 1]
                index += 2
            else:
                index += 1
        elif token.startswith("--") and "=" in token:
            name, candidate = token.split("=", 1)
            if name in value_flags:
                flag = name
                value = candidate
            elif name in bool_flags:
                if name not in parts:
                    parts.append(name)
            index += 1
        elif token in bool_flags:
            if token not in parts:
                parts.append(token)
            index += 1
        else:
            index += 1
        if not flag:
            continue
        if flag in value_flags:
            root_seen = True
            root_value = value
    if root_seen and root_value is not None and root_value.strip():
        root_text = str(pathlib.Path(root_value).resolve())
    else:
        root_text = _USAGE_PLACEHOLDERS["--project-root"]
    parts += ["--project-root", root_text]
    return " ".join(
        ["python3", shlex.quote(str(pathlib.Path(__file__).resolve()))]
        + [shlex.quote(part) for part in parts])


class _AnchoredParser(argparse.ArgumentParser):
    """Report usage errors as an anchored, runnable remedy (E-530)."""

    _raw_argv: list[str] = []

    def error(self, message: str) -> None:  # type: ignore[override]
        command = _usage_remedy(type(self)._raw_argv)
        print(f"ERROR: {message} — run `{command}`", file=sys.stderr)
        raise SystemExit(2)


def main() -> int:
    raw_argv = list(sys.argv[1:])
    _AnchoredParser._raw_argv = raw_argv
    parser = _AnchoredParser(
        description="Read-only orientation digest: plugin root, resolved paths, "
                    "board focus, waiting batons, records, skeleton, catalog.",
    )
    parser.add_argument("--project-root", "-p", default=None,
                        help="Target project root (default: CLAUDE_PROJECT_DIR / "
                             "OPENHANDS_PROJECT_DIR / cwd)")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    args = parser.parse_args(raw_argv)

    project_root = _skeleton.resolve_project_root(args.project_root)
    digest = build(project_root)
    if args.json:
        print(json.dumps(digest, indent=2, ensure_ascii=False))
    else:
        _print_text(digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
