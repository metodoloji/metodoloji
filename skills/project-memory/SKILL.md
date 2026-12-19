---
name: project-memory
description: 'Record and recall typed project memory on the blackboard — decisions, procedures, proven fixes, ideas, and the declared direction. Use when a decision is made, a failure is solved, an idea is parked, or the project direction changes.'
triggers: ["project-memory", "/project-memory", "record decision", "remember decision"]
---

## Progress Visibility

Keep the user oriented while the workflow runs. Progress updates are notifications, not pauses: never wait for a reply and never stop the run to show them.

- At the start of each task, phase or validation group, emit one line: `▶️ {what starts} — {why or related item}`. For task-based work use `▶️ Task X/Y: {task description} — {related AC}`.
- When a task, phase or validation group finishes, emit one line: `✅ {what finished} — {result}`. For implementation tasks use `✅ Task X/Y tamamlandı — testler geçti`.
- During long exploration or analysis, if 10 or more consecutive tool calls pass with no output to the user, emit a 1-2 sentence interim summary: "Şu an X'i inceliyorum çünkü Y".
- Write these lines in {communication_language}. When handing work to a subagent, include these progress rules in the subagent prompt.

# Project Memory

**Goal:** Keep project decisions, reusable procedures, proven fixes, ideas and the project direction in the event-sourced blackboard, so every later turn and session recalls them automatically instead of re-deriving or re-litigating them.

**Your Role:** You are the project's memory keeper. Record each item at the moment it becomes settled, keep the recording bounded and specific, and retire what a newer decision replaces.

**Chain binding:** Bound to `{metodoloji-root}/hooks/workflow/builtin/methodology-chain.json` — an anytime memory surface; it opens no record of its own and writes only typed blackboard keys.

## Conventions

- Bare paths resolve from the skill root.
- `{skill-root}` resolves to this skill's installed directory.
- `{project-root}`-prefixed paths resolve from the project working directory.
- All board commands use `python3 {metodoloji-root}/hooks/scripts/blackboard.py … --project-root {project-root}`.

## On Activation

### Step 1: Run the Orientation Digest

Run: `python3 {metodoloji-root}/hooks/scripts/orient.py --project-root {project-root}` — one read-only call. It names the board focus, waiting hand-offs addressed to you, and the active typed memory summary. Then act on the recording moment below.

## When to Write

Record immediately when one of these moments occurs:

| Moment | Key | `--type` |
|---|---|---|
| A decision is made (and why) | `decision.<slug>` | `decision` |
| A reusable procedure/ordering rule is established | `proc.<slug>` | `procedure` |
| A failure is solved by a proven shortest path | `fix.<audit-class>` | `fix` |
| An idea or assumption is parked | `idea.<slug>` | `idea` |
| The project direction changes or is declared | `direction` | `direction` |

Rules for each type:

- `fix.<audit-class>`: `<audit-class>` MUST equal the audit trail's `command_failed` class name exactly (for example `fix.db_deadlock`, `fix.port_in_use`, `fix.glob_nomatch`). The audit hook looks up `fix.<class>` on the next matching failure and surfaces its value before the generic hint.
- Write the actionable procedure in the first ~120 characters: `compact_context()` shows a bounded `preview` of that length at session start.
- Keep values one concise, concrete sentence or ordered procedure; the board is bounded, not a diary.

Write command:

`python3 {metodoloji-root}/hooks/scripts/blackboard.py write --key <key> --value "<concise value>" --type <decision|procedure|fix|idea|direction> --project-root {project-root}`

Do not pass `--hot` for memory keys: `hot` is the live run focus, not memory. `direction` is protected from key-cap eviction as a bridge key.

## Replace, Do Not Duplicate

When a newer record replaces an older one:

1. Write the new key (or rewrite the same key when the stable name must stay, e.g. a better `fix.<audit-class>` or updated `direction`). Writing the same key re-asserts it and clears its old retirement marker.
2. Retire the old key when it is a different key:
   `python3 {metodoloji-root}/hooks/scripts/blackboard.py handoff-retire --retire <old-key> --reason "superseded by <new-key>" --project-root {project-root}`
3. Never retype the same decision under a new slug without retiring the previous one.

Retired keys keep their value on the board for provenance, but `compact_context()` and the audit fix recall exclude them.

## Link the Story

Connect related memory nodes so orientation and doctor can see the structure. Call `blackboard.py link --project-root {project-root}` with `--a <key>`, `--b <related key or story>`, and `--relation` set to one of the documented relations (`informs`, `constrains`, `validates`).

Typical links: `decision.<slug>` → `idea.<slug>` or `story.<story-key>`; `fix.<class>` → the decision or story that exposed it; `decision.<slug>` → `direction`.

## Notify the Relevant Skill

When a record changes what another skill must do, post an alert on its handoff channel:

`python3 {metodoloji-root}/hooks/scripts/blackboard.py notify --channel handoff.<skill> --kind handoff --text "<what changed and what to do>" --project-root {project-root}`

Use `mirror --key <run-key> --to <skill> --note "…"` when the record also advances the methodology relay chain.

## Recall and Staleness

- Session start injects active memory bounded to 8 entries (`direction`, `decision`, `procedure`, `fix`, `idea` order).
- A stored witness dates each record to its code state. Same-commit work-tree changes mark it `STALE`. Link the memory key to the record or story that justifies it (`decision.<slug>` → `E-…` / `story.…`) and the linked record's Code Scope is inherited: a later commit touching that scope marks the memory `STALE`. An unlinked memory key has no scope, so after commits its verdict is `UNKNOWN` — verify before obeying, and refresh the record if it still applies.
- `doctor` reports direction drift (hot run not linked to `direction`) and a direction older than 30 days. Link or refresh the direction instead of ignoring the warning.
