"""Blackboard — dynamic, event-sourced working context for the methodology.

One JSON snapshot (``.metodoloji/blackboard.json``) plus an append-only event
log (``.metodoloji/logs/blackboard-events.log``). Every mutation is written as
an event first; the snapshot is a cache rebuilt from events when missing or
corrupt. All file operations are atomic (temp file + rename) and guarded by an
exclusive lock file so concurrent hook processes never interleave.

The board is a project-wide network, not a flat notebook:
- text keys  — single values (notes/decisions/state)
- lists      — ordered items under one key
- canvases   — dynamic surfaces (grid or free) whose cells any project actor
               mutates in real time; a canvas may watch filesystem paths so
               engine hooks push touches into it as they happen
- links      — a graph between any nodes (keys or canvases) with relations;
               mutations ripple alerts along links
- subscriptions — watchers route matching mutations into alert channels
- alerts     — bounded, channel-addressed notifications consumed by the
               engine (session_start injects, stop surfaces pending counts)
- witness    — one code-state anchor per claim (alert id / key): the commit,
               dirty-tree digest and scope digest the claim was true against.
               Written by the write path, never by a reader; the freshness
               VERDICT is derived from it (modules/freshness.py), never stored
- retired    — claims explicitly withdrawn ("this no longer applies"): the
               first-class sibling of consume/forget, keeping the original ts
               (age stays honest) while changing what the claim MEANS

Design invariants (this module is the canonical canvas home — the old canvas
doc was pruned; the code is the contract):
- Read/report APIs fail open to safe defaults; mutation storage failures surface
  to callers and must never be mistaken for successful writes.
- Bounded: keys/lists/canvases/cells/links/alerts/events expire oldest-first.
- No auto content generation: the board only holds what a writer (or an
  explicit watch registration) put there.
"""

from __future__ import annotations

import fnmatch
import json
import os
import pathlib
import re
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from enum import Enum  # NEW: For AlertKind (PHASE 4 #7)
from typing import Any, TypeVar

from . import freshness as fr
from .utils import brief_text

# NEW: Structured alert taxonomy (PHASE 4 #7)
class AlertKind(Enum):
    """Enumeration of valid alert kinds for type-safe alert posting.

    Not a decorative list: `post_alert` validates every kind against it, and
    each kind ANNOTATED "written by" is WRITTEN through this enum by that
    module (`retire`/`write_key` → RETIRED/CASCADE_INVALIDATION,
    `doctor --post` → WITNESS_STALE/STALE_SESSION), so a rename here is a
    rename at the writer too — the failure E-053 F-06 measured was a taxonomy
    no code referenced. `bench_consistency.py` derives that annotation set and
    fails if an annotated kind has no writer; the remaining members are the
    operator vocabulary of `notify --kind`, validated by `post_alert` below.
    """
    INFO = "info"
    WARN = "warn"
    ERROR = "error"
    RISK = "risk"
    HANDOFF = "handoff"
    CASCADE_INVALIDATION = "cascade_invalidation"   # written by blackboard.py
    STALE_SESSION = "stale_session"                 # written by blackboard.py
    VERIFICATION_FAILURE = "verification_failure"
    HOOK_VIOLATION = "hook_violation"
    ESCALATION = "escalation"
    RETIRED = "retired"                             # written by blackboard.py
    WITNESS_STALE = "witness_stale"                 # written by blackboard.py
    
    def __str__(self):
        return self.value

# --- Limits (oldest expire first) -------------------------------------------
# The key plane holds per-record run keys (`E-0NN`, `QR-0NN`, …), so its size
# has to fit a project's whole record corpus: a live project with 93 experiment
# records and 20 QR records sat at 128/128, and every new experiment silently
# expired an older approval's board entry. The record file stays the evidence,
# but the relay stopped being able to name the run. Sized with the other
# per-claim planes (MAX_WITNESSES, MAX_OPEN_HANDOFFS) rather than the small
# control planes.
MAX_KEYS = 512
MAX_TAGS = 32
MAX_CONTRIBUTIONS = 64
MAX_EVENTS = 10_000
MAX_VALUE_LEN = 4_000
MAX_TEXT_LEN = 500

MAX_LIST_ITEMS = 100          # per list key
MAX_LIST_ITEM_LEN = 300       # per item

MAX_CANVASES = 8              # canvases on the board
MAX_CELLS = 256               # cells per canvas
MAX_AUTO_CELLS = 32           # auto (watch-fed) cells per canvas
MAX_CANVAS_NAME = 80
MAX_CELL_ID = 60
MAX_CELL_LEN = 500
MAX_WATCH_PATHS = 4           # watched paths per canvas
MAX_WATCH_PATH_LEN = 300      # watched/touched path budget (E-407)
MAX_GRID = 64                 # max grid dimension (w or h)
MAX_CHANNEL_LEN = 80          # alert/subscription channel name; handoff channels
                              # carry `handoff.<skill>` and the longest skill name
                              # is 35 chars (check-implementation-readiness),
                              # so the generic 40-char cap silently truncated those
                              # signals out of their own receiver's reach

MAX_LINKS = 128
MAX_SUBSCRIPTIONS = 16
MAX_ALERTS = 32               # global, oldest expire
MAX_ALERT_TEXT = 200
#: A hand-off note is a BRIDGE, not a notification: the receiving skill reads it
#: instead of the retrospective that produced it, so a 200-char cut drops the
#: measurement target and leaves a sentence that ends mid-word ("…Measu"). The
#: cap stays bounded, it just has to fit a real lesson with its remedy.
MAX_HANDOFF_TEXT = 1000
MAX_CONSUMED_SENDERS = 256    # distinct sender names in the folded 'consumed' tally
MAX_OPEN_HANDOFFS = 512       # entries in the folded open-handoff attribution ledger
MAX_WITNESSES = 512           # code-state anchors (claims share a target's slot)
MAX_RETIRED = 256             # explicit retirements (oldest retire marker expires)
# --- typed memory (project-memory skill) --------------------------------------
# The bounded compact_context() summary lists active (non-retired) keys of
# these types, newest first, at most MAX_MEMORY_PER_TYPE per type. `direction`
# is a single fixed key (see _BRIDGE_KEYS); the rest are namespaced slugs.
MEMORY_TYPES = ("direction", "decision", "procedure", "fix", "idea")
MAX_MEMORY_PER_TYPE = 5
MEMORY_PREVIEW_LEN = 120


def _bounds_notice(plane: str, used: int, cap: int,
                   dropped: list[str] | None = None) -> None:
    """Announce a bounded plane dropping its oldest entry (E-113).

    The key and alert planes always said this; the subscription plane dropped
    its oldest watch in the fold with no output at all, so a live watcher could
    disappear without a trace. One emitter, so a new plane cannot inherit the
    silence by copy-pasting around it.

    ``dropped`` names what left the plane. "oldest expired" alone told an
    operator that state was gone but not WHICH state, so a vanished working key
    could not be restored; the key plane was in that shape even after E-113
    (E-240). Callers that cannot name the entry still pass nothing and keep the
    old sentence.
    """
    suffix = ", oldest expired"
    if dropped:
        named = ", ".join(dropped[:3]) + (" …" if len(dropped) > 3 else "")
        suffix += f": {named}"
    sys.stderr.write(f"metodoloji: bounds enforced — {plane} {used}/{cap}"
                     f"{suffix}\n")


# Handoff signal TTL (24 hours) and stale cleanup (CRITICAL #4 / ISSUE #25)
HANDOFF_SIGNAL_TTL_SECONDS = 24 * 3600

# Watcher stamps recorded by the engine, bounded.
MAX_WATCHERS = 16

class BoardError(Exception):
    """Raised when a supported cross-process board lock cannot be acquired."""


_LOCK_FAILED = object()
_MutationResult = TypeVar("_MutationResult")

# --- Locking -----------------------------------------------------------------
def _acquire_lock(lock_path: str):
    """Acquire an exclusive advisory lock.

    Returns None only when this platform has no supported lock primitive, and
    ``_LOCK_FAILED`` when a supported lock could not be acquired. Callers must
    never treat lock failure as permission to perform an unlocked mutation.

    Windows: msvcrt.locking is byte-range based and non-blocking LK_NBLCK
    raises on contention — retry a bounded number of times with exponential backoff.
    If the lock still cannot be acquired, the caller fails safely: reads return
    an empty board and mutations surface the lock error. A unique temp filename
    protects atomic replacement, but cannot protect an unlocked read-modify-write.
    (HIGH #2 / ISSUE #6: Windows lock retry with exponential backoff)
    """
    try:
        f = open(lock_path, "a+")
    except OSError:
        return _LOCK_FAILED
    try:
        import fcntl  # POSIX
        fcntl.flock(f, fcntl.LOCK_EX)  # type: ignore[attr-defined]
        return f
    except ImportError:
        pass
    except OSError:
        f.close()
        return _LOCK_FAILED
    try:
        import msvcrt  # Windows
    except ImportError:
        f.close()
        return None
    f.seek(0)
    
    # NEW: Exponential backoff strategy (HIGH #2)
    # Retry with exponential backoff: 10ms, 50ms, 100ms, then steady 100ms
    base_backoff = 0.01  # 10ms
    max_backoff = 0.1    # 100ms
    max_retries = 100    # ~10 seconds total with exponential backoff
    
    for attempt in range(max_retries):
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f  # Lock acquired
        except OSError:
            # Lock contention — backoff and retry
            if attempt < max_retries - 1:
                # Exponential backoff: 10ms * 2^attempt, capped at max_backoff
                sleep_time = min(base_backoff * (2 ** attempt), max_backoff)
                time.sleep(sleep_time)
    # The lock primitive exists, but contention did not clear within the bound.
    
    # A unique temp filename makes atomic replacement safe, but cannot make an
    # unlocked read-modify-write safe; signal failure to the caller instead.
    f.close()
    return _LOCK_FAILED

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
                fcntl.flock(f, fcntl.LOCK_UN)  # type: ignore[attr-defined]
            except (ImportError, OSError):
                pass
    except Exception:
        pass
    finally:
        try:
            f.close()
        except OSError:
            pass

# In-process serialization: one threading.Lock per board path. Windows
# msvcrt byte-range locks proved unreliable as a same-process thread mutex
# (transient double-acquire), so threads serialize here first, and the OS
# lock only guards cross-process races.
_THREAD_LOCKS: dict = {}
_THREAD_LOCKS_GUARD = threading.Lock()

def _thread_lock(lock_path: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        if lock_path not in _THREAD_LOCKS:
            _THREAD_LOCKS[lock_path] = threading.Lock()
        return _THREAD_LOCKS[lock_path]

@contextmanager
def _board_lock(paths: dict):
    """Hold an exclusive lock/transaction for the duration of the block.

    JSON backend: in-process threading lock + cross-process advisory lock file.
    SQLite backend: one `BEGIN IMMEDIATE` transaction on the WAL database. The
    transaction IS the lock, so there is no lock file to leak or expire and a
    crash rolls the read-modify-write back instead of leaving a torn state.
    """
    if _is_sqlite():
        tl = _thread_lock(paths["db"])
        with tl:
            conn = _sqlite_conn(paths)
            conns = getattr(_SQLITE_LOCAL, "conns", None)
            if conns is None:
                conns = {}
                _SQLITE_LOCAL.conns = conns
            conns[paths["db"]] = conn
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield
                except BaseException:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
                else:
                    conn.execute("COMMIT")
            finally:
                conns.pop(paths["db"], None)
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        return
    tl = _thread_lock(paths["lock"])
    with tl:
        f = _acquire_lock(paths["lock"])
        if f is _LOCK_FAILED:
            raise BoardError("could not acquire blackboard lock")
        try:
            yield
        finally:
            _release_lock(f)

# --- Paths -------------------------------------------------------------------
def board_paths(project_root: str) -> dict:
    root = os.path.abspath(project_root or os.getcwd())
    bb_dir = os.path.join(root, ".metodoloji")
    return {
        "root": root,
        "dir": bb_dir,
        "snapshot": os.path.join(bb_dir, "blackboard.json"),
        "events": os.path.join(bb_dir, "logs", "blackboard-events.log"),
        "lock": os.path.join(bb_dir, "blackboard.json.lock"),
        "db": os.path.join(bb_dir, "blackboard.sqlite"),
    }


# --- Backend selection (critique #3: SQLite WAL, transactional) ---------------
# SQLite is the shipped default: the same board dict and event stream in one
# WAL database, with one `BEGIN IMMEDIATE` per mutation, so a crash cannot
# leave a snapshot and an event log disagreeing. JSON mode is the historical
# opt-out: snapshot + event log + advisory lock file (select with
# `blackboard_backend = "json"`).
def _backend() -> str:
    try:
        from .config import blackboard_backend
        return blackboard_backend()
    except Exception:
        return "json"


_SQLITE_LOCAL = threading.local()


def _is_sqlite() -> bool:
    return _backend() == "sqlite"


def _sqlite_conn(paths: dict, *, create: bool = True) -> sqlite3.Connection:
    """A connection with the board schema installed.

    `journal_mode=WAL` is persistent in the database file; `synchronous=NORMAL`
    is the usual WAL durability point (a crash can lose the last transaction
    only if the OS also loses power, never a torn snapshot).
    """
    os.makedirs(paths["dir"], exist_ok=True)
    conn = sqlite3.connect(paths["db"], timeout=30.0, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    if create:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS board ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), "
            "data TEXT NOT NULL, updated REAL NOT NULL)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, "
            "ts REAL NOT NULL, data TEXT NOT NULL)")
    return conn


def _sqlite_active(paths: dict) -> sqlite3.Connection | None:
    conns = getattr(_SQLITE_LOCAL, "conns", None)
    if not conns:
        return None
    return conns.get(paths["db"])


def _sqlite_migrate_files(paths: dict, conn: sqlite3.Connection) -> None:
    """One-time import of the JSON snapshot + event log into the database.

    Runs only when the database carries no board row and no events: a project
    switching backends keeps its history instead of starting empty. Malformed
    files are skipped (the same fail-open rule the JSON backend uses); the
    database then simply starts from whatever could be read.
    """
    try:
        row = conn.execute("SELECT 1 FROM board WHERE id = 1").fetchone()
        ev_count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    except sqlite3.Error:
        return
    if row is not None or ev_count:
        return
    log = paths.get("events")
    if log and os.path.isfile(log):
        try:
            with open(log, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(ev, dict):
                        conn.execute(
                            "INSERT INTO events (ts, data) VALUES (?, ?)",
                            (float(ev.get("ts") or time.time()),
                             json.dumps(ev, ensure_ascii=False,
                                        separators=(",", ":"))))
        except (OSError, UnicodeDecodeError):
            pass

    # The JSON snapshot is authoritative when it exists (the same rule the JSON
    # backend applies); the event log is imported for audit. Only when there is
    # no snapshot do we fold the imported events into a starting board.
    board: dict | None = None
    snap = paths.get("snapshot")
    if snap and os.path.isfile(snap):
        try:
            with open(snap, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                board = loaded
        except (OSError, ValueError):
            board = None
    if board is None:
        folded = _empty_board()
        folded_any = False
        try:
            for (data,) in conn.execute("SELECT data FROM events ORDER BY seq"):
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                try:
                    _apply_event(folded, ev)
                    folded_any = True
                except Exception:
                    continue
        except sqlite3.Error:
            pass
        board = folded if folded_any else _empty_board()
    conn.execute(
        "INSERT OR REPLACE INTO board (id, data, updated) VALUES (1, ?, ?)",
        (json.dumps(board, ensure_ascii=False, separators=(",", ":")),
         float(board.get("updated") or time.time())))

# --- Snapshot handling --------------------------------------------------------
def _empty_board() -> dict:
    # v4 adds the freshness planes (witness / retired). Both are empty by
    # default, so a v3 snapshot upgrades in place — no replay is needed and no
    # old reader can be surprised by a populated plane it does not know.
    return {"version": 4, "hot": None, "hot_canvas": None, "keys": {},
            "tags": [], "contributions": [], "links": [], "canvases": {},
            "subscriptions": [], "alerts": [], "watchers": {},
            "consumed": {}, "open_handoffs": {}, "witness": {},
            "retired": {},
            "updated": 0.0}

def _read_snapshot(paths: dict) -> dict:
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            return _empty_board()
        try:
            _sqlite_migrate_files(paths, conn)
            row = conn.execute("SELECT data FROM board WHERE id = 1").fetchone()
        except sqlite3.Error:
            return _empty_board()
        if not row:
            return _empty_board()
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError):
            return _empty_board()
        if not isinstance(data, dict):
            return _empty_board()
        board = _empty_board()
        board.update({k: v for k, v in data.items() if k in board})
        return _normalize_board(board)
    try:
        with open(paths["snapshot"], encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _empty_board()
    except (OSError, ValueError):
        return _empty_board()
    board = _empty_board()
    board.update({k: v for k, v in data.items() if k in board})
    return _normalize_board(board)


def _normalize_board(board: dict) -> dict:
    """Shared shape repair for both backends."""
    if not isinstance(board.get("consumed"), dict):
        board["consumed"] = {}
    if not isinstance(board.get("open_handoffs"), dict):
        board["open_handoffs"] = {}
    if not isinstance(board.get("witness"), dict):
        board["witness"] = {}
    if not isinstance(board.get("retired"), dict):
        board["retired"] = {}
    # v1 snapshots had no graph sections — defaults already cover them.
    if not isinstance(board.get("links"), list):
        board["links"] = []
    if not isinstance(board.get("canvases"), dict):
        board["canvases"] = {}
    if not isinstance(board.get("subscriptions"), list):
        board["subscriptions"] = []
    if not isinstance(board.get("alerts"), list):
        board["alerts"] = []
    return board

def _write_snapshot_atomic(paths: dict, board: dict) -> None:
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            raise BoardError("sqlite blackboard write outside a transaction")
        conn.execute(
            "INSERT OR REPLACE INTO board (id, data, updated) VALUES (1, ?, ?)",
            (json.dumps(board, ensure_ascii=False, separators=(",", ":")),
             float(board.get("updated") or time.time())))
        return
    import tempfile
    os.makedirs(paths["dir"], exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                       dir=paths["dir"],
                                       prefix=os.path.basename(paths["snapshot"]) + ".",
                                       delete=False) as f:
        tmp = f.name
        json.dump(board, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    _replace_atomic(tmp, paths["snapshot"])

def _replace_atomic(src: str, dst: str, attempts: int = 5) -> None:
    """os.replace with a bounded retry: Windows can transiently deny the
    rename (WinError 32) when an indexer/AV briefly holds the target."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except FileNotFoundError:
            # src already consumed by this same call's earlier successful
            # replace (retry-after-rename) — the dst now exists or will.
            if os.path.exists(dst):
                return
            raise
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))

# --- Event log ----------------------------------------------------------------
def _append_event(paths: dict, event: dict) -> None:
    """Append one event. Called under the board lock from mutations.

    JSON backend appends a line; SQLite inserts a row in the same transaction
    as the snapshot update, so event and state cannot disagree after a crash.
    """
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            raise BoardError("sqlite blackboard event outside a transaction")
        conn.execute(
            "INSERT INTO events (ts, data) VALUES (?, ?)",
            (float(event.get("ts") or time.time()),
             json.dumps(event, ensure_ascii=False, separators=(",", ":"))))
        return
    os.makedirs(os.path.dirname(paths["events"]), exist_ok=True)
    with open(paths["events"], "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")

def clear_events(paths: dict) -> None:
    """Drop the live event stream after an archive (backend-aware).

    Called under a transaction/lock by `rotate`. The archive file is the
    history; the live stream is reset so the bound starts from zero.
    """
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            raise BoardError("sqlite event clear outside a transaction")
        conn.execute("DELETE FROM events")
        return
    os.makedirs(os.path.dirname(paths["events"]), exist_ok=True)
    with open(paths["events"], "w", encoding="utf-8"):
        pass


def _truncate_events_if_needed(paths: dict) -> None:
    """Bound the event log. Runs under the board lock (from _mutate); only
    rewrites the file when it actually exceeds the cap, so the common path
    never races with concurrent appends."""
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            return
        try:
            # Keep the newest MAX_EVENTS rows by POSITION. AUTOINCREMENT burns
            # an id on a rolled-back insert, so `MAX(seq) - MAX_EVENTS` cut too
            # deep once the seq space had a gap, keeping fewer rows than the
            # JSON backend's exactly-N lines (E-125).
            conn.execute(
                "DELETE FROM events WHERE seq < (SELECT MIN(seq) FROM "
                "(SELECT seq FROM events ORDER BY seq DESC LIMIT ?))",
                (MAX_EVENTS,))
        except sqlite3.Error:
            pass
        return
    try:
        with open(paths["events"], "rb") as f:
            lines = f.readlines()
        if len(lines) <= MAX_EVENTS:
            return
        keep = lines[-MAX_EVENTS:]
        tmp = paths["events"] + f".{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.writelines(keep)
            f.flush()
            os.fsync(f.fileno())
        _replace_atomic(tmp, paths["events"])
    except OSError:
        pass

# --- Public API ----------------------------------------------------------------
def _read_board_unchecked(project_root: str) -> dict:
    """Load and migrate the board; the public wrapper handles read failures."""
    paths = board_paths(project_root)
    # A project that never wrote a board has nothing to read, and reading must
    # not create one (E-040/IR-017: reads stay side-effect free). The SQLite
    # lock opens the database with create=True, which would otherwise leave a
    # runtime .metodoloji/blackboard.sqlite in every project a hook only
    # looked at. JSON history is still imported on this first read.
    if _is_sqlite() and not (os.path.isfile(paths["db"])
                             or os.path.isfile(paths["snapshot"])
                             or os.path.isfile(paths["events"])):
        return _empty_board()
    with _board_lock(paths):
        board = _read_snapshot(paths)
        # Rebuild from event log when the snapshot is empty but events exist.
        if not any((board["keys"], board["tags"], board["contributions"],
                    board["canvases"], board["links"], board["alerts"],
                    board["subscriptions"], board["consumed"],
                    board["open_handoffs"])):
            replay = _replay_events(paths)
            if any((replay["keys"], replay["tags"], replay["contributions"],
                    replay["canvases"], replay["links"], replay["alerts"],
                    replay["subscriptions"], replay["consumed"],
                    replay["open_handoffs"])):
                _write_snapshot_atomic(paths, replay)
                board = replay
        # One-time migration (v2 -> v3): the folded board gained a persisted
        # 'consumed' plane so chain_health can read a single source. Rebuild
        # once from the event log to derive it from existing history (only
        # when the log actually has something to fold — never wipe a board
        # whose log was lost).
        if board.get("version", 2) < 3:
            replay = _replay_events(paths)
            if any((replay["keys"], replay["tags"], replay["contributions"],
                    replay["canvases"], replay["links"], replay["alerts"],
                    replay["subscriptions"])) or replay.get("consumed"):
                _write_snapshot_atomic(paths, replay)
                board = replay
        # v3 -> v4: the freshness planes default to empty and are event-sourced
        # like every other plane, so the version marker needs no rebuild.
        if board.get("version", 2) < 4:
            board["version"] = 4
    # A retired key or canvas is withdrawn: an older snapshot can still name
    # it as the hot focus (the fold clears it, this repairs existing snapshots;
    # E-330 keys, E-361 canvases).
    _clear_hot_if_dangling(board)
    return board


def read_board(project_root: str) -> dict:
    """Load the board, returning an empty safe state when reading fails."""
    try:
        return _read_board_unchecked(project_root)
    except Exception:
        return _empty_board()

def event_stats(paths: dict) -> tuple[list[dict], int]:
    """(decoded events, malformed-line count) for the active backend."""
    out: list[dict] = []
    garbage = 0
    # No database yet: read the JSON event log, which is the migration source
    # the first board read imports. Opening the database here would create it
    # and report a legacy board as "silent" before anything migrated it.
    if _is_sqlite() and os.path.isfile(paths["db"]):
        conn = _sqlite_active(paths)
        own = None
        if conn is None:
            try:
                conn = _sqlite_conn(paths, create=False)
                own = conn
            except sqlite3.Error:
                conn = None
        rows: list = []
        imported = False
        if conn is not None:
            try:
                rows = conn.execute(
                    "SELECT data FROM events ORDER BY seq").fetchall()
                # The one-time import writes the board row first, so a row means
                # the database is authoritative: an empty events table is a
                # ROTATED stream, not an un-imported JSON log. Without a row the
                # file below is still the history the first read imports.
                imported = conn.execute(
                    "SELECT 1 FROM board WHERE id = 1").fetchone() is not None
            except sqlite3.Error:
                # Unreadable database (no tables yet, or locked): the JSON log
                # is the only evidence left, so fall through to it rather than
                # report a live board as silent.
                rows, imported = [], False
            finally:
                if own is not None:
                    try:
                        own.close()
                    except sqlite3.Error:
                        pass
        for (data,) in rows:
            try:
                ev = json.loads(data)
            except ValueError:
                garbage += 1
                continue
            if isinstance(ev, dict):
                out.append(ev)
            else:
                garbage += 1
        if out or imported or not os.path.isfile(paths["events"]):
            return out, garbage
        # Not migrated yet: the JSON log IS the history the first read imports,
        # and reporting "no events" would call a live board silent (E-125).
    try:
        with open(paths["events"], encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    garbage += 1
                    continue
                if isinstance(ev, dict):
                    out.append(ev)
                else:
                    garbage += 1
    except (OSError, UnicodeDecodeError):
        pass
    return out, garbage


def event_entries(paths: dict) -> list[dict]:
    """The event stream as decoded objects, for either backend.

    Diagnostics must not read `blackboard-events.log` when the active backend is
    SQLite: the file may be a stale migration source while the database holds
    the live stream. The exception is a database that was never imported (no
    board row, no events) — there the file IS the history the first read
    imports. Malformed entries are skipped exactly like `_replay_events`
    skips them; this is a reporting view, not a state rebuild.
    """
    return event_stats(paths)[0]


def _log_covers_history(paths: dict) -> bool:
    """True when the retained event window is the board's WHOLE history.

    `rotate` archives the stream and resets it, and the truncation guard drops
    the oldest rows once the log hits MAX_EVENTS; either way the window is then
    a SUFFIX of the history the snapshot folds, so replaying it can neither
    reproduce the snapshot nor safely replace it (E-125 — a rotated board read
    as DRIFTED, and the named remedy would have deleted live state).
    """
    # An archive beside the stream proves history was moved out of it, even
    # when new events have since been appended.
    if any(pathlib.Path(os.path.dirname(paths["events"])).glob("events-*.log.gz")):
        return False
    return 0 < len(event_stats(paths)[0]) < MAX_EVENTS


def rebuild(project_root: str) -> dict:
    """Rewrite the snapshot from the event log (the drift remedy doctor names).

    Refuses a log that does not cover the whole history: replaying a rotated
    or capped window would DROP live state instead of repairing it (E-125).
    """
    paths = board_paths(project_root)
    if not any(os.path.isfile(paths[k]) for k in ("db", "snapshot", "events")):
        return {"ok": False, "error": "no board to rebuild"}
    with _board_lock(paths):
        # Same one-time JSON import a read performs, so a legacy board folds
        # its file-backed history instead of an empty events table.
        _read_snapshot(paths)
        if not _log_covers_history(paths):
            return {"ok": False,
                    "error": "the retained event log is a suffix of the history "
                             "(rotated or capped) — a rebuild would lose state"}
        _write_snapshot_atomic(paths, _replay_events(paths))
    return {"ok": True}


def _replay_events(paths: dict) -> dict:
    """Fold the event log into a board (used to rebuild a lost snapshot).
    
    Skips malformed JSON lines gracefully. (HIGH #1 / ISSUE #45) An
    undecodable log (not valid UTF-8) folds to an empty board — same policy
    as the malformed-line skip and as `_read_snapshot`'s fail-open, and the
    same rule E-009 set for the workflow store: the caller must never see a
    traceback on a file another tool could have damaged (E-017).
    """
    board = _empty_board()
    skipped_lines = 0
    # The folded board must carry the same `updated` stamp a mutation writes:
    # `_empty_board()` starts at 0.0 and no event sets it, so a rebuilt board
    # (the remedy `doctor` names) reported an age of 20790d — 1970 — on a board
    # seconds old. The newest applied event is the honest stamp: it is the last
    # mutation the board records.
    newest_ts = 0.0
    if _is_sqlite():
        # No database and no JSON history = nothing to replay; opening the
        # database would CREATE it (sqlite3.connect), turning a diagnostic into
        # a writer (E-040). With a JSON log present we still open it: that is
        # the one-time import path.
        if not os.path.isfile(paths["db"]) and not os.path.isfile(paths["events"]):
            return board
        conn = _sqlite_active(paths)
        own = None
        if conn is None:
            try:
                conn = _sqlite_conn(paths)
                own = conn
            except sqlite3.Error:
                return board
        try:
            if own is not None:
                _sqlite_migrate_files(paths, conn)
            rows = conn.execute("SELECT data FROM events ORDER BY seq").fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            if own is not None:
                try:
                    own.close()
                except sqlite3.Error:
                    pass
        for (data,) in rows:
            try:
                ev = json.loads(data)
            except ValueError:
                skipped_lines += 1
                continue
            try:
                _apply_event(board, ev)
                newest_ts = max(newest_ts, float(ev.get("ts") or 0.0))
            except Exception:
                skipped_lines += 1
        if skipped_lines:
            board["_metadata"] = board.get("_metadata", {})
            board["_metadata"]["replay_skipped_lines"] = skipped_lines
        if newest_ts:
            board["updated"] = newest_ts
        return board
    try:
        with open(paths["events"], encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    # NEW: Skip malformed JSON but log for diagnostics
                    skipped_lines += 1
                    # Could emit warning, but silently skip for now (fail-open)
                    # In production, operator would see these in doctor output
                    continue
                except Exception:
                    # Catch other errors (e.g., encoding, memory) and skip
                    skipped_lines += 1
                    continue
                
                try:
                    _apply_event(board, ev)
                    newest_ts = max(newest_ts, float(ev.get("ts") or 0.0))
                except Exception:
                    # NEW: If applying an event crashes, skip it but keep going
                    # (HIGH #1: Corruption recovery - keep as much state as possible)
                    skipped_lines += 1
                    continue
    except (OSError, UnicodeDecodeError):
        # A missing log is empty (OSError); a log that is not valid UTF-8 is
        # undecodable, so it too folds to an empty board instead of raising.
        # Discard any prefix already folded: returning a partial replay would
        # make recovery depend on where corruption happened in the file.
        board = _empty_board()
        skipped_lines = 0
        newest_ts = 0.0

    # Store skipped line count for diagnostics (can be exposed in doctor())
    # For now, it's available but not used in output
    if skipped_lines > 0:
        board["_metadata"] = board.get("_metadata", {})
        board["_metadata"]["replay_skipped_lines"] = skipped_lines
    if newest_ts:
        board["updated"] = newest_ts

    return board

# Event-fold helpers live in blackboard_fold.py; their names are bound after
# this module finishes loading, when the canonical constants are available.

# Focus keys that must survive key-cap eviction: they carry the session
# scope/status the hook engine and help route on. A busy board
# must never evict the very keys the methodology is steering from.
# methodology.last_* keys are also protected: they mirror the E→IR→SP→S→QR→PR
# chain position (write_key stamps them from each stage's run key).
# (The bridge.last_* entries were ghosts — no reader or writer ever existed —
# and are removed; re-add a key here only when both sides of its contract ship.)
# `direction` is the project's declared heading: its reader is the `memory`
# section compact_context() builds in the same change, so both sides ship.
_BRIDGE_KEYS = frozenset({
    "scope", "status", "direction",
    "methodology.last_experiment", "methodology.last_ir", "methodology.last_sp",
    "methodology.last_story", "methodology.last_qr", "methodology.last_pr"
})
# A methodology stage's run-key prefix → the methodology.last_* mirror key
# write_key stamps from it (the only writers: each close-out writes its run
# key, e.g. `write --key E-001 --value "APPROVED …"` mirrors
# methodology.last_experiment; the S stage's bridge close-out writes
# `story.{story_key}`, which mirrors methodology.last_story). Read back by
# compact_context() in chain order.
_METHODOLOGY_MIRROR_KEYS = (
    ("E-", "methodology.last_experiment"),
    ("IR-", "methodology.last_ir"),
    ("SP-", "methodology.last_sp"),
    ("S-", "methodology.last_story"),
    ("story.", "methodology.last_story"),
    ("QR-", "methodology.last_qr"),
    ("PR-", "methodology.last_pr"),
)

# --- alert routing ---------------------------------------------------------------
def _alert_is_duplicate(board: dict, alert: dict, channel: str, kind: str,
                        text: str) -> bool:
    """True when *alert* is a LIVE duplicate for (channel, kind, text) (E-358).

    A retired alert is withdrawn and stays on the board only for provenance;
    it must not suppress a fresh identical alert.
    """
    if alert.get("channel") != channel or alert.get("kind") != kind \
            or alert.get("text") != text:
        return False
    from .blackboard_handoff import _alert_retired
    return not _alert_retired(alert, channel, board.get("retired") or {})


def _route_alerts(paths: dict, board: dict, match: str, kind: str, text: str) -> None:
    """Route one alert to every subscription whose pattern matches `match`.
    Dedup identical (channel, kind, text) alerts; append as real events so
    replay reproduces them."""
    raw_text = str(text)
    for sub in board["subscriptions"]:
        try:
            hit = fnmatch.fnmatchcase(match, sub["pattern"])
        except Exception:
            hit = False
        if not hit:
            continue
        channel = sub.get("channel", "session")
        if not _alert_channel_allowed(board, channel):
            # A retired channel is withdrawn: routing there would create an
            # alert every reader hides (E-356).
            continue
        # The routed event carries the same per-channel budget the fold and
        # post_alert apply, so dedup compares the stored text, not a longer
        # pre-truncation spelling (E-428).
        text = raw_text[:_alert_text_cap(channel)]
        if any(_alert_is_duplicate(board, al, channel, kind, text)
               for al in board["alerts"]):
            continue
        base_id = (f"a{int(time.time() * 1000):013d}"
                   f"{len(board['alerts']) % 1000:03d}")
        ev = {"event": "alert", "channel": channel, "kind": kind, "text": text,
              "id": _unique_alert_id(board, base_id),
              "ts": time.time()}
        _append_event(paths, ev)
        _apply_event(board, ev)

def _neighbor_channels(board: dict, node: str) -> list:
    """Channels implied by graph links: mutations on `node` may concern its
    neighbors — surfaced via the subscription of any watcher matching the
    neighbor name (pattern match on the neighbor, not the source)."""
    chans = []
    for l in board["links"]:
        other = l["b"] if l["a"] == node else (l["a"] if l["b"] == node else None)
        if other is None:
            continue
        for sub in board["subscriptions"]:
            try:
                if fnmatch.fnmatchcase(other, sub["pattern"]):
                    chans.append(sub["channel"])
            except Exception:
                continue
    return chans

def _event_marker(paths: dict) -> int:
    """Cheap append marker for the active event store (size or max seq)."""
    if _is_sqlite():
        conn = _sqlite_active(paths)
        if conn is None:
            return 0
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
        except sqlite3.Error:
            return 0
        return int(row[0]) if row else 0
    try:
        return os.path.getsize(paths["events"])
    except OSError:
        return 0


def _mutation_changed(paths: dict, marker: int,
                      cleanup_changed: bool = False) -> bool:
    """True when the mutator appended an event or cleanup changed the board.

    A mutator that appends no event and changes no state must not rewrite the
    snapshot or advance board.updated (E-394).
    """
    return bool(cleanup_changed) or _event_marker(paths) != marker


def _mutate(
    project_root: str,
    mutator: Callable[[dict[str, Any]], tuple[dict[str, Any], _MutationResult]],
) -> _MutationResult:
    """Run mutator(board)->(board, result) under one lock scope.

    The whole read-modify-write is one lock scope, so concurrent writers
    serialize and no update is lost. Lock acquisition performs its own bounded
    retry; if it still fails, no mutation runs and the error surfaces. This
    operation is never retried after entering the mutator: a storage failure
    after event append could otherwise append the same event a second time.

    Handoff TTL is enforced HERE, on the shared mutation path, for every
    event kind (E-040): the old alert-branch-only placement let a snapshot
    that already carried a stale handoff survive write/list/canvas/tool
    mutations forever — the live board accumulated 10 signals aged 2-3 days
    while daily work ran hundreds of mutations. The condition is unchanged
    (kind == "handoff" AND age > TTL); only the placement moved, so fresh
    signals still survive and the event-sourced consumption contract (TD-014)
    is untouched.
    """
    paths = board_paths(project_root)
    # The first mutation needs a directory in which to create its lock file.
    # Reads remain side-effect free for projects with no board yet.
    os.makedirs(paths["dir"], exist_ok=True)
    with _board_lock(paths):
        board = _read_snapshot(paths)
        alerts_before = len(board.get("alerts") or [])
        _cleanup_stale_handoffs(board)
        cleanup_changed = len(board.get("alerts") or []) != alerts_before
        marker = _event_marker(paths)
        board, result = mutator(board)
        if not _mutation_changed(paths, marker, cleanup_changed):
            # Nothing was appended and no cleanup happened: leave the
            # snapshot and its updated stamp untouched (E-394).
            return result
        board["updated"] = time.time()
        _write_snapshot_atomic(paths, board)
        _truncate_events_if_needed(paths)
        return result

# --- freshness planes (witness / retired) ---------------------------------------
# The board stores ANCHORS, the verdict is derived (modules/freshness.py). Write
# paths stamp a witness in the SAME mutation scope as the claim itself (event
# first, one lock, one snapshot) — a claim whose anchor lands in a later write
# could be read in the gap between the two, which is exactly the shape the
# freshness plane exists to remove.
def _witness_event(project_root: str, target: str, scope: str = ""):
    """A witness event for `target`, or None when there is nothing to anchor.

    Fail-open: git unavailable / freshness switched off → no event (the claim
    then reads UNKNOWN, which is the honest answer, not a fabricated CURRENT).
    """
    if not fr.enabled() or not str(target or "").strip():
        return None
    try:
        if fr.head(project_root) is None:
            return None
        anchor = fr.witness_of(project_root, scope=scope)
    except Exception:
        return None
    return {"event": "witness", "target": str(target)[:200],
            "commit": anchor["commit"], "tree": anchor["tree"],
            "scope": anchor["scope"], "ts": anchor["ts"]}

def _retire_targets(board: dict, target: str) -> list:
    """Alert ids a retirement of `target` withdraws.

    `handoff.<skill>` withdraws every waiting signal on the channel; an alert
    id withdraws that signal; anything else is read as a run key and withdraws
    every signal that cites it (`E-048`, `story.1-1-x`, …) — the mechanical
    form of "yesterday's decision no longer applies".
    """
    t = _canonical_retire_target(target)
    if not t:
        return []
    ids = []
    if t.startswith("handoff."):
        for a in board["alerts"]:
            if a.get("channel") == t and a.get("kind") == "handoff" and a.get("id"):
                ids.append(a["id"])
        return ids
    for a in board["alerts"]:
        if a.get("id") == t:
            ids.append(t)
            return ids
    for a in board["alerts"]:
        if (a.get("kind") == "handoff" and a.get("id")
                and str(a.get("text", "")).startswith(f"{t}:")):
            ids.append(a["id"])
    return ids

def _normalized_retire_reason(reason) -> str:
    """Normalize a retirement reason like the rest of the write plane (E-406)."""
    return str(reason if reason is not None else "").strip()[:MAX_ALERT_TEXT]


def _retire_events(board: dict, target: str, reason: str, ts: float | None = None) -> list:
    """Retire events withdrawing `target` plus every signal that carries it."""
    t = _canonical_retire_target(target)
    if not t:
        return []
    now = float(ts if ts is not None else time.time())
    events = [{"event": "retire", "target": t,
               "reason": _normalized_retire_reason(reason), "ts": now}]
    for aid in _retire_targets(board, t):
        if aid == t:
            # The base event already retires this alert id with the caller's
            # reason: expanding it again would duplicate the event and
            # overwrite that reason (E-390).
            continue
        events.append({"event": "retire", "target": aid,
                       "reason": _normalized_retire_reason(f"retired with {t}"),
                       "ts": now})
    return events

def retire(project_root: str, target: str, reason: str = "") -> dict:
    """Withdraw a claim: "this no longer applies" as a first-class event.

    The sibling of `consume` (complete the handshake) and `forget` (drop a
    key): a retirement keeps the claim's own ts — the age stays honest — and
    changes what the claim MEANS. Retired signals stop being delivered as live
    work; retired keys keep their value but read RETIRED.
    """
    t = _canonical_retire_target(target)
    if not t:
        return {"ok": False, "error": "retire needs a target (key, alert id or handoff.<skill>)"}
    reason_text = _normalized_retire_reason(reason)

    def mut(board):
        paths = board_paths(project_root)
        if t in (board.get("retired") or {}) and _noop_event_guard():
            # A retirement is terminal until the claim is reasserted by a new
            # write: re-retiring it must not rewrite the marker, spend event
            # capacity or announce a second retirement (E-384).
            return board, {"ok": True, "target": t, "signals": 0,
                           "reason": reason_text,
                           "root": paths["root"], "duplicate": True}
        events = _retire_events(board, t, reason_text)
        signals = len([aid for aid in _retire_targets(board, t) if aid])
        for ev in events:
            _append_event(paths, ev)
            _apply_event(board, ev)
        return board, {"ok": True, "target": t, "signals": signals,
                       "reason": reason_text,
                       "root": paths["root"]}

    ack = _mutate(project_root, mut)
    # A retirement is an operator-visible state change, so it is announced on
    # the session channel (announce-only, like every other lifecycle signal).
    if ack.get("duplicate"):
        return ack
    try:
        post_alert(project_root, "session", AlertKind.RETIRED.value,
                   f"retired '{t}' — {ack.get('signals', 0)} waiting signal(s) "
                   f"no longer apply{f': {reason_text}' if reason_text else ''}",
                   sender="freshness")
    except Exception:
        pass
    return ack

def witness_map(project_root: str) -> dict:
    """Every stored witness anchor: {target: {commit, tree, scope, ts}}."""
    return dict(read_board(project_root).get("witness") or {})

def retired_map(project_root: str) -> dict:
    """Every retirement marker: {target: {reason, ts}}."""
    return dict(read_board(project_root).get("retired") or {})

# --- text keys -------------------------------------------------------------------
def forget_key(project_root: str, key: str) -> dict:
    """Remove one namespaced key from the board (event-sourced).

    The board only ever retired a key through the cap (oldest-first, above
    MAX_KEYS); there was no way to drop a key a run no longer needs, so old
    per-record run-keys accumulated until every board log read a capacity
    warning. This appends a `key-forget` event; replay folds it, so the removal
    survives a snapshot rebuild and stays drift-free. Bridge keys (`scope`,
    `status`, `methodology.last_*`) and the current hot key are protected — a
    forget that would blind the relay or the focus is refused, never silently
    dropped.
    """
    key = str(key or "").strip()[:200]
    if not key:
        return {"ok": False, "error": "forget needs --key"}
    if key in _BRIDGE_KEYS:
        return {"ok": False, "error": f"key '{key}' is a protected bridge key"}

    def mut(board):
        if board.get("hot") == key:
            return board, {"ok": False,
                           "error": f"key '{key}' is the board's hot focus"}
        removed = key in board["keys"]
        has_state = (removed
                     or key in (board.get("retired") or {})
                     or key in (board.get("witness") or {})
                     or any(l.get("a") == key or l.get("b") == key
                            for l in board.get("links") or []))
        if not has_state and _noop_event_guard():
            # Forgetting a key the board has never heard of, or forgetting
            # again after a real forget, changes nothing: append no event
            # (E-386).
            return board, {"ok": True, "key": key, "removed": False}
        ev = {"event": "key-forget", "key": key, "ts": time.time()}
        _append_event(board_paths(project_root), ev)
        _apply_event(board, ev)
        _clear_hot_if_dangling(board)
        return board, {"ok": True, "key": key, "removed": removed}

    return _mutate(project_root, mut)

def _normalized_key_type(value) -> str:
    """Normalize a key type like alert and cell kinds (E-408)."""
    if value is None:
        return "note"
    return str(value).strip()[:50] or "note"


def _normalized_key_value(value) -> str:
    """Normalize a key value: None is empty, other values keep their text (E-412)."""
    return str(value if value is not None else "")[:MAX_VALUE_LEN]


def write_key(project_root: str, key: str, value, *, type_: str = "note",
              hot: bool = False) -> dict:
    """Write (create or overwrite) a namespaced key. Returns the ack.
    
    NEW: Bounds enforcement visible - checks MAX_KEYS limit before write (MEDIUM #4 / ISSUE #63)
    Oldest keys are expired when limit is reached.
    """
    key = _normalized_arg(key, 200)
    if not key:
        return {"ok": False, "error": "empty key"}
    value = _normalized_key_value(value)
    event = {"event": "write", "key": key, "value": value,
             "type": _normalized_key_type(type_), "hot": bool(hot), "ts": time.time()}
    superseded: list = []  # records this write re-measures (cascade source)

    def mut(board):
        paths = board_paths(project_root)
        _append_event(paths, event)
        # The fold caps the plane as it folds, so the eviction happens HERE and
        # the notice has to read the difference: the old `keys_count > MAX_KEYS`
        # guard could never be true (the fold had already capped), so the key
        # plane announced nothing at all (E-240 — a 130-write probe lost two
        # keys and printed no line).
        before = set(board["keys"])
        _apply_event(board, event)
        dropped = sorted(before - set(board["keys"]))
        if dropped:
            # Log warning about bounds enforcement (one emitter, E-113)
            _bounds_notice("keys", len(board["keys"]), MAX_KEYS, dropped=dropped)

        _clear_hot_if_dangling(board)
        _route_alerts(paths, board, event["key"], "update",
                      f"key '{event['key']}' updated ({event['type']})")
        # Methodology relay mirror (no nesting — the mirror rides this
        # mutation): a stage's run-key write is the chain heartbeat, so
        # stamp methodology.last_* from it (E-/IR-/SP-/S-/QR-/PR-). Any
        # other key just leaves the mirror untouched.
        for prefix, mirror in _METHODOLOGY_MIRROR_KEYS:
            if event["key"].startswith(prefix):
                # Stamp the identity once. A caller whose value already opens
                # with the run key (the IR close-out writes
                # `IR-2026-09-28 READY — …`, its value *is* the verdict line)
                # must not become `IR-2026-09-28: IR-2026-09-28 READY — …` on
                # the relay: the chain line is where a router reads the
                # identity, and a doubled one reads like two runs (dogfood
                # board, 2026-09-28).
                raw = str(event["value"])
                opens_with_key = (raw.startswith(f"{event['key']}:")
                                  or raw.startswith(f"{event['key']} "))
                mirror_event = {
                    "event": "write", "key": mirror,
                    "value": (raw if opens_with_key
                              else f"{event['key']}: {raw}")[:MAX_VALUE_LEN],
                    "type": "state", "hot": False, "ts": event["ts"],
                }
                _append_event(paths, mirror_event)
                _apply_event(board, mirror_event)
                break
        # Run-open heartbeat (same derived-event idiom as the relay mirror):
        # marking a key hot means a run started, so a bridge `status` left at
        # the PREVIOUS run's `complete` must stop claiming the work is done —
        # that stale `complete` is what made help route "work is done,
        # here is the next step" while a UX run was mid-discovery (real
        # session, 2026-09-21: read --context returned status=complete with
        # hot=ux.mailjs). Only corrects a finished status; an unset status is
        # no claim at all, and an explicit `write --key status --value …`
        # always wins. A write to the bridge keys themselves never re-stamps.
        opened_status = None
        if hot and event["key"] not in _BRIDGE_KEYS:
            # A retired status is withdrawn, not a finished claim to correct:
            # reactivating it here would rewrite it in-progress and drop the
            # retirement marker (E-333).
            current = (board["keys"].get("status")
                       if "status" not in (board.get("retired") or {}) else None)
            current_val = str(current.get("value", "")).strip().lower() \
                if isinstance(current, dict) else ""
            if current_val in ("complete", "done"):
                status_event = {"event": "write", "key": "status",
                                "value": "in-progress", "type": "state",
                                "hot": False, "ts": event["ts"]}
                _append_event(paths, status_event)
                _apply_event(board, status_event)
                opened_status = "in-progress"
        ack = {"ok": True, "key": event["key"], "hot": event["hot"],
               "root": board_paths(project_root)["root"]}
        if opened_status:
            ack["status"] = opened_status
        if board.get("hot") == event["key"] and not hot:
            ack["dirty_notice"] = f"key '{event['key']}' is hot on the board"
        # Watch-plane stamp (same scope, no nesting): a hot run-key write is
        # the run's opening heartbeat, so its owning stage registers as the
        # live watcher — the `watchers` plane has a writer for every stage
        # the skill contract touches, and compact_context's watcher list
        # reflects who is actually alive mid-run (bounded to MAX_WATCHERS).
        # Bridge keys (scope/status/purpose…) are focus plumbing, not stage
        # runs — they stamp no watcher. Mirrors _skill_for_run_key exactly.
        if hot and event["key"] not in _BRIDGE_KEYS:
            owner = _skill_for_run_key(event["key"])
            if owner:
                watch_event = {"event": "watch", "watcher": owner,
                               "ts": event["ts"]}
                _append_event(paths, watch_event)
                _apply_event(board, watch_event)
                ack["watchers"] = sorted(board["watchers"].keys())
        # Freshness anchor: the write is where a claim begins, so its witness
        # is stamped in this same mutation (event-first, one lock, one
        # snapshot) — never in a second write a reader could interleave with.
        w_ev = _witness_event(project_root, event["key"],
                              fr.record_scope(project_root, event["key"]))
        if w_ev:
            _append_event(paths, w_ev)
            _apply_event(board, w_ev)
            ack["witness"] = {"commit": w_ev["commit"], "tree": w_ev["tree"]}
        # Cascade invalidation (the plane that used to be declared but dead):
        # writing a NEW record id that older records declare themselves
        # re-measured by retires those older claims in the same breath —
        # "E-019 superseded by E-053" is now a mechanic, not a convention.
        if _RECORD_KEY_RE.match(event["key"]):
            for old in fr.superseded_records(project_root, event["key"]):
                superseded.append(old)
                for r_ev in _retire_events(board, old,
                                           f"superseded by {event['key']}",
                                           event["ts"]):
                    _append_event(paths, r_ev)
                    _apply_event(board, r_ev)
        return board, ack

    ack = _mutate(project_root, mut)
    for old in dict.fromkeys(superseded):
        try:
            post_alert(project_root, "session",
                       AlertKind.CASCADE_INVALIDATION.value,
                       f"{old} superseded by {event['key']} — waiting claims "
                       f"citing it are cascade-invalidated",
                       sender="freshness")
        except Exception:
            pass
    return ack

def _normalized_arg(value, cap: int) -> str:
    """Normalize a write-plane argument; None is blank, not the text 'None' (E-410)."""
    return str(value if value is not None else "").strip()[:cap]


def _canonical_channel(value) -> str:
    """Trim a channel; handoff.<skill> protocol names are canonical lowercase (E-431)."""
    ch = _normalized_arg(value, MAX_CHANNEL_LEN)
    if ch[:len("handoff.")].lower() == "handoff.":
        return ch.lower()
    return ch


def _normalized_handoff_skill(value) -> str:
    """Normalize a handoff skill selector to its canonical lowercase spelling (E-431)."""
    return _normalized_arg(value, MAX_CHANNEL_LEN - len("handoff.")).lower()


def _canonical_retire_target(value) -> str:
    """Canonicalize a retirement target; handoff.<skill> names lowercase (E-431)."""
    target = str(value or "").strip()[:200]
    if target[:len("handoff.")].lower() == "handoff.":
        return target.lower()
    return target


def _optional_blank(value) -> bool:
    """True when an optional argument is absent or only whitespace (E-395)."""
    return value is None or not str(value).strip()


def set_hot(project_root: str, key: str | None) -> dict:
    """Focus one key (hot) or clear focus (key=None)."""
    if not _optional_blank(key):
        event = {"event": "hot", "key": str(key).strip()[:200], "ts": time.time()}
    else:
        event = {"event": "hot", "clear": True, "ts": time.time()}

    def mut(board):
        desired = None
        if event.get("key"):
            desired = (event["key"]
                       if event["key"] in board["keys"]
                       and event["key"] not in (board.get("retired") or {})
                       else None)
        if board.get("hot") == desired and _noop_event_guard():
            # A focus call that lands on the current focus changes nothing:
            # append no event (E-383).
            return board, {"ok": True, "hot": board["hot"]}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        _clear_hot_if_dangling(board)
        return board, {"ok": True, "hot": board["hot"]}

    return _mutate(project_root, mut)

# --- lists -----------------------------------------------------------------------
def list_add(project_root: str, key: str, item: str) -> dict:
    """Append one item to an ordered list key (creates the list on first add)."""
    key = _normalized_arg(key, 200)
    item = _normalized_list_item(item)
    if not key:
        return {"ok": False, "error": "empty key"}
    if not item:
        return {"ok": False, "error": "empty item"}
    event = {"event": "list_add", "key": key, "item": item, "ts": time.time()}

    def mut(board):
        paths = board_paths(project_root)
        entry = board["keys"].get(event["key"])
        if entry is not None and not isinstance(entry.get("value"), list):
            # A text key is not a list: appending would silently discard the
            # text, so refuse before mutating (E-421).
            return board, {"ok": False,
                           "error": f"key '{event['key']}' is not a list"}
        _append_event(paths, event)
        _apply_event(board, event)
        _clear_hot_if_dangling(board)
        _route_alerts(paths, board, event["key"], "update",
                      f"list '{event['key']}' +1 item (n="
                      f"{len(board['keys'].get(event['key'], {}).get('value', []))})")
        return board, {"ok": True, "key": event["key"],
                       "count": len(board["keys"].get(event["key"], {}).get("value", []))}

    return _mutate(project_root, mut)

def list_clear(project_root: str, key: str) -> dict:
    """Remove every item from a list key (keeps the key, now an empty list).
    One-command close-out for run lists (pending/branches/failures)."""
    key = _normalized_arg(key, 200)
    if not key:
        return {"ok": False, "error": "empty key"}
    event = {"event": "list_clear", "key": key, "ts": time.time()}

    def mut(board):
        entry = board["keys"].get(event["key"])
        had = len(entry["value"]) if entry and isinstance(entry.get("value"), list) else 0
        if had == 0 and _noop_event_guard():
            # Clearing an empty or missing list changes nothing: append no
            # event (E-383).
            return board, {"ok": True, "key": event["key"], "cleared": 0}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "key": event["key"], "cleared": had}

    return _mutate(project_root, mut)

def _normalized_list_item(item) -> str:
    """Normalize a list item selector like list_add stores it (E-399/E-410)."""
    return _normalized_arg(item, MAX_LIST_ITEM_LEN)


def _normalized_list_index(value):
    """Return (present, ok, index): normalize a list index selector (E-423)."""
    if value is None:
        return False, True, None
    if isinstance(value, bool):
        return True, False, None
    if isinstance(value, int):
        return True, True, value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False, True, None
        try:
            return True, True, int(text)
        except ValueError:
            return True, False, None
    return True, False, None


def list_remove(project_root: str, key: str, *, item: str | None = None,
                index: int | None = None) -> dict:
    """Remove by exact item text or by index (0-based, oldest first).

    An item selector is trimmed like list_add stores items, so a padded
    spelling still matches the stored item (E-399).
    """
    key = _normalized_arg(key, 200)
    if not key:
        return {"ok": False, "error": "empty key"}
    event = {"event": "list_remove", "key": key, "ts": time.time()}
    if item is not None:
        event["item"] = _normalized_list_item(item)
    else:
        present, ok, idx = _normalized_list_index(index)
        if not present:
            return {"ok": False, "error": "list-remove needs --item or --index"}
        if not ok:
            return {"ok": False,
                    "error": "list-remove needs an integer --index"}
        event["index"] = idx

    def mut(board):
        entry = board["keys"].get(event["key"])
        values = (entry.get("value")
                  if entry and isinstance(entry.get("value"), list) else None)
        before = len(values) if values is not None else 0
        changed = False
        if values is not None:
            if event.get("index") is not None:
                try:
                    idx = int(event["index"])
                    changed = -before <= idx < before
                except (TypeError, ValueError):
                    changed = False
            elif event.get("item") is not None:
                changed = str(event["item"]) in values
        if not changed and _noop_event_guard():
            # Removing an absent item or an out-of-range index changes nothing:
            # append no event (E-383).
            return board, {"ok": True, "key": event["key"], "removed": 0,
                           "count": before}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        entry = board["keys"].get(event["key"])
        after = len(entry["value"]) if entry and isinstance(entry.get("value"), list) else 0
        return board, {"ok": True, "key": event["key"], "removed": before - after,
                       "count": after}

    return _mutate(project_root, mut)

# --- graph links -------------------------------------------------------------------
def _retired_node(board: dict, node: str) -> str | None:
    """Return *node* when it names retired state, else None (E-363).

    Keys retire under their own name; a canvas node is ``canvas:<name>`` while
    its retirement marker is the bare canvas name, so both spellings resolve.
    """
    retired = board.get("retired") or {}
    if not node:
        return None
    if node in retired:
        return node
    if node.startswith("canvas:") and node[len("canvas:"):] in retired:
        return node
    return None


def _link_retired_endpoint(board: dict, a: str, b: str) -> str | None:
    for end in (a, b):
        if _retired_node(board, end):
            return end
    return None


def _link_edge_exists(board: dict, a: str, b: str, relation: str) -> bool:
    """True when the identical directed edge is already on the board (E-376)."""
    return any(
        l.get("a") == a and l.get("b") == b and l.get("relation") == relation
        for l in board.get("links") or [])


def link(project_root: str, a: str, b: str, relation: str = "related") -> dict:
    """Connect two nodes (key or canvas names) with a directed relation."""
    a, b = _normalized_arg(a, 200), _normalized_arg(b, 200)
    if not a or not b or a == b:
        return {"ok": False, "error": "link needs two distinct nodes"}
    event = {"event": "link", "a": a, "b": b,
             "relation": _normalized_arg(relation, 50) or "related", "ts": time.time()}

    def mut(board):
        retired_end = _link_retired_endpoint(board, a, b)
        if retired_end:
            return board, {"ok": False,
                           "error": f"endpoint '{retired_end}' is retired"}
        if _link_edge_exists(board, event["a"], event["b"], event["relation"]):
            # A duplicate link adds no edge: it is a no-op and must not
            # announce a relation that already existed (E-376).
            return board, {"ok": True, "a": event["a"], "b": event["b"],
                           "relation": event["relation"], "duplicate": True}
        paths = board_paths(project_root)
        _append_event(paths, event)
        _apply_event(board, event)
        for chan in _neighbor_channels(board, event["a"]):
            _route_alerts(paths, board, event["b"], "link",
                          f"'{event['b']}' linked to '{event['a']}' ({event['relation']})")
        return board, {"ok": True, "a": event["a"], "b": event["b"],
                       "relation": event["relation"]}

    return _mutate(project_root, mut)

def unlink(project_root: str, a: str, b: str, relation: str | None = None) -> dict:
    a, b = _normalized_arg(a, 200), _normalized_arg(b, 200)
    if not a or not b:
        # A blank endpoint names no edge: refuse it like link before mutating
        # (E-418).
        return {"ok": False, "error": "unlink needs --a and --b"}
    event = {"event": "unlink", "a": a, "b": b, "ts": time.time()}
    if not _optional_blank(relation):
        event["relation"] = _normalized_arg(relation, 50)

    def mut(board):
        has_edge = any(
            l.get("a") == event["a"] and l.get("b") == event["b"]
            and (not event.get("relation")
                 or l.get("relation") == event.get("relation"))
            for l in board.get("links") or [])
        if not has_edge and _noop_event_guard():
            # An absent edge is not a relation change: append no event (E-381).
            return board, {"ok": True, "removed": 0}
        before = len(board["links"])
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "removed": before - len(board["links"])}

    return _mutate(project_root, mut)

def _relation_filter(relation) -> str:
    """Normalize an optional relation filter like link stores it (E-397/E-404)."""
    return str(relation).strip()[:50] if relation is not None else ""


def neighbors(project_root: str, node: str, relation: str | None = None) -> list:
    """One-hop neighborhood (both link directions), optionally filtered."""
    node = str(node).strip()[:200]
    board = read_board(project_root)
    # A retired key or canvas is withdrawn: it has no live neighborhood, and
    # an edge to a retired neighbor is not live relation (E-337/E-363).
    if _retired_node(board, node):
        return []
    rel_filter = _relation_filter(relation)
    out, seen = [], set()
    for l in board["links"]:
        if rel_filter and l["relation"] != rel_filter:
            continue
        if l["a"] == node:
            other, direction = l["b"], "out"
        elif l["b"] == node:
            other, direction = l["a"], "in"
        else:
            continue
        if _retired_node(board, other):
            continue
        if other not in seen:
            seen.add(other)
            out.append({"node": other, "relation": l["relation"], "direction": direction})
    return out

# --- canvases (dynamic surfaces) -----------------------------------------------------
def _parse_grid(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service._parse_grid(*args, **kwargs)

def canvas_create(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_create(*args, **kwargs)

def canvas_set(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_set(*args, **kwargs)

def canvas_remove(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_remove(*args, **kwargs)

def canvas_move(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_move(*args, **kwargs)

def canvas_resize(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_resize(*args, **kwargs)

def canvas_clear(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_clear(*args, **kwargs)

def canvas_focus(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_focus(*args, **kwargs)

def canvas_watch(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.canvas_watch(*args, **kwargs)

def read_canvas(*args, **kwargs):
    """Compatibility delegate to the blackboard canvas service."""
    from . import blackboard_canvas as service
    return service.read_canvas(*args, **kwargs)

def _watched_canvas_names(board: dict, target: str) -> list:
    """Active (non-retired) canvases whose watch prefix matches `target`."""
    names: list[str] = []
    if not target:
        return names
    for name, cv in board["canvases"].items():
        if _retired_node(board, f"canvas:{name}"):
            # A retired canvas is withdrawn: its watch feed must not push
            # live cells or alerts (E-364).
            continue
        for w in cv.get("watch", []):
            if _watch_matches(w, target):
                names.append(name)
                break
    return names

def _touch_canvases(board: dict, paths: dict, tool: str, target: str) -> list:
    """Push one audited touch into every canvas watching a matching path.

    Called by stamp_tool_event in the same lock scope (no nesting).
    Returns touched canvas names."""
    touched: list[str] = []
    for name in _watched_canvas_names(board, target):
        ev = {"event": "canvas_touch", "name": name,
              "path": target[:MAX_CELL_ID],
              "content": f"{tool}: {os.path.basename(target)}"[:MAX_CELL_LEN],
              "ts": time.time()}
        _append_event(paths, ev)
        _apply_event(board, ev)
        _route_alerts(paths, board, f"canvas:{name}", "canvas",
                      f"canvas '{name}' live: {tool} touched {target}")
        touched.append(name)
    return touched

def _normalized_tool_name(value) -> str:
    """Normalize an audited tool name before it keys the last_tool plane (E-401)."""
    return str(value or "").strip()[:100]


def _normalized_watch_path(value) -> str:
    """Normalize a watched or touched path to the canvas watch budget (E-407)."""
    return str(value or "").strip()[:MAX_WATCH_PATH_LEN]


def _normalized_tool_target(value) -> str:
    """Normalize an audited tool target like canvas_watch stores its path (E-401/E-407)."""
    return _normalized_watch_path(value)


def _normalized_hook_event(value) -> str:
    """Normalize an audited hook phase label (E-409)."""
    return str(value or "").strip()[:40]


def _blank_tool_stamp(tool_name: str, target: str) -> bool:
    """True when a tool stamp has a blank tool or target and mutates nothing (E-425)."""
    return not tool_name or not target


def stamp_tool_event(project_root: str, tool_name: str, target: str, hook_event: str = "", *,
                     _only_if_watched: bool = False) -> dict:
    """Fold one tool touch into the board in a single lock scope.

    Skill-side entry point (CLI: `canvas touch`): appends the
    `last_tool.<tool>` key as a `tool` event plus a `canvas_touch` push to
    watching canvases in the same scope. The audit hook deliberately does
    NOT call this (the engine write path is blackboard-free). One `_mutate`,
    so no writer can interleave; all event-sourced, so `last_tool.*`
    survives a snapshot rebuild. Never nest inside another _mutate scope.
    
    NEW: Optional hook_event parameter to track PreToolUse/PostToolUse sequence (HIGH #7)
    NEW: Session ID inclusion for multi-session isolation (PHASE 2 #2)
    """
    tool_name = _normalized_tool_name(tool_name)
    target = _normalized_tool_target(target)
    if _blank_tool_stamp(tool_name, target):
        return {"ok": True, "touched": 0}
    
    # NEW: Extract session_id from latest SessionStart marker (PHASE 2 #2)
    session_id = ""
    try:
        paths = board_paths(project_root)
        with open(paths["events"], "r", encoding="utf-8") as f:
            lines = f.readlines()
        # Scan backwards to find last session_start
        for line in reversed(lines[-1000:]):  # Only check last 1000 lines for efficiency
            try:
                entry = json.loads(line)
                if entry.get("type") == "session_marker" and entry.get("hook_event") == "SessionStart":
                    session_id = entry.get("session_id", "")
                    break
            except (json.JSONDecodeError, ValueError):
                pass
    except (OSError, IOError):
        pass  # Can't read events file, continue without session_id
    
    event = {"event": "tool", "tool": tool_name, "target": target, "ts": time.time()}
    phase = _normalized_hook_event(hook_event)
    if phase:
        event["hook_event"] = phase  # NEW: PreToolUse or PostToolUse
    if session_id:
        event["session_id"] = session_id  # NEW: Multi-session isolation (PHASE 2 #2)

    def mut(board):
        paths = board_paths(project_root)
        if (_only_if_watched and _noop_event_guard()
                and not _watched_canvas_names(board, target)):
            # canvas_touch's documented contract: a board with no matching
            # canvas is a no-op success, so spend no event and stamp no
            # last_tool key for a touch nothing watched (E-392).
            return board, {"ok": True, "touched": 0, "canvases": []}
        _append_event(paths, event)
        _apply_event(board, event)
        # Real-time canvas push: watched canvases record the touch (same scope).
        touched = _touch_canvases(board, paths, tool_name, target)
        return board, {"ok": True, "touched": len(touched), "canvases": touched}

    return _mutate(project_root, mut)

def canvas_touch(project_root: str, path: str, *, tool: str = "watch",
                 hook_event: str = "") -> dict:
    """Report one path touch to every canvas watching a matching prefix.

    The engine write path is blackboard-free, so a watched canvas is fed by
    its producers rather than by the PostToolUse hook: after touching a path,
    a skill calls this (CLI: `canvas touch --path P [--tool T]`) and every
    canvas whose `watch` prefix matches records an `auto` cell — the same
    event a filesystem watcher would have produced. Reports only; a board
    with no matching canvas is a no-op success.
    """
    target = str(path or "").strip()
    if not target:
        return {"ok": False, "error": "canvas-touch needs --path"}
    return stamp_tool_event(project_root, str(tool or "watch").strip() or "watch",
                            target, hook_event, _only_if_watched=True)

def _watch_matches(watch_path: str, target: str) -> bool:
    """Normalize a watch-prefix match (agnostic to rel/abs, backslash, ./).

    A raw string `startswith` misfired here — a rel path never matched the
    abs path a skill wrote to the watch, or vice versa."""
    import re as _re
    w = _re.sub(r"(?i)^[a-z]:", "", str(watch_path or "").replace("\\", "/"))
    t = _re.sub(r"(?i)^[a-z]:", "", str(target or "").replace("\\", "/"))
    w = _re.sub(r"/{2,}", "/", w).rstrip("/")
    t = _re.sub(r"/{2,}", "/", t).rstrip("/")
    while t.startswith("./"):
        t = t[2:]
    while w.startswith("./"):
        w = w[2:]
    if not w or not t:
        return False
    return t == w or t.startswith(w + "/") or w.startswith(t + "/")

# --- subscriptions & alerts ----------------------------------------------------------
def subscribe(project_root: str, watcher: str, pattern: str, *,
              channel: str = "session") -> dict:
    """Watch keys/canvases by glob: matching mutations route an alert into
    `channel` ('session' → injected at session start, 'stop' → surfaced at
    stop, or any custom channel addressable via consume_alerts).

    The watch's identity is (watcher, pattern, channel): one watcher may hold
    the same pattern on several channels, and only an exact repeat is deduped
    (so a skill re-running its activation does not grow the plane). `created`
    in the ack says which happened — a caller that believes a watch is live
    should not have to infer it from a plane read.
    """
    event = {"event": "subscribe", "watcher": _normalized_arg(watcher, 100),
             "pattern": _normalized_arg(pattern, 200),
             "channel": _normalized_channel(channel), "ts": time.time()}
    if not event["watcher"] or not event["pattern"]:
        return {"ok": False, "error": "subscribe needs --watcher and --pattern"}

    def mut(board):
        if not _alert_channel_allowed(board, event["channel"]):
            # A retired channel is withdrawn: a watch on it could never
            # deliver (E-356).
            return board, {"ok": False, "retired": True,
                           "channel": event["channel"],
                           "error": f"channel '{event['channel']}' is retired"}
        # E-113: the fold expires the oldest watch when a NEW triple enters a
        # full plane, so the eviction is only visible by asking before the
        # apply — afterwards the plane is already back at the cap.
        known = any(s["watcher"] == event["watcher"]
                    and s["pattern"] == event["pattern"]
                    and s.get("channel", "session") == event["channel"]
                    for s in board["subscriptions"])
        if known and _noop_event_guard():
            # A repeated triple changes nothing: it must not spend event-log
            # capacity on a no-op write (E-381).
            return board, {"ok": True, "watcher": event["watcher"],
                           "pattern": event["pattern"], "channel": event["channel"],
                           "created": False}
        before = len(board["subscriptions"])
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        if not known and before >= MAX_SUBSCRIPTIONS:
            _bounds_notice("subscriptions", before + 1, MAX_SUBSCRIPTIONS)
        return board, {"ok": True, "watcher": event["watcher"],
                       "pattern": event["pattern"], "channel": event["channel"],
                       "created": not known}

    return _mutate(project_root, mut)

def _optional_channel_target(channel) -> str | None:
    """Normalize a provided unsubscribe channel; None means every channel (E-402)."""
    if channel is None:
        return None
    return _normalized_channel(channel)


def unsubscribe(project_root: str, watcher: str, pattern: str, *,
                channel: str | None = None) -> dict:
    """Remove a watch. With `channel`, remove only that channel's watch;
    without it, remove every channel for the (watcher, pattern) pair.

    A provided channel is normalized like subscribe stores it, so a padded
    channel targets its trimmed spelling and a blank channel targets the
    session watch subscribe would have stored (E-402).
    """
    event = {"event": "unsubscribe", "watcher": _normalized_arg(watcher, 100),
             "pattern": _normalized_arg(pattern, 200), "ts": time.time()}
    if not event["watcher"] or not event["pattern"]:
        # A blank selector names no watch: refuse it like subscribe before
        # mutating (E-419).
        return {"ok": False,
                "error": "unsubscribe needs --watcher and --pattern"}
    target_channel = _optional_channel_target(channel)
    if target_channel is not None:
        event["channel"] = target_channel

    def mut(board):
        matches = [
            s for s in board["subscriptions"]
            if s["watcher"] == event["watcher"]
            and s["pattern"] == event["pattern"]
            and (not event.get("channel")
                 or s.get("channel", "session") == event["channel"])]
        if not matches and _noop_event_guard():
            # Removing a watch that is absent changes nothing (E-381).
            return board, {"ok": True, "removed": 0}
        before = len(board["subscriptions"])
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "removed": before - len(board["subscriptions"])}

    return _mutate(project_root, mut)

def _normalized_channel(value) -> str:
    """Normalize an alert channel like post_alert stores it (E-398/E-410/E-431)."""
    return _canonical_channel(value) or "session"


def _optional_channel_filter(value) -> str:
    """Normalize an optional alert-channel filter; blank means all (E-398/E-431)."""
    if _optional_blank(value):
        return ""
    return _canonical_channel(value)


def pending_alerts(project_root: str, channel: str | None = None) -> list:
    """Read-only: live alerts awaiting a channel (all channels when None).

    A retired alert is withdrawn, not waiting (E-353): the same predicate
    replace_handoff uses (alert id, channel or cited key in the retired
    plane) filters the shared read used by the CLI and the session edges.
    A provided channel is normalized like post_alert stores it, so a padded
    channel matches its trimmed spelling and a blank/whitespace-only filter
    acts like the omitted filter (E-398).
    """
    board = read_board(project_root)
    markers = board.get("retired") or {}
    from .blackboard_handoff import _alert_retired
    alerts = [a for a in board["alerts"]
              if not _alert_retired(a, str(a.get("channel", "")), markers)]
    wanted = _optional_channel_filter(channel)
    if wanted:
        return [a for a in alerts if a["channel"] == wanted]
    return list(alerts)

def consume_alerts(project_root: str, channel: str) -> list:
    """Take and clear one channel's alerts (engine consumption point).
    Consumption is evented: replay folds consume after alert, so delivered
    alerts never resurrect from the event log. The channel is normalized like
    post_alert stores it, so padded spellings consume the stored channel and a
    blank channel falls back to session (E-398)."""
    chan = _normalized_channel(channel)

    def mut(board):
        markers = board.get("retired") or {}
        from .blackboard_handoff import _alert_retired
        # A retired alert is withdrawn, not deliverable (E-357): the same
        # retired predicate pending_alerts uses filters what the consumer gets.
        on_channel = [a for a in board["alerts"] if a["channel"] == chan]
        take = [a for a in on_channel
                if not _alert_retired(a, chan, markers)]
        if on_channel:
            # Consume still clears the channel (including retired hidden
            # alerts, so their freshness metadata is dropped per E-342), but
            # only live alerts are returned for delivery (E-357).
            ev = {"event": "consume", "channel": chan, "ts": time.time()}
            _append_event(board_paths(project_root), ev)
            _apply_event(board, ev)
        return board, take

    try:
        return _mutate(project_root, mut)
    except Exception:
        return []

# --- hand-off signals (the skill chain handshake) ------------------------------------
from .blackboard_handoff import (  # noqa: F401 — stable compatibility exports
    CHAIN, CHAIN_TERMINAL, METHODOLOGY_CHAIN, SUB_CHAINS, CHAIN_ADJACENT)

def post_handoff(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.post_handoff(*args, **kwargs)

def replace_handoff(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.replace_handoff(*args, **kwargs)

def _routed_skills(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service._routed_skills(*args, **kwargs)

def _annotate_alert(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service._annotate_alert(*args, **kwargs)

def _waiting_signals(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service._waiting_signals(*args, **kwargs)

def pending_handoffs(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.pending_handoffs(*args, **kwargs)

def pending_handoff_channels(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.pending_handoff_channels(*args, **kwargs)

def pending_handoff_freshness(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.pending_handoff_freshness(*args, **kwargs)

def recent_handoffs(*args, **kwargs):
    """Compatibility delegate to the handoff and signal delivery service."""
    from . import blackboard_handoff as service
    return service.recent_handoffs(*args, **kwargs)

from .blackboard_chain import (  # noqa: F401 — stable compatibility exports
    _KEY_PREFIX_TO_SKILL, _SENDER_RE, _RECORD_KEY_RE)

def sub_chain_skills(*args, **kwargs):
    """Compatibility delegate to the handoff-chain health analysis service."""
    from . import blackboard_chain as service
    return service.sub_chain_skills(*args, **kwargs)

def _skill_for_run_key(*args, **kwargs):
    """Compatibility delegate to the handoff-chain health analysis service."""
    from . import blackboard_chain as service
    return service._skill_for_run_key(*args, **kwargs)

def _signal_sender(*args, **kwargs):
    """Compatibility delegate to the handoff-chain health analysis service."""
    from . import blackboard_chain as service
    return service._signal_sender(*args, **kwargs)

def chain_health(*args, **kwargs):
    """Compatibility delegate to the handoff-chain health analysis service."""
    from . import blackboard_chain as service
    return service.chain_health(*args, **kwargs)

def waiting_hop_rows(*args, **kwargs):
    """Compatibility delegate to the handoff-chain health analysis service."""
    from . import blackboard_chain as service
    return service.waiting_hop_rows(*args, **kwargs)

# --- doctor (one-glance diagnostic) ----------------------------------------
_DOCTOR_CAP_WARN_PCT = 90  # compatibility constant for existing readers

def _doctor_age(ts: float) -> str:
    from .blackboard_diagnostics import _doctor_age as impl
    return impl(ts)

def _doctor_drift(paths: dict, board: dict) -> dict:
    from .blackboard_diagnostics import _doctor_drift as impl
    return impl(paths, board)

def rotate_event_log(project_root: str, max_lines: int = 10000) -> dict:
    """Stable board API for the separate event-log archive service."""
    from .blackboard_archive import rotate_event_log as rotate
    return rotate(project_root, max_lines=max_lines)

def doctor(project_root: str, *, post: bool = False) -> dict:
    from .blackboard_diagnostics import doctor as impl
    return impl(project_root, post=post)

def _post_lifecycle_alerts(project_root: str, unclear: list,
                           stale_session_hours: int | None) -> int:
    from .blackboard_diagnostics import _post_lifecycle_alerts as impl
    return impl(project_root, unclear, stale_session_hours)

# Announcement-state kinds: re-posting the identical sentence is not a new
# fact. These dedup because MAX_ALERTS is a SHARED pool (32) that also holds
# waiting hand-off signals — a lifecycle announcement repeated per turn would
# evict real batons. Hand-off signals deliberately keep their exact previous
# semantics: every post is a distinct bridge between two runs.
_DEDUP_ALERT_KINDS = frozenset({AlertKind.RETIRED.value,
                                AlertKind.CASCADE_INVALIDATION.value,
                                AlertKind.STALE_SESSION.value,
                                AlertKind.WITNESS_STALE.value})

def _alert_channel_allowed(board: dict, channel: str) -> bool:
    """True when *channel* is not retired and can receive an alert (E-355)."""
    return str(channel) not in (board.get("retired") or {})


def _alert_text_cap(channel) -> int:
    """Text budget derived from the normalized alert channel (E-396/E-431)."""
    normalized = _canonical_channel(channel)
    return MAX_HANDOFF_TEXT if normalized.startswith("handoff.") else MAX_ALERT_TEXT


def _noop_event_guard() -> bool:
    """True when a no-op mutation must skip its event append (E-381)."""
    return True


def _unique_alert_id(board: dict, base: str) -> str:
    """An alert id no live alert, marker or witness on the board already uses.

    Two alerts posted within one millisecond (or a frozen clock) must not
    share an id: retire-by-id, alert-edit and witness anchors address alerts
    by id (E-388).
    """
    used = {str(a.get("id", "")) for a in board.get("alerts") or []}
    used.update(str(k) for k in (board.get("retired") or {}))
    used.update(str(k) for k in (board.get("witness") or {}))
    if base not in used:
        return base
    n = 2
    while f"{base}-{n}" in used:
        n += 1
    return f"{base}-{n}"


def post_alert(project_root: str, channel: str, kind: str, text: str,
               *, sender: str | None = None) -> dict:
    """Manual alert injection (skills can notify the session/stop channels).
    
    NEW: Bounds enforcement visible - checks MAX_ALERTS limit (MEDIUM #4 / ISSUE #63)
    NEW: Kind validation against AlertKind enum (PHASE 4 #7)
    Oldest alerts are expired when limit is reached.
    """
    # NEW: Validate kind against AlertKind enum (PHASE 4 #7)
    kind_str = _normalized_arg(kind, 20) or "info"
    valid_kinds = {k.value for k in AlertKind}
    if kind_str not in valid_kinds:
        # Log warning but allow (fail-open) — map unknown kinds to "info"
        sys.stderr.write(f"metodoloji: unknown alert kind '{kind_str}' (expected one of {valid_kinds}), "
                        f"mapping to 'info'\n")
        kind_str = "info"
    
    # A hand-off channel carries a bridge, not a notification: give it the
    # larger budget so the lesson survives to the skill that must act on it.
    _text_cap = _alert_text_cap(channel)
    event = {"event": "alert", "channel": _normalized_channel(channel),
             "kind": kind_str,
             "text": _normalized_arg(text, _text_cap),
             "id": f"m{int(time.time() * 1000):013d}", "ts": time.time()}
    # Explicit sender rides with the event (event-sourced, additive): a signal
    # from a shared run-key namespace is attributed to the stage that posted it
    # instead of the prefix's default owner. Never trusted verbatim — the
    # reader validates the token shape and falls back to the prefix.
    if sender and _SENDER_RE.match(str(sender).strip()):
        event["sender"] = str(sender).strip()
    if not event["text"]:
        return {"ok": False, "error": "empty alert text"}

    def mut(board):
        paths = board_paths(project_root)
        if not _alert_channel_allowed(board, event["channel"]):
            # A retired channel is withdrawn: every reader hides alerts on it,
            # so posting would create a dead write (E-355).
            return board, {"ok": False, "retired": True,
                           "channel": event["channel"],
                           "error": f"channel '{event['channel']}' is retired"}
        if kind_str in _DEDUP_ALERT_KINDS and any(
                _alert_is_duplicate(board, a, event["channel"], kind_str,
                                    event["text"])
                for a in board["alerts"]):
            return board, {"ok": True, "channel": event["channel"],
                           "duplicate": True, "alerts": len(board["alerts"]),
                           "root": paths["root"]}
        event["id"] = _unique_alert_id(board, event["id"])
        _append_event(paths, event)
        # The fold caps the plane as it folds, so the old bound check read the
        # plane AFTER the eviction and asked `alert_count > MAX_ALERTS` — a
        # condition the fold had already made false. This plane therefore
        # announced nothing at all: a 42-post probe lost ten alerts, among them
        # the waiting hand-off signals this pool is shared with, and printed no
        # line (E-243). The same dead guard the key plane carried before E-240,
        # still shipped because E-113's bench called the notice emitter directly
        # instead of driving post_alert.
        before = [(a.get("id"), brief_text(a.get("text"), 60))
                  for a in board["alerts"]]
        _apply_event(board, event)
        still_present = {a.get("id") for a in board["alerts"]}
        dropped = [label for alert_id, label in before
                   if alert_id not in still_present]
        if dropped:
            _bounds_notice("alerts", len(board["alerts"]), MAX_ALERTS,
                           dropped=dropped)
        # A hand-off signal IS a claim about the code state, so it is anchored
        # to that state in this same mutation (the freshness plane's writer).
        if kind_str == "handoff":
            w_ev = _witness_event(
                project_root, event["id"],
                fr.record_scope(project_root, fr.key_of(event["text"])))
            if w_ev:
                _append_event(paths, w_ev)
                _apply_event(board, w_ev)

        alert_count = len(board["alerts"])

        return board, {"ok": True, "channel": event["channel"],
                       "id": event["id"], "alerts": alert_count,
                       "root": paths["root"]}

    return _mutate(project_root, mut)

# --- contributions / watchers (unchanged surface) --------------------------------------
def add_contribution(project_root: str, who: str, what: str) -> dict:
    who_name = _normalized_arg(who, 200)
    note = _normalized_arg(what, MAX_TEXT_LEN)
    if not who_name:
        return {"ok": False, "error": "empty who"}
    if not note:
        # A blank contribution records nothing: refuse it before spending an
        # event-log slot (E-391).
        return {"ok": False, "error": "empty what"}
    event = {"event": "contribute", "who": who_name,
             "what": note, "ts": time.time()}

    def mut(board):
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "who": event["who"]}

    return _mutate(project_root, mut)

def add_tag(project_root: str, tag: str) -> dict:
    tag = _normalized_arg(tag, 100)
    if not tag:
        return {"ok": False, "error": "empty tag"}

    def mut(board):
        if tag in board["tags"]:
            return board, {"ok": True, "tag": tag, "duplicate": True}
        event = {"event": "tag", "tag": tag, "ts": time.time()}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "tag": tag}

    return _mutate(project_root, mut)

def remove_tag(project_root: str, tag: str) -> dict:
    tag = _normalized_arg(tag, 100)
    if not tag:
        # A blank tag names nothing: refuse it like add_tag before spending an
        # event slot (E-417).
        return {"ok": False, "error": "empty tag"}

    def mut(board):
        if tag not in board["tags"]:
            return board, {"ok": True, "tag": tag, "absent": True}
        event = {"event": "untag", "tag": tag, "ts": time.time()}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "tag": tag}

    return _mutate(project_root, mut)

def record_watcher(project_root: str, watcher: str) -> dict:
    name = _normalized_arg(watcher, 100)
    if not name:
        # A blank watcher names nothing: the fold ignores such a watch event,
        # so appending it would only spend event capacity (E-387).
        return {"ok": False, "error": "empty watcher"}
    event = {"event": "watch", "watcher": name, "ts": time.time()}

    def mut(board):
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "watcher": event["watcher"]}

    return _mutate(project_root, mut)

# --- context & stats --------------------------------------------------------------------
def _memory_scope_nodes(board: dict, key: str) -> list[str]:
    """Bounded link closure around a memory key, skipping retired nodes (E-346).

    A retired canvas is a withdrawn node like a retired key, and its graph node
    is spelled ``canvas:<name>`` while the marker is the bare name (E-370).
    """
    if _retired_node(board, key):
        return []
    links = [l for l in (board.get("links") or []) if isinstance(l, dict)]
    nodes: list[str] = []
    seen = {key}
    frontier = [key]
    for _hop in range(3):
        nxt: list[str] = []
        for current in frontier:
            for link in links:
                a, b = link.get("a"), link.get("b")
                other = b if a == current else (a if b == current else None)
                if (not other or other in seen
                        or _retired_node(board, other)):
                    continue
                seen.add(other)
                nodes.append(other)
                nxt.append(other)
                if len(nodes) >= 8:
                    return nodes
        frontier = nxt
        if not frontier:
            break
    return nodes


def _memory_scope(project_root: str, key: str, board: dict) -> str:
    """Code Scope inherited from records linked to a typed memory node.

    A memory key is not a record id, so its own witness has no scope matcher;
    before this, a committed change in the record it cites read UNKNOWN. When
    the key is linked to a record (E-…, S-…), borrow that record's Code Scope
    so a later scoped commit marks the memory STALE. A link through another
    live memory node also carries the record scope (fix -> decision -> E-…),
    within a bounded hop limit; retired nodes are ignored. Unlinked keys stay
    UNKNOWN as before (no anchor is not the same as in scope).
    """
    nodes = _memory_scope_nodes(board, key)
    scopes: list[str] = []
    for node in nodes[:8]:
        try:
            sc = fr.record_scope(project_root, node)
        except Exception:
            sc = ""
        if sc and sc not in scopes:
            scopes.append(sc)
    return ", ".join(scopes)


def compact_context(project_root: str) -> dict:
    """The bounded-context summary hooks inject (never the whole board)."""
    board = read_board(project_root)
    hot_key = board.get("hot")
    hot_value = None
    if hot_key and hot_key in board["keys"]:
        entry = board["keys"][hot_key]
        value = entry.get("value")
        if isinstance(value, list):
            preview = f"list[{len(value)}]"
        else:
            preview = str(value or "")[:120]
        hot_value = {"type": entry.get("type"), "updated": entry.get("updated"),
                     "preview": preview}
    hot_canvas = board.get("hot_canvas")
    canvas_summary = None
    if hot_canvas and hot_canvas in board["canvases"]:
        cv = board["canvases"][hot_canvas]
        cells = cv.get("cells", {})
        autos = sum(1 for c in cells.values() if c.get("kind") == "auto")
        latest = None
        if cells:
            latest = max(cells.items(), key=lambda kv: kv[1].get("updated", 0.0))[0]
        canvas_summary = {"name": hot_canvas, "cells": len(cells),
                          "auto": autos, "grid": cv.get("grid"),
                          "watch": cv.get("watch", []), "latest": latest}
    nb = [n["node"] for n in neighbors(project_root, hot_key)] if hot_key else []
    # Focus summary: the same keys bootstrap exports as env. Included so
    # a session-start inject (or read --context consumer) sees the live
    # scope/status even when bootstrap's env snapshot predates a mid-session
    # skill write (see utils board-first ordering).
    focus = {}
    retired_plane = board.get("retired") or {}
    for k in ("scope", "status", "priority", "focus_story"):  # NEW: Expanded context (PHASE 3 #6)
        entry = board["keys"].get(k)
        if (k in retired_plane or not (entry and isinstance(entry, dict)
                and str(entry.get("value", "")).strip())):
            continue
        focus[k] = str(entry.get("value"))[:120]

    # Methodology chain progress: writing a stage's run key (the close-out
    # contract: `write --key E-001 --value "APPROVED …"`) mirrors
    # methodology.last_* — see write_key. Surface them in chain order so
    # the injected context shows how far the E→IR→SP→S→QR→PR relay has
    # actually progressed (empty = not started).
    methodology = {}
    methodology_freshness = {}
    with fr.batch():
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
            # A retired run key is a withdrawn claim: the mirror may still
            # name it, but it is not live relay progress (E-329).
            cited = fr.key_of(str(entry.get("value", "")))
            if cited and cited in retired_plane:
                continue
            # E-187: a run value ends in its gate token; elide at a boundary
            # instead of slicing a verifiable token into an unverifiable stub.
            methodology[stage] = brief_text(entry.get("value"), 80)
            # The relay line is a CLAIM about a record, so it is dated too: the
            # cited run key's own witness (write_key stamped it) or its record's
            # commit. Without this the chain-progress sentence repeated history
            # as if it were present tense (F-02/F-03).
            try:
                ann = fr.annotate(
                    project_root, cited,
                    stored=(board.get("witness") or {}).get(cited) if cited else None)
            except Exception:
                continue
            methodology_freshness[stage] = {
                "verdict": ann["verdict"], "age_s": ann["age_s"],
                "reason": ann["reason"], "run_key": ann["run_key"],
                "label": fr.label(ann["verdict"], ann["age_s"])}

    # Typed memory (project-memory): active (non-retired) decision /
    # procedure / fix / idea / direction keys, bounded per type. A retired
    # key keeps its value in board["keys"], so filtering by type alone would
    # resurrect it; the retired plane is the exclusion. Freshness is derived
    # from each key's stored witness (never stored as a verdict), and an
    # unanchored or out-of-scope claim stays UNKNOWN rather than being read
    # as current.
    memory: dict[str, list] = {t: [] for t in MEMORY_TYPES}
    witness_plane = board.get("witness") or {}
    buckets: dict[str, list] = {t: [] for t in MEMORY_TYPES}
    for _k, _entry in board["keys"].items():
        if _k in retired_plane or not isinstance(_entry, dict):
            continue
        _type = str(_entry.get("type") or "")
        if _type not in buckets:
            continue
        _val = _entry.get("value")
        if isinstance(_val, list):
            _text = f"list[{len(_val)}]"
        else:
            _text = str(_val or "").strip()
        if not _text:
            continue
        buckets[_type].append((_entry.get("updated", 0.0), _k, _text))
    selected: list[tuple[str, str, str, float]] = []
    for _type in MEMORY_TYPES:
        rows = sorted(buckets[_type], key=lambda r: r[0], reverse=True)
        for _upd, _k, _text in rows[:MAX_MEMORY_PER_TYPE]:
            selected.append((_type, _k, _text, _upd))
    if selected:
        with fr.batch():
            for _type, _k, _text, _upd in selected:
                item = {"key": _k, "updated": _upd,
                        "preview": brief_text(_text, MEMORY_PREVIEW_LEN)}
                try:
                    ann = fr.annotate(
                        project_root, _k,
                        stored=witness_plane.get(_k),
                        scope=_memory_scope(project_root, _k, board) or None)
                    item["verdict"] = ann["verdict"]
                    item["label"] = fr.label(ann["verdict"], ann.get("age_s"))
                except Exception:
                    pass
                memory[_type].append(item)

    # NEW: Operator preferences and urgency (PHASE 3 #6)
    tags_list = list(board["tags"])
    priority = "normal"
    if "critical" in tags_list:
        priority = "critical"
    elif "urgent" in tags_list:
        priority = "urgent"
    elif "low-priority" in tags_list:
        priority = "low"
    
    return {
        "hot": hot_key,
        "hot_meta": hot_value,
        "hot_canvas": canvas_summary,
        "focus": focus,
        "memory": memory,
        "methodology": methodology,
        "methodology_freshness": methodology_freshness,
        "priority": priority,  # NEW (PHASE 3 #6)
        "tags": tags_list,
        "watchers": sorted(board["watchers"].keys()),
        "contributions": board["contributions"][-5:],
        "key_count": len(board["keys"]),
        "canvas_count": len(board["canvases"]),
        "links": len(board["links"]),
        "neighbors": nb[:5],
        "subscriptions": len(board["subscriptions"]),
        "alerts": len(board["alerts"]),
    }

def stats(project_root: str) -> dict:
    board = read_board(project_root)
    paths = board_paths(project_root)
    event_count = len(event_entries(paths))
    lists = sum(1 for e in board["keys"].values() if isinstance(e.get("value"), list))
    cells = sum(len(cv.get("cells", {})) for cv in board["canvases"].values())
    return {
        "keys": len(board["keys"]),
        "lists": lists,
        "canvases": len(board["canvases"]),
        "cells": cells,
        "links": len(board["links"]),
        "subscriptions": len(board["subscriptions"]),
        "alerts": len(board["alerts"]),
        "tags": len(board["tags"]),
        "contributions": len(board["contributions"]),
        "watchers": len(board["watchers"]),
        "events": event_count,
        "hot": board.get("hot"),
        "hot_canvas": board.get("hot_canvas"),
        "snapshot": paths["snapshot"],
    }


# Import after the canonical module state is defined so the fold helpers can
# read its constants and public test seams without a partial-import cycle.
from .blackboard_fold import (  # noqa: E402,F401 — canonical fold helpers and compatibility exports
    _apply_event, _cap_auto_cells, _cap_canvases, _cap_consumed, _cap_keys,
    _cap_open_handoffs, _cap_retired, _cap_witness, _cleanup_stale_handoffs,
    _clear_hot_if_dangling, _drop_evicted_alert, alert_eviction_candidate,
    key_eviction_candidate,
    key_eviction_order, key_eviction_victims,
)
