<!-- ants-spec-format: 1 -->
# CL-0299 — Hold several phones and emails per contact, each with a label

**Status:** accepted (2026-12-24).
**Kind:** implement.
**Source:** ROADMAP CL-0299 (user request 2026-12-22, similar-product survey).

**Layman:** One person can have a mobile, a work and a home number, and several
emails, each with its own label, the same here and in Google Contacts.

## 1. Goal

A contact holds any number of emails and phones up to a limit, each with an optional
label such as Mobile or Work. The contact page, the form, search, duplicates, import,
export, merge, the trash and the Google sync all handle every one of them. The first of
each kind stays the main one, which the contact list shows.

## 2. Problem

`contacts` has one `email` and one `phone` column.

1. A Google contact with three numbers shows one here. `_upsert_person` reads
   entry 0 and ignores the rest, so the user cannot see, search or edit them.
2. A merge and an import keep the others as custom fields named `Phone 2` or `Email 2`.
   Those have no label, are not links, are not compared for duplicates, and are not sent
   to Google.
3. An import into an existing contact drops a second number: `_fill_existing` fills only
   an empty one.
4. Labels are lost: `vcard.parse` reads no `TYPE` and no `X-ABLabel`.

## 3. Scope decisions (agreed with the user)

The user asked for the item as the roadmap states it. An earlier user decision stands: a
long value that came from Google does not block an edit (2026-11-05).

The rest is this spec's own choice, for the simplest safe design. §15 holds the one the
user may want to change.

## 4. Design

### 4.1 Data

The main email and phone stay in `contacts`. Only the others get a table, so each fact has
one place, and every present reader of `contacts.email` and `contacts.phone` keeps working.
`migrations/021_several_phones.sql` (the next free number):

```sql
ALTER TABLE contacts ADD COLUMN email_label TEXT NOT NULL DEFAULT '';
ALTER TABLE contacts ADD COLUMN phone_label TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS contact_extras (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL CHECK(kind IN ('email', 'phone')),
    position    INTEGER NOT NULL,             -- 1, 2, ... after the main one
    label       TEXT    NOT NULL DEFAULT '',
    value       TEXT    NOT NULL,
    match_key   TEXT,                         -- derived, below
    at_google   INTEGER NOT NULL DEFAULT 0,   -- 1: Google's copy has held it
    UNIQUE(contact_id, kind, position)
);
CREATE INDEX IF NOT EXISTS idx_extras_key ON contact_extras(kind, match_key);
```

- **A value's key** tells it from the contact's others: `_phone_key(value, region)` and the
  extension for a phone, `value.lower()` for an email. **`match_key`**, for search and
  duplicates, is the same without the extension. The migration leaves it NULL. `models.backfill_extra_keys` fills the NULL ones
  where `backfill_lookup` runs: at start, and on a restored backup. It then drops an extra it
  filled whose key another value of the contact already has.
  `rebuild_phone_keys` recomputes the phones when the region changes.
- **A contact with extras of a kind always has a main one of it.** Every writer goes through
  one function, `models.split_main(kind, values, region)`, which takes `[(value, label), ...]`,
  drops empty values and any whose key came earlier, and returns the main one and the extras.
- **Limits:** `MAX_EXTRAS = 20` of each kind and `MAX_LABEL_LEN = 50`. As with the other
  caps, what a contact already holds, or Google sends, may exceed them.

**A label** is stored as Google writes it: `mobile`, `home`, `work`, `main`, `homeFax`,
`workFax`, `pager`, `other`, or the user's own text. `models.LABELS` maps these to the words
shown ("Mobile", "Home fax"). `models.store_label(text)` turns a shown word, in any case, back
into Google's, removes control characters, and keeps any other text as typed.

### 4.2 Old "Phone 2" and "Email 2" fields

The migration moves a custom field into `contact_extras` when its name is `Phone` or `Email`
and a whole number, in any case, its value reads as one, and the contact has a main value
of that kind. "Reads as one" is, in SQL: a phone has a digit and nothing but digits, spaces
and `+().-`; an email has one `@` with text either side and no space. Order follows the number,
the label is empty and `at_google` is 0. Every other field stays, such as `Phone extension`, or
a `Phone 2` holding "call me".

It also clears `sync_state.sync_token`, so the next sync reads the full list and brings in the
numbers and labels Google already has (§4.7). Migration 016 did the same.

### 4.3 Reading and writing

- `get_extras(db, contact_id)` returns the rows by kind and position.
  `_write_contact`, `create_contact` and `_insert_imported` take `emails` and `phones`, each a
  list of `(value, label)` with the main one first, in place of `email` and `phone`.
- `_write_contact` replaces the extras as it replaces the custom fields. A row whose key
  was there keeps its `at_google`. The main value has no such mark: it is always taken as held by
  Google, as today. So an old main value that becomes an extra of a linked contact gets 1.
- `_keep_replaced_values` records every email and phone of a contact at Google that the edit
  removes, not only the main one. The table keeps its shape; `field` still says `email` or
  `phone`.
- `contact_version` covers the labels and the extras.
- `held_values` includes the extras, for the caps.

### 4.4 The form and the contact page

The Email and Phone inputs keep their names and gain a label input, `email_label` and
`phone_label`. Below each are the extra rows: `email_count`, then `email_value_0`,
`email_label_0` and so on, read like `cf_count` and its rows, and the same for `phone`. An
"Add email" or "Add phone" button adds a row, and each row has a Remove button. The label
input is free text with a `<datalist>` of the shown words.

Each value is checked as the main one is today, and phones are formatted. An error names the
value. If the main input is empty and a row is not, the first row becomes the main one.

The contact page lists every email and phone, main first, each a `mailto:` or `tel:` link
with its label beside it. The contact list and the Trash page show the main one only.

### 4.5 Search, duplicates, import, export, merge, trash

| Where | Rule |
|---|---|
| Search | Also matches `contact_extras.value`, and `match_key` when the text is a phone number. |
| `find_duplicates` | Warns for each phone typed, against main and extra phones. |
| `find_all_duplicates` | Groups emails and phones over main and extra values together. A contact is in a group once. |
| Import match | An imported main email matches a contact's main or extra email. |
| Import into a match | Adds each email and phone the contact lacks, by key, after its own, up to the limit. It changes none and removes none. It fills an empty label of a value both have. |
| CSV import | A second column mapped to Email or Phone gives an extra with no label. `guess_target` reads `Email 2` and `Phone 2`, with any number, as Email and Phone. A value that is not valid still becomes a custom field with today's warning. |
| CSV export | `Email 2`, `Phone 2` and so on are added after `Tags`, as many as the exported contacts need. Labels are not exported. The formula guard covers them. |
| vCard | One `EMAIL` or `TEL` per value, main first; labels in §4.6. |
| Merge | The chosen email and phone come first. Every other one of any merged contact follows, with its label, unless its key is there already. Past the limit the merge is refused, as for custom fields. A `Phone 2` that is still a custom field is kept as today. |
| Trash | `data` gains `email_label`, `phone_label` and `extras` (a list of kind, label, value, `at_google`). A row without them restores with none. |

### 4.6 Labels in a vCard

**Export:** `home`, `work`, `mobile`, `homeFax`, `workFax` and `pager` become `TYPE=HOME`,
`WORK`, `CELL`, `HOME,FAX`, `WORK,FAX` and `PAGER`. Any other label uses the grouped form
that Apple and Google write:

```text
item1.TEL:+27 82 123 4567
item1.X-ABLabel:Holiday house
```

**Import** reads both, also `TYPE` given several times or in lower case. `X-ABLabel` wins over
`TYPE`, and Apple's wrapping (`_$!<Mobile>!$_`) is taken off. A `TYPE` with no meaning here
(`VOICE`, `INTERNET`, `PREF`) gives no label. The first value in the file is the main one.

### 4.7 The Google sync

**One rule matches values on both sides:** two phones are the same when both, formatted for
the region, have the same key; two emails when they are equal in lower case. A push also takes two
phones as the same when only one has its country code and the digits after it agree, for Google
keeps the spelling it was given and the region here may have changed since. This replaces
"entry 0" in the two-way sync spec §6 and §6.1.

**Pull** (`_upsert_person`), for a contact it does not defer:

1. The new values are Google's list. If the present main value is in that list it stays the main
   one; otherwise Google's first is. The other values keep their order here, and new ones
   follow in Google's order. Labels are Google's. Each gets `at_google = 1`.
2. An extra here that Google lacks goes if its `at_google` is 1: it was removed there. If it is
   0, Google has never had it. It stays, last, and the contact is marked with
   `mark_sync_pending(db, contact_id, started)`, so the next sync sends it. `started` is this
   sync's start, passed to `_upsert_person`. Where Google wins a conflict, `_resolve_update`
   clears the old mark before it applies Google's copy, not after, or it would remove this one.
   The no-time give-up keeps today's order: without a time from Google nothing can be sent, so
   the extra waits here until a later sync brings the contact in again.

Which value is the main one is this app's own choice and is not sent as such.

**Push** (`_person_body_for_push`), against Google's live copy. Three passes, main first, each over
the values the pass before left:

1. A value with the same key as an unused live entry uses the first such entry. Its value stays as
   Google has it. Its `type` becomes our label if ours is not empty.
2. A value takes the first unused live entry whose value is in `replaced_values`, with our value
   and label, and keeps its other keys. That is an edited number. An entry from the person's own
   Google profile is not taken: Google ignores a change to it.
3. A value left is a new entry, with `type` when there is a label.

Used entries keep their places in Google's list, and new ones go last. An unused live entry stays
in its place unless its value is in `replaced_values`: the user removed that one. One
in neither place was added at Google and is not here yet. A field is written only when the result
differs from the live list. A push that Google accepts sets
`at_google = 1` on each value it matched or sent.

**A lost create:** for emails and phones only, `_identity` uses the single value as today, and a
sorted list when there are several. Google may answer in another order, and a `creates_sent`
row from before the upgrade still matches.

## 5. Invariants

"The new tests" are `tests/test_several_values.py`, which this item adds.

- **INV-1** — A contact never has an extra of a kind without a main value of that kind, nor two
  values of a kind with the same key, after any of: form save, import, merge, pull,
  restore, the first start after the upgrade.
  *Test:* the new tests, one case per writer, each given an empty main value, and a repeat typed
  another way.
  *Breaks when:* a writer skips `split_main`.
- **INV-2** — A sync of an unedited contact ends with exactly Google's values and labels here, plus
  the extras Google has never had; those are at Google after the next sync.
  *Test:* the new tests against `_FakeService`: a number added, removed and relabelled at Google,
  and one with `at_google = 0`.
  *Breaks when:* the pull drops every extra Google lacks, or keeps one that was removed there.
- **INV-3** — A push removes from Google only a value the user removed or replaced here. (Extends
  the two-way sync spec's INV-2 and INV-8.)
  *Test:* the new tests: one number removed here while another is added at Google.
  *Breaks when:* the list here is sent as the whole truth.
- **INV-4** — A push keeps every key this app does not manage on an entry it matches or edits, and
  Google's own spelling of a number it matches.
  *Test:* the new tests, with `displayName` and `metadata` on the live entries, and a live phone
  written `082-123-4567`.
  *Breaks when:* entries are rebuilt from the values here.
- **INV-5** — Once Google has every extra here, a sync with no change on either side sends nothing.
  *Test:* the new tests count `batchUpdateContacts` calls after each INV-2 and INV-3 case, once
  its kept extra has been sent.
  *Breaks when:* a pull marks a contact edited, or a pending mark is never cleared.
- **INV-6** — The migration keeps every value: each moved field is an extra with the same value,
  and every other custom field is unchanged.
  *Test:* the new tests run migration 021 on a database made without it, holding `Phone 2`,
  `phone 10`, `Phone extension`, `Phone 3` = "call me", and `Phone 2` with no main phone.
  *Breaks when:* a name matches that has no whole number, or text is read as a phone.
- **INV-7** — Export to vCard and import into an empty database gives the same emails, phones,
  order and labels.
  *Test:* the new tests, over every key of `models.LABELS` and a label holding `:;,"` and an accent.
  *Breaks when:* a label is written as an unquoted parameter.
- **INV-8** — Delete then restore gives back the extras and labels.
  *Test:* CL-0300's INV-3 tests. Its round trip gains both main labels and labelled extras of each
  kind, with `at_google` 0 and 1. The other fails on a table or column the trash does not name.
  *Breaks when:* `trash_contacts` does not read the table.
- **INV-9** — Every value and label is escaped on the pages, and a label is a bound SQL parameter.
  *Test:* the new tests save a label and a value from Google holding `<script>` and `'`.
  *Breaks when:* a template marks one safe.

## 6. Failure modes

| What happens | Result |
|---|---|
| Both sides changed and Google's change is newer | Google's list wins, as today. An extra added here is still kept and sent (§4.7). A removal made here is lost, as an edit is today. |
| Google's list of a kind becomes empty while an extra here was never sent | That extra becomes the main one and goes with the next sync. If Google changes the contact again first, Google's list wins and it is lost, as an edit is today. |
| The user empties a label here | Google's label comes back, because an empty label may only mean this app never read it. Choosing Other is kept. |
| The same number is on Google twice | It is here once. The push uses one entry and leaves the other. |
| The user removes a number that Google spelled another way | It is found by its key, and removed there. |
| A contact is over the limit through Google | Everything is shown and kept. The form refuses only a new one. |
| Google refuses one value | The whole contact is refused, as today, and stays pending. |
| The phone region changes | `rebuild_phone_keys` covers the extras in the same transaction. |
| An older version of the app opens the database | It shows the main values only. Its sync may read a push of its own entry 0, as it does today, and it does not remove the others. |

## 7. Tests

`tests/test_several_values.py` holds INV-1 to INV-7 and INV-9, named by their ids. Each must fail
on the code before the change. Existing tests that assert `Phone 2` or `Email 2` custom fields
change, in `test_vcard.py`, `test_importer.py`, `test_import_routes.py` and
`test_save_and_merge_limits.py`, and so do the sync tests that pin entry 0. A headless
`test_app_js.py` case adds and removes a row. A test creates 10,000 contacts with three phones
each and holds the list and a search to DESIGN §7.1.

## 8. Alternatives considered (and rejected)

- **Every value in one table, and no `email` or `phone` column.** Cleaner, but each present
  query, sort and export would change at once, for no gain the user sees.
- **All values in the table, with the main one copied to `contacts`.** Two places for one fact.
- **JSON in a column.** Search and duplicates could not use an index.
- **Custom fields with a naming rule.** That is today's arrangement and its faults (§2).
- **Not clearing the sync token.** Numbers already on Google would appear only when the contact
  next changes there, with nothing to tell the user why some are missing.
- **Sending the list here as the whole truth.** It would delete a number added at Google since the
  last sync, which is what CL-0328 fixed.

## 9. Out of scope

- Several addresses, organizations or birthdays — deferred; not yet queued.
- Choosing Google's own "primary" mark — not planned.
- Copying every email of the ticked contacts, not only the main one — deferred; not yet queued.
- Labels in a CSV — a vCard carries them.
- Reading `Phone extension` as part of its number — not planned.

## 10. What checks this

| Rule | What catches a breach |
|------|----------------------|
| INV-1 | `tests/test_several_values.py` |
| INV-2 | **`Partial:`** the new tests against a fake Google; **nothing** checks a real account |
| INV-3 | **`Partial:`** as INV-2 |
| INV-4 | **`Partial:`** as INV-2 |
| INV-5 | **`Partial:`** as INV-2 |
| INV-6 | `tests/test_several_values.py` |
| INV-7 | `tests/test_several_values.py` |
| INV-8 | `tests/test_trash.py` |
| INV-9 | `tests/test_several_values.py` |
| §4.6: other apps read our labels | **nothing** — needs a phone or another program |
| §4.4: the form is usable by keyboard and on a phone | **nothing** — looked at by hand |

## 11. Cross-doc impact

Each changes in the commit that builds this:

- **Two-way sync spec:** §6 and §6.1 (match by key, not entry 0; every email and phone is managed),
  INV-2 and INV-8 annotated, and its position-based test.
- **Import-merge spec:** §2.3, §2.5, §3.1, §3.2 and the merge section (extras are values, not
  custom fields). INV-1 stands. INV-2's round trip stands, but an extra is now a second `EMAIL` or
  `TEL`, which it forbids.
- **CL-0300 spec:** §4.1 and §4.2 (`data` and the table).
- **CL-0301 spec:** §4.5 step 3 (`backfill_extra_keys`).
- **DESIGN.md:** §4 (the table, the columns), §8.2 (the field mapping), the limits.
- **README.md:** Features, and what a sync does.
- **CHANGELOG.md.**

## 12. Cold-eyes loop log

Rows live in `../reviews/CL-0299-several-phones-emails-loop-log.md`.

## 13. Resource cost

One small row for each extra value, and one index. The contact list runs the same query as now. No
new dependency.

## 14. Migration / compatibility

The migration adds two columns and a table, moves the fields §4.2 names, and clears the sync token.
The full list that follows takes as long as a first sync without photos. A contact deleted here and
no longer in the trash comes back with it, as with any full list; the release notes say so.

A backup made before this restores through the same migration. One made after it is refused by an
older app, as "made by a newer version".

## 15. Open questions

1. **Should a number removed at Google also go here when the contact was not edited here?**
   Recommended: yes, as designed, since that is what happens to the one number today. The other
   choice keeps every number here for ever, and sends it back.
