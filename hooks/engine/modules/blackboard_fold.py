"""Event-fold and bounded-plane helpers for the blackboard.

These functions operate on the canonical blackboard module's constants and
helpers through a late-bound module reference. That keeps replay behavior and
existing monkeypatchable public seams in one shared namespace.
"""

from __future__ import annotations

import time

from . import blackboard as _bb


def _drop_alert_metadata(board: dict, alert_ids) -> None:
    """Drop freshness metadata for alerts that left the board (E-342)."""
    retired = board.get("retired")
    witness = board.get("witness")
    for aid in alert_ids:
        if not aid:
            continue
        if isinstance(retired, dict):
            retired.pop(aid, None)
        if isinstance(witness, dict):
            witness.pop(aid, None)


def _withdraw_channel_subscriptions(board: dict, target: str) -> None:
    """Remove subscriptions that deliver to a retired channel (E-369).

    A retired channel can never deliver (E-356), so a watch targeting it is a
    dead entry that would otherwise consume the subscription cap and be counted
    as live.
    """
    subs = board.get("subscriptions")
    if not isinstance(subs, list) or not target:
        return
    board["subscriptions"] = [
        s for s in subs if s.get("channel", "session") != target
    ]


def _reassert_key(board: dict, key: str) -> None:
    """A mutating write to *key* clears its retirement marker (E-350)."""
    if key and isinstance(board.get("retired"), dict):
        board["retired"].pop(key, None)


def _reassert_tool_key(board: dict, key: str) -> None:
    """A tool stamp reasserts last_tool.<tool> like any key writer (E-426)."""
    _reassert_key(board, key)


def _hot_target_allowed(board: dict, key: str) -> bool:
    """A retired key cannot be the live focus (E-352)."""
    return key not in (board.get("retired") or {})


def _hot_canvas_allowed(board: dict, name: str) -> bool:
    """A retired canvas cannot be the live focus (E-361)."""
    return name not in (board.get("retired") or {})


def _withdraw_open_handoff(board: dict, target: str) -> None:
    """Remove a withdrawn hand-off from the open_handoffs ledger (E-359).

    A retired signal must not be tallied as a completed handshake by a later
    consume: retiring its alert id removes that entry, and retiring a
    handoff.<skill> channel clears that receiver's ledger. Key retirements
    reach this through the alert-id retire events `_retire_events` expands.
    """
    ledger = board.get("open_handoffs")
    if not isinstance(ledger, dict):
        return
    if target.startswith("handoff."):
        ledger.pop(target[len("handoff."):], None)
        return
    alert = next((a for a in board.get("alerts", [])
                  if isinstance(a, dict) and a.get("id") == target), None)
    if not alert or alert.get("kind") != "handoff":
        return
    _withdraw_open_alert(board, alert)


def _drop_evicted_alert(board: dict, alert: dict) -> None:
    """Drop metadata and the open hand-off entry of a cap-evicted alert (E-380)."""
    _withdraw_open_alert(board, alert)
    _drop_alert_metadata(board, [alert.get("id")])


def _withdraw_open_alert(board: dict, alert: dict) -> None:
    """Drop the open_handoffs entry matching one hand-off *alert* (E-359/E-360).

    The ledger stores [sender, ts] per receiver; the alert carries the same
    attribution and timestamp, so one match removes exactly one entry.
    """
    if not isinstance(alert, dict) or alert.get("kind") != "handoff":
        return
    channel = str(alert.get("channel", ""))
    if not channel.startswith("handoff."):
        return
    ledger = board.get("open_handoffs")
    if not isinstance(ledger, dict):
        return
    receiver = channel[len("handoff."):]
    entries = ledger.get(receiver)
    if not isinstance(entries, list):
        return
    sender = _bb._signal_sender(str(alert.get("text", "")),
                                explicit=alert.get("sender"))
    try:
        ts = float(alert.get("ts", 0.0) or 0.0)
    except (TypeError, ValueError):
        ts = 0.0
    for idx, entry in enumerate(entries):
        if (isinstance(entry, (list, tuple)) and len(entry) >= 2
                and str(entry[0]) == str(sender)
                and abs(float(entry[1] or 0.0) - ts) < 1e-9):
            entries.pop(idx)
            break
    if not entries:
        ledger.pop(receiver, None)


def _apply_event(board: dict, ev: dict) -> None:
    kind = ev.get("event")
    if kind == "write":
        key = str(ev.get("key", ""))[:200]
        if key:
            board["keys"][key] = {
                "value": ev.get("value"),
                "type": ev.get("type", "note"),
                "updated": ev.get("ts", 0.0),
            }
            # A write re-asserts the key: an older retirement marker for the
            # same key must not hide the new claim (a superseded fix or a
            # refreshed direction is written under the same stable name).
            if isinstance(board.get("retired"), dict):
                board["retired"].pop(key, None)
            if ev.get("hot"):
                board["hot"] = key
            _bb._cap_keys(board)
    elif kind == "key-forget":
        # Retire one key (event-sourced): replay folds the removal, so a
        # rebuilt snapshot stays identical (no drift) — the cap is no longer
        # the only way a key leaves the board.
        _fkey = str(ev.get("key", ""))[:200]
        if _fkey:
            board["keys"].pop(_fkey, None)
            # Forget drops the key's freshness metadata too: a marker or
            # witness for a key that no longer exists is a ghost (E-339).
            if isinstance(board.get("retired"), dict):
                board["retired"].pop(_fkey, None)
            if isinstance(board.get("witness"), dict):
                board["witness"].pop(_fkey, None)
            # A forgotten key has no graph node: its incident links are ghost
            # edges (E-377).
            board["links"] = [
                l for l in board.get("links", [])
                if l.get("a") != _fkey and l.get("b") != _fkey]
    elif kind == "tool":
        # Audit tool-touch stamp (event-sourced): replay folds last_tool.*
        # back after a snapshot rebuild — no drift, unlike the old
        # snapshot-only fold.
        tool = str(ev.get("tool", ""))[:100]
        if tool:
            entry = {
                "value": str(ev.get("target", "")), "type": "tool",
                "updated": ev.get("ts", 0.0),
            }
            # PreToolUse/PostToolUse phase stamp rides the event (HIGH #7):
            # folded onto the key so the touch sequence survives replay.
            if ev.get("hook_event"):
                entry["hook_event"] = str(ev["hook_event"])[:40]
            board["keys"][f"last_tool.{tool}"] = entry
            _reassert_tool_key(board, f"last_tool.{tool}")
            _bb._cap_keys(board)
    elif kind == "hot":
        if ev.get("key"):
            _hot_key = str(ev["key"])[:200]
            # A focus names live state on the board: a missing or retired key
            # cannot stay hot, so live read, replay and rebuild agree (E-372).
            board["hot"] = (_hot_key
                            if _hot_key in board["keys"]
                            and _hot_target_allowed(board, _hot_key)
                            else None)
        elif ev.get("clear"):
            board["hot"] = None
    elif kind == "tag":
        tag = str(ev.get("tag", ""))[:100]
        if tag and tag not in board["tags"]:
            board["tags"].append(tag)
            while len(board["tags"]) > _bb.MAX_TAGS:
                board["tags"].pop(0)
    elif kind == "untag":
        tag = str(ev.get("tag", ""))
        if tag in board["tags"]:
            board["tags"].remove(tag)
    elif kind == "contribute":
        board["contributions"].append({
            "who": str(ev.get("who", ""))[:200],
            "what": str(ev.get("what", ""))[:_bb.MAX_TEXT_LEN],
            "ts": ev.get("ts", 0.0),
        })
        while len(board["contributions"]) > _bb.MAX_CONTRIBUTIONS:
            board["contributions"].pop(0)
    elif kind == "watch":
        w = str(ev.get("watcher", ""))[:100]
        if w:
            board["watchers"][w] = ev.get("ts", 0.0)
            while len(board["watchers"]) > _bb.MAX_WATCHERS:
                oldest = min(board["watchers"], key=lambda k: board["watchers"][k])
                board["watchers"].pop(oldest)
    elif kind == "list_add":
        key = str(ev.get("key", ""))[:200]
        if key:
            entry = board["keys"].setdefault(
                key, {"value": [], "type": "list", "updated": 0.0})
            if not isinstance(entry.get("value"), list):
                entry["value"] = []
            entry["type"] = "list"
            entry["value"].append(str(ev.get("item", ""))[:_bb.MAX_LIST_ITEM_LEN])
            entry["updated"] = ev.get("ts", 0.0)
            while len(entry["value"]) > _bb.MAX_LIST_ITEMS:
                entry["value"].pop(0)
            _reassert_key(board, key)
            _bb._cap_keys(board)
    elif kind == "list_remove":
        key = str(ev.get("key", ""))[:200]
        entry = board["keys"].get(key)
        if entry and isinstance(entry.get("value"), list):
            changed = False
            if ev.get("index") is not None:
                try:
                    entry["value"].pop(int(ev["index"]))
                    changed = True
                except (IndexError, ValueError, TypeError):
                    pass
            elif ev.get("item") is not None:
                item = str(ev["item"])
                if item in entry["value"]:
                    entry["value"].remove(item)
                    changed = True
            if changed:
                # Only a real list edit refreshes updated and re-asserts a
                # retired key (E-374).
                entry["updated"] = ev.get("ts", 0.0)
                _reassert_key(board, key)
    elif kind == "list_clear":
        key = str(ev.get("key", ""))[:200]
        entry = board["keys"].get(key)
        if entry and isinstance(entry.get("value"), list):
            had = bool(entry["value"])
            if had:
                # Clearing an empty list changes nothing: keep updated and the
                # retirement plane untouched (E-374).
                entry["value"] = []
                entry["updated"] = ev.get("ts", 0.0)
                _reassert_key(board, key)
    elif kind == "link":
        a, b = str(ev.get("a", ""))[:200], str(ev.get("b", ""))[:200]
        rel = str(ev.get("relation", "related"))[:50]
        if a and b and not any(
                l["a"] == a and l["b"] == b and l["relation"] == rel
                for l in board["links"]):
            board["links"].append(
                {"a": a, "b": b, "relation": rel, "ts": ev.get("ts", 0.0)})
            while len(board["links"]) > _bb.MAX_LINKS:
                board["links"].pop(0)
    elif kind == "unlink":
        a, b = str(ev.get("a", "")), str(ev.get("b", ""))
        unlink_relation = ev.get("relation")
        board["links"] = [
            l for l in board["links"]
            if not (l["a"] == a and l["b"] == b
                    and (unlink_relation is None or l["relation"] == unlink_relation))]
    elif kind == "canvas_create":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        # A mutating canvas write re-asserts a retired canvas, like a key
        # write (E-350/E-362), before the focus guard reads its marker.
        _reassert_key(board, name)
        created = False
        if name and name not in board["canvases"]:
            board["canvases"][name] = {
                "grid": ev.get("grid"), "cells": {}, "watch": [], "updated": ev.get("ts", 0.0)}
            created = True
        # focus=True focuses an existing canvas like a new one (E-366); before
        # this the flag was silently dropped on a retrieve-existing call.
        if (name and name in board["canvases"] and ev.get("focus")
                and _hot_canvas_allowed(board, name)):
            board["hot_canvas"] = name
        if created:
            _bb._cap_canvases(board)
    elif kind == "canvas_cell":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        cv = board["canvases"].get(name)
        if cv is not None:
            cell = str(ev.get("cell", ""))[:_bb.MAX_CELL_ID]
            if cell:
                new_cell = {
                    "content": str(ev.get("content", ""))[:_bb.MAX_CELL_LEN],
                    "kind": str(ev.get("kind", "note"))[:20],
                    "x": ev.get("x"), "y": ev.get("y"),
                    "updated": ev.get("ts", 0.0),
                }
                prev = cv["cells"].get(cell)
                changed = not isinstance(prev, dict) or any(
                    prev.get(f) != new_cell[f]
                    for f in ("content", "kind", "x", "y"))
                if changed:
                    # Only a real edit refreshes updated, re-asserts a retired
                    # canvas and alerts (E-375).
                    _reassert_key(board, name)
                    cv["cells"][cell] = new_cell
                    if new_cell["kind"] == "auto":
                        _bb._cap_auto_cells(cv)
                    while len(cv["cells"]) > _bb.MAX_CELLS:
                        oldest = min(cv["cells"], key=lambda c: cv["cells"][c].get("updated", 0.0))
                        cv["cells"].pop(oldest)
                    cv["updated"] = ev.get("ts", 0.0)
    elif kind == "canvas_remove":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        cv = board["canvases"].get(name)
        if cv is not None:
            cell = str(ev.get("cell", ""))[:_bb.MAX_CELL_ID]
            if cell in cv["cells"]:
                # A mutating canvas edit re-asserts a retired canvas (E-365)
                # and only a real edit refreshes updated (E-371).
                _reassert_key(board, name)
                cv["cells"].pop(cell, None)
                cv["updated"] = ev.get("ts", 0.0)
    elif kind == "canvas_move":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        cv = board["canvases"].get(name)
        if cv is not None:
            src, dst = str(ev.get("cell", ""))[:_bb.MAX_CELL_ID], str(ev.get("to", ""))[:_bb.MAX_CELL_ID]
            if src in cv["cells"] and dst:
                if dst != src:
                    _reassert_key(board, name)
                    moved = dict(cv["cells"].pop(src))
                    moved["updated"] = ev.get("ts", 0.0)
                    if ev.get("x") is not None:
                        moved["x"] = ev.get("x")
                    if ev.get("y") is not None:
                        moved["y"] = ev.get("y")
                    cv["cells"][dst] = moved
                    cv["updated"] = moved["updated"]
                else:
                    # Same-cell move: only new coordinates are a real change
                    # (reposition in place, E-393).
                    cur = cv["cells"].get(src)
                    if isinstance(cur, dict):
                        new_x = (ev.get("x") if ev.get("x") is not None
                                 else cur.get("x"))
                        new_y = (ev.get("y") if ev.get("y") is not None
                                 else cur.get("y"))
                        if (new_x != cur.get("x")
                                or new_y != cur.get("y")):
                            _reassert_key(board, name)
                            moved = dict(cur)
                            moved["x"] = new_x
                            moved["y"] = new_y
                            moved["updated"] = ev.get("ts", 0.0)
                            cv["cells"][src] = moved
                            cv["updated"] = moved["updated"]
    elif kind == "canvas_resize":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        cv = board["canvases"].get(name)
        if cv is not None:
            grid = ev.get("grid")
            new_grid = grid if isinstance(grid, list) and len(grid) == 2 else None
            if cv.get("grid") != new_grid:
                _reassert_key(board, name)
                cv["grid"] = new_grid
                cv["updated"] = ev.get("ts", 0.0)
    elif kind == "canvas_clear":
        name = str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME]
        cv = board["canvases"].get(name)
        if cv is not None and cv["cells"]:
            _reassert_key(board, name)
            cv["cells"] = {}
            cv["updated"] = ev.get("ts", 0.0)
    elif kind == "canvas_focus":
        if ev.get("name"):
            _focus_name = str(ev["name"])[:_bb.MAX_CANVAS_NAME]
            # A focus names live state on the board: a missing or retired
            # canvas cannot stay hot (E-372).
            board["hot_canvas"] = (_focus_name
                                   if _focus_name in board["canvases"]
                                   and _hot_canvas_allowed(board, _focus_name)
                                   else None)
        elif ev.get("clear"):
            board["hot_canvas"] = None
    elif kind == "canvas_watch":
        cv = board["canvases"].get(str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME])
        if cv is not None:
            path = _bb._normalized_watch_path(ev.get("path", ""))
            if path and path not in cv["watch"]:
                cv["watch"].append(path)
                while len(cv["watch"]) > _bb.MAX_WATCH_PATHS:
                    cv["watch"].pop(0)
    elif kind == "canvas_unwatch":
        cv = board["canvases"].get(str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME])
        if cv is not None:
            path = _bb._normalized_watch_path(ev.get("path", ""))
            if path in cv["watch"]:
                cv["watch"].remove(path)
    elif kind == "canvas_touch":
        cv = board["canvases"].get(str(ev.get("name", ""))[:_bb.MAX_CANVAS_NAME])
        if cv is not None:
            path = str(ev.get("path", ""))[:_bb.MAX_CELL_ID]
            if path:
                cv["cells"][path] = {
                    "content": str(ev.get("content", ""))[:_bb.MAX_CELL_LEN],
                    "kind": "auto",
                    "x": None, "y": None,
                    "updated": ev.get("ts", 0.0),
                }
                _bb._cap_auto_cells(cv)
                while len(cv["cells"]) > _bb.MAX_CELLS:
                    oldest = min(cv["cells"], key=lambda c: cv["cells"][c].get("updated", 0.0))
                    cv["cells"].pop(oldest)
                cv["updated"] = ev.get("ts", 0.0)
    elif kind == "subscribe":
        watcher = str(ev.get("watcher", ""))[:100]
        pattern = str(ev.get("pattern", ""))[:200]
        channel = str(ev.get("channel", "session"))[:_bb.MAX_CHANNEL_LEN]
        # Identity is (watcher, pattern, channel) — not (watcher, pattern).
        # Channel-blind dedupe meant a watcher could never receive the same
        # pattern on a second channel: the subscribe returned ok and the watch
        # never existed (DW-2 in the deferred ledger). A repeated triple is
        # still deduped, so re-running a skill's activation stays idempotent.
        if watcher and pattern and not any(
                s["watcher"] == watcher and s["pattern"] == pattern
                and s.get("channel", "session") == channel
                for s in board["subscriptions"]):
            board["subscriptions"].append(
                {"watcher": watcher, "pattern": pattern, "channel": channel,
                 "ts": ev.get("ts", 0.0)})
            while len(board["subscriptions"]) > _bb.MAX_SUBSCRIPTIONS:
                board["subscriptions"].pop(0)
    elif kind == "unsubscribe":
        watcher, pattern = str(ev.get("watcher", "")), str(ev.get("pattern", ""))
        # `channel` absent means "every channel for this pair" — the historical
        # contract, kept so an existing caller still clears the whole watch.
        channel = str(ev.get("channel", "")).strip()[:_bb.MAX_CHANNEL_LEN]
        board["subscriptions"] = [
            s for s in board["subscriptions"]
            if not (s["watcher"] == watcher and s["pattern"] == pattern
                    and (not channel or s.get("channel", "session") == channel))]
    elif kind == "consume":
        chan = str(ev.get("channel", ""))
        # Fold the finished handshake into the board before dropping the
        # waiting signal, so the consumed tally lives in the snapshot too
        # (chain_health reads it there; no event-log replay). Deterministic
        # and order-preserving, so a snapshot rebuild derives the same tally.
        if chan.startswith("handoff."):
            _receiver = chan[len("handoff."):]
            _tally = board.get("consumed")
            if not isinstance(_tally, dict):
                _tally = board["consumed"] = {}
            # Attribution reads the open-handoff LEDGER, not the (TTL-pruned)
            # alert list: a handshake that completed days ago must still count
            # after a rebuild even though its waiting alert has aged out. The
            # ledger is event-sourced like every plane, so live and replay
            # derive the same tally.
            _ledger = board.get("open_handoffs")
            _open = _ledger.pop(_receiver, []) if isinstance(_ledger, dict) else []
            for _entry in _open:
                _sender = (_entry[0] if isinstance(_entry, (list, tuple))
                           and _entry else "unknown")
                _tally.setdefault(_sender, {})
                _tally[_sender][_receiver] = _tally[_sender].get(_receiver, 0) + 1
            _bb._cap_consumed(board)
        _dropped = [a.get("id") for a in board["alerts"]
                    if a.get("channel") == chan]
        board["alerts"] = [a for a in board["alerts"] if a["channel"] != chan]
        _drop_alert_metadata(board, _dropped)
    elif kind == "alert":
        alert = {
            "id": ev.get("id", ""),
            "channel": str(ev.get("channel", "session"))[:_bb.MAX_CHANNEL_LEN],
            "kind": str(ev.get("kind", "info"))[:20],
            # Fold with the same per-channel budget the write used: a replay
            # must not re-cut a handoff note the write preserved.
            "text": str(ev.get("text", ""))[:(
                _bb.MAX_HANDOFF_TEXT
                if str(ev.get("channel", "")).startswith("handoff.")
                else _bb.MAX_ALERT_TEXT)],
            "ts": ev.get("ts", 0.0),
        }
        # Persist the poster-attributed sender so snapshot readers keep the
        # shared-namespace attribution the event log carries (TD-014: the
        # diagnostic waiting set moved to the folded snapshot).
        if ev.get("sender") and _bb._SENDER_RE.match(str(ev.get("sender")).strip()):
            alert["sender"] = str(ev.get("sender")).strip()
        board["alerts"].append(alert)
        # Open-handoff ledger: the attribution record a later consume folds
        # into the persisted 'consumed' plane. Kept TTL-independent (only the
        # alerts list ages out) so a rebuild still counts old handshakes.
        if alert.get("kind") == "handoff":
            _chan = str(alert.get("channel", ""))
            if _chan.startswith("handoff."):
                _recv = _chan[len("handoff."):]
                _ledger = board.get("open_handoffs")
                if not isinstance(_ledger, dict):
                    _ledger = board["open_handoffs"] = {}
                _ledger.setdefault(_recv, []).append([
                    _bb._signal_sender(str(alert.get("text", "")),
                                   explicit=alert.get("sender")),
                    float(alert.get("ts", 0.0) or 0.0)])
                _bb._cap_open_handoffs(board)
        while len(board["alerts"]) > _bb.MAX_ALERTS:
            _evicted = board["alerts"].pop(0)
            _bb._drop_evicted_alert(board, _evicted)
        # NEW: Clean up stale handoff signals (CRITICAL #4)
        _bb._cleanup_stale_handoffs(board)
    elif kind == "alert-edit":
        # Correct an alert's text in place, by id (replace_handoff): the
        # signal never disappears — replay folds the edit onto the original
        # alert, preserving its id and original ts (age/staleness stays
        # truthful). Sender is refreshed when the edit carries one.
        target_id = str(ev.get("id", ""))
        if target_id:
            for a in board["alerts"]:
                if a.get("id") == target_id:
                    # Same per-channel budget as the write, so a corrected
                    # handoff note keeps its full text.
                    a["text"] = str(ev.get("text", ""))[:(
                        _bb.MAX_HANDOFF_TEXT
                        if str(a.get("channel", "")).startswith("handoff.")
                        else _bb.MAX_ALERT_TEXT)]
                    if ev.get("sender") and _bb._SENDER_RE.match(str(ev.get("sender")).strip()):
                        a["sender"] = str(ev.get("sender")).strip()
                    break
    elif kind == "witness":
        # The claim's code-state anchor, written once by the write path. The
        # board stores the ANCHOR, never a verdict: freshness is recomputed on
        # every read (all a stored "fresh" flag could do is go stale silently).
        target = str(ev.get("target", ""))[:200]
        if target:
            board["witness"][target] = {
                "commit": str(ev.get("commit", "none"))[:64],
                "tree": str(ev.get("tree", "none"))[:32],
                "scope": str(ev.get("scope", "none"))[:32],
                "ts": float(ev.get("ts", 0.0) or 0.0),
            }
            _bb._cap_witness(board)
    elif kind == "retire":
        # "This no longer applies", event-sourced: the claim keeps its own ts
        # (age stays truthful) but stops being delivered as live work.
        target = str(ev.get("target", ""))[:200]
        if target:
            _withdraw_open_handoff(board, target)
            _withdraw_channel_subscriptions(board, target)
            board["retired"][target] = {
                "reason": str(ev.get("reason", ""))[:_bb.MAX_ALERT_TEXT],
                "ts": float(ev.get("ts", 0.0) or 0.0),
            }
            _bb._cap_retired(board)
            # A retired claim is withdrawn, so it cannot stay the live focus.
            # Fold it here so a replay derives the same board (E-330).
            if board.get("hot") == target:
                board["hot"] = None
            if (board.get("hot_canvas") == target
                    and not _hot_canvas_allowed(board, target)):
                board["hot_canvas"] = None


def _cap_witness(board: dict) -> None:
    """Bound the witness plane, oldest anchor first (deterministic: replay
    derives the same plane, so a rebuild cannot diverge from the live fold)."""
    plane = board.get("witness")
    if not isinstance(plane, dict):
        board["witness"] = {}
        return
    while len(plane) > _bb.MAX_WITNESSES:
        plane.pop(min(plane, key=lambda k: plane[k].get("ts", 0.0)))


def _cap_retired(board: dict) -> None:
    """Bound the retirement plane, oldest marker first."""
    plane = board.get("retired")
    if not isinstance(plane, dict):
        board["retired"] = {}
        return
    while len(plane) > _bb.MAX_RETIRED:
        plane.pop(min(plane, key=lambda k: plane[k].get("ts", 0.0)))


def _cap_auto_cells(cv: dict) -> None:
    autos = [c for c, v in cv["cells"].items() if v.get("kind") == "auto"]
    while len(autos) > _bb.MAX_AUTO_CELLS:
        oldest = min(autos, key=lambda c: cv["cells"][c].get("updated", 0.0))
        cv["cells"].pop(oldest)
        autos.remove(oldest)


def _cap_open_handoffs(board: dict) -> None:
    """Bound the open-handoff ledger (FIFO across receivers, insertion order).
    Deterministic, so live mutation and replay derive the same ledger."""
    ledger = board.get("open_handoffs")
    if not isinstance(ledger, dict):
        board["open_handoffs"] = {}
        return
    total = sum(len(v) for v in ledger.values() if isinstance(v, list))
    while total > _bb.MAX_OPEN_HANDOFFS:
        for _recv in list(ledger.keys()):
            _lst = ledger[_recv]
            if isinstance(_lst, list) and _lst:
                _lst.pop(0)
                total -= 1
                if not _lst:
                    ledger.pop(_recv, None)
                break
        else:
            break


def _cap_consumed(board: dict) -> None:
    """Bound the folded 'consumed' tally (distinct sender names). Counts are
    deterministic and order-preserving, so a rebuild derives the same plane."""
    tally = board.get("consumed")
    if not isinstance(tally, dict):
        board["consumed"] = {}
        return
    while len(tally) > _bb.MAX_CONSUMED_SENDERS:
        tally.pop(next(iter(tally)))


def _cleanup_stale_handoffs(board: dict) -> None:
    """Remove handoff signals older than TTL (24 hours).

    Prevents hung skills from blocking the chain indefinitely.
    Called during every mutation to keep stale signals from accumulating.
    (CRITICAL #4 / ISSUE #25: Skill timeout/crash handling)
    """
    now = time.time()
    initial_count = len(board["alerts"])
    kept, dropped_ids = [], []
    for a in board["alerts"]:
        if (a.get("kind") == "handoff"
                and (now - (a.get("ts", 0.0))) > _bb.HANDOFF_SIGNAL_TTL_SECONDS):
            dropped_ids.append(a.get("id"))
            # An expired hand-off is not a completed handshake; its ledger
            # entry must not be folded into a later consume tally (E-360).
            _withdraw_open_alert(board, a)
        else:
            kept.append(a)
    board["alerts"] = kept
    _drop_alert_metadata(board, dropped_ids)
    stale_removed = initial_count - len(board["alerts"])
    if stale_removed > 0:
        # Log that stale signals were cleaned up (for diagnostics)
        # Could write to a stale-signal counter if needed
        pass


def _cap_canvases(board: dict) -> None:
    while len(board["canvases"]) > _bb.MAX_CANVASES:
        protected = {board.get("hot_canvas")}
        candidates = [n for n in board["canvases"] if n not in protected]
        if not candidates:
            return  # never evict the focused canvas
        oldest = min(candidates, key=lambda n: board["canvases"][n].get("updated", 0.0))
        board["canvases"].pop(oldest)
        # Cap eviction drops the canvas's freshness metadata too, same as key
        # eviction (E-341): a marker or witness for an evicted canvas is a
        # ghost (E-367).
        if isinstance(board.get("retired"), dict):
            board["retired"].pop(oldest, None)
        if isinstance(board.get("witness"), dict):
            board["witness"].pop(oldest, None)
        # An evicted canvas has no graph node: its incident links are ghost
        # edges (E-379).
        canvas_node = f"canvas:{oldest}"
        board["links"] = [
            l for l in board.get("links", [])
            if l.get("a") != canvas_node and l.get("b") != canvas_node]


def key_eviction_order(board: dict) -> list[str]:
    """Every evictable key in the order `_cap_keys` would drop them.

    The one ordering: the doctor predicts from it and `_cap_keys` acts on it,
    so a change to the criterion cannot leave the prediction behind.
    """
    protected = set(_bb._BRIDGE_KEYS)
    if board.get("hot"):
        protected.add(board["hot"])
    return sorted(
        (k for k in board["keys"] if k not in protected),
        key=lambda k: board["keys"][k].get("updated", 0.0),
    )


def key_eviction_candidate(board: dict) -> str | None:
    """The key `_cap_keys` would drop next: the head of `key_eviction_order`."""
    order = key_eviction_order(board)
    return order[0] if order else None


def key_eviction_victims(board: dict, target: int) -> list[str]:
    """The keys to free to bring the plane down to *target* entries.

    E-246: the doctor's remedy used to free one key, so a plane at 122/128 was
    told to unset one key and the same warning returned — a remedy that never
    clears its own condition. The sufficient set is a prefix of the fold's own
    drop order, so it is the same state the cap would have taken.
    """
    return key_eviction_order(board)[:max(0, len(board["keys"]) - target)]


def alert_eviction_candidate(board: dict) -> dict | None:
    """The alert the next cap overflow drops: the fold's own FIFO head.

    Public for the same reason as `key_eviction_candidate`: the doctor must
    PREDICT from the selector the fold ACTS with (`while len > MAX_ALERTS:
    alerts.pop(0)`), not from a second reading of the list it happens to keep in
    the same order today.
    """
    alerts = board.get("alerts")
    if not isinstance(alerts, list) or not alerts:
        return None
    return alerts[0]


def _cap_keys(board: dict) -> None:
    while len(board["keys"]) > _bb.MAX_KEYS:
        oldest = key_eviction_candidate(board)
        if oldest is None:
            return  # everything left is protected — never evict the bridge/focus
        board["keys"].pop(oldest)
        # Cap eviction drops the key's freshness metadata too, same as
        # key-forget: a marker or witness for an evicted key is a ghost
        # (E-341).
        if isinstance(board.get("retired"), dict):
            board["retired"].pop(oldest, None)
        if isinstance(board.get("witness"), dict):
            board["witness"].pop(oldest, None)
        # An evicted key has no graph node: its incident links are ghost
        # edges (E-379).
        board["links"] = [
            l for l in board.get("links", [])
            if l.get("a") != oldest and l.get("b") != oldest]


def _clear_hot_if_dangling(board: dict) -> None:
    """After a write flood, the hot key/canvas may have been expired in a
    previous snapshot generation while later 'hot' events re-set it. Never
    surface a hot key or canvas that is not on the board."""
    if board.get("hot") and (board["hot"] not in board["keys"]
                             or not _hot_target_allowed(board, board["hot"])):
        board["hot"] = None
    if board.get("hot_canvas") and (
            board["hot_canvas"] not in board["canvases"]
            or not _hot_canvas_allowed(board, board["hot_canvas"])):
        board["hot_canvas"] = None
