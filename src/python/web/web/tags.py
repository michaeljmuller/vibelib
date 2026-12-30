"""Managing the tag list, and which tags a book has. Admins only.

Reading tags is in db.py with the other browse queries. The design, and why only
the chosen tag is stored on a book, is in docs/design.txt.
"""

import logging

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import auth, db

log = logging.getLogger("uvicorn.error")

router = APIRouter(
    prefix="/api/admin",
    dependencies=[Depends(auth.require_admin)],
)


class TagInput(BaseModel):
    name: str
    parent_ids: list[int] = []


class BookTags(BaseModel):
    tag_ids: list[int]


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise ValueError("a tag needs a name")
    return name


def makes_loop(links: list[tuple[int, int]], tag_id: int, parent_ids: list[int]) -> bool:
    """Whether giving tag_id these parents would make it its own ancestor.
    `links` is every existing (tag, parent) pair."""
    parents: dict[int, list[int]] = {}
    for child, parent in links:
        parents.setdefault(child, []).append(parent)

    seen: set[int] = set()
    to_visit = list(parent_ids)
    while to_visit:
        current = to_visit.pop()
        if current == tag_id:
            return True
        if current not in seen:
            seen.add(current)
            to_visit += parents.get(current, [])
    return False


def set_parents(conn: psycopg.Connection, tag_id: int, parent_ids: list[int]) -> None:
    # Two admins adding one link each could together make a loop that neither
    # check would see, so the second waits for the first.
    conn.execute("LOCK TABLE tag_parents IN SHARE ROW EXCLUSIVE MODE")
    links = [
        (r["tag_id"], r["parent_id"])
        for r in conn.execute("SELECT tag_id, parent_id FROM tag_parents")
    ]
    if makes_loop(links, tag_id, parent_ids):
        raise ValueError("a tag cannot be under itself, directly or through its parents")
    conn.execute("DELETE FROM tag_parents WHERE tag_id = %s", (tag_id,))
    for parent_id in set(parent_ids):
        conn.execute(
            "INSERT INTO tag_parents (tag_id, parent_id) VALUES (%s, %s)",
            (tag_id, parent_id),
        )


def _save(tag_id: int | None, body: TagInput) -> dict:
    """Create the tag, or replace the name and parents of an existing one."""
    try:
        name = clean_name(body.name)
        with db.pool.connection() as conn, conn.transaction():
            if tag_id is None:
                row = conn.execute(
                    "INSERT INTO tags (name) VALUES (%s) RETURNING id", (name,)
                ).fetchone()
            else:
                row = conn.execute(
                    "UPDATE tags SET name = %s WHERE id = %s RETURNING id", (name, tag_id)
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "no such tag")
            set_parents(conn, row["id"], body.parent_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, f"there is already a tag named {name}") from None
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(400, "one of those parent tags no longer exists") from None
    log.info("saved tag %s (%s)", row["id"], name)
    return {"id": row["id"], "name": name}


@router.post("/tags", status_code=201)
def api_add_tag(body: TagInput):
    return _save(None, body)


@router.put("/tags/{tag_id}")
def api_update_tag(tag_id: int, body: TagInput):
    return _save(tag_id, body)


@router.delete("/tags/{tag_id}", status_code=204)
def api_delete_tag(tag_id: int):
    with db.pool.connection() as conn, conn.transaction():
        row = conn.execute(
            "DELETE FROM tags WHERE id = %s RETURNING name", (tag_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "no such tag")
    log.info("deleted tag %s (%s)", tag_id, row["name"])


@router.put("/books/{book_id}/tags")
def api_set_book_tags(book_id: int, body: BookTags):
    """Replace the book's tags with exactly these."""
    try:
        with db.pool.connection() as conn, conn.transaction():
            if conn.execute(
                "SELECT 1 FROM books WHERE id = %s", (book_id,)
            ).fetchone() is None:
                raise HTTPException(404, "no such book")
            conn.execute("DELETE FROM book_tags WHERE book_id = %s", (book_id,))
            for tag_id in set(body.tag_ids):
                conn.execute(
                    "INSERT INTO book_tags (book_id, tag_id) VALUES (%s, %s)",
                    (book_id, tag_id),
                )
    except psycopg.errors.ForeignKeyViolation:
        raise HTTPException(400, "one of those tags no longer exists") from None
    log.info("set tags of book %s to %s", book_id, sorted(set(body.tag_ids)))
    return {"book_id": book_id}
