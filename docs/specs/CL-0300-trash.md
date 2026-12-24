<!-- ants-spec-format: 1 -->
# CL-0300 — Keep deleted contacts in a trash for 30 days

**Status:** accepted (2026-12-23).
**Kind:** implement.
**Source:** ROADMAP CL-0300 (user request 2026-12-22, similar-product survey).
**Pairs with:** CL-0301 (backups; see §9).

**Layman:** A contact you delete, or lose in a merge, waits in a Trash page for
30 days, where you can put it back with one click.

## 1. Goal

Deleting a contact moves it to a trash instead of destroying it. For 30 days a
Trash page can restore it with its fields, tags, star and photo, or delete it for
good. While it is there, no other page, export or sync sees it. Restoring it never
makes a second copy, here or at Google, except in the cases §6 names.

## 2. Problem

These paths destroy a contact today, and none can be undone:

1. `models.delete_contact` and `models.delete_contacts` (Delete, and Delete
   selected). The routes then remove the photo file.
2. `models.merge_contacts`, for every contact but the survivor. A name, notes or
   custom value that was not picked is lost.
3. `google_sync._upsert_person`, when Google says the contact was deleted there. One
   wrong tap on a phone removes the tags, star and own fields that exist only here.

A delete here is never sent to Google (two-way sync spec INV-4). The copy at Google
stays, and today the pull adds it here again if it later changes at Google, or after
a full list.

## 3. Scope decisions (agreed with the user)

The user asked for the item as the roadmap states it: 30 days, Restore, Empty trash,
nothing leaking into other pages or sync, no second copy on restore. Two earlier user
decisions stand: deletions are not sent to Google (2026-07-02), and a contact
edited here survives a deletion at Google (2026-09-25).

Everything else below is this spec's own choice, made for the simplest safe design.
§15 holds the one the user may want to change.

## 4. Design

### 4.1 A separate table, not a `deleted_at` column

The contact really leaves `contacts`. Its foreign keys cascade as they do now, so
every existing query stays correct without being touched. A `deleted_at` column
would need a filter in each query that reads contacts: 41 lines on 2026-12-23
(`grep -cE "\b(FROM|JOIN) contacts\b" models.py google_sync.py app.py`), plus the ones
that read only `contact_lookup`, `custom_fields` or `contact_tags`. One missed
filter is a leak, and every future query is a new chance to miss one.

`migrations/018_trash.sql` (the next free number; renumber if another lands first):

```sql
CREATE TABLE IF NOT EXISTS trash (
    contact_id     INTEGER PRIMARY KEY,   -- the id it had, and gets back
    google_id      TEXT,                  -- its Google link, or NULL
    reason         TEXT NOT NULL CHECK(reason IN ('deleted', 'merged', 'google')),
    sent_identity  TEXT,                  -- its creates_sent row, if it had one
    sent_at        TEXT,
    photo_ext      TEXT,
    data           TEXT NOT NULL,         -- JSON, below
    deleted_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_trash_deleted_at ON trash(deleted_at);
```

There is no foreign key, because the contact is gone. `contacts.id` is
`AUTOINCREMENT`, so no new contact takes a trashed one's id, even after an older id
has been put back (measured with Python's `sqlite3`, 2026-12-23).

`data` holds what no query needs:

```json
{"type": "individual", "name": "Ann", "email": null, "email_label": "",
 "phone": "+27 11 555 0001", "phone_label": "mobile",
 "extras": [["phone", "work", "+27 11 555 0002", 1]],
 "notes": null, "etag": "...", "created_at": "...", "updated_at": "...",
 "edited_at": "...", "favourite": true, "photo_source": "https://...",
 "custom_fields": [["birthday", "1980-02-01"]], "tags": ["Family"]}
```

Each of `extras` is the kind, label, value and `at_google` of a `contact_extras` row
(CL-0299), in order. A key a later version adds may be missing from an older row. Restore
then uses that column's default, or no extras.

### 4.2 What is kept

| Table | On restore |
|---|---|
| `contacts`, `custom_fields`, `contact_favourites`, `contact_edits` | Put back as they were. `created_at`, `updated_at` and `edited_at` keep their old values. |
| `tags`, `contact_tags` | Kept by name. A tag nobody else uses is removed as today, and made again on restore. |
| `contact_photos`, `contact_photo_sources` | Put back when the photo file is still on disk; otherwise the contact returns without a photo. |
| `contact_extras` | Put back through `write_values`, which works out `match_key` again; `at_google` is kept (CL-0299). |
| `contact_lookup` | Derived; written by `sync_lookup`. |
| `creates_sent` | Put back while the contact is still unlinked (§4.5). |
| `sync_pending`, `sync_no_time` | Not kept. Restore sets its own mark (§4.5). |
| `replaced_values` | Not kept. An email, phone or note cleared here just before the delete comes back from Google (CL-0328). |

**The photo and its thumbnail stay where they are**, as `<id>.<ext>` and
`<id>_thumb.<ext>`. No other contact can take that id, so nothing overwrites them,
and no move can fail half-way. `_apply_photo` stores an upload only while the contact still
exists, so an edit saved as the contact is deleted cannot replace it. `contacts.photo` answers 404 for them, because there
is no `contact_photos` row. The files go when the trash row goes.

Restore inserts the rows directly, not through `create_contact`. That would give a
new id, mark the contact edited now, and refuse a long value that came from
Google.

### 4.3 Putting contacts in the trash

One function in `models.py`,
`trash_contacts(db, contact_ids, reason) -> list[int]`, returns the ids it moved. It
copies each contact into `trash` and deletes it, inside the caller's transaction. That
transaction must hold the write lock (`BEGIN IMMEDIATE`) before the contact is read.
Otherwise an edit saved in between is lost.

| Caller | `reason` |
|---|---|
| `delete_contact`, `delete_contacts` | `deleted` |
| `merge_contacts`, for each contact merged away, where it deletes them now | `merged` |
| `_upsert_person`, for a contact Google says is deleted | `google` |

- The delete and merge routes, and `_settle_deleted`, stop removing photo files.
  `_settle_deleted` still counts.
- A contact edited here is still unlinked, not deleted, by a deletion at Google
  (two-way sync spec INV-9). It never reaches the trash.
- `_relink_renamed` still deletes outright a copy that same sync added. It gains a check:
  a contact with a `sync_pending` row was restored since the sync began, so it is kept
  and nothing is relinked, as for one edited since.
- In a merge the move comes after `_write_contact`, which reads the other contacts to
  allow long values they already hold. It does not change them, so the trash gets them as
  they were.
- **A merge** does not record the survivor's earlier values. Restoring a merged
  contact brings that contact back. It does not undo the merge.

### 4.4 The trash and the pull

**A contact the user deleted or merged away is not added back by a sync while it is in
the trash.** On each page, inside the page's transaction and after
`_link_lost_creates` and the renames, the pull adds to `not_added` the `google_id` of
every trash row whose reason is `deleted` or `merged`.

- A row with reason `google` holds nothing back. If Google lists that contact
  again, it is alive there, and the user never deleted it.
- For each `(old, new)` rename Google lists, a trash row linked to `old` is
  relinked to `new`, whatever its reason.
- Once the row is gone (30 days, or Empty trash), today's rule applies again: the
  contact can return when it changes at Google, or after a full list.

**A contact deleted while it is being sent to Google.** Its answer may arrive after the
delete, or never:

- `link_google_contact` also writes the `google_id` to the trash row of that contact id.
- `get_creates_sent` also returns the trash rows that have a `sent_identity` and
  no `google_id`. So `_link_lost_creates` finds Google's copy and links the trash
  row, unchanged.
- `forget_creates_sent` (Google refused it) also clears `sent_identity` and `sent_at`
  in the trash. Otherwise the row could later be linked to someone else's entry with the
  same name, email and phone. `forget_google_account` keeps them, as it keeps
  `creates_sent` (CL-0301 spec §4.6).
- `_link_lost_creates` does not link a live contact to an entry that a trash row holds.

Emptying the trash sends nothing to Google.

### 4.5 Restoring

`restore_contacts` runs in one `BEGIN IMMEDIATE` transaction. For each id:

1. If a live contact already has the same `google_id`, leave this one in the trash
   and report it (§6).
2. Insert the contact under its old id with everything in §4.2, and delete its trash
   row.
3. If it has a `google_id`, keep the link and call
   `mark_sync_pending(db, contact_id, None)`.

Step 3 is what prevents a second copy. A sync that starts later already settles a pending
contact against Google's live copy. For a sync that is running,
`get_edited_google_ids` also returns the linked contacts that have a `sync_pending` row, so the
pull neither overwrites nor deletes one restored since it began. A `NULL`
baseline means "Google may have changed since", so the newer side wins. Marking the
contact edited instead would push the old values over a newer change at Google.

| The contact | What the next syncs do |
|---|---|
| Never linked | Created on Google once, like any new contact. |
| Linked, still at Google | Google's values are taken, unless its last edit here is newer than Google's; then that is sent. Tags, star and own fields stay. Nothing is created. |
| Linked, deleted at Google, whether or not a sync had seen that | The link is dropped and the contact is created on Google again, once. This is the same sync when Google reports the deletion or sends a full list, otherwise the one after. |
| Sent to Google, answer lost, copy not found yet | Its `creates_sent` row is back, so the CL-0314 rule applies. |

The linked rows were run against the current `google_sync.py` and the test suite's fake
Google on 2026-12-23. Each ended with one contact here and at most one create. Without the
pending mark, a reported deletion removed the contact again. The `get_edited_google_ids`
change was tried the same way, and the existing sync tests still passed. That a real
account answers "not found" for a deleted contact is the two-way sync spec's claim, not
checked again here.

After a sign-in to another Google account, the old link is not found there, so the
contact is created in that account.

### 4.6 The 30 days

`models.TRASH_DAYS = 30`. A purge deletes the trash rows whose `deleted_at` is 30 days
old or more, commits, then removes their photo files. It runs:

- in `create_app`, once `PHOTOS_DIR` is known. A database error is logged and the app
  still starts;
- when the Trash page is opened, before it is listed.

That needs no background thread (DESIGN §7.2). An app left running keeps a contact
longer than 30 days until one of these happens, which harms nothing.

Purge, delete for good, delete, merge and restore each hold `photos.change_lock` around
their database and file work, and take it before the write lock, as `photos.py` requires.

### 4.7 Pages and wording

The views live in `routes/trash.py`, on the shared `contacts` blueprint like
`routes/merge.py`, and `create_app` imports it beside them.

| Method | Path | Does |
|---|---|---|
| GET | `/contacts/trash` | The Trash page, newest deletion first, 200 a page (`?page=`) |
| POST | `/contacts/trash/restore` | Restore the `selected` contacts |
| POST | `/contacts/trash/delete` | Delete the `selected` contacts for good |
| POST | `/contacts/trash/empty` | Delete every contact in the trash for good |

The POSTs return to the Trash page. They read ids with `selected_ids` and ignore an id
that is not in the trash. The global CSRF check covers them.

**The page** has one form with a tick box per contact, "Select all", and three buttons:
**Restore selected**, **Delete selected for good**, **Empty trash**. To act on one
contact, tick one. Each row shows the name, email, phone, the date it went in, why
("You deleted it", "Merged into another contact", "Deleted on Google") and the days
left. The form uses `id="bulk-form"`, `#select-all` and `.row-select`, so
`static/app.js` needs no new code for it. An empty trash says "The trash is empty."

**Getting there:** a "Trash" button beside "+ New" in the Contacts page header. The
navigation bar gets no new entry.

**Dialogs**, all through the existing `data-confirm` or `askConfirm`:

| Action | Text |
|---|---|
| Delete one contact | Move this contact to the trash? You can restore it for 30 days. |
| The same, linked to Google | …followed by: Its copy in Google Contacts stays there. |
| Delete selected | Move 3 selected contacts to the trash? You can restore them for 30 days. |
| Delete selected for good | Delete the selected contacts for good? This cannot be undone. |
| Empty trash | Delete all 12 contacts in the trash for good? This cannot be undone. |

Restore asks nothing, since it loses nothing.

**Messages and page text:**

- After a delete: "Moved 3 contacts to the trash."
- After a restore: "Restored 3 contacts." If a restored contact matches one already
  here (`find_duplicates`), it adds "Some may now be here twice: see Duplicates."
- The merge page says the other contacts "go to the trash", not "are deleted", and that a
  restored contact does not undo the merge.
- The sync report says "2 moved to the trash (no longer on Google)".
- The Trash page says: "Contacts here are deleted for good after 30 days. If Google no
  longer has a contact you restore, the next syncs put it back there."

## 5. Invariants

"The trash tests" are `tests/test_trash.py`, which this item adds.

- **INV-1** — Each path in §4.3 removes the contact from `contacts` and adds one
  `trash` row in the same transaction.
  *Test:* the trash tests, one case per path, plus one that makes the delete fail
  after the copy and finds the contact live and the trash empty.
  *Breaks when:* a path deletes without copying, or the copy commits on its own.
- **INV-2** — A trashed contact appears in no list, search, letter filter or count, tag
  or type count, birthday, duplicate scan or warning, import match, export,
  `/contacts/names`, or push to Google.
  *Test:* the trash tests, one case per surface, each finding the contact there before
  the delete and not after.
  *Breaks when:* the contact's row, or a row that depends on it, stays behind.
- **INV-3** — Delete then restore gives back the same id, values, tags, star, edit time,
  photo and thumbnail.
  *Test:* a round trip in the trash tests. A second test lists every table with a foreign
  key to `contacts` and every `contacts` column, and fails on one §4.2 does not name.
  *Breaks when:* a later migration adds a per-contact table or column that the trash
  does not keep.
- **INV-4** — After a restore and two completed syncs there is one contact here and one
  at Google, for each row of §4.5's table, and a contact still at Google causes no create.
  A contact restored while a sync runs keeps its values.
  *Test:* the trash tests, against `_FakeService`, one case per row, one restoring
  between two pages, and one where Google then renames another contact here to the
  restored one's name.
  *Breaks when:* restore drops the link, or omits the pending mark and Google reports the
  deletion.
- **INV-5** — A sync does not add a contact whose trash row has reason `deleted` or
  `merged`, under its old or its renamed `google_id`, or when Google's answer to its create
  came late. It does add one whose row has reason `google`, and one Google refused to
  create and that was later added there by hand.
  *Test:* the trash tests, with the change arriving in a sync after the delete.
  `test_an_old_name_deleted_on_an_earlier_page_is_added_again` still passes.
  *Breaks when:* `not_added` holds only what was linked when the sync began, as today.
- **INV-6** — Restoring a contact whose `google_id` a live contact holds changes nothing
  and says so. The others selected are still restored.
  *Test:* the trash tests, with one such contact and one free one.
  *Breaks when:* the insert hits the `UNIQUE` rule on `contacts.google_id` and the whole
  request fails.
- **INV-7** — The purge removes a row 30 days old and keeps one a minute younger, at
  start and when the page opens.
  *Test:* the trash tests set `deleted_at` either side of the limit.
  *Breaks when:* the comparison is reversed, or a trigger is missing.
- **INV-8** — A trashed contact's photo files stay on disk exactly as long as its trash row.
  *Test:* the trash tests look for both files after each delete path, a restore, a purge,
  a delete for good and an Empty trash.
  *Breaks when:* a delete route still removes the photo, or Empty trash leaves it.
- **INV-9** — Trust boundary: the three POST routes refuse a request without the CSRF
  token, and contact text on the Trash page is escaped.
  *Test:* the trash tests post without a token (403, trash unchanged) and render a name
  holding `<script>`.
  *Breaks when:* a route also accepts GET, or the template marks a value safe.

## 6. Failure modes

| What happens | Result |
|---|---|
| The contact is already back from Google | Restore refuses it: "Ann is already in your contacts, so it was not restored." It stays in the trash until its 30 days end. |
| Google merged two contacts, one of them in the trash here | The trash row is relinked to the merged contact, so restoring it is refused as above. |
| Google renamed the contact and only a full list showed it | A full list gives no old names, so the contact returns under its new one. Restoring then leaves two here, which the user can merge. No rename has been seen on a real account. |
| Google renames a live contact to the name of one restored during that same sync | Both stay here, as when both were here before (two-way sync spec §5 Step 1). |
| The user typed the contact in again, then restores | Two contacts, here and at Google. The message points to Duplicates. |
| A contact is restored while a sync runs | That sync leaves its values alone; the next one settles it. If that sync reports its deletion at Google, it is unlinked and kept, and the next one creates it there. |
| A photo file cannot be removed | Logged by `discard_photo`; the trash row is already gone. |
| The computer's clock is wrong | Set ahead, the purge comes early. Accepted: these contacts were already deleted. |
| JavaScript is off | The buttons work but ask nothing first, as every `data-confirm` button does today. |

## 7. Tests

`tests/test_trash.py` holds INV-1 to INV-9, named by their ids. It uses the `app`, `db`
and `client` fixtures and `_FakeService`. Run each against the code before the change
first and see it fail. A round trip alone does not prove INV-2.

Existing tests that assert the old behaviour change with it: those that expect a photo
file gone after a delete, a merge or a deletion at Google (`test_delete_unlinks_file`,
`test_merge_unlinks_loser_file`, `test_photo_files_removed_for_deleted_contacts_only`,
`test_the_photo_file_goes_too`, and the merge and delete cases in
`test_storage_safety.py`), and `test_the_report_names_deletions`. A headless
`test_app_js.py` case checks the "Delete selected" text.

## 8. Alternatives considered (and rejected)

- **A `deleted_at` column.** Every reader needs a filter, now and later (§4.1).
- **Copies of each table (`trash_custom_fields` and so on).** More tables to keep in
  step, for data that is only ever read whole.
- **Moving photos to a trash folder.** A move can fail between the file and the database.
- **Restoring without the Google link.** The next sync would create a second copy
  whenever Google still had the first.
- **Asking Google during a restore.** Restore would then need a connection and a sign-in.
- **Leaving deletions made at Google out of the trash.** That path loses the most, since
  the user never saw a dialog here.
- **An Undo message instead of a page.** It is gone in seconds, and does not meet the item.

## 9. Out of scope

- Sending deletions to Google — settled against on 2026-07-02.
- Undoing a merge as a whole — deferred; not yet queued.
- Searching the trash, or opening a trashed contact's full page — deferred; not yet queued.
- What a backup keeps is CL-0301's. It holds the trash and its photos too, so
  an older backup can still contain a contact deleted for good here. Restoring one gives
  a contact the Google link it has now, in the trash or not.

## 10. What checks this

| Rule | What catches a breach |
|------|----------------------|
| INV-1 | `tests/test_trash.py` |
| INV-2 | **`Partial:`** `tests/test_trash.py` covers the surfaces listed; a surface added later is safe only while the contact leaves `contacts` |
| INV-3 | `tests/test_trash.py` |
| INV-4 | **`Partial:`** `tests/test_trash.py` against a fake Google; **nothing** checks a real account |
| INV-5 | **`Partial:`** as INV-4 |
| INV-6 | `tests/test_trash.py` |
| INV-7 | `tests/test_trash.py` |
| INV-8 | `tests/test_trash.py` |
| INV-9 | `tests/test_trash.py` |
| §4.3: the write lock is held before the contact is read | **nothing** — a race this narrow needs a review of each caller |
| §4.6: `change_lock` before the write lock | **nothing** — a wrong order shows only as a rare "database is locked" |
| §4.7 wording | **`Partial:`** tests cover the sync report and "Delete selected"; **nothing** checks the rest |

## 11. Cross-doc impact

These describe shipped behaviour, so each changes in the commit that builds this:

- **Two-way sync spec:** §2 and §5 Step 1 (a deletion at Google moves the contact to the trash;
  §4.4's rules; a restored contact counts as edited during a running sync) and §8.1 (the report). INV-4 and INV-9 stand.
- **Photo spec:** §8 and INV-7 (the files go when the trash row goes).
- **Import-merge spec:** the merge moves the other contacts to the trash. INV-3 stands.
- **DESIGN.md:** a new §4 subsection for `trash`, §4.6 (its `deleted_at` is its only
  timestamp, and it has no foreign key), and §9 (the four routes).
- **README.md:** the Trash, and both "Deleted" lines under "What a sync does".
- **CHANGELOG.md.**

## 12. Cold-eyes loop log

Rows live in `../reviews/CL-0300-trash-loop-log.md`.

## 13. Resource cost

The trash holds at most 30 days of deletions, plus the time an app stays running without
the page being opened. There is no other cap: a cap would destroy contacts early. Each
contact costs its text plus its photo (4 MiB at most) and thumbnail. No new dependency and
no thread.

## 14. Migration / compatibility

The migration only adds a table, and does not clear the sync token. Contacts deleted
before the upgrade are not recoverable. An older version of the app ignores the table:
trashed contacts then stay hidden until the app is upgraded again, and a change at
Google can bring one back.

## 15. Open questions

1. **When a contact deleted on Google (for example on the phone) is restored here, should it go
   back to Google too?** Recommended: yes, as designed. The two address books stay the
   same, and the Trash page says so. The other choice is a contact that lives only here,
   which needs a "do not sync" mark the app does not have.
