-- CL-0156: a case-folded name key beside the letter and phone keys.
--
-- Name search, duplicate detection and import matching compared names with
-- NOCASE or LIKE, which fold A-Z only, so 'élodie' never matched 'Élodie'.
--
-- The table holds derived values only, so it is dropped and made again rather
-- than altered: ADD COLUMN would fail when the runner re-runs this file (see
-- 009). models.backfill_lookup, which runs at every start after the
-- migrations, fills it again from contacts.
DROP TABLE IF EXISTS contact_lookup;
CREATE TABLE IF NOT EXISTS contact_lookup (
    contact_id  INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    letter      TEXT NOT NULL,
    phone_key   TEXT,
    name_key    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lookup_letter ON contact_lookup(letter);
CREATE INDEX IF NOT EXISTS idx_lookup_phone  ON contact_lookup(phone_key);
CREATE INDEX IF NOT EXISTS idx_lookup_name   ON contact_lookup(name_key);
