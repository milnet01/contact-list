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
