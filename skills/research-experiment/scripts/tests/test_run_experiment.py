"""Tests for skills/research-experiment/scripts/run_experiment.py.

Covers the pure helpers the module's --selfcheck does NOT exercise: record
parsing, hypothesis/claim extraction, uncertainty notes, metric naming, and
the advisory-block / legacy-token verify paths.
"""

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

import run_experiment as gate  # noqa: E402


# --- record_fields ----------------------------------------------------------

def test_record_fields_parses_bold_lines():
    text = "- **Status:** planned\n- **Theory:** T\n- **Hypothesis:** H-001: \"x >= 0.9\"\n"
    fields = gate.record_fields(text)
    assert fields["Status"] == "planned"
    assert fields["Theory"] == "T"
    assert fields["Hypothesis"] == 'H-001: "x >= 0.9"'


def test_record_fields_ignores_non_bold():
    assert gate.record_fields("## Experiment: E-001\nplain line\n") == {}


def test_record_fields_multiline_value_only_first_line():
    fields = gate.record_fields("- **Theory:** first line\n  continuation\n")
    assert fields["Theory"] == "first line"


# --- deney_id / hypothesis_claim -------------------------------------------

def test_deney_id():
    assert gate.deney_id("## Experiment: E-042\n") == "E-042"
    assert gate.deney_id("no id") == "E-?"


def test_hypothesis_claim_quoted():
    hid, claim = gate.hypothesis_claim('H-001: "accuracy >= 0.90"')
    assert (hid, claim) == ("H-001", "accuracy >= 0.90")


def test_hypothesis_claim_unquoted_tail():
    hid, claim = gate.hypothesis_claim("H-007: accuracy >= 0.80")
    assert (hid, claim) == ("H-007", "accuracy >= 0.80")


def test_hypothesis_claim_no_colon_uses_tail():
    # A claim with whitespace but no H-id/colon falls back to the tail regex:
    # the text before the first separator is dropped, the rest is the claim.
    hid, claim = gate.hypothesis_claim("no id or claim")
    assert hid == "H-?"
    assert claim == "id or claim"


def test_hypothesis_claim_truly_empty_raises():
    with pytest.raises(ValueError):
        gate.hypothesis_claim("")


# --- parse_claim / evaluate ------------------------------------------------

def test_parse_claim_operators():
    assert gate.parse_claim("x >= 0.90") == (0.90, ">=")
    assert gate.parse_claim("x == 1") == (1.0, "==")
    assert gate.parse_claim("x < 5") == (5.0, "<")


def test_parse_claim_no_operator_raises():
    with pytest.raises(ValueError):
        gate.parse_claim("x is fine")


def test_parse_claim_bad_number_raises():
    with pytest.raises(ValueError):
        gate.parse_claim("x >= abc")


def test_evaluate_passes_and_fails():
    assert gate.evaluate("accuracy >= 0.90", 0.93)[0] is True
    assert gate.evaluate("accuracy >= 0.90", 0.87)[0] is False
    assert gate.evaluate("x == 1", 1)[0] is True


# --- uncertainty_note -------------------------------------------------------

def test_uncertainty_upper_bound_claim_flags_a_thin_margin():
    # A "<= threshold" claim is inflated from ABOVE: the evidence is the Wilson
    # upper bound, not the observed rate. 35/40 observes 0.875 <= 0.8? No — and
    # even a passing observation only bounds the true rate below 0.95, so a
    # threshold of 0.8 is not established by this sample. This used to return
    # "none (lower-bound claim: no small-sample risk)" for EVERY "<=" claim,
    # which let `escape_rate <= 0.0` on 0 of 6 trials look risk-free.
    note = gate.uncertainty_note(35, 40, 0.875, 0.8, "<=")
    assert "small sample" in note
    assert "upper bound 0.95" in note


def test_uncertainty_upper_bound_claim_with_enough_evidence_has_no_note():
    # 0 of 40 bounds the true rate below 0.09, so a 0.2 ceiling IS established
    # by this sample — the honest answer is "none", not a warning.
    note = gate.uncertainty_note(0, 40, 0.0, 0.2, "<=")
    assert "none" in note
    assert "upper bound 0.09" in note


def test_uncertainty_small_sample_flags():
    note = gate.uncertainty_note(3, 3, 1.0, 0.90, ">=")
    assert "small sample" in note


def test_uncertainty_adequate_sample_ok():
    # n=40 perfect (40/40) clears a 0.90 upper-threshold claim; 38/40 does not
    # (Wilson bound 0.83 < 0.90), so 38/40 is correctly flagged small-sample.
    assert "none" in gate.uncertainty_note(40, 40, 1.0, 0.90, ">=")
    assert "small sample" in gate.uncertainty_note(38, 40, 0.95, 0.90, ">=")


def test_uncertainty_unknown_n():
    assert "n unknown" in gate.uncertainty_note(None, None, 0.9, 0.8, ">=")


def test_uncertainty_inconsistent():
    note = gate.uncertainty_note(1, 10, 0.9, 0.5, ">=")
    assert "inconsistent" in note


# --- metric naming ----------------------------------------------------------

def test_metric_stem():
    assert gate.metric_stem("llm_overnight_accuracy") == "llm_overnight"
    assert gate.metric_stem("plain") == "plain"


def test_claim_metric_name():
    assert gate.claim_metric_name("llm_overnight_accuracy >= 0.90") == "llm_overnight"
    assert gate.claim_metric_name("no op here") == ""


# --- MEASURED_RE ------------------------------------------------------------

def test_measured_re_with_fraction():
    m = gate.MEASURED_RE.search("metric_accuracy=0.93 (14/15)")
    assert (m.group(2), m.group(3), m.group(4)) == ("0.93", "14", "15")


def test_measured_re_without_fraction():
    m = gate.MEASURED_RE.search("metric_score=0.80")
    assert (m.group(2), m.group(3), m.group(4)) == ("0.80", None, None)


def test_measured_re_negative():
    assert gate.MEASURED_RE.search("nothing here") is None


def _fake_run(monkeypatch, stdout):
    """Pin run_and_measure's stdout without spawning a process."""
    class _P:
        returncode = 0
        stderr = ""
    _P.stdout = stdout  # assigned here so the closure sees the parameter
    monkeypatch.setattr(gate.subprocess, "run",
                        lambda *a, **k: _P())


def test_run_and_measure_selects_claimed_metric(monkeypatch):
    """E-004: a multi-metric bench must bind the decision to the CLAIMED
    metric's line, not whichever metric_* line happened to print first."""
    _fake_run(monkeypatch,
              "metric_validity=0.00 (0/53)\n"
              "consistency_accuracy=1.00 (53/53)\n")
    val, x, y, stem = gate.run_and_measure("ignored", claim_metric="consistency")
    assert (val, x, y, stem) == (1.0, 53, 53, "consistency")


def test_run_and_measure_falls_back_to_first_line(monkeypatch):
    """Claim never printed: first line binds and the MISMATCH advisory fires
    downstream (backward-compatible behavior preserved)."""
    _fake_run(monkeypatch, "metric_validity=0.50 (1/2)\n")
    val, x, y, stem = gate.run_and_measure("ignored", claim_metric="consistency")
    # group(1) is 'metric_validity' -> stem strips _validity -> 'metric'
    assert (val, x, y, stem) == (0.5, 1, 2, "metric")


def test_run_and_measure_distinct_stems_may_differ(monkeypatch):
    """Different metrics printing different values is normal bench output —
    only the SAME stem with conflicting values fails closed."""
    _fake_run(monkeypatch,
              "other_validity=0.00 (0/53)\n"
              "consistency_accuracy=1.00 (53/53)\n")
    val, x, y, stem = gate.run_and_measure("ignored", claim_metric="consistency")
    assert (val, x, y, stem) == (1.0, 53, 53, "consistency")


def test_run_and_measure_rejects_conflicting_same_stem(monkeypatch):
    """Two lines, same stem, different values: self-contradicting output ->
    fail closed (ValueError), never silently pick one."""
    _fake_run(monkeypatch,
              "metric_accuracy=1.00 (53/53)\n"
              "metric_accuracy=0.00 (0/53)\n")
    try:
        gate.run_and_measure("ignored", claim_metric=None)
    except ValueError as exc:
        assert "conflicting" in str(exc)
    else:
        raise AssertionError("conflicting same-stem lines must raise")


def test_run_and_measure_identical_repeats_ok(monkeypatch):
    """The same metric line printed twice with identical values is not a
    conflict (banner + summary repetition)."""
    line = "consistency_accuracy=1.00 (53/53)\n"
    _fake_run(monkeypatch, line + line)
    val, x, y, stem = gate.run_and_measure("ignored", claim_metric="consistency")
    assert (val, x, y, stem) == (1.0, 53, 53, "consistency")


# --- gate_token -------------------------------------------------------------

def test_gate_token_deterministic():
    a = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k")
    b = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k")
    assert a == b


def test_gate_token_binds_cmd():
    a = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k")
    b = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd")
    assert a != b


def test_gate_token_binds_scope():
    a = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd", "src/**")
    b = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd", "src/**,lib/**")
    assert a != b


def test_gate_token_binds_plan_hash():
    a = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd", "src/**")
    b = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd", "src/**", "a" * 64)
    c = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k", "cmd", "src/**", "b" * 64)
    assert a != b and b != c


# --- amend-plan (E-065) ------------------------------------------------------

def _draft_with_plan(tmp_path, eid="E-201", planned="src/a.py"):
    rec = tmp_path / f"{eid}.md"
    rec.write_text(
        f"## Experiment: {eid}\n"
        "- **Status:** planned\n"
        "- **Theory:** T\n"
        '- **Hypothesis:** H-001: "fake_accuracy >= 0.90"\n'
        "- **Measurement Metrics:** fake_accuracy >= 0.90\n"
        "- **Experiment Design:** unit\n"
        "- **Code Scope:** none\n"
        "\n## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** {planned}\n"
        "- **Amendments:** none\n",
        encoding="utf-8")
    return rec


def test_amend_plan_refuses_missing_files_or_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_with_plan(tmp_path)
    assert gate.amend_plan_cli(str(rec), [], "reason") == 2
    assert gate.amend_plan_cli(str(rec), ["src/x.py"], "") == 2


def test_amend_plan_appends_chained_entry_and_widens_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_with_plan(tmp_path)
    rc = gate.amend_plan_cli(str(rec), ["src/c.py"], "port discovered a third module")
    assert rc == 0
    text = rec.read_text(encoding="utf-8")
    assert "- **Amendments:** 1" in text
    assert "src/c.py" in text and "port discovered a third module" in text
    plan = _plan_module()
    assert plan.amendment_chain_issue(text) is None
    fields = plan.parse_plan_fields(text)
    assert fields["planned_files"] == ["src/a.py", "src/c.py"]


def test_amend_plan_refuses_decided_record(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_with_plan(tmp_path)
    lines = rec.read_text(encoding="utf-8").splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: x")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.amend_plan_cli(str(rec), ["src/late.py"], "late file") == 2


def test_amend_plan_noop_when_all_files_present(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_with_plan(tmp_path)
    assert gate.amend_plan_cli(str(rec), ["src/a.py"], "already planned") == 0
    assert "- **Amendments:** none" in rec.read_text(encoding="utf-8")


def _plan_module():
    import importlib
    import modules.plan as plan  # the gate itself imports this via _ENGINE_DIR
    return importlib.reload(plan)


def test_verify_plan_stripping_forges(tmp_path, monkeypatch):
    """An APPROVED record's token binds to the final plan hash: rewriting the
    record WITHOUT its amendment chain (a post-approval plan strip) must
    re-derive a different hash and verify as FORGED."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    plan = _plan_module()
    rec = _draft_with_plan(tmp_path, eid="E-202", planned="src/a.py, src/b.py")
    text = rec.read_text(encoding="utf-8")
    # Grow the plan mechanically (what --amend-plan does), then approve.
    text2, _chain = plan.append_amendment(text, 1, "2026-10-05", ["src/g.py"],
                                          "port helper", b"test-secret")
    text2 = plan.bump_planned_files(text2, ["src/g.py"])
    rec.write_text(text2, encoding="utf-8")
    lines = text2.splitlines(keepends=False)
    cmd = "run x"
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=1.0; n=40")
    lines = gate.upsert(lines, "- **Uncertainty:**", "none (adequate)")
    lines = gate.upsert(lines, "- **Metric:**", "consistent")
    lines = gate.upsert(lines, "- **Measurement Command:**", cmd)
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-202", b"test-secret",
                          cmd, "none", plan.final_plan_hash(text2))
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(lines, "- **Gate Evidence:**",
                        f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 0
    # Now strip the amendment chain + counter (post-approval plan tampering).
    stripped = "\n".join(l for l in rec.read_text(encoding="utf-8").splitlines()
                         if "- **Amendments:**" not in l and "AMEND-" not in l) + "\n"
    rec.write_text(stripped, encoding="utf-8")
    assert gate.verify(str(rec)) == 1


def test_verify_scope_widening_forges(tmp_path, monkeypatch):
    # Approved for "none", then scope widened post-approval → FORGED.
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _write_approved(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Code Scope:**", "src/**")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 1


def test_gate_token_differs_by_secret():
    a = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k1")
    b = gate.gate_token("c >= 0.9", 1.0, "E-X", b"k2")
    assert a != b


# --- upsert ----------------------------------------------------------------

def test_upsert_replaces_existing():
    lines = ["- **Decision:** old", "- **Status:** planned"]
    new = gate.upsert(lines, "- **Decision:**", "APPROVED")
    assert new[0] == "- **Decision:** APPROVED"
    assert len(new) == 2


def test_upsert_appends_missing():
    lines = ["- **Status:** planned"]
    new = gate.upsert(lines, "- **Decision:**", "APPROVED")
    assert new[-1] == "- **Decision:** APPROVED"


# --- bench_in_free_zone -----------------------------------------------------

def test_bench_in_free_zone():
    assert gate.bench_in_free_zone("python3 scratch/bench.py") is True
    assert gate.bench_in_free_zone("python3 tmp/bench.py") is True
    # Guard-free surfaces are not measurement homes: graft/openhands/_metodoloji/
    # .metodoloji/explore_* benches must be refused exactly like scratch/.
    assert gate.bench_in_free_zone("python3 graft/bench.py") is True
    assert gate.bench_in_free_zone("python3 openhands/bench.py") is True
    assert gate.bench_in_free_zone("python3 _metodoloji/bench.py") is True
    assert gate.bench_in_free_zone("python3 .metodoloji/bench.py") is True
    assert gate.bench_in_free_zone("python3 explore_probe.py") is True
    assert gate.bench_in_free_zone("python3 ./explore_probe.py") is True  # guard norms ./ away
    assert gate.bench_in_free_zone("python3 explore_dir/bench.py") is False  # nested: guard gates it
    assert gate.bench_in_free_zone("python3 sub/explore_probe.py") is False  # not root-level
    assert gate.bench_in_free_zone("python3 src/bench.py data.csv") is False
    assert gate.bench_in_free_zone("sh scripts/bench.sh") is False
    assert gate.bench_in_free_zone("python3 -c 'print(1)'") is False
    # E-035: the DOCS surfaces are guard-free too (`docs/*.md` documents,
    # `docs/*/raw/` raw data), so a bench there is the same freely fabricable
    # measurement the rule refuses everywhere else.
    assert gate.bench_in_free_zone("python3 docs/evidence/raw/bench.py") is True
    assert gate.bench_in_free_zone("python3 docs/evidence/raw/deep/bench.py") is True
    assert gate.bench_in_free_zone("python3 docs/evidence.md") is True
    # A docs path that is neither a document nor a raw tree is guarded by the
    # guard too — the gate must not refuse what the guard gates.
    assert gate.bench_in_free_zone("python3 docs/experiments/bench.py") is False


def test_bench_free_zone_case_parity():
    """The bench matcher's case rule must be the filesystem's (E-035).

    guard.is_free folds case only where the filesystem does; the gate's
    bundled matcher used a blanket `(?i)`, so the two surfaces could disagree
    about one spelling on either OS. Both sides now fold iff `os.name ==
    "nt"`, so the refusal equals guard-free for every spelling.
    """
    try:
        from modules.utils import is_free  # noqa: E402
    except Exception:
        import pytest as _pytest  # noqa: E402
        _pytest.skip("engine is_free unavailable")
    probes = ("scratch/bench.py", "docs/e/raw/bench.py", "docs/e.md",
              "explore_probe.py")
    for path in probes:
        for spelled in (path, path.upper(), path.capitalize()):
            # guard-free is the single source; the gate must refuse exactly
            # the spellings the guard frees.
            assert gate.bench_in_free_zone(f"python3 {spelled}") is is_free(spelled), (
                f"{spelled!r}: gate refusal and guard.free disagree")


def test_bench_free_zone_symlink_escape(monkeypatch, tmp_path):
    """A protected prefix symlinked INTO a free zone must still refuse the
    bench (E-036).

    `scripts/link -> scratch` executed as `python3 scripts/link/bench.py`
    runs a freely fabricable script: the guard resolves the WRITE through
    the link (it lands in scratch/, free), so the gate must resolve the RUN
    to keep its refusal equal to guard-free.
    """
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scratch").mkdir()
    link = tmp_path / "scripts" / "link"
    try:
        link.symlink_to(tmp_path / "scratch", target_is_directory=True)
    except (OSError, NotImplementedError):
        # Junction fallback: no privilege needed, realpath resolves it the
        # same way — same escape, same refusal (E-036 must be falsifiable
        # on a privilege-less Windows box).
        if os.name != "nt":
            pytest.skip("symlink creation unavailable")
        try:
            proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link),
                                   str(tmp_path / "scratch")], capture_output=True,
                                  stdin=subprocess.DEVNULL)
        except OSError as exc:  # a host that cannot spawn cannot link
            pytest.skip(f"junction fallback unavailable: {exc}")
        if proc.returncode != 0 or not link.exists():
            pytest.skip("no symlink/junction support on this host")
    monkeypatch.chdir(tmp_path)
    assert gate.bench_in_free_zone("python3 scripts/link/bench.py") is True, (
        "a symlink from a protected prefix into a free zone hosted a "
        "gate-accepted bench")


def test_bench_free_zone_symlink_closure_wiring(monkeypatch):
    """The resolved spelling is zone-checked even where no link can be built
    (E-036): the matcher must consult the filesystem, so a host without
    symlink privileges still pins the wiring that closes the escape."""
    real = os.path.realpath  # noqa: PT004
    monkeypatch.setattr(
        gate.os.path, "realpath",
        lambda p: real(p).replace(f"scripts{os.sep}link", "scratch"))
    assert gate.bench_in_free_zone("python3 scripts/link/bench.py") is True
    # A lexically-PROTECTED bench whose resolution is also outside every
    # free surface stays allowed (no over-blocking from the closure).
    monkeypatch.setattr(
        gate.os.path, "realpath",
        lambda p: real(p).replace(f"scripts{os.sep}bench", "scratch_data"))
    assert gate.bench_in_free_zone("python3 scripts/bench/x.py") is False


def test_bench_free_zone_guard_parity():
    """bench_in_free_zone must agree with guard.is_free on guard-free paths.

    A path the guard lets through unapproved must never host a measurement:
    the gate would APPROVE from a freely fabricable bench. The import follows
    the check-plugin.sh doctrine (engine is_free is the single free-surface
    source); a missing engine skips instead of asserting stale parity.
    """
    try:
        from modules.utils import is_free  # noqa: E402
    except Exception:
        import pytest as _pytest  # noqa: E402
        _pytest.skip("engine is_free unavailable")
    free_paths = [
        "scratch/bench.py",
        "tmp/bench.py",
        "temp/bench.py",
        "graft/bench.py",
        "openhands/bench_probe.py",
        "_metodoloji/bench.py",
        ".metodoloji/bench.py",
        "docs/e_surface/raw/bench.py",       # E-035: FREE_DOC_RAW surface
        "docs/e_surface/raw/deep/bench.py",  # E-035: raw tree at any depth
        "docs/e_surface.md",                 # E-035: FREE_DOC_MD surface
    ]  # .git/ is VCS-internal (git-managed); not an agent-writable surface.
    for path in free_paths:
        assert is_free(path), f"{path} should be guard-free"
        assert gate.bench_in_free_zone(f"python3 {path}") is True, (
            f"{path} is guard-free but hosts a gate-accepted bench")


# --- verify paths beyond selfcheck -----------------------------------------

def _draft_record(tmp_path, eid="E-001"):
    rec = tmp_path / f"{eid}.md"
    rec.write_text(
        f"## Experiment: {eid}\n"
        "- **Status:** planned\n"
        "- **Theory:** T\n"
        '- **Hypothesis:** H-001: "fake_accuracy >= 0.90"\n'
        "- **Measurement Metrics:** fake_accuracy >= 0.90\n"
        "- **Experiment Design:** unit\n"
        "- **Code Scope:** none\n",
        encoding="utf-8",
    )
    return rec


def _write_approved(tmp_path, secret=b"test-secret", cmd="run x"):
    """Create a record the gate has approved under `secret` and `cmd`."""
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=1.0; n=40")
    lines = gate.upsert(lines, "- **Uncertainty:**", "none (adequate)")
    lines = gate.upsert(lines, "- **Metric:**", "consistent")
    lines = gate.upsert(lines, "- **Measurement Command:**", cmd)
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-001", secret, cmd, "none")
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(
        lines, "- **Gate Evidence:**",
        f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rec


def test_verify_missing_secret_returns_3(tmp_path, monkeypatch):
    monkeypatch.delenv("METODOLOJI_GATE_KEY", raising=False)
    # Point SECRET_FILE and the trust-ring dir away so no key is found.
    monkeypatch.setattr(gate, "SECRET_FILE", str(tmp_path / "no-key"))
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "no-ring"))
    rec = _write_approved(tmp_path)
    assert gate.verify(str(rec)) == 3


def test_verify_small_sample_advisory_block(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=0.91; n=4")
    lines = gate.upsert(lines, "- **Uncertainty:**", "n=4 (small sample: 95% Wilson lower bound 0.55 < threshold 0.9)")
    lines = gate.upsert(lines, "- **Metric:**", "consistent")
    lines = gate.upsert(lines, "- **Measurement Command:**", "cmd")
    tok = gate.gate_token("fake_accuracy >= 0.90", 0.91, "E-001", b"test-secret", "cmd", "none")
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=0.91 >= threshold=0.90")
    lines = gate.upsert(lines, "- **Gate Evidence:**", f'measured=0.91 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 2  # ADVISORY-BLOCK


def test_verify_metric_mismatch_advisory_block(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=1.0; n=40")
    lines = gate.upsert(lines, "- **Uncertainty:**", "none (n=40)")
    lines = gate.upsert(lines, "- **Metric:**", "MISMATCH — measured other_metric, claimed fake_accuracy")
    lines = gate.upsert(lines, "- **Measurement Command:**", "cmd")
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-001", b"test-secret", "cmd", "none")
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(lines, "- **Gate Evidence:**", f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 2


def test_verify_legacy_token_without_cmd(tmp_path, monkeypatch):
    # A record with no Measurement Command field must verify via the legacy
    # (non-command-bound) token.
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=1.0; n=40")
    lines = gate.upsert(lines, "- **Uncertainty:**", "none (n=40)")
    lines = gate.upsert(lines, "- **Metric:**", "consistent")
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-001", b"test-secret")
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(lines, "- **Gate Evidence:**", f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 0


def test_verify_rejected_returns_1(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Decision:**", "REJECTED — H-001: gate FAIL")
    lines = gate.upsert(lines, "- **Status:**", "REJECTED")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 1


def test_verify_undecided_returns_1(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    assert gate.verify(str(rec)) == 1


def test_verify_template_placeholder_is_undecided(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Decision:**", "<gate writes: APPROVED | REJECTED — reason>")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 1  # undecided, not forged-APPROVED


def test_verify_approved_without_evidence_forged(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 1  # APPROVED without token -> forged


def test_verify_cross_machine_hint(tmp_path, monkeypatch, capsys):
    """A token that fails under every trusted key gets the two remedies:
    import the approving machine's key (--import-key) so it verifies here,
    or re-measure with a Re-Measured-By marker — provenance, not tampering."""
    # Record approved under b"test-secret" (see _write_approved), then verified
    # with a DIFFERENT key — exactly the second-machine situation.
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "other-machine-key")
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    rec = _write_approved(tmp_path)
    assert gate.verify(str(rec)) == 1
    out = capsys.readouterr().out
    assert "--import-key" in out
    assert "Re-Measured-By" in out


def test_scope_matches():
    assert gate.scope_matches("src/**", "src/foo.py")
    assert gate.scope_matches("src/**", "src/engine/foo.py")
    assert not gate.scope_matches("src/**", "tests/foo.py")
    assert gate.scope_matches("src/*.py", "src/foo.py")
    assert not gate.scope_matches("src/*.py", "src/foo/bar.py")
    assert gate.scope_matches("src/**", "src\\engine\\foo.py")


def test_record_scope(tmp_path):
    rec = tmp_path / "E.md"
    rec.write_text("- **Code Scope:** src/**,tests/*\n", encoding="utf-8")
    assert gate.record_scope(str(rec)) == "src/**,tests/*"
    assert gate.record_scope(str(tmp_path / "missing.md")) == ""


# --- blackboard mirror (chain heartbeat) -------------------------------------

def test_derive_project_root_from_experiments_path(tmp_path):
    rec = tmp_path / "docs" / "experiments" / "E-001.md"
    assert gate._derive_project_root(str(rec), None) == str(tmp_path)


def test_derive_project_root_explicit_wins(tmp_path):
    assert gate._derive_project_root("anywhere.md", str(tmp_path)) == str(tmp_path)


def test_derive_project_root_temp_record_skips_mirror(tmp_path):
    # Temp-dir records (selfcheck/pytest) must never resolve a root — the
    # mirror must not pollute a real board from a test path.
    assert gate._derive_project_root(str(tmp_path / "E-001.md"), None) is None


def test_mirror_board_pass_writes_run_key_and_handoff(tmp_path):
    engine = Path(__file__).resolve().parents[4] / "hooks" / "engine"
    sys.path.insert(0, str(engine))
    from modules import blackboard as bb
    gate._mirror_board(str(tmp_path), "E-007", True, "fake_accuracy=1.0", "GATE-OK-x")
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["E-007"]["value"].startswith("APPROVED")
    assert board["keys"]["methodology.last_experiment"]["value"].startswith("E-007")
    pending = bb.pending_handoffs(str(tmp_path), "check-implementation-readiness")
    assert len(pending) == 1 and pending[0]["text"].startswith("E-007")


def test_mirror_board_reject_writes_run_key_without_handoff(tmp_path):
    engine = Path(__file__).resolve().parents[4] / "hooks" / "engine"
    sys.path.insert(0, str(engine))
    from modules import blackboard as bb
    gate._mirror_board(str(tmp_path), "E-008", False, "fake_accuracy=0.1")
    board = bb.read_board(str(tmp_path))
    assert board["keys"]["E-008"]["value"].startswith("REJECTED")
    assert bb.pending_handoffs(str(tmp_path), "check-implementation-readiness") == []


def test_mirror_board_no_root_is_noop():
    # Fail-open: None root never raises, never writes anywhere.
    gate._mirror_board(None, "E-009", True, "x", "tok")


# --- trust ring (multi-machine development) --------------------------------
# The same repo is developed in parallel on several computers. Each machine
# signs with its own key, but --verify consults the developer's whole trust
# ring (own key + peer keys imported into ~/.metodoloji/gate-keys/): provenance
# across your own machines, not tampering.

PEER = "a" * 64


def test_trusted_secrets_own_key_only(tmp_path, monkeypatch):
    monkeypatch.delenv("METODOLOJI_GATE_KEY", raising=False)
    monkeypatch.setattr(gate, "SECRET_FILE", str(tmp_path / "own-key"))
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    (tmp_path / "own-key").write_text("b" * 64 + "\n", encoding="utf-8")
    ring = gate.trusted_secrets()
    assert ring == [b"b" * 64]


def test_trusted_secrets_ring_own_first_then_peers(tmp_path, monkeypatch):
    monkeypatch.delenv("METODOLOJI_GATE_KEY", raising=False)
    monkeypatch.setattr(gate, "SECRET_FILE", str(tmp_path / "own-key"))
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    (tmp_path / "own-key").write_text("b" * 64, encoding="utf-8")
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir()
    (ring_dir / "laptop2.key").write_text(PEER, encoding="utf-8")
    (ring_dir / "desktop.key").write_text("c" * 64, encoding="utf-8")
    ring = gate.trusted_secrets()
    assert ring == [b"b" * 64, b"c" * 64, PEER.encode()]  # own first, peers sorted


def test_trusted_secrets_no_own_key_verify_still_works(tmp_path, monkeypatch):
    """A peer-only machine (e.g. fresh clone) verifies but cannot sign."""
    monkeypatch.delenv("METODOLOJI_GATE_KEY", raising=False)
    monkeypatch.setattr(gate, "SECRET_FILE", str(tmp_path / "no-key"))
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir()
    (ring_dir / "laptop.key").write_text(PEER, encoding="utf-8")
    assert gate.trusted_secrets() == [PEER.encode()]
    rec = _write_approved_under(tmp_path, PEER.encode())
    assert gate.verify(str(rec)) == 0


def _write_approved_under(tmp_path, secret):
    """A record the gate approved under a non-default secret."""
    rec = _draft_record(tmp_path)
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    lines = gate.upsert(lines, "- **Raw Results:**", "measured=1.0; n=40")
    lines = gate.upsert(lines, "- **Uncertainty:**", "none (adequate)")
    lines = gate.upsert(lines, "- **Metric:**", "consistent")
    lines = gate.upsert(lines, "- **Measurement Command:**", "run x")
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-001", secret, "run x", "none")
    lines = gate.upsert(lines, "- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90")
    lines = gate.upsert(
        lines, "- **Gate Evidence:**",
        f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}')
    lines = gate.upsert(lines, "- **Next Step:**", "Proceed to Code")
    lines = gate.upsert(lines, "- **Status:**", "completed")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rec


def test_verify_matches_peer_ring_key(tmp_path, monkeypatch):
    """The contract: a record APPROVED on machine B verifies on machine A
    once B's key is imported — no re-measurement, no Re-Measured-By marker."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "own-key-material")
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    rec = _write_approved_under(tmp_path, PEER.encode())
    assert gate.verify(str(rec)) == 1  # outside the ring -> FORGED
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir(exist_ok=True)
    (ring_dir / "laptop2.key").write_text(PEER, encoding="utf-8")
    assert gate.verify(str(rec)) == 0  # import flips it to VERIFIED


def test_verify_still_rejects_genuinely_forged(tmp_path, monkeypatch):
    """Ring must not open the door: an unknown key's record stays FORGED."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "own-key-material")
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    rec = _write_approved_under(tmp_path, b"attacker-key-012345678901234567890123456789012")
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir(exist_ok=True)
    (ring_dir / "laptop2.key").write_text(PEER, encoding="utf-8")
    assert gate.verify(str(rec)) == 1


def test_verify_scope_widening_forges_with_ring(tmp_path, monkeypatch):
    """Ring acceptance still re-checks every binding: widening the Code Scope
    after approval breaks the token under every ring key too."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    rec = _write_approved_under(tmp_path, b"test-secret")
    text = rec.read_text(encoding="utf-8").replace(
        "- **Code Scope:** none", "- **Code Scope:** none, extra/**")
    rec.write_text(text, encoding="utf-8")
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir(exist_ok=True)
    (ring_dir / "laptop2.key").write_text("d" * 64, encoding="utf-8")
    assert gate.verify(str(rec)) == 1


def test_import_key_env_material_and_label(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    monkeypatch.setenv("METODOLOJI_PEER_GATE_KEY", PEER)
    monkeypatch.setenv("METODOLOJI_PEER_LABEL", "laptop2")
    assert gate.import_key() == 0
    out = capsys.readouterr().out
    assert "laptop2.key" in out
    assert (tmp_path / "ring" / "laptop2.key").read_text(encoding="utf-8").strip() == PEER


def test_import_key_refuses_bad_material_and_missing_env(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    monkeypatch.delenv("METODOLOJI_PEER_GATE_KEY", raising=False)
    assert gate.import_key() == 2  # no material
    monkeypatch.setenv("METODOLOJI_PEER_GATE_KEY", "zzz-not-hex")
    assert gate.import_key() == 2  # malformed
    assert not (tmp_path / "ring").exists() or list((tmp_path / "ring").glob("*.key")) == []


def test_check_secret_reports_ring(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("METODOLOJI_GATE_KEY", raising=False)
    monkeypatch.setattr(gate, "SECRET_FILE", str(tmp_path / "own-key"))
    monkeypatch.setattr(gate, "SECRETS_DIR", str(tmp_path / "ring"))
    (tmp_path / "own-key").write_text("b" * 64, encoding="utf-8")
    assert gate.check_secret() == 0
    out = capsys.readouterr().out
    assert "own key only" in out
    ring_dir = tmp_path / "ring"
    ring_dir.mkdir()
    (ring_dir / "laptop2.key").write_text(PEER, encoding="utf-8")
    assert gate.check_secret() == 0
    out = capsys.readouterr().out
    assert "2 keys" in out and "1 peer" in out


def test_missing_field_hint_names_similar_heading():
    """`## Experiment Design` heading vs required bullet: the hint names both
    (2026-09-25 LIMX: agent read gate source 7× instead of fixing format)."""
    text = ("- **Theory:** t\n- **Hypothesis:** H-001: \"a >= 0.9\"\n"
            "## Experiment Design\nsome plan\n")
    hint = gate._missing_field_hint(text, "Experiment Design")
    assert "similar 'Experiment Design'" in hint
    assert "- **Experiment Design:**" in hint


def test_missing_field_hint_without_candidate_points_to_template():
    hint = gate._missing_field_hint("- **Theory:** t\n", "Code Scope")
    assert "_template.md" in hint and "similar" not in hint


# --- E-016: a non-UTF-8 record is an honest refusal, never a traceback ---------
# E-009 closed the decode seam on the workflow/config/marker readers and
# explicitly left "the gate (run_experiment.py) and the check scripts" unprobed.
# The seam was real: every one of these read sites caught only OSError, and
# UnicodeDecodeError is a ValueError, so a binary record escaped as a crash.

_BINARY = b"\xff\xfe\x00 binary \x80 junk"


def _binary_record(tmp_path):
    p = tmp_path / "E-bin.md"
    p.write_bytes(_BINARY)
    return p


def test_record_scope_binary_file_is_empty_not_crash(tmp_path):
    assert gate.record_scope(str(_binary_record(tmp_path))) == ""


def test_validate_doc_binary_file_refuses_not_crash(tmp_path):
    assert gate.validate_doc(str(_binary_record(tmp_path))) == 2


def test_amend_plan_binary_record_refuses_not_crash(tmp_path):
    assert gate.amend_plan_cli(str(_binary_record(tmp_path)), ["x.py"], "reason") == 2


def test_verify_binary_record_refuses_not_crash(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    assert gate.verify(str(_binary_record(tmp_path))) == 2
    err = capsys.readouterr().err
    assert "cannot read record" in err and "Traceback" not in err


def test_run_on_binary_record_refuses_not_crash(tmp_path, monkeypatch, capsys):
    p = _binary_record(tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_experiment.py", "--record", str(p),
                                      "--run", "python -c pass"])
    assert gate.main() == 2
    err = capsys.readouterr().err
    assert "cannot read record" in err and "Traceback" not in err


# --- Lineage (E-022): a new experiment carries the prior ones ----------------

def _draft(tmp_path, name="E-022.md", scope="scripts/bench/bench_consistency.py",
           lineage=None):
    lines = [
        f"## Experiment: {name[:-3]} — probe",
        "",
        "- **Date:** 10.10.2026",
        "- **Status:** planned",
        "- **Theory:** probe",
        '- **Hypothesis:** H-022: "consistency_accuracy >= 0.90"',
        "- **Measurement Metrics:** consistency_accuracy >= 0.90",
        "- **Experiment Design:** probe",
        "- **Sample Size n:** 1",
        f"- **Code Scope:** {scope}",
    ]
    if lineage is not None:
        lines.append(f"- **Lineage:** {lineage}")
    text = "\n".join(lines) + "\n"
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p, text


def _rejected(tmp_path, name, scope):
    (tmp_path / name).write_text(
        f"## Experiment: {name[:-3]}\n- **Code Scope:** {scope}\n"
        "- **Decision:** REJECTED — H-009: measured=0.1 < threshold=0.9\n",
        encoding="utf-8")


def test_lineage_missing_field_refused(tmp_path):
    _, text = _draft(tmp_path, lineage=None)
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "Lineage" in issue


def test_lineage_none_is_accepted(tmp_path):
    _, text = _draft(tmp_path, lineage="none — new line of inquiry")
    assert gate.lineage_issue(text, tmp_path) is None


def test_lineage_resolves_existing_records(tmp_path):
    (tmp_path / "E-018.md").write_text("## Experiment: E-018\n", encoding="utf-8")
    (tmp_path / "E-021.md").write_text("## Experiment: E-021\n", encoding="utf-8")
    _, text = _draft(tmp_path, lineage="E-018, E-021 — same audit-widening class")
    assert gate.lineage_issue(text, tmp_path) is None


def test_lineage_dangling_ref_refused(tmp_path):
    _, text = _draft(tmp_path, lineage="E-777")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "E-777" in issue


def test_lineage_ref_resolves_without_zero_padding(tmp_path):
    """`E-9` names `E-009.md`: the citation is read for what it names."""
    (tmp_path / "E-009.md").write_text("## Experiment: E-009\n", encoding="utf-8")
    _, text = _draft(tmp_path, lineage="E-9 — carries the rejection")
    assert gate.lineage_issue(text, tmp_path) is None


def test_lineage_ref_resolves_a_slug_named_record(tmp_path):
    """A title-suffixed file is the record it names, not a missing one."""
    (tmp_path / "E-056-gate-heading-guard.md").write_text(
        "## Experiment: E-056\n", encoding="utf-8")
    _, text = _draft(tmp_path, lineage="E-056")
    assert gate.lineage_issue(text, tmp_path) is None


def test_lineage_self_reference_in_a_slug_named_draft_refused(tmp_path):
    """The draft's own id is its id even when its file carries a title slug."""
    (tmp_path / "E-018.md").write_text("## Experiment: E-018\n", encoding="utf-8")
    _, text = _draft(tmp_path, name="E-022-probe.md", lineage="E-22, E-018")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "itself" in issue


def test_lineage_ref_with_two_claimants_refused(tmp_path):
    """Two files for one id make 'which lesson does this carry?' depend on `ls`."""
    (tmp_path / "E-009.md").write_text("## Experiment: E-009\n", encoding="utf-8")
    (tmp_path / "E-009-other.md").write_text("## Experiment: E-009\n", encoding="utf-8")
    _, text = _draft(tmp_path, lineage="E-009")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "claim that id" in issue


def test_lineage_self_reference_refused(tmp_path):
    _, text = _draft(tmp_path, lineage="E-022, E-018")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "itself" in issue


def test_lineage_malformed_value_refused(tmp_path):
    _, text = _draft(tmp_path, lineage="see the earlier work")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "neither" in issue


def test_lineage_none_with_ids_is_contradictory(tmp_path):
    _, text = _draft(tmp_path, lineage="none, E-018")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "none" in issue


def test_lineage_silent_about_rejected_scope_refused(tmp_path):
    # P9: a REJECTED record whose scope this draft re-treads must be carried.
    _rejected(tmp_path, "E-009.md", "scripts/bench/bench_consistency.py")
    (tmp_path / "E-018.md").write_text("## Experiment: E-018\n", encoding="utf-8")
    _, text = _draft(tmp_path, lineage="E-018")
    issue = gate.lineage_issue(text, tmp_path)
    assert issue and "E-009" in issue


def test_lineage_carrying_the_rejected_record_is_accepted(tmp_path):
    _rejected(tmp_path, "E-009.md", "scripts/bench/bench_consistency.py")
    _, text = _draft(tmp_path, lineage="E-009 — carries the rejection")
    assert gate.lineage_issue(text, tmp_path) is None


def test_lineage_main_refuses_a_command_line_draft(tmp_path, monkeypatch, capsys):
    p, _ = _draft(tmp_path, lineage=None)
    monkeypatch.setattr(sys, "argv", ["run_experiment.py", "--record", str(p),
                                      "--run", "python -c pass"])
    assert gate.main() == 2
    err = capsys.readouterr().err
    assert "Lineage" in err and "Traceback" not in err


# --- rule 7: the gate runs the declared control itself (E-073) ---------------
#
# The control path shipped without a test and without a single user: a
# passing control must leave the record undecided (no token), a failing one
# must approve. Both cases are driven end-to-end through the CLI, because the
# ordering (measure → control → decide) is the property under test.


def _control_fixture(tmp_path):
    project = tmp_path / "proj"
    (project / "docs" / "experiments").mkdir(parents=True)
    bench = project / "scripts" / "bench"
    bench.mkdir(parents=True)
    (bench / "probe.py").write_text(
        "import sys\n"
        "broken = '--broken' in sys.argv\n"
        "print('probe_rate=0.20 (2/10)' if broken else 'probe_rate=1.00 (10/10)')\n",
        encoding="utf-8")
    record = project / "docs" / "experiments" / "E-901.md"
    record.write_text(
        "## Experiment: E-901 — rule 7 probe\n\n"
        "- **Date:** 24.10.2026\n"
        "- **Status:** planned\n"
        "- **Theory:** rule-7 probe fixture; the same bench with --broken must "
        "not clear the claim.\n"
        '- **Hypothesis:** H-901: "probe_rate >= 0.90"\n'
        "- **Measurement Metrics:** probe_rate >= 0.90\n"
        "- **Experiment Design:** one deterministic probe, run intact and broken.\n"
        "- **Sample Size n:** 10\n"
        "- **Code Scope:** none\n"
        "- **Lineage:** none\n"
        "- **Raw Samples:** none — the probe fixture has no per-sample stream; "
        "this test exercises the control ordering, not the sample cross-check\n",
        encoding="utf-8")
    return project, record


def _probe_cmd(*extra: str) -> str:
    """The fixture bench, run by the interpreter running this test."""
    return " ".join([shlex.quote(sys.executable), "scripts/bench/probe.py", *extra])


def _run_control_gate(project, record, control):
    env = dict(os.environ, METODOLOJI_GATE_KEY="test-secret")
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    # The interpreter the test itself runs under, not a bare `python`: on a
    # python3-only host (the repo's documented convention) the command never
    # starts, and rule 7 — the gate's own anti-self-deception check — would
    # silently never run there.
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "run_experiment.py"),
         "--record", str(record),
         "--run", _probe_cmd(),
         "--control", control,
         "--no-blackboard"],
        cwd=str(project), capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=env, timeout=120, stdin=subprocess.DEVNULL)


def test_rule7_a_control_that_also_passes_refuses_the_record(tmp_path):
    """A bench that cannot separate working code from broken code mints nothing."""
    project, record = _control_fixture(tmp_path)
    proc = _run_control_gate(project, record, _probe_cmd())
    assert proc.returncode == 3, proc.stdout + proc.stderr
    text = record.read_text(encoding="utf-8")
    assert "**Decision:**" not in text, "an unfalsifiable bench must not be decided"
    assert "**Falsifiability:** REFUSED" in text


def test_rule7_a_failing_control_approves_and_records_the_proof(tmp_path):
    project, record = _control_fixture(tmp_path)
    proc = _run_control_gate(project, record, _probe_cmd("--broken"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = record.read_text(encoding="utf-8")
    assert "**Decision:** APPROVED" in text
    assert "**Falsifiability:** verified — control" in text


# --- rule 7 for a COMPARISON claim: the control needs its own paired verdicts --
#
# A comparison claim ('a_rate > b_rate') has no numeric threshold, so the scalar
# `evaluate()` path could not judge its control: it read the right-hand side as a
# number and raised "threshold … is not a number", which switched rule 7 off on
# exactly the records that adjudicate a design choice. These two cases pin the
# repaired behaviour end to end through the CLI.


def _comparison_control_fixture(tmp_path):
    project = tmp_path / "proj"
    (project / "docs" / "experiments").mkdir(parents=True)
    bench = project / "scripts" / "bench"
    bench.mkdir(parents=True)
    (bench / "cprobe.py").write_text(
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "def opt(name, default):\n"
        "    return args[args.index(name) + 1] if name in args else default\n"
        "n = int(opt('--n', '20'))\n"
        "a = int(opt('--a-ok', '20'))\n"
        "b = int(opt('--b-ok', '8'))\n"
        "print('alpha_rate=%.4f (%d/%d)' % (a / n, a, n))\n"
        "print('beta_rate=%.4f (%d/%d)' % (b / n, b, n))\n"
        "if '--samples' in args:\n"
        "    with open(opt('--samples', ''), 'w', encoding='utf-8') as fh:\n"
        "        for i in range(n):\n"
        "            fh.write(json.dumps({'case': i, 'a': i < a, 'b': i < b}) + '\\n')\n",
        encoding="utf-8")
    record = project / "docs" / "experiments" / "E-902.md"
    record.write_text(
        "## Experiment: E-902 — comparison control probe\n\n"
        "- **Date:** 24.10.2026\n"
        "- **Status:** planned\n"
        "- **Theory:** a comparison has no threshold; its control needs paired verdicts.\n"
        '- **Hypothesis:** H-902: "alpha_rate > beta_rate"\n'
        "- **Measurement Metrics:** alpha_rate > beta_rate over paired cases\n"
        "- **Experiment Design:** one deterministic probe, run intact and broken.\n"
        "- **Code Scope:** none\n"
        "- **Lineage:** none\n"
        f"- **Raw Samples:** {project / 'samples.jsonl'}\n",
        encoding="utf-8")
    return project, record


def _run_comparison_control_gate(project, record, control_args, extra=()):
    env = dict(os.environ)
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.pop("OPENHANDS_PROJECT_DIR", None)
    probe = " ".join([shlex.quote(sys.executable), "scripts/bench/cprobe.py"])
    run_cmd = " ".join([probe, "--a-ok", "20", "--b-ok", "8", "--n", "20",
                        "--samples", str(project / "samples.jsonl")])
    cmd = [sys.executable, str(SCRIPTS_DIR / "run_experiment.py"),
           "--record", str(record), "--run", run_cmd,
           "--control", " ".join([probe] + list(control_args)),
           "--no-blackboard", *extra]
    return subprocess.run(cmd, cwd=str(project), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env,
                          timeout=180, stdin=subprocess.DEVNULL)


def test_rule7_comparison_control_that_also_wins_refuses_the_record(tmp_path):
    """Broken arm clearing the same paired test mints nothing."""
    project, record = _comparison_control_fixture(tmp_path)
    ctl = project / "ctl.jsonl"
    proc = _run_comparison_control_gate(
        project, record,
        ["--a-ok", "20", "--b-ok", "8", "--n", "20", "--samples", str(ctl)],
        extra=("--control-samples", str(ctl)))
    assert proc.returncode == 3, proc.stdout + proc.stderr
    text = record.read_text(encoding="utf-8")
    assert "**Decision:**" not in text
    assert "**Falsifiability:** REFUSED" in text


def test_rule7_comparison_control_without_separation_approves(tmp_path):
    """A control that shows no separation fails the comparison, as rule 7 requires."""
    project, record = _comparison_control_fixture(tmp_path)
    ctl = project / "ctl.jsonl"
    proc = _run_comparison_control_gate(
        project, record,
        ["--a-ok", "8", "--b-ok", "8", "--n", "20", "--samples", str(ctl)],
        extra=("--control-samples", str(ctl)))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = record.read_text(encoding="utf-8")
    assert "**Decision:** APPROVED" in text
    assert "**Falsifiability:** verified — control" in text


def test_rule7_comparison_control_without_a_paired_file_names_the_flag(tmp_path):
    """A missing paired file must name --control-samples, not 'not a number'."""
    project, record = _comparison_control_fixture(tmp_path)
    proc = _run_comparison_control_gate(
        project, record, ["--a-ok", "8", "--b-ok", "8", "--n", "20"])
    assert proc.returncode == 2, proc.stdout + proc.stderr
    blob = proc.stdout + proc.stderr
    assert "--control-samples" in blob
    # The pre-fix failure is recognisable by its parse of the claim's right-hand
    # side (`threshold in '...'`); assert on that phrase rather than on "is not a
    # number", which the new message quotes when explaining the old behaviour.
    assert "threshold in" not in blob


# --- record kind / contract draft rules -------------------------------------

def _contract_text(**overrides):
    base = {
        "Status": "planned",
        "Record Kind": "contract",
        "Theory": "closed set",
        "Hypothesis": 'H-001: "rate == 1.0"',
        "Measurement Metrics": "rate == 1.0",
        "Experiment Design": "run every case",
        "Code Scope": "src/**",
        "Lineage": "none",
        "Raw Samples": "raw/samples.jsonl",
        "Census": "the five enumerated cases are the complete closed set",
    }
    base.update(overrides)
    lines = ["## Experiment: E-001 — contract"]
    lines += [f"- **{k}:** {v}" for k, v in base.items() if v is not None]
    return "\n".join(lines) + "\n"


def test_record_kind_defaults_to_experiment():
    assert gate.record_kind("## Experiment: E-001\n") == "experiment"


def test_record_kind_rejects_unknown_value():
    assert gate.record_kind_issue(_contract_text(**{"Record Kind": "vibes"})) is not None


def test_contract_draft_accepts_a_complete_closed_set():
    assert gate.contract_draft_issue(_contract_text(), "rate == 1.0") is None


def test_contract_draft_requires_census():
    text = _contract_text(Census="short")
    assert "Census" in gate.contract_draft_issue(text, "rate == 1.0")


def test_contract_draft_requires_a_100_percent_claim():
    text = _contract_text()
    assert "100%" in gate.contract_draft_issue(text, "rate >= 0.90")


def test_contract_draft_refuses_a_comparison():
    text = _contract_text()
    assert "comparison" in gate.contract_draft_issue(text, "a_rate > b_rate")


def test_contract_draft_requires_per_case_samples():
    text = _contract_text(**{"Raw Samples": "none — because"})
    assert "Raw Samples" in gate.contract_draft_issue(text, "rate == 1.0")


# --- census closure: the "no fifth file" claim is checked against the tree ---
# E-090: a Census named four test files and said there was no fifth, while the
# directory held eight; the gate read the line only for length and approved 1.0.
# E-094 measured the closure rule against that record (5/5 vs the length-only
# control's 4/5).

def _tree(tmp_path, *files):
    for rel in files:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("// x\n", encoding="utf-8")
    return str(tmp_path)


def test_census_closure_flags_an_unlisted_sibling(tmp_path):
    root = _tree(tmp_path, "test/a.test.js", "test/b.test.js", "test/c.test.js")
    census = "test/a.test.js ve test/b.test.js dosyalaridir; besinci bir dosya yoktur."
    issue = gate.census_closure_issue(census, root)
    assert issue and "c.test.js" in issue


def test_census_closure_accepts_a_complete_listing(tmp_path):
    root = _tree(tmp_path, "test/a.test.js", "test/b.test.js")
    census = "test/a.test.js ve test/b.test.js dosyalaridir; besinci bir dosya yoktur."
    assert gate.census_closure_issue(census, root) is None


def test_census_closure_flags_a_named_file_that_does_not_exist(tmp_path):
    # A population nobody can open is not a closed set. When the directory the
    # claim names does exist, a ghost filename is refused rather than passed.
    root = _tree(tmp_path, "test/a.test.js")
    census = "test/a.test.js ve test/ghost.test.js dosyalaridir; besinci bir dosya yoktur."
    issue = gate.census_closure_issue(census, root)
    assert issue and "ghost.test.js" in issue


def test_census_closure_ignores_a_layout_the_tree_does_not_hold(tmp_path):
    # A bench the experiment is about to write: the directory does not exist
    # yet, so there is nothing to compare and the check stays silent.
    root = _tree(tmp_path, "docs/a.md")
    census = "scripts/bench/new-bench.js ve scripts/bench/other.js; besinci bir dosya yoktur."
    assert gate.census_closure_issue(census, root) is None


def test_census_closure_accepts_a_named_derivation(tmp_path):
    root = _tree(tmp_path, "test/a.test.js", "test/b.test.js", "test/c.test.js")
    census = ("scripts/bench/bench-*.js altindaki tum tezgahlar; sayim "
              "`grep -l legacy scripts/bench/*.js` ile yapilir.")
    assert gate.census_closure_issue(census, root) is None


def test_census_closure_ignores_a_semantic_population(tmp_path):
    root = _tree(tmp_path, "test/a.test.js", "test/b.test.js")
    census = "the five enumerated cases are the complete closed set"
    assert gate.census_closure_issue(census, root) is None


def test_census_closure_ignores_a_claim_about_paths_inside_one_file(tmp_path):
    # "the complete set of access paths IN server.js" is about paths inside the
    # file, not the files of its directory — reading it as a directory claim
    # flagged a legitimate record over the 12 siblings in src/.
    root = _tree(tmp_path, "src/server.js", "src/a.js", "src/b.js")
    census = "the access paths in src/server.js are the complete set of write routes"
    assert gate.census_closure_issue(census, root) is None


def test_contract_draft_checks_closure_when_a_root_is_given(tmp_path):
    root = _tree(tmp_path, "test/a.test.js", "test/b.test.js", "test/c.test.js")
    text = _contract_text(Census="test/a.test.js ve test/b.test.js; besinci bir dosya yoktur.")
    assert gate.contract_draft_issue(text, "rate == 1.0") is None  # no tree, no check
    assert gate.contract_draft_issue(text, "rate == 1.0", root) is not None


# --- schema attestation for new drafts --------------------------------------

def test_attestation_required_for_a_new_record():
    text = (
        "## Experiment: E-001 — new draft\n"
        "- **Date:** 2026-11-15\n"
        "- **Hypothesis:** H-001: \"x >= 0.9\"\n"
    )
    assert gate.schema_attestation_issue(text, "E-001.md") is not None


def test_attestation_not_required_for_a_legacy_record():
    text = (
        "## Experiment: E-001 — legacy\n"
        "- **Date:** 2026-10-01\n"
        "- **Hypothesis:** H-001: \"x >= 0.9\"\n"
    )
    assert gate.schema_attestation_issue(text, "E-001.md") is None


def test_attestation_accepts_the_cli_marker():
    text = (
        "## Experiment: E-001 — generated\n"
        "- **Date:** 2026-11-15\n"
        "- **Record Schema:** metodoloji.record/v1\n"
        "- **Hypothesis:** H-001: \"x >= 0.9\"\n"
    )
    assert gate.schema_attestation_issue(text, "E-001.md") is None


def test_measurement_timeout_is_bounded(monkeypatch):
    monkeypatch.delenv("METODOLOJI_MEASUREMENT_TIMEOUT", raising=False)
    assert gate.measurement_timeout() == gate.DEFAULT_MEASUREMENT_TIMEOUT
    monkeypatch.setenv("METODOLOJI_MEASUREMENT_TIMEOUT", "999999")
    assert gate.measurement_timeout() == gate.MAX_MEASUREMENT_TIMEOUT
    monkeypatch.setenv("METODOLOJI_MEASUREMENT_TIMEOUT", "abc")
    assert gate.measurement_timeout() == gate.DEFAULT_MEASUREMENT_TIMEOUT


def test_contract_bench_honours_the_same_budget(monkeypatch):
    """The bench runs INSIDE the gate's budget: it must not cap lower.

    A hard-coded 1800s in the bench made a slow (but healthy) suite report a
    timeout before the gate's own limit — the outer timeout is the gate's, and
    both sides read the same clamped environment value.
    """
    import importlib.util
    from pathlib import Path

    root = Path(gate.__file__).resolve().parents[3]
    bench_path = root / "scripts" / "bench" / "bench_methodology_contract.py"
    spec = importlib.util.spec_from_file_location("bench_budget", bench_path)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    monkeypatch.delenv("METODOLOJI_MEASUREMENT_TIMEOUT", raising=False)
    assert bench.measurement_timeout() == gate.DEFAULT_MEASUREMENT_TIMEOUT
    monkeypatch.setenv("METODOLOJI_MEASUREMENT_TIMEOUT", "999999")
    assert bench.measurement_timeout() == gate.MAX_MEASUREMENT_TIMEOUT
    monkeypatch.setenv("METODOLOJI_MEASUREMENT_TIMEOUT", "abc")
    assert bench.measurement_timeout() == gate.DEFAULT_MEASUREMENT_TIMEOUT




# --- metric suffix parity (E-068) -------------------------------------------
# A live session's gate printed no metric for `tenant_routing_scope=1.0`
# because the value regex hard-coded its suffix list while `metric_stem` used a
# separate tuple that DID strip `_scope`; the session renamed the metric to
# `..._validity` to get a decision. The regex is now built from the tuple.

def test_metric_scope_suffix_is_measured_and_stemmed():
    m = gate.MEASURED_RE.search("tenant_routing_scope=1.00 (17/17)")
    assert m is not None, "the `_scope` suffix must be parseable"
    assert gate.metric_stem(m.group(1)) == "tenant_routing"


def test_metric_suffixes_and_the_regex_cannot_drift():
    """Every suffix the stemmer knows is parseable, and vice versa."""
    for suffix in gate.METRIC_SUFFIXES:
        line = f"thing{suffix}=0.50 (1/2)"
        m = gate.MEASURED_RE.search(line)
        assert m is not None, f"{suffix} is stemmed but not parsed: {line}"


# --- rule 7: a control's non-zero exit is a verdict, not a gate error --------

def test_control_arm_may_exit_non_zero_and_still_report(monkeypatch):
    """The broken arm is EXPECTED to fail; its exit code must not abort the gate.

    Live sessions chained `; exit 0` onto their control command so the gate
    would read the falling metric — defeating the point of a falsifiability
    check. A tolerated run parses the metric regardless of exit status.
    """
    class _P:
        returncode = 1
        stdout = "routing_validity=0.25 (3/12)\n"
        stderr = ""

    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: _P())
    val, x, y, stem = gate.run_and_measure("broken", tolerate_failure=True)
    assert (val, x, y, stem) == (0.25, 3, 12, "routing")


def test_control_arm_that_prints_no_metric_still_fails_closed(monkeypatch):
    """A crash proves nothing: a tolerated run with no metric is refused."""
    class _P:
        returncode = 1
        stdout = "Traceback (most recent call last): ...\n"
        stderr = ""

    monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: _P())
    try:
        gate.run_and_measure("broken", tolerate_failure=True)
    except ValueError as exc:
        assert "could not parse" in str(exc)
    else:
        raise AssertionError("a control with no metric must not be read as falsified")


# --- evidence provenance: which arm did the samples measure? -----------------

def _samples(tmp_path, arms):
    import json
    path = tmp_path / "samples.jsonl"
    path.write_text("".join(json.dumps({"case": i, "ok": True, "impl": a}) + "\n"
                            for i, a in enumerate(arms)), encoding="utf-8")
    return path


def test_samples_without_an_impl_arm_are_refused(tmp_path):
    """Silent fallback is the E-064 failure: undeclared arm, reference numbers."""
    import json
    path = tmp_path / "samples.jsonl"
    path.write_text(json.dumps({"case": 0, "ok": True}) + "\n", encoding="utf-8")
    assert "declares no sample arm" in gate._sample_impl_refusal(path, ("product",))


def test_experiment_approval_refuses_a_reference_arm(tmp_path):
    path = _samples(tmp_path, ["reference"])
    assert "may only approve product" in gate._sample_impl_refusal(path, ("product",))


def test_contract_approval_may_measure_the_reference_arm(tmp_path):
    path = _samples(tmp_path, ["reference", "reference"])
    assert gate._sample_impl_refusal(path, ("product", "reference")) == ""


def test_samples_predating_scoped_code_are_refused(tmp_path):
    """E-064: samples written 86 s BEFORE the product module existed."""
    import os
    code = tmp_path / "src" / "token-pool.js"
    code.parent.mkdir()
    code.write_text("export {}\n", encoding="utf-8")
    samples = tmp_path / "samples.jsonl"
    samples.write_text("{}\n", encoding="utf-8")
    old = time.time() - 600
    os.utime(samples, (old, old))
    reason = gate._scope_mtime_refusal(str(tmp_path), "src/**", old, "samples.jsonl")
    assert "predates" in reason and "src/token-pool.js" in reason


def test_samples_newer_than_scoped_code_are_accepted(tmp_path):
    import os
    code = tmp_path / "src" / "token-pool.js"
    code.parent.mkdir()
    code.write_text("export {}\n", encoding="utf-8")
    old = time.time() - 600
    os.utime(code, (old, old))
    assert gate._scope_mtime_refusal(str(tmp_path), "src/**", time.time(), "s.jsonl") == ""


def test_forged_hash_message_names_the_components_it_checked(tmp_path, monkeypatch, capsys):
    """A refusal must not assert a cause it never tested.

    Twelve live records declare no amendments and re-derive from the genesis
    chain, yet the verifier said "the plan (amendments) changed after approval".
    Their Planned Files lines had been rewritten by a rename commit — an operator
    following the old message hunts for an amendment that was never made.
    """
    monkeypatch.setenv("METODOLOJI_GATE_KEY", "test-secret")
    plan = _plan_module()
    rec = _draft_with_plan(tmp_path, eid="E-202", planned="src/a.py, src/b.py")
    text = rec.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=False)
    cmd = "run x"
    tok = gate.gate_token("fake_accuracy >= 0.90", 1.0, "E-202", b"test-secret",
                          cmd, "none", plan.final_plan_hash(text))
    for label, value in (
            ("- **Raw Results:**", "measured=1.0; n=40"),
            ("- **Uncertainty:**", "none (adequate)"),
            ("- **Metric:**", "consistent"),
            ("- **Measurement Command:**", cmd),
            ("- **Decision:**", "APPROVED — H-001: measured=1.0 >= threshold=0.90"),
            ("- **Gate Evidence:**",
             f'measured=1.0 claim="fake_accuracy >= 0.90" {tok}'),
            ("- **Next Step:**", "Proceed to Code"),
            ("- **Status:**", "completed"),
            ("- **Final Plan Hash:**", plan.final_plan_hash(text))):
        lines = gate.upsert(lines, label, value)
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 0
    # A rename commit rewrites the planned set without touching amendments.
    lines = gate.upsert(rec.read_text(encoding="utf-8").splitlines(keepends=False),
                        "- **Planned Files:**", "src/renamed.py")
    rec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert gate.verify(str(rec)) == 1
    out = capsys.readouterr().out
    assert "no amendment" in out
    assert "planned file(s)" in out
    assert "(amendments) changed after approval" not in out
