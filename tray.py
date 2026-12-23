"""System-tray icon with Open / Restart / Quit (CL-0052).

Cross-platform via pystray. On Linux the appindicator backend (SNI over DBus)
is forced by launcher.py before this module is imported — see
docs/specs/2026-07-12-system-tray-icon.md §4.2. The tray owns the MAIN thread;
the web server runs on a background thread whose stoppable handle is passed in.
Any tray-init failure raises so launcher.py can fall back to headless (INV-3).
"""
from __future__ import annotations

import html
import locale
import logging
import sys
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

import server_control
from browser import open_url
from resources import resource_path

if TYPE_CHECKING:
    import pystray
    from PIL.Image import Image

log = logging.getLogger(__name__)


class _ServerHandle(Protocol):
    """The stoppable Werkzeug server handle the tray needs (launcher.py passes it)."""
    def shutdown(self) -> None: ...


def _load_icon_image() -> Image:
    """Load the committed master icon (packaging/icon.png) via Pillow and let it
    downscale in memory. NOT the git-ignored generated contact-list.png, which is
    absent on a fresh from-source clone (spec §6.2)."""
    from PIL import Image
    return Image.open(resource_path('packaging', 'icon.png'))


def _open(port: int) -> None:
    open_url(f'http://127.0.0.1:{port}')


def _restart() -> None:
    # The web page's restart (CL-0046), with its short delay: harmless here, where
    # no response needs to be sent first.
    server_control.schedule('restart')


def _quit(icon: pystray.Icon, server: _ServerHandle) -> None:
    server.shutdown()  # unblocks serve_forever() on the server thread
    icon.stop()        # makes run_tray's Icon.run() return on the main thread


class TrayStopper:
    """Lets another thread take the tray down when the server stops (CL-0108).

    The server can stop before the icon's loop is up, so a stop that arrives
    first is remembered and applied when the icon comes up. Icon.stop() is safe
    off the main thread: the GTK backend queues it on its loop, Win32 posts a
    message. That is why launcher.py calls stop() from the server thread and
    never from a signal handler.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._icon: pystray.Icon | None = None
        self._stopped = False

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            icon = self._icon
        if icon is not None:
            icon.stop()

    def attach(self, icon: pystray.Icon) -> None:
        with self._lock:
            self._icon = icon
            stopped = self._stopped
        if stopped:
            icon.stop()


def _on_ready(icon: pystray.Icon, stopper: TrayStopper) -> None:
    """pystray's setup callback: runs once the loop is up, when stop() works."""
    icon.visible = True  # a custom setup must show the icon itself
    stopper.attach(icon)


def _check_drawn(icon: pystray.Icon, failures: list[Exception]) -> None:
    """Stop the icon, adding to `failures`, if the Linux backend cannot draw it.

    That backend queues the drawing on the GTK loop and drops any error there,
    such as a full temp folder (CL-0296). This check joins the same queue, so it
    runs after the drawing. pystray has no public sign that an icon was drawn;
    if a later version drops `_icon_valid`, the check passes. The other backends
    draw at once and raise."""
    gtk_backend = sys.modules.get('pystray._util.gtk')
    if gtk_backend is None:
        return

    def check() -> None:    # returning None runs it once
        if not getattr(icon, '_icon_valid', True):
            failures.append(RuntimeError('the tray icon could not be drawn'))
            icon.stop()

    gtk_backend.GLib.idle_add(check)


def _notification_text(message: str) -> str:
    """`message` as this system's notifications take it (CL-0345)."""
    if sys.platform.startswith('linux'):
        return html.escape(message, quote=False)    # the body may be read as markup
    if sys.platform == 'win32':
        # The field holds 256 UTF-16 units; pystray raises on more.
        return message.encode('utf-16-le')[:2 * 255].decode('utf-16-le', errors='ignore')
    return message


def _show_reminder(icon: pystray.Icon, reminder: Callable[[], str | None]) -> None:
    """Show the birthday message, if there is one (CL-0307). Never raises: a missed
    reminder must not cost the user the tray icon."""
    try:
        message = reminder()
        if message and icon.HAS_NOTIFICATION:
            icon.notify(_notification_text(message), 'Upcoming birthdays')
    except Exception:
        log.exception('The birthday reminder failed')


def run_tray(
    server: _ServerHandle, port: int, stopper: TrayStopper,
    reminder: Callable[[], str | None] = lambda: None,
) -> None:
    """Build the icon and run the pystray event loop ON THE CALLING (main)
    thread — blocks until Quit or stopper.stop(). Raises on any tray-init
    failure so the caller can fall back to headless, including one raised in the
    setup callback, which pystray runs on a thread of its own (CL-0177), and an
    icon the Linux backend could not draw (CL-0296)."""
    import pystray  # lazy: backend is chosen at import time, after launcher sets PYSTRAY_BACKEND
    # Starting GTK takes over the desktop's language, for strftime too: a German
    # desktop has no AM or PM, so 03:00 and 15:00 would read the same (CL-0345).
    locale.setlocale(locale.LC_TIME, 'C')

    menu = pystray.Menu(
        pystray.MenuItem('Open Contact List', lambda icon, item: _open(port)),
        pystray.MenuItem('Restart', lambda icon, item: _restart()),
        pystray.MenuItem('Quit', lambda icon, item: _quit(icon, server)),
    )
    icon = pystray.Icon('contact-list', _load_icon_image(), 'Contact List', menu)
    failures: list[Exception] = []

    def setup(icon: pystray.Icon) -> None:
        try:
            _on_ready(icon, stopper)
        except Exception as exc:  # noqa: BLE001 -- re-raised below, on the main thread
            failures.append(exc)
            icon.stop()
        else:
            _check_drawn(icon, failures)
            # On pystray's own setup thread, so the app adds none (DESIGN 7.2).
            _show_reminder(icon, reminder)

    icon.run(setup=setup)
    if failures:
        raise failures[0]
