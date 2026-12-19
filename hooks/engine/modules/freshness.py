"""Freshness plane — derive, never store, whether a claim still holds.

A recorded decision (a board hand-off signal, an APPROVED experiment scope, a
run key) is a claim about the CODE STATE at the moment it was written. The
engine's validity vocabulary used to hold two states — delivered or absent —
so a signal that named a decision the code has since moved past was delivered
as live work, and validity was proxied by AGE alone (the write-path TTL). The
failure this module closes (E-052 measured the baseline at 1.0):

    yesterday's decision is still in the handoff file, and the agent obeys it
    after the code has already moved on

Design rules (E-053):

1. **Every claim carries a witness.** The witness is the code state the claim
   was written against: ``{commit, tree, scope, ts}``. ``commit`` is HEAD at
   write time, ``tree`` a digest of the dirty work-tree (status/porcelain)
   at write time, ``scope`` a digest of the claim's own Code Scope globs.
2. **Freshness is derived, never stored.** Nothing on the board says "this is
   fresh"; :func:`classify` recomputes the answer from the witness, the
   current HEAD, and the changed-file set. (The same single-source doctrine
   ``chain_health`` follows — TD-014.)
3. **Three-valued verdict** — ``CURRENT | STALE | UNKNOWN``. ``UNKNOWN`` is a
   real answer ("cannot be established here": no witness, no git, no readable
   scope) and never silently degrades to ``CURRENT``. That third state is the
   whole point: without it, "unverifiable" reads as "valid".
4. **Scope-sensitive, not commit-sensitive.** A commit outside the claim's
   code scope must never stale it. Commit-sensitivity would stale every
   approval on every unrelated commit — noise, not signal.
5. **Two anchors.** A STORED witness (written by the posting/approval path) is
   exact: its ``tree`` digest also catches uncommitted scope edits. A DERIVED
   witness (a legacy claim with no witness event) is best effort: the commit
   that last touched the record that carries the claim, which is the
   "date every recorded decision to a commit" remedy applied retrospectively.
6. **Fail-explicit and bounded.** Every git call is timeout-bounded and any
   failure yields ``UNKNOWN`` with a reason — never an exception on a read
   path, never a silent allow.
"""

from __future__ import annotations

import functools
import hashlib
import pathlib
import re
import subprocess
import threading
import time
from contextlib import contextmanager

from . import scopeglob
from .state import (RECORD_SCAN_ROOTS, canonical_record_id, record_files,
                    record_id_of_stem, record_scan_files)

# Verdicts. RETIRED is a verdict too (a first-class "this no longer applies"),
# but it is owned by the board's retire plane and only surfaced here.
CURRENT = "CURRENT"
STALE = "STALE"
UNKNOWN = "UNKNOWN"
RETIRED = "RETIRED"

# One git call inside this budget; the whole classification stays inside the
# PreToolUse envelope the guard already respects (config.SCOPE_GIT_TIMEOUT_SECONDS).
GIT_TIMEOUT_SECONDS = 5

# Caching is BATCH-SCOPED, never time-based. A wall-clock TTL was measured
# producing a false CURRENT: the bench posts a claim, commits, and re-reads
# within milliseconds, and a cached HEAD hid the commit (E-053, first run of
# bench_freshness). Freshness must answer with the code state as it is NOW, so
# outside a batch every call re-reads git, and a batch (one board scan) folds
# its repeated reads into one. The cache is dropped when the batch closes.
#
# The cap is a DEFAULT, not a law: an operation tells the cache how many answers
# it will need with `batch(expect=N)`. The commit row visits up to 500 records
# and asks each one its own question, so a fixed 64-entry cap evicted answers it
# was about to read and paid for the same diff twice (E-281).
_CACHE_MAX = 64
_BATCH = {"depth": 0, "cap": _CACHE_MAX}
_CACHE_LOCK = threading.Lock()
#: Concurrent git asks. Each readiness question is its own read-only git
#: process, and 12ms of one is start-up, so the row's answers are fetched in
#: parallel rather than one at a time (E-281: 214 asks, 3.55s -> 0.69s).
_GIT_WORKERS = 8
_HEAD_CACHE: dict[str, str | None] = {}
_CHANGED_CACHE: dict[tuple[str, str], list[str] | None] = {}
_DIRTY_CACHE: dict[str, list[str] | None] = {}
_SUPERSEDE_CACHE: dict[tuple[str, str], list[str]] = {}
#: One id→file resolution per batch: a single annotate asks up to four times
#: (witness, scope, classify's no-scope branch), and each ask now walks the id
#: space rather than one directory. Same lifetime as the other batch caches.
_RECORD_PATH_CACHE: dict[tuple[str, str], pathlib.Path | None] = {}
#: Last-touching commit of every file in ONE record directory, from one
#: `git log` — see `_last_touch_map`. Same batch lifetime as the git reads it
#: replaces.
_LAST_TOUCH_CACHE: dict[tuple[str, str], dict[str, str]] = {}
#: One annotation per (record, read operation). `annotate_many` computes an
#: answer for every record it warms and the commit row then asks `annotate` the
#: SAME question again through `_record_freshness`, so the warming pass paid for
#: 260 verdicts twice (E-289). The batch contract is what licenses the reuse:
#: inside one read operation the tree is frozen, and outside one every call is a
#: fresh derivation.
_ANNOTATION_CACHE: dict[tuple, dict] = {}
#: A record's parsed `- **Field:**` set, once per batch. One `annotate` asks for
#: the same file's fields up to five times (the witness' scope, its digest, the
#: ask's scope, the annotate's scope, and the supersede marker), and the commit
#: row adds a sixth for the decision — 2,137 parses of 275 records in one scan
#: (E-282). Same contract as the record walk and the id index: inside one batch
#: the record tree is FROZEN, and outside a batch every read is a parse. The key
#: also carries size/mtime/ctime so a rewrite the filesystem reports is re-read;
#: a same-size rewrite inside one timestamp tick is not, which is exactly why
#: writers never batch (see `record_walk_cache`).
_FIELDS_CACHE: dict[tuple[str, int, int, int, int], dict] = {}

#: The `.md` walk shared by every record lookup in one batch. A project with 29
#: records walked its documentation tree 29 times per call (166k scandir calls,
#: ~14s of a 15s hook budget) because each lookup re-walked the tree; the walk
#: is now one per batch, and the batch clears it so a record written afterwards
#: is never answered from an older snapshot. Same lifetime as the caches above.
#:
#: It also holds the id→files index built from that walk (`state.record_index`):
#: the walk was shared but each lookup still scanned all 357 `.md` files, so 243
#: lookups inside one operation cost 1.36s of `is_file` + stem matching. One
#: index, built from the same walk, answers every lookup in the batch.
_WALK_CACHE: dict[tuple, object] = {}

#: Derived indexes a read path registers by name (`batch_cache`). Same lifetime
#: and same clearing as the caches above: built once per read operation, gone
#: when it closes. The story-unit map (`story_quality._story_units`) joins this
#: contract because it is a whole-corpus index rebuilt once per story — 19 times
#: in one quality hook, ~14.5ms each (E-285).
_EXTRA_CACHES: dict[str, dict] = {}


def batch_cache(name: str) -> dict:
    """A dict for a derived index, valid for THIS read operation only.

    Inside a batch every call returns the SAME dict, cleared when the outermost
    batch closes — so a writer that never batches can never read a stale index,
    the rule this module's every other cache follows. Outside a batch every call
    returns a FRESH empty dict: a caller that stores into it pays for a rebuild
    on its next call, which is exactly right when the tree may have changed.
    """
    if _BATCH["depth"] == 0:
        return {}
    with _CACHE_LOCK:
        return _EXTRA_CACHES.setdefault(name, {})


def record_walk_cache() -> dict | None:
    """The record-walk cache of the CURRENT read operation, or None.

    None outside a batch, deliberately: a writer or a test that creates a
    record mid-run must never be answered from a snapshot taken before the
    write (the rule `state._md_files` states). Inside a batch the tree cannot
    change, so one walk and one id index serve every question the operation
    asks.
    """
    return _WALK_CACHE if _BATCH["depth"] > 0 else None

# A run key is the identity a claim is dated against: `E-048`, `story.1-1-x`,
# `IR-2026-10-01`. Loose on purpose (the protocol is extensible) but anchored
# so ordinary prose before a colon is not mistaken for a run key.
RUN_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{1,79}$")
_RECORD_ID_RE = re.compile(r"^([A-Z]+-\d+)\b")
_FIELD_RE = re.compile(r"^\s*-\s*\*\*([^*]+):\*\*\s*(.*)$")


# --- git access (bounded, fail-open) ------------------------------------------
#: Path spelling is not this module's question: `scopeglob.normalize` is the one
#: owner of "which spellings name the same file", and it normalizes the ENTRY as
#: well as the target (E-291). This name stays because the read path and its
#: tests call it.
_strip_dot_prefix = scopeglob.normalize


def _git(root: str, *args: str) -> str | None:
    """stdout of a bounded git call, or None when git cannot answer at all."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=GIT_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout


def batch(expect: int | None = None):
    """Fold the repeated git reads of ONE read operation into one each.

    Usage: `with fr.batch(): …` around a board scan. Nested batches are safe;
    the caches are cleared when the outermost closes, so nothing outlives the
    operation that produced it.

    `expect` is how many answers the operation will need. The cache cap grows to
    that size for the batch, because a cap smaller than the operation evicts
    answers it is about to read and pays for the same git read twice (E-281).
    """
    return _batch_cm(expect)


@contextmanager
def _batch_cm(expect: int | None = None):
    _BATCH["depth"] += 1
    if expect and int(expect) > _BATCH["cap"]:
        _BATCH["cap"] = int(expect)
    try:
        yield
    finally:
        _BATCH["depth"] = max(0, _BATCH["depth"] - 1)
        if _BATCH["depth"] == 0:
            _BATCH["cap"] = _CACHE_MAX
            _HEAD_CACHE.clear()
            _CHANGED_CACHE.clear()
            _DIRTY_CACHE.clear()
            _SUPERSEDE_CACHE.clear()
            _RECORD_PATH_CACHE.clear()
            _LAST_TOUCH_CACHE.clear()
            # The record walk is batch-scoped for the same reason as the git
            # reads above: a record written after this batch must be visible to
            # the next one, so the snapshot never outlives the operation.
            _WALK_CACHE.clear()
            _FIELDS_CACHE.clear()
            _ANNOTATION_CACHE.clear()
            _EXTRA_CACHES.clear()


def _cached(cache: dict, key, producer):
    """Memoized producer WITHIN a batch; uncached outside one (see _BATCH).

    The producer runs OUTSIDE the lock: it is usually a git process, and holding
    the lock across it would serialize exactly the reads `annotate_many` runs in
    parallel. Two threads asking the same key may both pay once; the ask list is
    deduplicated before the pool, so that costs nothing in the row.
    """
    if _BATCH["depth"] == 0:
        return producer()
    with _CACHE_LOCK:
        if key in cache:
            return cache[key]
    value = producer()
    with _CACHE_LOCK:
        if len(cache) >= _BATCH["cap"]:
            cache.pop(next(iter(cache)))
        cache[key] = value
    return value


def head(root: str) -> str | None:
    """Current commit ('' for a repo without commits), or None when unknown."""
    def produce() -> str | None:
        out = _git(root, "rev-parse", "HEAD")
        if out is None:
            return None
        return out.strip()
    return _cached(_HEAD_CACHE, str(root), produce)


def dirty_files(root: str) -> list[str] | None:
    """Work-tree files differing from HEAD (modified + untracked), or None.

    One `git status --porcelain` call; the file list is all this plane needs —
    no file contents are read, so the cost is independent of the workspace size.

    BOTH sides of an uncommitted move are reported, and `-z` is what makes that
    readable (E-296). The old parser split a plain line on `" -> "` and kept the
    destination — the same blind spot `--no-renames` closed for committed diffs
    (E-294), except here there is no diff to fall back on: a claim scoping
    `src/old.py` read CURRENT through an uncommitted `git mv`, and the reason
    said "the work tree moved, but outside the claim's scope". From each PATH's
    own viewpoint a move is still a deletion plus an addition, so both paths
    belong in the answer. `-z` also removes two parsing guesses at once: git's
    quoting (a path with a non-ASCII character arrived wrapped in quotes) and
    the arrow itself (a file literally named `a -> b.py` used to be reported as
    `b.py`).
    """
    def produce() -> list[str] | None:
        out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
        if out is None:
            return None
        entries = out.split("\0")
        files: list[str] = []

        def add(path: str) -> None:
            path = path.replace("\\", "/")
            if path and path not in files:
                files.append(path)

        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                continue
            status = entry[:2]
            add(entry[3:])
            # `-z` puts a rename/copy's SOURCE in the next field: `XY new\0old\0`.
            if "R" in status or "C" in status:
                if index < len(entries):
                    add(entries[index])
                    index += 1
        return files
    return _cached(_DIRTY_CACHE, str(root), produce)


def _pathspec_covers(path: str, pathspec) -> bool:
    """True when a literal git pathspec (from `_scope_pathspec`) selects `path`.

    Git matches a literal pathspec on a path-component boundary: `docs/x`
    selects `docs/x/a.md` but not `docs/xy.md`, and an exact file selects
    itself. `bench_freshness_commit_grouping` pins this matcher against git
    itself, because the grouped prefetch splits one commit-wide diff into
    per-record answers with it.
    """
    if not pathspec:
        return True
    return any(path == p or path.startswith(p + "/") for p in pathspec)


def _scope_pathspec(scope: str) -> list[str]:
    """Literal directory prefixes of a Code Scope — a pathspec for the version-control ask.

    `git diff -- <pathspec>` accepts a superset of what the scope matches, so narrowing to
    the prefix before the first wildcard can never hide an in-scope file; the exact scope
    filter still runs afterwards. A glob with no literal prefix (a bare `**/*.py`) yields
    nothing, and the caller then asks for the whole tree as before.

    The prefix must END ON A PATH-COMPONENT BOUNDARY. Git matches a literal pathspec by
    components: `src/mod` selects a file `src/mod` or a directory `src/mod/`, never
    `src/modA.py`. Cutting straight at the wildcard therefore asked git a question that
    could not see the files the scope matches — `src/mod*.py` became `src/mod`, the diff
    came back empty, and the claim read CURRENT with a real in-scope change on disk
    (E-284, the false CURRENT E-052 exists to prevent). So a wildcard cuts back to the
    last `/` before it, and a pattern with no directory part (`*.py`, `*/x`) has no
    component-bounded prefix at all: the tree-wide ask is the only safe one.

    Why this exists at all (E-134): the diff price was set by repository size rather than
    by the claim under test. One record scoping `hooks/engine` paid 0.90s for 1,794 paths
    to learn about 44, against 0.019s for the same question restricted to that directory.

    The spelling is `scopeglob.normalize`'s, not a fourth copy (E-293). This function
    used to forward-slash the entry and stop there, so `./src/x.py` became the pathspec
    `./src/x.py`; git answers such a pathspec with the normalized name `src/x.py`, and
    `_pathspec_covers` then compared that name against the raw entry and refused it. The
    grouped prefetch threw the changed file away and the claim read CURRENT, while the
    SAME question asked directly read STALE — the answer depended on whether a prefetch
    happened (measured on a two-commit fixture, 2026-12-14).

    An entry that is not repo-relative (`/src/x.py`, `../src/x.py`) is skipped rather
    than handed to git: git refuses such a pathspec with a fatal error, which emptied the
    WHOLE group's diff and made every claim sharing that witness commit read UNKNOWN.
    Skipping only WIDENS the question (the exact scope filter still runs afterwards), and
    the matcher already says such an entry covers nothing, so the answer is the one the
    scope means. One record's spelling cannot silence its neighbours.
    """
    prefixes = []
    for pattern in parse_scope(scope or ""):
        cleaned = scopeglob.normalize(pattern)
        if cleaned.startswith("/") or ".." in cleaned.split("/"):
            continue
        stop = len(cleaned)
        for wildcard in "*?[":
            index = cleaned.find(wildcard)
            if index != -1:
                stop = min(stop, index)
        prefix = cleaned[:stop]
        if stop < len(cleaned):
            # A wildcard follows: only the complete directory components before it
            # are a valid literal pathspec (component-boundary rule above).
            cut = prefix.rfind("/")
            prefix = prefix[:cut] if cut != -1 else ""
        prefix = prefix.rstrip("/")
        if prefix and prefix not in (".", "./"):
            prefixes.append(prefix)
    return sorted(set(prefixes))


def changed_since(root: str, commit: str, scope: str = "") -> list[str] | None:
    """Files moved since `commit`: committed diff plus the dirty work tree.

    None when the question cannot be answered (unknown commit, git failure) —
    the caller then reports UNKNOWN rather than assuming nothing moved.

    `scope` narrows the diff to the claim's own directories (E-134). It never widens the
    answer: the returned list is the scoped diff plus the dirty set, and the caller still
    applies the exact glob filter. An empty scope (or a glob-only one) asks for the whole
    tree exactly as before, and the cache key carries the scope so a narrowed answer is
    never served to a wider question.
    """
    if not commit or commit == "none":
        return None
    pathspec = _scope_pathspec(scope)
    key = (str(root), commit, tuple(pathspec))

    def produce() -> list[str] | None:
        # `--no-renames`: git's rename detection reports a moved file only under
        # its DESTINATION, so a claim whose scope names the old path read CURRENT
        # after the file it covers was moved away — the check E-052 exists to
        # prevent, and it depended on the rename heuristic's similarity score
        # (E-294). Without it a move is a deletion plus an addition, which is what
        # it is from each path's own viewpoint, and both sides of the question
        # (the pathspec ask and the whole-tree ask) then name the old path too.
        # It is also cheaper: with no rename detection to run, the grouped
        # prefetch of this repository's 84-commit row measured 592ms -> 532ms
        # (three runs each, median). The row's own clock did not move measurably
        # (1052ms -> 1082ms median), and that is stated rather than claimed
        # (E-280).
        if pathspec:
            out = _git(root, "diff", "--no-renames", "--name-only",
                       f"{commit}..HEAD", "--", *pathspec)
        else:
            out = _git(root, "diff", "--no-renames", "--name-only",
                       f"{commit}..HEAD")
        if out is None:
            # A commit that is not in this repo (a rewritten history, or a
            # different checkout) is not "no change": it is unanswerable.
            return None
        paths = [l.strip().replace("\\", "/") for l in out.splitlines() if l.strip()]
        dirty = dirty_files(root)
        if dirty:
            for p in dirty:
                if p not in paths:
                    paths.append(p)
        return paths
    return _cached(_CHANGED_CACHE, key, produce)


def _remember(cache: dict, key, value) -> None:
    """Store a prefetched answer in a batch cache, honouring the batch's cap."""
    if _BATCH["depth"] == 0:
        return
    with _CACHE_LOCK:
        if key not in cache and len(cache) >= _BATCH["cap"]:
            cache.pop(next(iter(cache)))
        cache[key] = value


def prefetch_changes(root: str, asks) -> None:
    """Answer one operation's freshness asks with ONE `git diff` per COMMIT.

    Every ask is `(witness commit, Code Scope)` — the net tree difference
    between that commit and HEAD. The diffs are independent, so E-281 ran them
    in parallel; but they are also largely REDUNDANT. A single commit dates many
    records (the 2026-12-12 board: 276 asks over 79 distinct witness commits,
    one commit dating 105 of them), and `git diff C..HEAD -- p1 p2 …` answers
    the union of the per-record asks exactly: a path appears when it differs
    between C and HEAD AND matches any of the pathspecs. So one process per
    commit, split back to records by `_pathspec_covers`, is the same answer for
    a third of the processes (measured 2026-12-13: 255 asks 1.07s at 8 workers;
    the same asks grouped into 79 commit-wide diffs cost 0.38s).

    This is a PREFETCH, not a second reader: it only warms `_CHANGED_CACHE`,
    keyed exactly as `changed_since` looks, and every verdict is still produced
    by `annotate`. A group whose diff fails stores None for its records, which
    is the same UNKNOWN `changed_since` would have answered — and the derivation
    now refuses to put an entry git cannot accept into the question at all
    (E-293), so one record's spelling cannot silence the claims it shares a
    witness commit with.
    """
    if _BATCH["depth"] == 0:
        return
    grouped: dict[str, list[tuple[str, ...]]] = {}
    for commit, scope in dict.fromkeys(asks):
        grouped.setdefault(commit, []).append(tuple(_scope_pathspec(scope)))
    if not grouped:
        return
    # One dirty read for the whole prefetch: inside a batch the tree is frozen,
    # and every ask appends the same dirty set (E-282's contract).
    dirty = dirty_files(root)

    def ask(item: tuple[str, list[tuple[str, ...]]]) -> None:
        commit, specs = item
        # An ask with no literal prefix (`**/*.py`) means "the whole tree", so
        # the union is the whole tree too, and only that ask gets everything.
        union = ([] if any(not spec for spec in specs)
                 else sorted({p for spec in specs for p in spec}))
        args = ["diff", "--no-renames", "--name-only", f"{commit}..HEAD"]
        if union:
            args += ["--", *union]
        out = _git(root, *args)
        paths = None if out is None else [
            line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]
        for spec in dict.fromkeys(specs):
            if paths is None:
                value = None
            else:
                value = [p for p in paths if _pathspec_covers(p, spec)]
                for p in (dirty or []):
                    if p not in value:
                        value.append(p)
            _remember(_CHANGED_CACHE, (str(root), commit, spec), value)

    if len(grouped) < 2:
        for item in grouped.items():
            ask(item)
        return
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(_GIT_WORKERS, len(grouped))) as pool:
        list(pool.map(ask, grouped.items()))



#: Scheme marker on `tree_digest`. A digest is only comparable with one computed
#: the same way, and the old scheme hashed the dirty PATH SET alone — so a value
#: written before E-298 must be treated as unreadable rather than compared.
TREE_DIGEST_SCHEME = "t2"
#: Above this many dirty paths the digest stops reading contents and records the
#: path set alone under its own marker. The bound is the cost of the answer, not
#: its meaning: an unbounded read of a pathological dirty tree would stall a read
#: path, and a value we could not compute exactly is never presented as exact.
MAX_DIGEST_CONTENT_FILES = 2048
PATH_ONLY_SCHEME = "t2p"


def _content_ids(root: str, paths: list[str]) -> dict[str, str]:
    """A content digest per dirty path ('' when the path no longer exists).

    The BYTES are what moves when an agent edits a file it had already edited,
    so the state a claim was measured on cannot be named by its file list. Only
    the dirty paths are read — never the repository — so the cost follows the
    change, not the tree size.
    """
    ids: dict[str, str] = {}
    base = pathlib.Path(root)
    for p in paths:
        target = base / p
        try:
            if not target.is_file():
                ids[p] = ""      # deleted: its absence is the state
                continue
            digest = hashlib.sha256()
            with target.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            ids[p] = digest.hexdigest()[:32]
        except OSError:
            # Unreadable is a state of its own; it must not read like unmodified.
            ids[p] = "?"
    return ids


def tree_digest(root: str, scope: str = "") -> str:
    """Content digest of the work-tree state a claim's evidence was measured on.

    Two questions, one answer: WHICH paths are dirty, and WHAT they contain. The
    old digest hashed only the sorted porcelain path set, which made two false
    CURRENTs inevitable (E-298, both measured on a fixture):

      * measuring on a dirty `src/a.py`, then editing that file again, left the
        digest identical — the same name, different code — so the claim read
        "code state unchanged since the witness";
      * discarding those edits (a `git checkout .` after a failed lane) restored
        the clean tree at the same commit, and that also read CURRENT, although
        the state the evidence was measured on no longer existed anywhere.

    `scope` narrows the digest to the paths the claim authorizes, which is what
    makes a mismatch MEAN something: an edit outside the scope leaves the value
    untouched (the claim is about its own code, and a digest over the whole tree
    reported "your state is gone" for a change the claim never covered — caught
    by `bench_freshness` scenario B on E-911, lib/** while only src/** was
    dirty). Free zones are left out for the same reason one step further (E-174:
    scratch is not code a claim authorizes). The version marker is part of the
    value, so an older record's path-set digest is never compared against a
    content digest it cannot mean (see `classify`).
    """
    def produce() -> str:
        dirty = dirty_files(root)
        if dirty is None:
            return ""
        from .utils import is_free  # local: freshness stays import-light
        paths = sorted(p for p in dirty if not is_free(p))
        if scope and scope.strip().lower() != "none":
            paths = [p for p in paths if scope_matches(scope, p)]
        if len(paths) > MAX_DIGEST_CONTENT_FILES:
            payload = "".join(f"{p}\n" for p in paths)
            return (f"{PATH_ONLY_SCHEME}:"
                    f"{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}")
        ids = _content_ids(root, paths)
        payload = "".join(f"{p}\0{ids.get(p, '?')}\n" for p in paths)
        return (f"{TREE_DIGEST_SCHEME}:"
                f"{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}")
    return _cached(batch_cache("tree_digest"), (str(root), str(scope or "")), produce)


# --- scope matching (parity-tested against the gate) --------------------------
def parse_scope(scope: str) -> list[str]:
    """Split a 'Code Scope' value into patterns (comma/whitespace separated)."""
    if not scope:
        return []
    return [p for p in re.split(r"[,\s]+", scope) if p]


#: Bounded memo for the glob parser. A scope glob is a constant string, but
#: `scope_matches` runs once per (record, changed file) pair, so the same handful of
#: patterns is parsed tens of thousands of times per scan: measured 114,109 calls over
#: 248 distinct patterns on a 102-record corpus, 13.1s of a 21.7s scan (E-132). The bound
#: is generous for any real corpus and stops a pathological caller from growing it.
GLOB_CACHE_SIZE = 4096


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def glob_to_regex(pattern: str) -> str:
    """The compiled-source of one scope entry — `scopeglob`'s dialect, memoised.

    The dialect itself lives in `modules.scopeglob` (E-291), shared with the gate
    and the plan layer. This wrapper exists so the read path keeps its own memo
    and its own cost counter: the benches that measure "one parse per distinct
    pattern" read THIS cache's misses, not the shared module's.
    """
    return scopeglob.glob_to_regex(pattern)


@functools.lru_cache(maxsize=GLOB_CACHE_SIZE)
def compiled_glob(pattern: str) -> "re.Pattern[str]":
    """The COMPILED form of one scope glob, memoised (E-287).

    `glob_to_regex` memoised the parse; every comparison then called
    `re.fullmatch(<string>, …)`, i.e. asked the interpreter's own 512-entry
    pattern cache to compile. A corpus with more distinct globs than that cache
    holds recompiles on every match, which is what the coverage mirror measured
    (868 compiles in one check). Same purity, same bound, one compile.
    """
    return re.compile(glob_to_regex(pattern), re.IGNORECASE)


#: Literal-vs-glob and the ASCII guard belong to the shared owner (E-290/E-291);
#: this name stays because the freshness benches count THIS memo's misses.
is_literal_pattern = scopeglob.is_literal
_literal_matches = scopeglob.literal_matches


def scope_matches(scope: str, target: str) -> bool:
    """True when the scope value covers a project-relative path.

    A literal entry is answered by comparison, a glob by its compiled form, and
    both sides are normalized (E-291: the entry carries `./` as often as the
    target does). `scopeglob.matches` is the one answer; this function is the
    freshness plane's call into it, with its own memo supplied so the compile
    counters keep measuring this surface.
    """
    if not scope or not target:
        return False
    return scopeglob.scope_matches(
        scopeglob.normalize_entries(scope, parse_scope), target,
        compiled_fn=compiled_glob, case_sensitive=False)


def scope_digest(scope: str) -> str:
    """Stable digest of a normalized Code Scope — the claim's own identity.

    Empty when the scope declares no code, or when `[freshness] scope_digest`
    is switched off: the operator then chose commit-only classification, and an
    empty digest is how that choice reaches `classify` (E-053 plan §5.5).
    """
    if not scope or scope.strip().lower() == "none":
        return ""
    if not scope_digest_enabled():
        return ""
    normalized = " ".join(sorted(parse_scope(scope)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def scope_digest_enabled() -> bool:
    """`[freshness] scope_digest` (default true): classify on the claim's scope.

    Off → every commit after the witness stales the claim (the noisy,
    commit-sensitive mode the doctrine warns about, offered only because an
    operator may have code it cannot scope-glob).
    """
    try:
        from .config import freshness_setting
        return freshness_setting("scope_digest").strip().lower() not in (
            "false", "off", "no", "0")
    except Exception:
        return True


def max_digest_files() -> int:
    """`[freshness] max_digest_files` (default 2000): bound the changed set.

    Above it the answer is UNKNOWN rather than a guess: a workspace that moved
    more files than the bound cannot be classified honestly inside the budget.
    """
    try:
        from .config import freshness_setting
        return max(1, int(freshness_setting("max_digest_files")))
    except Exception:
        return 2000


def unknown_policy() -> str:
    """`[freshness] unknown_policy` — how UNKNOWN is reported (default warn).

    "warn"   → reported everywhere (an absence of evidence is visible)
    "silent" → counted, but not announced (a legacy corpus with no witnesses
               does not repeat "unverifiable" on every surface)
    "deny"   → treated like STALE by the write-time gate
    """
    try:
        from .config import freshness_setting
        value = freshness_setting("unknown_policy").strip().lower()
    except Exception:
        return "warn"
    return value if value in ("warn", "silent", "deny") else "warn"


def blocks(verdict: str) -> bool:
    """Does this verdict keep an approval from opening code (mode-aware)?

    One place answers the question so guard/quality/deploy cannot disagree:
    STALE blocks under `[hooks] freshness = deny`, UNKNOWN blocks under
    `[freshness] unknown_policy = deny`.
    """
    verdict = str(verdict or "").upper()
    if mode() != "deny":
        return False
    if verdict == STALE:
        return True
    return verdict == UNKNOWN and unknown_policy() == "deny"


# --- claims: records and run keys ---------------------------------------------
def record_path(root: str, run_key: str) -> pathlib.Path | None:
    """The record file a claim's run key resolves to, when it resolves.

    `E-048` → the one file in the project that claims that id, wherever the
    layout keeps it (canonical, an archive subdir, a pre-migration
    `metodoloji-output/` tree) and however it is named (`E-048.md` or a title-slug
    sibling). None when the key names no record (then the claim has no
    code-state anchor and reads UNKNOWN) or when two files claim one id — an
    ambiguous anchor is not an anchor.

    The lookup used a kind→dir table, so a record the write gate already treats
    as claimed read as no anchor outside the four canonical directories: a
    legacy QR home (`docs/development/QR-003.md`) made every claim citing it
    UNKNOWN, and UNKNOWN blocks writes under `unknown_policy = deny`. The id
    already carries the kind, so the space is the whole id space, not a guessed
    directory per kind.
    """
    key = str(run_key or "").strip()
    m = _RECORD_ID_RE.match(key)
    if not m:
        return None
    record_id = canonical_record_id(m.group(1))

    def resolve():
        # The batch's snapshot, or none: outside a batch a long-lived process
        # must read the tree as it is now, not answer from a walk it took
        # before a record was written (the rule `state._md_files` states). Handing
        # the raw cache over unconditionally made that rule false for every
        # caller that resolves a record id outside a batch.
        matches = record_files(root, record_id, RECORD_SCAN_ROOTS,
                               record_walk_cache())
        return matches[0] if len(matches) == 1 else None

    return _cached(_RECORD_PATH_CACHE, (str(root), record_id), resolve)


def read_fields(record_file: pathlib.Path) -> dict:
    """`- **Field:** value` fields of a record (fail-open: {} when unreadable).

    ONE parse per record per read operation (E-282). A single `annotate` asks
    this function five times for the same file — the witness' scope, that scope's
    digest, the prefetch ask's scope, the annotation's own scope and the supersede
    marker — so a 253-record commit row parsed 275 records 2,137 times.

    The cache follows the module's batch contract, which the record walk and the
    id index already state: inside one read operation the tree is frozen, and
    outside one every read is a parse. Writers therefore never hold a batch, and
    the key carries size/mtime/ctime/inode so a rewrite the filesystem reports is
    re-read even mid-batch (a same-size rewrite inside one timestamp tick is not
    detectable — the same limit the walk has).

    The returned dict is the caller's to read, never to mutate: it is shared
    inside one operation.
    """
    try:
        stat = record_file.stat()
        key = (str(record_file), stat.st_size, stat.st_mtime_ns,
               stat.st_ctime_ns, stat.st_ino)
    except OSError:
        return {}

    def parse() -> dict:
        try:
            text = record_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        out = {}
        for line in text.splitlines():
            if len(line) > 40_000:
                break
            m = _FIELD_RE.match(line)
            if m:
                out[m.group(1).strip()] = m.group(2).strip()
        return out

    return _cached(_FIELDS_CACHE, key, parse)


def record_scope(root: str, run_key: str) -> str:
    """The claim's own Code Scope ('' when the key names no readable record).

    Memoised inside a batch: `annotate` asks it once for the derived witness and
    once for the matcher, and `annotate_many` asks it again to name the git
    question, so one claim was answered 3-4 times per row (E-292). The value is
    a function of `read_fields`, which the batch already freezes (E-282), so the
    second answer is the first answer by construction — and outside a batch the
    tree may have moved, so nothing is remembered.
    """
    if _BATCH["depth"] == 0:
        return _record_scope(root, run_key)
    return _cached(batch_cache("record_scope"), (str(root), str(run_key)),
                   lambda: _record_scope(root, run_key))


def _record_scope(root: str, run_key: str) -> str:
    rec = record_path(root, run_key)
    if rec is None:
        return ""
    return read_fields(rec).get("Code Scope", "").strip()


def superseded_by(root: str, run_key: str) -> str | None:
    """The record that supersedes this claim's record, when one is declared.

    The key-free cross-machine remedy (`- **Re-Measured-By:** E-053 (date)`) is
    also a *supersede* declaration: the old record's decision is no longer the
    operative one, so any signal citing it is cascade-invalidated rather than
    merely old. Returns the new record id, or None.
    """
    rec = record_path(root, run_key)
    if rec is None:
        return None
    value = read_fields(rec).get("Re-Measured-By", "")
    m = _RECORD_ID_RE.match(value.strip())
    if not m:
        return None
    new_id = m.group(1)
    # Ids compare canonically: a record that names ITSELF with another spelling
    # (`Re-Measured-By: E-9` inside `E-009.md`) has not been superseded, and a
    # miss here would invalidate the claim with its own declaration.
    if canonical_record_id(new_id) == canonical_record_id(run_key):
        return None
    return canonical_record_id(new_id) if record_path(root, new_id) is not None else None


def superseded_records(root: str, new_key: str) -> list[str]:
    """Older records that declare `Re-Measured-By: <new_key>` (cascade set).

    The re-measurement marker is the key-free cross-machine remedy AND a
    supersede declaration: once a record is re-measured by a newer one, its
    decision is no longer the operative one, so every claim citing it is
    cascade-invalidated rather than merely old. Bounded scan (500 records, one
    stat each, cached per process) — a run-key write pays it once.

    The scan reads the id space, not `docs/experiments` alone: a declaration in
    a legacy/archived record is the same supersede claim, and missing it left a
    claim live on a decision a newer record had replaced.
    """
    key = canonical_record_id(str(new_key or "").strip())
    if not key:
        return []

    def scan() -> list[str]:
        found: list[str] = []
        try:
            files = [p for p in record_scan_files(root)
                     if record_id_of_stem(p.stem).startswith("E-")][:500]
        except OSError:
            files = []
        for rec in files:
            if rec.name == "_template.md":
                continue
            try:
                if rec.stat().st_size > 400_000:
                    continue
            except OSError:
                continue
            value = read_fields(rec).get("Re-Measured-By", "")
            m = _RECORD_ID_RE.match(value.strip())
            if not m or canonical_record_id(m.group(1)) != key:
                continue
            # A downgrade is declared BY a record, so the declaring file has to
            # be one under the filename grammar the gate uses. A stem like
            # `E-draft.md` is not a record there, and the permissive id reader
            # used to put it in the cascade set as an id no record claimed.
            old_id = record_id_of_stem(rec.stem)
            # The cascade set is a set of RUN KEYS, so it returns the canonical
            # id the board and claims cite — not the filename. A slug-named file
            # used to put `E-053-gate-x` on the board while every claim said
            # `E-053`, so nothing was ever retired by the declaration.
            if old_id and old_id != key:
                found.append(old_id)
        return found

    return _cached(_SUPERSEDE_CACHE, (str(root), key), scan)


def witness_of(root: str, *, scope: str = "") -> dict:
    """The witness to record for a claim written NOW (called by the write path)."""
    commit = head(root) or ""
    return {"commit": commit or "none",
            "tree": tree_digest(root, scope) or "none",
            "scope": scope_digest(scope) or "none", "ts": time.time()}


#: How far back one `_last_touch_map` read walks. A record directory's whole
#: history is bounded by this many commits per batch; anything older than the
#: window falls back to the single-file ask, so the map can only ever SAVE
#: calls, never answer with a commit it did not see.
_LAST_TOUCH_DEPTH = 400


def _last_touch_map(root: str, directory: str) -> dict[str, str]:
    """file → the newest commit that touched it, for one directory, in ONE read.

    `git log --format=%x00%H --name-only -- <dir>` prints, newest first, a
    commit hash then the files that commit touched. The first time a path
    appears is therefore its last-touching commit — exactly what the per-file
    `git log -1 -- <file>` answers, at one process per DIRECTORY instead of one
    per record (measured 2026-12-09: 243 per-record calls, 24.5 ms each, 6.0 s
    of the 10.6 s freshness row; the one-call map costs 0.05 s and agreed with
    all 12 sampled per-file answers).
    """
    def produce() -> dict[str, str]:
        out = _git(root, "log", f"-n{_LAST_TOUCH_DEPTH}", "--format=%x00%H",
                   "--name-only", "--", directory)
        if out is None:
            return {}
        found: dict[str, str] = {}
        current = ""
        for line in out.splitlines():
            if line.startswith("\x00"):
                current = line[1:].strip()
                continue
            path = line.strip()
            if path and current and path not in found:
                found[path] = current
        return found
    return _cached(_LAST_TOUCH_CACHE, (str(root), directory), produce)


def derived_witness(root: str, run_key: str) -> dict | None:
    """Best-effort witness for a claim with no stored one: its record's commit.

    The record that carries the claim is dated to the commit that last touched
    it — the retrospective form of "date every recorded decision to a commit".
    None when the key resolves to no record (no anchor exists at all).

    Memoised inside a batch (E-292). The row derives the SAME anchor twice per
    claim — once to name the git question (`_ask_for`) and once to decide the
    verdict (`_annotate`) — and 528 derivations for 264 claims was 315ms of a
    1,014ms row. Both call this owner rather than one of them re-deriving, which
    is the rule (E-160); sharing its answer does not make either a second reader.
    The returned dict is read-only for the caller: it is the same object inside
    one operation.
    """
    if _BATCH["depth"] == 0:
        return _derived_witness(root, run_key)
    return _cached(batch_cache("derived_witness"), (str(root), str(run_key)),
                   lambda: _derived_witness(root, run_key))


def _derived_witness(root: str, run_key: str) -> dict | None:
    rec = record_path(root, run_key)
    if rec is None:
        return None
    rel = rec.relative_to(pathlib.Path(root)).as_posix() \
        if str(rec).startswith(str(pathlib.Path(root))) else str(rec)
    commit = ""
    if _BATCH["depth"] > 0:
        # Inside a scan. One read answers every record in the same directory;
        # outside a batch there is nothing to share, so the single-file ask is
        # the cheaper form and stays.
        parent = pathlib.PurePosixPath(rel).parent.as_posix()
        commit = _last_touch_map(root, parent).get(rel, "")
    if not commit:
        out = _git(root, "log", "-1", "--format=%H", "--", rel)
        if out is None:
            return None
        commit = out.strip().splitlines()[0].strip() if out.strip() else ""
    if not commit:
        return None
    return {"commit": commit, "tree": "none",
            "scope": scope_digest(record_scope(root, run_key)) or "none",
            "ts": 0.0, "derived": True}


# --- classification -----------------------------------------------------------
def mode() -> str:
    """Configured freshness mode: 'off' | 'warn' | 'deny' (default 'warn')."""
    try:
        from .config import _read_hooks_section
        value = str(_read_hooks_section().get("freshness", "warn")).strip().lower()
    except Exception:
        return "warn"
    return value if value in ("off", "warn", "deny") else "warn"


def enabled() -> bool:
    """False when freshness is switched off — surfaces then behave as before."""
    return mode() != "off"


def _uncommitted_verdict(root: str, scope: str, run_key: str, detail: dict,
                         dirty) -> tuple[str, dict]:
    """What an uncommitted work tree means to one claim — the ONE answer.

    Two branches of `classify` reach the same question (a stored tree digest
    says the tree moved; or the witness IS HEAD, so only the dirty tree can have
    moved), and each carried its own copy of the rule. The rule belongs here:
    free zones never count (E-174), a claim with a record but no scope
    authorizes no code and cannot be staled, a claim with no record at all has
    nothing else to lean on, and otherwise the dirty paths are tested against
    the claim's own scope.
    """
    from .utils import is_free  # local: freshness stays import-light
    dirty = [p for p in dirty if not is_free(p)]
    if not dirty:
        return CURRENT, {**detail, "reason": "code state unchanged since the witness"}
    if not scope or scope.strip().lower() == "none":
        # A record that declares no code scope authorizes no code, so a dirty
        # tree cannot stale it (same doctrine as the commit-moved branch). A
        # claim with NO record still leans on the stored witness' tree digest,
        # which is the only anchor it has.
        if run_key and record_path(root, run_key) is not None:
            return CURRENT, {**detail,
                             "reason": "the claim declares no code scope — nothing to stale"}
        return STALE, {**detail, "changed": dirty,
                       "reason": "uncommitted edits, with no scope to test them against"}
    moved = [p for p in dirty if scope_matches(scope, p)]
    if moved:
        return STALE, {**detail, "changed": moved,
                       "reason": "uncommitted edits inside the claim's scope"}
    return CURRENT, {**detail,
                     "reason": "work tree moved, but outside the claim's scope"}


def classify(root: str, *, commit: str = "", scope: str = "",
             tree: str = "", run_key: str = "", retired: bool = False,
             tree_scope: str = "") -> tuple[str, dict]:
    """Three-valued freshness of one claim. Never raises.

    Returns ``(verdict, detail)``; detail always carries ``reason`` and, when
    it could be computed, ``changed`` (the scoped paths that moved).
    """
    detail: dict = {"reason": "", "changed": [], "commit": commit, "scope": scope}
    if retired:
        return RETIRED, {**detail, "reason": "retired — this claim no longer applies"}
    if not enabled():
        return CURRENT, {**detail, "reason": "freshness disabled ([hooks] freshness = off)"}
    if run_key:
        newer = superseded_by(root, run_key)
        if newer:
            return STALE, {**detail,
                           "reason": f"superseded by {newer} (cascade invalidation)",
                           "superseded_by": newer}
    if not commit or commit == "none":
        return UNKNOWN, {**detail, "reason": "no code-state anchor (no witness commit)"}
    head_now = head(root)
    if head_now is None:
        return UNKNOWN, {**detail, "reason": "git unavailable (cannot establish the code state)"}
    if not scope_digest_enabled():
        # Commit-only classification (the operator switched scope_digest off,
        # §5.5): any movement at all — a new commit or a dirty work tree — is
        # treated as touching the claim. Deliberately noisy, deliberately
        # explicit, and never an accidental downgrade to CURRENT.
        if commit != head_now or (dirty_files(root) or []):
            moved = changed_since(root, commit, scope) or []
            return STALE, {**detail, "changed": moved,
                           "reason": ("the code moved since the witness and "
                                      "[freshness] scope_digest is off "
                                      "(commit-only classification)")}
        return CURRENT, {**detail, "reason": "code state unchanged since the witness"}
    if commit == head_now and tree and tree != "none":
        # Same commit: the only way the code can still have moved is the dirty
        # work tree, and the stored tree digest answers that exactly — but only
        # against a digest computed over the same scope. A typed memory key
        # stamped with no scope and later linked to a record inherits that
        # record's Code Scope, so its stored digest covers a different path set
        # (an unrelated dirty file at write time then read as STALE). Test the
        # current dirty paths under this scope instead.
        if (tree_scope and scope_digest_enabled()
                and tree_scope != (scope_digest(scope) or "none")):
            return _uncommitted_verdict(root, scope, run_key, detail,
                                        dirty_files(root) or [])
        # An older record carries the path-set digest, which cannot speak about
        # content, so it is not compared; the dirty paths still are.
        now_tree = tree_digest(root, scope)
        if not tree.startswith(f"{TREE_DIGEST_SCHEME}:"):
            return _uncommitted_verdict(root, scope, run_key, detail,
                                        dirty_files(root) or [])
        if now_tree and now_tree != tree:
            verdict, moved = _uncommitted_verdict(root, scope, run_key, detail,
                                                 dirty_files(root) or [])
            if verdict != CURRENT:
                return verdict, moved
            # Nothing dirty answers for the claim, yet the tree is not the one
            # the evidence was measured on: those edits were discarded (a clean
            # `git checkout .` at the same commit). The measurement's subject is
            # gone, so "unchanged since the witness" would be a false CURRENT —
            # the verdict this plane exists to never invent (E-298).
            return STALE, {**detail, "changed": [],
                           "reason": ("the work-tree state this claim was measured "
                                      "on is gone — nothing in its scope is dirty "
                                      "now, but the tree differs from the witness")}
        return CURRENT, {**detail, "reason": "code state unchanged since the witness"}
    changed = changed_since(root, commit, scope)
    if changed is None:
        return UNKNOWN, {**detail, "reason": "cannot compare code states (git cannot read the witness commit)"}
    if len(changed) > max_digest_files():
        return UNKNOWN, {**detail,
                         "reason": (f"{len(changed)} files moved — past "
                                    f"[freshness] max_digest_files "
                                    f"({max_digest_files()}), so the code "
                                    f"state cannot be classified honestly")}
    if commit == head_now:
        # A DERIVED anchor at HEAD says nothing about a dirty edit: the edit may
        # have happened BEFORE the record existed, and the record would then be
        # reporting its own subject as a change (the documented asymmetry with a
        # stored witness, pinned by
        # test_uncommitted_scope_edit_is_stale_for_a_stored_witness). What the
        # dirty tree cannot do is hide from the asks that DO consult it — the
        # stored-digest branch above, and `changed_since`'s appended dirty set
        # for a witness older than HEAD (E-296).
        return CURRENT, {**detail, "reason": "code state unchanged since the witness"}
    if not scope or scope.strip().lower() == "none":
        # An empty scope is only an answer when the claim actually HAS a
        # record: a measurement-only record authorizes no code, so nothing in
        # the tree can have staled it. A key that resolves to no record at all
        # has no anchor and reads UNKNOWN.
        if run_key and record_path(root, run_key) is not None:
            return CURRENT, {**detail, "changed": changed,
                             "reason": "the claim declares no code scope — nothing to stale"}
        return UNKNOWN, {**detail, "changed": changed,
                         "reason": "code moved, but the claim declares no scope to test against"}
    scoped = [p for p in changed if scope_matches(scope, p)]
    if scoped:
        return STALE, {**detail, "changed": scoped,
                       "reason": f"{len(scoped)} file(s) in the claim's scope changed since it was recorded"}
    return CURRENT, {**detail, "reason": "commits moved, none inside the claim's scope"}


def _ask_for(root: str, run_key: str) -> tuple[str, str] | None:
    """The (commit, scope) question `annotate` will put to git for one key.

    None when the key has no witness to compare against. The anchor itself is
    `derived_witness`'s answer — the owner of what dates a claim (E-160) — so
    this never re-derives it, it only names the question.
    """
    derived = derived_witness(root, run_key)
    commit = str((derived or {}).get("commit") or "")
    if not commit or commit == "none":
        return None
    return (commit, record_scope(root, run_key))


def annotate_many(root: str, run_keys) -> dict[str, dict]:
    """`annotate` for many run keys, with the independent git asks run in parallel.

    Each record asks a question of its own — the net diff between its witness
    commit and HEAD — so a 500-record row is 500 git processes, and 12ms of every
    one of them is start-up. The answers are shared as far as the questions are:
    one `git diff` per witness COMMIT answers every record dated to it
    (`prefetch_changes`, E-283), and the groups run concurrently because 12ms of
    each process is start-up. Measured on this tree, 2026-12-12: 214 asks cost
    3.55s one at a time and 0.69s at 8 workers; grouped by witness commit the
    board's 276 asks became 79 diffs and the prefetch fell to 0.38s.

    The ask is derived HERE because this module owns what dates a claim (E-160).
    A caller that re-derived (commit, scope) to prefetch would be a second reader
    of that rule, which is how the 41-of-155 disagreement happened in the first
    place. The caller only says how many answers it will need: `batch(expect=N)`.

    Outside a batch there is nothing to share, so this is `annotate` in a loop —
    a single lookup pays no pool. The answers are the same either way: the pool
    only WARMS the batch cache, and every annotation is still produced by
    `annotate`, the one reader of the verdict.
    """
    keys = list(dict.fromkeys(run_keys))
    if _BATCH["depth"] == 0 or len(keys) < 2 or not scope_digest_enabled():
        return {key: annotate(root, key) for key in keys}
    asks = list(dict.fromkeys(
        ask for ask in (_ask_for(root, key) for key in keys) if ask))
    if asks:
        prefetch_changes(root, asks)
    return {key: annotate(root, key) for key in keys}


def annotate(root: str, run_key: str, *, stored: dict | None = None,
             retired: bool = False, now: float | None = None,
             scope: str | None = None) -> dict:
    """One claim's freshness annotation, once per read operation.

    A caller holding a batch gets the batch's answer for the same question; a
    caller outside one always derives afresh (the tree may have moved). The
    canonical form (`stored=None`, no clock override) is the one a scan repeats,
    so it is the one memoised — a caller that supplies its own witness or clock
    is asking a DIFFERENT question and must not be answered from this one (E-289).
    """
    if (_BATCH["depth"] == 0 or stored is not None or now is not None
            or scope is not None):
        return _annotate(root, run_key, stored=stored, retired=retired,
                         now=now, scope=scope)
    return _cached(_ANNOTATION_CACHE, (str(root), str(run_key), bool(retired)),
                   lambda: _annotate(root, run_key, retired=retired))


def _annotate(root: str, run_key: str, *, stored: dict | None = None,
              retired: bool = False, now: float | None = None,
              scope: str | None = None) -> dict:
    """Freshness annotation for one claim, keyed to its own record.

    The anchor is the DECISION's code state, not the moment the signal was
    posted: when the run key resolves to a record, that record's last-touching
    commit dates the claim (a baton posted today citing a decision the code
    moved past yesterday is stale — dating it to the posting would make every
    baton infallibly fresh at birth and leave the plane empty). A stored
    witness still contributes its dirty-TREE digest, which is what catches an
    edit that was never committed; a claim whose key resolves to no record
    falls back to the stored witness (posting time), and to nothing (UNKNOWN)
    when neither exists.

    Returns ``{verdict, reason, age_s, changed, changed_count, run_key, anchor}``
    with anchor in ``record | stored | none``.
    """
    ref = now if now is not None else time.time()
    stored = stored if isinstance(stored, dict) and stored.get("commit") else None
    derived = derived_witness(root, run_key)
    if derived and derived.get("commit"):
        anchor = "record"
        commit = str(derived["commit"])
    elif stored:
        anchor = "stored"
        commit = str(stored["commit"])
    else:
        anchor = "none"
        commit = ""
    tree = str((stored or {}).get("tree", ""))
    # The record's own (token-bound) Code Scope is the matcher; a stored
    # witness only carries a digest of it, never the globs themselves.
    # A caller (e.g. typed memory linked to a record) may supply the scope
    # explicitly; otherwise the run key's own record is the anchor.
    scope = scope if scope else record_scope(root, run_key)
    verdict, detail = classify(root, commit=commit, scope=scope, tree=tree,
                               run_key=run_key, retired=retired,
                               tree_scope=str((stored or {}).get("scope") or ""))
    ts = (stored or {}).get("ts") or (derived or {}).get("ts") or 0.0
    try:
        age_s = max(0.0, ref - float(ts)) if float(ts) else None
    except (TypeError, ValueError):
        age_s = None
    return {"verdict": verdict, "reason": detail.get("reason", ""),
            "age_s": age_s, "changed": detail.get("changed", []),
            "changed_count": len(detail.get("changed", [])),
            "run_key": run_key, "anchor": anchor, "commit": commit,
            "superseded_by": detail.get("superseded_by")}


def key_of(text: str) -> str:
    """The run key a claim's text cites (`"E-048: …"` → `E-048`), or ''."""
    head_txt = str(text or "").split(":", 1)[0].strip()
    return head_txt if RUN_KEY_RE.match(head_txt) else ""


def label(verdict: str, age_s: float | None = None) -> str:
    """Short display form: ``STALE (1.8d)`` / ``CURRENT`` / ``UNKNOWN``."""
    verdict = str(verdict or CURRENT).upper()
    if age_s is None:
        return verdict
    try:
        seconds = float(age_s)
    except (TypeError, ValueError):
        return verdict
    if seconds >= 86400:
        return f"{verdict} ({seconds / 86400:.1f}d)"
    return f"{verdict} ({seconds / 3600:.1f}h)"


def tally(entries) -> dict:
    """``{CURRENT: n, STALE: n, UNKNOWN: n, RETIRED: n, total: n}``."""
    out = {CURRENT: 0, STALE: 0, UNKNOWN: 0, RETIRED: 0, "total": 0}
    for entry in entries or []:
        verdict = str((entry or {}).get("verdict", CURRENT)).upper()
        out[verdict] = out.get(verdict, 0) + 1
        out["total"] += 1
    return out


def reset_cache() -> None:
    """Drop the per-process caches (tests; also a git-state change of heart)."""
    _HEAD_CACHE.clear()
    _CHANGED_CACHE.clear()
    _DIRTY_CACHE.clear()
    _SUPERSEDE_CACHE.clear()
    _RECORD_PATH_CACHE.clear()
    _LAST_TOUCH_CACHE.clear()
    _FIELDS_CACHE.clear()
    # Every per-process cache, as the name says: a walk taken before a record
    # was written must not answer a lookup taken after it.
    _WALK_CACHE.clear()
    _ANNOTATION_CACHE.clear()
    _EXTRA_CACHES.clear()
    # The glob memo is keyed on the pattern alone, so it never holds a stale answer about
    # the code state — it is cleared here only so this function remains what its name says
    # (every per-process cache), which is what tests rely on to count hits.
    glob_to_regex.cache_clear()
    # ...and the compiled form it feeds (E-287), so a test counting compiles
    # starts from the same place a test counting parses does.
    compiled_glob.cache_clear()
    is_literal_pattern.cache_clear()
    # The shared owner's memos (E-291): normalization, literal classification
    # and folding are pure, but a test counting compiles must start from the
    # same place, and a caller that changed a scope mid-process must not be
    # answered from the old entries.
    scopeglob.normalize_entries.cache_clear()
    scopeglob.is_literal.cache_clear()
    scopeglob.folded.cache_clear()
    scopeglob.compiled.cache_clear()
