#!/usr/bin/env python3
"""bench_workflow_newline_id_guard — do trailing-newline ids slip past validation?

    python3 scripts/bench/bench_workflow_newline_id_guard.py --samples docs/experiments/E-598/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_newline_id_guard.py --broken   # rule-7 control

Probes:
  1. spec validation rejects trailing-newline ids in the spec id, a stage id, start and an edge target while valid_id refuses a newline builtin id
  2. CLI validate and create refuse newline-id specs without tracebacks or state writes while a valid sibling run still creates on the same root
  3. validate and create refuse a trailing-newline `--builtin` as a path spelling without a cannot-read-spec error or state write
  4. valid bare ids and shipped builtins still validate and create on a spaced apostrophe root
  5. newline-id refusals are deterministic and path-free across sibling roots with spaces and apostrophes while a valid sibling run is created
  6. the refused create stays command-free and traceback-free, leaves no state or events, and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-598 workflow spec module whose `$` anchor accepted a trailing newline in ids.

The metric is `workflow_newline_id_guard_accuracy`.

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


def valid_id(value) -> bool:
    """True when ``value`` is a bare workflow/builtin id, never a path spelling.

    E-597: `--builtin` is an id, not a file path; one regex owns the grammar so
    the CLI and spec validation agree on what a bare id looks like.
    """
    return isinstance(value, str) and bool(_ID_RE.match(value))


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
        st_id = st.get("id") if isinstance(st, dict) else None
        if not isinstance(st_id, str) or st_id not in id_set:
            # E-595: a non-string stage id (a list or object from authored
            # JSON) is unhashable; membership in id_set crashed validate with
            # TypeError, and so did building _reachable's id map below.
            continue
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
    by_id = {
        st.get("id"): st
        for st in (spec.get("stages") if isinstance(spec.get("stages"), list) else [])
        if isinstance(st, dict) and isinstance(st.get("id"), str)
    }
    while stack:
        sid = stack.pop()
        if not isinstance(sid, str) or sid in seen or sid not in by_id:
            continue
        if sid == blocked:
            continue
        seen.add(sid)
        nexts = by_id[sid].get("next")
        if not isinstance(nexts, list):
            # E-595: a truthy non-list `next` (true, 1, 1.5) already fails
            # validation's shape check, but _reachable still iterated it and
            # crashed validate with TypeError instead of returning problems.
            continue
        for edge in nexts:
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
        spec_module = hooks / "workflow" / "spec.py"
        text = spec_module.read_text(encoding="utf-8")
        if "E-598" not in text:
            raise AssertionError("workflow spec changed; update the bench control")
        spec_module.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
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


def _state_path(project: pathlib.Path, slug: str) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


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


def _newline_spec(kind: str) -> dict:
    spec = _spec()
    if kind == "spec_id":
        spec["id"] = "demo\n"
    elif kind == "stage_id":
        spec["stages"][0]["id"] = "a\n"
        spec["start"] = "a\n"
    elif kind == "start":
        spec["start"] = "a\n"
    elif kind == "edge_to":
        spec["stages"][0]["next"] = [{"to": "done\n"}]
        spec["stages"][-1]["id"] = "done\n"
    return spec


def _not_traceback(proc) -> bool:
    return "Traceback" not in proc.stderr and "Traceback" not in proc.stdout


def _no_runs(project: pathlib.Path) -> bool:
    base = project / ".metodoloji" / "workflow"
    if not base.exists():
        return True
    return not any(base.rglob("*.state.json"))


def _probe_validate_rejects_newline_ids(root):
    plugin = _plugin_for(root)
    probe_root = _project(root, "validate probe")
    cases = ("spec_id", "stage_id", "start", "edge_to")
    argv = [
        "import json, sys",
        "sys.path.insert(0, sys.argv[1])",
        "from hooks.workflow import spec",
        "cases = json.loads(sys.argv[2])",
        "out = {}",
        "for name, payload in cases.items():",
        "    out[name] = {'problems': spec.validate(payload), "
        "'valid_id': spec.valid_id('demo\\n'), "
        "'valid_builtin_id': spec.valid_id('methodology-chain\\n')}",
        "print(json.dumps(out))",
    ]
    payload = {name: _newline_spec(name) for name in cases}
    proc = subprocess.run(
        [sys.executable, "-c", "\n".join(argv), str(plugin),
         json.dumps(payload)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, stdin=subprocess.DEVNULL, cwd=str(_caller(root)),
        env=_env(root))
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        out = {}
    ok_all = True
    details = []
    for name in cases:
        row = out.get(name) or {}
        good = (bool(row.get("problems")) and row.get("valid_id") is False
                and row.get("valid_builtin_id") is False)
        ok_all = ok_all and good
        details.append(f"{name}:{good}")
    ok = proc.returncode == 0 and ok_all and not list(_caller(root).iterdir())
    return ok, (f"rc={proc.returncode} cases={','.join(details)} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_cli_refuses_newline_spec_and_writes_nothing(root):
    plugin = _plugin_for(root)
    project = _project(root, "first it's project")
    details = []
    ok = True
    for name in ("spec_id", "stage_id", "edge_to"):
        spec_path = _write_file(
            project / f"spec-{name}.json",
            json.dumps(_newline_spec(name), ensure_ascii=False))
        for verb, extra in (("validate", ()),
                            ("create", ("--slug", "nl"))):
            proc, data = _workflow_json(plugin, project, verb, "--spec",
                                        str(spec_path), *extra)
            error = str(data.get("error") or "")
            case_ok = (proc.returncode == 1 and data.get("ok") is False
                       and bool(error) and _not_traceback(proc))
            ok = ok and case_ok
            details.append(f"{name}:{verb}:{case_ok}")
    first_state = _state_path(project, "nl")
    ok = ok and _no_runs(project) and not first_state.exists()
    # A valid sibling run still creates on the same spaced root.
    good = _write_file(project / "good.json",
                       json.dumps(_spec(), ensure_ascii=False))
    gp, g = _workflow_json(plugin, project, "create", "--spec", str(good),
                           "--slug", "good")
    healthy = (gp.returncode == 0 and g.get("ok") is True
               and _state_path(project, "good").is_file())
    ok = ok and healthy and not list(_caller(root).iterdir())
    return ok, (f"cases={details[:6]} no_runs={_no_runs(project)} "
                f"healthy={healthy} cwd_empty={not list(_caller(root).iterdir())}")


def _probe_builtin_newline_id_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "builtin newline project")
    details = []
    ok = True
    for bad in ("methodology-chain\n", "seo-visibility\n", "nope\n"):
        for verb, extra in (("validate", ()),
                            ("create", ("--slug", "bad"))):
            proc, data = _workflow_json(plugin, project, verb, "--builtin",
                                        bad, *extra)
            error = str(data.get("error") or "")
            case_ok = (
                proc.returncode == 1 and data.get("ok") is False
                and "unknown builtin workflow" in error
                and "not a path" in error
                and "cannot read spec" not in error
                and _not_traceback(proc))
            ok = ok and case_ok
            details.append(f"{bad!r}:{verb}:{case_ok}")
    ok = ok and _no_runs(project) and not list(_caller(root).iterdir())
    return ok, (f"cases={len(details)} all_refused={ok} "
                f"sample={details[:2]} no_runs={_no_runs(project)}")


def _probe_valid_ids_and_builtins_still_work(root):
    plugin = _plugin_for(root)
    project = _project(root, "valid it's project")
    ids = ("demo", "a1", "my_flow.v2", "story-007")
    details = []
    ok = True
    for good_id in ids:
        spec = _spec()
        spec["id"] = good_id
        spec_path = _write_file(project / f"{good_id}.json",
                                json.dumps(spec, ensure_ascii=False))
        proc, data = _workflow_json(plugin, project, "validate", "--spec",
                                    str(spec_path))
        good = (proc.returncode == 0 and data.get("ok") is True
                and data.get("id") == good_id and _not_traceback(proc))
        ok = ok and good
        details.append(f"{good_id}:{good}")
    bp, b = _workflow_json(plugin, project, "create", "--builtin",
                           "seo-visibility")
    builtin_ok = (bp.returncode == 0 and b.get("ok") is True
                  and _state_path(project, "seo-visibility").is_file())
    bad_path = _write_file(project / "bad.json",
                           json.dumps(_newline_spec("spec_id"),
                                      ensure_ascii=False))
    np_, nd = _workflow_json(plugin, project, "validate", "--spec",
                             str(bad_path))
    refused = (np_.returncode == 1 and nd.get("ok") is False
               and _not_traceback(np_))
    ok = (ok and builtin_ok and refused
          and not list(_caller(root).iterdir()))
    return ok, (f"valid_ids={details} builtin={builtin_ok} "
                f"newline_refused={refused} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    bad = _newline_spec("spec_id")
    bad_path = _write_file(project_a / "bad.json",
                           json.dumps(bad, ensure_ascii=False))
    a1p, a1 = _workflow_json(plugin, project_a, "create", "--spec",
                             str(bad_path), "--slug", "x")
    a2p, a2 = _workflow_json(plugin, project_a, "create", "--spec",
                             str(bad_path), "--slug", "x")
    bp, b = _workflow_json(plugin, project_b, "create", "--builtin",
                           "methodology-chain\n", "--slug", "y")
    blob = json.dumps([a1.get("error"), a2.get("error"), b.get("error")],
                      ensure_ascii=False)
    refusals_ok = (
        a1p.returncode == 1 and a2p.returncode == 1 and bp.returncode == 1
        and a1.get("ok") is False and a2.get("ok") is False
        and b.get("ok") is False
        and a1.get("error") == a2.get("error")
        and all(_not_traceback(p) for p in (a1p, a2p, bp))
        and _no_runs(project_a) and _no_runs(project_b))
    path_free = (str(project_a) not in blob and str(project_b) not in blob
                 and str(plugin) not in blob)
    good = _write_file(project_b / "good.json",
                       json.dumps(_spec(), ensure_ascii=False))
    cp, c = _workflow_json(plugin, project_b, "create", "--spec", str(good),
                           "--slug", "good")
    sibling_ok = (cp.returncode == 0 and c.get("ok") is True
                  and _state_path(project_b, "good").is_file()
                  and _no_runs(project_a))
    ok = (refusals_ok and path_free and sibling_ok
          and not list(_caller(root).iterdir()))
    return ok, (f"refusals={refusals_ok} path_free={path_free} "
                f"sibling={sibling_ok} "
                f"cwd_empty={not list(_caller(root).iterdir())}")


def _probe_audit_and_command_free_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit newline project")
    bad = _newline_spec("stage_id")
    bad_path = _write_file(project / "bad.json",
                           json.dumps(bad, ensure_ascii=False))
    before_state = _bytes(_state_path(project, "nl"))
    proc, data = _workflow_json(plugin, project, "create", "--spec",
                                str(bad_path), "--slug", "nl")
    after_state = _bytes(_state_path(project, "nl"))
    events = project / ".metodoloji" / "workflow" / "events.jsonl"
    script = _script(plugin)
    command = (f"python3 {script} --project-root {shlex.quote(str(project))} "
               f"create --spec {shlex.quote(str(bad_path))} --slug nl")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    error = str(data.get("error") or "")
    ok = (proc.returncode == 1 and data.get("ok") is False
          and "malformed" in error and _not_traceback(proc)
          and before_state == after_state and not events.exists()
          and _no_runs(project)
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"rc={proc.returncode} error={error!r} "
                f"state_unchanged={before_state == after_state} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_validate_rejects_newline_ids,
    _probe_cli_refuses_newline_spec_and_writes_nothing,
    _probe_builtin_newline_id_refused,
    _probe_valid_ids_and_builtins_still_work,
    _probe_deterministic_isolated,
    _probe_audit_and_command_free_refusal,
)

PROBE_NAMES = (
    "spec validation rejects trailing-newline ids in the spec id, a stage id, start and an edge target while valid_id refuses a newline builtin id",
    "CLI validate and create refuse newline-id specs without tracebacks or state writes while a valid sibling run still creates on the same root",
    "validate and create refuse a trailing-newline --builtin as a path spelling without a cannot-read-spec error or state write",
    "valid bare ids and shipped builtins still validate and create on a spaced apostrophe root",
    "newline-id refusals are deterministic and path-free across sibling roots with spaces and apostrophes while a valid sibling run is created",
    "the refused create stays command-free and traceback-free, leaves no state or events, and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e598-newline-id-"))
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
    print("workflow_newline_id_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
