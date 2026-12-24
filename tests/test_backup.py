"""Backups and restoring them (CL-0301). Each test names the rule of
docs/specs/CL-0301-backup-and-restore.md it holds."""
from __future__ import annotations

import datetime
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest
from PIL import Image

import backup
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

ROOT = Path(__file__).resolve().parent.parent


def _image(kind: str, colour: tuple[int, int, int]) -> bytes:
    out = io.BytesIO()
    Image.new('RGB', (8, 8), colour).save(out, kind)
    return out.getvalue()


RED, BLUE = _image('PNG', (255, 0, 0)), _image('JPEG', (0, 0, 255))


def _contact(app, db, name: str, photo: bytes | None = None, **fields) -> int:
    cid = models.create_contact(db, 'individual', name, **fields)
    if photo:
        models.set_contact_photo(db, cid, photos.save_photo(app.config, cid, photo))
        db.commit()
    return cid


def _names(folder: str) -> list[str]:
    return [b.name for b in backup.list_backups(folder)]


def _back_up(app) -> str:
    before = set(_names(app.config['BACKUPS_DIR']))
    backup.make_backup(app.config, app.extensions['backups'])
    return (set(_names(app.config['BACKUPS_DIR'])) - before).pop()


def _contents(app, db) -> dict:
    """Everything a restore must bring back, and every photo file."""
    tables = ('contacts', 'custom_fields', 'tags', 'contact_tags', 'contact_favourites',
              'settings', 'contact_photos')
    folder = Path(app.config['PHOTOS_DIR'])
    return {
        **{t: sorted(tuple(r) for r in db.execute(f'SELECT * FROM {t}')) for t in tables},
        'files': {p.name: p.read_bytes() for p in folder.iterdir()
                  if '_thumb' not in p.name},
    }


def _files(folder: str) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in Path(folder).iterdir()
            if p.is_file() and p.name != 'lock.db'}


def _repack(path: str, change) -> None:
    """Rewrite a backup with `change(entries)` applied to its {name: bytes}."""
    with zipfile.ZipFile(path) as archive:
        entries = {n: archive.read(n) for n in archive.namelist()}
    change(entries)
    with zipfile.ZipFile(path, 'w') as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


@pytest.fixture()
def folder(app) -> str:
    return app.config['BACKUPS_DIR']


# --- Making and keeping --------------------------------------------------------


def test_backup_holds_only_contacts_and_photos(app, db, folder):
    """INV-1."""
    cid = _contact(app, db, 'Ann', RED)
    secrets = Path(app.config['GOOGLE_CREDENTIALS_DIR'])
    for name in ('credentials.json', 'token.json', 'secret_key'):
        (secrets / name).write_text('MARKER-' + name)
    with zipfile.ZipFile(os.path.join(folder, _back_up(app))) as archive:
        assert sorted(archive.namelist()) == ['contacts.db', 'manifest.json', f'photos/{cid}.png']
        assert not any(b'MARKER-' in archive.read(n) for n in archive.namelist())
        assert json.loads(archive.read('manifest.json'))['contacts'] == 1


@pytest.mark.parametrize('step', ['copy', 'write', 'read back', 'rename'])
def test_failed_backup_changes_nothing(app, db, folder, monkeypatch, step):
    """INV-2."""
    _contact(app, db, 'Ann', RED)
    _back_up(app)
    before = _files(folder)

    def fail(*args, **kwargs):
        raise OSError('no')

    with monkeypatch.context() as patch:
        if step == 'copy':
            patch.setattr(backup, '_copy_database', fail)
        elif step == 'write':
            patch.setattr(zipfile.ZipFile, 'writestr', fail)
        elif step == 'read back':
            patch.setattr(zipfile.ZipFile, 'testzip', lambda self: 'contacts.db')
        else:
            patch.setattr(os, 'replace', fail)
        with pytest.raises((OSError, backup.BackupError)):
            backup.make_backup(app.config, app.extensions['backups'])
    assert _files(folder) == before


def test_prune_keeps_its_own_counts(app, db, folder):
    """INV-3."""
    _contact(app, db, 'Ann')
    source = Path(folder, _back_up(app))
    future = [f'contact-list-2099-01-{day:02}T000000Z-daily.zip' for day in range(1, 16)]
    others = ['contact-list-2020-01-01T000000Z-daily (copy).zip', 'holiday.zip']
    for name in future + others:
        Path(folder, name).write_bytes(source.read_bytes())
    damaged = 'contact-list-2020-01-01T000000Z-daily.zip'
    Path(folder, damaged).write_bytes(b'not a zip')

    backup.make_daily(app.config, backup.DailyState())
    daily = [b.name for b in backup.list_backups(folder) if b.kind == 'daily' and not b.damaged]
    today = datetime.datetime.now(datetime.UTC).date().isoformat()
    assert len(daily) == 14
    assert daily[-1].startswith(f'contact-list-{today}'), 'the new one is kept'
    assert daily[:-1] == sorted(future, reverse=True)[:13]
    for name in [*others, damaged, source.name]:
        assert Path(folder, name).exists()


def _get(app, path: str = '/contacts'):
    """The response before it is closed, as the server has it."""
    return app.test_client().get(path, buffered=False)


def test_daily_copy_follows_the_first_page(app, db, folder):
    """INV-4."""
    app.config['AUTO_BACKUP'] = True
    _get(app).close()
    assert _names(folder) == [], 'an empty address book makes none'
    cid = _contact(app, db, 'Ann', RED)
    _get(app, f'/contacts/{cid}/photo').close()
    assert _names(folder) == [], 'a photo makes none'
    _get(app, '/contacts/export').close()
    assert _names(folder) == [], 'only a page makes one'
    page = _get(app)
    assert b'Ann' in page.get_data()
    assert _names(folder) == [], 'the page comes first'
    page.close()
    assert [b.kind for b in backup.list_backups(folder)] == ['daily']
    _get(app).close()
    assert len(_names(folder)) == 1


def test_failed_daily_copy_is_shown(app, db, folder, monkeypatch):
    """INV-5."""
    app.config['AUTO_BACKUP'] = True
    _contact(app, db, 'Ann')
    Path(folder).rmdir()
    Path(folder).write_text('in the way')
    _get(app).close()
    page = _get(app, '/about')
    assert page.status_code == 200
    assert b'The automatic backup did not work: the folder cannot be written.' in page.get_data()
    page.close()
    Path(folder).unlink()
    monkeypatch.setattr(app.extensions['backups'], 'retry_at', 0.0)
    _get(app).close()
    assert b'did not work' not in _get(app, '/about').get_data()


def test_backups_are_private(app, db, folder, monkeypatch):
    """INV-14."""
    if os.name == 'nt':
        pytest.skip('Windows has no such modes')
    _contact(app, db, 'Ann', RED)
    seen: dict[str, int] = {}

    def look(*args) -> None:
        for path in Path(folder).rglob('*'):
            seen[str(path.relative_to(folder))] = stat.S_IMODE(path.stat().st_mode)

    old = os.umask(0)
    try:
        name = _back_up(app)
        monkeypatch.setattr(backup, '_swap_photos', look)
        backup.restore(app.config, db, name)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    folders = {'restoring', os.path.join('restoring', 'photos')}
    assert folders < set(seen)
    assert {p: oct(m) for p, m in seen.items() if m != (0o700 if p in folders else 0o600)} == {}


# --- Restoring -----------------------------------------------------------------


def _change_everything(app, db, keep: int, gone: int) -> None:
    models.update_contact(db, keep, 'individual', 'Changed')
    models.set_contact_photo(db, keep, photos.save_photo(app.config, keep, BLUE))
    photos.delete_photo(app.config, keep, 'png')
    db.commit()
    models.delete_contact(db, gone)
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('theme', 'nord')")
    db.commit()
    _contact(app, db, 'New', RED)


@pytest.fixture()
def two(app, db) -> tuple[int, int]:
    return (_contact(app, db, 'Ann', RED, tags=['gym'], custom_fields=[('Nick', 'A')]),
            _contact(app, db, 'Ben'))


def test_restore_and_undo(app, db, two):
    """INV-6."""
    old = _contents(app, db)
    name = _back_up(app)
    _change_everything(app, db, *two)
    new = _contents(app, db)
    assert backup.restore(app.config, db, name) == 2
    assert _contents(app, db) == old
    thumbs = [p for p in os.listdir(app.config['PHOTOS_DIR']) if '_thumb' in p]
    assert thumbs == [], 'a thumbnail of a replaced photo'
    undo = next(b.name for b in backup.list_backups(app.config['BACKUPS_DIR'])
                if b.kind == 'before-restore')
    assert backup.restore(app.config, db, undo) == 2
    assert _contents(app, db) == new


def _newer(entries: dict[str, bytes], tmp_path: Path) -> None:
    path = tmp_path / 'newer.db'
    path.write_bytes(entries['contacts.db'])
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO schema_version (filename) VALUES ('999_later.sql')")
    db.close()
    entries['contacts.db'] = path.read_bytes()


@pytest.mark.parametrize(('case', 'message'), [
    ('not listed', 'no longer in the list'), ('flipped byte', 'damaged'),
    ('extra entry', 'damaged'), ('not an image', 'damaged'),
    ('newer version', 'newer version'), ('newer format', 'newer version'),
    ('sync running', 'sync is running'),
    ('no safety copy', 'no'), ('unreadable photo', 'photo of Ann cannot be read'),
])
def test_refused_restore_changes_nothing(app, db, folder, two, tmp_path, monkeypatch,
                                         case, message):
    """INV-7."""
    name = _back_up(app)
    path = os.path.join(folder, name)
    photo = f'photos/{two[0]}.png'
    if case == 'not listed':
        name = '../x.zip'
        Path(folder, name).write_bytes(Path(path).read_bytes())
    elif case == 'flipped byte':
        data = bytearray(Path(path).read_bytes())
        data[data.index(RED) + 20] ^= 1
        Path(path).write_bytes(data)
    elif case == 'extra entry':
        _repack(path, lambda e: e.update({'../evil': b'x'}))
    elif case == 'not an image':
        _repack(path, lambda e: e.update({photo: b'<svg>'}))
    elif case == 'newer version':
        _repack(path, lambda e: _newer(e, tmp_path))
    elif case == 'newer format':
        _repack(path, lambda e: e.update({'manifest.json': e['manifest.json'].replace(
            b'"format": 1', b'"format": 2')}))
    elif case == 'sync running':
        lock = threading.Lock()
        lock.acquire()
        monkeypatch.setattr(google_sync, '_sync_lock', lock)
    elif case == 'no safety copy':
        def fail(*args):
            raise OSError('no')
        monkeypatch.setattr(backup, '_copy_database', fail)
    models.update_contact(db, two[1], 'individual', 'Edited since')
    before = _contents(app, db)
    if case == 'unreadable photo':
        original = Path(app.config['PHOTOS_DIR'], f'{two[0]}.png')
        original.rename(tmp_path / 'aside')
        original.mkdir()    # opening it is an error other than "not found"
    with pytest.raises((backup.BackupError, OSError), match=message):
        backup.restore(app.config, db, name)
    if case == 'unreadable photo':
        original.rmdir()
        (tmp_path / 'aside').rename(original)
    assert _contents(app, db) == before
    assert not os.path.exists(os.path.join(folder, 'restoring'))


@pytest.mark.parametrize('data', [b'', b'not a picture', RED + b'x' * photos.MAX_PHOTO_BYTES],
                         ids=['empty', 'damaged', 'too large'])
def test_a_damaged_photo_does_not_spoil_the_backup(app, db, folder, two, data):
    """CL-0329: the backup used to be made, and then refused."""
    whole = _contact(app, db, 'Cas', BLUE)
    Path(app.config['PHOTOS_DIR'], f'{two[0]}.png').write_bytes(data)
    name = _back_up(app)
    with zipfile.ZipFile(os.path.join(folder, name)) as archive:
        assert [n for n in archive.namelist() if n.startswith('photos/')] == [
            f'photos/{whole}.jpg']
    models.update_contact(db, two[1], 'individual', 'Edited since')
    backup.restore(app.config, db, name)
    assert models.get_contact(db, two[1])['name'] != 'Edited since'


def test_older_backup_is_migrated(app, db, folder, tmp_path):
    """INV-8."""
    _contact(app, db, 'Now')
    name = _back_up(app)
    path = tmp_path / 'old.db'
    old = sqlite3.connect(path)
    old.execute('CREATE TABLE schema_version (filename TEXT PRIMARY KEY, applied_at TEXT)')
    for file in sorted((ROOT / 'migrations').iterdir())[:10]:
        old.executescript(file.read_text())
        old.execute('INSERT INTO schema_version (filename) VALUES (?)', [file.name])
    old.execute("INSERT INTO contacts (type, name, phone) VALUES ('individual', 'Older', '1')")
    old.execute("INSERT INTO custom_fields (contact_id, field_name, field_value) "
                "VALUES (1, 'Phone 2', '+27 11 555 0001')")
    old.commit()
    old.close()
    _repack(os.path.join(folder, name), lambda e: e.update({'contacts.db': path.read_bytes()}))
    backup.restore(app.config, db, name)
    assert [r['name'] for r in db.execute('SELECT name FROM contacts')] == ['Older']
    applied = {r['filename'] for r in db.execute('SELECT filename FROM schema_version')}
    assert applied == {f.name for f in (ROOT / 'migrations').iterdir()}
    assert models.list_contacts(db, search='older')[1] == 1
    assert models.get_extras(db, 1)[0]['match_key'] == '+27115550001'


# --- Killed and failed restores ------------------------------------------------

_CHILD = '''
import os, sqlite3, sys
import backup, photos
db_path, backups, pictures, name, point = sys.argv[1:]
config = {'DATABASE': db_path, 'BACKUPS_DIR': backups, 'PHOTOS_DIR': pictures}
die = lambda *args, **kwargs: os._exit(7)
if point == 'before ready':
    backup.write_private_text = die
elif point == 'after ready':
    backup._swap_database = die
elif point == 'after the database':
    backup._swap_photos = die
elif point == 'half the photos':
    real = photos._atomic_write
    def once(*args):
        real(*args)
        os._exit(7)
    photos._atomic_write = once
live = sqlite3.connect(db_path)
live.row_factory = sqlite3.Row
backup.restore(config, live, name)
'''


def _killed_restore(app, name: str, point: str) -> None:
    done = subprocess.run(
        [sys.executable, '-c', _CHILD, app.config['DATABASE'], app.config['BACKUPS_DIR'],
         app.config['PHOTOS_DIR'], name, point],
        cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 7, done.stderr


def _start_again(app):
    return create_app({key: app.config[key] for key in (
        'TESTING', 'DATABASE', 'SECRET_KEY', 'GOOGLE_CREDENTIALS_DIR',
        'GOOGLE_CREDENTIALS_FILE', 'GOOGLE_TOKEN_FILE')})


@pytest.mark.parametrize('point', [
    'before ready', 'after ready', 'after the database', 'half the photos'])
def test_killed_restore(app, db, folder, two, point):
    """INV-9."""
    _contact(app, db, 'Cal', BLUE)
    old = _contents(app, db)
    name = _back_up(app)
    _change_everything(app, db, *two)
    new = _contents(app, db)
    _killed_restore(app, name, point)
    again = _start_again(app)
    with again.app_context():
        assert _contents(again, get_db()) == (new if point == 'before ready' else old)
    assert not os.path.exists(os.path.join(folder, 'restoring'))
    assert again.extensions['backups'].notices() == []


def test_restore_is_left_alone_and_its_source_kept(app, db, folder, two):
    """INV-15."""
    data = Path(folder, _back_up(app)).read_bytes()
    oldest = 'contact-list-2020-01-01T000000Z-manual.zip'
    Path(folder, oldest).write_bytes(data)
    for day in range(1, 6):
        for kind in ('manual', 'before-restore'):
            Path(folder, f'contact-list-2099-01-0{day}T000000Z-{kind}.zip').write_bytes(data)
    _killed_restore(app, oldest, 'after ready')
    ready = Path(folder, 'restoring', 'ready')
    spared = json.loads(ready.read_text())
    assert spared[0] == oldest

    with backup._backup_lock(folder):       # the first copy of the app, still restoring
        assert backup.finish_restore(app.config)
    assert ready.exists()
    assert backup.finish_restore(app.config)
    assert not ready.exists()
    kept = backup.list_backups(folder)
    assert set(spared) <= {b.name for b in kept}
    assert {k: sum(b.kind == k for b in kept) for k in ('manual', 'before-restore')} == {
        'manual': 5, 'before-restore': 5}


def test_failed_restore_is_not_repeated(app, db, folder, two, client, monkeypatch):
    """INV-10."""
    name = _back_up(app)

    def fail(*args):
        raise OSError('no')

    with monkeypatch.context() as patch:
        patch.setattr(backup, '_swap_photos', fail)
        # As when a file in the folder is locked: `ready` must go even so.
        patch.setattr(backup.shutil, 'rmtree', lambda *args, **kwargs: None)
        page = _post(client, '/settings/restore', name=name)
    assert b'The restore did not finish.' in page.data
    models.update_contact(db, two[0], 'individual', 'Edited afterwards')
    again = _start_again(app)
    with again.app_context():
        assert models.get_contact(get_db(), two[0])['name'] == 'Edited afterwards'
    assert b'did not finish' not in _post(client, '/settings/restore', name=name).data


# --- The next sync -------------------------------------------------------------

LONG_AGO = '2020-01-01T00:00:00Z'


def _full_list(*people) -> _FakeService:
    return _FakeService(pull_pages=[{'connections': list(people), 'nextSyncToken': 'T'}])


class _Gone(Exception):
    status_code, content = 404, b''


def test_sync_after_restore_deletes_nothing(app, db, monkeypatch):
    """INV-11."""
    cid = _contact(app, db, 'Ann', emails=[('ann@x.com', '')])
    ben = _contact(app, db, 'Ben')
    _link(db, cid, 'people/ann')
    _link(db, ben, 'people/ben')
    models.record_google_seen(db, ['people/ann', 'people/ben'])
    _set_prev_sync(db, LONG_AGO)
    for contact in (cid, ben):
        _make_dirty_edit(db, contact, '2019-01-01T00:00:00Z')
    db.execute("UPDATE sync_state SET sync_token = 'OLD'")
    db.commit()
    name = _back_up(app)
    models.delete_contact(db, cid)      # as a sync does once Google has no such contact

    backup.restore(app.config, db, name)
    assert db.execute('SELECT sync_token FROM sync_state').fetchone()[0] is None

    class _Without(_FakeService):
        def get(self, resourceName=None, personFields=None):
            raise _Gone

    listed = [{'connections': [_person('people/ben', '2019-06-01T00:00:00Z', 'Ben')],
               'nextSyncToken': 'T'}]
    first, second = _Without(listed), _FakeService(listed)
    result = _run_sync(app, db, first, monkeypatch)
    assert (result.deleted, first.created) == (0, [])
    assert models.get_contact(db, cid)['google_id'] is None
    _run_sync(app, db, second, monkeypatch)
    assert len(second.created) == 1
    assert models.get_contact(db, cid)['google_id'] == 'people/new1'


@pytest.mark.parametrize('case', ['still here', 'deleted here', 'reconnected', 'renamed'])
def test_sync_after_restore_makes_no_duplicates(app, db, monkeypatch, case):
    """INV-12."""
    cid = _contact(app, db, 'Ann Lee', emails=[('ann@x.com', '')])
    _set_prev_sync(db, LONG_AGO)
    if case == 'renamed':
        _link(db, cid, 'people/old')
    name = _back_up(app)
    # Since the backup: a sync sent Ann to Google, or Google renamed her there.
    _link(db, cid, 'people/ann')
    copy = {**_person('people/ann', '2019-06-01T00:00:00Z'),
            'names': [{'unstructuredName': 'Ann Lee', 'displayName': 'Ann Lee'}],
            'emailAddresses': [{'value': 'ann@x.com'}]}
    if case == 'still here':
        models.update_contact(db, cid, 'individual', 'Ann Lee', [('new@x.com', '')])
        copy['emailAddresses'] = [{'value': 'new@x.com'}]
    elif case in ('deleted here', 'reconnected'):
        models.delete_contact(db, cid)
    backup.restore(app.config, db, name)
    if case == 'reconnected':
        models.forget_google_account(db)
    db.execute('UPDATE creates_sent SET sent_at = ?', [LONG_AGO])
    db.commit()
    service = _full_list(copy)
    service.get_responses = {'people/ann': copy}
    _run_sync(app, db, service, monkeypatch)
    assert service.created == []
    rows = db.execute('SELECT id, google_id FROM contacts').fetchall()
    assert [tuple(r) for r in rows] == [(cid, 'people/ann')]


def test_an_id_is_never_used_again(app, db):
    """§4.6, sqlite_sequence: an old open tab must not show another person."""
    _contact(app, db, 'Ann')
    name = _back_up(app)
    since = _contact(app, db, 'Ben')
    backup.restore(app.config, db, name)
    assert _contact(app, db, 'Cal') > since


def test_an_id_is_never_used_again_after_an_empty_backup(app, db):
    """CL-0342: such a backup has no row to raise."""
    name = _back_up(app)
    since = _contact(app, db, 'Ann')
    backup.restore(app.config, db, name)
    assert _contact(app, db, 'Cal') > since


# --- Smaller faults (CL-0342) --------------------------------------------------


@pytest.mark.parametrize('stuck', ['ready', 'photo'])
def test_a_file_that_cannot_be_removed_does_not_fail_the_restore(
        app, db, folder, two, monkeypatch, stuck):
    name = _back_up(app)
    extra = _contact(app, db, 'Cal', BLUE)
    real = os.remove

    def remove(path, *args, **kwargs):
        if os.path.basename(path) == (stuck if stuck == 'ready' else f'{extra}.jpg'):
            raise PermissionError('in use')
        real(path, *args, **kwargs)

    monkeypatch.setattr(backup.os, 'remove', remove)
    monkeypatch.setattr(backup.time, 'sleep', lambda _seconds: None)
    assert backup.restore(app.config, db, name) == 2
    assert not os.path.exists(os.path.join(folder, 'restoring'))


def test_ctrl_c_while_finishing_leaves_the_rest_for_the_next_start(
        app, db, folder, two, monkeypatch):
    old = _contents(app, db)
    name = _back_up(app)
    _change_everything(app, db, *two)
    _killed_restore(app, name, 'after ready')

    def stop(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(backup, '_swap_photos', stop)
        with pytest.raises(KeyboardInterrupt):
            backup.finish_restore(app.config)
    again = _start_again(app)
    with again.app_context():
        assert _contents(again, get_db()) == old


def test_the_failure_notice_goes_once_there_is_a_copy(app, db, two, monkeypatch):
    state = app.extensions['backups']

    def fail(*args):
        raise OSError('no')

    with monkeypatch.context() as patch:
        patch.setattr(backup, '_prune', fail)       # the copy itself was made
        backup.make_daily(app.config, state)
    assert state.failure
    backup.make_daily(app.config, state)
    assert state.failure == ''


def test_a_clock_before_1980_is_explained(app, client, two, monkeypatch):
    monkeypatch.setattr(backup, '_now', lambda: datetime.datetime(1970, 1, 2, tzinfo=datetime.UTC))
    assert b'clock is wrong' in _post(client, '/settings/backup').data


def test_a_backup_removed_while_listing_is_left_out(app, folder, two, monkeypatch):
    _back_up(app)

    def gone(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(backup.os.path, 'getsize', gone)
    assert backup.list_backups(folder) == []


def test_a_kind_of_damage_is_named_as_damage():
    error = sqlite3.DatabaseError('bad index')
    error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT_INDEX
    assert backup.reason(error) == 'the contacts file is damaged'


def test_a_half_set_up_connection_is_not_used(app, monkeypatch):
    import db as db_module

    def fail(_db):
        raise sqlite3.OperationalError('no')

    with app.app_context():
        with monkeypatch.context() as patch:
            patch.setattr(db_module, '_use_wal', fail)
            with pytest.raises(sqlite3.OperationalError):
                get_db()
        assert get_db().execute('PRAGMA foreign_keys').fetchone()[0] == 1


def test_the_page_dates_the_last_good_backup(app, client, folder, two):
    assert os.path.isdir(folder)        # there from the start, as the README needs
    Path(folder, 'contact-list-2099-01-01T000000Z-manual.zip').write_bytes(b'broken')
    assert 'No backup has been made yet.' in client.get('/settings').get_data(as_text=True)


# --- The page ------------------------------------------------------------------


def _post(client, url: str, **data):
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        data['_csrf_token'] = sess['_csrf_token']
    return client.post(url, data=data, follow_redirects=True)


@pytest.mark.parametrize('url', ['/settings/backup', '/settings/restore'])
def test_backup_routes_need_the_token(client, folder, url):
    """INV-13."""
    assert client.post(url, data={'name': 'x'}).status_code == 403
    assert client.get(url).status_code == 405
    assert _names(folder) == []


def test_the_backup_tab(app, client, folder, two):
    page = _post(client, '/settings/backup')
    assert page.request.full_path == '/settings?tab=backup'
    assert b'Your contacts and photos are backed up.' in page.data
    text = page.get_data(as_text=True)
    assert re.search(r'aria-controls="tab-backup" aria-selected="true"', text)
    assert '(2 contacts)? What you have now is saved first' in text
    name = _names(folder)[0]
    assert f'value="{name}"' in text
    assert b'2 contacts are back.' in _post(client, '/settings/restore', name=name).data
    Path(folder, name).write_bytes(b'broken')
    text = client.get('/settings?tab=nonsense').get_data(as_text=True)
    assert 'aria-controls="tab-appearance" aria-selected="true"' in text
    assert 'Damaged, cannot be restored' in text
    assert f'value="{name}"' not in text


def test_a_second_backup_at_once_is_refused(app, db, client, folder, two):
    with backup._backup_lock(folder):
        assert b'A backup or restore is already running.' in _post(
            client, '/settings/backup').data
        app.config['AUTO_BACKUP'] = True
        _get(app).close()
    assert app.extensions['backups'].notices() == []
    assert _names(folder) == []
