"""Commit-time quality checks.

This module owns the orchestration of commit validation. The detailed record,
story, freshness, and scope checks stay in their domain modules and are supplied
by ``guard`` as the compatibility surface. Keeping that dependency explicit
lets existing callers and focused tests replace individual checks without
duplicating the policy orchestration here.
"""

from __future__ import annotations

import os
import subprocess
from types import ModuleType


def _commit_paths(root: str) -> "set[str] | None":
    """Paths this commit will carry: staged + tracked modifications.

    `None` when git cannot answer (no repo, git failure): the caller then
    checks every story, which is the pre-existing behaviour. Untracked files
    are deliberately absent — they are not in the commit unless staged, and
    treating them as "changed" is what let a draft elsewhere block an
    unrelated commit.
    """
    paths: set[str] = set()
    for args in (["diff", "--cached", "--name-only"], ["diff", "--name-only"]):
        try:
            out = subprocess.run(["git", "-C", root, *args], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace",
                                 timeout=5, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if out.returncode != 0:
            return None
        paths.update(line.strip().replace("\\", "/")
                     for line in out.stdout.splitlines() if line.strip())
    return paths


def _deferred_migrate_cmd(root: str) -> str:
    """Runnable migration remedy anchored at the plugin and the diagnosed project (E-440).

    The advisory is printed into a target project that does not ship the
    plugin's skill scripts, and the session cwd can differ from the project
    being committed — so the command must resolve the plugin's own CLI and
    name the diagnosed --project-root rather than leave a placeholder or act
    on whatever ledger cwd happens to resolve to.
    """
    from .utils import plugin_script_cmd
    return plugin_script_cmd("skills/code-review/scripts/deferred-work.py",
                             "--migrate", "--write",
                             "--project-root", str(root))


def deferred_work_warning(root: str) -> str:
    """One advisory line naming open deferrals, or '' when there is nothing.

    The ledger is visible, never blocking (E-108): open deferrals are a normal
    state, so the commit gate reports them and the operator decides. Fail-open —
    a parser error must not add a warning about a file nobody can read.
    """
    try:
        from . import state
        info = state.deferred_work_inventory(root)
    except Exception:
        return ""
    open_count = info.get("open") or 0
    legacy_items = info.get("legacy_items") or 0
    # Un-migrated legacy bullets are outstanding work too: the advisory reports
    # the number a reader acts on, not just the canonical `status: open` count.
    open_total = info.get("open_total")
    if open_total is None:
        open_total = open_count + legacy_items
    if not open_total:
        return ""
    parts: list[str] = []
    parts.append(f"{open_total} open")
    if legacy_items:
        parts.append(f"{legacy_items} legacy/unparsed")
    remedy = ("migrate them: " + _deferred_migrate_cmd(root)
              if legacy_items else
              "close them in a later story or set `status: done <date>` "
              "(or `status: closed` when the outcome is \"not fixing\")")
    return (f"DEFERRED WORK: {', '.join(parts)} in "
            f"{info.get('path') or 'the ledger'} — documented, not blocking; "
            f"{remedy}")


def quality(json_in: dict, *, guard_module: ModuleType) -> dict:
    """Apply the commit gate using check implementations owned by guard."""
    g = guard_module
    norm = g.normalize_hook_input(json_in)
    if norm["tool_name"] != "terminal":
        return {"decision": "allow"}

    command = norm["tool_input"].get("command", "")
    if not g._is_git_commit(command):
        return {"decision": "allow"}

    root = os.path.abspath(g.repo_root(json_in))
    deferred_warning = deferred_work_warning(root)

    # The commit is the last point to report whether an approval still applies
    # to the code before it leaves the working tree.
    res_fresh = g._freshness_chain_row(root, "git commit blocked")
    if res_fresh.get("decision") == "deny":
        return g._apply_gate_strictness(res_fresh, "quality_gate")
    fresh_warnings = list(res_fresh.get("methodology_warnings") or [])

    # Gate record checks (IR → QR → SP, and the QR must APPROVE the story —
    # the shared owner asks both, so deploy gets the same answer as commit).
    res_gate = g._check_gate_records(root, "git commit blocked")
    if res_gate.get("decision") == "deny":
        return g._apply_gate_strictness(res_gate, "quality_gate")

    # Story metadata, methodology-chain, and embedded QR coherence. Only
    # stories in THIS commit (plus every story already at review/done) are
    # validated: an unrelated draft's unfinished tasks must not block a commit
    # (a live session was refused eight times that way).
    result = g._check_all_stories_quality(root, "git commit blocked",
                                          changed_paths=_commit_paths(root))
    if result.get("decision") == "deny":
        return g._apply_gate_strictness(result, "quality_gate")
    result = g._check_qr_table_coherence(root, "git commit blocked")
    if result.get("decision") == "deny":
        return g._apply_gate_strictness(result, "quality_gate")
    # An approval must cover the unit it approves: both tables can be coherent
    # while a declared DoD item has no evidence behind it (cloud-mail S-025).
    result = g._check_qr_coverage(root, "git commit blocked")
    if result.get("decision") == "deny":
        return g._apply_gate_strictness(result, "quality_gate")

    # Scope coverage is advisory: failures in the mirror or blackboard must
    # not block a commit, while a real uncovered edit remains visible.
    try:
        misses, ran = g._check_scope_coverage(root)
    except Exception:
        misses, ran = [], False
    if misses:
        from .utils import counted_list  # noqa: PLC0415
        warn = ("SCOPE COVERAGE: " + counted_list(misses, 3, noun="path")
                + " — outside every approved Code Scope and structural "
                  "declaration; open an E record with this file in its scope, "
                  "or declare a Structural Scope if it makes no measurable "
                  "claim")
        try:
            from .config import blackboard_enabled
            if blackboard_enabled():
                from . import blackboard as bb
                bb.consume_alerts(root, "scope")
                bb.post_alert(root, "scope", "warn", warn, sender="quality-gate")
        except Exception:
            pass  # board unavailable — the transcript warning already fired
        return {"decision": "allow",
                "methodology_warnings": [warn] + fresh_warnings
                + ([deferred_warning] if deferred_warning else [])}

    if ran:
        # A verified-clean result clears only this channel's previous debt.
        try:
            from .config import blackboard_enabled
            if blackboard_enabled():
                from . import blackboard as bb
                bb.consume_alerts(root, "scope")
        except Exception:
            pass  # board unavailable — nothing to clear, nothing to block

    warnings = fresh_warnings + ([deferred_warning] if deferred_warning else [])
    if warnings:
        return {"decision": "allow", "methodology_warnings": warnings}
    return {"decision": "allow"}
