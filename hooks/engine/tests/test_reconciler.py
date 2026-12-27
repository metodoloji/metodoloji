"""Tests for workflow reconciler, [workflow] gate modes, audit/guard/orient wiring."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

_ENGINE = Path(__file__).resolve().parent.parent
_ROOT = _ENGINE.parents[1]
if str(_ENGINE) not in sys.path:
    sys.path.insert(0, str(_ENGINE))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from modules import audit as audit_mod  # noqa: E402
from modules import config as config_mod  # noqa: E402
from modules import guard as guard_mod  # noqa: E402
from modules import reconciler  # noqa: E402
from hooks.workflow import engine as wf_engine  # noqa: E402
from hooks.workflow import store as wf_store  # noqa: E402


def _write_story(root: Path, name: str = "S-001.md", *,
                 status: str = "in-progress", tier: int = 2) -> Path:
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    path = stories / name
    path.write_text(
        f"# Story: {name[:-3]} — demo\n\n"
        f"- **Status:** {status}\n"
        f"- **Rigor Tier:** {tier}\n",
        encoding="utf-8",
    )
    return path


def _artifact_spec() -> dict:
    return {
        "id": "artifact-demo",
        "title": "Artifact demo",
        "start": "draft",
        "stages": [
            {
                "id": "draft",
                "title": "Draft",
                "evidence": {
                    "kind": "artifact",
                    "path": "docs/development/SP-001.md",
                    "contains": ["READY"],
                },
                "next": [{"to": "verify"}],
            },
            {
                "id": "verify",
                "title": "Verify",
                "evidence": {
                    "kind": "command",
                    "argv": [sys.executable, "-c", "raise SystemExit(1)"],
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _set_workflow_cfg(tmp_path: Path, monkeypatch, body: str) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text(body, encoding="utf-8")
    monkeypatch.setattr(config_mod, "_HOOKS_CFG", cfg)


# --- is_record_target ---------------------------------------------------------

def test_is_record_target_classification():
    for path in (
        "docs/development/stories/S-001.md",
        "docs/development/native/1-2-login.md",
        "docs/experiments/E-001-logger.md",
        "docs/development/IR-001.md",
        "docs/development/SP-001.md",
        "docs/quality/QR-001.md",
        "docs/development/PR-001.md",
        r"C:\proj\docs\quality\QR-007.md",
    ):
        assert reconciler.is_record_target(path) is True, path

    for path in (
        "",
        "src/main.py",
        "README.md",
        "docs/development/stories/_template_S.md",
        "docs/notes.md",
    ):
        assert reconciler.is_record_target(path) is False, path


def test_is_reconcile_target_matches_active_artifacts_and_records(tmp_path):
    glob_spec = {
        "id": "glob-demo",
        "title": "Glob demo",
        "start": "draft",
        "stages": [
            {
                "id": "draft",
                "title": "Draft",
                "evidence": {
                    "kind": "artifact",
                    "path": "docs/**/*.md",
                    "contains": ["ISSUE-"],
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), glob_spec, slug="glob")["ok"]
    exe_spec = _artifact_spec()
    exe_spec["stages"][0]["evidence"]["contains"] = ["RAW"]
    exe_spec["stages"][0]["evidence"]["path"] = "raw/out.txt"
    exe_spec["id"] = "raw-demo"
    assert wf_engine.create(str(tmp_path), exe_spec, slug="raw")["ok"]

    assert reconciler.is_reconcile_target(
        str(tmp_path), ["src/app.py", "docs/out/fix.md"]) is True
    assert reconciler.is_reconcile_target(
        str(tmp_path), ["out/fix.md"], cwd=str(tmp_path / "docs")) is True
    assert reconciler.is_reconcile_target(
        str(tmp_path), ["/outside/raw/out.txt"]) is False
    assert reconciler.is_reconcile_target(
        str(tmp_path), ["src/app.py"]) is False
    assert reconciler.is_reconcile_target(
        str(tmp_path), ["docs/development/stories/S-001.md"]) is True

    # Blocked runs no longer contribute artifact targets.
    assert wf_engine.block(str(tmp_path), "glob", "hold")["ok"]
    assert reconciler.is_reconcile_target(
        str(tmp_path), ["docs/out/fix.md"]) is False
    assert reconciler.is_reconcile_target(str(tmp_path), None) is False


def test_audit_patch_payloads_and_adopt_are_mutations():
    assert audit_mod.is_readonly_call(
        "file_editor", {"patchText": "*** Begin Patch\n*** End Patch\n"}) is False
    assert audit_mod.is_readonly_call(
        "file_editor", {"replacement": "- ISSUE-001"}) is False
    assert audit_mod._AUDIT_WORKFLOW_RE.search(
        "python3 workflow.py adopt --story S-1") is not None
    assert audit_mod._WORKFLOW_MUTATION_RE.search(
        "python3 workflow.py adopt --story S-1") is not None
    assert audit_mod._WORKFLOW_MUTATION_RE.search(
        "python3 workflow.py status --slug S-1") is None


# --- config modes -------------------------------------------------------------

def test_workflow_gate_modes_default_and_parse(tmp_path, monkeypatch):
    _set_workflow_cfg(tmp_path, monkeypatch, "[hooks]\n")
    assert config_mod.hook_gate_mode("workflow.auto_adopt") == "soft"
    assert config_mod.hook_gate_mode("workflow.auto_advance") == "soft"
    assert config_mod.workflow_gate_mode("auto_adopt") == "soft"

    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "hard"\nauto_advance = "off"\n',
    )
    assert config_mod.hook_gate_mode("workflow.auto_adopt") == "hard"
    assert config_mod.hook_gate_mode("workflow.auto_advance") == "off"
    ok, err = config_mod._validate_workflow_config()
    assert ok and err == ""


def test_workflow_gate_mode_rejects_invalid_value(tmp_path, monkeypatch):
    _set_workflow_cfg(tmp_path, monkeypatch, '[workflow]\nauto_adopt = "strict"\n')
    assert config_mod.hook_gate_mode("workflow.auto_adopt") == "soft"
    ok, err = config_mod._validate_workflow_config()
    assert not ok and "[workflow]" in err and "auto_adopt" in err


# --- auto-adopt ---------------------------------------------------------------

def test_reconcile_auto_adopt_is_idempotent(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "soft"\n',
    )
    _write_story(tmp_path, "S-001.md", status="in-progress", tier=2)

    first = reconciler.reconcile(str(tmp_path))
    assert first["changed"] is True
    assert len(first["adopted"]) == 1
    assert first["adopted"][0]["slug"] == "S-1"
    assert first["adopted"][0]["tier"] == 2
    assert "auto-adopted" in first["additionalContext"]
    assert wf_store.read_state(str(tmp_path), "S-1")["flags"]["tier"] == "2"

    # Running reconcile again must not duplicate or refuse.
    second = reconciler.reconcile(str(tmp_path))
    assert second == {}
    assert wf_store.list_slugs(str(tmp_path)) == ["S-1"]


def test_reconcile_auto_adopt_ignores_done_story_and_off_mode(tmp_path, monkeypatch):
    _write_story(tmp_path, "S-001.md", status="done")
    _write_story(tmp_path, "S-002.md", status="in-progress")

    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "off"\n',
    )
    assert reconciler.reconcile(str(tmp_path)) == {}
    assert wf_store.list_slugs(str(tmp_path)) == []

    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "off"\n',
    )
    res = reconciler.reconcile(str(tmp_path))
    assert [a["slug"] for a in res["adopted"]] == ["S-2"]


def test_reconcile_auto_adopt_resolves_mirror_as_one_unit(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "off"\n',
    )
    _write_story(tmp_path, "S-013.md", status="in-progress", tier=3)
    (tmp_path / "docs/development/stories/S-019.md").write_text(
        "# Methodology Record: S-019\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | review |\n"
        "| Native Story | docs/development/stories/S-013.md |\n",
        encoding="utf-8",
    )
    res = reconciler.reconcile(str(tmp_path))
    assert [a["slug"] for a in res["adopted"]] == ["S-13"]
    assert wf_store.list_slugs(str(tmp_path)) == ["S-13"]


# --- auto-advance + command exclusion + refusals ------------------------------

def test_reconcile_auto_advances_artifact_stage_and_skips_command_stage(
    tmp_path, monkeypatch,
):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    assert wf_engine.create(str(tmp_path), _artifact_spec(), slug="art")["ok"]

    # Unsatisfied artifact predicate stays quiet.
    assert reconciler.reconcile(str(tmp_path)) == {}
    assert wf_store.read_state(str(tmp_path), "art")["current"] == "draft"

    # Satisfy artifact predicate → auto-advances to `verify`.
    sp = tmp_path / "docs" / "development" / "SP-001.md"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text("# SP-001\nStatus: READY\n", encoding="utf-8")

    res = reconciler.reconcile(str(tmp_path))
    assert res["changed"] is True
    assert res["advanced"] == [
        {"slug": "art", "stage": "draft", "next": "verify", "status": "active"}
    ]
    assert "draft -> verify" in res["additionalContext"]

    # Now at `verify` (`evidence.kind == "command"`): must be skipped.
    after = reconciler.reconcile(str(tmp_path))
    assert after == {}
    assert wf_store.read_state(str(tmp_path), "art")["current"] == "verify"


def test_reconcile_surfaces_auto_advance_refusal(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    assert wf_engine.create(str(tmp_path), _artifact_spec(), slug="art")["ok"]
    sp = tmp_path / "docs" / "development" / "SP-001.md"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text("READY\n", encoding="utf-8")

    monkeypatch.setattr(
        wf_engine, "complete",
        lambda _root, _slug, _stage: {"ok": False, "error": "stale foundation"},
    )
    res = reconciler.reconcile(str(tmp_path))
    assert res["changed"] is False
    assert res["refusals"] == [
        {"slug": "art", "stage": "draft", "error": "stale foundation"}
    ]
    assert "Workflow refusal (art @ draft): stale foundation" in res["additionalContext"]


def test_reconcile_cascades_consecutive_satisfied_artifact_stages(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    spec = {
        "id": "cascade-demo",
        "title": "Cascade demo",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "two"}]},
            {"id": "two", "title": "Two",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["MAP:"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="cas")["ok"]
    (tmp_path / "issues.md").write_text(
        "- ISSUE-001\nMAP: src/app.py\n", encoding="utf-8")
    res = reconciler.reconcile(str(tmp_path))
    assert [r["stage"] for r in res["advanced"]] == ["one", "two"]
    assert [r["next"] for r in res["advanced"]] == ["two", None]
    assert "cas: one -> two, cas: two -> completed" in res["additionalContext"]
    state = wf_store.read_state(str(tmp_path), "cas")
    assert state["status"] == "completed" and state["current"] is None


def test_reconcile_cascade_stops_at_unsatisfied_and_surfaces_refusal(
    tmp_path, monkeypatch,
):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    spec = {
        "id": "refusal-cascade",
        "title": "Refusal cascade",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "gate"},
                      {"to": "side", "when": {"key": "waived", "equals": "true"}}]},
            {"id": "side", "title": "Side",
             "evidence": {"kind": "artifact", "path": "side.txt",
                          "contains": ["OK"], "min": 1},
             "next": [{"to": "gate"}]},
            {"id": "gate", "title": "Gate", "requires": ["side"],
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["MAP:"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="ref")["ok"]
    (tmp_path / "issues.md").write_text(
        "- ISSUE-001\nMAP: src/app.py\n", encoding="utf-8")
    res = reconciler.reconcile(str(tmp_path))
    assert [r["stage"] for r in res["advanced"]] == ["one"]
    assert len(res["refusals"]) == 1
    assert res["refusals"][0]["stage"] == "gate"
    assert "requires" in res["refusals"][0]["error"]
    assert "Workflow refusal (ref @ gate)" in res["additionalContext"]
    status = wf_store.read_state(str(tmp_path), "ref")
    assert status["current"] == "gate" and status["status"] == "active"


def test_reconcile_cascade_cycle_visits_each_stage_once(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    spec = {
        "id": "cycle-demo",
        "title": "Cycle demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["ISSUE-"], "min": 1},
             "next": [{"to": "a"}]},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="cyc")["ok"]
    (tmp_path / "issues.md").write_text("- ISSUE-001\n", encoding="utf-8")
    res = reconciler.reconcile(str(tmp_path))
    assert [r["stage"] for r in res["advanced"]] == ["a", "b"]
    assert wf_store.read_state(str(tmp_path), "cyc")["current"] == "a"


# --- fail-open ----------------------------------------------------------------

def test_reconcile_fail_open_on_kernel_and_config_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(reconciler, "_load_workflow_kernel", lambda: None)
    assert reconciler.reconcile(str(tmp_path)) == {}
    assert reconciler.format_context({}) == ""
    assert reconciler.format_context(None) == ""

    def _boom(_key):
        raise RuntimeError("config exploded")

    monkeypatch.setattr(config_mod, "hook_gate_mode", _boom)
    assert reconciler.reconcile(str(tmp_path)) == {}


def test_reconcile_captures_adopt_exception(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "off"\n',
    )
    _write_story(tmp_path, "S-001.md", status="in-progress")

    class _BrokenCli:
        @staticmethod
        def _adopt(_root, _story):
            raise RuntimeError("disk locked")

    monkeypatch.setattr(reconciler, "_load_workflow_cli", lambda: _BrokenCli())
    res = reconciler.reconcile(str(tmp_path))
    assert res["changed"] is False
    assert len(res["refusals"]) == 1
    assert "disk locked" in res["additionalContext"]


# --- audit.py PostToolUse integration -----------------------------------------

def test_audit_triggers_reconciler_on_story_record_and_emits_user_message(
    tmp_path, monkeypatch,
):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "soft"\n',
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    story = _write_story(tmp_path, "S-005.md", status="in-progress", tier=1)

    res = audit_mod.audit({
        "tool_name": "file_editor",
        "tool_input": {
            "path": str(story),
            "content": story.read_text(encoding="utf-8"),
        },
        "tool_output": None,
    })
    assert res["decision"] == "allow"
    warnings = res.get("methodology_warnings") or []
    assert any("Workflow auto-adopted: S-5" in w for w in warnings), res
    assert "S-5" in res.get("user_message", ""), res
    assert wf_store.list_slugs(str(tmp_path)) == ["S-5"]


def test_audit_emits_envelope_with_additional_context_and_system_message(tmp_path):
    story = _write_story(tmp_path, "S-009.md", status="in-progress", tier=1)
    payload = {
        "cwd": str(tmp_path),
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(story),
            "content": story.read_text(encoding="utf-8"),
        },
        "tool_response": {},
    }
    proc = subprocess.run(
        [sys.executable, str(_ROOT / "hooks" / "engine" / "main.py"), "audit"],
        input=json.dumps(payload), capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert "auto-adopted" in out["hookSpecificOutput"].get("additionalContext", ""), out
    assert "S-9" in out.get("systemMessage", ""), out


def test_audit_does_not_reconcile_on_non_record_write(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "soft"\nauto_advance = "soft"\n',
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    called = []
    monkeypatch.setattr(reconciler, "reconcile", lambda r: called.append(r) or {})

    audit_mod.audit({
        "tool_name": "file_editor",
        "tool_input": {"path": "src/app.py", "content": "x = 1"},
        "tool_output": None,
    })
    assert called == []


# --- guard.py PreToolUse hard-mode check --------------------------------------

def test_guard_hard_auto_adopt_denies_code_write_without_run(tmp_path, monkeypatch):
    _write_story(tmp_path, "S-007.md", status="in-progress", tier=2)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)

    # Default soft mode: workflow check does not fire.
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[hooks]\ncode_guard = "soft"\n[workflow]\nauto_adopt = "soft"\n',
    )
    soft_res = guard_mod.guard({
        "tool_name": "file_editor",
        "tool_input": {"path": str(tmp_path / "src/app.py"), "content": "x = 1"},
    })
    assert soft_res["decision"] == "allow"

    # Hard mode: code write denied while S-7 is in-progress with no run.
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[hooks]\ncode_guard = "soft"\n[workflow]\nauto_adopt = "hard"\n',
    )
    hard_res = guard_mod.guard({
        "tool_name": "file_editor",
        "tool_input": {"path": str(tmp_path / "src/app.py"), "content": "x = 1"},
    })
    assert hard_res["decision"] == "deny"
    assert "S-7" in hard_res["reason"]
    assert "adopt --story S-7" in hard_res["reason"]

    # Once adopted, the workflow check passes.
    reconciler.reconcile(str(tmp_path))
    after_res = guard_mod.guard({
        "tool_name": "file_editor",
        "tool_input": {"path": str(tmp_path / "src/app.py"), "content": "x = 1"},
    })
    assert after_res["decision"] == "allow"


def test_guard_hard_auto_adopt_allows_when_only_review_story_unadopted(
    tmp_path, monkeypatch,
):
    _write_story(tmp_path, "S-008.md", status="review", tier=2)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[hooks]\ncode_guard = "soft"\n[workflow]\nauto_adopt = "hard"\n',
    )
    res = guard_mod.guard({
        "tool_name": "file_editor",
        "tool_input": {"path": str(tmp_path / "src/app.py"), "content": "x = 1"},
    })
    assert res["decision"] == "allow"


# --- orient.py NEXT calculation -----------------------------------------------

def _load_orient():
    path = _ROOT / "hooks" / "scripts" / "orient.py"
    spec = importlib.util.spec_from_file_location("test_reconciler_orient", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_reconciler_orient"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_orient_next_reads_engine_next_stage_when_run_is_open(tmp_path):
    orient = _load_orient()
    native = tmp_path / "docs" / "development" / "native"
    native.mkdir(parents=True)
    (native / "sprint-status.yaml").write_text(
        "development_status:\n  1-1-demo: in-progress\n",
        encoding="utf-8",
    )

    # Without an open kernel run, sprint-derived NEXT is preserved.
    before = orient.build(tmp_path)
    assert before["workflow_runs"] == []
    assert any("story 1-1-demo is in-progress" in s for s in before["next_steps"])

    # With an open kernel run, NEXT comes from engine.next_stage.
    assert wf_engine.create(str(tmp_path), _artifact_spec(), slug="art")["ok"]
    after = orient.build(tmp_path)
    assert len(after["workflow_runs"]) == 1
    assert after["workflow_runs"][0]["current"] == "draft"
    assert any(
        "workflow 'art' current stage 'draft'" in s and "'verify'" in s
        for s in after["next_steps"]
    ), after["next_steps"]
    assert not any("story 1-1-demo is in-progress" in s for s in after["next_steps"])


# --- manual CLI completion notice ---------------------------------------------

def test_audit_announces_manual_cli_completion_from_tool_response(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "off"\n',
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    spec = {
        "id": "cli-done",
        "title": "CLI done",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["OK"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="cli")["ok"]
    (tmp_path / "issues.md").write_text("OK\n", encoding="utf-8")
    out = wf_engine.complete(str(tmp_path), "cli", "one")
    assert out["ok"] and out["status"] == "completed"
    import json as _json
    payload = {
        "cwd": str(tmp_path), "tool_name": "Bash",
        "tool_input": {"command":
                       "python3 workflow.py complete --slug cli --stage one"},
        "tool_response": {"stdout": _json.dumps(out), "stderr": "",
                          "interrupted": False},
    }
    res = audit_mod.audit(payload)
    msg = res.get("user_message", "")
    assert "workflow 'cli' completed (one -> completed)" in msg, res


def test_audit_cli_refusal_and_malformed_output_fail_open(tmp_path, monkeypatch):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "off"\n',
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    spec = {
        "id": "cli-open",
        "title": "CLI open",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "issues.md",
                          "contains": ["OK"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="cli")["ok"]
    payload = {
        "cwd": str(tmp_path), "tool_name": "Bash",
        "tool_input": {"command":
                       "python3 workflow.py complete --slug cli --stage one"},
        "tool_response": {"stdout": '{"ok": false, "error": "refused"}'},
    }
    res = audit_mod.audit(payload)
    assert "user_message" not in res, res
    payload["tool_response"] = "not json at all"
    res = audit_mod.audit(payload)
    assert res["decision"] == "allow"
    assert "workflow 'cli' completed" not in res.get("user_message", "")
    assert audit_mod._workflow_cli_completed_result(None) == {}
    assert audit_mod._workflow_cli_completed_result(
        '{"ok": true, "status": "completed", "slug": "x", "completed": []}') == {}


# --- workflow CLI mutation detection (E-536) ---------------------------------

def test_audit_mutation_detection_handles_global_options_and_prose():
    detect = audit_mod._workflow_mutation_verb
    assert detect("python3 workflow.py complete --slug s --stage one") == "complete"
    assert detect(
        "python3 /x/workflow.py --project-root /p complete --slug s --stage one"
    ) == "complete"
    assert detect(
        "python3 /x/workflow.py --project-root=/p adopt --story S-1"
    ) == "adopt"
    assert detect(
        "cd /p && python3 /x/workflow.py --project-root /p block "
        "--slug s --reason r"
    ) == "block"
    assert detect(
        "python3 '/x/workflow.py' --project-root '/p q' flag "
        "--slug s --key k --value v"
    ) == "flag"
    assert detect('echo "workflow.py complete --slug s"') == ""
    assert detect("echo workflow.py complete --slug s") == ""
    assert detect("python3 /x/workflow.py status --slug s") == ""
    assert detect("") == ""
    assert audit_mod.is_readonly_call(
        "terminal",
        {"command": "python3 /x/workflow.py --project-root /p complete "
                    "--slug s --stage one"},
    ) is False


# --- CLI mutation cascade (E-538) --------------------------------------------

def test_audit_successful_cli_complete_cascades_remaining_artifact_stages(
    tmp_path, monkeypatch
):
    _set_workflow_cfg(
        tmp_path, monkeypatch,
        '[workflow]\nauto_adopt = "off"\nauto_advance = "soft"\n',
    )
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("OPENHANDS_PROJECT_DIR", raising=False)
    spec = {
        "id": "cli-cascade",
        "title": "CLI cascade",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "two"}]},
            {"id": "two", "title": "Two",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="cli")["ok"]
    (tmp_path / "go.md").write_text("GO\n", encoding="utf-8")
    out = wf_engine.complete(str(tmp_path), "cli", "one")
    assert out["ok"] and out["status"] == "active"
    import json as _json
    payload = {
        "cwd": str(tmp_path), "tool_name": "Bash",
        "tool_input": {"command":
                       "python3 workflow.py complete --slug cli --stage one"},
        "tool_response": _json.dumps(out),
    }
    res = audit_mod.audit(payload)
    state = wf_engine.status(str(tmp_path), "cli")
    assert state.get("status") == "completed", state
    ctx = "\n".join(res.get("methodology_warnings") or [])
    assert "cli: two -> completed" in ctx, res
    assert "workflow 'cli' completed (one -> two -> completed)" in res.get(
        "user_message", ""), res


# --- compound CLI invocations (E-539) ----------------------------------------

def test_audit_detects_mutation_after_read_verb_in_compound_command():
    detect = audit_mod._workflow_mutation_verb
    assert detect("python3 workflow.py status --slug s && "
                  "python3 workflow.py complete --slug s --stage one") == "complete"
    assert detect("python3 workflow.py status --slug s && "
                  "python3 workflow.py block --slug s --reason hold") == "block"
    assert detect('echo "workflow.py complete" && python3 workflow.py status') == ""
    assert detect("python3 workflow.py status --slug s && "
                  "python3 workflow.py next --slug s") == ""
    assert detect("python3 -u /x/workflow.py complete --slug s --stage one") == "complete"


# --- parser hardening (E-540) ------------------------------------------------

def test_audit_detects_compact_wrapped_and_interpreter_mutations():
    detect = audit_mod._workflow_mutation_verb
    assert detect("python3 workflow.py status --slug s;"
                  "python3 workflow.py block --slug s --reason hold") == "block"
    assert detect('bash -c "python3 workflow.py complete --slug s '
                  '--stage one"') == "complete"
    assert detect("sh -lc 'python3 workflow.py --project-root /p create "
                  "--builtin seo-visibility'") == "create"
    assert detect("python.exe workflow.py adopt --story S-1") == "adopt"
    assert detect("py -3 workflow.py complete --slug s --stage one") == "complete"
    assert detect("FOO=1 workflow.py resume --slug s") == "resume"
    assert detect("bash -c 'echo workflow.py complete'") == ""
    assert detect("python3 /x/myworkflow.py complete --slug s") == ""


# --- compound CLI output (E-541) ---------------------------------------------

def test_workflow_cli_payload_selects_mutation_result_from_compound_output():
    status = json.dumps({
        "ok": True, "slug": "s", "status": "active", "current": "one",
        "completed": [], "total_stages": 2, "stage": {"id": "one"},
        "evidence": {}, "evidence_health": {},
    })
    complete = json.dumps({
        "ok": True, "slug": "s", "completed": ["one"], "next": {},
        "status": "completed", "current": None, "evidence_health": {},
    })
    output = status + "\n" + complete
    assert audit_mod._workflow_cli_payload(output)["completed"] == ["one"]
    assert audit_mod._workflow_cli_payload(
        status + "\n" + complete,
        "python3 workflow.py status --slug s && python3 workflow.py complete "
        "--slug s --stage one")["status"] == "completed"
    refusal = json.dumps({"ok": False, "error": "refused"})
    assert audit_mod._workflow_cli_payload(
        refusal + "\n" + status,
        "python3 workflow.py complete --slug s --stage one ; "
        "python3 workflow.py status --slug s")["ok"] is False
    assert audit_mod._workflow_cli_payload("not json at all\n") == {}
    assert audit_mod._workflow_cli_payload(
        "warning\n" + complete + "\ntrailing\n")["status"] == "completed"
    row = audit_mod._workflow_cli_transition(
        status + "\n" + complete,
        "python3 workflow.py status --slug s && "
        "python3 workflow.py complete --slug s --stage one")
    assert row == {"slug": "s", "stage": "one", "next": None,
                   "status": "completed"}


# --- launch-head command position (E-542) ------------------------------------

def test_cli_parser_resolves_launch_head_not_arguments():
    detect = audit_mod._workflow_mutation_verb
    assert detect(
        "echo python3 workflow.py complete --slug s --stage one") == ""
    assert detect(
        "printf '%s' python3 -u workflow.py block --slug s") == ""
    assert detect(
        "echo FOO=1 python3 workflow.py create --builtin x") == ""
    assert detect(
        "echo sudo python3 workflow.py create --builtin x") == ""
    assert detect(
        "bash -c 'echo python3 workflow.py complete --slug s'") == ""
    assert detect("command -v python3 workflow.py complete --force") == ""
    assert detect("python3 --version workflow.py complete --force") == ""
    assert detect("python3 -c 'print(1)' workflow.py complete") == ""
    assert detect(
        "sudo python3 workflow.py complete --slug s --stage one"
    ) == "complete"
    assert detect(
        "sudo -u root python3 workflow.py complete --slug s --stage one"
    ) == "complete"
    assert detect(
        "env FOO=1 python3 workflow.py create --builtin x") == "create"
    assert detect(
        "uv run python workflow.py complete --slug s --stage one"
    ) == "complete"
    assert detect(
        "sudo bash -c 'python3 workflow.py block --slug s --reason r'"
    ) == "block"
    assert detect(
        "env FOO=1 sh -lc 'python3 workflow.py complete --slug s --force'"
    ) == "complete"


# --- hidden CLI output (E-543) ------------------------------------------------

def test_command_exit_code_reads_numeric_status_shapes():
    read = audit_mod.command_exit_code
    assert read({"output": {"exit": 0, "output": ""}}) == 0
    assert read({"exit_code": "1", "stdout": ""}) == 1
    assert read({"result": {"returncode": 2}}) == 2
    assert read({"returnCodeInterpretation": "No matches found"}) is None
    assert read({"exit_code": 0, "output": {"exit": 1}}) is None
    assert read({"exit_code": True}) is None
    assert read("plain text") is None
    assert read({}) is None


def test_workflow_cli_state_row_requires_the_stage_to_be_completed(tmp_path):
    spec = {
        "id": "hidden-row",
        "title": "Hidden row",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="hidden")["ok"]
    cmd = "python3 workflow.py complete --slug hidden --stage one"
    assert audit_mod._workflow_cli_state_row(str(tmp_path), cmd) == {}
    (tmp_path / "go.md").write_text("GO\n", encoding="utf-8")
    assert wf_engine.complete(str(tmp_path), "hidden", "one")["ok"]
    row = audit_mod._workflow_cli_state_row(str(tmp_path), cmd)
    assert row == {"slug": "hidden", "stage": "one", "next": None,
                   "status": "completed"}, row


# --- compound CLI completions (E-544) ----------------------------------------

def test_workflow_cli_records_pair_each_mutation_with_its_own_stage():
    first = json.dumps({"ok": True, "slug": "s", "completed": ["analyze"],
                        "current": "map", "status": "active"}, indent=1)
    second = json.dumps({"ok": True, "slug": "s", "completed": ["analyze", "map"],
                         "current": "plan", "status": "active"}, indent=1)
    cmd = ("python3 workflow.py complete --slug s --stage analyze && "
           "python3 workflow.py complete --slug s --stage map")
    output = '{"runs": []}\n' + first + "\n" + second
    records = audit_mod._workflow_cli_records(output, cmd)
    rows = audit_mod._workflow_cli_rows(records, cmd)
    assert [(r["slug"], r["stage"], r["next"], r["status"])
            for r in rows] == [
        ("s", "analyze", "map", "active"),
        ("s", "map", "plan", "active"),
    ], rows


def test_workflow_cli_rows_ignore_refused_and_non_complete_records():
    cmd = ("python3 workflow.py complete --slug a --stage one ; "
           "python3 workflow.py complete --slug b --stage one && "
           "python3 workflow.py create --slug c")
    out = (json.dumps({"ok": True, "slug": "a", "completed": ["one"],
                       "current": "two", "status": "active"}, indent=1) + "\n"
           + json.dumps({"ok": False, "slug": "b", "error": "missing"},
                        indent=1) + "\n"
           + json.dumps({"ok": True, "slug": "c", "state": {}}, indent=1))
    records = audit_mod._workflow_cli_records(out, cmd)
    rows = audit_mod._workflow_cli_rows(records, cmd)
    assert [(r["slug"], r["stage"]) for r in rows] == [("a", "one")], rows


def test_workflow_cli_state_rows_report_every_completed_invocation(tmp_path):
    spec = {
        "id": "compound-state",
        "title": "Compound state",
        "start": "one",
        "stages": [
            {"id": "one", "title": "One",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO"], "min": 1},
             "next": [{"to": "two"}]},
            {"id": "two", "title": "Two",
             "evidence": {"kind": "artifact", "path": "go.md",
                          "contains": ["GO2"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert wf_engine.create(str(tmp_path), spec, slug="h")["ok"]
    (tmp_path / "go.md").write_text("GO\nGO2\n", encoding="utf-8")
    assert wf_engine.complete(str(tmp_path), "h", "one")["ok"]
    assert wf_engine.complete(str(tmp_path), "h", "two")["ok"]
    cmd = ("python3 workflow.py complete --slug h --stage one && "
           "python3 workflow.py complete --slug h --stage two")
    rows = audit_mod._workflow_cli_state_rows(str(tmp_path), cmd)
    assert rows == [
        {"slug": "h", "stage": "one", "next": "two", "status": "active"},
        {"slug": "h", "stage": "two", "next": None, "status": "completed"},
    ], rows


def test_merge_cli_notice_result_keeps_rows_for_every_run_and_chain():
    rows = [
        {"slug": "alpha", "stage": "one", "next": "middle",
         "status": "active"},
        {"slug": "beta", "stage": "one", "next": None, "status": "completed"},
    ]
    reconcile = {"advanced": [
        {"slug": "alpha", "stage": "middle", "next": None,
         "status": "completed"},
    ]}
    merged = audit_mod._merge_cli_notice_result(reconcile, rows)
    slugs = [(r["slug"], r["stage"]) for r in merged["advanced"]]
    assert slugs == [("alpha", "one"), ("alpha", "middle"),
                     ("beta", "one")], slugs


# --- shell context and resource launchers (E-545) ----------------------------

def test_workflow_invocations_resolve_resource_launchers():
    detect = audit_mod._workflow_mutation_verb
    assert detect(
        "timeout 30 python3 workflow.py complete --slug s --stage one --force"
    ) == "complete"
    assert detect(
        "timeout -s KILL -k 5s 30s nice -n 10 python3 workflow.py block "
        "--slug s --reason r"
    ) == "block"
    assert detect(
        "stdbuf -o0 python3 workflow.py create --builtin x"
    ) == "create"
    assert detect(
        "nice -10 env FOO=1 bash -c 'python3 workflow.py complete --slug s "
        "--stage one'"
    ) == "complete"
    assert detect(
        "timeout python3 workflow.py complete --slug s --stage one"
    ) == ""
    assert detect(
        "timeout 30 echo python3 workflow.py complete --slug s --force"
    ) == ""


def test_workflow_invocations_resolve_shell_reserved_words_and_backticks():
    detect = audit_mod._workflow_mutation_verb
    assert detect(
        "if true; then python3 workflow.py complete --slug s --stage one; fi"
    ) == "complete"
    assert detect(
        "for s in demo; do python3 workflow.py block --slug s --reason r; done"
    ) == "block"
    assert detect(
        "! python3 workflow.py create --builtin x"
    ) == "create"
    assert detect(
        "{ python3 workflow.py complete --slug s --stage one --force; }"
    ) == "complete"
    assert detect(
        "echo `python3 workflow.py complete --slug s --stage one`"
    ) == "complete"
    assert detect(
        "out=`python3 workflow.py create --builtin x`"
    ) == "create"
    assert detect(
        "echo '`python3 workflow.py complete --slug s --force`'"
    ) == ""
    assert detect(
        "echo 'timeout 30 python3 workflow.py complete --slug s --force'"
    ) == ""


# --- quoted command substitutions (E-546) -----------------------------------

def test_workflow_invocations_resolve_quoted_substitutions():
    detect = audit_mod._workflow_mutation_verb
    assert detect(
        'echo "$(python3 workflow.py complete --slug s --stage one)"'
    ) == "complete"
    assert detect(
        'out="`python3 workflow.py block --slug s --reason r`"'
    ) == "block"
    assert detect(
        'bash -c "echo \"$(python3 workflow.py create --builtin x)\""'
    ) == "create"
    assert detect(
        'echo "prefix $(timeout 30 nice -n 10 python3 workflow.py complete '
        '--slug s --stage one --force) suffix"'
    ) == "complete"
    assert detect(
        'echo "$(python3 workflow.py status --slug s)"'
    ) == ""
    assert detect(
        "echo '$(python3 workflow.py complete --slug s --force)'"
    ) == ""
    assert detect(
        'echo "\\$(python3 workflow.py complete --slug s --force)"'
    ) == ""
    assert detect(
        'echo "$(echo python3 workflow.py complete --slug s --force)"'
    ) == ""


def test_workflow_cli_records_pair_quoted_substitution_invocations():
    first = {"ok": True, "slug": "s", "completed": ["one"],
             "current": "two", "status": "active"}
    second = {"ok": True, "slug": "s", "completed": ["one", "two"],
              "current": None, "status": "completed"}
    command = ('a="$(python3 workflow.py complete --slug s --stage one)"; '
               'b="$(python3 workflow.py complete --slug s --stage two)"; '
               'printf \'%s\\n%s\\n\' "$a" "$b"')
    records = audit_mod._workflow_cli_records(
        json.dumps(first) + "\n" + json.dumps(second), command)
    assert [(r["verb"],
             audit_mod._workflow_option_value(r["args"], "--stage"),
             r["data"]["completed"]) for r in records] == [
        ("complete", "one", ["one"]),
        ("complete", "two", ["one", "two"]),
    ]
