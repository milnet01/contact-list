-- CL-0299: several emails and phones per contact, each with a label. The main one
-- of each kind stays in contacts, which every other reader uses; this table holds
-- the others. ADD COLUMN cannot run twice: schema_version runs this file once.
ALTER TABLE contacts ADD COLUMN email_label TEXT NOT NULL DEFAULT '';
ALTER TABLE contacts ADD COLUMN phone_label TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS contact_extras (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL CHECK(kind IN ('email', 'phone')),
    position    INTEGER NOT NULL,             -- 1, 2, ... after the main one
    label       TEXT    NOT NULL DEFAULT '',
    value       TEXT    NOT NULL,
    match_key   TEXT,                         -- models.value_key; NULL until filled
    at_google   INTEGER NOT NULL DEFAULT 0,   -- 1: Google's copy has held it
    UNIQUE(contact_id, kind, position)
);
CREATE INDEX IF NOT EXISTS idx_extras_key ON contact_extras(kind, match_key);

-- A merge and an import used to keep these as custom fields named 'Phone 2' or
-- 'Email 3'. Only a value that reads as a phone or an email moves, and only beside
-- a main one. models.backfill_extra_keys fills match_key, which SQL cannot work out.
CREATE TEMP TABLE numbered_fields AS
SELECT f.id, f.contact_id, lower(substr(f.field_name, 1, 5)) AS kind,
       CAST(substr(f.field_name, 7) AS INTEGER) AS number, f.field_value AS value
FROM custom_fields f JOIN contacts c ON c.id = f.contact_id
WHERE substr(f.field_name, 7) <> '' AND substr(f.field_name, 7) NOT GLOB '*[^0-9]*'
  AND ((lower(substr(f.field_name, 1, 6)) = 'phone ' AND trim(COALESCE(c.phone, '')) <> ''
        AND f.field_value GLOB '*[0-9]*' AND f.field_value NOT GLOB '*[^0-9 +().-]*')
    OR (lower(substr(f.field_name, 1, 6)) = 'email ' AND trim(COALESCE(c.email, '')) <> ''
        AND f.field_value LIKE '_%@%_' AND f.field_value NOT LIKE '%@%@%'
        AND f.field_value NOT GLOB '*[' || char(9, 10, 13, 32) || ']*'));
INSERT INTO contact_extras (contact_id, kind, position, value)
SELECT contact_id, kind, ROW_NUMBER() OVER (PARTITION BY contact_id, kind ORDER BY number, id), value
FROM numbered_fields;
DELETE FROM custom_fields WHERE id IN (SELECT id FROM numbered_fields);
DROP TABLE numbered_fields;

-- As migration 016 did: the next sync reads the full list, which brings in the
-- numbers and labels Google already has.
UPDATE sync_state SET sync_token = NULL;
