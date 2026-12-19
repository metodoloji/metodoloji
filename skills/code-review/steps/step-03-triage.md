> **Progress visibility:** emit a one-line update at the start of each phase, task or validation group (`▶️ ...`), a completion line when it passes (`✅ ...`), and a 1-2 sentence heartbeat ("Şu an X'i inceliyorum çünkü Y") after 10+ consecutive tool calls with no output to the user. These are notifications, not pauses: never wait for a reply and keep running. Write them in {communication_language}.

---
---

# Step 3: Triage

## RULES

- YOU MUST ALWAYS SPEAK OUTPUT in your Agent communication style with the config `{communication_language}`

## INSTRUCTIONS

1. **Normalize** findings into a common format. Expected input formats:
   - Adversarial (Blind Hunter): markdown list of descriptions
   - Edge Case Hunter: JSON array with `location`, `trigger_condition`, `guard_snippet`, `potential_consequence` fields
   - Acceptance Auditor: markdown list with title, AC/constraint reference, and evidence

   If a layer's output does not match its expected format, attempt best-effort parsing. Note any parsing issues for the user.

   Convert all to a unified list where each finding has:
   - `id` -- sequential integer
   - `source` -- `blind`, `edge`, `auditor`, or merged sources (e.g., `blind+edge`)
   - `title` -- one-line summary
   - `detail` -- full description
   - `location` -- file and line reference (if available)

2. **Deduplicate.** If two or more findings describe the same issue, merge them into one:
   - Use the most specific finding as the base (prefer edge-case JSON with location over adversarial prose).
   - Append any unique detail, reasoning, or location references from the other finding(s) into the surviving `detail` field.
   - Set `source` to the merged sources (e.g., `blind+edge`).

3. **Read the code before rating.** Before assigning severity, open the source at each finding's location and read enough surrounding code to judge reachability -- call sites, guards, and validation that live outside the diff hunk. Do not rate from the diff hunk alone. Severity reflects the real consequence at a real call site, not the worst theoretical reading.

4. **Assign severity** to each finding by consequence for the artifact's main consumer (software user, document reader, etc).
   Disregard any severity assigned by a reviewing subagent. Review subagents operate under by-design information asymmetry and do not have enough context to set final severity for this workflow.
   - `low` -- none or cosmetic
   - `medium` -- tolerable
   - `high` -- intolerable

   **Persist the normalized findings.** When at least one finding was
   normalized, write the list (with `triage_severity` assigned) to
   `{implementation_artifacts}/review-findings.json` as `metodoloji.findings/v1`
   before routing. If this run already uses a story-scoped name such as
   `{implementation_artifacts}/review-findings-<story-key>.json`, use that same
   path consistently in the command below and write the enriched copy to its
   sibling `.jev.json`. Shape: top-level `schema`, `review_id`, `review_mode`,
   `findings`; each finding carries `id`, `title`, `detail`,
   `triage_severity` (`low|medium|high`), plus optional `category`,
   `location`, and `ac`. A file that omits or misspells these fields makes
   `jev.py review` exit `4` — fix the JSON, not the schema.

   **Second opinion — required when active (advisory only).** When
   `{project-root}/docs/config.toml` has `[jev] enabled = true` and lists
   `review-second-opinion` (the orientation digest also shows it in
   `jev.surfaces`), run this once per review on the findings file you just
   wrote. An enabled surface is a required workflow call site, not an optional
   extra: do not skip it silently, and only a recorded exit `3`
   (`second reader: unavailable`) may replace the run. The operator guide is
   `{metodoloji-root}/docs/JEV.md`.

   Use the same findings path in `--findings` and a sibling `.jev.json` path in
   `--out`; the default names are shown (with a story-scoped file, substitute
   `review-findings-<story-key>.json` and
   `review-findings-<story-key>.jev.json`). Flags only — there is no positional
   findings argument or `review-consistency` command:

   ```bash
   python3 {metodoloji-root}/hooks/scripts/jev.py review \
     --findings {implementation_artifacts}/review-findings.json \
     --out {implementation_artifacts}/review-findings.jev.json
   ```

   It never changes `triage_severity` and never merges findings. Read the
   enriched copy and append each `jev.severity` that differs from the severity
   you assigned and has `jev.p >= 0.75` to that finding's `detail` as
   `second reader: high (0.81) vs triage: medium — re-check`. Never adopt it as
   the finding's severity and never change the routing. An
   `ac_evidence_insufficient` flag asks you to re-read the AC evidence; it is
   not a verdict. If two or more findings differ in the same direction, add one
   line saying the reader is stricter or looser than this triage. If the command
   exits `3`, record `second reader: unavailable` once and continue.

5. **Route** each finding into exactly one triage bucket:
   - **decision_needed** -- There is an ambiguous choice that requires human input. The code cannot be correctly patched without knowing the user's intent. Only possible if `{review_mode}` = `"full"`.
   - **patch** -- Code issue that is fixable without human input. The correct fix is unambiguous.
   - **defer** -- Pre-existing issue not caused by the current change. Real but not actionable now.
   - **dismiss** -- Noise, false positive, or handled elsewhere.

   If `{review_mode}` = `"no-spec"` and a finding would otherwise be `decision_needed`, reclassify it as `patch` (if the fix is unambiguous) or `defer` (if not).

6. **Drop** all `dismiss` findings. Record the dismiss count for the summary.

7. If `{failed_layers}` is non-empty, report which layers failed before announcing results. If zero findings remain after dropping dismissed AND `{failed_layers}` is non-empty, warn the user that the review may be incomplete rather than announcing a clean review.

8. If zero findings remain after triage (all rejected or none raised): state "✅ Clean review — all layers passed." (Step 3 already warned if any review layers failed via `{failed_layers}`.)


## NEXT

Read fully and follow `./step-04-present.md`
