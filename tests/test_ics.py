"""Tests for the birthday calendar file (CL-0306)."""

from __future__ import annotations

import datetime

import pytest

import ics
import models
from db import get_db


def _lines(*birthdays: tuple[str, datetime.date]) -> list[str]:
    people = [{'id': i, 'name': name, 'date': date}
              for i, (name, date) in enumerate(birthdays, start=1)]
    text = ''.join(ics.iter_calendar(people))
    return text.replace('\r\n ', '').split('\r\n')


class TestCalendar:
    def test_a_birthday_is_a_yearly_all_day_event(self):
        lines = _lines(('Alice', datetime.date(1990, 5, 1)))
        assert lines[:2] == ['BEGIN:VCALENDAR', 'VERSION:2.0']
        assert lines[-2:] == ['END:VCALENDAR', '']
        for line in ('UID:birthday-1@contact-list', 'DTSTART;VALUE=DATE:19900501',
                     'RRULE:FREQ=YEARLY', "SUMMARY:Alice's birthday"):
            assert lines.count(line) == 1

    def test_29_february_comes_every_year(self):
        # A plain yearly rule skips the years without the day; the Birthdays page
        # shows 28 February then, so the calendar does too.
        lines = _lines(('Leap', datetime.date(1992, 2, 29)))
        assert 'RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=-1' in lines

    def test_a_hostile_name_stays_inside_the_summary(self):
        lines = _lines(('x\r\nEND:VEVENT\rBEGIN:VEVENT; a, \\b', datetime.date(1990, 5, 1)))
        assert lines.count('BEGIN:VEVENT') == lines.count('END:VEVENT') == 1
        assert "SUMMARY:x\\nEND:VEVENT\\nBEGIN:VEVENT\\; a\\, \\\\b's birthday" in lines

    def test_long_lines_are_folded(self):
        text = ''.join(ics.iter_calendar(
            [{'id': 1, 'name': 'é' * 100, 'date': datetime.date(1990, 5, 1)}]))
        assert max(len(line.encode()) for line in text.split('\r\n')) <= 75


@pytest.mark.parametrize(('stored', 'expected'), [
    ('1990-05-01', datetime.date(1990, 5, 1)),
    ('05-01', datetime.date(1972, 5, 1)),
    ('02-29', datetime.date(1972, 2, 29)),
    # The Birthdays page shows these two, so the calendar does too.
    ('1990-02-29', datetime.date(1972, 2, 29)),
    ('0000-05-01', datetime.date(1972, 5, 1)),
    ('13-40', None),
    ('sometime in May', None),
])
def test_first_date_of_a_stored_birthday(db, stored, expected):
    models.create_contact(db, 'individual', 'Alice', custom_fields=[('Birthday', stored)])
    assert [b['date'] for b in models.export_birthdays(db)] == ([expected] if expected else [])


def test_the_birthdays_page_offers_the_file(client, app):
    with app.app_context():
        models.create_contact(get_db(), 'individual', 'Alice',
                              custom_fields=[('birthday', '1990-05-01')])
    assert 'href="/contacts/birthdays.ics"' in \
        client.get('/contacts/birthdays?days=1').get_data(as_text=True)
    resp = client.get('/contacts/birthdays.ics')
    assert resp.mimetype == 'text/calendar'
    assert resp.headers['Content-Disposition'] == 'attachment; filename=birthdays.ics'
    assert b"SUMMARY:Alice's birthday" in resp.data
