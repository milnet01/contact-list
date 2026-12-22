"""Google sync: two syncs at once, companies, deletions, slow photos, long reports
(roadmap CL-0171 to CL-0175)."""

from __future__ import annotations

import contextlib
import http.server
import random
import threading
import time

import pytest

import google_sync
import models
from app import create_app
from db import get_db
from google_sync import SyncResult
from tests.test_two_way_sync import (
    _FakeService,
    _link,
    _make_dirty_edit,
    _person,
    _run_sync,
    _set_prev_sync,
)


@pytest.fixture()
def app(tmp_path):
    creds = tmp_path / 'g'
    yield create_app({
        'TESTING': True,
        'DATABASE': str(tmp_path / 'test.db'),
        'SECRET_KEY': 'test',
        'GOOGLE_CREDENTIALS_DIR': str(creds),
        'GOOGLE_CREDENTIALS_FILE': str(creds / 'creds.json'),
        'GOOGLE_TOKEN_FILE': str(creds / 'token.json'),
    })


@pytest.fixture()
def db(app):
    with app.app_context():
        yield get_db()


def _flashes(client) -> str:
    with client.session_transaction() as s:
        return ' '.join(text for _, text in s.get('_flashes', []))


class TestTwoSyncsAtOnce:
    """CL-0171."""

    def test_a_contact_linked_meanwhile_is_not_created_again(self, app, db):
        cid = models.create_contact(db, 'individual', 'Nancy')
        stale = models.get_local_only_ids(db)
        _link(db, cid, 'people/other-sync')
        service = _FakeService()
        google_sync._push_local_changes(service, db, 'US', [], stale, SyncResult())
        assert service.created == []
        assert models.get_contact(db, cid)['google_id'] == 'people/other-sync'

    def test_a_second_sync_is_refused_while_one_runs(self, app, monkeypatch):
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as s:
            token = s['_csrf_token']
        seen = []

        class _Service(_FakeService):
            def list(self, **kwargs):
                if not seen:
                    seen.append('first')
                    client.post('/sync/start', data={'_csrf_token': token})
                    seen.append(_flashes(client))
                return super().list(**kwargs)

        with app.app_context():
            result = _run_sync(app, get_db(), _Service(), monkeypatch)
            assert result.error is None
            assert 'A sync is already running' in seen[1]
            # The lock is released, after a failure too.
            monkeypatch.setattr(google_sync, '_load_credentials', lambda config: 1 / 0)
            with contextlib.suppress(ZeroDivisionError):
                google_sync.sync_contacts(app.config, get_db(), 'US')
            assert _run_sync(app, get_db(), _FakeService(), monkeypatch).error is None


class TestCompanyComesBackFromGoogle:
    """CL-0172: the push sends a company as a name only, so Google's copy has no
    organization to tell it from a person."""

    @staticmethod
    def _echo(**extra) -> dict:
        return {'resourceName': 'people/acme', 'etag': 'e', 'names': [
            {'displayName': 'Acme Ltd', 'givenName': 'Acme', 'familyName': 'Ltd'}], **extra}

    def test_a_linked_company_stays_a_company(self, app, db):
        cid = models.create_contact(db, 'company', 'Acme Ltd')
        _link(db, cid, 'people/acme')
        google_sync._upsert_person(db, self._echo(), 'US')
        assert models.get_contact(db, cid)['type'] == 'company'

    def test_a_company_with_its_own_organization_field_stays_a_company(self, app, db):
        cid = models.create_contact(db, 'company', 'Acme Ltd',
                                    custom_fields=[('Organization', 'Acme Group')])
        _link(db, cid, 'people/acme')
        google_sync._upsert_person(
            db, self._echo(organizations=[{'name': 'Acme Group'}]), 'US')
        assert models.get_contact(db, cid)['type'] == 'company'

    def test_an_organization_on_google_still_decides(self, app, db):
        cid = models.create_contact(db, 'company', 'Acme Ltd')
        _link(db, cid, 'people/acme')
        google_sync._upsert_person(
            db, self._echo(organizations=[{'name': 'Employer'}]), 'US')
        assert models.get_contact(db, cid)['type'] == 'individual'


class TestContactDeletedDuringASync:
    """CL-0173."""

    @pytest.mark.parametrize('moment', ['pull', 'get'])
    @pytest.mark.parametrize('answer', ['google wins', 'no time', 'error', 'not found'])
    def test_it_stays_deleted(self, app, db, monkeypatch, moment, answer):
        cid = models.create_contact(db, 'individual', 'Lee')
        _link(db, cid, 'people/lee')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, cid, '2020-01-02T00:00:00Z')
        update_time = None if answer == 'no time' else '2021-01-01T00:00:00Z'

        class _Service(_FakeService):
            def list(self, **kwargs):
                if moment == 'pull':
                    models.delete_contact(db, cid)
                return super().list(**kwargs)

            def get(self, **kwargs):
                if moment == 'get':
                    models.delete_contact(db, cid)
                if answer == 'error':
                    raise OSError('network')
                if answer == 'not found':
                    raise _NotFound
                return super().get(**kwargs)

        class _NotFound(Exception):
            status_code = 404

        service = _Service(get_responses={'people/lee': _person('people/lee', update_time, 'Lee')})
        result = _run_sync(app, db, service, monkeypatch)
        assert result.error is None
        assert db.execute('SELECT COUNT(*) FROM contacts').fetchone()[0] == 0
        assert service.updated == [] and service.created == []
        state = db.execute('SELECT last_synced_at FROM sync_state').fetchone()
        assert state['last_synced_at'] > '2020-01-01T00:00:00Z'

    def test_an_unedited_contact_on_a_later_page_stays_deleted(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Lee')
        _link(db, cid, 'people/lee')

        class _Service(_FakeService):
            def list(self, **kwargs):
                if self._page == 1:
                    models.delete_contact(db, cid)
                return super().list(**kwargs)

        _run_sync(app, db, _Service(pull_pages=[
            {'connections': [_person('people/ann', None, 'Ann')], 'nextPageToken': 'p2'},
            {'connections': [_person('people/lee', None, 'Lee')], 'nextSyncToken': 'T'},
        ]), monkeypatch)
        names = [r['name'] for r in db.execute('SELECT name FROM contacts')]
        assert names == ['Ann']

    def test_a_scope_refusal_with_a_deleted_contact_still_finishes(self, app, db, monkeypatch):
        gone = models.create_contact(db, 'individual', 'Lee')
        _link(db, gone, 'people/lee')
        models.create_contact(db, 'individual', 'New Nancy')
        _set_prev_sync(db, '2020-01-01T00:00:00Z')
        _make_dirty_edit(db, gone, '2020-01-02T00:00:00Z')

        class _Service(_FakeService):
            def createContact(self, body=None):
                models.delete_contact(db, gone)
                raise RuntimeError('refused')

        monkeypatch.setattr(google_sync, '_is_write_scope_denied', lambda exc: True)
        result = _run_sync(app, db, _Service(), monkeypatch)
        assert result.error == google_sync._SCOPE_DENIED_MESSAGE


def test_a_trickling_photo_server_is_cut_off_at_the_deadline(monkeypatch):
    """CL-0174: one read() waits for the whole block, however slowly it comes."""
    stop = threading.Event()

    class _Trickle(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', '1000')
            self.end_headers()
            with contextlib.suppress(OSError):
                for _ in range(20):
                    if stop.wait(0.2):
                        return
                    self.wfile.write(b'x')

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Trickle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(google_sync, '_PHOTO_DEADLINE_SECONDS', 1)
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            google_sync._fetch_photo_bytes(f'http://127.0.0.1:{server.server_port}/p')
        assert time.monotonic() - started < 2
    finally:
        stop.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('long_names', [False, True])
def test_a_long_list_of_names_does_not_lose_the_report(app, monkeypatch, caplog, long_names):
    """CL-0175: a browser drops a cookie over 4093 bytes, and the report with it."""
    names = [f'Contact Number {n}' for n in range(300)]
    if long_names:      # as long as a name may be, in letters JSON escapes
        rng = random.Random(1)
        names = [n + ' ' + ''.join(chr(rng.randrange(0x4e00, 0x9fff)) for _ in range(180))
                 for n in names]
    monkeypatch.setattr(google_sync, 'sync_contacts',
                        lambda *a: SyncResult(push_no_time=300, no_time_google=names))
    client = app.test_client()
    client.get('/contacts/new')
    with client.session_transaction() as s:
        token = s['_csrf_token']
    with caplog.at_level('INFO'):
        resp = client.post('/sync/start', data={'_csrf_token': token})
    assert len(resp.headers['Set-Cookie']) < 4093
    text = _flashes(client)
    assert 'Contact Number 9' in text and ' and 290 more' in text
    assert 'Contact Number 10' not in text
    assert 'Contact Number 299' in caplog.text
