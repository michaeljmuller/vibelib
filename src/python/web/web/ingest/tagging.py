"""Tags for a book that is being added.

The model that works out where a file belongs also suggests its tags, in the same
call. It chooses from the library's own list; a name that is not in the list is
dropped, never added. The reviewer sees the suggestion on the card and can change
it before accepting.

Tags are only suggested for a book that has none. A second file for a book that is
already tagged leaves its tags alone.
"""

import logging
from typing import Any

import psycopg

log = logging.getLogger("uvicorn.error")

# How the library owner uses the list. It names tags, so a renamed tag needs a
# change here too; until then the model simply does not get that rule.
TAG_RULES = """Choose the book's tags for the `tags` field, from the list below only, \
spelled exactly as in the list. "a < b, c" means that tag a is under the broader tags \
b and c.

- Give the most specific tags that apply, never a broader tag that one of them is \
under. Most books get one to four tags.
- Every book is either fiction or non-fiction. Use the plain "fiction" or \
"non-fiction" only when nothing under it applies.
- `candidates.tagged_books` holds books by the same author or in the same series, with \
the tags the owner gave them. Follow them: books in one series nearly always share \
their genre tags. Do not copy a tag that belongs to one book, such as an award, \
"blockbuster" or "novella".
- "fantasy" alone means epic fantasy in a past-like world. Fantasy set in the modern \
world is "contemporary fantasy"; low-stakes fantasy is "cozy fantasy".
- litRPG is not always fantasy: add "fantasy" or "science fiction" as well. A system \
apocalypse book gets "system apocalypse", and a genre only if it clearly has one.
- "romantasy" is for books where the love story is the main plot.
- "humor" is for books that are humor first, not for books that are also funny. "dark \
humor" is separate and does not need "humor".
- "western" is for frontier westerns only, not for modern crime set in the west.
- Place tags are for real places that are a large part of why the book is worth \
reading, not for every book set there.
- "blockbuster" is for the first book of a hugely popular series, or a hugely popular \
single book. Not for later books in a series.
- "excellent prose", "classic" and "book club" are the owner's opinion. Use them only \
when tagged_books supports it or the book's reputation leaves no doubt.
- An award tag needs an award or nomination of this book that you actually know of. \
Never guess one.
- A "TW:" tag or "extra spicy" needs content that you actually know is in the book.
- "sci-fi backstory" gives away a surprise. Use it only when you are sure.
- If you do not recognize the book, use only what its description and subjects \
support. An empty list is better than a guess.

The list:
"""


def all_tags(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT t.id, t.name,
                  ARRAY(SELECT parent_id FROM tag_parents
                        WHERE tag_id = t.id ORDER BY parent_id) AS parent_ids
           FROM tags t ORDER BY lower(t.name)"""
    ).fetchall()


def prompt(tags: list[dict[str, Any]]) -> str | None:
    """The rules and the list, for the system prompt. None when there are no tags.
    Always in the same order, so that it can be cached."""
    if not tags:
        return None
    names = {t["id"]: t["name"] for t in tags}
    lines = []
    for t in tags:
        parents = sorted(names[p] for p in t["parent_ids"] if p in names)
        lines.append(f"{t['name']} < {', '.join(parents)}" if parents else t["name"])
    return TAG_RULES + "\n".join(lines)


def ids_for(names: list[str], tags: list[dict[str, Any]]) -> list[int]:
    """The ids of the named tags, without any that another one implies."""
    by_name = {t["name"].lower(): t["id"] for t in tags}
    parents = {t["id"]: t["parent_ids"] for t in tags}
    found: set[int] = set()
    for name in names:
        tag_id = by_name.get(" ".join(name.split()).lower())
        if tag_id is None:
            log.info("dropped a suggested tag that is not in the list: %s", name)
        else:
            found.add(tag_id)

    implied: set[int] = set()
    to_visit = [p for tag_id in found for p in parents[tag_id]]
    while to_visit:
        tag_id = to_visit.pop()
        if tag_id not in implied:
            implied.add(tag_id)
            to_visit += parents.get(tag_id, [])
    return sorted(found - implied)


def book_tag_names(conn: psycopg.Connection, book_id: int) -> list[str]:
    return [
        r["name"]
        for r in conn.execute(
            """SELECT t.name FROM book_tags bt JOIN tags t ON t.id = bt.tag_id
               WHERE bt.book_id = %s ORDER BY lower(t.name)""",
            (book_id,),
        )
    ]


def attach(
    conn: psycopg.Connection,
    proposal: dict[str, Any],
    names: list[str],
    tags: list[dict[str, Any]],
) -> None:
    """Put the suggested tags on the proposal. No `tag_ids` at all means that the
    proposal has no say in the tags: the book it links to already has some."""
    link = proposal["book"].get("link")
    if link is None or not book_tag_names(conn, link):
        proposal["tag_ids"] = ids_for(names, tags)


def for_model(proposal: dict[str, Any], tags: list[dict[str, Any]]) -> dict[str, Any]:
    """The proposal with tag names in place of ids, for a revision."""
    names = {t["id"]: t["name"] for t in tags}
    out = {k: v for k, v in proposal.items() if k != "tag_ids"}
    out["tags"] = [names[i] for i in proposal.get("tag_ids", []) if i in names]
    return out


def save(conn: psycopg.Connection, book_id: int, tag_ids: list[int]) -> None:
    """Tag a book that has no tags. A tag deleted since the proposal is skipped."""
    conn.execute(
        """INSERT INTO book_tags (book_id, tag_id)
           SELECT %(book)s, id FROM tags
            WHERE id = ANY(%(tags)s)
              AND NOT EXISTS (SELECT 1 FROM book_tags WHERE book_id = %(book)s)""",
        {"book": book_id, "tags": tag_ids},
    )
