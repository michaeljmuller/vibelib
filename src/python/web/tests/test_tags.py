"""Tags: the rules that the database cannot enforce, and the search filter."""

import pytest

from web import db
from web.tags import clean_name, makes_loop

# 4 hugo winner -> 3 hugo nominee, 2 award winner -> 1 award nominee
LINKS = [(2, 1), (3, 1), (4, 3), (4, 2)]


@pytest.mark.parametrize("tag, parents, loop", [
    (5, [4], False),       # a new tag at the bottom
    (4, [2, 3], False),    # two routes to one ancestor are not a loop
    (4, [], False),
    (1, [1], True),        # its own parent
    (1, [2], True),        # one step
    (1, [5, 4], True),     # several steps, by the second parent
])
def test_makes_loop(tag, parents, loop):
    assert makes_loop(LINKS, tag, parents) is loop


def test_makes_loop_ends_when_a_loop_already_exists():
    assert makes_loop([(1, 2), (2, 1)], 3, [1]) is False


def test_clean_name():
    assert clean_name("  urban   fantasy ") == "urban fantasy"
    with pytest.raises(ValueError):
        clean_name("   ")


def test_a_book_must_match_every_tag():
    where, params = db._filters(None, None, None, None, None, [7, 9])
    assert where.count("WITH RECURSIVE") == 2
    assert " AND " in where
    assert params == [7, 9]


def test_a_book_must_have_no_excluded_tag():
    where, params = db._filters(None, None, None, None, None, [7], [9, 11])
    assert where.count("b.id IN (") == 1
    assert where.count("b.id NOT IN (") == 2
    assert params == [7, 9, 11]
