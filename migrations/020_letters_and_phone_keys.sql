-- CL-0346: a name starting with 'ß' was under no letter, and a short service
-- number such as 10111 was keyed with a country code. The table holds derived
-- values only: models.backfill_lookup, which runs at every start after the
-- migrations, fills it again from contacts.
DELETE FROM contact_lookup;

-- A tag cut at its length limit could end in a space, which its own link drops.
-- One whose shorter name is taken stays as it is.
UPDATE OR IGNORE tags SET name = rtrim(name) WHERE name <> rtrim(name);
DELETE FROM tag_keys WHERE tag_id IN (SELECT id FROM tags WHERE key <> rtrim(key));
