import logging
import os
import sqlite3

from flask import current_app, g

from resources import resource_path

log = logging.getLogger(__name__)


def get_db() -> sqlite3.Connection:
    if 'db' not in g:
        g.db = sqlite3.connect(current_app.config['DATABASE'])
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA journal_mode=WAL')
        g.db.execute('PRAGMA foreign_keys=ON')
        g.db.execute('PRAGMA synchronous=NORMAL')
        g.db.execute('PRAGMA busy_timeout=5000')
        g.db.execute('PRAGMA cache_size=-8000')
        g.db.execute('PRAGMA temp_store=MEMORY')
    return g.db


def close_db(e: BaseException | None = None) -> None:
    db = g.pop('db', None)
    if db is not None:
        db.close()


def _lock_db_file(path: str) -> None:
    """Make the database file, and any WAL and shared-memory files beside it,
    readable by this user only (0600). From source the file sits next to the
    code, not in the 0700 config folder, so the umask's 0644 let other users
    of the computer read every contact (CL-0133). Created 0600 when missing so
    it is never briefly readable; best effort like ensure_private_dir."""
    if not path or path == ':memory:' or path.startswith('file:'):
        return
    try:
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        for p in (path, path + '-wal', path + '-shm'):
            if os.path.exists(p):
                os.chmod(p, 0o600)
    except OSError:
        log.warning('Could not tighten permissions on %s to 0600', path)


def init_db() -> None:
    _lock_db_file(current_app.config['DATABASE'])
    db = get_db()

    # Track which migration files have been applied so each runs once. This is
    # an optimisation, not permission to write a non-idempotent migration: a
    # crash between a migration and its schema_version row re-runs it (see the
    # note at executescript below). Existing databases (no schema_version row
    # yet) re-run the current migrations once and record them (CL-0008).
    db.execute(
        'CREATE TABLE IF NOT EXISTS schema_version ('
        '    filename    TEXT PRIMARY KEY,'
        "    applied_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"
        ')'
    )
    applied = {
        row['filename'] for row in db.execute('SELECT filename FROM schema_version')
    }

    migrations_dir = resource_path('migrations')
    migration_files = sorted(
        f for f in os.listdir(migrations_dir) if f.endswith('.sql')
    )
    for filename in migration_files:
        if filename in applied:
            continue
        log.info('Running migration: %s', filename)
        with open(os.path.join(migrations_dir, filename), encoding='utf-8') as f:
            # executescript() issues its own COMMIT, so the migration is durable
            # before the schema_version row below. A crash in that window re-runs
            # the file next boot — so every migration must stay idempotent
            # (IF NOT EXISTS / guarded DELETEs), even with version tracking.
            db.executescript(f.read())
        db.execute('INSERT INTO schema_version (filename) VALUES (?)', [filename])
    db.commit()
