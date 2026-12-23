"""Web request security: Host and Origin checks, the session cookie, response
headers, the database file's mode, and a malformed CSRF token (SEC-1:
CL-0130, CL-0131, CL-0132, CL-0133, CL-0142)."""

from __future__ import annotations

import os
import stat
import sys

import pytest

from app import create_app

posix_modes_only = pytest.mark.skipif(
    sys.platform == 'win32',
    reason='Windows does not apply POSIX file modes, so 0600 cannot be checked.',
)


def _make_app(tmp_path, db_path=None):
    gcreds = tmp_path / 'gcreds'
    return create_app({
        'TESTING': True,
        'DATABASE': str(db_path or tmp_path / 'test.db'),
        'SECRET_KEY': 'test-secret',
        'GOOGLE_CREDENTIALS_DIR': str(gcreds),
        'GOOGLE_CREDENTIALS_FILE': str(gcreds / 'creds.json'),
        'GOOGLE_TOKEN_FILE': str(gcreds / 'token.json'),
    })


@pytest.fixture()
def client(tmp_path):
    return _make_app(tmp_path).test_client()


def _csrf(client) -> str:
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        return sess['_csrf_token']


def _new_contact(client, **headers):
    return client.post(
        '/contacts',
        data={'_csrf_token': _csrf(client), 'type': 'individual', 'name': 'Zoe'},
        headers=headers,
    )


class TestHostCheck:
    """CL-0130: a DNS-rebinding page reaches the app under its own host name."""

    def test_foreign_host_is_refused(self, client):
        resp = client.get('/contacts', base_url='http://evil.example:5002')
        assert resp.status_code == 400

    def test_a_post_with_a_foreign_host_is_refused_the_same_way(self, client):
        """CL-0345: it gave a bare 500."""
        resp = client.post('/contacts', base_url='http://evil.example:5002')
        assert resp.status_code == 400

    @pytest.mark.parametrize('host', ['127.0.0.1:5002', 'localhost:5002'])
    def test_loopback_host_is_served(self, client, host):
        resp = client.get('/contacts', base_url=f'http://{host}')
        assert resp.status_code == 200


class TestSessionCookie:
    """CL-0131: cookies are not separated by port, so the name must be ours."""

    def test_cookie_has_the_app_name(self, client):
        resp = client.get('/contacts/new')
        cookies = resp.headers.getlist('Set-Cookie')
        assert any(c.startswith('contact_list_session=') for c in cookies), cookies
        assert not any(c.startswith('session=') for c in cookies), cookies

    def test_foreign_origin_post_is_refused(self, client):
        resp = _new_contact(client, Origin='http://127.0.0.1:9999')
        assert resp.status_code == 403

    def test_cross_site_fetch_is_refused(self, client):
        resp = _new_contact(client, **{'Sec-Fetch-Site': 'same-site'})
        assert resp.status_code == 403

    def test_same_origin_post_is_accepted(self, client):
        resp = _new_contact(
            client, Origin='http://localhost', **{'Sec-Fetch-Site': 'same-origin'}
        )
        assert resp.status_code == 302


class TestCrossOriginResourcePolicy:
    """CL-0132: a foreign page must not be able to load our photos as images."""

    @pytest.mark.parametrize('path', ['/contacts', '/contacts/999/photo'])
    def test_header_on_every_response(self, client, path):
        resp = client.get(path)
        assert resp.headers.get('Cross-Origin-Resource-Policy') == 'same-origin'


@posix_modes_only
class TestDatabaseFileMode:
    """CL-0133: the contacts file is readable by this user only."""

    def test_new_database_is_0600(self, tmp_path):
        db_path = tmp_path / 'fresh.db'
        old = os.umask(0o022)
        try:
            _make_app(tmp_path, db_path)
        finally:
            os.umask(old)
        assert stat.S_IMODE(os.stat(db_path).st_mode) == 0o600

    def test_existing_loose_database_is_tightened(self, tmp_path):
        db_path = tmp_path / 'old.db'
        _make_app(tmp_path, db_path)
        db_path.chmod(0o644)
        _make_app(tmp_path, db_path)
        assert stat.S_IMODE(os.stat(db_path).st_mode) == 0o600

    def test_wal_and_shm_files_are_tightened(self, tmp_path):
        # Checked on the helper: SQLite deletes the WAL file when the last
        # connection closes, so after create_app it may be gone.
        import db
        db_path = tmp_path / 'old.db'
        for suffix in ('', '-wal', '-shm'):
            p = tmp_path / f'old.db{suffix}'
            p.touch()
            p.chmod(0o644)
        db._lock_db_file(str(db_path))
        for suffix in ('', '-wal', '-shm'):
            p = tmp_path / f'old.db{suffix}'
            assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, p


class TestMalformedCsrfToken:
    """CL-0142: hmac.compare_digest raises TypeError on non-ASCII str."""

    def test_non_ascii_token_is_forbidden(self, client):
        _csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': 'é', 'type': 'individual', 'name': 'Zoe',
        })
        assert resp.status_code == 403
