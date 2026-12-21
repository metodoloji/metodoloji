"""E-432: mirror surfaces refused heartbeat and handoff acks.

The bench `scripts/bench/bench_mirror_refusal_ack.py` is the measured
contract; these tests pin the same rule on the live engine.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from modules import blackboard as bb  # noqa: E402
from modules import mirror as mir  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "bb_cli_e432_test", PLUGIN / "hooks" / "scripts" / "blackboard.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _run_cli(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["mirror", *argv])
    return rc, json.loads(buf.getvalue().strip() or "{}")


def test_retired_handoff_channel_refusal_is_surfaced_with_heartbeat_kept(tmp_path):
    root = str(tmp_path)
    bb.retire(root, "HANDOFF.DEV", reason="closed")
    ack = mir.mirror(root, "E-1", "done", to=" DEV ", note="pickup")
    assert ack["ok"] is False
    assert ack["handed_off"] is False and ack["dedup"] is False
    assert ack["key_written"] is True
    assert ack["retired"] is True and ack["channel"] == "handoff.dev"
    assert "retired" in ack["error"]
    assert bb.read_board(root)["keys"]["E-1"]["value"] == "done"
    assert bb.pending_handoffs(root, "dev") == []
    assert not [a for a in bb.read_board(root)["alerts"]
                if a.get("kind") == "handoff"]


def test_refused_write_key_ack_stops_before_handoff(tmp_path, monkeypatch):
    root = str(tmp_path)
    calls = []
    monkeypatch.setattr(bb, "write_key",
                        lambda *a, **k: {"ok": False, "error": "lock timeout"})
    monkeypatch.setattr(bb, "post_handoff",
                        lambda *a, **k: calls.append(a) or {"ok": True})
    ack = mir.mirror(root, "E-2", "done", to="dev", note="pickup")
    assert ack["ok"] is False and ack["key_written"] is False
    assert ack["handed_off"] is False and ack["dedup"] is False
    assert "heartbeat write refused" in ack["error"]
    assert "lock timeout" in ack["error"]
    assert calls == []


def test_cli_mirror_exit_code_maps_refused_and_successful_handoff(tmp_path):
    retired = tmp_path / "retired"
    retired.mkdir()
    bb.retire(str(retired), "handoff.dev", reason="closed")
    rc_bad, out_bad = _run_cli("--key", "E-3", "--value", "done",
                              "--to", "dev", "--note", "x",
                              "--project-root", str(retired))
    assert rc_bad != 0
    assert out_bad["ok"] is False and out_bad["retired"] is True
    assert out_bad["channel"] == "handoff.dev"

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    rc_ok, out_ok = _run_cli("--key", "E-4", "--value", "done",
                            "--to", "dev", "--note", "x",
                            "--project-root", str(fresh))
    assert rc_ok == 0
    assert out_ok["ok"] is True and out_ok["handed_off"] is True


def test_dedup_stays_successful_ack(tmp_path):
    root = str(tmp_path)
    first = mir.mirror(root, "E-5", "ready", to="dev", note="ctx")
    second = mir.mirror(root, "E-5", "ready", to="dev", note="ctx")
    assert first["ok"] is True and first["handed_off"] is True
    assert second["ok"] is True and second["handed_off"] is False
    assert second["dedup"] is True and "error" not in second
    assert len(bb.pending_handoffs(root, "dev")) == 1


def test_disabled_and_heartbeat_only_and_fail_open_shapes(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setenv("METODOLOJI_NO_BLACKBOARD", "1")
    disabled = mir.mirror(root, "E-6", "ready", to="dev")
    assert disabled["ok"] is True and disabled["skipped"] is True
    monkeypatch.delenv("METODOLOJI_NO_BLACKBOARD")
    only = mir.mirror(root, "E-7", "APPROVED")
    assert only["ok"] is True and only["handed_off"] is False
    assert mir.mirror(root, "  ", "v")["ok"] is False
    assert mir.mirror(None, "E-9", "v")["ok"] is False


def test_retired_source_run_key_reasserted_and_handoff_posts(tmp_path):
    root = str(tmp_path)
    bb.retire(root, "E-8", reason="withdrawn")
    ack = mir.mirror(root, "E-8", "done", to="dev", note="pickup")
    assert ack["ok"] is True and ack["handed_off"] is True
    assert "E-8" not in (bb.read_board(root).get("retired") or {})
    pending = bb.pending_handoffs(root, "dev")
    assert len(pending) == 1 and pending[0]["channel"] == "handoff.dev"
