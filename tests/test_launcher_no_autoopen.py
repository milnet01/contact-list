"""A normal start opens no browser; a tray-less one does (CL-0060).

Locks the three cases of
docs/specs/2026-08-06-tray-delivery-and-page-opening.md:

* INV-4 — tray comes up  → nothing opens. The headline behaviour change.
* INV-8 — tray fails     → the browser opens, so a running app is never
  unreachable. Needed because a frozen windowed build has no console to print
  its URL to, and a desktop with no tray support (GNOME without an
  AppIndicator extension) shows no icon either.
* INV-9 — LWSM_MANAGED=1 → nothing opens, whether or not a tray would have
  worked. A deliberately skipped tray is not a failed one.

Every assertion runs on the main thread after main() returns: since the daemon
poll thread was deleted, no browser-open happens off-thread, so there is nothing
to race and nothing to wait for.
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from typing import Any

import pytest

import launcher
import tray
from config import DEFAULT_PORT


def _boom(server: Any, port: int, stopper: Any) -> None:
    """A tray that cannot start — what a desktop with no StatusNotifier host does."""
    raise ImportError("No module named 'gi'")


def test_start_with_working_tray_opens_no_browser(fake_start: SimpleNamespace) -> None:
    """INV-4: the tray came up, so the user has an icon to click — open nothing."""

    assert launcher.main() == 0
    assert fake_start.opened == []


def test_tray_failure_opens_browser(
    monkeypatch: pytest.MonkeyPatch, fake_start: SimpleNamespace,
) -> None:
    """INV-8: no icon means no way in, so the page opens after all."""
    monkeypatch.setattr(tray, 'run_tray', _boom)

    assert launcher.main() == 0
    assert fake_start.opened == [f'http://127.0.0.1:{DEFAULT_PORT}']


def test_managed_start_opens_no_browser(
    monkeypatch: pytest.MonkeyPatch, fake_start: SimpleNamespace,
) -> None:
    """INV-9: a managed run skips the tray on purpose, which is not a failure.

    run_tray is made to RAISE here on purpose: if the managed branch ever stopped
    returning early and fell through to the tray block, this would take INV-8's
    fallback and open a browser. Stubbing run_tray to a no-op instead would pass
    either way and prove nothing.
    """
    monkeypatch.setenv('LWSM_MANAGED', '1')
    monkeypatch.setattr(tray, 'run_tray', _boom)

    assert launcher.main() == 0
    assert fake_start.opened == []


class TestPystrayBackendGuard:
    """PYSTRAY_BACKEND=appindicator is pinned on Linux only.

    Why this exists: pystray imports pystray._<name> unconditionally for a named
    backend and does NOT fall back when that import fails; _appindicator opens
    with `import gi`, which does not exist on Windows or macOS. Setting the
    variable unconditionally made run_tray raise ImportError on both platforms,
    so the tray never appeared and the except-branch fallback opened a browser
    tab on every launch -- the very thing CL-0060 removed.
    """

    def _run(self, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
        monkeypatch.setattr(sys, 'platform', platform)

        assert launcher.main() == 0

    def test_windows_does_not_set_backend(
            self, monkeypatch: pytest.MonkeyPatch, fake_start: SimpleNamespace) -> None:
        self._run(monkeypatch, 'win32')
        assert 'PYSTRAY_BACKEND' not in os.environ

    def test_macos_does_not_set_backend(
            self, monkeypatch: pytest.MonkeyPatch, fake_start: SimpleNamespace) -> None:
        self._run(monkeypatch, 'darwin')
        assert 'PYSTRAY_BACKEND' not in os.environ

    def test_linux_sets_backend(
            self, monkeypatch: pytest.MonkeyPatch, fake_start: SimpleNamespace) -> None:
        self._run(monkeypatch, 'linux')
        assert os.environ.get('PYSTRAY_BACKEND') == 'appindicator'
