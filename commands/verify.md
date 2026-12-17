---
description: Verify whether an experiment record is APPROVED and its gate token is not forged.
---

# /metodoloji:verify — Verify an experiment record

## Progress Visibility

Keep the user oriented while the workflow runs. Progress updates are notifications, not pauses: never wait for a reply and never stop the run to show them.

- At the start of each task, phase or validation group, emit one line: `▶️ {what starts} — {why or related item}`. For task-based work use `▶️ Task X/Y: {task description} — {related AC}`.
- When a task, phase or validation group finishes, emit one line: `✅ {what finished} — {result}`. For implementation tasks use `✅ Task X/Y tamamlandı — testler geçti`.
- During long exploration or analysis, if 10 or more consecutive tool calls pass with no output to the user, emit a 1-2 sentence interim summary: "Şu an X'i inceliyorum çünkü Y".
- Write these lines in {communication_language}. When handing work to a subagent, include these progress rules in the subagent prompt.

Verifies whether the `{project-root}/docs/experiments/<experiment-id>.md` record is
APPROVED and whether the gate token is not forged.

## Usage

```sh
python3 {metodoloji-root}/skills/research-experiment/scripts/run_experiment.py \
  --verify --record {project-root}/docs/experiments/<experiment-id>.md
```

## Meaning of outputs

| Output | Meaning | What to do |
|---|---|---|
| `VERIFIED` | Record is APPROVED and token is valid | the guard allows code writes matching the globs in the record's `Code Scope` field |
| `FORGED` | Token does not match the key | record invalid — no code can be written; regenerate the record (`--record ... --run <command>`) |
| `REJECTED` / other | Did not pass the gate | revise the hypothesis, measure again |
| `ADVISORY-BLOCK` (exit 2) | Token genuine but small sample / n unknown / metric MISMATCH | does **not** unlock code; re-measure in a new record |

Cross-machine note: the gate key is machine-local, so APPROVED on another machine reports FORGED on yours by design — re-run under a new record locally and link with a `Re-Measured-By:` line.

The guard already performs this verification before code is written; this command is for manual checks.

## Harness note

Call every tool by the exact bare name your harness lists, with complete
arguments; if a call is rejected as unknown, re-issue it with the bare name
(never emit a call whose record path is not yet known — resolve it in
text first). Always supply all required parameters; never emit empty
invocation blocks. Write paths with forward slashes on every OS (`C:/...` works in
Bash, PowerShell and Python, while a `C:\...` path collapses in a POSIX
shell). Make probes failure-proof in the dialect of the tool you call —
`Bash`: `|| true`; `PowerShell`: a guarded statement. Never `ls`/`cat` the key
file itself — gate state comes from this command's own output, not from shell
inspection of `~/.metodoloji/`.
