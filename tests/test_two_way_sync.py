"""Two-way Google sync — push phase (CL-0033).

Mocks the Google People API client at the external boundary (DESIGN.md §11),
following the _FakeService/monkeypatch pattern in test_hardening.py.
"""

from __future__ import annotations

import json
from typing import ClassVar

import pytest

import google_sync
import models
from routes.sync import _summary_parts


class _Exec:
    def __init__(self, fn, retries_seen=None):
        self._fn = fn
        self._retries_seen = retries_seen

    def execute(self, num_retries=0):
        if self._retries_seen is not None:
            self._retries_seen.append(num_retries)
        return self._fn()


# The body the People API sends when the token lacks the write scope.
_SCOPE_DENIED_BODY = (
    b'{"error": {"code": 403, "message": "Request had insufficient '
    b'authentication scopes.", "errors": [{"message": "Insufficient Permission", '
    b'"domain": "global", "reason": "insufficientPermissions"}], '
    b'"status": "PERMISSION_DENIED", "details": [{"@type": '
    b'"type.googleapis.com/google.rpc.ErrorInfo", '
    b'"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}]}}')


class _BatchRefused(Exception):
    """The 400 Google answers a whole batch with, naming the contacts at fault."""
    status_code = 400

    def __init__(self, contact_errors):
        self.content = json.dumps(
            {'error': {'code': 400, 'details': [{'contactErrors': contact_errors}]}})


class _FakeService:
    """One object standing in for the People API client. people()/connections()
    return self. The app calls only the batch methods; each runs the matching
    one-contact method per contact, so a test overrides that to fail or watch
    one contact. As at Google, one contact's failure refuses a whole write
    batch, naming it, and nothing is written. A read returns `metadata` only when
    asked for it, and an update must send `metadata.sources` back (CL-0318)."""

    def __init__(self, pull_pages=None, get_responses=None):
        self.pull_pages = pull_pages or [{'connections': [], 'nextSyncToken': 'TOK'}]
        self.get_responses = get_responses or {}
        self.created: list = []
        self.updated: list = []
        self.deleted: list = []
        self.retries_seen: list = []  # num_retries of every execute() (CL-0070)
        self.got: list = []  # resourceNames passed to get()
        self.batches: list = []  # (method, size) of every batch call
        self._page = 0

    def people(self):
        return self

    def connections(self):
        return self

    def list(self, **kwargs):
        def run():
            page = self.pull_pages[min(self._page, len(self.pull_pages) - 1)]
            self._page += 1
            return page
        return _Exec(run, self.retries_seen)

    def createContact(self, body=None):
        def run():
            self.created.append(body)
            n = len(self.created)
            return {'resourceName': f'people/new{n}', 'etag': f'etag-new{n}'}
        return _Exec(run, self.retries_seen)

    def get(self, resourceName=None, personFields=None):
        def run():
            self.got.append(resourceName)
            person = self.get_responses.get(
                resourceName, {'resourceName': resourceName, 'etag': 'g-etag'})
            if 'metadata' not in personFields.split(','):
                person = {k: v for k, v in person.items() if k != 'metadata'}
            return person
        return _Exec(run, self.retries_seen)

    def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
        def run():
            if not body.get('metadata', {}).get('sources'):
                raise RuntimeError('person.metadata.sources is not specified')
            self.updated.append((resourceName, updatePersonFields, body))
            return {'resourceName': resourceName, 'etag': 'etag-upd'}
        return _Exec(run, self.retries_seen)

    def _batch_write(self, method, calls):
        """Run {key: call} as one batch; returns {key: reply}."""
        self.batches.append((method, len(calls)))
        assert len(calls) <= 200, 'Google refuses a larger batch'
        written = len(self.created), len(self.updated)
        replies, errors = {}, {}
        for key, call in calls.items():
            try:
                replies[key] = call()._fn()
            except RuntimeError as exc:     # this contact's fault; others fail the call
                errors[key] = {'code': 3, 'message': str(exc)}
        if errors:
            del self.created[written[0]:], self.updated[written[1]:]
            raise _BatchRefused(errors)
        return replies

    def batchCreateContacts(self, body=None):
        def run():
            people = [c['contactPerson'] for c in body['contacts']]
            replies = self._batch_write('create', {
                str(i): lambda p=p: self.createContact(body=p)
                for i, p in enumerate(people)})
            return {'createdPeople': [
                {'person': {**p, **replies[str(i)]}} for i, p in enumerate(people)]}
        return _Exec(run, self.retries_seen)

    def getBatchGet(self, resourceNames=None, personFields=None):
        def run():
            self.batches.append(('get', len(resourceNames)))
            assert len(resourceNames) <= 200, 'Google refuses a larger batch'
            responses = []
            for name in resourceNames:
                answer = {'requestedResourceName': name}
                try:
                    answer['person'] = self.get(
                        resourceName=name, personFields=personFields)._fn()
                except Exception as exc:
                    if getattr(exc, 'status_code', None) != 404:
                        raise
                    answer['status'] = {'code': 5, 'message': 'not found'}
                responses.append(answer)
            return {'responses': responses}
        return _Exec(run, self.retries_seen)

    def batchUpdateContacts(self, body=None):
        def run():
            replies = self._batch_write('update', {
                name: lambda name=name, p=p: self.updateContact(
                    resourceName=name, updatePersonFields=body['updateMask'], body=p)
                for name, p in body['contacts'].items()})
            return {'updateResult': {n: {'person': r} for n, r in replies.items()}}
        return _Exec(run, self.retries_seen)

    def deleteContact(self, resourceName=None):
        def run():
            self.deleted.append(resourceName)
            return {}
        return _Exec(run)


def _run_sync(app, db, service, monkeypatch, region='US'):
    monkeypatch.setattr(google_sync, '_load_credentials', lambda config: object())
    import googleapiclient.discovery
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    with app.app_context():
        return google_sync.sync_contacts(app.config, db, region)


def _set_prev_sync(db, ts):
    db.execute(
        'INSERT INTO sync_state (id, sync_token, last_synced_at) VALUES (1, NULL, ?) '
        'ON CONFLICT(id) DO UPDATE SET last_synced_at = excluded.last_synced_at',
        [ts])
    db.commit()


def _assert_baseline_advanced(db, before='2020-01-01T00:00:00Z'):
    """last_synced_at moved past `before`. A plain != would accept NULL, which
    empties the next sync's dirty set."""
    after = _baseline(db)
    assert after is not None, 'the sync wiped last_synced_at'
    assert after > before


def _link(db, cid, google_id, etag='old-etag'):
    db.execute('UPDATE contacts SET google_id=?, etag=? WHERE id=?',
               [google_id, etag, cid])
    db.commit()


def delete_for_good(db, cid):
    """Delete a contact and empty the trash, which would also keep a sync from
    adding it back (CL-0300)."""
    models.delete_contact(db, cid)
    models.empty_trash(db)


def _make_dirty_edit(db, cid, when='2099-01-01T00:00:00Z'):
    """Force edited_at to a value after prev_sync so the contact is dirty."""
    db.execute("UPDATE contact_edits SET edited_at=? WHERE contact_id=?", [when, cid])
    db.commit()


class TestPushCreate:
    def test_local_only_contact_is_created_on_google(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'New Nancy', [('nancy@x.com', '')])
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        service = _FakeService()
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is None
        assert result.created == 1
        assert len(service.created) == 1
        # google_id + etag persisted so a re-run won't re-create it.
        row = db.execute('SELECT google_id, etag FROM contacts WHERE id=?', [cid]).fetchone()
        assert row['google_id'] == 'people/new1'
        assert row['etag'] == 'etag-new1'

    def test_second_sync_does_not_recreate(self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'New Nancy')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _run_sync(app, db, _FakeService(), monkeypatch)
        service2 = _FakeService()
        result = _run_sync(app, db, service2, monkeypatch)
        assert result.created == 0
        assert service2.created == []


class TestRateLimitRetries:
    """CL-0070: every People API call asks the client library to retry, so a
    429 during the one-time bulk create backs off instead of skipping contacts."""

    def test_every_api_call_requests_retries(self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'New Nancy')
        cid = models.create_contact(db, 'individual', 'Linked Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        service = _FakeService(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'fresh-etag',
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert (result.created, result.updated) == (1, 1)
        # The list, and the batch create, get and update: all four call sites.
        assert len(service.retries_seen) == 4
        # The create retries in _execute_create, not in the library (CL-0221).
        assert sorted(service.retries_seen) == [0] + [google_sync._API_RETRIES] * 3
        assert google_sync._API_RETRIES > 0

    @pytest.mark.parametrize(('body', 'lost'), [
        (b'{"error": {"errors": [{"reason": "rateLimitExceeded"}]}}', False),
        # CL-0117: a daily quota refusal is not a lost write scope.
        (b'{"error": {"code": 403, "status": "PERMISSION_DENIED", "errors": '
         b'[{"reason": "dailyLimitExceeded"}]}}', False),
        # CL-0117: a read refused for another reason (no scope reason given).
        (b'{"error": {"code": 403, "message": "The caller does not have '
         b'permission", "status": "PERMISSION_DENIED"}}', False),
        (_SCOPE_DENIED_BODY, True),
    ])
    def test_only_a_403_that_names_the_scope_is_lost_scope(self, body, lost):
        class _Resp:
            status = 403

        class _Err(Exception):
            resp = _Resp()
            content = body

        assert google_sync._is_write_scope_denied(_Err()) is lost


class TestTombstoneForAnEditedContact:
    """CL-0070, INV-9: a delete tombstone is checked before the deferral."""

    _TOMBSTONE: ClassVar[dict] = {'connections': [{'resourceName': 'people/lee',
                                   'metadata': {'deleted': True}}],
                  'nextSyncToken': 'TOK'}

    def _sync_an_edited_contact(self, app, db, monkeypatch):
        """Returns (the contact's row after the sync, the service, the result)."""
        cid = models.create_contact(db, 'individual', 'Linked Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        service = _FakeService(pull_pages=[self._TOMBSTONE])
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is None
        row = db.execute('SELECT name, email, google_id, etag FROM contacts '
                         'WHERE id=?', [cid]).fetchone()
        assert row is not None, 'the locally-edited contact was deleted'
        return row, service, result

    def test_edited_contact_is_kept(self, app, db, monkeypatch):
        row, _service, _result = self._sync_an_edited_contact(app, db, monkeypatch)
        assert (row['name'], row['email']) == ('Linked Lee', 'lee@x.com')

    def test_edited_contact_is_recreated_on_google_in_the_same_run(
            self, app, db, monkeypatch):
        row, service, result = self._sync_an_edited_contact(app, db, monkeypatch)
        assert result.created == 1 and len(service.created) == 1
        assert (row['google_id'], row['etag']) == ('people/new1', 'etag-new1')
        # Never updated at its old address.
        assert service.updated == [] and 'people/lee' not in service.got

    def test_unedited_contact_is_still_deleted(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Linked Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _make_dirty_edit(db, cid, when='2019-01-01T00:00:00Z')  # before that sync: not dirty
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        service = _FakeService(pull_pages=[self._TOMBSTONE])
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is None
        assert db.execute('SELECT 1 FROM contacts WHERE id=?', [cid]).fetchone() is None
        assert service.created == []


class TestPushUpdate:
    def test_edited_linked_contact_is_updated(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Linked Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        # Google unchanged since prev_sync (updateTime BEFORE prev_sync) -> no
        # conflict, plain push.
        service = _FakeService(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'fresh-etag',
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert result.updated == 1
        assert len(service.updated) == 1
        res_name, _fields, body = service.updated[0]
        assert res_name == 'people/lee'
        assert body['etag'] == 'fresh-etag'  # carries the fresh get etag

    def test_multi_value_phone_preserved(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Multi Mo', phones=[('+1 202-555-0100', '')])
        _link(db, cid, 'people/mo')
        models.update_contact(db, cid, 'individual', 'Multi Mo', phones=[('+1 202-555-0111', '')])
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        # Google contact has TWO phones; our edit must keep the one not here.
        service = _FakeService(get_responses={'people/mo': {
            'resourceName': 'people/mo', 'etag': 'e',
            'phoneNumbers': [{'value': 'KEEP'}, {'value': '(202) 555-0100'}],
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2020-06-01T00:00:00Z'}]},
        }})
        _run_sync(app, db, service, monkeypatch)
        _res, _fields, body = service.updated[0]
        values = [p['value'] for p in body['phoneNumbers']]
        assert values == ['KEEP', '+1 202-555-0111']     # ours in the old one's place (INV-2)


class TestConflictLWW:
    def _setup(self, db, google_update_time, local_edit_time):
        cid = models.create_contact(db, 'individual', 'Connie', [('connie@x.com', '')])
        _link(db, cid, 'people/connie')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, local_edit_time)
        service = _FakeService(get_responses={'people/connie': {
            'resourceName': 'people/connie', 'etag': 'e',
            'names': [{'displayName': 'Google Connie'}],
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': google_update_time}]},
        }})
        return cid, service

    def test_google_newer_wins(self, app, db, monkeypatch):
        # Google edited 2021, local edited 2020-06 -> both changed since prev_sync
        # (2020-01), Google newer -> apply Google locally, no updateContact.
        cid, service = self._setup(db, '2021-01-01T00:00:00Z', '2020-06-01T00:00:00Z')
        result = _run_sync(app, db, service, monkeypatch)
        assert result.conflicts_google == 1
        assert service.updated == []
        name = db.execute('SELECT name FROM contacts WHERE id=?', [cid]).fetchone()['name']
        assert name == 'Google Connie'  # local overwritten with Google's newer copy

    def test_local_newer_wins(self, app, db, monkeypatch):
        # Google edited 2020-06, local edited 2021 -> local newer -> push.
        _cid, service = self._setup(db, '2020-06-01T00:00:00Z', '2021-01-01T00:00:00Z')
        result = _run_sync(app, db, service, monkeypatch)
        assert result.conflicts_local == 1
        assert len(service.updated) == 1

    def test_fractional_seconds_do_not_misorder(self, app, db, monkeypatch):
        # Google time has fractional seconds and is clearly newer than local.
        _cid, service = self._setup(db, '2021-01-01T00:00:00.500000Z', '2020-06-01T00:00:00Z')
        result = _run_sync(app, db, service, monkeypatch)
        assert result.conflicts_google == 1


class TestUpdateMetadata:
    """CL-0318: the edit time is asked for, and the contact source goes back."""

    def test_an_edit_reaches_google(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Linked Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        contact_source = {'type': 'CONTACT', 'id': 'c1', 'etag': 's-etag',
                          'updateTime': '2019-06-01T00:00:00Z'}
        service = _FakeService(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'fresh-etag',
            'metadata': {'sources': [{'type': 'PROFILE', 'id': 'p1'}, contact_source]},
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert (result.updated, result.push_no_time, result.skipped) == (1, 0, 0)
        [(_name, fields, body)] = service.updated
        assert body['metadata'] == {'sources': [contact_source]}
        assert 'metadata' not in fields.split(',')  # Google refuses it there


class TestMissingUpdateTime:
    def test_absent_update_time_counts_and_does_not_push(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Timeless Tom', [('tom@x.com', '')])
        _link(db, cid, 'people/tom')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        service = _FakeService(get_responses={'people/tom': {
            'resourceName': 'people/tom', 'etag': 'e',
            'metadata': {'sources': [{'type': 'CONTACT'}]},  # no updateTime
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert result.push_no_time == 1
        assert service.updated == []


class TestNoDeletions:
    def test_delete_is_never_called(self, app, db, monkeypatch):
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        # Deleted here, still on Google: its echo tells the sync which one it was.
        gil = models.create_contact(db, 'individual', 'Gone Gil')
        _link(db, gil, 'people/gil')
        models.record_push_echo(db, 'people/gil')
        db.commit()
        delete_for_good(db, gil)
        # Deleted on Google, kept here because its edit is still pending.
        ken = models.create_contact(db, 'individual', 'Keep Ken')
        _link(db, ken, 'people/ken')
        models.mark_sync_pending(db, ken, '2020-01-01T00:00:00Z')
        db.commit()
        service = _FakeService(pull_pages=[{'connections': [
            _person('people/gil', None, 'Gone Gil'),
            {'resourceName': 'people/ken', 'metadata': {'deleted': True}},
        ], 'nextSyncToken': 'TOK'}])
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is None
        assert service.deleted == []
        # Both cases were really met: Gil stayed gone, Ken went back to Google.
        assert [r['name'] for r in db.execute('SELECT name FROM contacts')] == ['Keep Ken']
        assert result.created == 1


class TestFinalise:
    def test_last_synced_advances_without_new_token(self, app, db, monkeypatch):
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        # A pull page with NO nextSyncToken must still advance last_synced_at.
        service = _FakeService(pull_pages=[{'connections': []}])
        _run_sync(app, db, service, monkeypatch)
        _assert_baseline_advanced(db)


class TestNoBaseline:
    """CL-0327: linked contacts and no last sync, as after a first sync that
    stopped part-way. The newer of the two edits is kept."""

    @pytest.mark.parametrize(('edited', 'name'), [
        ('2025-01-01T00:00:00Z', 'Edited here'), ('2015-01-01T00:00:00Z', 'From Google'),
    ])
    def test_the_newer_edit_wins(self, app, db, monkeypatch, edited, name):
        linked = models.create_contact(db, 'individual', 'Edited here')
        _link(db, linked, 'people/pre')
        _make_dirty_edit(db, linked, edited)
        models.create_contact(db, 'individual', 'Fresh Local')
        person = _person('people/pre', '2020-01-01T00:00:00Z', 'From Google')
        service = _FakeService(
            pull_pages=[{'connections': [person], 'nextSyncToken': 'T'}],
            get_responses={'people/pre': person})
        result = _run_sync(app, db, service, monkeypatch)
        assert models.get_contact(db, linked)['name'] == name
        assert len(service.updated) == (name == 'Edited here')
        assert result.created == 1  # only the local-only contact


class TestDirtyDefer:
    def test_pull_does_not_overwrite_a_dirty_local_edit(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Local Name', [('x@x.com', '')])
        _link(db, cid, 'people/dd')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        # The delta pull returns this same contact with a DIFFERENT Google name;
        # because it is locally dirty it must be DEFERRED (not overwritten), so the
        # push still sees the local name. Google changed 2020-06 (< local 2021) ->
        # local wins.
        pull = [{'connections': [{
            'resourceName': 'people/dd',
            'names': [{'displayName': 'Google Name'}],
        }], 'nextSyncToken': 'TOK'}]
        service = _FakeService(pull_pages=pull, get_responses={'people/dd': {
            'resourceName': 'people/dd', 'etag': 'e',
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2020-06-01T00:00:00Z'}]},
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert result.conflicts_local == 1
        _res, _fields, body = service.updated[0]
        assert body['names'][0]['unstructuredName'] == 'Local Name'


class TestExpiredSyncTokenSelfHeal:
    """An expired sync token clears ONLY sync_token, preserving last_synced_at.

    Why this exists: the self-heal path used to `DELETE FROM sync_state WHERE id
    = 1`, wiping last_synced_at along with the token. If the restarted full pull
    then failed on a later page, Step 3 (which advances last_synced_at) never
    ran, last_synced_at stayed NULL, and the next sync computed an EMPTY dirty
    set -- silently disabling the pull's deferral and letting Google overwrite
    unpushed local edits. The retry is made to fail here too, so Step 3 never
    runs and the only source of last_synced_at's value is whatever survived the
    self-heal -- proving it was preserved rather than merely re-set later.
    """

    class _ExpiredThenBrokenService:
        """list() raises the expired-sync-token error when called with a
        syncToken; the retry (no syncToken) raises a plain failure, so the sync
        never reaches Step 3."""

        def __init__(self):
            self.calls: list[dict] = []

        def people(self):
            return self

        def connections(self):
            return self

        def list(self, **kwargs):
            self.calls.append(kwargs)

            def run():
                if 'syncToken' in kwargs:
                    from googleapiclient.errors import HttpError

                    class _Resp:
                        status = 400
                        reason = 'Bad Request'

                    raise HttpError(
                        _Resp(),
                        b'{"error": {"status": "INVALID_ARGUMENT", "message": '
                        b'"Sync token is expired. Retry with an empty token. '
                        b'Reason: EXPIRED_SYNC_TOKEN"}}',
                    )
                raise RuntimeError('network died mid-resync')
            return _Exec(run)

    def test_last_synced_at_survives_a_self_heal_whose_retry_then_fails(
        self, app, db, monkeypatch
    ):
        db.execute(
            'INSERT INTO sync_state (id, sync_token, last_synced_at) '
            "VALUES (1, 'STALE-TOKEN', '2020-01-01T00:00:00Z')"
        )
        db.commit()
        service = self._ExpiredThenBrokenService()
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is not None  # the retry's RuntimeError surfaced
        # The retry was made with no syncToken (a clean full resync).
        assert 'syncToken' not in service.calls[-1]
        row = db.execute(
            'SELECT sync_token, last_synced_at FROM sync_state WHERE id = 1'
        ).fetchone()
        assert row['sync_token'] is None            # cleared by the self-heal
        assert row['last_synced_at'] == '2020-01-01T00:00:00Z'  # preserved, not wiped


class TestFieldClear:
    """CL-0064 / INV-8: clearing a managed field locally reaches Google.

    Before this, an empty local value was omitted from both the body and
    updatePersonFields, so Google kept its copy and put it back. These lock
    both halves: the three fields a clear IS pushed on, and the four it is
    deliberately not, where an empty local value does not imply a user clear.
    """

    def _cleared_phone(self, db, google_phones):
        cid = models.create_contact(
            db, 'individual', 'Clara', phones=[('+1 202-555-0100', '')])
        _link(db, cid, 'people/clara')
        models.update_contact(db, cid, 'individual', 'Clara', phones=[])
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        return _FakeService(get_responses={'people/clara': {
            'resourceName': 'people/clara', 'etag': 'e',
            'phoneNumbers': google_phones,
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})

    def test_clearing_a_phone_drops_it_on_google_and_keeps_the_rest(
        self, app, db, monkeypatch
    ):
        service = self._cleared_phone(
            db, [{'value': 'KEEP'}, {'value': '(202) 555-0100'}])
        _run_sync(app, db, service, monkeypatch)
        _res, fields, body = service.updated[0]
        assert 'phoneNumbers' in fields, 'a cleared field must be listed, or Google never hears it'
        assert [p['value'] for p in body['phoneNumbers']] == ['KEEP']

    def test_clearing_the_only_phone_sends_an_empty_list(
        self, app, db, monkeypatch
    ):
        service = self._cleared_phone(db, [{'value': '(202) 555-0100'}])
        _run_sync(app, db, service, monkeypatch)
        _res, fields, body = service.updated[0]
        assert 'phoneNumbers' in fields
        assert body['phoneNumbers'] == []

    def test_a_number_just_added_on_google_is_kept(self, app, db, monkeypatch):
        # CL-0328: empty here only because the pull skips a contact edited here.
        service = self._cleared_phone(db, [{'value': '+1 202-555-0199'}])
        _run_sync(app, db, service, monkeypatch)
        _res, fields, _body = service.updated[0]
        assert 'phoneNumbers' not in fields

    @pytest.mark.parametrize('field', ['email', 'phone', 'notes'])
    def test_a_value_changed_and_then_cleared_is_cleared(self, app, db, monkeypatch, field):
        google = {'email': 'emailAddresses', 'phone': 'phoneNumbers', 'notes': 'biographies'}
        old = {'email': 'a@x.com', 'phone': '+1 202-555-0100', 'notes': 'one\ntwo'}[field]
        new = {'email': 'b@x.com', 'phone': '+1 202-555-0111', 'notes': 'three'}[field]

        def wrapped(value: str) -> dict:
            return {field: value} if field == 'notes' else {f'{field}s': [(value, '')]}

        cid = models.create_contact(db, 'individual', 'Clara', **wrapped(old))
        _link(db, cid, 'people/clara')
        models.update_contact(db, cid, 'individual', 'Clara', **wrapped(new))
        models.update_contact(db, cid, 'individual', 'Clara')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        person = _person('people/clara', '2019-06-01T00:00:00Z', 'Clara')
        person[google[field]] = [{'value': old}]
        service = _FakeService(get_responses={'people/clara': person})
        _run_sync(app, db, service, monkeypatch)
        assert service.updated[0][2][google[field]] == []

    def test_a_value_google_brought_back_later_is_kept(self, app, db, monkeypatch):
        # What was replaced here is forgotten once Google's copy has come in.
        cid = models.create_contact(db, 'individual', 'Clara', phones=[('+1 202-555-0100', '')])
        _link(db, cid, 'people/clara')
        models.update_contact(db, cid, 'individual', 'Clara')
        db.execute("UPDATE contact_edits SET edited_at = '2019-01-01T00:00:00Z'")
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _run_sync(app, db, _FakeService(pull_pages=[{'connections': [
            _person('people/clara', '2020-02-01T00:00:00Z', 'Clara')],
            'nextSyncToken': 'T'}]), monkeypatch)
        _make_dirty_edit(db, cid)
        person = _person('people/clara', '2020-03-01T00:00:00Z', 'Clara')
        person['phoneNumbers'] = [{'value': '+1 202-555-0100'}]
        service = _FakeService(get_responses={'people/clara': person})
        _run_sync(app, db, service, monkeypatch)
        assert 'phoneNumbers' not in service.updated[0][1]

    def test_a_field_empty_on_both_sides_is_omitted(self, app, db, monkeypatch):
        # Nothing to clear. Listing it would write an empty list over an empty
        # list, which is a pointless write against the etag.
        service = self._cleared_phone(db, [])
        _run_sync(app, db, service, monkeypatch)
        _res, fields, body = service.updated[0]
        assert 'phoneNumbers' not in fields
        assert 'phoneNumbers' not in body

    def test_a_company_contacts_organization_is_never_cleared(
        self, app, db, monkeypatch
    ):
        # §6: the app does not manage organizations for a type='company'
        # contact -- its org name lives in `name`. So the permanently-empty
        # local value is NOT a clear, and pushing one would wipe Google's entry.
        cid = models.create_contact(db, 'company', 'Acme Ltd')
        _link(db, cid, 'people/acme')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        service = _FakeService(get_responses={'people/acme': {
            'resourceName': 'people/acme', 'etag': 'e',
            'organizations': [{'name': 'KEEP-ME'}],
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})
        _run_sync(app, db, service, monkeypatch)
        _res, fields, body = service.updated[0]
        assert 'organizations' not in fields
        assert 'organizations' not in body

    def test_a_birthday_the_import_never_stored_is_never_cleared(
        self, app, db, monkeypatch
    ):
        # The import drops a Google birthday with no month+day, so an absent
        # local birthday says nothing about what the user did.
        cid = models.create_contact(db, 'individual', 'Bea')
        _link(db, cid, 'people/bea')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid)
        service = _FakeService(get_responses={'people/bea': {
            'resourceName': 'people/bea', 'etag': 'e',
            'birthdays': [{'date': {'year': 1990}}],
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})
        _run_sync(app, db, service, monkeypatch)
        _res, fields, body = service.updated[0]
        assert 'birthdays' not in fields
        assert 'birthdays' not in body


class TestWhatThePullCannotBringIn:
    """CL-0337."""

    def _pull(self, app, db, monkeypatch, *people: dict):
        return _run_sync(app, db, _FakeService(pull_pages=[
            {'connections': list(people), 'nextSyncToken': 'NEW'}]), monkeypatch)

    def test_a_contact_that_failed_is_reported_and_asked_for_again(self, app, db, monkeypatch):
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        db.execute("UPDATE sync_state SET sync_token = 'OLD'")
        db.commit()
        broken = _person('people/bad', None, 'Bad') | {'emailAddresses': ['not a dict']}
        result = self._pull(app, db, monkeypatch, broken, _person('people/ok', None, 'Ok'))
        assert (result.pulled, result.not_imported) == (1, 1)
        assert '1 could not be brought in from Google' in ', '.join(_summary_parts(result))
        assert db.execute('SELECT sync_token FROM sync_state').fetchone()[0] == 'OLD'
        self._pull(app, db, monkeypatch, _person('people/bad', None, 'Bad'))
        assert db.execute('SELECT sync_token FROM sync_state').fetchone()[0] == 'NEW'

    @pytest.mark.parametrize(('values', 'stored'), [
        ({'organizations': [{'name': 'Acme'}], 'emailAddresses': [{'value': 'a@x.com'}]},
         ('Acme', 'company')),
        ({'emailAddresses': [{'value': 'a@x.com'}], 'phoneNumbers': [{'value': '*111#'}]},
         ('a@x.com', 'individual')),
        ({'phoneNumbers': [{'value': '*111#'}]}, ('*111#', 'individual')),
        ({}, None),
    ])
    def test_a_contact_with_no_name_gets_one(self, app, db, monkeypatch, values, stored):
        self._pull(app, db, monkeypatch, _person('people/x', None) | values)
        rows = [tuple(r) for r in db.execute('SELECT name, type FROM contacts')]
        assert rows == ([stored] if stored else [])

    def test_a_name_removed_on_google_stays_here(self, app, db, monkeypatch):
        self._pull(app, db, monkeypatch, _person('people/x', None, 'Ann'))
        self._pull(app, db, monkeypatch,
                   _person('people/x', None) | {'emailAddresses': [{'value': 'a@x.com'}]})
        assert [tuple(r) for r in db.execute('SELECT name, email FROM contacts')] == [
            ('Ann', 'a@x.com')]


def test_a_conflict_is_settled_under_the_write_lock(app, db, monkeypatch):
    """CL-0349: an edit saved between the reads and the write was lost."""
    cid = models.create_contact(db, 'individual', 'Lee')
    _link(db, cid, 'people/lee')
    _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    locked = []
    real = models.get_edited_at

    def spy(conn, contact_id):
        locked.append(conn.in_transaction)
        return real(conn, contact_id)

    monkeypatch.setattr(models, 'get_edited_at', spy)
    service = _FakeService(get_responses={
        'people/lee': _person('people/lee', '2022-01-01T00:00:00Z', 'Google Lee')})
    result = _run_sync(app, db, service, monkeypatch)
    assert result.conflicts_google == 1 and models.get_contact(db, cid)['name'] == 'Google Lee'
    assert locked and all(locked)


def test_a_google_profile_does_not_stop_an_edit(app, db, monkeypatch):
    # CL-0333: Google refuses an update with two names, birthdays or notes. The
    # profile's email is not the contact's, but leaving it in does no harm.
    def entry(source: str, **value) -> dict:
        return {**value, 'metadata': {'source': {'type': source}}}

    cid = models.create_contact(db, 'individual', 'Bea', [('new@x.com', '')], notes='new',
                                custom_fields=[('birthday', '1990-02-03')])
    _link(db, cid, 'people/bea')
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    _make_dirty_edit(db, cid)
    person = _person('people/bea', '2019-06-01T00:00:00Z')
    person |= {
        'names': [entry('PROFILE', displayName='Beatrice'), entry('CONTACT', displayName='B')],
        'birthdays': [entry('PROFILE', date={'month': 1, 'day': 1})],
        'biographies': [entry('CONTACT', value='old'), entry('PROFILE', value='about me')],
        'emailAddresses': [entry('PROFILE', value='p@x.com'), entry('CONTACT', value='c@x.com')],
    }
    service = _FakeService(get_responses={'people/bea': person})
    _run_sync(app, db, service, monkeypatch)
    body = service.updated[0][2]
    assert [e['unstructuredName'] for e in body['names']] == ['Bea']
    assert [e['date'] for e in body['birthdays']] == [{'month': 2, 'day': 3, 'year': 1990}]
    assert [e['value'] for e in body['biographies']] == ['new']
    assert [e['value'] for e in body['emailAddresses']] == ['p@x.com', 'c@x.com', 'new@x.com']


def test_a_pull_leaves_custom_fields_in_their_order(app, db, monkeypatch):
    # CL-0334: Google's value goes into the field it replaces.
    cid = models.create_contact(db, 'individual', 'Bea', custom_fields=[
        ('Zoo', 'z'), ('birthday', '1980-01-01'), ('Nick', 'n')])
    _link(db, cid, 'people/bea')
    _make_dirty_edit(db, cid, when='2019-01-01T00:00:00Z')  # before the last sync
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    person = _person('people/bea', '2099-01-01T00:00:00Z', 'Bea')
    person |= {'birthdays': [{'date': {'month': 2, 'day': 3}}],
               'addresses': [{'formattedValue': '1 Road'}]}
    _run_sync(app, db, _FakeService(
        pull_pages=[{'connections': [person], 'nextSyncToken': 'T'}]), monkeypatch)
    assert [(r['field_name'], r['field_value']) for r in models.get_custom_fields(db, cid)] == [
        ('Zoo', 'z'), ('birthday', '02-03'), ('Nick', 'n'), ('address', '1 Road')]


class TestABirthdayGoogleCannotHold:
    """CL-0326."""

    @pytest.mark.parametrize(('here', 'google', 'after'), [
        ('5 May 1980', None, '5 May 1980'),
        ('1990-02-30', None, '1990-02-30'),
        ('5 May 1980', {'month': 6, 'day': 7}, '06-07'),
        ('1980-05-05', None, None),     # removed on Google
    ])
    def test_it_stays_until_google_has_one(self, app, db, monkeypatch, here, google, after):
        cid = models.create_contact(db, 'individual', 'Bea', custom_fields=[('Birthday', here)])
        _link(db, cid, 'people/bea')
        _make_dirty_edit(db, cid, when='2019-01-01T00:00:00Z')  # before the last sync
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        person = _person('people/bea', '2099-01-01T00:00:00Z', 'Bea')
        if google:
            person['birthdays'] = [{'date': google}]
        _run_sync(app, db, _FakeService(
            pull_pages=[{'connections': [person], 'nextSyncToken': 'T'}]), monkeypatch)
        fields = [r['field_value'] for r in models.get_custom_fields(db, cid)]
        assert fields == ([after] if after else [])

    @pytest.mark.parametrize(('value', 'date'), [
        ('1990-02-30', None), ('13-40', None), ('02-29', {'month': 2, 'day': 29}),
        ('2023-02-29', None), ('0000-01-01', None),
    ])
    def test_a_day_that_does_not_exist_is_not_sent(self, value, date):
        assert google_sync._birthday_to_google_date(value) == date


class TestPullReplacesDifferentlyCasedLocalFields:
    """The pull owns the birthday, address and organization custom fields, and
    the push already reads them case-insensitively (CL-0113)."""

    def test_pull_replaces_a_capitalised_birthday_field(self, app, db, monkeypatch):
        cid = models.create_contact(
            db, 'individual', 'Bea', custom_fields=[('Birthday', '1980-01-01')])
        _link(db, cid, 'people/bea')
        _make_dirty_edit(db, cid, when='2019-01-01T00:00:00Z')  # before the last sync
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        pull = [{'connections': [{
            'resourceName': 'people/bea',
            'names': [{'displayName': 'Bea'}],
            'birthdays': [{'date': {'year': 1990, 'month': 2, 'day': 3}}],
        }], 'nextSyncToken': 'TOK'}]
        result = _run_sync(app, db, _FakeService(pull_pages=pull), monkeypatch)
        assert result.pulled == 1
        rows = [(r['field_name'].lower(), r['field_value'])
                for r in models.get_custom_fields(db, cid)]
        assert rows == [('birthday', '1990-02-03')]


class TestAFailedPushIsRetried:
    """Spec 2026-07-02-two-way-google-sync.md, partial run: a failed push is
    marked pending and retried next sync; the baseline still advances (CL-0121)."""

    def _failing_update_service(self):
        class _Failing(_FakeService):
            def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
                def run():
                    raise RuntimeError('boom')
                return _Exec(run, self.retries_seen)
        return _Failing(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'e',
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})

    def test_a_skipped_push_is_marked_pending(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        result = _run_sync(app, db, self._failing_update_service(), monkeypatch)
        assert result.skipped == 1
        _assert_baseline_advanced(db)
        token = db.execute('SELECT sync_token FROM sync_state WHERE id=1').fetchone()[0]
        assert token == 'TOK'  # the pull committed, so its token still moves
        assert _pending(db) == {cid: '2020-01-01T00:00:00Z'}

    def test_the_retry_pushes_the_edit_once_it_works(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        _run_sync(app, db, self._failing_update_service(), monkeypatch)
        service = _FakeService(get_responses=self._failing_update_service().get_responses)
        result = _run_sync(app, db, service, monkeypatch)
        assert result.updated == 1 and len(service.updated) == 1


class _Denied(Exception):
    """Looks like a 403 write-scope refusal to google_sync's duck-typing."""
    status_code = 403
    content = _SCOPE_DENIED_BODY


def _pending(db) -> dict:
    return {r['contact_id']: r['since']
            for r in db.execute('SELECT contact_id, since FROM sync_pending')}


def _baseline(db):
    row = db.execute('SELECT last_synced_at FROM sync_state WHERE id=1').fetchone()
    return row[0] if row else None


class TestBaselineAlwaysAdvances:
    """The baseline advances on every finished sync; an edit to a linked contact
    left unpushed is marked pending instead (CL-0121). Local-only creates are
    recomputed every sync, so they are never marked."""

    @staticmethod
    def _create_refusing_service(exc):
        class _S(_FakeService):
            def createContact(self, body=None):
                def run():
                    raise exc
                return _Exec(run, self.retries_seen)
        return _S()

    def test_first_sync_with_a_refused_create_sets_the_baseline(
            self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'Local', [('l@x.com', '')])
        service = self._create_refusing_service(RuntimeError('refused'))
        result = _run_sync(app, db, service, monkeypatch)
        assert result.skipped == 1
        assert _baseline(db) is not None

    def test_refused_create_with_an_existing_baseline_advances(
            self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'Local', [('l@x.com', '')])
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        service = self._create_refusing_service(RuntimeError('refused'))
        result = _run_sync(app, db, service, monkeypatch)
        assert result.skipped == 1
        _assert_baseline_advanced(db)

    def test_scope_refusal_during_creates_marks_dirty_linked_pending(
            self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'Local', [('l@x.com', '')])
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        service = self._create_refusing_service(_Denied())
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is not None
        _assert_baseline_advanced(db)
        assert _pending(db) == {cid: '2020-01-01T00:00:00Z'}

    def test_scope_refusal_with_nothing_dirty_linked_advances(
            self, app, db, monkeypatch):
        models.create_contact(db, 'individual', 'Local', [('l@x.com', '')])
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        service = self._create_refusing_service(_Denied())
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is not None
        _assert_baseline_advanced(db)

    def test_a_clean_run_advances(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        service = _FakeService(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'e',
            'metadata': {'sources': [{'type': 'CONTACT',
                                      'updateTime': '2019-06-01T00:00:00Z'}]},
        }})
        result = _run_sync(app, db, service, monkeypatch)
        assert result.updated == 1
        _assert_baseline_advanced(db)


def _person(rn: str, update_time: str | None, name: str = '') -> dict:
    person: dict = {'resourceName': rn, 'etag': 'e'}
    if update_time:
        person['metadata'] = {'sources': [{'type': 'CONTACT', 'updateTime': update_time}]}
    if name:
        person['names'] = [{'displayName': name, 'givenName': name}]
    return person


class TestPendingPushMarker:
    """CL-0121: a linked contact whose edit a sync could not push is marked
    pending on its own; the shared baseline always advances, so the contacts
    that did push are not dirty again next sync."""

    def _two_dirty(self, db) -> tuple[int, int]:
        a = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        b = models.create_contact(db, 'individual', 'Bob', [('bob@x.com', '')])
        _link(db, a, 'people/ann')
        _link(db, b, 'people/bob')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, a, '2021-01-01T00:00:00Z')
        _make_dirty_edit(db, b, '2021-01-01T00:00:00Z')
        return a, b

    @staticmethod
    def _failing_for(google_id: str, gets: dict):
        class _S(_FakeService):
            def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
                if resourceName == google_id:
                    def run():
                        raise RuntimeError('boom')
                    return _Exec(run, self.retries_seen)
                return super().updateContact(resourceName, updatePersonFields, body)
        return _S(get_responses=gets)

    def test_a_pushed_contact_is_not_reported_as_a_conflict_next_sync(
            self, app, db, monkeypatch):
        self._two_dirty(db)
        old = {'people/ann': _person('people/ann', '2019-06-01T00:00:00Z'),
               'people/bob': _person('people/bob', '2019-06-01T00:00:00Z')}
        first = _run_sync(app, db, self._failing_for('people/bob', old), monkeypatch)
        assert first.updated == 1 and first.skipped == 1
        # Google now stamps Ann with the time of our push, after her local edit.
        later = {'people/ann': _person('people/ann', '2025-01-01T00:00:00Z'),
                 'people/bob': _person('people/bob', '2019-06-01T00:00:00Z')}
        service = _FakeService(get_responses=later)
        second = _run_sync(app, db, service, monkeypatch)
        assert second.conflicts_google == 0
        assert 'people/ann' not in service.got     # Ann is no longer dirty
        assert second.updated == 1                 # Bob's edit is retried and pushed

    def test_an_edit_google_gave_no_time_for_is_retried(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        first = _run_sync(app, db, _FakeService(get_responses={
            'people/lee': _person('people/lee', None)}), monkeypatch)
        assert first.push_no_time == 1
        service = _FakeService(get_responses={
            'people/lee': _person('people/lee', '2019-06-01T00:00:00Z')})
        second = _run_sync(app, db, service, monkeypatch)
        assert second.updated == 1 and len(service.updated) == 1

    def _timeless_lee(self, db):
        cid = models.create_contact(db, 'individual', 'Lee', [('lee@x.com', '')])
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        return cid

    def _no_time_sync(self, app, db, monkeypatch):
        service = _FakeService(get_responses={
            'people/lee': _person('people/lee', None, 'Google Lee')})
        return _run_sync(app, db, service, monkeypatch), service

    def test_google_wins_on_the_third_sync_without_a_time(
            self, app, db, monkeypatch):
        # CL-0126: a pending contact is skipped by the pull, so without a limit
        # one Google never dates is frozen both ways. Spec §7: three misses.
        cid = self._timeless_lee(db)
        for _ in range(2):
            result, service = self._no_time_sync(app, db, monkeypatch)
            assert result.push_no_time == 1 and result.no_time_google == []
            assert models.get_contact(db, cid)['name'] == 'Lee'
            assert cid in _pending(db)
        result, service = self._no_time_sync(app, db, monkeypatch)
        assert result.no_time_google == ['Lee']
        assert models.get_contact(db, cid)['name'] == 'Google Lee'
        assert cid not in _pending(db)
        assert service.updated == []

    def test_the_miss_count_restarts_once_the_contact_is_reconciled(
            self, app, db, monkeypatch):
        cid = self._timeless_lee(db)
        for _ in range(2):
            self._no_time_sync(app, db, monkeypatch)
        pushed = _run_sync(app, db, _FakeService(get_responses={
            'people/lee': _person('people/lee', '2019-06-01T00:00:00Z')}),
            monkeypatch)
        assert pushed.updated == 1 and cid not in _pending(db)
        _set_prev_sync(db, '2020-01-01T00:00:00Z')  # the 2021 edit is dirty again
        for _ in range(2):
            result, _service = self._no_time_sync(app, db, monkeypatch)
            assert result.no_time_google == []
        assert models.get_contact(db, cid)['name'] == 'Lee'
        assert cid in _pending(db)

    def test_a_pending_contact_is_not_overwritten_by_the_pull(
            self, app, db, monkeypatch):
        _a, b = self._two_dirty(db)
        old = {'people/ann': _person('people/ann', '2019-06-01T00:00:00Z'),
               'people/bob': _person('people/bob', '2019-06-01T00:00:00Z')}
        _run_sync(app, db, self._failing_for('people/bob', old), monkeypatch)
        pull = [{'connections': [_person('people/bob', '2019-06-01T00:00:00Z', 'Robert')],
                 'nextSyncToken': 'TOK2'}]
        service = _FakeService(pull_pages=pull, get_responses=old)
        _run_sync(app, db, service, monkeypatch)
        assert models.get_contact(db, b)['name'] == 'Bob'
        assert [u[0] for u in service.updated] == ['people/bob']

    def _fail_then_push_cleanly(self, app, db, monkeypatch) -> dict:
        """Returns the answers Google gives, for a further sync."""
        _a, b = self._two_dirty(db)
        old = {'people/ann': _person('people/ann', '2019-06-01T00:00:00Z'),
               'people/bob': _person('people/bob', '2019-06-01T00:00:00Z')}
        _run_sync(app, db, self._failing_for('people/bob', old), monkeypatch)
        assert b in _pending(db)
        _run_sync(app, db, _FakeService(get_responses=old), monkeypatch)
        return old

    def test_a_clean_push_clears_the_marker(self, app, db, monkeypatch):
        self._fail_then_push_cleanly(app, db, monkeypatch)
        assert _pending(db) == {}

    def test_a_sync_after_a_clean_push_sends_nothing(self, app, db, monkeypatch):
        service = _FakeService(
            get_responses=self._fail_then_push_cleanly(app, db, monkeypatch))
        result = _run_sync(app, db, service, monkeypatch)
        assert service.got == [] and result.updated == 0


class TestEditDuringASync:
    """CL-0124: an edit saved while a sync runs, after Step 0's snapshot, is
    pushed by the next sync. The edit is stamped with the real clock, as a
    user's would be, so it shares a second with the sync's own baseline."""

    @staticmethod
    def _user_edit(db, cid) -> str:
        models._mark_edited(db, cid)  # what every user-facing writer calls
        db.commit()
        return models.get_edited_at(db, cid)

    def test_an_edit_saved_during_the_pull_is_pushed_next_sync(
            self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        _link(db, cid, 'people/ann')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2019-01-01T00:00:00Z')  # clean at Step 0

        class _EditDuringPull(_FakeService):
            def list(self, **kwargs):
                TestEditDuringASync._user_edit(db, cid)
                return super().list(**kwargs)

        first = _run_sync(app, db, _EditDuringPull(), monkeypatch)
        assert first.updated == 0  # not in Step 0's snapshot
        assert cid in _pending(db)
        service = _FakeService(get_responses={
            'people/ann': _person('people/ann', '2019-06-01T00:00:00Z')})
        second = _run_sync(app, db, service, monkeypatch)
        assert [u[0] for u in service.updated] == ['people/ann']
        assert second.updated == 1

    def test_an_edit_saved_during_its_own_push_is_pushed_next_sync(
            self, app, db, monkeypatch):
        # The push sent the contact as it was before the edit, so Google's copy
        # is stamped with the push time, in the edit's second. The next sync
        # must still push the edit, not count the push as a newer Google change.
        cid = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        _link(db, cid, 'people/ann')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        edited: list[str] = []

        class _EditDuringPush(_FakeService):
            def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
                edited.append(TestEditDuringASync._user_edit(db, cid))
                return super().updateContact(resourceName, updatePersonFields, body)

        first = _run_sync(app, db, _EditDuringPush(get_responses={
            'people/ann': _person('people/ann', '2019-06-01T00:00:00Z')}), monkeypatch)
        assert first.updated == 1
        assert cid in _pending(db)
        service = _FakeService(get_responses={
            'people/ann': _person('people/ann', edited[0])})
        second = _run_sync(app, db, service, monkeypatch)
        assert [u[0] for u in service.updated] == ['people/ann']
        assert second.conflicts_google == 0

    def test_an_edit_in_the_baselines_own_second_is_pushed(
            self, app, db, monkeypatch):
        # Saved just after the last sync committed, in the same second. Google's
        # copy carries that sync's own push, a fraction of a second later.
        cid = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        _link(db, cid, 'people/ann')
        _set_prev_sync(db, '2021-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        service = _FakeService(get_responses={
            'people/ann': _person('people/ann', '2021-01-01T00:00:00.500Z')})
        result = _run_sync(app, db, service, monkeypatch)
        assert [u[0] for u in service.updated] == ['people/ann']
        assert result.conflicts_google == 0


class _NotFound(Exception):
    """Looks like a People API 404 to google_sync's duck-typing."""
    status_code = 404
    content = b'{"error": {"code": 404, "status": "NOT_FOUND"}}'


class TestContactGoneFromGoogle:
    """CL-0125: a pending contact Google answers 404 for was deleted there, and
    its tombstone was never seen. It is treated as one (INV-9): unlinked, so the
    next sync re-creates it, instead of failing and staying pending forever."""

    @staticmethod
    def _service(fail_get_for: str, exc: Exception) -> _FakeService:
        class _S(_FakeService):
            def get(self, resourceName=None, personFields=None):
                if resourceName == fail_get_for:
                    def run():
                        raise exc
                    return _Exec(run, self.retries_seen)
                return super().get(resourceName, personFields)
        return _S()

    def _dirty_ann(self, db) -> int:
        cid = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        _link(db, cid, 'people/ann')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2021-01-01T00:00:00Z')
        return cid

    def test_a_404_unlinks_the_contact_and_the_next_sync_recreates_it(
            self, app, db, monkeypatch):
        cid = self._dirty_ann(db)
        models.mark_sync_pending(db, cid, '2020-01-01T00:00:00Z')  # an earlier run failed
        db.commit()
        first = _run_sync(app, db, self._service('people/ann', _NotFound()), monkeypatch)
        assert first.skipped == 0
        assert cid not in _pending(db)
        assert models.get_contact(db, cid)['google_id'] is None
        service = _FakeService()
        _run_sync(app, db, service, monkeypatch)
        assert len(service.created) == 1
        assert models.get_contact(db, cid)['google_id'] == 'people/new1'

    def test_any_other_error_keeps_the_contact_linked_and_pending(
            self, app, db, monkeypatch):
        cid = self._dirty_ann(db)
        result = _run_sync(app, db, self._service('people/ann', RuntimeError('boom')),
                           monkeypatch)
        assert result.skipped == 1
        assert cid in _pending(db)
        assert models.get_contact(db, cid)['google_id'] == 'people/ann'


@pytest.mark.parametrize('renamed', [True, False])
def test_a_rename_leaves_googles_old_name_parts_out(app, db, monkeypatch, renamed):
    """CL-0197: the old first name and surname, sent beside the new name, could win
    over it. Without a rename they stay, as every other key does (INV-2)."""
    cid = models.create_contact(db, 'individual', 'Ann Jones' if renamed else 'Ann Lee',
                                notes='new')
    _link(db, cid, 'people/ann')
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    _make_dirty_edit(db, cid)
    person = _person('people/ann', '2019-06-01T00:00:00Z')
    person['names'] = [{'displayName': 'Ann Lee', 'unstructuredName': 'Ann Lee',
                        'givenName': 'Ann', 'familyName': 'Lee', 'phoneticGivenName': 'An'}]
    service = _FakeService(get_responses={'people/ann': person})
    _run_sync(app, db, service, monkeypatch)
    name = service.updated[0][2]['names'][0]
    assert name['phoneticGivenName'] == 'An'
    if renamed:
        assert name['unstructuredName'] == 'Ann Jones'
        assert not {'givenName', 'familyName'} & set(name)
    else:
        assert name == person['names'][0]
