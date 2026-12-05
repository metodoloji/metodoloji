# Metodoloji on Hermes Agent

The Hermes Agent port of Metodoloji. The same record chain (E → IR → SP → S → QR → PR),
the same mechanical gates, the same 48 skills — the only difference is that it binds to
Hermes's own plugin contract: the gate runs **inside the gateway process**, over
`pre_tool_call`, and it really does block the tool call.

```
plugin.yaml          Hermes manifest (name, version, provided tool/hook/commands)
__init__.py          register(ctx) — tool + hook + skill + command registration
hermes_adapter.py    the single bridge between the two dialects (calls the engine as a subprocess)
hermes_tools.py      5 deterministic tools (orient / init / verify / key / audit)
```

## Install

```bash
# 1) Install the plugin (from the catalog or from Git)
hermes plugins install metodoloji/metodoloji
# or by hand: put the repo under ~/.hermes/plugins/metodoloji/

# 2) Enable it (portable packages are installed disabled)
hermes plugins enable metodoloji

# 3) Verify the gates loaded
hermes plugins doctor ~/.hermes/plugins/metodoloji
#   → registrations: 5 tool(s), 6 hook(s)

# 4) New session / gateway restart (plugins are discovered at process start)
```

`hermes plugins enable` also adds the `metodoloji` toolset to `platform_toolsets`, so the
tools become visible in the next session. With Tool Search on, plugin tools arrive behind
`tool_search` / `tool_call` (Hermes's behaviour for every plugin tool).

Requirements: Hermes Agent (plugin plus the `pre_tool_call` API), Python 3.11+ (the engine
uses `tomllib`), POSIX `sh` (Git Bash is enough on Windows), Git 2.x.

> A `./.hermes/plugins/` folder inside the project is **not loaded** by the gateway. The
> plugin must be installed in the user's home directory.

## What it registers

| Kind | Name | What it does |
|---|---|---|
| tool | `metodoloji_orient` | Read-only state summary: record inventory, skeleton, gate key, board, waiting hand-offs |
| tool | `metodoloji_init` | Installs the record skeleton (idempotent, never overwrites an existing file) |
| tool | `metodoloji_verify` | Verifies one record's HMAC gate / the gate-key state / a documentary record check |
| tool | `metodoloji_key` | Gate-key state and one-time per-machine generation (`action=status|init`) |
| tool | `metodoloji_audit` | Health check: `records` (fast) or `full` (`check-plugin.sh`) |
| hook | `pre_tool_call` | `write_file` / `patch` / `multi_edit` / `notebook_edit` / `terminal` / `execute_code` → engine `pre` (guard + quality + deploy), **can block** |
| hook | `post_tool_call` | Engine `audit` — a redacted audit line (never blocks) |
| hook | `pre_llm_call` | Injects session context on the first turn (into the user message, not the system prompt — the prompt cache stays intact) |
| hook | `on_session_start` | Resets session state |
| hook | `on_session_end` | Engine `stop` — the session report is written to `.metodoloji/logs/hermes-stop.log` |
| hook | `pre_verify` | No-op while `nudge_on_stop` is off; when on, turns open work into one bounded "continue" turn (the [CC] `Stop` counterpart) |
| skill | `metodoloji:<name>` | The repo's 48 skills — both `skill_view("metodoloji:brainstorming")` and the `/metodoloji:brainstorming` slash command |
| command | `/metodoloji` | State summary |
| command | `/metodoloji-init` | Install the skeleton (supports `--force`) |
| command | `/metodoloji-gate-setup` | Create the gate key once (never regenerates an existing one) |
| command | `/metodoloji-verify <record>` | Verify a single record |
| command | `/metodoloji-audit [full]` | Health check |
| command | `/metodoloji-add <source>` | Prepares an external-context draft for a repository/docs URL or a local PDF/Markdown; the agent finishes the analysis and `finalize`s it |

In Hermes the slash-command handler returns its text to the **user**, not to the model —
which is why the `commands/*.md` procedures are also registered as skills
(`metodoloji:init`, `metodoloji:audit`, `metodoloji:verify`, `metodoloji:gate-setup`). The
agent reads those procedures with `skill_view`.

## Usage flow

```
/metodoloji                     # where are we?
/metodoloji-init                # install the skeleton (once per project)
... work: the agent opens an E record, measures, gets APPROVED ...
/metodoloji-verify docs/experiments/E-001.md
/metodoloji-audit               # chain gaps + gate state
/metodoloji-add <source>        # external-context draft + agent-analysis instruction
```

When the gate refuses, the reason comes back to the model in the tool result. Product
code requires a verified experiment scope; a measurement bench may be staged under an
undecided record; structural work that carries no measurable claim is defined by a
reasoned structural declaration. The agent fixes the record, the scope or the structural
declaration according to the reason for the refusal.

## Mapping to the other runtimes

| Concept | [CC] | OpenHands | OpenCode | **Hermes** |
|---|---|---|---|---|
| Write tool | `Write` / `Edit` | `file_editor` | `write` / `edit` / `patch` | `write_file` / `patch` / `multi_edit` |
| Shell | `Bash` / `PowerShell` | `terminal` | `bash` / `shell` | `terminal` |
| Code execution | — | — | — | `execute_code` (write targets are derived from the source) |
| Gate hook | `PreToolUse` (deny) | `PreToolUse` (deny) | `tool.execute.before` | `pre_tool_call` → `{"action": "block"}` |
| Session context | `SessionStart` | `SessionStart` | session hook | `pre_llm_call` (first turn) |
| Close-out report | `Stop` | `Stop` | — | `on_session_end` |

On the engine side the `--runtime=hermes` branch (`hooks/engine/modules/utils.py`) maps
tool names onto the internal contract. Because the name `patch` is shared with OpenCode,
that branch is **pinned to the runtime** rather than left to name guessing.

## Error policy (where is it fail-closed?)

These hooks apply to Hermes's tool calls; Metodoloji is not an operating-system-level
sandbox. `computer_use` stays outside the file gate by default, and `execute_code` paths
that cannot be resolved at run time may warn and continue unless the setting is `deny`.
The decision logic shared with the other runtimes lives in `hooks/engine/`; this port's
own coverage limits are listed in the section below.

- `pre` (guard + quality + deploy): if the engine is missing, crashes, or does not answer
  within 12 seconds, the call is **blocked**. Same as the engine's own policy.
- `audit` / `stop` / `session_start`: report-only; an error never locks the session.
- The engine is **never imported**, always a subprocess: a `sys.exit` in a gate module, a
  corrupt record or a hung `git` cannot take the gateway down.

## The approved flow — verified in a real session

```
1) docs/experiments/E-00N.md draft     → docs/ is free, it gets written
2) scripts/bench/<measurement>.py      → "staging": written when an undecided record exists
3) {metodoloji-root}/skills/research-experiment/scripts/run_experiment.py
   --record … --run …                  → APPROVED + GATE-OK token
4) writing src/…                       → the gate opens
```

This order ran end to end in two live Hermes sessions:

| Record | Measurement | Result |
|---|---|---|
| E-001 | 15/15, threshold 0.90 | Gate **APPROVED**, but the guard returned **ADVISORY-BLOCK**: for n=15 the 95% Wilson lower bound is 0.80 < 0.90 → code stayed closed |
| E-002 | 60/60, threshold 0.90 | Wilson lower bound 0.94 ≥ 0.90 → writing opened, `src/app.py` was really created |

Lesson: *approval* alone is not enough — a small sample does not open code (rule 4 of the
methodology, not specific to the Hermes port). A bench file may only be written when an
**undecided** record whose Code Scope covers it exists (`scripts/bench/**` is the staging
area); product code always requires a VERIFIED record.

## Found and fixed during live testing

| Symptom | Root cause | Fix |
|---|---|---|
| `/metodoloji` → "No module named 'hermes_tools'" | Command handlers used absolute imports inside the package | Handlers bind with a relative import at module start |
| The close-out report counted a **blocked** write as "code written" | `post_tool_call` also fired for a blocked call and wrote it to the audit trail | Block tracking keyed on `tool_call_id`: a blocked call never enters the audit trail |
| With an approved record, writing said "received no input — fail-closed blocked" | `guard.py` used `fr` (the freshness module) without importing it → `NameError` → the fail-closed wrapper | Local `from . import freshness as fr` plus a regression test (the test fails on the same line when the fix is reverted) |
| An out-of-scope write cited an unrelated ADVISORY record as its reason | `find_approved` also collected `advisory` from records whose scope did not match | The correct reason ("scope not matched") now comes before advisory |

## Hermes-specific settings

Because Hermes's hooks differ from Claude's, five behaviours are configurable
(`hermes config set plugins.entries.metodoloji.settings.<key> <value>`, then a new
session):

| Key | Default | What it does |
|---|---|---|
| `execute_code_guard` | `warn` | `deny`: blocks an `execute_code` write when the file path is not constant (default: warn) |
| `block_gui_tools` | `false` | `true`: rejects `computer_use` entirely (a GUI never sees the file hook) |
| `carry_stop_report` | `true` | Hands the previous session's `stop` report to the model once at the start of the next session |
| `nudge_on_stop` | `false` | A one-off "continue" nudge through `pre_verify` when open work remains (similar to Claude's `Stop`) |
| `include_skill_triggers` | `true` | Appends the skill's `triggers:` words to the registered description (Hermes routes from the description) |

## Hermes differences — how each is handled

| Difference | Handling |
|---|---|
| No `Stop` hook | `on_session_end` writes the report; it is handed to the model **once** at the start of the next session (a SHA-256 marker keeps the same report from repeating). If wanted, `nudge_on_stop` gives a one-off nudge through `pre_verify` |
| `execute_code` writes through a variable path | AST plus constant folding: `p='src/a.py'; open(p,'w')`, `os.path.join`, `Path(...).write_text`, `shutil.copy/move`, `os.rename`, `to_csv/savefig` are resolved. Only paths determined at run time (input/env/argv) cannot be resolved → warn, or `execute_code_guard=deny` |
| `process_manage` (PTY stdin) | The `write`/`submit` actions enter the gate as `terminal`; `list/poll/log/wait` stay free |
| `computer_use` (GUI) | Cannot be gated at the file level; `block_gui_tools=true` rejects it entirely, the default leaves it alone |
| `triggers:` routing | The first 3 trigger words are appended to the registered description; plus the `/metodoloji:<skill>` slash command |

## Known limits

- **`execute_code` run-time paths.** The AST resolves constant assignments,
  `os.path.join`, `Path(...)` and writer calls; only paths coming from `input()`/env/argv
  cannot be resolved. The default is to warn; `execute_code_guard=deny` blocks it.
- **No `Stop` hook.** The report is written in `on_session_end` and handed to the model
  once at the start of the next session (the same report never repeats). Rather than
  nudging continuously through `pre_verify`, this preserves the methodology's "never lock
  the close" rule; `nudge_on_stop=true` optionally approaches Claude's `Stop` behaviour
  (Hermes caps it at 3 nudges).
- **Skill count.** The descriptions of the 48 skills enter the `<available_skills>` list in
  the system prompt. If you only want the gates: `METODOLOJI_HERMES_SKIP_SKILLS=1`.
- **`hermes plugins validate` security scan.** All functional checks pass; the content
  scanner flags *documentation examples* in skill references (a curl example, an `eval`
  snippet, a prompt-injection FAQ example). This blocks only catalog submission, it does
  not affect operation.
- **Scope coverage warning.** This port's own files (`hermes_adapter.py`, `hermes_tools.py`)
  are not inside an approved experiment scope under the methodology discipline;
  `check-plugin.sh` reports this as "outside every approved Code Scope". An E record is
  expected for new code — the tool's own rule.

## Test

```bash
uv run --no-project --with pytest python -m pytest hooks/engine/tests/test_hermes_runtime.py -q
```

36 tests: tool-dictionary mapping, `execute_code` target extraction (including the false
positive), the adapter's block/fail-closed behaviour, a blocked call not entering the audit
trail, the command handlers' package import, and manifest version equality. The
approved-write `NameError` regression lives in `hooks/engine/tests/test_guard.py`.
