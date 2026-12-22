"""A change made here while a sync is working on the same contact: photo uploads
(CL-0294) and deletions (CL-0295)."""

from __future__ import annotations

import io
import os
from concurrent.futures import Future, ThreadPoolExecutor, wait

import pytest
from PIL import Image

import google_sync
import models
import photos
from app import create_app
from db import get_db
from tests.test_two_way_sync import (
    _FakeService,
    _link,
    _make_dirty_edit,
    _person,
    _run_sync,
    _set_prev_sync,
)

_GOOGLE_PHOTO = {'photos': [{'url': 'https://lh3.googleusercontent.com/a'}]}


def _image(kind: str, colour: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new('RGB', (20, 20), colour).save(buf, format=kind)
    return buf.getvalue()


_GOOGLES = _image('JPEG', (200, 30, 30))
_MINE = _image('PNG', (30, 200, 30))


@pytest.fixture()
def app(tmp_path):
    creds = tmp_path / 'g'
    yield create_app({
        'TESTING': True,
        'DATABASE': str(tmp_path / 'test.db'),
        'SECRET_KEY': 'test',
        'PHOTOS_DIR': str(tmp_path / 'photos'),
        'GOOGLE_CREDENTIALS_DIR': str(creds),
        'GOOGLE_CREDENTIALS_FILE': str(creds / 'creds.json'),
        'GOOGLE_TOKEN_FILE': str(creds / 'token.json'),
    })


@pytest.fixture()
def db(app):
    with app.app_context():
        yield get_db()


def _post(app, path: str, **data) -> None:
    client = app.test_client()
    client.get('/contacts/new')
    with client.session_transaction() as s:
        data['_csrf_token'] = s['_csrf_token']
    resp = client.post(path, data=data, content_type='multipart/form-data')
    assert resp.status_code == 302


def _save(app, cid: int, image: bytes | None = None, **data) -> None:
    if image is not None:
        data['photo'] = (io.BytesIO(image), 'photo')
    _post(app, f'/contacts/{cid}', type='individual', name='Ann', **data)


def _stored(app, cid: int) -> bytes | None:
    """The bytes of the photo the database names; fails when the file is gone."""
    with app.app_context():
        ext = models.get_contact_photo_ext(get_db(), cid)
    if ext is None:
        return None
    with open(os.path.join(app.config['PHOTOS_DIR'], f'{cid}.{ext}'), 'rb') as f:
        return f.read()


def _photo_files(app) -> list[str]:
    folder = app.config['PHOTOS_DIR']
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class TestPhotoChangedDuringASync:
    """CL-0294."""

    def _sync_photo(self, app, monkeypatch, cid: int, during) -> None:
        """Fetch Google's photo, calling `during` while it downloads."""
        def fetch(url: str) -> bytes:
            during()
            return _GOOGLES
        monkeypatch.setattr(google_sync, '_fetch_photo_bytes', fetch)
        with app.app_context():
            google_sync._store_person_photo(app.config, get_db(), cid, _GOOGLE_PHOTO)

    @pytest.mark.parametrize(
        'before', [None, _image('PNG', (1, 2, 3)), _image('JPEG', (1, 2, 3))],
        ids=['no photo', 'same type', 'other type'])
    def test_an_upload_during_the_download_wins(self, app, db, monkeypatch, before):
        cid = models.create_contact(db, 'individual', 'Ann')
        if before:
            _save(app, cid, before)
        self._sync_photo(app, monkeypatch, cid, lambda: _save(app, cid, _MINE))
        assert _stored(app, cid) == _MINE
        assert _photo_files(app) == [f'{cid}.png', f'{cid}_thumb.png']

    def test_a_removal_during_the_download_wins(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Ann')
        _save(app, cid, _MINE)
        self._sync_photo(app, monkeypatch, cid, lambda: _save(app, cid, remove_photo='1'))
        assert _stored(app, cid) is None
        assert _photo_files(app) == []

    def test_a_removal_wins_when_the_file_was_already_gone(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Ann')
        _save(app, cid, _MINE)
        os.remove(os.path.join(app.config['PHOTOS_DIR'], f'{cid}.png'))
        self._sync_photo(app, monkeypatch, cid, lambda: _save(app, cid, remove_photo='1'))
        assert _stored(app, cid) is None

    def test_a_contact_deleted_during_the_download_leaves_no_file(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Ann')
        self._sync_photo(app, monkeypatch, cid, lambda: _post(app, f'/contacts/{cid}/delete'))
        assert _photo_files(app) == []

    def test_a_photo_nobody_touched_is_still_replaced(self, app, db, monkeypatch):
        cid = models.create_contact(db, 'individual', 'Ann')
        _save(app, cid, _MINE)
        self._sync_photo(app, monkeypatch, cid, lambda: None)
        assert _stored(app, cid) == _GOOGLES

    @pytest.mark.parametrize('action', ['upload', 'delete', 'bulk delete', 'merge'])
    def test_a_change_waits_for_the_sync_to_finish_storing(self, app, db, monkeypatch, action):
        """The change starts after the sync wrote its file and before it removed
        the old one, the gap in which each removed the other's file."""
        cid = models.create_contact(db, 'individual', 'Ann')
        other = models.create_contact(db, 'individual', 'Bob')
        _save(app, cid, _MINE)
        mine = _image('JPEG', (30, 200, 30))
        act = {
            'upload': lambda: _save(app, cid, mine),
            'delete': lambda: _post(app, f'/contacts/{cid}/delete'),
            'bulk delete': lambda: _post(app, '/contacts/bulk-delete', selected=str(cid)),
            'merge': lambda: _post(app, '/contacts/merge/apply', survivor_id=str(other),
                                   loser_id=str(cid), field_type='individual',
                                   field_name='Bob'),
        }[action]
        pool = ThreadPoolExecutor(max_workers=1)
        started: list[Future[None]] = []
        real_save = photos.save_photo

        def save(config, contact_id, data):
            ext = real_save(config, contact_id, data)
            if data == _GOOGLES:
                started.append(pool.submit(act))
                wait(started, timeout=1)    # long enough to finish, unless it waits
            return ext

        monkeypatch.setattr(photos, 'save_photo', save)
        self._sync_photo(app, monkeypatch, cid, lambda: None)
        started[0].result(timeout=10)
        pool.shutdown()
        if action == 'upload':
            assert _stored(app, cid) == mine
            assert _photo_files(app) == [f'{cid}.jpg', f'{cid}_thumb.jpg']
        else:
            assert db.execute('SELECT 1 FROM contacts WHERE id = ?', [cid]).fetchone() is None
            assert _photo_files(app) == []


class TestDeletedContactStaysDeleted:
    """CL-0295: Google's next delta returns every contact this app just wrote."""

    def _names(self, db) -> list[str]:
        return [r['name'] for r in db.execute('SELECT name FROM contacts ORDER BY id')]

    def _echo(self, google_id: str, name: str = 'Lee') -> dict:
        return {'connections': [_person(google_id, None, name)], 'nextSyncToken': 'T2'}

    def _push(self, app, db, monkeypatch, kind: str, moment: str) -> str:
        """Push Lee by a create or an update, deleting the contact during the
        write or once the sync is over. Returns the resourceName."""
        cid = models.create_contact(db, 'individual', 'Lee')
        # Not edited since, so the next sync does not hold it back as edited here.
        _make_dirty_edit(db, cid, '2019-01-01T00:00:00Z')
        if kind == 'update':
            _link(db, cid, 'people/lee')
            _set_prev_sync(db, '2020-01-01T00:00:00Z')
            _make_dirty_edit(db, cid)

        class _Service(_FakeService):
            def createContact(self, **kwargs):
                if moment == 'during':
                    models.delete_contact(db, cid)
                return super().createContact(**kwargs)

            def updateContact(self, **kwargs):
                if moment == 'during':
                    models.delete_contact(db, cid)
                return super().updateContact(**kwargs)

        service = _Service(get_responses={
            'people/lee': _person('people/lee', '2019-06-01T00:00:00Z', 'Lee')})
        assert _run_sync(app, db, service, monkeypatch).error is None
        assert len(service.created) + len(service.updated) == 1
        if moment == 'after':
            models.delete_contact(db, cid)
        return 'people/lee' if kind == 'update' else 'people/new1'

    @pytest.mark.parametrize('kind', ['create', 'update'])
    @pytest.mark.parametrize('moment', ['during', 'after'])
    def test_the_next_sync_adds_nothing(self, app, db, monkeypatch, kind, moment):
        google_id = self._push(app, db, monkeypatch, kind, moment)
        _run_sync(app, db, _FakeService(pull_pages=[self._echo(google_id)]), monkeypatch)
        assert self._names(db) == []

    def test_it_is_skipped_once_only(self, app, db, monkeypatch):
        google_id = self._push(app, db, monkeypatch, 'create', 'during')
        for expected in ([], ['Lee']):      # the second is a later edit on Google
            _run_sync(app, db, _FakeService(pull_pages=[self._echo(google_id)]), monkeypatch)
            assert self._names(db) == expected

    def test_a_sync_that_fails_part_way_does_not_use_up_the_skip(self, app, db, monkeypatch):
        google_id = self._push(app, db, monkeypatch, 'create', 'during')

        class _Fails(_FakeService):
            def list(self, **kwargs):
                if self._page:
                    raise OSError('network')
                return super().list(**kwargs)

        page = {**self._echo(google_id), 'nextPageToken': 'p2'}
        assert _run_sync(app, db, _Fails(pull_pages=[page]), monkeypatch).error
        _run_sync(app, db, _FakeService(pull_pages=[self._echo(google_id)]), monkeypatch)
        assert self._names(db) == []

    def test_a_contact_pushed_again_is_skipped_again(self, app, db, monkeypatch):
        """The sync that uses up one skip may push the contact and need another."""
        google_id = self._push(app, db, monkeypatch, 'update', 'neither')
        cid = db.execute('SELECT id FROM contacts').fetchone()['id']
        _make_dirty_edit(db, cid)
        service = _FakeService(
            pull_pages=[self._echo(google_id)],
            get_responses={google_id: _person(google_id, '2019-06-01T00:00:00Z', 'Lee')})
        _run_sync(app, db, service, monkeypatch)
        assert len(service.updated) == 1
        models.delete_contact(db, cid)
        _run_sync(app, db, _FakeService(pull_pages=[self._echo(google_id)]), monkeypatch)
        assert self._names(db) == []

    def test_a_contact_still_here_is_updated_as_before(self, app, db, monkeypatch):
        google_id = self._push(app, db, monkeypatch, 'create', 'neither')
        _run_sync(app, db, _FakeService(
            pull_pages=[self._echo(google_id, 'Lee Smith')]), monkeypatch)
        assert self._names(db) == ['Lee Smith']
