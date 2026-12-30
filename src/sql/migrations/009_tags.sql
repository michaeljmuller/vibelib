-- 009: tags on books -- genres, awards, and labels such as "humor".
--
-- A tag belongs to the abstract book, so its ebook and audiobook share it. A tag
-- can have any number of broader tags (tag_parents): "hugo winner" is under both
-- "hugo nominee" and "award winner". Only the tag somebody chose is stored in
-- book_tags; what it implies is worked out when searching. See docs/design.txt.
--
-- Nothing here stops a loop of parents, which a constraint cannot express. The
-- app refuses one (web/tags.py).

CREATE TABLE tags (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_tags_name ON tags(lower(name));

CREATE TABLE tag_parents (
    tag_id     INT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    parent_id  INT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (tag_id, parent_id),
    CHECK (tag_id <> parent_id)
);

CREATE INDEX idx_tag_parents_parent_id ON tag_parents(parent_id);

CREATE TABLE book_tags (
    book_id  INT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    tag_id   INT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (book_id, tag_id)
);

CREATE INDEX idx_book_tags_tag_id ON book_tags(tag_id);
