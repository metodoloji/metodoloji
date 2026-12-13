"""A whole-corpus index is built once per read operation (E-285).

`story_quality._story_units` and `sync-story-qr.qr_ownership` each read every
story and QR file to answer one question. The commit gate asked them once per
story — 19 unit builds and 2 QR builds inside one 16-story hook. These tests pin
the contract they joined: inside one `freshness.batch` the tree is frozen and
the index is built once; outside a batch every call rebuilds, so a writer never
reads an index of the tree before its own write.

`bench_story_units_index_once.py` carries the closed set.
"""

from __future__ import annotations

import pathlib
import sys

ENGINE = pathlib.Path(__file__).resolve().parents[2] / "hooks" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.freshness as fr  # noqa: E402
import modules.guard as guard  # noqa: E402
import modules.story_quality as sq  # noqa: E402

STORY = """## Story {key}

- **Story key:** {lower}
- **Status:** done
- **Native Story:** {key}

### Acceptance Criteria

- AC-001
"""

QR = """# Quality Record: QR-901 — probe

| Story | {key} |

- **Status:** APPROVED
- **Verdict:** APPROVED
"""


def _project(tmp_path: pathlib.Path) -> pathlib.Path:
    root = tmp_path / "project"
    (root / "docs" / "development" / "stories").mkdir(parents=True)
    (root / "docs" / "experiments").mkdir()
    (root / "docs" / "quality").mkdir()
    for key in ("S-901", "S-902"):
        (root / "docs" / "development" / "stories" / f"{key}.md").write_text(
            STORY.format(key=key, lower=f"1-{key[-3:]}-probe"), encoding="utf-8")
    (root / "docs" / "quality" / "QR-901.md").write_text(
        QR.format(key="S-901"), encoding="utf-8")
    return root


def _qr_module():
    guard._load_gate()
    module = sq._qr_ownership_module()
    assert module is not None, "the syncer module must be resolvable"
    return module


def test_batch_cache_is_fresh_outside_and_shared_inside_a_batch():
    fr.reset_cache()
    assert fr.batch_cache("probe") is not fr.batch_cache("probe"), \
        "outside a batch every call gets its own dict"
    with fr.batch():
        first = fr.batch_cache("probe")
        first["x"] = 1
        assert fr.batch_cache("probe") is first, \
            "inside one operation every caller shares the index"
        assert fr.batch_cache("probe")["x"] == 1
    assert fr.batch_cache("probe") == {}, \
        "nothing outlives the operation that built it"


def test_the_unit_map_is_built_once_inside_a_batch(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    builds: list[str] = []
    original = sq._build_story_units

    def spy(path):
        builds.append(str(path))
        return original(path)

    sq._build_story_units = spy
    try:
        with fr.batch(expect=5):
            first = sq._story_units(str(root))
            for _ in range(4):
                assert sq._story_units(str(root)) is first
    finally:
        sq._build_story_units = original
    assert len(builds) == 1, f"built {len(builds)} times for 5 calls"


def test_the_unit_map_rebuilds_outside_a_batch(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    builds: list[str] = []
    original = sq._build_story_units

    def spy(path):
        builds.append(str(path))
        return original(path)

    sq._build_story_units = spy
    try:
        sq._story_units(str(root))
        sq._story_units(str(root))
    finally:
        sq._build_story_units = original
    assert len(builds) == 2, "a writer must never read a stale map"


def test_a_story_added_outside_a_batch_is_seen_on_the_next_call(tmp_path):
    root = _project(tmp_path)
    fr.reset_cache()
    before = set(sq._story_units(str(root))["unit_ids"])
    (root / "docs" / "development" / "stories" / "S-903.md").write_text(
        STORY.format(key="S-903", lower="1-903-probe"), encoding="utf-8")
    after = set(sq._story_units(str(root))["unit_ids"])
    assert len(after) > len(before)
    assert any("s-903" in key for key in after)


def test_the_qr_index_is_built_once_inside_a_batch(tmp_path):
    root = _project(tmp_path)
    module = _qr_module()
    fr.reset_cache()
    builds: list[str] = []
    original = module._build_qr_ownership

    def spy(path):
        builds.append(str(path))
        return original(path)

    module._build_qr_ownership = spy
    try:
        with fr.batch(expect=4):
            first = module.qr_ownership(root)
            for _ in range(3):
                assert module.qr_ownership(root) is first
    finally:
        module._build_qr_ownership = original
    assert len(builds) == 1, f"built {len(builds)} times for 4 calls"


def test_a_qr_filed_outside_a_batch_is_seen_on_the_next_call(tmp_path):
    root = _project(tmp_path)
    module = _qr_module()
    fr.reset_cache()
    with fr.batch():
        module.qr_ownership(root)
    (root / "docs" / "quality" / "QR-903.md").write_text(
        QR.format(key="S-903").replace("QR-901", "QR-903"), encoding="utf-8")
    owners = dict(module.qr_ownership(root)[0])
    assert "docs/quality/QR-903.md" in set(owners.values())


def test_the_cached_index_answers_what_the_uncached_build_answers(tmp_path):
    root = _project(tmp_path)
    module = _qr_module()
    fr.reset_cache()
    with fr.batch():
        batched_units = sq._story_units(str(root))
        batched_qr = module.qr_ownership(root)
    fr.reset_cache()
    plain_units = sq._story_units(str(root))
    plain_qr = module.qr_ownership(root)
    assert batched_units["unit_of"] == plain_units["unit_of"]
    assert batched_units["unit_ids"] == plain_units["unit_ids"]
    assert batched_units["unit_entry"] == plain_units["unit_entry"]
    assert batched_qr[0] == plain_qr[0]
    assert batched_qr[1] == plain_qr[1]
