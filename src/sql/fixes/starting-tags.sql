-- The first list of tags, and which broader tags each one is under. This is data,
-- not a migration: run it once on dev and once on production, after the app has
-- applied migration 009 there:
--
--     util/psql.sh < src/sql/fixes/starting-tags.sql
--
-- After that the /tags page is where the list is edited. Running this again adds
-- only what is missing, but that includes anything deleted on that page since.
--
-- A tag has a parent only when the link is always true (docs/design.txt). litRPG
-- is under fiction and not under fantasy, because some of it is science fiction.
--
-- Run book-tags.sql after this one to put the tags on the books.

BEGIN;

CREATE TEMP TABLE starting_tags (name TEXT, parents TEXT[]) ON COMMIT DROP;

INSERT INTO starting_tags VALUES
    -- the two halves
    ('fiction',                   '{}'),
    ('non-fiction',               '{}'),
    -- fantasy
    ('fantasy',                   '{fiction}'),
    ('contemporary fantasy',      '{fantasy}'),
    ('cozy fantasy',              '{cozy,fantasy}'),
    ('fairy tale fantasy',        '{fantasy}'),
    ('grimdark',                  '{brutal,fantasy}'),
    ('romantasy',                 '{fantasy,romance}'),
    ('progression fantasy',       '{fantasy}'),
    ('cultivation fantasy',       '{progression fantasy}'),
    -- science fiction
    ('science fiction',           '{fiction}'),
    ('space opera',               '{science fiction}'),
    ('military sci fi',           '{science fiction}'),
    ('hard sci fi',               '{science fiction}'),
    ('cyberpunk',                 '{science fiction}'),
    ('solarpunk',                 '{science fiction}'),
    ('dystopian science fiction', '{dystopian,science fiction}'),
    -- litRPG
    ('litRPG',                    '{fiction}'),
    ('system apocalypse',         '{litRPG}'),
    -- mystery, thriller and crime
    ('mystery',                   '{fiction}'),
    ('police procedural',         '{mystery}'),
    ('private investigator',      '{mystery}'),
    ('cozy mystery',              '{cozy,mystery}'),
    ('thriller',                  '{fiction}'),
    ('legal thriller',            '{thriller}'),
    ('psychological thriller',    '{thriller}'),
    ('spy thriller',              '{thriller}'),
    ('crime',                     '{fiction}'),
    ('heist',                     '{}'),
    -- other fiction
    ('adventure',                 '{fiction}'),
    ('alternate history',         '{fiction}'),
    ('dystopian',                 '{fiction}'),
    ('historical fiction',        '{fiction}'),
    ('horror',                    '{fiction}'),
    ('post-apocalyptic',          '{fiction}'),
    ('romance',                   '{fiction}'),
    ('steampunk',                 '{fiction}'),
    ('superhero',                 '{fiction}'),
    ('western',                   '{fiction}'),
    -- non-fiction
    ('history',                   '{non-fiction}'),
    ('language learning',         '{non-fiction}'),
    ('memoir',                    '{non-fiction}'),
    ('true crime',                '{non-fiction}'),
    -- what happens in it, and what it is like
    ('academy',                   '{}'),
    ('battle academy',            '{academy}'),
    ('magic academy',             '{academy,fantasy}'),
    ('brutal',                    '{}'),
    ('coming of age',             '{}'),
    ('cozy',                      '{}'),
    ('dark humor',                '{}'),
    ('humor',                     '{}'),
    ('nautical',                  '{}'),
    ('sci-fi backstory',          '{}'),
    ('time travel',               '{}'),
    -- form, audience and standing
    ('novella',                   '{}'),
    ('short stories',             '{}'),
    ('middle grade',              '{}'),
    ('classic',                   '{}'),
    ('excellent prose',           '{}'),
    ('blockbuster',               '{}'),
    ('book club',                 '{}'),
    -- content warnings
    ('content warning',           '{}'),
    ('extra spicy',               '{content warning}'),
    ('TW: incest',                '{content warning}'),
    ('TW: sexual violence',       '{content warning}'),
    ('TW: traumatic violence',    '{content warning}'),
    -- places that are part of why a book is worth reading
    ('strong sense of place',     '{}'),
    ('asia',                      '{strong sense of place}'),
    ('europe',                    '{strong sense of place}'),
    ('england',                   '{europe}'),
    ('london',                    '{england}'),
    ('mountain west',             '{strong sense of place}'),
    ('southwest',                 '{strong sense of place}'),
    ('the south',                 '{strong sense of place}'),
    ('boston',                    '{strong sense of place}'),
    ('long island',               '{strong sense of place}'),
    ('los angeles',               '{strong sense of place}'),
    ('new jersey',                '{strong sense of place}'),
    ('new york city',             '{strong sense of place}'),
    -- awards
    ('award nominee',             '{}'),
    ('award winner',              '{award nominee}'),
    ('edgar nominee',             '{award nominee}'),
    ('edgar winner',              '{award winner,edgar nominee}'),
    ('hugo nominee',              '{award nominee}'),
    ('hugo winner',               '{award winner,hugo nominee}'),
    ('nebula nominee',            '{award nominee}'),
    ('nebula winner',             '{award winner,nebula nominee}'),
    ('pulitzer nominee',          '{award nominee}'),
    ('pulitzer winner',           '{award winner,pulitzer nominee}'),
    ('stabby winner',             '{award winner}');

INSERT INTO tags (name)
SELECT name FROM starting_tags
ON CONFLICT (lower(name)) DO NOTHING;

INSERT INTO tag_parents (tag_id, parent_id)
SELECT t.id, p.id
FROM starting_tags s
CROSS JOIN unnest(s.parents) AS parent_name
JOIN tags t ON lower(t.name) = lower(s.name)
JOIN tags p ON lower(p.name) = lower(parent_name)
ON CONFLICT DO NOTHING;

COMMIT;

SELECT (SELECT count(*) FROM tags) AS tags, (SELECT count(*) FROM tag_parents) AS parent_links;
