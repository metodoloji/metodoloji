"""One approval is read once, by the reader that owns each answer (E-286).

`verify()` parsed the same record text four times (main parse, `record_kind`,
`record_kind_issue`, `witness_commit`), and the commit-time scope mirror read and
parsed every record itself before running an uncached `verify()` on it. These
tests pin the repaired contract: one parse per verify (the helpers accept the
caller's parse), and the mirror asks `guard._cached_verify` — the engine's one
reader of (genuine?, scope) — instead of re-implementing both questions.

`bench_scope_coverage_single_reader.py` carries the closed set.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENGINE = ROOT / "hooks" / "engine"
GATE_SCRIPTS = ROOT / "skills" / "research-experiment" / "scripts"
for _path in (str(ENGINE), str(GATE_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import modules.guard as guard  # noqa: E402
import run_experiment as gate  # noqa: E402

TEST_KEY = "scope-single-reader-test"
CLAIM = "fixture_metric >= 0.9"


# --- the parse is the caller's, not the helper's -------------------------------

def _approved_text(scope: str = "src/**") -> str:
    tok = gate.gate_token(CLAIM, 1.0, "E-001", TEST_KEY.encode("utf-8"),
                          "run fixture", scope)
    return (
        "## Experiment: E-001 — fixture\n"
        "- **Status:** completed\n"
        "- **Record Kind:** contract\n"
        f'- **Hypothesis:** H-001: "{CLAIM}"\n'
        f"- **Measurement Metrics:** {CLAIM}\n"
        f"- **Code Scope:** {scope}\n"
        "- **Measurement Command:** run fixture\n"
        "- **Raw Results:** measured=1.0; n=40\n"
        "- **Uncertainty:** none (adequate)\n"
        "- **Metric:** consistent\n"
        "- **Decision:** APPROVED — H-001: measured=1.0 >= threshold=0.9\n"
        f'- **Gate Evidence:** measured=1.0 claim="{CLAIM}" {tok}\n'
        "- **Next Step:** Proceed to Code\n"
    )


def test_verify_parses_the_record_once(tmp_path, monkeypatch):
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    rec = tmp_path / "E-001.md"
    rec.write_text(_approved_text(), encoding="utf-8")
    calls: list[str] = []
    original = gate.record_fields

    def spy(text, *a, **k):
        calls.append(text)
        return original(text, *a, **k)

    monkeypatch.setattr(gate, "record_fields", spy)
    assert gate.verify(str(rec)) == 0
    assert len(calls) == 1, f"verify parsed the record {len(calls)} times"


def test_record_kind_reads_the_passed_parse_not_the_text():
    text = _approved_text()
    fields = gate.record_fields(text)
    assert gate.record_kind(text) == gate.record_kind(text, fields) == "contract"
    # An empty parse is the caller's answer, not a cue to re-read the text — the
    # helper must not silently fall back to parsing when `fields` is supplied.
    assert gate.record_kind(text, {}) == gate.KIND_EXPERIMENT


def test_record_kind_issue_reads_the_passed_parse():
    text = _approved_text()
    assert gate.record_kind_issue(text, gate.record_fields(text)) is None
    assert gate.record_kind_issue(text, {"Record Kind": "bogus"}) is not None


def test_witness_commit_reads_the_passed_parse():
    text = ("- **Witness:** commit=" + "deadbeef" * 5
            + " tree=none scope=none\n")
    assert gate.witness_commit(text) == "deadbeef" * 5
    assert gate.witness_commit(text, {}) == ""


def test_a_scope_widened_after_approval_is_still_forged(tmp_path, monkeypatch):
    """Threading the parse must not weaken the binding the token carries."""
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    rec = tmp_path / "E-001.md"
    rec.write_text(_approved_text().replace("- **Code Scope:** src/**",
                                            "- **Code Scope:** src/**, lib/**"),
                   encoding="utf-8")
    assert gate.verify(str(rec)) == 1


# --- the mirror asks the engine's reader ---------------------------------------

def _git(root: pathlib.Path, *args: str) -> None:
    env = dict(os.environ, METODOLOJI_GATE_KEY=TEST_KEY,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL, env=env)


def _project(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    monkeypatch.setenv("METODOLOJI_GATE_KEY", TEST_KEY)
    root = tmp_path / "project"
    for sub in ("src", "lib", "app", "docs/experiments"):
        (root / sub).mkdir(parents=True)
    (root / "src" / "app.py").write_text("# baseline\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "baseline")
    exp = root / "docs" / "experiments"
    (exp / "E-001.md").write_text(_approved_text("src/**"), encoding="utf-8")
    (exp / "E-002.md").write_text(_approved_text("lib/**").replace(
        "- **Code Scope:** lib/**", "- **Code Scope:** lib/**, app/**"),
        encoding="utf-8")  # widened after signing -> FORGED
    (exp / "E-003.md").write_text(
        _approved_text("app/**").split("- **Decision:**")[0], encoding="utf-8")
    (root / "lib" / "x.py").write_text("# probe\n", encoding="utf-8")
    (root / "app" / "main.py").write_text("# probe\n", encoding="utf-8")
    return root


def _reset() -> None:
    guard._VERIFY_CACHE.clear()
    guard._cached_scope.cache_clear()
    from modules import freshness as fr
    fr.reset_cache()


def test_the_mirror_parses_each_record_at_most_twice(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _reset()
    calls: list[str] = []
    original = gate.record_fields

    def spy(text, *a, **k):
        calls.append(text)
        return original(text, *a, **k)

    monkeypatch.setattr(gate, "record_fields", spy)
    guard._check_scope_coverage(str(root))
    records = len(list((root / "docs" / "experiments").glob("E-*.md")))
    assert len(calls) <= 2 * records, \
        f"{len(calls)} parses for {records} records ({len(calls) / records:.2f}/record)"


def test_the_mirror_reuses_a_verification_within_one_call(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _reset()
    assert guard.find_approved("src/app.py", root=str(root))[0] is True
    seen: list[str] = []
    original = gate.verify

    def spy(path, *a, **k):
        seen.append(pathlib.Path(path).stem)
        return original(path, *a, **k)

    monkeypatch.setattr(gate, "verify", spy)
    guard._check_scope_coverage(str(root))
    assert "E-001" not in seen, \
        "the mirror re-verified a record find_approved had already verified"


def test_an_edited_record_is_verified_again(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    # An edit inside E-001's own scope: the mirror asks a record's token only
    # when its scope could cover an edited path (E-287), so a record nothing
    # touches is legitimately never verified and cannot witness invalidation.
    (root / "src" / "app.py").write_text("# probe\n", encoding="utf-8")
    _reset()
    guard._check_scope_coverage(str(root))
    rec = root / "docs" / "experiments" / "E-001.md"
    rec.write_text(rec.read_text(encoding="utf-8") + "\n- **Note:** edited\n",
                   encoding="utf-8")
    seen: list[str] = []
    original = gate.verify

    def spy(path, *a, **k):
        seen.append(pathlib.Path(path).stem)
        return original(path, *a, **k)

    monkeypatch.setattr(gate, "verify", spy)
    guard._check_scope_coverage(str(root))
    assert "E-001" in seen, "a rewritten record must not answer from an older parse"


def test_the_mirror_reports_the_rule_s_misses(tmp_path, monkeypatch):
    root = _project(tmp_path, monkeypatch)
    _reset()
    misses, ran = guard._check_scope_coverage(str(root))
    assert ran is True
    assert set(misses) == {"lib/x.py", "app/main.py"}, misses


def test_the_mirror_fails_open_when_the_gate_is_unreachable(tmp_path, monkeypatch):
    """An unreachable gate must read as 'not measured', never as 'all misses'."""
    root = _project(tmp_path, monkeypatch)
    monkeypatch.setattr(guard, "_load_gate", lambda: False)
    monkeypatch.setattr(guard, "gate", None)
    assert guard._check_scope_coverage(str(root)) == ([], False)
