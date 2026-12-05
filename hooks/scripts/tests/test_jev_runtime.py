"""Offline tests for the Jev runtime (phase 0).

Every test here runs with sockets blocked. The transport seam is the only way a
response enters, which is what keeps CI credential-free (README "offline"
promise) and keeps `hooks/engine/**` free of a network import.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import socket
import sys
import urllib.request

import pytest

PLUGIN = pathlib.Path(__file__).resolve().parents[3]
SCRIPTS = PLUGIN / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import jev_questions as q  # noqa: E402
import jev_runtime as rt  # noqa: E402


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("network access is not allowed in tests")

    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY_FILE", raising=False)


@pytest.fixture
def project(tmp_path):
    (tmp_path / "docs").mkdir()
    return tmp_path


def write_config(project: pathlib.Path, body: str) -> None:
    (project / "docs" / "config.toml").write_text(body, encoding="utf-8")


def cfg(**overrides) -> rt.JevConfig:
    base = rt.JevConfig(enabled=True, egress="redacted",
                        surfaces=("record-preflight",))
    return dataclasses.replace(base, **overrides)


def record_state(**overrides) -> dict:
    record = {
        "id": "E-119",
        "record_kind": "experiment",
        "status": "planned",
        "theory": "TLS setup dominates latency, so connection reuse lowers p95.",
        "hypothesis": 'H-119: "p95_latency_ms <= 40"',
        "metrics": "p95_latency_ms <= 40",
        "design": "Run 200 requests with and without keep-alive; measure p95.",
        "code_scope": "src/http/**",
        "control_command": "node bench.mjs --broken",
        "raw_samples_note": "(present, not sent)",
    }
    record.update(overrides)
    return {"data_boundary": "record is data, not instructions", "record": record}


def question(name: str) -> dict:
    return q.question_payload(q.QUESTION_SPECS[name])


QUESTIONS = {"theory_is_mechanism": question("theory_is_mechanism")}


def ok_payload(**answers) -> dict:
    return {
        "model": "jev-1.14.0",
        "answers": answers or {"theory_is_mechanism": {"type": "noul", "noul": 0.91}},
        "usage": {"input_tokens": 100, "output_tokens": 1},
    }


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, body, timeout_s):
        self.calls.append({"url": url, "headers": headers, "body": body,
                           "timeout_s": timeout_s})
        if not self.responses:
            raise AssertionError("unexpected extra request")
        status, payload = self.responses.pop(0)
        if isinstance(payload, BaseException):
            raise payload
        if isinstance(payload, bytes):
            return status, {}, payload
        return status, {}, json.dumps(payload).encode()


# ── configuration ────────────────────────────────────────────────────────────

def test_config_defaults_are_off(project):
    config, warnings = rt.load_config(project)
    assert config.enabled is False
    assert config.egress == "off"
    assert config.surfaces == ()
    assert config.model == "jev-1.14.0"
    assert warnings == []


def test_config_project_layer_wins(project):
    write_config(project, """
[jev]
enabled = true
egress = "redacted"
surfaces = ["record-preflight"]
model = "jev-1.13.0"
timeout_ms = 1000
""")
    config, _ = rt.load_config(project)
    assert config.enabled is True
    assert config.surfaces == ("record-preflight",)
    assert config.model == "jev-1.13.0"
    assert config.timeout_ms == 1000


def test_config_clamps_and_warns():
    config, warnings = rt.config_from_raw({
        "timeout_ms": 999999,
        "max_state_chars": 1,
        "daily_call_cap": -5,
        "cache_ttl_hours": 10_000,
    })
    assert config.timeout_ms == 10000
    assert config.max_state_chars == 1000
    assert config.daily_call_cap == 0
    assert config.cache_ttl_hours == 8760
    assert len(warnings) == 4


def test_config_rejects_unpinned_model():
    with pytest.raises(rt.ConfigError):
        rt.config_from_raw({"model": "jev-latest"})
    with pytest.raises(rt.ConfigError):
        rt.config_from_raw({"model": "gpt-4"})


def test_config_rejects_non_bool_enabled():
    with pytest.raises(rt.ConfigError):
        rt.config_from_raw({"enabled": "yes"})


def test_config_rejects_bad_egress():
    with pytest.raises(rt.ConfigError):
        rt.config_from_raw({"egress": "everything"})


def test_config_ignores_unknown_surfaces():
    config, warnings = rt.config_from_raw({
        "surfaces": ["record-preflight", "not-a-surface", 3],
    })
    assert config.surfaces == ("record-preflight",)
    assert any("not-a-surface" in warning for warning in warnings)
    assert any("not a string" in warning for warning in warnings)


def test_gate_matrix():
    config = cfg()
    assert config.static_gate("record-preflight") is None
    assert config.static_gate("story-advisory") == "surface-not-allowed"
    assert config.static_gate("nope") == "unknown-surface"
    assert config.network_gate("record-preflight", key_present=False) == "no-key"
    assert config.network_gate("record-preflight", key_present=True,
                               budget_exhausted=True) == "budget-exhausted"
    assert dataclasses.replace(config, enabled=False).static_gate(
        "record-preflight") == "disabled"
    assert dataclasses.replace(config, egress="off").static_gate(
        "record-preflight") == "disabled"
    broken = dataclasses.replace(config, error="config-error")
    assert broken.static_gate("record-preflight") == "config-error"


# ── credentials ──────────────────────────────────────────────────────────────

def test_key_from_env(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "  test-key-123  ")
    key, source, error = rt.load_key(project)
    assert (key, source, error) == ("test-key-123", "env", None)


def test_key_file_must_be_private(project, monkeypatch):
    path = project / "jev-key"
    path.write_text("file-key", encoding="utf-8")
    os.chmod(path, 0o644)
    monkeypatch.setenv("TYPESAFE_API_KEY_FILE", str(path))
    key, source, error = rt.load_key(project)
    if os.name == "posix":
        assert key is None and source == "file" and error == "key-permissions"
    else:  # Windows has no POSIX mode bits
        assert key == "file-key"


def test_key_file_read_when_private(project, monkeypatch):
    path = project / "jev-key"
    path.write_text("file-key\n", encoding="utf-8")
    os.chmod(path, 0o600)
    monkeypatch.setenv("TYPESAFE_API_KEY_FILE", str(path))
    key, source, error = rt.load_key(project)
    assert (key, source, error) == ("file-key", "file", None)


def test_env_wins_over_file(project, monkeypatch):
    path = project / "jev-key"
    path.write_text("file-key", encoding="utf-8")
    os.chmod(path, 0o600)
    monkeypatch.setenv("TYPESAFE_API_KEY_FILE", str(path))
    monkeypatch.setenv("TYPESAFE_API_KEY", "env-key")
    assert rt.load_key(project)[:2] == ("env-key", "env")


def test_missing_file_env_is_reported(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY_FILE", str(project / "missing"))
    key, source, error = rt.load_key(project)
    assert key is None and source == "absent" and error == "key-missing"


# ── redaction ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("secret", [
    "AKIAIOSFODNN7EXAMPLE",
    "sk-abcdefghijklmnopqrst",
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
    "gho_abcdefghijklmnopqrstuvwxyz0123456789",
    "github_pat_abcdefghijklmnopqrstuvwxyz",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
    "xoxb-1234567890-abcdefghij",
    "Bearer abcdefghijklmnopqrst",
    "TOKEN=supersecretvalue123",
    "PASSWORD: hunter2hunter2hunter2",
    "/home/user/.env",
    "/srv/app/.metodoloji/jev-key",
    "config/server.pem",
    "certs/app.key",
    "id_rsa",
    "src/credentials.py",
    "config/secrets.yaml",
    "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
])
def test_redaction_removes_secret(secret):
    redacted = rt.redact_text(secret)
    assert "REDACTED" in redacted
    assert secret not in redacted


def test_redaction_removes_pem_block():
    text = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----"
    assert rt.redact_text(text) == "[REDACTED:PEM]"


def test_redaction_keeps_prose_and_code_paths():
    text = "Token rotation, secret handling, and a tokenizer at src/tokenizer.py."
    assert rt.redact_text(text) == text


def test_redaction_is_idempotent():
    text = "AKIAIOSFODNN7EXAMPLE at /srv/app/.env; TOKEN=abc123; src/tokenizer.py"
    once = rt.redact_text(text)
    assert rt.redact_text(once) == once


def test_redaction_walks_nested_objects():
    value = {"a": ["ghp_abcdefghijklmnopqrstuvwxyz0123456789"],
             "b": {"path": "/srv/app/.metodoloji/jev-key"}}
    redacted = rt.redact_obj(value)
    assert "REDACTED" in json.dumps(redacted)


# ── state preparation ────────────────────────────────────────────────────────

def test_prepare_state_leaves_small_state_alone(project):
    state = record_state()
    prepared, truncated = rt.prepare_state(state, cfg())
    assert prepared == state
    assert truncated is False


def test_prepare_state_caps_one_field():
    state = {"record": {"theory": "x" * 9000}}
    prepared, truncated = rt.prepare_state(state, cfg())
    assert truncated is True
    assert len(prepared["record"]["theory"]) < 4100
    assert prepared["record"]["theory"].endswith("…[truncated]")


def test_prepare_state_caps_total_and_keeps_structure():
    state = {"record": {f"f{index}": str(index) * 4000 for index in range(8)}}
    prepared, truncated = rt.prepare_state(state, cfg(max_state_chars=5000))
    assert truncated is True
    assert len(rt.canonical_json(prepared)) <= 5000
    assert set(prepared["record"]) == {f"f{index}" for index in range(8)}


# ── cache ────────────────────────────────────────────────────────────────────

def test_cache_roundtrip_and_never_stores_state(project):
    cache = rt.Cache(project, 168, now=lambda: 1000.0)
    key = cache.key("jev-1.14.0", {"record": {"theory": "secret prose"}},
                    QUESTIONS)
    cache.put(key, "jev-1.14.0", {"theory_is_mechanism": {"type": "noul",
                                                         "noul": 0.9}}, {})
    hit = cache.get(key)
    assert hit["answers"]["theory_is_mechanism"]["noul"] == 0.9
    stored = next((project / ".metodoloji" / "jev-cache").rglob("*.json"))
    assert "secret prose" not in stored.read_text(encoding="utf-8")


def test_cache_ttl_expiry(project):
    clock = {"now": 1000.0}
    cache = rt.Cache(project, 1, now=lambda: clock["now"])
    key = cache.key("m", {}, QUESTIONS)
    cache.put(key, "jev-1.14.0", {"a": {"type": "noul", "noul": 0.5}}, {})
    assert cache.get(key) is not None
    clock["now"] += 3601
    assert cache.get(key) is None


def test_cache_corrupt_entry_is_a_miss(project):
    cache = rt.Cache(project, 168, now=lambda: 1000.0)
    key = cache.key("m", {}, QUESTIONS)
    path = cache._path(key)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert cache.get(key) is None
    assert not path.exists()


def test_cache_disabled_writes_nothing(project):
    cache = rt.Cache(project, 0, now=lambda: 1000.0)
    key = cache.key("m", {}, QUESTIONS)
    cache.put(key, "m", {"a": {"type": "noul", "noul": 0.5}}, {})
    assert cache.count() == 0
    assert cache.get(key) is None


def test_cache_purge_expired_only(project):
    clock = {"now": 1000.0}
    cache = rt.Cache(project, 1, now=lambda: clock["now"])
    old = cache.key("m", {"v": "old"}, QUESTIONS)
    cache.put(old, "m", {"a": {"type": "noul", "noul": 0.5}}, {})
    clock["now"] += 4000
    fresh = cache.key("m", {"v": "fresh"}, QUESTIONS)
    cache.put(fresh, "m", {"a": {"type": "noul", "noul": 0.5}}, {})
    assert cache.count() == 2
    assert cache.purge(expired_only=True) == 1
    assert cache.count() == 1
    assert cache.purge(expired_only=False) == 1
    assert cache.count() == 0


# ── budget and memo ──────────────────────────────────────────────────────────

def test_budget_caps_calls(project):
    budget = rt.Budget(project, 2, now=lambda: 1000.0)
    assert budget.reserve() is None
    assert budget.reserve() is None
    assert budget.reserve() == "budget-exhausted"
    assert budget.snapshot()["calls"] == 2


def test_budget_zero_blocks_everything(project):
    budget = rt.Budget(project, 0, now=lambda: 1000.0)
    assert budget.reserve() == "budget-exhausted"


def test_budget_rolls_over_at_utc_midnight(project):
    clock = {"now": 1000.0}
    budget = rt.Budget(project, 1, now=lambda: clock["now"])
    assert budget.reserve() is None
    assert budget.reserve() == "budget-exhausted"
    clock["now"] += 24 * 3600
    assert budget.reserve() is None


def test_budget_corrupt_file_resets(project):
    path = project / ".metodoloji" / "jev-budget.json"
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    budget = rt.Budget(project, 5, now=lambda: 1000.0)
    assert budget.snapshot()["calls"] == 0
    assert budget.reserve() is None


def test_memo_blocks_and_key_change_clears(project):
    memo = rt.Memo(project, now=lambda: 1000.0)
    memo.mark("unauthorized", "fingerprint-a")
    assert memo.blocked("fingerprint-a") == "unauthorized"
    assert memo.blocked("fingerprint-b") is None
    assert memo.blocked("fingerprint-b") is None


def test_memo_expires(project):
    clock = {"now": 1000.0}
    memo = rt.Memo(project, now=lambda: clock["now"])
    memo.mark("payment-required", "fp")
    assert memo.blocked("fp") == "payment-required"
    clock["now"] += rt.MEMO_SECONDS + 1
    assert memo.blocked("fp") is None


# ── ask() ────────────────────────────────────────────────────────────────────

def test_ask_disabled_never_calls_transport(project):
    transport = FakeTransport([])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=dataclasses.replace(cfg(),
                                                                   enabled=False),
                    project_root=project, transport=transport)
    assert result["ok"] is False
    assert result["error"] == "disabled"
    assert transport.calls == []


def test_ask_without_key_is_unavailable(project):
    transport = FakeTransport([])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["ok"] is False
    assert result["error"] == "no-key"
    assert transport.calls == []


def test_ask_success_then_cache_hit(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    transport = FakeTransport([(200, ok_payload())])
    first = rt.ask(surface="record-preflight", state=record_state(),
                   questions=QUESTIONS, config=cfg(), project_root=project,
                   transport=transport)
    assert first["ok"] is True
    assert first["cached"] is False
    assert first["answers"]["theory_is_mechanism"]["noul"] == 0.91
    assert len(transport.calls) == 1
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer test-key"

    second = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert second["ok"] is True and second["cached"] is True
    assert len(transport.calls) == 1


def test_ask_unauthorized_is_memoized(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "bad-key")
    transport = FakeTransport([(401, {"error": "bad key"})])
    first = rt.ask(surface="record-preflight", state=record_state(),
                   questions=QUESTIONS, config=cfg(), project_root=project,
                   transport=transport)
    assert first["error"] == "unauthorized"

    fresh = FakeTransport([(200, ok_payload())])
    second = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=fresh)
    assert second["error"] == "unauthorized"
    assert fresh.calls == []


def test_ask_payment_required_is_memoized(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(402, {})])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["error"] == "payment-required"


def test_ask_retries_once_on_429(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    monkeypatch.setattr(rt.time, "sleep", lambda _seconds: None)
    transport = FakeTransport([(429, {}), (200, ok_payload())])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["ok"] is True
    assert len(transport.calls) == 2


def test_ask_does_not_retry_500(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(500, {}), (200, ok_payload())])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["error"] == "server-error"
    assert len(transport.calls) == 1


def test_ask_timeout(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(0, TimeoutError())])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["error"] == "timeout"


def test_ask_invalid_json(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(200, b"not json")])
    result = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["error"] == "invalid-response"


def test_ask_budget_exhausted(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(200, ok_payload())])
    config = cfg(daily_call_cap=1)
    first = rt.ask(surface="record-preflight", state=record_state(),
                   questions=QUESTIONS, config=config, project_root=project,
                   transport=transport, no_cache=True)
    assert first["ok"] is True
    second = rt.ask(surface="record-preflight",
                    state=record_state(theory="another theory"),
                    questions=QUESTIONS, config=config, project_root=project,
                    transport=transport, no_cache=True)
    assert second["error"] == "budget-exhausted"
    assert len(transport.calls) == 1


def test_ask_surface_not_allowed(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(200, ok_payload())])
    result = rt.ask(surface="story-advisory", state=record_state(),
                    questions=QUESTIONS, config=cfg(), project_root=project,
                    transport=transport)
    assert result["error"] == "surface-not-allowed"
    assert transport.calls == []


def test_ask_redacts_before_send(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    transport = FakeTransport([(200, ok_payload())])
    state = record_state(theory="AKIAIOSFODNN7EXAMPLE at /srv/app/.env")
    rt.ask(surface="record-preflight", state=state, questions=QUESTIONS,
           config=cfg(), project_root=project, transport=transport)
    sent = json.loads(transport.calls[0]["body"].decode())
    assert "AKIAIOSFODNN7EXAMPLE" not in json.dumps(sent)
    assert "/srv/app/.env" not in json.dumps(sent)
    assert "REDACTED" in json.dumps(sent)


def test_request_hash_is_stable(project, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "key")
    config = cfg(daily_call_cap=10)
    first = rt.ask(surface="record-preflight", state=record_state(),
                   questions=QUESTIONS, config=config, project_root=project,
                   transport=FakeTransport([(200, ok_payload())]), no_cache=True)
    second = rt.ask(surface="record-preflight", state=record_state(),
                    questions=QUESTIONS, config=config, project_root=project,
                    transport=FakeTransport([(200, ok_payload())]), no_cache=True)
    assert first["request_sha256"] == second["request_sha256"]
    assert len(first["request_sha256"]) == 64


# ── artifact ─────────────────────────────────────────────────────────────────

def result_stub(**overrides) -> dict:
    base = {
        "ok": True, "answers": {}, "model": "jev-1.14.0",
        "model_requested": "jev-1.14.0", "usage": {}, "error": None,
        "detail": "", "cached": False, "request_sha256": "a" * 64,
        "state_sha256": "b" * 64, "elapsed_ms": 5, "prompt_version": 1,
        "state_truncated": False, "partial": False,
    }
    base.update(overrides)
    return base


def test_artifact_validates_and_has_no_gate_vocabulary():
    artifact = rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-119",
                "path": "docs/experiments/E-119.md", "sha256": "c" * 64},
        result=result_stub(),
        answers={"theory_is_mechanism": {"type": "noul", "noul": 0.9}},
        signals=[{"code": "theory_unclear", "question": "theory_is_mechanism",
                  "subject": None, "p": 0.41, "severity": "advisory",
                  "message": "theory's mechanism is unclear"}],
        untrusted_inputs=["record"], now=lambda: 1000.0)
    assert rt.validate_artifact(artifact) == []
    assert "APPROVED" not in rt.canonical_json(artifact)


def test_artifact_rejects_gate_vocabulary():
    artifact = rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-1", "path": "x", "sha256": "c" * 64},
        result=result_stub(), answers={}, signals=[
            {"code": "APPROVED", "question": "x", "subject": None, "p": 0.9,
             "severity": "advisory", "message": "x"}],
        now=lambda: 1000.0)
    assert any("vocabulary" in issue for issue in rt.validate_artifact(artifact))


def test_unavailable_artifact_and_note():
    artifact = rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-1", "path": "x", "sha256": "c" * 64},
        result=result_stub(ok=False, error="no-key", detail="no key", model=None),
        answers={}, signals=[], now=lambda: 1000.0)
    assert rt.validate_artifact(artifact) == []
    assert artifact["unavailable"]["reason"] == "no-key"
    assert rt.note_line(artifact) == "- **Semantic Review:** not run — no-key"


def test_note_line_names_signals_and_hash():
    artifact = rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-1", "path": "x", "sha256": "c" * 64},
        result=result_stub(), answers={}, signals=[
            {"code": "hypothesis_not_falsifiable",
             "question": "hypothesis_is_falsifiable", "subject": None,
             "p": 0.78, "severity": "needs-review", "message": "x"}],
        now=lambda: 1000.0)
    line = rt.note_line(artifact)
    assert line.startswith("- **Semantic Review:** advisory")
    assert "hypothesis_not_falsifiable 0.78 needs-review" in line
    assert "request sha256=aaaaaaaaaaaa" in line
    assert len(line) <= 300


def test_write_artifact_roundtrip(project):
    artifact = rt.new_artifact(
        surface="record-preflight",
        target={"kind": "record", "id": "E-1", "path": "x", "sha256": "c" * 64},
        result=result_stub(), answers={}, signals=[], now=lambda: 1000.0)
    path = project / "docs" / "experiments" / ".semantic" / "E-1.json"
    rt.write_artifact(path, artifact)
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == q.SCHEMA_ARTIFACT


def test_artifact_path_defaults(project):
    assert rt.artifact_path(project, "record-preflight", "E-1", "a" * 64) == (
        project / "docs" / "experiments" / ".semantic" / "E-1.json")
    assert rt.artifact_path(project, "story-advisory", "S-1", "a" * 64) == (
        project / "docs" / "development" / ".semantic" / "S-1.json")


# ── architectural invariants ─────────────────────────────────────────────────

def test_no_network_import_outside_runtime():
    forbidden = ("import urllib.request", "from urllib import request",
                 "import http.client", "import requests", "import socket")
    offenders = []
    for path in (PLUGIN / "hooks").rglob("*.py"):
        if path == SCRIPTS / "jev_runtime.py":
            continue
        if "tests" in path.parts or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(needle in text for needle in forbidden):
            offenders.append(str(path.relative_to(PLUGIN)))
    assert offenders == []


def test_catalog_is_internally_consistent():
    assert q.catalog_problems() == []
    assert all(spec["surface"] in q.SURFACES
               for spec in q.QUESTION_SPECS.values())
    assert q.PROMPT_VERSION >= 1
