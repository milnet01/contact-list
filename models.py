from __future__ import annotations

import datetime
import hashlib
import itertools
import json
import operator
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from typing import TypedDict

import phoneutil
from config import VALID_CONTACT_TYPES, Config
from settings import get_settings, stored_region

# The specs cited here by short name, all in docs/specs/:
#   two-way sync   2026-07-02-two-way-google-sync.md
#   import-merge   2026-07-01-import-export-merge-design.md
#   tags           2026-07-03-tags-labels-design.md
#   favourites     2026-07-03-favourite-contacts-design.md
#   several values CL-0299-several-phones-emails.md

# The custom fields that vCard and Google also have. Both write them there, and a
# pull from Google replaces them.
STANDARD_CUSTOM_FIELDS = ('birthday', 'address', 'organization')

# CL-0037: tag caps. MAX_TAG_LEN bounds a single tag's length; MAX_TAGS bounds
# how many tags one contact may carry. Both are enforced in _normalize_tags,
# which every caller must run BEFORE passing tags in: create_contact,
# update_contact and set_contact_tags do not check them. The routes do
# (routes/contacts.py, routes/merge.py).
MAX_TAG_LEN = 50
MAX_TAGS = 50

# CL-0067: the same caps for everything else a contact carries, enforced HERE
# rather than in the route. The 50-custom-field limit used to live only in
# routes.contacts, so the CSV/vCard import path -- the one that ingests
# untrusted files -- reached import_contact with no cap at all. The core-field
# lengths existed only as browser maxlength attributes, which a direct POST
# ignores, so a single request could store a multi-megabyte name that then
# rendered into every list page, the duplicates scan and the CSV export.
# The core-field caps mirror templates/contact_form.html's maxlength values;
# change both together. The custom-field caps (count, name and value length)
# reach the form and static/app.js through app.py's `cf_limits`, so they are
# changed here only.
MAX_CUSTOM_FIELDS = 50
MAX_CF_NAME_LEN = 64
MAX_NAME_LEN = 200
MAX_EMAIL_LEN = 254
MAX_PHONE_LEN = 30
MAX_NOTES_LEN = 2000
MAX_CF_VALUE_LEN = 500
# CL-0299: how many emails, and how many phones, a contact has beside its main one.
MAX_EXTRAS = 20
MAX_LABEL_LEN = 50
# What an import accepts for notes and custom values. A Google sync stores longer
# ones than the form allows, and a file this app exported must import whole
# (CL-0331).
MAX_IMPORTED_LEN = 20_000

# CL-0066: DESIGN 7.2 requires every list endpoint to bound its result set
# ("max 200 per page"). The duplicates scan and the birthday list returned
# every match, so a large address book could render an unbounded page. Both
# callers report truncation rather than silently showing a prefix -- a cap with
# no flag reads as completeness.
MAX_DUPLICATE_GROUPS = 200
MAX_DUPLICATE_GROUP_SIZE = 200
MAX_UPCOMING_BIRTHDAYS = 200

# CL-0068: the most contacts one bulk action accepts -- DESIGN 7.1's 10k-contact
# scale target, so no real selection is refused. It also keeps the IN list well
# under SQLite's default limit on bound parameters.
MAX_BULK_CONTACTS = 10_000


def _escape_like(term: str) -> str:
    """Escape special LIKE characters."""
    return term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


# The label of an email or phone (CL-0299): how Google writes it, which is how it is
# stored, and the word shown for it. Any other label is the user's own text.
LABELS: dict[str, str] = {
    'mobile': 'Mobile',
    'home': 'Home',
    'work': 'Work',
    'main': 'Main',
    'homeFax': 'Home fax',
    'workFax': 'Work fax',
    'pager': 'Pager',
    'other': 'Other',
}
_STORED_LABELS = {text.lower(): label for label, word in LABELS.items() for text in (label, word)}

# A contact's emails, or its phones, as (value, label) pairs with the main one first.
LabelledValues = Sequence[tuple[str, str]]


def store_label(text: str) -> str:
    """A label as it is stored: a word of LABELS, typed in any case, becomes
    Google's spelling of it. Control characters go; other text stays as typed."""
    text = ''.join(c for c in text if unicodedata.category(c) != 'Cc').strip()
    return _STORED_LABELS.get(text.lower(), text)


def show_label(label: str) -> str:
    return LABELS.get(label, label)


# CL-0066: the derived keys stored in contact_lookup. The letter and the phone
# used to be computed per row at query time -- the letter by a SQLite
# application-defined function, which no index can serve, and the phone by a
# Python parse per candidate row. Computing them on write instead makes each an
# indexed lookup. The name key (CL-0156) is there because SQLite folds A-Z only.
# Every path that writes contacts.name or contacts.phone calls sync_lookup
# inside its own transaction; backfill_lookup fills in the rows a
# migration emptied, and rebuild_phone_keys handles a phone_region change.


def _first_letter(name: str | None) -> str:
    """Folded, uppercase first letter for the alpha nav.

    Strips accents so 'Élodie' buckets under 'E'; anything whose folded initial
    isn't an ASCII A–Z (digits, symbols, non-Latin scripts) buckets under '#'.
    One function feeds both the stored counts and the letter filter, so the two
    fold identically (CL-0014) -- previously guaranteed by both calling the same
    registered SQLite function.
    """
    if not name:
        return '#'
    ch = name.strip()[:1]
    if not ch:
        return '#'
    base = unicodedata.normalize('NFD', ch)[0].upper()[:1]     # 'ß' becomes 'SS'
    return base if base.isascii() and base.isalpha() else '#'


def fold_key(name: str) -> str:
    """A contact or tag name as compared for search, duplicates, import matching
    and tags: case folded for every script, with an accent typed as a separate character
    joined to its letter. 'Élodie' and 'élodie' match; 'Elodie' does not."""
    return unicodedata.normalize('NFC', name.casefold())


def _phone_key(phone: str | None, region: str) -> str | None:
    """Bucket key for duplicate detection: the E.164 form, or the raw string
    when it can't be parsed, or None when there is no phone at all.

    find_duplicates and find_all_duplicates both bucket on this key.
    """
    if not phone:
        return None
    return phoneutil.normalize_e164(phone, region) or phone


def _match_key(kind: str, value: str, region: str) -> str:
    """contact_extras.match_key, for search and duplicates. `kind` is 'email' or
    'phone'. A phone's extension is left out, as in contact_lookup.phone_key."""
    return (_phone_key(value, region) or '') if kind == 'phone' else value.lower()


def value_key(kind: str, value: str, region: str) -> str:
    """What tells one of a contact's emails or phones from another, however it was
    typed. Two extensions of one number are two phones."""
    key = _match_key(kind, value, region)
    extension = phoneutil.extension(value, region) if kind == 'phone' else ''
    return f'{key};ext={extension}' if extension else key


def _distinct_values(
    kind: str, values: LabelledValues, region: str,
) -> list[tuple[str, str]]:
    """`values` without the empty ones and the repeats. A label is taken from a
    repeat when the first one has none."""
    kept: dict[str, tuple[str, str]] = {}
    for value, label in values:
        if not value or not value.strip():
            continue
        key = value_key(kind, value, region)
        first = kept.setdefault(key, (value, label))
        if not first[1]:
            kept[key] = (first[0], label)
    return list(kept.values())


def split_main(
    kind: str, values: LabelledValues, region: str,
) -> tuple[tuple[str | None, str], list[tuple[str, str]]]:
    """(the main email or phone, the extras) of `values`. Everything that writes them
    goes through here, so a contact never has an extra without a main one, nor the
    same one twice (several values spec INV-1)."""
    kept = _distinct_values(kind, values, region)
    return (kept[0], kept[1:]) if kept else ((None, ''), [])


def sync_lookup(
    db: sqlite3.Connection,
    contact_id: int,
    name: str,
    phone: str | None,
) -> None:
    """Maintain one contact's contact_lookup row.

    Issues no transaction of its own, so each caller composes it into the
    atomic block that wrote the contact -- a lookup row that outlived a rolled
    back insert would put a phantom letter in the alpha nav's counts.
    """
    db.execute(
        'INSERT INTO contact_lookup (contact_id, letter, phone_key, name_key) '
        'VALUES (?, ?, ?, ?) '
        'ON CONFLICT(contact_id) DO UPDATE SET letter = excluded.letter, '
        'phone_key = excluded.phone_key, name_key = excluded.name_key',
        [contact_id, _first_letter(name), _phone_key(phone, stored_region(db)),
         fold_key(name)],
    )


def backfill_lookup(db: sqlite3.Connection) -> int:
    """Give a contact_lookup row to every contact that lacks one. Returns how
    many were written.

    Run at startup. Covers the rows that existed before migration 013, which
    empties the table, and self-heals a row inserted by something outside the
    app (a restored dump, a hand-written INSERT) -- without it those contacts
    would be missing from the alpha nav, name search and duplicate detection.
    """
    region = stored_region(db)
    rows = db.execute(
        'SELECT c.id, c.name, c.phone FROM contacts c '
        'LEFT JOIN contact_lookup l ON l.contact_id = c.id '
        'WHERE l.contact_id IS NULL'
    ).fetchall()
    if not rows:
        return 0
    with db:
        db.executemany(
            # Another copy starting now may have filled a row since the read (CL-0167).
            'INSERT INTO contact_lookup (contact_id, letter, phone_key, name_key) '
            'VALUES (?, ?, ?, ?) ON CONFLICT(contact_id) DO NOTHING',
            [
                (r['id'], _first_letter(r['name']), _phone_key(r['phone'], region),
                 fold_key(r['name']))
                for r in rows
            ],
        )
    return len(rows)


def backfill_extra_keys(db: sqlite3.Connection) -> None:
    """Give each extra email and phone its key, dropping one that repeats another
    value of the contact.

    Run at startup, after the migrations. Covers the ones migration 021 moved out of
    the custom fields: SQL cannot work out a phone's key."""
    unkeyed = ('SELECT id, contact_id, kind, value FROM contact_extras '
               'WHERE match_key IS NULL ORDER BY contact_id, kind, position')
    if not db.execute(unkeyed).fetchone():
        return
    with db:
        db.execute('BEGIN IMMEDIATE')   # another copy may be starting (CL-0167)
        region = stored_region(db)
        for row in db.execute(unkeyed).fetchall():
            kind = row['kind']
            kept = db.execute(
                f'SELECT {kind} FROM contacts WHERE id = :id AND {kind} IS NOT NULL '
                'UNION ALL SELECT value FROM contact_extras '
                'WHERE contact_id = :id AND kind = :kind AND match_key IS NOT NULL',
                {'id': row['contact_id'], 'kind': kind}).fetchall()
            key = value_key(kind, row['value'], region)
            if any(value_key(kind, value, region) == key for (value,) in kept):
                db.execute('DELETE FROM contact_extras WHERE id = ?', [row['id']])
            else:
                db.execute('UPDATE contact_extras SET match_key = ? WHERE id = ?',
                           [_match_key(kind, row['value'], region), row['id']])


def rebuild_phone_keys(db: sqlite3.Connection, region: str) -> None:
    """Recompute every stored phone key under ``region``.

    The E.164 form depends on the phone region, so changing that setting
    invalidates every stored key. Without this, duplicate detection would
    silently stop matching numbers typed in local form until each contact was
    re-saved -- a wrong answer that looks like a right one.

    Issues no transaction of its own: update_settings runs it in the one that
    saves the region, so neither can be saved without the other (CL-0168).
    """
    rows = db.execute('SELECT id, phone FROM contacts').fetchall()
    db.executemany(
        'UPDATE contact_lookup SET phone_key = ? WHERE contact_id = ?',
        [(_phone_key(r['phone'], region), r['id']) for r in rows],
    )
    extras = db.execute("SELECT id, value FROM contact_extras WHERE kind = 'phone'").fetchall()
    db.executemany('UPDATE contact_extras SET match_key = ? WHERE id = ?',
                   [(_match_key('phone', r['value'], region), r['id']) for r in extras])


def _build_contact_query(
    search: str | None = None,
    contact_type: str | None = None,
    letter: str | None = None,
    tags: list[str] | None = None,
    phone_key: str | None = None,
) -> tuple[str, list[str | int | None]]:
    """Build the complete listing SELECT, with its WHERE clause for the given
    filters. ``phone_key`` is the search text's E.164 form when it reads as a
    phone number. Returns (query, params); append only ORDER BY / LIMIT."""
    # has_photo is a scalar EXISTS column spliced into the static SELECT prefix,
    # not a JOIN — a JOIN would fan out rows and inflate the COUNT(*)-over-subquery
    # total (the same constraint as CL-0025). No bound param, no effect on ordering.
    query = (
        'SELECT id, type, name, email, phone, notes, created_at, updated_at, '
        'EXISTS (SELECT 1 FROM contact_photos p WHERE p.contact_id = contacts.id) '
        'AS has_photo, '
        '(SELECT edited_at FROM contact_edits e WHERE e.contact_id = contacts.id) '
        'AS edited_at, '
        'EXISTS (SELECT 1 FROM contact_favourites f WHERE f.contact_id = contacts.id) '
        'AS is_favourite FROM contacts'
    )
    params: list[str | int | None] = []
    conditions: list[str] = []

    if search:
        escaped = _escape_like(search)
        term = f'%{escaped}%'
        # Search the core columns plus notes, and fall through to custom field
        # values via a subquery (CL-0025). We match field *values*, not field
        # *names* — an import can keep fields literally named "Phone 2"/"Email 2",
        # so matching names would make "phone" hit every such contact.
        # The name is compared through its key, so an accented letter matches in
        # either case (CL-0156). A whole phone number is also compared through
        # its key, so spacing does not matter (CL-0154); a NULL one matches
        # nothing.
        conditions.append(
            "(id IN (SELECT contact_id FROM contact_lookup "
            "WHERE name_key LIKE ? ESCAPE '\\' OR phone_key = ?) "
            "OR email LIKE ? ESCAPE '\\' OR phone LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\' "
            "OR id IN (SELECT contact_id FROM custom_fields "
            "WHERE field_value LIKE ? ESCAPE '\\') "
            "OR id IN (SELECT contact_id FROM contact_extras "
            "WHERE value LIKE ? ESCAPE '\\' OR (kind = 'phone' AND match_key = ?)))"
        )
        name_term = f'%{_escape_like(fold_key(search))}%'
        params.extend([name_term, phone_key, term, term, term, term, term, phone_key])

    if contact_type in VALID_CONTACT_TYPES:
        conditions.append('type = ?')
        params.append(contact_type)

    # CL-0066: an indexed membership test against the stored letter. A function
    # of the name column could not be indexed and scanned the table per render.
    # Any other value than '#' or A-Z filters nothing.
    if letter and len(letter) == 1 and (
            letter == '#' or (letter.isascii() and letter.isalpha())):
        conditions.append(
            'id IN (SELECT contact_id FROM contact_lookup WHERE letter = ?)'
        )
        params.append(letter.upper())

    # CL-0037: AND-filter by tag. One scalar `id IN (subquery)` membership test
    # per selected tag — reuses the custom-field-search idiom above, so a contact
    # is returned at most once (no JOIN fan-out) and must carry ALL N tags.
    for tag in (tags or []):
        conditions.append(
            'id IN (SELECT ct.contact_id FROM contact_tags ct '
            'JOIN tag_keys k ON k.tag_id = ct.tag_id WHERE k.key = ?)'
        )
        params.append(fold_key(tag))

    if conditions:
        query += ' WHERE ' + ' AND '.join(conditions)

    return query, params


class ContactFilters(TypedDict, total=False):
    """The contact list's filters, which both exports take too (CL-0304). An
    empty value filters nothing."""
    search: str | None
    contact_type: str | None
    letter: str | None
    tags: list[str] | None


def _filtered_query(
    db: sqlite3.Connection, filters: ContactFilters
) -> tuple[str, list[str | int | None]]:
    """_build_contact_query for the filters, reading the search as a phone number
    where it can be one."""
    # phonenumbers skips leading words, so 'Bob 0821234567' would find whoever has
    # that number. Only text without letters is read as a phone.
    search = filters.get('search')
    phone_key = None
    if search and not any(c.isalpha() for c in search):
        phone_key = phoneutil.normalize_e164(search, stored_region(db))
    return _build_contact_query(**filters, phone_key=phone_key)


# Sort key -> ORDER BY column. Keyed identically to settings.SORTS, which
# owns the list of choices; tests/test_settings.py holds the two equal.
SORT_COLUMNS: dict[str, str] = {
    'name': 'name COLLATE NOCASE',
    'type': 'type',
    'created': 'created_at',
    'updated': 'updated_at',
}


def list_contacts(
    db: sqlite3.Connection,
    page: int = 1,
    per_page: int = 50,
    search: str | None = None,
    contact_type: str | None = None,
    letter: str | None = None,
    sort: str = 'name',
    sort_dir: str = 'asc',
    tags: list[str] | None = None,
) -> tuple[list[sqlite3.Row], int]:
    # Clamp pagination at the data layer too, so the page-size ceiling holds for
    # every caller (tests, future API), not just the web route.
    per_page = max(1, min(per_page, Config.MAX_CONTACTS_PER_PAGE))
    page = max(1, page)

    query, params = _filtered_query(db, {
        'search': search, 'contact_type': contact_type, 'letter': letter, 'tags': tags})

    count_query = f'SELECT COUNT(*) FROM ({query})'
    total: int = db.execute(count_query, params).fetchone()[0]

    # Clamp the requested page to the last populated page, so an over-range
    # ?page= returns the final page's rows rather than an empty result. Folding
    # this in lets the web route reuse the total we already computed here
    # instead of issuing a second COUNT (CL-0017).
    total_pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, total_pages)

    order_col = SORT_COLUMNS.get(sort, SORT_COLUMNS['name'])
    direction = 'DESC' if sort_dir == 'desc' else 'ASC'
    # Favourites stay on top in both directions (favourites spec INV-2).
    query += f' ORDER BY is_favourite DESC, {order_col} {direction}'
    query += ' LIMIT ? OFFSET ?'
    params.extend([per_page, (page - 1) * per_page])

    contacts = db.execute(query, params).fetchall()
    return contacts, total


def get_type_counts(db: sqlite3.Connection) -> dict[str, int]:
    """Return a dict of contact type -> count for the stats badges."""
    rows = db.execute(
        'SELECT type, COUNT(*) AS cnt FROM contacts GROUP BY type'
    ).fetchall()
    return {row['type']: row['cnt'] for row in rows}


def get_letter_counts(db: sqlite3.Connection) -> dict[str, int]:
    """Return a dict of first-letter -> count for the alpha nav bar.

    Groups the stored letter (CL-0066), which _first_letter derived on write so
    accented initials fold onto their base letter ('Élodie' -> 'E'). The letter
    filter tests the same column, so the buckets and the filter still agree
    exactly (CL-0014).
    """
    rows = db.execute(
        'SELECT letter, COUNT(*) AS cnt FROM contact_lookup GROUP BY letter'
    ).fetchall()
    return {row['letter']: row['cnt'] for row in rows}


# A contact's tags as one text, for a SELECT whose contacts row is `c`. No tag
# holds a comma: _normalize_tags splits on them.
_TAGS_COLUMN = (
    "(SELECT group_concat(name, ', ') FROM (SELECT t.name FROM contact_tags ct "
    'JOIN tags t ON t.id = ct.tag_id WHERE ct.contact_id = c.id '
    'ORDER BY t.name COLLATE NOCASE)) AS tags'
)


# Its extra emails and phones, main ones left out, as JSON [kind, label, value] lists.
_EXTRAS_COLUMN = (
    '(SELECT json_group_array(json_array(kind, label, value)) FROM ('
    'SELECT e.kind, e.label, e.value FROM contact_extras e WHERE e.contact_id = c.id '
    'ORDER BY e.kind, e.position)) AS extras'
)


def export_contacts(
    db: sqlite3.Connection, filters: ContactFilters | None = None
) -> sqlite3.Cursor:
    """Return a cursor over the core fields, extras and tags of every contact the
    filters match, for the CSV export.

    A cursor rather than a list, so the export streams rows instead of holding
    the whole table (DESIGN.md §7.2, CL-0067).
    """
    matching, params = _filtered_query(db, filters or {})
    return db.execute(
        'SELECT c.id, c.type, c.name, c.email, c.phone, c.notes, c.created_at, '
        'c.updated_at, ' + _EXTRAS_COLUMN + ', ' + _TAGS_COLUMN + ' FROM contacts c '
        'WHERE c.id IN (SELECT id FROM (' + matching + ')) '
        'ORDER BY c.name COLLATE NOCASE', params,
    )


def most_extras(db: sqlite3.Connection, filters: ContactFilters) -> dict[str, int]:
    """The most extra emails, and the most extra phones, of any contact the filters
    match: the columns the CSV export needs for them."""
    matching, params = _filtered_query(db, filters)
    most = {'email': 0, 'phone': 0}
    most |= {row['kind']: row['most'] for row in db.execute(
        'SELECT kind, MAX(held) AS most FROM (SELECT kind, COUNT(*) AS held FROM contact_extras '
        'WHERE contact_id IN (SELECT id FROM (' + matching + ')) GROUP BY contact_id, kind) '
        'GROUP BY kind', params)}
    return most


def export_contacts_with_fields(
    db: sqlite3.Connection, filters: ContactFilters | None = None,
    *, contact_ids: Sequence[int] | None = None,
) -> Iterator[dict]:
    """Yield each contact the filters match, with its custom fields and tags, for
    the vCard export; with `contact_ids`, only those of them.

    One LEFT JOIN instead of a custom-field query per contact (CL-0067). The
    contact id is the second sort key so two contacts whose names tie under
    NOCASE never interleave, which is what lets groupby split them.
    """
    matching, params = _filtered_query(db, filters or {})
    only = ''
    if contact_ids is not None:
        only = f'AND c.id IN ({",".join("?" * len(contact_ids))}) '
        params = [*params, *contact_ids]
    rows = db.execute(
        'SELECT c.id, c.type, c.name, c.email, c.email_label, c.phone, c.phone_label, '
        'c.notes, cf.field_name, cf.field_value, ' + _EXTRAS_COLUMN + ', ' + _TAGS_COLUMN +
        ' FROM contacts c LEFT JOIN custom_fields cf ON cf.contact_id = c.id '
        'WHERE c.id IN (SELECT id FROM (' + matching + ')) ' + only +
        'ORDER BY c.name COLLATE NOCASE, c.id, cf.id', params,
    )
    for _, group in itertools.groupby(rows, key=operator.itemgetter('id')):
        contact_rows = list(group)  # one contact's rows, not the table
        head = contact_rows[0]
        values = {kind: [(head[kind], head[f'{kind}_label'])] if head[kind] else []
                  for kind in ('email', 'phone')}
        for kind, label, value in json.loads(head['extras']):
            values[kind].append((value, label))
        yield {
            'type': head['type'], 'name': head['name'], 'emails': values['email'],
            'phones': values['phone'], 'notes': head['notes'],
            'custom_fields': [
                (r['field_name'], r['field_value'])
                for r in contact_rows if r['field_name'] is not None
            ],
            'tags': head['tags'].split(', ') if head['tags'] else [],
        }


def find_duplicates(
    db: sqlite3.Connection,
    name: str,
    phones: Iterable[str] = (),
    exclude_id: int | None = None,
) -> list[str]:
    """Find duplicate contacts by name or by any of `phones`. Returns list of warning
    messages.

    CL-0066: the phone region is read from settings rather than passed in. The
    stored phone keys are derived under that region, so a caller supplying a
    different one would compute a key that could not match any of them -- two
    sources of truth for one comparison.
    """
    warnings: list[str] = []
    id_filter = 'AND l.contact_id != ?' if exclude_id is not None else ''
    base_params: list = [exclude_id] if exclude_id is not None else []

    rows = db.execute(
        f'SELECT 1 FROM contact_lookup l WHERE l.name_key = ? {id_filter} LIMIT 1',
        [fold_key(name), *base_params],
    ).fetchall()
    if rows:
        warnings.append(f'A contact named "{name}" already exists.')

    region = stored_region(db)
    for phone in phones:
        # Compare on the normalized E.164 form so the same number typed
        # differently ('+1 202-555-0123' vs '2025550123') is still caught
        # (CL-0013). That form is stored per contact (CL-0066), so this is a
        # single indexed lookup. An unparseable number keys on its raw string
        # (_phone_key) and matches only an identical raw string.
        target = _match_key('phone', phone, region)
        rows = db.execute(
            'SELECT c.name FROM (SELECT contact_id FROM contact_lookup WHERE phone_key = ? '
            "UNION SELECT contact_id FROM contact_extras WHERE kind = 'phone' AND match_key = ?) l "
            f'JOIN contacts c ON c.id = l.contact_id WHERE 1 {id_filter} LIMIT 1',
            [target, target, *base_params],
        ).fetchall()
        if rows:
            warnings.append(f'Phone number {phone} already used by "{rows[0]["name"]}".')

    return warnings


# The columns each duplicate group row carries; templates/duplicates.html reads
# these. Unqualified: contact_lookup, which the name query joins, has none of them.
_DUPLICATE_COLUMNS = 'id, type, name, email, phone'


def _shared_values(
    db: sqlite3.Connection, kind: str, main_keys: str, limit: int,
) -> list[list[sqlite3.Row]]:
    """The groups of contacts that share an email or a phone, as a main one or an
    extra. `main_keys` selects the contact_id and key of each main one."""
    # UNION, so that a contact is in a group once.
    held = (f'({main_keys} UNION SELECT contact_id, match_key FROM contact_extras '
            'WHERE kind = ? AND match_key IS NOT NULL)')
    keys = db.execute(
        f'SELECT key FROM {held} GROUP BY key HAVING COUNT(*) > 1 LIMIT ?', [kind, limit],
    ).fetchall()
    return [
        db.execute(
            f'SELECT {_DUPLICATE_COLUMNS}, COALESCE((SELECT value FROM contact_extras e '
            'WHERE e.contact_id = contacts.id AND e.kind = ? AND e.match_key = ?), '
            f'{kind}) AS matched FROM contacts '
            f'WHERE id IN (SELECT contact_id FROM {held} WHERE key = ?) '
            'ORDER BY name COLLATE NOCASE LIMIT ?',
            [kind, row['key'], kind, row['key'], MAX_DUPLICATE_GROUP_SIZE + 1],
        ).fetchall()
        for row in keys
    ]


def find_all_duplicates(
    db: sqlite3.Connection,
    limit: int = MAX_DUPLICATE_GROUPS,
) -> dict[str, list[list[sqlite3.Row]]]:
    """Scan all contacts for duplicates by name, email, and phone.

    Returns a dict with keys 'name', 'email', 'phone'.  Each value is a list
    of groups, where each group is a list of Row objects sharing the same value. An
    email or phone row also has `matched`, the value it shares, which may be an extra.

    ``limit`` caps the number of groups per category (CL-0066) -- the scan used
    to return every match, so a large address book rendered an unbounded page.
    A caller that needs to tell a full result from a truncated one asks for one
    more group than it will show. A group holds at most one contact more than
    MAX_DUPLICATE_GROUP_SIZE, for the same reason.
    """
    limit = max(1, limit)
    result: dict[str, list[list[sqlite3.Row]]] = {'name': [], 'email': [], 'phone': []}

    # Duplicate names, by the same key as find_duplicates (CL-0156)
    name_groups = db.execute(
        'SELECT name_key FROM contact_lookup '
        'GROUP BY name_key HAVING COUNT(*) > 1 LIMIT ?',
        [limit],
    ).fetchall()
    for row in name_groups:
        contacts = db.execute(
            f'SELECT {_DUPLICATE_COLUMNS} FROM contacts '
            'JOIN contact_lookup l ON l.contact_id = contacts.id '
            'WHERE l.name_key = ? ORDER BY name COLLATE NOCASE LIMIT ?',
            [row['name_key'], MAX_DUPLICATE_GROUP_SIZE + 1],
        ).fetchall()
        result['name'].append(contacts)

    # Duplicate emails (case-insensitive, skip NULLs)
    result['email'] = _shared_values(
        db, 'email', "SELECT id AS contact_id, LOWER(email) AS key FROM contacts "
        "WHERE email IS NOT NULL AND email != ''", limit)

    # Duplicate phones: bucket by the normalized E.164 form so the same number
    # typed differently ('+27 11 555 0001' vs '0115550001') groups together,
    # matching the on-create warning (find_duplicates, CL-0013/CL-0027).
    # CL-0066: that form is stored per contact and indexed, so this is a GROUP
    # BY over an index instead of a full scan re-parsing every phone in Python.
    # _phone_key stores NULL for an absent or empty phone, which this skips, and
    # keys an unparseable number on its raw string.
    result['phone'] = _shared_values(
        db, 'phone', 'SELECT contact_id, phone_key AS key FROM contact_lookup '
        'WHERE phone_key IS NOT NULL', limit)

    return result


def get_contact(db: sqlite3.Connection, contact_id: int) -> sqlite3.Row | None:
    return db.execute(
        'SELECT * FROM contacts WHERE id = ?', [contact_id]
    ).fetchone()


def get_contact_names(
    db: sqlite3.Connection, contact_ids: Sequence[int],
) -> dict[int, str]:
    """The name of each of these contacts that exists."""
    marks = ','.join('?' * len(contact_ids))
    rows = db.execute(f'SELECT id, name FROM contacts WHERE id IN ({marks})', [*contact_ids])
    return {row['id']: row['name'] for row in rows}


def existing_contacts(db: sqlite3.Connection, contact_ids: Sequence[int]) -> list[int]:
    """Those of `contact_ids` that exist, for one bulk action (CL-0303). Raises
    ValueError past MAX_BULK_CONTACTS."""
    if len(contact_ids) > MAX_BULK_CONTACTS:
        raise ValueError(f'At most {MAX_BULK_CONTACTS} contacts at once')
    return list(get_contact_names(db, contact_ids))


def contact_version(db: sqlite3.Connection, contact_ids: Sequence[int]) -> str:
    """A short text that changes when anything a form shows of these contacts does.
    An edit form and the merge page post it back, so that a save does not undo a
    change they never showed (CL-0339). updated_at will not do: a sync moves it
    even when nothing changed."""
    shown = [
        [*(contact[key] for key in ('type', 'name', 'notes')),
         contact_values(db, contact_id, 'email'), contact_values(db, contact_id, 'phone'),
         [(cf['field_name'], cf['field_value']) for cf in get_custom_fields(db, contact_id)],
         sorted(get_contact_tags(db, contact_id))]
        for contact_id in sorted(contact_ids) if (contact := get_contact(db, contact_id))
    ]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:16]


def get_custom_fields(db: sqlite3.Connection, contact_id: int) -> list[sqlite3.Row]:
    """A contact's custom fields in the order the user gave them: each save writes
    them again in form order (CL-0334)."""
    return db.execute(
        'SELECT * FROM custom_fields WHERE contact_id = ? ORDER BY id',
        [contact_id],
    ).fetchall()


def get_extras(db: sqlite3.Connection, contact_id: int) -> list[sqlite3.Row]:
    """The contact's emails and phones after its main ones, by kind and position."""
    return db.execute(
        'SELECT * FROM contact_extras WHERE contact_id = ? ORDER BY kind, position',
        [contact_id],
    ).fetchall()


def contact_values(db: sqlite3.Connection, contact_id: int, kind: str) -> list[tuple[str, str]]:
    """Every email, or every phone, of a contact as (value, label), main first."""
    contact = get_contact(db, contact_id)
    main = [(contact[kind], contact[f'{kind}_label'])] if contact and contact[kind] else []
    return main + [(row['value'], row['label'])
                   for row in get_extras(db, contact_id) if row['kind'] == kind]


def _mark_edited(db: sqlite3.Connection, contact_id: int) -> None:
    """Record a genuine user edit's timestamp in contact_edits (CL-0033).

    Called only by the user-facing writers (create_contact, _write_contact,
    import_contact) — never by the Google-sync pull — so edited_at stays an
    honest "last edited by you" signal, immune to a sync refreshing the row.
    It is never before the last sync, or a clock moved back would keep the edit
    from ever being sent (CL-0346). Runs inside the caller's transaction (no commit of its own)."""
    db.execute(
        "INSERT INTO contact_edits (contact_id, edited_at) "
        "VALUES (?, MAX(strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), "
        "COALESCE((SELECT last_synced_at FROM sync_state WHERE id = 1), ''))) "
        "ON CONFLICT(contact_id) DO UPDATE SET edited_at = excluded.edited_at",
        [contact_id],
    )


def get_edited_at(db: sqlite3.Connection, contact_id: int) -> str | None:
    """The contact's last user-edit timestamp, or None if never user-edited."""
    row = db.execute(
        'SELECT edited_at FROM contact_edits WHERE contact_id = ?', [contact_id]
    ).fetchone()
    return row['edited_at'] if row else None


def get_dirty_linked(db: sqlite3.Connection, prev_sync: str | None) -> list[sqlite3.Row]:
    """Google-linked contacts the USER edited since the last sync, plus those a
    sync left pending (sync_pending, CL-0121) — candidates for push-update
    (CL-0033). Each row's `since` is the baseline its edit dates from: the
    pending row's own for a pending contact, else prev_sync.

    The baseline's own second counts (`>=`, CL-0124): an edit saved in that
    second after the last sync committed was never pushed. An edit that sync
    did push may be pushed once more, which is harmless.

    With no prev_sync every linked contact the user ever edited counts: a first
    sync that stopped part-way, or a backup made before it, leaves linked
    contacts without a baseline (CL-0327). Their `since` is NULL, so the newer
    of the two edits wins."""
    return db.execute(
        'SELECT c.id, c.google_id, '
        '       CASE WHEN p.contact_id IS NULL THEN :prev ELSE p.since END AS since '
        'FROM contacts c '
        'LEFT JOIN contact_edits e ON e.contact_id = c.id '
        'LEFT JOIN sync_pending p ON p.contact_id = c.id '
        'WHERE c.google_id IS NOT NULL '
        '  AND (p.contact_id IS NOT NULL '
        "       OR e.edited_at >= COALESCE(:prev, ''))",
        {'prev': prev_sync},
    ).fetchall()


def mark_edited_during_sync(db: sqlite3.Connection, started: str) -> None:
    """Mark pending every linked contact edited at or after `started`, the
    second a sync took its snapshot (CL-0124). That sync's snapshot missed the
    edit, or its push may have sent the contact as it was before the edit.
    `since` is the baseline the sync has just written, so the sync's own
    pushes do not count as Google changes. Run in the transaction that writes
    the baseline. Caller commits."""
    db.execute(
        'INSERT INTO sync_pending (contact_id, since) '
        'SELECT c.id, s.last_synced_at FROM contacts c '
        'JOIN contact_edits e ON e.contact_id = c.id '
        'JOIN sync_state s ON s.id = 1 '
        'WHERE c.google_id IS NOT NULL AND e.edited_at >= ? '
        'ON CONFLICT(contact_id) DO NOTHING',
        [started],
    )


def mark_sync_pending(db: sqlite3.Connection, contact_id: int, since: str | None) -> None:
    """Record that a sync left this contact's edit unpushed (CL-0121). An
    existing row keeps its older `since`, the baseline the edit dates from. A
    contact deleted meanwhile is ignored (CL-0173). Caller commits."""
    db.execute(
        'INSERT INTO sync_pending (contact_id, since) '
        'SELECT id, ? FROM contacts WHERE id = ? '
        'ON CONFLICT(contact_id) DO NOTHING',
        [since, contact_id],
    )


def mark_linked_pending(db: sqlite3.Connection, google_id: str, since: str) -> None:
    """mark_sync_pending for the contact linked to this resourceName, if any."""
    row = db.execute('SELECT id FROM contacts WHERE google_id = ?', [google_id]).fetchone()
    if row:
        mark_sync_pending(db, row['id'], since)


def count_no_time_miss(db: sqlite3.Connection, contact_id: int) -> int:
    """Count one sync that found no Google updateTime for this pending contact,
    and return the total (CL-0126). The contact must already be marked
    pending: the count is deleted with its sync_pending row. Caller commits."""
    return db.execute(
        'INSERT INTO sync_no_time (contact_id, misses) VALUES (?, 1) '
        'ON CONFLICT(contact_id) DO UPDATE SET misses = misses + 1 '
        'RETURNING misses',
        [contact_id],
    ).fetchone()[0]


def clear_sync_pending(db: sqlite3.Connection, contact_id: int) -> None:
    """The contact's edit is reconciled with Google (CL-0121). Caller commits."""
    db.execute('DELETE FROM sync_pending WHERE contact_id = ?', [contact_id])


def get_local_only_ids(db: sqlite3.Connection) -> list[int]:
    """Contacts with no google_id — candidates for push-create (all of them, so a
    new local contact reaches Google/the phone). CL-0033."""
    return [
        r['id'] for r in db.execute(
            'SELECT id FROM contacts WHERE google_id IS NULL ORDER BY id'
        )
    ]


def link_google_contact(
    db: sqlite3.Connection, contact_id: int, google_id: str, etag: str | None
) -> None:
    """Record the Google resourceName + etag after push-creating a contact, so a
    re-run updates rather than re-creates it (two-way sync spec INV-6). One deleted
    since it was sent is linked in the trash. Caller commits."""
    db.execute(
        'UPDATE contacts SET google_id = ?, etag = ? WHERE id = ?',
        [google_id, etag, contact_id],
    )
    db.execute('UPDATE trash SET google_id = ? WHERE contact_id = ?', [google_id, contact_id])


def set_contact_etag(db: sqlite3.Connection, contact_id: int, etag: str | None) -> None:
    """Store the fresh etag returned by a push-update. Caller commits."""
    db.execute('UPDATE contacts SET etag = ? WHERE id = ?', [etag, contact_id])


def record_push_echo(db: sqlite3.Connection, google_id: str) -> None:
    """Remember that this app just wrote a contact to Google, whose next delta
    will return it (CL-0295). A repeat gets a new id, so a sync that clears the
    echoes it began with leaves this one. Caller commits."""
    db.execute('INSERT OR REPLACE INTO push_echoes (google_id) VALUES (?)', [google_id])


def get_push_echoes(db: sqlite3.Connection) -> dict[str, int]:
    """Echo ids by Google resourceName."""
    return {r['google_id']: r['id'] for r in db.execute('SELECT id, google_id FROM push_echoes')}


def clear_push_echoes(db: sqlite3.Connection, echo_ids: list[int]) -> None:
    """Forget the echoes a completed pull returned. Caller commits."""
    db.executemany('DELETE FROM push_echoes WHERE id = ?', [(i,) for i in echo_ids])


def record_google_seen(db: sqlite3.Connection, google_ids: Iterable[str]) -> None:
    """Remember the contacts Google listed (CL-0320). Caller commits."""
    db.executemany('INSERT OR IGNORE INTO google_seen (google_id) VALUES (?)',
                   [(g,) for g in google_ids])


def get_google_seen(db: sqlite3.Connection) -> set[str]:
    return {r['google_id'] for r in db.execute('SELECT google_id FROM google_seen')}


def record_creates_sent(db: sqlite3.Connection, identities: dict[int, str]) -> None:
    """Note, before sending them, the contacts Google is asked to create, each with
    what identifies it (CL-0314). Caller commits."""
    db.executemany('INSERT OR REPLACE INTO creates_sent (contact_id, identity) VALUES (?, ?)',
                   list(identities.items()))


def get_creates_sent(db: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    """The contacts sent to Google and still unlinked, by id, those in the trash
    included (CL-0314)."""
    return {r['contact_id']: r for r in db.execute(
        'SELECT s.contact_id, s.identity, s.sent_at FROM creates_sent s '
        'JOIN contacts c ON c.id = s.contact_id WHERE c.google_id IS NULL '
        'UNION ALL SELECT contact_id, sent_identity, sent_at FROM trash '
        'WHERE google_id IS NULL AND sent_identity IS NOT NULL')}


def forget_creates_sent(db: sqlite3.Connection, contact_ids: Iterable[int]) -> None:
    """Google has answered for these contacts. Caller commits."""
    ids = [(i,) for i in contact_ids]
    db.executemany('DELETE FROM creates_sent WHERE contact_id = ?', ids)
    db.executemany(
        'UPDATE trash SET sent_identity = NULL, sent_at = NULL WHERE contact_id = ?', ids)


def forget_google_account(db: sqlite3.Connection) -> None:
    """Before connecting, perhaps to another Google account: forget which contacts
    this one is known to hold, so none is taken for deleted (CL-0320), and the
    token for its changes, so the next sync reads the full list (CL-0338). The
    baseline stays: it finds the edits not sent yet."""
    with db:
        db.execute('UPDATE sync_state SET sync_token = NULL')
        db.execute('DELETE FROM google_seen')
        db.execute('DELETE FROM push_echoes')


def get_edited_google_ids(db: sqlite3.Connection, since: str) -> set[str]:
    """The linked contacts edited here at or after `since`, and those marked pending:
    a contact restored from the trash during a sync is one (CL-0300)."""
    return {r['google_id'] for r in db.execute(
        'SELECT c.google_id FROM contacts c '
        'LEFT JOIN contact_edits e ON e.contact_id = c.id '
        'LEFT JOIN sync_pending p ON p.contact_id = c.id '
        'WHERE c.google_id IS NOT NULL AND (e.edited_at >= ? OR p.contact_id IS NOT NULL)',
        [since])}


# Birthdays are stored as a 'birthday' custom field, either 'YYYY-MM-DD' or the
# year-less 'MM-DD' (see google_sync._upsert_person and DESIGN.md § data model).
# Despite the underscore, vcard.py and google_sync.py import this: changing it
# changes what vCard exports as BDAY (otherwise X-CL) and what Google pushes. The
# import-export spec cites this name, so it is not renamed.
_BIRTHDAY_RE = re.compile(r'^(?:(\d{4})-)?(\d{2})-(\d{2})$')


def _next_birthday(month: int, day: int, today: datetime.date) -> datetime.date:
    """Next occurrence of month/day on or after ``today``.

    Feb 29 is celebrated on Feb 28 in non-leap years so the birthday never
    silently disappears from the list.
    """
    def _make(year: int) -> datetime.date:
        try:
            return datetime.date(year, month, day)
        except ValueError:
            if month == 2 and day == 29:
                return datetime.date(year, 2, 28)
            raise

    candidate = _make(today.year)
    if candidate < today:
        candidate = _make(today.year + 1)
    return candidate


def _stored_birthdays(
    db: sqlite3.Connection,
) -> Iterator[tuple[sqlite3.Row, str | None, int, int]]:
    """(contact row, year or None, month, day) for each 'birthday' field written as
    a date. The date itself may still be impossible, such as 13-40."""
    for row in db.execute(
        "SELECT c.id, c.name, c.type, cf.field_value AS bday "
        "FROM custom_fields cf JOIN contacts c ON c.id = cf.contact_id "
        "WHERE cf.field_name = 'birthday' COLLATE NOCASE"
    ):
        match = _BIRTHDAY_RE.match((row['bday'] or '').strip())
        if match:
            yield row, match.group(1), int(match.group(2)), int(match.group(3))


# Stands in for a birth year that is not known. A leap year, so it has a 29 February.
_NO_YEAR = 1972


def export_birthdays(db: sqlite3.Connection) -> Iterator[dict]:
    """Yield id, name and date for each birthday, for the calendar file (CL-0306).
    The date falls back to _NO_YEAR when the year is missing or lacks that day."""
    for row, year, month, day in _stored_birthdays(db):
        for candidate in (int(year or _NO_YEAR), _NO_YEAR):
            try:
                date = datetime.date(candidate, month, day)
            except ValueError:
                continue
            yield {'id': row['id'], 'name': row['name'], 'date': date}
            break


def _age(turning_in: int, born: str | None) -> int | None:
    """None too for a mistyped year, such as 2062 for 1962 (CL-0346)."""
    age = turning_in - int(born) if born else 0
    return age if 0 < age < 150 else None


def upcoming_birthdays(
    db: sqlite3.Connection,
    within_days: int = 30,
    *,
    today: datetime.date | None = None,
    limit: int = MAX_UPCOMING_BIRTHDAYS,
) -> list[dict]:
    """Contacts whose 'birthday' custom field falls within the next N days.

    Returns dicts sorted by ``days_until`` ascending (ties broken by name).
    ``age`` is the age the contact will turn on that birthday, or None when no
    birth year was recorded. No schema change — reads existing custom_fields
    rows (CL-0038).
    """
    if today is None:
        # The machine's local date on purpose: a desktop app's clock is its user's.
        today = datetime.date.today()  # noqa: DTZ011
    result: list[dict] = []
    for row, year, month, day in _stored_birthdays(db):
        try:
            next_date = _next_birthday(month, day, today)
        except ValueError:
            continue  # impossible calendar date (e.g. 13-40)
        days_until = (next_date - today).days
        if days_until > within_days:
            continue
        result.append({
            'id': row['id'],
            'name': row['name'],
            'type': row['type'],
            'month': month,
            'day': day,
            'next_date': next_date,
            'days_until': days_until,
            'age': _age(next_date.year, year),
        })

    result.sort(key=lambda r: (r['days_until'], r['name'].casefold()))
    # CL-0066: bound the rendered list. The sort runs first so the cap keeps the
    # soonest birthdays rather than an arbitrary prefix. A caller that needs to
    # tell a full result from a truncated one asks for one more than it shows.
    return result[:max(1, limit)]


def birthday_reminder(
    db: sqlite3.Connection, *, today: datetime.date | None = None,
) -> str | None:
    """The tray's message about near birthdays, a line each, or None when there is
    nothing to say or the setting is off (CL-0307)."""
    ahead = get_settings(db)['birthday_reminder']
    if ahead == 'off':
        return None
    near = upcoming_birthdays(db, int(ahead), today=today)
    shown, longest = 5, 30  # what a desktop notification has room for
    when = {0: 'today', 1: 'tomorrow'}
    names = [b['name'] if len(b['name']) <= longest else b['name'][:longest - 1] + '…'
             for b in near[:shown]]
    lines = [f"{name}: {when.get(b['days_until'], f'in {b["days_until"]} days')}"
             for name, b in zip(names, near, strict=False)]
    if len(near) > shown:
        lines.append(f'and {len(near) - shown} more')
    return '\n'.join(lines) or None


def set_contact_photo(db: sqlite3.Connection, contact_id: int, ext: str) -> None:
    """Record (upsert) the stored photo extension for a contact (CL-0026).

    Caller commits. Must NOT commit itself: the Google-sync pull calls this from
    inside a per-contact ``SAVEPOINT person`` and a commit there destroys the
    savepoint, so the loop's ``RELEASE SAVEPOINT`` throws (CL-0045)."""
    db.execute(
        "INSERT INTO contact_photos (contact_id, ext) VALUES (?, ?) "
        "ON CONFLICT(contact_id) DO UPDATE SET "
        "ext = excluded.ext, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
        [contact_id, ext],
    )


def get_contact_photo_ext(db: sqlite3.Connection, contact_id: int) -> str | None:
    """Return the stored photo extension for a contact, or None if it has none."""
    row = db.execute(
        'SELECT ext FROM contact_photos WHERE contact_id = ?', [contact_id]
    ).fetchone()
    return row['ext'] if row else None


def clear_contact_photo(db: sqlite3.Connection, contact_id: int) -> str | None:
    """Delete the photo row for a contact. Return the old ext (for the caller to
    unlink the file), or None if there was no photo. Caller commits (see
    set_contact_photo — same savepoint-safety reason, CL-0045)."""
    old_ext = get_contact_photo_ext(db, contact_id)
    if old_ext is not None:
        db.execute('DELETE FROM contact_photos WHERE contact_id = ?', [contact_id])
    return old_ext



def get_photo_source(db: sqlite3.Connection, contact_id: int) -> str | None:
    """The Google photo URL the stored photo came from, or None (CL-0088)."""
    row = db.execute(
        'SELECT url FROM contact_photo_sources WHERE contact_id = ?', [contact_id]
    ).fetchone()
    return row['url'] if row else None


def set_photo_source(db: sqlite3.Connection, contact_id: int, url: str) -> None:
    """Record the Google URL the stored photo was just fetched from. Caller
    commits, as with set_contact_photo."""
    db.execute(
        'INSERT INTO contact_photo_sources (contact_id, url) VALUES (?, ?) '
        'ON CONFLICT(contact_id) DO UPDATE SET url = excluded.url',
        [contact_id, url],
    )


def clear_photo_source(db: sqlite3.Connection, contact_id: int) -> None:
    """Forget where the photo came from, after a manual upload or removal, so
    the next sync does not skip Google's photo as unchanged. Caller commits."""
    db.execute('DELETE FROM contact_photo_sources WHERE contact_id = ?', [contact_id])

def set_favourite(db: sqlite3.Connection, contact_id: int, favourite: bool) -> None:
    """Star (favourite=True) or un-star (False) a contact (CL-0039). Idempotent.

    Set-to-state, not a blind toggle: the caller passes the desired end state, so
    a double-submit converges rather than two rapid clicks cancelling out."""
    if favourite:
        db.execute(
            'INSERT OR IGNORE INTO contact_favourites (contact_id) VALUES (?)',
            [contact_id],
        )
    else:
        db.execute('DELETE FROM contact_favourites WHERE contact_id = ?', [contact_id])
    db.commit()


def set_favourites(
    db: sqlite3.Connection, contact_ids: Sequence[int], favourite: bool,
) -> None:
    """set_favourite for several contacts, in one transaction (CL-0303)."""
    marks = ','.join('?' * len(contact_ids))
    with db:
        if favourite:
            db.execute(
                'INSERT OR IGNORE INTO contact_favourites (contact_id) '
                f'SELECT id FROM contacts WHERE id IN ({marks})', [*contact_ids])
        else:
            db.execute(
                f'DELETE FROM contact_favourites WHERE contact_id IN ({marks})', [*contact_ids])


def is_favourite(db: sqlite3.Connection, contact_id: int) -> bool:
    """True iff the contact is currently a favourite (for the detail page)."""
    row = db.execute(
        'SELECT 1 FROM contact_favourites WHERE contact_id = ?', [contact_id]
    ).fetchone()
    return row is not None


def _normalize_tags(raw: str, limit: int | None = MAX_TAGS) -> list[str]:
    """Parse a comma-separated tag field into a clean, de-duplicated list (CL-0037).
    Imported by routes/contacts.py and routes/merge.py despite the underscore;
    the tags spec cites this name, so it is not renamed.

    The single choke-point for what becomes a tag, so create/update/merge apply
    identical rules. Splits on commas; for each piece strips surrounding
    whitespace and collapses internal whitespace runs to one space; drops empties;
    truncates to MAX_TAG_LEN chars; de-duplicates case-insensitively preserving
    the first-seen casing and order; then keeps at most `limit` (dropping the
    surplus). Returns [] for a blank field. The merge page and an import pass
    `limit` None, to report the tags that will not fit (CL-0162, CL-0302).
    """
    out: list[str] = []
    seen: set[str] = set()
    for piece in raw.split(','):
        name = ' '.join(piece.split())  # strip + collapse internal whitespace
        if not name:
            continue
        name = name[:MAX_TAG_LEN].rstrip()     # a link to the tag comes through here again
        key = fold_key(name)
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
        if limit is not None and len(out) >= limit:
            break
    return out


def _gc_orphan_tags(db: sqlite3.Connection) -> None:
    """Delete tag rows no contact references any more. No commit of its own — runs
    inside the caller's transaction. Global sweep, so any tag write also clears
    stragglers left by paths that don't GC inline (tags spec INV-3)."""
    db.execute('DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM contact_tags)')


def _tag_id(db: sqlite3.Connection, name: str) -> int:
    """The id of the tag called `name`, adding it if there is none. Matched on its
    `tag_keys` key (CL-0293). No commit of its own."""
    key = fold_key(name)
    row = db.execute('SELECT tag_id FROM tag_keys WHERE key = ?', [key]).fetchone()
    if row:
        return row['tag_id']
    # The row may exist without its key: an older copy of the app added it.
    tag_id = db.execute(
        'INSERT INTO tags (name) VALUES (?) '
        'ON CONFLICT(name) DO UPDATE SET name = name RETURNING id', [name],
    ).fetchone()['id']
    db.execute('INSERT INTO tag_keys (tag_id, key) VALUES (?, ?)', [tag_id, key])
    return tag_id


def set_contact_tags(
    db: sqlite3.Connection, contact_id: int, tag_names: list[str]
) -> None:
    """Replace a contact's tag set with `tag_names` (already normalized).

    Finds or adds each tag (_tag_id),
    replaces the contact's `contact_tags` rows, then GCs orphans. NO transaction
    of its own — composes into the caller's `with db:` block, the same way
    _write_contact handles custom fields."""
    db.execute('DELETE FROM contact_tags WHERE contact_id = ?', [contact_id])
    _link_tags(db, contact_id, tag_names)
    _gc_orphan_tags(db)


def _link_tags(db: sqlite3.Connection, contact_id: int, tag_names: list[str]) -> None:
    """Give a contact tags it does not have yet, creating any new ones. No
    transaction of its own, like set_contact_tags."""
    for name in tag_names:
        db.execute(
            'INSERT INTO contact_tags (contact_id, tag_id) VALUES (?, ?)',
            [contact_id, _tag_id(db, name)],
        )


def add_imported_tags(db: sqlite3.Connection, contact_id: int, raw: str) -> int:
    """Add the tags in `raw` (comma-separated) that the contact lacks, up to
    MAX_TAGS in all. Returns how many had no room. Runs inside the caller's
    import_transaction. Does not mark the contact edited: tags are not sent to
    Google, so a tag alone must not make the next sync push it."""
    held = {fold_key(t) for t in get_contact_tags(db, contact_id)}
    missing = [t for t in _normalize_tags(raw, limit=None) if fold_key(t) not in held]
    to_add = missing[:max(0, MAX_TAGS - len(held))]
    _link_tags(db, contact_id, to_add)
    return len(missing) - len(to_add)


def add_tags(db: sqlite3.Connection, contact_ids: Sequence[int], tag_names: list[str]) -> int:
    """Give each contact these tags (already normalized) beside its own (CL-0303).
    A contact with MAX_TAGS tags takes no more. Returns how many contacts could
    not take every tag.

    Tags are never sent to Google, so this does not mark the contacts edited:
    that would push them all and win over a newer change made on Google."""
    marks = ','.join('?' * len(contact_ids))
    with db:
        db.execute('BEGIN IMMEDIATE')   # _tag_id reads before it writes
        tag_ids = [_tag_id(db, name) for name in tag_names]
        for tag_id in tag_ids:
            db.execute(
                'INSERT OR IGNORE INTO contact_tags (contact_id, tag_id) '
                f'SELECT c.id, ? FROM contacts c WHERE c.id IN ({marks}) AND '
                '(SELECT COUNT(*) FROM contact_tags WHERE contact_id = c.id) < ?',
                [tag_id, *contact_ids, MAX_TAGS])
        tag_marks = ','.join('?' * len(tag_ids))
        short = db.execute(
            f'SELECT COUNT(*) FROM contacts c WHERE c.id IN ({marks}) AND '
            '(SELECT COUNT(*) FROM contact_tags '
            f'WHERE contact_id = c.id AND tag_id IN ({tag_marks})) < ?',
            [*contact_ids, *tag_ids, len(tag_ids)]).fetchone()[0]
        _gc_orphan_tags(db)     # a new tag that no contact could take
    return short


def remove_tags(db: sqlite3.Connection, contact_ids: Sequence[int], tag_names: list[str]) -> int:
    """Take these tags (already normalized) off each contact, and return how many
    contacts had one (CL-0303). Not an edit, as in add_tags."""
    keys = [fold_key(name) for name in tag_names]
    held = (f'contact_id IN ({",".join("?" * len(contact_ids))}) AND tag_id IN '
            f'(SELECT tag_id FROM tag_keys WHERE key IN ({",".join("?" * len(keys))}))')
    with db:
        had = db.execute(f'SELECT COUNT(DISTINCT contact_id) FROM contact_tags WHERE {held}',
                         [*contact_ids, *keys]).fetchone()[0]
        db.execute(f'DELETE FROM contact_tags WHERE {held}', [*contact_ids, *keys])
        _gc_orphan_tags(db)
    return had


def backfill_tag_keys(db: sqlite3.Connection) -> None:
    """Give every tag its key, joining tags that differ only in case (CL-0293).
    The older spelling is kept, and its contacts gain the other's.

    Run at startup. Covers the tags stored before migration 015, and any added by
    something outside the app."""
    unkeyed = ('SELECT id, name FROM tags '
               'WHERE id NOT IN (SELECT tag_id FROM tag_keys) ORDER BY id')
    if not db.execute(unkeyed).fetchone():
        return
    with db:
        db.execute('BEGIN IMMEDIATE')   # another copy may be starting (CL-0167)
        for tag in db.execute(unkeyed).fetchall():
            key = fold_key(tag['name'])
            kept = db.execute('SELECT tag_id FROM tag_keys WHERE key = ?', [key]).fetchone()
            if kept is None:
                db.execute('INSERT INTO tag_keys (tag_id, key) VALUES (?, ?)', [tag['id'], key])
                continue
            db.execute(
                'INSERT OR IGNORE INTO contact_tags (contact_id, tag_id) '
                'SELECT contact_id, ? FROM contact_tags WHERE tag_id = ?',
                [kept['tag_id'], tag['id']])
            db.execute('DELETE FROM tags WHERE id = ?', [tag['id']])


def get_contact_tags(db: sqlite3.Connection, contact_id: int) -> list[str]:
    """The contact's tag names, ordered case-insensitively (for form + detail)."""
    rows = db.execute(
        'SELECT t.name FROM tags t JOIN contact_tags ct ON ct.tag_id = t.id '
        'WHERE ct.contact_id = ? ORDER BY t.name COLLATE NOCASE',
        [contact_id],
    ).fetchall()
    return [r['name'] for r in rows]


def get_all_tags(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every in-use tag with its contact count, for the list filter bar. The INNER
    JOIN excludes any orphan tag (0 contacts) independent of GC."""
    return db.execute(
        'SELECT t.name, k.key, COUNT(ct.contact_id) AS cnt '
        'FROM tags t JOIN tag_keys k ON k.tag_id = t.id '
        'JOIN contact_tags ct ON ct.tag_id = t.id '
        'GROUP BY t.id ORDER BY t.name COLLATE NOCASE'
    ).fetchall()


def _validate_custom_field_names(
    custom_fields: list[tuple[str, str]] | None, held: Set[str] = frozenset(),
) -> None:
    """Validate a whole custom-field list: its count (MAX_CUSTOM_FIELDS), each
    value's length (`held`: see custom_value_over_cap), and invalid or
    case-insensitively-duplicate names, before any DML, so the persistence layer
    enforces the contract for every caller (and so a colliding name can't trip
    the idx_cf_unique constraint mid-write)."""
    if not custom_fields:
        return
    if len(custom_fields) > MAX_CUSTOM_FIELDS:
        raise ValueError(
            f'At most {MAX_CUSTOM_FIELDS} custom fields allowed '
            f'({len(custom_fields)} given)'
        )
    seen: set[str] = set()
    for fn, fv in custom_fields:
        if not valid_field_name(fn):
            raise ValueError(f'Invalid custom field name: {fn!r}')
        if custom_value_over_cap(fv, held):
            raise ValueError(
                f'Custom field {fn!r} exceeds {MAX_CF_VALUE_LEN} characters'
            )
        key = fn.lower()
        if key in seen:
            raise ValueError(f'Duplicate custom field name: {fn!r}')
        seen.add(key)


def unix_lines(text: str) -> str:
    """``text`` with each line break as one ``\\n``. A browser sends a form's line
    breaks as CRLF, which counted twice against a length cap (CL-0158), and turns
    a stored lone ``\\r`` into one too, so the two must compare equal (CL-0186)."""
    return text.replace('\r\n', '\n').replace('\r', '\n')


FIELD_CAPS: dict[str, int] = {
    'name': MAX_NAME_LEN,
    'email': MAX_EMAIL_LEN,
    'phone': MAX_PHONE_LEN,
    'notes': MAX_NOTES_LEN,
    'label': MAX_LABEL_LEN,
}

# What contacts already hold, by FIELD_CAPS key: see held_fields.
HeldFields = Mapping[str, Set[str]]
_NOTHING_HELD: HeldFields = {}


def held_fields(db: sqlite3.Connection, contact_ids: Sequence[int]) -> dict[str, set[str]]:
    """The names, emails, phones, notes and labels these contacts hold, extras
    included, without their outer spaces and with single line breaks."""
    marks = ','.join('?' * len(contact_ids))
    contacts = db.execute(
        'SELECT name, email, phone, notes, email_label, phone_label '
        f'FROM contacts WHERE id IN ({marks})', [*contact_ids]).fetchall()
    extras = db.execute(
        f'SELECT kind, value, label FROM contact_extras WHERE contact_id IN ({marks})',
        [*contact_ids]).fetchall()
    held = [(key, row[key]) for row in contacts for key in ('name', 'email', 'phone', 'notes')]
    held += [('label', row[f'{kind}_label']) for row in contacts for kind in ('email', 'phone')]
    held += [pair for row in extras
             for pair in ((row['kind'], row['value']), ('label', row['label']))]
    fields: dict[str, set[str]] = {key: set() for key in FIELD_CAPS}
    for key, value in held:
        fields[key].add(unix_lines(value or '').strip())
    return fields


def field_over_cap(key: str, value: str | None, held: HeldFields = _NOTHING_HELD) -> bool:
    """True when `value` is longer than FIELD_CAPS[key] and is not in `held`: the
    contact's own values when editing, those of every contact involved when merging
    (CL-0159), none for a new contact.

    google_sync._upsert_person writes contacts without these caps, so a
    Google-pulled name or note can exceed them. Such a value, left as it is,
    must not block an edit of the contact's other fields (CL-0115, decided by
    the user 2026-11-05). Line endings and outer spaces are ignored in the
    comparison, since a browser sends a textarea's line breaks as CRLF.
    """
    if not value or len(value) <= FIELD_CAPS[key]:
        return False
    return unix_lines(value).strip() not in held.get(key, ())


def held_values(db: sqlite3.Connection, contact_ids: Sequence[int]) -> set[str]:
    """What these contacts already hold that may be saved as a custom value
    whatever its length: their custom values, emails and phones, any of which a merge
    or an import may keep as a custom field. For custom_value_over_cap."""
    marks = ','.join('?' * len(contact_ids))
    rows = db.execute(
        f'SELECT field_value FROM custom_fields WHERE contact_id IN ({marks})', [*contact_ids])
    fields = held_fields(db, contact_ids)
    return ({unix_lines(row['field_value']).strip() for row in rows}
            | fields['email'] | fields['phone'])


def custom_value_over_cap(value: str, held: Set[str] = frozenset()) -> bool:
    """True when a custom value is longer than MAX_CF_VALUE_LEN and is not in
    `held` (held_values). As with field_over_cap, a long value Google sent must
    not block an edit or a merge that leaves it alone (CL-0157)."""
    return len(value) > MAX_CF_VALUE_LEN and unix_lines(value).strip() not in held


def fields_over_cap(
    name: str,
    emails: LabelledValues,
    phones: LabelledValues,
    notes: str | None,
    held: HeldFields = _NOTHING_HELD,
) -> list[tuple[str, int]]:
    """(what it is, cap) of each core field that field_over_cap refuses. An email or
    phone is named by its first characters, as there may be several. The contact
    form and the model both ask here, and word the answer their own way."""
    fields: list[tuple[str, str, str | None]] = [('name', 'Name', name)]
    for kind, values in (('email', emails), ('phone', phones)):
        for value, label in values:
            fields += [(kind, f'{kind.capitalize()} "{value[:20]}…"', value),
                       ('label', f'The label of "{value[:40]}"', label)]
    fields.append(('notes', 'Notes', notes))
    return [(what, FIELD_CAPS[key]) for key, what, value in fields
            if field_over_cap(key, value, held)]


def _validate_field_lengths(
    name: str,
    emails: LabelledValues,
    phones: LabelledValues,
    notes: str | None,
    held: HeldFields = _NOTHING_HELD,
) -> None:
    """Bound the core contact fields, for every caller of this module including
    the importers; `held` is passed when editing or merging (field_over_cap).

    Paired with _validate_contact_type at each write site, so the import paths
    get the same limits the contact form does (CL-0067).
    """
    for what, cap in fields_over_cap(name, emails, phones, notes, held):
        raise ValueError(f'{what} exceeds {cap} characters')


def too_many_values(
    db: sqlite3.Connection, emails: LabelledValues, phones: LabelledValues,
    contact_id: int | None = None,
) -> list[str]:
    """A message for each kind with more than MAX_EXTRAS beside the main one. A
    contact that Google took past the limit may keep what it has (CL-0299), so
    values it already holds are not refused."""
    region = stored_region(db)
    messages = []
    for kind, values in (('email', emails), ('phone', phones)):
        keys = {value_key(kind, value, region)
                for value, _ in _distinct_values(kind, values, region)}
        held = {value_key(kind, value, region) for value, _ in
                (contact_values(db, contact_id, kind) if contact_id is not None else ())}
        if len(keys) > MAX_EXTRAS + 1 and not keys <= held:
            messages.append(f'A contact can have at most {MAX_EXTRAS + 1} {kind}s, '
                            f'and this one would have {len(keys)}.')
    return messages


def _validate_value_counts(
    db: sqlite3.Connection, emails: LabelledValues, phones: LabelledValues,
    contact_id: int | None = None,
) -> None:
    for message in too_many_values(db, emails, phones, contact_id):
        raise ValueError(message)


def classify_contact_type(org: str | None, has_personal_name: bool) -> str:
    """The type of an imported contact: a company when it has an organization
    but no given or family name. A person may list an employer (CL-0010)."""
    return 'company' if org and not has_personal_name else 'individual'


def _validate_contact_type(contact_type: str) -> None:
    """Fail fast on a bad type with a clear error, rather than letting the SQL
    CHECK constraint surface as a raw IntegrityError 500 (CL-0015)."""
    if contact_type not in VALID_CONTACT_TYPES:
        raise ValueError(f'Invalid contact type: {contact_type!r}')


def insert_custom_fields(
    db: sqlite3.Connection, contact_id: int, custom_fields: list[tuple[str, str]]
) -> None:
    """Insert (name, value) custom-field rows for one contact. Validates nothing
    and opens no transaction: callers run _validate_custom_field_names first
    (google_sync does not, see field_over_cap) and compose this into
    their own atomic block."""
    db.executemany(
        'INSERT INTO custom_fields (contact_id, field_name, field_value) VALUES (?, ?, ?)',
        [(contact_id, fn, fv) for fn, fv in custom_fields],
    )


def write_values(
    db: sqlite3.Connection, contact_id: int, emails: LabelledValues, phones: LabelledValues,
) -> None:
    """Replace every email and phone of a contact, main and extra (split_main). An
    extra keeps its at_google mark. A main one has none and counts as held by Google
    once the contact is linked, so it gets the mark on becoming an extra. Runs inside
    the caller's transaction; the caller runs sync_lookup after it."""
    region = stored_region(db)
    contact = db.execute(
        'SELECT email, phone, google_id FROM contacts WHERE id = ?', [contact_id]).fetchone()
    at_google = {(row['kind'], value_key(row['kind'], row['value'], region))
                 for row in get_extras(db, contact_id) if row['at_google']}
    db.execute('DELETE FROM contact_extras WHERE contact_id = ?', [contact_id])
    for kind, values in (('email', emails), ('phone', phones)):
        if contact['google_id'] and contact[kind]:
            at_google.add((kind, value_key(kind, contact[kind], region)))
        main, extras = split_main(kind, values, region)
        db.execute(f'UPDATE contacts SET {kind} = ?, {kind}_label = ? WHERE id = ?',
                   [*main, contact_id])
        db.executemany(
            'INSERT INTO contact_extras '
            '(contact_id, kind, position, label, value, match_key, at_google) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            [(contact_id, kind, position, label, value, _match_key(kind, value, region),
              (kind, value_key(kind, value, region)) in at_google)
             for position, (value, label) in enumerate(extras, start=1)])


def _main_phone(db: sqlite3.Connection, contact_id: int) -> str | None:
    """For sync_lookup, once write_values has chosen it."""
    return db.execute('SELECT phone FROM contacts WHERE id = ?', [contact_id]).fetchone()['phone']


# The core fields (type, name, notes, and the emails and phones, which write_values
# writes) are written in these places, and a new core field must reach every one or
# those contacts silently lose it:
# create_contact (INSERT), _write_contact (UPDATE; behind update_contact and
# merge_contacts), _insert_imported and _fill_existing (import_contact's INSERT
# and additive UPDATE), and google_sync._upsert_person (its own UPDATE and
# INSERT). Each also owns its sync_lookup call, and its _mark_edited call
# except google_sync._upsert_person, which must not call it: a pull is not a
# user edit and never sets edited_at (two-way sync spec INV-1).
def create_contact(
    db: sqlite3.Connection,
    contact_type: str,
    name: str,
    emails: LabelledValues = (),
    phones: LabelledValues = (),
    notes: str | None = None,
    custom_fields: list[tuple[str, str]] | None = None,
    tags: list[str] | None = None,
) -> int:
    _validate_contact_type(contact_type)
    _validate_field_lengths(name, emails, phones, notes)
    _validate_value_counts(db, emails, phones)
    _validate_custom_field_names(custom_fields)

    # `with db` commits on success and rolls back on any error, so a failed
    # custom-field insert can't leave a half-applied write pending on the
    # connection for a later commit() to flush.
    with db:
        cursor = db.execute(
            'INSERT INTO contacts (type, name, notes) VALUES (?, ?, ?)',
            [contact_type, name, notes],
        )
        contact_id = cursor.lastrowid
        if contact_id is None:  # an INSERT always sets it; an assert vanishes under -O
            raise RuntimeError('INSERT into contacts returned no row id')
        write_values(db, contact_id, emails, phones)
        if custom_fields:
            insert_custom_fields(db, contact_id, custom_fields)
        # create_contact has its own INSERT path (not via _write_contact), so it
        # makes its own tag write inside this transaction (CL-0037).
        set_contact_tags(db, contact_id, tags or [])
        sync_lookup(db, contact_id, name, _main_phone(db, contact_id))  # CL-0066
        _mark_edited(db, contact_id)
    return contact_id


def _keep_replaced_values(
    db: sqlite3.Connection, contact_id: int, emails: LabelledValues, phones: LabelledValues,
    notes: str | None,
) -> None:
    """Record each value of a contact at Google that this edit replaces or removes
    (CL-0328). Runs before the edit, inside its transaction. A contact being sent
    to Google for the first time counts: it is linked when the answer comes. The
    same number typed another way is not replaced: a sync matches it by its key."""
    old = db.execute(
        'SELECT notes FROM contacts WHERE id = :id AND (google_id IS NOT NULL '
        'OR EXISTS (SELECT 1 FROM creates_sent WHERE contact_id = :id))',
        {'id': contact_id}).fetchone()
    if old is None:
        return
    region = stored_region(db)
    gone = [('notes', old['notes'])] if old['notes'] and old['notes'] != notes else []
    for kind, values in (('email', emails), ('phone', phones)):
        kept = {value_key(kind, value, region) for value, _ in values if value}
        gone += [(kind, value) for value, _ in contact_values(db, contact_id, kind)
                 if value_key(kind, value, region) not in kept]
    db.executemany(
        'INSERT OR IGNORE INTO replaced_values (contact_id, field, value) VALUES (?, ?, ?)',
        [(contact_id, field, value) for field, value in gone])


def get_replaced_values(db: sqlite3.Connection, contact_id: int) -> list[tuple[str, str]]:
    """(field, value) for each value recorded by _keep_replaced_values."""
    return [(r['field'], r['value']) for r in db.execute(
        'SELECT field, value FROM replaced_values WHERE contact_id = ?', [contact_id])]


def forget_replaced_values(db: sqlite3.Connection, contact_id: int) -> None:
    """Google's copy has come in, so nothing here is newer. Caller commits."""
    db.execute('DELETE FROM replaced_values WHERE contact_id = ?', [contact_id])


def _write_contact(
    db: sqlite3.Connection,
    contact_id: int,
    contact_type: str,
    name: str,
    emails: LabelledValues = (),
    phones: LabelledValues = (),
    notes: str | None = None,
    custom_fields: list[tuple[str, str]] | None = None,
    tags: list[str] | None = None,
    merged_ids: Sequence[int] = (),
) -> None:
    """Validate, UPDATE a contact, and replace its emails, phones, custom fields + tags — WITHOUT a
    transaction of its own, so a caller can compose it into a larger atomic
    block. `update_contact` wraps this in `with db:`; `merge_contacts` runs it
    alongside the loser deletes in one transaction. Validating here means every
    caller enforces the same contract (import-merge spec INV-4). A value already held by this
    contact, or by one of `merged_ids` when merging, may be over its cap."""
    _validate_contact_type(contact_type)
    ids = [contact_id, *merged_ids]
    _validate_field_lengths(name, emails, phones, notes, held_fields(db, ids))
    _validate_value_counts(db, emails, phones, contact_id)
    _validate_custom_field_names(custom_fields, held_values(db, ids))
    _keep_replaced_values(db, contact_id, emails, phones, notes)

    db.execute(
        """UPDATE contacts
           SET type=?, name=?, notes=?,
               updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
           WHERE id=?""",
        [contact_type, name, notes, contact_id],
    )
    write_values(db, contact_id, emails, phones)
    db.execute('DELETE FROM custom_fields WHERE contact_id = ?', [contact_id])
    if custom_fields:
        insert_custom_fields(db, contact_id, custom_fields)
    set_contact_tags(db, contact_id, tags or [])  # CL-0037
    sync_lookup(db, contact_id, name, _main_phone(db, contact_id))  # CL-0066
    # _write_contact backs update_contact AND merge_contacts (survivor); both are
    # genuine user edits, so mark the row edited (CL-0033). create_contact and
    # import_contact INSERT directly (not via here), so they mark separately.
    _mark_edited(db, contact_id)


def update_contact(
    db: sqlite3.Connection,
    contact_id: int,
    contact_type: str,
    name: str,
    emails: LabelledValues = (),
    phones: LabelledValues = (),
    notes: str | None = None,
    custom_fields: list[tuple[str, str]] | None = None,
    tags: list[str] | None = None,
) -> None:
    # `with db` makes the UPDATE + DELETE + re-insert atomic: if the re-insert
    # fails, the delete of the old custom fields is rolled back too, so a failed
    # update can't silently wipe a contact's existing custom fields.
    with db:
        _write_contact(
            db, contact_id, contact_type, name, emails, phones, notes,
            custom_fields, tags,
        )


def delete_contact(db: sqlite3.Connection, contact_id: int) -> None:
    """Move a contact to the trash."""
    delete_contacts(db, [contact_id])


def delete_contacts(db: sqlite3.Connection, contact_ids: list[int]) -> int:
    """Move several contacts to the trash in one transaction (CL-0068, CL-0300),
    and return how many existed.

    Raises ValueError past MAX_BULK_CONTACTS ids, before touching anything.
    """
    ids = list(dict.fromkeys(contact_ids))
    if len(ids) > MAX_BULK_CONTACTS:
        raise ValueError(f'At most {MAX_BULK_CONTACTS} contacts can be deleted at once')
    if not ids:
        return 0
    with db:
        db.execute('BEGIN IMMEDIATE')   # trash_contacts reads before it writes
        moved = trash_contacts(db, ids, 'deleted')
        _gc_orphan_tags(db)  # CL-0037: reap a tag these contacts were the last users of
    return moved


# ---------------------------------------------------------------------------
# The trash (docs/specs/CL-0300-trash.md)
# ---------------------------------------------------------------------------

TRASH_DAYS = 30

# The contacts columns kept under their own names in a trash row's `data`. A new
# column, or a new table with a row per contact, must be kept here too:
# tests/test_trash.py fails until it is.
_TRASHED_COLUMNS = ('type', 'name', 'email', 'email_label', 'phone', 'phone_label', 'notes',
                    'etag', 'created_at', 'updated_at')


def trash_contacts(db: sqlite3.Connection, contact_ids: Iterable[int], reason: str) -> int:
    """Move contacts out of `contacts` into the trash, and return how many were
    there to move. `reason` is 'deleted', 'merged' or 'google'. Their photo files
    stay where they are. Runs inside the caller's transaction, which must already
    hold the write lock, or an edit saved in between is lost."""
    moved = 0
    for contact_id in contact_ids:
        contact = db.execute(
            'SELECT c.*, e.edited_at, p.ext, u.url, s.identity, s.sent_at FROM contacts c '
            'LEFT JOIN contact_edits e ON e.contact_id = c.id '
            'LEFT JOIN contact_photos p ON p.contact_id = c.id '
            'LEFT JOIN contact_photo_sources u ON u.contact_id = c.id '
            'LEFT JOIN creates_sent s ON s.contact_id = c.id '
            'WHERE c.id = ?', [contact_id]).fetchone()
        if contact is None:
            continue
        data = {column: contact[column] for column in _TRASHED_COLUMNS}
        data |= {
            'edited_at': contact['edited_at'],
            'photo_source': contact['url'],
            'favourite': is_favourite(db, contact_id),
            'custom_fields': [(f['field_name'], f['field_value'])
                              for f in get_custom_fields(db, contact_id)],
            'tags': get_contact_tags(db, contact_id),
            'extras': [(e['kind'], e['label'], e['value'], e['at_google'])
                       for e in get_extras(db, contact_id)],
        }
        db.execute(
            'INSERT INTO trash (contact_id, google_id, reason, sent_identity, sent_at, '
            'photo_ext, data) VALUES (?, ?, ?, ?, ?, ?, ?)',
            [contact_id, contact['google_id'], reason, contact['identity'],
             contact['sent_at'], contact['ext'], json.dumps(data)])
        db.execute('DELETE FROM contacts WHERE id = ?', [contact_id])
        moved += 1
    return moved


def count_trash(db: sqlite3.Connection) -> int:
    return db.execute('SELECT COUNT(*) FROM trash').fetchone()[0]


def list_trash(db: sqlite3.Connection, page: int, per_page: int) -> list[sqlite3.Row]:
    """One page of the trash, newest deletion first, each with its days left."""
    return db.execute(
        "SELECT contact_id, reason, deleted_at, data ->> '$.name' AS name, "
        "data ->> '$.email' AS email, data ->> '$.phone' AS phone, "
        "MAX(0, ? - CAST(julianday('now') - julianday(deleted_at) AS INTEGER)) AS days_left "
        'FROM trash ORDER BY deleted_at DESC, contact_id DESC LIMIT ? OFFSET ?',
        [TRASH_DAYS, per_page, (page - 1) * per_page]).fetchall()


def restore_contacts(
    db: sqlite3.Connection, contact_ids: Iterable[int], has_photo: Callable[[int, str], bool],
) -> tuple[list[int], list[str]]:
    """Put contacts back from the trash as they were (trash spec §4.5). Returns the
    ids restored, and the names of those left in the trash because Google brought
    them back already. `has_photo` says whether a contact's photo file still exists."""
    restored: list[int] = []
    already_here: list[str] = []
    with db:
        db.execute('BEGIN IMMEDIATE')
        for contact_id in contact_ids:
            row = db.execute('SELECT * FROM trash WHERE contact_id = ?', [contact_id]).fetchone()
            if row is None:
                continue
            data = json.loads(row['data'])
            if row['google_id'] and db.execute(
                    'SELECT 1 FROM contacts WHERE google_id = ?', [row['google_id']]).fetchone():
                already_here.append(data['name'])
                continue
            _insert_trashed(db, row, data, has_photo)
            db.execute('DELETE FROM trash WHERE contact_id = ?', [contact_id])
            restored.append(contact_id)
    return restored, already_here


def _insert_trashed(
    db: sqlite3.Connection, row: sqlite3.Row, data: dict, has_photo: Callable[[int, str], bool],
) -> None:
    """Write one trashed contact back under its old id. Not through create_contact:
    that gives a new id, marks the contact edited now, and refuses a long value
    that came from Google."""
    contact_id = row['contact_id']
    # A column a later version added is missing from an older row, and takes its default.
    columns = [column for column in _TRASHED_COLUMNS if column in data]
    db.execute(
        f'INSERT INTO contacts (id, google_id, {", ".join(columns)}) '
        f'VALUES (?, ?{", ?" * len(columns)})',
        [contact_id, row['google_id'], *(data[column] for column in columns)])
    extras = data.get('extras', [])
    emails, phones = (
        contact_values(db, contact_id, kind)
        + [(value, label) for of, label, value, _ in extras if of == kind]
        for kind in ('email', 'phone'))
    write_values(db, contact_id, emails, phones)
    db.executemany(
        'UPDATE contact_extras SET at_google = ? WHERE contact_id = ? AND kind = ? AND value = ?',
        [(at_google, contact_id, kind, value) for kind, _, value, at_google in extras])
    insert_custom_fields(db, contact_id, [(n, v) for n, v in data.get('custom_fields', [])])
    _link_tags(db, contact_id, data.get('tags', []))
    sync_lookup(db, contact_id, data['name'], _main_phone(db, contact_id))
    if data.get('favourite'):
        db.execute('INSERT INTO contact_favourites (contact_id) VALUES (?)', [contact_id])
    if data.get('edited_at'):
        db.execute('INSERT INTO contact_edits (contact_id, edited_at) VALUES (?, ?)',
                   [contact_id, data['edited_at']])
    if row['photo_ext'] and has_photo(contact_id, row['photo_ext']):
        set_contact_photo(db, contact_id, row['photo_ext'])
        if data.get('photo_source'):
            set_photo_source(db, contact_id, data['photo_source'])
    if row['google_id']:
        # Google may have changed or deleted it since: the next sync asks.
        mark_sync_pending(db, contact_id, None)
    elif row['sent_identity']:
        db.execute('INSERT INTO creates_sent (contact_id, identity, sent_at) VALUES (?, ?, ?)',
                   [contact_id, row['sent_identity'], row['sent_at']])


def delete_trashed(
    db: sqlite3.Connection, contact_ids: Iterable[int],
) -> list[tuple[int, str | None]]:
    """Delete these contacts from the trash for good. Returns each one's id and photo
    type, so the caller can remove the files, holding photos.change_lock throughout."""
    with db:
        rows = [db.execute('DELETE FROM trash WHERE contact_id = ? '
                           'RETURNING contact_id, photo_ext', [i]).fetchone()
                for i in contact_ids]
    return [(row['contact_id'], row['photo_ext']) for row in rows if row]


def empty_trash(
    db: sqlite3.Connection, older_than_days: int = 0,
) -> list[tuple[int, str | None]]:
    """As delete_trashed, for everything that has been in the trash that long."""
    with db:
        rows = db.execute(
            "DELETE FROM trash WHERE deleted_at <= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
            'RETURNING contact_id, photo_ext', [f'-{older_than_days} days']).fetchall()
    return [(row['contact_id'], row['photo_ext']) for row in rows]


def get_trashed_google_ids(db: sqlite3.Connection) -> set[str]:
    """The Google names of the contacts the user deleted or merged away, which a
    sync does not add back while they are in the trash."""
    return {row['google_id'] for row in db.execute(
        "SELECT google_id FROM trash WHERE google_id IS NOT NULL AND reason != 'google'")}


def rename_trashed(db: sqlite3.Connection, old: str, new: str) -> None:
    """Google renamed a contact that may be in the trash. Caller commits."""
    db.execute('UPDATE trash SET google_id = ? WHERE google_id = ?', [new, old])


def stored_photos(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """The id, photo type and name of every contact with a photo file, those in the
    trash included."""
    return db.execute(
        'SELECT p.contact_id, p.ext, c.name FROM contact_photos p '
        'JOIN contacts c ON c.id = p.contact_id '
        "UNION ALL SELECT contact_id, photo_ext, data ->> '$.name' FROM trash "
        'WHERE photo_ext IS NOT NULL').fetchall()


_FIELD_NAME_RE = re.compile(rf'[a-zA-Z0-9_ ]{{1,{MAX_CF_NAME_LEN}}}')
_FIELD_NAME_STRIP_RE = re.compile(r'[^a-zA-Z0-9_ ]+')


def valid_field_name(name: str) -> bool:
    return bool(_FIELD_NAME_RE.fullmatch(name))


def sanitize_field_name(raw: str) -> str:
    """Coerce an arbitrary label (a CSV header, a vCard TYPE) into a name that
    passes `valid_field_name`: drop any char outside [a-zA-Z0-9_ ], collapse
    whitespace, trim, cap at MAX_CF_NAME_LEN. Returns '' if nothing survives — the caller
    then falls back to a generated name (e.g. 'Field 2')."""
    cleaned = _FIELD_NAME_STRIP_RE.sub(' ', raw)
    return ' '.join(cleaned.split())[:MAX_CF_NAME_LEN].rstrip()


@contextmanager
def import_transaction(db: sqlite3.Connection) -> Iterator[None]:
    """The transaction import_contact needs. It takes the write lock before any
    lookup, or two imports running at once both find no match and both insert
    (CL-0149). The caller keeps it short: any other save waits for it."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        yield


def import_contact(
    db: sqlite3.Connection,
    fields: dict,
    custom_fields: list[tuple[str, str]] | None = None,
    last_id: int | None = None,
) -> tuple[int, str, int]:
    """Create a contact, or additively update an existing match, from one parsed
    import row. `last_id` is the newest contact it may match: one added by the
    same import is another person (CL-0330). Matches an existing contact by email
    (case-insensitive), or by name when the row has no email; on a match, fills
    only a blank label or notes and adds only the emails, phones and custom-field names it
    lacks — never overwrites
    (import-merge spec INV-1). Returns (contact_id, 'created' | 'updated', dropped), where dropped
    counts the new custom fields past MAX_CUSTOM_FIELDS and the new emails and phones past
    MAX_EXTRAS. Takes a parsed dict because the importer builds fields dynamically from
    the column mapping; its `emails` and `phones` are LabelledValues.

    Runs inside the caller's import_transaction. Without one it still saves the
    row, but takes no lock before the lookup (CL-0149). A refused row
    (ValueError) undoes its own writes only, so the caller may carry on."""
    contact_type = (fields.get('type') or '').strip() or 'individual'
    _validate_contact_type(contact_type)
    name = re.sub(r'\s*\n\s*', ' ', unix_lines(fields.get('name') or '').strip())
    region = stored_region(db)
    emails, phones = (
        _distinct_values(kind, [(v.strip(), label) for v, label in fields.get(f'{kind}s') or ()],
                         region)
        for kind in ('email', 'phone'))
    # The CSV preview form re-posts the file, which turns line breaks into CRLF.
    notes = unix_lines(fields.get('notes') or '').strip() or None
    custom_fields = [(fn, unix_lines(fv)) for fn, fv in custom_fields or []]
    _validate_field_lengths(name, emails, phones, None)
    if notes and len(notes) > MAX_IMPORTED_LEN:
        raise ValueError(f'Notes exceeds {MAX_IMPORTED_LEN} characters')

    # The custom fields are checked inside the transaction, once it is known
    # which will be written: a field dropped anyway must not refuse the row
    # (CL-0291).
    db.execute('SAVEPOINT import_row')
    try:
        match_id = _find_import_match(
            db, emails[0][0] if emails else None, name, phones[0][0] if phones else None, last_id)
        if match_id is None:
            kept = custom_fields[:MAX_CUSTOM_FIELDS]
            _validate_custom_field_names(kept, _importable(kept))
            room = MAX_EXTRAS + 1
            contact_id = _insert_imported(
                db, contact_type, name, emails[:room], phones[:room], notes, kept)
            action = 'created'
            dropped = (len(custom_fields) - len(kept)
                       + len(emails[room:]) + len(phones[room:]))
        else:
            contact_id, action = match_id, 'updated'
            dropped = _fill_existing(db, match_id, emails, phones, notes, custom_fields)
    except ValueError:
        db.execute('ROLLBACK TO import_row')
        db.execute('RELEASE import_row')
        raise
    db.execute('RELEASE import_row')
    return contact_id, action, dropped


def _importable(custom_fields: list[tuple[str, str]]) -> set[str]:
    """The values within MAX_IMPORTED_LEN, as custom_value_over_cap's `held`."""
    return {fv.strip() for _, fv in custom_fields if len(fv) <= MAX_IMPORTED_LEN}


def _find_import_match(
    db: sqlite3.Connection, email: str | None, name: str,
    phone: str | None = None, last_id: int | None = None,
) -> int | None:
    """The id import_contact merges into: a contact with this email, main or extra
    (case-insensitive) or, for a row with no email, one with this name; else
    None. Of several, one that also has this name, then this phone, then the
    lowest id. A row whose email matches nobody is a new person even when the
    name is taken (CL-0145)."""
    if email:
        same = ("(c.email != '' AND LOWER(c.email) = LOWER(:email) OR c.id IN "
                "(SELECT contact_id FROM contact_extras "
                "WHERE kind = 'email' AND match_key = :email_key))")
    elif name:
        same = 'l.name_key = :name_key'
    else:
        return None
    row = db.execute(
        'SELECT c.id FROM contacts c LEFT JOIN contact_lookup l ON l.contact_id = c.id '
        f'WHERE {same} AND (:last_id IS NULL OR c.id <= :last_id) '
        'ORDER BY l.name_key IS :name_key DESC, c.phone IS :phone DESC, c.id LIMIT 1',
        {'email': email, 'email_key': (email or '').lower(), 'name_key': fold_key(name),
         'phone': phone, 'last_id': last_id},
    ).fetchone()
    return row['id'] if row else None


def last_contact_id(db: sqlite3.Connection) -> int:
    """The newest contact's id, or 0. Ids only go up."""
    return db.execute('SELECT COALESCE(MAX(id), 0) FROM contacts').fetchone()[0]


def _insert_imported(
    db: sqlite3.Connection,
    contact_type: str,
    name: str,
    emails: LabelledValues,
    phones: LabelledValues,
    notes: str | None,
    custom_fields: list[tuple[str, str]],
) -> int:
    """INSERT a new contact from an import row. Runs inside the caller's
    import_transaction. Writes no tags: add_imported_tags does."""
    cursor = db.execute(
        'INSERT INTO contacts (type, name, notes) VALUES (?, ?, ?)',
        [contact_type, name, notes],
    )
    new_id = cursor.lastrowid
    if new_id is None:  # as in create_contact
        raise RuntimeError('INSERT into contacts returned no row id')
    write_values(db, new_id, emails, phones)
    if custom_fields:
        insert_custom_fields(db, new_id, custom_fields)
    sync_lookup(db, new_id, name, _main_phone(db, new_id))  # CL-0066
    _mark_edited(db, new_id)
    return new_id


def _with_room(
    kind: str, own: LabelledValues, new: LabelledValues, region: str,
) -> tuple[list[tuple[str, str]], int]:
    """A contact's own emails or phones, then the new ones it lacks while there is
    room (MAX_EXTRAS), and how many had none. An own value with no label takes the
    new one's."""
    values = _distinct_values(kind, [*own, *new], region)
    room = max(MAX_EXTRAS + 1, len(own))    # Google may have taken it past the limit
    return values[:room], len(values[room:])


def _fill_existing(
    db: sqlite3.Connection,
    match_id: int,
    emails: LabelledValues,
    phones: LabelledValues,
    notes: str | None,
    custom_fields: list[tuple[str, str]],
) -> int:
    """Additively update the matched contact: fill notes only when the existing value
    is blank (never overwrite), and add only the emails and phones (_with_room) and
    the custom-field names it lacks, up to MAX_CUSTOM_FIELDS. Returns how many had
    no room. Runs inside the caller's import_transaction."""
    existing = db.execute(
        'SELECT name, notes FROM contacts WHERE id = ?', [match_id]
    ).fetchone()
    new_notes = notes if notes and not (existing['notes'] or '').strip() else existing['notes']
    region = stored_region(db)
    own_emails, own_phones = (contact_values(db, match_id, kind) for kind in ('email', 'phone'))
    all_emails, lost_emails = _with_room('email', own_emails, emails, region)
    all_phones, lost_phones = _with_room('phone', own_phones, phones, region)
    core_changed = ((all_emails, all_phones, new_notes)
                    != (own_emails, own_phones, existing['notes']))
    # Add only custom-field names the contact doesn't already have
    # (case-insensitive, matching idx_cf_unique).
    existing_names = {
        r['field_name'].lower()
        for r in db.execute(
            'SELECT field_name FROM custom_fields WHERE contact_id = ?', [match_id]
        )
    }
    missing = [(fn, fv) for fn, fv in custom_fields if fn.lower() not in existing_names]
    # A Google-synced contact can already be past the cap: no room, not negative.
    to_add = missing[:max(0, MAX_CUSTOM_FIELDS - len(existing_names))]
    if core_changed or to_add:
        db.execute(
            "UPDATE contacts SET notes=?, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id=?",
            [new_notes, match_id],
        )
        write_values(db, match_id, all_emails, all_phones)
        # CL-0066: this path never changes the name, but it can fill a blank
        # phone, which re-keys the contact for duplicate detection.
        sync_lookup(db, match_id, existing['name'], _main_phone(db, match_id))
    _validate_custom_field_names(to_add, _importable(to_add))
    if to_add:
        insert_custom_fields(db, match_id, to_add)
    # Mark edited only when the import actually changed data -- a pure no-op
    # match must not move edited_at (CL-0033).
    if core_changed or to_add:
        _mark_edited(db, match_id)
    return len(missing) - len(to_add) + lost_emails + lost_phones


def merge_contacts(
    db: sqlite3.Connection,
    survivor_id: int,
    loser_ids: list[int],
    fields: dict,
    custom_fields: list[tuple[str, str]] | None = None,
    tags: list[str] | None = None,
) -> None:
    """Merge `loser_ids` into `survivor_id`: overwrite the survivor with the
    chosen `fields` (whose `emails` and `phones` are LabelledValues) + `custom_fields`
    + `tags`, then move the losers to the trash. One `with db:` block makes it
    atomic (import-merge spec INV-3); `_write_contact` carries the validation (its INV-4)."""
    losers = list(dict.fromkeys(loser_ids))  # de-dupe, preserve order
    if not losers:
        raise ValueError('merge needs at least one other contact')
    if survivor_id in losers:
        raise ValueError('survivor cannot also be a loser')
    ids = [survivor_id, *losers]
    placeholders = ','.join('?' * len(ids))
    with db:
        db.execute('BEGIN IMMEDIATE')   # trash_contacts reads before it writes
        found = {
            r['id']
            for r in db.execute(
                f'SELECT id FROM contacts WHERE id IN ({placeholders})', ids
            )
        }
        missing = [i for i in ids if i not in found]
        if missing:
            raise ValueError(f'contact id(s) not found: {missing}')

        _write_contact(
            db, survivor_id, fields['type'], fields['name'],
            fields.get('emails') or (), fields.get('phones') or (), fields.get('notes'),
            custom_fields, tags, merged_ids=losers,
        )
        # The merged contact is a favourite if any of them was (CL-0336).
        db.execute(
            'INSERT OR IGNORE INTO contact_favourites (contact_id) '
            f'SELECT ? FROM contact_favourites WHERE contact_id IN ({placeholders}) LIMIT 1',
            [survivor_id, *ids])
        # After _write_contact, which lets the survivor take a long value a loser holds.
        trash_contacts(db, losers, 'merged')
        # The survivor's tag write GC'd before the losers were moved, so a
        # loser-only tag the user pruned still had the loser's link then. Sweep
        # again now that the loser links have cascaded away (CL-0037, tags spec INV-3).
        _gc_orphan_tags(db)


def get_import_profile(db: sqlite3.Connection, header_signature: str) -> dict | None:
    """Return a saved CSV column-mapping profile for this header layout, or None.

    ``mapping`` is a list of targets in header order (CL-0097), or the older
    dict keyed by header text from a profile saved before that; see
    routes/import_export.py for how each is applied."""
    row = db.execute(
        'SELECT mapping, default_type FROM import_profiles WHERE header_signature = ?',
        [header_signature],
    ).fetchone()
    if row is None:
        return None
    return {'mapping': json.loads(row['mapping']), 'default_type': row['default_type']}


def save_import_profile(
    db: sqlite3.Connection, header_signature: str, mapping: list[str] | dict,
    default_type: str,
) -> None:
    """Upsert the chosen column mapping for this header layout (CL-0022): one
    target per column, in header order (CL-0097)."""
    with db:
        db.execute(
            'INSERT INTO import_profiles (header_signature, mapping, default_type) '
            'VALUES (?, ?, ?) '
            'ON CONFLICT(header_signature) DO UPDATE SET '
            "mapping=excluded.mapping, default_type=excluded.default_type, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            [header_signature, json.dumps(mapping), default_type],
        )
