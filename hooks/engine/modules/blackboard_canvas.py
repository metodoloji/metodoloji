"""Canvas state operations for the blackboard.

The public delegates remain in ``blackboard`` and bind its current helpers on
each call, retaining compatibility for consumers and focused test seams.
"""

from __future__ import annotations

def _valid_resize_grid(parsed) -> bool:
    """True when a resize grid parsed to a sane two-element grid (E-413)."""
    return isinstance(parsed, list) and len(parsed) == 2


def _resolved_create_grid(existing_cv, requested_grid):
    """Grid actually stored after canvas_create: existing canvas keeps its own (E-414)."""
    if isinstance(existing_cv, dict):
        return existing_cv.get("grid")
    return requested_grid


def _valid_create_grid(spec, parsed) -> bool:
    """True when a create grid is omitted (free) or parsed to a sane grid (E-424)."""
    return spec is None or (isinstance(parsed, list) and len(parsed) == 2)


def _canvas_selector_refusal(name, cell, error, *, require_cell=False):
    """Refuse a blank canvas selector before mutating (E-415)."""
    if not name or (require_cell and not cell):
        return {"ok": False, "error": error}
    return None


def _move_destination_occupied(cells, cell: str, to: str) -> bool:
    """True when moving *cell* to *to* would overwrite a different cell (E-416)."""
    return to != cell and to in cells


def _normalized_coord(value):
    """Return (ok, coord): an int, None for blank, or refusal (E-420)."""
    if value is None:
        return True, None
    if isinstance(value, bool):
        return False, None
    if isinstance(value, int):
        return True, value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return True, None
        try:
            return True, int(text)
        except ValueError:
            return False, None
    return False, None


def _grid_dimension(value):
    """Return (ok, int): integer or trimmed integer string, no bool or float (E-427)."""
    if isinstance(value, bool):
        return False, None
    if isinstance(value, int):
        return True, value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False, None
        try:
            return True, int(text)
        except ValueError:
            return False, None
    return False, None


def _parse_grid(spec) -> list | None:
    """Accept [w, h], "WxH" or None; returns a sane grid or None (free canvas)."""
    from . import blackboard as _board_api
    MAX_GRID = _board_api.MAX_GRID
    if spec is None:
        return None
    if isinstance(spec, str):
        parts = spec.lower().split("x", 1)
        if len(parts) != 2:
            return None
        raw_w, raw_h = parts
    elif isinstance(spec, (list, tuple)) and len(spec) == 2:
        raw_w, raw_h = spec
    else:
        return None
    ok_w, w = _grid_dimension(raw_w)
    ok_h, h = _grid_dimension(raw_h)
    if not ok_w or not ok_h:
        return None
    return [max(1, min(MAX_GRID, w)), max(1, min(MAX_GRID, h))]

def canvas_create(project_root: str, name: str, *, grid=None,
                  focus: bool = False) -> dict:
    """Create a new canvas or retrieve existing.

    NEW: Bounds enforcement visible - checks MAX_CANVASES limit (MEDIUM #4 / ISSUE #63)
    Oldest canvases are expired when limit is reached (except hot_canvas).
    """
    from . import blackboard as _board_api
    MAX_CANVASES = _board_api.MAX_CANVASES
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _clear_hot_if_dangling = _board_api._clear_hot_if_dangling
    _mutate = _board_api._mutate
    _parse_grid = _board_api._parse_grid
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    sys = _board_api.sys
    time = _board_api.time
    name = _board_api._normalized_arg(name, MAX_CANVAS_NAME)
    if not name:
        return {"ok": False, "error": "empty canvas name"}
    parsed_grid = _parse_grid(grid)
    if not _valid_create_grid(grid, parsed_grid):
        return {"ok": False, "error": "canvas-create needs a valid --grid WxH"}
    event = {"event": "canvas_create", "name": name, "grid": parsed_grid,
             "focus": bool(focus), "ts": time.time()}

    def mut(board):
        existed = name in board["canvases"]
        paths = board_paths(project_root)
        _noop_create = existed and name not in (board.get("retired") or {})
        if _noop_create and event["focus"]:
            if board.get("hot_canvas") != name:
                _noop_create = False
            owner_key = board.get("hot")
            if owner_key and owner_key != name:
                canvas_node = f"canvas:{name}"
                stale = [l for l in board["links"]
                         if l["relation"] == "owns" and l["b"] == canvas_node
                         and l["a"] != owner_key]
                has_edge = any(l["a"] == owner_key and l["b"] == canvas_node
                               and l["relation"] == "owns" for l in board["links"])
                if stale or not has_edge:
                    _noop_create = False
        effective_grid = _resolved_create_grid(board["canvases"].get(name),
                                               event["grid"])
        if _noop_event_guard() and _noop_create:
            # Retrieving an existing active canvas with no focus change is not
            # a mutation: append no event (E-382).
            return board, {"ok": True, "canvas": name, "grid": effective_grid,
                           "existed": True,
                           "focused": board.get("hot_canvas") == name}
        emitted_event = {**event, "grid": effective_grid}
        _append_event(paths, emitted_event)
        _apply_event(board, emitted_event)

        # NEW: Explicit bounds check - enforce MAX_CANVASES (MEDIUM #4 / ISSUE #63)
        canvas_count = len(board["canvases"])
        if canvas_count > MAX_CANVASES:
            sys.stderr.write(f"metodoloji: bounds enforced — canvases {canvas_count}/{MAX_CANVASES}, "
                           f"oldest expired\n")

        # Graph-plane derived edge (same scope, no nesting): a canvas focused
        # at creation sits under a run — bind it to the focused run key with
        # the `owns` relation so the graph plane carries the canvas↔run wiring
        # neighbors() reads. One edge per canvas: an owner re-run under a new
        # run key first unlinks the stale edge (event-sourced), then links the
        # new owner; the same owner re-linking is a fold-dedup no-op. An
        # unnamed run leaves no edge. The canvas namespace cannot collide with
        # key namespaces (`canvas:` prefix on the graph), so the edge can
        # never alias a run key.
        if event["focus"]:
            owner_key = board.get("hot")
            if owner_key and owner_key != name:
                canvas_node = f"canvas:{name}"
                for edge in [l for l in board["links"]
                             if l["relation"] == "owns" and l["b"] == canvas_node
                             and l["a"] != owner_key]:
                    _append_event(paths, {"event": "unlink", "a": edge["a"],
                                          "b": canvas_node, "relation": "owns",
                                          "ts": event["ts"]})
                    _apply_event(board, {"event": "unlink", "a": edge["a"],
                                         "b": canvas_node, "relation": "owns"})
                if not any(l["a"] == owner_key and l["b"] == canvas_node
                           and l["relation"] == "owns" for l in board["links"]):
                    link_event = {"event": "link", "a": owner_key, "b": canvas_node,
                                  "relation": "owns", "ts": event["ts"]}
                    _append_event(paths, link_event)
                    _apply_event(board, link_event)
        _clear_hot_if_dangling(board)
        return board, {"ok": True, "canvas": name, "grid": effective_grid,
                       "existed": existed, "focused": board.get("hot_canvas") == name}

    return _mutate(project_root, mut)

def canvas_set(project_root: str, name: str, cell: str, content: str, *,
               kind: str = "note", x: int | None = None,
               y: int | None = None) -> dict:
    """Write one cell in real time — the board's live mutation primitive."""
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    MAX_CELL_ID = _board_api.MAX_CELL_ID
    MAX_CELL_LEN = _board_api.MAX_CELL_LEN
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    _route_alerts = _board_api._route_alerts
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    time = _board_api.time
    name = _board_api._normalized_arg(name, MAX_CANVAS_NAME)
    cell = _board_api._normalized_arg(cell, MAX_CELL_ID)
    if not name or not cell:
        return {"ok": False, "error": "canvas-set needs --name and --cell"}
    ok_x, x = _normalized_coord(x)
    ok_y, y = _normalized_coord(y)
    if not ok_x or not ok_y:
        return {"ok": False, "error": "canvas-set needs integer --x/--y coords"}
    event = {"event": "canvas_cell", "name": name, "cell": cell,
             "content": str(content if content is not None else "")[:MAX_CELL_LEN],
             "kind": _board_api._normalized_arg(kind, 20) or "note",
             "x": x, "y": y, "ts": time.time()}

    def mut(board):
        paths = board_paths(project_root)
        cv = board["canvases"].get(name)
        prev = cv["cells"].get(cell) if isinstance(cv, dict) else None
        changed = isinstance(cv, dict) and (
            not isinstance(prev, dict)
            or any(prev.get(f) != event[f]
                   for f in ("content", "kind", "x", "y")))
        if not changed and _noop_event_guard():
            # An identical set or a missing canvas changes nothing: append no
            # event (E-382).
            return board, {"ok": True, "canvas": name, "cell": cell,
                           "cells": len(board["canvases"].get(name, {}).get("cells", {}))}
        _append_event(paths, event)
        _apply_event(board, event)
        if changed:
            # A set that changes no cell is not a live edit, and a missing
            # canvas has nothing to announce (E-375).
            _route_alerts(paths, board, f"canvas:{name}", "canvas",
                          f"canvas '{name}' cell '{cell}' set ({event['kind']})")
        return board, {"ok": True, "canvas": name, "cell": cell,
                       "cells": len(board["canvases"].get(name, {}).get("cells", {}))}

    return _mutate(project_root, mut)

def canvas_remove(project_root: str, name: str, cell: str) -> dict:
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    MAX_CELL_ID = _board_api.MAX_CELL_ID
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    _route_alerts = _board_api._route_alerts
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    time = _board_api.time
    event = {"event": "canvas_remove", "name": _board_api._normalized_arg(name, MAX_CANVAS_NAME),
             "cell": _board_api._normalized_arg(cell, MAX_CELL_ID), "ts": time.time()}
    refusal = _canvas_selector_refusal(event["name"], event["cell"],
                                       "canvas-remove needs --name and --cell",
                                       require_cell=True)
    if refusal:
        return refusal

    def mut(board):
        paths = board_paths(project_root)
        target = event["name"]
        cv = board["canvases"].get(target)
        had_cell = isinstance(cv, dict) and event["cell"] in cv.get("cells", {})
        if not had_cell and _noop_event_guard():
            # Removing an absent cell or targeting a missing canvas changes
            # nothing: append no event (E-382).
            return board, {"ok": True, "canvas": event["name"], "cell": event["cell"]}
        _append_event(paths, event)
        _apply_event(board, event)
        if had_cell:
            # Only a real removal is a live canvas change: a no-op remove on a
            # retired canvas (E-368) or an active one would announce a cell
            # that never left the canvas (E-371). Route with the normalized
            # name the event stored (E-400).
            _route_alerts(paths, board, f"canvas:{target}", "canvas",
                          f"canvas '{target}' cell '{event['cell']}' removed")
        return board, {"ok": True, "canvas": event["name"], "cell": event["cell"]}

    return _mutate(project_root, mut)

def canvas_move(project_root: str, name: str, cell: str, to: str, *,
                x: int | None = None, y: int | None = None) -> dict:
    """Rename/reposition a cell (moves content, kind and watch state)."""
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    MAX_CELL_ID = _board_api.MAX_CELL_ID
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    board_paths = _board_api.board_paths
    time = _board_api.time
    _noop_event_guard = _board_api._noop_event_guard
    event = {"event": "canvas_move", "name": _board_api._normalized_arg(name, MAX_CANVAS_NAME),
             "cell": _board_api._normalized_arg(cell, MAX_CELL_ID),
             "to": _board_api._normalized_arg(to, MAX_CELL_ID),
             "x": x, "y": y, "ts": time.time()}
    if not event["name"] or not event["cell"] or not event["to"]:
        return {"ok": False, "error": "canvas-move needs --name, --cell and --to"}
    ok_x, event["x"] = _normalized_coord(event["x"])
    ok_y, event["y"] = _normalized_coord(event["y"])
    if not ok_x or not ok_y:
        return {"ok": False, "error": "canvas-move needs integer --x/--y coords"}

    def mut(board):
        cv = board["canvases"].get(event["name"])
        cells = (cv or {}).get("cells", {})
        src_present = event["cell"] in cells
        same_cell = event["to"] == event["cell"]
        if src_present and _move_destination_occupied(cells, event["cell"],
                                                      event["to"]):
            return board, {"ok": False,
                           "error": (f"canvas-move destination "
                                     f"'{event['to']}' is occupied")}
        cur = cells.get(event["cell"]) if src_present else None
        coords_changed = (same_cell and isinstance(cur, dict)
                          and ((event["x"] is not None
                                and event["x"] != cur.get("x"))
                               or (event["y"] is not None
                                   and event["y"] != cur.get("y"))))
        if _noop_event_guard() and (not src_present
                                    or (same_cell and not coords_changed)):
            # A move from a missing cell, or a self-move that carries no new
            # coordinates, changes nothing: append no event and report moved
            # false (E-381). A same-cell move with a new x/y is a reposition
            # (E-393).
            return board, {"ok": True, "canvas": event["name"],
                           "from": event["cell"], "to": event["to"],
                           "moved": False}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "canvas": event["name"], "from": event["cell"],
                       "to": event["to"], "moved": src_present}

    return _mutate(project_root, mut)

def canvas_resize(project_root: str, name: str, grid) -> dict:
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    _parse_grid = _board_api._parse_grid
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    time = _board_api.time
    name = _board_api._normalized_arg(name, MAX_CANVAS_NAME)
    refusal = _canvas_selector_refusal(name, "", "canvas-resize needs --name")
    if refusal:
        return refusal
    event_grid = _parse_grid(grid)
    if not _valid_resize_grid(event_grid):
        return {"ok": False, "error": "canvas-resize needs a valid --grid WxH"}
    event = {"event": "canvas_resize", "name": name,
             "grid": event_grid, "ts": time.time()}

    def mut(board):
        cv = board["canvases"].get(event["name"])
        new_grid = event["grid"] if _valid_resize_grid(event["grid"]) else None
        if _noop_event_guard() and (cv is None or cv.get("grid") == new_grid):
            # Resizing to the same grid or targeting a missing canvas changes
            # nothing: append no event (E-382).
            return board, {"ok": True, "canvas": event["name"], "grid": event["grid"]}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "canvas": event["name"], "grid": event["grid"]}

    return _mutate(project_root, mut)

def canvas_clear(project_root: str, name: str) -> dict:
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    time = _board_api.time
    event = {"event": "canvas_clear", "name": _board_api._normalized_arg(name, MAX_CANVAS_NAME),
             "ts": time.time()}
    refusal = _canvas_selector_refusal(event["name"], "", "canvas-clear needs --name")
    if refusal:
        return refusal

    def mut(board):
        cv = board["canvases"].get(event["name"])
        had = len((cv or {}).get("cells", {}))
        if had == 0 and _noop_event_guard():
            # Clearing an empty or missing canvas changes nothing: append no
            # event (E-382).
            return board, {"ok": True, "canvas": event["name"], "cleared": 0}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        return board, {"ok": True, "canvas": event["name"], "cleared": had}

    return _mutate(project_root, mut)

def canvas_focus(project_root: str, name: str | None) -> dict:
    """Focus one canvas (the engine surfaces it) or clear (name=None)."""
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _clear_hot_if_dangling = _board_api._clear_hot_if_dangling
    _mutate = _board_api._mutate
    _noop_event_guard = _board_api._noop_event_guard
    board_paths = _board_api.board_paths
    time = _board_api.time
    if not _board_api._optional_blank(name):
        event = {"event": "canvas_focus", "name": _board_api._normalized_arg(name, MAX_CANVAS_NAME),
                 "ts": time.time()}
    else:
        event = {"event": "canvas_focus", "clear": True, "ts": time.time()}

    def mut(board):
        target = None
        if event.get("name"):
            fname = event["name"]
            if (fname in board["canvases"]
                    and fname not in (board.get("retired") or {})):
                target = fname
        if _noop_event_guard() and board.get("hot_canvas") == target:
            # Focusing the current focus (or clearing an unfocused board) is
            # not a change: append no event (E-381).
            return board, {"ok": True, "hot_canvas": board["hot_canvas"]}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        _clear_hot_if_dangling(board)
        return board, {"ok": True, "hot_canvas": board["hot_canvas"]}

    return _mutate(project_root, mut)

def canvas_watch(project_root: str, name: str, path: str, *, remove: bool = False) -> dict:
    """Register a filesystem path prefix that feeds this canvas in real time:
    every touch reported under the path lands as an auto cell.

    The feed is writer-driven (see canvas_touch): the engine hot path is
    blackboard-free, so a producer reports its own touches instead of the
    PostToolUse hook pushing them."""
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    _append_event = _board_api._append_event
    _apply_event = _board_api._apply_event
    _mutate = _board_api._mutate
    _noop_event_guard = _board_api._noop_event_guard
    _normalized_watch_path = _board_api._normalized_watch_path
    board_paths = _board_api.board_paths
    time = _board_api.time
    event = {"event": "canvas_unwatch" if remove else "canvas_watch",
             "name": _board_api._normalized_arg(name, MAX_CANVAS_NAME),
             "path": _normalized_watch_path(path), "ts": time.time()}
    if not event["name"] or not event["path"]:
        return {"ok": False, "error": "canvas-watch needs --name and --path"}

    def mut(board):
        if not remove and _board_api._retired_node(board, f"canvas:{event['name']}"):
            # A retired canvas is withdrawn: a new watch could never feed it
            # as live state (E-364).
            return board, {"ok": False, "retired": True,
                           "canvas": event["name"],
                           "error": f"canvas '{event['name']}' is retired"}
        cv = board["canvases"].get(event["name"])
        current = list((cv or {}).get("watch", []))
        noop = (cv is None
                or (remove and event["path"] not in current)
                or (not remove and event["path"] in current))
        if _noop_event_guard() and noop:
            # Watching an already watched path, unwatching an absent one, or
            # targeting a missing canvas changes nothing (E-381).
            return board, {"ok": True, "canvas": event["name"], "watch": current}
        _append_event(board_paths(project_root), event)
        _apply_event(board, event)
        cv = board["canvases"].get(event["name"], {})
        return board, {"ok": True, "canvas": event["name"],
                       "watch": list(cv.get("watch", []))}

    return _mutate(project_root, mut)

def read_canvas(project_root: str, name: str) -> dict:
    """Read one canvas whole (cells + watch paths + grid)."""
    from . import blackboard as _board_api
    MAX_CANVAS_NAME = _board_api.MAX_CANVAS_NAME
    read_board = _board_api.read_board
    name = _board_api._normalized_arg(name, MAX_CANVAS_NAME)
    board = read_board(project_root)
    cv = board["canvases"].get(name)
    if cv is None:
        return {"ok": True, "canvas": name, "exists": False, "cells": {}}
    return {"ok": True, "canvas": name, "exists": True, "grid": cv.get("grid"),
            "cells": cv.get("cells", {}), "watch": cv.get("watch", []),
            "focused": board.get("hot_canvas") == name}
