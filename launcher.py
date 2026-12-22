"""Entry point for Contact List — used by the frozen (PyInstaller) apps AND the
from-source `./run.sh` (both route through here).

Responsibilities, in order:
 1. If invoked with --google-auth (frozen only), run the OAuth flow and exit.
 2. If the app is already serving on the port, just open the browser and exit.
 3. When frozen, create the config dir and install a file log (no console).
 4. Build the app, start the web server on a background thread, and run the
    system-tray icon on the main thread. A normal start opens NO browser (CL-0060) —
    the tray icon's "Open Contact List" is the way in. Where the tray cannot start
    at all, the server still runs headless and the browser is opened as a fallback,
    because otherwise nothing would be able to reach it.

app.py is unchanged; `python app.py` from source stays a headless server (no tray).
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import signal
import socket
import sys
import threading
import time

from browser import open_url
from server_control import RESTART_MARKER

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
    handler exists)."""
    from config import _CONFIG_DIR, ensure_private_dir
    ensure_private_dir(_CONFIG_DIR)
    # Rotating so a long-lived desktop install's log can't grow without bound:
    # the live file plus 3 backups, 1 MB each. Werkzeug's request lines are not
    # in it (app.py raises that logger to WARNING).
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(_CONFIG_DIR, 'contact-list.log'),
        maxBytes=1_000_000, backupCount=3,
    )
    handler.setFormatter(
        logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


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
        print(msg, file=stream, flush=True)


def main() -> int:
    if getattr(sys, 'frozen', False) and '--google-auth' in sys.argv:
        from google_auth import main as auth_main
        return auth_main()

    from config import Config, PortError, resolve_port
    try:
        port, port_explicit = resolve_port(Config.PORT)
    except PortError as exc:
        _emit(f'error: {exc}', err=True)
        return 2

    _wait_for_restart_release(port)
    if _port_is_serving('127.0.0.1', port):
        if port_explicit:
            # PORT named this port and something else already holds it. The
            # caller asked for a specific port and did not get it — that is a
            # failure, not a hand-off, so no browser and a non-zero exit
            # (INV-4 of docs/specs/2026-07-10-standalone-launchers-design.md).
            # The hand-off below is for a hand launch only.
            _emit(
                f'error: PORT={port} is already in use by another process',
                err=True,
            )
            return 1
        if os.environ.get('LWSM_MANAGED') == '1':
            # A managed start opens no browser, here either (CL-0179; INV-9 of
            # docs/specs/2026-08-06-tray-delivery-and-page-opening.md).
            _emit(f'Contact List is already running on http://127.0.0.1:{port}')
            return 0
        open_url(f'http://127.0.0.1:{port}')
        return 0

    if getattr(sys, 'frozen', False):
        _install_file_logging()

    # On Linux ONLY, pin pystray to the appindicator backend (SNI over DBus)
    # BEFORE tray.py imports pystray (docs/specs/2026-07-12-system-tray-icon.md
    # §4.2). setdefault honours an explicit user PYSTRAY_BACKEND override.
    #
    # The platform guard is load-bearing, not tidiness. pystray honours this
    # variable by importing pystray._<name> unconditionally and does NOT fall
    # back when a named backend fails to import; _appindicator opens with
    # `import gi`, which does not exist on Windows or macOS. Unguarded, this
    # line made run_tray raise ImportError on both, the tray never appeared
    # (against DESIGN.md §3, which names their native backends) and the
    # except-branch below then opened a browser tab on every launch — the very
    # thing CL-0060 removed.
    if sys.platform.startswith('linux'):
        os.environ.setdefault('PYSTRAY_BACKEND', 'appindicator')

    from werkzeug.serving import make_server

    from app import create_app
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

    # SIGINT and SIGTERM call server.shutdown(), as the tray's Quit does. The
    # thread is non-daemon, so without this a Ctrl-C leaves serve_forever running
    # and the interpreter hangs joining the thread, still serving.
    def _stop(_signum: int, _frame: object) -> None:
        server.shutdown()

    for _sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(_sig, _stop)
        except ValueError:
            # Not on the main thread (or the signal is unavailable on this
            # platform) -- nothing to install, and no worse than before.
            pass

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
        server_thread.join()
        return 1 if crashed.is_set() else 0

    try:
        # Blocks on the main thread until Quit, or until the server stops.
        tray.run_tray(server, port, stopper)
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
        # Join the server thread so we live as long as the server does.
        server_thread.join()
        return 1 if crashed.is_set() else 0

    # run_tray returned: Quit called server.shutdown(), or the server stopped; reap
    # the now-finished server thread so the port is released (INV-1). A crash
    # also lands here, since it stops the tray too, and exits non-zero.
    server_thread.join()
    return 1 if crashed.is_set() else 0


if __name__ == '__main__':
    sys.exit(main())
