# Contact List App — Design Document

## 1. Overview

A lightweight, secure contact management application for storing, searching, and syncing contacts. Supports both individual and company contacts, standard contact fields, user-defined custom fields, and bidirectional Google Contacts integration.

---

## 2. Goals & Constraints

| Priority | Goal |
|----------|------|
| 1 | **Security** — Zero tolerance for injection, XSS, CSRF, or credential leakage |
| 2 | **Lightweight** — Minimal memory footprint, minimal dependencies, fast startup |
| 3 | **Efficiency** — Sub-100ms response times for local operations, lazy loading, pagination |
| 4 | **Extensibility** — Custom fields without schema changes; design standards for future iterations |

**Non-goals (v1):** Multi-user auth, cloud deployment, mobile app.

---

## 3. Technology Stack

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Language | **Python 3.12+** | Pre-installed on most Linux systems, strong Google API support. 3.12+ specifically: the Google-sync per-record SAVEPOINT/ROLLBACK isolation (`google_sync.sync_contacts`) relies on 3.12+ sqlite3 transaction semantics; on legacy (≤3.11) sqlite3 a SAVEPOINT in autocommit can weaken the rollback (CL-0019). |
| Web framework | **Flask 3.x** (with Jinja2) | ~1 MB installed, battle-tested, minimal overhead |
| Database | **SQLite 3** | Zero-server, single-file, ~600 KB memory baseline, ACID-compliant |
| Frontend | **Vanilla HTML + CSS + JS** | No build step, no node_modules, zero JS framework overhead |
| Google sync | **Google People API v1** | Official API; uses `google-api-python-client` + `google-auth-oauthlib` |
| CSS | **Classless/minimal CSS** (e.g. Pico CSS, ~10 KB) | Responsive without a framework |

### Dependency Budget

Total pip dependencies must stay at or under **8 packages** (direct). No C-extension dependencies beyond what ships with Python — **with one authorised exception: Pillow** (for CL-0035 photo thumbnailing; the user lifted the ban specifically for that need). pystray (CL-0052 tray icon) is **pure Python**, so it adds no C-extension pip dependency; its Linux appindicator backend relies on a GI/GTK3 stack that is a build-time bundling artifact carried in the AppImage (§15), not a declared dependency, so the "one authorised exception: Pillow" wording stands. Every new dependency requires justification in a PR description.

```
# Runtime
flask>=3.1.1,<4.0
google-api-python-client>=2.0,<3.0
google-auth>=2.0,<3.0
google-auth-oauthlib>=1.0,<2.0
google-auth-httplib2>=0.4,<0.5
phonenumbers>=9.0,<10.0
pillow>=13.0,<14.0
pystray>=0.19,<0.20
tzdata>=2026.6; sys_platform == "win32"
# Test-only (not counted against the runtime footprint)
pytest>=9.0,<10.0
```

Eight runtime packages (at the 8-direct budget); pystray provides the CL-0052 system-tray icon — core desktop UX, justified like the Pillow exception (its Linux backend = Ayatana AppIndicator via gi/GTK3 bundled into the AppImage; macOS = pyobjc-framework-Quartz; Windows = nothing extra; python-xlib ships transitively but the xorg backend is never selected). `google-auth` is listed
explicitly because the sync code imports it directly (`google.oauth2` /
`google.auth`) rather than relying on it transitively. `pytest` is a test-only
dependency and does not affect the running app.

PyInstaller, appimagetool, and the OS icon tools (CL-0049, §15) are build-time
only, not runtime deps; the 8-runtime budget is unaffected.

`tzdata` is a runtime dependency on **Windows only** (`sys_platform == "win32"`).
Windows ships no system zone database, so CPython's `zoneinfo` falls back to
that package. Without it the Settings timezone control has no options and every
timestamp shows as a raw ISO string, both in the `.exe` and when running from
source (CL-0122). It holds data and no code. Linux and macOS take their zone data
from the OS and never install it. The user approved it on 2026-11-05 as the one
exception to the 8-package budget. It has no upper cap: its versions are dates
(`2026.6`), so a cap would hold back each new year's zone data.

ESLint (with `@eslint/js` and `globals`, declared in `package.json`) and djlint
are development-only lint tools (CL-0077). They run in `local-ci.sh` and CI and
ship nothing, so the 8-runtime budget is unaffected.

### Dependency Versioning Policy

**Default: latest.** Every dependency tracks its latest stable release — for
features **and** security. Scope: runtime pip packages (`requirements.txt`), dev
/ CI tools (`ruff`, `mypy`, `pytest`, `djlint`, and the npm packages in
`package.json`), GitHub Actions (`actions/checkout`, `actions/setup-python`,
`actions/setup-node`) and the CI runner image, and the Python and Node runtimes.
The `requirements.txt` constraints cap the **major** version, so an unreviewed
breaking major cannot land silently; within that cap the newest release is
always installed, and the cap is raised promptly once a new major is vetted.
`run.sh` upgrades every requirement, and the libraries they pull in, on the
first launch of each day and whenever `requirements.txt` changes, so an existing
venv picks up security fixes too (CL-0136, CL-0222).

**On a `0.x` dependency the MINOR acts as the major.** `0.x` makes no stability
promise across minors, so `pystray>=0.19,<0.20` is a correct major cap and not a
hold, exactly as `flask>=3.1.1,<4.0` is. Without this sentence the rule below
reads as forbidding the one and permitting the other, and the manifest carries
both shapes.

**A minimum is not a hold.** `>=3.1.1` states the oldest release we support and
admits every newer one, so it never belongs in the register — the register is
for versions we *cannot take*. The same goes for the Python 3.12 floor in §2:
it reads like a "first broken at 3.11" row and is not one, because nothing newer
is being refused.

**Holding a version back is the rare exception — allowed only when a newer
version explicitly breaks a feature and there is no reasonable workaround.** Every
such exception MUST be recorded in the register below with (a) the exact version
that first broke the feature and (b) a re-test trigger, so that when a release
newer than the broken one ships we re-test and move forward rather than staying
pinned indefinitely. An undocumented downgrade or below-latest pin is a policy
violation.

**A pin that caps below latest is an exception even when it looks like ordinary
prudence.** A compatible-release cap (`~=`) on a *minor* version — `ruff~=0.15.0`
admits 0.15.x and excludes 0.16 — holds the dependency back exactly as a hard pin
does. Cap the **major** only (`~=2.1`, `<4.0`) so patches and minors flow in
automatically, and raise the cap promptly once a new major is vetted. Found
2026-08-06: `ruff~=0.15.0` had silently capped ruff two minors behind with no
register row.

**Sweep at the start of a release cycle, and at natural moments besides** —
adding a dependency to a manifest, or touching a CI workflow for any other
reason. If you are already in the file, look at the pins on the way past. All
five scopes below, because four of them are invisible to `pip`:

```bash
# 1. Runtime + test pip packages.
#    --local is REQUIRED: run.sh builds ./venv with --system-site-packages so the
#    tray can import the system PyGObject (CL-0057), and without --local this
#    reports every package on the machine — 158 rows of unrelated system tooling
#    instead of our 8, which is how a real result gets missed.
./venv/bin/pip list --outdated --local

# 2. Dev/CI tools — pinned in requirements-dev.txt, which ci.yml and local-ci.sh both install,
#    NOT in requirements.txt, so step 1 never sees them.
curl -fsS https://pypi.org/pypi/ruff/json | python3 -c 'import json,sys;print(json.load(sys.stdin)["info"]["version"])'
curl -fsS https://pypi.org/pypi/mypy/json | python3 -c 'import json,sys;print(json.load(sys.stdin)["info"]["version"])'
curl -fsS https://pypi.org/pypi/djlint/json | python3 -c 'import json,sys;print(json.load(sys.stdin)["info"]["version"])'
npm outdated   # the npm dev tools in package.json; silent when all are latest

# 3. Every GitHub Action and runner image used by any workflow.
grep -rh "uses:\|runs-on:" .github/workflows/ | sort -u
for r in actions/checkout actions/setup-python actions/setup-node actions/upload-artifact \
         actions/download-artifact softprops/action-gh-release; do
  echo "$r $(gh api "repos/$r/releases/latest" -q .tag_name)"
done
# softprops/action-gh-release is SHA-pinned in release.yml, so comparing the
# tag above is not enough -- resolve that tag to its commit and compare THAT:
#   ref=$(gh api repos/softprops/action-gh-release/git/ref/tags/<tag> -q .object.sha)
#   gh api repos/softprops/action-gh-release/git/tags/$ref -q .object.sha
# (the first call returns an annotated tag object; the second dereferences it)

# 4. The Python runtime itself — the CI matrix in ci.yml must include the
#    current stable release, and local-ci.sh's CI_PYTHONS must match it.
#    release.yml builds Windows and macOS on the newest matrix Python.
gh api repos/python/cpython/tags -q '.[].name' | grep -E '^v3\.[0-9]+\.[0-9]+$' | head -3

# 5. ADVISORIES. Every command above reports what is NEWEST; none of them
#    reports what is VULNERABLE, and those are different questions. Without
#    this step the "a known vulnerability does not wait" rule below has no way
#    to fire: a full sweep would run clean and nobody would learn otherwise.
./venv/bin/python -m pip_audit --progress-spinner off   # pip scope
gh api repos/milnet01/contact-list/dependabot/alerts --jq '.[].security_advisory.summary' 2>/dev/null \
  || echo '(dependabot alerts not enabled or not permitted for this token)'

# 6. PIN SHAPE. The steps above compare installed against latest, so a pin that
#    caps below latest reports as current -- which is how ruff sat two minors
#    behind with no register row until someone spotted it by eye. This looks at
#    the manifests instead of the installed set. Every hit must be a major cap
#    (see the 0.x rule above) or have a register row.
grep -nE '[<~]=?[0-9]' requirements.txt requirements-dev.txt pyproject.toml
grep -nE '"[~^<>=]' package.json
grep -rnE 'uses:.*@|python-version|~=' .github/workflows/ local-ci.sh
```

During that sweep, also revisit every row in the register below: if a release
**newer than its "First broken at" version** now exists, re-test the feature
against it. If it passes, delete the row and move to latest; if it still breaks,
move "First broken at" up to the version you just tested and stamp "Last
retested", so the row stays true. A held-back pin is never permanent — it lives
only until a fixed upstream release lands.

### Dependency Exceptions & Breakage Register

One row per dependency held below its latest release. **Empty is the healthy
state, and it is the state today.**

A row is *only* for a version we cannot take. A newer release that changes
behaviour we can absorb — by adjusting our own config or code — is not an
exception and gets no row: fix our side and move to latest. The 2026-08-06 ruff
bump is the worked example. 0.16 widened ruff's implicit default rule set, so an
unset `select` turned a clean run into 35 findings. Pinning ruff to 0.15 would
have been the wrong answer; stating the rule set explicitly in `pyproject.toml`
was the right one, and ruff now tracks latest with the lint contract chosen
deliberately (CL-0062 tracks reviewing the wider set).

| Dependency | Held at | First broken at | Symptom / what breaks | What would release it | Decided | Last retested |
|------------|---------|-----------------|-----------------------|-----------------------|---------|---------------|
| _None_ | — | — | Every dependency tracks its latest release. | — | — | — |

**Why *first broken at* is the column that matters.** It turns a hold from a
permanent fact into a testable claim: once a release newer than that version
exists, the hold is due for a retest. Upstream may already have fixed it, and
nobody would otherwise look — the hold's own existence is what stops anyone
trying. So a hold is never simply carried forward. Every sweep asks of every
row: is there anything newer than the version recorded as broken? If so, test
it. Either the hold is released, or *first broken at* moves up and the row is
true again.

**Record the symptom precisely enough that someone who was not there can
retest it.** "Breaks the vCard export" can be checked in a minute.
"Incompatible" cannot be checked at all, and becomes a hold nobody can lift.

**A hold with no release condition is permanent by accident.** Where the honest
answer is "when someone has time to do the migration", write that: it reads as
work rather than as a fact of nature.

**Both dates are required.** *Decided* without *last retested* hides a stale
hold — the row looks considered when nobody has looked at it in a year.

*Latest available* used to be a column here and was dropped: it is wrong the
moment upstream publishes, and nothing signals that it has gone stale. A sweep
re-derives it in one command per ecosystem, which is the only form of it that
can be trusted.

**Sweep cadence: every release cycle, and at natural moments besides** — adding
a dependency to a manifest, or touching a CI workflow for any other reason. If
you are already in the file, look at the pins on the way past. A sweep walks the
register above as well as the unheld dependencies; one that only checks what is
not held never revisits the versions most likely to be stuck.

**A sweep reports; it does not bump on its own.** Which upgrades are safe to
take is a judgement about this project.

**Except a known vulnerability, which does not wait for the ask.** Where step 5
turns up an advisory naming a version we ship, it stops being a version question
and becomes a security fix: taken now, ahead of queued work, and pushed without
batching. Being behind
is not urgent; being exploitable is. **Step 5 is the step that makes this rule
reachable** — the other steps report staleness and can never produce an
advisory, so a sweep that skips it cannot fire this clause and cannot tell.

**Last full sweep: 2026-08-06** — the record is
`docs/reviews/2026-08-06-dependency-sweep.md`, not here. A dated list of current
versions inside this document is wrong from the first upstream release and
nothing announces it, which is the same reason the register above no longer
carries a *Latest available* column. Sweep records are history; §3 states the
policy and the commands that re-derive the numbers.

---

## 4. Data Model

SQLite database: `contacts.db`

### 4.1 `contacts` Table

```sql
CREATE TABLE contacts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT    NOT NULL CHECK(type IN ('individual', 'company')),
    name        TEXT    NOT NULL,
    email       TEXT,                     -- the main one; the others are in 4.9
    phone       TEXT,                     -- likewise
    notes       TEXT,
    google_id   TEXT    UNIQUE,          -- resourceName from People API, NULL if local-only
    etag        TEXT,                     -- Google sync etag for conflict detection
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    email_label TEXT    NOT NULL DEFAULT '',
    phone_label TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX idx_contacts_type ON contacts(type);
CREATE INDEX idx_contacts_name ON contacts(name COLLATE NOCASE);
CREATE INDEX idx_contacts_google_id ON contacts(google_id);
CREATE INDEX idx_contacts_email_lower ON contacts(LOWER(email));
```

The email index is on the `LOWER(email)` **expression**, not the column. Every
email lookup in the app wraps the column in `LOWER()`, which a plain column
index cannot serve, so the original `idx_contacts_email` was maintained on
every write and read by nothing (CL-0066). There is no index on `phone`: after
CL-0066 no query filters, joins or sorts on that column -- duplicate detection
goes through `contact_lookup` (4.7) and search uses a leading-wildcard `LIKE`,
which no index serves.

### 4.2 `custom_fields` Table (EAV Pattern)

```sql
CREATE TABLE custom_fields (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    field_name  TEXT    NOT NULL,
    field_value TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_cf_contact ON custom_fields(contact_id);
CREATE INDEX idx_cf_name    ON custom_fields(field_name COLLATE NOCASE);
CREATE UNIQUE INDEX idx_cf_unique ON custom_fields(contact_id, field_name COLLATE NOCASE);
```

### 4.3 `sync_state` Table

```sql
CREATE TABLE sync_state (
    id              INTEGER PRIMARY KEY CHECK(id = 1),  -- singleton row
    sync_token      TEXT,                                -- Google incremental sync token
    last_synced_at  TEXT
);
```

`sync_pending` (CL-0121) holds one row per Google-linked contact whose local
edit a sync could not push, or that was edited while a sync ran (CL-0124), with
the baseline that edit dates from. The rule is
the two-way sync spec's §9, *Partial run*.

```sql
CREATE TABLE sync_pending (
    contact_id  INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    since       TEXT
);
```

`sync_no_time` (CL-0126) counts the syncs that found no Google edit time for a
pending contact. It is deleted with the contact's `sync_pending` row. The rule
is the two-way sync spec's §7.

```sql
CREATE TABLE sync_no_time (
    contact_id  INTEGER PRIMARY KEY
                REFERENCES sync_pending(contact_id) ON DELETE CASCADE,
    misses      INTEGER NOT NULL
);
```

`push_echoes` (CL-0295) holds the contacts this app wrote to Google that no pull
has returned yet, so that one deleted here is not added again. The rule is the
two-way sync spec's §5.

```sql
CREATE TABLE push_echoes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    google_id   TEXT NOT NULL UNIQUE
);
```

`google_seen` (CL-0320) holds the contacts Google has listed since it was last
connected. Only these and the `push_echoes` are ever looked for as deleted on
Google. The rule is in the same section of that spec.

```sql
CREATE TABLE google_seen (
    google_id   TEXT PRIMARY KEY
);
```

`creates_sent` (CL-0314) holds the new contacts sent to Google whose answer has not
arrived. Google may have created them. The rule is in the same spec, §5 Step 2.
Restoring a backup also writes it (`docs/specs/CL-0301-backup-and-restore.md` §4.6).

```sql
CREATE TABLE creates_sent (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    identity   TEXT NOT NULL,
    sent_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
```

`replaced_values` (CL-0328) holds each email, phone and note the user has replaced
on a contact at Google since Google's copy last came in. Only such a value is ever
removed there. The rule is in the same spec, §6.1.

```sql
CREATE TABLE replaced_values (
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    field       TEXT NOT NULL CHECK(field IN ('email', 'phone', 'notes')),
    value       TEXT NOT NULL,
    PRIMARY KEY (contact_id, field, value)
);
```

### 4.4 `contact_edits` Table (CL-0033)

```sql
CREATE TABLE contact_edits (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    edited_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
```

A companion table (like `contact_photos`) recording the last **user** edit of a
contact, written only by the model writers — never by the Google-sync pull — so it
stays an honest "last edited by you" signal, immune to a sync refreshing the row.
No row exists until the user genuinely edits a contact (no backfill). Powers the
two-way-sync dirty detection and the "Last edited"/list/footer display.

### 4.5 Tags (`tags` + `contact_tags`, CL-0037)

```sql
CREATE TABLE tags (
    id    INTEGER PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE contact_tags (
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tags(id)     ON DELETE CASCADE,
    PRIMARY KEY (contact_id, tag_id)
);
CREATE INDEX idx_contact_tags_tag ON contact_tags(tag_id);
CREATE TABLE tag_keys (                              -- CL-0293
    tag_id  INTEGER PRIMARY KEY REFERENCES tags(id) ON DELETE CASCADE,
    key     TEXT NOT NULL UNIQUE                     -- models.fold_key(name)
);
```

A many-to-many label store. Tags are matched on `tag_keys.key`, case-folded for
every script, so "Family"/"family" and "Élite"/"élite" are each one row (stored
casing = first typed). A tag is
created on first use and garbage-collected when its last contact drops it, so the
in-use set is always exactly what `get_all_tags` (an INNER JOIN) surfaces. The list
filter is an AND of scalar `id IN (subquery)` membership tests (one per selected
tag) — no JOIN, so no row fan-out. Being a pure join table, `contact_tags` carries
no timestamps (see §4.6). CSV and vCard files carry tags (CL-0302).
*Deliberately out of scope for CL-0037:* Google-group sync and per-tag colours
(future items).

### 4.6 Schema Conventions (for future iterations)

- All timestamps are ISO 8601 UTC strings.
- All text columns use UTF-8.
- Foreign keys always use `ON DELETE CASCADE`. `trash` (§4.8) has none: its contact
  is gone.
- New tables should include `created_at` and `updated_at` — **except** a table
  whose sole purpose is a single domain timestamp, which may name that column
  instead (e.g. `contact_edits.edited_at`, `contact_photos.updated_at`, `trash.deleted_at`), or a pure
  join table (`contact_tags`), which needs none. (This convention is aspirational:
  only `contacts` currently carries both; the companion tables deliberately do not.)
- Migrations are sequential numbered SQL files in `migrations/`.

### 4.7 `contact_lookup` Table (CL-0066)

```sql
CREATE TABLE contact_lookup (
    contact_id  INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    letter      TEXT NOT NULL,   -- folded uppercase initial, or '#'
    phone_key   TEXT,            -- E.164 form, or the raw string, or NULL
    name_key    TEXT NOT NULL    -- the name case-folded for every script
);

CREATE INDEX idx_lookup_letter ON contact_lookup(letter);
CREATE INDEX idx_lookup_phone  ON contact_lookup(phone_key);
CREATE INDEX idx_lookup_name   ON contact_lookup(name_key);
```

Derived keys, precomputed on write so 7.2's indexing rule can hold for them:
SQLite can compute none of them itself. The alpha nav's counts, the `?letter=`
filter, search, import's name match and both duplicate finders read this table.

- **`letter`** comes from `models._first_letter`, which folds accents
  ("Elodie" from "Élodie") and buckets any non-A-Z initial under `#`. One
  function feeds both the counts and the filter, so the two agree (CL-0014).
- **`phone_key`** is the E.164 form, falling back to the raw string when
  `phonenumbers` cannot parse it, and `NULL` when there is no phone. That form
  depends on the `phone_region` setting, so `models.rebuild_phone_keys`
  recomputes the column whenever that setting changes. Search text that reads as
  a whole phone number is matched on it too (CL-0154).
- **`name_key`** comes from `models.fold_key`, because SQLite's `NOCASE` and
  `LIKE` fold A-Z only: "élodie" matches "Élodie", "Elodie" does not (CL-0156).
- **Maintenance.** `models.sync_lookup` runs inside the same transaction as
  every write to `contacts.name` or `contacts.phone` -- including the Google
  sync pull. `models.backfill_lookup` runs at startup and gives a row to any
  contact that lacks one, so a restored dump or a hand-written `INSERT`
  self-heals rather than going missing from the nav and from duplicate
  detection.

### 4.8 `trash` Table (CL-0300)

A deleted contact leaves `contacts` and waits here for 30 days (`models.TRASH_DAYS`),
so no other query can show it by mistake. `data` is JSON and holds every value no query
needs. A new column of `contacts`, or a new table with a row per contact, must be kept
there too. The table is in `migrations/018_trash.sql` and the rules are in
`docs/specs/CL-0300-trash.md`.

### 4.9 `contact_extras` Table (CL-0299)

```sql
CREATE TABLE contact_extras (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL CHECK(kind IN ('email', 'phone')),
    position    INTEGER NOT NULL,             -- 1, 2, ... after the main one
    label       TEXT    NOT NULL DEFAULT '',
    value       TEXT    NOT NULL,
    match_key   TEXT,                         -- models.value_key; NULL until filled
    at_google   INTEGER NOT NULL DEFAULT 0,   -- 1: Google's copy has held it
    UNIQUE(contact_id, kind, position)
);
CREATE INDEX idx_extras_key ON contact_extras(kind, match_key);
```

A contact's emails and phones after its main ones. The main ones stay in `contacts`, so a
contact with an extra always has a main one of that kind. `models.write_values` is the one
writer of both. A phone's `match_key` depends on the region, as `phone_key` in 4.7 does, and
`models.rebuild_phone_keys` covers it too. `models.backfill_extra_keys` fills a missing key at
startup.

A label is stored as Google spells it (`models.LABELS`), or is the user's own text. A contact
takes `models.MAX_EXTRAS` extras of each kind, and a label `models.MAX_LABEL_LEN` characters;
what Google sends, or a contact already holds, may exceed both. The rules are in
`docs/specs/CL-0299-several-phones-emails.md`.

---

## 5. Architecture

The file map is in [README.md § Project layout](README.md#project-layout).

### 5.1 Design Principles

1. **No ORM.** Direct parameterized SQL via `sqlite3`. Avoids abstraction overhead and hidden queries.
2. **App factory pattern.** `create_app()` returns a configured Flask app — testable, no global state.
3. **Server-side rendering.** Jinja2 templates. JS is progressive enhancement only (search filtering, dynamic custom field rows).
4. **Stateless requests.** No server-side sessions beyond Flask's signed cookie (for CSRF token).

---

## 6. Security Standards

These are **mandatory** for all current and future code.

### 6.1 Input Handling

| Rule | Implementation |
|------|---------------|
| SQL injection prevention | **Parameterized queries only.** Never put a value into SQL with an f-string or `.format()`. An f-string may add only `?` marks, or a table, column or direction that the code itself chose from a fixed list. |
| XSS prevention | Jinja2 autoescaping enabled globally (`autoescape=True`, Flask default). Manual `\| e` filter on any `Markup()` usage. |
| CSRF protection | Signed token in every state-changing form. Validate on every method except GET/HEAD/OPTIONS/TRACE. |
| Input validation | Whitelist validation: `type` must be `individual` or `company`. `field_name` must match `[a-zA-Z0-9_ ]{1,64}` as a whole string (`re.fullmatch`; a `$` anchor lets a trailing newline through). Phone/email validated with regex, not sanitized. |
| File uploads | CSV/vCard import (v1.1) and contact photos (v1.2, CL-0026). Photos are validated by magic bytes (JPEG/PNG/GIF/WebP allow-list; SVG rejected) and a 4 MiB cap, stored on disk under `PHOTOS_DIR` (never blobs in the DB), and served same-origin with `nosniff` — see `photos.py`. CL-0035 additionally decodes/re-encodes each photo via Pillow to make a 256 px thumbnail, but only **behind** that magic-byte allow-list + size cap (the allow-list stays the gatekeeper; a decode failure is non-fatal and falls back to the original) — see `docs/specs/2026-07-04-photo-thumbnails-design.md` §6. |

### 6.2 Google OAuth

| Rule | Implementation |
|------|---------------|
| Token storage | Tokens stored in `~/.config/contact-list/token.json` with `0600` permissions. Never in the database or repo. |
| Scopes | Request `https://www.googleapis.com/auth/contacts` (read-write) — the minimum for two-way sync (CL-0033). `SCOPES` is defined once in `google_sync.py` and imported by `google_auth.py` so they cannot diverge. A legacy read-only token is rejected and prompts a reconnect. |
| Client secret | Stored in `~/.config/contact-list/credentials.json`, never committed. `.gitignore` enforced. |
| Token refresh | Use `google-auth` automatic refresh. Revoke and re-auth on persistent `RefreshError`. |
| Sign-in listener | `google_auth.py` listens for Google's redirect on `127.0.0.1`, never the name `localhost`, which can resolve elsewhere (RFC 8252 §8.3). It opens the sign-in page through `browser.open_url`, so the Linux download starts the browser with the system's libraries. |

### 6.3 General

- **No `eval()`, `exec()`, or `pickle` on user data.** Ever.
- **No shell commands** from user input.
- **Dependency versions** follow §3's versioning policy (a major cap, never an exact pin). Audit with `pip-audit` before releases.
- **Error pages** must not leak stack traces, file paths, or SQL. Use Flask `errorhandler` decorators.
- **HTTPS only** if ever deployed beyond localhost. The server binds `127.0.0.1` only.
- **Loopback is not enough on its own.** A web page can rename its own site to `127.0.0.1` (DNS rebinding), and every program on `127.0.0.1` shares the app's cookies, whatever its port. So, in `config.WEB_SECURITY` and `app.py` (CL-0130, CL-0131):
  - **Host check.** `TRUSTED_HOSTS` is `127.0.0.1` and `localhost`; any other `Host` gets 400.
  - **Origin check.** A request that changes anything is refused (403) when its `Origin` is not this app's own, or its `Sec-Fetch-Site` is not `same-origin` or `none`. This runs before the CSRF token check.
  - **Cookie name.** The session cookie is `contact_list_session`, not Flask's `session`, so another local Flask app cannot overwrite it. `SameSite=Lax` (CL-0028).
- **Response headers** on every response: the CSP below, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin` (so no other site can load a photo, CL-0132), and `Cache-Control: no-store` unless a route sets its own.
- **Data files are private.** The database and its `-wal` and `-shm` files are made 0600 at start-up (CL-0133); the config folder is 0700. A backup (CL-0301) is 0600 in a 0700 folder and holds the contacts and photos only, never the Google credentials, the token or the secret key.
- **Content-Security-Policy** header: `default-src 'self'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'`. Inline `style=` attributes were moved into the stylesheet so `style-src` no longer needs `'unsafe-inline'` (CL-0012).
- **Local process control** (`POST /settings/server`, CL-0046). The Settings page can restart or shut down the server (the app is launched from a desktop icon with no terminal). This process-control power is safe because it is reachable only on `127.0.0.1`, behind the Host and Origin checks above, is CSRF-gated like every other POST, and is scoped to a `restart`/`shutdown` allow-list — nothing user-supplied ever reaches the `subprocess.Popen` argv. `server_control._respawn_command` builds it from the process's own launch — the AppImage file (`$APPIMAGE`) or `sys.executable`, plus the original arguments — and passes it as a list (no `shell=True`, no argument injection).

### 6.4 Output Handling (CL-0065)

Contact data is untrusted: it arrives from imported files and from Google. It
is escaped for the format it is written into, at the point it is written.

| Output | Rule |
|--------|------|
| HTML | Jinja2 autoescaping (§6.1's XSS row). |
| CSV export | Every contact-data field passes `_csv_safe` (`routes/import_export.py`): a leading `=`, `@`, tab or CR gets a `'` prefix, and so does a leading `+` or `-` unless the rest is number- or phone-shaped. This stops a spreadsheet running the field as a formula. Every field is also quoted, so a spreadsheet that splits on `;` still sees one cell per field. |
| vCard export | Every text property value passes `vcard._escape` (backslash, comma, semicolon and line breaks, CR included, so a value cannot start a new property or card). A `BDAY` value is written only when it matches the app's birthday format, which is digits and hyphens. Parameter values come only from the fixed `TYPE` words or from names that passed `valid_field_name`, a whole-string match, so a name cannot carry a line break. The label of an email or phone is the user's own text, so it goes in an escaped `X-ABLabel` value, never in a parameter. |
| Calendar export | The name, the only contact text in it, passes `vcard._escape`: iCalendar text has the same rules (`ics.py`). |
| A new export format | Its escaping ships in the same change as the format, with a test that writes a hostile value and reads it back as data. |
| HTTP headers | No contact data in a header. Download filenames are fixed strings. |

---

## 7. Efficiency & Memory Standards

### 7.1 Runtime Targets

| Metric | Target |
|--------|--------|
| Cold start | < 500 ms |
| Memory at idle | < 30 MB RSS |
| Memory at 10k contacts | < 50 MB RSS |
| List page load (100 contacts) | < 100 ms |
| Search (10k contacts) | < 200 ms |
| Google sync (1000 contacts) | < 10 s |

The `< 500 ms` cold-start target is a **source-mode** figure (`python app.py`);
the frozen launchers' (CL-0049, §15) first-launch unpack — notably the Windows
onefile every-launch extraction, ~1–2 s — is exempt.

### 7.2 Implementation Rules

- **Pagination.** All list endpoints paginate (default 50, max 200 per page).
- **No eager loading of custom fields on list view.** Load custom fields only on detail/edit views.
- **Single SQLite connection per request.** Opened on first query, closed on teardown. No connection pooling needed for SQLite.
- **Streaming responses** for CSV, vCard and calendar export (use generators, not full in-memory buffers; CL-0067).
- **Google sync is batched.** Use `people.connections.list` with `pageSize=1000` and `syncToken` for incremental sync. Never fetch all contacts on every sync. The push reads, creates and updates contacts in batches too (CL-0221).
- **No background threads or task queues** for application work in v1. Sync is user-triggered. *Exception (CL-0046):* a single short-lived daemon thread may defer a server restart/shutdown until the HTTP response has flushed — it does no application work and the process respawns a fresh child then exits milliseconds later. See `docs/specs/2026-07-05-server-restart-control.md`. *Exception (CL-0052):* the system-tray icon owns the main thread, so the HTTP server runs on **one dedicated long-lived background thread** for the whole app lifetime — a materially stronger carve-out than the one-shot threads above (serving HTTP *is* application work). No shared mutable app state crosses threads beyond the server socket; Quit calls `server.shutdown()` then `join()`s the thread. See `docs/specs/2026-07-12-system-tray-icon.md` §5. The daily backup (CL-0301) adds no thread: it runs at the end of the day's first page request, once the page is sent.
- **Indexes** on the columns queries filter, join or sort on, where an index can serve the query. §4.1 records the deliberate gaps. Sorting by `created` or `updated` is unindexed: at 10k contacts that sort measured about 1 ms a page.

### 7.3 What to Avoid

- ORMs (SQLAlchemy adds ~15 MB RSS overhead).
- JS frameworks (React/Vue/Svelte add build complexity and bundle size).
- Image/avatar storage as **DB blobs** — still avoided. Contact photos (v1.2,
  CL-0026) are stored as **files** under `PHOTOS_DIR` with only the extension in
  the DB, and served locally (not hot-linked) to keep the CSP strict and work
  offline.
- WebSocket connections (unnecessary for this use case).
- Caching layers (SQLite is fast enough for local single-user).

---

## 8. Google Contacts Integration

### 8.1 Setup Flow

1. User creates a Google Cloud project and enables the People API.
2. User downloads OAuth 2.0 client credentials JSON.
3. User places it at `~/.config/contact-list/credentials.json`.
4. On first sync, app opens browser for OAuth consent.
5. Token is saved to `~/.config/contact-list/token.json` (mode `0600`).

### 8.2 Sync Strategy

- **Sync direction (v2.0):** bidirectional — pull all changed Google contacts, then
  push local-only contacts (create) and locally-edited linked contacts (update).
  Deletions are **not** pushed (CL-0033).
- **Conflict resolution:** automatic last-write-wins by Google `updateTime` vs the
  local `edited_at` (newest edit wins; tie → Google), with a fresh-etag write-time
  backstop. Local-only contacts **are** pushed as new Google contacts.
- **Matching:** Contacts matched by `google_id` (People API `resourceName`).
- **Incremental:** Use `syncToken` from People API. First sync is full, subsequent syncs are delta.
- **Field mapping:**

| Google Field | Local Field |
|-------------|-------------|
| `names[0].displayName` | `name` |
| `emailAddresses[]`: `value`, `type` | `email` and `email_label` for the main one, `contact_extras` for the others |
| `phoneNumbers[]`: `value`, `type` | `phone` and `phone_label`, and `contact_extras`, likewise |
| `organizations[0].name` | `type='company'` or custom field |
| `biographies[0].value` | `notes` |
| `birthdays[0].date` | custom field: `birthday` |
| `addresses[0].formattedValue` | custom field: `address` |

  Emails and phones are matched on both sides by key, not by place. Which one is the main one
  is this app's own choice. The rules are in `docs/specs/CL-0299-several-phones-emails.md` §4.7.

### 8.3 Bidirectional Sync (v2.0 — CL-0033, shipped)

- Requires the `contacts` (read-write) scope, not `contacts.readonly`. A legacy
  read-only token is detected (via the token file's own scopes) and prompts a
  reconnect. `SCOPES` is a single literal in `google_sync.py`, imported by
  `google_auth.py`.
- Tracks a dedicated `edited_at` (`contact_edits`, §4.4) and compares Google
  `updateTime` timestamps; the `etag` is the write-time precondition backstop, not
  the conflict signal.
- Automatic last-write-wins by timestamp (no per-conflict prompt), with a post-sync
  report. Google's lists of emails and phones are read-modify-written to
  preserve an entry that is not here yet. Spec: `docs/specs/2026-07-02-two-way-google-sync.md`.

---

## 9. API / Route Design

Pages are server-rendered HTML. There is no REST API; the
one JSON route, `/contacts/names`, is a helper for `static/app.js`.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/` | Redirect to `/contacts` |
| GET | `/contacts` | Paginated contact list with search/filter/sort |
| GET | `/contacts/new` | New contact form |
| POST | `/contacts` | Create contact (with duplicate detection) |
| GET | `/contacts/names` | Current names of the `selected` contacts, as JSON; "Recently viewed" uses it (CL-0192) |
| GET | `/contacts/<id>` | Contact detail view |
| GET | `/contacts/<id>/edit` | Edit contact form |
| POST | `/contacts/<id>` | Update contact |
| POST | `/contacts/<id>/delete` | Move the contact to the trash |
| POST | `/contacts/bulk-delete` | Move the selected contacts to the trash (CL-0068) |
| GET | `/contacts/trash` | The trash, newest deletion first (CL-0300) |
| POST | `/contacts/trash/restore` | Restore the selected contacts |
| POST | `/contacts/trash/delete` | Delete the selected contacts for good |
| POST | `/contacts/trash/empty` | Delete everything in the trash for good |
| POST | `/contacts/bulk-tag` | Add tags to the selected contacts, or remove them (CL-0303) |
| POST | `/contacts/bulk-favourite` | Star or un-star the selected contacts (CL-0303) |
| POST | `/contacts/<id>/favourite` | Toggle favourite / pinned status (CL-0039) |
| GET | `/contacts/<id>/photo` | Stream the contact's stored photo (CL-0026) |
| GET | `/contacts/export` | CSV export of all contacts, or those the `q`, `type`, `letter` and `tag` filters (§9.1) match (CL-0304) |
| GET | `/contacts/export/vcard` | vCard export, with the same filters (CL-0023) |
| GET | `/contacts/<id>/vcard` | One contact as a vCard (CL-0304) |
| POST | `/contacts/export/selected` | vCard export of the selected contacts (CL-0303) |
| GET, POST | `/contacts/import` | Import page; POST uploads a CSV (to the column-mapping step) or a vCard (imported at once) (CL-0022, CL-0023) |
| POST | `/contacts/import/apply` | Import a CSV with the chosen column mapping |
| GET | `/contacts/duplicates` | Scan and display duplicate contacts |
| POST | `/contacts/merge` | Merge preview for the selected contacts (CL-0024) |
| POST | `/contacts/merge/apply` | Perform the merge |
| GET | `/contacts/birthdays` | Upcoming birthdays (CL-0038) |
| GET | `/contacts/birthdays.ics` | Every birthday as a calendar file (CL-0306) |
| GET | `/sync` | Google sync status page |
| POST | `/sync/start` | Trigger Google sync (import and export) |
| POST | `/sync/authorize` | Start OAuth flow (Desktop client) |
| POST | `/sync/disconnect` | Revoke Google credentials |
| GET | `/settings` | Settings page |
| POST | `/settings` | Save settings |
| POST | `/settings/backup` | Make a backup now (CL-0301) |
| POST | `/settings/restore` | Replace the contacts, photos and settings with a listed backup (CL-0301) |
| POST | `/settings/server` | Restart or shut down the local server (CL-0046) |
| GET | `/about` | About page: version, licence, source link, Google disclaimer (CL-0103) |

### 9.1 Query Parameters for `/contacts`

| Param | Description |
|-------|-------------|
| `q` | Search term (matches name, every email and phone, notes, and custom-field values); cut to `routes/contacts.py`'s `_MAX_SEARCH_LEN` |
| `type` | Filter by `individual` or `company` |
| `letter` | Filter by first letter (A-Z or `#` for non-alpha) |
| `tag` | Filter by tag (repeatable; matches contacts carrying **all** given tags) |
| `page` | Page number (clamped to valid range) |
| `per_page` | Items per page (1-200; default: the Settings page size) |
| `sort` | Sort column: `name`, `type`, `created`, `updated` (default: the Settings sort) |
| `dir` | Sort direction: `asc` or `desc` (default: the Settings direction) |

The contact routes that lead back to a list — new, create, detail, edit,
update, delete, favourite and the bulk actions — also take `ref`: the page to return
to, carried through the navigation chain. It is usually a list URL; Birthdays
and Duplicates pass their own, and the detail page's star passes the detail
page (CL-0120). Only a local path is
accepted (`_safe_ref` in `routes/contacts.py`); anything else is dropped.

---

## 10. UI Design Principles

- **Mobile-first responsive layout.** Works on phone and desktop.
- **No JavaScript required for core functionality.** JS enhances (dynamic custom field rows, drag-and-drop reorder) but forms work without it.
- **Accessible.** Semantic HTML, ARIA labels, `focus-visible` outlines, `prefers-reduced-motion` support, text contrast of 4.5 to 1 in every theme (`tests/test_contrast.py`), keyboard navigable.
- **Print-friendly.** `@media print` rules hide navigation and action buttons.
- **Minimal color palette.** Neutral base, single accent color for actions.
- **Fast perceived performance.** Full page loads, no SPA loading spinners.

### 10.1 Page Construction Standard (CL-0047)

Every page is built to one standard so the app reads as one product. Full spec:
`docs/specs/2026-07-05-page-construction-standard.md`. In brief:

- **Shell:** every page `extends base.html`.
- **Header:** one `<h1>` per page via the `page_header` macro (`_macros.html`) —
  title + optional right-aligned actions; `contact_detail` keeps its richer
  `.detail-header` variant.
- **Sections:** the `.card` look is canonical. A `<fieldset>` in a form renders
  identically to a `<div class="card">` (shared surface/border/radius/shadow); its
  `<legend>` is a full-width underlined header.
- **Forms:** each field is a `.form-group` (label above control); actions in a
  `.form-actions` row.
- **Tabs:** multi-section pages (Settings) use `.tabs` — progressive enhancement,
  tab bar hidden until `app.js` adds `.js-tabs`; JS-off shows all panels. Tab
  buttons are `type="button"`; confirms use `data-confirm` (no inline JS, CSP).

---

## 11. Testing Standards

- **Unit tests** for all `models.py` functions.
- **Route tests** using Flask test client.
- **No mocking of SQLite.** Tests use real database files under `tmp_path`.
- **Page-script tests** (`tests/test_app_js.py`) run `static/app.js` in headless
  Chrome or Chromium, with no driver package. Without either they are skipped,
  except under `scripts/gate.sh`, where they fail.
- **Google sync tests** mock the Google API client (external boundary).
- **Run with:** `python -m pytest tests/ -v`

---

## 12. Coding Standards (for all future iterations)

1. **Type hints** on all function signatures.
2. **Docstrings** only where behavior is non-obvious.
3. **No classes** unless encapsulating mutable state. Prefer plain functions.
4. **No global mutable state.** Use Flask `g` or app context.
5. **Imports** grouped: stdlib, third-party, local — separated by blank lines.
6. **Line length:** 100 chars max.
7. **Formatting:** Follow PEP 8. Use `ruff` for linting if available.
8. **Error handling:** Catch specific exceptions. Never bare `except:`.
9. **Logging:** Use Python `logging` module, not `print()`.
10. **Commits:** Each commit must leave the app in a working state.

---

## 13. Versioning & Iteration Plan

[CHANGELOG.md](CHANGELOG.md) records what each version shipped. Planned work is in
[ROADMAP.md](ROADMAP.md).

---

## 14. File Size Budget

**Every figure here is a soft target — guidance, not a gate.** Nothing checks
them: no test asserts one and no CI step reads this table. Say so plainly,
because the previous version read as a live gate while **every single row was
breached**, several by more than tenfold (CL-0044). A budget nothing enforces
and everything exceeds is not a budget; it is a stale measurement that
misleads the next reader into thinking a limit is being held.

| Component | Guide | Measured 2026-09-07 |
|-----------|-------|---------------------|
| Python source — shipped app `.py` (excludes `tests/`) | ~200 KB | 169 KB |
| CSS | ~40 KB | 38 KB |
| JavaScript | ~30 KB | 26 KB |
| HTML templates (all) | ~60 KB | 57 KB |

Re-derive rather than trusting the right-hand column — it is a dated
measurement, not a claim about now:

```bash
git ls-files '*.py' | grep -v '^tests/' | xargs wc -c | tail -1   # app source
wc -c static/style.css static/app.js                              # CSS, JS
cat templates/*.html | wc -c                                      # templates
```

**Two rows were dropped rather than re-baselined.** *SQLite DB (empty)* measured
nothing meaningful — an empty database is a page or two, and the figure never
said whether it meant before or after the migrations run. *Total pip install*
read `< 20 MB` against a real ~236 MB, and no number in that column would have
been a control: the dependency budget that actually governs is the
**eight-package direct limit in §3**, which is enforced by review and is
currently at its limit. Size follows from that count, so stating it twice gave
two answers that could disagree.

The JavaScript row is the one worth watching: `static/app.js` is served on every
page, has no build step and no minification, so its size is what a user actually
downloads.

The original Python figure was < 50 KB, raised to < 100 KB when
import/export/merge (CL-0022/0023/0024) landed; see
`docs/specs/2026-07-01-import-export-merge-design.md` §7.

---

## 15. Packaging & Distribution (CL-0049)

Standalone one-file launchers (`launcher.py`, PyInstaller) let a user run the app
without installing Python. Spec: `docs/specs/2026-07-10-standalone-launchers-design.md`.

**Frozen vs. source resource model.** `launcher.py` is the frozen entrypoint;
`app.py`'s `if __name__ == '__main__'` block is unchanged for `python app.py`.
Read-only resources (`templates/`, `static/`, `migrations/`) are resolved via a
`resource_path()` helper that points at the PyInstaller extraction dir
(`sys._MEIPASS`) when frozen and at the repo root from source — behaviour from
source is byte-identical to today.

**State location.** When frozen, **all** mutable state — the SQLite database,
`photos/`, `token.json`, `credentials.json`, `secret_key`, and the new
`contact-list.log` — lives under the existing private config dir,
`~/.config/contact-list/`, never inside the ephemeral extraction directory. From
source the database path is unchanged (next to the code).

**Per-OS formats.**

| OS | File | Mode |
|----|------|------|
| Linux | `Contact-List-x86_64.AppImage` | onedir (no per-launch unpack) |
| Windows | `Contact-List.exe` | onefile (self-extracts each launch, ~1–2 s) |
| macOS (Apple Silicon) | `Contact-List.dmg` | onedir `.app` bundle |

**Signing posture — unsigned/ad-hoc, not notarized.** No paid code-signing or
notarization is in scope. macOS ships **ad-hoc**-signed (required for Apple
Silicon to execute the binary at all) and Gatekeeper still warns on first open —
the user right-clicks → Open once. Windows ships fully unsigned and SmartScreen
warns — the user clicks More info → Run anyway once. Both are documented in the
README download section, not engineered away.

**Config-dir lock is POSIX-only.** The `0700` permission on `~/.config/contact-list`
(`ensure_private_dir`) is enforced on Linux and macOS. On **Windows**,
`os.chmod` cannot set POSIX mode bits, so this lock is effectively a no-op there;
per-user isolation instead rests on the OS's own user-profile ACLs (each user's
home directory is already private to them by default). `ensure_private_dir`
tolerates a filesystem that ignores POSIX modes (`except OSError`).

**Every download is started before it can ship.** Each build job in `release.yml`
runs `packaging/smoke_start.py` on what it built. The job fails unless `/` and
`/sync` answer 200 and `/sync` accepts a stored Google token (CL-0298). The tray
icon is not covered.

---

## Compliance

All code must comply with the security, efficiency, and coding standards defined above. Deviations require a documented rationale.
