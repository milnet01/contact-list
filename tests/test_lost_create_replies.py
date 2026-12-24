"""Google created contacts, but its reply never arrived (CL-0314)."""

from __future__ import annotations

import pytest

import google_sync
import models
from tests.test_two_way_sync import _FakeService, _pending, _run_sync, _set_prev_sync

LONG_AGO = '2020-01-01T00:00:00Z'


class _Lost(Exception):
    """A dropped connection, or an answer with this HTTP status."""

    def __init__(self, status: int | None):
        super().__init__('lost')
        self.status_code, self.content = status, b''


class _LosesReplies(_FakeService):
    status: int | None = None

    def batchCreateContacts(self, body=None):
        call = super().batchCreateContacts(body)
        real = call._fn

        def run():
            real()
            raise _Lost(self.status)
        call._fn = run
        return call


def _lose(app, db, monkeypatch, status=None) -> tuple[int, dict]:
    """Send one contact and lose the reply. Returns its id and Google's copy."""
    cid = models.create_contact(db, 'individual', 'Ann Lee', [('ann@x.com', '')],
                                [('+27 82 123 4567', '')])
    _set_prev_sync(db, LONG_AGO)
    service = _LosesReplies()
    service.status = status
    result = _run_sync(app, db, service, monkeypatch)
    assert (result.created, result.skipped, len(service.created)) == (0, 1, 1)
    copy = {**service.created[0], 'resourceName': 'people/ann', 'etag': 'e'}
    copy['names'] = [{**copy['names'][0], 'displayName': 'Ann Lee', 'givenName': 'Ann'}]
    return cid, copy


def _long_ago(db) -> None:
    """As if the send and the last sync were long past."""
    db.execute('UPDATE creates_sent SET sent_at = ?', [LONG_AGO])
    db.execute("UPDATE contact_edits SET edited_at = '2019-01-01T00:00:00Z'")
    db.commit()


def _seconds_ago(db, seconds: int) -> str:
    return db.execute("SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
                      [f'-{seconds} seconds']).fetchone()[0]


def _listing(*people) -> _FakeService:
    return _FakeService(pull_pages=[{'connections': list(people), 'nextSyncToken': 'T'}])


@pytest.mark.parametrize('status', [None, 503])
def test_googles_copy_is_linked_not_created_again(app, db, monkeypatch, status):
    cid, copy = _lose(app, db, monkeypatch, status)
    _long_ago(db)
    service = _listing(copy)
    result = _run_sync(app, db, service, monkeypatch)
    rows = db.execute('SELECT id, google_id FROM contacts').fetchall()
    assert [tuple(r) for r in rows] == [(cid, 'people/ann')]
    assert service.created == [] and result.skipped == 0


def test_it_waits_until_google_has_had_time_to_list_it(app, db, monkeypatch):
    cid, _copy = _lose(app, db, monkeypatch)
    service = _FakeService()
    result = _run_sync(app, db, service, monkeypatch)
    assert service.created == [] and result.skipped == 1
    _long_ago(db)
    service = _FakeService()
    result = _run_sync(app, db, service, monkeypatch)
    assert len(service.created) == result.created == 1, 'Google never had it'
    assert models.get_contact(db, cid)['google_id'] == 'people/new1'
    assert models.get_creates_sent(db) == {}


def test_a_refused_contact_is_sent_again_at_once(app, db, monkeypatch):
    models.create_contact(db, 'individual', 'Ann Lee')

    class _Refuses(_FakeService):
        def createContact(self, body=None):
            raise RuntimeError('bad contact')     # the fake names it in a refused batch

    assert _run_sync(app, db, _Refuses(), monkeypatch).skipped == 1
    assert _run_sync(app, db, _FakeService(), monkeypatch).created == 1


def test_an_edit_made_since_is_kept_and_sent(app, db, monkeypatch):
    cid, copy = _lose(app, db, monkeypatch)
    _long_ago(db)
    models.update_contact(db, cid, 'individual', 'Ann Smith', [('ann@x.com', '')])
    _run_sync(app, db, _listing(copy), monkeypatch)
    row = models.get_contact(db, cid)
    assert (row['name'], row['google_id']) == ('Ann Smith', 'people/ann')
    assert list(_pending(db)) == [cid]
    # Google made its copy after the edit, which does not make that copy newer.
    copy['metadata'] = {'sources': [{'type': 'CONTACT', 'updateTime': _seconds_ago(db, 60)}]}
    db.execute('UPDATE contact_edits SET edited_at = ?', [_seconds_ago(db, 120)])
    db.commit()
    service = _FakeService(get_responses={'people/ann': copy})
    result = _run_sync(app, db, service, monkeypatch)
    assert (result.updated, models.get_contact(db, cid)['name']) == (1, 'Ann Smith')


def test_another_contact_is_not_taken_for_it(app, db, monkeypatch):
    cid, copy = _lose(app, db, monkeypatch)
    _long_ago(db)
    copy['emailAddresses'] = [{'value': 'other@x.com'}]
    service = _listing(copy)
    _run_sync(app, db, service, monkeypatch)
    assert len(service.created) == 1
    assert db.execute('SELECT COUNT(*) FROM contacts').fetchone()[0] == 2
    assert models.get_contact(db, cid)['google_id'] == 'people/new1'


def test_connecting_keeps_what_was_sent(app, db, monkeypatch):
    """Reconnecting before the next sync must not bring the duplicate back (CL-0301).
    In another account such a row only delays the contact by _GOOGLE_LAG."""
    cid, _copy = _lose(app, db, monkeypatch)
    models.forget_google_account(db)
    assert list(models.get_creates_sent(db)) == [cid]


def test_a_namesake_with_other_notes_is_not_taken_for_it(app, db, monkeypatch):
    """Name alone does not identify a contact with no email or phone."""
    cid = models.create_contact(db, 'individual', 'Ann Lee', notes='from work')
    _set_prev_sync(db, LONG_AGO)
    _run_sync(app, db, _LosesReplies(), monkeypatch)
    _long_ago(db)
    _run_sync(app, db, _listing({
        'resourceName': 'people/other', 'etag': 'e',
        'names': [{'unstructuredName': 'Ann Lee', 'displayName': 'Ann Lee'}],
        'biographies': [{'value': 'from school'}]}), monkeypatch)
    assert models.get_contact(db, cid)['notes'] == 'from work'


@pytest.mark.parametrize('answer', [
    {'status': {'code': 14, 'message': 'unavailable'}}, {'httpStatusCode': 503},
    {'httpStatusCode': 200}])
def test_an_unclear_answer_for_one_contact_is_not_a_refusal(app, db, monkeypatch, answer):
    cid = models.create_contact(db, 'individual', 'Ann Lee')

    class _Unclear(_FakeService):
        def batchCreateContacts(self, body=None):
            call = super().batchCreateContacts(body)
            call._fn = lambda: {'createdPeople': [answer]}
            return call

    _run_sync(app, db, _Unclear(), monkeypatch)
    assert list(models.get_creates_sent(db)) == [cid]


def test_a_lost_half_is_remembered_when_the_other_half_is_refused(app, db, monkeypatch):
    ids = [models.create_contact(db, 'individual', f'New {i}') for i in range(2)]

    class _Splits(_FakeService):
        calls = 0

        def batchCreateContacts(self, body=None):
            call = super().batchCreateContacts(body)

            def run():
                self.calls += 1
                raise _Lost([400, None, 403][self.calls - 1])
            call._fn = run
            return call

    monkeypatch.setattr(google_sync, '_is_write_scope_denied',
                        lambda exc: getattr(exc, 'status_code', None) == 403)
    result = _run_sync(app, db, _Splits(), monkeypatch)
    assert result.error and list(models.get_creates_sent(db)) == ids[:1]


def test_no_edit_or_delete_lands_between_the_read_and_the_note(app, db, monkeypatch):
    models.create_contact(db, 'individual', 'Ann Lee')
    locked: list[bool] = []
    real = models.get_custom_fields

    def reading(conn, contact_id):
        locked.append(conn.in_transaction)
        return real(conn, contact_id)

    monkeypatch.setattr(models, 'get_custom_fields', reading)
    _run_sync(app, db, _FakeService(), monkeypatch)
    assert locked == [True]
