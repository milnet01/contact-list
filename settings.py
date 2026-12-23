from __future__ import annotations

import functools
import sqlite3
import zoneinfo
from collections.abc import Callable

from phonenumbers import SUPPORTED_REGIONS

from config import VALID_CONTACT_TYPES, Config

# Format-key -> strftime pattern. Keys are the stored values; patterns are
# applied in friendly_date. 'dmy_hm' is the default (matches the historical
# hardcoded format).
DATE_FORMATS: dict[str, str] = {
    'dmy_hm': '%d %b %Y, %H:%M',
    'mdy_hm': '%b %d %Y, %I:%M %p',
    'iso': '%Y-%m-%d %H:%M',
    'dmy': '%d %b %Y',
    'mdy': '%m/%d/%Y',
}

# The day-and-month part of each DATE_FORMATS entry, for a date with no year or
# time: the birthdays page (CL-0079). Keyed identically, so a new date format
# needs a row here too.
DAY_MONTH_FORMATS: dict[str, str] = {
    'dmy_hm': '%d %b',
    'mdy_hm': '%b %d',
    'iso': '%m-%d',
    'dmy': '%d %b',
    'mdy': '%m/%d',
}

# Theme choices in UI display order: auto, light, dark, then the rest.
# This is the single source of truth — both the validator set below and
# routes/settings.py's <select> options derive from it.
THEMES: tuple[str, ...] = ('', 'light', 'dark', 'nord', 'solarized', 'dracula', 'rose', 'contrast')

SETTINGS_DEFAULTS: dict[str, str] = {
    'timezone': 'UTC',
    'date_format': 'dmy_hm',
    'theme': '',
    'density': 'comfortable',
    'view': 'list',
    'phone_region': 'ZA',
    'per_page': '50',
    'sort': 'name',
    'sort_dir': 'asc',
    'default_type': 'individual',
    'birthday_reminder': '1',
}

# The other enum-like choices: stored value -> label, in the order the
# Settings page lists them. The validator sets below and the page's <select>
# options both derive from these (CL-0109). models.SORT_COLUMNS maps each
# SORTS key to its column, and a test holds the two key sets equal.
DENSITIES: dict[str, str] = {'comfortable': 'Comfortable', 'compact': 'Compact'}
VIEWS: dict[str, str] = {'list': 'List', 'card': 'Card'}
SORTS: dict[str, str] = {
    'name': 'name', 'type': 'type', 'created': 'created', 'updated': 'updated',
}
SORT_DIRS: dict[str, str] = {'asc': 'Ascending', 'desc': 'Descending'}
# How many days ahead the tray names a birthday at start, or 'off' (CL-0307).
BIRTHDAY_REMINDERS: dict[str, str] = {
    'off': 'Off', '0': 'On the day', '1': 'From the day before',
    '3': 'From 3 days before', '7': 'From a week before',
}

# Allowed-value sets for the enum-like keys.
_ALLOWED: dict[str, set[str]] = {
    'theme': set(THEMES),
    'density': set(DENSITIES),
    'view': set(VIEWS),
    'sort': set(SORTS),
    'sort_dir': set(SORT_DIRS),
    'default_type': set(VALID_CONTACT_TYPES),
    'birthday_reminder': set(BIRTHDAY_REMINDERS),
}


def _valid_per_page(value: str) -> bool:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return False
    return 1 <= n <= Config.MAX_CONTACTS_PER_PAGE


@functools.cache
def timezones() -> tuple[str, ...]:
    """Every IANA zone name, sorted. Cached because the walk of the zone
    database costs about 12 ms, and the Settings page paid it on every render
    and again for every submitted timezone (CL-0079)."""
    return tuple(sorted(zoneinfo.available_timezones()))


def _valid_timezone(value: str) -> bool:
    return value in timezones()


SETTINGS_VALIDATORS: dict[str, Callable[[str], bool]] = {
    'timezone': _valid_timezone,
    'date_format': lambda v: v in DATE_FORMATS,
    'phone_region': lambda v: v in SUPPORTED_REGIONS,
    'per_page': _valid_per_page,
    'theme': lambda v: v in _ALLOWED['theme'],
    'density': lambda v: v in _ALLOWED['density'],
    'view': lambda v: v in _ALLOWED['view'],
    'sort': lambda v: v in _ALLOWED['sort'],
    'sort_dir': lambda v: v in _ALLOWED['sort_dir'],
    'default_type': lambda v: v in _ALLOWED['default_type'],
    'birthday_reminder': lambda v: v in _ALLOWED['birthday_reminder'],
}


def get_settings(db: sqlite3.Connection) -> dict[str, str]:
    """Return SETTINGS_DEFAULTS overlaid with stored rows (unknown keys ignored)."""
    result = dict(SETTINGS_DEFAULTS)
    for row in db.execute('SELECT key, value FROM settings').fetchall():
        if row['key'] in SETTINGS_DEFAULTS:
            result[row['key']] = row['value']
    return result


def stored_region(db: sqlite3.Connection) -> str:
    """The phone region the stored phone keys are derived under."""
    row = db.execute("SELECT value FROM settings WHERE key = 'phone_region'").fetchone()
    return row['value'] if row else SETTINGS_DEFAULTS['phone_region']


def update_settings(db: sqlite3.Connection, updates: dict[str, str]) -> list[str]:
    """Validate and upsert. Returns human-readable errors; writes nothing on
    any error (all-or-nothing)."""
    errors: list[str] = []
    for key, value in updates.items():
        validator = SETTINGS_VALIDATORS.get(key)
        if validator is None:
            errors.append(f'Unknown setting: {key}')
        elif not validator(value):
            errors.append(f'Invalid value for {key}: {value!r}')
    if errors:
        return errors

    # One transaction, holding the write lock from the first read, so no contact
    # can be saved under the old region in between (CL-0168).
    with db:
        db.execute('BEGIN IMMEDIATE')
        # CL-0066: contact_lookup.phone_key holds each contact's E.164 form, and
        # that form is derived under the phone region -- so changing the region
        # invalidates every stored key. Read the old value before the upsert
        # overwrites it, so the rebuild runs on a real change and not on a re-save.
        old_region: str | None = None
        if 'phone_region' in updates:
            old_region = stored_region(db)

        for key, value in updates.items():
            db.execute(
                'INSERT INTO settings (key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                (key, value),
            )

        if old_region is not None and old_region != updates['phone_region']:
            # Imported here rather than at module scope: models imports this module
            # for stored_region, so a top-level import would be circular.
            # Doing it here rather than in the route means every caller of
            # update_settings gets the rebuild, not just the settings form.
            import models

            models.rebuild_phone_keys(db, updates['phone_region'])

    return []
