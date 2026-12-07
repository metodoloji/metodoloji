#!/usr/bin/env python3
"""The single home for every Jev question, criterion, band, and signal code.

Nothing else in the tree may spell an instruction or a threshold. The catalog
is data, not behavior: `jev_runtime.ask()` receives fully built question dicts,
and surface code reads this module to build them. Editing any string here
requires bumping PROMPT_VERSION, which invalidates every cache entry by
construction (the cache key binds the version).

Spec: docs/specs/spec-jev-integration/questions.md
"""

from __future__ import annotations

SCHEMA_ARTIFACT = "metodoloji.judgment/v1"
SCHEMA_CACHE = "metodoloji.jev-cache/v1"
SCHEMA_BUDGET = "metodoloji.jev-budget/v1"
SCHEMA_FINDINGS = "metodoloji.findings/v1"

# Bump on any change to an instruction, criterion, band, or signal code.
PROMPT_VERSION = 17

NOUL = "noul"
CHOICE = "choice"
SCORE = "score"

# A single request carries at most this many questions; surfaces chunk above it.
MAX_QUESTIONS = 64
# Per-field cap before the total `max_state_chars` budget is applied.
MAX_FIELD_CHARS = 4000

SURFACES = {
    "record-preflight": {
        "command": "check-record",
        "phase": 1,
        "description": "semantic pre-flight of an E record draft",
    },
    "story-advisory": {
        "command": "check-story",
        "phase": 2,
        "description": "implied rigor tier and AC/DoD testability",
    },
    "review-second-opinion": {
        "command": "review",
        "phase": 3,
        "description": "independent severity and AC-evidence reading",
    },
    "eval-grading": {"command": "grade", "phase": 4,
                     "description": "advisory pre-pass over an eval transcript and its expectations"},
    "deferred-dedupe": {"command": "dedupe", "phase": 4,
                        "description": "semantic duplicate candidates in the deferred-work ledger"},
    "external-claims": {
        "command": "check-source",
        "phase": 4,
        "description": "reserved",
    },
}

NOUL_CRITERIA = {
    "true": "names the condition the field must meet",
    "false": "does not name that condition",
}


def _noul(entry_id, surface, instruction, true, false, requires, bands,
          skip=None, per_item=None):
    return {
        "id": entry_id,
        "surface": surface,
        "type": NOUL,
        "instruction": instruction,
        "criteria": {"true": true, "false": false},
        "polarity": "defect",
        "bands": bands,
        "requires": requires,
        "skip": skip,
        "per_item": per_item,
        "options": (),
    }


def _choice(entry_id, surface, instruction, options, criteria, polarity, bands,
            requires, skip=None, per_item=None):
    return {
        "id": entry_id,
        "surface": surface,
        "type": CHOICE,
        "instruction": instruction,
        "criteria": criteria,
        "polarity": polarity,
        "bands": bands,
        "requires": requires,
        "skip": skip,
        "per_item": per_item,
        "options": options,
    }


QUESTION_SPECS = {
    # ── record-preflight ────────────────────────────────────────────────
    "theory_is_mechanism": _noul(
        "R-01", "record-preflight",
        "Does record.theory name a mechanism, or a cited framework, that "
        "predicts the effect record.hypothesis measures?",
        "names a causal mechanism or a cited framework and states the effect "
        "it predicts",
        "restates the goal, the desired outcome, or an appeal to best "
        "practice, with no mechanism",
        ("theory", "hypothesis"),
        (
            {"code": "theory_not_mechanism", "at": 0.85,
             "severity": "needs-review",
             "message": "theory restates the goal without a mechanism"},
            {"code": "theory_unclear", "at": 0.30, "severity": "advisory",
             "message": "theory's mechanism is unclear"},
        ),
    ),
    "hypothesis_is_falsifiable": _noul(
        "R-02", "record-preflight",
        "Does record.hypothesis name a metric, a comparison direction, and a "
        "threshold, so that one measurement could contradict it?",
        "names a metric, a comparison direction, and a threshold a single run "
        "could miss",
        "asks a question, states a goal, or names no threshold a result could "
        "miss",
        ("hypothesis",),
        (
            {"code": "hypothesis_not_falsifiable", "at": 0.85,
             "severity": "needs-review",
             "message": "no metric, direction, or threshold a single run could miss"},
            {"code": "hypothesis_unclear", "at": 0.30, "severity": "advisory",
             "message": "falsifiability of the hypothesis is unclear"},
        ),
    ),
    "metric_matches_claim": _noul(
        "R-03", "record-preflight",
        "Does record.metrics measure the same quantity, in the same unit, as "
        "record.hypothesis?",
        "same quantity and same unit",
        "a proxy, a different unit, or a renamed metric",
        ("metrics", "hypothesis"),
        (
            {"code": "metric_mismatch", "at": 0.85, "severity": "needs-review",
             "message": "metrics name a different quantity or unit than the hypothesis"},
            {"code": "metric_unclear", "at": 0.30, "severity": "advisory",
             "message": "metric-to-claim correspondence is unclear"},
        ),
    ),
    "design_can_measure_claim": _noul(
        "R-04", "record-preflight",
        "Could record.design, exactly as written, produce the measurement "
        "record.metrics names over the inputs it names?",
        "the procedure produces that metric over those inputs",
        "measures a different quantity, samples the wrong population, or "
        "cannot produce the metric",
        ("design", "metrics"),
        (
            {"code": "design_cannot_measure", "at": 0.85,
             "severity": "needs-review",
             "message": "design cannot produce the metric the hypothesis names"},
            {"code": "design_unclear", "at": 0.30, "severity": "advisory",
             "message": "whether the design produces the metric is unclear"},
        ),
    ),
    "scope_names_behavior": _noul(
        "R-05", "record-preflight",
        "Does record.code_scope include at least one path where the behaviour "
        "record.hypothesis measures is implemented?",
        "names a product path that implements the behaviour",
        "names only docs, benches, or unrelated paths",
        ("code_scope", "hypothesis"),
        (
            {"code": "scope_mismatch", "at": 0.85, "severity": "needs-review",
             "message": "code scope names no path where the measured behaviour lives"},
            {"code": "scope_unclear", "at": 0.30, "severity": "advisory",
             "message": "scope-to-behaviour correspondence is unclear"},
        ),
        skip="empty-code-scope",
    ),
    "control_is_weaker": _noul(
        "R-06", "record-preflight",
        "Would the implementation run by record.control_command fail the "
        "threshold in record.metrics?",
        "describes a broken variant that cannot meet the threshold",
        "is absent, or describes a variant that would also pass",
        ("control_command", "metrics"),
        (
            {"code": "control_not_weaker", "at": 0.41,
             "severity": "needs-review",
             "message": "control would also meet the threshold"},
            {"code": "control_unclear", "at": 0.30, "severity": "advisory",
             "message": "whether the control fails the threshold is unclear"},
        ),
        skip="no-control",
    ),
    "record_kind_fit": _choice(
        "R-07", "record-preflight",
        "Which record kind fits the claim in record.hypothesis and "
        "record.metrics?",
        ("experiment", "contract"),
        {
            "experiment": "a stochastic claim whose result could have come out "
            "otherwise",
            "contract": "a deterministic test over a closed input set, "
            "claiming 100%",
        },
        "mismatch",
        (
            {"code": "record_kind_mismatch", "at": 0.70,
             "severity": "needs-review",
             "message": "declared kind does not fit the claim"},
        ),
        ("record_kind", "hypothesis", "metrics"),
    ),
    "claim_vs_evidence": {
        "id": "R-08",
        "surface": "record-preflight",
        "type": SCORE,
        "instruction": "How does the evidence named in record.design and "
        "record.raw_samples_note compare with the claim in "
        "record.hypothesis?",
        "criteria": {
            "0": "the evidence claims more than the measurement supports",
            "1": "the evidence and the claim are proportionate",
            "2": "the evidence is weaker or more conservative than the claim",
        },
        "polarity": "defect",
        "bands": (
            {"code": "claim_over_reaches", "at": 0.70,
             "severity": "needs-review",
             "message": "evidence claims more than the measurement supports"},
        ),
        "requires": ("design", "raw_samples_note", "hypothesis"),
        "skip": "no-evidence",
        "per_item": None,
        "options": ("0", "1", "2"),
    },
    # ── story-advisory ──────────────────────────────────────────────────
    "implied_tier": _choice(
        "S-01", "story-advisory",
        "Which rigor tier does the risk in this story's acceptance criteria "
        "and tasks justify?",
        ("1", "2", "3"),
        {
            "1": "docs-only, trivial copy or style, or a hotfix that restores "
            "existing behaviour; no new stochastic, security, or core-path "
            "behaviour",
            "2": "a feature or refactor on an existing path; unit tests "
            "possible; no probabilistic, security-critical, or ML behaviour",
            "3": "probabilistic or statistical claims, security surface, core "
            "data or API contracts, or ML behaviour",
        },
        "understatement",
        (
            {"code": "tier_understated", "at": 0.80, "severity": "needs-review",
             "message": "content implies a stricter tier than declared"},
        ),
        ("acs", "tasks", "declared_tier"),
    ),
    "ac_is_testable": _noul(
        "S-02", "story-advisory",
        "Can the Verify value of {subject} produce a pass/fail result without "
        "a human reading prose?",
        "a command, a test id, or an assertion that fails when the behaviour "
        "is absent",
        "manual inspection, a screenshot, 'looks right', or a checkbox",
        ("verify",),
        (
            {"code": "ac_not_testable", "at": 0.70, "severity": "needs-review",
             "message": "AC has no machine-decidable verification"},
            {"code": "ac_testability_unclear", "at": 0.30,
             "severity": "advisory",
             "message": "AC verification is only partly decidable"},
        ),
        skip="no-verify",
        per_item="ac",
    ),
    "dod_is_observable": _noul(
        "S-03", "story-advisory",
        "Does this Definition of Done item name an observable outcome rather "
        "than an activity?",
        "names a state a third party could check",
        "names an activity such as 'reviewed', 'considered', or 'tested'",
        ("text",),
        (
            {"code": "dod_not_observable", "at": 0.70,
             "severity": "needs-review",
             "message": "DoD item names an activity, not an outcome"},
            {"code": "dod_observability_unclear", "at": 0.30,
             "severity": "advisory",
             "message": "DoD outcome is only partly observable"},
        ),
        per_item="dod",
    ),
    "task_outside_scope": _noul(
        "S-04", "story-advisory",
        "Does any task in story.tasks require writing a path that "
        "story.code_scope does not cover?",
        "at least one task writes a path outside the declared scope",
        "every task's writes fall inside the declared scope",
        ("tasks", "code_scope"),
        (
            {"code": "task_outside_scope", "at": 0.70,
             "severity": "needs-review",
             "message": "a task writes outside the declared code scope"},
            {"code": "task_scope_unclear", "at": 0.30, "severity": "advisory",
             "message": "task-to-scope coverage is unclear"},
        ),
        skip="no-scope",
    ),
    # ── review-second-opinion ───────────────────────────────────────────
    "severity": _choice(
        "V-01", "review-second-opinion",
        "For finding {subject}, what is the consequence for the artifact's "
        "main consumer if finding.detail is true at finding.location?",
        ("low", "medium", "high"),
        {
            "low": "none or cosmetic",
            "medium": "tolerable",
            "high": "intolerable",
        },
        "disagreement",
        (
            {"code": "severity_disagreement", "at": 0.75,
             "severity": "needs-review",
             "message": "second reader disagrees with triage severity — re-check"},
        ),
        ("title", "detail", "location", "triage_severity"),
        per_item="finding",
    ),
    "needs_human_intent": _noul(
        "V-02", "review-second-opinion",
        "For finding {subject}, can this finding be fixed without knowing "
        "the author's intent?",
        "the correct fix is unambiguous",
        "two reasonable fixes produce different behaviour",
        ("detail", "location"),
        (
            {"code": "needs_author_intent", "at": 0.70,
             "severity": "needs-review",
             "message": "fix depends on author intent"},
            {"code": "intent_unclear", "at": 0.30, "severity": "advisory",
             "message": "whether the fix needs author intent is unclear"},
        ),
        per_item="finding",
    ),
    "evidence_supports_ac": _noul(
        "V-03", "review-second-opinion",
        "For finding {subject}, does finding.ac.evidence demonstrate the "
        "behaviour finding.ac.text requires?",
        "the evidence exercises that behaviour",
        "only proves that a file, test, or screenshot exists",
        ("ac",),
        (
            # Calibrated by E-259: sufficient evidence measured p <= 0.18,
            # insufficient evidence p >= 0.35 on the 15 AC fixtures.
            {"code": "ac_evidence_insufficient", "at": 0.35,
             "severity": "needs-review",
             "message": "AC evidence proves existence, not the behaviour"},
            {"code": "ac_evidence_unclear", "at": 0.25, "severity": "advisory",
             "message": "AC evidence is only partly demonstrative"},
        ),
        skip="no-ac",
        per_item="finding",
    ),
    "same_defect": _noul(
        "V-04", "review-second-opinion",
        "Are finding_a.detail and finding_b.detail the same defect?",
        "one fix in one place would resolve both",
        "two different causes, even in the same file",
        ("detail",),
        (
            {"code": "possible_duplicate", "at": 0.80, "severity": "advisory",
             "message": "possible duplicate finding"},
        ),
        per_item="pair",
    ),
    "same_work": _noul(
        "V-05", "deferred-dedupe",
        "Are deferred entries {subject} the same work?",
        "one change would close both",
        "different changes close them",
        ("title",),
        (
            {"code": "duplicate_candidate", "at": 0.85, "severity": "advisory",
             "message": "possible duplicate deferred item"},
        ),
        per_item="pair",
    ),
    "supports_claim": _noul(
        "C-01", "external-claims",
        "Does the quoted passage support the claim as stated?",
        "the quote states or directly entails the claim",
        "the quote is unrelated, weaker, or asserts something else",
        ("claim", "quote"),
        (
            {"code": "source_supports", "at": 0.35, "severity": "advisory",
             "message": "quote supports the claim"},
        ),
    ),
    "describes_other_version": _noul(
        "C-03", "external-claims",
        "Does the quoted passage describe a different version or a superseded "
        "behaviour than the claim names?",
        "a different version, or behaviour the current release replaced",
        "the same version, or explicitly version-independent behaviour",
        ("claim", "quote"),
        (
            {"code": "source_stale", "at": 0.70, "severity": "advisory",
             "message": "quote may describe a different or superseded version"},
        ),
    ),
    "contradicts_claim": _noul(
        "C-02", "external-claims",
        "Does the quoted passage contradict the claim as stated?",
        "the quote asserts the opposite of the claim",
        "the quote is unrelated, weaker, or consistent with the claim",
        ("claim", "quote"),
        (
            {"code": "source_contradicts", "at": 0.80,
             "severity": "needs-review",
             "message": "quote contradicts the claim"},
        ),
    ),
    # ── eval-grading ─────────────────────────────────────────────────────
    "expectation_result": _choice(
        "G-01", "eval-grading",
        "For expectation {subject}, does the transcript show the expectation "
        "being met?",
        ("pass", "fail", "unclear"),
        {
            "pass": "the transcript contains the required behaviour",
            "fail": "the behaviour is absent or different",
            "unclear": "the transcript does not show enough",
        },
        "disagreement",
        (
            {"code": "expectation_doubted", "at": 0.60, "severity": "advisory",
             "message": "the reader doubts this expectation"},
        ),
        ("input", "expectation", "transcript", "artifacts"),
    ),
}

# Keys reserved for phase 4; kept here so a surface cannot invent a new name.
RESERVED_QUESTION_KEYS = (
    # G-02 was built and retired: E-267 produced no positive, E-269 measured
    # 0.30 with four strong assertions flagged weak. Do not re-add it to the
    # request without a new held-out experiment.
    "would_wrong_output_pass",
    "source_type",
    "recency_relevant",
    "failure_class",
    "semantic_alignment",
)


def base_key(key: str) -> str:
    """`ac_is_testable.AC-001` → `ac_is_testable`."""
    return str(key).split(".", 1)[0]


def spec_for(key: str) -> dict | None:
    return QUESTION_SPECS.get(base_key(key))


def surface_for(key: str) -> str | None:
    spec = spec_for(key)
    return spec["surface"] if spec else None


def question_payload(spec: dict, subject: str | None = None) -> dict:
    """The wire shape of one question (`model` is added by the request body)."""
    instruction = spec["instruction"]
    if subject is not None:
        instruction = instruction.replace("{subject}", subject)
    criteria = spec["criteria"]
    if spec["type"] == SCORE:
        # The wire shape is an ordered level array (0, 1, 2); the catalog keeps
        # a keyed mapping so the band code and tests can name levels directly.
        criteria = [criteria[str(level)] for level in range(len(criteria))]
    else:
        criteria = dict(criteria)
    return {
        "type": spec["type"],
        "instructions": instruction,
        "criteria": criteria,
    }


def question_name(spec_key: str, subject: str | None = None) -> str:
    return f"{spec_key}.{subject}" if subject else spec_key


def band_for(spec: dict, probability: float) -> dict | None:
    """First band whose threshold the probability reaches (bands are ordered)."""
    for band in spec["bands"]:
        if probability >= band["at"]:
            return band
    return None


def catalog_problems() -> list[str]:
    """Static lint over the catalog; empty list means valid."""
    problems: list[str] = []
    codes: dict[str, str] = {}
    for key, spec in QUESTION_SPECS.items():
        where = f"{spec.get('id', key)}({key})"
        if spec["type"] not in (NOUL, CHOICE, SCORE):
            problems.append(f"{where}: unknown type {spec['type']!r}")
        if not spec["instruction"].strip().endswith("?"):
            problems.append(f"{where}: instruction is not a question")
        if not spec["instruction"].strip():
            problems.append(f"{where}: empty instruction")
        criteria = spec.get("criteria") or {}
        if not criteria:
            problems.append(f"{where}: no criteria")
        if spec["type"] == NOUL and set(criteria) != {"true", "false"}:
            problems.append(f"{where}: noul criteria must be true/false")
        if spec["type"] == CHOICE:
            if not spec.get("options"):
                problems.append(f"{where}: choice without options")
            elif set(criteria) != set(spec["options"]):
                problems.append(f"{where}: choice criteria do not match options")
            if spec.get("polarity") not in ("mismatch", "disagreement",
                                            "understatement"):
                problems.append(f"{where}: bad choice polarity")
        if spec["type"] == SCORE:
            if set(criteria) != {"0", "1", "2"}:
                problems.append(f"{where}: score criteria must be 0/1/2")
            if spec.get("polarity") != "defect":
                problems.append(f"{where}: score polarity must be defect")
        if not spec["bands"]:
            problems.append(f"{where}: no bands")
        thresholds = [band["at"] for band in spec["bands"]]
        if thresholds != sorted(thresholds, reverse=True):
            problems.append(f"{where}: bands are not ordered descending")
        for band in spec["bands"]:
            code = band["code"]
            if not code.islower() or not code.replace("_", "").isalnum():
                problems.append(f"{where}: bad signal code {code!r}")
            if code in codes:
                problems.append(
                    f"{where}: signal code {code!r} already used by {codes[code]}")
            codes[code] = where
            if band["severity"] not in ("advisory", "needs-review"):
                problems.append(f"{where}: bad severity {band['severity']!r}")
            if not 0.0 < float(band["at"]) < 1.0:
                problems.append(f"{where}: threshold out of range")
            if not band.get("message"):
                problems.append(f"{where}: band {code} without a message")
        if spec["surface"] not in SURFACES:
            problems.append(f"{where}: unknown surface {spec['surface']!r}")
        if not spec.get("requires"):
            problems.append(f"{where}: no requires")
    return problems


def keys_for_surface(surface: str) -> tuple[str, ...]:
    return tuple(key for key, spec in QUESTION_SPECS.items()
                 if spec["surface"] == surface)
