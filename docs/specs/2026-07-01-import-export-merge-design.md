# Import / Export / Merge — Design (CL-0022, CL-0023, CL-0024)

Status: Implemented, released in 1.0.0.
Date: 2026-07-01
Extends DESIGN.md §9 (routes), §13 (version plan), §14 (file budget). The
DESIGN.md §13 (v1.1 row) and §14 (budget) edits land in the same change-set as
this spec — they are applied, not merely planned. All three features ship in
**v1.1**.

Sections: [1 Overview](#1-overview) · [2 CSV import](#2-csv-import-cl-0022) ·
[3 vCard](#3-vcard-import--export-cl-0023) · [4 Merge](#4-merge-duplicates-cl-0024) ·
[5 Data model](#5-data-model-changes) · [6 Security](#6-security--robustness) ·
[7 Files & budget](#7-new--changed-files--size-budget) · [8 Testing](#8-testing-per-designmd-11) ·
[9 Invariants](#9-invariants) · [10 Out of scope](#10-out-of-scope) ·
[11 Loop log](#11-cold-eyes-loop-log).

## 1. Overview

Three related features for getting contacts in and out of the app, plus a
cleanup tool:

- **CL-0022 — CSV import** with a column-mapping screen that learns from prior
  imports.
- **CL-0023 — vCard (.vcf) import and export**, hand-rolled (no new dependency).
- **CL-0024 — Merge** on the Duplicates page: field-level, no data loss.

All three run single-user on localhost, reuse the existing data-access layer
(`models.py`), the `custom_fields` EAV table, and `phoneutil`. No REST/JSON API
is added.

**Shared multi-value rule** (used by §2.3 and §3.2): the first value is the
primary email/phone; every additional value becomes a custom field whose label
is sanitised to pass `valid_field_name` (§2.3). One helper implements it so CSV
and vCard agree.

### 1.1 Routes (all on the existing `contacts` blueprint)

| Method(s) | Path | Endpoint | Purpose |
|-----------|------|----------|---------|
| GET, POST | `/contacts/import` | `contacts.import_view` | GET: upload form. POST: CSV → render mapping screen; vCard → import immediately + summary (§3.2) |
| POST | `/contacts/import/apply` | `contacts.import_apply` | Apply a mapped CSV import + summary |
| GET | `/contacts/export/vcard` | `contacts.export_vcard` | Download all contacts, or the filtered list, as `.vcf` |
| GET | `/contacts/<id>/vcard` | `contacts.contact_vcard` | Download one contact as `contact.vcf` |
| POST | `/contacts/export/selected` | `contacts.export_selected` | Download the ticked contacts as `.vcf` (CL-0303) |
| POST | `/contacts/merge` | `contacts.merge_preview` | Render the read-only field-picker (no writes) |
| POST | `/contacts/merge/apply` | `contacts.merge_apply` | Perform the merge |

Every `url_for(...)` in this spec (e.g. `url_for('contacts.merge_preview')`)
refers to these endpoint names. DESIGN.md §9's route table gains these rows.

## 2. CSV import (CL-0022)

### 2.1 Flow — two stateless screens

1. **Upload** (`GET /contacts/import` form → `POST /contacts/import`
   = `import_view`): user selects a `.csv` (or `.vcf`, §3.2). The file is
   decoded as **`utf-8-sig`** (strips a UTF-8 BOM, which most spreadsheet
   exports carry); a `UnicodeDecodeError` flashes "Could not read file — please
   save it as UTF-8 CSV." and returns to the upload form. Server parses the
   header row and first 5 data rows for a preview. Nothing is written to disk.
2. **Map** (rendered by `import_view` on a CSV POST): one
   `<select name="map_<i>">` per source column `i`, targeting one of
   `Name | Type | Email | Phone | Notes | Tags | Custom field | Ignore`; plus a
   `default_type` select (`individual`/`company`, defaulting to the user's
   `default_type` setting) applied to rows whose mapped Type cell is blank or
   absent. The decoded CSV text is carried forward in a hidden
   `<textarea name="csv_text">` (textarea escaping touches only `<` and `&`, so
   inflation is negligible).
3. **Apply** (`POST /contacts/import/apply` = `import_apply`): receives
   `csv_text`, every `map_<i>` select, and `default_type`. It re-parses
   `csv_text` with `csv.reader` (default dialect), recomputes `header_signature`
   from the **parsed header row** (§2.4), applies the mapping row-by-row, saves
   the profile (§2.4), and renders the summary (§2.5).

Because the signature is derived from the *parsed* header row (post
`csv.reader`), not the raw bytes, it is unaffected by the browser's CRLF↔LF
normalisation or a stripped trailing newline in the carried textarea — the
Upload and Apply screens provably compute the same signature.

### 2.2 Mapping pre-fill precedence

Each `map_<i>` select is pre-selected by, in order:

1. **Saved profile** — a mapping previously chosen for this exact header layout
   (§2.4).
2. **Name guess** — case-insensitive match of the header against an alias table
   (`name`→Name; `first name`/`last name`→Name, §2.3; `type`/`category`→Type;
   `email`/`e-mail`/`email address`→Email; `phone`/`mobile`/`tel`→Phone;
   `email <n>` and `phone <n>`→the same (CL-0299); `notes`/`note`→Notes; `tags`/`tag`→Tags). Unmatched headers default to Ignore.
3. **Ignore**.

Only the pre-selection is automatic; the user reviews and can change every
select before importing.

### 2.3 Multi-value, name assembly, and label sanitising

- **Name.** One column → Name uses its value. Two+ columns → Name (e.g.
  `First Name` + `Last Name`) join their non-empty values with a single space in
  source-column order.
- **Extra Email / Phone.** More than one column may map to Email (or Phone). The
  **first non-empty** value (in source-column order) becomes the contact's main
  email/phone; each **additional** one is an extra email or phone with no label,
  not a custom field (CL-0299).
- **Custom-field labels are sanitised.** Any label from a source header (a
  column mapped to `Custom field`) is passed through a sanitiser: chars outside `[a-zA-Z0-9_ ]` → space, runs of spaces
  collapsed, trimmed, truncated to 64. Empty result → `Field <n>`. The sanitised
  label MUST pass `models.valid_field_name` (a whole-string match of
  `[a-zA-Z0-9_ ]{1,64}`) before use — nothing that fails it
  reaches `_validate_custom_field_names` (INV-4).

### 2.4 Learning — `import_profiles`

- New table (migration `004_import_profiles.sql`):
  ```sql
  CREATE TABLE IF NOT EXISTS import_profiles (
      header_signature TEXT PRIMARY KEY,
      mapping          TEXT NOT NULL,   -- JSON: [target, ...], one per column
      default_type     TEXT NOT NULL,
      updated_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
  );
  ```
- `header_signature` = SHA-256 hex of the parsed header list: each header
  `strip()`-ed and lower-cased, joined with `\x1f`, preserving source order.
  Fixed-size; one row per distinct layout.
- On **Apply**, upsert (`INSERT ... ON CONFLICT(header_signature) DO UPDATE`).
  `mapping` lists one target per column in header order, so two columns sharing a
  header keep separate choices (CL-0097). A profile saved earlier as an object
  keyed by header text still pre-fills, by header.
  On **Upload**, look up and use as top-precedence pre-fill (§2.2). Saved keys
  absent from the current file are ignored; current headers absent from the
  saved mapping fall through to name-guess.

### 2.5 Duplicate handling — additive update

For each parsed row, resolve a **match** against the contacts that were there
before this import. Two rows of one file are two people, even when they share an
email or a name (CL-0330).

1. If the row has a non-empty mapped email: a contact with that email as its main
   or an extra one, compared case-insensitively. Only the row's main email is looked for.
2. Only when the row has no email (none mapped, blank, or moved by the check
   below), on the mapped name — a row whose email matches nobody is a new
   contact, even when its name is taken (CL-0145):
   a contact with the same `contact_lookup.name_key`, the key
   `models.find_duplicates` compares too, so accented names match in any case
   (CL-0156).

Of several matches, one with the row's name wins, then one with its phone, then
the lowest id.

- **No match** → create a new contact.
- **Match** → **additive update only**: add each email and phone the contact lacks
  after its own, compared by `models.value_key`, and fill an empty label of one both
  have (CL-0299). Set the notes **only if they are currently NULL/empty**; never
  overwrite a non-empty value. Add a custom field **only if the existing
  contact has no custom field of that name** (case-insensitive, per
  `idx_cf_unique`, `migrations/002:17`).
  Tags the contact lacks are added (CL-0302), which does not mark it edited:
  tags are not sent to Google.
- **Empty rows** (no mapped name and no mapped email) are skipped.

Before matching, both import paths hold every email and phone to the contact
form's rules (CL-0147): a phone is formatted, and a value the form would refuse
becomes the row's next free `Email <n>` / `Phone <n>` custom field. A warning says
so, or says the value was not saved when a matched contact has no free field of
that name.
Notes and custom values may be longer than the form allows, up to
`MAX_IMPORTED_LEN`: a Google sync stores such values. A longer one, or a name
past `MAX_NAME_LEN`, is cut with a warning (CL-0331). A CSV cell loses the
leading quote that §3.1's export adds against formulas, and a file of more than
`_MAX_COLUMNS` columns is refused (CL-0343).
New custom fields stop at `MAX_CUSTOM_FIELDS`, counting those a matched contact
already has; the rest are dropped with a warning (CL-0146). Extra emails and phones
stop at `MAX_EXTRAS` of each (CL-0299), and tags at `MAX_TAGS`, the same way. The Type cell is
read in any letter case (CL-0148).

The summary reports: created N, updated M (listing updated names), skipped S
(blank), and warnings: one per value or row for the cases above, and one per
unknown type value, counting the rows read as the default type. This satisfies
"advise the user the contact exists and only new fields are imported."

### 2.6 Edge cases (CSV)

- **Ragged rows.** Fewer cells than headers → right-pad with empty strings; more
  cells → surplus ignored (`zip` against the header list).
- **Duplicate source headers.** Two columns sharing a header (e.g. two `Email`
  columns) are disambiguated **by appending ` <n>` for the 2nd+ occurrence**
  before use as a custom-field label: headers `Email`,`Email` → labels
  `Email`,`Email 2`, never a collision on `idx_cf_unique`. The `header_signature` (§2.4) uses the
  normalised ordered header list, so duplicate headers still yield a stable
  signature.
- **Encoding.** Decoded `utf-8-sig` (§2.1); non-UTF-8 flashes an error, not 500.
- **Malformed CSV.** `csv.Error` is caught and flashed.

### 2.7 Data-layer helper

`import_contact(db, fields: dict, custom_fields: list[tuple[str, str]]) ->
tuple[int, str, int]` in `models.py`: takes a parsed dict (deliberately — the
importer builds fields dynamically from the mapping, unlike `create_contact`'s
flat kwargs), resolves the match (§2.5), performs create-or-additive-update,
and returns
`(contact_id, 'created' | 'updated', dropped)`, `dropped` being the custom
fields past `MAX_CUSTOM_FIELDS` and the emails and phones past `MAX_EXTRAS`.
The dict's `emails` and `phones` are lists of `(value, label)`, main one first (CL-0299).
Reuses `_validate_contact_type` / `_validate_custom_field_names`.

It runs inside the caller's `import_transaction(db)`, which opens with
`BEGIN IMMEDIATE` so two imports at once cannot both miss the match (CL-0149).
The route puts up to `_ROWS_PER_SAVE` rows in one transaction: a save per row is
slow, and one for the whole file would keep other saves waiting (CL-0220). A
refused row undoes only its own writes (a savepoint).

## 3. vCard import & export (CL-0023)

New module `vcard.py` — a small hand-rolled parser and emitter. No dependency:
our record is one name + emails + phones + custom fields, vCard 3.0 is a
line-based text format, and the popular lib (`vobject`) is heavier and lightly
maintained.

### 3.1 Export — `GET /contacts/export/vcard`

- Emits one `.vcf` for all contacts, or for those the contact list's filters
  match, as the CSV export does (CL-0304), `Content-Type: text/vcard`, filename
  `contacts.vcf`. **Both exports stream, per DESIGN §7.2 (CL-0067):** the view
  returns a generator wrapped in `stream_with_context`, yielding one CSV row or
  one vCard at a time. Rows are read from a live cursor rather than
  `fetchall()`, so `export_contacts` returns its cursor, not a list. Neither
  export holds the whole database, nor the whole file, in memory.
- **The generator opens its own connection** (`get_db()` inside the generator
  body) and runs the query there. Flask tears down the view's app context —
  closing any connection the view opened — before the first chunk is sent, and
  runs the generator in a fresh context, so a cursor created in the view is
  already closed by then. That context's teardown closes the generator's
  connection after the last chunk.
- **Export must load each contact's custom fields in ONE query**, a `LEFT JOIN`
  of `custom_fields` onto `contacts` ordered by `name COLLATE NOCASE`, then
  contact id, then the custom field's id (the order the user gave them, CL-0334),
  grouped per contact as it streams. A `get_custom_fields` call per contact is
  an N+1 and is not allowed. The CSV export's core-columns query
  (`export_contacts`) must **not** be reused for vCard, or the `X-CL` lines —
  and INV-2 — are silently lost.
- **A failure mid-stream truncates the download.** The status line and headers
  have already gone out, so the client sees a `200` whose body stops early and
  reports the download as incomplete. That is the accepted cost of streaming at
  single-user scale; the server log carries the traceback.
- Per contact (vCard **3.0**): `BEGIN:VCARD` / `VERSION:3.0` / … / `END:VCARD`.
  - Individuals: `FN:<name>` + `N:<family>;<given>;;;`, splitting the name at
    its last space: the last word is the family name, the rest the given name
    (CL-0093). A one-word name is given only: `N:;<name>;;;`. Other apps sort
    and display by `N`; import reads `FN` first (§3.2), so the name
    round-trips unchanged. Companies: `FN:<name>` + `N:;;;;` (RFC 2426 makes
    `N` required in 3.0) + `ORG:<name>`.
  - One `EMAIL:<email>` or `TEL:<phone>` for each email and phone, main one first,
    with its label as CL-0299's spec §4.6 says; `NOTE:<notes>` when present.
  - `CATEGORIES:<tag>,<tag>` when the contact has tags (CL-0302). The CSV export
    puts them in one `Tags` column, joined with `, `; a tag never holds a comma. After it
    come as many `Email 2`… and `Phone 2`… columns as the exported contacts need,
    without labels (CL-0299).
  - **Three custom fields map to standard properties (CL-0075)**, matched by
    name case-insensitively — the same three Google sync maps (DESIGN §8.2):
    - `birthday` → `BDAY:YYYY-MM-DD`, or `BDAY:--MM-DD` with no year — only when
      the value matches the app's birthday format (`models._BIRTHDAY_RE`);
      any other value stays `X-CL`.
    - `address` → `ADR:;;<value>;;;;` — the whole text in the street part.
    - `organization` → `ORG:<value>`, on an individual's card only. A company
      card's `ORG` is its name, so there it stays `X-CL`.

    Each carries `X-LABEL=<name>` as a parameter, so the field name's exact
    spelling survives a round trip; other readers ignore an unknown `X-`
    parameter.
  - **Every other** custom field is emitted as `X-CL;X-LABEL=<name>:<value>`. That
    includes one named `Email 2` or `Phone 2`, which §2.5's check makes from a value
    that is not an email or phone: never as an `EMAIL`/`TEL`. The property
    name is the fixed token `X-CL`; the original field name rides in the mandatory
    `X-LABEL` param (de-sanitising on import would be lossy, so the param is
    always emitted). Custom-field names are already constrained to
    `[a-zA-Z0-9_ ]`, so the `X-LABEL` value is all vCard param SAFE-CHARs (no
    `; : ,`) and needs no quoting or caret-escaping.
- Property **values** are escaped per RFC 6350/2426: `\`→`\\`, `,`→`\,`, `;`→
  `\;`, newline→`\n`. A line longer than 75 octets is folded (CRLF plus one
  space, RFC 6350 §3.2), never inside a multi-byte UTF-8 character.

### 3.2 Import — `POST /contacts/import` accepts `.vcf` too

The upload form (§2.1) offers both CSV and vCard. A `.vcf` upload (detected by
extension or a leading `BEGIN:VCARD`) skips the mapping screen — vCard is
self-describing — and `import_view` **imports it immediately on that single POST
and renders the summary**. This is deliberately asymmetric with CSV (which
previews first): vCard needs no field mapping, and additive import (§2.5) is
non-destructive, so there is nothing to preview-gate. CSRF is validated on this
POST like any other (§6).

- Parses vCard **3.0 and 4.0**, plus 2.1's quoted-printable values (below). Unfolds continuation lines (leading space/tab
  continues the previous) first, then splits each `PROP;PARAMS:VALUE`.
- **Name.** `FN` → name; if no `FN`, assemble from `N`'s structured parts. A card
  with neither a usable `FN` nor `N` is **skipped and counted** in the summary
  (`contacts.name` is `NOT NULL`).
- **Type.** `company` iff the card has `KIND:org` (4.0) **or** an `ORG` property
  while the `N` given-name and family-name parts are both empty — where an
  **absent `N` line counts as both-parts-empty** (so an `FN`+`ORG`-only card is a
  company). Else `individual`. This is analogous to the Google-import heuristic
  (`google_sync._upsert_person`, CL-0010, which keys on People-API
  `givenName`/`familyName` — "an org with no personal name"); vCard has no such
  fields, so the predicate is defined here on `N`/`KIND`.
- **Values.** Each `EMAIL` → an email and each `TEL` → a phone, the first of each
  being the main one, with its label as CL-0299's spec §4.6 says; `NOTE` → notes. A
  `tel:` URI (4.0) is read as its number, and its `ext=` becomes a `Phone
  extension` custom field (CL-0151).
- `CATEGORIES` → tags, from every such line, split at unescaped commas (CL-0302).
- `BDAY` → custom field `birthday`, stored as `YYYY-MM-DD` or `MM-DD` when the
  value is `YYYY-MM-DD`, `YYYYMMDD`, `--MM-DD` or `--MMDD` (a trailing time is
  dropped); any other value is kept as written. `ADR` → `address`: its
  non-empty components joined with `, `. `ORG`, joined the same way (CL-0153),
  on a card that is not a company (see Type) → `organization`. The first of each counts. An `X-LABEL` param
  gives the field name instead, but only when it passes `valid_field_name`;
  otherwise the default name stands (INV-4).
- `X-CL` properties → custom fields, name from the `X-LABEL` param — still
  read, so every file exported before CL-0075 still imports. Where a standard
  property produced a custom field under the rules above and an `X-CL` has the
  same name, compared case-insensitively as `idx_cf_unique` does, the standard
  property wins. A company's `ORG` produces no custom field, so its `X-CL`
  `organization` is kept.
- **Quoted-printable.** A value whose params include `ENCODING=QUOTED-PRINTABLE`
  or a bare `QUOTED-PRINTABLE` (vCard 2.1, still common in Android exports) is
  decoded, in its `CHARSET` (UTF-8 when absent or unable to decode it), before anything else reads it.
  Its soft line breaks are joined during unfolding: a quoted-printable line
  ending in `=` continues on the next line, which has no leading space.
- Unescapes `\\ \, \; \n` in values.
- **Skipped cards.** A card with no usable name, or with no `END:VCARD` (a file
  cut short), is skipped, and the summary counts them (CL-0292).
- **Empty / zero-card file** → flash "No contacts found in the file."

## 4. Merge duplicates (CL-0024)

### 4.1 Entry point

`templates/duplicates.html`'s existing bulk-select `<form>` (POST →
`bulk_delete`) gains a **"Merge selected"** button beside
"Delete selected". It is a plain submit button that overrides only the form's
`action` (keeping the form's default **POST** method):

```html
<button type="submit" formaction="{{ url_for('contacts.merge_preview') }}">
    Merge selected
</button>
```

This POSTs the whole form — the checked `selected` ids, plus the existing
`_csrf_token` and `ref` hidden fields — to `merge_preview`. **POST (not GET) is
deliberate:** it keeps the CSRF token in the request body, out of the URL /
browser history / referrer (a GET-serialised form would leak the token into the
query string). `_check_csrf` validates it like any POST (INV-5).

### 4.2 Merge preview — `POST /contacts/merge` (`merge_preview`, read-only)

Reads `request.form.getlist('selected')`. **Server-side guard:** requires
**2+ distinct** ids — 0 or 1 flashes "Select at least two contacts to merge."
and redirects to the page the merge started from (its `ref`, else the contact
list). The merge page's Cancel and every refused apply return there too, with
Duplicates as the apply fallback (CL-0120). (There is no JS pre-check as there is
for delete, so this guard is the only gate.) The route performs no writes. It
renders `merge.html`:

- One row per core field (`name`, `type`, `email`, `phone`, `notes`): the
  distinct non-empty values among the selected contacts as radio options, the
  first pre-selected. For email and phone these are the main ones.
- **Custom fields** unioned by name, compared **case-insensitively** (so
  `Nickname`/`nickname` are one field, never two rows that would collide on
  `idx_cf_unique`). A name whose values differ becomes a radio group; a name
  unique to one contact carries as-is; a contact with zero custom fields
  contributes none.
- The **survivor** is the lowest-`id` (oldest) contact, stated on-screen; the
  rest go to the trash on apply (CL-0300). `merge.html`'s own `<form method="post"
  action="{{ url_for('contacts.merge_apply') }}">` carries a fresh CSRF token,
  the chosen values, `survivor_id`, and the `loser_ids`.

### 4.3 Apply — `POST /contacts/merge/apply` (`merge_apply`)

The route checks the chosen core fields with `validate_core_fields` from
`routes/contacts.py`, the contact form's own checks (CL-0079). A core or custom
value over its length cap is accepted when one of the merged contacts already
holds it, since Google sync stores values without the caps (CL-0159). So is an
email or phone the form would refuse (CL-0335). The chosen email and phone are the
main ones, and every other one of any merged contact follows with its label, unless
the merged contact has it already (CL-0299). A merge that would pass `MAX_EXTRAS` is
refused. A custom field still named `Email <n>` or `Phone <n>` is kept under the next
free such name. The survivor is a favourite if any of them was
(CL-0336). A
`survivor_id` or `loser_id` that is not a possible id, or is repeated, refuses
the whole request with "Invalid merge request." (CL-0161). The page posts back
`models.contact_version` of the contacts it showed; when one has changed since,
nothing is merged and the user is told so (CL-0339).
`merge_contacts(db, survivor_id, loser_ids, fields, custom_fields)` in
`models.py`. To satisfy INV-3 (atomic) and INV-4 (validated) without duplicating
the write path, `update_contact`'s body is refactored into a private
`_write_contact(db, contact_id, type, name, emails, phones, notes,
custom_fields)` helper (validators + `UPDATE` + custom-field replace, **no**
transaction wrapper). Then:

- `update_contact` becomes `with db: _write_contact(...)` (behaviour unchanged).
- `merge_contacts` runs one `with db:` block: guard that ids exist, are
  distinct, and `survivor_id ∉ loser_ids`; call
  `_write_contact(db, survivor_id, …chosen…)`; then move each loser to the trash (its custom
  fields cascade via the `ON DELETE CASCADE` in `migrations/001_initial.sql`,
  with the `PRAGMA foreign_keys=ON` that `db.py::get_db` sets). One `with db:` → atomic (no nested transaction; `_write_contact`
  has no wrapper of its own).

On success, redirect to the survivor's detail page with a success flash naming
how many were merged.

## 5. Data-model changes

Migration `004_import_profiles.sql` (§2.4). No change to `contacts` or
`custom_fields`. `db.init_db()` sorts and applies every `migrations/*.sql` once,
tracked in `schema_version` (`db.py::init_db`); `004` is picked
up in order and must be idempotent (`CREATE TABLE IF NOT EXISTS`) — it is.

## 6. Security & robustness

- **Upload cap.** Add `MAX_CONTENT_LENGTH = 5 * 1024 * 1024` to the `Config`
  class in `config.py` (picked up via `app.config.from_object(Config)` in
  `create_app`); an oversize request gets Flask's 413 before any
  handler runs. This hard ceiling covers both the file upload and the
  carried-CSV re-post. In addition, the upload handler rejects a **decoded body
  larger than 1 MiB** (counted in uploaded bytes) with a flashed error. The
  mapping form re-posts `csv_text` (§2.1) as `multipart/form-data`, which only
  turns each line break into CRLF, so the re-post stays at most twice the upload
  and under `MAX_CONTENT_LENGTH`. Urlencoded, a byte grows up to three times and
  a line break six (CL-0097). Flask's separate cap on form fields
  (`MAX_FORM_MEMORY_SIZE`, set in `config.WEB_SECURITY`) leaves room for that
  re-post (CL-0144), and a 413 shows the app's own error page. Both
  bounds are tested (§8).
- **CSRF.** The new POST endpoints — `import_view` (POST), `import_apply`,
  `merge_preview`, `merge_apply` — all carry the signed token in the body,
  validated by the blanket `_check_csrf` before-request hook (in `create_app`,
  fires on every POST/PUT/DELETE, no exemptions). The GET endpoints
  (`import_view` GET form, `export_vcard`) are read-only and need no token.
- **XSS.** All imported values render through Jinja2 autoescaping; preview,
  mapping, merge, and summary use no `Markup()`.
- **File-type branch.** `.vcf` / leading `BEGIN:VCARD` → vCard path; else CSV.
  Malformed files flash a specific error (catch `csv.Error`,
  `UnicodeDecodeError`, and vCard parse errors — no bare `except`), never 500.
- **CSV injection on import is not applicable** (we read, not execute). The
  export guards against it: DESIGN.md §6.4.

## 7. New / changed files & size budget

- **New:** `vcard.py`, `templates/import.html`, `templates/merge.html`,
  `migrations/004_import_profiles.sql`.
- **Changed:** `routes/import_export.py` (import, CSV mapping and both
  exports), `routes/merge.py` (merge), `models.py` (`import_contact`,
  `merge_contacts`, `_write_contact` extraction, profile get/save,
  `export_contacts` returning a cursor, a vCard-export query that includes
  custom fields — §3.1),
  `config.py` (`MAX_CONTENT_LENGTH`),
  `templates/duplicates.html` (merge button), `templates/base.html` (Import nav
  link), the import page (vCard export link).
- **DESIGN.md — already edited in this change-set (not merely planned):**
  - §14 file budget — Python cap raised `< 50 KB` → `< 100 KB`, labelled a
    **soft target**, scoped to shipped app `.py` **excluding `tests/`**, with a
    back-reference to this spec. (Shipped app source was ~58 KB before and is
    ~85 KB after these three features.)
  - §13 version plan — the v1.1 row now reads "CSV import, vCard import/export,
    merge duplicates".

## 8. Testing (per DESIGN.md §11)

- **`vcard.py` units:** emit → parse → all fields + custom fields round-trip
  (via `X-CL`/`X-LABEL`, incl. a custom field named `Email 2`, which is not
  written as an `EMAIL`); parse a real-world 3.0 and a 4.0 sample;
  multi-`TEL`/`EMAIL` → as many emails and phones, with their labels;
  value escaping of `,;\`+newline; line-unfolding; a card with no `FN`/`N` is
  skipped; an empty file imports nothing.
- **CSV import units:** mapping applies; two Name columns join; an extra Email
  column → an extra email; duplicate `Email` headers → `Email`/`Email 2`
  labels with no `idx_cf_unique` violation; a header with illegal chars is
  sanitised to a valid label; additive update fills only blank fields and never
  overwrites; a blank mapped email falls through to the name match; a
  case-insensitive custom-field name is not re-added; ragged rows padded;
  `utf-8-sig` BOM stripped; blank rows skipped; profile saved then pre-fills on
  the same header signature.
- **Merge units:** `merge_contacts` updates survivor, moves losers **and their
  custom fields** to the trash, unions custom fields (case-insensitive, no
  `idx_cf_unique` violation), rejects `survivor ∈ losers` and <2 ids; a forced
  mid-merge failure leaves survivor + all losers unchanged (INV-3 rollback);
  `_write_contact` reuse keeps `update_contact` behaviour unchanged.
- **Standard-property tests (CL-0075):** each of the three maps both ways,
  including a yearless birthday and a non-date birthday (stays `X-CL`); a card
  from another app with `BDAY`/`ADR`/`ORG` and no `X-LABEL` imports them; an
  `X-CL`-only file from before CL-0075 still imports; a company card carries
  `N`; a line over 75 octets folds and a multi-byte character is never split;
  a quoted-printable note with a soft line break decodes.
- **Export tests (CL-0067):** each export's body arrives in at least one chunk
  per contact, so a buffered body wrapped in a one-yield generator fails;
  `export_contacts` returns a cursor, not a list; the vCard export issues the
  same number of SQL statements for one contact as for many, so the N+1 cannot
  return; contacts whose custom fields interleave in name order keep their own
  fields.
- **Route tests:** `/contacts/import` (CSV mapping + vcf immediate-import)
  end-to-end; `merge_preview` renders and rejects <2 selected; `merge_apply`
  merges; **a CSRF-missing POST to each of `import_view`, `import_apply`,
  `merge_preview`, and `merge_apply` is rejected**; an upload over
  `MAX_CONTENT_LENGTH` → 413, and a decoded body over 1 MiB → flashed error.

## 9. Invariants

- **INV-1.** Additive import never overwrites an existing non-empty core field or
  an existing custom-field name.
- **INV-2.** A vCard produced by export, re-imported into an empty DB, reproduces
  the same contacts, emails, phones and their labels, custom fields and tags. (Lossless
  because each email and phone is its own `EMAIL` or `TEL` (CL-0299), custom-field names
  are constrained to `valid_field_name`, and every custom field round-trips via `X-CL`, or
  via `BDAY`/`ADR`/`ORG` carrying its name in `X-LABEL`.) The exception is an email or
  phone the contact form would refuse or reformat, which a Google sync or an
  import before CL-0147 can have stored: import applies §2.5's check to it.
  A value past §2.5's import limits is cut.
- **INV-3.** Merge is atomic: on any failure survivor and all losers are left
  exactly as before (single `with db:` block).
- **INV-4.** No import/merge value bypasses `_validate_contact_type` /
  `_validate_custom_field_names`; every generated or derived custom-field label
  passes `valid_field_name` first.
- **INV-5.** Every new POST route validates CSRF via `_check_csrf`.

## 10. Out of scope

- Two-way / write-back sync (CL-0033), contact photos (CL-0026), Google groups.
- Column-mapping for vCard (self-describing) and a JSON API.

## 11. Cold-eyes loop log

This spec's first review ran under the predecessor gate (`/cold-eyes`) before
the project kept loop logs, and is not back-filled here. Columns are the four
questions the current gate asks.

| Loop | Date | Lanes | Q1 | Q2 | Q3 | Q4 | Verified | Fixed | Outcome |
|------|------|-------|----|----|----|----|----------|-------|---------|
| 1 | 2026-09-28 | 2 | 3 | 0 | 2 | 1 | 6 | 6 | Gate armed by the CL-0067 amendment (§3.1 streaming and the single custom-field query, §7, §8, §10). **One loop only, at the user's standing instruction** — not run to convergence. Every lane held all four questions. Found while building the packet, by running it: the draft said `stream_with_context` keeps the view's connection open, but Flask 3.1 tears the view's context down first, so a cursor made in the view is closed before the first chunk — §3.1 now has the generator open its own connection. Both lanes found the join's sort order named no collation (a literal build reorders the export), that nothing said `export_contacts` stops returning a list, and that §8's `is_streamed` check passes a buffered body wrapped in a one-yield generator — §8 now asks for one chunk per contact. Both lanes also found §7 naming `routes/contacts.py` for routes that live in `routes/import_export.py` and `routes/merge.py`; outside the amendment, fixed because no loop remains. A lane's open question became the sixth fix: measured under the app's `make_server`, a mid-stream failure logs its traceback and the client sees an incomplete download, not a clean short file. Five of six findings anchor inside the amendment. Neither lane arrived with a git snapshot. |
| 2 | 2026-09-28 | 2 | 0 | 1 | 2 | 0 | 3 | 3 | Gate armed by the CL-0075 amendment (§3.1 standard BDAY/ADR/ORG export, company `N`, folding; §3.2 their import, X-CL precedence, quoted-printable; INV-2; §8). **One loop only, at the user's standing instruction** — not run to convergence. Both lanes held all four questions. Both found the X-CL precedence sentence builds two ways: read broadly it drops every company's `X-CL organization` (INV-2), and a case-sensitive name match inserts two names `idx_cf_unique` treats as one; it is now scoped to a standard property that produced a custom field, compared case-insensitively. One lane found a foreign `X-LABEL` on BDAY/ADR/ORG used unchecked, against INV-4; it now falls back to the default name. A lane's open question became the third fix: quoted-printable soft breaks must be joined during unfolding, since §3.2 unfolds before it splits. All three anchor inside the amendment. **Unverified, declared:** whether other readers accept `BDAY:--MM-DD` in a 3.0 card needs a target app, which this machine cannot run. Open question resolved clean, not tallied: `ORG`'s whole unescaped value is the builder's call. Neither lane arrived with a git snapshot. |
| 3 | 2026-10-02 | 2 | 0 | 1 | 1 | 0 | 2 | 0 | Gate armed by the CL-0093 amendment (§3.1: an individual's `N` split at the last word). **One loop only, at the user's standing instruction** — not run to convergence. Both lanes held all four questions and confirmed import reads `FN` before `N`, so INV-2 holds. Both raised that the emitter and `test_vcard` still write the whole-name `N`; dismissed — the amendment precedes its code, which lands next with the test. Out of radius, filed as CL-0097 at lane detail: a saved CSV mapping keyed by header loses a duplicate header's target (also a code defect); §2.6 calls the header signature "raw" against §2.4; and, unverified, the 1 MiB limit's unit is unstated. Dismissed as false on checking the code: label collisions on `idx_cf_unique` (the importer bumps `n` until unique) and a missing vCard skip count (the route counts unusable cards). Second share: 0 of 2 verified inside the armed span. Neither lane arrived with a git snapshot. |
| impl | 2026-11-05 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0120 amendment to §4.2: merge returns to the page it started from (its `ref`), not always to Duplicates. The old sentence was already untrue of the preview's guard, which used the `ref`. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0144 to CL-0149 and CL-0151 amendment: §2.5 (name match only without an email, email and phone checks, field cap, type case and warnings), §2.7 (`BEGIN IMMEDIATE`, third return value), vCard values (`tel:`), §6 (form-field cap, 413 page), INV-2 (its exception). No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0152, CL-0153, CL-0156 and CL-0292 amendment: §2.5 (name match on `name_key`), vCard values (`ORG` parts, charset fallback, skipped cards). No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0159 and CL-0161 amendment to §4.3: values over a cap that a merged contact holds, and refused ids. No invariant added or withdrawn. |
| impl | 2026-12-22 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0220 amendment to §2.7: rows are saved in batches, each batch one transaction. No invariant added or withdrawn. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0302 amendment: tags in both formats (§2.2, §2.5, §3.1, §3.2, §10), and INV-2 now covers them. |
| impl | 2026-12-23 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0304 amendment to §1.1 and §3.1: exports follow the list filters, and one contact downloads alone. No invariant added or withdrawn. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0330 and CL-0332 amendments to §2.5 and §3.1: rows of one file never match each other, the closest of several matches wins, and `Tags` is the last CSV column. No invariant added or withdrawn. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0334, CL-0335 and CL-0336 amendments to §3.1 and §4.3: custom fields keep the user's order, and a merge keeps every numbered email and phone and the star. No invariant added or withdrawn. |
| impl | 2026-12-24 | 0 | - | - | - | - | - | - | Not a review loop; no reviewer was dispatched. CL-0299 amendment to §2.2, §2.3, §2.5 to §2.7, §3.1, §3.2, §4.2 and §4.3: a second email or phone is an extra with a label, not a custom field. INV-2 now covers them and no longer forbids a second `EMAIL` or `TEL`. |
