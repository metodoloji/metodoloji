#!/usr/bin/env python3
"""bench_workflow_contains_bound — is every declared contains token enforced?

    python3 scripts/bench/bench_workflow_contains_bound.py --samples docs/experiments/E-578/raw/samples.jsonl
    python3 scripts/bench/bench_workflow_contains_bound.py --broken   # rule-7 control

Probes:
  1. `validate --spec` refuses a spec declaring 33 contains tokens with exit 1, ok=false, the token count and the 32-token cap named, while a 32-token spec validates
  2. `create --spec` refuses a 33-token spec before writing any run state or spec snapshot, while a 32-token spec creates
  3. the audit hook stays silent on the human channel for a refused 33-token create and writes no state
  4. completion enforces every one of the 32 declared tokens at the bound (missing the last token refuses with state and events unchanged, all 32 present completes) while a 33-token spec is refused
  5. existing contains shape checks (non-list, non-string, empty token) and missing/corrupt-run refusals stay intact, and a 34-token list is refused by count
  6. token-bound refusals are rooted, deterministic per project, isolated across sibling roots with different token counts, and leave caller cwds empty

`--broken` copies the plugin and restores the pre-E-578 workflow spec and evidence modules without the contains-token bound check.

The metric is `workflow_contains_token_bound_accuracy`.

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
    """
    repo = str(pathlib.Path(__file__).resolve().parents[2])
    values = {
        "{python}": sys.executable,
        "{project-root}": str(project_root),
        "{metodoloji-root}": repo,
        "{slug}": str(slug),
    }

    def fill(text: str) -> str:
        out = str(text)
        for key, value in values.items():
            out = out.replace(key, value)
        return out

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
                    min_val = ev.get("min", 1)
                    if isinstance(min_val, bool) or not isinstance(min_val, int):
                        problems.append(
                            f"stage '{st_id}': evidence.min must be an integer")
                    elif min_val < 1:
                        problems.append(
                            f"stage '{st_id}': evidence.min must be >= 1 (got {min_val})")
                if kind == "command":
                    argv = ev.get("argv")
                    if not (isinstance(argv, list) and argv
                            and all(isinstance(a, str) and a for a in argv)):
                        problems.append(
                            f"stage '{st_id}': evidence.argv must be a non-empty list of strings")
                    elif not argv[0].strip():
                        problems.append(
                            f"stage '{st_id}': evidence.argv[0] must name the "
                            f"command to run (got {argv[0]!r})")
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
                "cleared": condition_keys(when)}
    return {"decision": "blocked",
            "reason": f"no 'next' edge from '{current}' matched the current state"}
'''

_OLD_EVIDENCE_SOURCE = r'''"""Evidence witnesses — derive, never trust, whether a completed stage's proof
still holds.

The workflow kernel checks a stage's evidence exactly ONCE, at `complete`
time. After that the run's state says `completed` and `next` keeps computing
forward, so a foundation the workspace has moved past — the artifact deleted,
the declared token removed, the glob match gone — is still delivered as
satisfied work. That is the same failure E-052/E-053 closed on the board plane
("yesterday's decision is still in the handoff file, and the agent obeys it
after the code has already moved on"), one plane over: the plan marked it as
F-13 and did not own it.

Design rules (E-056, carrying E-053's doctrine onto this plane):

1. **A completion carries a witness.** When an `artifact` stage completes, the
   predicate that satisfied it (`path`, `contains`, `min`) is recorded in the
   run's state. That is the claim the completion makes.
2. **Freshness is derived, never stored.** Nothing in state says "still
   satisfied"; :func:`verify` recomputes the answer from the artifact on disk
   every time a read surface asks.
3. **Three-valued verdict** — ``CURRENT | STALE | UNKNOWN``. A stage that
   completed before witnesses existed reads UNKNOWN, never a silent CURRENT; an
   artifact that exists but cannot be read is UNKNOWN, not a false STALE.
4. **Predicate-sensitive, not digest-sensitive.** The claim is "this artifact
   carries the declared tokens", so an edit that keeps them stays CURRENT. A
   digest-only design would call every later edit stale — noise, not signal —
   which is why the bench's paired false-alarm control rejects it.
5. **Only re-derivable claims are classified, and everything else says so.**
   ``note`` evidence is a statement, not a claim about the workspace, so it
   carries no verdict. ``command`` evidence ("this argv exited 0") cannot be
   re-derived by looking, which is why leaving it UNCLASSIFIED was the wrong
   answer: silence delivered a green suite as satisfied forever (E-063). It is
   classified now, by comparison against the code state it was run in (rule 9).
6. **Fail-open on the read path.** Nothing here raises: a missing witness, a
   missing spec stage or an unreadable artifact degrades to a named verdict.
7. **The re-derivation read is BOUNDED (E-058).** This plane runs on the
   session edge (the advisory is computed at SessionStart), so the read side
   refuses to pay for an artifact it cannot afford to re-derive: past
   :data:`MAX_ARTIFACT_BYTES` per candidate or :data:`MAX_CANDIDATES` glob
   matches, the answer is UNKNOWN with the reason — the same doctrine as
   ``[freshness] max_digest_files`` on the board plane (E-053 §5.5). A POSITIVE
   answer stays exact (a match found inside the bound really is a match); only
   the negative side degrades, so the bound can never invent a STALE. The
   COMPLETION path is deliberately unbounded: accepting a stage reads the
   artifact the operator just produced, once.
8. **The read never leaves the project root (E-060).** A run's evidence is a
   claim about ITS OWN project, so an `artifact` path that resolves outside
   :func:`root_of` — a `..` traversal, an absolute path, a symlink out — is not
   re-derived at all: the read surfaces answer UNKNOWN ("outside the project
   root") and the completion path refuses, naming the cause. Containment lives
   HERE, in the one matcher, for the same reason the matcher itself is shared
   (E-056): a second check in spec validation or in each caller would be a
   second opinion on the same predicate, and a witness already stored — written
   by an older tree, or edited by hand — would still be read by whoever did not
   think to duplicate it. Refusing the WRITE is the completion path's job (it is
   a gate); reporting "cannot establish" is the READ path's job (it is a view),
   so the two surfaces keep the asymmetry E-058 gave them.
9. **A command completion is dated to a code state (E-064).** ``command``
   evidence is the one claim this plane cannot re-derive by looking, and until
   E-063 the plane answered that by silence: a completed stage whose proof was
   a green suite read exactly like one that passed against the current code.
   Now the completion records the TRACKED code state the command ran in, and a
   read compares it: unchanged answers CURRENT ("recorded against this code
   state"), moved answers UNKNOWN naming both states, and a project that cannot
   be dated at all (no git, no commit yet, git unavailable) answers UNKNOWN with
   the reason. It never answers STALE — a command's outcome is not falsified by
   a look — so the dating never blocks an advance. The probe is ONE bounded call
   per read pass (:class:`CodeStateProbe`), because the inventory classifies
   every run and an inventory must not cost a subprocess per run; it is lazy, so
   a project whose completions are all artifact evidence pays nothing. Only
   TRACKED files are inside the fingerprint, which the verdict's wording says.
"""

from __future__ import annotations

import glob as globmod
import hashlib
import os
import pathlib
import subprocess
import time

from . import spec as spec_mod
# Containment lives in ONE module both planes call (E-062). `root_of` is
# re-exported because this module's rule 8 documents it as the boundary of the
# evidence read.
from .paths import outside as _outside  # noqa: F401  (used below)
from .paths import root_of  # noqa: F401  (documented re-export)

CURRENT = "CURRENT"
STALE = "STALE"
UNKNOWN = "UNKNOWN"

ARTIFACT = "artifact"
COMMAND = "command"

_GLOB_CHARS = ("*", "?", "[")
# One bounded probe of the code state per read pass (rule 9). A `git status` on a
# large work tree is not free and this plane runs on the session edge, so the
# probe has a timeout and a failure (no git, no repository, an old git without
# `--porcelain=v2`) answers "cannot establish", never a guess.
CODE_STATE_TIMEOUT = 5


class _Unset:
    """Sentinel: distinct from None, which is a real "cannot establish" answer."""


_UNSET = _Unset()
MAX_CONTAINS = 32  # bounded: a predicate is a token list, never a document

# The read budget of the RE-DERIVATION path (E-058). The completion path is
# unbounded on purpose: it reads the artifact the operator just produced, once,
# which is the price of accepting the work. Every later read (a status view, the
# computed next step, the run inventory, the SessionStart advisory) runs on this
# budget, so a spec cannot make opening a session scan a directory tree.
MAX_ARTIFACT_BYTES = 4 * 1024 * 1024
MAX_CANDIDATES = 200


def code_state(project_root: str) -> str | None:
    """A short digest of the project's TRACKED code state, or None (rule 9).

    One bounded call: `git status --porcelain=v2 --branch` reports the commit
    HEAD names AND the tracked working-tree changes, so a completion made on a
    dirty tree is dated to that dirty state rather than to a commit it never had.
    Untracked files are deliberately outside the fingerprint (a run's own
    `.metodoloji/` state is untracked, and a benchmark's scratch files should not
    make a completion look moved), which is why every verdict worded from this
    says "tracked".
    """
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v2", "--untracked-files=no", "--branch"],
            cwd=project_root or ".", capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=CODE_STATE_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    oid = ""
    changes: list[str] = []
    for line in (proc.stdout or "").splitlines():
        if line.startswith("# branch.oid "):
            oid = line.split(" ", 2)[2].strip()
        elif line.startswith("#"):
            continue
        elif line.strip():
            changes.append(line.strip())
    if not oid or oid.startswith("("):  # unborn branch: nothing to date against
        return None
    digest = hashlib.sha256("\n".join(changes).encode("utf-8")).hexdigest()[:12]
    return f"{oid[:12]}.{digest}"


class CodeStateProbe:
    """One code-state probe per read pass, shared across the runs it classifies.

    Lazy on purpose: a project whose completions are all artifact evidence never
    pays for a subprocess, and `list` (which verifies every run) pays once rather
    than once per run.
    """

    def __init__(self, project_root: str) -> None:
        self._root = project_root
        self._value: object = _UNSET

    def get(self) -> str | None:
        if isinstance(self._value, _Unset):
            self._value = code_state(self._root)
        return self._value  # type: ignore[return-value]

    # Callable so a caller can hand the probe itself to `verify`/`classify`; the
    # resolution there only needs "something that answers the code state".
    __call__ = get


def _resolve_code_state(state_now, project_root: str) -> str | None:
    """Resolve the probe argument into a value (rule 9)."""
    if isinstance(state_now, _Unset):
        return code_state(project_root)
    if callable(state_now):
        return state_now()
    return state_now


def _contains(ev: dict) -> list[str]:
    return [str(t) for t in (ev.get("contains") or [])][:MAX_CONTAINS]


def _minimum(ev: dict) -> int:
    try:
        return max(1, int(ev.get("min", 1)))
    except (TypeError, ValueError):
        return 1


def artifact_matches(project_root: str, path_pattern: str,
                     contains: list[str], minimum: int, *,
                     bounded: bool = False) -> tuple[bool | None, str]:
    """Re-apply one artifact predicate. Returns ``(ok, detail)``.

    ``ok`` is True (the predicate holds), False (it does not) or None (it
    cannot be established — an unreadable candidate, or one the read budget put
    out of reach). The third result is how UNKNOWN reaches the caller:
    "unreadable" and "unaffordable" must never be reported as "satisfied" or
    as a definite "no".

    ``bounded=True`` enforces the re-derivation budget (rule 7): at most
    :data:`MAX_CANDIDATES` candidates are scanned and no candidate past
    :data:`MAX_ARTIFACT_BYTES` is read. A match found inside the budget answers
    True exactly as before; when no match was found, anything that was skipped
    makes the answer None instead of False.

    Containment (rule 8) is applied on both sides of the glob: a DECLARED path
    that leaves the root is refused before anything is read, and a candidate
    that resolves outside it (a symlink, or a glob prefix that traverses) is
    skipped and counted, so a skipped candidate turns the negative answer into
    None exactly like the read budget does — the plane reports what it could not
    establish, never a STALE it did not verify.
    """
    raw_path = str(path_pattern or "").strip()
    if not raw_path:
        return False, "artifact evidence has no path"
    root_real = root_of(project_root)
    full_pattern = os.path.join(project_root, raw_path)
    if _outside(root_real, full_pattern):
        return None, (f"artifact path is outside the project root: {raw_path} — "
                      f"evidence may only name an artifact inside {root_real}")
    if any(ch in raw_path for ch in _GLOB_CHARS):
        matches = [p for p in globmod.glob(full_pattern, recursive=True)
                   if os.path.isfile(p)]
        if not matches:
            return False, f"artifact not found: {raw_path}"
        candidates = sorted(matches, key=lambda p: (os.path.getmtime(p), p),
                            reverse=True)
    else:
        if not os.path.isfile(full_pattern):
            return False, f"artifact not found: {raw_path}"
        candidates = [full_pattern]

    tokens = _contains({"contains": contains})
    if not tokens:
        return True, f"artifact {raw_path} ok"
    want = _minimum({"min": minimum})

    truncated = 0
    if bounded and len(candidates) > MAX_CANDIDATES:
        # Newest-first (the ordering above), so the candidates most likely to be
        # the live artifact are the ones inside the budget.
        truncated = len(candidates) - MAX_CANDIDATES
        candidates = candidates[:MAX_CANDIDATES]

    unreadable = 0
    oversized = 0
    escaped = 0
    for cand in candidates:
        if _outside(root_real, cand):
            # Symlinks and traversing glob prefixes land here. Counting them
            # keeps the negative answer honest (rule 8 + rule 7's asymmetry).
            escaped += 1
            continue
        if bounded:
            try:
                if os.path.getsize(cand) > MAX_ARTIFACT_BYTES:
                    oversized += 1
                    continue
            except OSError:
                unreadable += 1
                continue
        try:
            text = pathlib.Path(cand).read_text(encoding="utf-8", errors="replace")
        except OSError:
            unreadable += 1
            continue
        hits = sum(text.count(tok) for tok in tokens)
        if hits >= want:
            return True, f"artifact {os.path.basename(cand)} ok"

    # No match inside the budget. Anything skipped could still have carried the
    # evidence, so the honest answer is "cannot establish", never a false STALE.
    if truncated:
        return None, (f"artifact {raw_path}: {truncated} further match(es) past "
                      f"the {MAX_CANDIDATES}-file scan budget — the evidence "
                      f"cannot be re-derived within the read budget "
                      f"(narrow the path pattern)")
    if oversized:
        return None, (f"artifact {raw_path}: {oversized} candidate(s) exceed the "
                      f"{MAX_ARTIFACT_BYTES}-byte read budget — the evidence "
                      f"cannot be re-derived within budget (split the artifact, "
                      f"or narrow the path pattern)")
    if escaped:
        return None, (f"artifact {raw_path}: {escaped} candidate(s) are outside "
                      f"the project root {root_real} — not read (evidence may "
                      f"only name artifacts inside it)")
    if unreadable == len(candidates):
        return None, f"artifact {raw_path} cannot be read (cannot establish its evidence)"
    return False, (f"artifact {raw_path} has no candidate matching {tokens} "
                   f"(need >= {want})")


def witness_for(stage: dict, *, now: float | None = None,
                project_root: str = "") -> dict | None:
    """The witness to record when a stage completes on re-derivable evidence.

    `artifact` records the predicate that satisfied it (E-056); `command` records
    the argv, the expected exit code and the TRACKED code state it ran in (rule
    9, E-064 — the state is what makes a command's result comparable later).
    `note` still records nothing: a statement is not a claim about the workspace.
    """
    ev = (stage or {}).get("evidence") or {}
    kind = ev.get("kind")
    if kind == ARTIFACT:
        return {"kind": ARTIFACT, "path": str(ev.get("path", "")),
                "contains": _contains(ev), "min": _minimum(ev),
                "ts": time.time() if now is None else now}
    if kind == COMMAND:
        target = project_root or "."
        return {"kind": COMMAND, "argv": [str(a) for a in (ev.get("argv") or [])],
                "rc": int(ev.get("rc", 0)),
                "code_state": code_state(target),
                "ts": time.time() if now is None else now}
    return None


def classify(project_root: str, witness: dict, *,
             code_state_now: object = _UNSET) -> tuple[str, dict]:
    """Three-valued freshness of one recorded completion. Never raises.

    ``artifact`` witnesses are re-derived from the file (rules 3-8); ``command``
    witnesses are compared against the tracked code state (rule 9), which is why
    this function takes the pass's probe as an argument: resolving it here would
    make every classified stage pay a subprocess.
    """
    w = witness if isinstance(witness, dict) else {}
    if w.get("forced"):
        # E-070: `--force` accepted the stage without its evidence, so the
        # witness records what was DECLARED, not what happened. Nothing can be
        # re-derived from it — and it must not be reported as a workspace fault
        # (STALE, which also blocks the next advance) or as satisfied (CURRENT).
        # Checked before the kind split: a forced command witness has no result
        # worth comparing, and a forced artifact one has no satisfied predicate.
        why = str(w.get("forced_detail") or "the evidence was not satisfied")
        return UNKNOWN, {
            "reason": (f"completed with --force ({why}) — nothing was established, "
                       f"so nothing can be re-derived; re-complete the stage on "
                       f"real evidence to date it"),
            "path": str(w.get("path", "")), "detail": ""}
    kind = w.get("kind")
    if kind == COMMAND:
        return _classify_command(project_root, w, code_state_now)
    path = str(w.get("path", ""))
    detail: dict = {"reason": "", "path": path, "detail": ""}
    if kind != ARTIFACT or not path.strip():
        return UNKNOWN, {**detail,
                         "reason": ("no evidence witness — this stage completed "
                                    "before completions were dated (E-056)")}
    ok, message = artifact_matches(project_root, path,
                                   [str(t) for t in (w.get("contains") or [])],
                                   _minimum(w), bounded=True)
    detail["detail"] = message
    if ok is True:
        return CURRENT, {**detail,
                         "reason": "its artifact still carries the recorded evidence"}
    if ok is False:
        return STALE, {**detail, "reason": message}
    return UNKNOWN, {**detail, "reason": message}


def _classify_command(project_root: str, w: dict,
                      code_state_now: object = _UNSET) -> tuple[str, dict]:
    """A command completion compared against the code state it was run in.

    Three answers, none of them STALE: the tracked state is the recorded one
    (CURRENT), it moved (UNKNOWN, naming both states), or it cannot be
    established at all (UNKNOWN with the reason). A look cannot falsify "this
    argv exited 0", so this plane never pretends it did — and `complete` never
    refuses an advance over it.
    """
    argv = " ".join(str(a) for a in (w.get("argv") or []))[:120]
    detail: dict = {"reason": "", "path": "", "detail": f"command `{argv}` rc={w.get('rc', 0)}"}
    if "code_state" not in w:
        return UNKNOWN, {**detail,
                         "reason": ("its command was recorded before "
                                    "completions were dated to a code state "
                                    "(E-064) — re-complete the stage to date it")}
    recorded = w.get("code_state")
    if not recorded:
        return UNKNOWN, {**detail,
                         "reason": ("no code state could be established when its "
                                    "command was recorded (not a git work tree, "
                                    "no commit yet, or git unavailable) — the "
                                    "command's result cannot be re-derived")}
    now = _resolve_code_state(code_state_now, project_root)
    if now is None:
        return UNKNOWN, {**detail,
                         "reason": ("the tracked code state cannot be "
                                    "established here (not a git work tree, no "
                                    "commit yet, or git unavailable) — the "
                                    "command's result cannot be re-derived")}
    if str(recorded) == str(now):
        return CURRENT, {**detail,
                         "reason": (f"its command was recorded against this "
                                    f"tracked code state ({recorded}), which is "
                                    f"unchanged")}
    return UNKNOWN, {**detail,
                     "reason": (f"the tracked code state moved since this "
                                f"command was recorded ({recorded} -> {now}) — "
                                f"re-complete the stage to run it again")}


def verify(project_root: str, state: dict, spec: dict, *,
           code_state_now: object = _UNSET) -> dict:
    """Derived evidence health of a run's completed stages (read-only).

    Returns ``{"stages": {id: {verdict, reason, path, detail}}, "tally": {...},
    "stale": [ids], "unknown": [ids]}``. `artifact` stages are re-derived from
    the file and `command` stages are compared against the tracked code state
    (rules 3-9); a stage whose current spec switched away from both but still
    carries a witness keeps being classified, because the witness — not the spec
    — is the claim that was made. ``code_state_now`` lets one read pass share its
    probe across every run it classifies (pass a :class:`CodeStateProbe`'s bound
    `get`, or a value); omitted, the pass probes once itself.
    """
    witnesses = (state or {}).get("evidence") or {}
    out: dict[str, dict] = {}
    tally = {CURRENT: 0, STALE: 0, UNKNOWN: 0, "total": 0}
    stale: list[str] = []
    unknown: list[str] = []
    probe: object = _UNSET
    if isinstance(code_state_now, _Unset):
        probe = CodeStateProbe(project_root)
    else:
        probe = code_state_now
    for stage_id in (state or {}).get("completed", []) or []:
        witness = witnesses.get(stage_id)
        stage = spec_mod.stage_by_id(spec, stage_id) if spec else None
        spec_kind = (((stage or {}).get("evidence") or {}).get("kind"))
        if not witness and spec_kind not in (ARTIFACT, COMMAND):
            continue
        verdict, detail = classify(project_root, witness or {},
                                   code_state_now=probe)
        out[stage_id] = {"verdict": verdict, **detail}
        tally[verdict] = tally.get(verdict, 0) + 1
        tally["total"] += 1
        if verdict == STALE:
            stale.append(stage_id)
        elif verdict == UNKNOWN:
            unknown.append(stage_id)
    return {"stages": out, "tally": tally, "stale": stale, "unknown": unknown}


def foundation_of(state: dict, stage: dict) -> list[str]:
    """The completed stages an advance rests on: its declared `requires`.

    A spec that declares no `requires` for this stage makes the whole completed
    chain the foundation — a run is a chain by default, and the refusal below
    is scoped to the stages the kernel itself knows must come first.
    """
    required = [str(r) for r in (stage.get("requires") or [])]
    if required:
        return required
    return [str(s) for s in (state or {}).get("completed", []) or []]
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
        if "silently drop the rest" not in spec_text:
            raise AssertionError("workflow spec changed; update the bench control")
        spec_mod.write_text(_OLD_SPEC_SOURCE, encoding="utf-8")
        evidence_mod = hooks / "workflow" / "evidence.py"
        evidence_mod.write_text(_OLD_EVIDENCE_SOURCE, encoding="utf-8")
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


def _branch_spec(flag: str = "go", value: str = "true") -> dict:
    return {
        "id": "demo",
        "title": "Branch flag demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"key": flag, "equals": value}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _multi_value_spec() -> dict:
    return {
        "id": "multi",
        "title": "Multi value demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"any": [
                         {"key": "state", "equals": "in progress"},
                         {"key": "state", "equals": ""}]}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _linear_spec() -> dict:
    return {
        "id": "linear",
        "title": "Linear demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _create_custom(plugin: pathlib.Path, project: pathlib.Path,
                   slug: str, spec: dict):
    spec_path = _write_file(project / "spec.json",
                            json.dumps(spec, ensure_ascii=False))
    return _workflow_json(plugin, project, "create", "--spec", str(spec_path),
                          "--slug", slug)


def _state_path(project: pathlib.Path, slug: str = "demo") -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / f"{slug}.state.json"


def _events_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "workflow" / "events.jsonl"


def _log_path(project: pathlib.Path) -> pathlib.Path:
    return project / ".metodoloji" / "logs" / "hook-audit.log"


def _bytes(path: pathlib.Path) -> bytes:
    return path.read_bytes() if path.exists() else b""


def _token_spec(count: int, minimum: int | None = None) -> dict:
    tokens = [f"TOKEN{i:02d}" for i in range(count)]
    ev = {"kind": "artifact", "path": "log.md", "contains": tokens}
    if minimum is not None:
        ev["min"] = minimum
    return {
        "id": "demo",
        "title": "Contains bound demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": ev,
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _spec_file(project: pathlib.Path, name: str, spec: dict) -> pathlib.Path:
    return _write_file(project / name,
                       json.dumps(spec, ensure_ascii=False))


def _probe_validate_token_bound(root):
    plugin = _plugin_for(root)
    project = _project(root, "validate token bound project")
    spec33 = _spec_file(project, "spec33.json", _token_spec(33))
    spec32 = _spec_file(project, "spec32.json", _token_spec(32))
    bad_proc, bad = _workflow_json(
        plugin, project, "validate", "--spec", str(spec33))
    bad_error = str(bad.get("error") or "")
    good_proc, good = _workflow_json(
        plugin, project, "validate", "--spec", str(spec32))
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False
          and "stage 'a': evidence.contains has 33 tokens" in bad_error
          and "at most 32 are enforced" in bad_error
          and "silently drop the rest" in bad_error
          and good_proc.returncode == 0 and good.get("ok") is True
          and good.get("stages") == ["a", "done"]
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_rc={bad_proc.returncode} bad_error={bad_error!r} "
                f"good_rc={good_proc.returncode} good={good!r}")


def _probe_create_refuses_before_writing(root):
    plugin = _plugin_for(root)
    project = _project(root, "create token bound project")
    spec33 = _spec_file(project, "spec33.json", _token_spec(33))
    spec32 = _spec_file(project, "spec32.json", _token_spec(32, 32))
    wf_dir = project / ".metodoloji" / "workflow"
    bad_proc, bad = _workflow_json(
        plugin, project, "create", "--spec", str(spec33), "--slug", "bad")
    bad_error = str(bad.get("error") or "")
    no_state = (not list(wf_dir.glob("*.state.json"))
                if wf_dir.exists() else True)
    no_specs = not (wf_dir / "specs").exists()
    good_proc, good = _workflow_json(
        plugin, project, "create", "--spec", str(spec32), "--slug", "good")
    state_path = _state_path(project, "good")
    events_path = _events_path(project)
    _write_file(project / "log.md", " ".join(
        f"TOKEN{i:02d}" for i in range(31)) + "\n")
    before_state = state_path.read_bytes()
    before_events = _bytes(events_path)
    refused_proc, refused = _workflow_json(
        plugin, project, "complete", "--slug", "good", "--stage", "a")
    refused_evidence = str(refused.get("evidence") or "")
    state_same = state_path.read_bytes() == before_state
    events_same = _bytes(events_path) == before_events
    _write_file(project / "log.md", " ".join(
        f"TOKEN{i:02d}" for i in range(32)) + "\n")
    done_proc, done = _workflow_json(
        plugin, project, "complete", "--slug", "good", "--stage", "a")
    ok = (bad_proc.returncode == 1 and bad.get("ok") is False
          and "evidence.contains has 33 tokens" in bad_error
          and "at most 32 are enforced" in bad_error
          and no_state and no_specs
          and good_proc.returncode == 0 and good.get("ok") is True
          and refused_proc.returncode == 1 and refused.get("ok") is False
          and "has no candidate matching" in refused_evidence
          and state_same and events_same
          and done_proc.returncode == 0 and done.get("ok") is True
          and done.get("status") == "completed"
          and not list(_caller(root).iterdir()))
    return ok, (f"bad_rc={bad_proc.returncode} bad_error={bad_error!r} "
                f"no_state={no_state} no_specs={no_specs} "
                f"good_rc={good_proc.returncode} "
                f"refused_rc={refused_proc.returncode} "
                f"refused_evidence={refused_evidence[:120]!r} "
                f"state_same={state_same} events_same={events_same} "
                f"done={done_proc.returncode}/{done.get('status')}")


def _probe_audit_refused_token_list_silent(root):
    plugin = _plugin_for(root)
    project = _project(root, "audit token bound project")
    spec33 = _spec_file(project, "spec33.json", _token_spec(33))
    script = _script(plugin)
    quoted_project = shlex.quote(str(project))
    quoted_spec = shlex.quote(str(spec33))
    command = (f"python3 {script} --project-root {quoted_project} create "
               f"--spec {quoted_spec} --slug bad")
    proc, data = _workflow_json(
        plugin, project, "create", "--spec", str(spec33), "--slug", "bad")
    payload = {
        "cwd": str(project), "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": proc.stdout, "exit_code": proc.returncode},
    }
    hook_proc, hook_data = _audit(plugin, project, payload)
    hso = hook_data.get("hookSpecificOutput") or {}
    oks = (proc.returncode == 1 and data.get("ok") is False
           and not _state_path(project, "bad").exists()
           and hook_proc.returncode == 0
           and _sys(hook_data) == ""
           and "workflow" not in str(hso.get("additionalContext") or "").lower()
           and _log_path(project).is_file()
           and not list(_caller(root).iterdir()))
    return oks, (f"rc={proc.returncode} state_exists="
                 f"{_state_path(project, 'bad').exists()} "
                 f"hook_rc={hook_proc.returncode} sys={_sys(hook_data)!r} "
                 f"ctx={hso.get('additionalContext')!r} "
                 f"logged={_log_path(project).is_file()}")


def _probe_complete_enforces_bound_tokens(root):
    plugin = _plugin_for(root)
    project = _project(root, "bound completion project")
    spec32 = _spec_file(project, "spec32.json", _token_spec(32, 32))
    spec33 = _spec_file(project, "spec33.json", _token_spec(33, 33))
    _write_file(project / "log.md", " ".join(
        f"TOKEN{i:02d}" for i in range(31)) + "\n")
    create_proc, created = _workflow_json(
        plugin, project, "create", "--spec", str(spec32), "--slug", "demo")
    state_path = _state_path(project)
    events_path = _events_path(project)
    before_state = state_path.read_bytes()
    before_events = _bytes(events_path)
    refused_proc, refused = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "a")
    refused_evidence = str(refused.get("evidence") or "")
    state_same = state_path.read_bytes() == before_state
    events_same = _bytes(events_path) == before_events
    _write_file(project / "log.md", " ".join(
        f"TOKEN{i:02d}" for i in range(32)) + "\n")
    done_proc, done = _workflow_json(
        plugin, project, "complete", "--slug", "demo", "--stage", "a")
    bad_proc, bad = _workflow_json(
        plugin, project, "validate", "--spec", str(spec33))
    bad_error = str(bad.get("error") or "")
    ok = (create_proc.returncode == 0 and created.get("ok") is True
          and refused_proc.returncode == 1 and refused.get("ok") is False
          and "has no candidate matching" in refused_evidence
          and "(need >= 32)" in refused_evidence
          and state_same and events_same
          and done_proc.returncode == 0 and done.get("ok") is True
          and done.get("status") == "completed"
          and done.get("completed") == ["a", "done"]
          and bad_proc.returncode == 1 and bad.get("ok") is False
          and "has 33 tokens" in bad_error
          and not list(_caller(root).iterdir()))
    return ok, (f"create={create_proc.returncode} "
                f"refused_rc={refused_proc.returncode} "
                f"evidence={refused_evidence[-100:]!r} "
                f"state_same={state_same} events_same={events_same} "
                f"done={done_proc.returncode}/{done.get('status')}/"
                f"{done.get('completed')} bad_validate={bad_proc.returncode}/"
                f"{bad_error!r}")


def _probe_existing_contains_checks_intact(root):
    plugin = _plugin_for(root)
    project = _project(root, "existing contains checks project")
    cases = {
        "nonlist.json": dict(_token_spec(32),
                             stages=[{"id": "a", "title": "A",
                                      "evidence": {"kind": "artifact",
                                                   "path": "log.md",
                                                   "contains": "TOKEN"},
                                      "next": [{"to": "done"}]},
                                     {"id": "done", "title": "Done",
                                      "terminal": True}]),
        "nonstring.json": dict(_token_spec(32),
                               stages=[{"id": "a", "title": "A",
                                        "evidence": {"kind": "artifact",
                                                     "path": "log.md",
                                                     "contains": ["TOKEN", 5]},
                                        "next": [{"to": "done"}]},
                                       {"id": "done", "title": "Done",
                                        "terminal": True}]),
        "empty.json": dict(_token_spec(32),
                           stages=[{"id": "a", "title": "A",
                                    "evidence": {"kind": "artifact",
                                                 "path": "log.md",
                                                 "contains": [""]},
                                    "next": [{"to": "done"}]},
                                   {"id": "done", "title": "Done",
                                    "terminal": True}]),
        "count34.json": _token_spec(34),
    }
    errors = {}
    for name, spec in cases.items():
        path = _spec_file(project, name, spec)
        proc, data = _workflow_json(plugin, project, "validate", "--spec",
                                    str(path))
        errors[name] = (proc.returncode, str(data.get("error") or ""))
    missing_proc, missing = _workflow_json(
        plugin, project, "status", "--slug", "absent")
    missing_error = str(missing.get("error") or "")
    corrupt_path = _write_file(
        project / ".metodoloji" / "workflow" / "corrupt.state.json",
        "{{{corrupt")
    corrupt_proc, corrupt = _workflow_json(
        plugin, project, "status", "--slug", "corrupt")
    corrupt_error = str(corrupt.get("error") or "")
    ok = (errors["nonlist.json"][0] == 1
          and "evidence.contains must be a list of strings"
          in errors["nonlist.json"][1]
          and errors["nonstring.json"][0] == 1
          and "evidence.contains must be a list of strings"
          in errors["nonstring.json"][1]
          and errors["empty.json"][0] == 1
          and "evidence.contains entries must be non-empty strings"
          in errors["empty.json"][1]
          and errors["count34.json"][0] == 1
          and "evidence.contains has 34 tokens" in errors["count34.json"][1]
          and missing_proc.returncode == 1 and missing.get("ok") is False
          and "no workflow 'absent'" in missing_error
          and corrupt_proc.returncode == 1
          and "corrupt" in corrupt_error
          and corrupt_path.read_bytes() == b"{{{corrupt"
          and not list(_caller(root).iterdir()))
    return ok, (f"errors={errors!r} missing={missing_error!r} "
                f"corrupt={corrupt_error!r}")


def _probe_refusals_rooted_deterministic_isolated(root):
    plugin = _plugin_for(root)
    project_a = _project(root, "first it's project")
    project_b = _project(root, "second it's project")
    spec_a = _spec_file(project_a, "spec33.json", _token_spec(33))
    spec_b = _spec_file(project_b, "spec34.json", _token_spec(34))
    errors = []
    for project, spec_path in ((project_a, spec_a), (project_b, spec_b)):
        first = _workflow_json(
            plugin, project, "validate", "--spec", str(spec_path))[1]
        second = _workflow_json(
            plugin, project, "validate", "--spec", str(spec_path))[1]
        error = str(first.get("error") or "")
        if (error != str(second.get("error") or "")
                or "evidence.contains has" not in error
                or "`" in error):
            return False, (f"root={project.name} deterministic="
                           f"{error == str(second.get('error') or '')} "
                           f"error={error!r}")
        errors.append(error)
    a_good = _spec_file(project_a, "spec32.json", _token_spec(32))
    b_state = _state_path(project_b, "demo")
    a_proc, a_data = _workflow_json(
        plugin, project_a, "create", "--spec", str(a_good), "--slug", "demo")
    b_proc, b_data = _workflow_json(
        plugin, project_b, "create", "--spec", str(spec_b), "--slug", "demo")
    a_state = _state_path(project_a, "demo")
    isolated = ("has 33 tokens" in errors[0]
                and "has 34 tokens" in errors[1]
                and errors[0] != errors[1])
    ok = (isolated
          and a_proc.returncode == 0 and a_data.get("ok") is True
          and a_state.is_file()
          and b_proc.returncode == 1 and b_data.get("ok") is False
          and not b_state.exists()
          and str(project_a) not in errors[0]
          and str(project_b) not in errors[1]
          and not list(_caller(root).iterdir()))
    return ok, (f"isolated={isolated} a_rc={a_proc.returncode} "
                f"b_rc={b_proc.returncode} "
                f"a_error={errors[0]!r} b_error={errors[1]!r}")


PROBES = (
    _probe_validate_token_bound,
    _probe_create_refuses_before_writing,
    _probe_audit_refused_token_list_silent,
    _probe_complete_enforces_bound_tokens,
    _probe_existing_contains_checks_intact,
    _probe_refusals_rooted_deterministic_isolated,
)

PROBE_NAMES = (
    "`validate --spec` refuses a spec declaring 33 contains tokens with exit 1, ok=false, the token count and the 32-token cap named, while a 32-token spec validates",
    "`create --spec` refuses a 33-token spec before writing any run state or spec snapshot, while a 32-token spec creates",
    "the audit hook stays silent on the human channel for a refused 33-token create and writes no state",
    "completion enforces every one of the 32 declared tokens at the bound (missing the last token refuses with state and events unchanged, all 32 present completes) while a 33-token spec is refused",
    "existing contains shape checks (non-list, non-string, empty token) and missing/corrupt-run refusals stay intact, and a 34-token list is refused by count",
    "token-bound refusals are rooted, deterministic per project, isolated across sibling roots with different token counts, and leave caller cwds empty",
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
        root = pathlib.Path(tempfile.mkdtemp(prefix="e578-contains-bound-"))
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
    print("workflow_contains_token_bound_accuracy="
          f"{passed / total:.2f} ({passed}/{total})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
