> **Progress visibility:** emit a one-line update at the start of each phase, task or validation group (`▶️ ...`), a completion line when it passes (`✅ ...`), and a 1-2 sentence heartbeat ("Şu an X'i inceliyorum çünkü Y") after 10+ consecutive tool calls with no output to the user. These are notifications, not pauses: never wait for a reply and keep running. Write them in {communication_language}. If this file is used as a subagent prompt, keep these rules in the prompt.

# Authoring a workflow spec

A workflow is **declared data**, not a plan in your head: stages, the evidence each stage must
leave, and the transitions between them. You author it once, from the user's intent, and the
kernel then runs it mechanically. If the intent changes, the spec changes — visibly.

## Where specs live

- Authored spec: any path you choose (a project path such as `docs/workflows/<name>.json` is
  a good home — it is reviewable and versioned with the project).
- Built-in reference specs ship with the plugin: `{metodoloji-root}/hooks/workflow/builtin/`.
  `seo-visibility.json` is the worked example (an SEO visibility + speed process) — read it
  before authoring your first spec.
- On `create`, the kernel copies the spec to `{project-root}/.metodoloji/workflow/specs/`, so
  the run stays reproducible even if the authored file moves.

## Schema

```json
{
  "id": "seo-visibility",
  "version": 1,
  "title": "SEO visibility + performance",
  "intent": "one paragraph: what this workflow is for",
  "artifact": "issues.md",
  "start": "analyze",
  "stages": [
    {
      "id": "analyze",
      "title": "Analyze the site and list the issues",
      "goal": "what this stage achieves, in the user's terms",
      "actions": ["concrete step the executor must take", "..."],
      "evidence": {"kind": "artifact", "path": "issues.md",
                   "contains": ["ISSUE-"], "min": 1},
      "next": [{"to": "map"}]
    },
    {
      "id": "test",
      "title": "Verify",
      "evidence": {"kind": "artifact", "path": "issues.md",
                   "contains": ["RESULT:"], "min": 1},
      "next": [{"to": "apply", "when": {"key": "regressed", "equals": "true"}},
               {"to": "done"}]
    },
    {"id": "done", "title": "Complete", "terminal": true}
  ]
}
```

| Field | Rule |
| --- | --- |
| `id` | lowercase `[a-z0-9._-]`, starts alphanumeric, one bare token (no trailing newline). Becomes the run slug by default. |
| `title` | required string, non-empty. A non-string value (`123`, a list, an object, `null`, a boolean) is refused with `'title' must be a string`; missing or blank keeps `missing 'title'`. |
| `version` | optional positive integer (never a boolean, string or fraction); carries the spec schema version. |
| `intent` | optional string but strongly recommended — the paragraph a later session reads instead of guessing. A non-string value is refused with `'intent' must be a string`. |
| `artifact` | optional string; the single human-readable file the process maintains. Advisory to the user, and the usual target of `artifact` evidence. Missing, `null` or blank means no artifact; any other non-string value is refused with `'artifact' must be a string`. |
| `start` | must name a stage. It cannot be a terminal stage with no evidence: that end marker would create an active run that can never be completed; a terminal stage with evidence may be a start (a one-stage workflow). |
| `stages[].id` | unique, same character rule as `id`. `end` is reserved: an edge with `"to": "end"` finishes the run, so a stage named `end` would be unreachable or silently end the run instead of being entered; rename it (`done`, `finish`, ...). |
| `stages[].title` | required string, non-empty. A non-string value is refused with `stage '<id>': title must be a string`; missing or blank keeps `stage '<id>' has no title`. |
| `stages[].goal` | optional string describing what the stage achieves; a non-string value is refused with `stage '<id>': goal must be a string`. |
| `stages[].actions` | optional list of non-empty strings: the concrete steps the executor takes. A non-list is refused with `stage '<id>': actions must be a list of strings`; a non-string entry with `actions[i] must be a string` and a blank entry with `actions[i] must be a non-empty string`. |
| `stages[].requires` | list of stage ids that must be completed first (usually the `next` predecessor; declare it when a stage can be reached by more than one path). Must be a list of known stage ids, never the stage itself, and empty/absent on the `start` stage — nothing can be completed before it, so a start requirement would wedge the run. Requires must form an acyclic graph: a cycle (`b` requires `c` and `c` requires `b`) deadlocks every member and is refused as `stage '<id>': requires cycle ...`. A requirement must also be reachable from `start` without going through the requiring stage — if `c` is only ever entered after `b`, `b` requiring `c` is refused (`requires '<r>' but '<r>' is only reachable through '<id>'`) because `b` could never complete. A requirement cannot target a terminal stage (`requires '<r>' but '<r>' is terminal — completing it ends the run, so it can never be completed first`): completing that stage ends the run before the requiring stage can advance, whether or not the terminal stage carries evidence (a terminal stage with evidence may still *declare* `requires` on non-terminal stages). |
| `stages[].evidence` | **required on every non-terminal stage** — see below. `artifact` `contains` entries must be non-empty strings (an empty token would match any file), distinct (a repeated token would let one occurrence count twice against `min`), and at most 32 tokens long (the matcher's bound; a longer list is refused instead of silently dropping its trailing tokens). |
| `stages[].next` | non-empty list of edges. Edge `{"to": "<stage-id>"}` or `{"to": "end"}`; `to` is required and must be a string — an edge without one or with a non-string target is refused, never treated as an implicit end or a crash. A `when` condition applies to either destination: an unmatched `end` edge is skipped like any other edge. |
| `stages[].terminal` | must be a JSON boolean (`true` or `false`); a string like `"false"` is refused, never read as truthy. `true` → the run ends here and `next` must be absent. A terminal stage with **no** evidence finishes the run the moment it is entered (an end marker), so it cannot declare `requires` — entering it would finish the run without checking them; a terminal stage **with** evidence is real work, must be completed explicitly, and may declare `requires` (checked at `complete`). |

Order of `next` edges is significant: the **first** edge whose condition holds wins. Always
put the conditional edge before the default one, and give every stage a default so a run can
never wedge on an unmatched condition.

## Evidence — how a stage proves it is done

`evidence` is what makes "no skipped step" mechanical instead of a promise. A stage cannot
complete until the kernel sees it.

| `kind` | Fields | The kernel checks |
| --- | --- | --- |
| `artifact` | `path` (project-relative), `contains` (list of literal tokens, optional), `min` (default 1) | the file exists; the total count of `contains` tokens is `>= min`. With no `contains`, existence is enough — so `min` above 1 requires a non-empty `contains` and is refused otherwise instead of being silently ignored. |
| `command` | `argv` (list; `argv[0]` must be a non-blank program name — later entries may be any string except an embedded NUL byte, including whitespace), `rc` (default 0, optional), `timeout` (seconds, default 600, optional), `retry_delay` (optional; must be a finite non-negative number — `NaN`/`Infinity` are refused) | runs `argv` in the project root and requires the exit code. Tests, linters, measurements. |
| `note` | — | requires `--note TEXT` on `complete`. For stages whose output is a decision or a conversation, not a file. |

In `artifact.path` and `command.argv`, `{python}`, `{project-root}`, `{metodoloji-root}` and
`{slug}` are substituted once when the run's spec is loaded. A substituted value is never
rescanned, so a project root whose own name contains placeholder text is preserved literally.

**Design the tokens, not just the path.** `contains: ["ISSUE-"]` with `min: 1` proves the list
exists; the SEO spec's `MAP:` / `FIX:` / `APPLIED:` / `RESULT:` tokens make each stage's own
contribution required, in order. If a stage can be satisfied by a file a previous stage wrote,
the spec is wrong — give it a token nothing else emits.

## Condition grammar (`when`)

Deliberately tiny and total. Anything not matching is rejected at validation time.

```
{"key": "<flag>", "equals": "<string>"}   flag value == string (key must be non-blank and equals must be a string; neither may have leading/trailing whitespace because both flags and conditions are compared trimmed; equals "" is allowed)
{"all": [<cond>, ...]}                    every condition holds
{"any": [<cond>, ...]}                    at least one holds
{}  or null                               always true
```

Each condition object takes exactly one form (no extra keys; e.g. `{"key": ..., "equals": ...}`
must not also carry `any`). Anything else is rejected at validation time.

Flags are set with `flag --key K --value V` (e.g. the `test` stage sets `regressed=true` when
a fix fails). Key and value are trimmed identically by `flag` and `create --flag`; repeating a `--flag` key
with a different value (or supplying two keys that trim to the same name with different values)
is refused naming both values instead of silently letting the last one win, while an identical
repeat is idempotent; a blank key is
refused, and a blank value clears the flag. A key no conditional edge reads is refused, and so is
a non-blank value no condition for that key compares against (`equals`) — conditions are exact
string comparisons, so such a value would steer nothing; the refusal names the declared values. **A taken conditional edge consumes the flags whose clauses actually held** (positive clauses only — an `any` branch never clears a flag from an unmatched sibling clause), so the default edge wins next
time round — that is what makes a loop-back branch fire once instead of looping forever.

## Authoring procedure

1. **Read the intent, then write the stages as they will be executed**, in order. One stage per
   distinct outcome (analyze → map → plan → apply → verify → done), not one per tool call.
2. **Give each non-terminal stage its evidence** using the table above. Prefer `artifact` with
   a stage-unique token; use `command` when the stage's own result is a test/lint/measurement;
   use `note` when the output is a judgement.
3. **Every stage gets a `next`**, and conditional edges get a default sibling.
4. **Validate before creating:**
   `{kernel} validate --spec <path>` — exit 0 means runnable. A spec file that is unreadable,
   binary, not UTF-8 or not valid JSON is refused as JSON naming the file (never a traceback).
   A JSON string holding an unpaired Unicode surrogate (`\ud800`-style escape) is refused with
   an ASCII diagnostic naming its location and code point, and `create` writes nothing; a valid
   astral surrogate pair (such as an emoji) remains valid.
   Validation rejects a malformed
   `id` or stage id (a non-string stage id such as a list or object is reported,
   never a crash), a duplicate stage id, a missing `evidence` on a non-terminal stage, a malformed
   `evidence` field (non-string artifact `path`, non-list `contains`, non-integer `min`/`rc`/
   `timeout`, negative or non-finite `retry_delay`, blank `argv[0]`, an embedded NUL byte in any `argv` entry, or non-list `argv`), a malformed `requires` field (non-list,
   non-string entry, self-requirement, unknown stage, or terminal stage target), an edge naming an unknown stage, a
   terminal stage that declares `next`, a truthy non-list `next` value (true, 1, 1.5)
   reported as missing edges rather than crashing reachability, an edge **shadowed** by an unconditional (always-true)
   edge before it, a malformed `when` condition (including on an `end` edge), an id (spec or
   stage) with a trailing newline, and any stage
   **unreachable** from `start` (an unreachable stage is dead weight: the process does not do
   what it appears to). Fix every problem it names before continuing.
5. **Create the run:**
   `{kernel} create --spec <path> [--slug <slug>] --project-root {project-root}` (or
   `--builtin seo-visibility`). `--builtin` names a shipped id (`methodology-chain`,
   `seo-visibility`), never a path: path spellings, absolute paths, unknown ids, and targets
   resolving outside the builtin directory are refused — use `--spec FILE` for your own spec.
   `--slug` must contain at least one letter or digit (it names
   the state files, so a nameless slug is refused before anything is written). `create` refuses
   to clobber an existing run unless `--force` is given — a reset is a confession, report it to the user.
   A state file that is unreadable, holds valid JSON that is not an object, or has a state object
   with malformed field shapes (`completed` — non-list, non-string, non-bare, `end` or duplicate stage
   ids — `current` — non-string, non-bare or `end` id — `flags`, `history`, `evidence`, `status`
   — non-string or anything other than `active`, `blocked` or `completed` — `blocked`,
   `spec_file`, `slug`) or
   any string carrying an unpaired Unicode surrogate is corrupt:
   every read and mutation refuses naming the file, and `create` never overwrites it, even with
   `--force`. The same holds when a recorded evidence witness
   has malformed inner fields (`kind`, `path`, `contains`, `argv`, `min`, `rc`, `code_state`,
   `forced`, `forced_detail`, `ts`); omitted optional witness fields stay valid.
   A saved spec that is unreadable, is valid JSON that is not an object, carries an unpaired
   Unicode surrogate in any string, or has malformed structural fields (`start` missing, non-string,
   blank, undeclared or a terminal end marker — stages, including an explicit null —
   stage ids that are missing, malformed, duplicate or the reserved sentinel `end` — `terminal`
   not a boolean, a terminal stage with `next` edges, a non-terminal stage without evidence or
   without a non-empty `next` list, evidence without a known `kind` — evidence,
   next, requires — non-list, or entries that are blank, non-string, self, unknown, target a
   terminal stage, form a cycle, are declared on the `start` stage or on a terminal end marker,
   or are reachable only through the requiring stage — an edge's `when` condition or `to` target — a missing, blank,
   non-string or undeclared stage target — or a NUL byte in command `argv`) is unresolvable:
   `load_spec` falls back to the other source or `{}`, so surfaces report a missing spec instead of
   crashing with a traceback. The same holds for an artifact evidence predicate edited to be malformed
   in the saved copy: a non-string or blank `path`, an empty or duplicate `contains` token, more than
   32 `contains` tokens, `min` below 1, or `min` above 1 without tokens (the matcher only checks
   existence then, so the minimum would never be enforced).
   The same holds for a command evidence predicate edited to be malformed in the
   saved copy: missing, non-list or empty `argv`, an empty-string `argv` entry, a
   whitespace-only `argv[0]`, or `timeout` below 1.
   The same holds for an edge shadowed by an earlier unconditional edge (a later
   `next` entry after the first edge whose `when` is absent, `{}` or always true):
   the engine evaluates edges in order, so the shadowed branch could never fire.
   The same holds for malformed spec metadata in the saved copy: a missing,
   non-string or non-bare `id`, a missing, non-string or blank `title`, a
   non-string `intent`, a `version` that is not a positive integer, or a stage
   with a missing, non-string or blank `title`, a non-string `goal`, or
   `actions` that are not a list of non-blank strings. (A non-string `artifact`
   in the saved copy is withheld with an `artifact_note` instead, per E-567.)
   In `events.jsonl`, a line that is unreadable, not valid JSON, or valid JSON that is not an object
   is skipped by `read_events`; slug-filtered reads never crash, and the `limit` applies to the
   surviving event objects.
   When the work is a story and there is no run yet, `{kernel} adopt --story <S-id>` opens the
   `methodology-chain` run from the story record instead: it uses the story id as the slug and
   reads the record's `Rigor Tier` into the branch flag, so the chain does not demand planning
   records a Tier 1/2 story declares unneeded. It refuses a missing, ambiguous or `done` story.
6. Reuse before authoring: `{kernel} list --project-root {project-root}`. If a run of the same
   process already exists, resume it instead of creating a second one.
7. Then read `references/running.md` and drive the run.

## Rules

1. One stage = one outcome a user could describe. If a stage's title needs "and", it is two stages.
2. Evidence is a check, not a reminder. "Write the report somewhere" is not evidence;
   "`docs/report.md` containing `FINDING-`, min 3" is.
3. Never add a stage the executor cannot finish differently from passing it by accident.
4. Never edit a run's copied spec to unblock yourself; fix the authored spec, validate it, and
   create a new run if the change is structural.
