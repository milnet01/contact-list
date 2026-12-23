-- CL-0314: new contacts sent to Google whose answer has not arrived. Google may
-- have created them, so the next pull looks for its copy before one is sent
-- again. A row goes once Google has answered for its contact.
CREATE TABLE IF NOT EXISTS creates_sent (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    identity   TEXT NOT NULL,   -- JSON: name, email and phone as sent
    sent_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
