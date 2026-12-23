import logging
import os
import sqlite3

from flask import current_app, g

from resources import resource_path

log = logging.getLogger(__name__)


def _use_wal(db: sqlite3.Connection) -> None:
    """Switch the database to write-ahead logging, which the file then keeps.

    SQLite refuses the switch at once, without its usual wait, while another
    connection is writing. On a new database that is a second copy of the app
    starting (CL-0167). Carrying on is safe: the next connection tries again.
    """
    try:
        db.execute('PRAGMA journal_mode=WAL')
    except sqlite3.OperationalError as exc:
        if exc.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY:      # or a kind of busy
            raise
        log.info('Database busy; leaving its journal mode for the next connection')


def get_db() -> sqlite3.Connection:
    if 'db' not in g:
        db = sqlite3.connect(current_app.config['DATABASE'])
        try:
            db.row_factory = sqlite3.Row
            _use_wal(db)
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA busy_timeout=5000')
            db.execute('PRAGMA cache_size=-8000')
            db.execute('PRAGMA temp_store=MEMORY')
        except BaseException:
            db.close()
            raise
        g.db = db       # only now: a half set-up one must not be used later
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


def _run_migration(db: sqlite3.Connection, sql: str) -> None:
    """Run a migration file inside the caller's transaction. executescript()
    would commit that transaction first. Give each statement its own line."""
    statement = ''
    for line in sql.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ''
    db.execute(statement)   # one with no closing semicolon, or trailing comments


def _applied_migrations(db: sqlite3.Connection) -> set[str]:
    return {row['filename'] for row in db.execute('SELECT filename FROM schema_version')}


def _migration_files() -> list[str]:
    return sorted(f for f in os.listdir(resource_path('migrations')) if f.endswith('.sql'))


def unknown_migrations(db: sqlite3.Connection) -> set[str]:
    """Migrations `db` has had and this app lacks: a newer version made it."""
    return _applied_migrations(db).difference(_migration_files())


def init_db() -> None:
    """Bring the app's database up to date."""
    _lock_db_file(current_app.config['DATABASE'])
    migrate(get_db())


def migrate(db: sqlite3.Connection) -> None:
    """Apply each migration file that schema_version does not list yet.

    They run in one transaction, which takes the write lock and then reads
    schema_version again. So a second copy starting at the same moment waits,
    then finds the work done (CL-0167), and a failed migration leaves nothing
    behind. With nothing to apply, a start needs no write lock.
    """
    db.execute(
        'CREATE TABLE IF NOT EXISTS schema_version ('
        '    filename    TEXT PRIMARY KEY,'
        "    applied_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"
        ')'
    )
    migrations_dir = resource_path('migrations')
    migration_files = _migration_files()
    if _applied_migrations(db).issuperset(migration_files):
        return
    with db:
        db.execute('BEGIN IMMEDIATE')
        applied = _applied_migrations(db)
        for filename in migration_files:
            if filename in applied:
                continue
            log.info('Running migration: %s', filename)
            with open(os.path.join(migrations_dir, filename), encoding='utf-8') as f:
                _run_migration(db, f.read())
            db.execute('INSERT INTO schema_version (filename) VALUES (?)', [filename])
