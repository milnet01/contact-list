"""A birthday notification when the tray icon starts (CL-0307)."""

from __future__ import annotations

import datetime
from types import SimpleNamespace

import pytest

import models
import settings
import tray

TODAY = datetime.date(2026, 5, 1)


def _born(db, name: str, birthday: str) -> None:
    cid = models.create_contact(db, 'individual', name)
    db.execute('INSERT INTO custom_fields (contact_id, field_name, field_value) '
               "VALUES (?, 'birthday', ?)", [cid, birthday])
    db.commit()


def _set(db, value: str) -> None:
    assert settings.update_settings(db, {'birthday_reminder': value}) == []


def test_it_names_who_and_when(app, db):
    _born(db, 'Ann', '1990-05-01')
    _born(db, 'Bob', '05-02')
    _born(db, 'Cat', '05-04')
    _born(db, 'Dan', '05-20')
    _set(db, '7')
    assert models.birthday_reminder(db, today=TODAY) == (
        'Ann: today\nBob: tomorrow\nCat: in 3 days')


@pytest.mark.parametrize(('value', 'expected'), [
    ('off', None), ('0', 'Ann: today'), ('1', 'Ann: today\nBob: tomorrow')])
def test_the_setting_decides_how_far_ahead(app, db, value, expected):
    _born(db, 'Ann', '05-01')
    _born(db, 'Bob', '05-02')
    _set(db, value)
    assert models.birthday_reminder(db, today=TODAY) == expected


def test_no_birthday_near_means_no_message(app, db):
    _born(db, 'Dan', '05-20')
    assert models.birthday_reminder(db, today=TODAY) is None


def test_a_long_list_is_cut_short(app, db):
    for i in range(7):
        _born(db, f'P{i}', '05-01')
    assert models.birthday_reminder(db, today=TODAY).splitlines() == [
        *(f'P{i}: today' for i in range(5)), 'and 2 more']


def test_an_unknown_choice_is_refused(app, db):
    assert settings.update_settings(db, {'birthday_reminder': '30'})


def test_the_settings_page_offers_it(client):
    page = client.get('/settings').get_data(as_text=True)
    assert 'name="birthday_reminder"' in page


def test_a_long_name_is_cut(app, db):
    for i in range(6):
        _born(db, f'{i}' + 'x' * 199, '05-01')
    message = models.birthday_reminder(db, today=TODAY)
    assert message.splitlines()[0] == '0' + 'x' * 28 + '…: today'
    assert len(message) < 256


@pytest.mark.parametrize(('platform', 'text', 'shown'), [
    ('linux', 'A <b> & C', 'A &lt;b&gt; &amp; C'),
    ('win32', 'A <b> & C', 'A <b> & C'),
    ('win32', 'x' * 254 + '😀', 'x' * 254),      # the emoji takes two of the 255
    ('darwin', 'A <b> & C', 'A <b> & C'),
])
def test_each_system_gets_text_it_can_show(monkeypatch, platform, text, shown):
    """CL-0345."""
    monkeypatch.setattr(tray.sys, 'platform', platform)
    assert tray._notification_text(text) == shown


class _Icon:
    HAS_NOTIFICATION = True

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def notify(self, message: str, title: str) -> None:
        self.shown.append((message, title))


def test_the_tray_shows_the_message():
    icon = _Icon()
    tray._show_reminder(icon, lambda: 'Ann: today')
    assert icon.shown == [('Ann: today', 'Upcoming birthdays')]


def test_nothing_is_shown_without_a_message():
    icon = _Icon()
    tray._show_reminder(icon, lambda: None)
    assert icon.shown == []


def test_a_tray_that_cannot_notify_is_left_alone():
    tray._show_reminder(SimpleNamespace(HAS_NOTIFICATION=False), lambda: 'Ann: today')


def test_a_failed_reminder_does_not_take_the_tray_down():
    def broken() -> str:
        raise OSError('no database')

    tray._show_reminder(_Icon(), broken)
