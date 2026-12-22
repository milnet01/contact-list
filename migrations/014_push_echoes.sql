-- CL-0295: contacts this app wrote to Google, which Google's next delta returns.
-- One deleted here before that delta came back as a new contact. A row lasts
-- until a completed pull has returned its contact. No foreign key: the row
-- matters most once the contact is gone. AUTOINCREMENT, so an id is never
-- reused: a sync clears by id only the echoes it began with.
CREATE TABLE IF NOT EXISTS push_echoes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    google_id   TEXT NOT NULL UNIQUE
);
