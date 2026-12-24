<!-- ants-spec-format: 1 -->
# CL-0301 — Back up contacts and photos daily, and restore from the app

**Status:** accepted (2026-12-23).
**Kind:** implement.
**Source:** ROADMAP CL-0301 (user-request-2026-12-22, own suggestion).

Layman: every day you use the app it keeps a safe copy of your contacts and
photos, and one button on the Settings page brings a copy back.

## 1. Goal

Each day the app is used, one checked copy of the contacts and photos is saved in
a private folder. A Backup tab on Settings lists the copies, makes one on demand,
and restores one. A restore saves the present state first, so it can be undone,
and the next Google sync neither deletes nor doubles what came back.

## 2. Problem

1. The contacts are in one SQLite file and the photos in one folder
   (`config.Config.DATABASE`, `PHOTOS_DIR`). A mistaken bulk delete, a bad import
   or a damaged file loses them. The only backup is README's manual one: quit the
   app and copy the folder.
2. A sync deletes contacts here that Google no longer has
   (`google_sync._settle_unlisted`), so a mistake on the phone reaches this copy too.
3. Copying the old database file back is not enough. Its stored sync state would
   make the next sync delete the same contacts again, or create on Google a
   contact Google already has (§4.6).

## 3. Scope decisions (agreed with the user)

The user has settled none of these. The roadmap item sets a daily copy "at start",
SQLite's backup API, photos included, the last few kept, Back up now and Restore
on Settings, and no credentials or token in the copy. The author made the choices
below; §15 lists the two that are the user's to change.

- **The copy is made after the first page of the day is sent, not at launch.** An
  app started but never opened has changed nothing. An app left running for weeks
  still gets its daily copy, which a launch-only rule would miss.
- **A backup is one zip file**, so it can be copied to a USB stick in one step.
- **No download or upload button.** The tab names the folder. A backup file put
  into that folder appears in the list, which also serves a move to a new computer.

## 4. Design

### 4.1 Files and names

A new module `backup.py` holds everything below but the routes. A new config key
`BACKUPS_DIR` is `~/.config/contact-list/backups`. `create_app` defaults it from
`GOOGLE_CREDENTIALS_DIR`, as it does `PHOTOS_DIR`, so a test app stays in its own
folder. The folder is made with `config.ensure_private_dir` (0700), and every file in
it is created 0600.

```text
backups/
  contact-list-2026-12-23T061502Z-daily.zip
  contact-list-2026-12-23T101500Z-manual.zip
  contact-list-2026-12-23T101622Z-before-restore.zip
  lock.db                    empty; held while a backup or restore runs (§4.2)
  restoring/                 only while a restore runs (§4.5)
    contacts.db  photos/  ready

inside one zip:
  manifest.json              {"app": "contact-list", "format": 1, "kind": "daily",
                              "made_at": "2026-12-23T06:15:02Z", "app_version": "1.3.0",
                              "contacts": 440, "photos": 120}
  contacts.db
  photos/<contact id>.<ext>
```

- The time in the name is UTC. The page shows it through `friendly_date`.
- A file is a **backup of this app** only when its whole name matches
  `contact-list-<time>-(daily|manual|before-restore).zip` and its manifest can be
  read. Nothing else in the folder is listed, counted or deleted. A file whose
  name matches but whose manifest cannot be read is listed as damaged, with no
  Restore button, and is not counted or deleted either.
- Thumbnails are left out: `photos.avatar_filename` makes them again.
- `credentials.json`, `token.json`, `secret_key` and the logs are never read. The zip
  holds only the three kinds of entry above.

Clash search, 2026-12-23, over the tracked Python, template, script, style, shell
and migration files: `backup.py`, `BACKUPS_DIR`, `AUTO_BACKUP`, `tab-backup`,
`/settings/backup` and `/settings/restore` are all unused.

### 4.2 Making a backup

One **backup lock** covers making and restoring, in this process and in any other copy
of the app: an exclusive SQLite transaction on `backups/lock.db`, taken without waiting.
It needs no new dependency, works on every system, and ends with its process. The daily
copy skips its turn when the lock is taken; a button press answers "A backup or restore
is already running." Measured 2026-12-23 (SQLite 3.55.0, Linux): a second connection and
a second process were refused at once, and killing the holder freed it.

The steps below are for the daily copy and the button. A restore's safety copy runs
steps 1 to 4 with the backup lock and `photos.change_lock` already held, and keeps both:
neither can be taken twice, and a gap would let a photo change before the swap.

1. Delete this module's own leftover temporary files. Refuse when the disk has less
   free space than twice the database and photos together, plus 50 MB.
2. Hold `photos.change_lock`. Copy the live database to a temporary file with
   `sqlite3.Connection.backup`, on a connection of its own. Copy each photo the
   *copied* `contact_photos` and `trash` tables name into a temporary zip in `BACKUPS_DIR`.
   Release the lock. So the photos match the database. A contact save in that moment
   waits for the photos to be read, no longer.
3. Set the copy to `journal_mode=DELETE`, so it is one file. It must pass
   `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Add it and the manifest.
4. Close the zip, flush it to disk, and read every entry back (`ZipFile.testzip`).
   Only then rename it to its final name, which must not exist yet.
5. Prune (§4.4).

A photo that is missing, damaged, too large or cannot be read is left out, logged, and not counted in
the manifest: the contacts matter more than one picture. Any other error removes
the temporary files and leaves every existing backup alone.

Measured 2026-12-23 (Python 3.13.18, SQLite 3.55.0): a WAL database copied this way
and switched to `DELETE` leaves a single file.

### 4.3 The daily copy

An `after_request` hook in `create_app` runs on a GET answered with an HTML page. When no
readable `daily` backup is dated today (UTC), it registers the copy with
`response.call_on_close`. Once a copy exists the answer is remembered for that day, so the
folder is not read on every request. Photos and other files must not trigger it: measured
2026-12-23, Werkzeug 3.1.9 never runs the callback on a `send_from_directory` answer.

- **No start-up cost, and no new thread.** The copy runs at the end of that
  request, on the thread the server already gave it, so DESIGN §7.2 holds.
  Measured 2026-12-23 (Flask 3.1.3, Werkzeug 3.1.9, `threaded=True`): with a 1.5 s
  callback the client had the whole body in 0.01 s, and the server had sent
  `Connection: close`, so no later request waits behind it.
- The application context is gone by then, so the copy takes the paths from the
  config and never calls `get_db`.
- **An empty address book makes no daily copy.** Otherwise a lost database would
  fill the list with empty copies and push out the good ones.
- **On failure** the app works as before. The error is logged, and every page shows
  a notice until a backup succeeds: "The automatic backup did not work: ⟨reason⟩.
  Your contacts are not affected. See Settings, Backup." The reasons are: the disk
  is full, the folder cannot be written, the contacts file is damaged, or "see the
  log". It is tried again an hour later, on the next page.
- The key `AUTO_BACKUP` is true in `Config` and read as false when absent, so a test
  app makes no copies unless it asks.

### 4.4 How many are kept

The newest 14 daily, 5 manual and 5 before-restore backups. Each kind is counted
alone, so pressing the button never pushes out a daily copy. Pruning runs only after
a new backup has passed step 4, and never deletes that new one, whatever the clock
said. In a restore it runs last, and spares the file being restored.

### 4.5 Restoring

`restore(config, live, name)`, where `live` is the request's own connection with no
transaction open. `name` must be one that §4.1's listing returns, so no request text
reaches a path. Steps 1 to 4 change nothing the user has.

1. **Take the locks**: the backup lock, then `google_sync._sync_lock` through a small
   context manager in `google_sync`, without waiting. A running sync means "A sync is
   running. Wait for it to finish, then restore." A sync started during a restore is
   refused by the same lock. It covers this process only (§6).
2. **Check and unpack** into a fresh `restoring/`. Refuse, saying why, unless all hold:
   - every entry is one of §4.1's, no photo is larger than `photos.MAX_PHOTO_BYTES`,
     and the manifest's `format` is 1. A higher one gets the "newer version"
     message below;
   - every entry's checksum is right, and each photo's first bytes match its type;
   - the database passes step 3 of §4.2;
   - its `schema_version` lists no migration this app lacks. If it does: "This backup
     was made by a newer version of Contact List. Update the app, then restore it."
   - the disk has free space for four times the larger of the backup's contents and
     the present data, plus 50 MB.
3. **Bring it up to date**: run the missing migrations, `models.backfill_lookup`,
   `models.backfill_tag_keys` and `models.backfill_extra_keys` (CL-0299) on the unpacked database. `db.init_db`'s loop moves into
   `db.migrate(connection)`, which both use.
4. **Take `photos.change_lock` and hold it to the end of step 6.** Make the
   before-restore backup of the present state. If it fails, stop. Here a photo that exists
   but cannot be read is a failure too, naming its contact: step 6 would delete the only
   copy. Then settle the Google links (§4.6) in the unpacked database, and flush it and
   the unpacked photos to disk. Last, create the file `ready`, holding two names: the backup being restored and
   the before-restore backup just made.
5. **Swap the database.** Set `synchronous=FULL` on `live`, then copy the unpacked
   database *into* it with `sqlite3.Connection.backup`. SQLite does that in one
   transaction: it is all there or not at all, and no file is replaced under an open
   connection.
6. **Swap the photos.** Write each unpacked photo with `photos._atomic_write`. Then
   delete from `PHOTOS_DIR` the other files named like the app's photos, and every
   thumbnail. Flush the new photos to disk: `_atomic_write` does not.
7. Delete `ready`, then `restoring/`. Prune, sparing both backups `ready` named. Say how
   many contacts are back, and that the state before is in the list as "Before a restore".

**A crash part-way.** `ready` exists only while steps 5 and 6 run. At the next start
`create_app` calls `backup.finish_restore(config)` once the folders are set and before
`init_db`. It takes the backup lock first, and does nothing when another copy of the app
holds it. An error here never stops the start. With `ready` there it does steps 5 to 7
again, which end the same however often they run. Without it, it deletes `restoring/`: nothing had been changed.

**An error part-way**, in steps 5 to 7 or in `finish_restore`, deletes `ready` and the app
carries on. A later start must never repeat a restore over newer edits. Every page
then shows: "The restore did not finish. Restore again from Settings, Backup."

Measured 2026-12-23 (Python 3.13.18, SQLite 3.55.0), copying into a WAL database:
a process killed half-way left the old contents and a clean `integrity_check`;
another connection's open read kept the old rows, then saw the new ones; the target
stayed in WAL mode; the copy waited for another connection's write to end; and it
raised `OperationalError` when the target connection had a transaction open.

### 4.6 What a restore does to Google sync

Sync only runs when the user presses the button, so nothing below happens until then.
All of it is done in the unpacked database, in step 4. "Present" is the live database.

| Stored state | After the restore | Why |
|---|---|---|
| `sync_state.sync_token` | cleared | An old token returns each deletion since the backup, and the sync would delete those contacts again. Without one Google sends its full list, which holds no deletions. |
| `google_seen`, `push_echoes` | emptied | With a full list, only contacts named here are looked for as deleted (`google_sync._unlisted_contacts`). |
| `sync_state.last_synced_at`, `contact_edits`, `sync_pending`, `sync_no_time` | kept as backed up | They say which edits were not yet sent. The usual rule, newest edit wins, still settles each. |
| `contact_photo_sources` | kept as backed up | It matches the restored photos, so a sync does not fetch again a Google photo that has not changed. |
| `google_id` and `etag` of a contact in both databases | the present values, empty included | The present link is newer: the contact may have been sent to Google, or renamed by it, since the backup. |
| `google_id` of a contact only in the backup | the link it has now if it is in the present trash, else the backup's; the contact marked in `sync_pending` with `since` = the backup's `last_synced_at` | The next sync asks Google for it by name. If Google has it, newest wins. If not, the sync unlinks it and the one after creates it on Google again. |
| `creates_sent` | contact in both: the present row if there is one, and no other. Contact only in the backup, with no link: a new row with `sent_at` = now | A contact deleted here since may have been sent to Google first; for one in both, the present database knows. `google_sync._link_lost_creates` then links Google's copy with the same name, email and phone instead of adding a second one. |
| `sqlite_sequence` for `contacts` | the larger of the two | An id is never used twice, so an old open tab or cached photo cannot show another person. |

- A contact is **in both** when its `id` and `created_at` are the same.
- A contact in the backup's trash also takes the link it has now (CL-0300).
- `google_id` is unique. When a present link is already held by another restored
  contact, the contact in both keeps it and the other becomes unlinked.
- The identity in `creates_sent` comes from `google_sync._person_body_for_push` and
  `_sent_identity`, through one function added to `google_sync`.
- **One change outside the restore:** `models.forget_google_account` stops emptying
  `creates_sent`. A user who reconnects between the restore and the sync would lose these
  rows and get duplicates. With another account the rows do no harm: one links only
  to a contact with the same name, email and phone, and otherwise delays sending by
  up to `_GOOGLE_LAG`. This changes the two-way sync spec's "Connecting to Google clears
  the table" (§11).

**What the user sees at the next sync.** Contacts changed or added on Google since the
backup arrive again, because Google's copy is newer. So do contacts deleted here but
never on Google, as after any full list. A sync within `_GOOGLE_LAG` of the restore
leaves contacts with a new `creates_sent` row for the next one. And as after any full list,
a photo the user chose gives way to Google's, where Google has one for that contact. The
Restore dialog says the first; §15 asks about it.

Probed 2026-12-23 with the project's fake Google service: with `google_seen` filled, a
contact missing from the full list was deleted; with it emptied, it stayed. Marked
pending and gone from Google, it was unlinked by the first sync and created by the
second. An unlinked contact Google already had was doubled without a `creates_sent` row
and linked with one.

### 4.7 The Backup tab and routes

| Method | Path | Does |
|---|---|---|
| POST | `/settings/backup` | makes a `manual` backup |
| POST | `/settings/restore` | restores the form field `name` |

Both are in `routes/settings.py`, flash the result and redirect to
`/settings?tab=backup`. `tab` is checked against the page's own tab names and picks the
tab that opens. The global CSRF, Host and Origin checks apply unchanged.

A **Backup** tab sits before Server, outside the settings form as Server is.
`static/app.js` hides the Save row by the name `tab-server`; it must hide it here too. The
tab shows:

- when the last backup was made, and a **Back up now** button;
- the list, newest first: date, kind (Daily, Made by you, Before a restore),
  contacts, photos, size, and a **Restore** button;
- the folder's path, with: "These copies are on this computer. Copy the newest one to
  a USB stick now and then, in case the disk fails."

Restore uses the existing `data-confirm` dialog: "Replace all your contacts, photos and
settings with the copy from ⟨date⟩ (⟨n⟩ contacts)? What you have now is saved first,
so you can undo this. The next Google sync brings back newer changes from Google."

## 5. Invariants

All tests are in the new `tests/test_backup.py`, on the `app` fixture, whose paths are all
under `tmp_path`.

- **INV-1** — A backup's entries are exactly the manifest, the database and the photos
  the database names; no byte of the credentials, token or secret key files is in it.
  *Test:* `test_backup_holds_only_contacts_and_photos`, with a marker string in each
  secret file and a stray file in the photos folder.
  *Breaks when:* the copy walks the config folder or the photos folder.
- **INV-2** — A failed backup leaves the folder's backups byte for byte as they were and
  no file that lists as a backup.
  *Test:* `test_failed_backup_changes_nothing`, failing in turn the database copy, a zip
  write, the read-back and the rename.
  *Breaks when:* the zip is written under its final name, or pruning runs first.
- **INV-3** — Pruning keeps §4.4's numbers per kind, and never deletes the new backup or
  a file that is not a backup of this app.
  *Test:* `test_prune_keeps_its_own_counts`, with 15 daily files dated in the future, a
  renamed copy, a damaged zip with a matching name and a stranger's zip.
  *Breaks when:* the new file is older by name than the rest, or a loose name pattern is used.
- **INV-4** — The first page of a day is answered before its copy starts, a second page
  that day starts none, and an empty address book makes none.
  *Test:* `test_daily_copy_follows_the_first_page`, which reads the response before closing
  it and checks no file exists yet.
  A photo fetched first starts none and does not use up the day.
  *Breaks when:* the copy runs inside the request or on every page, or is hung on a file answer.
- **INV-5** — After a failed daily copy the pages still answer 200 and show the notice, and
  a later success removes it.
  *Test:* `test_failed_daily_copy_is_shown`, with `BACKUPS_DIR` an ordinary file, then a folder.
  *Breaks when:* the error leaves the callback, or is only logged.
- **INV-6** — A restore gives back the contacts, custom fields, tags, settings and photo
  bytes as they were at the backup, and the before-restore backup gives back the
  replaced state the same way.
  *Test:* `test_restore_and_undo`, with a contact added, edited and deleted and a photo
  replaced by one of another type after the backup.
  *Breaks when:* an old photo or thumbnail stays, or the safety copy is made after the swap.
- **INV-7** — A refused restore changes no contact and no photo.
  *Test:* `test_refused_restore_changes_nothing`, one case each: a name not in the list
  (`../x.zip`), a flipped byte, an extra entry `../evil`, a photo that is not an image, an
  unknown migration, a held sync lock, a failing safety copy, and a present photo that
  cannot be read.
  *Breaks when:* any check of §4.5 step 2 is missing or runs after step 5.
- **INV-8** — An older backup is brought to the present schema before the swap.
  *Test:* `test_older_backup_is_migrated`, with a database built from the first ten migrations.
  *Breaks when:* the swap relies on the next start to migrate.
- **INV-9** — A process killed at any point of a restore has, after the next start, either
  the whole old state or the whole restored one, photos included.
  *Test:* `test_killed_restore`, a child process that calls `os._exit` before `ready`, after
  `ready`, after the database swap and half-way through the photos.
  *Breaks when:* `ready` is written early or deleted before the photos are done.
- **INV-15** — A second copy of the app that starts during a restore leaves it alone, and the
  file being restored is never pruned, even when the restore is finished by the next start.
  *Test:* `test_restore_is_left_alone_and_its_source_kept`, with the lock held by another
  connection while `finish_restore` runs, then a killed restore of the oldest kept backup.
  The before-restore backup stays too, with five later-dated ones already there.
  *Breaks when:* the lock is a `threading.Lock`, or `ready` does not name both files.
- **INV-10** — An error after `ready` leaves no `ready` file, so a contact edited afterwards
  survives the next start.
  *Test:* `test_failed_restore_is_not_repeated`, failing a photo write.
  *Breaks when:* only success deletes `ready`.
- **INV-11** — The first sync after a restore deletes no restored contact.
  *Test:* `test_sync_after_restore_deletes_nothing`: a synced contact is backed up, deleted
  by a sync, restored, then synced against a full list without it. A second sync creates
  it on Google once.
  *Breaks when:* the old token or `google_seen` is kept, or the contact is not marked pending.
- **INV-12** — A contact sent to Google after the backup is not doubled, here or there.
  *Test:* `test_sync_after_restore_makes_no_duplicates`, one case each: still in the present
  database with its email since changed; deleted from it; deleted, with `/sync/authorize`
  run before the sync; and renamed by Google since the backup.
  *Breaks when:* the present link is not carried over, no `creates_sent` row is written, or
  connecting empties that table.
- **INV-13** — Both routes refuse a POST without the CSRF token, and neither answers a GET.
  *Test:* `test_backup_routes_need_the_token`.
  *Breaks when:* a route is added outside the global check or accepts GET.
- **INV-14** — The backups folder is 0700 and every file made in it 0600, whatever the umask.
  *Test:* `test_backups_are_private`, with umask 0, also looking at `restoring/` (skipped on
  Windows, which has no such modes).
  *Breaks when:* a file is made with plain `open` or `ZipFile.extract`.

**Trust boundary.** A backup file may have come from another computer, so §4.5 step 2
checks it before use. It is not treated as hostile beyond that: whoever can write in
this 0700 folder can already change the contacts themselves.

## 6. Failure modes

| What goes wrong | What happens |
|---|---|
| The disk is full, or the folder is read-only | No backup; the old ones stay; notice (§4.3). A restore stops before it changes anything, or ends as "An error part-way". |
| The contacts file is damaged but opens | The copy fails its check, so a bad copy never replaces a good one. A restore stops, since it cannot save the present state; the message points to README's steps, next row. |
| The contacts file is so damaged that the app does not start | README: move every file whose name starts with `contacts.db` out of the folder, start the app, which then has no contacts, and restore from the Backup tab. |
| The app is stopped during a backup | A temporary file stays until the next backup removes it. |
| A contact is saved in another tab while a restore runs | A save in the moment between the safety copy and the swap is lost, or that tab shows an error page. Accepted: one user, well under a second. |
| A contact was sent to Google after the backup, then deleted here **and** changed on Google; or it was deleted here and Google has since given it another name of its own (`resourceName`) | It is not recognised and appears twice. The Duplicates page finds it. |
| A second copy of the app, on another port, syncs while this one restores | That sync can write its old state into the restored database, and the next sync may delete contacts again. Accepted: the launcher refuses a second copy on the same port, the sync and photo locks have this limit already, and the before-restore backup and the restored file both remain. |
| The user connects a different Google account after a restore | Contacts marked pending are not found there, so they are created in it. That is what a restored address book should do. |
| The computer's clock is wrong | The daily copy may come early or late. The new backup is never the one pruned. |

## 7. Tests

§5 names each test. Each must be seen to fail first, by leaving out the rule its
*Breaks when* names. The sync tests use the fake service in
`tests/test_two_way_sync.py`. `tests/test_lost_create_replies.py`'s
`test_connecting_forgets_what_was_sent` is turned round to match §4.6. A run outside
pytest sets `HOME` and `CONTACT_LIST_DB` to a scratch folder first, as CLAUDE.md says.

By hand, on such a scratch home with the packaged app on one system: back up, delete a
contact, restore, and see the dialog, the flash message and the photo. `test_app_js.py`
covers the Save row on the new tab.

## 8. Alternatives considered (and rejected)

- **A dated folder for each backup.** Not one step to copy to a stick, and making a
  folder appear whole takes more care than renaming one file.
- **Copying at launch**, before serving or on the main thread before the tray. The
  first slows the start, the second delays the icon, and both miss an app left running.
- **A background thread or timer.** DESIGN §7.2 forbids it.
- **Restore by staging and restarting the server.** If the restart fails, the staged
  restore waits and later overwrites newer edits.
- **Replacing `contacts.db` with a rename.** Open connections and the `-wal` file belong to
  the old file, and Windows refuses to replace an open one.
- **Keeping the old sync token.** Google would send the deletions again.
- **Making every restored contact win over Google.** One press would overwrite every
  newer change made on the phone. See §15.
- **Turning sync off after a restore.** The user would have to connect again, and the
  same questions return when they do.
- **Hard links for unchanged photos.** They save space, but editing one photo file
  outside the app would change it in every backup.

## 9. Out of scope

- A second copy off this computer, such as a USB stick or cloud folder — deferred; not
  yet queued (§15).
- Restoring one contact, or viewing a backup's contents — deferred; not yet queued.
- Encrypting backups — deferred; not yet queued. They are as private as the database.
- Choosing the time, number or folder — none planned.
- `python app.py` and the launcher behave the same; no launcher change is needed.

## 10. What checks this

| Rule | What catches a breach |
|------|----------------------|
| INV-1 to INV-15 | Partial: the `tests/test_backup.py` test each one names, once written. INV-9 kills a process; it does not cut the power, so the flush to disk is not covered. INV-11 and INV-12 use a fake Google, not the real one. |
| §4.2 the free-space check | **nothing** — a guess to give a clear message early; the real guard is INV-2 and INV-10 |
| §4.7 the Save row | `tests/test_app_js.py`, a page-script test, once extended |
| §4.7 wording and the dialog | **nothing mechanical** — the hand check in §7 |
| A later table that names files on disk is added to the backup | **nothing** — whoever adds one must extend §4.2 step 2 |

## 11. Cross-doc impact

- **DESIGN.md** — §6.3 (what a backup holds, its modes), §7.2 (the daily copy runs at the
  end of a request, not on a thread), §9 (two routes), §4.3 (`creates_sent` is also
  written by a restore).
- **docs/specs/2026-07-02-two-way-google-sync.md** — "Connecting to Google clears the
  table" goes, and the paragraph gains the restore's rows.
- **README.md** § Your data and backups — the Backup tab, moving to a new computer, and
  §6's steps for an app that does not start. The manual copy stays as the way to keep
  the Google sign-in too.
- **CHANGELOG.md** — an entry.

## 12. Cold-eyes loop log

Rows live in [../reviews/CL-0301-backup-and-restore-loop-log.md](../reviews/CL-0301-backup-and-restore-loop-log.md).

## 13. Resource cost

- **Disk:** at most 24 backups (§4.4), each about the size of the database and photos.
- **Memory:** one photo at a time, at most `photos.MAX_PHOTO_BYTES`.
- **Dependencies:** none; `sqlite3`, `zipfile` and `json` are in the standard library.

## 14. Migration / compatibility

No new table. `format` in the manifest is 1; a release that changes the layout raises it
and still reads 1. Any backup stays restorable while the migrations it lacks are in
`migrations/`, so shipped migration files are never removed or renamed.

## 15. Open questions

Neither blocks building; the recommendation is what §4 describes.

1. **After a restore, who wins when Google has a newer version of a contact?**
   Recommended: Google, as in every sync today. Phone changes made since the backup are
   kept, but a wrong edit that already reached Google comes back at the next sync and must
   be corrected again by hand.
2. **Should copies also go to a second place, such as a USB stick or cloud folder?**
   Recommended: not in this item. The tab reminds the user to copy one across; if that is
   not enough, a second folder becomes its own item.
