#!/usr/bin/env python3
"""bench_workflow_unicode_surrogate_guard — do lone Unicode surrogates in workflow JSON crash the kernel?

    python3 scripts/bench/bench_workflow_unicode_surrogate_guard.py --samples docs/experiments/E-594/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_unicode_surrogate_guard.py --broken   # rule-7 control

Probes:
  1. authored specs whose strings carry a lone Unicode surrogate are refused by validate/create with an ASCII diagnostic and JSON exit 1 before any workflow directory or file is written
  2. saved specs with a lone surrogate in title, stage title, artifact, evidence path, contains, command argv or an extra field are unresolvable: status/next/list/history degrade while complete (with and without --force) and flag refuse naming the missing spec with state unchanged
  3. a surrogate-bearing slug spec snapshot falls back to a valid in-root `spec_file`; when both sources carry a surrogate the spec is `{}` and surfaces still degrade without tracebacks
  4. state files with a lone surrogate in history, flags, blocked, current, witness path or an extra field are marked corrupt by `list` and every read/mutation/create refuses naming the corrupt file with unchanged bytes
  5. astral surrogate-pair and Turkish strings remain valid and complete in one sibling root while surrogate specs are deterministic, isolated and path-free in another, with empty caller cwds
  6. the session advisory stays fail-open and still describes a healthy sibling beside a surrogate run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call

`--broken` copies the plugin and restores the pre-E-594 workflow spec and store without the surrogate guards.

The metric is `workflow_surrogate_guard_accuracy`.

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
import math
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

def _witness_shape_error(witness: dict) -> str:
    """Describe a malformed inner field of a recorded evidence witness (E-592)."""
    if "kind" in witness and not isinstance(witness["kind"], str):
        return "'kind' must be a string"
    if "path" in witness and not isinstance(witness["path"], str):
        return "'path' must be a string"
    if "contains" in witness and not (
            isinstance(witness["contains"], list)
            and all(isinstance(t, str) for t in witness["contains"])):
        return "'contains' must be a list of strings"
    if "argv" in witness and not (
            isinstance(witness["argv"], list)
            and all(isinstance(a, str) for a in witness["argv"])):
        return "'argv' must be a list of strings"
    for key in ("min", "rc"):
        if key in witness and (isinstance(witness[key], bool)
                               or not isinstance(witness[key], int)):
            return f"'{key}' must be an integer"
    if "code_state" in witness:
        code_state = witness["code_state"]
        if code_state is not None and not isinstance(code_state, str):
            return "'code_state' must be a string or null"
    if "forced" in witness and not isinstance(witness["forced"], bool):
        return "'forced' must be a boolean"
    if "forced_detail" in witness and not isinstance(witness["forced_detail"], str):
        return "'forced_detail' must be a string"
    if "ts" in witness and (isinstance(witness["ts"], bool)
                            or not isinstance(witness["ts"], (int, float))):
        return "'ts' must be a number"
    return ""


def state_shape_error(data) -> str:
    """Return a description when a parsed state object has malformed fields.

    E-588: E-585 made a non-object state corrupt, but a valid state OBJECT with
    wrong field types (`completed: 5`, `flags: "x"`, `history: null`,
    `evidence: "x"`, `current: 5`, non-object witnesses) reached the engine and
    crashed list/status/next/complete/flag/block/resume/history/advisory with
    TypeError/AttributeError/ValueError. Missing fields stay valid (partial
    states are written by tests and older trees); only a present field of the
    wrong shape makes the state corrupt.
    """
    if not isinstance(data, dict):
        return "state is not an object"
    if "completed" in data and not (
            isinstance(data["completed"], list)
            and all(isinstance(v, str) for v in data["completed"])):
        return "'completed' must be a list of stage ids"
    if "flags" in data and not isinstance(data["flags"], dict):
        return "'flags' must be an object"
    if "history" in data and not (
            isinstance(data["history"], list)
            and all(isinstance(v, str) for v in data["history"])):
        return "'history' must be a list of strings"
    if "evidence" in data:
        evidence = data["evidence"]
        if not isinstance(evidence, dict):
            return "'evidence' must be an object"
        for stage_id, witness in evidence.items():
            if not isinstance(witness, dict):
                return (f"evidence witness for {stage_id!r} must be an object")
            # E-592: a witness object with wrong inner field types (`argv: 5`,
            # `contains: 5`, a list path, ...) passed E-588's object check and
            # crashed status/next/list/complete/advisory in evidence.classify
            # with TypeError. A present malformed witness field makes the state
            # corrupt; absent fields stay valid for witnesses written by older
            # trees.
            problem = _witness_shape_error(witness)
            if problem:
                return f"evidence witness for {stage_id!r}: {problem}"
    current = data.get("current")
    if current is not None and not isinstance(current, str):
        return "'current' must be a string or null"
    if "status" in data and not isinstance(data["status"], str):
        return "'status' must be a string"
    blocked = data.get("blocked")
    if blocked is not None and not isinstance(blocked, dict):
        return "'blocked' must be an object or null"
    spec_file = data.get("spec_file")
    if spec_file is not None and not isinstance(spec_file, str):
        return "'spec_file' must be a string"
    if "slug" in data and not isinstance(data["slug"], str):
        return "'slug' must be a string"
    return ""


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
    return data if isinstance(data, dict) and not state_shape_error(data) else {}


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
    if not isinstance(data, dict) or state_shape_error(data):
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
            shape_problem = state_shape_error(current)
            if shape_problem:
                raise WorkflowStoreError(
                    f"workflow state is corrupt ({shape_problem}); refusing to "
                    f"overwrite {target}"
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
        shape_problem = state_shape_error(state)
        if shape_problem:
            raise WorkflowStoreError(
                f"workflow state to write is corrupt ({shape_problem}); refusing "
                f"to persist {target}"
            )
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


def _expand_usable_spec(raw, project_root: str, slug: str) -> dict | None:
    """Return the expanded spec when ``raw`` has a workflow shape, else None.

    E-587: unreadable JSON already degraded to the unresolvable-spec path
    (`{}`), but valid JSON that is not an object — or an object whose
    stages/evidence/next/requires have the wrong shape — reached
    ``spec.expand`` and crashed every read and mutation surface with
    AttributeError or TypeError. Such a spec is unresolvable, exactly like an
    undecodable file: None lets ``load_spec`` try its next candidate and end at
    `{}` (the existing "spec missing" path from E-062), never a traceback.
    """
    if not isinstance(raw, dict):
        return None
    stages = raw.get("stages")
    if stages is not None:
        if not isinstance(stages, list):
            return None
        for stage in stages:
            if not isinstance(stage, dict):
                return None
            evidence = stage.get("evidence")
            if evidence is not None:
                if not isinstance(evidence, dict):
                    return None
                contains = evidence.get("contains")
                if contains is not None and not (
                        isinstance(contains, list)
                        and all(isinstance(t, str) for t in contains)):
                    return None
                argv = evidence.get("argv")
                if argv is not None and not (
                        isinstance(argv, list)
                        and all(isinstance(a, str) for a in argv)):
                    return None
                # E-593: authored specs already refuse a NUL byte in any argv
                # entry (E-580), but a saved spec edited on disk could still
                # carry one; subprocess.run then raised ValueError ("embedded
                # null byte") out of complete instead of degrading to the
                # missing-spec path every other unresolvable spec takes.
                if isinstance(argv, list) and any("\x00" in a for a in argv):
                    return None
                for key in ("min", "rc", "timeout"):
                    if key in evidence and (
                            isinstance(evidence[key], bool)
                            or not isinstance(evidence[key], int)):
                        return None
                if "retry_delay" in evidence:
                    delay = evidence["retry_delay"]
                    if (isinstance(delay, bool)
                            or not isinstance(delay, (int, float))
                            or delay < 0
                            or (isinstance(delay, float)
                                and not math.isfinite(delay))):
                        return None
            nxt = stage.get("next")
            if nxt is not None:
                if not isinstance(nxt, list):
                    return None
                if any(not isinstance(edge, dict) for edge in nxt):
                    return None
                # E-589: E-587 checked only that an edge is an object, so a
                # malformed `when` (`{"all": 5}`, a list key) still reached
                # evaluate_when/condition_keys and crashed next/complete/flag.
                for edge in nxt:
                    when = edge.get("when")
                    if when is not None and not spec_mod._valid_when(when):
                        return None
            requires = stage.get("requires")
            if requires is not None and not isinstance(requires, list):
                return None
    return spec_mod.expand(raw, project_root=project_root, slug=slug)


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
    outside the project is ever read. A non-object or malformed JSON spec is
    unresolvable too (E-587), never a crash.
    """
    base = paths(project_root)["specs"]
    root_real = root_of(project_root)
    for candidate in (os.path.join(base, f"{safe_slug(slug)}.json"),):
        if outside(root_real, candidate):
            continue
        try:
            with open(candidate, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        expanded = _expand_usable_spec(raw, project_root, slug)
        if expanded is not None:
            return expanded
    state = read_state(project_root, slug)
    spec_file = state.get("spec_file")
    if spec_file and not outside(root_real, str(spec_file)):
        try:
            with open(spec_file, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            raw = None
        if raw is not None:
            expanded = _expand_usable_spec(raw, project_root, slug)
            if expanded is not None:
                return expanded
    return {}


def read_events(project_root: str, slug: str | None = None, limit: int = 100) -> list[dict]:
    try:
        with open(paths(project_root)["events"], encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    out: list[dict] = []
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        # E-591: an event log line holding valid JSON that is not an object
        # (`[]`, `null`, `"text"`, `42`, `true`) reached `ev.get` for slug
        # filters and crashed with AttributeError; without a filter it leaked a
        # non-dict into the list[dict] result. Skip it like a malformed line,
        # and bound `limit` over the surviving events so trailing junk cannot
        # hide a real event.
        if not isinstance(ev, dict):
            continue
        if slug and canonical_run_slug(str(ev.get("slug", ""))) != canonical_run_slug(str(slug)):
            continue
        out.append(ev)
    return out[-max(1, limit):]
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
        store_mod = hooks / "workflow" / "store.py"
        spec_text = spec_mod.read_text(encoding="utf-8")
        store_text = store_mod.read_text(encoding="utf-8")
        if "def surrogate_problem" not in spec_text:
            raise AssertionError("workflow spec changed; update the bench control")
        if "spec_mod.surrogate_problem(raw)" not in store_text:
            raise AssertionError("workflow store changed; update the bench control")
        spec_mod.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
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


def _branch_spec() -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _when_payload(when) -> str:
    payload = _branch_spec()
    payload["stages"][0]["next"][0]["when"] = when
    return json.dumps(payload, ensure_ascii=False)


_LONE = chr(0xD800)
_SPEC_FIELDS = (
    "title", "stage-title", "artifact", "evidence-path", "contains",
    "argv", "unknown-extra",
)
_STATE_FIELDS = (
    "history", "flags", "blocked", "current", "witness-path",
    "unknown-extra",
)


def _surrogate_spec_payload(field: str) -> str:
    payload = _spec()
    if field == "title":
        payload["title"] = "Demo" + _LONE
    elif field == "stage-title":
        payload["stages"][0]["title"] = "A" + _LONE
    elif field == "artifact":
        payload["artifact"] = "log" + _LONE + ".md"
    elif field == "evidence-path":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log" + _LONE + ".md",
            "contains": ["A"], "min": 1}
    elif field == "contains":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log.md",
            "contains": ["A" + _LONE], "min": 1}
    elif field == "argv":
        payload["stages"][0]["evidence"] = {
            "kind": "command", "argv": ["true", "a" + _LONE]}
    else:
        payload["extra"] = "x" + _LONE
    return json.dumps(payload, ensure_ascii=True)


def _astral_spec_payload() -> str:
    payload = {
        "id": "demo",
        "title": "Çalışma 😀",
        "start": "a",
        "stages": [
            {"id": "a", "title": "Şğüıöç 😀",
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Bitti ✅", "terminal": True},
        ],
    }
    # ensure_ascii=True writes the astral emoji as a surrogate pair; the JSON
    # decoder combines it into one valid scalar value.
    return json.dumps(payload, ensure_ascii=True)


def _poison_state(project: pathlib.Path, slug: str, field: str) -> pathlib.Path:
    path = project / ".metodoloji" / "workflow" / f"{slug}.state.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if field == "history":
        data["history"] = ["1|a|start|note" + _LONE]
    elif field == "flags":
        data["flags"] = {"redo": "x" + _LONE}
    elif field == "blocked":
        data["status"] = "blocked"
        data["blocked"] = {"stage": "a", "reason": "why" + _LONE, "ts": 1.0}
    elif field == "current":
        data["current"] = "a" + _LONE
    elif field == "witness-path":
        data["completed"] = ["a"]
        data["current"] = "done"
        data["evidence"] = {"a": {
            "kind": "artifact", "path": "log" + _LONE + ".md",
            "contains": ["A1"], "min": 1}}
    else:
        data["extra"] = "x" + _LONE
    path.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")
    return path


def _probe_authored_spec_surrogates_refused(root):
    plugin = _plugin_for(root)
    project = _project(root, "authored surrogate project")
    failures = []
    for field in _SPEC_FIELDS:
        spec_path = _write_file(project / f"spec-{field}.json",
                                _surrogate_spec_payload(field))
        v_proc, v_data = _workflow_json(plugin, project, "validate",
                                        "--spec", str(spec_path))
        c_proc, c_data = _workflow_json(plugin, project, "create",
                                        "--spec", str(spec_path),
                                        "--slug", "x")
        validate_ok = (v_proc.returncode == 1 and v_data.get("ok") is False
                       and "unpaired Unicode surrogate" in str(v_data.get("error") or "")
                       and _not_traceback(v_proc))
        create_ok = (c_proc.returncode == 1 and c_data.get("ok") is False
                     and "unpaired Unicode surrogate" in str(c_data.get("error") or "")
                     and _not_traceback(c_proc))
        if not (validate_ok and create_ok):
            failures.append(field)
    workflow_base = project / ".metodoloji" / "workflow"
    ok = (not failures and not workflow_base.exists()
          and not list(_caller(root).iterdir()))
    return ok, f"fields={len(_SPEC_FIELDS)} failures={failures!r} wrote={workflow_base.exists()}"


def _probe_saved_spec_surrogates_degrade(root):
    plugin = _plugin_for(root)
    project = _project(root, "surrogate saved spec project")
    _create(plugin, project, "demo")
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    before = _bytes(state_path)
    failures = []
    for field in _SPEC_FIELDS:
        _write_file(_spec_path(project, "demo"),
                    _surrogate_spec_payload(field))
        s_proc, s_data = _workflow_json(plugin, project, "status", "--slug", "demo")
        n_proc, n_data = _workflow_json(plugin, project, "next", "--slug", "demo")
        l_proc, l_data = _workflow_json(plugin, project, "list")
        h_proc, h_data = _workflow_json(plugin, project, "history", "--slug", "demo")
        c_proc, c_data = _workflow_json(plugin, project, "complete", "--slug",
                                        "demo", "--stage", "a", "--force")
        p_proc, p_data = _workflow_json(plugin, project, "complete", "--slug",
                                        "demo", "--stage", "a")
        f_proc, f_data = _workflow_json(plugin, project, "flag", "--slug", "demo",
                                        "--key", "k", "--value", "v")
        reading_ok = (s_proc.returncode == 0 and s_data.get("ok") is True
                      and s_data.get("total_stages") == 0
                      and s_data.get("stage") is None
                      and n_proc.returncode == 0 and n_data.get("ok") is True
                      and (n_data.get("after") or {}).get("decision") == "blocked"
                      and l_proc.returncode == 0 and l_data.get("ok") is True
                      and h_proc.returncode == 0 and h_data.get("ok") is True
                      and bool(h_data.get("history")))
        refusing_ok = all(
            proc.returncode == 1 and data.get("ok") is False
            and "spec for 'demo' is missing" in str(data.get("error") or "")
            for proc, data in ((c_proc, c_data), (p_proc, p_data),
                               (f_proc, f_data)))
        no_tb = all(_not_traceback(p) for p in
                    (s_proc, n_proc, l_proc, h_proc, c_proc, p_proc, f_proc))
        if not (reading_ok and refusing_ok and no_tb):
            failures.append(field)
    ok = (not failures and _bytes(state_path) == before
          and not list(_caller(root).iterdir()))
    return ok, (f"fields={len(_SPEC_FIELDS)} failures={failures!r} "
                f"unchanged={_bytes(state_path) == before}")


def _probe_fallback_and_both_sources_malformed(root):
    plugin = _plugin_for(root)
    project = _project(root, "fallback surrogate project")
    _create(plugin, project, "demo")
    state_path = project / ".metodoloji" / "workflow" / "demo.state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = _write_file(project / "fallback.json",
                           json.dumps(_spec(), ensure_ascii=False))
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    _write_file(_spec_path(project, "demo"),
                _surrogate_spec_payload("stage-title"))
    fb_proc, fb = _workflow_json(plugin, project, "status", "--slug", "demo")
    _write_file(fallback, _surrogate_spec_payload("argv"))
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


def _probe_state_surrogates_corrupt(root):
    plugin = _plugin_for(root)
    failures = []
    for index, field in enumerate(_STATE_FIELDS):
        project = _project(root, f"state surrogate project {index}")
        _create(plugin, project, "bad")
        state_path = _poison_state(project, "bad", field)
        before = _bytes(state_path)
        l_proc, l_data = _workflow_json(plugin, project, "list")
        rows = {r.get("slug"): r for r in (l_data.get("runs") or [])}
        row_ok = (l_proc.returncode == 0 and l_data.get("ok") is True
                  and (rows.get("bad") or {}).get("corrupt") is True
                  and _not_traceback(l_proc))
        refusals = []
        for argv in (("status", "--slug", "bad"),
                     ("history", "--slug", "bad"),
                     ("resume", "--slug", "bad"),
                     ("complete", "--slug", "bad", "--stage", "a", "--force"),
                     ("create", "--spec", str(project / "spec-bad.json"),
                      "--slug", "bad", "--force")):
            proc, data = _workflow_json(plugin, project, *argv)
            refusals.append(
                proc.returncode == 1 and data.get("ok") is False
                and "corrupt" in str(data.get("error") or "")
                and "bad.state.json" in str(data.get("error") or "")
                and _not_traceback(proc))
        if not (row_ok and all(refusals) and _bytes(state_path) == before):
            failures.append(field)
    ok = not failures and not list(_caller(root).iterdir())
    return ok, f"fields={len(_STATE_FIELDS)} failures={failures!r}"


def _probe_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    good_spec = _write_file(project_a / "good.json", _astral_spec_payload())
    v_proc, v_data = _workflow_json(plugin, project_a, "validate",
                                    "--spec", str(good_spec))
    a_proc, a = _workflow_json(plugin, project_a, "create", "--spec",
                               str(good_spec), "--slug", "healthy-a")
    comp_a, ca = _workflow_json(plugin, project_a, "complete", "--slug",
                                "healthy-a", "--stage", "a", "--note", "tamam")
    _create(plugin, project_b, "bad")
    _write_file(_spec_path(project_b, "bad"),
                _surrogate_spec_payload("stage-title"))
    first_proc, first = _workflow_json(plugin, project_b, "status", "--slug", "bad")
    second_proc, second = _workflow_json(plugin, project_b, "status", "--slug", "bad")
    mal_proc, mal = _workflow_json(plugin, project_b, "complete", "--slug", "bad",
                                   "--stage", "a", "--force")
    error = str(mal.get("error") or "")
    ok = (v_proc.returncode == 0 and v_data.get("ok") is True
          and a_proc.returncode == 0 and a.get("ok") is True
          and comp_a.returncode == 0 and ca.get("ok") is True
          and ca.get("status") == "completed"
          and first_proc.returncode == 0 and second_proc.returncode == 0
          and first == second and first.get("ok") is True
          and first.get("total_stages") == 0
          and str(project_a) not in json.dumps(first)
          and str(project_b) not in json.dumps(first)
          and mal_proc.returncode == 1 and mal.get("ok") is False
          and error == "spec for 'bad' is missing — cannot advance"
          and str(project_a) not in error and str(project_b) not in error
          and all(_not_traceback(p) for p in
                  (v_proc, a_proc, comp_a, first_proc, second_proc, mal_proc))
          and not list(_caller(root).iterdir()))
    return ok, (f"healthy={comp_a.returncode}/{ca.get('status')} "
                f"deterministic={first == second} "
                f"malformed={mal_proc.returncode}/{error!r}")


def _probe_advisory_and_command_free_refusal(root):
    plugin = _plugin_for(root)
    project = _project(root, "advisory surrogate project")
    _create(plugin, project, "bad")
    _write_file(_spec_path(project, "bad"),
                _surrogate_spec_payload("argv"))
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
          and hook_proc.returncode == 0 and _sys(hook_data) == ""
          and "workflow" not in str(hso.get("additionalContext") or "").lower()
          and _log_path(project).is_file()
          and not list(_caller(root).iterdir()))
    return ok, (f"adv_rc={adv_proc.returncode} peek_has_bad="
                f"{'WORKFLOW \'bad\' is active' in peek} peek={peek[:160]!r} "
                f"rc={proc.returncode} error={error!r} "
                f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                f"logged={_log_path(project).is_file()}")


PROBES = (
    _probe_authored_spec_surrogates_refused,
    _probe_saved_spec_surrogates_degrade,
    _probe_fallback_and_both_sources_malformed,
    _probe_state_surrogates_corrupt,
    _probe_deterministic_isolated,
    _probe_advisory_and_command_free_refusal,
)

PROBE_NAMES = (
    "authored specs whose strings carry a lone Unicode surrogate are refused by validate/create with an ASCII diagnostic and JSON exit 1 before any workflow directory or file is written",
    "saved specs with a lone surrogate in title, stage title, artifact, evidence path, contains, command argv or an extra field are unresolvable: status/next/list/history degrade while complete (with and without --force) and flag refuse naming the missing spec with state unchanged",
    "a surrogate-bearing slug spec snapshot falls back to a valid in-root spec_file; when both sources carry a surrogate the spec is {} and surfaces still degrade without tracebacks",
    "state files with a lone surrogate in history, flags, blocked, current, witness path or an extra field are marked corrupt by list and every read/mutation/create refuses naming the corrupt file with unchanged bytes",
    "astral surrogate-pair and Turkish strings remain valid and complete in one sibling root while surrogate specs are deterministic, isolated and path-free in another, with empty caller cwds",
    "the session advisory stays fail-open and still describes a healthy sibling beside a surrogate run; CLI refusal on the malformed run is traceback-free, command-free and the audit hook stays silent while logging the call",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e594-unicode-surrogate-"))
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
    print("workflow_surrogate_guard_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
