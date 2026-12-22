"""Top-level pytest configuration."""

from __future__ import annotations

# Force Qt's offscreen QPA platform before anything imports QApplication.
# Contact_List doesn't ship a Qt UI today, but adding the safe default
# here makes it impossible for a future Qt-using test (or a transitive
# import that touches Qt) to flash a real window onto the desktop
# hosting the test runner. `setdefault` lets a CI override
# (e.g. QT_QPA_PLATFORM=minimal) still win.
import os
import signal
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Isolation: config.py persists a secret key into ~/.config/contact-list on its
# first import when SECRET_KEY is unset. conftest loads before any test module
# imports config/app, so setting a throwaway key here keeps the whole suite from
# writing into the real user config dir — order-independent, unlike a guard in a
# single test module. setdefault lets a real CI SECRET_KEY still win.
# At least config.MIN_SECRET_KEY_LEN characters, or config ignores it and
# persists a real key after all (CL-0069).
os.environ.setdefault("SECRET_KEY", "test-key-not-persisted-padded-to-the-minimum-length")

# Settings that steer the launcher. A value set in the shell would change what
# the launcher tests see (CL-0181); config reads one of them at import, so they
# go before any test module loads.
_LAUNCH_VARS = ('PORT', 'CONTACT_LIST_PORT', 'LWSM_MANAGED', 'PYSTRAY_BACKEND')


def _clear_launch_vars() -> None:
    for name in _LAUNCH_VARS:
        os.environ.pop(name, None)


_clear_launch_vars()


@pytest.fixture(autouse=True)
def _no_launch_vars() -> Iterator[None]:
    """launcher.main() sets PYSTRAY_BACKEND itself, so clear up after each test."""
    yield
    _clear_launch_vars()


@pytest.fixture(autouse=True)
def _restore_signal_handlers() -> Iterator[None]:
    """Put back the SIGINT and SIGTERM handlers launcher.main() installs.

    Left in place, they call shutdown() on a test's fake server and swallow
    the signal, so Ctrl-C no longer stops pytest (CL-0129).
    """
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


@pytest.fixture()
def app(tmp_path):
    """The real app on an empty database, with every path under tmp_path."""
    from app import create_app  # config reads the variables set above
    gcreds = tmp_path / 'gcreds'
    return create_app({
        'TESTING': True,
        'DATABASE': str(tmp_path / 'test.db'),
        'SECRET_KEY': 'test-secret',
        'GOOGLE_CREDENTIALS_DIR': str(gcreds),
        'GOOGLE_CREDENTIALS_FILE': str(gcreds / 'creds.json'),
        'GOOGLE_TOKEN_FILE': str(gcreds / 'token.json'),
    })


@pytest.fixture()
def db(app):
    from db import get_db
    with app.app_context():
        yield get_db()


@pytest.fixture()
def client(app):
    return app.test_client()


class FakeServer:
    """Stands in for the Werkzeug server: binds nothing and stops at once, as
    the real one does after a signal's shutdown()."""

    def serve_forever(self) -> None:
        pass

    def shutdown(self) -> None:
        pass


@pytest.fixture()
def fake_start(monkeypatch) -> SimpleNamespace:
    """Lets launcher.main() run its whole start with no socket, real app, tray
    or browser. ``bound`` is what make_server was given and ``opened`` the pages
    main() opened. Set ``server`` to use another stand-in; patch tray.run_tray
    for any tray but one the user quits at once."""
    import werkzeug.serving

    import app as app_module
    import launcher
    import tray

    start = SimpleNamespace(server=FakeServer(), bound={}, opened=[])

    def make_server(host, port, app, **kwargs):
        start.bound.update(host=host, port=port, **kwargs)
        return start.server

    monkeypatch.setattr(launcher, '_port_is_serving', lambda host, port, **kw: False)
    monkeypatch.setattr(launcher, 'open_url', start.opened.append)
    monkeypatch.setattr(app_module, 'create_app', lambda: object())
    monkeypatch.setattr(werkzeug.serving, 'make_server', make_server)
    monkeypatch.setattr(tray, 'run_tray', lambda server, port, stopper: None)
    return start
