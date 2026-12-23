import logging
import os
import secrets
import sys
import tempfile

# Single source of truth for the app version. Shown in the footer and bumped by
# the /bump recipe (.claude/bump.json). The git release tag (v<APP_VERSION>) and
# the top CHANGELOG heading must match this — packaging/check-version-drift.sh
# enforces both (release.yml runs it with the tag, and without it).
APP_VERSION = '1.3.0'

_CONFIG_DIR = os.path.expanduser('~/.config/contact-list')

# The contact types. Python code reads this tuple (models, importer, settings,
# the routes) and the templates loop over it as `contact_types` (app.py's
# context processor; the label is the capitalised name). Only
# migrations/001_initial.sql's CHECK on contacts.type is a separate copy: add
# a type there too, or an insert of it fails. A badge colour is a CSS rule
# (.badge-<type> in static/style.css).
VALID_CONTACT_TYPES = ('individual', 'company')

_log = logging.getLogger(__name__)

# CL-0069: the shortest SECRET_KEY env value accepted. A generated key is
# secrets.token_hex(32), 64 characters; a shorter env value is ignored with a
# warning rather than signing every session and CSRF token with it.
MIN_SECRET_KEY_LEN = 32


def ensure_private_dir(path: str) -> None:
    """Create ``path`` (and parents) if missing and lock it to 0700.

    ``makedirs``' mode is masked by the umask and never touches an already
    existing directory, so we ``chmod`` explicitly. This dir holds the Google
    OAuth token; 0700 keeps it out of reach of other local users (CL-0011).
    """
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        # Best-effort — e.g. the dir is owned by another user or on a
        # filesystem that ignores POSIX modes. The token file itself is still
        # created 0600, so this is defence-in-depth, not the only guard.
        _log.warning('Could not tighten permissions on %s to 0700', path)


def megabytes_text(size: int) -> str:
    """A byte limit as the user reads it in a message: ``4 MB``."""
    return f'{size / (1024 * 1024):g} MB'


def write_private_text(path: str, text: str) -> None:
    """Write ``text`` to ``path`` readable by this user only (0600), replacing
    any content. It goes to a temp file first, so a failed write leaves the old
    content (CL-0169). mkstemp creates that file 0600, so a secret is never
    briefly world-readable. Raises OSError on failure."""
    fd, tmp = tempfile.mkstemp(
        dir=os.path.dirname(path) or '.', prefix=os.path.basename(path) + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        os.remove(tmp)
        raise


def _load_or_create_secret_key() -> str:
    """Return a stable Flask secret key.

    An explicit ``SECRET_KEY`` env var always wins. Otherwise the key is
    persisted under the config dir so signed sessions and CSRF tokens survive
    app restarts and stay valid across multiple worker processes. A key made
    fresh in each process would end every open session on restart, and 403
    every POST when run under more than one worker.
    """
    env_key = os.environ.get('SECRET_KEY')
    if env_key and len(env_key) >= MIN_SECRET_KEY_LEN:
        return env_key
    if env_key:
        # Warn and carry on with the stored key rather than raise: this runs at
        # import, where a frozen build shows no error on any surface.
        _log.warning(
            'Ignoring SECRET_KEY: it is shorter than %d characters. '
            'Using the stored key instead.', MIN_SECRET_KEY_LEN,
        )

    key_path = os.path.join(_CONFIG_DIR, 'secret_key')
    stored = _read_key_file(key_path)
    if stored:
        return stored

    key = secrets.token_hex(32)
    try:
        ensure_private_dir(_CONFIG_DIR)
        return _persist_secret_key(key_path, key)
    except OSError:
        # Can't persist (e.g. read-only home dir) — fall back to an ephemeral
        # key so the app still starts; sessions just won't survive a restart.
        # Surface it rather than swallow: under multiple workers each would get
        # a different key and CSRF/session cookies would break. Set the
        # SECRET_KEY env var to a fixed value for any multi-worker deployment.
        _log.warning(
            'Could not persist a secret key under %s; using an ephemeral key. '
            'Sessions will not survive a restart. Set the SECRET_KEY env var '
            'for a stable key (required for multi-worker deployments).',
            _CONFIG_DIR,
        )
    return key


def _read_key_file(key_path: str) -> str:
    """The stored key, or '' when there is none worth using.

    Absent, empty, unreadable and undecodable files all read as '': the caller
    mints a new key. Catching FileNotFoundError alone let a PermissionError, an
    IsADirectoryError or a decode error escape -- from a call made in the Config
    class body, i.e. at IMPORT, before launcher.py installs file logging, on a
    build whose stdout is None. The app then failed to start with no message on
    any surface (CL-0069).
    """
    try:
        with open(key_path, encoding='utf-8') as f:
            return f.read().strip()
    except FileNotFoundError:
        return ''
    except (OSError, UnicodeDecodeError):
        _log.warning('Could not read the stored secret key; generating a new one')
        return ''


def _persist_secret_key(key_path: str, key: str) -> str:
    """Save ``key`` at ``key_path`` unless another process got there first;
    return the key that ended up on disk. Raises OSError if nothing can be saved.

    ``os.link`` is the atomic step: it fails if ``key_path`` exists, so exactly
    one process wins and every other re-reads the winner's key. The earlier
    read-then-truncate let two starts at once each mint and write a different
    key, so the loser signed cookies with a key that was in no file and 403'd
    every POST; a crash between truncate and write left a zero-byte file that
    silently rotated the key (CL-0069). Do not swap ``os.link`` for
    ``os.replace`` on the first write: it would overwrite the winner.
    """
    # mkstemp creates the file 0600 on POSIX, so no fchmod (absent on Windows
    # before Python 3.13) is needed.
    fd, tmp = tempfile.mkstemp(dir=_CONFIG_DIR, prefix='secret_key.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(key)
        try:
            os.link(tmp, key_path)
        except FileExistsError:
            winner = _read_key_file(key_path)
            if winner:
                return winner
            # Empty or unreadable file left by an older crash: replace it.
            os.replace(tmp, key_path)
        return key
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass


DEFAULT_PORT = 5002
# PORT is how an automated process manager names a port, and a manager never has
# a good reason to ask for a privileged one. CONTACT_LIST_PORT (a human choosing
# a port for their own program) may name any real port (CL-0056).
PORT_MIN = 1024
PORT_MAX = 65535


class PortError(ValueError):
    """An environment-supplied port the server cannot honour.

    Raised by :func:`resolve_port` only — never at import of this module, since
    app.py imports config at module level and a raise there is an import-time
    traceback in the test suite as well as at runtime.
    """


def _contact_list_port() -> int:
    """``CONTACT_LIST_PORT`` → 5002, the human-facing knob.

    Any real port is accepted, privileged ones too. Anything else warns and
    falls back instead of raising, because this runs at import of config,
    where a traceback helps nobody. 0 would bind a port nobody is told.
    """
    raw = os.environ.get('CONTACT_LIST_PORT')
    if not raw:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if 1 <= port <= PORT_MAX:
        return port
    _log.warning('CONTACT_LIST_PORT=%r is not a port number; falling back to %d',
                 raw, DEFAULT_PORT)
    return DEFAULT_PORT


def resolve_port(default: int | None = None) -> tuple[int, bool]:
    """Resolve the port to bind. Precedence: ``PORT`` → ``default`` (which the
    callers pass as ``Config.PORT``, i.e. ``CONTACT_LIST_PORT`` → 5002).

    Returns ``(port, explicit)``; ``explicit`` is True only when ``PORT`` supplied
    the value, which is what lets the launcher treat "the port I was told to use
    is busy" as a failure rather than a hand-off (CL-0056).

    Exactly three cases, mutually exclusive:
      * ``PORT`` valid (integer in [1024, 65535]) → that port, explicit.
      * ``PORT`` absent (unset or empty) → ``default``, not explicit.
      * ``PORT`` present but malformed or out of range → :class:`PortError`.
        Never a silent fall back: a manager that asked for port 80 and was given
        5002 without being told has been lied to.
    """
    raw = os.environ.get('PORT')
    if raw is None or raw == '':
        return (DEFAULT_PORT if default is None else default), False
    try:
        port = int(raw)
    except ValueError:
        raise PortError(
            f'PORT={raw!r} is not a number '
            f'(expected an integer {PORT_MIN}-{PORT_MAX})'
        ) from None
    if not PORT_MIN <= port <= PORT_MAX:
        raise PortError(
            f'PORT={raw!r} is out of range (expected {PORT_MIN}-{PORT_MAX})'
        )
    return port, True


def _default_db_path() -> str:
    """Default DB location. Frozen: the persistent config dir (so contacts survive
    quit). From source: next to the code, unchanged. Reads sys.frozen on each call
    so tests can monkeypatch it; Config.DATABASE binds the result at import.
    """
    if getattr(sys, 'frozen', False):
        return os.path.join(_CONFIG_DIR, 'contacts.db')
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'contacts.db')


class Config:
    SECRET_KEY = _load_or_create_secret_key()
    # `or`, not a .get() default: SQLite opens '' as a new empty database for
    # every connection (CL-0170).
    DATABASE = os.environ.get('CONTACT_LIST_DB') or _default_db_path()
    GOOGLE_CREDENTIALS_DIR = _CONFIG_DIR
    GOOGLE_CREDENTIALS_FILE = os.path.join(GOOGLE_CREDENTIALS_DIR, 'credentials.json')
    GOOGLE_TOKEN_FILE = os.path.join(GOOGLE_CREDENTIALS_DIR, 'token.json')
    # Contact photos are stored as files here (not blobs in the DB), 0700 like
    # the token dir. Only the file extension is recorded in the DB (CL-0026).
    PHOTOS_DIR = os.path.join(_CONFIG_DIR, 'photos')
    BACKUPS_DIR = os.path.join(_CONFIG_DIR, 'backups')
    AUTO_BACKUP = True      # the daily copy (CL-0301); absent, so off, in a test app
    # The CONTACT_LIST_PORT → 5002 fallback. PORT overrides it at the bind site
    # via resolve_port(); it does not replace it (CL-0056).
    PORT = _contact_list_port()
    MAX_CONTACTS_PER_PAGE = 200
    # Hard ceiling on any request body (Flask returns 413 past it). Bounds both
    # an uploaded import file and the carried-CSV re-post on the mapping screen
    # (CL-0022). Import files are tiny for a single-user list; the handler
    # additionally rejects a decoded body over 1 MiB with a friendly message.
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    MAX_IMPORT_BYTES = 1 * 1024 * 1024


# Web request security, applied by create_app() before Config or a test_config,
# so a test app gets it too and a test can still override one key.
WEB_SECURITY = {
    # The server binds 127.0.0.1, but a DNS-rebinding page reaches it under its
    # own host name; Flask answers any other Host with 400 (CL-0130).
    'TRUSTED_HOSTS': ['127.0.0.1', 'localhost'],
    # Cookies are not separated by port, so every program on 127.0.0.1 shares
    # them: a unique name stops another local Flask app overwriting ours
    # (CL-0131).
    'SESSION_COOKIE_NAME': 'contact_list_session',
    # Not sent on cross-site form POSTs. 'Lax', not 'Strict', so following a
    # link into the app still carries the session (CL-0028).
    'SESSION_COOKIE_SAMESITE': 'Lax',
    # Flask caps the form fields of one request at 500 kB; the mapping page
    # posts a whole import file back as one. Twice the file limit, since a
    # browser turns each line break into CRLF, plus Flask's own cap for the
    # other fields (CL-0144). MAX_CONTENT_LENGTH still bounds the request.
    'MAX_FORM_MEMORY_SIZE': 2 * Config.MAX_IMPORT_BYTES + 500_000,
}
