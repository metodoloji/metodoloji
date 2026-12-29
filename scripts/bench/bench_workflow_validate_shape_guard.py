#!/usr/bin/env python3
"""bench_workflow_validate_shape_guard — do malformed stage shapes crash spec validation?

    python3 scripts/bench/bench_workflow_validate_shape_guard.py --samples docs/experiments/E-595/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_validate_shape_guard.py --broken   # rule-7 control

Probes:
  1. `validate --spec` refuses a stage id that is a list or object with exit 1, ok=false, malformed-id/start/unreachable problems, no traceback and no workflow directory, while a valid sibling validates
  2. `validate --spec` refuses truthy non-list `next` values (true, 1, 1.5) with exit 1, ok=false, missing-edge and unreachable-stage problems, no traceback and no workflow directory
  3. `create` refuses every malformed-id and non-list-next spec both without and with `--force` before writing state/spec/events, leaves an existing sibling run byte-identical, while a valid run creates and status reads it
  4. direct `spec.validate` returns deterministic problem lists without TypeError for every malformed shape and still reports mixed duplicate-id, unknown-requires, unknown-edge and malformed-when problems, while `_reachable` treats a truthy non-list next as no edges
  5. malformed-shape refusals are deterministic and isolated across sibling roots with spaces and apostrophes, leak no project paths and leave caller cwds empty while a healthy sibling run advances
  6. the workflow advisory stays fail-open describing a healthy sibling while malformed-spec validation refusal is traceback-free, command-free, writes no bad run, and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-595 workflow spec without the shape guards.

The metric is `workflow_validate_shape_guard_accuracy`.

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

_OLD_SPEC_SOURCE = r'''"""Workflow spec — schema, validation, and deterministic transition computation.

A workflow is DECLARED data, never model improvisation. The model authors the
spec from the user's intent (that part is creative); everything after is
mechanical: which stage is current, whether it may start, whether its evidence
is real, and which stage comes next are all computed from the spec plus the
recorded state. That is the property that makes a multi-session process
"correct and stable" instead of "usually remembered".

Spec shape (JSON)::

    {
      "id": "seo-visibility",
      "version": 1,
      "title": "SEO visibility + performance",
      "intent": "one paragraph: what this workflow is for",
      "artifact": "issues.md",          # optional durable source of truth
      "start": "analyze",
      "stages": [
        {"id": "analyze", "title": "...", "goal": "...",
         "actions": ["what the executor must do"],
         "evidence": {"kind": "artifact", "path": "issues.md",
                      "contains": ["ISSUE-"], "min": 1},
         "next": [{"to": "map"}]},
        {"id": "map", "title": "...", "requires": ["analyze"], "next": [{"to": "plan"}]},
        {"id": "plan", "title": "...", "next": [{"to": "apply"}]},
        {"id": "apply", "title": "...", "next": [{"to": "test"}]},
        {"id": "test", "title": "...",
         "next": [{"to": "apply", "when": {"key": "regressed", "equals": "true"}},
                  {"to": "done"}]},
        {"id": "done", "title": "Complete", "terminal": true}
      ]
    }

Condition grammar (``when``), deliberately tiny and total:

    {"key": "<flag>", "equals": "<string>"}       # flag value == string
    {"all": [<cond>, ...]}                          # every condition holds
    {"any": [<cond>, ...]}                          # at least one holds
    {} / null                                       # always true

A conditional edge whose key held is "consumed": the engine clears that key
after taking it, so an unset flag falls through to the default edge next time
and a branch can never loop forever on a stale value.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import sys

EVIDENCE_KINDS = ("artifact", "command", "note")
CLEARED_FLAG_VALUE = ""
# The evidence plane enforces at most this many `contains` tokens per stage
# (E-578): the matcher truncates to the bound, so a longer declared list would
# silently stop enforcing its trailing tokens. Validation refuses it instead.
MAX_CONTAINS = 32

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class SpecError(ValueError):
    """A spec is malformed or internally inconsistent."""


_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF
_SIMPLE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _surrogate_location(value, path: str = "$"):
    """First unpaired Unicode surrogate in JSON-like data as (where, code point)."""
    if isinstance(value, str):
        for ch in value:
            cp = ord(ch)
            if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
                return path, cp
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                for ch in key:
                    cp = ord(ch)
                    if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
                        return f"{path} key", cp
            if isinstance(key, str) and _SIMPLE_KEY_RE.match(key):
                child = f"{path}.{key}"
            else:
                child = f"{path}[{key!r}]"
            found = _surrogate_location(item, child)
            if found is not None:
                return found
        return None
    if isinstance(value, list):
        for index, item in enumerate(value):
            found = _surrogate_location(item, f"{path}[{index}]")
            if found is not None:
                return found
    return None


def surrogate_problem(value) -> str:
    """Describe an unpaired Unicode surrogate in JSON-like data, else "".

    Python's JSON decoder accepts a ``U+D800`` escape and yields a lone
    surrogate code point. The kernel serializes state and specs with
    ``ensure_ascii=False`` and prints CLI JSON the same way, so a lone
    surrogate raised UnicodeEncodeError (not JSON/SpecError/OSError) out of
    create/status/next/complete instead of a refusal. The message names the
    location and code point with ASCII escapes only, so printing the refusal
    stays safe too.
    """
    found = _surrogate_location(value)
    if found is None:
        return ""
    where, cp = found
    return (f"{where} contains an unpaired Unicode surrogate "
            f"(\\u{cp:04x}) — JSON cannot carry a lone surrogate as UTF-8")


def load(path: str | pathlib.Path) -> dict:
    """Read a JSON spec, validate it, and return it (raises SpecError)."""
    p = pathlib.Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SpecError(f"cannot read spec {p}: {exc}") from exc
    except UnicodeDecodeError as exc:
        # E-590: a binary or non-UTF-8 authored spec file raised a raw
        # UnicodeDecodeError and tracebacked out of validate/create instead of
        # producing the JSON SpecError refusal every other unreadable spec gets.
        raise SpecError(f"spec {p} is not valid UTF-8 JSON: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SpecError(f"spec {p} is not valid JSON: {exc}") from exc
    problems = validate(data)
    if problems:
        raise SpecError("; ".join(problems))
    return data


def stage_by_id(spec: dict, stage_id: str) -> dict | None:
    for st in spec.get("stages", []):
        if st.get("id") == stage_id:
            return st
    return None


def spec_id(spec: dict) -> str:
    return str(spec.get("id", "")).strip()


def expand(spec: dict, *, project_root: str, slug: str) -> dict:
    """Fill a run's environment placeholders in its copy of the spec.

    The spec is committed data; the machine and the run are not. `{python}`
    keeps the interpreter that invoked the kernel (Windows has no `python3`),
    `{project-root}` / `{metodoloji-root}` keep the two roots distinct, and
    `{slug}` scopes evidence to ONE run — which is what stops one story's
    completion being proven by another story's record.

    Expansion is a single pass (E-584): substituted values are never rescanned,
    so a root or slug that literally contains another placeholder token (for
    example a project directory named `proj-{slug}`) stays literal instead of
    being rewritten with the run's own value.
    """
    repo = str(pathlib.Path(__file__).resolve().parents[2])
    values = {
        "{python}": sys.executable,
        "{project-root}": str(project_root),
        "{metodoloji-root}": repo,
        "{slug}": str(slug),
    }
    pattern = re.compile("|".join(re.escape(key) for key in values))

    def fill(text: str) -> str:
        return pattern.sub(lambda m: values[m.group(0)], str(text))

    for stage in spec.get("stages", []) or []:
        ev = stage.get("evidence")
        if not isinstance(ev, dict):
            continue
        if isinstance(ev.get("path"), str):
            ev["path"] = fill(ev["path"])
        if isinstance(ev.get("argv"), list):
            ev["argv"] = [fill(a) for a in ev["argv"]]
    return spec


def validate(spec: dict) -> list[str]:
    """Return a list of structural problems; empty means the spec is runnable."""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec is not an object"]
    surrogate = surrogate_problem(spec)
    if surrogate:
        # E-594: stop before reporting other problems that might interpolate
        # the raw surrogate into the refusal text (which would crash _emit).
        return [surrogate]

    sid = spec.get("id")
    if not sid or not isinstance(sid, str) or not _ID_RE.match(sid):
        problems.append("missing or malformed 'id' (lowercase [a-z0-9._-])")
    title = spec.get("title")
    if "title" not in spec:
        problems.append("missing 'title'")
    elif not isinstance(title, str):
        problems.append("'title' must be a string")
    elif not title.strip():
        problems.append("missing 'title'")
    artifact = spec.get("artifact")
    if artifact is not None and not isinstance(artifact, str):
        problems.append("'artifact' must be a string")
    intent = spec.get("intent")
    if intent is not None and not isinstance(intent, str):
        problems.append("'intent' must be a string")
    version = spec.get("version")
    if version is not None and (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version < 1):
        problems.append("'version' must be a positive integer")

    stages = spec.get("stages")
    if not isinstance(stages, list) or not stages:
        problems.append("'stages' must be a non-empty list")
        return problems

    ids: list[str] = []
    for i, st in enumerate(stages):
        if not isinstance(st, dict):
            problems.append(f"stage[{i}] is not an object")
            continue
        st_id = st.get("id")
        if not st_id or not isinstance(st_id, str) or not _ID_RE.match(st_id):
            problems.append(f"stage[{i}] has a missing/malformed id")
            continue
        if st_id in ids:
            problems.append(f"duplicate stage id '{st_id}'")
        ids.append(st_id)
        if st_id == "end":
            problems.append(
                "stage 'end': id 'end' is reserved — 'end' is the edge "
                "sentinel that finishes a run; rename the stage")
            continue
        st_title = st.get("title")
        if "title" not in st:
            problems.append(f"stage '{st_id}' has no title")
        elif not isinstance(st_title, str):
            problems.append(f"stage '{st_id}': title must be a string")
        elif not st_title.strip():
            problems.append(f"stage '{st_id}' has no title")
        goal = st.get("goal")
        if goal is not None and not isinstance(goal, str):
            problems.append(f"stage '{st_id}': goal must be a string")
        actions = st.get("actions")
        if actions is not None:
            if not isinstance(actions, list):
                problems.append(
                    f"stage '{st_id}': actions must be a list of strings")
            else:
                for i, action in enumerate(actions):
                    if not isinstance(action, str):
                        problems.append(
                            f"stage '{st_id}': actions[{i}] must be a string")
                    elif not action.strip():
                        problems.append(
                            f"stage '{st_id}': actions[{i}] must be a "
                            f"non-empty string")

        terminal = st.get("terminal", False)
        if not isinstance(terminal, bool):
            problems.append(
                f"stage '{st_id}': terminal must be a boolean "
                f"(true or false, got {terminal!r})")
        terminal = bool(terminal)

        ev = st.get("evidence")
        if ev is not None:
            if not isinstance(ev, dict):
                problems.append(f"stage '{st_id}': evidence must be an object")
            else:
                kind = ev.get("kind")
                if kind not in EVIDENCE_KINDS:
                    problems.append(
                        f"stage '{st_id}': evidence.kind must be one of {EVIDENCE_KINDS}")
                if kind == "artifact":
                    path = ev.get("path")
                    if not isinstance(path, str) or not path.strip():
                        problems.append(f"stage '{st_id}': artifact evidence needs 'path'")
                    contains = ev.get("contains")
                    if contains is not None and not (
                            isinstance(contains, list)
                            and all(isinstance(t, str) for t in contains)):
                        problems.append(
                            f"stage '{st_id}': evidence.contains must be a list of strings")
                    elif contains is not None and any(t == "" for t in contains):
                        problems.append(
                            f"stage '{st_id}': evidence.contains entries must be "
                            f"non-empty strings (an empty token matches any file)")
                    elif contains is not None and len(contains) > MAX_CONTAINS:
                        problems.append(
                            f"stage '{st_id}': evidence.contains has "
                            f"{len(contains)} tokens — at most {MAX_CONTAINS} are "
                            f"enforced (a longer list would silently drop the rest)")
                    elif contains is not None:
                        seen_tokens: set[str] = set()
                        reported_tokens: set[str] = set()
                        for token in contains:
                            if token in seen_tokens and token not in reported_tokens:
                                reported_tokens.add(token)
                                problems.append(
                                    f"stage '{st_id}': evidence.contains repeats "
                                    f"token {token!r} — each token counts once "
                                    f"toward min; remove the duplicate")
                            seen_tokens.add(token)
                    min_val = ev.get("min", 1)
                    if isinstance(min_val, bool) or not isinstance(min_val, int):
                        problems.append(
                            f"stage '{st_id}': evidence.min must be an integer")
                    elif min_val < 1:
                        problems.append(
                            f"stage '{st_id}': evidence.min must be >= 1 (got {min_val})")
                    elif (min_val > 1
                          and (contains is None
                               or (isinstance(contains, list) and not contains))):
                        problems.append(
                            f"stage '{st_id}': evidence.min {min_val} needs "
                            f"non-empty evidence.contains — with no tokens only "
                            f"existence is checked, so the minimum is never "
                            f"enforced; add contains tokens or use min 1")
                if kind == "command":
                    argv = ev.get("argv")
                    if not (isinstance(argv, list) and argv
                            and all(isinstance(a, str) and a for a in argv)):
                        problems.append(
                            f"stage '{st_id}': evidence.argv must be a non-empty list of strings")
                    else:
                        if not argv[0].strip():
                            problems.append(
                                f"stage '{st_id}': evidence.argv[0] must name the "
                                f"command to run (got {argv[0]!r})")
                        nul = next((i for i, a in enumerate(argv) if "\x00" in a),
                                   None)
                        if nul is not None:
                            problems.append(
                                f"stage '{st_id}': evidence.argv[{nul}] must not "
                                f"contain a NUL byte — a command argument cannot "
                                f"carry one")
                    if "rc" in ev and (isinstance(ev["rc"], bool)
                                       or not isinstance(ev["rc"], int)):
                        problems.append(
                            f"stage '{st_id}': evidence.rc must be an integer")
                    if "timeout" in ev and (
                            isinstance(ev["timeout"], bool)
                            or not isinstance(ev["timeout"], int)
                            or ev["timeout"] < 1):
                        problems.append(
                            f"stage '{st_id}': evidence.timeout must be a positive integer")
                    if "retry_delay" in ev:
                        delay = ev["retry_delay"]
                        if (isinstance(delay, bool)
                                or not isinstance(delay, (int, float))
                                or delay < 0
                                or (isinstance(delay, float)
                                    and not math.isfinite(delay))):
                            problems.append(
                                f"stage '{st_id}': evidence.retry_delay must be a non-negative "
                                f"number and finite (got {delay!r})")
        elif not terminal:
            # Evidence is how a stage is proven done; a non-terminal stage with
            # none would let `complete` advance on nothing — reject it.
            problems.append(f"stage '{st_id}' has no 'evidence' (use kind 'note' for a statement)")

    id_set = set(ids)
    start = spec.get("start")
    if not isinstance(start, str) or not start or start not in id_set:
        problems.append(f"'start' must name a stage ({start!r} is not one)")
    else:
        start_stage = next((st for st in stages
                            if isinstance(st, dict) and st.get("id") == start),
                           None)
        if (start_stage is not None and start_stage.get("terminal") is True
                and not start_stage.get("evidence")):
            problems.append(
                f"'start' cannot be a terminal stage with no evidence — "
                f"stage '{start}' is an end marker")

    stages_by_id: dict[str, dict] = {}
    for st in stages:
        if isinstance(st, dict) and isinstance(st.get("id"), str):
            stages_by_id.setdefault(st["id"], st)
    requires_map: dict[str, list[str]] = {}
    for st in stages:
        if not isinstance(st, dict) or st.get("id") not in id_set:
            continue
        st_id = st["id"]
        requires = st.get("requires", [])
        if requires is None:
            requires = []
        if not isinstance(requires, list):
            problems.append(f"stage '{st_id}': requires must be a list of stage ids")
        else:
            for i, req in enumerate(requires):
                if not isinstance(req, str) or not req:
                    problems.append(
                        f"stage '{st_id}': requires[{i}] must be a stage id string")
                    continue
                if req == st_id:
                    problems.append(f"stage '{st_id}': requires itself")
                    continue
                if req not in id_set:
                    problems.append(f"stage '{st_id}': requires unknown stage '{req}'")
                    continue
                target_stage = stages_by_id.get(req)
                if (target_stage is not None
                        and target_stage.get("terminal") is True):
                    problems.append(
                        f"stage '{st_id}': requires '{req}' but '{req}' is "
                        f"terminal — completing it ends the run, so it can "
                        f"never be completed first")
                    continue
                requires_map.setdefault(st_id, []).append(req)
            if (st_id == start and requires
                    and any(isinstance(r, str) and r and r != st_id
                            for r in requires)):
                problems.append(
                    f"stage '{st_id}': 'start' stage cannot require other "
                    f"stages — nothing is completed before it")
            if (st.get("terminal") is True and not st.get("evidence")
                    and requires
                    and any(isinstance(r, str) and r and r != st_id
                            for r in requires)):
                problems.append(
                    f"stage '{st_id}': terminal end marker cannot require "
                    f"other stages — entering it finishes the run without "
                    f"checking requires")
        nxt = st.get("next", [])
        if bool(st.get("terminal")):
            if nxt:
                problems.append(f"terminal stage '{st_id}' must not declare 'next'")
            continue
        if not isinstance(nxt, list) or not nxt:
            problems.append(f"non-terminal stage '{st_id}' has no 'next' edge")
            continue
        always_index: int | None = None
        for j, edge in enumerate(nxt):
            if not isinstance(edge, dict):
                problems.append(f"stage '{st_id}': next[{j}] is not an object")
                continue
            when = edge.get("when")
            when_valid = (when is None or _valid_when(when))
            if not when_valid:
                problems.append(f"stage '{st_id}': next[{j}].when is malformed")
            to = edge.get("to")
            if to is None:
                problems.append(
                    f"stage '{st_id}': next[{j}] needs a 'to' (name a stage or 'end')")
            elif not isinstance(to, str) or not to:
                problems.append(
                    f"stage '{st_id}': next[{j}].to must be a stage id or "
                    f"'end' (got {to!r})")
            elif to != "end" and to not in id_set:
                problems.append(f"stage '{st_id}': next[{j}].to names unknown stage '{to}'")
            if not when_valid:
                continue
            if always_index is not None:
                problems.append(
                    f"stage '{st_id}': next[{j}] is shadowed by the "
                    f"unconditional edge next[{always_index}] before it")
            elif _always_true(when):
                always_index = j

    # A cycle in `requires` is a deadlock: every member waits for another
    # member to complete first, and nothing can complete it. Report each cycle
    # once, naming the first stage in declaration order that closes it.
    seen_cycle_nodes: set[str] = set()
    for st_id in ids:
        if st_id in seen_cycle_nodes:
            continue
        path_stack: list[str] = [st_id]
        on_path: set[str] = {st_id}
        cycle = _find_requires_cycle(requires_map, st_id, path_stack, on_path)
        if cycle:
            seen_cycle_nodes.update(cycle)
            problems.append(
                f"stage '{cycle[0]}': requires cycle "
                + " -> ".join(cycle + [cycle[0]]))

    # Reachability: an unreachable stage is dead weight the executor can never
    # enter, so the spec does not do what it looks like it does.
    reachable = _reachable(spec, start)
    for st_id in ids:
        if st_id != "end" and st_id not in reachable:
            problems.append(f"stage '{st_id}' is unreachable from start '{start}'")

    # A requirement that can only be reached by going THROUGH the requiring
    # stage is a deadlock even in an acyclic graph: the run must complete `s`
    # to reach `r`, and `s` refuses to complete until `r` is completed.
    reported: set[tuple[str, str]] = set()
    for st_id in ids:
        for req in requires_map.get(st_id, []):
            if (st_id, req) in reported:
                continue
            if req not in reachable:
                continue
            if req not in _reachable(spec, start, blocked=st_id):
                reported.add((st_id, req))
                problems.append(
                    f"stage '{st_id}': requires '{req}' but '{req}' is only "
                    f"reachable through '{st_id}' — completing '{st_id}' "
                    f"first would deadlock")
    return problems


def _find_requires_cycle(graph: dict[str, list[str]], start: str,
                         path: list[str], on_path: set[str]) -> list[str] | None:
    """Return the first requires cycle reachable from ``start``, or None."""
    for req in graph.get(start, []):
        if req in on_path:
            idx = path.index(req)
            return path[idx:]
        path.append(req)
        on_path.add(req)
        found = _find_requires_cycle(graph, req, path, on_path)
        if found:
            return found
        on_path.discard(req)
        path.pop()
    return None


def _valid_when(when) -> bool:
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        key = when.get("key")
        equals = when.get("equals")
        return (set(when) == {"key", "equals"}
                and isinstance(key, str)
                and bool(key)
                and key == key.strip()
                and isinstance(equals, str)
                and equals == equals.strip())
    if "all" in when:
        return (set(when) == {"all"}
                and isinstance(when["all"], list)
                and all(_valid_when(c) for c in when["all"]))
    if "any" in when:
        return (set(when) == {"any"}
                and isinstance(when["any"], list)
                and all(_valid_when(c) for c in when["any"]))
    return False


def _always_true(when) -> bool:
    """True when a ``when`` condition matches every flag context."""
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        return False
    if "all" in when:
        return (isinstance(when["all"], list)
                and all(_always_true(c) for c in when["all"]))
    if "any" in when:
        return (isinstance(when["any"], list)
                and any(_always_true(c) for c in when["any"]))
    return False


def _reachable(spec: dict, start: str, *, blocked: str | None = None) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    by_id = {st.get("id"): st for st in spec.get("stages", []) if isinstance(st, dict)}
    while stack:
        sid = stack.pop()
        if not isinstance(sid, str) or sid in seen or sid not in by_id:
            continue
        if sid == blocked:
            continue
        seen.add(sid)
        for edge in (by_id[sid].get("next") or []):
            if not isinstance(edge, dict):
                continue
            to = edge.get("to")
            if isinstance(to, str) and to and to != "end":
                stack.append(to)
    return seen


def evaluate_when(when, ctx: dict) -> bool:
    """Evaluate a ``when`` condition against a flat {flag: value} context."""
    if when in (None, {}):
        return True
    if not isinstance(when, dict):
        return False
    if "key" in when:
        return str(ctx.get(when["key"], "")) == str(when.get("equals", ""))
    if "all" in when:
        return all(evaluate_when(c, ctx) for c in when["all"])
    if "any" in when:
        return any(evaluate_when(c, ctx) for c in when["any"])
    return False


def condition_keys(when) -> list[str]:
    """Flag names a ``when`` reads (used to clear consumed branch flags)."""
    out: list[str] = []
    if not isinstance(when, dict):
        return out
    if "key" in when:
        out.append(str(when["key"]))
    for sub in ("all", "any"):
        for c in when.get(sub, []) or []:
            out.extend(condition_keys(c))
    return out


def matched_condition_keys(when, ctx: dict) -> list[str]:
    """Flag names of the clauses that actually matched ``when`` under ``ctx``.

    Only the flags that held are consumed (E-581): an ``any`` branch that matched
    one clause must not clear a flag named only by an unmatched sibling clause,
    or a flag set for a later stage would vanish when an unrelated alternative
    fired. Keys are returned in declaration order without duplicates.
    """
    if not isinstance(when, dict) or when in (None, {}):
        return []
    if "key" in when:
        return [str(when["key"])] if evaluate_when(when, ctx) else []
    if "all" in when:
        clauses = when.get("all") or []
        if not all(evaluate_when(c, ctx) for c in clauses):
            return []
        out: list[str] = []
        for clause in clauses:
            for key in matched_condition_keys(clause, ctx):
                if key not in out:
                    out.append(key)
        return out
    if "any" in when:
        out = []
        for clause in when.get("any") or []:
            if not evaluate_when(clause, ctx):
                continue
            for key in matched_condition_keys(clause, ctx):
                if key not in out:
                    out.append(key)
        return out
    return []


def declared_flag_keys(spec: dict) -> list[str]:
    """Every branch flag a spec's conditional edges can read, sorted."""
    out: list[str] = []
    for stage in (spec or {}).get("stages", []) or []:
        if not isinstance(stage, dict):
            continue
        for edge in stage.get("next", []) or []:
            if not isinstance(edge, dict):
                continue
            for key in condition_keys(edge.get("when")):
                if key not in out:
                    out.append(key)
    return sorted(out)


def _collect_flag_values(when, out: dict[str, set[str]]) -> None:
    if not isinstance(when, dict):
        return
    if "key" in when:
        key = when.get("key")
        equals = when.get("equals")
        if isinstance(key, str) and key:
            out.setdefault(key, set()).add(
                equals if isinstance(equals, str) else str(equals))
        return
    for sub in ("all", "any"):
        for clause in when.get(sub, []) or []:
            _collect_flag_values(clause, out)


def declared_flag_values(spec: dict) -> dict[str, list[str]]:
    """Every value each branch flag condition compares against, sorted."""
    out: dict[str, set[str]] = {}
    for stage in (spec or {}).get("stages", []) or []:
        if not isinstance(stage, dict):
            continue
        for edge in stage.get("next", []) or []:
            if not isinstance(edge, dict):
                continue
            _collect_flag_values(edge.get("when"), out)
    return {key: sorted(values) for key, values in out.items()}


def compute_next(spec: dict, *, current: str, completed: set[str],
                 ctx: dict) -> dict:
    """Deterministically decide where the run goes after ``current``.

    Returns one of:
        {"decision": "advance", "stage": <id>, "cleared": [keys]}
        {"decision": "end"}
        {"decision": "blocked", "reason": "<why>"}
    """
    stage = stage_by_id(spec, current)
    if stage is None:
        return {"decision": "blocked", "reason": f"unknown current stage {current!r}"}
    if stage.get("terminal") is True:
        return {"decision": "end"}
    edges = stage.get("next") or []
    for edge in edges:
        when = edge.get("when")
        if not evaluate_when(when, ctx):
            continue
        to = edge.get("to")
        if to == "end":
            return {"decision": "end"}
        if not isinstance(to, str) or not to:
            # An edge with no target is malformed, never an implicit end: only
            # an explicit `"to": "end"` finishes the run (E-559).
            continue
        return {"decision": "advance", "stage": to,
                "cleared": matched_condition_keys(when, ctx)}
    return {"decision": "blocked",
            "reason": f"no 'next' edge from '{current}' matched the current state"}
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
        spec_mod = hooks / "workflow" / "spec.py"
        spec_text = spec_mod.read_text(encoding="utf-8")
        if "E-595" not in spec_text:
            raise AssertionError("workflow spec changed; update the bench control")
        spec_mod.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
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


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _snapshot(project: pathlib.Path) -> dict[str, bytes]:
    base = project / ".metodoloji" / "workflow"
    if not base.exists():
        return {}
    return {str(path.relative_to(project)): path.read_bytes()
            for path in sorted(base.rglob("*")) if path.is_file()}


def _spec() -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"},
             "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _not_traceback(proc) -> bool:
    return "Traceback" not in proc.stderr and "Traceback" not in proc.stdout


_BAD_IDS = (([], "list"), ({"x": 1}, "object"))
_BAD_NEXTS = ((True, "true"), (1, "int"), (1.5, "float"))


def _id_payload(bad) -> dict:
    spec = _spec()
    spec["stages"][0]["id"] = bad
    return spec


def _next_payload(bad) -> dict:
    spec = _spec()
    spec["stages"][0]["next"] = bad
    return spec


def _mixed_id_payload() -> dict:
    spec = _spec()
    spec["stages"][0]["id"] = []
    spec["stages"][2]["id"] = "b"
    return spec


def _mixed_next_payload() -> dict:
    spec = _spec()
    spec["stages"][0]["next"] = True
    spec["stages"][1]["next"] = [
        {"to": "ghost"}, {"to": "done", "when": {"key": 5, "equals": "x"}}]
    return spec


def _validate_payload_via(plugin: pathlib.Path, root: pathlib.Path,
                          payloads: dict) -> tuple[int, dict]:
    code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import spec as spec_mod\n"
        "payloads = json.loads(sys.argv[2])\n"
        "out = {}\n"
        "for name, payload in payloads.items():\n"
        "    first = spec_mod.validate(payload)\n"
        "    second = spec_mod.validate(payload)\n"
        "    out[name] = {'first': first, 'second': second}\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(plugin),
         json.dumps(payloads, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    return proc.returncode, data


def _probe_non_string_stage_ids_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "first it's project")
    valid_path = _write_file(project / "valid.json",
                             json.dumps(_spec(), ensure_ascii=False))
    v_proc, v_data = _workflow_json(plugin, project, "validate",
                                    "--spec", str(valid_path))
    ok = (v_proc.returncode == 0 and v_data.get("ok") is True
          and v_data.get("stages") == ["a", "b", "c", "done"]
          and _not_traceback(v_proc))
    details = []
    for bad, label in _BAD_IDS:
        path = _write_file(project / f"bad-id-{label}.json",
                           json.dumps(_id_payload(bad), ensure_ascii=False))
        proc, data = _workflow_json(plugin, project, "validate",
                                    "--spec", str(path))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "stage[0] has a missing/malformed id" in error
                   and "'start' must name a stage" in error
                   and "unreachable from start 'a'" in error
                   and _not_traceback(proc))
        ok = ok and case_ok
        details.append(f"{label}:{proc.returncode}/{case_ok}")
    ok = ok and not (project / ".metodoloji").exists()
    return ok, (f"valid={v_proc.returncode}/ok={v_data.get('ok')} "
                f"cases={','.join(details)} wrote="
                f"{(project / '.metodoloji').exists()}")


def _probe_non_list_next_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "next shape project")
    ok = True
    details = []
    for bad, label in _BAD_NEXTS:
        path = _write_file(project / f"bad-next-{label}.json",
                           json.dumps(_next_payload(bad), ensure_ascii=False))
        proc, data = _workflow_json(plugin, project, "validate",
                                    "--spec", str(path))
        error = str(data.get("error") or "")
        case_ok = (proc.returncode == 1 and data.get("ok") is False
                   and "non-terminal stage 'a' has no 'next' edge" in error
                   and "stage 'b' is unreachable from start 'a'" in error
                   and "stage 'c' is unreachable from start 'a'" in error
                   and _not_traceback(proc))
        ok = ok and case_ok
        details.append(f"{label}:{proc.returncode}/{case_ok}")
    ok = ok and not (project / ".metodoloji").exists()
    return ok, f"cases={','.join(details)} wrote={(project / '.metodoloji').exists()}"


def _probe_create_refuses_before_writing(root):
    plugin = _plugin_for(root)
    project = _project(root, "create refusal project")
    good_path = _write_file(project / "good.json",
                            json.dumps(_spec(), ensure_ascii=False))
    created_proc, created = _workflow_json(plugin, project, "create",
                                           "--spec", str(good_path),
                                           "--slug", "healthy")
    baseline = _snapshot(project)
    ok = (created_proc.returncode == 0 and created.get("ok") is True
          and baseline)
    cases = [("id-list", _id_payload([])),
             ("id-object", _id_payload({"x": 1})),
             ("next-true", _next_payload(True)),
             ("next-int", _next_payload(1)),
             ("next-float", _next_payload(1.5))]
    details = []
    for name, payload in cases:
        path = _write_file(project / f"bad-{name}.json",
                           json.dumps(payload, ensure_ascii=False))
        needle = ("missing/malformed id" if name.startswith("id-")
                  else "has no 'next' edge")
        for suffix, extra in (("plain", ()), ("force", ("--force",))):
            proc, data = _workflow_json(plugin, project, "create",
                                        "--spec", str(path),
                                        "--slug", f"fresh-{name}", *extra)
            unchanged = _snapshot(project) == baseline
            case_ok = (proc.returncode == 1 and data.get("ok") is False
                       and needle in str(data.get("error") or "")
                       and _not_traceback(proc) and unchanged)
            ok = ok and case_ok
            details.append(f"{name}-{suffix}:{proc.returncode}/{case_ok}")
    status_proc, status = _workflow_json(plugin, project, "status",
                                         "--slug", "healthy")
    ok = ok and status_proc.returncode == 0 and status.get("ok") is True
    return ok, (f"created={created_proc.returncode} "
                f"refusals={len(details)} all_ok={all('True' in d for d in details)} "
                f"healthy_status={status_proc.returncode} "
                f"sample={details[:2]}")


def _probe_direct_validate_and_reachability(root):
    plugin = _plugin_for(root)
    project = _project(root, "direct validate project")
    payloads = {
        "id-list": _id_payload([]),
        "id-object": _id_payload({"x": 1}),
        "next-true": _next_payload(True),
        "next-int": _next_payload(1),
        "next-float": _next_payload(1.5),
        "mixed-id": _mixed_id_payload(),
        "mixed-next": _mixed_next_payload(),
        "valid": _spec(),
    }
    rc, data = _validate_payload_via(plugin, project, payloads)
    ok = rc == 0 and set(data) == set(payloads)
    if ok:
        for name in ("id-list", "id-object"):
            first = data[name].get("first") or []
            ok = ok and first == data[name].get("second")
            ok = ok and "stage[0] has a missing/malformed id" in first
        for name in ("next-true", "next-int", "next-float"):
            first = data[name].get("first") or []
            ok = ok and first == data[name].get("second")
            ok = ok and any("non-terminal stage 'a' has no 'next' edge" in p
                            for p in first)
        mixed_id = data["mixed-id"].get("first") or []
        ok = ok and mixed_id == data["mixed-id"].get("second")
        ok = ok and "duplicate stage id 'b'" in mixed_id
        ok = ok and any("requires unknown stage 'a'" in p for p in mixed_id)
        mixed_next = data["mixed-next"].get("first") or []
        ok = ok and mixed_next == data["mixed-next"].get("second")
        ok = ok and "non-terminal stage 'a' has no 'next' edge" in mixed_next
        ok = ok and any("next[0].to names unknown stage 'ghost'" in p
                        for p in mixed_next)
        ok = ok and any("next[1].when is malformed" in p for p in mixed_next)
        ok = ok and data["valid"].get("first") == []
    reach_code = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from hooks.workflow import spec as spec_mod\n"
        "payload = json.loads(sys.argv[2])\n"
        "print(json.dumps(sorted(spec_mod._reachable(payload, 'a'))))\n"
    )
    reach_proc = subprocess.run(
        [sys.executable, "-c", reach_code, str(plugin),
         json.dumps(_next_payload(True), ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        reach = json.loads(reach_proc.stdout or "[]")
    except ValueError:
        reach = []
    ok = (ok and reach_proc.returncode == 0 and reach == ["a"]
          and _not_traceback(reach_proc))
    return ok, (f"rc={rc} names={sorted(data)} reach_proc={reach_proc.returncode} "
                f"reach={reach} mixed_ok="
                f"{ok}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    bad_a = _write_file(project_a / "bad.json",
                        json.dumps(_id_payload([]), ensure_ascii=False))
    bad_b = _write_file(project_b / "bad.json",
                        json.dumps(_id_payload([]), ensure_ascii=False))
    first_proc, first = _workflow_json(plugin, project_a, "validate",
                                       "--spec", str(bad_a))
    second_proc, second = _workflow_json(plugin, project_b, "validate",
                                         "--spec", str(bad_b))
    repeat_proc, repeat = _workflow_json(plugin, project_a, "validate",
                                         "--spec", str(bad_a))
    good_a = _write_file(project_a / "good.json",
                         json.dumps(_spec(), ensure_ascii=False))
    c_proc, created = _workflow_json(plugin, project_a, "create",
                                     "--spec", str(good_a), "--slug", "healthy")
    st_proc, completed = _workflow_json(plugin, project_a, "complete",
                                        "--slug", "healthy", "--stage", "a",
                                        "--note", "tamam")
    blob = json.dumps(first, ensure_ascii=False)
    ok = (first_proc.returncode == 1 and second_proc.returncode == 1
          and first_proc.returncode == second_proc.returncode
          and first == second == repeat and repeat_proc.returncode == 1
          and first.get("ok") is False
          and "missing/malformed id" in str(first.get("error") or "")
          and str(project_a) not in blob and str(project_b) not in blob
          and c_proc.returncode == 0 and created.get("ok") is True
          and st_proc.returncode == 0 and completed.get("ok") is True
          and completed.get("current") == "b"
          and all(_not_traceback(p) for p in
                  (first_proc, second_proc, repeat_proc, c_proc, st_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={first_proc.returncode}/{second_proc.returncode} "
                f"same={first == second == repeat} "
                f"leaked={str(project_a) in blob or str(project_b) in blob} "
                f"healthy={c_proc.returncode}/{completed.get('current')} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_advisory_and_command_free_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "advisory validate project")
    good_path = _write_file(project / "good.json",
                            json.dumps(_spec(), ensure_ascii=False))
    _workflow_json(plugin, project, "create", "--spec", str(good_path),
                   "--slug", "healthy")
    bad_path = _write_file(project / "bad.json",
                           json.dumps(_next_payload(True), ensure_ascii=False))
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
    before = _snapshot(project)
    script = _script(plugin)
    command = (f"python3 {script} --project-root {shlex.quote(str(project))} "
               f"create --spec {shlex.quote(str(bad_path))} --slug bad")
    proc, data = _workflow_json(plugin, project, "create",
                                "--spec", str(bad_path), "--slug", "bad")
    unchanged = _snapshot(project) == before
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(data.get("error") or "")
    ok = (adv_proc.returncode == 0 and "WORKFLOW 'healthy' is active" in peek
          and "stage 1/4 'a' (A)" in peek
          and proc.returncode == 1 and data.get("ok") is False
          and "has no 'next' edge" in error and "`" not in error
          and _not_traceback(proc) and unchanged
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not (project / ".metodoloji" / "workflow" / "bad.state.json").exists()
          and not list(_caller(root).iterdir()))
    return ok, (f"adv_rc={adv_proc.returncode} "
                f"peek_has_healthy={'WORKFLOW \'healthy\' is active' in peek} "
                f"peek={peek[:140]!r} rc={proc.returncode} error={error!r} "
                f"unchanged={unchanged} hook_rc={hook_proc.returncode} "
                f"sys={_sys(hook_data)!r} logged={_log_path(project).is_file()}")


PROBES = (
    _probe_non_string_stage_ids_refused,
    _probe_non_list_next_refused,
    _probe_create_refuses_before_writing,
    _probe_direct_validate_and_reachability,
    _probe_deterministic_isolated,
    _probe_advisory_and_command_free_refusal,
)

PROBE_NAMES = (
    "validate --spec refuses stage ids that are lists or objects with exit 1, ok=false, malformed-id/start/unreachable problems, no traceback and no workflow directory, while a valid sibling spec validates",
    "validate --spec refuses truthy non-list next values (true, 1, 1.5) with exit 1, ok=false, missing-edge and unreachable-stage problems, no traceback and no workflow directory",
    "create refuses every malformed-id and non-list-next spec both without and with --force before writing state/spec/events, leaves an existing sibling run byte-identical, while a valid run creates and status reads it",
    "direct spec.validate returns deterministic problem lists without TypeError for every malformed shape and still reports mixed duplicate-id, unknown-requires, unknown-edge and malformed-when problems, while _reachable treats a truthy non-list next as no edges",
    "malformed-shape refusals are deterministic and isolated across sibling roots with spaces and apostrophes, leak no project paths and leave caller cwds empty while a healthy sibling run advances",
    "the workflow advisory stays fail-open describing a healthy sibling while malformed-spec validation refusal is traceback-free, command-free, writes no bad run, and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e595-validate-shape-"))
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
    print("workflow_validate_shape_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
