"""`bench_fold` must derive the tree's layout, not remember one.

E-149's claim is about a MOVE: the CLIs and their catalogs relocate, and the
answers must not change with them. Measured 2026-12-09, the instrument read 7/9
with both failures produced by the instrument itself:

  * `_builtin_dir()` tried a hand-written pair of layouts (`hooks/`,
    `metodoloji/`) and returned `hooks/…` as a fallback. The pre-move tree is
    `bmad/`, so `workflow.py validate` was handed a spec path that did not exist,
    exited 1 with an empty stderr, and the probe reported "CLI drift" for a
    surface that never changed.

  * `_normalize` erased a hint's home with the alternation
    `(?:metodoloji|hooks)`. The pre-move hint (`bmad/scripts/skeleton.py`) stayed
    absolute while the post-move one became `<root>/skeleton.py`, so the SAME
    string compared unequal across the move.

  * `_case_catalogs` compared today's file against a baseline captured at
    `PREFIX_REV`, so every later legal edit of the catalog would read as "the
    move changed it" — and the baseline's key (`_config/help.csv`) names a file
    no tree carries any more.

The pinned rule is one rule: whatever knows where the CLIs live (`_home`) is
what every other question about the layout asks.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib

BENCH = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bench"


def _load(name: str = "bench_fold"):
    spec = importlib.util.spec_from_file_location(name, BENCH / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(tmp_path, home: str, *, builtin: bool = True, hint: str = "") -> pathlib.Path:
    """A fake plugin tree with its CLIs at `home` and nothing else."""
    root = pathlib.Path(tmp_path)
    scripts = root / home
    scripts.mkdir(parents=True)
    body = (
        "import json, sys\n"
        f"print(json.dumps({{'next_steps': {json.dumps([hint] if hint else [])}}}))\n"
    )
    (scripts / "orient.py").write_text(body, encoding="utf-8")
    if builtin:
        (root / pathlib.Path(home).parent / "workflow" / "builtin").mkdir(parents=True)
    return root


def test_the_builtin_dir_follows_the_home_not_a_known_pair(tmp_path):
    """`bmad/` is a layout the instrument met and did not know; it must still work."""
    root = _tree(tmp_path, "bmad/scripts")
    bench = _load()
    bench.ROOT = root
    assert bench._home_rel() == "bmad/scripts"
    assert bench._builtin_dir() == root / "bmad" / "workflow" / "builtin"
    assert bench._builtin_dir().is_dir(), (
        "the spec directory handed to workflow.py must exist in the tree being probed")


def test_the_builtin_dir_still_finds_a_quirky_layout(tmp_path):
    """A tree whose builtin specs are not siblings still gets a real directory."""
    root = _tree(tmp_path, "bmad/scripts", builtin=False)
    (root / "hooks" / "workflow" / "builtin").mkdir(parents=True)
    bench = _load()
    bench.ROOT = root
    assert bench._builtin_dir() == root / "hooks" / "workflow" / "builtin"


def test_a_hint_is_normalized_by_its_own_trees_home(tmp_path):
    """The same hint, three homes, must compare equal — that is what a move means.

    The third home is deliberately NOT one of the ones the instrument was
    written against: a normalizer that remembers `bmad` and `hooks` passes a
    two-home test and still rots the moment another generation is measured.
    """
    bench = _load()
    normalized = {}
    for home in ("bmad/scripts", "hooks/scripts", "legacy/scripts"):
        base = tmp_path / home.replace("/", "_")
        root = _tree(base, home,
                     hint=f"run: python3 {base}/{home}/skeleton.py --install")
        bench.ROOT = root
        step = bench._normalize(
            {"next_steps": [f"run: python3 {root}/{home}/skeleton.py --install"]})
        normalized[home] = step["next_steps"][0]
    assert len(set(normalized.values())) == 1, normalized
    assert "<plugin-home>/skeleton.py" in normalized["hooks/scripts"]


def test_a_hint_naming_a_missing_script_is_reported(tmp_path):
    """The half a normalized comparison cannot see: the command must be runnable."""
    bench = _load()
    root = _tree(tmp_path, "hooks/scripts",
                 hint=f"run: python3 {tmp_path}/gone/skeleton.py --install")
    assert bench._unresolved_hints(root), "a hint naming no file must be reported"

    good = tmp_path / "good"
    good_root = _tree(good, "hooks/scripts",
                      hint=f"run: python3 {good}/hooks/scripts/skeleton.py --install")
    (good_root / "hooks" / "scripts" / "skeleton.py").write_text("", encoding="utf-8")
    assert bench._unresolved_hints(good_root) == []


def test_the_catalog_case_measures_the_boundary_not_a_snapshot():
    """A baseline captured at `PREFIX_REV` rots: it called later legal edits drift.

    The case must read the two trees that bracket the move (each naming its own
    catalog), so no committed snapshot of today's file is part of the verdict.
    """
    import inspect

    bench = _load()
    body = inspect.getsource(bench._case_catalogs)
    assert "BASELINE" not in body, (
        "the catalog case compares against a captured baseline, so every later "
        "edit of the catalog reads as move drift")
    assert "_archive(PREFIX_REV)" in body and "_archive(MOVE_REV)" in body


def test_a_catalog_basename_must_be_unique_in_a_tree(tmp_path):
    """`_single_named` refuses to guess: no file, or two, is not "the catalog"."""
    bench = _load()
    root = pathlib.Path(tmp_path)
    assert bench._single_named(root, "help.csv") is None
    (root / "a").mkdir()
    (root / "a" / "help.csv").write_text("x", encoding="utf-8")
    assert bench._single_named(root, "help.csv") == root / "a" / "help.csv"
    (root / "b").mkdir()
    (root / "b" / "help.csv").write_text("x", encoding="utf-8")
    assert bench._single_named(root, "help.csv") is None


def test_no_home_alternation_survives_in_the_instrument():
    """Derived, not listed: no pattern may spell a home twice.

    A new layout added to `_home()` must be understood by every other question
    automatically; a hand-written `(?:metodoloji|hooks)` inside a pattern is how
    this instrument rotted the first time. Docstrings that DESCRIBE the old bug
    are not patterns, so the scan reads the actual `re.*` call arguments.
    """
    import ast

    tree = ast.parse((BENCH / "bench_fold.py").read_text(encoding="utf-8"))
    patterns = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"):
            continue
        for arg in node.args[:1]:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                patterns.append(arg.value)
    assert patterns, "no re.* pattern found — the scan measured nothing"
    offenders = [p for p in patterns if "metodoloji|hooks" in p.replace(" ", "")]
    assert not offenders, (
        f"a pattern lists the plugin homes by hand instead of deriving them: {offenders}")
    # A pattern that erases a hint's home must take that home from the tree. A
    # constant that already spells `.../scripts/` is the rot: it only ever
    # matches the generations its author had seen.
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                and node.func.attr in ("sub", "compile", "match", "search")
                and node.args):
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str) \
                and "python3" in first.value and "scripts/" in first.value:
            raise AssertionError(
                f"hint normalization hardcodes a home: {first.value!r}")
    text = (BENCH / "bench_fold.py").read_text(encoding="utf-8")
    # `_home()` is still the single answer to "where do the CLIs live".
    assert "def _home()" in text and "def _home_rel()" in text
