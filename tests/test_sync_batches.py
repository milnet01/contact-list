"""Contacts travel to Google in batches (CL-0221), and one bad contact costs only
itself."""

from __future__ import annotations

import json

import pytest

import google_sync
import models
from tests.test_two_way_sync import (
    _baseline,
    _FakeService,
    _link,
    _make_dirty_edit,
    _pending,
    _person,
    _run_sync,
    _set_prev_sync,
)


def _create(db, count: int) -> list[int]:
    return [models.create_contact(db, 'individual', f'New {i}', [(f'n{i}@x.com', '')])
            for i in range(count)]


def _edited(db, count: int, **fields) -> tuple[list[int], dict]:
    """Linked contacts edited here, and Google's unchanged copies of them."""
    ids, copies = [], {}
    for i in range(count):
        cid = models.create_contact(db, 'individual', f'Old {i}', [(f'o{i}@x.com', '')], **fields)
        name = f'people/o{i}'
        _link(db, cid, name)
        copies[name] = _person(name, '2019-06-01T00:00:00Z', f'Old {i}')
        ids.append(cid)
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    for cid in ids:
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
    return ids, copies


def _links(db) -> dict[str, str | None]:
    return {r['name']: r['google_id'] for r in db.execute('SELECT name, google_id FROM contacts')}


class _ApiError(Exception):
    def __init__(self, status: int, content: bytes = b''):
        super().__init__(status)
        self.status_code, self.content = status, content


class TestCallCount:
    @pytest.mark.parametrize(('count', 'sizes'), [(200, [200]), (201, [200, 1])])
    def test_a_first_sync_creates_in_batches(self, app, db, monkeypatch, count, sizes):
        _create(db, count)
        service = _FakeService()
        result = _run_sync(app, db, service, monkeypatch)
        assert result.created == count
        assert service.batches == [('create', n) for n in sizes]
        assert None not in _links(db).values()

    def test_edits_are_read_and_sent_in_batches(self, app, db, monkeypatch):
        _ids, copies = _edited(db, 201)
        service = _FakeService(get_responses=copies)
        result = _run_sync(app, db, service, monkeypatch)
        assert result.updated == 201
        assert service.batches == [('get', 200), ('update', 200), ('get', 1), ('update', 1)]


class TestOneBadContact:
    @pytest.mark.parametrize('named', [True, False], ids=['named', 'not named'])
    def test_the_other_creates_still_happen(self, app, db, monkeypatch, named):
        _create(db, 5)

        class _Service(_FakeService):
            def createContact(self, body=None):
                if body['names'][0]['unstructuredName'] == 'New 3':
                    raise RuntimeError('bad') if named else _ApiError(400)
                return super().createContact(body)

            def _batch_write(self, method, calls):
                written = len(self.created)
                try:
                    return super()._batch_write(method, calls)
                except _ApiError:
                    del self.created[written:]
                    raise

        service = _Service()
        result = _run_sync(app, db, service, monkeypatch)
        assert (result.created, result.skipped, result.error) == (4, 1, None)
        assert [n for n, g in _links(db).items() if g is None] == ['New 3']
        assert len(service.created) == 4
        if named:   # dropped by name, not searched for
            assert service.batches == [('create', 5), ('create', 4)]

    def test_the_other_edits_still_happen(self, app, db, monkeypatch):
        ids, copies = _edited(db, 5)

        class _Service(_FakeService):
            def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
                if resourceName == 'people/o3':
                    raise RuntimeError('etag mismatch')
                return super().updateContact(resourceName, updatePersonFields, body)

        result = _run_sync(app, db, _Service(get_responses=copies), monkeypatch)
        assert (result.updated, result.skipped) == (4, 1)
        assert list(_pending(db)) == [ids[3]]

    @pytest.mark.parametrize(('status', 'content', 'calls'), [
        (429, b'', google_sync._API_RETRIES + 1),
        (403, b'rateLimitExceeded', google_sync._API_RETRIES + 1),
        # Google may have done it: a repeat could create all five again.
        (503, b'', 1),
        (None, b'', 1),
    ], ids=['rate limit', 'rate limit 403', 'outage', 'lost connection'])
    def test_a_create_is_repeated_whole_and_only_after_a_rate_limit(
            self, app, db, monkeypatch, status, content, calls):
        _create(db, 5)
        monkeypatch.setattr(google_sync.time, 'sleep', lambda seconds: None)

        class _Service(_FakeService):
            def createContact(self, body=None):
                raise _ApiError(status, content)

        service = _Service()
        result = _run_sync(app, db, service, monkeypatch)
        assert result.skipped == 5
        assert service.batches == [('create', 5)] * calls

    def test_a_403_for_one_contact_costs_only_that_contact(self, app, db, monkeypatch):
        ids, copies = _edited(db, 5)

        class _Service(_FakeService):
            def get(self, resourceName=None, personFields=None):
                if resourceName == 'people/o3':
                    raise _ApiError(403, b'The caller does not have permission')
                return super().get(resourceName, personFields)

        result = _run_sync(app, db, _Service(get_responses=copies), monkeypatch)
        assert (result.updated, result.skipped, result.error) == (4, 1, None)
        assert list(_pending(db)) == [ids[3]]

    def test_a_contact_that_cannot_be_prepared_is_skipped(self, app, db, monkeypatch):
        ids = _create(db, 3)
        real = models.get_custom_fields

        def broken(conn, contact_id):
            if contact_id == ids[1]:
                raise ValueError('unreadable')
            return real(conn, contact_id)

        monkeypatch.setattr(models, 'get_custom_fields', broken)
        result = _run_sync(app, db, _FakeService(), monkeypatch)
        assert (result.created, result.skipped, result.error) == (2, 1, None)


class TestLinksGoToTheRightContact:
    def _sync(self, app, db, monkeypatch, change):
        """Sync with `change` applied to Google's list of created contacts."""
        class _Service(_FakeService):
            def createContact(self, body=None):
                call = super().createContact(body)
                name = body['names'][0]['unstructuredName'].replace(' ', '')
                call._fn()
                call._fn = lambda: {'resourceName': f'people/{name}', 'etag': 'e'}
                return call

            def batchCreateContacts(self, body=None):
                call = super().batchCreateContacts(body)
                run = call._fn
                call._fn = lambda: {'createdPeople': change(run()['createdPeople'])}
                return call

        return _run_sync(app, db, _Service(), monkeypatch)

    def test_answers_in_another_order(self, app, db, monkeypatch):
        _create(db, 4)
        assert self._sync(app, db, monkeypatch, lambda a: a[::-1]).created == 4
        assert _links(db) == {f'New {i}': f'people/New{i}' for i in range(4)}

    def test_an_answer_google_reworded(self, app, db, monkeypatch):
        _create(db, 3)

        def reword(answers):
            answers[1]['person']['emailAddresses'] = [{'value': 'N1@x.com'}]
            return answers

        assert self._sync(app, db, monkeypatch, reword).created == 3
        assert _links(db) == {f'New {i}': f'people/New{i}' for i in range(3)}

    def test_two_reworded_answers_in_another_order(self, app, db, monkeypatch):
        _create(db, 3)

        def reword(answers):
            for answer in answers[:2]:
                answer['person']['emailAddresses'] = [{'value': 'changed@x.com'}]
            return answers[::-1]

        assert self._sync(app, db, monkeypatch, reword).created == 3
        assert _links(db) == {f'New {i}': f'people/New{i}' for i in range(3)}

    def test_namesakes_are_told_apart_by_their_notes(self, app, db, monkeypatch):
        for note in ('first', 'second'):
            models.create_contact(db, 'individual', 'John Smith', notes=note)

        def name_by_note(answers):
            for answer in answers:
                note = answer['person']['biographies'][0]['value']
                answer['person']['resourceName'] = f'people/{note}'
            return answers[::-1]

        assert self._sync(app, db, monkeypatch, name_by_note).created == 2
        rows = db.execute('SELECT notes, google_id FROM contacts').fetchall()
        assert {r['notes']: r['google_id'] for r in rows} == {
            'first': 'people/first', 'second': 'people/second'}

    def test_an_unknown_answer_links_nobody(self, app, db, monkeypatch):
        """Two contacts unaccounted for and one unrecognised answer: no guess."""
        _create(db, 3)

        def lose_one(answers):
            answers[1]['person']['names'] = [{'unstructuredName': 'Someone'}]
            return answers[:2]

        result = self._sync(app, db, monkeypatch, lose_one)
        assert (result.created, result.skipped) == (1, 2)
        assert _links(db) == {'New 0': 'people/New0', 'New 1': None, 'New 2': None}


def test_contacts_writing_different_fields_do_not_share_a_call(app, db, monkeypatch):
    """A shared call would clear the notes of the contact that has none here."""
    _ids, copies = _edited(db, 2)
    models.update_contact(db, _ids[0], 'individual', 'Old 0', [('o0@x.com', '')], notes='hello')
    _make_dirty_edit(db, _ids[0], '2021-01-01T00:00:00Z')
    service = _FakeService(get_responses=copies)
    assert _run_sync(app, db, service, monkeypatch).updated == 2
    for _name, mask, body in service.updated:
        assert set(mask.split(',')) == set(body) - {'etag', 'metadata'}
    assert len({mask for _name, mask, _body in service.updated}) == 2


def test_a_scope_lost_between_batches_keeps_what_was_done(app, db, monkeypatch):
    _ids, copies = _edited(db, 201)

    class _Service(_FakeService):
        def getBatchGet(self, **kwargs):
            if self.batches:
                raise _ApiError(403, b'insufficientPermissions')
            return super().getBatchGet(**kwargs)

    service = _Service(get_responses=copies)
    result = _run_sync(app, db, service, monkeypatch)
    assert result.error == google_sync._SCOPE_DENIED_MESSAGE
    assert result.updated == 200
    sent = {name for name, _mask, _body in service.updated}
    left = {models.get_contact(db, cid)['google_id'] for cid in _pending(db)}
    assert len(left) == 1 and left == set(copies) - sent
    assert _baseline(db) > '2020-01-01T00:00:00Z'


def test_the_requests_fit_googles_own_api_description(app, db, monkeypatch):
    """Runs the real client library, offline, on the API description it ships."""
    from googleapiclient.discovery import build
    from googleapiclient.http import HttpMockSequence

    _ids, _copies = _edited(db, 1)
    _create(db, 1)
    copy = _person('people/o0', '2019-06-01T00:00:00Z', 'Old 0')
    http = HttpMockSequence([({'status': '200'}, json.dumps(reply)) for reply in (
        {'connections': [], 'nextSyncToken': 'T'},
        {'createdPeople': [{'person': {'resourceName': 'people/n', 'etag': 'e'}}]},
        {'responses': [{'requestedResourceName': 'people/o0', 'person': copy}]},
        {'updateResult': {'people/o0': {'person': copy}}},
    )])
    service = build('people', 'v1', http=http, static_discovery=True)
    result = _run_sync(app, db, service, monkeypatch)
    assert (result.created, result.updated, result.skipped, result.error) == (1, 1, 0, None)
    paths = [uri.split('?')[0].rsplit('/', 1)[1] for uri, *_rest in http.request_sequence]
    assert paths == ['connections', 'people:batchCreateContacts', 'people:batchGet',
                     'people:batchUpdateContacts']
    create, update = (json.loads(http.request_sequence[i][2]) for i in (1, 3))
    assert set(create) == {'contacts', 'readMask'}
    assert update['contacts']['people/o0']['etag'] == 'e'
