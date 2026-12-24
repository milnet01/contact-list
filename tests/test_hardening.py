"""Tests for the audit/review hardening follow-ups (CL-0008..CL-0021)."""

from __future__ import annotations

import os
import stat
import sys

import pytest

from app import create_app
from db import get_db

# Decided by the user 2026-11-05 (CL-0122). tests/test_config.py has the same.
posix_modes_only = pytest.mark.skipif(
    sys.platform == 'win32',
    reason='Windows does not apply POSIX file modes, so 0600/0700 cannot be '
           'checked; the secret key and token rely on the user folder (CL-0122).',
)


class _FakeResp:
    """Minimal stand-in for an httplib2 Response (status + reason)."""

    def __init__(self, status):
        self.status = status
        self.reason = 'error'


class _FakeHttpError:
    """Duck-typed HttpError for _is_expired_sync_token (which uses getattr)."""

    def __init__(self, status, content):
        self.resp = _FakeResp(status)
        self.content = content


class TestExpiredSyncTokenDetection:
    def test_400_with_reason_is_expired(self):
        import google_sync
        exc = _FakeHttpError(400, b'{"error":{"status":"INVALID_ARGUMENT",'
                                  b'"details":[{"reason":"EXPIRED_SYNC_TOKEN"}]}}')
        assert google_sync._is_expired_sync_token(exc) is True

    def test_400_without_reason_is_not_expired(self):
        import google_sync
        exc = _FakeHttpError(400, b'{"error":{"message":"some other 400"}}')
        assert google_sync._is_expired_sync_token(exc) is False

    def test_500_is_not_expired(self):
        import google_sync
        exc = _FakeHttpError(500, b'EXPIRED_SYNC_TOKEN')  # wrong status
        assert google_sync._is_expired_sync_token(exc) is False


class TestCompanyDetection:
    def test_org_without_personal_name_is_company(self, db):
        import google_sync
        person = {
            'resourceName': 'people/c1',
            'names': [{'displayName': 'Acme Inc'}],
            'organizations': [{'name': 'Acme Inc'}],
        }
        google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        row = db.execute("SELECT type FROM contacts WHERE name = 'Acme Inc'").fetchone()
        assert row['type'] == 'company'

    def test_person_with_given_name_is_individual(self, db):
        import google_sync
        person = {
            'resourceName': 'people/c2',
            'names': [{'displayName': 'Bob Smith', 'givenName': 'Bob',
                       'familyName': 'Smith'}],
            'organizations': [{'name': 'Acme Inc'}],  # employer, but a person
        }
        google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        row = db.execute("SELECT type FROM contacts WHERE name = 'Bob Smith'").fetchone()
        assert row['type'] == 'individual'


class TestMidPaginationPreservesPages:
    def test_error_on_page_two_keeps_page_one(self, app, monkeypatch):
        import google_sync

        monkeypatch.setattr(google_sync, '_load_credentials', lambda config: object())

        calls = {'n': 0}

        class _Exec:
            def __init__(self, fn):
                self._fn = fn

            def execute(self, num_retries=0):
                return self._fn()

        class _FakeService:
            def people(self):
                return self

            def connections(self):
                return self

            def list(self, **kwargs):
                calls['n'] += 1

                def _page():
                    if calls['n'] == 1:
                        return {
                            'connections': [{
                                'resourceName': 'people/p1',
                                'names': [{'displayName': 'PageOne Person'}],
                            }],
                            'nextPageToken': 'PAGE2',
                        }
                    raise RuntimeError('transient API failure on page 2')
                return _Exec(_page)

        import googleapiclient.discovery
        monkeypatch.setattr(
            googleapiclient.discovery, 'build',
            lambda *a, **k: _FakeService(),
        )

        with app.app_context():
            conn = get_db()
            result = google_sync.sync_contacts({}, conn, 'US')
            # Page 1 was committed before page 2 failed.
            assert result.error is not None
            assert result.pulled == 1
            row = conn.execute(
                "SELECT name FROM contacts WHERE name = 'PageOne Person'"
            ).fetchone()
            assert row is not None


class TestSchemaVersioning:
    def test_migrations_recorded(self, app):
        with app.app_context():
            conn = get_db()
            applied = {
                r['filename']
                for r in conn.execute('SELECT filename FROM schema_version')
            }
        assert '001_initial.sql' in applied
        assert '002_add_indexes.sql' in applied

    def test_reinit_is_noop(self, app):
        # Running init_db again must not error or duplicate schema_version rows.
        import db as db_mod
        with app.app_context():
            db_mod.init_db()
            conn = get_db()
            count = conn.execute(
                "SELECT COUNT(*) FROM schema_version WHERE filename = '001_initial.sql'"
            ).fetchone()[0]
        assert count == 1

    def test_002_dedups_before_unique_index(self, tmp_path):
        # Simulate an older database that predates migration 002: it has the
        # custom_fields table (from 001) with case-variant duplicate field
        # names and NO unique index. The migration runner must dedup and create
        # the index without aborting (CL-0008).
        import sqlite3

        db_path = str(tmp_path / 'legacy.db')
        seed = sqlite3.connect(db_path)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'migrations', '001_initial.sql')) as f:
            seed.executescript(f.read())
        seed.execute(
            "INSERT INTO contacts (type, name) VALUES ('individual', 'Alice')"
        )
        cid = seed.execute('SELECT id FROM contacts').fetchone()[0]
        # Two case-variant duplicates of the same field name.
        seed.execute(
            'INSERT INTO custom_fields (contact_id, field_name, field_value) '
            "VALUES (?, 'Nickname', 'Al')", [cid])
        seed.execute(
            'INSERT INTO custom_fields (contact_id, field_name, field_value) '
            "VALUES (?, 'nickname', 'Ally')", [cid])
        seed.commit()
        seed.close()

        # Now run the full app (its init_db) against the seeded legacy DB.
        app = create_app({
            'TESTING': True,
            'DATABASE': db_path,
            'SECRET_KEY': 'test-secret',
            'GOOGLE_CREDENTIALS_DIR': str(tmp_path / 'g'),
            'GOOGLE_CREDENTIALS_FILE': str(tmp_path / 'g' / 'c.json'),
            'GOOGLE_TOKEN_FILE': str(tmp_path / 'g' / 't.json'),
        })
        with app.app_context():
            conn = get_db()
            # Exactly one nickname row survived the dedup.
            n = conn.execute(
                'SELECT COUNT(*) FROM custom_fields WHERE contact_id = ?', [cid]
            ).fetchone()[0]
            assert n == 1
            # The unique index now exists.
            idx = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND name='idx_cf_unique'"
            ).fetchone()
            assert idx is not None


class TestTightenedCSP:
    @pytest.fixture()
    def client(self, app):
        return app.test_client()

    def test_style_src_has_no_unsafe_inline(self, client):
        resp = client.get('/contacts')
        csp = resp.headers.get('Content-Security-Policy', '')
        assert "style-src 'self'" in csp
        assert 'unsafe-inline' not in csp

    def test_pages_render_without_inline_styles(self, client):
        # Every page that used to carry inline style= attributes must still
        # render 200 and contain no `style="` attribute in the output.
        client.post('/contacts', data={
            '_csrf_token': _csrf(client),
            'type': 'individual', 'name': 'Zoe', 'phone': '+1 202-555-0111',
        })
        # a second Zoe to make the duplicates page show a group
        client.post('/contacts', data={
            '_csrf_token': _csrf(client),
            'type': 'individual', 'name': 'Zoe',
        })
        for path in ('/contacts', '/contacts/new', '/contacts/duplicates',
                     '/sync', '/settings', '/about'):
            resp = client.get(path)
            assert resp.status_code == 200, f'{path} -> {resp.status_code}'
            assert b'style="' not in resp.data, f'{path} still has an inline style'


def _csrf(client) -> str:
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        return sess.get('_csrf_token', '')


@posix_modes_only
class TestEnsurePrivateDir:
    def test_creates_dir_0700(self, tmp_path):
        import config
        target = tmp_path / 'cfg'
        config.ensure_private_dir(str(target))
        assert target.is_dir()
        mode = stat.S_IMODE(os.stat(target).st_mode)
        assert mode == 0o700, f'expected 0700, got {oct(mode)}'

    def test_tightens_existing_loose_dir(self, tmp_path):
        import config
        target = tmp_path / 'cfg'
        target.mkdir(mode=0o755)
        config.ensure_private_dir(str(target))
        mode = stat.S_IMODE(os.stat(target).st_mode)
        assert mode == 0o700, f'expected 0700, got {oct(mode)}'


@posix_modes_only
class TestWritePrivateText:
    def test_writes_0600_and_tightens_an_existing_file(self, tmp_path):
        import config
        target = tmp_path / 'secret'
        target.write_text('old, much longer content')
        target.chmod(0o644)
        config.write_private_text(str(target), 'new')
        assert target.read_text() == 'new'
        assert stat.S_IMODE(os.stat(target).st_mode) == 0o600


class TestSyncPhotos:
    """Google-sync photo download + storage (CL-0026)."""

    _PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 40

    def _person(self, url, default=False):
        return {
            'resourceName': 'people/p1',
            'names': [{'displayName': 'Photo Person', 'givenName': 'Photo'}],
            'photos': [{'url': url, 'default': default}],
        }

    def _cid(self, db):
        return db.execute(
            "SELECT id FROM contacts WHERE name = 'Photo Person'"
        ).fetchone()['id']

    def test_real_photo_stored(self, app, db, monkeypatch):
        import google_sync
        import models
        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', lambda url: self._PNG)
        person = self._person('https://lh3.googleusercontent.com/abc')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        assert models.get_contact_photo_ext(db, cid) == 'png'
        assert os.path.exists(os.path.join(app.config['PHOTOS_DIR'], f'{cid}.png'))

    def test_default_photo_not_stored(self, app, db, monkeypatch):
        import google_sync
        import models
        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', lambda url: self._PNG)
        person = self._person('https://lh3.googleusercontent.com/abc', default=True)
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        assert models.get_contact_photo_ext(db, cid) is None

    def test_non_google_host_skipped(self, app, db, monkeypatch):
        import google_sync
        import models
        # Even if the fetch would succeed, a non-googleusercontent host is skipped.
        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', lambda url: self._PNG)
        person = self._person('https://evil.example.com/abc.png')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        assert models.get_contact_photo_ext(db, cid) is None

    def test_download_error_leaves_contact_photoless(self, app, db, monkeypatch):
        import google_sync
        import models

        def boom(url):
            raise OSError('network down')

        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', boom)
        person = self._person('https://lh3.googleusercontent.com/abc')
        # Import must still succeed; the contact is stored without a photo.
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        assert cid == self._cid(db)
        google_sync._store_person_photo(app.config, db, cid, person)  # must not raise
        assert models.get_contact_photo_ext(db, cid) is None

    # --- CL-0088: an unchanged photo is not downloaded again ----------------

    def _counting_fetch(self, monkeypatch):
        import google_sync
        calls: list[str] = []

        def fetch(url):
            calls.append(url)
            return self._PNG

        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', fetch)
        return calls

    def test_same_url_is_not_fetched_again(self, app, db, monkeypatch):
        import google_sync
        calls = self._counting_fetch(monkeypatch)
        person = self._person('https://lh3.googleusercontent.com/abc')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        google_sync._store_person_photo(app.config, db, cid, person)
        assert len(calls) == 1

    def test_new_url_is_fetched_and_recorded(self, app, db, monkeypatch):
        import google_sync
        import models
        calls = self._counting_fetch(monkeypatch)
        cid = google_sync._upsert_person(
            db, self._person('https://lh3.googleusercontent.com/a'), 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, self._person('https://lh3.googleusercontent.com/a'))
        google_sync._store_person_photo(app.config, db, cid, self._person('https://lh3.googleusercontent.com/b'))
        assert calls == ['https://lh3.googleusercontent.com/a', 'https://lh3.googleusercontent.com/b']
        assert models.get_photo_source(db, cid) == 'https://lh3.googleusercontent.com/b'

    def test_failed_fetch_keeps_the_old_source(self, app, db, monkeypatch):
        import google_sync
        import models
        self._counting_fetch(monkeypatch)
        cid = google_sync._upsert_person(
            db, self._person('https://lh3.googleusercontent.com/a'), 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, self._person('https://lh3.googleusercontent.com/a'))

        def boom(url):
            raise OSError('network down')

        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', boom)
        google_sync._store_person_photo(app.config, db, cid, self._person('https://lh3.googleusercontent.com/b'))
        assert models.get_photo_source(db, cid) == 'https://lh3.googleusercontent.com/a'

    def test_missing_file_is_fetched_again(self, app, db, monkeypatch):
        import google_sync
        calls = self._counting_fetch(monkeypatch)
        person = self._person('https://lh3.googleusercontent.com/abc')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        os.remove(os.path.join(app.config['PHOTOS_DIR'], f'{cid}.png'))
        google_sync._store_person_photo(app.config, db, cid, person)
        assert len(calls) == 2

    def test_manual_change_clears_the_source(self, app, db, monkeypatch):
        import google_sync
        import models
        self._counting_fetch(monkeypatch)
        person = self._person('https://lh3.googleusercontent.com/abc')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        db.commit()
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        client.post(f'/contacts/{cid}', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Photo Person',
            'remove_photo': '1',
        }, content_type='multipart/form-data')
        assert models.get_photo_source(db, cid) is None

    def test_manual_upload_clears_the_source(self, app, db, monkeypatch):
        import io

        import google_sync
        import models
        self._counting_fetch(monkeypatch)
        person = self._person('https://lh3.googleusercontent.com/abc')
        cid = google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        google_sync._store_person_photo(app.config, db, cid, person)
        db.commit()
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        client.post(f'/contacts/{cid}', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Photo Person',
            'photo': (io.BytesIO(self._PNG), 'mine.png'),
        }, content_type='multipart/form-data')
        assert models.get_photo_source(db, cid) is None

    def _sync_one_photo(self, app, db, monkeypatch) -> list[bool]:
        """Pull one contact with a photo through the real sync loop. Returns, per
        download, whether a transaction was open."""
        import googleapiclient.discovery

        import google_sync

        person = self._person('https://lh3.googleusercontent.com/abc')
        in_txn_during_fetch = []

        def fetch(url):
            in_txn_during_fetch.append(db.in_transaction)
            return self._PNG

        class _Exec:
            def __init__(self, value):
                self._value = value

            def execute(self, num_retries=0):
                return self._value

        class _FakeService:
            def people(self):
                return self

            def connections(self):
                return self

            def list(self, **kwargs):
                return _Exec({'connections': [person], 'nextSyncToken': 'T'})

        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', fetch)
        monkeypatch.setattr(google_sync, '_load_credentials', lambda config: object())
        monkeypatch.setattr(googleapiclient.discovery, 'build',
                            lambda *a, **k: _FakeService())
        result = google_sync.sync_contacts(app.config, db, 'US')
        assert result.error is None and result.pulled == 1
        return in_txn_during_fetch

    def test_sync_stores_the_photo(self, app, db, monkeypatch):
        # CL-0045: a commit inside the per-contact SAVEPOINT once made RELEASE
        # raise and /sync/start answer 500.
        import models
        self._sync_one_photo(app, db, monkeypatch)
        assert models.get_contact_photo_ext(db, self._cid(db)) == 'png'

    def test_sync_downloads_the_photo_with_no_transaction_open(
            self, app, db, monkeypatch):
        # CL-0070: otherwise SQLite's write lock is held across the network call.
        assert self._sync_one_photo(app, db, monkeypatch) == [False]


class TestPhotoFetchGuards:
    """CL-0070: the SSRF guard holds on every redirect hop, and the whole
    download has a time budget."""

    def test_redirect_to_a_disallowed_host_is_not_followed(self, monkeypatch):
        import http.server
        import threading
        import urllib.error

        import google_sync

        hits = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                if self.path == '/start':
                    self.send_response(302)
                    self.send_header('Location', '/internal-secret')
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'secret')

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            # Stand in for Google's CDN: only the first URL is approved, so the
            # redirect target plays the part of a local address.
            monkeypatch.setattr(google_sync, '_is_allowed_photo_url',
                                lambda url: url == f'{base}/start')
            with pytest.raises(urllib.error.HTTPError):
                google_sync._fetch_photo_bytes(f'{base}/start')
        finally:
            server.shutdown()
            server.server_close()
        assert hits == ['/start']

    def test_a_download_past_its_time_budget_is_abandoned(self, monkeypatch):
        import google_sync

        class _Trickle:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read1(self, n):
                return b'x'

        class _Opener:
            def open(self, url, timeout=None):
                return _Trickle()

        monkeypatch.setattr(google_sync, '_photo_opener', _Opener())
        monkeypatch.setattr(google_sync, '_PHOTO_DEADLINE_SECONDS', -1)
        with pytest.raises(TimeoutError):
            google_sync._fetch_photo_bytes('https://lh3.googleusercontent.com/a')


# --- Two-way sync: OAuth scope upgrade & re-consent (CL-0033) ---------------

_READONLY = ['https://www.googleapis.com/auth/contacts.readonly']
_WRITE = ['https://www.googleapis.com/auth/contacts']


def _write_token(path, scopes):
    import json
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        json.dump({
            'token': 'fake-access-token', 'refresh_token': 'r',
            'client_id': 'c', 'client_secret': 's',
            'token_uri': 'https://oauth2.googleapis.com/token',
            'scopes': scopes,
            'expiry': '2099-01-01T00:00:00Z',  # far future -> valid, no refresh
        }, f)


class TestOutageIsNotALostGrant:
    """CL-0070 (§3): a refresh that could not reach Google, or that Google
    calls temporary, keeps the token and does not send the user to reconnect.
    Only a permanent refusal (invalid_grant) is a lost grant."""

    def _expired_token(self, app):
        import json
        path = app.config['GOOGLE_TOKEN_FILE']
        _write_token(path, _WRITE)
        with open(path) as f:
            data = json.load(f)
        data['expiry'] = '2000-01-01T00:00:00Z'  # expired -> refresh runs
        with open(path, 'w') as f:
            json.dump(data, f)
        return path

    def _refresh_raises(self, monkeypatch, exc):
        from google.oauth2.credentials import Credentials

        def refresh(self, request):
            raise exc
        monkeypatch.setattr(Credentials, 'refresh', refresh)

    @pytest.mark.parametrize('exc', [
        'transport', 'retryable',
    ])
    def test_outage_keeps_token_and_reports_unreachable(self, app, monkeypatch, exc):
        import google.auth.exceptions as gae

        import google_sync
        from db import get_db
        path = self._expired_token(app)
        self._refresh_raises(monkeypatch, gae.TransportError('network down')
                             if exc == 'transport'
                             else gae.RefreshError('unavailable', retryable=True))
        assert google_sync.is_authenticated(app.config) is True
        with app.app_context():
            result = google_sync.sync_contacts(app.config, get_db(), 'US')
        assert result.error == google_sync._UNREACHABLE_MESSAGE
        assert os.path.isfile(path)

    def test_invalid_grant_is_a_lost_grant(self, app, monkeypatch):
        import google.auth.exceptions as gae

        import google_sync
        from db import get_db
        self._expired_token(app)
        self._refresh_raises(monkeypatch, gae.RefreshError(
            'invalid_grant: Token has been expired or revoked.', retryable=False))
        assert google_sync.is_authenticated(app.config) is False
        with app.app_context():
            result = google_sync.sync_contacts(app.config, get_db(), 'US')
        assert result.error == 'Not authenticated with Google.'

    def test_sync_page_offers_sync_during_an_outage(self, app, monkeypatch):
        import google.auth.exceptions as gae
        self._expired_token(app)
        # has_credentials must be true, or the page stops at "file not found".
        with open(app.config['GOOGLE_CREDENTIALS_FILE'], 'w') as f:
            f.write('{}')
        self._refresh_raises(monkeypatch, gae.TransportError('network down'))
        resp = app.test_client().get('/sync')
        assert resp.status_code == 200
        assert b'Sync Now' in resp.data
        assert b'Connect Google Account' not in resp.data

    def test_disconnect_during_an_outage_removes_the_token(self, app, monkeypatch):
        import urllib.error
        import urllib.request

        import google.auth.exceptions as gae

        import google_sync
        path = self._expired_token(app)
        self._refresh_raises(monkeypatch, gae.TransportError('network down'))
        # Without this the revoke really contacts Google (CL-0176).
        asked = []

        def unreachable(req, timeout=None):
            asked.append(req.full_url)
            raise urllib.error.URLError('down')

        monkeypatch.setattr(urllib.request, 'urlopen', unreachable)
        google_sync.revoke_credentials(app.config)
        assert asked == ['https://oauth2.googleapis.com/revoke']
        assert not os.path.isfile(path)


class TestDisconnectRevokesAtGoogle:
    """google-auth's Credentials has no revoke(); the grant is revoked by
    posting the token to Google's revoke endpoint."""

    def test_disconnect_posts_the_refresh_token_to_google(self, app, monkeypatch):
        import urllib.request

        import google_sync
        path = app.config['GOOGLE_TOKEN_FILE']
        _write_token(path, _WRITE)
        seen = []

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(req, timeout=None):
            seen.append((req.full_url, req.data))
            return _Resp()

        monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
        google_sync.revoke_credentials(app.config)
        assert seen == [('https://oauth2.googleapis.com/revoke', b'token=r')]
        assert not os.path.isfile(path)

    def test_unreachable_google_still_removes_the_token(self, app, monkeypatch):
        import urllib.error
        import urllib.request

        import google_sync
        path = app.config['GOOGLE_TOKEN_FILE']
        _write_token(path, _WRITE)

        def boom(req, timeout=None):
            raise urllib.error.URLError('down')

        monkeypatch.setattr(urllib.request, 'urlopen', boom)
        google_sync.revoke_credentials(app.config)
        assert not os.path.isfile(path)

    def test_a_bad_proxy_reply_still_removes_the_token(self, app, monkeypatch):
        import http.client
        import urllib.request

        import google_sync
        path = app.config['GOOGLE_TOKEN_FILE']
        _write_token(path, _WRITE)

        def boom(req, timeout=None):
            raise http.client.BadStatusLine('garbage')

        monkeypatch.setattr(urllib.request, 'urlopen', boom)
        google_sync.revoke_credentials(app.config)
        assert not os.path.isfile(path)


class TestDisconnectRoute:
    """The Disconnect button, end to end but for Google itself."""

    @pytest.fixture()
    def asked(self, app, monkeypatch):
        import io
        import urllib.request

        _write_token(app.config['GOOGLE_TOKEN_FILE'], _WRITE)
        urls = []

        def fake_urlopen(req, timeout=None):
            urls.append(req.full_url)
            return io.BytesIO()

        monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
        return urls

    def test_without_a_csrf_token_nothing_is_disconnected(self, app, asked):
        resp = app.test_client().post('/sync/disconnect')
        assert resp.status_code == 403
        assert asked == []
        assert os.path.isfile(app.config['GOOGLE_TOKEN_FILE'])

    def test_disconnect_revokes_and_says_so(self, app, asked):
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        resp = client.post('/sync/disconnect', data={'_csrf_token': token})
        assert resp.status_code == 302
        assert resp.headers['Location'] == '/sync'
        assert asked == ['https://oauth2.googleapis.com/revoke']
        assert not os.path.isfile(app.config['GOOGLE_TOKEN_FILE'])
        assert b'Disconnected from Google.' in client.get('/sync').data

    def test_disconnect_says_when_google_did_not_confirm(self, app, asked, monkeypatch):
        """CL-0349."""
        import urllib.request

        def down(req, timeout=None):
            raise OSError('down')

        monkeypatch.setattr(urllib.request, 'urlopen', down)
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        client.post('/sync/disconnect', data={'_csrf_token': token})
        page = client.get('/sync').data
        assert b'Google did not confirm it' in page and b'Disconnected from Google.' not in page
        assert not os.path.isfile(app.config['GOOGLE_TOKEN_FILE'])

    @pytest.mark.skipif(os.name == 'nt', reason='uses a POSIX shell')
    @pytest.mark.parametrize(('code', 'says'), [
        (0, b'Successfully'), (1, b'Authentication failed')])
    def test_a_browser_left_open_does_not_hold_up_the_sign_in(
            self, app, monkeypatch, caplog, code, says):
        """CL-0349: it can keep the script's output open long after the script."""
        import time
        monkeypatch.setattr('google_sync.has_credentials', lambda config: True)
        monkeypatch.setattr('routes.sync._auth_command', lambda frozen: [
            'sh', '-c', f'sleep 10 & echo the reason >&2; exit {code}'])
        client = app.test_client()
        client.get('/contacts/new')
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        started = time.monotonic()
        page = client.post('/sync/authorize', data={'_csrf_token': token}, follow_redirects=True)
        assert says in page.data and time.monotonic() - started < 8
        assert ('the reason' in caplog.text) == bool(code)


class TestReconsent:
    def test_no_token_neither_authenticated_nor_reconsent(self, app):
        import google_sync
        cfg = app.config
        assert google_sync.is_authenticated(cfg) is False
        assert google_sync.needs_reconsent(cfg) is False

    def test_legacy_readonly_token_needs_reconsent(self, app):
        import google_sync
        cfg = app.config
        _write_token(cfg['GOOGLE_TOKEN_FILE'], _READONLY)
        # Detected via the token file's OWN scopes, even though the app now
        # requests the write scope.
        assert google_sync.is_authenticated(cfg) is False
        assert google_sync.needs_reconsent(cfg) is True

    def test_write_scope_token_authenticated(self, app):
        import google_sync
        cfg = app.config
        _write_token(cfg['GOOGLE_TOKEN_FILE'], _WRITE)
        assert google_sync.needs_reconsent(cfg) is False
        assert google_sync.is_authenticated(cfg) is True

    def test_token_missing_scopes_key_needs_reconsent(self, app):
        import json

        import google_sync
        cfg = app.config
        path = cfg['GOOGLE_TOKEN_FILE']
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            json.dump({'token': 't', 'refresh_token': 'r', 'client_id': 'c',
                       'client_secret': 's',
                       'token_uri': 'https://oauth2.googleapis.com/token'}, f)
        assert google_sync.needs_reconsent(cfg) is True

    def test_scopes_single_source(self):
        import google_auth
        import google_sync
        assert google_auth.SCOPES is google_sync.SCOPES
        assert google_sync.SCOPES == _WRITE

    def test_sync_page_prompts_reconnect_for_legacy_token(self, app):
        # A legacy read-only token makes /sync show the reconnect prompt, not the
        # ordinary first-time authorise prompt.
        _write_token(app.config['GOOGLE_TOKEN_FILE'], _READONLY)
        # Credentials file must exist so the page passes the "setup" gate.
        os.makedirs(app.config['GOOGLE_CREDENTIALS_DIR'], exist_ok=True)
        with open(app.config['GOOGLE_CREDENTIALS_FILE'], 'w') as f:
            f.write('{}')
        resp = app.test_client().get('/sync')
        assert resp.status_code == 200
        assert b'Reconnect to Google' in resp.data
        assert b'new permission' in resp.data


def test_stylesheet_scopes_nav_and_honours_hidden():
    # CL-0089: a bare `nav` rule meant for the header bar also laid out the
    # breadcrumb (spread across the page) and the list page's navs.
    # CL-0090: .bulk-bar's display:flex beat the hidden attribute, so the
    # "0 selected" bar showed with nothing selected.
    # CL-0104: same fault on .back-to-top, which showed on every page unscrolled.
    import re
    with open(os.path.join(os.path.dirname(__file__), '..', 'static', 'style.css')) as fh:
        css = fh.read()
    assert not re.search(r'(?m)^\s*nav\s*\{', css)
    assert '.bulk-bar[hidden] { display: none; }' in css
    assert '.back-to-top[hidden] { display: none; }' in css


def test_stylesheet_images_load_under_the_csp():
    # CL-0105: default-src 'self' blocks data: images, so a data: URL here never
    # draws. The select arrow was one, leaving dropdowns with no arrow at all.
    import re
    static = os.path.join(os.path.dirname(__file__), '..', 'static')
    with open(os.path.join(static, 'style.css')) as fh:
        css = fh.read()
    assert not re.search(r'''url\(["']?data:''', css)
    arrow = re.search(r'''(?s)(?m)^select \{.*?background-image: url\(["']?([^"')]+)''', css)
    assert arrow, 'no select arrow image'
    assert os.path.isfile(os.path.join(static, arrow.group(1)))


def test_bulk_bar_appearing_moves_no_rows():
    # CL-0102: the bar sat in the page flow above the table, so the first tick
    # pushed every row down and a quick second click unticked the first box.
    # Out of the flow, showing it moves nothing.
    import re
    with open(os.path.join(os.path.dirname(__file__), '..', 'static', 'style.css')) as fh:
        css = fh.read()
    rule = re.search(r'(?m)^\.bulk-bar\s*\{([^}]*)\}', css)
    assert rule, 'no .bulk-bar rule'
    assert re.search(r'position:\s*fixed', rule.group(1))


class TestMigrationsReadAsUtf8:
    def test_init_db_on_an_ascii_locale(self, tmp_path):
        # Some migrations hold non-ASCII text. open() without an encoding used
        # the locale's, so startup failed under an ASCII or cp1252 locale.
        import subprocess
        import sys
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = (
            'import sys; sys.path.insert(0, sys.argv[2])\n'
            'from flask import Flask; import db\n'
            'app = Flask("t"); app.config["DATABASE"] = sys.argv[1]\n'
            'with app.app_context(): db.init_db()\n'
        )
        env = {
            'PATH': os.environ.get('PATH', ''),
            'LC_ALL': 'C', 'PYTHONUTF8': '0', 'PYTHONCOERCECLOCALE': '0',
        }
        result = subprocess.run(
            [sys.executable, '-X', 'utf8=0', '-E', '-c', code, str(tmp_path / 'x.db'), root],
            env=env, capture_output=True, text=True, cwd=str(tmp_path), check=False,
        )
        assert result.returncode == 0, result.stderr[-400:]
