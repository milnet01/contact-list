-- CL-0320: contacts Google has listed since it was last connected. Only one of
-- these, or one this app wrote to Google (push_echoes), is ever looked for as
-- deleted: a contact from an earlier Google account is missing from this one too.
CREATE TABLE IF NOT EXISTS google_seen (
    google_id   TEXT PRIMARY KEY
);
-- Forget the sync token once, so the next sync reads the full list and fills the
-- table. The pull also asks for `metadata` now, and Google wants a token used
-- with the fields it was issued for. last_synced_at stays: it is the baseline
-- that finds unsent local edits.
UPDATE sync_state SET sync_token = NULL;
