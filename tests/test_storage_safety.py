"""Writes that fail or race must not lose data (BUG-4, CL-0164 to CL-0170)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

import config as config_mod
import db as db_mod
import models
import photos
import settings as settings_mod
from app import create_app
from db import get_db

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def app(tmp_path):
    return create_app({
        'TESTING': True,
        'DATABASE': str(tmp_path / 'test.db'),
        'SECRET_KEY': 'test-secret',
        'GOOGLE_CREDENTIALS_DIR': str(tmp_path / 'gcreds'),
        'GOOGLE_CREDENTIALS_FILE': str(tmp_path / 'gcreds' / 'creds.json'),
        'GOOGLE_TOKEN_FILE': str(tmp_path / 'gcreds' / 'token.json'),
    })


@pytest.fixture()
def client(app):
    return app.test_client()


def _csrf(client) -> str:
    client.get('/contacts')
    with client.session_transaction() as sess:
        return sess['_csrf_token']


def _image(fmt: str, colour: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new('RGB', (400, 400), colour).save(buf, format=fmt)
    return buf.getvalue()


def _contact_with_png(app, name: str = 'Ada') -> int:
    with app.app_context():
        db = get_db()
        cid = models.create_contact(db, 'individual', name)
        models.set_contact_photo(db, cid, photos.save_photo(app.config, cid, _image('PNG')))
        db.commit()
        return cid


def _files(app) -> list[str]:
    return sorted(os.listdir(app.config['PHOTOS_DIR']))


def _upload(client, cid: int, data: bytes):
    return client.post(f'/contacts/{cid}', data={
        '_csrf_token': _csrf(client), 'type': 'individual', 'name': 'Ada',
        'photo': (io.BytesIO(data), 'new.img'),
    }, content_type='multipart/form-data')


class TestLockedPhotoFile:
    """CL-0164: the change is already saved when the photo file is removed."""

    @pytest.fixture(autouse=True)
    def _locked(self, monkeypatch):
        def locked(*args, **kwargs):
            raise PermissionError('locked')
        monkeypatch.setattr(photos, 'delete_photo', locked)

    def test_merge(self, app, client):
        keep, lose = _contact_with_png(app), _contact_with_png(app, 'Ada L')
        resp = client.post('/contacts/merge/apply', data={
            '_csrf_token': _csrf(client), 'survivor_id': str(keep), 'loser_id': [str(lose)],
            'field_type': 'individual', 'field_name': 'Ada', 'cf_count': '0',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Merged 2 contacts into one.' in resp.data

    def test_delete(self, app, client):
        cid = _contact_with_png(app)
        resp = client.post(f'/contacts/{cid}/delete', data={'_csrf_token': _csrf(client)})
        assert resp.status_code == 302

    def test_bulk_delete(self, app, client):
        cid = _contact_with_png(app)
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': _csrf(client), 'selected': [str(cid)]}, follow_redirects=True)
        assert b'Deleted 1 contact.' in resp.data

    def test_remove_photo(self, app, client):
        cid = _contact_with_png(app)
        resp = client.post(f'/contacts/{cid}', data={
            '_csrf_token': _csrf(client), 'type': 'individual', 'name': 'Ada',
            'remove_photo': '1'})
        assert resp.status_code == 302
        with app.app_context():
            assert models.get_contact_photo_ext(get_db(), cid) is None


class TestReplacedPhoto:
    def test_failed_thumbnail_write_does_not_show_the_old_picture(self, app, monkeypatch):
        """CL-0165."""
        cid = _contact_with_png(app)
        real = photos._atomic_write

        def fail_thumb(directory, prefix, final, data):
            if '_thumb' in os.path.basename(final):
                raise OSError('disk full')
            real(directory, prefix, final, data)

        monkeypatch.setattr(photos, '_atomic_write', fail_thumb)
        photos.save_photo(app.config, cid, _image('PNG', (30, 30, 200)))
        assert photos.avatar_filename(app.config, cid, 'png') == f'{cid}.png'

    def test_a_locked_old_thumbnail_is_not_served(self, app, monkeypatch):
        """CL-0165: the old thumbnail can be neither replaced nor removed."""
        cid = _contact_with_png(app)
        thumb = os.path.join(app.config['PHOTOS_DIR'], f'{cid}_thumb.png')
        os.utime(thumb, (1, 1))
        real = photos._remove_quietly
        real_write = photos._atomic_write

        def locked(path):
            if path == thumb:
                raise PermissionError('locked')
            real(path)

        def locked_write(directory, prefix, final, data):
            if final == thumb:
                raise PermissionError('locked')
            real_write(directory, prefix, final, data)

        monkeypatch.setattr(photos, '_remove_quietly', locked)
        monkeypatch.setattr(photos, '_atomic_write', locked_write)
        photos.save_photo(app.config, cid, _image('PNG', (30, 30, 200)))
        assert photos.avatar_filename(app.config, cid, 'png') == f'{cid}.png'

    def test_failed_database_write_keeps_the_old_photo(self, app, client, monkeypatch):
        """CL-0166."""
        cid = _contact_with_png(app)

        def boom(*args, **kwargs):
            raise RuntimeError('database write failed')

        monkeypatch.setattr('routes.contacts.set_contact_photo', boom)
        with pytest.raises(RuntimeError):
            _upload(client, cid, _image('JPEG'))
        assert f'{cid}.png' in _files(app)
        assert client.get(f'/contacts/{cid}/photo').status_code == 200

    def test_upload_of_another_type_removes_the_old_files(self, app, client):
        cid = _contact_with_png(app)
        assert _upload(client, cid, _image('JPEG')).status_code == 302
        assert _files(app) == [f'{cid}.jpg', f'{cid}_thumb.jpg']

    def test_upload_of_the_same_type_keeps_the_new_files(self, app, client):
        cid = _contact_with_png(app)
        assert _upload(client, cid, _image('PNG', (1, 2, 3))).status_code == 302
        assert _files(app) == [f'{cid}.png', f'{cid}_thumb.png']

    def _sync_jpeg(self, app, monkeypatch, cid: int) -> None:
        import google_sync
        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', lambda url: _image('JPEG'))
        with app.app_context():
            google_sync._store_person_photo(app.config, get_db(), cid, {
                'photos': [{'url': 'https://lh3.googleusercontent.com/a'}]})

    def test_google_photo_of_another_type_removes_the_old_files(self, app, monkeypatch):
        cid = _contact_with_png(app)
        self._sync_jpeg(app, monkeypatch, cid)
        assert _files(app) == [f'{cid}.jpg', f'{cid}_thumb.jpg']
        with app.app_context():   # a new connection: the row is committed
            assert models.get_contact_photo_ext(get_db(), cid) == 'jpg'

    def test_google_photo_with_a_failed_database_write_keeps_the_old(self, app, monkeypatch):
        cid = _contact_with_png(app)

        def boom(*args, **kwargs):
            raise RuntimeError('database write failed')

        monkeypatch.setattr(models, 'set_photo_source', boom)
        with pytest.raises(RuntimeError):
            self._sync_jpeg(app, monkeypatch, cid)
        assert f'{cid}.png' in _files(app)


class TestTwoStartsTogether:
    """CL-0167."""

    def test_the_other_copy_finishes_first(self, app, tmp_path, monkeypatch):
        app.config['DATABASE'] = str(tmp_path / 'fresh.db')
        real = os.listdir
        calls = []

        def listdir_after_the_other_copy(path):
            calls.append(path)
            if len(calls) == 1:
                with app.app_context():
                    db_mod.init_db()
            return real(path)

        monkeypatch.setattr(db_mod.os, 'listdir', listdir_after_the_other_copy)
        with app.app_context():
            db_mod.init_db()
            rows = get_db().execute('SELECT filename FROM schema_version').fetchall()
        assert len(calls) == 2
        assert len(rows) == len(list((ROOT / 'migrations').glob('*.sql')))

    def test_waits_for_the_other_copy_to_finish(self, app, tmp_path):
        path = str(tmp_path / 'fresh.db')
        other = db_mod.sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        other.execute('PRAGMA journal_mode=WAL')
        other.execute('CREATE TABLE schema_version (filename TEXT PRIMARY KEY, applied_at TEXT)')
        other.execute('BEGIN IMMEDIATE')
        other.executemany('INSERT INTO schema_version (filename) VALUES (?)',
                          [(p.name,) for p in (ROOT / 'migrations').glob('*.sql')])
        app.config['DATABASE'] = path
        timer = threading.Timer(0.3, other.execute, ['COMMIT'])
        timer.start()
        with app.app_context():
            db_mod.init_db()       # must wait, then find nothing to do
            assert get_db().execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'contacts'").fetchone() is None
        timer.join()
        other.close()

    def test_an_up_to_date_database_needs_no_write_lock(self, app):
        other = db_mod.sqlite3.connect(app.config['DATABASE'], isolation_level=None)
        other.execute('BEGIN IMMEDIATE')
        with app.app_context():
            get_db().execute('PRAGMA busy_timeout=0')
            db_mod.init_db()       # must not raise
        other.close()

    def test_opening_while_the_other_copy_writes(self, app, tmp_path):
        """SQLite refuses the switch to WAL at once, without its busy wait."""
        path = str(tmp_path / 'fresh.db')
        other = db_mod.sqlite3.connect(path, isolation_level=None)
        other.execute('BEGIN IMMEDIATE')
        other.execute('CREATE TABLE theirs (a TEXT)')
        app.config['DATABASE'] = path
        with app.app_context():
            db = get_db()          # must not raise
            other.execute('COMMIT')
            assert db.execute('SELECT COUNT(*) FROM theirs').fetchone()[0] == 0
        other.close()

    def test_a_failed_migration_leaves_nothing_behind(self, app, tmp_path, monkeypatch):
        folder = tmp_path / 'migrations'
        folder.mkdir()
        (folder / '001.sql').write_text(
            '-- a note; with a semicolon\nCREATE TABLE one (a TEXT);\nINSERT INTO missing VALUES (1);\n')
        app.config['DATABASE'] = str(tmp_path / 'fresh.db')
        monkeypatch.setattr(db_mod, 'resource_path', lambda name: str(folder))
        with app.app_context():
            with pytest.raises(db_mod.sqlite3.OperationalError):
                db_mod.init_db()
            tables = get_db().execute('SELECT name FROM sqlite_master').fetchall()
            assert get_db().execute('SELECT COUNT(*) FROM schema_version').fetchone()[0] == 0
        assert 'one' not in [t['name'] for t in tables]

    def test_backfill_when_the_other_copy_filled_the_rows(self, app, monkeypatch):
        with app.app_context():
            db = get_db()
            cid = models.create_contact(db, 'individual', 'Ada')
            db.execute('DELETE FROM contact_lookup')
            db.commit()
            real = models._first_letter

            def other_copy_first(name):
                with app.app_context():
                    other = get_db()
                    other.execute(
                        'INSERT OR IGNORE INTO contact_lookup (contact_id, letter, name_key) '
                        "VALUES (?, 'A', 'ada')", [cid])
                    other.commit()
                return real(name)

            monkeypatch.setattr(models, '_first_letter', other_copy_first)
            models.backfill_lookup(db)
            assert db.execute('SELECT COUNT(*) FROM contact_lookup').fetchone()[0] == 1


def test_failed_phone_key_rebuild_leaves_the_region_unchanged(app, monkeypatch):
    """CL-0168."""
    def boom(*args, **kwargs):
        raise RuntimeError('rebuild failed')

    monkeypatch.setattr(models, 'rebuild_phone_keys', boom)
    with app.app_context():
        db = get_db()
        before = settings_mod.get_settings(db)['phone_region']
        new = 'US' if before != 'US' else 'GB'
        with pytest.raises(RuntimeError):
            settings_mod.update_settings(db, {'phone_region': new})
        assert settings_mod.get_settings(db)['phone_region'] == before


def test_region_change_locks_before_its_first_read(app):
    """CL-0168: a contact saved between the read and the write would keep a key
    made under the old region."""
    other = db_mod.sqlite3.connect(app.config['DATABASE'], isolation_level=None, timeout=0)
    refused = []

    def on_statement(sql: str) -> None:
        if sql.startswith('SELECT value FROM settings'):
            try:
                other.execute("INSERT INTO contacts (type, name) VALUES ('individual', 'X')")
            except db_mod.sqlite3.OperationalError as exc:
                refused.append(str(exc))

    with app.app_context():
        db = get_db()
        db.set_trace_callback(on_statement)
        assert settings_mod.update_settings(db, {'phone_region': 'US'}) == []
    other.close()
    assert refused and set(refused) == {'database is locked'}


def test_failed_token_write_keeps_the_old_file(tmp_path, monkeypatch):
    """CL-0169."""
    target = tmp_path / 'token.json'
    target.write_text('old')
    real = os.fdopen

    def full_disk(fd, *args, **kwargs):
        handle = real(fd, *args, **kwargs)

        class Full:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                handle.close()

            def write(self, text):
                raise OSError('disk full')

        return Full()

    monkeypatch.setattr(config_mod.os, 'fdopen', full_disk)
    with pytest.raises(OSError):
        config_mod.write_private_text(str(target), 'new')
    assert target.read_text() == 'old'
    assert os.listdir(tmp_path) == ['token.json']


@pytest.mark.parametrize(('value', 'expected'), [('', 'contacts.db'), ('/x/y.db', 'y.db')])
def test_empty_database_setting_uses_the_default(tmp_path, value, expected):
    """CL-0170. A new process, because Config reads the setting at import."""
    out = subprocess.run(
        [sys.executable, '-c', 'import config; print(config.Config.DATABASE)'],
        cwd=ROOT, capture_output=True, text=True, check=True,
        env={**os.environ, 'HOME': str(tmp_path), 'CONTACT_LIST_DB': value})
    assert os.path.basename(out.stdout.strip()) == expected
