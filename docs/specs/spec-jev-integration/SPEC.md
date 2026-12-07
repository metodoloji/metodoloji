---
id: SPEC-jev-integration
companions:
  - implementation.md
  - questions.md
sources:
  - ../../research/technical-jev-integration-research-2026-12-05.md
  - ../../design/experiment-integrity.md
---

> **Canonical contract.** This SPEC and the files in `companions:` are the complete, preservation-validated contract for what to build, test, and validate. Source documents listed in frontmatter are for traceability only — consult them only if you need narrative rationale or prose color this contract intentionally omits.

# Jev (TypeSafe) integration — semantic review outside the gate

## Why

**An opportunity to capture, bounded by a doctrinal constraint.** `metodoloji`'s
gates decide mechanically: HMAC-verified records, computed statistics, digest
freshness. Its own design record says the remaining questions — *is this theory
a mechanism, is this hypothesis falsifiable, does this metric measure the claim,
is this AC testable* — are judgement, and today only a human or a reviewing
agent answers them, with the gate lending its authority to prose it never
examined (`docs/design/experiment-integrity.md`). Jev is a cheap, calibrated
decision model that answers typed questions without generating prose. The
opportunity is to turn those unexamined judgements into a reproducible,
explicitly non-binding signal. The constraint is that the gate must not absorb
it: if Jev ever produces `APPROVED`, `DENY`, or a token, the methodology gains a
new fabrication surface instead of closing one.

Affected: researchers writing `E` records, authors writing Tier 1–3 stories,
and reviewers triaging findings before a QR decision.

## Capabilities

- **CAP-1 — Consent-gated semantic review CLI**
  - **intent:** A project can enable one optional CLI (`hooks/scripts/jev.py`) that answers typed judgement questions about one artifact per invocation.
  - **success:** With `[jev] enabled = false` (default) or `egress = "off"`, a surface command performs zero network I/O and exits `3` (`status` still answers, exit `0`); with the block enabled and a key present, one invocation returns a `metodoloji.judgment/v1` artifact.

- **CAP-2 — Record pre-flight**
  - **intent:** A researcher can run a pre-flight on an `E` draft and see which of theory/hypothesis/metric/design/scope/control is semantically weak before measuring.
  - **success:** `jev.py check-record` turns 40 labeled drafts into per-question signals with recall ≥ 0.80 and false-positive rate ≤ 0.10, while the field-presence control (`--broken`) stays below 0.80 recall.

- **CAP-3 — Story tier and testability advisory**
  - **intent:** An author can see when a story's content implies a stricter rigor tier than it declares, or when an AC cannot produce pass/fail without a human reading prose.
  - **success:** On 60 labeled stories, tier-understatement recall ≥ 0.85 with false-positive rate ≤ 0.10; the model never sets a tier, it only reports `implied_tier` for the code to compare.

- **CAP-4 — Independent review second opinion**
  - **intent:** A reviewer can ask a reader that is not one of the review subagents to rate a finding's consequence and to check whether AC evidence actually demonstrates the AC.
  - **success:** Jev's severity agrees with the human label on ≥ 0.75 of 30 labeled findings, no finding is rated two levels away (no low↔high inversion), and disagreement is surfaced as a re-check line — never as an assigned severity. The point estimate governs; the 95% Wilson bound is reported as a confidence note because exact agreement on an ordinal judgment task cannot reach it at n=30 (E-259, E-260).

- **CAP-5 — Reproducible judgment artifacts**
  - **intent:** Any Jev signal can be traced to the exact request that produced it, months later, without storing the source text.
  - **success:** Every artifact carries `request_sha256`, `state_sha256`, `model_answered`, `prompt_version`, and `asked_at`; a recorded request replays from cache to byte-identical signals.

- **CAP-6 — Safe egress**
  - **intent:** No secret, credential, or `.metodoloji/` content can leave the machine through this feature, and a project can see and cap what does leave.
  - **success:** A 20-pattern secret fixture leaks zero values; `config.toml` never contains a key; the daily call cap is enforced from `.metodoloji/jev-budget.json`; every redaction is idempotent.

- **CAP-7 — Offline, fail-open by construction**
  - **intent:** The repository's existing checks and every hook stay offline and credential-free; Jev failure never changes a gate decision.
  - **success:** The full pytest suite passes without network access, with Jev's test module rejecting `socket.create_connection` and `urllib.request.urlopen` and clearing the key variables; `grep -r "urllib" hooks/engine` finds no import; killing the network, removing the key, or returning HTTP `402` leaves every gate verdict unchanged and prints one `unavailable` line.

- **CAP-8 — Measured adoption**
  - **intent:** The integration is accepted only through the repository's own evidence rules, separating model quality from routing code.
  - **success:** Two records exist: an `experiment` for Jev's semantic quality and a `contract` for fixture-driven routing; `scripts/bench/bench_jev_preflight.py` reports both and refuses a control that passes.

## Constraints

- **Never a decision.** No artifact, field, log line, or exit code may be `APPROVED`, `DENY`, `REJECTED`, or a gate token. Jev output is input to a human/agent judgement, never a verdict.
- **No network inside hooks or engine modules.** `hooks/engine/**` imports no HTTP client; PreToolUse (10 s), PostToolUse (2 s) and Stop (5 s) budgets are untouched. All network code lives in one CLI.
- **Stdlib only.** `pyproject.toml` keeps `dependencies = []`; transport is `urllib.request`.
- **Offline CI.** Tests never call the network; transport is injected and replayed from fixtures.
- **Consent is per project.** Configuration is read from `{project-root}/docs/config.toml` `[jev]`, the layer a target project owns — not from `[hooks]`, which a project must not be able to relax.
- **Default off, twice.** `enabled = false` and `egress = "off"` are both required before any byte leaves; enabling one is not enough.
- **Pinned model.** `model` matches `^jev-\d+\.\d+\.\d+$`; `jev-latest` is rejected. A version change requires a new record **per surface** that was accepted on live answers (a routing-only surface re-verifies its contract), and the surface stays out of `surfaces` until that record is approved.
- **Secrets never in config or logs.** The key comes from `TYPESAFE_API_KEY` or a `0600` file; it is never printed, echoed in an error, or included in an artifact.
- **Only the fields a question needs.** State is assembled per surface from extracted fields, never the whole record, story, or patch.
- **Diff hunks are opt-in and full-egress only.** `review --diff` is empty by default; under `egress = "redacted"` the argument is ignored and the artifact records `diff_omitted = "egress-redacted"`; only `egress = "full"` reads the diff, and redaction still applies.
- **Prompt text has one home.** Every instruction, criterion, threshold and signal code lives in `hooks/scripts/jev_questions.py` with a `prompt_version`; any edit bumps it and invalidates the cache.
- **Mechanical checks stay mechanical.** Counting, arithmetic, statistics, dates, `file:line` resolution, glob matching, and HMAC verification are never asked of the model.
- **Fail-open, loudly.** Missing key, `401`, `402`, timeout, DNS, `5xx`, or malformed response produce one `unavailable` line and a non-blocking exit; no retry loop.
- **Data handling is disclosed, not assumed.** TypeSafe's published policy (Help Center, accessed 2026-12-07): Jev is not trained on customer inputs or outputs; processing is in the United States; standard data has no fixed retention period and is kept as long as necessary; Zero Data Retention is available to every organization on request. `egress` stays `off` by default; a project enables it only after accepting those terms. Projects needing ZDR or a DPA must arrange it with TypeSafe before enabling.

## Non-goals

- No `APPROVED`/`DENY`/token production, no write to `Gate Evidence`, no participation in `guard`, `quality`, `deploy`, or `run_experiment.py --verify`.
- No hook-time Jev call, no asynchronous judge inside PostToolUse, no engine-side cache reader (first phase).
- No text generation, summary, rationale, or fix suggestion from Jev; the agent or human still writes those.
- No SDK dependency, no new runtime, no telemetry, no image/`Box` support in this SPEC, no `TypeSafe-Danger-Zone-*` headers. Revisiting image input requires a new SPEC, not an extension of this one.
- No automatic tier change, severity assignment, finding merge, record close, or backlog action.
- No `run_experiment.py --semantic-check` flag: it would put a network surface inside the gate script. The pre-flight is a separate CLI command (`implementation.md` §19).
- P1 surfaces (`eval-runner`, deferred-work, external claims) are built in phase 4 and stay opt-in. P2 (`audit-batch`, `handoff-alignment`) remains reserved design only (§14.2, §14.4 in `implementation.md`) and ships no command.

## Success signal

On the 40-draft bench, record pre-flight flags seeded semantic defects with recall ≥ 0.80 and false-positive rate ≤ 0.10 while the field-presence control fails the same threshold; the complete test suite passes without network access, with Jev's test module rejecting `socket.create_connection` and `urlopen`; and a disabled project's `jev.py status` proves zero calls and zero cache entries. A reviewer reading a QR sees a `Semantic Review` section whose line says *advisory*, names the model and request hash, and cannot be mistaken for a gate approval.

## Assumptions

- The Jev API contract, answer shapes, and $0.042/1M-input-token price in the research report still hold at implementation time; the model is `jev-1.14.0`.
- `max_state_chars = 24000` carries enough field text for the P0 questions; the bench verifies this rather than assuming it.
- Python 3.11+ is available (repository baseline) and `tomllib` resolves the project config.
- The target project can write `docs/config.toml` and `.metodoloji/`; both are already trusted locations in this repository.
- Humans remain the authority for every semantic judgement; Jev's role is to make that judgement cheaper and more consistent, not to replace it.

## Open Questions

None. The data-handling, diff, `Box`/image and model-supersession questions are
resolved above; reopening any of them needs a new SPEC or a recorded decision.
