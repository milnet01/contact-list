-- CL-0293: a case-folded key for each tag.
--
-- tags.name is unique under NOCASE, which folds A-Z only, so 'Élite' and 'élite'
-- were two tags. SQL cannot fold other scripts, so models.backfill_tag_keys
-- fills this at every start, after the migrations, and joins such pairs.
--
-- A side table rather than a column, for 009's reason: SQLite has no ADD COLUMN
-- IF NOT EXISTS, and a migration must re-run cleanly.
CREATE TABLE IF NOT EXISTS tag_keys (
    tag_id  INTEGER PRIMARY KEY REFERENCES tags(id) ON DELETE CASCADE,
    key     TEXT NOT NULL UNIQUE
);
