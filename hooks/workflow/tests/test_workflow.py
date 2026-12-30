"""Tests for the workflow kernel: spec validation, deterministic transitions,
evidence-gated completion, and the CLI — the contract the SEO scenario rides."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from hooks.workflow import (advisory, engine, evidence as evidence_mod,  # noqa: E402
                           spec as spec_mod, store as store_mod)
from hooks.scripts import workflow as wf_cli  # noqa: E402

BUILTIN = _ROOT / "hooks" / "workflow" / "builtin" / "seo-visibility.json"


def _spec() -> dict:
    return {
        "id": "demo",
        "title": "demo flow",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md", "contains": ["A1"]},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B",
             "requires": ["a"],
             "evidence": {"kind": "note"},
             "next": [{"to": "c", "when": {"key": "redo", "equals": "true"}},
                      {"to": "done"}]},
            {"id": "c", "title": "C",
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


# --- spec ---------------------------------------------------------------------

def test_validate_accepts_a_well_formed_spec():
    assert spec_mod.validate(_spec()) == []


def test_builtin_seo_spec_is_valid():
    data = spec_mod.load(BUILTIN)
    assert data["id"] == "seo-visibility"
    assert data["start"] == "analyze"
    assert spec_mod.validate(data) == []


@pytest.mark.parametrize("mutate, needle", [
    (lambda s: s.update(start="nope"), "start"),
    (lambda s: s["stages"].append({"id": "a", "title": "dup"}), "duplicate"),
    (lambda s: s["stages"][0]["next"].append({"to": "ghost"}), "ghost"),
    (lambda s: s["stages"][0].pop("evidence"), "no 'evidence'"),
    (lambda s: s["stages"][0].update(next=[]), "no 'next'"),
    # min validation
    (lambda s: s["stages"][0]["evidence"].update(min=-1), ">= 1"),
    (lambda s: s["stages"][0]["evidence"].update(min="not-a-number"), "must be an integer"),
])
def test_validate_rejects_broken_specs(mutate, needle):
    s = _spec()
    mutate(s)
    problems = " | ".join(spec_mod.validate(s))
    assert needle in problems


def test_validate_rejects_unreachable_stage():
    s = _spec()
    s["stages"].append({"id": "island", "title": "X",
                        "evidence": {"kind": "note"}, "next": [{"to": "done"}]})
    assert any("unreachable" in p for p in spec_mod.validate(s))


def test_validate_rejects_edge_after_an_unconditional_edge():
    """A default edge before a branch makes that branch dead weight (E-551)."""
    s = _spec()
    s["stages"][1]["next"] = [{"to": "done"},
                              {"to": "c", "when": {"key": "redo",
                                                   "equals": "true"}}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[1] is shadowed" in p
               and "next[0]" in p for p in problems), problems


@pytest.mark.parametrize("when", [{}, {"all": []},
                                  {"all": [{"all": []}]},
                                  {"any": [{"key": "x", "equals": "1"},
                                           {}]}])
def test_validate_rejects_edges_after_always_true_conditions(when):
    s = _spec()
    s["stages"][1]["next"] = [{"to": "done", "when": when},
                              {"to": "c", "when": {"key": "redo",
                                                   "equals": "true"}}]
    problems = spec_mod.validate(s)
    assert any("next[1] is shadowed" in p for p in problems), problems


@pytest.mark.parametrize("terminal", ["false", "yes", "true", 1, 0, None, []])
def test_validate_rejects_non_boolean_terminal(terminal):
    """`"terminal": "false"` was truthy and silently ended the run (E-560)."""
    s = _spec()
    s["stages"][3]["terminal"] = terminal
    problems = spec_mod.validate(s)
    assert any("stage 'done': terminal must be a boolean" in p
               for p in problems), problems


def test_validate_accepts_boolean_terminal_and_omitted_terminal():
    s = _spec()
    assert spec_mod.validate(s) == []
    s["stages"][3]["terminal"] = False
    s["stages"][3]["evidence"] = {"kind": "note"}
    s["stages"][3]["next"] = [{"to": "finish"}]
    s["stages"].append({"id": "finish", "title": "Finish", "terminal": True})
    assert spec_mod.validate(s) == []


def test_create_refuses_non_boolean_terminal_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][3]["terminal"] = "false"
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("terminal must be a boolean" in p for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_compute_next_treats_only_literal_true_as_terminal():
    s = _spec()
    s["stages"][2]["terminal"] = "yes"
    decision = spec_mod.compute_next(s, current="c", completed=set(), ctx={})
    assert decision == {"decision": "advance", "stage": "done", "cleared": []}


def test_validate_rejects_an_end_marker_as_start():
    """A terminal start with no evidence created an active, uncompletable run (E-562)."""
    s = _spec()
    s["start"] = "done"
    problems = spec_mod.validate(s)
    assert any("'start' cannot be a terminal stage with no evidence" in p
               for p in problems), problems


def test_validate_accepts_a_terminal_start_with_evidence():
    s = {
        "id": "one-shot",
        "title": "One shot",
        "start": "only",
        "stages": [
            {"id": "only", "title": "Only", "terminal": True,
             "evidence": {"kind": "note"}},
        ],
    }
    assert spec_mod.validate(s) == []


def test_create_refuses_an_end_marker_start_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["start"] = "done"
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("end marker" in p for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_a_terminal_start_with_evidence_completes(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "one-shot",
        "title": "One shot",
        "start": "only",
        "stages": [
            {"id": "only", "title": "Only", "terminal": True,
             "evidence": {"kind": "note"}},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    done = engine.complete(root, "one-shot", "only", note="did it")
    assert done["ok"] is True
    assert done["status"] == "completed"


@pytest.mark.parametrize("key", ["", "  ", " go", "go ", "\tgo"])
def test_validate_rejects_a_blank_or_padded_when_key(key):
    """A branch flag key is trimmed everywhere, so blank/padded keys never match (E-563)."""
    s = _spec()
    s["stages"][1]["next"] = [{"to": "c", "when": {"key": key,
                                                   "equals": "true"}},
                              {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0].when is malformed" in p
               for p in problems), problems


@pytest.mark.parametrize("equals", [" true", "true ", " true ",
                                       "\ttrue", "true\n"])
def test_validate_rejects_a_padded_when_equals(equals):
    """Flag values are trimmed on write, so a padded equals can never match (E-564)."""
    s = _spec()
    s["stages"][1]["next"] = [{"to": "c", "when": {"key": "redo",
                                                   "equals": equals}},
                              {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0].when is malformed" in p
               for p in problems), problems


def test_validate_accepts_an_internal_space_in_equals():
    s = _spec()
    s["stages"][1]["next"] = [{"to": "c", "when": {"key": "redo",
                                                   "equals": "in progress"}},
                              {"to": "done"}]
    assert spec_mod.validate(s) == []


def test_flag_matches_the_trimmed_internal_space_value(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "spaced-value",
        "title": "Spaced value",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done",
                       "when": {"key": "state", "equals": "in progress"}},
                      {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec)["ok"]
    assert engine.flag(root, "spaced-value", "state",
                       " in progress ")["flags"] == {"state": "in progress"}
    decision = engine.complete(root, "spaced-value", "a", note="ok")["next"]
    assert decision["stage"] == "done"
    assert decision["cleared"] == ["state"]


def test_validate_still_accepts_an_empty_equals_value():
    s = _spec()
    s["stages"][1]["next"] = [{"to": "c", "when": {"key": "redo",
                                                   "equals": ""}},
                              {"to": "done"}]
    assert spec_mod.validate(s) == []


def test_flag_trims_key_and_value_so_the_condition_matches(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    _write(tmp_path / "log.md", "A1\n")
    assert engine.complete(root, "demo", "a")["ok"] is True
    got = engine.flag(root, "demo", " redo ", " true ")
    assert got["ok"] is True
    assert got["flags"] == {"redo": "true"}
    assert engine.status(root, "demo")["flags"] == {"redo": "true"}
    decision = engine.complete(root, "demo", "b", note="ok")["next"]
    assert decision["stage"] == "c"
    assert decision["cleared"] == ["redo"]


def test_create_normalizes_flag_keys_and_values(tmp_path):
    root = str(tmp_path)
    got = engine.create(root, _spec(), flags={" redo ": " true "})
    assert got["ok"] is True
    assert got["state"]["flags"] == {"redo": "true"}


@pytest.mark.parametrize("key", ["", "   ", "\t"])
def test_flag_and_create_refuse_a_blank_flag_key(tmp_path, key):
    root = str(tmp_path)
    assert engine.create(root, _spec(), flags={key: "x"})["ok"] is False
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    engine.create(root, _spec())
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    before = state_path.read_bytes()
    got = engine.flag(root, "demo", key, "true")
    assert got["ok"] is False
    assert "branch flag key must be a non-empty name" in got["error"]
    assert state_path.read_bytes() == before


def test_flag_blank_key_precedence_for_missing_and_completed_runs(tmp_path):
    root = str(tmp_path)
    missing = engine.flag(root, "nope", "  ", "true")
    assert missing["ok"] is False and "no workflow 'nope'" in missing["error"]
    linear = {
        "id": "linear",
        "title": "Linear",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    engine.create(root, linear)
    engine.complete(root, "linear", "a", note="ok")
    late = engine.flag(root, "linear", "  ", "true")
    assert late["ok"] is False
    assert "is completed" in late["error"]
    assert "branch flag key" not in late["error"]


@pytest.mark.parametrize("to", [["done"], {"stage": "done"}, 123, "", True])
def test_validate_rejects_a_non_string_to_without_crashing(to):
    """An unhashable `to` crashed validate with TypeError (E-561)."""
    s = _spec()
    s["stages"][1]["next"] = [{"to": to}, {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0].to must be a stage id or 'end'" in p
               for p in problems), problems


@pytest.mark.parametrize("start", [["a"], {"id": "a"}, 3, None, ""])
def test_validate_rejects_a_non_string_start_without_crashing(start):
    s = _spec()
    s["start"] = start
    problems = spec_mod.validate(s)
    assert any("'start' must name a stage" in p for p in problems), problems


def test_validate_rejects_an_unhashable_stage_target_before_reachability():
    s = _spec()
    s["stages"][0]["next"] = [{"to": ["b"]}]
    problems = spec_mod.validate(s)
    assert any("stage 'a': next[0].to must be a stage id" in p
               for p in problems), problems
    assert not any("unreachable" in p and "TypeError" in p for p in problems)


def test_create_refuses_a_non_string_to_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][1]["next"] = [{"to": ["done"]}, {"to": "done"}]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("to must be a stage id or 'end'" in p for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


@pytest.mark.parametrize("contains", [[""], ["", "OK"], ["A1", ""]])
def test_validate_rejects_an_empty_contains_token(contains):
    """An empty contains token matched every existing artifact (E-565)."""
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = contains
    problems = spec_mod.validate(s)
    assert any("evidence.contains entries must be non-empty strings" in p
               for p in problems), problems


def test_validate_accepts_non_empty_and_whitespace_contains_tokens():
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = ["A1", " ", "ISSUE-"]
    assert spec_mod.validate(s) == []
    s["stages"][0]["evidence"]["contains"] = []
    assert spec_mod.validate(s) == []


def test_create_refuses_an_empty_contains_token_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = [""]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("non-empty strings" in p for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_artifact_evidence_still_requires_the_declared_token(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = ["A1"]
    engine.create(root, s)
    _write(tmp_path / "log.md", "nothing here\n")
    missing = engine.complete(root, "demo", "a")
    assert missing["ok"] is False
    assert "has no candidate matching" in missing["error"]
    _write(tmp_path / "log.md", "A1\n")
    assert engine.complete(root, "demo", "a")["ok"] is True


@pytest.mark.parametrize("title", [123, ["demo"], {"title": "demo"}, None, True])
def test_validate_rejects_non_string_spec_title(title):
    """A non-string title was silently accepted and later read as text (E-566)."""
    s = _spec()
    s["title"] = title
    problems = spec_mod.validate(s)
    assert "'title' must be a string" in problems, problems


@pytest.mark.parametrize("title", [5, ["A"], {"title": "A"}, None, False])
def test_validate_rejects_non_string_stage_title(title):
    s = _spec()
    s["stages"][0]["title"] = title
    problems = spec_mod.validate(s)
    assert "stage 'a': title must be a string" in problems, problems


def test_validate_keeps_missing_and_blank_title_messages():
    s = _spec()
    del s["title"]
    assert spec_mod.validate(s) == ["missing 'title'"]
    s["title"] = "  "
    assert spec_mod.validate(s) == ["missing 'title'"]
    s = _spec()
    del s["stages"][0]["title"]
    assert spec_mod.validate(s) == ["stage 'a' has no title"]
    s["stages"][0]["title"] = ""
    assert spec_mod.validate(s) == ["stage 'a' has no title"]


def test_create_refuses_non_string_title_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["title"] = 123
    got = engine.create(root, s)
    assert got["ok"] is False
    assert "'title' must be a string" in got["problems"]
    s = _spec()
    s["stages"][0]["title"] = ["A"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("stage 'a': title must be a string" in p
               for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


@pytest.mark.parametrize("artifact", [5, ["docs/notes.md"], {"path": "x"},
                                        False, 0, []])
def test_validate_rejects_non_string_artifact(artifact):
    """A non-string artifact was coerced by str() into a bogus tracked pointer (E-567)."""
    s = _spec()
    s["artifact"] = artifact
    problems = spec_mod.validate(s)
    assert "'artifact' must be a string" in problems, problems


@pytest.mark.parametrize("artifact", [None, "", "  ", "docs/notes.md"])
def test_validate_accepts_absent_null_blank_and_string_artifact(artifact):
    s = _spec()
    if artifact is None:
        s["artifact"] = None
    else:
        s["artifact"] = artifact
    assert spec_mod.validate(s) == []


def test_create_refuses_non_string_artifact_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["artifact"] = ["docs/notes.md"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert "'artifact' must be a string" in got["problems"]
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_string_artifact_is_delivered_and_non_string_copy_is_withheld(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["artifact"] = "docs/notes.md"
    engine.create(root, s)
    st = engine.status(root, "demo")
    assert st["artifact"] == "docs/notes.md"
    assert st["artifact_note"] == ""
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    data = json.loads(copy.read_text(encoding="utf-8"))
    data["artifact"] = 5
    copy.write_text(json.dumps(data), encoding="utf-8")
    st = engine.status(root, "demo")
    assert st["artifact"] is None
    assert "must be a string" in st["artifact_note"]
    assert "got 5" in st["artifact_note"]
    line = advisory.peek(root)
    assert "tracked in" not in line
    assert "must be a string" in line


@pytest.mark.parametrize("intent", [5, ["intent"], {"text": "x"}, False])
def test_validate_rejects_non_string_intent(intent):
    s = _spec()
    s["intent"] = intent
    assert "'intent' must be a string" in spec_mod.validate(s)


@pytest.mark.parametrize("version", ["1", 0, -1, True, 1.5, [1]])
def test_validate_rejects_non_positive_or_non_integer_version(version):
    s = _spec()
    s["version"] = version
    assert "'version' must be a positive integer" in spec_mod.validate(s)


@pytest.mark.parametrize("goal", [5, ["goal"], {"text": "g"}, False])
def test_validate_rejects_non_string_stage_goal(goal):
    s = _spec()
    s["stages"][0]["goal"] = goal
    assert "stage 'a': goal must be a string" in spec_mod.validate(s)


@pytest.mark.parametrize("actions", ["do it", {"do": "it"}, 5, True])
def test_validate_rejects_non_list_stage_actions(actions):
    s = _spec()
    s["stages"][0]["actions"] = actions
    assert "stage 'a': actions must be a list of strings" in spec_mod.validate(s)


@pytest.mark.parametrize("actions, needle", [
    ([1], "stage 'a': actions[0] must be a string"),
    (["ok", None], "stage 'a': actions[1] must be a string"),
    ([""], "stage 'a': actions[0] must be a non-empty string"),
    (["ok", "  "], "stage 'a': actions[1] must be a non-empty string"),
])
def test_validate_rejects_bad_action_entries(actions, needle):
    s = _spec()
    s["stages"][0]["actions"] = actions
    assert needle in spec_mod.validate(s)


def test_validate_accepts_guidance_fields_and_builtin_specs():
    s = _spec()
    s["version"] = 2
    s["intent"] = "say what the workflow is for"
    s["stages"][0]["goal"] = "what stage a achieves"
    s["stages"][0]["actions"] = ["do the work", "record the result"]
    assert spec_mod.validate(s) == []
    s["stages"][0]["actions"] = []
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_bad_guidance_fields_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["intent"] = 5
    s["version"] = "1"
    s["stages"][0]["goal"] = ["g"]
    s["stages"][0]["actions"] = ["ok", ""]
    got = engine.create(root, s)
    assert got["ok"] is False
    problems = got["problems"]
    assert "'intent' must be a string" in problems
    assert "'version' must be a positive integer" in problems
    assert "stage 'a': goal must be a string" in problems
    assert "stage 'a': actions[1] must be a non-empty string" in problems
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_stage_guidance_is_delivered_unchanged(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["version"] = 2
    s["intent"] = "intent text"
    s["stages"][0]["title"] = "A"
    s["stages"][0]["goal"] = "stage goal"
    s["stages"][0]["actions"] = ["step one", "step two"]
    s["stages"][0]["evidence"] = {"kind": "note"}
    engine.create(root, s)
    st = engine.status(root, "demo")
    assert st["stage"]["goal"] == "stage goal"
    assert st["stage"]["actions"] == ["step one", "step two"]
    nxt = engine.next_stage(root, "demo")
    assert nxt["stage"]["goal"] == "stage goal"
    assert nxt["stage"]["actions"] == ["step one", "step two"]


@pytest.mark.parametrize("contains, repeats", [
    (["DONE", "DONE"], ["DONE"]),
    (["A", "B", "A", "B", "A"], ["A", "B"]),
    (["OK", " ", "OK"], ["OK"]),
])
def test_validate_rejects_duplicate_contains_tokens(contains, repeats):
    """A repeated token counted once per occurrence inflated min (E-583)."""
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = contains
    problems = spec_mod.validate(s)
    for token in repeats:
        assert any(
            f"stage 'a': evidence.contains repeats token {token!r}" in p
            and "each token counts once" in p
            for p in problems), problems
    assert sum("repeats token" in p for p in problems) == len(repeats)


def test_duplicate_contains_token_refused_before_writing_and_distinct_counts(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "dup-token",
        "title": "dup token",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["DONE", "DONE"], "min": 2},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    got = engine.create(root, spec)
    assert got["ok"] is False
    assert "repeats token 'DONE'" in str(got.get("problems"))
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    distinct = dict(spec, id="distinct-token")
    distinct["stages"] = [dict(spec["stages"][0])]
    distinct["stages"][0]["evidence"] = {"kind": "artifact", "path": "log.md",
                                         "contains": ["ALPHA", "BETA"],
                                         "min": 2}
    distinct["stages"].append({"id": "done", "title": "Done",
                               "terminal": True})
    assert engine.create(root, distinct)["ok"] is True
    (tmp_path / "log.md").write_text("ALPHA\n", encoding="utf-8")
    short = engine.complete(root, "distinct-token", "a")
    assert short["ok"] is False
    (tmp_path / "log.md").write_text("ALPHA\nBETA\n", encoding="utf-8")
    done = engine.complete(root, "distinct-token", "a")
    assert done["ok"] is True and done["status"] == "completed"


def test_validate_accepts_the_contains_token_bound_and_rejects_beyond(tmp_path):
    """A contains list past the matcher bound would silently drop tokens (E-578)."""
    tokens = [f"TOKEN{i:02d}" for i in range(spec_mod.MAX_CONTAINS)]
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = tokens
    assert spec_mod.validate(s) == []
    too_many = tokens + ["OVERFLOW"]
    s["stages"][0]["evidence"]["contains"] = too_many
    problems = spec_mod.validate(s)
    assert any("evidence.contains has 33 tokens" in p
               and "at most 32 are enforced" in p for p in problems)
    root = str(tmp_path)
    created = engine.create(root, s)
    assert created["ok"] is False
    assert any("evidence.contains has 33 tokens" in p
               for p in (created.get("problems") or []))
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    assert evidence_mod.MAX_CONTAINS == spec_mod.MAX_CONTAINS


def test_complete_enforces_every_declared_token_at_the_bound(tmp_path):
    root = str(tmp_path)
    tokens = [f"TOKEN{i:02d}" for i in range(spec_mod.MAX_CONTAINS)]
    s = _spec()
    s["stages"][0]["evidence"]["contains"] = tokens
    s["stages"][0]["evidence"]["min"] = spec_mod.MAX_CONTAINS
    assert engine.create(root, s)["ok"] is True
    _write(tmp_path / "log.md", " ".join(tokens[:-1]) + "\n")
    missing_last = engine.complete(root, "demo", "a")
    assert missing_last["ok"] is False
    assert "has no candidate matching" in missing_last["evidence"]
    _write(tmp_path / "log.md", " ".join(tokens) + "\n")
    done = engine.complete(root, "demo", "a")
    assert done["ok"] is True and done["current"] == "b"


@pytest.mark.parametrize("when", [
    {"key": "go", "equals": 123},
    {"key": "go", "equals": True},
    {"key": "go", "equals": None},
    {"key": "go", "equals": "x", "any": []},
    {"key": "go", "equals": "x", "extra": 1},
    {"all": [{"key": "go", "equals": "x"}], "any": []},
    {"all": {"key": "go", "equals": "x"}},
    {"any": "go"},
])
def test_validate_rejects_malformed_when_shapes(when):
    """A condition has one exact form; silent extra keys or non-string equals (E-555)."""
    s = _spec()
    s["stages"][1]["next"] = [{"to": "c", "when": when}, {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0].when is malformed" in p
               for p in problems), problems


def test_validate_accepts_string_equals_and_composed_conditions():
    s = _spec()
    s["stages"][1]["next"] = [
        {"to": "c", "when": {"key": "redo", "equals": "true"}},
        {"to": "c", "when": {"all": [{"key": "redo", "equals": "true"},
                                     {"any": [{"key": "force", "equals": "1"}, {}]}]}},
        {"to": "done"},
    ]
    assert spec_mod.validate(s) == []


def test_validate_rejects_malformed_when_on_an_end_edge():
    s = _spec()
    s["stages"][2]["next"] = [{"to": "end", "when": {"key": "go"}}]
    problems = spec_mod.validate(s)
    assert any("stage 'c': next[0].when is malformed" in p
               for p in problems), problems


@pytest.mark.parametrize("edge", [
    {},
    {"when": {"key": "go", "equals": "yes"}},
    {"when": {"all": [{"key": "go", "equals": "yes"}]}},
    {"to": None, "when": {"key": "go", "equals": "yes"}},
])
def test_validate_rejects_an_edge_without_a_target(edge):
    """A missing `to` silently ended the run instead of refusing the spec (E-559)."""
    s = _spec()
    s["stages"][1]["next"] = [edge, {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0] needs a 'to'" in p for p in problems), problems


def test_validate_reports_the_edge_index_for_a_missing_target():
    s = _spec()
    s["stages"][1]["next"] = [
        {"to": "c", "when": {"key": "redo", "equals": "true"}},
        {"when": {"key": "skip", "equals": "yes"}},
        {"to": "done"},
    ]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[1] needs a 'to'" in p for p in problems), problems


def test_validate_still_names_an_unknown_target():
    s = _spec()
    s["stages"][1]["next"] = [{"to": "ghost"}, {"to": "done"}]
    problems = spec_mod.validate(s)
    assert any("stage 'b': next[0].to names unknown stage 'ghost'" in p
               for p in problems), problems


def test_compute_next_skips_a_targetless_edge_instead_of_ending():
    s = _spec()
    s["stages"][1]["next"] = [
        {"when": {"key": "go", "equals": "yes"}},
        {"to": "done"},
    ]
    decision = spec_mod.compute_next(s, current="b", completed={"a", "b"},
                                     ctx={"go": "yes"})
    assert decision == {"decision": "advance", "stage": "done", "cleared": []}
    lone = _spec()
    lone["stages"][1]["next"] = [{"when": {"key": "go", "equals": "yes"}}]
    assert spec_mod.compute_next(lone, current="b", completed=set(),
                                 ctx={"go": "yes"})["decision"] == "blocked"


def test_create_refuses_a_targetless_edge_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][1]["next"] = [{"when": {"key": "go", "equals": "yes"}},
                              {"to": "done"}]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("needs a 'to'" in p for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_validate_accepts_multiple_conditionals_before_a_default():
    s = _spec()
    s["stages"][1]["next"] = [
        {"to": "c", "when": {"key": "redo", "equals": "true"}},
        {"to": "c", "when": {"all": [{"key": "redo", "equals": "true"},
                                     {"key": "force", "equals": "true"}]}},
        {"to": "done"},
    ]
    assert spec_mod.validate(s) == []


@pytest.mark.parametrize("evidence, needle", [
    ({"kind": "artifact", "path": "log.md", "contains": "TOKEN"},
     "evidence.contains must be a list of strings"),
    ({"kind": "artifact", "path": "log.md", "contains": ["OK", 1]},
     "evidence.contains must be a list of strings"),
    ({"kind": "artifact", "path": 7}, "artifact evidence needs 'path'"),
    ({"kind": "artifact", "path": "log.md", "min": "2"},
     "evidence.min must be an integer"),
    ({"kind": "artifact", "path": "log.md", "min": True},
     "evidence.min must be an integer"),
    ({"kind": "command", "argv": "echo hi"},
     "evidence.argv must be a non-empty list of strings"),
    ({"kind": "command", "argv": ["echo", ""]},
     "evidence.argv must be a non-empty list of strings"),
    ({"kind": "command", "argv": ["true"], "rc": "abc"},
     "evidence.rc must be an integer"),
    ({"kind": "command", "argv": ["true"], "timeout": 0},
     "evidence.timeout must be a positive integer"),
    ({"kind": "command", "argv": ["true"], "timeout": "slow"},
     "evidence.timeout must be a positive integer"),
    ({"kind": "command", "argv": ["true"], "retry_delay": -1},
     "evidence.retry_delay must be a non-negative number"),
    ({"kind": "command", "argv": ["true"], "retry_delay": "fast"},
     "evidence.retry_delay must be a non-negative number"),
])
def test_validate_rejects_malformed_evidence_fields(evidence, needle):
    """Malformed evidence shapes must refuse at validation, not crash complete (E-553)."""
    s = _spec()
    s["stages"][0]["evidence"] = evidence
    problems = " | ".join(spec_mod.validate(s))
    assert needle in problems, problems


@pytest.mark.parametrize("delay", [float("nan"), float("inf"),
                                   float("-inf"), 1e999])
def test_validate_rejects_non_finite_retry_delay(delay):
    """NaN/Infinity retry_delay passed validation then crashed complete's sleep (E-572)."""
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": ["true"],
                                  "retry_delay": delay}
    problems = " | ".join(spec_mod.validate(s))
    assert "evidence.retry_delay must be a non-negative number and finite" in problems, problems


@pytest.mark.parametrize("delay", [0, 0.5, 2])
def test_validate_accepts_finite_retry_delay(delay):
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": ["true"],
                                  "retry_delay": delay}
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_non_finite_retry_delay_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": ["true"],
                                  "retry_delay": float("nan")}
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("evidence.retry_delay must be a non-negative number and finite" in p
               for p in got.get("problems") or [])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_finite_retry_delay_command_still_completes(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "finite-delay",
        "title": "Finite delay",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "command",
                          "argv": [sys.executable, "-c", "print('ok')"],
                          "retry_delay": 0.5},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    out = engine.complete(root, "finite-delay", "a")
    assert out["ok"] is True, out
    assert engine.status(root, "finite-delay")["status"] == "completed"


@pytest.mark.parametrize("argv", [["  "], ["\t"], ["   ", "arg"]])
def test_validate_rejects_blank_argv_program(argv):
    """A whitespace-only argv[0] is not a program and fails every complete (E-573)."""
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": argv}
    problems = " | ".join(spec_mod.validate(s))
    assert "evidence.argv[0] must name the command to run" in problems, problems


@pytest.mark.parametrize("argv,index", [
    (["true\x00", "arg"], 0),
    (["true", "arg\x00ument"], 1),
    (["true", "a", "b\x00c"], 2),
])
def test_validate_rejects_nul_byte_in_argv(argv, index):
    """A NUL byte in argv crashed subprocess.run on complete (E-580)."""
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": argv}
    problems = spec_mod.validate(s)
    assert any(f"stage 'a': evidence.argv[{index}] must not contain a NUL byte"
               in p and "command argument cannot carry one" in p
               for p in problems), problems


def test_create_refuses_nul_argv_before_writing(tmp_path):
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command",
                                  "argv": ["true", "a\x00b"]}
    got = engine.create(str(tmp_path), s)
    assert got["ok"] is False
    assert any("evidence.argv[1] must not contain a NUL byte" in p
               for p in (got.get("problems") or []))
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


@pytest.mark.parametrize("argv", [["echo", "  "], ["true"], ["echo", "a b"]])
def test_validate_accepts_blank_arguments_after_the_program(argv):
    """Only the program name is trimmed; later argv entries may legitimately be whitespace (E-573)."""
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": argv}
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_blank_argv_program_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": ["  "]}
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("evidence.argv[0] must name the command to run" in p
               for p in got.get("problems") or [])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_whitespace_argument_command_still_completes(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "blank-arg",
        "title": "Blank arg",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "command",
                          "argv": [sys.executable, "-c",
                                   "import sys; sys.exit(0 if sys.argv[1] == '  ' else 1)",
                                   "  "]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    out = engine.complete(root, "blank-arg", "a")
    assert out["ok"] is True, out
    assert engine.status(root, "blank-arg")["status"] == "completed"


def test_create_refuses_malformed_evidence_before_writing(tmp_path):
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command", "argv": ["true"], "rc": "abc"}
    root = str(tmp_path)
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("evidence.rc must be an integer" in p
               for p in (got.get("problems") or []))
    assert store_mod.list_slugs(root) == []
    assert not (tmp_path / ".metodoloji" / "workflow" / "specs").exists()


@pytest.mark.parametrize("requires, needle", [
    ("a", "requires must be a list of stage ids"),
    (5, "requires must be a list of stage ids"),
    ({"a": True}, "requires must be a list of stage ids"),
    (["a", 1], "requires[1] must be a stage id string"),
    (["a", ""], "requires[1] must be a stage id string"),
    (["b"], "stage 'b': requires itself"),
    (["ghost"], "requires unknown stage 'ghost'"),
])
def test_validate_rejects_malformed_requires(requires, needle):
    """requires must be a list of stage ids, and never itself (E-554)."""
    s = _spec()
    s["stages"][1]["requires"] = requires
    problems = " | ".join(spec_mod.validate(s))
    assert needle in problems, problems


def test_validate_rejects_self_requirement_on_first_stage():
    s = _spec()
    s["stages"][0]["requires"] = ["a"]
    problems = spec_mod.validate(s)
    assert any("stage 'a': requires itself" in p for p in problems), problems


@pytest.mark.parametrize("requires", [["b"], ["b", "c"],
                                        ["b", "b"], ["ghost"]])
def test_validate_rejects_requires_on_the_start_stage(requires):
    """A start stage requiring work that can never precede it wedged the run (E-569)."""
    s = _spec()
    s["stages"][0]["requires"] = requires
    problems = spec_mod.validate(s)
    assert any("stage 'a': 'start' stage cannot require other stages" in p
               for p in problems), problems


def test_validate_accepts_absent_and_empty_requires_on_start():
    s = _spec()
    assert spec_mod.validate(s) == []
    s["stages"][0]["requires"] = []
    assert spec_mod.validate(s) == []
    s["stages"][0]["requires"] = None
    assert spec_mod.validate(s) == []


def test_create_refuses_start_requires_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["requires"] = ["b"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("'start' stage cannot require other stages" in p
               for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_start_without_requires_still_runs_and_later_requires_hold(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "requires-chain",
        "title": "Requires chain",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["b"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    for stage in ("a", "b", "c"):
        assert engine.complete(root, "requires-chain", stage, note="ok")["ok"] is True
    assert engine.status(root, "requires-chain")["status"] == "completed"


@pytest.mark.parametrize("requires_by_stage, needle", [
    ({"b": ["c"], "c": ["b"]}, "stage 'b': requires cycle b -> c -> b"),
    ({"b": ["c"], "c": ["d"], "d": ["b"]},
     "stage 'b': requires cycle b -> c -> d -> b"),
    ({"b": ["a", "c"], "c": ["b"]},
     "stage 'b': requires cycle b -> c -> b"),
])
def test_validate_rejects_requires_cycles(requires_by_stage, needle):
    """A requires cycle can never complete any member: the run deadlocks (E-570)."""
    s = _spec()
    s["stages"].append({"id": "d", "title": "D", "evidence": {"kind": "note"},
                        "next": [{"to": "done"}]})
    s["stages"][2]["next"] = [{"to": "d"}]
    for stage_id, requires in requires_by_stage.items():
        next(st for st in s["stages"] if st["id"] == stage_id)["requires"] = requires
    problems = spec_mod.validate(s)
    assert any(needle in p for p in problems), problems


def test_validate_accepts_acyclic_requires_and_diamond():
    s = {
        "id": "diamond",
        "title": "Diamond",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["b"],
             "evidence": {"kind": "note"}, "next": [{"to": "d"}]},
            {"id": "d", "title": "D", "requires": ["b", "c"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_requires_cycle_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][1]["requires"] = ["c"]
    s["stages"][2]["requires"] = ["b"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("stage 'b': requires cycle b -> c -> b" in p
               for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_acyclic_requires_chain_still_completes(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "requires-diamond",
        "title": "Requires diamond",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["a", "b"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    for stage in ("a", "b", "c"):
        assert engine.complete(root, "requires-diamond", stage,
                               note="ok")["ok"] is True
    assert engine.status(root, "requires-diamond")["status"] == "completed"


@pytest.mark.parametrize("stage_id", ["end"])
def test_validate_rejects_reserved_end_stage_id(stage_id):
    """`to: "end"` is the finish sentinel, so a stage named 'end' is ambiguous (E-571)."""
    s = _spec()
    s["stages"][0]["id"] = stage_id
    s["start"] = stage_id
    problems = spec_mod.validate(s)
    assert any("stage 'end': id 'end' is reserved" in p for p in problems), problems
    assert not any("unreachable" in p for p in problems), problems


def test_validate_rejects_reserved_end_stage_as_target():
    s = {
        "id": "demo",
        "title": "Reserved target demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
            {"id": "end", "title": "End", "evidence": {"kind": "note"},
             "next": [{"to": "a"}]},
        ],
    }
    problems = spec_mod.validate(s)
    assert any("stage 'end': id 'end' is reserved" in p for p in problems), problems
    assert not any("unreachable" in p for p in problems), problems


def test_validate_accepts_stage_ids_that_merely_contain_end():
    s = _spec()
    s["stages"][1]["id"] = "ending"
    s["stages"][1]["next"] = [{"to": "c"}]
    s["stages"][0]["next"] = [{"to": "ending"}]
    s["stages"][2]["requires"] = ["ending"]
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_reserved_end_stage_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][0]["id"] = "end"
    s["start"] = "end"
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("stage 'end': id 'end' is reserved" in p
               for p in got["problems"])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_renamed_final_stage_still_completes(tmp_path):
    root = str(tmp_path)
    s = _spec()
    (tmp_path / "log.md").write_text("A1\n", encoding="utf-8")
    assert engine.create(root, s)["ok"] is True
    for stage in ("a", "b"):
        assert engine.complete(root, "demo", stage, note="ok")["ok"] is True
    assert engine.status(root, "demo")["status"] == "completed"


@pytest.mark.parametrize("requires", [["b"], ["a", "b"], ["b", "b"]])
def test_validate_rejects_requires_on_terminal_end_marker(requires):
    """An end marker auto-completes on entry, so its requires would be bypassed (E-574)."""
    s = _spec()
    s["stages"][3]["requires"] = requires
    problems = " | ".join(spec_mod.validate(s))
    assert "terminal end marker cannot require other stages" in problems, problems


def test_validate_accepts_requires_on_terminal_stage_with_evidence():
    """A terminal stage WITH evidence is real work: complete checks its requires (E-574)."""
    s = _spec()
    s["stages"][3]["evidence"] = {"kind": "note"}
    s["stages"][3]["requires"] = ["b"]
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_end_marker_requires_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][3]["requires"] = ["b"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("terminal end marker cannot require other stages" in p
               for p in got.get("problems") or [])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_plain_end_marker_still_completes_and_required_terminal_holds(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "end-marker",
        "title": "End marker",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    out = engine.complete(root, "end-marker", "a", note="ok")
    assert out["ok"] is True and out["status"] == "completed"
    s2 = {
        "id": "required-terminal",
        "title": "Required terminal",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "requires": ["b"],
             "evidence": {"kind": "note"}, "terminal": True},
        ],
    }
    assert engine.create(root, s2)["ok"] is True
    assert engine.complete(root, "required-terminal", "a", note="ok")["ok"] is True
    assert engine.complete(root, "required-terminal", "b", note="ok")["ok"] is True
    done = engine.complete(root, "required-terminal", "done", note="ok")
    assert done["ok"] is True and done["status"] == "completed"


@pytest.mark.parametrize("requires,needle", [
    ({"b": ["c"]},
     "stage 'b': requires 'c' but 'c' is only reachable through 'b'"),
    ({"b": ["c"], "c": ["d"]},
     "stage 'b': requires 'c' but 'c' is only reachable through 'b'"),
])
def test_validate_rejects_requires_only_reachable_through_requiring_stage(requires, needle):
    """A requires target downstream of the requiring stage deadlocks an acyclic graph (E-575)."""
    s = _spec()
    s["stages"][2]["next"] = [{"to": "done"}]
    for stage_id, reqs in requires.items():
        next(st for st in s["stages"] if st["id"] == stage_id)["requires"] = reqs
    problems = spec_mod.validate(s)
    assert any(needle in p for p in problems), problems


def test_validate_accepts_requires_reachable_without_requiring_stage():
    s = {
        "id": "branch-requires",
        "title": "Branch requires",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "c"}]},
            {"id": "b", "title": "B", "requires": ["c"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert spec_mod.validate(s) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_precedence_deadlock_before_writing(tmp_path):
    root = str(tmp_path)
    s = _spec()
    s["stages"][1]["requires"] = ["c"]
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("only reachable through 'b'" in p
               for p in got.get("problems") or [])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_requires_precedence_chain_and_branch_runs_complete(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "precedence-chain",
        "title": "Precedence chain",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["b"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, s)["ok"] is True
    for stage in ("a", "b", "c"):
        assert engine.complete(root, "precedence-chain", stage, note="ok")["ok"] is True
    assert engine.status(root, "precedence-chain")["status"] == "completed"
    branch = {
        "id": "branch-run",
        "title": "Branch run",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "c"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, branch)["ok"] is True
    assert engine.complete(root, "branch-run", "a", note="ok")["ok"] is True
    out = engine.complete(root, "branch-run", "c", note="ok")
    assert out["ok"] is True and out["status"] == "completed"


@pytest.mark.parametrize("requires", [["done"], ["a", "done"], ["done", "done"]])
def test_validate_rejects_requires_on_a_terminal_stage(requires):
    """Completing a terminal stage ends the run, so it can never be met by requires (E-576)."""
    s = _spec()
    s["stages"][1]["requires"] = requires
    problems = spec_mod.validate(s)
    assert any(
        "stage 'b': requires 'done' but 'done' is terminal — completing it "
        "ends the run, so it can never be completed first" in p
        for p in problems), problems


def test_validate_rejects_requires_on_a_terminal_stage_with_evidence():
    s = {
        "id": "terminal-requires",
        "title": "Terminal requires",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "requires": ["done"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "evidence": {"kind": "note"},
             "terminal": True},
        ],
    }
    problems = spec_mod.validate(s)
    assert any("stage 'b': requires 'done' but 'done' is terminal" in p
               for p in problems), problems


def test_validate_accepts_terminal_stage_requiring_another_stage():
    s = _spec()
    s["stages"][3]["evidence"] = {"kind": "note"}
    s["stages"][3]["requires"] = ["b"]
    assert spec_mod.validate(s) == []
    branch = {
        "id": "branch-terminal-requires",
        "title": "Branch terminal requires",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "requires": ["a"],
             "evidence": {"kind": "note"}, "terminal": True},
        ],
    }
    assert spec_mod.validate(branch) == []
    for name in ("seo-visibility", "methodology-chain"):
        builtin = spec_mod.load(
            Path(__file__).resolve().parents[3] / "hooks" / "workflow"
            / "builtin" / f"{name}.json")
        assert spec_mod.validate(builtin) == []


def test_create_refuses_terminal_requires_target_before_writing(tmp_path):
    root = str(tmp_path)
    s = {
        "id": "terminal-target",
        "title": "Terminal target",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "requires": ["done"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("requires 'done' but 'done' is terminal" in p
               for p in got.get("problems") or [])
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_non_terminal_requires_chain_runs_while_terminal_target_is_refused(tmp_path):
    root = str(tmp_path)
    chain = {
        "id": "chain-run",
        "title": "Chain run",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "requires": ["b"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, chain)["ok"] is True
    for stage in ("a", "b", "c"):
        assert engine.complete(root, "chain-run", stage, note="ok")["ok"] is True
    assert engine.status(root, "chain-run")["status"] == "completed"
    bad = {
        "id": "terminal-target-run",
        "title": "Terminal target run",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "requires": ["done"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, bad)["ok"] is False


def test_validate_accepts_requires_none_and_stage_list():
    s = _spec()
    s["stages"][1]["requires"] = None
    assert spec_mod.validate(s) == []
    s["stages"][1]["requires"] = ["a"]
    assert spec_mod.validate(s) == []


def test_create_refuses_malformed_requires_before_writing(tmp_path):
    s = _spec()
    s["stages"][1]["requires"] = 5
    root = str(tmp_path)
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("requires must be a list of stage ids" in p
               for p in (got.get("problems") or []))
    assert store_mod.list_slugs(root) == []
    assert not (tmp_path / ".metodoloji" / "workflow" / "specs").exists()


def test_validate_accepts_well_formed_command_and_artifact_evidence():
    s = _spec()
    s["stages"][0]["evidence"] = {
        "kind": "artifact", "path": "log.md", "contains": ["A1"], "min": 1}
    s["stages"][1]["evidence"] = {
        "kind": "command", "argv": ["true"], "rc": 0, "timeout": 30,
        "retry_delay": 0.5}
    assert spec_mod.validate(s) == []


@pytest.mark.parametrize("slug", ["", "   ", ".", "..", "---", "___"])
def test_create_refuses_slugs_without_a_letter_or_digit(tmp_path, slug):
    """A nameless slug wrote hidden .state.json files and was unaddressable (E-557)."""
    root = str(tmp_path)
    got = engine.create(root, _spec(), slug=slug)
    assert got["ok"] is False
    assert "slug must be a non-empty name" in got["error"]
    assert store_mod.list_slugs(root) == []
    assert not (tmp_path / ".metodoloji" / "workflow").exists()


def test_create_still_accepts_spec_id_and_spaced_slugs(tmp_path):
    root = str(tmp_path)
    assert engine.create(root, _spec())["slug"] == "demo"
    spaced = engine.create(root, _spec(), slug="my run")
    assert spaced["ok"] is True
    assert spaced["slug"] == "my run"
    assert "my_run" in store_mod.list_slugs(root)
    story = engine.create(root, _spec(), slug="S-013")
    assert story["ok"] is True
    assert engine.status(root, "S-13")["ok"] is True


def test_create_refuses_shadowed_edges_before_writing(tmp_path):
    s = _spec()
    s["stages"][1]["next"] = [{"to": "done"},
                              {"to": "c", "when": {"key": "redo",
                                                   "equals": "true"}}]
    root = str(tmp_path)
    got = engine.create(root, s)
    assert got["ok"] is False
    assert any("shadowed" in p for p in (got.get("problems") or []))
    assert store_mod.list_slugs(root) == []
    assert not (tmp_path / ".metodoloji" / "workflow" / "specs").exists()


def _end_branch_spec() -> dict:
    return {
        "id": "end-branch",
        "title": "Conditional end branch",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "end", "when": {"key": "stop", "equals": "true"}},
                 {"to": "b"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    }


def test_compute_next_skips_an_unmatched_conditional_end_edge():
    got = spec_mod.compute_next(
        _end_branch_spec(), current="a", completed=set(), ctx={})
    assert got == {"decision": "advance", "stage": "b", "cleared": []}


def test_compute_next_takes_a_matched_conditional_end_edge():
    got = spec_mod.compute_next(
        _end_branch_spec(), current="a", completed=set(),
        ctx={"stop": "true"})
    assert got == {"decision": "end"}


def test_compute_next_evaluates_composed_conditional_end_edge():
    spec = _end_branch_spec()
    spec["stages"][0]["next"][0]["when"] = {
        "all": [{"key": "stop", "equals": "true"},
                {"key": "approved", "equals": "true"}]}
    skipped = spec_mod.compute_next(
        spec, current="a", completed=set(),
        ctx={"stop": "true", "approved": ""})
    assert skipped.get("decision") == "advance"
    assert skipped.get("stage") == "b"
    ended = spec_mod.compute_next(
        spec, current="a", completed=set(),
        ctx={"stop": "true", "approved": "true"})
    assert ended == {"decision": "end"}


def test_complete_honours_conditional_end_edge(tmp_path):
    root = str(tmp_path)
    assert engine.create(root, _end_branch_spec(), slug="run-a")["ok"] is True
    moved = engine.complete(root, "run-a", "a", note="done")
    assert moved["ok"] is True
    assert moved["status"] == "active" and moved["current"] == "b"
    finished = engine.complete(root, "run-a", "b", note="done")
    assert finished["ok"] is True and finished["status"] == "completed"

    assert engine.flag(root, "run-a", "stop", "true")["ok"] is False
    assert engine.create(root, _end_branch_spec(), slug="run-b",
                         force=False)["ok"] is True
    assert engine.flag(root, "run-b", "stop", "true")["ok"] is True
    ended = engine.complete(root, "run-b", "a", note="done")
    assert ended["ok"] is True
    assert ended["status"] == "completed" and ended["current"] is None
    assert ended["next"] == {"decision": "end"}


def test_compute_next_advances_and_ends():
    s = _spec()
    assert spec_mod.compute_next(s, current="a", completed={"a"}, ctx={}) == {
        "decision": "advance", "stage": "b", "cleared": []}
    # 'b' with no redo flag falls through to the default edge (done).
    assert spec_mod.compute_next(s, current="b", completed={"a", "b"}, ctx={}) == {
        "decision": "advance", "stage": "done", "cleared": []}
    assert spec_mod.compute_next(s, current="done", completed=set(), ctx={}) == {
        "decision": "end"}


def test_compute_next_takes_conditional_edge_and_consumes_flag():
    s = _spec()
    out = spec_mod.compute_next(s, current="b", completed={"a", "b"},
                                ctx={"redo": "true"})
    assert out["decision"] == "advance"
    assert out["stage"] == "c"
    assert out["cleared"] == ["redo"]


# --- engine -------------------------------------------------------------------

def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_create_and_status(tmp_path):
    res = engine.create(str(tmp_path), _spec())
    assert res["ok"] and res["state"]["current"] == "a"
    st = engine.status(str(tmp_path), "demo")
    assert st["status"] == "active" and st["current"] == "a"


def test_create_refuses_clobber_without_force(tmp_path):
    engine.create(str(tmp_path), _spec())
    assert engine.create(str(tmp_path), _spec())["ok"] is False
    assert engine.create(str(tmp_path), _spec(), force=True)["ok"] is True


def test_complete_refuses_without_evidence(tmp_path):
    engine.create(str(tmp_path), _spec())
    res = engine.complete(str(tmp_path), "demo", "a")
    assert res["ok"] is False and "evidence" in res["error"]
    assert engine.status(str(tmp_path), "demo")["current"] == "a"


def test_complete_advances_only_after_evidence(tmp_path):
    engine.create(str(tmp_path), _spec())
    _write(tmp_path / "log.md", "A1 first issue\n")
    res = engine.complete(str(tmp_path), "demo", "a")
    assert res["ok"] and res["current"] == "b"


def test_complete_rejects_out_of_order_stage(tmp_path):
    engine.create(str(tmp_path), _spec())
    res = engine.complete(str(tmp_path), "demo", "c", note="skip")
    assert res["ok"] is False and "not the current stage" in res["error"]


def test_note_evidence_requires_note(tmp_path):
    engine.create(str(tmp_path), _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    assert engine.complete(str(tmp_path), "demo", "b")["ok"] is False
    assert engine.complete(str(tmp_path), "demo", "b", note="done b")["ok"] is True


def test_branch_loops_back_then_flag_is_consumed(tmp_path):
    engine.create(str(tmp_path), _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    engine.complete(str(tmp_path), "demo", "b", note="b")
    # b -> done (default) since redo is unset. Reset and drive the branch instead.
    engine.create(str(tmp_path), _spec(), force=True)
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    engine.flag(str(tmp_path), "demo", "redo", "true")
    res = engine.complete(str(tmp_path), "demo", "b", note="b")
    assert res["current"] == "c"
    # The flag was consumed, so 'c' proceeds to done normally.
    assert engine.complete(str(tmp_path), "demo", "c", note="c")["status"] == "completed"


def test_full_run_to_completion(tmp_path):
    engine.create(str(tmp_path), _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    engine.complete(str(tmp_path), "demo", "b", note="b")
    engine.complete(str(tmp_path), "demo", "c", note="c")
    st = engine.status(str(tmp_path), "demo")
    assert st["status"] == "completed" and st["current"] is None


def test_command_evidence_runs_and_checks_rc(tmp_path):
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command",
                                  "argv": [sys.executable, "-c", "raise SystemExit(0)"]}
    engine.create(str(tmp_path), s)
    assert engine.complete(str(tmp_path), "demo", "a")["ok"] is True


def test_command_evidence_fails_on_rc(tmp_path):
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command",
                                  "argv": [sys.executable, "-c", "raise SystemExit(3)"]}
    engine.create(str(tmp_path), s)
    res = engine.complete(str(tmp_path), "demo", "a")
    assert res["ok"] is False and "exit 3" in res["error"]


def test_block_resume_and_list(tmp_path):
    engine.create(str(tmp_path), _spec())
    assert engine.block(str(tmp_path), "demo", "waiting on GSC access")["ok"]
    assert engine.status(str(tmp_path), "demo")["status"] == "blocked"
    assert engine.resume(str(tmp_path), "demo")["status"] == "active"
    assert engine.list_runs(str(tmp_path))["runs"][0]["slug"] == "demo"


@pytest.mark.parametrize("reason", ["", "   ", "\t\n"])
def test_block_refuses_a_blank_reason_without_mutation(tmp_path, reason):
    """A blank block reason leaves the operator no diagnosis (E-558)."""
    root = str(tmp_path)
    engine.create(root, _spec())
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    got = engine.block(root, "demo", reason)
    assert got["ok"] is False
    assert "block --reason must be a non-empty explanation" in got["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.status(root, "demo")["status"] == "active"


def test_block_trims_and_stores_the_reason(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    got = engine.block(root, "demo", "  waiting on access  ")
    assert got["ok"] is True
    assert got["blocked"]["reason"] == "waiting on access"
    assert engine.status(root, "demo")["blocked"]["reason"] == "waiting on access"
    assert any("|block|waiting on access" in line
               for line in engine.history(root, "demo")["history"])


def test_block_precedence_for_completed_and_missing_runs(tmp_path):
    root = str(tmp_path)
    missing = engine.block(root, "nope", "   ")
    assert missing["ok"] is False and "no workflow 'nope'" in missing["error"]
    linear = {
        "id": "linear",
        "title": "Linear",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    engine.create(root, linear)
    done = engine.complete(root, "linear", "a", note="ok")
    assert done["status"] == "completed"
    late = engine.block(root, "linear", "   ")
    assert late["ok"] is False
    assert "is completed" in late["error"]
    assert "re-open it with" in late["error"]
    assert "block --reason" not in late["error"]


def test_block_on_a_blocked_run_replaces_reason_but_refuses_blank(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    engine.block(root, "demo", "first reason")
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    before = state_path.read_bytes()
    blank = engine.block(root, "demo", "  ")
    assert blank["ok"] is False
    assert state_path.read_bytes() == before
    replaced = engine.block(root, "demo", "second reason")
    assert replaced["ok"] is True
    assert replaced["blocked"]["reason"] == "second reason"


# --- CLI ----------------------------------------------------------------------

def test_cli_create_builtin_and_drive(tmp_path, capsys):
    root = str(tmp_path)
    assert wf_cli.main(["--project-root", root, "create", "--builtin", "seo-visibility"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["state"]["current"] == "analyze"

    _write(tmp_path / "issues.md", "- ISSUE-001 missing meta\n")
    assert wf_cli.main(["--project-root", root, "complete", "--slug", "seo-visibility",
                        "--stage", "analyze"]) == 0
    capsys.readouterr()

    # next stage is computed, not chosen: 'map'.
    assert wf_cli.main(["--project-root", root, "next", "--slug", "seo-visibility"]) == 0
    nxt = json.loads(capsys.readouterr().out)
    assert nxt["current"] == "map"


def test_cli_refusal_exits_one(tmp_path, capsys):
    root = str(tmp_path)
    wf_cli.main(["--project-root", root, "create", "--builtin", "seo-visibility"])
    capsys.readouterr()
    # evidence missing -> refusal, exit 1
    assert wf_cli.main(["--project-root", root, "complete", "--slug", "seo-visibility",
                        "--stage", "analyze"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False


def test_cli_list_returns_runs(tmp_path, capsys):
    root = str(tmp_path)
    assert wf_cli.main(["--project-root", root, "create", "--builtin", "seo-visibility"]) == 0
    capsys.readouterr()
    assert wf_cli.main(["--project-root", root, "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"]
    assert any(r["slug"] == "seo-visibility" for r in out["runs"])


def test_cli_resolve_slug_requires_explicit_when_no_runs(tmp_path, capsys):
    root = str(tmp_path)
    # No runs exist, no --slug given
    assert wf_cli.main(["--project-root", root, "status"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "no --slug" in out["error"]


def test_cli_resolve_slug_requires_explicit_when_ambiguous(tmp_path, capsys):
    root = str(tmp_path)
    s1 = _spec()
    s2 = dict(_spec(), id="other", start="a")
    engine.create(root, s1)
    engine.create(root, s2)
    # Two runs exist, no --slug given -> ambiguous
    assert wf_cli.main(["--project-root", root, "status"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "no --slug" in out["error"]


def test_cli_accepts_project_root_after_the_subcommand(tmp_path, capsys):
    """The documented form (`create ... --project-root .`) must run.

    Every GUIDE/KILAVUZ/docs example put the flag last; argparse only knew the
    global position, so each one exited 2 and the kernel was never driven.
    """
    root = str(tmp_path)
    assert wf_cli.main(["create", "--builtin", "seo-visibility",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["state"]["current"] == "analyze"
    assert wf_cli.main(["--project-root", root, "status",
                        "--slug", "seo-visibility"]) == 0
    assert json.loads(capsys.readouterr().out)["slug"] == "seo-visibility"

def test_cli_create_flags_are_read_by_the_first_edge(tmp_path, capsys):
    spec = {
        "id": "flag-flow", "title": "flag flow", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done", "when": {"key": "tier", "equals": "1"}},
                      {"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    (tmp_path / "flow.json").write_text(json.dumps(spec), encoding="utf-8")
    assert wf_cli.main(["create", "--spec", str(tmp_path / "flow.json"),
                        "--slug", "S-001", "--flag", "tier=1",
                        "--project-root", root]) == 0
    capsys.readouterr()
    assert wf_cli.main(["complete", "--slug", "S-001", "--stage", "a",
                        "--note", "ok", "--project-root", root]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "completed"

@pytest.mark.parametrize("flags", [
    ["tier=1", "tier=2"],
    ["tier=1", " tier =2"],
])
def test_cli_create_refuses_duplicate_flag_keys(tmp_path, capsys, flags):
    """A repeated --flag key must not silently overwrite the earlier value (E-582)."""
    spec = {
        "id": "dup", "title": "dup", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "tier", "equals": "1"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    path = tmp_path / "flow.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    root = str(tmp_path / "project")
    argv = ["create", "--spec", str(path), "--slug", "dup",
            "--project-root", root]
    for raw in flags:
        argv += ["--flag", raw]
    assert wf_cli.main(argv) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert "branch flag 'tier' was given more than once with different values" in out["error"]
    assert "set each branch flag key once" in out["error"]
    assert not (Path(root) / ".metodoloji" / "workflow").exists()


def test_cli_create_accepts_identical_repeat_and_distinct_flag_keys(tmp_path, capsys):
    spec = {
        "id": "multi", "title": "multi", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"all": [
                 {"key": "tier", "equals": "2"},
                 {"key": "go", "equals": "true"}]}},
                 {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    path = tmp_path / "multi.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    root = str(tmp_path / "project")
    assert wf_cli.main(["create", "--spec", str(path), "--slug", "same",
                        "--flag", "tier=2", "--flag", "tier=2",
                        "--flag", "go=true", "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["state"]["flags"] == {"tier": "2", "go": "true"}


def test_cli_create_accepts_distinct_flag_keys(tmp_path, capsys):
    spec = {
        "id": "both", "title": "both", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"all": [
                 {"key": "tier", "equals": "2"},
                 {"key": "go", "equals": "true"}]}},
                 {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    path = tmp_path / "both.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    root = str(tmp_path)
    assert wf_cli.main(["create", "--spec", str(path), "--slug", "both",
                        "--flag", "tier=2", "--flag", "go=true",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["state"]["flags"] == {"tier": "2", "go": "true"}


def test_engine_create_refuses_flag_keys_colliding_after_trim(tmp_path):
    """Direct callers cannot smuggle two spellings of one key past the guard (E-582)."""
    root = str(tmp_path)
    spec = {
        "id": "dup", "title": "dup", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "tier", "equals": "1"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    got = engine.create(root, spec, slug="dup",
                        flags={"tier": "1", " tier ": "2"})
    assert got["ok"] is False
    assert ("branch flag 'tier' was given more than once with different "
            "values (first '1', then '2')") in got["error"]
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    ok = engine.create(root, spec, slug="ok", flags={"tier": "1"})
    assert ok["ok"] is True and ok["state"]["flags"] == {"tier": "1"}
    same = engine.create(root, spec, slug="same",
                         flags={"tier": "1", " tier ": "1"})
    assert same["ok"] is True and same["state"]["flags"] == {"tier": "1"}


def test_cli_rejects_a_malformed_flag(tmp_path, capsys):
    root = str(tmp_path)
    assert wf_cli.main(["create", "--builtin", "seo-visibility",
                        "--flag", "tier", "--project-root", root]) == 1
    assert "KEY=VALUE" in json.loads(capsys.readouterr().out)["error"]

def test_cli_validate_spec(tmp_path, capsys):
    spec_path = tmp_path / "test_spec.json"
    spec_path.write_text(json.dumps(_spec()), encoding="utf-8")
    assert wf_cli.main(["--project-root", str(tmp_path), "validate",
                        "--spec", str(spec_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["id"] == "demo"


def test_cli_validate_rejects_broken_spec(tmp_path, capsys):
    spec_path = tmp_path / "bad.json"
    spec_path.write_text(json.dumps({"id": "x"}), encoding="utf-8")
    assert wf_cli.main(["--project-root", str(tmp_path), "validate",
                        "--spec", str(spec_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False


# --- adopt: the run a story record already declares (E-186) -------------------

def _story(tmp_path, sid: str = "S-001", status: str = "in-progress",
           tier: int = 1, name: str | None = None) -> Path:
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    path = stories / (name or f"{sid}.md")
    path.write_text(
        f"# Story: {sid} — demo\n\n- **Status:** {status}\n"
        f"- **Rigor Tier:** {tier}\n", encoding="utf-8")
    return path


def test_cli_adopt_opens_the_run_the_story_declares(tmp_path, capsys):
    """Slug AND branch flag come from the record, not from the caller's memory."""
    root = str(tmp_path)
    _story(tmp_path, tier=1)
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    # One id, one spelling: S-001.md canonicalizes to S-1.
    assert out["ok"] and out["slug"] == "S-1" and out["tier"] == 1
    assert out["state"]["flags"]["tier"] == "1"
    # Tier 1 skips IR/SP by its own declaration: experiment -> story.
    assert out["state"]["current"] == "experiment"
    assert engine.next_stage(root, "S-1")["after"]["stage"] == "story"


def test_cli_adopt_keeps_the_full_chain_for_tier_3(tmp_path, capsys):
    root = str(tmp_path)
    _story(tmp_path, tier=3)
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["tier"] == 3 and out["state"]["flags"]["tier"] == "3"
    assert engine.next_stage(root, "S-1")["after"]["stage"] == \
        "implementation-readiness"


def test_cli_adopt_zero_pads_the_story_id(tmp_path, capsys):
    root = str(tmp_path)
    _story(tmp_path)
    assert wf_cli.main(["adopt", "--story", "S-1",
                        "--project-root", root]) == 0
    assert json.loads(capsys.readouterr().out)["slug"] == "S-1"


def test_cli_adopt_refuses_a_missing_story(tmp_path, capsys):
    assert wf_cli.main(["adopt", "--story", "S-042",
                        "--project-root", str(tmp_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "S-42" in out["error"]
    runs = tmp_path / ".metodoloji" / "workflow"
    assert not runs.exists() or not list(runs.glob("*.state.json"))


def test_cli_adopt_refuses_an_ambiguous_story(tmp_path, capsys):
    _story(tmp_path, name="S-001.md")
    _story(tmp_path, name="S-001-two.md")
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", str(tmp_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "ambiguous" in out["error"]


def test_cli_adopt_refuses_a_done_story(tmp_path, capsys):
    _story(tmp_path, status="done")
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", str(tmp_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "done" in out["error"]


def test_cli_adopt_never_clobbers_an_existing_run(tmp_path, capsys):
    root = str(tmp_path)
    _story(tmp_path)
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", root]) == 0
    capsys.readouterr()
    assert wf_cli.main(["adopt", "--story", "S-001",
                        "--project-root", root]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "already exists" in out["error"]


def test_cli_adopt_rejects_a_non_story_id(tmp_path, capsys):
    assert wf_cli.main(["adopt", "--story", "E-001",
                        "--project-root", str(tmp_path)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "S-NNN" in out["error"]


def _mirror_pair(tmp_path, *, native_status: str = "review",
                 record_status: str = "review",
                 native_name: str = "S-013.md",
                 declaration: str = "docs/development/stories/S-013.md") -> None:
    """Native S-013 plus the methodology record S-019 that mirrors it."""
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    (stories / native_name).write_text(
        "# Story: S-013 — demo\n\n"
        f"- **Status:** {native_status}\n- **Rigor Tier:** 3\n",
        encoding="utf-8")
    (stories / "S-019.md").write_text(
        "# Methodology Record: S-019\n\n"
        "| Field | Value |\n|------|-------|\n"
        f"| Status | {record_status} |\n"
        "| Rigor Tier | 3 |\n"
        f"| Native Story | {declaration} |\n",
        encoding="utf-8")


def test_cli_adopt_resolves_a_record_to_the_native_story(tmp_path, capsys):
    """One work unit, one run: the record's mirror names the story, and the
    run lands on the native id instead of creating a second identity."""
    root = str(tmp_path)
    _mirror_pair(tmp_path)
    assert wf_cli.main(["adopt", "--story", "S-019",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["slug"] == "S-13" and out["story"] == "S-13"
    assert out["record"] == "docs/development/stories/S-013.md"
    assert out["mirror"] == "docs/development/stories/S-019.md"
    assert engine.status(root, "S-13")["ok"] is True
    assert engine.status(root, "S-19")["ok"] is False


def test_cli_adopt_refuses_a_record_whose_native_story_is_done(tmp_path, capsys):
    root = str(tmp_path)
    _mirror_pair(tmp_path, native_status="done")
    assert wf_cli.main(["adopt", "--story", "S-019",
                        "--project-root", root]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "S-13" in out["error"] and "done" in out["error"]
    runs = tmp_path / ".metodoloji" / "workflow"
    assert not runs.exists() or not list(runs.glob("*.state.json"))


def test_cli_adopt_refuses_a_record_when_the_native_run_exists(tmp_path, capsys):
    """The live S-045/S-046 shape: a run on the native story must stop the
    record id from opening a duplicate."""
    root = str(tmp_path)
    _mirror_pair(tmp_path)
    assert wf_cli.main(["adopt", "--story", "S-013",
                        "--project-root", root]) == 0
    capsys.readouterr()
    assert wf_cli.main(["adopt", "--story", "S-019",
                        "--project-root", root]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "already covers" in out["error"] and "S-13" in out["error"]
    assert len(list((tmp_path / ".metodoloji" / "workflow").glob("*.state.json"))) == 1


def test_cli_adopt_refuses_a_native_story_when_only_the_record_run_exists(
        tmp_path, capsys):
    """Legacy runs opened before the mirror check still protect their unit."""
    root = str(tmp_path)
    _mirror_pair(tmp_path)
    engine.create(root, _spec(), slug="S-19")
    assert wf_cli.main(["adopt", "--story", "S-013",
                        "--project-root", root]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "already covers" in out["error"] and "S-19" in out["error"]


def test_cli_adopt_resolves_a_bare_id_to_a_titled_native_stem(tmp_path, capsys):
    """The gates let a bare `S-013` declare `S-013-demo-title.md`; `adopt`
    must read that declaration the same way instead of opening the record id
    as a second work unit."""
    root = str(tmp_path)
    _mirror_pair(tmp_path, native_name="S-013-demo-title.md",
                 declaration="S-013")
    assert wf_cli.main(["adopt", "--story", "S-019",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["slug"] == "S-13" and out["story"] == "S-13"
    assert out["record"] == "docs/development/stories/S-013-demo-title.md"
    assert out["mirror"] == "docs/development/stories/S-019.md"
    runs = list((tmp_path / ".metodoloji" / "workflow").glob("*.state.json"))
    assert [p.name for p in runs] == ["S-13.state.json"]


def _native_draft_pair(tmp_path, *, native_status: str) -> None:
    """Option A: a native draft (no S id) plus the record that mirrors it."""
    native = tmp_path / "docs" / "development" / "native"
    native.mkdir(parents=True, exist_ok=True)
    stories = tmp_path / "docs" / "development" / "stories"
    stories.mkdir(parents=True, exist_ok=True)
    (native / "1-2-resolve-cyan-accent-alias.md").write_text(
        "# Story 1.2: Resolve cyan accent alias\n\n"
        "- **Story key:** 1-2-resolve-cyan-accent-alias\n"
        f"- **Status:** {native_status}\n- **Rigor Tier:** 2\n",
        encoding="utf-8")
    (stories / "S-002.md").write_text(
        "# Methodology Record: S-002\n\n"
        "| Field | Value |\n|------|-------|\n"
        "| Status | review |\n| Rigor Tier | 2 |\n"
        "| Native Story | docs/development/native/1-2-resolve-cyan-accent-alias.md |\n",
        encoding="utf-8")


def test_cli_adopt_refuses_a_record_whose_native_draft_is_done(tmp_path, capsys):
    """E-032's layout: the native draft owns the lifecycle even though it has
    no record id, so a stale record must not reopen the finished unit."""
    root = str(tmp_path)
    _native_draft_pair(tmp_path, native_status="done")
    assert wf_cli.main(["adopt", "--story", "S-002",
                        "--project-root", root]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "1-2-resolve-cyan-accent-alias" in out["error"]
    assert "done" in out["error"]
    runs = tmp_path / ".metodoloji" / "workflow"
    assert not runs.exists() or not list(runs.glob("*.state.json"))


def test_cli_adopt_keys_a_native_draft_unit_on_the_record_id(tmp_path, capsys):
    """The draft has no runnable id, so the record's id keys the run while the
    draft supplies status and tier."""
    root = str(tmp_path)
    _native_draft_pair(tmp_path, native_status="in-progress")
    assert wf_cli.main(["adopt", "--story", "S-002",
                        "--project-root", root]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["slug"] == "S-2" and out["story"] == "S-2"
    assert out["story_status"] == "in-progress" and out["tier"] == 2
    assert out["record"] == (
        "docs/development/native/1-2-resolve-cyan-accent-alias.md")
    assert out["mirror"] == "docs/development/stories/S-002.md"


def test_cli_history_command(tmp_path, capsys):
    root = str(tmp_path)
    wf_cli.main(["--project-root", root, "create", "--builtin", "seo-visibility"])
    capsys.readouterr()
    assert wf_cli.main(["--project-root", root, "history",
                        "--slug", "seo-visibility"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"]
    assert len(out["history"]) > 0


# --- evidence edge cases ----------------------------------------------------


@pytest.mark.parametrize("contains", [None, []])
def test_validate_rejects_min_above_one_without_contains_tokens(contains):
    """`min` with no tokens was silently ignored and existence alone passed (E-586)."""
    s = _spec()
    ev = s["stages"][0]["evidence"]
    if contains is None:
        ev.pop("contains", None)
    else:
        ev["contains"] = contains
    ev["min"] = 3
    problems = spec_mod.validate(s)
    assert any(
        "stage 'a': evidence.min 3 needs non-empty evidence.contains" in p
        and "never enforced" in p
        for p in problems), problems


def test_min_above_one_with_distinct_tokens_and_min_one_without_tokens_are_valid():
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "artifact", "path": "log.md",
                                  "contains": ["ALPHA", "BETA"], "min": 2}
    assert spec_mod.validate(s) == []
    s["stages"][0]["evidence"] = {"kind": "artifact", "path": "log.md",
                                  "min": 1}
    assert spec_mod.validate(s) == []
    s["stages"][0]["evidence"] = {"kind": "artifact", "path": "log.md",
                                  "contains": [], "min": 1}
    assert spec_mod.validate(s) == []


def test_create_refuses_min_without_tokens_before_writing_and_min_counts_tokens(tmp_path):
    root = str(tmp_path)
    bad = {
        "id": "dead-min", "title": "Dead min", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md", "min": 2},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    got = engine.create(root, bad)
    assert got["ok"] is False
    assert any("evidence.min 2 needs non-empty evidence.contains" in p
               for p in got.get("problems", [])), got
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    good = {
        "id": "real-min", "title": "Real min", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["ALPHA", "BETA"], "min": 2},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, good)["ok"] is True
    (tmp_path / "log.md").write_text("ALPHA\n", encoding="utf-8")
    assert engine.complete(root, "real-min", "a")["ok"] is False
    (tmp_path / "log.md").write_text("ALPHA\nBETA\n", encoding="utf-8")
    done = engine.complete(root, "real-min", "a")
    assert done["ok"] is True and done["status"] == "completed"


def test_evidence_artifact_without_contains_passes_on_file(tmp_path):
    spec = {
        "id": "no-contains",
        "title": "No contains",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "data.txt"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    engine.create(root, spec)
    # Without 'contains', just the file existing is enough
    (tmp_path / "data.txt").write_text("anything\n", encoding="utf-8")
    res = engine.complete(root, "no-contains", "a")
    assert res["ok"]
    assert res["status"] == "completed"


def test_evidence_unknown_kind_fails_gracefully(tmp_path):
    spec = {
        "id": "bad-kind",
        "title": "Bad kind",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "telepathic"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    # spec validation should reject unknown evidence kind
    problems = spec_mod.validate(spec)
    assert any("must be one of" in p for p in problems)


# --- advisory (session edge) --------------------------------------------------

def test_advisory_is_silent_without_runs(tmp_path):
    assert advisory.peek(str(tmp_path)) == ""


def test_advisory_states_position_evidence_and_computed_next(tmp_path):
    engine.create(str(tmp_path), _spec())
    line = advisory.peek(str(tmp_path))
    assert "WORKFLOW 'demo' is active" in line
    assert "stage 1/4 'a'" in line
    assert "artifact log.md needs A1" in line
    # The next stage is *computed*, which is the property the line exists to show.
    assert "then the kernel computes 'b'" in line
    assert "workflow.py" in line


def test_advisory_names_the_whole_evidence_command(tmp_path):
    """E-208: `argv[:3]` cut every builtin stage's command to a dangling flag.

    Live 2026-11-22 against the builtin methodology-chain spec: all six stages
    rendered `command `{python} {metodoloji-root}/hooks/scripts/chain-gate.py
    --stage` (rc=0)` — no stage name, no slug, no project root, identical
    across stages. The hint exists to tell the agent what must succeed; a
    command elided in the middle is a different command.
    """
    spec = _spec()
    argv = ["{python}", "{metodoloji-root}/hooks/scripts/chain-gate.py",
            "--stage", "experiment", "--slug", "{slug}",
            "--project-root", "{project-root}"]
    spec["stages"][0]["evidence"] = {"kind": "command", "argv": argv}
    engine.create(str(tmp_path), spec)
    line = advisory.peek(str(tmp_path))
    # The placeholders are expanded by the kernel, so the line carries the
    # command it would actually run — stage, slug and project root included.
    assert "chain-gate.py --stage experiment" in line
    assert f"--slug demo --project-root {tmp_path}" in line
    assert "--stage`" not in line


def test_advisory_keeps_a_short_command_verbatim(tmp_path):
    spec = _spec()
    spec["stages"][0]["evidence"] = {"kind": "command", "argv": ["pytest", "-q"],
                                      "rc": 0}
    engine.create(str(tmp_path), spec)
    assert "command `pytest -q` (rc=0)" in advisory.peek(str(tmp_path))


def test_advisory_reports_blocked_reason(tmp_path):
    engine.create(str(tmp_path), _spec())
    engine.block(str(tmp_path), "demo", "waiting on GSC access")
    line = advisory.peek(str(tmp_path))
    assert "is blocked" in line and "waiting on GSC access" in line
    assert "resume" in line


def test_advisory_goes_quiet_once_the_run_completes(tmp_path):
    engine.create(str(tmp_path), _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    engine.complete(str(tmp_path), "demo", "b", note="b")
    engine.complete(str(tmp_path), "demo", "c", note="c")
    assert advisory.peek(str(tmp_path)) == ""


def test_advisory_is_read_only(tmp_path):
    engine.create(str(tmp_path), _spec())
    state_file = next((tmp_path / ".metodoloji/workflow").glob("*.state.json"))
    before_bytes = state_file.read_bytes()
    events = (tmp_path / ".metodoloji/workflow/events.jsonl").read_text(encoding="utf-8")
    for _ in range(3):
        advisory.peek(str(tmp_path))
    assert state_file.read_bytes() == before_bytes
    assert (tmp_path / ".metodoloji/workflow/events.jsonl").read_text(
        encoding="utf-8") == events


def test_advisory_survives_a_corrupt_state_file(tmp_path):
    engine.create(str(tmp_path), _spec())
    state_file = next((tmp_path / ".metodoloji/workflow").glob("*.state.json"))
    state_file.write_text("{not json", encoding="utf-8")
    assert advisory.peek(str(tmp_path)) == ""  # fail-open, never raises


def test_builtin_methodology_chain_spec_is_valid():
    chain_path = _ROOT / "hooks" / "workflow" / "builtin" / "methodology-chain.json"
    data = spec_mod.load(chain_path)
    assert data["id"] == "methodology-chain"
    assert data["start"] == "experiment"
    assert spec_mod.validate(data) == []


def test_kernel_never_mints_a_methodology_relay_key(tmp_path):
    """The kernel writes only `workflow.<slug>.*`; the relay belongs to records.

    It used to mint `<bridge-prefix><slug>` too, so a run named after the builtin
    spec wrote `E-methodology-chain`, and the chain-progress line showed a fake
    experiment. Record producers write their own ids; the kernel must not.
    """
    root = str(tmp_path)
    engine.create(root, _spec(), slug="methodology-chain")
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(root, "methodology-chain", "a")
    from hooks.engine.modules import blackboard
    board = blackboard.read_board(root)
    relay = [k for k in board["keys"] if k.startswith("methodology.last_")]
    assert relay == [], f"the kernel minted a relay key: {relay}"
    assert board["keys"]["workflow.methodology-chain.status"]["value"] == "advanced"


def test_engine_stage_without_bridge_does_not_write_bridge_key(tmp_path):
    """Stages without 'bridge' should not write methodology bridge keys."""
    root = str(tmp_path)
    engine.create(root, _spec())
    (tmp_path / "log.md").write_text("A1\n", encoding="utf-8")
    engine.complete(root, "demo", "a")
    from hooks.engine.modules import blackboard
    board = blackboard.read_board(root)
    bridge_keys = [k for k in board["keys"] if "-" in k and k.count("-") == 1
                   and len(k) <= 10 and board["keys"][k].get("type") == "state"]
    bridge_keys = [k for k in bridge_keys
                   if any(k.startswith(p) for p in ("E-", "IR-", "SP-", "S-", "QR-", "PR-"))]
    assert len(bridge_keys) == 0, f"unexpected bridge keys: {bridge_keys}"


def test_evidence_glob_artifact_resolution(tmp_path):
    spec = {
        "id": "glob-test",
        "title": "Glob artifact test",
        "start": "step1",
        "stages": [
            {
                "id": "step1",
                "title": "Step 1",
                "evidence": {
                    "kind": "artifact",
                    "path": "docs/experiments/E-*.md",
                    "contains": ["approved"],
                    "min": 1,
                },
                "next": [{"to": "done"}],
            },
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    engine.create(str(tmp_path), spec)
    exp_dir = tmp_path / "docs" / "experiments"
    exp_dir.mkdir(parents=True, exist_ok=True)

    # When no file matches glob: fails
    res_fail = engine.complete(str(tmp_path), "glob-test", "step1")
    assert not res_fail["ok"]
    assert "artifact not found" in res_fail["error"]

    # Create older file without matching content
    f1 = exp_dir / "E-001.md"
    f1.write_text("Status: rejected\n", encoding="utf-8")

    # Create newer file with matching content
    f2 = exp_dir / "E-002.md"
    f2.write_text("Status: approved\nGATE-OK-12345\n", encoding="utf-8")

    res_ok = engine.complete(str(tmp_path), "glob-test", "step1")
    assert res_ok["ok"]
    assert res_ok["status"] == "completed"


def test_recursive_glob_resolves_nested_artifact(tmp_path):
    spec = {
        "id": "rec-glob",
        "title": "Recursive glob test",
        "start": "s1",
        "stages": [
            {"id": "s1", "title": "S1",
             "evidence": {"kind": "artifact", "path": "docs/**/QR-*.md",
                          "contains": ["approve"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    engine.create(str(tmp_path), spec)
    nested = tmp_path / "docs" / "development" / "qr"
    nested.mkdir(parents=True, exist_ok=True)
    (nested / "QR-001.md").write_text("approve: OK\n", encoding="utf-8")
    res = engine.complete(str(tmp_path), "rec-glob", "s1")
    assert res["ok"], f"recursive glob failed: {res.get('error')}"
    assert res["status"] == "completed"


def test_blackboard_integration_on_workflow_lifecycle(tmp_path):
    res = engine.create(str(tmp_path), _spec())
    assert res["ok"]
    from hooks.engine.modules import blackboard
    board = blackboard.read_board(str(tmp_path))
    assert board["keys"].get("workflow.demo.status", {}).get("value") == "created"
    assert board["keys"].get("workflow.demo.current", {}).get("value") == "a"

    _write(tmp_path / "log.md", "A1\n")
    engine.complete(str(tmp_path), "demo", "a")
    board = blackboard.read_board(str(tmp_path))
    assert board["keys"].get("workflow.demo.status", {}).get("value") == "advanced"
    assert board["keys"].get("workflow.demo.current", {}).get("value") == "b"

    engine.block(str(tmp_path), "demo", "blocked on auth")
    board = blackboard.read_board(str(tmp_path))
    assert board["keys"].get("workflow.demo.status", {}).get("value") == "blocked"

    engine.resume(str(tmp_path), "demo")
    board = blackboard.read_board(str(tmp_path))
    assert board["keys"].get("workflow.demo.status", {}).get("value") == "resumed"


# --- store durability (fail-open / atomic / event-sourced) -----------------


def test_store_paths_returns_valid_layout(tmp_path):
    p = store_mod.paths(str(tmp_path))
    assert ".metodoloji" in p["base"] and "workflow" in p["base"]
    assert "specs" in p["specs"]
    assert "events.jsonl" in p["events"]
    assert "workflow.lock" in p["lock"]
    for key in ("base", "specs", "events", "lock"):
        assert os.path.isabs(p[key])


def test_store_read_state_returns_empty_for_missing(tmp_path):
    assert store_mod.read_state(str(tmp_path), "nope") == {}


def test_store_read_state_returns_empty_for_corrupt(tmp_path):
    p = store_mod.paths(str(tmp_path))
    state_f = os.path.join(p["base"], "corrupt.state.json")
    os.makedirs(p["base"], exist_ok=True)
    Path(state_f).write_text("{not json", encoding="utf-8")
    assert store_mod.read_state(str(tmp_path), "corrupt") == {}


# --- corrupt-state honesty (E-005) -------------------------------------------
# read_state's fail-open {} is the storage contract; the ENGINE layer must not
# let that {} masquerade as "no such workflow" — an operator re-creating over
# a corrupt file would silently destroy a possibly-recoverable run.

def test_state_is_corrupt_distinguishes_corrupt_from_missing(tmp_path):
    root = str(tmp_path)
    assert engine.state_is_corrupt(root, "ghost") is False  # missing file
    store_mod.write_state(root, "healthy", {"slug": "healthy", "status": "active"})
    assert engine.state_is_corrupt(root, "healthy") is False
    p = store_mod.paths(root)
    os.makedirs(p["base"], exist_ok=True)
    Path(os.path.join(p["base"], "broken.state.json")).write_text(
        "{{{not json", encoding="utf-8")
    assert engine.state_is_corrupt(root, "broken") is True


def test_list_runs_marks_corrupt_instead_of_ghost_row(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec(), slug="demo")
    p = store_mod.paths(root)
    os.makedirs(p["base"], exist_ok=True)
    Path(os.path.join(p["base"], "broken.state.json")).write_text(
        "{{{corrupt", encoding="utf-8")
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["demo"]["status"] == "active"  # healthy rows unchanged
    assert runs["broken"].get("corrupt") is True
    assert "error" in runs["broken"]


def test_status_on_corrupt_run_names_the_file_not_no_workflow(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec(), slug="demo")
    p = store_mod.paths(root)
    os.makedirs(p["base"], exist_ok=True)
    Path(os.path.join(p["base"], "demo.state.json")).write_text(
        "{{{corrupt", encoding="utf-8")
    out = engine.status(root, "demo")
    assert out["ok"] is False
    assert "corrupt" in out["error"]
    assert "demo.state.json" in out["error"]
    assert "no workflow" not in out["error"]


def test_missing_run_still_says_no_workflow(tmp_path):
    out = engine.status(str(tmp_path), "ghost")
    assert out["ok"] is False
    assert "no workflow 'ghost'" in out["error"]


def test_missing_story_run_names_adopt(tmp_path):
    """A real session hit `complete --slug S-017` with no run open and read a
    bare "no workflow 'S-017'": it did not know `adopt` existed and skipped the
    kernel instead of opening the run. The refusal keeps the stable phrase and
    names the supported next command."""
    out = engine.status(str(tmp_path), "S-017")
    assert out["ok"] is False
    assert "no workflow 'S-017'" in out["error"]
    assert "adopt --story S-017" in out["error"]


def test_adopted_run_is_readable_under_either_spelling(tmp_path):
    """E-252: `adopt` stores the canonical id (E-186: S-017 -> S-17), so a reader
    that used the typed spelling reported "no workflow" for a run that exists —
    the printed remedy could never clear the condition it named. One run, one
    file, either spelling."""
    root = str(tmp_path)
    _story(tmp_path, sid="S-017", tier=1)
    assert wf_cli.main(["adopt", "--story", "S-017",
                        "--project-root", root]) == 0
    assert engine.status(root, "S-017")["ok"] is True
    assert engine.status(root, "S-17")["ok"] is True
    files = list((tmp_path / ".metodoloji" / "workflow").glob("*.state.json"))
    assert len(files) == 1


def test_a_legacy_typed_spelling_run_stays_readable(tmp_path):
    """E-252 must not orphan a run written before the identity fold: a run under
    the typed spelling is still read (and updated) in place."""
    root = str(tmp_path)
    engine.create(root, _spec(), slug="S-013")
    assert engine.status(root, "S-013")["ok"] is True
    assert engine.status(root, "S-13")["ok"] is True


# --- corrupt-state honesty: sanitizer agreement + create gate (E-008) --------
# state_is_corrupt probed the RAW slug while store sanitizes it ("my run" ->
# my_run.state.json), so seven commands reported "no workflow" for a run that
# list() honestly marked corrupt; create() never consulted the predicate and
# clobbered the corrupt file with ok:true — WITHOUT --force (the exact silent
# data loss E-005's refusal text warns about).

def _seed_corrupt(root: str, slug: str) -> Path:
    """Write a corrupt state file at the SANITIZED path storage actually uses."""
    path = Path(store_mod.state_path(root, slug))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{{{corrupt", encoding="utf-8")
    return path


def test_state_is_corrupt_agrees_with_storage_path_for_sanitized_slug(tmp_path):
    root = str(tmp_path)
    _seed_corrupt(root, "my run")
    assert store_mod.state_path(root, "my run").endswith("my_run.state.json")
    assert engine.state_is_corrupt(root, "my run") is True


def test_every_read_on_corrupt_special_slug_names_the_file(tmp_path):
    root = str(tmp_path)
    _seed_corrupt(root, "my run")
    calls = (
        engine.status(root, "my run"),
        engine.next_stage(root, "my run"),
        engine.history(root, "my run"),
        engine.flag(root, "my run", "k", "v"),
        engine.block(root, "my run", "why"),
        engine.resume(root, "my run"),
        engine.complete(root, "my run", "a"),
    )
    for out in calls:
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "my_run.state.json" in out["error"], out  # sanitized name
        assert "no workflow" not in out["error"], out
    # list agrees (it iterates file stems, which are already sanitized)
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["my_run"].get("corrupt") is True


def test_create_refuses_to_clobber_corrupt_state(tmp_path):
    root = str(tmp_path)
    seed = _seed_corrupt(root, "alpha")
    for force in (False, True):
        out = engine.create(root, _spec(), slug="alpha", force=force)
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "alpha.state.json" in out["error"], out
        # the broken-but-possibly-recoverable bytes stay untouched
        assert seed.read_text(encoding="utf-8") == "{{{corrupt"


def test_cli_status_on_corrupt_special_slug_exits_one(tmp_path, capsys):
    root = str(tmp_path)
    _seed_corrupt(root, "my run")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "my run"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "corrupt" in out["error"]
    assert "no workflow" not in out["error"]


@pytest.mark.parametrize("payload", ["[]", "null", '"text"', "42", "true"])
def test_non_object_state_json_is_corrupt_not_missing(tmp_path, payload):
    """Valid JSON that is not an object is corrupt, never 'no workflow' (E-585)."""
    root = str(tmp_path)
    path = Path(store_mod.state_path(root, "bad"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")
    assert engine.state_is_corrupt(root, "bad") is True
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a")):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert path.read_text(encoding="utf-8") == payload


@pytest.mark.parametrize("payload", ["[]", "null"])
def test_create_refuses_non_object_state_even_with_force(tmp_path, payload):
    root = str(tmp_path)
    path = Path(store_mod.state_path(root, "alpha"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")
    for force in (False, True):
        out = engine.create(root, _spec(), slug="alpha", force=force)
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "alpha.state.json" in out["error"], out
        assert path.read_text(encoding="utf-8") == payload
    assert not (tmp_path / ".metodoloji" / "workflow" / "specs" / "alpha.json").exists()


def test_cli_status_on_non_object_state_exits_one_naming_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    path = Path(store_mod.state_path(root, "bad"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[1, 2]", encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "bad"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False and "corrupt" in out["error"]
    assert "bad.state.json" in out["error"]


@pytest.mark.parametrize("field, malformed", [
    ("completed", 5), ("completed", "a"), ("completed", [1]),
    ("flags", "x"), ("flags", []),
    ("history", None), ("history", "x"), ("history", [1]),
    ("evidence", "x"), ("evidence", []), ("evidence", {"a": "x"}),
    ("current", 5), ("status", 5), ("blocked", "x"),
    ("spec_file", 5), ("slug", 5),
])
def test_malformed_state_fields_are_corrupt_not_crashes(tmp_path, field, malformed):
    """A state object with wrong field types is corrupt, never a traceback (E-588)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[field] = malformed
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a")):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert path.read_bytes() == before


def test_create_refuses_malformed_state_even_with_force(tmp_path):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="alpha")["ok"] is True
    path = Path(store_mod.state_path(root, "alpha"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = 5
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    spec_snapshot = Path(store_mod.paths(root)["specs"]) / "alpha.json"
    before_spec = spec_snapshot.read_bytes()
    for force in (False, True):
        out = engine.create(root, _spec(), slug="alpha", force=force)
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "alpha.state.json" in out["error"], out
        assert path.read_bytes() == before
        assert spec_snapshot.read_bytes() == before_spec


def test_cli_status_on_malformed_state_field_exits_one_naming_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["flags"] = "x"
    path.write_text(json.dumps(data), encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "bad"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False and "corrupt" in out["error"]
    assert "bad.state.json" in out["error"]


def test_store_write_state_refuses_malformed_state_and_keeps_partial_states_valid(tmp_path):
    root = str(tmp_path)
    store_mod.write_state(root, "partial", {"slug": "partial"})
    assert store_mod.read_state(root, "partial")["slug"] == "partial"
    store_mod.write_state(root, "partial", {"slug": "partial", "current": None,
                                            "blocked": None},
                          allow_overwrite=True)
    assert store_mod.read_state(root, "partial")["current"] is None
    assert engine.state_is_corrupt(root, "partial") is False
    with pytest.raises(store_mod.WorkflowStoreError):
        store_mod.write_state(root, "partial", {"slug": "partial",
                                                "history": None},
                              allow_overwrite=True)
    path = Path(store_mod.state_path(root, "partial"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = 5
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "partial", {"slug": "partial"})
    assert "corrupt" in str(excinfo.value)
    assert path.read_bytes() == before


@pytest.mark.parametrize("field, malformed", [
    ("kind", ["artifact"]), ("kind", 5),
    ("path", 5), ("path", ["log.md"]),
    ("contains", 5), ("contains", "A1"), ("contains", [1]),
    ("argv", 5), ("argv", "true"), ("argv", ["true", 1]),
    ("min", "1"), ("min", True),
    ("rc", [0]), ("rc", "0"),
    ("code_state", ["x"]), ("code_state", 5),
    ("forced", "yes"), ("forced", 1),
    ("forced_detail", 5), ("forced_detail", ["x"]),
    ("ts", "now"), ("ts", True),
])
def test_malformed_evidence_witness_fields_are_corrupt_not_crashes(
        tmp_path, field, malformed):
    """A witness object with wrong inner field types is corrupt (E-592)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    witness = {"kind": "artifact", "path": "log.md", "contains": ["A1"],
               "min": 1}
    witness[field] = malformed
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a"]
    data["current"] = "done"
    data["evidence"] = {"a": witness}
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a")):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert path.read_bytes() == before


@pytest.mark.parametrize("witness", [
    {"kind": "note"},
    {"kind": "artifact", "path": "log.md", "contains": ["A1"], "min": 1},
    {"kind": "artifact", "path": "log.md", "contains": ["A1"], "min": 1,
     "ts": 1.0},
    {"kind": "command", "argv": ["true"], "rc": 0, "code_state": None,
     "forced": False, "forced_detail": "", "ts": 1.0},
    {"kind": "artifact"},
])
def test_valid_evidence_witnesses_stay_non_corrupt(tmp_path, witness):
    root = str(tmp_path)
    (tmp_path / "log.md").write_text("A1\n", encoding="utf-8")
    assert engine.create(root, _spec(), slug="good")["ok"] is True
    path = Path(store_mod.state_path(root, "good"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a"]
    data["current"] = "done"
    data["evidence"] = {"a": witness}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert engine.state_is_corrupt(root, "good") is False
    out = engine.status(root, "good")
    assert out["ok"] is True, out


def test_store_write_state_refuses_malformed_witness_and_accepts_valid(
        tmp_path):
    root = str(tmp_path)
    valid_artifact = {"kind": "artifact", "path": "log.md",
                      "contains": ["A1"], "min": 1}
    valid_command = {"kind": "command", "argv": ["true"], "rc": 0,
                     "code_state": None}
    store_mod.write_state(root, "wire", {
        "slug": "wire", "status": "active", "completed": ["a"],
        "current": "done", "evidence": {"a": valid_artifact, "b": valid_command},
    })
    state = store_mod.read_state(root, "wire")
    assert state.get("evidence") == {"a": valid_artifact,
                                      "b": valid_command}
    assert engine.state_is_corrupt(root, "wire") is False
    store_mod.write_state(root, "wire", {
        "slug": "wire", "status": "active", "evidence": {"a": {"kind": "note"}},
    }, allow_overwrite=True)
    assert engine.state_is_corrupt(root, "wire") is False
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(
            root, "wire",
            {"slug": "wire", "evidence": {
                "a": {**valid_command, "argv": "true"}}},
            allow_overwrite=True)
    assert "corrupt" in str(excinfo.value)
    assert "'argv' must be a list of strings" in str(excinfo.value)
    assert store_mod.read_state(root, "wire").get("evidence") == {
        "a": {"kind": "note"}}
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["evidence"] = {"a": {**valid_artifact, "contains": 5}}
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "bad", {"slug": "bad"})
    assert "corrupt" in str(excinfo.value)
    assert "'contains' must be a list of strings" in str(excinfo.value)
    assert path.read_bytes() == before


def test_store_write_state_creates_files(tmp_path):
    root = str(tmp_path)
    slug = "demo"
    state = {"slug": slug, "status": "active", "current": "a"}
    store_mod.write_state(root, slug, state)

    p = store_mod.paths(root)
    state_f = os.path.join(p["base"], f"{slug}.state.json")
    assert os.path.isfile(state_f)
    assert os.path.isfile(p["events"])

    loaded = json.loads(Path(state_f).read_text(encoding="utf-8"))
    assert loaded["slug"] == slug
    assert "updated_at" in loaded


def test_store_write_state_appends_event(tmp_path):
    root = str(tmp_path)
    store_mod.write_state(root, "alpha", {"slug": "alpha", "status": "active"})
    store_mod.write_state(root, "beta", {"slug": "beta", "status": "active"})
    evs = store_mod.read_events(root)
    assert len(evs) == 2
    slugs = {e["slug"] for e in evs}
    assert slugs == {"alpha", "beta"}


def test_store_list_slugs_after_multiple_creates(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    engine.create(root, _spec(), slug="second", force=True)
    slugs = store_mod.list_slugs(root)
    assert len(slugs) == 2
    assert "demo" in slugs


def test_store_list_slugs_returns_empty_when_missing(tmp_path):
    assert store_mod.list_slugs(str(tmp_path)) == []


def test_store_save_spec_writes_and_returns_valid_path(tmp_path):
    root = str(tmp_path)
    spec = _spec()
    dest = store_mod.save_spec(root, spec)
    assert os.path.isfile(dest)
    loaded = json.loads(Path(dest).read_text(encoding="utf-8"))
    assert loaded["id"] == spec["id"]


def test_store_snapshot_is_keyed_by_the_run_not_the_spec_id(tmp_path):
    """Two runs of one spec each own their snapshot; a spec edit cannot reach
    across runs (the file used to be `specs/<spec-id>.json` for both)."""
    root = str(tmp_path)
    engine.create(root, _spec(), slug="story-one")
    engine.create(root, _spec(), slug="story-two")
    p = store_mod.paths(root)
    assert os.path.isfile(os.path.join(p["specs"], "story-one.json"))
    assert os.path.isfile(os.path.join(p["specs"], "story-two.json"))
    assert not os.path.isfile(os.path.join(p["specs"], "demo.json"))
    assert store_mod.load_spec(root, "story-one")["id"] == "demo"


def test_spec_placeholders_expand_to_the_runs_own_environment(tmp_path):
    """`{python}`/`{project-root}`/`{metodoloji-root}`/`{slug}` are filled when
    the run's spec is loaded, so the check and the witness agree."""
    spec = {
        "id": "expand", "title": "expand", "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "command",
                                 "argv": ["{python}", "-c", "pass",
                                          "{project-root}", "{metodoloji-root}",
                                          "{slug}"]},
                    "next": [{"to": "done"}]},
                   {"id": "done", "title": "Done", "terminal": True}],
    }
    root = str(tmp_path)
    engine.create(root, spec, slug="S-042")
    argv = store_mod.load_spec(root, "S-042")["stages"][0]["evidence"]["argv"]
    assert argv[0] == sys.executable
    assert argv[3] == root
    assert argv[4] == str(_ROOT)
    assert argv[5] == "S-042"
    assert engine.complete(root, "S-042", "a")["ok"] is True

def test_spec_placeholders_expand_in_one_pass_without_rescanning_values(tmp_path):
    """A root literally named `proj-{slug}` keeps its token (E-584)."""
    root = str(tmp_path / "proj-{slug}-{metodoloji-root}")
    spec = {
        "id": "expand-once", "title": "expand once", "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "artifact",
                                 "path": "{project-root}/logs/{slug}.md",
                                 "contains": ["OK"]},
                    "next": [{"to": "done"}]},
                   {"id": "done", "title": "Done", "terminal": True}],
    }
    out = spec_mod.expand(spec, project_root=root, slug="run-7")
    ev = out["stages"][0]["evidence"]
    assert ev["path"] == f"{root}/logs/run-7.md"
    assert "{slug}" in ev["path"] and "{metodoloji-root}" in ev["path"]
    assert spec_mod.expand(
        {"stages": [{"evidence": {"kind": "command",
                                  "argv": ["{slug}", "{other}", "{slug}"]}}]},
        project_root=root, slug="a-{project-root}")["stages"][0]["evidence"]["argv"] == [
            "a-{project-root}", "{other}", "a-{project-root}"]


def test_project_root_with_literal_placeholder_completes_artifact_and_command(tmp_path):
    """The kernel resolves `{project-root}` correctly even when the directory
    name contains placeholder-looking text (E-584)."""
    root = str(tmp_path / "first it's project {slug}")
    artifact_spec = {
        "id": "literal-root-artifact", "title": "literal root artifact",
        "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "artifact",
                                 "path": "{project-root}/log.md",
                                 "contains": ["OK"]},
                    "next": [{"to": "done"}]},
                   {"id": "done", "title": "Done", "terminal": True}],
    }
    engine.create(root, artifact_spec, slug="run-1")
    _write(Path(root) / "log.md", "OK\n")
    result = engine.complete(root, "run-1", "a")
    assert result["ok"] is True and result["status"] == "completed", result
    witness = store_mod.read_state(root, "run-1")["evidence"]["a"]
    assert witness["path"] == f"{root}/log.md"
    status = engine.status(root, "run-1")
    assert status["evidence"]["a"]["verdict"] == "CURRENT"

    proof = Path(root) / "proof.txt"
    command_spec = {
        "id": "literal-root-command", "title": "literal root command",
        "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "command",
                                 "argv": [sys.executable, "-c",
                                          "import pathlib, sys; "
                                          "pathlib.Path(sys.argv[1]).write_text('OK')",
                                          "{project-root}/proof.txt"]},
                    "next": [{"to": "done"}]},
                   {"id": "done", "title": "Done", "terminal": True}],
    }
    engine.create(root, command_spec, slug="run-2")
    result = engine.complete(root, "run-2", "a")
    assert result["ok"] is True and result["status"] == "completed", result
    assert proof.read_text(encoding="utf-8") == "OK"


def test_two_runs_of_one_spec_do_not_share_a_snapshot(tmp_path):
    """Story-scoped runs: each run's completion is proven by its own record."""
    root = str(tmp_path)
    spec = {
        "id": "scoped", "title": "scoped", "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "artifact",
                                 "path": "docs/development/stories/{slug}.md",
                                 "contains": ["Status: ready-for-dev"]},
                    "next": [{"to": "done"}]},
                   {"id": "done", "title": "Done", "terminal": True}],
    }
    engine.create(root, spec, slug="S-001")
    engine.create(root, spec, slug="S-002")
    _write(tmp_path / "docs" / "development" / "stories" / "S-001.md",
           "Status: ready-for-dev\n")
    assert engine.complete(root, "S-001", "a")["ok"] is True
    assert engine.complete(root, "S-002", "a")["ok"] is False

def test_store_load_spec_returns_empty_when_all_sources_gone(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    p = store_mod.paths(root)
    for f in os.listdir(p["specs"]):
        os.remove(os.path.join(p["specs"], f))
    state_f = os.path.join(p["base"], "demo.state.json")
    Path(state_f).write_text(json.dumps({"slug": "demo"}), encoding="utf-8")
    assert store_mod.load_spec(str(tmp_path), "demo") == {}


@pytest.mark.parametrize("line", ["[]", "null", '"text"', "42", "true"])
def test_store_read_events_skips_non_object_json_lines(tmp_path, line):
    """Valid JSON that is not an event object is skipped, never a crash (E-591)."""
    root = str(tmp_path)
    store_mod.write_state(root, "demo", {"slug": "demo", "status": "active"})
    events = Path(store_mod.paths(root)["events"])
    events.write_text(events.read_text(encoding="utf-8") + line + "\n",
                      encoding="utf-8")
    rows = store_mod.read_events(root)
    assert rows and all(isinstance(row, dict) for row in rows)
    filtered = store_mod.read_events(root, slug="demo")
    assert filtered and all(row.get("slug") == "demo" for row in filtered)
    assert store_mod.read_events(root, slug="other") == []


def test_store_read_events_mixed_corrupt_lines_keep_real_events(tmp_path):
    root = str(tmp_path)
    store_mod.write_state(root, "S-001", {"slug": "S-001", "status": "active"})
    store_mod.write_state(root, "other", {"slug": "other", "status": "active"})
    events = Path(store_mod.paths(root)["events"])
    original = events.read_text(encoding="utf-8")
    events.write_text("[]\n{not json\nnull\n\n42\n" + original + '"text"\n',
                      encoding="utf-8")
    rows = store_mod.read_events(root)
    assert [r["slug"] for r in rows] == ["S-1", "other"]
    assert [r["slug"] for r in store_mod.read_events(root, slug="S-001")] == ["S-1"]
    assert [r["slug"] for r in store_mod.read_events(root, slug="S-1")] == ["S-1"]
    assert len(store_mod.read_events(root, limit=1)) == 1


def test_store_read_events_only_non_object_lines_returns_empty(tmp_path):
    root = str(tmp_path)
    base = Path(store_mod.paths(root)["base"])
    base.mkdir(parents=True, exist_ok=True)
    events = Path(store_mod.paths(root)["events"])
    events.write_text("[]\nnull\n\"x\"\n", encoding="utf-8")
    assert store_mod.read_events(root) == []
    assert store_mod.read_events(root, slug="demo") == []


def test_store_read_events_respects_limit(tmp_path):
    root = str(tmp_path)
    for i in range(5):
        store_mod.write_state(root, f"run-{i}", {"slug": f"run-{i}"})
    assert len(store_mod.read_events(root)) == 5
    assert len(store_mod.read_events(root, limit=2)) == 2


def test_store_state_survives_special_slug_chars(tmp_path):
    root = str(tmp_path)
    store_mod.write_state(root, "my.workflow_v2", {"slug": "my.workflow_v2", "status": "active"})
    loaded = store_mod.read_state(root, "my.workflow_v2")
    assert loaded.get("status") == "active"


# --- engine edge cases ------------------------------------------------------


def test_engine_flag_persists_and_surfaces_in_status(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    engine.flag(root, "demo", "redo", "true")
    st = engine.status(root, "demo")
    assert st["flags"].get("redo") == "true"


def test_declared_flag_keys_collects_nested_conditions():
    spec = _spec()
    spec["stages"][0]["next"][0]["when"] = {
        "all": [{"key": "alpha", "equals": "1"},
                {"any": [{"key": "beta", "equals": "true"}]}]}
    assert spec_mod.declared_flag_keys(spec) == ["alpha", "beta", "redo"]


def test_engine_status_returns_artifact_and_stage_count(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    st = engine.status(root, "demo")
    assert st["total_stages"] == 4
    assert st["stage"] is not None
    assert st["stage"]["id"] == "a"


def test_engine_history_after_several_transitions(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(root, "demo", "a")
    h = engine.history(root, "demo", limit=10)
    assert len(h["history"]) > 0
    assert any("|a|complete|" in line for line in h["history"])


def test_engine_history_rejects_missing_slug(tmp_path):
    res = engine.history(str(tmp_path), "nope")
    assert res["ok"] is False


@pytest.mark.parametrize("limit", [0, -1, -5, True, "2", 0.5])
def test_engine_history_rejects_non_positive_limit(tmp_path, limit):
    """A non-positive history limit must refuse, not slice from the end (E-556)."""
    root = str(tmp_path)
    engine.create(root, _spec())
    res = engine.history(root, "demo", limit=limit)
    assert res["ok"] is False
    assert "history --limit must be a positive integer" in res["error"]


def test_engine_history_returns_last_n_and_rejects_missing_before_limit(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(root, "demo", "a")
    full = engine.history(root, "demo", limit=50)["history"]
    assert len(full) >= 2
    assert engine.history(root, "demo", limit=1)["history"] == full[-1:]
    assert engine.history(root, "demo", limit=2)["history"] == full[-2:]
    missing = engine.history(root, "nope", limit=0)
    assert missing["ok"] is False
    assert "no workflow 'nope'" in missing["error"]


def test_engine_force_complete_skips_evidence(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    # No evidence file exists, but force=True should still advance
    res = engine.complete(root, "demo", "a", force=True)
    assert res["ok"]
    assert res["current"] == "b"


def test_engine_force_overrides_out_of_order(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    # 'c' is not current, but force=True lets it advance
    res = engine.complete(root, "demo", "c", note="forced", force=True)
    assert res["ok"]


def test_engine_evidence_min_gt_one(tmp_path):
    spec = {
        "id": "min-test",
        "title": "Min > 1",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "data.md",
                          "contains": ["TOKEN"], "min": 2},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    engine.create(root, spec)
    data_f = tmp_path / "data.md"

    # One hit — not enough
    data_f.write_text("TOKEN once\n", encoding="utf-8")
    res = engine.complete(root, "min-test", "a")
    assert res["ok"] is False

    # Two hits — passes
    data_f.write_text("TOKEN first\nTOKEN second\n", encoding="utf-8")
    res = engine.complete(root, "min-test", "a")
    assert res["ok"]
    assert res["status"] == "completed"


def test_engine_complete_blocks_run_then_resume(tmp_path):
    """block() after a failure, then resume(), should allow completion."""
    root = str(tmp_path)
    engine.create(root, _spec())
    engine.block(root, "demo", "waiting on external")
    res = engine.complete(root, "demo", "a", note="try")
    assert res["ok"] is False
    assert "blocked" in res["error"]

    engine.resume(root, "demo")
    _write(tmp_path / "log.md", "A1\n")
    res = engine.complete(root, "demo", "a")
    assert res["ok"]


def test_engine_next_stage_on_completed_run(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    _write(tmp_path / "log.md", "A1\n")
    engine.complete(root, "demo", "a")
    engine.complete(root, "demo", "b", note="b")
    engine.complete(root, "demo", "c", note="c")
    n = engine.next_stage(root, "demo")
    # Completed runs have no current stage
    assert "blocked" in n.get("after", {}).get("decision", "") or n.get("current") is None


def test_engine_next_stage_missing_run(tmp_path):
    res = engine.next_stage(str(tmp_path), "nope")
    assert res["ok"] is False


def test_engine_load_returns_empty_tuple_for_missing(tmp_path):
    state, spec = engine.load(str(tmp_path), "nope")
    assert state == {}
    assert spec == {}


# --- spec edge cases --------------------------------------------------------


@pytest.mark.parametrize("when, ctx, expected", [
    ({"key": "x", "equals": "1"}, {"x": "1"}, True),
    ({"key": "x", "equals": "1"}, {"x": "2"}, False),
    ({"key": "x", "equals": "1"}, {}, False),
    ({"all": [{"key": "a", "equals": "1"}, {"key": "b", "equals": "2"}]},
     {"a": "1", "b": "2"}, True),
    ({"all": [{"key": "a", "equals": "1"}, {"key": "b", "equals": "2"}]},
     {"a": "1", "b": "3"}, False),
    ({"any": [{"key": "a", "equals": "1"}, {"key": "b", "equals": "2"}]},
     {"a": "1"}, True),
    ({"any": [{"key": "a", "equals": "1"}, {"key": "b", "equals": "2"}]},
     {"a": "3", "b": "4"}, False),
    ({}, {"x": "1"}, True),
    (None, {"x": "1"}, True),
])
def test_evaluate_when_parametrized(when, ctx, expected):
    assert spec_mod.evaluate_when(when, ctx) == expected


def test_condition_keys_extracts_from_nested(tmp_path):
    when = {"all": [{"key": "a", "equals": "1"},
                    {"any": [{"key": "b", "equals": "2"},
                             {"key": "c", "equals": "3"}]}]}
    keys = spec_mod.condition_keys(when)
    assert "a" in keys
    assert "b" in keys
    assert "c" in keys


def test_matched_condition_keys_consumes_only_clauses_that_held():
    """An any-clause must not clear a flag named only by an unmatched sibling (E-581)."""
    when = {"any": [{"key": "go", "equals": "true"},
                    {"key": "hold", "equals": "true"}]}
    assert spec_mod.matched_condition_keys(when, {"go": "true"}) == ["go"]
    assert spec_mod.matched_condition_keys(when, {"go": "true",
                                                  "hold": "true"}) == [
        "go", "hold"]
    nested = {"all": [{"key": "tier", "equals": "2"},
                      {"any": [{"key": "state", "equals": "redo"},
                               {"key": "force", "equals": "true"}]}]}
    assert spec_mod.matched_condition_keys(nested, {"tier": "2",
                                                    "force": "true"}) == [
        "tier", "force"]
    assert spec_mod.matched_condition_keys(nested, {"tier": "2"}) == []
    assert spec_mod.matched_condition_keys({}, {}) == []


def test_any_branch_keeps_flags_from_unmatched_clauses(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "any-consume",
        "title": "Any consume",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"any": [
                     {"key": "go", "equals": "true"},
                     {"key": "hold", "equals": "yes"}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [
                 {"to": "c", "when": {"key": "hold", "equals": "true"}},
                 {"to": "done"},
             ]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    created = engine.create(root, spec, slug="any",
                            flags={"go": "true", "hold": "true"})
    assert created["ok"] is True
    moved = engine.complete(root, "any", "a", note="a")
    assert moved["ok"] is True and moved["current"] == "b"
    assert moved["next"]["cleared"] == ["go"]
    status = engine.status(root, "any")
    assert status["flags"] == {"go": "", "hold": "true"}
    branch = engine.complete(root, "any", "b", note="b")
    assert branch["ok"] is True and branch["current"] == "c"
    assert branch["next"]["cleared"] == ["hold"]


def test_all_branch_clears_every_holding_clause_and_default_clears_none(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "all-consume",
        "title": "All consume",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [
                 {"to": "b", "when": {"all": [
                     {"key": "tier", "equals": "2"},
                     {"key": "state", "equals": "ready"}]}},
                 {"to": "done"},
             ]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="all",
                         flags={"tier": "2", "state": "ready"})["ok"] is True
    moved = engine.complete(root, "all", "a", note="a")
    assert moved["ok"] is True and moved["current"] == "b"
    assert moved["next"]["cleared"] == ["tier", "state"]
    assert engine.status(root, "all")["flags"] == {"tier": "",
                                                    "state": ""}
    assert engine.create(root, spec, slug="plain",
                         flags={"tier": "", "state": "ready"})["ok"] is True
    fallback = engine.complete(root, "plain", "a", note="a")
    assert fallback["ok"] is True and fallback["status"] == "completed"
    assert fallback["next"] == {"decision": "advance", "stage": "done",
                                "cleared": []}
    assert engine.status(root, "plain")["flags"] == {"tier": "",
                                                     "state": "ready"}


def test_compute_next_with_end_destination():
    spec = {
        "id": "end-edge",
        "title": "End edge",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    }
    assert spec_mod.validate(spec) == []
    assert spec_mod.compute_next(spec, current="a", completed={"a"}, ctx={}) == {
        "decision": "end"}


def test_compute_next_blocked_when_no_edge_matches():
    spec = {
        "id": "blocked-path",
        "title": "Blocked",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "true"}}]},
            {"id": "b", "title": "B",
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert spec_mod.validate(spec) == []
    # With flag unset, no edge matches — blocked
    decision = spec_mod.compute_next(spec, current="a", completed=set(), ctx={})
    assert decision["decision"] == "blocked"


def test_advisory_multi_run_peek(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    engine.create(root, _spec(), slug="other", force=True)
    line = advisory.peek(root)
    assert "WORKFLOW" in line
    assert "active" in line


# --- additional edge cases --------------------------------------------------


def test_spec_validates_artifact_min_is_strictly_positive():
    """Spec with min=0 should be rejected (at least 1 match required)."""
    s = _spec()
    s["stages"][0]["evidence"]["min"] = 0
    problems = spec_mod.validate(s)
    assert any(">= 1" in p for p in problems), f"expected min>=1 rejection, got {problems}"


def test_spec_validates_min_non_integer():
    s = _spec()
    s["stages"][0]["evidence"]["min"] = "high"
    problems = spec_mod.validate(s)
    assert any("integer" in p for p in problems)


def test_command_evidence_rejected_without_argv():
    """Spec with command evidence but no argv should be rejected."""
    s = _spec()
    s["stages"][0]["evidence"] = {"kind": "command"}
    problems = spec_mod.validate(s)
    assert any("argv" in p for p in problems)


def test_engine_load_loads_valid_spec(tmp_path):
    root = str(tmp_path)
    engine.create(root, _spec())
    state, spec = engine.load(root, "demo")
    assert state.get("slug") == "demo"
    assert spec.get("id") == "demo"
    assert "stages" in spec


def test_engine_load_returns_empty_for_missing(tmp_path):
    state, spec = engine.load(str(tmp_path), "nope")
    assert state == {}
    assert spec == {}


def test_blocked_transition_still_records_the_completed_stage(tmp_path):
    """A stage that completes but hits an unmatched edge is recorded, then blocks."""
    spec = {
        "id": "block-bridge",
        "title": "Block bridge test",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md", "contains": ["OK"]},
             "next": [{"to": "b", "when": {"key": "flag", "equals": "true"}}]},
            {"id": "b", "title": "B",
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    engine.create(root, spec)
    (tmp_path / "log.md").write_text("OK\n", encoding="utf-8")
    res = engine.complete(root, "block-bridge", "a")
    assert res["completed"] == ["a"] and res["status"] == "blocked"
    from hooks.engine.modules import blackboard
    board = blackboard.read_board(root)
    assert board["keys"]["workflow.block-bridge.status"]["value"] == "blocked"


# --- undecodable state (E-009) ------------------------------------------------
# UnicodeDecodeError is a ValueError but NOT a JSONDecodeError: a BINARY state
# file escaped read_state's / state_is_corrupt's except tuples and tracebacks
# on five CLI commands instead of reporting the file as corrupt.

_BINARY = b"\xff\xfe\x00 binary \x80 junk"


def _seed_binary(path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_BINARY)
    return p


def test_read_state_binary_file_is_corrupt_not_crash(tmp_path):
    root = str(tmp_path)
    _seed_binary(store_mod.state_path(root, "bin"))
    assert store_mod.read_state(root, "bin") == {}
    assert engine.state_is_corrupt(root, "bin") is True


def test_status_on_binary_state_names_the_file(tmp_path):
    root = str(tmp_path)
    _seed_binary(store_mod.state_path(root, "bin"))
    out = engine.status(root, "bin")
    assert out["ok"] is False
    assert "corrupt" in out["error"]
    assert "no workflow" not in out["error"]


def test_cli_list_marks_binary_state_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    _seed_binary(store_mod.state_path(root, "bin"))
    rc = wf_cli.main(["--project-root", root, "list"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    runs = {r["slug"]: r for r in out["runs"]}
    assert runs["bin"].get("corrupt") is True


def test_load_spec_binary_file_falls_back_to_empty(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    (specs / "x.json").write_bytes(_BINARY)
    assert store_mod.load_spec(root, "x") == {}


@pytest.mark.parametrize("raw", [
    b"\xff\xfe\x00\x00", b"\x80\x81", b"\xc3\x28", b"\xfe",
])
def test_spec_load_binary_file_raises_spec_error_not_unicode_error(tmp_path, raw):
    """A binary/non-UTF-8 authored spec is a SpecError, not a traceback (E-590)."""
    path = tmp_path / "binary.json"
    path.write_bytes(raw)
    with pytest.raises(spec_mod.SpecError) as excinfo:
        spec_mod.load(path)
    message = str(excinfo.value)
    assert str(path) in message and "not valid UTF-8 JSON" in message


def test_cli_validate_and_create_refuse_binary_spec_with_json(tmp_path, capsys):
    root = str(tmp_path)
    bad = tmp_path / "binary.json"
    bad.write_bytes(b"\xff\xfe\x00\x00")
    rc = wf_cli.main(["--project-root", root, "validate", "--spec", str(bad)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ok"] is False
    assert str(bad) in out["error"] and "not valid UTF-8 JSON" in out["error"]
    rc = wf_cli.main(["--project-root", root, "create", "--spec", str(bad),
                      "--slug", "demo"])
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert rc == 1 and out["ok"] is False
    assert str(bad) in out["error"] and "not valid UTF-8 JSON" in out["error"]
    assert "Traceback" not in captured.err
    assert not (tmp_path / ".metodoloji").exists()


def test_spec_load_keeps_invalid_json_and_missing_file_messages_distinct(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(spec_mod.SpecError) as excinfo:
        spec_mod.load(bad)
    assert "not valid JSON" in str(excinfo.value)
    assert "UTF-8" not in str(excinfo.value)
    with pytest.raises(spec_mod.SpecError) as excinfo:
        spec_mod.load(tmp_path / "missing.json")
    assert "cannot read spec" in str(excinfo.value)


@pytest.mark.parametrize("payload", [
    "[]", "null", '"text"', "42", "true",
    '{"stages": "x"}', '{"stages": [1]}', '{"stages": 5}',
    '{"stages": [{"id": "a", "evidence": "x"}]}',
    '{"stages": [{"id": "a", "next": "x"}]}',
    '{"stages": [{"id": "a", "next": [1]}]}',
    '{"stages": [{"id": "a", "requires": "b"}]}',
    '{"stages": [{"id": "a", "evidence": {"kind": "artifact", "contains": 5}}]}',
    '{"stages": [{"id": "a", "evidence": {"kind": "command", "argv": "true"}}]}',
    '{"stages": [{"id": "a", "evidence": {"kind": "command", "argv": ["true"], "rc": "x"}}]}',
])
def test_load_spec_non_object_or_malformed_json_is_unresolvable(tmp_path, payload):
    """Valid JSON that is not a workflow-shaped object is unresolvable, not a crash (E-587)."""
    specs = Path(store_mod.paths(str(tmp_path))["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    (specs / "x.json").write_text(payload, encoding="utf-8")
    assert store_mod.load_spec(str(tmp_path), "x") == {}


def test_load_spec_falls_back_past_a_malformed_snapshot(tmp_path):
    root = str(tmp_path)
    spec = _spec()
    engine.create(root, spec, slug="demo")
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = Path(root) / "fallback.json"
    fallback.write_text(json.dumps(spec), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text("[]", encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    fallback.write_text('{"stages": [1]}', encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}


@pytest.mark.parametrize("payload", ["[]", "null", '"text"', "42", "true",
                                     '{"stages": [1]}',
                                     '{"stages": [{"id": "a", "evidence": "x"}]}'])
def test_surfaces_survive_a_malformed_spec_snapshot(tmp_path, payload):
    """Every read/mutation surface degrades to the missing-spec path, never a traceback (E-587)."""
    root = str(tmp_path)
    spec = _spec()
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(payload, encoding="utf-8")
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    listing = engine.list_runs(root)
    assert listing["ok"] is True
    assert {r["slug"] for r in listing["runs"]} == {"demo"}
    comp = engine.complete(root, "demo", "a", force=True)
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    flg = engine.flag(root, "demo", "k", "v")
    assert flg["ok"] is False and "spec for 'demo' is missing" in flg["error"]
    hist = engine.history(root, "demo")
    assert hist["ok"] is True and hist["history"]
    assert engine.block(root, "demo", "waiting")["ok"] is True
    assert engine.resume(root, "demo")["ok"] is True
    line = advisory.peek(root)
    assert "WORKFLOW 'demo' is active" in line


def test_cli_surfaces_emit_no_traceback_for_a_malformed_spec(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text("[]", encoding="utf-8")
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"],
                 ["flag", "--slug", "demo", "--key", "k", "--value", "v"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "Traceback" not in captured.err, (argv, captured.err)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True, (argv, data)
        else:
            assert rc == 1 and data["ok"] is False, (argv, data)


@pytest.mark.parametrize("when", [
    {"all": 5}, {"any": 5}, {"all": "x"},
    {"key": ["x"], "equals": "y"},
    {"key": {"a": 1}, "equals": "y"},
    {"all": [{"all": 5}]},
    {"any": [{"key": ["x"], "equals": "y"}]},
    {"key": "go"}, {"key": "go", "equals": "yes", "extra": 1},
    "x", [1],
])
def test_load_spec_malformed_when_condition_is_unresolvable(tmp_path, when):
    """A saved spec with a malformed branch condition degrades, never crashes (E-589)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [{"id": "a", "title": "A", "evidence": {"kind": "note"},
                    "next": [{"to": "end", "when": when}]}],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


@pytest.mark.parametrize("when", [
    {"all": 5}, {"any": 5},
    {"key": ["x"], "equals": "y"},
    {"all": [{"all": 5}]},
])
def test_surfaces_survive_a_malformed_when_snapshot(tmp_path, when):
    """next/complete/flag used to traceback on a malformed saved `when` (E-589)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["next"][0]["when"] = when
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", force=True)
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    flg = engine.flag(root, "demo", "go", "yes")
    assert flg["ok"] is False and "spec for 'demo' is missing" in flg["error"]
    assert engine.block(root, "demo", "waiting")["ok"] is True
    assert engine.resume(root, "demo")["status"] == "active"
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)


@pytest.mark.parametrize("argv", [
    ["true", "a\x00b"],
    ["\x00"],
    ["python", "\x00", "--flag"],
    ["ok", "", "tail\x00"],
])
def test_load_spec_nul_in_saved_command_argv_is_unresolvable(tmp_path, argv):
    """A saved spec with a NUL-bearing argv entry degrades, never crashes (E-593)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [{"id": "a", "title": "A",
                    "evidence": {"kind": "command", "argv": argv},
                    "next": [{"to": "end"}]}],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_surfaces_survive_a_nul_argv_snapshot(tmp_path, capsys):
    """complete/status/next no longer traceback on a saved NUL argv (E-593)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["evidence"] = {
        "kind": "command", "argv": ["true", "a\x00b"]}
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    before = state_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", force=False)
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before
    flg = engine.flag(root, "demo", "k", "v")
    assert flg["ok"] is False and "spec for 'demo' is missing" in flg["error"]
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["complete", "--slug", "demo", "--stage", "a"],
                 ["complete", "--slug", "demo", "--stage", "a", "--force"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "Traceback" not in captured.err, (argv, captured.err)
        if argv[0] in ("status", "next"):
            assert rc == 0 and data["ok"] is True, (argv, data)
        else:
            assert rc == 1 and data["ok"] is False, (argv, data)


def test_valid_command_spec_still_completes_after_the_nul_argv_guard(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "cmd", "title": "Cmd", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "command",
                          "argv": [sys.executable, "-c", "print('ok')"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="cmd")["ok"] is True
    out = engine.complete(root, "cmd", "a")
    assert out["ok"] is True and out["status"] == "completed"


_LONE_SURROGATE = "\ud800"


@pytest.mark.parametrize("field", [
    "title", "stage-title", "artifact", "evidence-path", "contains",
    "argv", "unknown-extra",
])
def test_authored_spec_with_lone_surrogate_is_refused_not_crashing(
        tmp_path, capsys, field):
    """Validate/create refuse a valid-UTF-8 JSON spec carrying \\ud800 (E-594)."""
    root = str(tmp_path)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    if field == "title":
        payload["title"] = "T" + _LONE_SURROGATE
    elif field == "stage-title":
        payload["stages"][0]["title"] = "A" + _LONE_SURROGATE
    elif field == "artifact":
        payload["artifact"] = "log" + _LONE_SURROGATE + ".md"
    elif field == "evidence-path":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log" + _LONE_SURROGATE + ".md",
            "contains": ["A"], "min": 1}
    elif field == "contains":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log.md",
            "contains": ["A" + _LONE_SURROGATE], "min": 1}
    elif field == "argv":
        payload["stages"][0]["evidence"] = {
            "kind": "command", "argv": ["true", "a" + _LONE_SURROGATE]}
    else:
        payload["extra"] = "x" + _LONE_SURROGATE
    spec_path = tmp_path / f"spec-{field}.json"
    spec_path.write_text(json.dumps(payload, ensure_ascii=True),
                         encoding="utf-8")
    assert spec_mod.surrogate_problem(payload) != ""
    assert spec_mod.validate(payload) != []
    with pytest.raises(spec_mod.SpecError) as excinfo:
        spec_mod.load(spec_path)
    assert "unpaired Unicode surrogate" in str(excinfo.value)
    assert "\\ud800" in str(excinfo.value)
    for argv in (["validate", "--spec", str(spec_path)],
                 ["create", "--spec", str(spec_path)]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert rc == 1, (argv, captured.out, captured.err)
        assert "Traceback" not in captured.err, (argv, captured.err)
        data = json.loads(captured.out)
        assert data["ok"] is False and "unpaired Unicode surrogate" in data["error"]
    assert not (tmp_path / ".metodoloji").exists()


@pytest.mark.parametrize("field", [
    "title", "stage-title", "evidence-path", "contains", "argv", "artifact",
])
def test_load_spec_with_lone_surrogate_is_unresolvable(tmp_path, field):
    """A saved spec with a lone surrogate degrades instead of crashing (E-594)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    if field == "artifact":
        payload["artifact"] = "log" + _LONE_SURROGATE + ".md"
    elif field == "stage-title":
        payload["stages"][0]["title"] = "A" + _LONE_SURROGATE
    elif field == "evidence-path":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log" + _LONE_SURROGATE + ".md",
            "contains": ["A"], "min": 1}
    elif field == "contains":
        payload["stages"][0]["evidence"] = {
            "kind": "artifact", "path": "log.md",
            "contains": ["A" + _LONE_SURROGATE], "min": 1}
    elif field == "argv":
        payload["stages"][0]["evidence"] = {
            "kind": "command", "argv": ["true", "a" + _LONE_SURROGATE]}
    else:
        payload["title"] = "X" + _LONE_SURROGATE
    (specs / "x.json").write_text(json.dumps(payload, ensure_ascii=True),
                                  encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_surfaces_survive_a_lone_surrogate_snapshot(tmp_path, capsys):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["title"] = "A" + _LONE_SURROGATE
    copy.write_text(json.dumps(poisoned, ensure_ascii=True), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    before = state_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    assert engine.next_stage(root, "demo")["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    for force in (False, True):
        comp = engine.complete(root, "demo", "a", force=force)
        assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    assert engine.flag(root, "demo", "k", "v")["ok"] is False
    assert state_path.read_bytes() == before
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err, (argv, captured.err)
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False


@pytest.mark.parametrize("field", [
    "history", "flags", "blocked", "current", "witness-path", "unknown-extra",
])
def test_state_with_lone_surrogate_is_corrupt_not_crash(tmp_path, capsys,
                                                         field):
    """A state carrying a lone surrogate is corrupt across every surface (E-594)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    if field == "history":
        data["history"] = ["1|a|start|note" + _LONE_SURROGATE]
    elif field == "flags":
        data["flags"] = {"redo": "x" + _LONE_SURROGATE}
    elif field == "blocked":
        data["status"] = "blocked"
        data["blocked"] = {"stage": "a", "reason": "why" + _LONE_SURROGATE,
                           "ts": 1.0}
    elif field == "current":
        data["current"] = "a" + _LONE_SURROGATE
    elif field == "witness-path":
        data["completed"] = ["a"]
        data["current"] = "done"
        data["evidence"] = {"a": {
            "kind": "artifact", "path": "log" + _LONE_SURROGATE + ".md",
            "contains": ["A1"], "min": 1}}
    else:
        data["extra"] = "x" + _LONE_SURROGATE
    path.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a")):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
    assert path.read_bytes() == before
    for argv in (["status", "--slug", "bad"], ["history", "--slug", "bad"],
                 ["resume", "--slug", "bad"], ["list"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err, (argv, captured.err)
        data = json.loads(captured.out)
        if argv[0] == "list":
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "good", {"slug": "good",
                                            "history": ["x" + _LONE_SURROGATE]})
    assert "unpaired Unicode surrogate" in str(excinfo.value)


def test_astral_and_turkish_spec_still_validates_creates_and_completes(tmp_path):
    """A JSON surrogate pair for an astral char is valid Unicode, not a lone surrogate (E-594)."""
    root = str(tmp_path)
    spec_path = tmp_path / "unicode.json"
    payload = {
        "id": "demo", "title": "Çalışma 😀",
        "start": "a",
        "stages": [
            {"id": "a", "title": "Şğüıöç 😀", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Bitti ✅", "terminal": True},
        ],
    }
    # ensure_ascii=True encodes the astral emoji as a surrogate pair in JSON.
    spec_path.write_text(json.dumps(payload, ensure_ascii=True),
                         encoding="utf-8")
    loaded = spec_mod.load(spec_path)
    assert loaded["title"] == "Çalışma 😀"
    assert spec_mod.surrogate_problem(loaded) == ""
    assert engine.create(root, loaded, slug="demo")["ok"] is True
    out = engine.complete(root, "demo", "a", note="tamam 😀")
    assert out["ok"] is True and out["status"] == "completed"


def test_valid_when_condition_still_loads_after_the_condition_guard(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done", "when": {
                 "all": [{"key": "go", "equals": "yes"}]}},
                 {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo", flags={"go": "yes"})["ok"] is True
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    done = engine.complete(root, "demo", "a", note="ok")
    assert done["ok"] is True and done["status"] == "completed"


def test_valid_spec_still_loads_and_completes_after_the_shape_guard(tmp_path):
    root = str(tmp_path)
    spec = _spec()
    assert engine.create(root, spec, slug="demo")["ok"] is True
    _write(tmp_path / "log.md", "A1\n")
    assert engine.complete(root, "demo", "a")["ok"] is True
    st = engine.status(root, "demo")
    assert st["stage"]["title"] == "B"
    assert st["evidence"]["a"]["verdict"] == "CURRENT"


def test_read_events_binary_log_returns_empty(tmp_path):
    root = str(tmp_path)
    _seed_binary(store_mod.paths(root)["events"])
    assert store_mod.read_events(root) == []



# --- evidence freshness (E-056) -----------------------------------------------
# A completion is a claim about the workspace. The kernel used to check the
# claim once, at `complete`, and then deliver the stage as done forever; E-055
# measured that at stale_evidence_rate 1.0. These tests pin the derived verdict,
# the three-valued vocabulary (UNKNOWN never degrades to CURRENT), the predicate
# sensitivity (an edit that keeps the tokens stays CURRENT), and the refusal.

def _evidence_spec(pattern: str = "log.md") -> dict:
    return {
        "id": "ev",
        "title": "evidence demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": pattern,
                          "contains": ["A1"], "min": 1},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "requires": ["a"],
             "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _complete_a(tmp_path, spec: dict | None = None) -> tuple[str, dict]:
    spec = spec or _evidence_spec()
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "log.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"]
    return root, spec


def test_status_is_current_while_the_artifact_still_carries_evidence(tmp_path):
    root, spec = _complete_a(tmp_path)
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "CURRENT"
    assert st["stale_evidence"] == []
    assert st["evidence_health"]["total"] == 1


def test_removing_the_declared_token_makes_the_completion_stale(tmp_path):
    root, spec = _complete_a(tmp_path)
    _write(tmp_path / "log.md", "nothing here\n")
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "STALE"
    assert st["stale_evidence"] == ["a"]
    assert "no candidate matching" in st["evidence"]["a"]["reason"]


def test_deleted_artifact_is_stale_not_current(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "STALE"


def test_evidence_is_predicate_sensitive_not_digest_sensitive(tmp_path):
    """An edit that keeps the declared tokens stays CURRENT.

    This is the paired control that rejects a "the file changed ⇒ stale"
    design, which would stale a stage every time a later stage appends to the
    artifact the run tracks.
    """
    root, spec = _complete_a(tmp_path)
    _write(tmp_path / "log.md", "A1\nmore findings, still A1\n")
    assert engine.status(root, spec["id"])["evidence"]["a"]["verdict"] == "CURRENT"


def test_status_and_next_agree_because_one_derivation_feeds_both(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    from_status = engine.status(root, spec["id"])["evidence"]["a"]["verdict"]
    from_next = engine.next_stage(root, spec["id"])["evidence"]["a"]["verdict"]
    assert from_status == from_next == "STALE"


def test_glob_evidence_stays_current_while_another_match_has_the_token(tmp_path):
    spec = _evidence_spec(pattern="logs/*.md")
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "logs" / "a.md", "A1\n")
    _write(tmp_path / "logs" / "b.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"]
    (tmp_path / "logs" / "a.md").unlink()
    assert engine.status(root, spec["id"])["evidence"]["a"]["verdict"] == "CURRENT"


def test_glob_evidence_with_no_satisfying_match_is_stale(tmp_path):
    spec = _evidence_spec(pattern="logs/*.md")
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "logs" / "a.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"]
    _write(tmp_path / "logs" / "a.md", "gone\n")
    assert engine.status(root, spec["id"])["stale_evidence"] == ["a"]


def test_legacy_completion_without_witness_reads_unknown_never_current(tmp_path):
    root, spec = _complete_a(tmp_path)
    path = Path(store_mod.state_path(root, spec["id"]))
    state = json.loads(path.read_text(encoding="utf-8"))
    state.pop("evidence", None)  # a run recorded before E-056
    path.write_text(json.dumps(state), encoding="utf-8")
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert st["stale_evidence"] == []
    # UNKNOWN is not a refusal: a legacy run stays advanceable.
    assert engine.complete(root, spec["id"], "b", note="ok")["ok"] is True


def test_complete_refuses_to_advance_on_a_stale_foundation(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    refused = engine.complete(root, spec["id"], "b", note="done")
    assert refused["ok"] is False
    assert refused["stale_evidence"] == ["a"]
    assert "no longer holds" in refused["error"]
    assert "--force" in refused["error"]


def test_force_still_overrides_the_stale_foundation_refusal(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    assert engine.complete(root, spec["id"], "b", note="done", force=True)["ok"] is True


def test_requires_less_spec_treats_the_completed_chain_as_the_foundation(tmp_path):
    spec = _evidence_spec()
    del spec["stages"][1]["requires"]
    root, spec = _complete_a(tmp_path, spec)
    (tmp_path / "log.md").unlink()
    assert engine.complete(root, spec["id"], "b", note="done")["ok"] is False


def test_unreadable_artifact_reads_unknown_not_stale(tmp_path, monkeypatch):
    _write(tmp_path / "log.md", "A1\n")

    def _boom(self, *args, **kwargs):
        raise OSError("locked")

    monkeypatch.setattr(Path, "read_text", _boom)
    verdict, detail = evidence_mod.classify(
        str(tmp_path), {"kind": "artifact", "path": "log.md",
                        "contains": ["A1"], "min": 1})
    assert verdict == "UNKNOWN"
    assert "cannot be read" in detail["reason"]


def test_witness_records_artifact_predicates_and_dated_commands(tmp_path):
    # A `note` is a statement, not a claim: no witness at all (rule 5).
    assert evidence_mod.witness_for({"evidence": {"kind": "note"}}) is None
    # A `command` IS dated now (E-064) — E-063 measured that leaving it
    # unwitnessed delivered a green suite as satisfied forever.
    root, _spec = _git_project(tmp_path)
    cmd = evidence_mod.witness_for(
        {"evidence": {"kind": "command", "argv": ["pytest"], "rc": 0}},
        project_root=root)
    assert cmd["kind"] == "command" and cmd["argv"] == ["pytest"] and cmd["rc"] == 0
    assert cmd["code_state"] and "." in cmd["code_state"]
    w = evidence_mod.witness_for({"evidence": {"kind": "artifact", "path": "log.md",
                                               "contains": ["A1"], "min": 2}})
    assert w["path"] == "log.md" and w["min"] == 2 and w["contains"] == ["A1"]
    # The predicate witness carries no code state: it is re-derived from the file.
    assert "code_state" not in w


def test_foundation_is_the_declared_requires_or_the_completed_chain():
    assert evidence_mod.foundation_of({"completed": ["a", "z"]},
                                      {"requires": ["a"]}) == ["a"]
    assert evidence_mod.foundation_of({"completed": ["a", "z"]}, {}) == ["a", "z"]


def test_advisory_flags_a_moved_foundation(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    line = advisory.peek(root)
    assert "FOUNDATION MOVED" in line
    assert "'a'" in line


def test_advisory_peek_counts_the_runs_it_withholds(tmp_path):
    base = tmp_path / ".metodoloji" / "workflow"
    base.mkdir(parents=True)
    for i in range(4):
        (base / f"run{i}.state.json").write_text(
            json.dumps({"status": "active"}), encoding="utf-8")
    line = advisory.peek(tmp_path, limit=2)
    assert "(+2 more runs)" in line
    assert "run(s)" not in line


def test_advisory_foundation_counts_the_stages_it_withholds(tmp_path, monkeypatch):
    root, spec = _complete_a(tmp_path)
    monkeypatch.setattr("hooks.workflow.evidence.verify",
                       lambda pr, st, sp: {"stale": ["a", "b", "c", "d", "e"]})
    line = advisory.peek(root)
    assert "(+3 more stages)" in line

def test_cli_status_and_next_carry_the_evidence_verdict(tmp_path, capsys):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    assert wf_cli.main(["--project-root", root, "status",
                        "--slug", spec["id"]]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["stale_evidence"] == ["a"]
    assert wf_cli.main(["--project-root", root, "next", "--slug", spec["id"]]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["evidence"]["a"]["verdict"] == "STALE"


# --- command evidence, dated to a code state (E-064) --------------------------
# A command's result cannot be re-derived by looking, so the plane compares the
# TRACKED code state the command was recorded against with the one in force now.
# Unchanged answers CURRENT; moved answers UNKNOWN naming both states; an oracle
# that cannot answer at all answers UNKNOWN with the reason. NEVER STALE — a look
# cannot falsify "this argv exited 0" — so the dating never blocks an advance.

def _git(project_root, *args):
    return subprocess.run(["git", *args], cwd=project_root, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=60)


def _git_project(tmp_path):
    """A project root that is a git work tree with one commit."""
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    _write(root / "app.py", "VALUE = 1\n")
    if _git(root, "init", "-q").returncode != 0:
        pytest.skip("git unavailable on this host")
    ident = ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    _git(root, *ident, "add", "-A")
    if _git(root, *ident, "commit", "-q", "-m", "init").returncode != 0:
        pytest.skip("git cannot commit on this host")
    return str(root), _command_spec()


def _command_spec() -> dict:
    return {
        "id": "cmd-demo", "title": "command demo", "start": "check",
        "stages": [
            {"id": "check", "title": "Run the suite",
             "evidence": {"kind": "command",
                          "argv": [sys.executable, "-c", "print('ok')"], "rc": 0},
             "next": [{"to": "ship"}]},
            {"id": "ship", "title": "Ship",
             "evidence": {"kind": "note"}, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _completed_command_run(tmp_path):
    root, spec = _git_project(tmp_path)
    assert engine.create(root, spec)["ok"]
    assert engine.complete(root, spec["id"], "check")["ok"] is True
    return root, spec


def test_an_unchanged_code_state_answers_current(tmp_path):
    root, spec = _completed_command_run(tmp_path)
    st = engine.status(root, spec["id"])
    assert st["evidence"]["check"]["verdict"] == "CURRENT"
    assert "tracked code state" in st["evidence"]["check"]["reason"]
    assert st["evidence_health"]["total"] == 1


def test_a_dirty_edit_of_a_tracked_file_moves_the_code_state(tmp_path):
    """HEAD stands; the working tree is part of the fingerprint."""
    root, spec = _completed_command_run(tmp_path)
    _write(Path(root) / "app.py", "VALUE = 2\n")
    st = engine.status(root, spec["id"])
    assert st["evidence"]["check"]["verdict"] == "UNKNOWN"
    assert "moved since this command was recorded" in st["evidence"]["check"]["reason"]
    # A command's outcome is never FALSIFIED by a look, so it is never STALE and
    # it never blocks the advance (the kernel's own refusal list is unaffected).
    assert st["stale_evidence"] == []
    assert engine.complete(root, spec["id"], "ship", note="shipped")["ok"] is True


def test_a_new_commit_moves_the_code_state(tmp_path):
    root, spec = _completed_command_run(tmp_path)
    ident = ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    _git(root, *ident, "add", "-A")
    assert _git(root, *ident, "commit", "-q", "-m", "moved").returncode == 0
    listed = {r["slug"]: r for r in engine.list_runs(root)["runs"]}[spec["id"]]
    assert listed["evidence"]["check"]["verdict"] == "UNKNOWN"
    assert "moved since this command was recorded" in listed["evidence"]["check"]["reason"]


def test_a_command_witness_without_a_code_state_reads_unknown(tmp_path):
    legacy = {"kind": "command", "argv": ["pytest"], "rc": 0}
    verdict, detail = evidence_mod.classify(str(tmp_path), legacy)
    assert verdict == "UNKNOWN"
    assert "before completions were dated" in detail["reason"]
    undatable = {**legacy, "code_state": None}
    verdict, detail = evidence_mod.classify(str(tmp_path), undatable)
    assert verdict == "UNKNOWN"
    assert "no code state could be established" in detail["reason"]
    assert verdict != "STALE"


def test_a_code_state_that_cannot_be_read_answers_unknown_not_current(tmp_path):
    """No git work tree (or no commit): the oracle fails open to UNKNOWN."""
    assert evidence_mod.code_state(str(tmp_path)) is None
    verdict, detail = evidence_mod.classify(
        str(tmp_path), {"kind": "command", "argv": ["pytest"], "rc": 0,
                        "code_state": "deadbeef.0123456789ab"})
    assert verdict == "UNKNOWN"
    assert "cannot be established here" in detail["reason"]


def test_an_inventory_read_probes_the_code_state_once(tmp_path, monkeypatch):
    """E-058's doctrine applied to the new probe: one bounded call per read pass."""
    root, first = _git_project(tmp_path)
    assert engine.create(root, first)["ok"]
    assert engine.complete(root, first["id"], "check")["ok"] is True
    second = {**_command_spec(), "id": "cmd-second"}
    assert engine.create(root, second)["ok"]
    assert engine.complete(root, "cmd-second", "check")["ok"] is True
    calls = {"n": 0}
    real = evidence_mod.code_state

    def counted(project_root):
        calls["n"] += 1
        return real(project_root)

    monkeypatch.setattr(evidence_mod, "code_state", counted)
    runs = engine.list_runs(root)["runs"]
    assert len(runs) == 2
    assert all(r["evidence_health"]["total"] >= 1 for r in runs)
    assert calls["n"] == 1, "the inventory must share ONE probe across its runs"


# --- evidence read budget + inventory surface (E-058) -------------------------
# The re-derivation read runs on the session edge, so it is bounded: at most
# MAX_CANDIDATES glob matches are scanned and no candidate past
# MAX_ARTIFACT_BYTES is read. A match inside the budget stays exact; anything
# skipped turns the answer into UNKNOWN — never a false STALE. The COMPLETION
# path stays unbounded (it reads the artifact the operator just produced).

def _bound_spec(pattern: str = "log.md") -> dict:
    return {
        "id": "bound",
        "title": "bound demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": pattern,
                          "contains": ["A1"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _touch(path: Path, when: float) -> None:
    os.utime(path, (when, when))


def test_completion_stays_unbounded_while_the_verdict_is_bounded(tmp_path, monkeypatch):
    """A big artifact can still complete; re-deriving it answers UNKNOWN."""
    monkeypatch.setattr(evidence_mod, "MAX_ARTIFACT_BYTES", 8)
    spec = _bound_spec()
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "log.md", "A1 and more text well past the bound\n")
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "read budget" in st["evidence"]["a"]["reason"]
    # UNKNOWN is not a refusal, and the stage is not named as stale.
    assert st["stale_evidence"] == []


def test_a_candidate_past_the_byte_budget_never_produces_a_false_stale(tmp_path, monkeypatch):
    """One oversized candidate plus one clean miss must read UNKNOWN, not STALE."""
    monkeypatch.setattr(evidence_mod, "MAX_ARTIFACT_BYTES", 8)
    spec = _bound_spec(pattern="logs/*.md")
    root = str(tmp_path)
    engine.create(root, spec)
    # E-071: the witness must be a GENUINE one — `--force` now records that it
    # was forced, which would answer UNKNOWN before the budget is ever consulted
    # and stop exercising the read path this test is about.
    _write(tmp_path / "logs" / "small.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    # The satisfying candidate loses the token, and another one is oversized.
    _write(tmp_path / "logs" / "small.md", "nothing\n")
    _write(tmp_path / "logs" / "big.md", "x" * 64 + "\n")
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "byte read budget" in st["evidence"]["a"]["reason"]


def test_the_scan_budget_stops_the_walk_and_reports_it(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence_mod, "MAX_CANDIDATES", 1)
    spec = _bound_spec(pattern="logs/*.md")
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "logs" / "old.md", "A1\n")
    _write(tmp_path / "logs" / "new.md", "no token\n")
    _touch(tmp_path / "logs" / "old.md", 1_000_000_000)
    _touch(tmp_path / "logs" / "new.md", 2_000_000_000)  # newest-first reaches it
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "scan budget" in st["evidence"]["a"]["reason"]


def test_a_match_inside_the_budget_stays_exact(tmp_path, monkeypatch):
    """A partial scan that FOUND the evidence answers CURRENT, not UNKNOWN."""
    monkeypatch.setattr(evidence_mod, "MAX_CANDIDATES", 2)
    spec = _bound_spec(pattern="logs/*.md")
    root = str(tmp_path)
    engine.create(root, spec)
    _write(tmp_path / "logs" / "old.md", "A1\n")
    _write(tmp_path / "logs" / "middle.md", "A1\n")
    _write(tmp_path / "logs" / "new.md", "no token\n")
    _touch(tmp_path / "logs" / "old.md", 1_000_000_000)
    _touch(tmp_path / "logs" / "middle.md", 2_000_000_000)
    _touch(tmp_path / "logs" / "new.md", 3_000_000_000)
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    assert engine.status(root, spec["id"])["evidence"]["a"]["verdict"] == "CURRENT"


def test_the_inventory_surface_carries_the_verdict(tmp_path):
    root, spec = _complete_a(tmp_path)
    listed = {r["slug"]: r for r in engine.list_runs(root)["runs"]}[spec["id"]]
    assert listed["evidence"]["a"]["verdict"] == "CURRENT"
    assert listed["evidence_health"]["total"] == 1
    assert listed["stale_evidence"] == []


def test_the_inventory_surface_names_a_broken_foundation(tmp_path):
    root, spec = _complete_a(tmp_path)
    (tmp_path / "log.md").unlink()
    listed = {r["slug"]: r for r in engine.list_runs(root)["runs"]}[spec["id"]]
    assert listed["stale_evidence"] == ["a"]
    assert listed["evidence"]["a"]["verdict"] == "STALE"


def test_the_inventory_surface_survives_a_run_whose_spec_is_gone(tmp_path):
    root, spec = _complete_a(tmp_path)
    store_mod.paths(root)
    spec_file = Path(store_mod.paths(root)["specs"]) / f"{spec['id']}.json"
    spec_file.unlink()
    listed = {r["slug"]: r for r in engine.list_runs(root)["runs"]}[spec["id"]]
    # The witness — not the spec — is the claim, so it is still classified.
    assert listed["evidence"]["a"]["verdict"] == "CURRENT"


# --- the read never leaves the project root (E-060) ---------------------------
# A run's evidence is a claim about ITS OWN project, so an artifact path that
# resolves outside the project root is never read. The completion gate refuses
# it (a gate refuses, and names the cause); every read surface answers UNKNOWN
# instead — never CURRENT, which would mean the outside file was read and
# turned into a verdict, and never STALE, which would mean it was read and
# turned into a definite negative. Containment lives in the one matcher
# (evidence.artifact_matches), so the witness and the re-derivation cannot
# disagree about it.

def _escape_spec(declared: str, slug: str = "escape") -> dict:
    return {
        "id": slug,
        "title": "escape demo",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": declared,
                          "contains": ["A1"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def _plant_outside(tmp_path):
    """The artifact the run must NOT read: a sibling of the project root."""
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    _write(outside, "A1 — this file belongs to nobody's run\n")
    return outside


def test_a_declared_path_leaving_the_root_is_refused_at_completion(tmp_path):
    root = str(tmp_path)
    outside = _plant_outside(tmp_path)
    spellings = [f"../{outside.name}", str(outside),
                 f"docs/../../{outside.name}"]
    for i, declared in enumerate(spellings):
        spec = _escape_spec(declared, slug=f"escape-{i}")
        engine.create(root, spec)
        res = engine.complete(root, spec["id"], "a")
        assert res["ok"] is False
        assert "outside the project root" in res["error"]
        # Refused BEFORE the witness is written: nothing claims the outside file.
        assert store_mod.read_state(root, spec["id"]).get("evidence", {}) == {}


def test_an_out_of_root_witness_reads_unknown_not_current_or_stale(tmp_path):
    """A stored witness naming an outside file (an older tree, a hand edit)."""
    root = str(tmp_path)
    outside = _plant_outside(tmp_path)
    spec = _escape_spec(f"../{outside.name}")
    engine.create(root, spec)
    assert engine.complete(root, spec["id"], "a", force=True)["ok"] is True
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "outside the project root" in st["evidence"]["a"]["reason"]
    # UNKNOWN is not staleness: the plane cannot establish the claim, so it does
    # not name the stage as broken and does not block an advance.
    assert st["stale_evidence"] == []


def test_the_inventory_and_the_advisory_report_the_same_unknown(tmp_path):
    root = str(tmp_path)
    outside = _plant_outside(tmp_path)
    spec = _escape_spec(f"../{outside.name}")
    engine.create(root, spec)
    assert engine.complete(root, spec["id"], "a", force=True)["ok"] is True
    listed = {r["slug"]: r for r in engine.list_runs(root)["runs"]}[spec["id"]]
    assert listed["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert listed["stale_evidence"] == []
    assert "FOUNDATION MOVED" not in advisory.peek(root)


def _link_dir(link: Path, target: Path) -> bool:
    """Point ``link`` at ``target`` however this host allows, else False."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        # A junction needs no privilege on Windows and `realpath` resolves it
        # like any other link, so the containment check is exercised on the
        # platform most likely to lack the symlink privilege.
        try:
            proc = subprocess.run(["cmd", "/c", "mklink", "/J",
                                   str(link), str(target)],
                                  capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL)
            return proc.returncode == 0 and link.exists()
        except OSError:
            return False
    return False


def test_a_linked_candidate_outside_the_root_is_not_read(tmp_path):
    """The DECLARED path is inside the root; the glob reaches outside it."""
    root = tmp_path / "proj"
    root.mkdir()
    away = tmp_path / "away"
    _write(away / "x.md", "A1\n")
    if not _link_dir(root / "logs", away):
        pytest.skip("no symlink/junction support on this host")
    spec = _escape_spec("logs/*.md")
    engine.create(str(root), spec)
    res = engine.complete(str(root), spec["id"], "a")
    assert res["ok"] is False
    assert "outside the project root" in res["error"]
    # And the re-derivation agrees, from the same matcher.
    assert engine.complete(str(root), spec["id"], "a", force=True)["ok"] is True
    st = engine.status(str(root), spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "outside the project root" in st["evidence"]["a"]["reason"]


def test_containment_does_not_disturb_in_root_resolution(tmp_path):
    """A nested in-root glob still completes and still reads CURRENT."""
    root = tmp_path / "proj"
    root.mkdir()
    _write(root / "deep" / "nested" / "log.md", "A1\n")
    spec = _escape_spec("deep/**/*.md")
    engine.create(str(root), spec)
    assert engine.complete(str(root), spec["id"], "a")["ok"] is True
    assert engine.status(str(root), spec["id"])["evidence"]["a"]["verdict"] == "CURRENT"


# --- the storage plane resolves the run's own spec (E-062) --------------------
# A slug and a stored `spec_file` are STRINGS until the kernel makes them a
# filename, and both were turned into paths raw: `load_spec` joined the slug
# without the sanitizer `state_path` uses (E-008's seam, one filename over), and
# it opened the state's `spec_file` wherever it pointed. The spec decides which
# stages exist and where the run goes, so reading an outside one silently
# replaces the run's definition on every surface. Both now go through the same
# sanitizer and the same containment helper the evidence plane calls.

def _storage_spec(map_title: str, map_next: str, *, brief_kind: str = "note") -> dict:
    """A run whose current stage's title and next stage come from the spec."""
    return {
        "id": "demo", "title": "storage demo", "start": "analyze",
        "stages": [
            {"id": "analyze", "title": "Analyze",
             "evidence": {"kind": "artifact", "path": "logs/analysis.md",
                          "contains": ["FINDING"], "min": 1},
             "next": [{"to": "brief"}]},
            {"id": "brief", "title": "Brief",
             "evidence": {"kind": brief_kind, "path": "logs/analysis.md",
                          "contains": ["OUTSIDE-TOKEN"], "min": 1},
             "next": [{"to": "map"}]},
            {"id": "map", "title": map_title,
             "evidence": {"kind": "note"}, "next": [{"to": map_next}]},
            {"id": map_next, "title": "End", "terminal": True},
        ],
    }


def _plant_outside_spec(tmp_path) -> Path:
    """A spec beside the project root — four levels up from the specs dir."""
    outside = tmp_path / "loaded.json"
    _write(outside, json.dumps(_storage_spec("OUTSIDE MAP", "outside-done",
                                             brief_kind="artifact")))
    return outside


def test_the_spec_path_is_built_from_the_sanitized_slug(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _plant_outside_spec(tmp_path)
    assert store_mod.load_spec(str(root), "../../../../loaded") == {}
    # The sanitized spelling, planted INSIDE the specs dir, is what is read.
    specs = Path(store_mod.paths(str(root))["specs"])
    _write(specs / f"{store_mod.safe_slug('../../../../loaded')}.json",
           json.dumps({"id": "inside", "title": "inside spec"}))
    assert store_mod.load_spec(str(root), "../../../../loaded")["id"] == "inside"


def test_a_crafted_slug_reads_the_runs_own_spec(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _plant_outside_spec(tmp_path)
    crafted = "../../../../loaded"
    engine.create(str(root), _storage_spec("MAP", "done"), slug=crafted)
    _write(root / "logs" / "analysis.md", "FINDING 1\n")
    assert engine.complete(str(root), crafted, "analyze")["ok"] is True
    assert engine.complete(str(root), crafted, "brief", note="brief produced")["ok"] is True
    st = engine.status(str(root), crafted)
    assert st["total_stages"] == len(_storage_spec("MAP", "done")["stages"])
    assert st["stage"]["title"] == "MAP"  # not "OUTSIDE MAP"
    assert engine.next_stage(str(root), crafted)["after"]["stage"] == "done"
    # The inventory addresses a run by its sanitized filename, so the traversal
    # was never reachable there — pinned so a later change cannot lose it.
    row = {r["slug"]: r for r in engine.list_runs(str(root))["runs"]}[
        store_mod.safe_slug(crafted)]
    assert row["evidence_health"]["total"] == 1  # the unwitnessed `brief` is a note stage


def test_a_stored_spec_file_outside_the_root_is_not_read(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = _plant_outside_spec(tmp_path)
    # A slug with no spec file of its own: the stored spec_file is the only
    # candidate left, which is where an older tree or a hand edit lands.
    engine.create(str(root), _storage_spec("MAP", "done"), slug="orphan")
    # Drop the per-run snapshot so the STORED spec_file is the only candidate.
    os.remove(os.path.join(store_mod.paths(str(root))["specs"], "orphan.json"))
    path = Path(store_mod.state_path(str(root), "orphan"))
    state = json.loads(path.read_text(encoding="utf-8"))
    state["spec_file"] = str(outside)
    path.write_text(json.dumps(state), encoding="utf-8")
    assert store_mod.load_spec(str(root), "orphan") == {}
    st = engine.status(str(root), "orphan")
    assert st["total_stages"] == 0 and st["stage"] is None
    assert engine.next_stage(str(root), "orphan")["after"]["decision"] == "blocked"


def test_an_in_root_spec_file_is_still_read(tmp_path):
    """The containment must not refuse the path the kernel itself wrote."""
    root = tmp_path / "proj"
    root.mkdir()
    engine.create(str(root), _storage_spec("MAP", "done"), slug="orphan")
    assert store_mod.load_spec(str(root), "orphan")["id"] == "demo"


def test_containment_is_one_implementation_shared_by_both_planes():
    from hooks.workflow import paths as paths_mod
    assert evidence_mod.root_of is paths_mod.root_of
    assert paths_mod.outside(paths_mod.root_of(str(_ROOT)), str(_ROOT / "README.md")) is False
    assert paths_mod.outside(paths_mod.root_of(str(_ROOT / "metodoloji")), str(_ROOT)) is True


# --- the declared `artifact` field (E-067) -------------------------------------
# The spec's top-level pointer is never opened — it is REPEATED to the agent
# (`status.artifact`, "tracked in <it>" at the session edge), which is why it
# escaped both containment planes until now.

def _artifact_field_spec(declared: str | None = None, slug: str = "artifact-demo") -> dict:
    spec = _spec()
    spec["id"] = slug
    if declared is not None:
        spec["artifact"] = declared
    return spec


def _completed_artifact_field_run(root: str, declared: str | None = None) -> dict:
    spec = _artifact_field_spec(declared)
    assert engine.create(root, spec)["ok"] is True
    _write(Path(root) / "log.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    return spec


def test_an_out_of_root_declared_artifact_is_not_delivered(tmp_path):
    """A hand-edited / older-tree spec copy still declares it; the read refuses."""
    root = str(tmp_path)
    spec = _completed_artifact_field_run(root)
    copy = Path(store_mod.paths(root)["specs"]) / f"{spec['id']}.json"
    data = json.loads(copy.read_text(encoding="utf-8"))
    data["artifact"] = "../outside-notes.md"
    copy.write_text(json.dumps(data), encoding="utf-8")
    st = engine.status(root, spec["id"])
    assert st["artifact"] is None
    assert "../outside-notes.md" in st["artifact_note"]
    assert "outside the project root" in st["artifact_note"]
    line = advisory.peek(root)
    assert "tracked in ../outside-notes.md" not in line
    assert "outside the project root" in line


def test_an_in_root_declared_artifact_is_delivered_unchanged(tmp_path):
    root = str(tmp_path)
    spec = _completed_artifact_field_run(root, "docs/notes.md")
    st = engine.status(root, spec["id"])
    assert st["artifact"] == "docs/notes.md"
    assert st["artifact_note"] == ""
    assert "tracked in docs/notes.md" in advisory.peek(root)


def test_no_declared_artifact_reports_none_rather_than_a_guess(tmp_path):
    root = str(tmp_path)
    spec = _completed_artifact_field_run(root)
    st = engine.status(root, spec["id"])
    assert st["artifact"] is None and st["artifact_note"] == ""
    assert "tracked in" not in advisory.peek(root)


# --- resolving a slug: a name question, not an evidence one (E-068) -----------

def _three_artifact_runs(root: str) -> None:
    """Three runs, each with a completed artifact stage anything would classify."""
    _write(Path(root) / "log.md", "A1\n")
    for slug in ("r1", "r2", "r3"):
        assert engine.create(root, _spec(), slug=slug)["ok"] is True
        assert engine.complete(root, slug, "a")["ok"] is True


def _count_matches(monkeypatch) -> dict:
    """Count every artifact match the plane performs (its one choke point)."""
    seen = {"n": 0}
    real = evidence_mod.artifact_matches

    def counted(*args, **kwargs):
        seen["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(evidence_mod, "artifact_matches", counted)
    return seen


def test_resolve_slug_answers_from_names_without_classifying(tmp_path, monkeypatch):
    root = str(tmp_path)
    _three_artifact_runs(root)
    seen = _count_matches(monkeypatch)
    assert engine.resolve_slug(root) is None  # three runs: still ambiguous
    assert seen["n"] == 0
    assert engine.resolve_slug(root, "r1") == "r1"
    assert seen["n"] == 0


def test_resolve_slug_names_the_single_run_and_stays_ambiguous_otherwise(tmp_path):
    root = str(tmp_path)
    assert engine.resolve_slug(root) is None  # nothing to resolve
    assert engine.create(root, _spec(), slug="only")["ok"] is True
    assert engine.resolve_slug(root) == "only"  # one name: that name
    assert engine.create(root, _spec(), slug="second")["ok"] is True
    assert engine.resolve_slug(root) is None


def test_resolve_slug_counts_a_corrupt_run_as_a_name(tmp_path):
    """The inventory listed one row per state file — corrupt ones included."""
    root = str(tmp_path)
    _write(Path(store_mod.state_path(root, "broken")), "{not json")
    assert engine.resolve_slug(root) == "broken"
    assert engine.create(root, _spec(), slug="good")["ok"] is True
    assert engine.resolve_slug(root) is None  # two names, one of them unreadable
    assert "corrupt" in engine.status(root, "broken")["error"]


def test_the_cli_classifies_only_the_answered_run(tmp_path, monkeypatch, capsys):
    root = str(tmp_path)
    _write(Path(root) / "log.md", "A1\n")
    assert engine.create(root, _spec(), slug="only")["ok"] is True
    assert engine.complete(root, "only", "a")["ok"] is True
    seen = _count_matches(monkeypatch)
    assert wf_cli.main(["--project-root", root, "status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["slug"] == "only"
    # One derivation for one answer: the resolver adds none.
    assert seen["n"] == 1


# --- a forced completion records that it was forced (E-071) --------------------

def test_a_forced_artifact_completion_reads_unknown_and_does_not_block(tmp_path):
    """`--force` satisfied nothing, so it must not read as a workspace fault."""
    root = str(tmp_path)
    spec = _artifact_field_spec()
    assert engine.create(root, spec)["ok"] is True
    _write(Path(root) / "log.md", "# no token here\n")
    assert engine.complete(root, spec["id"], "a")["ok"] is False
    assert engine.complete(root, spec["id"], "a", force=True)["ok"] is True
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert "--force" in st["evidence"]["a"]["reason"]
    # Not a workspace fault: nothing lands in stale_evidence, so the run is not
    # locked into forcing every later stage too.
    assert st["stale_evidence"] == []
    assert engine.next_stage(root, spec["id"])["evidence"]["a"]["verdict"] == "UNKNOWN"
    assert engine.complete(root, spec["id"], "b", note="proceeded")["ok"] is True


def test_a_forced_command_completion_reads_unknown_not_current(tmp_path):
    """A command that exited 3 against rc 0 was never a passed suite."""
    root = tmp_path / "proj"
    root.mkdir()
    _write(root / "app.py", "VALUE = 1\n")
    if _git(str(root), "init", "-q").returncode != 0:
        pytest.skip("git unavailable on this host")
    ident = ["-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    _git(str(root), *ident, "add", "-A")
    if _git(str(root), *ident, "commit", "-q", "-m", "init").returncode != 0:
        pytest.skip("git cannot commit on this host")
    spec = {
        "id": "cmd-forced", "title": "t", "start": "c",
        "stages": [{"id": "c", "title": "Run",
                     "evidence": {"kind": "command",
                                  "argv": [sys.executable, "-c",
                                           "import sys; sys.exit(3)"], "rc": 0},
                     "next": [{"to": "done"}]},
                    {"id": "done", "title": "Done", "terminal": True}],
    }
    assert engine.create(str(root), spec)["ok"] is True
    assert engine.complete(str(root), "cmd-forced", "c", force=True)["ok"] is True
    entry = engine.status(str(root), "cmd-forced")["evidence"]["c"]
    assert entry["verdict"] == "UNKNOWN"
    assert entry["verdict"] != "CURRENT"
    assert "--force" in entry["reason"]


def test_a_genuine_completion_is_still_current_without_a_forced_marker(tmp_path):
    root = str(tmp_path)
    spec = _artifact_field_spec()
    engine.create(root, spec)
    _write(Path(root) / "log.md", "A1\n")
    assert engine.complete(root, spec["id"], "a")["ok"] is True
    st = engine.status(root, spec["id"])
    assert st["evidence"]["a"]["verdict"] == "CURRENT"
    state = json.loads(Path(store_mod.state_path(root, spec["id"])).read_text(encoding="utf-8"))
    assert "forced" not in (state.get("evidence") or {})["a"]


def test_unsatisfied_evidence_is_still_refused_without_force(tmp_path):
    root = str(tmp_path)
    spec = _artifact_field_spec()
    engine.create(root, spec)
    _write(Path(root) / "log.md", "# no token here\n")
    got = engine.complete(root, spec["id"], "a")
    assert got["ok"] is False and "not satisfied" in got["error"]
    assert json.loads(Path(store_mod.state_path(root, spec["id"])).read_text(encoding="utf-8"))["completed"] == []


def test_create_refuses_a_declared_artifact_outside_the_root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside-notes.md"
    _write(outside, "# not this run's\n")
    for declared in ("../outside-notes.md", "docs/../../outside-notes.md",
                     str(outside)):
        got = engine.create(str(root), _artifact_field_spec(declared),
                            slug=f"bad-{len(declared)}", force=True)
        assert got["ok"] is False
        assert "outside the project root" in got["error"]
    # Nothing was planted: the refusal happens before the spec copy is written.
    assert not list((root / ".metodoloji" / "workflow" / "specs").glob("*.json"))
    # ... and an in-root pointer is still accepted (no over-refusal).
    assert engine.create(str(root), _artifact_field_spec("docs/notes.md"))["ok"] is True


# --- a finished run cannot be steered ---------------------------------------

def _drive_to_completion(root: str) -> None:
    engine.create(root, _spec())
    _write(Path(root) / "log.md", "A1\n")
    engine.complete(root, "demo", "a")
    engine.complete(root, "demo", "b", note="b")
    engine.complete(root, "demo", "c", note="c")

def test_flag_on_a_completed_run_is_refused(tmp_path):
    """A flag written after the run ended would change an edge already taken.

    This is the shape the deploy branch reached: quality-review completes, the
    run goes to `done`, and the PR stage's producer then sets `deploy=true` —
    accepted, reported `ok`, and read by nothing.
    """
    root = str(tmp_path)
    _drive_to_completion(root)
    got = engine.flag(root, "demo", "deploy", "true")
    assert got["ok"] is False
    assert "completed" in got["error"] and "deploy" in got["error"]

def test_resume_on_a_completed_run_is_refused(tmp_path):
    """`resume` lifts a block; a finished run has no current stage to return to."""
    root = str(tmp_path)
    _drive_to_completion(root)
    got = engine.resume(root, "demo")
    assert got["ok"] is False and "completed" in got["error"]
    assert engine.status(root, "demo")["status"] == "completed"

def test_complete_on_a_completed_run_names_a_working_remedy(tmp_path):
    """The old message said "resume/force first" — and `resume` did not work."""
    root = str(tmp_path)
    _drive_to_completion(root)
    got = engine.complete(root, "demo", "c", note="again")
    assert got["ok"] is False and "completed" in got["error"]
    assert "resume/force first" not in got["error"]


def test_block_on_a_completed_run_is_refused_without_mutation(tmp_path):
    """A finished run has no block to record: blocking it wedged the run."""
    root = str(tmp_path)
    _drive_to_completion(root)
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    before = state_path.read_bytes()
    got = engine.block(root, "demo", "oops")
    assert got["ok"] is False and "completed" in got["error"]
    assert "create" in got["error"] and "--force" in got["error"]
    assert state_path.read_bytes() == before
    status = engine.status(root, "demo")
    assert status["status"] == "completed" and status["blocked"] is None


def test_resume_on_an_active_run_is_refused_without_mutation(tmp_path):
    """`resume` lifts a block — an active run has none to lift."""
    root = str(tmp_path)
    engine.create(root, _spec())
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    got = engine.resume(root, "demo")
    assert got["ok"] is False and "already active" in got["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.status(root, "demo")["status"] == "active"


def _branch_only_spec() -> dict:
    return {
        "id": "blocked-path", "title": "Blocked", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "true"}}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


def test_resume_refuses_kernel_blocked_run_without_mutation(tmp_path):
    """Resuming a no-transition block would reactivate a wedged run (E-549)."""
    root = str(tmp_path)
    engine.create(root, _branch_only_spec())
    got = engine.complete(root, "blocked-path", "a", note="done")
    assert got["ok"] is True and got["status"] == "blocked"
    state_path = tmp_path / ".metodoloji" / "workflow" / "blocked-path.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    refused = engine.resume(root, "blocked-path")
    assert refused["ok"] is False
    assert "blocked by the kernel" in refused["error"]
    assert "no 'next' edge" in refused["error"]
    assert "declared branch flags: go" in refused["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.status(root, "blocked-path")["status"] == "blocked"
    # Fixing the branch flag makes the transition match; then resume lifts the block.
    assert engine.flag(root, "blocked-path", "go", "true")["ok"] is True
    lifted = engine.resume(root, "blocked-path")
    assert lifted["ok"] is True and lifted["status"] == "active"
    moved = engine.complete(root, "blocked-path", "a", note="done")
    assert moved["ok"] is True and moved["current"] == "b"


def test_resume_lifts_user_block_before_stage_completion(tmp_path):
    """A user block at the start stage is not a kernel no-transition block."""
    root = str(tmp_path)
    engine.create(root, _branch_only_spec())
    assert engine.block(root, "blocked-path", "waiting on access")["ok"] is True
    got = engine.resume(root, "blocked-path")
    assert got["ok"] is True and got["status"] == "active"
    assert got["current"] == "a"


def test_advisory_kernel_block_names_flag_fix_not_resume(tmp_path):
    root = str(tmp_path)
    engine.create(root, _branch_only_spec())
    engine.complete(root, "blocked-path", "a", note="done")
    line = advisory.peek(root)
    assert "no transition matches" in line
    assert "declared branch flags: go" in line
    assert "to lift it" not in line


def test_complete_refuses_kernel_blocked_run_with_flag_fix_not_resume(tmp_path):
    """A retried completion must not send the operator to a refusing resume (E-550)."""
    root = str(tmp_path)
    engine.create(root, _branch_only_spec())
    first = engine.complete(root, "blocked-path", "a", note="done")
    assert first["ok"] is True and first["status"] == "blocked"
    state_path = tmp_path / ".metodoloji" / "workflow" / "blocked-path.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    got = engine.complete(root, "blocked-path", "a", note="again")
    assert got["ok"] is False
    assert "blocked by the kernel" in got["error"]
    assert "no 'next' edge" in got["error"]
    assert "declared branch flags: go" in got["error"]
    assert "resume it with" not in got["error"]
    assert "`" not in got["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    blocked = engine.complete(root, "blocked-path", "a", note="force",
                              force=True)
    assert blocked["ok"] is False
    assert "blocked by the kernel" in blocked["error"]
    assert state_path.read_bytes() == before_state
    assert engine.flag(root, "blocked-path", "go", "true")["ok"] is True
    assert engine.resume(root, "blocked-path")["ok"] is True
    moved = engine.complete(root, "blocked-path", "a", note="done")
    assert moved["ok"] is True and moved["current"] == "b"


def test_complete_still_names_runnable_resume_for_user_block(tmp_path):
    root = str(tmp_path)
    engine.create(root, _branch_only_spec())
    engine.block(root, "blocked-path", "waiting on access")
    got = engine.complete(root, "blocked-path", "a", note="done")
    assert got["ok"] is False
    assert "resume it with" in got["error"]
    assert "resume --slug blocked-path" in got["error"]
    assert "blocked by the kernel" not in got["error"]
    assert engine.resume(root, "blocked-path")["ok"] is True
    assert engine.complete(root, "blocked-path", "a", note="done")["ok"] is True


def test_flag_refuses_keys_no_conditional_edge_reads(tmp_path):
    """A typo flag reported ok while steering no branch (E-548)."""
    root = str(tmp_path)
    engine.create(root, _spec())
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    got = engine.flag(root, "demo", "regressed", "true")
    assert got["ok"] is False
    assert "regressed" in got["error"] and "redo" in got["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.status(root, "demo")["flags"] == {}


def test_create_refuses_undeclared_flags_before_writing(tmp_path):
    root = str(tmp_path)
    got = engine.create(root, _spec(), slug="demo",
                        flags={"regressed": "true"})
    assert got["ok"] is False
    assert "regressed" in got["error"] and "redo" in got["error"]
    assert store_mod.list_slugs(root) == []
    assert not (tmp_path / ".metodoloji" / "workflow" / "specs").exists()


def test_flag_refuses_any_key_when_spec_has_no_branch_flags(tmp_path):
    spec = {
        "id": "linear", "title": "linear", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    assert engine.create(root, spec)["ok"]
    got = engine.flag(root, "linear", "anything", "true")
    assert got["ok"] is False and "no branch flags" in got["error"]
    assert "read by no transition" in got["error"]


def test_flag_and_create_refuse_values_no_condition_matches(tmp_path):
    """A value no condition compares against steers nothing (E-577)."""
    root = str(tmp_path)
    got = engine.create(root, _spec(), slug="demo",
                        flags={"redo": "yes"})
    assert got["ok"] is False
    assert ("workflow 'demo' has no conditional edge matching flag 'redo' "
            "value 'yes' — declared values: 'true'") in got["error"]
    assert not (tmp_path / ".metodoloji" / "workflow").exists()
    assert engine.create(root, _spec(), slug="demo",
                         flags={"redo": " true "})["ok"] is True
    state_path = tmp_path / ".metodoloji" / "workflow" / "demo.state.json"
    events_path = tmp_path / ".metodoloji" / "workflow" / "events.jsonl"
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    refused = engine.flag(root, "demo", " redo ", " truee ")
    assert refused["ok"] is False
    assert "has no conditional edge matching flag 'redo' value 'truee'" in refused["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.status(root, "demo")["flags"] == {"redo": "true"}
    cleared = engine.flag(root, "demo", "redo", "")
    assert cleared["ok"] is True and cleared["flags"] == {"redo": ""}


def test_flag_values_from_nested_conditions_and_empty_equals(tmp_path):
    spec = {
        "id": "nested-values",
        "title": "Nested values",
        "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done",
                       "when": {"all": [
                           {"key": "tier", "equals": "2"},
                           {"any": [
                               {"key": "state", "equals": "in progress"},
                               {"key": "state", "equals": ""}]}]}},
                      {"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    root = str(tmp_path)
    values = spec_mod.declared_flag_values(spec)
    assert values == {"tier": ["2"], "state": ["", "in progress"]}
    assert engine.create(root, spec, flags={"tier": "1"})["ok"] is False
    created = engine.create(root, spec, flags={"tier": "2",
                                               "state": "in progress"})
    assert created["ok"] is True
    cleared = engine.flag(root, "nested-values", "state", "")
    assert cleared["ok"] is True
    assert cleared["flags"] == {"tier": "2", "state": ""}


def test_flag_value_refusal_precedence_for_missing_and_completed_runs(tmp_path):
    root = str(tmp_path)
    missing = engine.flag(root, "nope", "redo", "yes")
    assert missing["ok"] is False and "no workflow 'nope'" in missing["error"]
    assert engine.create(root, _spec(), slug="demo",
                         flags={"redo": "true"})["ok"] is True
    _write(tmp_path / "log.md", "A1\n")
    assert engine.complete(root, "demo", "a")["ok"] is True
    assert engine.complete(root, "demo", "b", note="ok")["status"] == "active"
    assert engine.complete(root, "demo", "c", note="ok")["status"] == "completed"
    late = engine.flag(root, "demo", "redo", "yes")
    assert late["ok"] is False and "is completed" in late["error"]
    assert "no conditional edge matching" not in late["error"]


def test_story_run_identity_is_canonical_in_state_and_events(tmp_path):
    """One story run keeps one identity across typed spellings."""
    root = str(tmp_path)
    store_mod.write_state(root, "S-001", {"slug": "S-001", "status": "active"})
    store_mod.write_state(root, "S-1", {"slug": "S-001", "status": "active"},
                         allow_overwrite=True)
    state = store_mod.read_state(root, "S-1")
    assert state.get("slug") == "S-1"
    assert len(store_mod.read_events(root, slug="S-001")) == 2
    assert len(store_mod.read_events(root, slug="S-1")) == 2
    assert {e["slug"] for e in store_mod.read_events(root)} == {"S-1"}


def test_validate_non_string_stage_id_is_a_problem_not_a_crash(tmp_path, capsys):
    """A list/object stage id is malformed, never an unhashable TypeError (E-595)."""
    for bad_id in ([], {"x": 1}):
        spec = _spec()
        spec["stages"][0]["id"] = bad_id
        problems = spec_mod.validate(spec)
        assert "stage[0] has a missing/malformed id" in problems
        assert "'start' must name a stage" in " ".join(problems)
        got = engine.create(str(tmp_path), spec, slug="demo")
        assert got["ok"] is False
    spec_path = tmp_path / "bad-id.json"
    spec_path.write_text(json.dumps({**_spec(), "stages": [
        {**_spec()["stages"][0], "id": []}, *_spec()["stages"][1:]]}),
        encoding="utf-8")
    assert wf_cli.main(["validate", "--spec", str(spec_path)]) == 1
    out = capsys.readouterr().out
    assert "missing/malformed id" in out and "Traceback" not in out
    assert not (tmp_path / ".metodoloji").exists()


@pytest.mark.parametrize("bad_next", [True, 1, 1.5])
def test_validate_truthy_non_list_next_is_a_problem_not_a_crash(
        tmp_path, capsys, bad_next):
    """A non-list `next` (true, 1, 1.5) fails shape checks and reachability safely (E-595)."""
    spec = _spec()
    spec["stages"][0]["next"] = bad_next
    problems = spec_mod.validate(spec)
    assert "non-terminal stage 'a' has no 'next' edge" in problems
    assert "stage 'b' is unreachable from start 'a'" in problems
    got = engine.create(str(tmp_path), spec, slug="demo")
    assert got["ok"] is False
    spec_path = tmp_path / "bad-next.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert wf_cli.main(["validate", "--spec", str(spec_path)]) == 1
    out = capsys.readouterr().out
    assert "has no 'next' edge" in out and "Traceback" not in out
    assert not (tmp_path / ".metodoloji").exists()


def test_saved_spec_with_explicit_null_stages_is_unresolvable(tmp_path, capsys):
    """`"stages": null` is malformed shape, never a len(None) traceback (E-596)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    snapshot = Path(store_mod.paths(root)["specs"]) / "demo.json"
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    data["stages"] = None
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    assert engine.next_stage(root, "demo")["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    comp = engine.complete(root, "demo", "a", force=True)
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    assert engine.flag(root, "demo", "k", "v")["ok"] is False
    assert engine.history(root, "demo")["ok"] is True
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        assert wf_cli.main(["--project-root", root, *argv]) in (0, 1)
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        json.loads(captured.out)


def test_saved_spec_null_stages_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(_spec()), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    snapshot = Path(store_mod.paths(root)["specs"]) / "demo.json"
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    data["stages"] = None
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    assert engine.status(root, "demo")["total_stages"] == 4
    # An absent `stages` key stays tolerated for older saved specs.
    snapshot.write_text(json.dumps({"id": "inside", "title": "inside spec"}),
                        encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "inside"


def test_cli_builtin_refuses_an_absolute_path_outside_the_builtin_dir(tmp_path, capsys):
    """`--builtin` names a shipped id, never an absolute spec path (E-597)."""
    outside = tmp_path / "outside"
    outside.mkdir()
    evil = outside / "evil.json"
    evil.write_text(json.dumps(_spec()), encoding="utf-8")
    bare = str(evil.with_suffix(""))
    for argv in (["validate", "--builtin", bare],
                 ["create", "--builtin", bare, "--slug", "evil"]):
        assert wf_cli.main(["--project-root", str(tmp_path), *argv]) == 1
        captured = capsys.readouterr()
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "unknown builtin workflow" in out["error"]
        assert "not a path" in out["error"]
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
    assert not (tmp_path / ".metodoloji").exists()


@pytest.mark.parametrize("bad", [
    "../builtin/methodology-chain", "../seo-visibility", "./methodology-chain",
    "methodology-chain/..", "sub/methodology-chain",
    "..\\builtin\\methodology-chain", "C:\\evil", "methodology-chain.json",
    "..", ".",
])
def test_cli_builtin_refuses_traversal_and_path_spellings(tmp_path, capsys, bad):
    for argv in (["validate", "--builtin", bad],
                 ["create", "--builtin", bad, "--slug", "evil"]):
        assert wf_cli.main(["--project-root", str(tmp_path), *argv]) == 1
        captured = capsys.readouterr()
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "unknown builtin workflow" in out["error"]
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
    assert not (tmp_path / ".metodoloji").exists()


def test_cli_unknown_builtin_names_shipped_ids_without_a_path_leak(tmp_path, capsys):
    assert wf_cli.main(["--project-root", str(tmp_path), "validate",
                        "--builtin", "nope"]) == 1
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["ok"] is False
    assert "unknown builtin workflow 'nope'" in out["error"]
    assert "methodology-chain" in out["error"] and "seo-visibility" in out["error"]
    assert str(_ROOT) not in out["error"]
    assert "Traceback" not in captured.err and "Traceback" not in captured.out
    assert not (tmp_path / ".metodoloji").exists()


@pytest.mark.parametrize("builtin", ["methodology-chain", "seo-visibility"])
def test_cli_valid_builtin_ids_still_validate_and_create(tmp_path, capsys, builtin):
    root = str(tmp_path)
    assert wf_cli.main(["--project-root", root, "validate",
                        "--builtin", builtin]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["id"] == builtin and out["stages"]
    assert wf_cli.main(["--project-root", root, "create",
                        "--builtin", builtin]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["state"]["spec_id"] == builtin
    assert wf_cli.main(["--project-root", root, "status",
                        "--slug", builtin]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["total_stages"] > 1


def test_valid_id_accepts_bare_ids_and_rejects_paths():
    assert spec_mod.valid_id("methodology-chain")
    assert spec_mod.valid_id("seo_visibility.v2")
    for bad in ("", "../x", "/x", "x/y", "x\\y", None, 5, ["x"]):
        assert spec_mod.valid_id(bad) is False


@pytest.mark.parametrize("field", ["id", "stage_id", "start", "edge_to"])
def test_ids_with_a_trailing_newline_are_malformed(field):
    """`$` matched before a trailing newline, so `demo\n` validated (E-598)."""
    spec = _spec()
    if field == "id":
        spec["id"] = "demo\n"
    elif field == "stage_id":
        spec["stages"][0]["id"] = "a\n"
    elif field == "start":
        spec["start"] = "a\n"
    else:
        spec["stages"][0]["next"] = [{"to": "done\n"}]
        spec["stages"][-1]["id"] = "done\n"
    problems = spec_mod.validate(spec)
    assert problems
    assert any(("malformed" in p or "unknown stage" in p or "is not one" in p
                or "unreachable" in p) for p in problems)
    assert spec_mod.valid_id("demo\n") is False
    assert spec_mod.valid_id("methodology-chain\n") is False


def test_ids_with_internal_or_trailing_newline_fail_cli_and_write_nothing(
        tmp_path, capsys):
    for raw_id, stage_id in (("demo\n", "a"), ("demo", "a\n")):
        spec = _spec()
        spec["id"] = raw_id
        spec["stages"][0]["id"] = stage_id
        spec["start"] = stage_id
        path = tmp_path / "newline-id.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        for argv in (["validate", "--spec", str(path)],
                     ["create", "--spec", str(path), "--slug", "nl"]):
            assert wf_cli.main(["--project-root", str(tmp_path), *argv]) == 1
            captured = capsys.readouterr()
            out = json.loads(captured.out)
            assert out["ok"] is False and out["error"]
            assert "Traceback" not in captured.err
            assert "Traceback" not in captured.out
    assert not (tmp_path / ".metodoloji").exists()
    assert wf_cli.main(["--project-root", str(tmp_path), "validate",
                        "--builtin", "methodology-chain\n"]) == 1
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["ok"] is False and "not a path" in out["error"]
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("good_id", [
    "demo", "a1", "my_flow.v2", "story-007", "a-very-long-id-with-dots.and_underscores",
])
def test_strict_id_grammar_still_accepts_bare_ids(good_id):
    assert spec_mod.valid_id(good_id) is True
    spec = _spec()
    spec["id"] = good_id
    assert spec_mod.validate(spec) == []



@pytest.mark.parametrize("evidence", [
    {"kind": "artifact", "path": "log.md", "contains": [""]},
    {"kind": "artifact", "path": "log.md", "contains": ["", "OK"]},
    {"kind": "artifact", "path": "log.md", "contains": ["X", "X"], "min": 2},
    {"kind": "artifact", "path": "log.md",
     "contains": [f"T{i}" for i in range(33)]},
    {"kind": "artifact", "path": "log.md", "min": 2},
    {"kind": "artifact", "path": "log.md", "contains": [], "min": 2},
    {"kind": "artifact", "path": "log.md", "min": 0},
    {"kind": "artifact", "path": 5, "contains": ["OK"]},
    {"kind": "artifact", "path": "", "contains": ["OK"]},
    {"kind": "artifact", "path": "   ", "contains": ["OK"]},
])
def test_load_spec_malformed_artifact_predicate_is_unresolvable(tmp_path, evidence):
    """A saved snapshot cannot bypass authored artifact predicate rules (E-599)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [{"id": "a", "title": "A", "evidence": evidence,
                    "next": [{"to": "end"}]}],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_still_accepts_valid_artifact_predicate_boundaries(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    tokens = [f"T{i}" for i in range(32)]
    for evidence in (
        {"kind": "artifact", "path": "log.md", "contains": tokens},
        {"kind": "artifact", "path": "log.md", "contains": [" ", "OK"]},
        {"kind": "artifact", "path": "log.md",
         "contains": ["A", "B"], "min": 2},
        {"kind": "artifact", "path": "log.md", "contains": []},
    ):
        payload = {
            "id": "x", "title": "X", "start": "a",
            "stages": [{"id": "a", "title": "A", "evidence": evidence,
                        "next": [{"to": "end"}]}],
        }
        (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
        assert store_mod.load_spec(root, "x")["id"] == "x", evidence


@pytest.mark.parametrize("evidence", [
    {"kind": "artifact", "path": "log.md", "contains": [""]},
    {"kind": "artifact", "path": "log.md", "contains": ["X", "X"], "min": 2},
    {"kind": "artifact", "path": "log.md", "min": 2},
])
def test_saved_artifact_predicate_poison_is_refused_not_counted(
        tmp_path, capsys, evidence):
    """complete no longer accepts a file via a malformed saved predicate (E-599)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["REAL"], "min": 1},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    # "nonempty" has no REAL token; the poisoned predicate would have passed it.
    (tmp_path / "log.md").write_text("nonempty", encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["evidence"] = evidence
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    before = state_path.read_bytes()
    events_path = Path(store_mod.paths(root)["events"])
    events_before = events_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a")
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before
    assert events_path.read_bytes() == events_before
    flg = engine.flag(root, "demo", "k", "v")
    assert flg["ok"] is False and "spec for 'demo' is missing" in flg["error"]
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False


def test_poisoned_artifact_snapshot_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["REAL"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(spec), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["evidence"]["contains"] = [""]
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    (tmp_path / "log.md").write_text("REAL", encoding="utf-8")
    out = engine.complete(root, "demo", "a")
    assert out["ok"] is True and out["status"] == "completed"
    fallback.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}



@pytest.mark.parametrize("next_edges", [
    [{"to": "ghost"}],
    [{"to": "end"}, {"to": "ghost"}],
    [{"to": ""}],
    [{"to": "   "}],
    [{"to": ["done"]}],
    [{"to": {"id": "done"}}],
    [{"to": 5}],
    [{"to": None}],
    [{"when": {"key": "go", "equals": "yes"}}],
])
def test_load_spec_edge_target_unknown_or_malformed_is_unresolvable(
        tmp_path, next_edges):
    """A saved spec edge must target a declared stage or `end` (E-600)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [{"id": "a", "title": "A", "evidence": {"kind": "note"},
                    "next": next_edges}],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_accepts_declared_end_and_forward_edge_targets(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b", "when": {"key": "go", "equals": "yes"}},
                      {"to": "done"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x")["id"] == "x"


@pytest.mark.parametrize("to", ["ghost", "", ["done"], 5, None])
def test_saved_unknown_edge_target_never_advances_into_ghost(
        tmp_path, capsys, to):
    """complete refused instead of setting current to an undeclared stage (E-600)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    edge = {"to": to}
    if to is None:
        edge = {}
    poisoned["stages"][0]["next"] = [edge]
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", note="ok")
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    flg = engine.flag(root, "demo", "go", "yes")
    assert flg["ok"] is False and "spec for 'demo' is missing" in flg["error"]
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False


def test_saved_unknown_edge_target_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(spec), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][0]["next"] = [{"to": "ghost"}]
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    out = engine.complete(root, "demo", "a", note="ok")
    assert out["ok"] is True and out["status"] == "completed"
    fallback.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}



@pytest.mark.parametrize("bad_stage", [
    {"title": "Missing", "evidence": {"kind": "note"}},
    {"id": None, "title": "Null", "evidence": {"kind": "note"}},
    {"id": "", "title": "Empty", "evidence": {"kind": "note"}},
    {"id": "   ", "title": "Spaces", "evidence": {"kind": "note"}},
    {"id": "A", "title": "Upper", "evidence": {"kind": "note"}},
    {"id": "a b", "title": "Space", "evidence": {"kind": "note"}},
    {"id": "a\n", "title": "Newline", "evidence": {"kind": "note"}},
    {"id": "a/b", "title": "Slash", "evidence": {"kind": "note"}},
    {"id": "end", "title": "Reserved", "evidence": {"kind": "note"}},
    {"id": ["a"], "title": "List", "evidence": {"kind": "note"}},
    {"id": {"id": "a"}, "title": "Object", "evidence": {"kind": "note"}},
    {"id": 5, "title": "Number", "evidence": {"kind": "note"}},
])
def test_load_spec_malformed_or_reserved_stage_id_is_unresolvable(
        tmp_path, bad_stage):
    """A saved spec stage id must be a valid bare id other than `end` (E-601)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
            {"title": "Bad", "evidence": {"kind": "note"},
             "next": [{"to": "end"}], **bad_stage},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_duplicate_stage_id_is_unresolvable(tmp_path):
    """Duplicate stage ids made stage_by_id pick an arbitrary definition (E-601)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
            {"id": "a", "title": "A2", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_accepts_unique_bare_stage_ids(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b.v2"}]},
            {"id": "b.v2", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done_2"}]},
            {"id": "done_2", "title": "Done", "terminal": True},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x")["id"] == "x"


def test_saved_reserved_end_stage_cannot_finish_run_early(tmp_path, capsys):
    """A saved stage named `end` must not act as the sentinel and skip evidence (E-601)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "artifact", "path": "log.md",
                          "contains": ["REAL"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    (tmp_path / "log.md").write_text("REAL", encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"] = [
        {"id": "a", "title": "A",
         "evidence": {"kind": "artifact", "path": "log.md",
                      "contains": ["REAL"]},
         "next": [{"to": "end"}]},
        {"id": "end", "title": "Reserved",
         "evidence": {"kind": "artifact", "path": "must.md",
                      "contains": ["PROOF"]},
         "next": [{"to": "done"}]},
        {"id": "done", "title": "Done", "terminal": True},
    ]
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", note="ok")
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.flag(root, "demo", "k", "v")["ok"] is False
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False
    copy.write_text(json.dumps(spec), encoding="utf-8")
    done = engine.complete(root, "demo", "a", note="ok")
    assert done["ok"] is True and done["status"] == "completed"


def test_poisoned_stage_id_snapshot_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(spec), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"].insert(1, {
        "id": "end", "title": "Reserved", "evidence": {"kind": "note"},
        "next": [{"to": "done"}]})
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    out = engine.complete(root, "demo", "a", note="ok")
    assert out["ok"] is True and out["status"] == "completed"
    fallback.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}



@pytest.mark.parametrize("requires", [
    [5],
    [None],
    [["a"]],
    [{"id": "a"}],
    [""],
    ["ghost"],
    ["b"],
    ["done"],
])
def test_load_spec_malformed_or_impossible_requires_is_unresolvable(
        tmp_path, requires):
    """A saved requires entry must be a known non-terminal, other stage (E-602)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": requires, "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_requires_cycle_is_unresolvable(tmp_path):
    """A saved requires cycle deadlocks every member (E-602)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "requires": ["b"], "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_accepts_valid_requires_boundaries(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    for requires in (None, [], ["a"]):
        payload = {
            "id": "x", "title": "X", "start": "a",
            "stages": [
                {"id": "a", "title": "A", "evidence": {"kind": "note"},
                 "next": [{"to": "b"}]},
                {"id": "b", "title": "B", "evidence": {"kind": "note"},
                 "requires": requires, "next": [{"to": "done"}]},
                {"id": "done", "title": "Done", "terminal": True},
            ],
        }
        (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
        assert store_mod.load_spec(root, "x")["id"] == "x", requires


@pytest.mark.parametrize("requires", [
    ["ghost"], ["b"], [5], [["a"]], [""], ["done"],
])
def test_saved_impossible_requires_wedges_no_run(tmp_path, capsys, requires):
    """complete refused instead of wedging the run on impossible requires (E-602)."""
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][1]["requires"] = requires
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", note="ok")
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.flag(root, "demo", "k", "v")["ok"] is False
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False
    copy.write_text(json.dumps(spec), encoding="utf-8")
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is True and second["status"] == "completed"


def test_poisoned_requires_snapshot_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    spec = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, spec, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(spec), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    poisoned = json.loads(json.dumps(spec))
    poisoned["stages"][1]["requires"] = ["ghost"]
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is True and second["status"] == "completed"
    fallback.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}



@pytest.mark.parametrize("payload", [
    {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["c"], "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    },
    {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "requires": ["b"], "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    },
    {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True,
             "requires": ["c"]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "end"}]},
        ],
    },
])
def test_load_spec_requires_reachability_deadlock_is_unresolvable(tmp_path, payload):
    """Authored validation refuses requires deadlocks the saved copy bypassed (E-603)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_accepts_terminal_with_evidence_requiring_earlier_stage(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True,
             "evidence": {"kind": "note"}, "requires": ["a"]},
        ],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x")["id"] == "x"


def test_saved_requires_reachability_deadlock_refused_not_wedged(tmp_path, capsys):
    """complete refused instead of advancing into a deadlocked stage (E-603)."""
    root = str(tmp_path)
    valid = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, valid, slug="demo")["ok"] is True
    deadlocked = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["c"], "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(json.dumps(deadlocked), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["stage"] is None and st["total_stages"] == 0
    nxt = engine.next_stage(root, "demo")
    assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked"
    assert engine.list_runs(root)["ok"] is True
    assert engine.history(root, "demo")["ok"] is True
    comp = engine.complete(root, "demo", "a", note="ok")
    assert comp["ok"] is False and "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False and "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    assert engine.flag(root, "demo", "k", "v")["ok"] is False
    assert "WORKFLOW 'demo' is active" in advisory.peek(root)
    for argv in (["status", "--slug", "demo"], ["next", "--slug", "demo"],
                 ["list"], ["complete", "--slug", "demo", "--stage", "a"]):
        rc = wf_cli.main(["--project-root", root, *argv])
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err and "Traceback" not in captured.out
        data = json.loads(captured.out)
        if argv[0] in ("status", "next", "list"):
            assert rc == 0 and data["ok"] is True
        else:
            assert rc == 1 and data["ok"] is False
    copy.write_text(json.dumps(valid), encoding="utf-8")
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is True and second["status"] == "completed"


def test_poisoned_requires_reachability_snapshot_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    valid = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, valid, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(valid), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    deadlocked = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["c"], "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(json.dumps(deadlocked), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is True and second["status"] == "completed"
    fallback.write_text(json.dumps(deadlocked), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}


@pytest.mark.parametrize("completed", [
    ["a", "a"],
    ["a", "b", "a"],
    ["a", "b", "b"],
    ["a", "a", "a", "b"],
])
def test_duplicate_completed_entries_are_corrupt_not_progress(tmp_path, completed):
    """A state listing a stage twice is corrupt, never double-counted progress (E-604)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = completed
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a"),
                engine.complete(root, "bad", "a", force=True)):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert "WORKFLOW 'bad'" not in advisory.peek(root)
    assert path.read_bytes() == before


@pytest.mark.parametrize("completed", [[], ["a"], ["a", "b"]])
def test_unique_completed_entries_stay_valid(tmp_path, completed):
    """Unique completed lists remain readable and writable (E-604)."""
    root = str(tmp_path)
    store_mod.write_state(root, "ok", {"slug": "ok", "status": "active",
                                       "completed": completed})
    loaded = store_mod.read_state(root, "ok")
    assert loaded.get("completed") == completed
    assert engine.state_is_corrupt(root, "ok") is False


def test_complete_never_records_a_stage_twice(tmp_path):
    """Normal completion cannot create a duplicate completed entry (E-604)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="flow")["ok"] is True
    (Path(root) / "log.md").write_text("A1", encoding="utf-8")
    first = engine.complete(root, "flow", "a", note="ok")
    assert first["ok"] is True and first["completed"] == ["a"]
    again = engine.complete(root, "flow", "a", note="again")
    assert again["ok"] is False and "not the current stage" in again["error"]
    state = store_mod.read_state(root, "flow")
    assert state["completed"] == ["a"]
    second = engine.complete(root, "flow", "b", note="ok")
    assert second["ok"] is True
    assert store_mod.read_state(root, "flow")["completed"] == ["a", "b", "done"]


def test_cli_status_on_duplicate_completed_exits_one_naming_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a", "a"]
    path.write_text(json.dumps(data), encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "bad"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False and "corrupt" in out["error"]
    assert "bad.state.json" in out["error"]


def test_store_write_state_refuses_duplicate_completed(tmp_path):
    root = str(tmp_path)
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "fresh", {"slug": "fresh",
                                              "status": "active",
                                              "completed": ["a", "a"]})
    assert "'completed' must not repeat stage ids" in str(excinfo.value)
    assert not Path(store_mod.state_path(root, "fresh")).exists()
    assert engine.create(root, _spec(), slug="alpha")["ok"] is True
    path = Path(store_mod.state_path(root, "alpha"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a", "b", "a"]
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "alpha", {"slug": "alpha"})
    assert "corrupt" in str(excinfo.value)
    assert path.read_bytes() == before


def test_create_refuses_duplicate_completed_even_with_force(tmp_path):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="alpha")["ok"] is True
    path = Path(store_mod.state_path(root, "alpha"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a", "a"]
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    spec_snapshot = Path(store_mod.paths(root)["specs"]) / "alpha.json"
    before_spec = spec_snapshot.read_bytes()
    for force in (False, True):
        out = engine.create(root, _spec(), slug="alpha", force=force)
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "alpha.state.json" in out["error"], out
        assert path.read_bytes() == before
        assert spec_snapshot.read_bytes() == before_spec



@pytest.mark.parametrize("marker", [
    "missing", None, "", " a ", 5, ["a"], "ghost", "end", "terminal-end",
])
def test_load_spec_missing_or_malformed_start_is_unresolvable(tmp_path, marker):
    """A saved spec must name a declared start stage (E-605)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    if marker == "missing":
        payload.pop("start")
    elif marker == "terminal-end":
        payload["start"] = "done"
    else:
        payload["start"] = marker
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_accepts_ordinary_and_terminal_with_evidence_start(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    for payload in (
        {
            "id": "x", "title": "X", "start": "a",
            "stages": [
                {"id": "a", "title": "A", "evidence": {"kind": "note"},
                 "next": [{"to": "done"}]},
                {"id": "done", "title": "Done", "terminal": True},
            ],
        },
        {
            "id": "x", "title": "X", "start": "solo",
            "stages": [
                {"id": "solo", "title": "Solo", "terminal": True,
                 "evidence": {"kind": "note"}},
            ],
        },
    ):
        (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
        assert store_mod.load_spec(root, "x")["id"] == "x", payload


@pytest.mark.parametrize("kind", [
    "deadlock-missing", "deadlock-unknown",
    "start-requires-missing", "start-requires-unknown",
])
def test_malformed_saved_start_does_not_bypass_reachability_guards(tmp_path, kind):
    """Deleting or corrupting start cannot disable the saved deadlock guards (E-605)."""
    root = str(tmp_path)
    valid = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, valid, slug="demo")["ok"] is True
    if kind.startswith("deadlock"):
        poisoned = {
            "id": "demo", "title": "Demo", "start": "a",
            "stages": [
                {"id": "a", "title": "A", "evidence": {"kind": "note"},
                 "next": [{"to": "b"}]},
                {"id": "b", "title": "B", "evidence": {"kind": "note"},
                 "requires": ["c"], "next": [{"to": "c"}]},
                {"id": "c", "title": "C", "evidence": {"kind": "note"},
                 "next": [{"to": "done"}]},
                {"id": "done", "title": "Done", "terminal": True},
            ],
        }
    else:
        poisoned = {
            "id": "demo", "title": "Demo", "start": "a",
            "stages": [
                {"id": "a", "title": "A", "evidence": {"kind": "note"},
                 "requires": ["b"], "next": [{"to": "b"}]},
                {"id": "b", "title": "B", "evidence": {"kind": "note"},
                 "next": [{"to": "done"}]},
                {"id": "done", "title": "Done", "terminal": True},
            ],
        }
    if kind.endswith("missing"):
        poisoned.pop("start")
    else:
        poisoned["start"] = "ghost"
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    assert store_mod.load_spec(root, "demo") == {}
    comp = engine.complete(root, "demo", "a", note="ok")
    assert comp["ok"] is False
    assert "spec for 'demo' is missing" in comp["error"]
    forced = engine.complete(root, "demo", "a", force=True)
    assert forced["ok"] is False
    assert "spec for 'demo' is missing" in forced["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    copy.write_text(json.dumps(valid), encoding="utf-8")
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is True and second["status"] == "completed"


def test_cli_surfaces_missing_spec_for_malformed_start(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    snapshot = Path(store_mod.paths(root)["specs"]) / "demo.json"
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    payload.pop("start")
    snapshot.write_text(json.dumps(payload), encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "demo"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] is True
    assert out["stage"] is None and out["total_stages"] == 0
    rc = wf_cli.main(["--project-root", root, "complete", "--slug", "demo",
                      "--stage", "a", "--note", "ok"])
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert rc == 1 and data["ok"] is False
    assert "spec for 'demo' is missing" in data["error"]
    assert "Traceback" not in captured.err and "Traceback" not in captured.out


def test_poisoned_start_snapshot_falls_back_to_valid_spec_file(tmp_path):
    root = str(tmp_path)
    valid = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, valid, slug="demo")["ok"] is True
    state_path = Path(store_mod.state_path(root, "demo"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(valid), encoding="utf-8")
    state["spec_file"] = str(fallback)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    poisoned = {
        "id": "demo", "title": "Demo",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "b"}]},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["c"], "next": [{"to": "c"}]},
            {"id": "c", "title": "C", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo")["id"] == "demo"
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["current"] == "b"
    fallback.write_text(json.dumps(poisoned), encoding="utf-8")
    assert store_mod.load_spec(root, "demo") == {}
    second = engine.complete(root, "demo", "b", note="ok")
    assert second["ok"] is False
    assert "spec for 'demo' is missing" in second["error"]



@pytest.mark.parametrize("label,mutate", [
    ("terminal-string", lambda sp: sp["stages"][1].__setitem__("terminal", "yes")),
    ("terminal-int", lambda sp: sp["stages"][1].__setitem__("terminal", 1)),
    ("terminal-zero", lambda sp: sp["stages"][1].__setitem__("terminal", 0)),
    ("terminal-null", lambda sp: sp["stages"][1].__setitem__("terminal", None)),
    ("terminal-list", lambda sp: sp["stages"][1].__setitem__("terminal", [])),
    ("terminal-with-next", lambda sp: sp["stages"][1].__setitem__(
        "next", [{"to": "a"}])),
    ("nonterm-no-next", lambda sp: sp["stages"][0].pop("next")),
    ("nonterm-empty-next", lambda sp: sp["stages"][0].__setitem__("next", [])),
    ("nonterm-null-next", lambda sp: sp["stages"][0].__setitem__("next", None)),
    ("nonterm-no-evidence", lambda sp: sp["stages"][0].pop("evidence")),
    ("evidence-kind-int", lambda sp: sp["stages"][0]["evidence"].__setitem__(
        "kind", 5)),
    ("evidence-kind-unknown", lambda sp: sp["stages"][0]["evidence"].__setitem__(
        "kind", "weird")),
    ("evidence-kind-missing", lambda sp: sp["stages"][0].__setitem__(
        "evidence", {})),
    ("terminal-evidence-kind", lambda sp: sp["stages"][1].__setitem__(
        "evidence", {"kind": 5})),
])
def test_load_spec_malformed_stage_structure_is_unresolvable(tmp_path, label, mutate):
    """A saved spec must keep authored stage structure (E-606)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    mutate(payload)
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}, label


def test_load_spec_accepts_valid_stage_structure_boundaries(tmp_path):
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    for terminal_stage in (
        {"id": "done", "title": "Done", "terminal": True},
        {"id": "done", "title": "Done", "terminal": True, "next": []},
        {"id": "done", "title": "Done", "terminal": True, "next": None},
        {"id": "done", "title": "Done", "terminal": True,
         "evidence": {"kind": "note"}},
        {"id": "done", "title": "Done", "terminal": False,
         "evidence": {"kind": "note"}, "next": [{"to": "end"}]},
    ):
        payload = {
            "id": "x", "title": "X", "start": "a",
            "stages": [
                {"id": "a", "title": "A", "evidence": {"kind": "note"},
                 "next": [{"to": "done"}]},
                terminal_stage,
            ],
        }
        (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
        assert store_mod.load_spec(root, "x")["id"] == "x", terminal_stage


@pytest.mark.parametrize("kind", [
    "terminal-string", "nonterm-no-next", "nonterm-no-evidence",
    "terminal-evidence-kind",
])
def test_malformed_saved_stage_structure_refuses_complete_without_writes(tmp_path, kind):
    """Malformed saved stage structure cannot wedge or crash complete (E-606)."""
    root = str(tmp_path)
    valid = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, valid, slug="demo")["ok"] is True
    poisoned = json.loads(json.dumps(valid))
    if kind == "terminal-string":
        poisoned["stages"][1]["terminal"] = "yes"
    elif kind == "nonterm-no-next":
        poisoned["stages"][0].pop("next")
    elif kind == "nonterm-no-evidence":
        poisoned["stages"][0].pop("evidence")
    else:
        poisoned["stages"][1]["evidence"] = {"kind": "weird"}
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    copy.write_text(json.dumps(poisoned), encoding="utf-8")
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    before_state = state_path.read_bytes()
    before_events = events_path.read_bytes()
    assert store_mod.load_spec(root, "demo") == {}
    for force in (False, True):
        result = engine.complete(root, "demo", "a", note="ok", force=force)
        assert result["ok"] is False
        assert "spec for 'demo' is missing" in result["error"]
    assert state_path.read_bytes() == before_state
    assert events_path.read_bytes() == before_events
    copy.write_text(json.dumps(valid), encoding="utf-8")
    first = engine.complete(root, "demo", "a", note="ok")
    assert first["ok"] is True and first["status"] == "completed"



@pytest.mark.parametrize("completed", [
    [""], ["a", ""], ["end"], ["a", "end"], [" "], [" a"], ["a "],
    ["a\n"], ["A"], ["a/b"], ["a b"],
])
def test_non_bare_completed_entries_are_corrupt_not_progress(tmp_path, completed):
    """A state listing a non-bare or `end` completed id is corrupt (E-607)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = completed
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a"),
                engine.complete(root, "bad", "a", force=True)):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert "WORKFLOW 'bad'" not in advisory.peek(root)
    assert path.read_bytes() == before


@pytest.mark.parametrize("completed", [[], ["a"], ["a", "b"], ["done"]])
def test_bare_completed_entries_stay_valid(tmp_path, completed):
    """Bare unique completed stage ids remain readable and writable (E-607)."""
    root = str(tmp_path)
    store_mod.write_state(root, "ok", {"slug": "ok", "status": "active",
                                       "completed": completed})
    loaded = store_mod.read_state(root, "ok")
    assert loaded.get("completed") == completed
    assert engine.state_is_corrupt(root, "ok") is False


def test_complete_never_records_a_non_bare_completed_id(tmp_path):
    """Normal completion only records declared bare stage ids (E-607)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="flow")["ok"] is True
    (Path(root) / "log.md").write_text("A1", encoding="utf-8")
    first = engine.complete(root, "flow", "a", note="ok")
    assert first["ok"] is True and first["completed"] == ["a"]
    second = engine.complete(root, "flow", "b", note="ok")
    assert second["ok"] is True
    state = store_mod.read_state(root, "flow")
    assert state["completed"] == ["a", "b", "done"]
    assert all(spec_mod.valid_id(s) and s != "end" for s in state["completed"])
    assert engine.state_is_corrupt(root, "flow") is False


def test_cli_status_on_non_bare_completed_exits_one_naming_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["a", ""]
    path.write_text(json.dumps(data), encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "bad"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False and "corrupt" in out["error"]
    assert "bad.state.json" in out["error"]


def test_store_write_state_refuses_non_bare_completed(tmp_path):
    root = str(tmp_path)
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "fresh", {"slug": "fresh",
                                              "status": "active",
                                              "completed": ["a", ""]})
    assert "'completed' must contain bare stage ids" in str(excinfo.value)
    assert not Path(store_mod.state_path(root, "fresh")).exists()
    assert engine.create(root, _spec(), slug="alpha")["ok"] is True
    path = Path(store_mod.state_path(root, "alpha"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["completed"] = ["end"]
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "alpha", {"slug": "alpha"})
    assert "corrupt" in str(excinfo.value)
    assert path.read_bytes() == before


_COMMAND_POISON_EVIDENCE = [
    {"kind": "command"},
    {"kind": "command", "argv": []},
    {"kind": "command", "argv": ""},
    {"kind": "command", "argv": ["true", 1]},
    {"kind": "command", "argv": [""]},
    {"kind": "command", "argv": ["true", ""]},
    {"kind": "command", "argv": ["  "]},
    {"kind": "command", "argv": ["\t", "arg"]},
    {"kind": "command", "argv": ["true"], "timeout": 0},
    {"kind": "command", "argv": ["true"], "timeout": -1},
]


@pytest.mark.parametrize("evidence", _COMMAND_POISON_EVIDENCE)
def test_load_spec_malformed_command_predicate_is_unresolvable(tmp_path, evidence):
    """A saved snapshot cannot bypass authored command predicate rules (E-608)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": "x", "title": "X", "start": "a",
        "stages": [{"id": "a", "title": "A", "evidence": evidence,
                    "next": [{"to": "end"}]}],
    }
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


def test_load_spec_still_accepts_valid_command_predicate_boundaries(tmp_path):
    """Valid command predicates, including later whitespace args, still load (E-608)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    for evidence in (
        {"kind": "command", "argv": ["true"]},
        {"kind": "command", "argv": ["true"], "timeout": 1},
        {"kind": "command", "argv": ["echo", "  "]},
        {"kind": "command", "argv": ["true"], "rc": 0, "timeout": 30,
         "retry_delay": 0},
    ):
        payload = {
            "id": "x", "title": "X", "start": "a",
            "stages": [{"id": "a", "title": "A", "evidence": evidence,
                        "next": [{"to": "end"}]}],
        }
        (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
        assert store_mod.load_spec(root, "x")["id"] == "x", evidence


def test_malformed_saved_command_predicate_refuses_complete_without_writes(tmp_path, capsys):
    """A poisoned command snapshot degrades to missing spec and never wedges or writes (E-608)."""
    root = str(tmp_path)
    base = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A",
             "evidence": {"kind": "command", "argv": ["true"]},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, base, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    for evidence in _COMMAND_POISON_EVIDENCE:
        poisoned = json.loads(json.dumps(base))
        poisoned["stages"][0]["evidence"] = evidence
        copy.write_text(json.dumps(poisoned), encoding="utf-8")
        before_state = state_path.read_bytes()
        before_events = events_path.read_bytes()
        st = engine.status(root, "demo")
        assert st["ok"] is True and st["stage"] is None, evidence
        assert st["total_stages"] == 0, evidence
        nxt = engine.next_stage(root, "demo")
        assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked", evidence
        assert engine.list_runs(root)["ok"] is True
        assert engine.history(root, "demo")["ok"] is True
        comp = engine.complete(root, "demo", "a", force=True)
        assert comp["ok"] is False, evidence
        assert "spec for 'demo' is missing" in comp["error"], evidence
        assert state_path.read_bytes() == before_state
        assert events_path.read_bytes() == before_events
    copy.write_text(json.dumps(base), encoding="utf-8")
    done = engine.complete(root, "demo", "a")
    assert done["ok"] is True and done["status"] == "completed"


@pytest.mark.parametrize("current", [
    "", " ", " a", "a ", "a\n", "A", "a/b", "a b", "end", "\t",
])
def test_non_bare_current_is_corrupt_not_a_wedged_run(tmp_path, current):
    """A state whose current stage is non-bare or `end` is corrupt (E-609)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["current"] = current
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "bad") is True
    assert store_mod.read_state(root, "bad") == {}
    runs = {r["slug"]: r for r in engine.list_runs(root)["runs"]}
    assert runs["bad"].get("corrupt") is True
    for out in (engine.status(root, "bad"),
                engine.next_stage(root, "bad"),
                engine.history(root, "bad"),
                engine.flag(root, "bad", "k", "v"),
                engine.block(root, "bad", "why"),
                engine.resume(root, "bad"),
                engine.complete(root, "bad", "a", note="ok"),
                engine.complete(root, "bad", "a", force=True)):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "bad.state.json" in out["error"], out
        assert "no workflow" not in out["error"], out
    assert "WORKFLOW 'bad'" not in advisory.peek(root)
    assert path.read_bytes() == before


@pytest.mark.parametrize("current", [None, "a", "b", "c", "done"])
def test_bare_or_null_current_stays_valid(tmp_path, current):
    """Bare stage ids and null remain readable and writable as current (E-609)."""
    root = str(tmp_path)
    store_mod.write_state(root, "ok", {"slug": "ok", "status": "active",
                                       "current": current})
    loaded = store_mod.read_state(root, "ok")
    assert loaded.get("current") == current
    assert engine.state_is_corrupt(root, "ok") is False


def test_normal_completion_only_records_bare_or_null_current(tmp_path):
    """Normal create/advance records declared bare stage ids and null at the end (E-609)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="flow")["ok"] is True
    (Path(root) / "log.md").write_text("A1", encoding="utf-8")
    state = store_mod.read_state(root, "flow")
    assert state["current"] == "a"
    assert engine.complete(root, "flow", "a", note="ok")["ok"] is True
    assert store_mod.read_state(root, "flow")["current"] == "b"
    assert engine.complete(root, "flow", "b", note="ok")["ok"] is True
    final = store_mod.read_state(root, "flow")
    assert final["current"] is None and final["status"] == "completed"
    assert engine.state_is_corrupt(root, "flow") is False


def test_cli_status_on_non_bare_current_exits_one_naming_corrupt(tmp_path, capsys):
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="bad")["ok"] is True
    path = Path(store_mod.state_path(root, "bad"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["current"] = "end"
    path.write_text(json.dumps(data), encoding="utf-8")
    rc = wf_cli.main(["--project-root", root, "status", "--slug", "bad"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False and "corrupt" in out["error"]
    assert "bad.state.json" in out["error"]


def test_store_write_state_refuses_non_bare_current(tmp_path):
    root = str(tmp_path)
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "fresh", {"slug": "fresh",
                                              "status": "active",
                                              "current": "a\n"})
    assert "'current' must be a bare stage id" in str(excinfo.value)
    assert not Path(store_mod.state_path(root, "fresh")).exists()
    assert engine.create(root, _spec(), slug="alpha")["ok"] is True
    path = Path(store_mod.state_path(root, "alpha"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["current"] = ""
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "alpha", {"slug": "alpha"})
    assert "corrupt" in str(excinfo.value)
    assert path.read_bytes() == before


_SHADOWED_EDGE_POISON = (
    [{"to": "b"}, {"to": "done", "when": {"key": "go", "equals": "yes"}}],
    [{"to": "b"}, {"to": "done"}],
    [{"to": "b", "when": {}}, {"to": "done", "when": {"key": "go", "equals": "yes"}}],
    [{"to": "b", "when": {"all": []}}, {"to": "done", "when": {"key": "go", "equals": "yes"}}],
    [{"to": "b", "when": {"key": "go", "equals": "yes"}}, {"to": "b"},
     {"to": "done", "when": {"key": "go", "equals": "no"}}],
    [{"to": "b"}, {"to": "end", "when": {"key": "go", "equals": "yes"}}],
    [{"to": "b"}, {"to": "done", "when": {"all": [{"key": "go", "equals": "yes"}]}}],
)


def _shadowed_edge_payload(edges):
    return {
        "id": "x", "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": edges},
            {"id": "b", "title": "B", "evidence": {"kind": "note"},
             "requires": ["a"], "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


@pytest.mark.parametrize("edges", _SHADOWED_EDGE_POISON)
def test_load_spec_shadowed_edge_is_unresolvable(tmp_path, edges):
    """A saved snapshot cannot bypass authored shadowed-edge rules (E-610)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = _shadowed_edge_payload(edges)
    assert spec_mod.validate(payload), "payload must be invalid when authored"
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}


@pytest.mark.parametrize("edges", [
    [{"to": "done"}],
    [{"to": "b", "when": {"key": "go", "equals": "yes"}}, {"to": "done"}],
    [{"to": "b", "when": {"key": "go", "equals": "yes"}},
     {"to": "b", "when": {"key": "go", "equals": "no"}},
     {"to": "done"}],
    [{"to": "done", "when": {"all": [{"key": "go", "equals": "yes"}]}}],
])
def test_load_spec_still_accepts_valid_edge_ordering(tmp_path, edges):
    """Valid unconditional-last and conditional-only edge lists still load (E-610)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = _shadowed_edge_payload(edges)
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    loaded = store_mod.load_spec(root, "x")
    assert loaded.get("id") == "x", edges


def test_saved_shadowed_edge_refuses_complete_without_writes(tmp_path):
    """A shadowed-edge snapshot degrades to missing spec and never wedges or writes (E-610)."""
    root = str(tmp_path)
    base = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, base, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    for edges in _SHADOWED_EDGE_POISON:
        poisoned = _shadowed_edge_payload(edges)
        copy.write_text(json.dumps(poisoned), encoding="utf-8")
        before_state = state_path.read_bytes()
        before_events = events_path.read_bytes()
        st = engine.status(root, "demo")
        assert st["ok"] is True and st["stage"] is None, edges
        assert st["total_stages"] == 0, edges
        nxt = engine.next_stage(root, "demo")
        assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked", edges
        assert engine.list_runs(root)["ok"] is True
        comp = engine.complete(root, "demo", "a", force=True)
        assert comp["ok"] is False, edges
        assert "spec for 'demo' is missing" in comp["error"], edges
        assert state_path.read_bytes() == before_state
        assert events_path.read_bytes() == before_events
    copy.write_text(json.dumps(base), encoding="utf-8")
    done = engine.complete(root, "demo", "a", note="ok")
    assert done["ok"] is True and done["status"] == "completed"


_METADATA_POISON = (
    ("id-missing", lambda p: p.pop("id", None)),
    ("id-int", lambda p: p.__setitem__("id", 5)),
    ("id-empty", lambda p: p.__setitem__("id", "")),
    ("id-upper", lambda p: p.__setitem__("id", "Demo")),
    ("id-path", lambda p: p.__setitem__("id", "../demo")),
    ("title-missing", lambda p: p.pop("title", None)),
    ("title-int", lambda p: p.__setitem__("title", 5)),
    ("title-list", lambda p: p.__setitem__("title", ["Demo"])),
    ("title-blank", lambda p: p.__setitem__("title", "   ")),
    ("intent-list", lambda p: p.__setitem__("intent", ["why"])),
    ("version-zero", lambda p: p.__setitem__("version", 0)),
    ("version-str", lambda p: p.__setitem__("version", "2")),
    ("version-bool", lambda p: p.__setitem__("version", True)),
    ("version-float", lambda p: p.__setitem__("version", 1.5)),
    ("stage-title-missing", lambda p: p["stages"][0].pop("title", None)),
    ("stage-title-int", lambda p: p["stages"][0].__setitem__("title", 5)),
    ("stage-title-blank", lambda p: p["stages"][0].__setitem__("title", "")),
    ("goal-int", lambda p: p["stages"][0].__setitem__("goal", 5)),
    ("goal-list", lambda p: p["stages"][0].__setitem__("goal", ["g"])),
    ("actions-str", lambda p: p["stages"][0].__setitem__("actions", "do it")),
    ("actions-int", lambda p: p["stages"][0].__setitem__("actions", 5)),
    ("actions-int-item", lambda p: p["stages"][0].__setitem__("actions", [5])),
    ("actions-blank-item", lambda p: p["stages"][0].__setitem__("actions", ["ok", "  "])),
)


def _metadata_spec(sid="x"):
    return {
        "id": sid, "title": "X", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }


@pytest.mark.parametrize("name,mutate", _METADATA_POISON, ids=[n for n, _ in _METADATA_POISON])
def test_load_spec_malformed_metadata_is_unresolvable(tmp_path, name, mutate):
    """A saved snapshot cannot bypass authored metadata rules (E-611)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = _metadata_spec()
    mutate(payload)
    assert spec_mod.validate(payload), f"{name} must be invalid when authored"
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x") == {}, name


@pytest.mark.parametrize("mutate", [
    lambda p: None,
    lambda p: p.update({"artifact": "issues.md", "intent": "why", "version": 2}),
    lambda p: p["stages"][0].update({"goal": "g", "actions": ["step one"]}),
    lambda p: p["stages"][0].update({"actions": []}),
    lambda p: p.update({"artifact": None, "intent": None, "version": None}) or
              p["stages"][0].update({"goal": None, "actions": None}),
])
def test_load_spec_still_accepts_valid_metadata_boundaries(tmp_path, mutate):
    """Valid optional metadata and empty actions still load (E-611)."""
    root = str(tmp_path)
    specs = Path(store_mod.paths(root)["specs"])
    specs.mkdir(parents=True, exist_ok=True)
    payload = _metadata_spec()
    mutate(payload)
    assert not spec_mod.validate(payload)
    (specs / "x.json").write_text(json.dumps(payload), encoding="utf-8")
    assert store_mod.load_spec(root, "x")["id"] == "x"


def test_saved_malformed_metadata_refuses_complete_without_writes(tmp_path):
    """A malformed-metadata snapshot degrades to missing spec and never wedges or writes (E-611)."""
    root = str(tmp_path)
    base = {
        "id": "demo", "title": "Demo", "start": "a",
        "stages": [
            {"id": "a", "title": "A", "evidence": {"kind": "note"},
             "next": [{"to": "done"}]},
            {"id": "done", "title": "Done", "terminal": True},
        ],
    }
    assert engine.create(root, base, slug="demo")["ok"] is True
    copy = Path(store_mod.paths(root)["specs"]) / "demo.json"
    state_path = Path(store_mod.state_path(root, "demo"))
    events_path = Path(store_mod.paths(root)["events"])
    for _name, mutate in _METADATA_POISON:
        poisoned = _metadata_spec("demo")
        mutate(poisoned)
        copy.write_text(json.dumps(poisoned), encoding="utf-8")
        before_state = state_path.read_bytes()
        before_events = events_path.read_bytes()
        st = engine.status(root, "demo")
        assert st["ok"] is True and st["stage"] is None, _name
        assert st["total_stages"] == 0, _name
        nxt = engine.next_stage(root, "demo")
        assert nxt["ok"] is True and nxt["after"]["decision"] == "blocked", _name
        assert engine.list_runs(root)["ok"] is True
        comp = engine.complete(root, "demo", "a", force=True)
        assert comp["ok"] is False, _name
        assert "spec for 'demo' is missing" in comp["error"], _name
        assert state_path.read_bytes() == before_state
        assert events_path.read_bytes() == before_events
    copy.write_text(json.dumps(base), encoding="utf-8")
    done = engine.complete(root, "demo", "a", note="ok")
    assert done["ok"] is True and done["status"] == "completed"


_UNKNOWN_STATUS = ("banana", "paused", "running", "", "ACTIVE", " active", "completed\n", "failed")


@pytest.mark.parametrize("status", _UNKNOWN_STATUS)
def test_load_rejects_unknown_state_status(tmp_path, status):
    """A saved state with an invented lifecycle status is corrupt (E-612)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    path = Path(store_mod.state_path(root, "demo"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["status"] = status
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert engine.state_is_corrupt(root, "demo") is True
    for out in (engine.status(root, "demo"),
                engine.next_stage(root, "demo"),
                engine.history(root, "demo"),
                engine.complete(root, "demo", "a", note="ok"),
                engine.flag(root, "demo", "k", "v"),
                engine.block(root, "demo", "why"),
                engine.resume(root, "demo")):
        assert out["ok"] is False, out
        assert "corrupt" in out["error"], out
        assert "demo.state.json" in out["error"], out
    assert path.read_bytes() == before


@pytest.mark.parametrize("status", ["active", "blocked", "completed"])
def test_load_accepts_lifecycle_state_status(tmp_path, status):
    """The three lifecycle statuses remain valid state values (E-612)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    path = Path(store_mod.state_path(root, "demo"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["status"] = status
    path.write_text(json.dumps(data), encoding="utf-8")
    assert engine.state_is_corrupt(root, "demo") is False
    st = engine.status(root, "demo")
    assert st["ok"] is True and st["status"] == status


def test_unknown_state_status_refuses_overwrite_and_preserves_events(tmp_path):
    """create/write_state refuse an unknown-status state and resume never lifts it (E-612)."""
    root = str(tmp_path)
    assert engine.create(root, _spec(), slug="demo")["ok"] is True
    path = Path(store_mod.state_path(root, "demo"))
    events = Path(store_mod.paths(root)["events"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["status"] = "banana"
    path.write_text(json.dumps(data), encoding="utf-8")
    before_state = path.read_bytes()
    before_events = events.read_bytes()
    spec_path = tmp_path / "new.json"
    spec_path.write_text(json.dumps(_spec()), encoding="utf-8")
    for force in (False, True):
        out = engine.create(root, _spec(), slug="demo", force=force)
        assert out["ok"] is False and "corrupt" in out["error"]
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "demo", {"slug": "demo", "status": "active"})
    assert "corrupt" in str(excinfo.value)
    with pytest.raises(store_mod.WorkflowStoreError) as excinfo:
        store_mod.write_state(root, "fresh", {"slug": "fresh", "status": "banana"})
    assert "must be active, blocked or completed" in str(excinfo.value)
    assert path.read_bytes() == before_state
    assert events.read_bytes() == before_events
    assert not Path(store_mod.state_path(root, "fresh")).exists()
