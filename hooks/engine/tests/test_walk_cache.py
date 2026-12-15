"""The record walk is one per batch, and never outlives it.

A project with 29 records walked its documentation tree 29 times per hook call -
166k scandir calls, ~14s of a 15s budget - because every record lookup re-walked
the tree. The walk is now shared through the batch cache, which means two
things must stay true and are pinned here:

1. one batch, many lookups, one walk (the cost this fixes);
2. the walk is dropped when the batch closes (the correctness this must not
   lose: a record written afterwards has to be visible).
"""
import pathlib

from hooks.engine.modules import freshness as fr
from hooks.engine.modules import state


def _project(tmp_path, ids):
    exp = tmp_path / "docs" / "experiments"
    exp.mkdir(parents=True)
    for rid in ids:
        (exp / f"{rid}.md").write_text(f"# {rid}\n", encoding="utf-8")
    return tmp_path


def _count_walks(monkeypatch):
    """Count walks of a record home through the walker's own entry point.

    The walk was `pathlib.Path.rglob("*.md")` and is `os.scandir` now (E-300),
    so the seam this spy watches moved with it: every walk of one root passes
    through `state._walk_md` exactly once, which is the same thing the rglob
    spy measured (the old name was never called twice per walk either).
    """
    calls = []
    original = state._walk_md

    def counting(root, rel):
        calls.append(f"{root}/{rel}")
        return original(root, rel)

    monkeypatch.setattr(state, "_walk_md", counting)
    return calls


def test_one_batch_walks_the_tree_once(tmp_path, monkeypatch):
    root = _project(tmp_path, ["E-001", "E-002", "E-003"])
    walks = _count_walks(monkeypatch)

    with fr.batch():
        for rid in ("E-001", "E-002", "E-003", "E-004"):
            state.record_files(root, rid, ("docs/experiments",), fr._WALK_CACHE)

    assert len(walks) == 1, f"walked {len(walks)} times inside one batch"


def test_the_walk_is_dropped_when_the_batch_closes(tmp_path, monkeypatch):
    root = _project(tmp_path, ["E-001"])
    walks = _count_walks(monkeypatch)

    with fr.batch():
        assert state.record_files(root, "E-001", ("docs/experiments",), fr._WALK_CACHE)
    with fr.batch():
        assert state.record_files(root, "E-001", ("docs/experiments",), fr._WALK_CACHE)

    assert len(walks) == 2, "each batch must take its own snapshot"


def test_a_record_written_after_the_batch_is_seen(tmp_path):
    root = _project(tmp_path, ["E-001"])

    with fr.batch():
        assert state.record_files(root, "E-001", ("docs/experiments",), fr._WALK_CACHE)
        assert not state.record_files(root, "E-002", ("docs/experiments",), fr._WALK_CACHE)

    (root / "docs" / "experiments" / "E-002.md").write_text("# E-002\n", encoding="utf-8")

    with fr.batch():
        assert state.record_files(root, "E-002", ("docs/experiments",), fr._WALK_CACHE), (
            "a record written between batches must not be answered from the older snapshot")


def test_without_a_cache_every_lookup_walks(tmp_path, monkeypatch):
    """A caller with no batch (a writer, a test) must never get a snapshot."""
    root = _project(tmp_path, ["E-001"])
    walks = _count_walks(monkeypatch)

    state.record_files(root, "E-001", ("docs/experiments",))
    state.record_files(root, "E-001", ("docs/experiments",))

    assert len(walks) == 2, "an uncached lookup must read the tree as it is now"


def test_the_index_answers_exactly_what_a_scan_answers(tmp_path):
    """One id→files index serves the batch; it may not disagree with the scan.

    The index is built from the same walk, so the risk is not the walk but the
    key: `record_id_of_stem` canonicalises `E-009` and `E-9` to one id, and a
    key built from the RAW stem would split them. Every id in the project is
    compared against the uncached scan, which is the definition being kept.
    """
    root = _project(tmp_path, ["E-001", "E-009", "S-001", "QR-003"])
    (root / "docs" / "experiments" / "E-002-slugged-title.md").write_text(
        "# slugged\n", encoding="utf-8")
    (root / "docs" / "experiments" / "notes-1.md").write_text(
        "# a note, not a record\n", encoding="utf-8")
    rel = ("docs/experiments",)

    ids = ["E-1", "E-9", "E-001", "E-009", "S-1", "QR-3", "E-2", "E-999", ""]
    with fr.batch():
        for rid in ids:
            cold = [str(p) for p in state.record_files(root, rid, rel)]
            fr.reset_cache()
            with fr.batch():
                warm = [str(p) for p in state.record_files(
                    root, rid, rel, fr.record_walk_cache())]
            assert warm == cold, f"{rid!r}: index answered {warm}, scan answered {cold}"


def test_an_empty_id_names_no_record(tmp_path):
    """`""` is not an id, so it may not resolve to every plain note in the tree.

    The stem grammar yields "" for every non-record `.md`, so the scan used to
    return all of them for an empty id — an "ambiguous id" answer to a question
    nobody asked. The index never had that entry; the scan now agrees.
    """
    root = _project(tmp_path, ["E-001"])
    (root / "docs" / "experiments" / "notes-1.md").write_text("# note\n", encoding="utf-8")
    assert state.record_files(root, "", ("docs/experiments",)) == []
    with fr.batch():
        assert state.record_files(root, "", ("docs/experiments",),
                                  fr.record_walk_cache()) == []


def test_one_batch_classifies_each_file_once(tmp_path, monkeypatch):
    """The index is the cost fix; if it is bypassed, the answers stay right and
    the price comes back. Pin the price: the stem grammar runs once per file per
    batch, not once per file per question (243 lookups re-scanning 357 files was
    1.36s of a 9.2s hook call).
    """
    root = _project(tmp_path, [f"E-{i:03d}" for i in range(20)])
    calls = []
    original = state.record_id_of_stem

    def counting(stem):
        calls.append(stem)
        return original(stem)

    monkeypatch.setattr(state, "record_id_of_stem", counting)
    with fr.batch():
        for i in range(20):
            assert state.record_files(root, f"E-{i:03d}", ("docs/experiments",),
                                      fr.record_walk_cache())

    assert len(calls) == 20, (
        f"the stem grammar ran {len(calls)} times for 20 files and 20 lookups — "
        f"more than one pass per batch means the index was bypassed")


def test_the_chain_check_shares_one_walk_across_stories(tmp_path, monkeypatch):
    """The defect the index closes at the call site: 73 AC references, one walk.

    `_cited_experiment_problem` used to pass no cache at all, so every AC in
    every story re-walked the record homes — 2.53s of a 9.2s hook call on this
    tree. It now reads the enclosing operation's snapshot.
    """
    root = _project(tmp_path, ["E-001", "E-002", "E-003"])
    for rid in ("E-001", "E-002", "E-003"):
        (root / "docs" / "experiments" / f"{rid}.md").write_text(
            f"# {rid}\n- **Status:** completed\n- **Decision:** APPROVED — fixture\n",
            encoding="utf-8")
    stories = root / "docs" / "development" / "stories"
    stories.mkdir(parents=True)
    changed = set()
    for index in range(3):
        rel = f"docs/development/stories/S-00{index}.md"
        changed.add(rel)
        (stories / f"S-00{index}.md").write_text(
            f"# Story: S-00{index} — fixture\n- **Status:** in-progress\n\n"
            f"## Acceptance Criteria\n\n"
            f"- [AC-001] **Given** a shell **When** it builds **Then** it exits 0\n"
            f"  - Experiment: E-00{index + 1}\n"
            f"  - Type: agent-verifiable\n"
            f"  - Measured: false\n"
            f"  - Verify: build\n", encoding="utf-8")

    walks = _count_walks(monkeypatch)
    from hooks.engine.modules import guard
    result = guard._check_all_stories_quality(str(root), "commit",
                                              changed_paths=changed)
    assert result["decision"] == "allow", result
    # One rglob per record home is ONE pass; before the batch, each of the three
    # stories walked all four homes for every AC reference it cited.
    assert len(walks) == len(state.RECORD_SCAN_ROOTS), (
        f"walked {len(walks)} directories; one stories check must walk the "
        f"record homes once")
