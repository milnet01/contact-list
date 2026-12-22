"""The tray icon goes away when the server stops, however it stops (CL-0108).

A tray left up after the server has gone sits in front of nothing, and keeps
the process alive. Two ways the server stops without the tray's own Quit:

* a signal — SIGINT/SIGTERM call server.shutdown(), so serve_forever returns;
* a crash — serve_forever raises.

Either way the server thread ends, and launcher.main() must then stop the tray.
The fake tray below blocks the way Icon.run() does, until something stops it,
and gives up after a timeout so a regression fails instead of hanging.
"""
from __future__ import annotations

import signal
import threading
from typing import Any

import pytest
import werkzeug.serving

import app as app_module
import launcher
import tray

_TRAY_TIMEOUT = 5.0


class _ReturningServer:
    """serve_forever returns at once, as it does after a signal's shutdown()."""

    def serve_forever(self) -> None:
        pass

    def shutdown(self) -> None:
        pass


class _CrashingServer(_ReturningServer):
    """serve_forever raises, as a crashed server thread does."""

    def serve_forever(self) -> None:
        raise OSError('server thread died')


class _RunningServer(_ReturningServer):
    """serve_forever runs until shutdown(), as the real one does."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self.was_shut_down = False

    def serve_forever(self) -> None:
        self.was_shut_down = self._stop.wait(_TRAY_TIMEOUT)

    def shutdown(self) -> None:
        self._stop.set()


class _BlockingTray:
    """Stands in for tray.run_tray: blocks until the stopper stops it."""

    def __init__(self) -> None:
        self.stopped = False

    def __call__(self, server: Any, port: int,
                 stopper: tray.TrayStopper | None = None) -> None:
        icon = _FakeIcon()
        if stopper is not None:
            tray._on_ready(icon, stopper)
        self.stopped = icon.stop_called.wait(_TRAY_TIMEOUT)


class _FakeIcon:
    def __init__(self) -> None:
        self.visible = False
        self.stop_called = threading.Event()

    def stop(self) -> None:
        self.stop_called.set()


def _start(monkeypatch: pytest.MonkeyPatch, server: _ReturningServer) -> _BlockingTray:
    monkeypatch.delenv('PORT', raising=False)
    monkeypatch.delenv('LWSM_MANAGED', raising=False)
    monkeypatch.setattr(launcher, '_port_is_serving', lambda host, port, **kw: False)
    monkeypatch.setattr(app_module, 'create_app', lambda: object())
    monkeypatch.setattr(werkzeug.serving, 'make_server', lambda *a, **kw: server)
    monkeypatch.setattr(launcher, 'open_url', lambda url: None)
    fake_tray = _BlockingTray()
    monkeypatch.setattr(tray, 'run_tray', fake_tray)
    return fake_tray


def test_server_stopped_by_signal_stops_the_tray(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tray = _start(monkeypatch, _ReturningServer())
    assert launcher.main() == 0
    assert fake_tray.stopped


def test_crashed_server_stops_the_tray_and_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tray = _start(monkeypatch, _CrashingServer())
    assert launcher.main() == 1
    assert fake_tray.stopped


@pytest.mark.parametrize('sig', [signal.SIGINT, signal.SIGTERM])
def test_a_signal_shuts_the_server_down(monkeypatch: pytest.MonkeyPatch, sig: int) -> None:
    """CL-0207: main()'s own handlers, reached by a real signal."""
    server = _RunningServer()
    fake_tray = _start(monkeypatch, server)
    # Without this, a launcher that installs no handler would stop pytest itself.
    # conftest puts the original handlers back.
    missed: list[int] = []
    signal.signal(sig, lambda signum, frame: missed.append(signum))

    def signalled_tray(*args: Any) -> None:
        signal.raise_signal(sig)
        fake_tray(*args)
    monkeypatch.setattr(tray, 'run_tray', signalled_tray)

    assert launcher.main() == 0
    assert missed == []
    assert server.was_shut_down
    assert fake_tray.stopped


def test_main_runs_off_the_main_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Python allows signal handlers on the main thread only; main() goes on
    without them."""
    _start(monkeypatch, _ReturningServer())
    codes: list[int] = []
    thread = threading.Thread(target=lambda: codes.append(launcher.main()))
    thread.start()
    thread.join(2 * _TRAY_TIMEOUT)
    assert codes == [0]


@pytest.mark.parametrize('managed', [True, False])
def test_a_crash_without_a_tray_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, managed: bool,
) -> None:
    """CL-0207: the exit code is how a process manager learns of the crash."""
    _start(monkeypatch, _CrashingServer())
    if managed:
        monkeypatch.setenv('LWSM_MANAGED', '1')
    tray_starts: list[int] = []

    def no_tray(server: Any, port: int, stopper: tray.TrayStopper) -> None:
        tray_starts.append(port)
        raise ImportError("No module named 'gi'")
    monkeypatch.setattr(tray, 'run_tray', no_tray)

    assert launcher.main() == 1
    assert 'server thread died' in caplog.text
    assert len(tray_starts) == (0 if managed else 1)


class TestTrayStopper:
    """The stop can arrive before or after the icon is up; both must stop it."""

    def test_stop_after_ready_stops_the_icon(self) -> None:
        stopper = tray.TrayStopper()
        icon = _FakeIcon()
        tray._on_ready(icon, stopper)
        assert icon.visible
        assert not icon.stop_called.is_set()
        stopper.stop()
        assert icon.stop_called.is_set()

    def test_stop_before_ready_stops_the_icon_when_it_comes_up(self) -> None:
        stopper = tray.TrayStopper()
        stopper.stop()  # the server died before the icon's loop started
        icon = _FakeIcon()
        tray._on_ready(icon, stopper)
        assert icon.stop_called.is_set()
