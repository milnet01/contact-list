-- CL-0328: the emails, phones and notes the user has replaced or removed on a
-- linked contact since Google's copy last came in. A sync removes a value on
-- Google only when it is one of these: a field can also be empty here because
-- Google's new value has not been brought in yet.
CREATE TABLE IF NOT EXISTS replaced_values (
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    field       TEXT NOT NULL CHECK(field IN ('email', 'phone', 'notes')),
    value       TEXT NOT NULL,
    PRIMARY KEY (contact_id, field, value)
);
