# Jev — opt-in advisory semantic review

Jev (TypeSafe System One) is a **decision model**, not a language model. It
answers typed questions about a text you send it and returns probabilities. It
does not write code, prose, or a verdict.

This repository uses it for the questions its gates cannot answer mechanically:
*is this theory a mechanism, is this hypothesis falsifiable, does this metric
measure the claim, can this AC fail without a human reading prose.* The answer
is recorded as an **advisory** signal. It never becomes `APPROVED`, `DENY`, a
gate token, or `Gate Evidence`.

> **Jev is not a check.** The repository's checks (`pytest`, `check-plugin.sh`,
> `check-methodology.sh`) stay offline and credential-free. Jev is off by
> default and opt-in per project; once a project enables it and lists a
> surface, that surface's call site is required while the answer stays
> advisory. When it is unavailable, every gate behaves exactly as before.

Spec: `docs/specs/spec-jev-integration/SPEC.md`.

---

## Availability

| Command | Surface | Status |
|---|---|---|
| `jev.py status` | — | available |
| `jev.py cache purge` | — | available |
| `jev.py check-record` | `record-preflight` | available (opt-in; required call site when listed) |
| `jev.py check-story` | `story-advisory` | available (opt-in; no shipped call site; calibrated by E-258) |
| `jev.py review` | `review-second-opinion` | available (opt-in; required call site when listed; E-259 calibrated, phase 3 acceptance amended, wired into code review) |
| `jev.py dedupe` | `deferred-dedupe` | available (opt-in; required call site when listed; E-262 15/16, precision 1.00, small-sample caveat) |
| `jev.py check-source` | `external-claims` | available (opt-in; no shipped call site; E-264 20/20, verify genuine) |
| `jev.py grade` | `eval-grading` | available (opt-in; required call site when listed; E-270 20/20 on concrete expectations with the single-question request; E-267 rejected on vague ones, G-02 retired) |

`eval-runner` calls `grade` as a required-when-active pre-pass (advisory, never a grade): `skills/eval-runner/scripts/prepass_cases.py` reads a completed run folder and writes the cases file, and the grader still writes the only `grading.json`.

**Reserved P2 designs — not built.** `handoff-alignment` (`implementation.md`
§14.2) and `audit-batch` (§14.4) have input formats, question criteria and
benches designed, but no command ships and neither appears in `status` or the
`surfaces` allowlist. Both are blocked on their evidence corpus: the local board
yields only 4 real note → record → story pairings (the gate needs 10), and the
local audit log yields 12 real failures across 3 of the 6 classes (the gate
needs 100 rows across all six, from at least two machines). Enabling Jev does
not make either surface callable.

Phase 0 ships the runtime, the question catalog, the offline test suite, and the
diagnostic commands. `check-record` is implemented and stays off until the
project enables it and lists `record-preflight`. Its fixtures and bench are in
`scripts/bench/fixtures/jev/` and `scripts/bench/bench_jev_preflight.py`;
recording live answers (the evidence step) needs `TYPESAFE_API_KEY`.

---

## Turning it on (two switches)

A project consents for itself in `{project-root}/docs/config.toml` — never in the
plugin's `config.toml`, which is shared by every install.

```toml
[jev]
enabled = true
egress = "redacted"          # "off" is the default and sends nothing
surfaces = ["record-preflight"]
model = "jev-1.14.0"         # pinned; jev-latest is rejected
timeout_ms = 2500
max_state_chars = 24000
daily_call_cap = 200
cache_ttl_hours = 168
```

`model` is pinned to a measured version. A model bump requires a new record per
surface that was accepted on live answers, and the surface stays out of
`surfaces` until that record is approved (`implementation.md` §17.3).

`enabled = true` alone is not enough: with `egress = "off"` (the default) a
surface command exits `3` and performs no I/O. `egress = "redacted"` sends the
artifact text with secrets removed. `egress = "full"` additionally allows raw
diff hunks on the review surface; it never disables secret redaction.

Before enabling egress, record the data-handling decision. TypeSafe's published
policy ([data use and retention](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained),
[ZDR](https://help.typesafe.ai/articles/9520184411), accessed 2026-12-07): Jev is not trained on customer inputs
or outputs; processing is in the United States; standard data has no fixed
retention period and is kept as long as necessary, with deletion available on
request; Zero Data Retention is available to every organization on request and
deletes request content once a response is returned. Telemetry (technical logs,
hashes, classifications, usage metrics) contains no input or output content and
may be used to improve the service. A project that needs ZDR, a DPA, or a
specific processing location must arrange that with TypeSafe before it enables
this feature.

`surfaces` is an allowlist and the active-call contract: once a project sets
`enabled = true` and lists a surface, that surface's call site becomes a
required workflow step. "Advisory" describes the authority of the answer — it
never changes a decision — not whether the call may be skipped: the owning
skill must run the command on each applicable invocation or record the
documented exit-`3` unavailable line. An activation whose listed surface is
never called is a workflow defect even while every gate stays green. Enable only
surfaces that have a call site in a skill or command; a configured surface with
no caller is dead config. The operator guide lives at
`{metodoloji-root}/docs/JEV.md` — the project only carries `docs/config.toml`.

Shipped call sites (a listed surface with none of these must stay off):

| Surface | Command | Owning call site |
|---|---|---|
| `record-preflight` | `jev.py check-record` | `skills/research-experiment/SKILL.md` — once on the draft before measurement |
| `review-second-opinion` | `jev.py review` | `skills/code-review/steps/step-03-triage.md` — once per review on the normalized `metodoloji.findings/v1` file |
| `deferred-dedupe` | `jev.py dedupe` | `skills/code-review/steps/step-04-present.md` — once when defer findings were written |
| `eval-grading` | `jev.py grade` | `skills/eval-runner/SKILL.md` — once before spawning the LLM grader |

`story-advisory` (`check-story`) and `external-claims` (`check-source`) have no
shipped skill call site; listing them alone does not place them on a workflow
path. `orient.py` prints the configured surfaces beside readiness
(`jev : enabled (ready) — surfaces: ...`) and exposes the same list as
`jev.surfaces` in its JSON digest, so a skill can tell which call sites apply
without re-reading config.

### Project activation checklist

Run these from `{project-root}` after setting `[jev]` in `docs/config.toml`;
`orient.py` then prints `jev : enabled (ready) — surfaces: ...` with the active
call sites:

```bash
# 1. Key: prefer the private file, readable by owner only
chmod 600 .metodoloji/jev-key

# 2. Config, key, surfaces, budget, cache — selected surfaces must be "on"
python3 {metodoloji-root}/hooks/scripts/jev.py status --json

# 3. Offline request preview (no key, no network, no state written)
python3 {metodoloji-root}/hooks/scripts/jev.py check-record \
  --record docs/experiments/E-<n>.md --dry-run

# 4. First judged call on an enabled surface; confirm the advisory line
python3 {metodoloji-root}/hooks/scripts/jev.py check-record \
  --record docs/experiments/E-<n>.md --note-out -

# 5. Confirm state landed: budget incremented, cache has an entry
python3 {metodoloji-root}/hooks/scripts/jev.py status
ls .metodoloji/jev-budget.json .metodoloji/jev-cache
```

An activated surface without a live call site, or a `status` line reading
`key error (...)` / `off: ...`, means the feature is not actually in use even
when `enabled = true`. Fix the blocker before assuming Jev is active.

---

## Key

The key never goes in `config.toml` (that file is committed).

```bash
export TYPESAFE_API_KEY="…"                     # preferred
# or a private file:
export TYPESAFE_API_KEY_FILE="$PWD/.metodoloji/jev-key"
chmod 600 "$PWD/.metodoloji/jev-key"
```

- `TYPESAFE_API_KEY` wins over the file.
- Without `TYPESAFE_API_KEY_FILE`, `.metodoloji/jev-key` is read when it exists.
- A POSIX file with any group/other permission bit is refused (`key-permissions`)
  rather than read. The message never contains the key.
- `.metodoloji/` is git-ignored as a directory; the key, cache, budget, and memo
  files are therefore never committed.

The key is never written to an artifact, cache entry, budget file, log line, or
error message, and there is no `--key` flag.

---

## What leaves the machine

| Surface (planned) | Sent | Not sent |
|---|---|---|
| record-preflight | `Theory`, `Hypothesis`, `Measurement Metrics`, `Experiment Design`, `Code Scope`, `Control Command`, a short `Raw Samples` note | the rest of the record, the repo, the diff |
| story-advisory | declared tier, AC text/metadata, DoD items, tasks section, scope | the code, unrelated story sections |
| review-second-opinion | finding title/detail/location, triage severity, optional AC text/evidence | a whole patch; only hunks for files a finding names, and only under `egress = "full"` |

Before anything is sent, `jev_runtime.redact_text` removes:

1. secret-shaped paths (`.env*`, `id_rsa*`, `*.pem`, `*.key`, `.metodoloji/`,
   `*secret*`, `*credential*`, `*token*` as path segments);
2. PEM blocks;
3. known token shapes (AWS, `sk-`, GitHub, JWT, Slack, `Bearer`);
4. `KEY=…` / `TOKEN: …` assignment values;
5. high-entropy tokens of 32+ characters.

Prose is left alone: a sentence about "token rotation" survives, and so does
`src/tokenizer.py`. Redaction is idempotent.

TypeSafe's data-retention and processing-location policy is an **open question**
in the spec. Until it is answered in writing for your project, leave `egress` at
`"off"`.

---

## Cost

Jev bills **$0.042 per 1M input tokens**, output free, no free tier. A record
pre-flight is roughly 2,000–4,000 input tokens, so about **$0.0001 per call**;
200 calls a day for a month is well under a dollar. Cost is not the constraint —
egress, latency, and authority are.

The daily cap is a safety valve, not a billing guarantee: concurrent processes
can overshoot by their own count. `0` blocks every call.

---

## Commands

```bash
# What is configured, is a key present, how much budget/cache is left?
python3 {metodoloji-root}/hooks/scripts/jev.py status
python3 {metodoloji-root}/hooks/scripts/jev.py status --json --project-root /path/to/project

# Pre-flight an E draft. `--dry-run` builds and redacts the request locally:
# no key, no network, no cache, no budget file.
python3 {metodoloji-root}/hooks/scripts/jev.py check-record \
  --record docs/experiments/E-119.md --dry-run

# The judged run (needs enabled + egress + the surface allowlisted):
python3 {metodoloji-root}/hooks/scripts/jev.py check-record \
  --record docs/experiments/E-119.md --artifact auto
python3 {metodoloji-root}/hooks/scripts/jev.py check-record \
  --record docs/experiments/E-119.md --note-out -

# Bench plumbing (synthetic is not evidence; the field-presence control must fail)
python3 {metodoloji-root}/scripts/bench/bench_jev_preflight.py --transport synthetic
python3 {metodoloji-root}/scripts/bench/bench_jev_preflight.py --broken
# Replay recorded live answers without calling the service again:
python3 {metodoloji-root}/scripts/bench/bench_jev_preflight.py \
  --transport fixture --answers scripts/bench/fixtures/jev/recorded-answers.jsonl
# Story advisory (phase 2 core: tier, AC testability, DoD observability, task scope)
python3 {metodoloji-root}/hooks/scripts/jev.py check-story \
  --story docs/development/stories/S-016.md --dry-run
python3 {metodoloji-root}/hooks/scripts/jev.py check-story \
  --story docs/development/stories/S-016.md --artifact auto --note-out -

# Phase 2 story bench (synthetic is plumbing; live answers are the evidence)
python3 {metodoloji-root}/scripts/bench/bench_jev_story.py --transport synthetic
python3 {metodoloji-root}/scripts/bench/bench_jev_story.py --broken
# After a live recording writes story-answers.jsonl:
python3 {metodoloji-root}/scripts/bench/bench_jev_story.py \
  --transport fixture --answers scripts/bench/fixtures/jev/story-answers.jsonl

# Review second opinion (phase 3: severity agreement, AC evidence, duplicates)
python3 {metodoloji-root}/hooks/scripts/jev.py review \
  --findings docs/quality/QR-003-findings.json --dry-run
python3 {metodoloji-root}/hooks/scripts/jev.py review \
  --findings docs/quality/QR-003-findings.json --artifact auto --out /tmp/enriched.json
python3 {metodoloji-root}/hooks/scripts/jev.py review \
  --findings docs/quality/QR-003-findings.json --diff /tmp/review.patch --note-out -

# External-claims bench (synthetic is plumbing; live answers are the evidence)
python3 {metodoloji-root}/scripts/bench/bench_jev_source.py --transport synthetic
python3 {metodoloji-root}/scripts/bench/bench_jev_source.py --broken

# Deferred-dedupe bench (synthetic is plumbing; live answers are the evidence)
python3 {metodoloji-root}/scripts/bench/bench_jev_dedupe.py --transport synthetic
python3 {metodoloji-root}/scripts/bench/bench_jev_dedupe.py --broken

# Phase 3 review bench (synthetic is plumbing; live answers are the evidence)
python3 {metodoloji-root}/scripts/bench/bench_jev_review.py --transport synthetic
python3 {metodoloji-root}/scripts/bench/bench_jev_review.py --broken
# After a live recording writes review-answers.jsonl:
python3 {metodoloji-root}/scripts/bench/bench_jev_review.py \
  --transport fixture --answers scripts/bench/fixtures/jev/review-answers.jsonl

# Gate-format replay: one semantic_flag_rate=(x/y) line plus raw samples
python3 {metodoloji-root}/scripts/bench/bench_jev_preflight.py \
  --transport fixture --answers scripts/bench/fixtures/jev/recorded-answers.jsonl \
  --gate --samples docs/experiments/E-255/raw/samples.jsonl
python3 {metodoloji-root}/scripts/bench/bench_jev_preflight.py --broken --gate
# Routing determinism contract (E-256)
python3 {metodoloji-root}/scripts/bench/bench_jev_routing.py \
  --samples docs/experiments/E-256/raw/samples.jsonl
python3 {metodoloji-root}/scripts/bench/bench_jev_routing.py --broken

# Remove cached answers (expired by default; --all for everything)
python3 {metodoloji-root}/hooks/scripts/jev.py cache purge --expired
python3 {metodoloji-root}/hooks/scripts/jev.py cache purge --all --json
```

`order_swap_stability` is reported as N/A: Choice criteria are a keyed map in
the API, so there is no option order to reverse.

`check-record` never edits the record. The artifact binds the reviewed bytes by
`target.sha256`; after an edit, re-run. `--note-out -` prints only the advisory
line and is the form a skill wrapper appends to a quality record.

`check-source --claim "..." --quote "..." --source-type docs` asks two
questions: does the quote support the claim, and does it contradict it. A
contradiction at `noul >= 0.80` wins and reports `source_contradicts`
(needs-review); otherwise support at `>= 0.35` reports `source_supports`
(advisory); otherwise the result is `unclear`. The first single-question run
conflated unrelated with contradictory quotes (12/24), which is why the split
exists. E-263 measured 19/24 with the old 0.80 support band: contradictions and
unclear cases were perfect, but five paraphrase supports (0.15-0.74) fell into
unclear. E-264 pre-registered 0.35 and measured 20/20 on 20 held-out cases
(verify genuine, Wilson 0.84), so 0.35 ships. A third question,
`describes_other_version >= 0.70`, adds an advisory `source_stale` note; E-265
pre-registered 0.85 and measured 19/20 (verify genuine). E-266 replayed the
E-264 set under all three questions at 20/20, so the extra request does not cost
verdict accuracy. `source_type` is supplied by the caller (`--source-type`), not
judged by the reader.

`dedupe --entries docs/development/native/deferred-work.md` reads open
`### DW-N:` blocks, pairs entries that share a file or two significant words
(capped at 8), and reports `same_work >= 0.85` as a duplicate candidate. It never
writes the ledger and never closes or merges anything; the human still runs
`python3 {metodoloji-root}/skills/code-review/scripts/deferred-work.py --add`
or `--close`. With no candidate pairs it exits 0 without a
network call. E-262 measured 15/16 (0.94), precision 1.00, recall 0.875; the
exact-title control measured 8/16. The amended acceptance is point accuracy
>= 0.85 plus precision 1.00: a missed duplicate leaves the ledger alone, while a
false candidate sends a human to merge different work. Verify still prints
ADVISORY-BLOCK on n=16 (Wilson lower 0.72) as a disclosed caveat. The surface
stays off unless a project explicitly lists `deferred-dedupe`. When enabled, the
code-review defer step runs it once after writing deferred entries and shows the
advisory line; it never merges or closes anything without a human decision.

`review` never changes a finding's `triage_severity` and never merges findings.
It reads a `metodoloji.findings/v1` file (1–40 findings) and, with `--out`,
writes an enriched copy that adds `jev: {severity, p, flags[]}` per finding.
`--diff` is ignored under `egress = "redacted"` for findings without a matching
hunk; only hunks for files a finding names are eligible, capped at 80 lines.
A severity line appears only when the reader disagrees and its probability is
`>= 0.75`; duplicates are advisory only.

Both live runs (E-259 at prompt v5 and E-260 at v6) disagreed with the labelled
severity by exactly one level on every miss; neither produced a low↔high
inversion. The filename control produced 4 two-level inversions in the same 30
findings, so adjacent disagreement is the reader's error mode and inversion is
the control's. Exact agreement was 0.80 and 0.77; the ordinal distance was 0.20
and 0.23 levels. E-260's anchors were reverted at v7 because they did not help,
so the shipped prompt is the one E-259 measured.

`status --json` is the machine view: effective state per surface, key source,
budget counter, cache entry count. `status` exits `0` even when Jev is disabled —
it is a diagnostic, not a call.

Exit codes for judged surfaces (phases 1–4): `0` answered (with or without
signals), `3` unavailable, `4` usage/config, `5` internal. No exit code is a
denial; skill wrappers append `|| true` and continue.

---

## Troubleshooting

| `status` shows | Meaning | Fix |
|---|---|---|
| `enabled false` | project has not opted in | set `[jev] enabled = true` in `docs/config.toml` |
| `egress off` | second switch is closed | set `egress = "redacted"` |
| `key absent` | no env var and no file | export `TYPESAFE_API_KEY` or create `.metodoloji/jev-key` |
| `key error (key-permissions)` | file is group/other readable | `chmod 600 .metodoloji/jev-key` |
| `key error (key-invalid)` | empty, too long, or control characters | replace the key value |
| surface `off: surface-not-allowed` | not in the allowlist | add it to `surfaces` |
| `budget 200/200` | daily cap reached | wait for UTC midnight or raise `daily_call_cap` |
| `401` / `unauthorized` | key rejected; memoized 24 h | fix the key; a key change clears the memo |
| `402` / `payment-required` | account balance is empty; memoized 24 h | top up at typesafe.ai |
| `429` / `529` | rate limited or overloaded | one automatic retry, then `unavailable`; continue |
| `timeout` / `network` | no connection within `timeout_ms` | check connectivity; never blocks a gate |
| `invalid-question` | a malformed catalog entry | a bug — file it; do not retry blindly |

Cache entries live in `.metodoloji/jev-cache/` and hold **answers only**, never
the state that produced them. The memo lives in `.metodoloji/jev-state.json`;
the budget in `.metodoloji/jev-budget.json`.

---

## What this is not

- Not a gate, not a check, not an approval.
- Not optional once a project lists a surface: skipping an active call site
  silently is a workflow defect, even though the answer stays advisory.
- Not a code generator, summarizer, or fixer.
- Not a replacement for the human who owns the record.
- Not allowed in a hook: hooks keep their 10 s / 2 s / 5 s budgets and make no
  network calls.

If a surface report and a human disagree, the human is right and the report is
the thing to fix.
