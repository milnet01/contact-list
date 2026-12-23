"""Birthdays as an iCalendar file (RFC 5545), for calendar apps (CL-0306).

The format escapes text and folds long lines as vCard does, so vcard.py's
helpers do both.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterable, Iterator

from vcard import _escape, _fold


def iter_calendar(birthdays: Iterable[dict]) -> Iterator[str]:
    """Yield a calendar holding one yearly all-day event per birthday, piece by
    piece. Each birthday is a dict with keys id (the contact's), name and date."""
    stamp = datetime.datetime.now(datetime.UTC).strftime('%Y%m%dT%H%M%SZ')
    yield from _lines('BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Contact List//Birthdays//EN')
    for b in birthdays:
        date = b['date']
        rule = 'RRULE:FREQ=YEARLY'
        if (date.month, date.day) == (2, 29):
            # The last day of February: a plain yearly rule skips the years
            # without a 29th, and the Birthdays page shows the 28th then.
            rule += ';BYMONTH=2;BYMONTHDAY=-1'
        summary = _escape(f"{b['name']}'s birthday")
        yield from _lines(
            'BEGIN:VEVENT',
            # The same on every download, so a calendar updates the event it has.
            f'UID:birthday-{b["id"]}@contact-list',
            f'DTSTAMP:{stamp}',
            # isoformat pads a year before 1000; strftime may not.
            f'DTSTART;VALUE=DATE:{date.isoformat().replace("-", "")}',
            rule,
            f'SUMMARY:{summary}',
            'TRANSP:TRANSPARENT',  # a birthday does not make the day busy
            'END:VEVENT',
        )
    yield from _lines('END:VCALENDAR')


def _lines(*lines: str) -> Iterator[str]:
    for line in lines:
        yield _fold(line) + '\r\n'
