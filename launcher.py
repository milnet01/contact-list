"""Entry point for Contact List — used by the frozen (PyInstaller) apps AND the
from-source `./run.sh` (both route through here).

Responsibilities, in order:
 1. If invoked with --google-auth (frozen only), run the OAuth flow and exit.
 2. When frozen, create the config dir and install a file log (no console).
 3. If the port is already in use, open the browser and exit. With PORT set, fail
    instead; a managed start opens no browser.
 4. Build the app, start the web server on a background thread, and run the
    system-tray icon on the main thread. A normal start opens NO browser (CL-0060) —
    the tray icon's "Open Contact List" is the way in. Where the tray cannot start
    at all, the server still runs headless and the browser is opened as a fallback,
    because otherwise nothing would be able to reach it.

app.py is unchanged; `python app.py` from source stays a headless server (no tray).
"""
from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import signal
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING

from browser import open_url
from server_control import RESTART_MARKER

if TYPE_CHECKING:
    from werkzeug.serving import BaseWSGIServer

log = logging.getLogger(__name__)


def _port_is_serving(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _wait_for_restart_release(port: int, timeout: float = 5.0,
                              interval: float = 0.05) -> None:
    """In a restart child, wait for the parent to let go of the port (CL-0054).

    Otherwise the already-serving check below can see the parent's socket, open
    a browser and exit, leaving nothing running. The marker is removed first so
    it never reaches this process's own children. No marker: return at once.
    """
    if os.environ.pop(RESTART_MARKER, None) is None:
        return
    deadline = time.monotonic() + timeout
    while _port_is_serving('127.0.0.1', port) and time.monotonic() < deadline:
        time.sleep(interval)


def _install_file_logging() -> None:
    """Frozen-only: ensure the 0700 config dir exists, then log to a file there.
    Runs before create_app(), so it also guarantees the dir for the frozen DB.
    Sets the root level/formatter itself (app.py's basicConfig is a no-op once a
    handler exists). Never raises: the app works without its log."""
    root = logging.getLogger()
    # Importing config can already warn, about SECRET_KEY for one, so what it
    # says is kept until the file is known (CL-0345).
    early = logging.handlers.MemoryHandler(1000, flushOnClose=False)
    root.addHandler(early)
    try:
        from config import _CONFIG_DIR, ensure_private_dir
        ensure_private_dir(_CONFIG_DIR)
    except OSError:
        return
    finally:
        root.removeHandler(early)
    # Rotating so a long-lived desktop install's log can't grow without bound:
    # the live file plus 3 backups, 1 MB each. Werkzeug's request lines are not
    # in it (app.py raises that logger to WARNING).
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(_CONFIG_DIR, 'contact-list.log'),
        maxBytes=1_000_000, backupCount=3, encoding='utf-8',
        delay=True,     # opened by the first line, so one that cannot be is no error here
    )
    handler.setFormatter(
        logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    )
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    early.setTarget(handler)
    early.flush()


def _emit(msg: str, *, err: bool = False) -> None:
    """Write one line to the console, if there is one.

    A frozen windowed build (packaging/contact-list.spec sets console=False) can
    have sys.stdout/sys.stderr as None, where a bare print() raises. Deliberately
    a print and not a log: on the frozen path _install_file_logging() sends
    logging to a file, which is nowhere a process manager reads — and at
    port-resolution time it has not even run yet.
    """
    stream = sys.stderr if err else sys.stdout
    if stream is not None:
        # A process manager may have closed its end; the app runs on without it.
        with contextlib.suppress(OSError):
            print(msg, file=stream, flush=True)


def _port_in_use(port: int, port_explicit: bool) -> int:
    """Something already answers on the port. Returns this start's exit code."""
    if port_explicit:
        # PORT named this port, and the caller did not get it. That is a failure,
        # not a hand-off, so no browser and a non-zero exit
        # (INV-4 of docs/specs/2026-07-10-standalone-launchers-design.md).
        _emit(f'error: PORT={port} is already in use by another process', err=True)
        return 1
    if os.environ.get('LWSM_MANAGED') == '1':
        # A managed start opens no browser, here either (CL-0179; INV-9 of
        # docs/specs/2026-08-06-tray-delivery-and-page-opening.md).
        _emit(f'Contact List is already running on http://127.0.0.1:{port}')
        return 0
    open_url(f'http://127.0.0.1:{port}')
    return 0


def _stop_on_signals(server: BaseWSGIServer) -> None:
    """Make SIGINT and SIGTERM stop the server, so the process can end: the server
    thread is not a daemon, and exit would wait for it. With the Linux tray up,
    this covers SIGTERM only: pystray gives Ctrl-C back its default, which ends
    the process at once."""
    def _stop(_signum: int, _frame: object) -> None:
        server.shutdown()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _stop)
        except ValueError:
            pass    # not on the main thread, or no such signal on this platform


def _exit_code(server_thread: threading.Thread, crashed: threading.Event) -> int:
    """Wait for the server to stop. 1 when it crashed, else 0."""
    server_thread.join()
    return 1 if crashed.is_set() else 0


def main() -> int:
    if getattr(sys, 'frozen', False) and '--google-auth' in sys.argv:
        from google_auth import main as auth_main
        return auth_main()

    if getattr(sys, 'frozen', False):
        _install_file_logging()

    from config import Config, PortError, resolve_port
    try:
        port, port_explicit = resolve_port(Config.PORT)
    except PortError as exc:
        log.error('%s', exc)    # a windowed build has nowhere to print it
        _emit(f'error: {exc}', err=True)
        return 2

    _wait_for_restart_release(port)
    if _port_is_serving('127.0.0.1', port):
        return _port_in_use(port, port_explicit)

    # On Linux ONLY: use pystray's appindicator backend, set before tray.py imports
    # pystray (docs/specs/2026-07-12-system-tray-icon.md §4.2). A user's own
    # PYSTRAY_BACKEND wins. Windows and macOS must not get it: that backend needs
    # `gi`, which they lack, and pystray does not fall back from a named backend.
    if sys.platform.startswith('linux'):
        os.environ.setdefault('PYSTRAY_BACKEND', 'appindicator')

    from werkzeug.serving import BaseWSGIServer, make_server

    from app import create_app
    if sys.platform == 'win32':
        # There the option lets a second copy take a port already in use, so two
        # quick starts would both run (INV-4 of the launchers spec).
        BaseWSGIServer.allow_reuse_address = False
    try:
        app = create_app()
        # The tray must own the main thread, so the server moves to a dedicated
        # non-daemon thread via a stoppable handle. threaded=True preserves
        # app.run()'s default concurrency (make_server defaults threaded=False;
        # docs/specs/2026-07-12-system-tray-icon.md §5). The constructor binds the
        # socket. Werkzeug answers a port already in use with SystemExit, which
        # is not an Exception, so it is named below (CL-0178).
        server = make_server('127.0.0.1', port, app, threaded=True)
    except (Exception, SystemExit):
        log.exception('Server startup failed')
        return 1

    # make_server prints no banner (unlike app.run), so this is the only URL line
    # on the path a process manager runs.
    _emit(f'Listening on http://127.0.0.1:{port}')

    import tray
    from db import get_db
    from models import birthday_reminder

    def _reminder() -> str | None:
        with app.app_context():
            return birthday_reminder(get_db())

    stopper = tray.TrayStopper()
    crashed = threading.Event()

    def _serve() -> None:
        # The crash is logged here because threading.excepthook writes to a
        # sys.stderr that is None on a frozen windowed build. However the server
        # stops — Quit, a signal's shutdown() or a crash — the tray goes with it,
        # so no icon sits in front of a dead server (CL-0108). The stop runs on
        # this thread, never in the signal handler.
        try:
            server.serve_forever()
        except Exception:
            crashed.set()
            log.exception('server thread died')
        finally:
            stopper.stop()

    server_thread = threading.Thread(target=_serve)
    server_thread.start()

    _stop_on_signals(server)

    if os.environ.get('LWSM_MANAGED') == '1':
        # A process manager that launches this app sets LWSM_MANAGED=1 (README,
        # environment table). Presentation hint only: a managed run shows no tray icon and serves
        # headless, logging as normal (CL-0056). Taken BEFORE the try so the
        # fallback below keeps logging the truth — nothing here failed. The
        # hand-off above opens no page for it either. Nothing else is
        # conditioned on this variable: it is unauthenticated and trivially
        # forged, so it may change only whether an icon or a page appears.
        # No quit path without a tray is correct — a managed server must be
        # stoppable only by its manager.
        return _exit_code(server_thread, crashed)

    try:
        # Blocks on the main thread until Quit, or until the server stops.
        tray.run_tray(server, port, stopper, _reminder)
    except Exception:
        # Graceful fallback: no tray → still serve. INFO, not a warning: nobody is
        # worse off (2026-07-12-system-tray-icon.md INV-3).
        log.info(
            'system tray unavailable or failed; running without an icon', exc_info=True
        )
        # No icon means no way in, so open the page after all rather than leave a
        # running server the user cannot reach — on a frozen windowed build the
        # "Listening on" line above may go nowhere (stdout is None). This is the only
        # open on a path that binds the port (CL-0060), and it is deliberately inside the
        # except: a working tray opens nothing. make_server already bound the socket,
        # so no readiness poll is needed. A managed run returned above and never
        # reaches here.
        open_url(f'http://127.0.0.1:{port}')
        return _exit_code(server_thread, crashed)

    # run_tray returned: Quit called server.shutdown(), or the server stopped; reap
    # the now-finished server thread so the port is released (INV-1). A crash
    # also lands here, since it stops the tray too, and exits non-zero.
    return _exit_code(server_thread, crashed)


if __name__ == '__main__':
    sys.exit(main())
