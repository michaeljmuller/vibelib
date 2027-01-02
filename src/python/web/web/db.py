"""Queries backing the browse UI and the sign-in gate. The library itself is read
only; the one thing this app writes is a user's last-login timestamp. Connection
parameters come from the standard libpq environment variables (PGHOST, PGDATABASE,
PGUSER, PGPASSWORD, ...)."""

from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

pool = ConnectionPool(kwargs={"row_factory": dict_row}, open=False, min_size=1, max_size=8)


# A book's grid-level shape: identity, series placement, and which raw assets back
# it. The epub/m4b ids double as the cover reference (see covers.py).
BOOK_COLUMNS = """
    b.id, b.title, b.language, b.publication_date,
    b.series_position, s.id AS series_id, s.name AS series_name,
    COALESCE(a.authors, ARRAY[]::text[]) AS authors,
    e.epub_id, m.m4b_id, acq.acquired_on
"""

BOOK_JOINS = """
    FROM books b
    LEFT JOIN series s ON s.id = b.series_id
    LEFT JOIN LATERAL (
        SELECT array_agg(p.name ORDER BY ba.position) AS authors
        FROM book_authors ba JOIN people p ON p.id = ba.author_id
        WHERE ba.book_id = b.id
    ) a ON TRUE
    LEFT JOIN LATERAL (
        SELECT be.epub_id FROM book_epubs be
        WHERE be.book_id = b.id ORDER BY be.epub_id LIMIT 1
    ) e ON TRUE
    LEFT JOIN LATERAL (
        SELECT bm.m4b_id FROM book_m4bs bm
        WHERE bm.book_id = b.id ORDER BY bm.m4b_id LIMIT 1
    ) m ON TRUE
    -- Acquisition is recorded per asset, but it is a fact about the book: the
    -- ebook and audiobook of one book were bought together and share a date.
    -- Where they somehow differ, the earliest is when the book entered the
    -- library, which is what "acquired" means to someone browsing.
    LEFT JOIN LATERAL (
        SELECT min(acquired_on) AS acquired_on FROM (
            SELECT ea.acquired_on
            FROM book_epubs be2 JOIN epub_acquisitions ea ON ea.epub_id = be2.epub_id
            WHERE be2.book_id = b.id
            UNION ALL
            SELECT ma.acquired_on
            FROM book_m4bs bm2 JOIN m4b_acquisitions ma ON ma.m4b_id = bm2.m4b_id
            WHERE bm2.book_id = b.id
        ) dates
    ) acq ON TRUE
"""

SORTS = {
    "title": "b.sort_title ASC",
    "date": "b.publication_date DESC NULLS LAST, b.sort_title ASC",
    "series": "b.series_position ASC NULLS LAST, b.publication_date ASC NULLS LAST",
    # Within one date, a series stays together, filed under its own name among the
    # titles, with its latest book first.
    "acquired": "acq.acquired_on DESC NULLS LAST, COALESCE(s.sort_name, b.sort_title) ASC, "
                "b.series_id, b.series_position DESC NULLS LAST, b.sort_title ASC",
}


def _filters(
    q: str | None,
    author_id: int | None,
    series_id: int | None,
    language: str | None,
    fmt: str | None,
    tag_ids: list[int] | None = None,
    exclude_tag_ids: list[int] | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if q:
        # lower(col) LIKE lower('%q%') is the form the gin_trgm indexes from
        # migration 002 can serve (idx_books_title_trgm, _people_, _series_).
        pattern = f"%{q}%"
        clauses.append(
            """(lower(b.title) LIKE lower(%s)
                OR lower(COALESCE(s.name, '')) LIKE lower(%s)
                OR EXISTS (SELECT 1 FROM book_authors ba2
                           JOIN people p2 ON p2.id = ba2.author_id
                           WHERE ba2.book_id = b.id AND lower(p2.name) LIKE lower(%s)))"""
        )
        params += [pattern, pattern, pattern]
    if author_id:
        clauses.append(
            "EXISTS (SELECT 1 FROM book_authors ba3 "
            "WHERE ba3.book_id = b.id AND ba3.author_id = %s)"
        )
        params.append(author_id)
    if series_id:
        clauses.append("b.series_id = %s")
        params.append(series_id)
    if language:
        clauses.append("b.language = %s")
        params.append(language)
    if fmt == "epub":
        clauses.append("e.epub_id IS NOT NULL")
    elif fmt == "m4b":
        clauses.append("m.m4b_id IS NOT NULL")
    # One clause per tag, so a book must match them all, and must have none of the
    # excluded ones. Each looks up the tag and everything below it first, which is a
    # handful of rows, and only then books.
    wanted = [("IN", t) for t in tag_ids or ()]
    wanted += [("NOT IN", t) for t in exclude_tag_ids or ()]
    for operator, tag_id in wanted:
        clauses.append(
            f"""b.id {operator} (
                WITH RECURSIVE wanted AS (
                    SELECT %s::int AS id
                    UNION
                    SELECT tp.tag_id FROM tag_parents tp
                    JOIN wanted ON tp.parent_id = wanted.id
                )
                SELECT bt.book_id FROM book_tags bt JOIN wanted ON bt.tag_id = wanted.id)"""
        )
        params.append(tag_id)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def list_books(
    q: str | None = None,
    author_id: int | None = None,
    series_id: int | None = None,
    language: str | None = None,
    fmt: str | None = None,
    tag_ids: list[int] | None = None,
    exclude_tag_ids: list[int] | None = None,
    sort: str | None = None,
    limit: int = 60,
    offset: int = 0,
) -> dict[str, Any]:
    where, params = _filters(q, author_id, series_id, language, fmt, tag_ids, exclude_tag_ids)
    # Newest first, because the usual question is "what's turned up lately?" --
    # except when browsing a single series, where reading order is the useful order.
    if sort is None:
        sort = "series" if series_id else "acquired"
    order = SORTS.get(sort, SORTS["acquired"])

    with pool.connection() as conn:
        total = conn.execute(
            f"SELECT count(*) AS n {BOOK_JOINS} {where}", params
        ).fetchone()["n"]
        items = conn.execute(
            f"SELECT {BOOK_COLUMNS} {BOOK_JOINS} {where} "
            f"ORDER BY {order} LIMIT %s OFFSET %s",
            params + [limit, offset],
        ).fetchall()
    return {"total": total, "items": items}


def get_book(book_id: int) -> dict[str, Any] | None:
    with pool.connection() as conn:
        book = conn.execute(
            f"SELECT {BOOK_COLUMNS} {BOOK_JOINS} WHERE b.id = %s", (book_id,)
        ).fetchone()
        if book is None:
            return None

        # acquired_on comes along per asset, not just as the book-level minimum
        # above: it is recorded per file and it is the one curated fact about a
        # file that an admin can correct from here, so the card needs to know
        # which file carries which date.
        book["epubs"] = conn.execute(
            """SELECT e.id, e.s3_key, e.title, e.publisher, e.published_date,
                      e.isbn, e.asin, e.description, ea.acquired_on
               FROM book_epubs be JOIN epubs e ON e.id = be.epub_id
               LEFT JOIN epub_acquisitions ea ON ea.epub_id = e.id
               WHERE be.book_id = %s ORDER BY e.id""",
            (book_id,),
        ).fetchall()

        book["m4bs"] = conn.execute(
            """SELECT m.id, m.s3_key, m.title, m.duration_s, m.description,
                      ma.acquired_on,
                      COALESCE(n.narrators, ARRAY[]::text[]) AS narrators,
                      (SELECT count(*) FROM m4b_chapters c WHERE c.m4b_id = m.id) AS chapters
               FROM book_m4bs bm
               JOIN m4bs m ON m.id = bm.m4b_id
               LEFT JOIN m4b_acquisitions ma ON ma.m4b_id = m.id
               LEFT JOIN LATERAL (
                   SELECT array_agg(p.name ORDER BY mn.position) AS narrators
                   FROM m4b_narrators mn JOIN people p ON p.id = mn.narrator_id
                   WHERE mn.m4b_id = m.id
               ) n ON TRUE
               WHERE bm.book_id = %s ORDER BY m.id""",
            (book_id,),
        ).fetchall()

        # Prose lives only on the raw assets; take the first one that has any.
        book["description"] = next(
            (
                a["description"]
                for a in (*book["epubs"], *book["m4bs"])
                if a["description"] and a["description"].strip()
            ),
            None,
        )

        book["tags"], book["inherited_tags"] = _book_tags(conn, book_id)

        if book["series_id"]:
            book["siblings"] = conn.execute(
                f"SELECT {BOOK_COLUMNS} {BOOK_JOINS} WHERE b.series_id = %s "
                f"ORDER BY {SORTS['series']}",
                (book["series_id"],),
            ).fetchall()
        else:
            book["siblings"] = []

    return book


# epub_only is for the OPDS catalog, which offers ebooks and nothing else: an
# author or series whose every book is an audiobook would lead to an empty list.
def list_authors(epub_only: bool = False) -> list[dict[str, Any]]:
    where = (
        "WHERE EXISTS (SELECT 1 FROM book_epubs be WHERE be.book_id = ba.book_id)"
        if epub_only
        else ""
    )
    with pool.connection() as conn:
        return conn.execute(
            f"""SELECT p.id, p.name, count(*) AS book_count
                FROM book_authors ba JOIN people p ON p.id = ba.author_id
                {where}
                GROUP BY p.id, p.name, p.sort_name
                ORDER BY p.sort_name"""
        ).fetchall()


def list_series(epub_only: bool = False) -> list[dict[str, Any]]:
    # The EXISTS is false for a series with no books at all (b.id is NULL), so
    # with epub_only those drop out too.
    where = (
        "WHERE EXISTS (SELECT 1 FROM book_epubs be WHERE be.book_id = b.id)"
        if epub_only
        else ""
    )
    with pool.connection() as conn:
        return conn.execute(
            f"""SELECT s.id, s.name, s.highest_position, s.is_complete,
                       count(b.id) AS book_count
                FROM series s LEFT JOIN books b ON b.series_id = s.id
                {where}
                GROUP BY s.id, s.name, s.sort_name, s.highest_position, s.is_complete
                ORDER BY s.sort_name"""
        ).fetchall()


def get_person_name(person_id: int) -> str | None:
    with pool.connection() as conn:
        row = conn.execute("SELECT name FROM people WHERE id = %s", (person_id,)).fetchone()
    return row["name"] if row else None


def get_series_name(series_id: int) -> str | None:
    with pool.connection() as conn:
        row = conn.execute("SELECT name FROM series WHERE id = %s", (series_id,)).fetchone()
    return row["name"] if row else None


def list_book_epubs(book_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Every epub of each book, in id order. list_books carries only the first
    one; an OPDS entry offers them all."""
    found: dict[int, list[dict[str, Any]]] = {book_id: [] for book_id in book_ids}
    if not book_ids:
        return found
    with pool.connection() as conn:
        rows = conn.execute(
            """SELECT be.book_id, e.id, e.description
               FROM book_epubs be JOIN epubs e ON e.id = be.epub_id
               WHERE be.book_id = ANY(%s) ORDER BY be.book_id, e.id""",
            (book_ids,),
        ).fetchall()
    for row in rows:
        found[row["book_id"]].append({"id": row["id"], "description": row["description"]})
    return found


def list_reader_books() -> list[dict[str, Any]]:
    """Every ebook, for the Kobo reader app: the last import first, and by purchase
    date within a day's import. Sorting by purchase date alone would hide a book
    that was bought years before it was added."""
    with pool.connection() as conn:
        return conn.execute(
            """SELECT b.id, b.title, e.epub_id, e.added, s.name AS series,
                      b.series_position AS position, b.publication_date,
                      ARRAY(SELECT tag_id FROM book_tags
                            WHERE book_id = b.id ORDER BY tag_id) AS tags,
                      COALESCE(a.names, ARRAY[]::text[]) AS authors,
                      COALESCE(a.sort_names, ARRAY[]::text[]) AS sort_names
               FROM books b
               JOIN LATERAL (
                   SELECT min(ep.id) AS epub_id, min(ep.imported_at)::date AS added,
                          min(ea.acquired_on) AS acquired_on
                   FROM book_epubs be JOIN epubs ep ON ep.id = be.epub_id
                   LEFT JOIN epub_acquisitions ea ON ea.epub_id = ep.id
                   WHERE be.book_id = b.id
               ) e ON e.epub_id IS NOT NULL
               LEFT JOIN series s ON s.id = b.series_id
               LEFT JOIN LATERAL (
                   SELECT array_agg(p.name ORDER BY ba.position) AS names,
                          array_agg(p.sort_name ORDER BY ba.position) AS sort_names
                   FROM book_authors ba JOIN people p ON p.id = ba.author_id
                   WHERE ba.book_id = b.id
               ) a ON TRUE
               ORDER BY e.added DESC, e.acquired_on DESC NULLS LAST, b.sort_title, b.id"""
        ).fetchall()


def _book_tags(conn, book_id: int) -> tuple[list[dict], list[dict]]:
    """The tags chosen for a book, and the broader ones that follow from them."""
    rows = conn.execute(
        """WITH RECURSIVE found AS (
               SELECT tag_id AS id FROM book_tags WHERE book_id = %s
               UNION
               SELECT tp.parent_id FROM tag_parents tp JOIN found ON tp.tag_id = found.id
           )
           SELECT t.id, t.name, EXISTS (
                      SELECT 1 FROM book_tags bt WHERE bt.book_id = %s AND bt.tag_id = t.id
                  ) AS chosen
           FROM found JOIN tags t ON t.id = found.id
           ORDER BY lower(t.name)""",
        (book_id, book_id),
    ).fetchall()
    chosen, inherited = [], []
    for row in rows:
        (chosen if row["chosen"] else inherited).append({"id": row["id"], "name": row["name"]})
    return chosen, inherited


def list_tags() -> list[dict[str, Any]]:
    """Every tag. book_count is what a filter on it finds, so it includes books
    tagged with something narrower; direct_count is the books with the tag itself."""
    with pool.connection() as conn:
        return conn.execute(
            """WITH RECURSIVE below AS (
                   SELECT id AS tag_id, id AS narrower_id FROM tags
                   UNION
                   SELECT below.tag_id, tp.tag_id FROM below
                   JOIN tag_parents tp ON tp.parent_id = below.narrower_id
               )
               SELECT t.id, t.name,
                      ARRAY(SELECT parent_id FROM tag_parents
                            WHERE tag_id = t.id ORDER BY parent_id) AS parent_ids,
                      (SELECT count(DISTINCT bt.book_id) FROM below
                       JOIN book_tags bt ON bt.tag_id = below.narrower_id
                       WHERE below.tag_id = t.id) AS book_count,
                      (SELECT count(*) FROM book_tags WHERE tag_id = t.id) AS direct_count
               FROM tags t ORDER BY lower(t.name), t.id"""
        ).fetchall()


def list_languages() -> list[dict[str, Any]]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT language, count(*) AS book_count
               FROM books WHERE language IS NOT NULL
               GROUP BY language ORDER BY count(*) DESC"""
        ).fetchall()


def get_s3_key(asset_type: str, asset_id: int) -> str | None:
    table = {"epub": "epubs", "m4b": "m4bs"}[asset_type]
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT s3_key FROM {table} WHERE id = %s", (asset_id,)
        ).fetchone()
    return row["s3_key"] if row else None


# --- sign-in (see migration 006 and auth.py) --------------------------------


def get_user(email: str) -> dict[str, Any] | None:
    """The allowlist check. None means not on the list, which means not welcome."""
    with pool.connection() as conn:
        return conn.execute(
            "SELECT id, email, name, is_admin FROM users WHERE email = %s",
            (email.lower(),),
        ).fetchone()


def list_users() -> list[dict[str, Any]]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT id, email, name, is_admin, added_on, last_login_at
               FROM users ORDER BY added_on, email"""
        ).fetchall()


def add_user(email: str, name: str | None) -> dict[str, Any] | None:
    """Put a Google account on the allowlist. None if it was already there."""
    with pool.connection() as conn:
        return conn.execute(
            """INSERT INTO users (email, name) VALUES (%s, %s)
               ON CONFLICT (email) DO NOTHING
               RETURNING id, email, name, is_admin, added_on, last_login_at""",
            (email.lower(), name or None),
        ).fetchone()


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with pool.connection() as conn:
        return conn.execute(
            "SELECT id, email, name, is_admin FROM users WHERE id = %s", (user_id,)
        ).fetchone()


def remove_user(user_id: int) -> None:
    """Take an account off the allowlist. It loses access on its next request -- the
    gate re-checks this table every time, so it does not wait for the session to
    expire."""
    with pool.connection() as conn:
        conn.execute("DELETE FROM users WHERE id = %s", (user_id,))


def record_login(email: str, name: str | None) -> None:
    # Refresh the cached display name while we have it: people rename their Google
    # accounts, and COALESCE keeps whatever we already had if Google sends nothing.
    with pool.connection() as conn:
        conn.execute(
            """UPDATE users SET last_login_at = now(), name = COALESCE(%s, name)
               WHERE email = %s""",
            (name, email.lower()),
        )
