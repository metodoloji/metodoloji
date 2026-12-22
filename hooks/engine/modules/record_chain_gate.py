"""Shared IR → QR → SP → PR record-chain checks for commit and deploy gates."""

from __future__ import annotations

from types import ModuleType


def _sp_draft_commands(root: str, missing: list[str], g: ModuleType) -> list[str]:
    """Anchored SP draft commands keyed by the SP id each missing story cites.

    The gate denies a story that references `SP-NNN` without a matching record;
    a remedy that created some other id would leave the story denied. Read the
    cited ids from the same story files the gate read, group the missing keys
    per id, and emit one anchored generator command per cited sprint.
    """
    from . import utils as _utils
    wanted = set(missing)
    by_sp: dict[str, list[str]] = {}
    for story_file in g._iter_story_files(root):
        try:
            content = g._chain_text(story_file)
        except OSError:
            continue
        key = g._story_key_of(content, story_file)
        if key not in wanted and story_file.stem not in wanted:
            continue
        refs = [m.group(0) for m in g._SP_REF_RE.finditer(content)]
        for ref in refs:
            stories = by_sp.setdefault(ref, [])
            if key not in stories:
                stories.append(key)
    if not by_sp:
        return [_utils.sp_draft_cmd(root, "", missing)]
    return [_utils.sp_draft_cmd(root, sp_id, keys)
            for sp_id, keys in by_sp.items()]


def check_gate_records(root: str, blocked_action: str, *, include_pr: bool = False,
                       guard_module: ModuleType) -> dict:
    """Return a deny result for the first missing required record, if any."""
    from . import utils as _utils
    g = guard_module
    missing_ir = g._find_done_stories_without_ir(root)
    if missing_ir:
        return {
            "decision": "deny",
            "reason": (
                f"{blocked_action}: {len(missing_ir)} done story(s) exist but no Implementation Readiness (IR) record. "
                f"Stories: {', '.join(missing_ir)}. "
                f"Create IR with: `{_utils.ir_draft_cmd(root, missing_ir)}`"
            ),
        }

    missing_qr = g._find_done_stories_without_qr(root)
    if missing_qr:
        return {
            "decision": "deny",
            "reason": (
                f"{blocked_action}: {len(missing_qr)} story(s) marked 'done' lack Quality Record (QR). "
                f"Stories: {', '.join(missing_qr)}. "
                "A QR covers a story only when it DECLARES it (a `| Story | … |` row "
                "or a `- **Story:** …` field; a mention in the body is not a record). "
                f"Create QR with: {g._qr_remedy(root, missing_qr)}"
            ),
        }

    # A QR that exists is not a QR that approved. This module is the ONE owner
    # of "the record chain holds", and both commit and deploy call it, so the
    # verdict question belongs here rather than in one of the two surfaces: the
    # deploy gate asked only whether a QR existed and released a `done` story
    # whose record read REJECTED (measured 2026-12-08: `make deploy` -> allow on
    # a tree with QR-900 REJECTED).
    verdict = g._check_qr_approval(root, blocked_action)
    if verdict.get("decision") == "deny":
        return verdict

    missing_sp = g._find_done_stories_without_sp(root)
    if missing_sp:
        drafts = _sp_draft_commands(root, missing_sp, g)
        return {
            "decision": "deny",
            "reason": (
                f"{blocked_action}: {len(missing_sp)} story(s) reference SP but lack Sprint Planning record. "
                f"Stories: {', '.join(missing_sp)}. "
                "Create SP with: "
                + "; ".join(f"`{command}`" for command in drafts)
            ),
        }

    if include_pr:
        missing_pr = g._find_done_stories_without_pr(root)
        if missing_pr:
            return {
                "decision": "deny",
                "reason": (
                    f"{blocked_action}: {len(missing_pr)} story(s) lack Production Readiness (PR) record. "
                    f"Stories: {', '.join(missing_pr)}. "
                    "A PR record covers a release's stories when it DECLARES them "
                    "(`- **Stories:** S-001, S-002` or a `| Story | … |` row). "
                    f"Create PR with: `{_utils.pr_draft_cmd(root, missing_pr)}`"
                ),
            }

    return {"decision": "allow"}
