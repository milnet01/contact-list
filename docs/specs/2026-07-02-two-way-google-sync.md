# Two-Way Google Sync — Design (CL-0033)

Status: Implemented, released in 1.0.0. One external-API assumption (People `get`
returns a CONTACT-source `updateTime` when `metadata` is requested) is confirmed
at runtime with a safe Google-wins fallback.
Date: 2026-07-02
Target release: **v2.0** (DESIGN.md §13 already lists v2.0 as "Bidirectional
Google sync").

This spec implements **DESIGN.md §8.3 "Future: Bidirectional Sync (v2+)"**, which
already states the plan: "Requires `contacts` scope (not `contacts.readonly`);
track `updated_at` locally and compare with Google `etag`; last-write-wins with
user confirmation on conflicts." The maintainer's decision (in-session 2026-07-02)
**refines** the conflict rule from "last-write-wins with user confirmation" to
**automatic last-write-wins by timestamp** (newest edit wins, no per-conflict
prompt), with a **post-sync report** of what was pushed and how each conflict was
resolved.

A second maintainer decision (in-session 2026-07-02) folds in an **honest
"last edited by you" timestamp**: today `contacts.updated_at` is bumped by both
user edits **and** the sync pull, so it cannot answer "when did *I* last edit
this?". This spec adds a dedicated local-edit timestamp the sync **never** writes
(this spec's §4), which (a) powers an honest "Last edited" display and (b) makes
the two-way conflict logic simpler and more trustworthy than the previous
draft's compute-at-sync-time trick. It also surfaces these times more widely:
**last-synced in the footer** (every page) and **edited-time in the contact
list** (this spec's §8).

This spec amends the following **DESIGN.md** sections in the same change-set as
the implementation:

- **§1** — already claims "bidirectional Google Contacts integration"; no wording
  change needed, but this feature is what makes it true.
- **§4 (Data Model)** — adds a **new `### 4.x contact_edits` Table** subsection
  (one row per contact, `edited_at`); no new column on `contacts`. It reuses the
  **companion-table pattern** of the CL-0026 `contact_photos` table
  (`migrations/005_photos.sql`) — *pattern only*, not its columns: `contact_edits`
  carries `edited_at`, not `contact_photos`'s `updated_at`. (DESIGN §4 currently
  documents only `contacts`/`custom_fields`/`sync_state`; `contact_photos` (005) and
  `import_profiles` (004) were added by later migrations without §4.x subsections —
  a pre-existing DESIGN drift, independent of this feature. This change adds the
  `contact_edits` subsection; documenting the two already-shipped tables is optional
  cleanup, not required by this spec.)
- **§4.4 (Schema Conventions)** — that section states "New tables must include
  `created_at` and `updated_at`." **No existing table meets it** (verifiable
  directly in `migrations/`: `custom_fields` has only `created_at`; `contact_photos`
  and `import_profiles` have only `updated_at`; `sync_state` has neither) — so the
  convention is already aspirational, **regardless of whether the two undocumented
  tables above ever get §4.x subsections**. `contact_edits` deliberately carries
  **only** `edited_at`. Amend §4.4 to permit a table whose sole purpose is one
  domain timestamp to name that column instead of the generic pair. (This amendment
  stands on its own — it does not depend on the optional §4.x documentation above.)
- **§6.2 (Security → Google OAuth → Scopes row)** — "Request only
  …`contacts.readonly`… Upgrade to `.contacts` only if write-sync is added." This
  spec **is** that upgrade; the scope becomes
  `https://www.googleapis.com/auth/contacts`. (Security is §6, not §5 — §5 is
  Architecture.)
- **§8.2 (Sync Strategy)** — replace the "Import direction (v1): Google → Local
  only" bullet with "**Sync direction (v2.0): bidirectional** — pull all changed
  Google contacts; push local-only contacts (create) and locally-edited linked
  contacts (update); deletions are **not** pushed (this spec's §2)"; and replace
  the "Conflict resolution: … Local-only contacts are never pushed" text with
  "**Conflict resolution: automatic last-write-wins by `updateTime` (this spec's
  §7); local-only contacts ARE pushed as new Google contacts.**"
- **§8.3** — this spec realises it; its two mechanism bullets are refined: "Track
  `updated_at` locally and compare with Google `etag`" becomes "track a dedicated
  `edited_at` (this spec's §4) and compare `updateTime` timestamps; the `etag` is
  the write-time precondition backstop, not the conflict signal", and "Last-write-
  wins **with user confirmation**" becomes "**automatic** last-write-wins by
  timestamp, with a post-sync report" (no per-conflict prompt).
- **§9 (Routes)** — `/sync/start` changes from "Trigger Google import" to "Trigger
  Google sync (import **and** export)"; no new route (this spec's §11).
- **§13 (Versioning)** — the v2.0 row reads "Bidirectional Google sync, REST JSON
  API". **Split it**: edit the v2.0 row to read just "Bidirectional Google sync"
  (what this spec ships) and **move "REST JSON API" to a new `v2.2` row** (deferred,
  this spec's §15), so the v2.0 line does not overstate what v2.0 delivers.

**No new pip dependency.** All People API write calls use the existing
`google-api-python-client` service object. Direct runtime deps stay at **6**
(Dependency Budget, DESIGN.md §3). **One schema migration** is added — a
`contact_edits` companion table (this spec's §4) — following the idempotent
`CREATE TABLE IF NOT EXISTS` pattern the runner requires.

Sections: [1 Overview](#1-overview) · [2 Scope & non-goals](#2-scope--non-goals) ·
[3 OAuth scope upgrade](#3-oauth-scope-upgrade--re-consent) ·
[4 Local-edit timestamp](#4-local-edit-timestamp-honest-last-edited) ·
[5 Sync algorithm](#5-sync-algorithm) ·
[6 Field mapping & multi-value preservation](#6-field-mapping--multi-value-preservation) ·
[7 Conflict resolution](#7-conflict-resolution-timestamp-lww) ·
[8 UI: report, footer & list times](#8-ui-post-sync-report-footer--list-times) ·
[9 Error handling & idempotency](#9-error-handling--idempotency) ·
[10 Security](#10-security) · [11 Routes](#11-routes) ·
[12 Files & size budget](#12-files--size-budget) · [13 Testing](#13-testing) ·
[14 Invariants](#14-invariants) · [15 Out of scope](#15-out-of-scope-v20).

## 1. Overview

Today `google_sync.sync_contacts` is **pull-only**: it reads changed contacts
from Google (delta via `syncToken`) and upserts them locally. This feature adds a
**push** phase to the same user-triggered "Sync now" action so that, after the
pull, the app sends local changes back to Google:

- **New local contacts** (no `google_id`) are **created** on Google.
- **Locally-edited contacts** that are linked to Google are **updated** on Google.
- **Conflicts** (the same contact changed on both sides since the last sync) are
  resolved **automatically: the newest edit wins**, compared by timestamp.

Deletions are **not** pushed in v2.0 (this spec's §2, §15). Single-user, localhost,
user-triggered, no background threads (DESIGN.md §7.2 — sync adds no threads).

> **Pre-implementation gate (one external-API assumption).** The conflict logic
> (§7) reads each contact's Google-side last-edit time from
> `metadata.sources[type==CONTACT].updateTime` on a `people().get()` — a field the
> People API is expected to return when `personFields` lists `metadata` (CL-0318).
> This is the single dependency not verifiable from this repo. Confirm it on the
> live API before trusting §7's last-write-wins; if the field is ever absent, §7's
> defined fallback is **Google-wins** (never overwrite Google when we can't prove
> our edit is newer), so the feature degrades safely rather than incorrectly.

## 2. Scope & non-goals

**In scope (v2.0):**

1. Push-create every local-only contact (`google_id IS NULL`) to Google.
2. Push-update every Google-linked contact edited locally since the last sync.
3. Automatic timestamp last-write-wins on conflicts, with a post-sync report.
4. OAuth scope upgrade `contacts.readonly` → `contacts`, with re-consent handling.

**Explicit non-goals (kept out to bound risk — §15):**

- **No contact deletions pushed to Google.** Deleting a linked *contact* locally
  leaves it on Google. This is about whole contacts, not about fields: clearing a
  managed field on a contact that still exists **is** pushed, per §6.1 (CL-0064).
  Because sync is delta (`syncToken`), a deleted-locally contact does
  **not** silently reappear on the next normal sync (Google only returns *changed*
  contacts). A contact this app has just written to Google is a changed one, so it
  is remembered and not added again (§5 Step 1, CL-0295). Nor is one the user deleted or merged away while it is in
  the trash (CL-0300 spec §4.4). After that it can
  reappear on a **full re-sync** (expired token), or when it is later changed on
  Google. This
  trade-off was the maintainer's choice ("edits + new contacts", not "everything
  incl. deletions") and is stated to the user in the §8 report and the README.
  **This narrows CL-0033's original ROADMAP scope**, whose body/Layman line
  promised pushing "deletions" and listed `deleteContact`; the ROADMAP item is
  re-scoped to v2.0 = edits + creates (deletions tracked as future work, §15) when
  this spec lands, so the roadmap and spec do not contradict.
- **No per-contact "don't sync" opt-out.** The chosen policy is "new contacts
  become Google contacts", so **all** local-only contacts are pushed — including
  ones created long before this feature shipped. The first two-way sync therefore
  performs a **one-time bulk create** of every local-only contact. This is the
  intended behaviour; a future opt-out flag is §15.
- **No multi-value editing.** The app models one email and one phone per contact;
  it never *edits* a contact's *secondary* emails/phones on Google, and §6
  guarantees it never *deletes* them either.

## 3. OAuth scope upgrade & re-consent

`SCOPES` changes from `['https://www.googleapis.com/auth/contacts.readonly']` to
`['https://www.googleapis.com/auth/contacts']` (read-write; this single scope
covers reading too, so `contacts.readonly` is dropped, not added-to). The constant
is currently **duplicated** as two independent literals (`google_auth.py` module
top and `google_sync.py` module top). **Eliminate the duplication (mandatory, not
optional):** define `SCOPES` **once** in `google_sync.py` and have `google_auth.py`
do `from google_sync import SCOPES`. Then there is a single literal and INV-5 holds
by construction — no two values *can* diverge. (`google_auth.py` runs as a
subprocess from the same package dir, so the import resolves; if that import is
undesirable, put `SCOPES` in a tiny shared module both import. Do **not** leave two
hand-maintained literals.)

**Re-consent is mandatory and must be detected, not assumed.** An existing
`token.json` was minted for the read-only scope and cannot authorise writes. The
current `_load_credentials` (`google_sync.py`) does **no** scope check at all, so
this guard is **net-new code**, not a tweak to an existing check.

- **One shared file-scope probe helper.** Add a single private helper
  `_token_has_write_scope(config) -> bool`: the token file exists **and** a probe of
  its **own recorded scopes** includes the write scope. Both `_load_credentials` and
  `needs_reconsent` call this one helper (do **not** route detection through
  `_load_credentials`, which returns `None` for *both* "no token" and "legacy token"
  and so cannot tell them apart). The probe:
  `probe = Credentials.from_authorized_user_file(path)` (scopes **omitted** →
  `probe.scopes` reflects the token file's stored scopes; verified against the
  library) then `probe.has_scopes(SCOPES)`. A token file lacking a `scopes` key at
  all (`probe.scopes is None`) → `has_scopes` False → treated as needs-reconsent
  (same path as legacy). **The trap this avoids:** `has_scopes` inspects
  `creds.scopes`, and `Credentials.from_authorized_user_file(path, SCOPES)` sets
  `creds.scopes` to the **argument** — so building creds with the new write `SCOPES`
  and calling `has_scopes(SCOPES)` returns **True tautologically**, masking a legacy
  token (confirmed against the installed library). The probe must therefore omit the
  scopes arg. `has_scopes` and the no-scopes-arg file-read behaviour are verified on
  the installed 2.55.x and are stable in `google-auth` 2.x (the pin is `>=2.0,<3.0`;
  do not hard-depend on a patch version).
- **How the two auth calls use the probe.** `_load_credentials`: if a token file
  exists but `not _token_has_write_scope(config)`, return `None` (unusable — same as
  no token) so nothing attempts a write that 403s; otherwise load with `SCOPES` as
  today (that object keeps `SCOPES`, which refresh needs — **do not** strip them).
  `is_authenticated(config)` keeps its shape (`creds = _load_credentials(...)`;
  `creds is not None and creds.valid`) and so is False for a legacy token *by
  construction*. It also catches `GoogleUnreachable` and returns True (below). `needs_reconsent(config) -> bool` returns `token-file-exists AND
  NOT _token_has_write_scope(config)` — True only for a legacy/insufficient token,
  False for no-token — so the `/sync` route can render "Reconnect to Google (new
  permission needed)" for a legacy token vs the plain "authorise" prompt when no
  token exists.
- **An outage is not a lost grant (CL-0070).** A token refresh can fail two ways,
  and only one means the user must reconnect. `google-auth` raises
  `TransportError` when the request never reached Google, and `RefreshError`
  with `retryable=True` when Google answered that the failure is temporary.
  Both are an **outage**: `_load_credentials` raises `GoogleUnreachable` (a new
  exception in `google_sync.py`) and leaves the token file alone. A
  `RefreshError` with `retryable=False` — `invalid_grant`, a revoked or expired
  refresh token — is a **lost grant** and returns `None`, as every refresh
  failure did before. This is DESIGN.md §6.2's "re-auth on persistent
  `RefreshError`". During an outage `is_authenticated` returns True, so the
  `/sync` page offers Sync rather than Connect; `sync_contacts` returns
  `SyncResult(error="Couldn't reach Google. Check your connection and try
  again.")`; and `revoke_credentials` removes the local token without the
  revoke call, as it already does when the revoke itself fails.
- **Re-auth path:** the `/sync` template gains a **Reconnect button** (new UI) that
  POSTs to the existing `/sync/authorize` route (`routes/sync.py`; the route is
  unchanged), which runs the **standalone `google_auth.py` script as a subprocess**.
  Its `InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)` picks up the
  new scope automatically once `google_auth.py`'s `SCOPES` is bumped, so re-running
  mints a read-write `token.json`. No other change to that script.

**Downgrade note:** requesting `contacts` when the user only wants import is a
real permission increase. It is unavoidable for write-sync and is disclosed on the
`/sync` page and in the README (the app still only ever pushes the fields it
manages — §6 — and never deletes a contact — §2; clearing one of the three
clearable fields is pushed, §6.1).

## 4. Local-edit timestamp (honest "last edited")

**Requirement:** the push phase must know which local contacts were edited by the
**user** since the last sync — and the UI must show an honest "you last edited
this" time. `contacts.updated_at` cannot serve either: it is bumped by **both**
user edits (`create_contact`/`_write_contact`) **and** the sync pull
(`_upsert_person`), so it conflates "you changed it" with "a sync refreshed it".

**Design: a dedicated `edited_at` the sync never writes.** Store the last
*user* edit in a companion table — **not** a new column on `contacts`, because the
migration runner requires every migration to be idempotent and SQLite has no `ADD
COLUMN IF NOT EXISTS` (the exact rationale that shaped `contact_photos`, CL-0026).

`migrations/006_contact_edits.sql`:

```sql
CREATE TABLE IF NOT EXISTS contact_edits (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    edited_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
```

`006` is the next free migration number — the full existing set is `001_initial`,
`002_add_indexes`, `003_settings` (a `settings` table), `004_import_profiles`,
`005_photos`, with `005` the highest (re-verify at implementation time and renumber
if an earlier-unreleased migration lands first; §12's `006` filename inherits this
caveat). `ON DELETE CASCADE` (with the `PRAGMA foreign_keys = ON` that `db.py
get_db` already sets — and the migration runner `init_db` shares `get_db`, so FKs
are ON during migrations too) auto-removes the row on contact delete. The migration is **just** the `CREATE TABLE IF NOT EXISTS`,
which is trivially idempotent.

**No backfill — deliberately.** Existing contacts get **no** `contact_edits` row at
migration time; `edited_at` stays absent until the user genuinely edits the contact
after upgrade. Backfilling from `updated_at` was rejected because `updated_at` is
contaminated by the pull (§ intro): a synced-but-never-user-edited contact would be
handed a fake "edited" time (the last sync's time), reintroducing exactly the
dishonesty this feature removes. So a never-user-edited contact — imported or
pre-existing — honestly has **no** last-edit time (the display shows nothing, §8.2;
dirty detection never flags it, below). The cost is only that a *pre-upgrade* user
edit to a Google-linked contact isn't retroactively pushed on the first two-way
sync; the user re-touching it makes it dirty. Accepted.

**Write rule (the one invariant that makes it honest, INV-1):** `edited_at` is
upserted to `now`, or to the last sync's time when the clock is behind it
(CL-0346), by **exactly** the user-facing writers in `models.py`, via a
single private helper `_mark_edited(db, contact_id)` called inside the caller's
existing `with db:` transaction (no extra commit):

(Note `create_contact` and `import_contact`'s create branch each do a **direct**
`INSERT INTO contacts`, not via `_write_contact`, so all three writers need their
own `_mark_edited` call — putting it only in `_write_contact` would miss creates.)

- `create_contact` — always (a new user-entered contact).
- `_write_contact` — always; this covers `update_contact` **and** `merge_contacts`
  (both compose it). `merge_contacts` marks **only the survivor** (its single
  `_write_contact(survivor_id, …)` call); the losers go to the trash and their
  `contact_edits` rows vanish by `ON DELETE CASCADE` — correct, the survivor is the
  edited row.
- `import_contact` — it has **two** branches (verified against `models.py`); mark
  edited only where data actually changes, **not** on a no-op match:
  - **create branch** (`match_id is None`, always `INSERT`) → mark.
  - **additive-update branch** — mark **iff** either sub-condition fired: the core
    `UPDATE` ran (`(new_email, new_phone, new_notes) != current`) **or** custom
    fields were added (`to_add` non-empty). Both guards must be tested (the two are
    independent in the code); a pure no-op match (nothing filled, nothing added)
    must **not** move `edited_at` (it wasn't an edit).

`edited_at` is **never** written by `google_sync._upsert_person` (the pull). Note
the pull *does* call one model helper — `set_contact_photo` (via
`_store_person_photo`, which `sync_contacts` runs after each page commits) — but
that writes `contact_photos`, not `contact_edits`, and never calls `_mark_edited`;
so the pull leaves `edited_at` untouched (INV-1 holds).
Combined with the no-backfill decision above, a contact the user has never edited —
imported or pre-existing — has **no** `contact_edits` row (`edited_at` is NULL),
correctly "not edited by you", for **all** contacts (not just post-migration ones).

**Dirty detection for push** then reads this clean signal (no snapshot-ordering
subtlety, because `edited_at` is immune to the pull):

```sql
SELECT last_synced_at FROM sync_state WHERE id = 1;          -- prev_sync (may be NULL)

-- linked contacts the USER edited since prev_sync, plus those a sync left
-- pending (§9) -> candidates for push-update. `since` is the baseline the edit
-- dates from: the pending row's own, else prev_sync (§7 compares against it).
-- With a NULL prev_sync every linked contact with an edited_at is dirty, with a
-- NULL `since`. A first sync that stopped part-way, or a restored backup made
-- before it, leaves linked contacts without a baseline; the pull would
-- overwrite their edits (CL-0327). A NULL edited_at never matches.
-- `>=`, not `>`: an edit saved in the baseline's own second, after the last
-- sync committed, was never pushed (CL-0124).
SELECT c.id, c.google_id,
       CASE WHEN p.contact_id IS NULL THEN :prev_sync ELSE p.since END AS since
FROM contacts c
LEFT JOIN contact_edits e ON e.contact_id = c.id
LEFT JOIN sync_pending p ON p.contact_id = c.id
WHERE c.google_id IS NOT NULL
  AND (p.contact_id IS NOT NULL
       OR e.edited_at >= COALESCE(:prev_sync, ''));  -- dirty_linked

-- every local-only contact -> candidates for push-create (all of them, §2)
SELECT id FROM contacts WHERE google_id IS NULL;              -- local_only
```

`dirty_linked` rows carry **both keys** because its two consumers key differently:
Step-2 push works from the local `id`, while Step-1's pull-deferral must match the
pull's own `google_id` (the pull knows a person only by its `resourceName` /
`google_id`, never the local `id`). Step 0 therefore also materialises a
**`dirty_google_ids: frozenset[str]`** (the `google_id`s of `dirty_linked`, an
immutable snapshot) for the deferral (§5 Step 1). Data-access helpers to
fetch these sets and to read/format a contact's `edited_at` live in `models.py`
(§12).

## 5. Sync algorithm

`sync_contacts(config, db, region)` becomes a three-step orchestration inside the
existing function (one DB connection, one user action). A second call while one
runs is refused at once with `SYNC_RUNNING_MESSAGE`: two runs would each create
the same local-only contacts on Google (CL-0171).

**Step 0 — snapshot (§4).** Read `prev_sync` (the current `last_synced_at`) and
compute the `dirty_linked` + `local_only` id sets **now**, before Step 1 or Step 3
runs. `prev_sync` is captured here **specifically because Step 3 overwrites
`last_synced_at`** — and the dirty sets are computed once here and **never
recomputed** after Step 3 advances the baseline (recomputing post-Step-3 would find
zero dirty rows and skip the pushes). The snapshot runs inside
`BEGIN IMMEDIATE`, which waits for any edit still being saved, and also records
`started`, the current second. Every edit stamped before `started` is therefore
in the snapshot; Step 3 marks the later ones pending (CL-0124).

**Step 1 — Pull (existing loop, one change).** `_upsert_person` currently has the
signature `_upsert_person(db, person, region, config)` and matches an existing row
by `person['resourceName']` (= `google_id`). Give it one new parameter —
`_upsert_person(db, person, region, config, skip_google_ids: frozenset[str] = frozenset())`
— and, after the tombstone check below, `if person.get('resourceName') in
skip_google_ids: return None` (deferred, treated like the existing no-op returns). `sync_contacts` passes
`dirty_google_ids` (from Step 0) as `skip_google_ids`. Effect: a pulled person that
matches a locally-edited contact is **not overwritten** — the local edit survives
for Step 2 to resolve — while a brand-new Google contact, or a linked-but-not-dirty
one, is imported exactly as today. Keying is by `google_id` on both sides (that is
why Step 0 built `dirty_google_ids`, not just the local-`id` set). The per-contact
`SAVEPOINT` isolation and per-page commit are unchanged. All existing
`_upsert_person(...)` call-sites (including `tests/test_hardening.py`) keep working
because `skip_google_ids` defaults to empty. (CL-0070 later dropped `config`, which
only the photo fetch used: the signature is now
`_upsert_person(db, person, region, skip_google_ids=frozenset(),
not_added=frozenset())`.)

**An edit saved since Step 0 is deferred too (CL-0322).** Before applying each
page, the pull takes the write lock and adds the linked contacts edited at or after
`started` to `skip_google_ids`. The lock is held until the page commits, so no edit
lands in between. Such a contact is marked pending from `started`, and the next sync
resolves it: a Google change made after `started` still counts.

**A delete tombstone is checked before the deferral (CL-0070).** A pulled person
with `metadata.deleted` set is handled first:

- **Not edited here** (`resourceName` not in `skip_google_ids`): the local contact
  goes to the trash (CL-0300).
- **Edited here since the last sync, or during this one** (`resourceName` in `skip_google_ids`): the
  local contact is **kept and unlinked** — `google_id` and `etag` set to NULL —
  and nothing else about it changes. The local edit is the newer deliberate act,
  so it is not destroyed. An unlinked contact is local-only, so Step 2 creates it
  on Google again in this same run, or in the next one if the edit came after Step 0. The cost, accepted by the user on
  2026-09-25: a deletion made on Google is undone, and the user deletes the
  contact again by hand.

Checking the deferral first skipped the tombstone. The sync token then consumed
it, so Google never sent it again, and the local row kept pointing at a deleted
resource. The unlink runs inside the same per-contact `SAVEPOINT`. It writes
neither `contacts.name` nor `contacts.phone`, so the `contact_lookup` keys
(DESIGN.md §4.7) stay valid.

**A deletion Google did not list is looked for (CL-0320).** After the last page,
`_unlisted_contacts` works out which linked contacts the pull should have
returned and did not:

- **After a full list:** every contact linked at Step 0 that is not in it and
  that this Google account is known to have. Those are the ones Google has listed
  (`google_seen`) and the ones this app wrote there (`push_echoes`). A full list
  holds live contacts only.
- **After a list of changes:** each linked contact in `push_echoes` that is not in
  it. A contact added and then deleted between two syncs was not in the list at
  all (seen on a real account, 2026-12-23).

Each is then read by name. Only a 404 counts as a tombstone, and is handled as
above. Any other answer changes nothing, except one under a new name (below). When
Google gives no answer, Step 3 adds the contact to `push_echoes` so the next sync asks
again. These limits guard against a wrong
deletion:

- Connecting to Google clears `google_seen` and `push_echoes`, because the user
  may choose another account. Contacts from an earlier account are never looked for.
  It clears the sync token too, so the next sync reads the full list, and it is
  refused while a sync runs, which would write the old account's contacts back
  (CL-0338). `last_synced_at` stays. A contact deleted here and gone from the trash
  comes back with that full list.
- If a full list holds none of the linked contacts, nothing is looked for. So if
  Google no longer has any of them, they all stay here.
- A contact in `push_echoes` waits until the last sync is `_GOOGLE_LAG` old.
  Google says a write can take minutes to reach its lists.
- A contact edited here since Step 0 counts as edited: it is unlinked, not deleted.
  So does one restored from the trash since, which is left pending.
- A name in a listed contact's `previousResourceNames` counts as listed.

**A contact Google renamed keeps its row (CL-0323).** Google can change a contact's
`resourceName`, for example when a verified email is added. The row here is linked to
the new name, so its tags and favourite mark stay. How the app learns of it:

- **From a list of changes:** `previousResourceNames` gives the old names. The page's
  contacts are relinked before any is applied.
- **After a full list:** Google fills that field only in a list of changes. So the
  contact is added under its new name, and the old name is then read as above. Google
  answers with the new name. The row is relinked, the added copy is dropped, and
  Google's answer is imported unless the contact was edited here.

Nothing moves if the row under the new name was here at Step 0, or was edited or
restored from the trash since.
So two contacts merged at Google both stay here. If Google cannot be asked about the
old name in the same sync, or it is not asked (the limits above), both copies stay,
and the user can merge them. A renamed contact edited here is
marked pending with its own baseline, and the next sync pushes it under the new name.
After a list of changes, one deleted here is not added again under its new name, and
one in the trash is relinked to it. The API description is the
source for all of this; no rename has been seen on a real account.

The pull lists `metadata` in `personFields`, as Google's own sync sample does.
Google wants a token used with the fields it was issued for. So migration 016
clears the token once. The next sync then reads the full list, which also fills
`google_seen`.

A deleted contact's photo file stays while the contact is in the trash (photos spec
INV-7).

**Step 2 — Push.** Runs **after** Step 1's final `db.commit()` (the pull commits
each page and the sync-token/`last_synced_at` write is deferred to Step 3), so the
push never interleaves with an uncommitted pull page. Each pushed contact is its
own committed unit, isolated in its own `try/except` — one failure is logged and
skipped, never aborting the run. (This per-contact commit is the isolation
mechanism; it is **not** a strict copy of the pull's `SAVEPOINT` model. (This
spec originally flagged that `_upsert_person → set_contact_photo` did a
`db.commit()` mid-savepoint as an out-of-scope "code-side question". That
turned out to be a live bug — the commit destroyed the savepoint, so
`RELEASE SAVEPOINT person` threw `no such savepoint` and `/sync/start` 500'd
for any pulled contact with a photo. **Resolved in CL-0045**: the photo
helpers no longer commit; the caller owns the commit.)
For each id captured in Step 0:

- **A `dirty_linked` contact that Step 1 unlinked is created, not updated.**
  Before the creates, re-read each `dirty_linked` contact's `google_id`. One that
  is now NULL was unlinked by a tombstone (Step 1). It moves to the create list
  and leaves the update list, because a `get` on its old `resourceName` would
  fail. This re-routes contacts that are already in the Step 0 sets. It does not
  recompute dirtiness, and it adds no contact that Step 0 did not capture.
- **A contact deleted here since Step 0 is skipped**, both before the `get` and
  after it, and gets no pending row (CL-0173). In Step 1, `not_added` stops one
  from being added again. It holds the `google_id`s linked at Step 0, and those
  in `push_echoes`.
- **Every successful write to Google records its `resourceName` in
  `push_echoes`**, in the commit that stores the etag (CL-0295). Google's next
  delta returns that contact (*Self-echo*, below), and if it was deleted here
  during the write or since, the pull would add it again. Step 3 deletes the
  rows this run's pull returned, but not one Step 2 has recorded again.
- **Contacts travel in batches (CL-0221)** of up to `_BATCH_SIZE`, the most
  Google takes in one call: `batchCreateContacts`, `getBatchGet` and
  `batchUpdateContacts`. Where this spec says `createContact`, `get` or
  `updateContact`, read one contact's part of that batch. Google refuses a whole
  batch for one bad contact and names it in `contactErrors`. The rest of the
  batch then goes again without it, or in halves when Google names none. That
  rests on Google's wording that the others "would have been successful", so
  nothing was written. A rate limit, an outage or a lost connection is not split:
  every contact of that batch is skipped until a later sync.
- **`local_only` → `createContact`.** Skip one that has a `google_id` by now
  (CL-0171). Build a full person body from the local row (§6) and send the batch.
  Google does not document the order of its answers, so match each to its contact
  by the values sent, and by order only for ties and for answers it reworded
  beyond recognition (`_match_created`). Repeat a create only after a rate limit:
  after an outage or a lost reply Google may have done it (`_execute_create`).
  So each contact's name, email and phone (all that is sent, when it has neither
  email nor phone) are saved in `creates_sent` before it is sent, under the write
  lock its row was read under. They are removed once Google has clearly created or
  refused it (CL-0314); an unclear answer keeps them. For a contact left there, the
  next pull that lists an unlinked Google contact with the same values links the two,
  before that page's other work. An edit made here since is marked pending from that
  sync's start, so Google's own creation time does not beat it. Until `_GOOGLE_LAG`
  has passed the contact is not sent again, and counts as skipped.
  Connecting to Google keeps the table, so a user who reconnects first gets no
  duplicates. In another account a row only delays its contact by `_GOOGLE_LAG`.
  Restoring a backup writes rows too (CL-0301 spec §4.6).
  Then store the returned
  `resourceName` into `contacts.google_id` and the returned `etag` into
  `contacts.etag`, and **`db.commit()` immediately** (per-contact, mirroring the
  pull's per-page commit). Committing the link before moving on is what makes INV-6
  hold: a mid-run crash leaves already-created contacts linked, so a re-run never
  double-creates them (People API `createContact` has no client idempotency key, so
  "persist the link at once" is the guard).
- **`dirty_linked` → `updateContact` with conflict check (§7).** Read the live
  Google contact first — `people().get(resourceName=…, personFields=<managed>,metadata)` —
  to obtain (a) its current field values for multi-value preservation (§6), (b) a
  **fresh etag**, and (c) its last-edit time. That time is
  `metadata.sources[type==CONTACT].updateTime`, so the read lists `metadata` in
  `personFields`. An update must send that contact source back in the body, or
  Google answers 400; `metadata` is never in the update's own field list
  (CL-0318). Then either apply Google→local (Google
  won), or overlay local values and `people().updateContact(resourceName,
  updatePersonFields=<the fields being written, §6 and §6.1>,
  body=person_with_fresh_etag)` (local won; a batch has one field list for all
  its contacts and clears a listed field that one leaves out, so only contacts
  writing the same fields share a batch), and
  `db.commit()` after a successful write. **Implementation-time check:** confirm on
  the live API that this `get` returns a `CONTACT`-source `updateTime`
  (unverifiable from the repo alone); §7's whole comparison rests on it.

**Step 3 — finalise.** Advance `last_synced_at = strftime(now)`, and write the new
`syncToken` when one was returned. **`last_synced_at` advances on every run that
reaches Step 3**, a partial push included: Step 2 marks an edit it left unpushed
pending (§9), so nothing is lost by advancing (CL-0121). Decouple it from the
sync-token write. Today the code writes
`sync_state` **only** inside `if new_sync_token:` (`google_sync.py`), so a sync that
returns no new token would leave `last_synced_at` stale; that must change, or the
next run's `prev_sync` is old and it re-pushes edits it already pushed. So: always
update `last_synced_at` on success; update `sync_token` too when present, unless a
contact failed to import. Google would not list that one again until it changes, so
the old token stays and the next sync asks for the same changes (CL-0337). Advancing
`last_synced_at` re-baselines dirtiness: a contact is dirty only when `edited_at >=
prev_sync` or it is pending (§4), and the next sync's `prev_sync` becomes this
`now`, so nothing this run reconciled counts as dirty next time.

In the same transaction, Step 3 marks pending every linked contact whose
`edited_at >= started` (Step 0) that Step 1 did not, with `since` set to the new `last_synced_at`
(`models.mark_edited_during_sync`, CL-0124). Such an edit was saved after the
snapshot, so Step 2 either never saw it or pushed the contact as it was before
the edit. `since` is the new baseline, not Step 0's, so this run's own push does
not count as a Google change (§7). An edit saved in `started`'s second before the
snapshot is marked too and pushed once more next sync, which is harmless.

**Ordering rationale:** pull-before-push means Step 1 refreshes local data +
etags for non-conflicting contacts, and Step 2's per-contact `get` always reads
the freshest Google state right before writing, minimising etag races. **Self-echo
is safe:** a contact this run pushes to Google is recorded by Google as changed,
so the *next* sync's delta returns it with a newer `updateTime` — but because the
push never touched its `edited_at`, it is **not** dirty, so it is imported cleanly
as an ordinary Google change (no false self-conflict). This is a load-bearing
consequence of `edited_at` being pull-immune (§4).

## 6. Field mapping & multi-value preservation

**Managed fields** (the only ones this app reads or writes) and their People API
`personFields`:

| Local | Google `personField` | Cardinality on Google |
|-------|----------------------|-----------------------|
| `name` | `names` | list (we manage the primary) |
| `email` | `emailAddresses` | **list** (we manage one) |
| `phone` | `phoneNumbers` | **list** (we manage one) |
| `notes` | `biographies` | list (single in practice) |
| custom `birthday` | `birthdays` | list (single in practice) |
| custom `address` | `addresses` | list (single in practice) |
| custom `organization` | `organizations` | list (single in practice) |

**`organizations` source (disambiguated).** On import the app either sets
`type='company'` (an org contact whose `name` *is* the org) **or** stores an
`organization` custom field (an individual's employer) — see `_upsert_person`'s
classifier. For the **push**, `organizations[0].name` is fed **only** from the
`organization` custom field when present. A `type='company'` contact is **not**
synthesised into an `organizations` entry — its org name already lives in `name` →
`names` (as Google itself renders company contacts), so pushing it again as an
organization would duplicate it. So `organizations` is in the managed set for the
custom-field case only; a contact with no `organization` custom field omits the
`organizations` personField entirely from its `updatePersonFields`.
Google splits the pushed name into given and family names, so the classifier would
call a pushed company a person. A linked company therefore stays a company unless
Google's record names an organization its `organization` field does not hold
(CL-0172).

`updatePersonFields` for an **update** lists **only** the fields being written,
and the fields written are only those the app manages. It **never** includes a
personField the app does not manage, so Google-side data outside this set (photos
on the Google side, relations, events, memberships, etc.) is untouched.

**Multi-value preservation — the data-loss guard (INV-2).** The app stores only
one email and one phone, but a Google contact may have several. Because
`updateContact` **replaces** the entire value list for each `updatePersonFields`
entry, a naive push of `emailAddresses=[our one email]` would **delete the
contact's other emails on Google**. To prevent that, the update path does
**read-modify-write** using the Step-2 `get` result:

- **`emailAddresses` / `phoneNumbers`:** start from the **live Google list** and
  replace the **first entry (index 0)** in place — set its `value` to ours, keeping
  its other keys (`type`, `metadata`) — then keep entries `[1:]` unchanged; if the
  list is empty, push a single new entry with our value. **Position-based, not
  value-matching:** the app imports `…[0].value` (`_upsert_person` reads
  `phoneNumbers[0]`/`emailAddresses[0]`) and re-formats the phone via
  `phoneutil.format_phone`, so our stored value need not equal Google's raw stored
  string — a value-equality match could silently miss and clobber the wrong entry.
  Replacing index 0 is deterministic and mirrors what we imported. Accepted
  limitation: if Google reordered the list so a *different* number is now `[0]`, we
  update that one; still no entry is ever dropped (INV-2 holds). Never drop an entry
  the app didn't add.
- **`names` / `biographies` / `birthdays` / `addresses` / `organizations`:**
  single-valued in this app's model and in normal use; replace index 0 in place and
  preserve any additional entries the same way. Google refuses an update with
  more than one name, birthday or biography, so the entries that come from the
  person's own Google profile (`metadata.source.type` other than `CONTACT`) are
  left out of these three (CL-0333). Google ignores such entries in other fields.

### 6.1 Clearing a managed field (CL-0064)

The rules above describe replacing index 0 with a value. They did not say what
happens when the local value is **empty**. The implementation omitted such a
field from both the request body and `updatePersonFields`, so Google never heard
about the change and kept its old value. That contradicts §7's "local wins",
under which a local edit newer than Google's is the one that survives. A clear
is an edit.

**How the old value comes back**, which decides what the regression test stages.
When the same save also wrote another managed field, the push bumps Google's
`updateTime`, so the next ordinary delta returns that contact — and §5's
self-echo rule imports it *cleanly*, because the push never touched `edited_at`
and the contact is therefore not dirty. Google's stale value lands back in the
local row. When the clear was the **only** change, `_resolve_update` sends nothing
(there are no managed fields to write), Google records no change, and the
delta never returns the contact — so local and Google simply diverge until a
full re-sync (expired token, §2) re-imports the stale value. Both paths end with
the cleared value restored; only the timing differs.

**The trigger is "empty locally, and Google's entry `[0]` is a value the user
replaced or removed here".** Empty alone is not enough: the pull skips a contact
edited here, so a value just added on Google is not here yet, and clearing it
would delete it (CL-0328). `_write_contact` records each email, phone and note
it replaces on a contact at Google in `replaced_values` (migration 019). The
record goes when Google's copy next comes in. Phones are compared formatted,
the rest without outer spaces.

**Clearable — `emailAddresses`, `phoneNumbers`, `biographies`.** Drop entry `[0]` from the live Google list and send the remainder, listing the
field in `updatePersonFields`. Entries `[1:]` are preserved and keep their
order: a list that had one entry becomes empty, a list that had two leaves
Google holding the former secondary.

**Never cleared — `names`, `birthdays`, `addresses`, `organizations`.** Each for
its own reason, and none of them is a clear the app can recognise:

- **`names`** cannot be empty locally at all — the contact form rejects a blank
  name ("Name is required"), so the case does not arise.
- **`birthdays` / `addresses`** are backed by custom fields the import can fail
  to populate from a Google contact that *does* carry the value. `_upsert_person`
  stores a birthday only when Google's entry `[0]` has both a month and a day,
  so a year-only or partial date is dropped rather than fabricated; and it
  stores an address only when entry `[0]` has a non-empty `formattedValue`.
  Empty locally therefore does not imply cleared.
- **`organizations`** is not managed at all for a `type='company'` contact — §6
  says its org name lives in `names` and the field is omitted from that
  contact's `updatePersonFields` entirely. Treating its permanent local
  emptiness as a clear would wipe the organization off every company contact on
  Google the first time it was pushed.

- A field that is empty locally **and** absent on Google is omitted, as before.
  There is nothing to clear, and listing it would write an empty list over an
  empty list.

**This does not weaken INV-2**, and that is the whole reason it is permitted.
INV-2 forbids removing a value **the app does not manage**. On the three
clearable fields, index 0 is precisely the value the app manages — it is the
entry `_upsert_person` imported from and the entry the replace-in-place rule
above already overwrites on every ordinary edit. Overwriting it with a new value
and removing it are the same authority. Entries `[1:]` remain untouchable, and
the four never-cleared fields are untouched by this rule entirely.

**Consequence, stated rather than discovered later.** When a contact had two
phone numbers and the user clears the app's one, the former `[1]` becomes
Google's `[0]`, so the next pull imports **that** number as the contact's phone.
The field does not stay empty — and a user who meant to empty it must clear it
once per number Google holds. This is correct under the position-based rule the
section above already accepts as a limitation ("if Google reordered the list so
a *different* number is now `[0]`, we update that one"), and it is the same
trade the app makes everywhere else it models one value for Google's many.

**Not affected: deleting a contact.** §2's non-goal and INV-4 are about
`deleteContact` — removing a whole contact from Google — which this app still
never calls. Clearing a field on a contact that continues to exist is a
different operation.

**`createContact`** has no existing values to preserve, so it sends our managed
fields directly (still only managed fields — never fabricates data). A birthday is
emitted as a People API `birthdays[].date` `{year?, month, day}`, reversing the
import parse (`YYYY-MM-DD`/`MM-DD`, CL-0038); a value that doesn't parse, or names a day that does not exist, is
omitted, never sent malformed. The pull keeps such a birthday until Google has
one: Google's copy lacks it because it was never sent (CL-0326).

A helper `_person_body_for_push(local_row, custom_fields, existing_person|None)`
centralises this mapping so create (existing=None) and update (existing=live get)
share one implementation.

## 7. Conflict resolution (timestamp LWW)

A conflict is: a `dirty_linked` contact whose Google copy **also** changed since
its row's `since` (§4: `prev_sync`, or for a pending contact the baseline of the
run that left it unpushed). Detected in Step 2 via the per-contact `get`:

```
google_updated = parse(metadata.sources[type==CONTACT].updateTime)   # datetime
local_edited   = parse(contact_edits.edited_at)                       # datetime
prev_sync_dt   = parse(since)                                         # datetime
google_changed_since_sync = google_updated (whole seconds) > prev_sync_dt
```

`google_updated` drops its fractional seconds before this one comparison
(CL-0124). The baseline has whole seconds only, so a push this app made in the
baseline's own second would otherwise count as a newer Google change. The cost
is that a real Google edit in that same second is not seen as a change.

**Compare parsed datetimes, not strings.** All three values are parsed to
timezone-aware UTC `datetime`s **before** any comparison — do **not** string-compare
them the way §4's dirty-detection SQL compares `edited_at >= :prev_sync` (that SQL
compare is safe only because both operands are the app's own second-precision
`'%Y-%m-%dT%H:%M:%SZ'` strings). Google's `updateTime` is RFC3339 with **fractional
seconds** and possibly a numeric offset (e.g. `2026-07-01T12:00:00.123456Z` or
`…+00:00`); a naive string compare against the app's second-precision `…Z` local
timestamp would mis-order. Parse with an RFC3339-tolerant parser (e.g.
`datetime.fromisoformat` after normalising a trailing `Z` to `+00:00`, or
`dateutil`), normalise to UTC, then compare.

A NULL `since` means there is no baseline (§4, CL-0327). Google's copy then
counts as changed, so the newer of the two edits wins. The local side
uses the honest **`edited_at`** (§4), not `updated_at` — the "newest wins"
comparison must weigh *your* last edit against Google's last edit, and `updated_at`
is contaminated by the pull. A `dirty_linked` contact always has an `edited_at`
(that is what made it dirty), so `local_edited` is never NULL either.

**Missing `updateTime` fallback.** If the `get` response has no `CONTACT`-source
`updateTime` (should not happen, but the field is not contractually guaranteed),
do **not** push (never overwrite Google when we cannot prove our edit is newer).
The contact is marked pending (§9), so the next sync tries again (CL-0121).
Because this means a locally-edited contact is **not
pushed**, it is counted separately in `SyncResult.push_no_time` (§8.1) and surfaced
in the report ("N edits couldn't be pushed — Google's edit time was unavailable"),
**not** silently folded into the conflict counts — so a systematic absence of
`updateTime` (which would quietly turn push-updates into a no-op) is visible, not
hidden. Creates are unaffected (they don't read `updateTime`).

**Google wins after three misses (CL-0126).** A pending contact is skipped by
the pull (INV-9), so a contact Google never gives a time for would be frozen in
both directions. Each sync that finds no `updateTime` for a contact counts one
miss in a `sync_no_time` row tied to its `sync_pending` row
(`google_sync.NO_TIME_GIVE_UP` is the limit). On the third miss Google wins:
apply Google→local as for a conflict, delete the pending row (which deletes the
count), and add the contact's local name to `SyncResult.no_time_google`. The
report names those contacts, so the user can redo the lost edit; past ten it
names the first ten, long names cut short, and the log names them all, since the report travels in the
session cookie (CL-0175). A contact
reconciled any other way loses its count with its pending row. Settled by the
user 2026-11-08.

- **Not `google_changed_since_sync`** → no conflict → push local (overlay +
  `updateContact`).
- **Conflict** (both changed) → **newest wins** (tie → Google, the safe default):
  - `local_edited > google_updated` → **Local wins**: overlay + `updateContact`.
    Reported as "kept your newer version".
  - else (Google strictly newer, **or equal**) → **Google wins**: apply
    Google→local (overwrite the local row via the same mapping the pull uses), do
    **not** push. Reported as "kept Google's newer version".

Both sides are UTC (SQLite `strftime` writes `…Z`; People API `updateTime` is
RFC3339 UTC), compared as parsed datetimes (the parse note above). **Clock-skew
caveat (accepted):** the comparison trusts the local machine clock vs Google's
server clock; for a single-user localhost tool with human-paced edits (edits
seconds-to-minutes apart, not milliseconds) skew is immaterial. Noted, not
mitigated. Ties resolve **Google-wins** (the safe default — never overwrite Google
on a tie).

**etag backstop (INV-3):** even if the timestamp logic mis-picks "local wins",
`updateContact` carries the **fresh etag from the Step-2 `get`**. If Google changed
again between the `get` and the `update` (the time one batch takes), the API
rejects the write with an etag/precondition error; the contact is then **skipped
and reported as a conflict-to-retry** (next sync re-reads and re-resolves). No
silent overwrite of a newer Google state can occur.

## 8. UI: post-sync report, footer & list times

### 8.1 Post-sync report

`sync_contacts` returns a structured result instead of the current `(int, str |
None)`:

```python
@dataclass
class SyncResult:
    pulled: int          # contacts imported/updated from Google (as today's count)
    deleted: int         # contacts moved to the trash because Google no longer has them (§5 Step 1)
    created: int         # local-only contacts created on Google
    updated: int         # linked contacts updated on Google
    conflicts_google: int  # conflicts resolved Google-wins
    conflicts_local: int   # conflicts resolved local-wins
    skipped: int         # per-contact push failures (logged, not fatal)
    not_imported: int    # Google contacts the pull could not store (logged)
    push_no_time: int    # linked contacts whose Google updateTime was absent (§7 fallback)
    no_time_google: list[str]  # names given Google's copy after three misses (§7)
    error: str | None    # fatal error (unchanged semantics from today)
```

The `/sync` route (`start_sync`) reads the result by **attribute access**
(`result.pulled`, `result.error`, …) — a plain `@dataclass` is **not**
tuple-unpackable, so the current `count, error = sync_contacts(...)` becomes
`result = sync_contacts(...)` then attribute reads. It flashes a one-line summary
of the counts ("Sync complete: 12 imported from Google, 3 created on Google, 2
updated."). The only contacts it names are those in `no_time_google` (§7); it
does not list skipped or conflicting contacts. A contact that Google answers for
under another name during the push stays pending and counts as skipped; the next
pull relinks it (CL-0349).
The Sync page's messages stay until dismissed; other pages' fade
after a few seconds (CL-0319). This replaces the current bare "N synced" message. Tests that call
`sync_contacts` must be updated for the new return type in the same commit (§13).

### 8.2 Honest "Last edited" on the contact detail page

`contact_detail.html` currently shows `Created:` and, when it differs, `Updated:`
(`contact.updated_at`). The ambiguous `Updated:` line — which moves on a sync — is
**replaced** by an honest **`Last edited: {edited_at|friendly_date}`** driven by
`contact_edits.edited_at`. The template renders it only when `edited_at` is
**non-NULL** (a `contact_edits` row exists) **and** `edited_at != created_at` — so a
never-user-edited contact (no row → NULL) shows just `Created:`. The NULL guard is
new: the old `updated_at` path never hit NULL (that column is `NOT NULL`), but
`edited_at` is absent for unedited contacts. `friendly_date(None)` returns `''`
(it guards `if not value: return ''`, `app.py` — it does **not** raise), so without
the `{% if edited_at and edited_at != created_at %}` guard the template would render
a bare `Last edited:` label with an empty value; the guard suppresses the label
entirely for never-edited (and unchanged-since-create) contacts.

The detail route reads the value via a small `get_edited_at(db, contact_id)` helper
(one indexed PK lookup) and passes it in, rather than widening `get_contact` with a
correlated-subquery column as the **list** does (§8.4). The two mechanisms differ on
purpose: the list query already fans a scalar column across every row cheaply, while
the detail route has a single known id where one direct lookup is simpler than
threading a new column through `get_contact`'s shared row shape. `friendly_date`
(registered `app.py`) formats it. (`updated_at` stays in the DB — still written by
the pull — it is just no longer the *displayed* "edited" signal.)

### 8.3 Last-synced in the footer (every page)

`base.html`'s footer already renders a global `contact_count` from the
`_inject_globals` context processor (`app.py`). Add `last_synced` to that same
processor — one cheap `SELECT last_synced_at FROM sync_state WHERE id = 1` per
request (single indexed row; memoise on `g`) — and render **`Last synced:
{last_synced|friendly_date}`** in the footer (or "Never" when NULL/absent). Two
notes: (1) unlike `contact_count`, no route pre-seeds `last_synced` on `g` (the list
route seeds the count); it relies purely on the processor's own query, so no route
change is needed. (2) `_inject_globals` runs on **every** response, including error
pages — wrap the `SELECT` in a `try/except` that falls back to `None`/"Never" (the
existing `contact_count()` already `try/except`s to `0`), so a DB failure during a
500 render cannot recurse into another 500. Because it is injected globally, it
appears on every page without each route passing it.

### 8.4 Edited-time in the contact list

`contacts.html` rows gain a muted **"edited {edited_at|friendly_date}"** hint.
`list_contacts` (via `_build_contact_query`, `models.py`) exposes `edited_at` per
row as a **correlated scalar subquery** column — `(SELECT edited_at FROM
contact_edits e WHERE e.contact_id = contacts.id) AS edited_at` — spliced into the
static `SELECT … FROM contacts` prefix, **not** a JOIN, so it adds no bound param
and cannot fan out rows or inflate the paginated `total` (the same no-JOIN
constraint that shaped CL-0025 and the CL-0026 `has_photo` column). `list_contacts`
also wraps this query as `SELECT COUNT(*) FROM (<query>)` for the paginated total;
SQLite discards the unused scalar column inside that `COUNT`, so the correlated
subquery adds no per-row cost on the count path (same as `has_photo`). A NULL
`edited_at` (never user-edited) renders nothing.

## 9. Error handling & idempotency

- **Per-contact isolation.** Each push (create/update) runs in its own
  `try/except`; a failure is logged server-side (never surfacing raw API text to
  the user, matching CL-0020) and counted in `skipped`, never aborting the run.
- **Idempotent create (INV-6).** `createContact` writes the returned `google_id`
  and `db.commit()`s **immediately** (per §5 Step 2's per-contact commit), so a
  crash-and-retry cannot create a second Google contact for the same local row.
  (People API `createContact` has no client-supplied idempotency key, so the guard
  is "persist the link at once".)
- **etag mismatch on update** → skip + report (§7), resolved next sync.
- **A contact gone from Google.** A 404 while pushing a linked contact means it
  was deleted on Google and its tombstone was never seen, for example after an
  expired token's full re-sync, which lists live contacts only. It is treated as
  a tombstone (INV-9): the contact is unlinked and its `sync_pending` row
  deleted, so the next sync re-creates it. It is not counted as skipped. Any
  other error stays pending and is retried (CL-0125).
- **Partial run.** Contacts already pushed have their `google_id`/`etag`
  persisted. An edit to a linked contact that Step 2 leaves unpushed — a failed
  update, a missing `updateTime` (§7), or a scope 403 before its turn — gets a
  `sync_pending` row holding its `since` (§4); an existing row keeps its older
  `since`. A reconciled contact's row is deleted: pushed, nothing to write, or
  Google won, including after three missing `updateTime`s (§7). So the next sync re-attempts exactly the unpushed edits, judged
  against the baseline they date from, and its pull leaves them alone (INV-9).
  `last_synced_at` still advances (§5 Step 3), so the contacts that did push
  are not dirty next sync (CL-0121). An edit saved while the sync ran is
  marked pending at Step 3 (§5, CL-0124). A failed create needs no row: local-only
  contacts are recomputed every sync. If the process dies mid-push, before
  Step 3, `last_synced_at` is unchanged and the next run recomputes as before.
  This mirrors the pull's "commit each page; token last" robustness (CL-0020).
- **Scope 403 on write** (should not happen given §3's pre-check) is caught,
  logged, and surfaced as "Google needs the write permission — reconnect."
  A 403 is a scope 403 only when its reason is `insufficientPermissions` or
  `ACCESS_TOKEN_SCOPE_INSUFFICIENT` (CL-0117). Any other 403, such as a rate
  limit or a daily quota, takes the per-contact path above.
- **Google unreachable (CL-0070).** The token refresh at the start of a sync
  (§3), when it fails for a network or temporary reason, stops the sync with "Couldn't reach Google. Check your
  connection and try again." The token is kept and nothing is written (§3).
- **Rate limits (CL-0070).** Every People API call passes `num_retries` to
  `execute()`, so the client library retries a 429, a 5xx or a rate-limit 403
  with growing randomised back-off before the call counts as failed. The
  one-time bulk create (§2) is where the write quota trips.

## 10. Security

| Concern | Mitigation |
|---------|------------|
| Over-broad scope | Only `contacts` (read-write) is requested — the minimum for write-sync; no other Google scope. Disclosed on `/sync` + README (§3). |
| Destroying Google data | INV-2 read-modify-write preserves values the app doesn't manage; **no contact deletions** are ever sent (§2, INV-4). `updatePersonFields` is restricted to managed fields, so unmanaged Google fields are never overwritten. Clearing `email`, `phone` or `notes` removes that field's index-0 entry and nothing else (§6.1) — the same authority the replace-in-place rule already exercises on every edit. The other four managed fields are never cleared by a push, because for them an empty local value does not imply the user cleared it. |
| Silent overwrite of newer data | Timestamp LWW + fresh-etag backstop (§7, INV-3). A tie is Google-wins. |
| SSRF / new network surface | None new — all writes go through the same authenticated `people` service object and Google endpoints; no app-controlled URL is fetched (unlike the photo download, which is unchanged). |
| CSRF | Push rides the existing `POST /sync/start` with its validated `_csrf_token`; unchanged. |
| Secret handling | Token still stored `0600` under `~/.config/contact-list/`; scope change doesn't alter storage. `.gitignore` unchanged. |
| Credential leakage in errors | API error text is logged server-side only; the user sees a generic message (existing CL-0020 pattern, extended to the push path). |

## 11. Routes

No new route (no path added or removed), but two existing handlers change:

- **`POST /sync/start`** (the `start_sync` view) now runs the bidirectional sync;
  today `count, error = sync_contacts(...)` becomes `result = sync_contacts(...)`
  with attribute reads (§8.1). DESIGN.md §9's description for this row changes to
  "Trigger Google sync (import and export)".
- **`GET /sync`** (the `sync_page` view) gains a
  `needs_reconsent=google_sync.needs_reconsent(config)` argument passed to the
  template (so it is *not* literally unchanged — the path is, the handler body
  gains one line). `sync.html` must branch on `needs_reconsent` **before** the
  plain `is_authenticated` check, or a legacy-token user sees the ordinary
  "authorise" prompt with no signal that a new permission is needed. The template
  also gains a Reconnect button (§3).

`POST /sync/authorize` and `POST /sync/disconnect` are unchanged.

## 12. Files & size budget

| File | Change | Est. LOC |
|------|--------|----------|
| `migrations/006_contact_edits.sql` | new — `contact_edits` table (`CREATE TABLE IF NOT EXISTS` only; no backfill, §4) | ~4 |
| `google_auth.py` | `SCOPES` → `contacts` | ~1 |
| `google_sync.py` | scope const; file-scope re-consent probe in `_load_credentials` + `needs_reconsent(config)` helper + `is_authenticated` (§3); Step-0 snapshot (`dirty_google_ids`); `skip_google_ids` param on `_upsert_person`; push phase (`_push_local_changes`, `_person_body_for_push`, `_apply_google_to_local` reuse); `SyncResult` | ~190 |
| `models.py` | `_mark_edited` (called by `create_contact`/`_write_contact`/`import_contact` per §4); `get_edited_at`; dirty-linked + local-only id-set helpers; `edited_at` scalar-subquery column in `_build_contact_query` | ~40 |
| `routes/sync.py` | unpack `SyncResult`; flash summary; pass `needs_reconsent` to template | ~15 |
| `routes/contacts.py` | detail route passes `edited_at` (via `get_edited_at`) to the template | ~3 |
| `app.py` | inject `last_synced` in `_inject_globals` (footer, §8.3), `try/except`→None like `contact_count()` | ~6 |
| `templates/sync.html` | re-consent notice | ~25 |
| `templates/contact_detail.html` | honest `Last edited` line replacing `Updated` (§8.2) | ~4 |
| `templates/contacts.html` | muted per-row `edited …` hint (§8.4) | ~4 |
| `templates/base.html` | footer `Last synced …` (§8.3) | ~2 |
| `README.md` | document two-way sync, the write-permission re-consent, and the no-delete caveat | ~10 |
| `DESIGN.md` | amend §4 (new §4.x table)/§4.4/§6.2/§8.2/§8.3/§9/§13 per the header | ~20 |

No new pip dependency; runtime deps stay at 6. Python source stays under the
< 100 KB soft target (measure before landing). **One idempotent schema migration**
(`006`, §4) — the only DB change.

## 13. Testing

Test-first (TDD), mocking the Google API client at the external boundary (DESIGN.md
§11 "Google sync tests mock the Google API client"), following the existing
`_FakeService`/`monkeypatch` pattern in `tests/test_hardening.py`. New coverage:

- **Scope re-consent** — a token with only `contacts.readonly` makes
  `is_authenticated` False and `needs_reconsent` True (forces re-auth, drives the
  "new permission needed" message); a token with `contacts` is accepted; **no**
  token makes both False (not "reconsent"). The scope probe reads the **token
  file's** scopes (a legacy token is detected even though the app now requests the
  write scope); a token file with no `scopes` key routes to reconsent too.
- **Single-source SCOPES (INV-5)** — assert `google_auth.SCOPES is
  google_sync.SCOPES` (one literal, imported), so the two can never diverge.
- **Honest `edited_at` (INV-1)** — `create_contact`/`update_contact`/
  `merge_contacts` (survivor) set `edited_at`; `import_contact` sets it on the
  create branch and on an update that changed data, but **not** on a no-op match; a
  `_upsert_person` **pull** does **not** touch it (assert `edited_at` unchanged
  after a pull re-imports a contact, including one that stores a photo). No backfill:
  a contact that only ever existed via the pull has **no** `contact_edits` row.
- **Dirty detection** — a contact the *pull* just wrote is **not** treated as
  dirty (not pushed); a contact the *user* edited after `prev_sync` **is** pushed.
- **Display** — the detail page shows `Last edited` from `edited_at` (not
  `updated_at`); the list row exposes `edited_at` without inflating `total`
  (mirror the CL-0026 `has_photo` no-JOIN dedup test); the footer shows
  `Last synced` (and "Never" when `sync_state` is empty).
- **Push-create** — a local-only contact triggers `createContact`; the returned
  `resourceName`/`etag` are stored; a second sync does **not** re-create it
  (INV-6, idempotency).
- **Batches (CL-0221)** — `tests/test_sync_batches.py`: a first sync of 200
  contacts makes one create call; one refused contact leaves the others pushed;
  answers in another order still link the right contacts; contacts writing
  different fields do not share a call.
- **Push-update** — an edited linked contact triggers `updateContact` with the
  fresh etag and `updatePersonFields` limited to managed fields.
- **Multi-value preservation (INV-2)** — a Google contact with two phone numbers,
  edited locally, is pushed with **both** numbers present (ours updated, the
  second preserved) — the core data-loss regression test.
- **Conflict LWW (§7)** — both sides changed: Google newer → local overwritten,
  no `updateContact` call; local newer → `updateContact` called; equal → Google
  wins.
- **etag backstop (INV-3)** — `updateContact` raising a precondition error skips +
  reports, does not overwrite, and leaves the contact for the next sync.
- **No deletions (INV-4)** — a locally-deleted linked contact never calls
  `deleteContact`; assert the API's delete method is never invoked.
- **Field clear (INV-8, §6.1)** — clearing the local phone on a contact whose
  Google copy holds two numbers pushes `phoneNumbers` in `updatePersonFields`
  with the former `[1]` as the only entry; clearing it on a one-number contact
  pushes an empty list; a field empty on both sides is absent from
  `updatePersonFields`.
- **Never-cleared fields (INV-8, §6.1)** — a `type='company'` contact whose
  Google copy carries an `organizations` entry is pushed with `organizations`
  absent from `updatePersonFields`, and a contact whose Google birthday the
  import skipped is pushed with `birthdays` absent. Neither entry is removed on
  Google — the data-loss regression that scoping §6.1 exists to prevent.
- **Multi-value match is position-based (INV-2)** — pushing an edit updates the
  Google contact's index-0 email/phone and leaves index-1+ untouched, even when our
  stored (formatted) value doesn't string-equal Google's raw stored value.
- **Missing `updateTime` (§7)** — a `get` whose `CONTACT` source has no
  `updateTime` resolves Google-wins (no `updateContact` call).
- **Per-contact isolation** — one push raising is caught, logged, counted in
  `skipped`, and does not abort the other pushes.
- **Tombstone for a locally-edited contact (INV-9)** — a dirty linked contact
  whose pulled person carries `metadata.deleted` survives the sync with its
  local edit intact, is created on Google in the same run (one `createContact`,
  no `get` or `updateContact` for its old `resourceName`), and ends linked to
  the new `resourceName`. A tombstone for a contact not edited here moves
  it to the trash.
- **A deletion Google did not list (§5 Step 1)** — `tests/test_deleted_on_google.py`:
  a 404 moves the contact to the trash, and is counted. Another error, a
  list with none of our contacts, a contact from another account, one just sent and
  one edited during the sync each delete nothing.
- **An edit saved during the sync (§5 Step 1, CL-0322)** —
  `tests/test_deleted_on_google.py`: it survives whether Google lists the contact as
  deleted or as changed, and the next sync sends it.
- **A lost reply to a create (§5 Step 2, CL-0314)** — `tests/test_lost_create_replies.py`:
  Google's copy is linked, an edit made since is kept, another contact is not taken for
  it, and a refused contact is sent again at once.
- **A renamed contact (§5 Step 1, CL-0323)** — `tests/test_deleted_on_google.py`,
  for both kinds of list: the row keeps its favourite mark under the new name, no second
  copy or photo file is left, and an edit made here waits for the next sync.
- **Outage vs lost grant (§3)** — a refresh raising `TransportError`, or
  `RefreshError` with `retryable=True`, makes `sync_contacts` return the
  unreachable message, leaves the token file in place, and makes
  `is_authenticated` True. A `RefreshError` with `retryable=False` makes it
  False, as before.
- **Report** — `SyncResult` counts match the operations performed; the `/sync`
  flash renders them.
- **Existing tests** that call `sync_contacts`/`_upsert_person` are updated for the
  new signature/return in the same commit.

## 14. Invariants

- **INV-1** — A contact's honest last-user-edit time lives in
  `contact_edits.edited_at`, written **only** by the user-facing `models.py`
  writers (`create_contact`, `_write_contact`, `import_contact`) and **never** by
  the sync pull (`_upsert_person`). "Locally dirty" = `edited_at >= prev_sync`
  (`last_synced_at` read at sync start), or a `sync_pending` row, which only the
  sync writes (§5 Step 3, §9; CL-0121, CL-0124). A pull can therefore never make a contact
  look user-edited, and the displayed "Last edited" is never moved by a sync.
- **INV-2** — A push never removes a value the app does not manage: multi-valued
  Google fields (emails, phones) are read-modify-written to preserve secondary
  entries, and `updatePersonFields` only ever lists managed fields.
- **INV-3** — `updateContact` always carries the etag from a `get` performed in
  the same sync step; an etag/precondition failure skips-and-reports, never
  silently overwrites newer Google data.
- **INV-4** — v2.0 never calls `deleteContact`; no local *contact* deletion
  propagates to Google. Clearing a managed **field** is not a contact deletion
  and is pushed (§6.1, INV-8).
- **INV-8** — Clearing `email`, `phone` or `notes` locally removes exactly that
  field's index-0 entry on Google and leaves entries `[1:]` intact, when that
  entry is a value the user replaced or removed here (§6.1). `names`,
  `birthdays`, `addresses` and `organizations` are never cleared by a push:
  for those, empty-locally does not imply the user cleared it (§6.1), so a
  removal would delete a value the app never managed — which is INV-2's
  prohibition. A field empty on both sides is omitted from `updatePersonFields`
  entirely. A clearable field is never silently dropped from the push, which is
  what made a clearing edit revert (CL-0064).
- **INV-5** — The scope requested is exactly `contacts` (nothing broader); `SCOPES`
  is a **single literal** (`google_auth.py` imports `google_sync.py`'s), so the two
  modules cannot diverge; and a legacy read-only token is rejected — via the token
  file's **own** recorded scopes, not the requested scopes (§3) — so no write is
  attempted without consent.
- **INV-6** — A push-create persists the new `google_id` in the same committed
  step, so a re-run never creates a duplicate Google contact for one local row.
  Load-bearing precondition: the push (Step 2) begins only after the pull (Step 1)
  has fully committed, so no push commit can flush a partially-applied pull.
- **INV-7** — On a conflict, the contact ends in exactly one of {Google applied
  locally, local pushed to Google, skipped-for-retry} — never a partial merge and
  never both writes.
- **INV-9** — A pull never deletes a contact in Step 0's `dirty_linked` set
  (§4), or one edited since. A delete tombstone for one unlinks it instead, and the
  same run's push creates it on Google again, or the next run's if it was edited
  after Step 0 (§5 Step 1, CL-0070, CL-0322). A tombstone is never skipped
  unapplied, because the sync token consumes it and Google does not resend it.

## 15. Out of scope (v2.0)

- **Pushing contact deletions** to Google (the maintainer chose "edits + new
  contacts"). A future opt-in would need a local tombstone table (deleted
  `google_id`s) since the row is gone; deferred. Field clears are **not** in this
  bucket — they ship per §6.1 (CL-0064).
- **Per-contact "don't sync to Google" opt-out** — v2.0 pushes all local-only
  contacts; a suppress flag is future work.
- **Editing/managing secondary emails/phones** — the app still models one each; it
  preserves but does not edit extras.
- **Automatic/background sync** — still user-triggered (DESIGN.md §7.2).
- **REST/JSON API** (the other half of the v2.0 line in DESIGN.md §13) — separate.
- **Photo push** — the app downloads Google photos (CL-0026) but does not upload
  local photos to Google; deferred.

---

## 16. Cold-eyes loop log

The four loops this spec's Status line records were run by the predecessor gate
(`/cold-eyes`) before this table existed, and are not back-filled here — a loop
log records what each pass found, and writing rows after the fact destroys the
thing it is kept for. Numbering continues from them. Columns are the four
questions the current gate asks, replacing the severity scale the project's
older logs use.

| Loop | Date | Lanes | Q1 | Q2 | Q3 | Q4 | Verified | Fixed | Outcome |
|------|------|-------|----|----|----|----|----------|-------|---------|
| 5 | 2026-09-20 | 2 | 0 | 4 | 1 | 0 | 5 | 5 | Gate armed by the CL-0064 amendment (§6.1, INV-8, and the contact-vs-field wording in §2/§10/§15/INV-4). **One loop only, at the user's instruction** — not run to convergence, so this is not a converged pass. Both lanes independently found the decisive defect: §6.1 as drafted would have deleted the `organizations` entry off every `type='company'` contact on Google, since §6 says the app does not manage that field for them while §6.1 read their permanent local emptiness as a clear — INV-8 against INV-2. Lane A generalised it (Q3): nothing records *which* fields a save cleared, so "empty locally" cannot by itself mean "cleared". §6.1 is now scoped to `email`/`phone`/`notes`, the three the import round-trips unconditionally, with `names` (never empty — the form rejects it), `birthdays` and `addresses` (the import drops a partial date or a `formattedValue`-less address) excluded and each exclusion given its reason. Also fixed: §5 Step 2's `updatePersonFields=<managed>` placeholder, which under the new rule would have cleared every empty managed field on every push; §6.1's revert claim, which contradicted §2's delta-sync rule — the accurate account is that the stale value returns via §5's self-echo path when the same save wrote another field, and only via a full re-sync when the clear was the sole change; and §13, which enumerated a test for every other invariant and none for INV-8. Two collateral fixes from the 4b sweep (§3's "never deletes" note, §10's risk cell) and two self-corrections at 4a step 3 (a birthday claim citing the push side instead of the import, and an overstated index-0 claim). 0 dismissed. **Unverifiable region, declared:** no Google credentials on this machine, so no claim about People API behaviour was executed — §6.1 rests on §6's pre-existing "`updateContact` **replaces** the entire value list" claim, which shipped with two-way sync. First real sync confirms it. |
| 6 | 2026-09-25 | 3 | 1 | 4 | 0 | 0 | 5 | 5 | Gate armed by the CL-0070 amendment (commit `6f7bc2b`: §3 outage vs lost grant, §5 Step 1 tombstone before deferral, §5 Step 2 re-routing, §9, §13, INV-9). **One loop only, at the user's standing instruction** — not run to convergence. Partition: every lane held all four questions; no lane lost. All three lanes independently found that §3 still called `is_authenticated` "unchanged in shape" while the amendment had it catch `GoogleUnreachable` and return True — followed literally, the /sync page crashes during an outage. All three also found §5 Step 1's deferral still said `return False`, where the code returns `None` since CL-0070's first commit; one lane found the same sentence still put the deferral "at its top", against the new tombstone-first order. One lane found INV-9's "never deletes a contact the user edited since the last sync" wider than the rule, since §4's dirty set is empty until a sync completes; INV-9 now names Step 0's `dirty_linked` set. Three lanes' open question about a refresh failing mid-sync became a verified finding: §9 is scoped to the refresh at the start of a sync (§3). 4 of 5 findings anchor inside the armed span; the `return False` one was stale text from CL-0070's code commit. Open questions resolved clean, not tallied: `_push_update` passes `num_retries`; DESIGN §6.2's revoke wording changes no path; the unlink branch's return value is local. All three lanes disclosed arriving with the git snapshot naming this amendment's commit subject. |
| impl | 2026-11-05 | 0 | — | — | — | — | — | — | Not a review loop; no reviewer was dispatched. CL-0117 amendment to §9: a scope 403 is one whose reason is `insufficientPermissions` or `ACCESS_TOKEN_SCOPE_INSUFFICIENT`, matched by `google_sync._SCOPE_DENIED_REASONS`; any other 403 takes the per-contact path. No invariant added or withdrawn. No gate: an amendment gets no automatic review (global rule 14). |
| impl | 2026-11-05 | 0 | — | — | — | — | — | — | Not a review loop; no reviewer was dispatched. CL-0121 amendment to §4 (dirty_linked SQL adds sync_pending and `since`), §5 Step 3 (the baseline always advances), §7 (conflicts judged against `since`; a missing updateTime marks the contact pending), §9 Partial run (per-contact pending rows replace holding the baseline) and INV-1 (pending counts as dirty). No invariant added or withdrawn. |
| impl | 2026-11-06 | 0 | — | — | — | — | — | — | Not a review loop; no reviewer was dispatched. CL-0124 amendment to §4 (dirty_linked uses `>=`), §5 Step 0 (snapshot under `BEGIN IMMEDIATE`, records `started`), §5 Step 3 (marks edits at or after `started` pending, `since` the new baseline), §7 (Google's time compared in whole seconds), §9 Partial run and INV-1. No invariant added or withdrawn. No gate: an amendment gets no automatic review (global rule 14). |
| impl | 2026-11-06 | 0 | — | — | — | — | — | — | Not a review loop; no reviewer was dispatched. CL-0125 amendment to §9: a 404 while pushing a linked contact is treated as a tombstone (unlink, delete its `sync_pending` row, re-created next sync); other errors stay pending. No invariant added or withdrawn. No gate: an amendment gets no automatic review (global rule 14). |
| impl | 2026-11-08 | 0 | — | — | — | — | — | — | Not a review loop; no reviewer was dispatched. CL-0126 amendment to §7 (a pending contact with no `updateTime` on three syncs, counted in `sync_no_time`, takes Google's copy and is named in the report), §8.1 (`SyncResult.no_time_google`) and §9 Partial run. Decided by the user 2026-11-08. No invariant added or withdrawn. No gate: an amendment gets no automatic review (global rule 14). |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0167 amendment to §4: a migration and its `schema_version` row now commit together, so the crash-window reason is gone. No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0171, CL-0172, CL-0173 and CL-0175 amendments to §5, §6 and §7: one sync at a time, a linked company keeps its type, a contact deleted meanwhile is skipped, a long name list is cut. No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0295 amendment to §2 and §5: contacts written to Google are recorded in `push_echoes`, so one deleted here is not added again by its own echo. No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0221 amendment to §5, §7 and §13: contacts are read, created and updated in batches, and a refused batch is sent again without the contact at fault. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0318 amendment to §1 and §5: the live read asks for `metadata`, and an update sends the contact source back. CL-0319 amendment to §8.1: the Sync page keeps its messages. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0320 amendment to §5 Step 1, §8.1 and §13: a linked contact the pull should have returned is read by name, and a 404 is treated as a tombstone; the pull asks for `metadata`. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0322 amendment to §5 Step 1, §13 and INV-9: a contact edited since Step 0 is deferred, or unlinked by a tombstone, like one edited before it. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0323 amendment to §5 Step 1 and §13: a contact Google renamed is relinked, not added again. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0314 amendment to §5 Step 2 and §13: contacts sent without an answer are linked by the next pull, not created again. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0301 amendment to §5 Step 2: connecting to Google no longer clears `creates_sent`, as that spec's §4.6 settled. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0300 amendment to §2, §4, §5 Step 1, §8.1 and §13: a contact deleted here or on Google goes to the trash, and one the user deleted is not added back while it is there. INV-4 and INV-9 stand. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0326, CL-0327 and CL-0328 amendments to §4, §5 Step 0, §6, §6.1, §7 and INV-8: a birthday Google cannot hold stays here, edits without a baseline are kept, and only a value the user replaced here is cleared on Google. INV-8 narrowed; no invariant added or withdrawn. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0333 amendment to §6: a name, birthday or biography from the person's Google profile is not sent back. No invariant added or withdrawn. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0337 and CL-0338 amendments to §5 Steps 1 and 3 and §8.1: a contact that fails to import is reported and asked for again, and connecting clears the sync token and waits for a running sync. No invariant added or withdrawn. |
