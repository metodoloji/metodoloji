# Jev — optional semantic review

Jev (TypeSafe System One) is a **decision model**, not a language model. It
answers typed questions about a text you send it and returns probabilities. It
does not write code, prose, or a verdict.

This repository uses it for the questions its gates cannot answer mechanically:
*is this theory a mechanism, is this hypothesis falsifiable, does this metric
measure the claim, can this AC fail without a human reading prose.* The answer
is recorded as an **advisory** signal. It never becomes `APPROVED`, `DENY`, a
gate token, or `Gate Evidence`.

> **Jev is not a check.** The repository's checks (`pytest`, `check-plugin.sh`,
> `check-methodology.sh`) stay offline and credential-free. Jev is an optional
> tool you run by hand; when it is unavailable, every gate behaves exactly as
> before.

Spec: `docs/specs/spec-jev-integration/SPEC.md`.

---

## Availability

| Command | Surface | Status |
|---|---|---|
| `jev.py status` | — | available |
| `jev.py cache purge` | — | available |
| `jev.py check-record` | `record-preflight` | available (opt-in) |
| `jev.py check-story` | `story-advisory` | phase 2 — not in this build |
| `jev.py review` | `review-second-opinion` | phase 3 — not in this build |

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

`enabled = true` alone is not enough: with `egress = "off"` (the default) a
surface command exits `3` and performs no I/O. `egress = "redacted"` sends the
artifact text with secrets removed. `egress = "full"` additionally allows raw
diff hunks on the review surface; it never disables secret redaction.

`surfaces` is an allowlist. An empty list means no surface, even when enabled.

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

# Remove cached answers (expired by default; --all for everything)
python3 {metodoloji-root}/hooks/scripts/jev.py cache purge --expired
python3 {metodoloji-root}/hooks/scripts/jev.py cache purge --all --json
```

`check-record` never edits the record. The artifact binds the reviewed bytes by
`target.sha256`; after an edit, re-run. `--note-out -` prints only the advisory
line and is the form a skill wrapper appends to a quality record.

`status --json` is the machine view: effective state per surface, key source,
budget counter, cache entry count. `status` exits `0` even when Jev is disabled —
it is a diagnostic, not a call.

Exit codes for judged surfaces (phases 1–3): `0` answered (with or without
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
- Not a code generator, summarizer, or fixer.
- Not a replacement for the human who owns the record.
- Not allowed in a hook: hooks keep their 10 s / 2 s / 5 s budgets and make no
  network calls.

If a surface report and a human disagree, the human is right and the report is
the thing to fix.
