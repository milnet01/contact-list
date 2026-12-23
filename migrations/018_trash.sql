-- Deleted contacts, kept for 30 days so they can be put back (CL-0300).
-- No foreign key: the contact has left `contacts`. Its id is never given to
-- another one, because contacts.id is AUTOINCREMENT.
CREATE TABLE IF NOT EXISTS trash (
    contact_id     INTEGER PRIMARY KEY,   -- the id it had, and gets back
    google_id      TEXT,                  -- its Google link, or NULL
    reason         TEXT NOT NULL CHECK(reason IN ('deleted', 'merged', 'google')),
    sent_identity  TEXT,                  -- its creates_sent row, if it had one
    sent_at        TEXT,
    photo_ext      TEXT,
    data           TEXT NOT NULL,         -- JSON: every other value of the contact
    deleted_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_trash_deleted_at ON trash(deleted_at);
