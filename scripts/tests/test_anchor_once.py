"""E-292: a claim's anchor is derived once per read operation.

`_ask_for` derives a claim's anchor to name the git question; `_annotate` derives
it again to decide the verdict. Both call `derived_witness` — the owner of what
dates a claim (E-160) — so sharing its answer is not a second reader. These tests
hold the contract the sharing must not break:

  * once per claim inside a batch, and never across claims;
  * nothing remembered outside a batch, and nothing outliving one;
  * the verdict is unchanged by the sharing.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402


class _Spy:
    """Count calls to a module function without changing its answer."""

    def __init__(self, name):
        self.name = name
        self.calls = 0
        self.saved = getattr(fr, name)
        setattr(fr, name, self._wrap(self.saved))

    def _wrap(self, fn):
        def inner(*args, **kwargs):
            self.calls += 1
            return fn(*args, **kwargs)
        return inner

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        setattr(fr, self.name, self.saved)
        return False


def _claims(root) -> list[str]:
    return sorted(p.stem for p in pathlib.Path(root, "docs", "experiments").glob("E-*.md"))


def _row(root, keys):
    with fr.batch(expect=len(keys) * 2):
        return fr.annotate_many(str(root), keys)


def test_one_row_derives_each_claim_once(monkeypatch):
    keys = _claims(PLUGIN)
    assert keys, "the corpus must contribute claims"
    # An uncommitted record is honestly unanchored until it is committed: it has
    # no commit to date it to, so it contributes no scope digest. The expectation
    # is derived from what the tree anchors, never from the file count.
    anchored = [key for key in keys if fr.derived_witness(str(PLUGIN), key)]
    assert anchored, "the corpus must anchor at least one claim"
    fr.reset_cache()
    with _Spy("scope_digest") as spy:
        _row(PLUGIN, keys)
    assert spy.calls == len(anchored), (spy.calls, len(anchored), len(keys))


def test_distinct_claims_do_not_share_one_anchor(monkeypatch):
    keys = _claims(PLUGIN)[:3]
    fr.reset_cache()
    with _Spy("scope_digest") as spy:
        _row(PLUGIN, keys)
    assert spy.calls == len(keys), (spy.calls, len(keys))


def test_outside_a_batch_nothing_is_remembered():
    """A writer or a test may create a record mid-run; a bare call must re-derive."""
    key = _claims(PLUGIN)[0]
    fr.reset_cache()
    with _Spy("scope_digest") as spy:
        fr.annotate(str(PLUGIN), key)
        fr.annotate(str(PLUGIN), key)
    assert spy.calls == 2, spy.calls


def test_the_memo_does_not_outlive_its_batch():
    key = _claims(PLUGIN)[0]
    fr.reset_cache()
    with _Spy("scope_digest") as spy:
        _row(PLUGIN, [key])
        fr.annotate(str(PLUGIN), key)
    assert spy.calls == 2, spy.calls


def test_the_sharing_changes_no_verdict():
    keys = _claims(PLUGIN)
    fr.reset_cache()
    batched = _row(PLUGIN, keys)
    fr.reset_cache()
    alone = {key: fr.annotate(str(PLUGIN), key) for key in keys}
    assert batched == alone


def test_the_anchor_is_still_the_record_commit():
    """Sharing must not turn the derived anchor into a stored or a posted one."""
    key = _claims(PLUGIN)[0]
    fr.reset_cache()
    batched = _row(PLUGIN, [key])[key]
    assert batched["anchor"] == "record"
    assert batched["commit"] == fr.derived_witness(str(PLUGIN), key)["commit"]


def test_a_claim_with_no_record_still_answers():
    fr.reset_cache()
    answer = _row(PLUGIN, ["E-999999"])["E-999999"]
    assert answer["verdict"]
    assert answer["anchor"] in ("stored", "none")
