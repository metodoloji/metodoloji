"""Read-only board diagnostics and explicit lifecycle alert posting."""

from __future__ import annotations

import re

from .utils import brief_text

# --- doctor (one-glance diagnostic) ---------------------------------------------------
_DOCTOR_CAP_WARN_PCT = 90  # warn when a plane is this close to its cap
_DIRECTION_STALE_DAYS = 30  # a declared project direction older than this is stale


def _linked_within(links: list, node: str, target: str, max_hops: int = 2,
                   retired=None) -> bool:
    """True when `target` is reachable from `node` in the undirected link graph
    within `max_hops` hops (bounded walk; never raises).

    `retired` optionally names withdrawn nodes (keys and ``canvas:<name>``
    nodes); a walk does not pass through them (E-373).
    """
    if not node or not target:
        return False
    seen = {node}
    frontier = {node}
    for _ in range(max_hops):
        nxt = set()
        for link in links or []:
            if not isinstance(link, dict):
                continue
            a, b = link.get("a"), link.get("b")
            if a in frontier and b and b not in seen:
                if not (retired and retired(b)):
                    nxt.add(b)
            if b in frontier and a and a not in seen:
                if not (retired and retired(a)):
                    nxt.add(a)
        if target in nxt:
            return True
        if not nxt:
            return False
        seen.update(nxt)
        frontier = nxt
    return False

#: A run key named by date rather than by record number (`IR-2026-12-02`). The
#: relay uses both spellings; only the record-number form names a file.
_DATE_RUN_KEY_RE = re.compile(r"^[A-Z]+-\d{4}-\d{1,2}-\d{1,2}$")


def _cap_keys_target(cap: int) -> int:
    """The key count at which the keys warning stops firing.

    Derived from the same `used*100 < PCT*cap` test the loop applies, so the
    remedy's target cannot drift from the warning's own threshold (E-246).
    """
    target = 0
    while (target + 1) * 100 < _DOCTOR_CAP_WARN_PCT * cap:
        target += 1
    return target

# E-117: the drift check normalizes the time-based handoff TTL before comparing
# the snapshot with the replayed log. The marker lets the census bench prove it
# is measuring the shipped comparator (and keeps the pre-fix control separate).
_DRIFT_TTL_NORMALIZED = True

def _doctor_board_cmd(*args: str, project_root: str | None = None) -> str:
    """Runnable plugin-anchored blackboard command for doctor remedies (E-433/E-437)."""
    from .utils import plugin_script_cmd as _plugin_cmd
    parts = [str(a) for a in args]
    if project_root:
        parts += ["--project-root", str(project_root)]
    return _plugin_cmd("hooks/scripts/blackboard.py", *parts)


def _focus_stale_remedy(project_root: str | None = None) -> str:
    """Runnable plugin-anchored status write for a stale focus warning (E-434/E-437)."""
    return "run `" + _doctor_board_cmd(
        "write", "--key", "status", "--value", "in-progress",
        "--type", "state", project_root=project_root) + "`"


def _stale_handoff_remedy(obsolete: bool, project_root: str | None = None) -> str:
    """Runnable plugin-anchored remedy text for a stale hand-off warning (E-430/E-437)."""
    if obsolete:
        return (
            "retire them (`"
            + _doctor_board_cmd("handoff-retire",
                                 "--retire", "<key>", "--reason", "<why>",
                                 project_root=project_root)
            + "`) or re-post, then consume the channel")
    return (
        "claim via `"
        + _doctor_board_cmd("handoffs", "--skill", "<downstream>",
                            project_root=project_root)
        + "`, then consume with `"
        + _doctor_board_cmd("consume", "--channel", "handoff.<downstream>",
                            project_root=project_root)
        + "`")

def _doctor_age(ts: float) -> str:
    """Human age of a timestamp ('2s', '5m', '3h', '6d')."""
    from . import blackboard as _board_api
    time = _board_api.time
    if not ts:
        # No stamp at all (an empty board) is not 1970 — say so instead of
        # rendering a 57-year age the operator would have to disbelieve.
        return "unknown"
    age = int(max(0, time.time() - (ts or 0)))
    if age < 60:
        return f"{age}s"
    if age < 3600:
        return f"{age // 60}m"
    if age < 86400:
        return f"{age // 3600}h"
    return f"{age // 86400}d"

def _doctor_drift(paths: dict, board: dict) -> dict:
    """Snapshot vs event-log replay comparison (tool-stamped keys excluded:
    last_tool.* are event-sourced like everything else; excluded here because
    they are high-churn skill-side touch stamps, not meaningful state for
    drift)."""
    from . import blackboard as _board_api
    _replay_events = _board_api._replay_events
    # `rotate` archives the stream and resets it, and the truncation guard drops
    # the oldest rows at MAX_EVENTS. The retained window is then a SUFFIX of the
    # history the snapshot folds: a replay of it can neither reproduce the
    # snapshot nor prove a divergence (an archived `key-forget` or `consume`
    # reads as an extra entry). Equality therefore reported the board's own
    # maintenance as DRIFT, and the remedy it names would have DELETED live
    # state (E-125). A suffix is reported as unverifiable instead.
    # shortcut: after the first rotate/cap the check stays silent, because a
    # partial stream carries no evidence either way; upgrade if the archive
    # becomes part of the replay.
    if not _board_api._log_covers_history(paths):
        return {"in_sync": True, "status": "info", "stream": "partial"}
    replay = _replay_events(paths)
    # E-117: the fold prunes handoff signals past their 24-hour TTL on every
    # replay, while the snapshot is only pruned on the next mutation (reads stay
    # side-effect free). Apply the SAME time rule to both representations here,
    # so an idle board's expired signal — not a divergence — cannot read as
    # DRIFTED. Only the TTL is normalized; every other difference still fails.
    now = _board_api.time.time()
    ttl = _board_api.HANDOFF_SIGNAL_TTL_SECONDS

    def norm(b: dict) -> dict:
        keys = {k: v for k, v in b["keys"].items() if v.get("type") != "tool"}
        alerts = [
            a for a in b.get("alerts", [])
            if not (a.get("kind") == "handoff"
                    and now - float(a.get("ts", 0.0) or 0.0) > ttl)
        ]
        # TTL cleanup withdraws an expired hand-off's open_handoffs entry
        # (E-360), so the same time rule normalizes the ledger here.
        open_handoffs = {}
        for _recv, _entries in (b.get("open_handoffs") or {}).items():
            _kept = [
                e for e in _entries
                if not (isinstance(e, (list, tuple)) and len(e) >= 2
                        and now - float(e[1] or 0.0) > ttl)
            ]
            if _kept:
                open_handoffs[_recv] = _kept
        # Every event-sourced plane belongs in the comparison; omitting the
        # freshness, watcher or contribution planes hid snapshot loss there
        # (E-335).
        return {"keys": keys, "tags": b["tags"],
                "contributions": b.get("contributions", []),
                "canvases": b["canvases"],
                "consumed": b.get("consumed", {}),
                "open_handoffs": open_handoffs,
                "links": b["links"], "subscriptions": b["subscriptions"],
                "alerts": alerts, "hot": b["hot"],
                "hot_canvas": b["hot_canvas"],
                "watchers": b.get("watchers", {}),
                "witness": b.get("witness", {}),
                "retired": b.get("retired", {})}

    in_sync = norm(replay) == norm(board)
    return {"in_sync": in_sync, "status": "ok" if in_sync else "warn"}

def doctor(project_root: str, *, post: bool = False) -> dict:
    """One-glance diagnostic for the whole board: gate, snapshot, event log,
    state counts, cap usage, focus, chain health, FRESHNESS, integrity
    (snapshot/event drift, tmp residue) and watch paths. Verdict is HEALTHY iff
    no warnings.

    NEW: Supports --rotate flag to archive old event logs (MEDIUM #1)
    NEW: Includes record ID uniqueness check (MEDIUM #2 / ISSUE #61)
    NEW: Detects stale sessions (SessionStart without Stop) (MEDIUM #5 / ISSUE #64)
    NEW (E-053): reports the derived freshness of every waiting claim, and — when
    `post=True` — PRODUCES the lifecycle alerts the board's taxonomy declares
    (`witness_stale`, `cascade_invalidation`, `stale_session`). The default stays
    read-only: a diagnostic must not mutate the thing it measures.
    """
    from . import blackboard as _board_api
    MAX_ALERTS = _board_api.MAX_ALERTS
    MAX_CANVASES = _board_api.MAX_CANVASES
    MAX_CELLS = _board_api.MAX_CELLS
    MAX_CONTRIBUTIONS = _board_api.MAX_CONTRIBUTIONS
    MAX_EVENTS = _board_api.MAX_EVENTS
    MAX_KEYS = _board_api.MAX_KEYS
    MAX_LINKS = _board_api.MAX_LINKS
    MAX_SUBSCRIPTIONS = _board_api.MAX_SUBSCRIPTIONS
    MAX_TAGS = _board_api.MAX_TAGS
    _replay_events = _board_api._replay_events
    _doctor_age = _board_api._doctor_age
    _doctor_drift = _board_api._doctor_drift
    _post_lifecycle_alerts = _board_api._post_lifecycle_alerts
    board_paths = _board_api.board_paths
    chain_health = _board_api.chain_health
    fr = _board_api.fr
    json = _board_api.json
    os = _board_api.os
    pathlib = _board_api.pathlib
    pending_handoff_freshness = _board_api.pending_handoff_freshness
    re = _board_api.re
    read_board = _board_api.read_board
    time = _board_api.time
    waiting_hop_rows = _board_api.waiting_hop_rows
    stale_session_hours: int | None = None
    paths = board_paths(project_root)
    warnings = []
    board = read_board(project_root)

    # gate
    gate_known, gate_on = True, True
    try:
        from .config import blackboard_enabled
        gate_on = bool(blackboard_enabled())
    except Exception:
        gate_known = False

    # event log
    lines = garbage = 0
    entries, garbage = _board_api.event_stats(paths)
    lines = len(entries)
    events_exist = lines > 0
    if garbage:
        warnings.append(f"event log carries {garbage} unparseable line(s) "
                        "(tolerated, but investigate the writer)")
    # Rotation hint (MEDIUM #1 / ISSUE #60 surface): _truncate_events_if_needed
    # silently keeps the newest MAX_EVENTS lines at every mutation; the
    # operator-facing surface for "the log hit its bound and history was
    # dropped" is this warning, pointing at `rotate` (archive + fresh log).
    if events_exist and lines >= MAX_EVENTS:
        warnings.append(f"event log at bound ({lines}/{MAX_EVENTS} lines) — "
                        "oldest events were already dropped by the truncation "
                        f"guard; archive history with "
                        f"`{_doctor_board_cmd('rotate', project_root=project_root)}`")

    # caps
    cells_per_canvas = {name: len(cv.get("cells", {}))
                        for name, cv in board["canvases"].items()}
    caps = {
        "keys": (len(board["keys"]), MAX_KEYS),
        "tags": (len(board["tags"]), MAX_TAGS),
        "contributions": (len(board["contributions"]), MAX_CONTRIBUTIONS),
        "canvases": (len(board["canvases"]), MAX_CANVASES),
        "cells": (sum(cells_per_canvas.values()), MAX_CELLS * MAX_CANVASES),
        "links": (len(board["links"]), MAX_LINKS),
        "subscriptions": (len(board["subscriptions"]), MAX_SUBSCRIPTIONS),
        "alerts": (len(board["alerts"]), MAX_ALERTS),
    }
    # "oldest will expire soon" told an operator that state was about to vanish
    # without naming WHICH state or what to do about it — the same sentence the
    # key plane's own eviction notice carried before E-240. The doctor can do
    # better than a promise: the fold's selector is a pure function of the board,
    # so the next victim is computable here, and naming it makes the warning
    # actionable (free that key, or let it go knowingly). A second copy of
    # `min(updated)` would be a rival criterion, so the prediction asks the
    # fold's own `key_eviction_candidate`.
    cap_warnings = []
    next_eviction: str | None = None
    next_alert_eviction: dict | None = None
    for name, (used, cap) in caps.items():
        if used * 100 < _DOCTOR_CAP_WARN_PCT * cap:
            continue
        if name == "keys":
            next_eviction = _board_api.key_eviction_candidate(board)
            # E-246: `unset --key <victim>` frees ONE key, and the warning
            # fires from 90% — on a 122/128 plane that leaves 121 and the same
            # warning returns. The remedy must be the whole sufficient set the
            # fold itself would drop, or it is a treadmill (E-244's rule).
            victims = _board_api.key_eviction_victims(
                board, _cap_keys_target(cap))
            if next_eviction:
                # protected keys are a fixed handful (8 bridges + the focus),
                # so whenever any key is evictable there are enough: the short-
                # by-few case cannot arise while that set stays this small.
                key_args: list[str] = []
                for k in victims:
                    key_args += ["--key", k]
                cap_warnings.append(
                    f"keys {used}/{cap} (≥{_DOCTOR_CAP_WARN_PCT}% — the next "
                    f"write evicts '{next_eviction}', the oldest unprotected "
                    f"key); free {len(victims)} key(s) to clear this with "
                    f"`{_doctor_board_cmd('unset', *key_args, project_root=project_root)}`")
            else:
                # Every remaining key is protected (bridge keys / the hot
                # focus), so the fold has nothing to drop and the plane can
                # grow past its cap. Saying "will expire" here would be false.
                cap_warnings.append(
                    f"keys {used}/{cap} (≥{_DOCTOR_CAP_WARN_PCT}% — all "
                    f"remaining keys are protected (bridge/focus), so nothing "
                    f"will expire; the plane can grow past its cap)")
            continue
        if name == "alerts":
            # Same sentence, same fix: `alerts 32/32 — oldest will expire soon`
            # named nothing, and this pool is SHARED with waiting hand-off
            # signals, so the alert that expires can be another stage's baton
            # (E-243 measured exactly that loss). The fold pops index 0, so the
            # victim is the fold's own head, and `consume --channel` is the one
            # shipped path that drains a slot (`handoff-retire` does NOT remove
            # an alert — it posts a retirement notice, adding one).
            victim = _board_api.alert_eviction_candidate(board)
            next_alert_eviction = victim
            if victim:
                channel = victim.get("channel") or "session"
                kind = victim.get("kind") or "info"
                label = str(victim.get("text") or "")[:60]
                if kind == "handoff":
                    what = (f"a waiting hand-off signal ({channel}) "
                            f"'{label}' — evicting it drops a baton")
                else:
                    what = f"'{label}' ({channel}/{kind})"
                cap_warnings.append(
                    f"alerts {used}/{cap} (≥{_DOCTOR_CAP_WARN_PCT}% — the next "
                    f"alert evicts {what}, id {victim.get('id')}); free the slot "
                    f"first with "
                    f"`{_doctor_board_cmd('consume', '--channel', channel, project_root=project_root)}`")
            continue
        cap_warnings.append(f"{name} {used}/{cap} (≥{_DOCTOR_CAP_WARN_PCT}% — "
                            "oldest will expire soon)")
    warnings.extend(cap_warnings)

    # NEW: Check if snapshot rebuild from events works (corruption recovery)
    replay_for_check = _replay_events(paths)
    skipped = replay_for_check.get("_metadata", {}).get("replay_skipped_lines", 0)
    if skipped > 0:
        warnings.append(f"event log replay skipped {skipped} line(s) during rebuild "
                        "(corruption detected, but auto-recovered by skipping bad lines)")

    # NEW: Check for duplicate record IDs (MEDIUM #2 / ISSUE #61)
    # Record IDs live in filenames (E-001.md, IR-002.md, …) scattered across
    # the canonical layout (check-methodology.sh CHECK 2):
    #   E → docs/experiments;  IR/SP/S/PR → docs/development;
    #   S → docs/development/stories;  QR → docs/quality.
    # The old per-type table pointed at directories that don't exist
    # (docs/stories, docs/quality-records, …), so this scan silently never
    # ran. Scanning the real layout catches a same-ID copy under the wrong
    # directory (an archive subdir, a second artifacts tree, the legacy
    # docs/stories location) — the duplicate shapes that actually occur.
    root = os.path.abspath(project_root or os.getcwd())
    # Delegated to the write gate's own id space (guard.record_id_claims):
    # same roots, same canonical identity (state.record_id_of_stem), recursive.
    # The hand-kept four-directory flat glob missed archive subdirs,
    # `docs/development/native` and an `metodoloji-output/` tree — the gate refused a
    # second file for an id there while the doctor reported nothing. Only the
    # label stays local: it keeps the first-seen spelling so the warning names
    # the id the project writes.
    from . import guard as _guard  # local: diagnostics stays import-light

    record_claims = _guard.record_id_claims(root)
    for _record_id, claims in record_claims.items():
        if len(claims) < 2:
            continue
        first = claims[0]
        first_dir = str(pathlib.PurePosixPath(first).parent)
        label_match = re.match(r"^([A-Z]+-\d+)", pathlib.Path(first).stem)
        label = label_match.group(1) if label_match else pathlib.Path(first).stem
        for extra in claims[1:]:
            warnings.append(
                f"Duplicate record ID '{label}' detected in "
                f"{pathlib.PurePosixPath(extra).parent} "
                f"(first seen in {first_dir}; record IDs must be "
                f"globally unique per type — {pathlib.Path(extra).name} claims "
                f"the same id)"
            )

    # The other half of record_id_claims' contract — "zero as 'no record'" —
    # had no caller. A board key that names a record is a CLAIM that the record
    # exists; when the file is gone (a rewound tree, a deleted draft, a board
    # carried across a reset) the key keeps reading as live state and the
    # relay reports an experiment nobody can open. This repo's live board held
    # nine APPROVED `E-24x` keys with witnesses and no record anywhere on disk
    # or in git history, and the doctor called the board HEALTHY. Identity is
    # the gate's own (`state.record_id_of_stem`), so a key that is not a record
    # claim (`methodology.last_experiment`, `workflow.S-016.status`) is never
    # reported.
    from . import state as _state
    from .utils import plugin_script_cmd as _plugin_cmd
    retired_plane = board.get("retired") or {}
    record_orphans = []
    for _key in sorted(board["keys"]):
        # A retired key keeps its value for provenance but is not live state;
        # warning on it would ask the operator to drop what was already withdrawn (E-329).
        if _key in retired_plane:
            continue
        _id = _state.record_id_of_stem(_key)
        if not _id or _id in record_claims:
            continue
        # A date-shaped key (`IR-2026-12-02`) is a RUN key, not a record id: the
        # relay names a run by its date while the record it points at is
        # `IR-002.md` (help: "the run key is the board identity, the record is
        # the file"). Reporting it as an orphan made every dated run key look
        # detached although the key was live and its record existed.
        if _DATE_RUN_KEY_RE.fullmatch(_key):
            continue
        record_orphans.append(_key)
    if record_orphans:
        for _key in record_orphans[:8]:
            _unset = _doctor_board_cmd("unset", "--key", _key,
                                       project_root=project_root)
            warnings.append(
                f"board key '{_key}' names a record with no file on disk — the "
                f"evidence behind it is detached while the key still reads as "
                f"live state; drop it with `{_unset}`"
            )
        if len(record_orphans) > 8:
            # Name the rest instead of printing a `<placeholder>`: a real
            # session pasted a literal placeholder from a warning and wrote a
            # key called `<slug>`. `unset` accepts repeated --key flags, so
            # the tail warning carries one complete anchored command that
            # clears every remaining key (E-483).
            _rest_args: list[str] = []
            for _key in record_orphans[8:]:
                _rest_args += ["--key", _key]
            _unset_rest = _doctor_board_cmd(
                "unset", *_rest_args, project_root=project_root)
            warnings.append(
                f"{len(record_orphans) - 8} more board key(s) name records with "
                f"no file on disk ({', '.join(record_orphans[8:])}) — same "
                f"remedy (`{_unset_rest}`); {len(record_orphans)} in total"
            )

    # NEW: Detect stale sessions (MEDIUM #5 / ISSUE #64)
    # Look for SessionStart without corresponding Stop in recent history
    try:
        last_session_start = None
        last_session_stop = None
        last_session_id = ""
        session_count = 0
        current_session_id = ""

        for entry in entries:
            entry_type = entry.get("type", "")
            if entry_type == "session_marker":
                if entry.get("hook_event") == "SessionStart":
                    last_session_start = entry.get("ts", 0.0)
                    last_session_id = entry.get("session_id", "")
                    current_session_id = last_session_id
                    session_count += 1

            elif entry_type == "session_stop":
                last_session_stop = entry.get("ts", 0.0)

        # Check if there's an unclosed session
        if last_session_start and (last_session_stop is None or last_session_start > last_session_stop):
            session_age = time.time() - last_session_start
            stale_threshold = 3600  # 1 hour

            if session_age > stale_threshold:
                hours = int(session_age / 3600)
                stale_session_hours = hours
                warnings.append(
                    f"Stale session detected: SessionStart {hours}h+ ago without Stop "
                    f"(hung session? agent crash?)"
                )

        # NEW: Check multi-session isolation (MEDIUM #6 / ISSUE #65)
        # If more than one session, track session boundaries
        if session_count > 1:
            warnings.append(
                f"Multi-session log detected: {session_count} sessions tracked "
                f"(use session_id for isolation). Current: {current_session_id[:12]}..."
            )
    except Exception:
        pass  # Can't check session history, skip

    # integrity: snapshot presence + drift
    sqlite_backend = False
    try:
        sqlite_backend = _board_api._is_sqlite()
    except Exception:
        sqlite_backend = False
    snapshot_exists = os.path.exists(paths["db"] if sqlite_backend
                                     else paths["snapshot"])
    drift = _doctor_drift(paths, board)
    if not drift["in_sync"]:
        # One remedy for both backends: `rebuild` re-folds the event stream
        # over the snapshot, where the JSON advice used to be "delete
        # blackboard.json" — the same repair by hand, minus the risk. It
        # refuses a stream that is only a suffix, so the advice cannot cost
        # state (E-125).
        warnings.append("board state drifts from the event stream — rebuild it "
                        "with `" + _doctor_board_cmd("rebuild", project_root=project_root) + "`")

    # tmp residue (crash leftovers, snapshot dir + event-log dir)
    tmp_files: list[str] = []
    try:
        for d in (paths["dir"], os.path.dirname(paths["events"])):
            if os.path.isdir(d):
                tmp_files.extend(os.path.join(d, f) for f in os.listdir(d)
                                 if f.endswith(".tmp"))
    except OSError:
        pass
    if tmp_files:
        warnings.append(f"{len(tmp_files)} leftover .tmp file(s) under "
                        f"{paths['dir']} — safe to delete")

    # chain (delivery + methodology relays + every sub-chain).
    # A waiting baton is the designed post-close state, NOT a defect: a close
    # that hands off downstream always leaves one unclaimed signal, so counting
    # it into the verdict made every healthy close read NEEDS ATTENTION (real
    # opencode session, 2026-09-30). It is surfaced three ways instead: the
    # informational warnings list (read-only report), checks.chain (status:
    # "signal" with its own verdict), and the skill close-step text that names
    # unclaimed signals explicitly. Waiting-signal warnings therefore do NOT
    # poison the verdict — only genuine health findings do. Stale (> TTL) stays
    # a health warning: a >24h baton means a crashed/hung skill.
    chain = chain_health(project_root)
    chain_warnings: list = []  # signal-state warnings — informational, not health
    if chain["total_waiting"] > 0:
        waiting_hops = [f"{h['from']}->{h['to']}" for h in waiting_hop_rows(chain)]
        chain_warnings.append(f"{chain['total_waiting']} unclaimed hand-off signal(s) "
                              f"({', '.join(waiting_hops)}) -- PROACTIVE, see chain-health")

    # Stale handoff escalation: folded-snapshot ages (TD-014 — the snapshot
    # is the live truth skills can claim; a log-only age stages a
    # divergence, not staleness). Oldest-first so operators triage the
    # longest-waiting baton first. The diagnosis is split by DERIVED verdict
    # (E-053): a >24h baton whose claim still holds is a crashed/hung skill,
    # while one whose scope changed is obsolete WORK — the engine used to call
    # both "hung skill" and so mis-prescribed the remedy for the second.
    stale = chain.get("stale", [])
    if stale:
        stale_sorted = sorted(stale, key=lambda s: -s.get("age_seconds", 0))
        oldest = stale_sorted[0]
        obsolete = [s for s in stale
                    if str(s.get("verdict", "")).upper() == fr.STALE]
        if obsolete:
            warnings.append(
                f"{len(stale)} STALE hand-off signal(s) (> 24h old) — "
                f"{len(obsolete)} name decisions the code has already moved "
                f"past (obsolete work, not a hung skill); oldest: "
                f"{oldest['from']}->{oldest['to']} — "
                f"{_stale_handoff_remedy(True, project_root=project_root)}")
        else:
            warnings.append(f"{len(stale)} STALE hand-off signal(s) "
                            f"(> 24h old, claims still current) -- skill "
                            f"crashed/hung? oldest: {oldest['from']}->"
                            f"{oldest['to']} -- "
                            f"{_stale_handoff_remedy(False, project_root=project_root)}")

    # Focus liveness: a hot key with a finished bridge `status` is the stale
    # hand-off this engine used to hand help (2026-09-21 real session:
    # status="complete" while hot="ux.mailjs" and discovery in flight).
    # write_key now corrects exactly this on the hot write, so the warning
    # catches boards written before that (or by a hand-edited event log).
    # An unset status is no claim at all — never warn on it.
    bridge_entry = (board["keys"].get("status")
                    if "status" not in retired_plane else None)
    bridge_status = str(bridge_entry.get("value", "")).strip() \
        if isinstance(bridge_entry, dict) else ""
    focus_stale = bool(board.get("hot")) and bridge_status.lower() in (
        "complete", "done")
    if focus_stale:
        warnings.append(
            f"focus says '{bridge_status}' but '{board['hot']}' is hot — the "
            f"live run never marked itself in-progress ({_focus_stale_remedy(project_root)}); "
            f"readers route on status"
        )

    # Blocked-run tag (blackboard full-integration P1): `blocked` is the
    # stalls-the-run marker from the tag vocabulary (GUIDE §14). A board
    # carrying it names its hot run so the operator triages the stall
    # instead of re-deriving state. Informational severity stays with the
    # verdict logic (any warning → NEEDS ATTENTION).
    if "blocked" in (board.get("tags") or []):
        _hot_name = board.get("hot") or "(no hot focus)"
        warnings.append(
            f"board tagged 'blocked' — run '{_hot_name}' is stalled; "
            f"clear with `{_doctor_board_cmd('untag', '--tag', 'blocked', project_root=project_root)}` "
            f"once it moves"
        )

    # Direction liveness (typed memory): a declared `direction` is the project's
    # heading. When a live run is hot but the link graph does not connect it to
    # the direction, the board may be drifting; report it informationally
    # (never part of the health verdict). A stale direction is an operator
    # action — confirm or refresh it — so that one warns like focus_stale.
    direction_entry = board["keys"].get("direction")
    direction_info = {"present": False, "updated": None, "age_days": None,
                      "linked_to_hot": None, "status": "ok"}
    direction_drift = False
    # A retired key keeps its value on the board for provenance, but retirement
    # withdraws the claim: do not ask the operator to refresh or retire it again.
    if (isinstance(direction_entry, dict)
            and "direction" not in (board.get("retired") or {})
            and str(direction_entry.get("value", "")).strip()):
        _dupdated = float(direction_entry.get("updated") or 0.0)
        _dage = max(0.0, time.time() - _dupdated) if _dupdated else 0.0
        _dage_days = _dage / 86400.0
        _hot = board.get("hot")
        _dlinked = True
        if _hot and _hot != "direction":
            _dlinked = _linked_within(
                board.get("links") or [], _hot, "direction",
                retired=lambda n: bool(_board_api._retired_node(board, n)))
        direction_info = {
            "present": True, "updated": _dupdated,
            "age_days": round(_dage_days, 1),
            "linked_to_hot": _dlinked if (_hot and _hot != "direction") else None,
            "status": "ok",
        }
        _dir_warnings: list = []
        if _dupdated and _dage_days > _DIRECTION_STALE_DAYS:
            direction_info["status"] = "warn"
            warnings.append(
                f"direction set but not updated for {int(_dage_days)}d "
                f"(>{_DIRECTION_STALE_DAYS}d) — confirm it still holds; "
                f"refresh with `{_doctor_board_cmd('write', '--key', 'direction', '--value', '<direction>', '--type', 'direction', project_root=project_root)}` "
                f"or retire it with `{_doctor_board_cmd('handoff-retire', '--retire', 'direction', '--reason', '<why>', project_root=project_root)}`")
        if _hot and _hot != "direction" and not _dlinked:
            direction_drift = True
            if direction_info["status"] != "warn":
                direction_info["status"] = "info"
            _dir_warnings.append(
                f"direction drift: hot key '{_hot}' is not linked to "
                f"'direction' — link it (`{_doctor_board_cmd('link', '--a', _hot, '--b', 'direction', '--relation', 'informs', project_root=project_root)}`) "
                f"or refresh it with `{_doctor_board_cmd('write', '--key', 'direction', '--value', '<direction>', '--type', 'direction', project_root=project_root)}`")
        chain_warnings.extend(_dir_warnings)

    # Graph orphans (blackboard full-integration, informational only): a link
    # endpoint with no key or canvas on the board. A forward edge legitimately
    # precedes its downstream run key (the run lands at the next close-out),
    # so — like waiting batons (SIGNAL) — this never touches the verdict; it
    # names the endpoints so the operator can tell a pending downstream apart
    # from a mis-slugged key (e.g. a literal `<slug>` pasted from a template).
    # Bounded to keep doctor bounded.
    # A retired key or canvas is withdrawn, so an edge to it is dangling just
    # like an edge to a key that never existed (E-336/E-363).
    _nodes = set(board["keys"]) - set(retired_plane)
    _live_canvases = [
        n for n in board["canvases"]
        if not _board_api._retired_node(board, f"canvas:{n}")
    ]
    _nodes.update(_live_canvases)
    _nodes.update(f"canvas:{n}" for n in _live_canvases)
    _orphans: list = []
    for _l in board["links"]:
        for _end in (_l.get("a"), _l.get("b")):
            if _end and _end not in _nodes and _end not in _orphans:
                _orphans.append(_end)

    # watch paths (informational: missing prefixes may be created later)
    watch = [{"canvas": name, "path": w, "exists": os.path.exists(w)}
             for name, cv in board["canvases"].items()
             for w in cv.get("watch", [])]

    # methodology relay progress (informational: which E→IR→SP→S→QR→PR
    # stages stamped their run key — empty = relay not started on this board)
    methodology = {}
    for stage, key in (("E", "methodology.last_experiment"),
                       ("IR", "methodology.last_ir"),
                       ("SP", "methodology.last_sp"),
                       ("S", "methodology.last_story"),
                       ("QR", "methodology.last_qr"),
                       ("PR", "methodology.last_pr")):
        entry = board["keys"].get(key)
        if (key in retired_plane or not (entry and isinstance(entry, dict)
                and str(entry.get("value", "")).strip())):
            continue
        # The mirror names a run key; a retired run is no longer live progress.
        _cited = fr.key_of(str(entry.get("value", "")))
        if _cited and _cited in retired_plane:
            continue
        # E-187: same boundary-safe bound as compact_context — a gate token
        # is quoted whole or not at all.
        methodology[stage] = brief_text(entry.get("value"), 80)

    # Freshness plane (E-053): the DERIVED verdict of every waiting claim, plus
    # the claims explicitly withdrawn. Informational by itself — a signal whose
    # scope moved is report-only noise until it also ages out (the health case
    # above). This is also the reader that turns the declared-but-dead alert
    # taxonomy into produced data: doctor --post emits the lifecycle kinds.
    freshness_report = {}
    unclear = chain.get("unclear", [])
    retired_count = len(board.get("retired") or {})
    try:
        freshness_report = pending_handoff_freshness(project_root)
    except Exception:
        freshness_report = {}
    fresh_tally = fr.tally(unclear)
    # `[freshness] unknown_policy = "silent"` keeps "unverifiable" out of the
    # warnings (a legacy corpus has nothing else to report) while the tally
    # keeps counting it — the fact is never lost, only not repeated.
    report_unknown = fr.unknown_policy() != "silent"
    if fresh_tally[fr.STALE] or (fresh_tally[fr.UNKNOWN] and report_unknown):
        counts = f"{fresh_tally[fr.STALE]} stale"
        tail = ""
        if report_unknown:
            counts += f", {fresh_tally[fr.UNKNOWN]} unknown"
            tail = " or cannot be anchored"
        chain_warnings.append(
            f"{len(unclear)} waiting signal(s) name decisions the code has "
            f"moved past{tail} ({counts}) — verify, then retire or re-post "
            f"(checks.freshness.inject)")
    stale_verdicts = [s for s in stale
                      if str(s.get("verdict", "")).upper() == fr.STALE]

    checks = {
        "gate": {"known": gate_known, "on": gate_on,
                 "status": "ok" if gate_known else "info"},
        "snapshot": {"exists": snapshot_exists,
                     "version": board.get("version"),
                     "age": _doctor_age(board.get("updated", 0.0)),
                     "status": "ok"},
        "events": {"exists": events_exist, "lines": lines, "garbage": garbage,
                   "status": "ok" if not garbage else "warn"},
        "caps": {"usage": {k: {"used": u, "cap": c}
                           for k, (u, c) in caps.items()},
                 # The key the next write would evict (None below the warning
                 # threshold) — the machine-readable half of the prediction.
                 "next_eviction": next_eviction,
                 # The alert the next alert-evicting write would drop, with the
                 # identity an operator needs to judge it (a hand-off signal is
                 # another stage's baton).
                 "alerts": {"next_eviction": (
                     {"id": next_alert_eviction.get("id"),
                      "channel": next_alert_eviction.get("channel"),
                      "kind": next_alert_eviction.get("kind"),
                      "text": next_alert_eviction.get("text")}
                     if next_alert_eviction else None)},
                 "status": "ok" if not cap_warnings else "warn"},
        "focus": {"hot": board.get("hot"), "hot_canvas": board.get("hot_canvas"),
                  "bridge_status": bridge_status,
                  "status": "warn" if focus_stale else "ok"},
        "direction": direction_info,
        "drift": drift,
        "residue": {"tmp_files": tmp_files,
                    "status": "ok" if not tmp_files else "warn"},
        "chain": {"total_waiting": chain["total_waiting"],
                  "waiting_hops": waiting_hop_rows(chain),
                  "stale": chain.get("stale", []),
                  # "signal" = waiting batons exist (designed post-close state,
                  # announce-only); "warn" = STALE ones exist (crashed skill).
                  "verdict": ("HEALTHY" if not chain_warnings and not stale
                              else "NEEDS ATTENTION" if stale else "SIGNAL"),
                  "status": ("ok" if not chain_warnings and not stale
                             else "warn" if stale else "signal")},
        "watch": {"paths": watch, "status": "info" if watch else "ok"},
        # E-206: the list is bounded, the count is not — a reader who sees
        # ten orphans here must not read them as the whole graph.
        "graph": {"edges": len(board["links"]), "orphans": _orphans[:10],
                  "orphans_total": len(_orphans),
                  "status": "info"},
        # Board → tree coherence: record keys whose file is gone. Unlike graph
        # orphans this is a health finding — the key claims evidence that does
        # not exist, and every reader of it is being lied to.
        "records": {"orphans": record_orphans[:10],
                    "orphans_total": len(record_orphans),
                    "status": "ok" if not record_orphans else "warn"},
        "methodology": {"progress": methodology,
                        "status": "info" if methodology else "ok"},
        "freshness": {"mode": fr.mode(),
                      "witnesses": len(board.get("witness") or {}),
                      "retired": retired_count,
                      "report": freshness_report,
                      "unclear": unclear[:10],
                      "unclear_total": len(unclear),
                      "tally": fresh_tally,
                      # A >24h signal that is ALSO stale by code state is a
                      # health finding (its remedy is retire/re-post, not
                      # "restart the skill"); otherwise freshness is info.
                      "status": ("warn" if stale_verdicts
                                 else "info" if unclear else "ok")},
    }
    report = {"ok": True, "root": paths["root"],
              "verdict": "HEALTHY" if not warnings else "NEEDS ATTENTION",
              "checks": checks,
              "warnings": warnings,
              # Signal-state findings (waiting batons): report-only, never part
              # of the health verdict. The close-step contract surfaces these
              # alongside the verdict instead of reading NEEDS ATTENTION as
              # "the close failed".
              "signal_warnings": chain_warnings}
    if post:
        report["posted"] = _post_lifecycle_alerts(project_root, unclear,
                                                  stale_session_hours)
    return report

def _post_lifecycle_alerts(project_root: str, unclear: list,
                           stale_session_hours: int | None) -> int:
    """Produce the lifecycle alerts doctor detected (bounded, deduped, fail-open).

    Split out so the default diagnostic stays read-only: only an explicit
    `doctor --post` writes. Every kind emitted here already has a consumer —
    the session-start inject and `alerts --channel session` — which is what
    makes the board's declared taxonomy a working plane instead of dead names
    (E-053, F-06). Bounded to 5 signals so a flooded board cannot evict real
    batons from the shared 32-slot alert pool.
    """
    from . import blackboard as _board_api
    AlertKind = _board_api.AlertKind
    fr = _board_api.fr
    post_alert = _board_api.post_alert
    posted = 0
    try:
        for sig in (unclear or [])[:5]:
            if str(sig.get("verdict", "")).upper() != fr.STALE:
                continue
            kind = (AlertKind.CASCADE_INVALIDATION.value
                    if "superseded by" in str(sig.get("reason", ""))
                    else AlertKind.WITNESS_STALE.value)
            post_alert(
                project_root, "session", kind,
                f"{sig.get('run_key') or sig.get('from')}: {sig.get('reason')} "
                f"(waiting for {sig.get('to')}, "
                f"{int(sig.get('age_seconds') or 0) // 3600}h) — retire or re-post",
                sender="doctor")
            posted += 1
        if stale_session_hours:
            post_alert(
                project_root, "session", AlertKind.STALE_SESSION.value,
                f"stale session: SessionStart {stale_session_hours}h+ ago "
                f"without Stop (hung session? agent crash?)", sender="doctor")
            posted += 1
    except Exception:
        pass
    return posted
