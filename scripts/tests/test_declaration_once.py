"""E-297: a record's declaration is parsed once, and every caller gets its own set.

The chain gate asks `_record_covers_story` once per (story, record) pair — 136
asks over 16 records in this project's commit gate — and each ask parsed the
same declaration block again. The parse is now memoised on the text, which makes
the key exact (an edited record is a different key) and returns a frozen set so
no caller can mutate an answer another caller will read.
"""

from __future__ import annotations

import pathlib
import sys

PLUGIN = pathlib.Path(__file__).resolve().parents[2]
ENGINE = PLUGIN / "hooks" / "engine"

if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import modules.guard as guard  # noqa: E402
import modules.story_quality as sq  # noqa: E402

SAMPLE = """# Quality Record: QR-900

| Story | S-901 |
| Story | S-902-title |
| Native Story | S-903 |

Body prose naming S-904 is a mention, not a declaration.
"""


def _names_in_calls(text: str, asks: int) -> int:
    """`_names_in` calls made by `asks` parses of one declaration."""
    original = guard._names_in
    calls = {"n": 0}

    def counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    guard._names_in = counting
    try:
        for _ in range(asks):
            sq._declared_story_names(text)
    finally:
        guard._names_in = original
    return calls["n"]


def test_a_declaration_names_the_declared_values_only():
    names = sq._declared_story_names(SAMPLE)
    assert names == {"s-901", "s-902-title", "s-903"}, names
    assert "s-904" not in names, "a prose mention is not a declaration"


def test_repeated_asks_answer_the_same():
    assert sq._declared_story_names(SAMPLE) == sq._declared_story_names(SAMPLE)


def test_each_answer_is_a_fresh_set():
    first = sq._declared_story_names(SAMPLE)
    first.add("mutated-by-the-caller")
    assert "mutated-by-the-caller" not in sq._declared_story_names(SAMPLE)


def test_eight_asks_over_one_record_cost_one_parse():
    one = _names_in_calls(SAMPLE.replace("S-901", "S-941"), asks=1)
    eight = _names_in_calls(SAMPLE.replace("S-901", "S-942"), asks=8)
    assert one, "a parse must read the label lines"
    assert eight == one, f"1 ask read {one} name list(s), 8 read {eight}"


def test_a_different_text_is_its_own_answer():
    other = SAMPLE.replace("S-901", "S-911")
    assert sq._declared_story_names(other) == {"s-902-title", "s-903", "s-911"}


def test_an_edited_text_answers_with_the_new_declaration():
    edited = SAMPLE.replace("S-902-title", "S-912-renamed")
    names = sq._declared_story_names(edited)
    assert "s-912-renamed" in names
    assert "s-902-title" not in names


def test_the_memo_is_bounded():
    """An unbounded memo would grow with every story a long session reads."""
    assert sq._declaration_names.cache_info().maxsize == 256
