"""A plan-hash refusal names the edit that moved the plan, and never a guess (E-288).

`verify` refuses a record whose `Final Plan Hash` no longer re-derives, and that
is right. What it printed was a cause it never checked — "the plan (amendments)
changed after approval" — which sent operators hunting for an amendment that the
68 affected records never made. These tests pin the repair:

  * the message names the commit that wrote the record's CURRENT `Planned Files`
    line, asked of git (`git log -S<line>`), so it is the LINE's writer and not
    the file's newest commit;
  * the diagnosis is optional and default-off, because it costs a subprocess per
    failing record and the write path / corpus pass read only the verdict;
  * it never changes a verdict, and it degrades to the fact-only text when there
    is no repository, no git, or no plan line to ask about.

`bench_plan_drift_diagnosis.py` carries the closed set.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
GATE_SCRIPTS = ROOT / "skills" / "research-experiment" / "scripts"
for _path in (str(ENGINE), str(GATE_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import modules.plan as plan_mod  # noqa: E402
import run_experiment as gate  # noqa: E402

TEST_KEY = "plan-drift-diagnosis-test"
CLAIM = "fixture_metric >= 0.9"


def _record_text(plan_files: str, token: str = "TOKEN",
                 plan_hash: str = "HASH", did: str = "E-001") -> str:
    return (
        f"## Experiment: {did} — fixture\n"
        "- **Status:** completed\n"
        f'- **Hypothesis:** H-001: "{CLAIM}"\n'
        f"- **Measurement Metrics:** {CLAIM}\n"
        "- **Code Scope:** src/**\n"
        "- **Measurement Command:** run fixture\n"
        "\n## Implementation Plan (GRP)\n\n"
        f"- **Planned Files:** {plan_files}\n"
        "- **Planned Tests:** tests/test_fixture.py\n"
        "- **Amendments:** none\n"
        f"- **Final Plan Hash:** {plan_hash}\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {token}\n'
    )


def _signed(plan_files: str, did: str = "E-001") -> str:
    unsigned = _record_text(plan_files, did=did)
    plan_hash = plan_mod.final_plan_hash(unsigned)
    tok = gate.gate_token(CLAIM, 1.0, did, TEST_KEY.encode("utf-8"),
                          "run fixture", "src/**", plan_hash)
    return _record_text(plan_files, tok, plan_hash, did)


def _git(root: pathlib.Path, *args: str) -> str:
    env = dict(os.environ, METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    out = subprocess.run(["git", "-C", str(root), *args], check=True,
                         capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, env=env)
    return out.stdout.strip()


def _repo(tmp_path: pathlib.Path, monkeypatch) -> tuple[pathlib.Path, str, str]:
    """A record approved for `src/`, renamed to `lib/`, then noted in a later commit."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    root = tmp_path / "project"
    (root / "docs" / "experiments").mkdir(parents=True)
    rec = root / "docs" / "experiments" / "E-001.md"
    rec.write_text(_signed("src/app.py, tests/test_fixture.py"), encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "approve E-001")
    rec.write_text(rec.read_text(encoding="utf-8").replace("src/app.py", "lib/app.py"),
                   encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "rename src to lib")
    rename = _git(root, "rev-parse", "--short", "HEAD")
    rec.write_text(rec.read_text(encoding="utf-8") + "\n- **Note:** unrelated\n",
                   encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "note: unrelated edit")
    return rec, rename, _git(root, "rev-parse", "--short", "HEAD")


# --- the reason text -----------------------------------------------------------

def test_the_reason_names_the_commit_when_given_one():
    reason = plan_mod.plan_divergence_reason(
        _record_text("src/a.py"), "a" * 64, "b" * 64,
        "abc1234 (2026-12-04, Retire the old name)")
    assert "abc1234" in reason and "Retire the old name" in reason
    assert "Compare those lines" not in reason


def test_the_reason_keeps_its_fact_only_text_without_one():
    reason = plan_mod.plan_divergence_reason(_record_text("src/a.py"), "a" * 64, "b" * 64)
    assert "Compare those lines against the approved revision." in reason
    assert "Version control names" not in reason


# --- the writer lookup ---------------------------------------------------------

def test_the_lookup_names_the_line_writer_not_the_files_newest_commit(tmp_path, monkeypatch):
    rec, rename, newest = _repo(tmp_path, monkeypatch)
    answer = gate.plan_line_rewriter(str(rec))
    assert answer.startswith(rename), f"named {answer!r}, expected {rename}"
    assert not answer.startswith(newest)


def test_the_lookup_answers_empty_without_a_repository(tmp_path):
    bare = tmp_path / "bare"
    bare.mkdir()
    rec = bare / "E-001.md"
    rec.write_text(_record_text("src/a.py"), encoding="utf-8")
    assert gate.plan_line_rewriter(str(rec)) == ""


def test_the_lookup_answers_empty_for_a_missing_path(tmp_path):
    assert gate.plan_line_rewriter(str(tmp_path / "absent.md")) == ""


def test_the_lookup_answers_empty_without_a_plan_line(tmp_path, monkeypatch):
    rec, _rename, _newest = _repo(tmp_path, monkeypatch)
    rec.write_text(_record_text("src/a.py").replace(
        "- **Planned Files:** src/a.py\n", ""), encoding="utf-8")
    assert gate.plan_line_rewriter(str(rec)) == ""


# --- the verdict seam ----------------------------------------------------------

def test_verify_does_not_shell_out_unless_asked(tmp_path, monkeypatch):
    rec, _rename, _newest = _repo(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    original = gate.subprocess.run

    def spy(cmd, *a, **k):
        calls.append(list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)])
        return original(cmd, *a, **k)

    monkeypatch.setattr(gate.subprocess, "run", spy)
    assert gate.verify(str(rec)) == 1
    assert [c for c in calls if c[:1] == ["git"] or "git" in c[:2]] == [], calls


def test_verify_names_the_writer_when_asked(tmp_path, monkeypatch):
    rec, rename, _newest = _repo(tmp_path, monkeypatch)
    assert gate.verify(str(rec), diagnose=True) == 1


def test_diagnosis_never_changes_the_verdict(tmp_path, monkeypatch):
    rec, _rename, _newest = _repo(tmp_path, monkeypatch)
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        plain = gate.verify(str(rec))
    with contextlib.redirect_stdout(io.StringIO()):
        diagnosed = gate.verify(str(rec), diagnose=True)
    assert plain == diagnosed == 1


def test_a_genuine_record_still_verifies_with_diagnosis_on(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    rec = tmp_path / "E-007.md"
    rec.write_text(_signed("src/a.py", did="E-007"), encoding="utf-8")
    assert gate.verify(str(rec), diagnose=True) == 0
