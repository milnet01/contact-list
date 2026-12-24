"""Backups of the contacts and photos, and restoring one (CL-0301).

docs/specs/CL-0301-backup-and-restore.md is the design; "§" below means a section
of it. A backup is one zip file in config['BACKUPS_DIR'] holding a manifest, the
database and the photos the database names -- never a credential, token or key.
"""
from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import google_sync
import models
import photos
from config import APP_VERSION, ensure_private_dir, write_private_text
from db import migrate, unknown_migrations

log = logging.getLogger(__name__)

# How many backups of each kind are kept (§4.4), newest first.
KEEP = {'daily': 14, 'manual': 5, 'before-restore': 5}
_FORMAT = 1
_TIME = '%Y-%m-%dT%H%M%SZ'
_NAME = re.compile(
    r'contact-list-(\d{4}-\d\d-\d\dT\d{6}Z)-(daily|manual|before-restore)\.zip')
_PHOTO_ENTRY = re.compile(r'photos/([1-9]\d{0,18}\.(jpg|png|gif|webp))')
_STORED_PHOTO = re.compile(r'\d+(_thumb)?\.(jpg|png|gif|webp)')
_SPARE_BYTES = 50 * 1024 * 1024
_MAX_MANIFEST = 64 * 1024
_RETRY_SECONDS = 3600
_WORK = 'making-'               # temporary folders of a backup being made
_RESTORING = 'restoring'

BUSY = 'A backup or restore is already running.'
DAMAGED = 'This backup is damaged and cannot be restored.'
NEWER = ('This backup was made by a newer version of Contact List. '
         'Update the app, then restore it.')
UNFINISHED = 'The restore did not finish. Restore again from Settings, Backup.'


class BackupError(Exception):
    """A backup or restore that was refused or failed; the text is for the user."""


class BackupBusy(BackupError):
    """Another backup or restore is running, here or in a second copy of the app."""


class RestoreUnfinished(BackupError):
    """The restore failed after it began to replace what the user has."""


@dataclass(frozen=True)
class Backup:
    name: str
    kind: str
    made_at: str        # ISO, UTC
    size: int
    contacts: int = 0
    photos: int = 0
    damaged: bool = False


@dataclass
class DailyState:
    """What the daily copy remembers between requests, one per app."""
    day: str = ''               # the UTC day known to have its copy
    retry_at: float = 0.0       # time.monotonic() before which a failure is not retried
    failure: str = ''           # why the last copy failed, until one succeeds
    restore_failed: bool = False

    def notices(self) -> list[str]:
        """The lines every page shows."""
        lines = [UNFINISHED] if self.restore_failed else []
        if self.failure:
            lines.append(f'The automatic backup did not work: {self.failure}. Your contacts '
                         'are not affected. See Settings, Backup.')
        return lines


def _now() -> datetime:
    return datetime.now(UTC)


def reason(exc: Exception) -> str:
    """Why a backup or restore failed, in the user's words."""
    if isinstance(exc, BackupError):
        return str(exc).rstrip('.')
    code = (getattr(exc, 'sqlite_errorcode', None) or 0) & 0xFF     # without its details
    if getattr(exc, 'errno', None) == errno.ENOSPC or code == sqlite3.SQLITE_FULL:
        return 'the disk is full'
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
        return 'the contacts file is damaged'
    if isinstance(exc, OSError) or code in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY):
        return 'the folder cannot be written'
    return 'see the log'


# --- Files ---------------------------------------------------------------------


def _create_private(path: str) -> int:
    """Create `path` for this user only (0600) and return its descriptor."""
    return os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)


def _flush(path: str) -> None:
    """Make sure a file, or the names in a folder, are on the disk."""
    if os.path.isdir(path) and os.name == 'nt':
        return      # Windows cannot open a folder
    fd = os.open(path, os.O_RDONLY if os.path.isdir(path) else os.O_RDWR)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _present_size(config: Mapping[str, Any]) -> int:
    """Bytes the live database and the photos take."""
    paths = [config['DATABASE'], config['DATABASE'] + '-wal']
    with contextlib.suppress(FileNotFoundError):
        paths += [entry.path for entry in os.scandir(config['PHOTOS_DIR'])]
    return sum(os.path.getsize(path) for path in paths if os.path.isfile(path))


def _need_space(folder: str, size: int) -> None:
    if shutil.disk_usage(folder).free < size + _SPARE_BYTES:
        raise BackupError('the disk is full')


@contextlib.contextmanager
def _backup_lock(folder: str) -> Iterator[None]:
    """One backup or restore at a time, in this process and any other (§4.2).
    SQLite's file lock works on every system and ends with its process."""
    ensure_private_dir(folder)
    path = os.path.join(folder, 'lock.db')
    with contextlib.suppress(FileExistsError):
        os.close(_create_private(path))
    db = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        try:
            db.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY:
                raise
            raise BackupBusy(BUSY) from exc
        yield
    finally:
        db.close()


# --- The list ------------------------------------------------------------------


def _read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    """Raises ValueError, KeyError or BadZipFile when it is not one of this app's."""
    if archive.getinfo('manifest.json').file_size > _MAX_MANIFEST:
        raise ValueError('manifest too large')
    manifest = json.loads(archive.read('manifest.json'))
    if not isinstance(manifest, dict) or manifest.get('app') != 'contact-list':
        raise ValueError('not a backup of this app')
    return manifest


def list_backups(folder: str) -> list[Backup]:
    """This app's backups in `folder`, newest first. A file with the right name
    whose manifest cannot be read is listed as damaged (§4.1)."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []       # none made yet, or unreadable: making one says why
    found: list[Backup] = []
    for name in names:
        match = _NAME.fullmatch(name)
        path = os.path.join(folder, name)
        if not match or not os.path.isfile(path):
            continue
        try:
            made_at = datetime.strptime(match[1], _TIME).strftime('%Y-%m-%dT%H:%M:%SZ')
        except ValueError:
            continue    # an impossible date is not a name this app gives
        try:
            size = os.path.getsize(path)
        except OSError:
            continue    # removed a moment ago
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = _read_manifest(archive)
            found.append(Backup(name, match[2], made_at, size,
                                int(manifest['contacts']), int(manifest['photos'])))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, NotImplementedError,
                zipfile.BadZipFile, zlib.error):
            found.append(Backup(name, match[2], made_at, size, damaged=True))
    return sorted(found, key=lambda b: b.name, reverse=True)


def _prune(folder: str, spare: Collection[str]) -> None:
    """Delete the oldest of each kind past KEEP, never one named in `spare`."""
    good = [b for b in list_backups(folder) if not b.damaged]
    for kind, keep in KEEP.items():
        same = [b.name for b in good if b.kind == kind]
        spared = [name for name in same if name in spare]
        others = [name for name in same if name not in spare]
        for name in others[max(0, keep - len(spared)):]:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                log.warning('Could not remove the old backup %s', name, exc_info=True)


# --- Making one ----------------------------------------------------------------


def _open(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db


def _copy_database(source: str, target: str) -> None:
    """Copy the live database into the new private file `target`."""
    os.close(_create_private(target))
    with contextlib.closing(sqlite3.connect(source)) as live, \
            contextlib.closing(sqlite3.connect(target)) as copy:
        live.backup(copy)


def _is_sound(db: sqlite3.Connection) -> bool:
    return ([tuple(row) for row in db.execute('PRAGMA integrity_check')] == [('ok',)]
            and db.execute('PRAGMA foreign_key_check').fetchone() is None)


def _is_photo(data: bytes, ext: str) -> bool:
    return len(data) <= photos.MAX_PHOTO_BYTES and photos.detect_image_ext(data) == ext


def _add_photos(config: Mapping[str, Any], archive: zipfile.ZipFile,
                copy: sqlite3.Connection, *, strict: bool) -> int:
    """Add the photos the copied database names. Returns how many. One that cannot
    be read is left out, unless `strict`: a restore would delete the only copy.
    A damaged one is always left out: _unpack would refuse the whole backup."""
    added = 0
    for row in models.stored_photos(copy):
        try:
            with open(photos._photo_path(config, row['contact_id'], row['ext']), 'rb') as f:
                data = f.read()
        except OSError as exc:
            if strict and not isinstance(exc, FileNotFoundError):
                raise BackupError(f'The photo of {row["name"]} cannot be read, so what you '
                                  'have now could not be saved first.') from exc
            log.warning('Left the photo of contact %s out of the backup',
                        row['contact_id'], exc_info=True)
            continue
        if not _is_photo(data, row['ext']):
            log.warning('The photo of contact %s is damaged, so it was left out of the backup',
                        row['contact_id'])
            continue
        # Already compressed, so stored as it is.
        archive.writestr(f'photos/{row["contact_id"]}.{row["ext"]}', data, zipfile.ZIP_STORED)
        added += 1
    return added


def _free_name(folder: str, kind: str) -> tuple[str, datetime]:
    made = _now().replace(microsecond=0)
    while True:
        name = f'contact-list-{made.strftime(_TIME)}-{kind}.zip'
        if not os.path.exists(os.path.join(folder, name)):
            return name, made
        made += timedelta(seconds=1)


def _make(config: Mapping[str, Any], kind: str) -> str:
    """Make one backup and return its name (§4.2, steps 1 to 4). The caller holds
    the backup lock, and for a before-restore copy the photo lock too."""
    if _now().year < 1980:      # a zip file cannot hold an earlier date
        raise BackupError("this computer's clock is wrong")
    folder = config['BACKUPS_DIR']
    before_restore = kind == 'before-restore'
    for left in os.listdir(folder):
        if left.startswith(_WORK):      # from a run that was killed
            shutil.rmtree(os.path.join(folder, left), ignore_errors=True)
    _need_space(folder, 2 * _present_size(config))
    name, made = _free_name(folder, kind)
    with tempfile.TemporaryDirectory(prefix=_WORK, dir=folder) as work:
        database = os.path.join(work, 'contacts.db')
        packed = os.path.join(work, 'backup.zip')
        with os.fdopen(_create_private(packed), 'w+b') as f:
            with zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as archive:
                with contextlib.nullcontext() if before_restore else photos.change_lock:
                    _copy_database(config['DATABASE'], database)
                    with contextlib.closing(_open(database)) as copy:
                        photo_count = _add_photos(config, archive, copy, strict=before_restore)
                with contextlib.closing(_open(database)) as copy:
                    copy.execute('PRAGMA journal_mode=DELETE')      # so it is one file
                    if not _is_sound(copy):
                        raise BackupError('the contacts file is damaged')
                    contacts = copy.execute('SELECT COUNT(*) FROM contacts').fetchone()[0]
                archive.write(database, 'contacts.db')
                archive.writestr('manifest.json', json.dumps({
                    'app': 'contact-list', 'format': _FORMAT, 'kind': kind,
                    'made_at': made.strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'app_version': APP_VERSION, 'contacts': contacts, 'photos': photo_count,
                }))
            f.flush()
            os.fsync(f.fileno())
        with zipfile.ZipFile(packed) as archive:
            if archive.testzip() is not None:
                raise BackupError('the copy could not be read back')
        os.replace(packed, os.path.join(folder, name))
    _flush(folder)
    return name


def make_backup(config: Mapping[str, Any], state: DailyState) -> None:
    """The "Back up now" button. Raises BackupError, OSError or sqlite3.Error."""
    folder = config['BACKUPS_DIR']
    with _backup_lock(folder):
        _prune(folder, [_make(config, 'manual')])
    state.failure = ''


def daily_due(state: DailyState) -> bool:
    """Whether this request should be followed by a try at the daily copy."""
    return (state.day != _now().date().isoformat()
            and time.monotonic() >= state.retry_at)


def make_daily(config: Mapping[str, Any], state: DailyState) -> None:
    """Make today's copy if there is none (§4.3). Runs after the page was sent and
    outside its request, so it never raises and never calls get_db."""
    folder = config['BACKUPS_DIR']
    today = _now().date().isoformat()
    try:
        with contextlib.closing(sqlite3.connect(config['DATABASE'])) as db:
            if not db.execute('SELECT EXISTS (SELECT 1 FROM contacts)').fetchone()[0]:
                return      # copies of a lost address book would push out the good ones
        with _backup_lock(folder):
            if not any(b.kind == 'daily' and not b.damaged and b.made_at.startswith(today)
                       for b in list_backups(folder)):
                _prune(folder, [_make(config, 'daily')])
        state.failure = ''      # also when another run made the copy
        state.day = today
    except BackupBusy:
        pass
    except Exception as exc:
        log.exception('The daily backup failed')
        state.failure = reason(exc)
        state.retry_at = time.monotonic() + _RETRY_SECONDS


# --- Restoring one -------------------------------------------------------------


def _unpack(config: Mapping[str, Any], source: str, work: str) -> None:
    """Check a backup and unpack it into `work` (§4.5 step 2)."""
    with zipfile.ZipFile(source) as archive:
        made_as = _read_manifest(archive).get('format')
        if isinstance(made_as, int) and made_as > _FORMAT:
            raise BackupError(NEWER)
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        pictures = [entry for entry in entries if _PHOTO_ENTRY.fullmatch(entry.filename)]
        if (len(set(names)) != len(names)
                or set(names) != {'manifest.json', 'contacts.db',
                                  *(entry.filename for entry in pictures)}
                or any(entry.file_size > photos.MAX_PHOTO_BYTES for entry in pictures)
                or made_as != _FORMAT):
            raise BackupError(DAMAGED)
        size = max(sum(entry.file_size for entry in entries), _present_size(config))
        _need_space(work, 4 * size)
        # Reading an entry to its end checks its checksum.
        with archive.open('contacts.db') as packed, \
                os.fdopen(_create_private(os.path.join(work, 'contacts.db')), 'wb') as out:
            shutil.copyfileobj(packed, out)
        os.mkdir(os.path.join(work, 'photos'), 0o700)
        for entry in pictures:
            data = archive.read(entry)
            if not _is_photo(data, entry.filename.rpartition('.')[2]):
                raise BackupError(DAMAGED)
            with os.fdopen(_create_private(os.path.join(work, entry.filename)), 'wb') as out:
                out.write(data)


def _bring_up_to_date(db: sqlite3.Connection) -> None:
    """Check the unpacked database and give it the present schema (step 3)."""
    db.execute('PRAGMA journal_mode=DELETE')
    if not _is_sound(db):
        raise BackupError(DAMAGED)
    if unknown_migrations(db):
        raise BackupError(NEWER)
    migrate(db)
    models.backfill_lookup(db)
    models.backfill_tag_keys(db)
    models.backfill_extra_keys(db)


def _settle_links(backup: sqlite3.Connection, live: sqlite3.Connection) -> None:
    """Set the restored contacts' Google state, so the next sync neither deletes nor
    doubles them. §4.6 has a row, with its reason, for each step."""
    columns = 'SELECT id, created_at, google_id, etag FROM contacts'
    trash_columns = ("SELECT contact_id AS id, data ->> '$.created_at' AS created_at, "
                     "google_id, data ->> '$.etag' AS etag FROM trash")
    present = {row['id']: row for row in live.execute(columns)}
    # By id and creation time: a contact's link now, in the trash or not.
    links = {(row['id'], row['created_at']): (row['google_id'], row['etag'])
             for row in [*present.values(), *live.execute(trash_columns)] if row['google_id']}
    sent = live.execute('SELECT contact_id, identity, sent_at FROM creates_sent').fetchall()
    last_id = live.execute("SELECT seq FROM sqlite_sequence WHERE name = 'contacts'").fetchone()
    with backup:
        backup.execute('BEGIN IMMEDIATE')
        backup.execute('UPDATE sync_state SET sync_token = NULL')
        for table in ('google_seen', 'push_echoes', 'creates_sent'):
            backup.execute(f'DELETE FROM {table}')
        synced = backup.execute('SELECT last_synced_at FROM sync_state').fetchone()

        restored = backup.execute(columns).fetchall()
        in_both = [present[row['id']] for row in restored
                   if row['id'] in present
                   and present[row['id']]['created_at'] == row['created_at']]
        both_ids = {row['id'] for row in in_both}
        taken = {row['google_id'] for row in in_both if row['google_id']}
        # A contact only in the backup may be in the trash now, linked since.
        only_here = {row['id']: links.get((row['id'], row['created_at']),
                                          (row['google_id'], row['etag']))
                     for row in restored if row['id'] not in both_ids}
        kept: dict[int, tuple[str, str | None]] = {}
        for contact_id, (google_id, etag) in only_here.items():
            if google_id and google_id not in taken:
                taken.add(google_id)
                kept[contact_id] = (google_id, etag)
        unlinked = [contact_id for contact_id in only_here if contact_id not in kept]
        # Every link goes first: google_id is unique.
        backup.execute('UPDATE contacts SET google_id = NULL, etag = NULL')
        backup.executemany(
            'UPDATE contacts SET google_id = ?, etag = ? WHERE id = ?',
            [(row['google_id'], row['etag'], row['id']) for row in in_both]
            + [(*link, contact_id) for contact_id, link in kept.items()])
        for row in backup.execute(trash_columns).fetchall():
            if link := links.get((row['id'], row['created_at'])):
                backup.execute('UPDATE trash SET google_id = ? WHERE contact_id = ?',
                               [link[0], row['id']])
        for contact_id in kept:
            models.mark_sync_pending(
                backup, contact_id, synced['last_synced_at'] if synced else None)
        models.record_creates_sent(
            backup, {i: google_sync.create_identity(backup, i) for i in unlinked})
        backup.executemany(
            'INSERT INTO creates_sent (contact_id, identity, sent_at) VALUES (?, ?, ?)',
            [tuple(row) for row in sent if row['contact_id'] in both_ids])
        if last_id and not backup.execute(
                "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'contacts'",
                [last_id['seq']]).rowcount:
            # The backup never held a contact, so it has no such row.
            backup.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('contacts', ?)",
                           [last_id['seq']])


def _swap_database(live: sqlite3.Connection, work: str) -> None:
    """Replace the live contents in one transaction (step 5). Replacing the file
    itself is unsafe while any connection has it open."""
    live.execute('PRAGMA synchronous=FULL')
    with contextlib.closing(sqlite3.connect(os.path.join(work, 'contacts.db'))) as unpacked:
        unpacked.backup(live)


def _swap_photos(config: Mapping[str, Any], work: str) -> None:
    """Put the unpacked photos in place of the present ones (step 6)."""
    folder = config['PHOTOS_DIR']
    ensure_private_dir(folder)
    wanted = os.listdir(os.path.join(work, 'photos'))
    for name in wanted:
        with open(os.path.join(work, 'photos', name), 'rb') as f:
            data = f.read()
        final = os.path.join(folder, name)
        photos._atomic_write(folder, name.partition('.')[0] + '.', final, data)
        _flush(final)
    for name in set(os.listdir(folder)).difference(wanted):
        if _STORED_PHOTO.fullmatch(name):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:     # open in another tab, on Windows; nothing shows it now
                log.warning('Could not remove the old photo %s', name, exc_info=True)
    _flush(folder)


def _finish(config: Mapping[str, Any], live: sqlite3.Connection, work: str) -> None:
    """Steps 5 and 6, with `ready` there. It goes when they succeed or fail: a later
    start must not repeat a restore over newer edits. It stays when the app is
    stopped half-way, for the next start to finish. The caller holds the photo lock."""
    try:
        _swap_database(live, work)
        _swap_photos(config, work)
    except Exception as exc:
        _remove_ready(work)
        raise RestoreUnfinished(UNFINISHED) from exc
    _remove_ready(work)


def _remove_ready(work: str) -> None:
    """Never raises: the restore's own outcome is what counts."""
    for wait in (0.1, 0.3, 1, 0):       # a virus scanner can hold a new file for a moment
        try:
            os.remove(os.path.join(work, 'ready'))
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(wait)
    log.error('Could not remove the mark of a finished restore in %s', work)


def restore(config: Mapping[str, Any], live: sqlite3.Connection, name: str) -> int:
    """Replace the contacts, photos and settings with backup `name`, and return how
    many contacts are back (§4.5). `live` has no transaction open. Until `ready`
    is written, an error changes nothing the user has. Raises BackupError, OSError
    or sqlite3.Error."""
    folder = config['BACKUPS_DIR']
    with _backup_lock(folder), google_sync.sync_held_off() as held:
        if not held:
            raise BackupError('A sync is running. Wait for it to finish, then restore.')
        if name not in {b.name for b in list_backups(folder) if not b.damaged}:
            raise BackupError('That backup is no longer in the list.')
        work = os.path.join(folder, _RESTORING)
        shutil.rmtree(work, ignore_errors=True)
        os.mkdir(work, 0o700)
        database = os.path.join(work, 'contacts.db')
        try:
            try:
                _unpack(config, os.path.join(folder, name), work)
                with contextlib.closing(_open(database)) as unpacked:
                    _bring_up_to_date(unpacked)
            except (zipfile.BadZipFile, zlib.error, sqlite3.DatabaseError, ValueError, KeyError,
                    EOFError, RuntimeError) as exc:
                if getattr(exc, 'sqlite_errorcode', None) == sqlite3.SQLITE_FULL:
                    raise
                raise BackupError(DAMAGED) from exc
            with photos.change_lock:
                before = _make(config, 'before-restore')
                with contextlib.closing(_open(database)) as unpacked:
                    _settle_links(unpacked, live)
                    count = unpacked.execute('SELECT COUNT(*) FROM contacts').fetchone()[0]
                pictures = os.path.join(work, 'photos')
                for path in (database, *(e.path for e in os.scandir(pictures)), pictures, work):
                    _flush(path)
                write_private_text(os.path.join(work, 'ready'), json.dumps([name, before]))
                _flush(work)
                _finish(config, live, work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        _prune(folder, [name, before])
    return count


def finish_restore(config: Mapping[str, Any]) -> bool:
    """At start: complete a restore that was killed part-way, or clear away one that
    had changed nothing. Returns False when it could not be completed. Never raises,
    so the app starts either way."""
    work = os.path.join(config['BACKUPS_DIR'], _RESTORING)
    if not os.path.isdir(work):
        return True
    try:
        with _backup_lock(config['BACKUPS_DIR']):
            ready = os.path.join(work, 'ready')
            if os.path.exists(ready):
                try:
                    with open(ready, encoding='utf-8') as f:
                        spare = json.load(f)
                    with photos.change_lock, \
                            contextlib.closing(sqlite3.connect(config['DATABASE'])) as live:
                        _finish(config, live, work)
                except Exception:
                    _remove_ready(work)     # an unreadable one, say
                    raise
                _prune(config['BACKUPS_DIR'], spare)
            shutil.rmtree(work, ignore_errors=True)
    except BackupBusy:
        return True     # another copy of the app is restoring at this moment
    except Exception:
        log.exception('Could not finish the restore')
        return False
    return True
