"""launcher.main() in a restart child (CL-0054; spec
docs/specs/2026-07-05-server-restart-control.md §2.1.2). Other starts are in
test_launcher_no_autoopen.py, test_launch_failures.py, test_port.py and
test_packaging.py."""
from __future__ import annotations

import os

import launcher
import server_control


class TestRestartWait:
    """INV-10: a restart child waits for the parent to release the port."""

    def test_waits_until_the_port_is_free_and_drops_the_marker(self, monkeypatch):
        monkeypatch.setenv(server_control.RESTART_MARKER, '1')
        answers = iter([True, True, False])
        calls = []

        def probe(host, port, timeout=0.25):
            calls.append(port)
            return next(answers)
        monkeypatch.setattr(launcher, '_port_is_serving', probe)
        launcher._wait_for_restart_release(5002, timeout=5, interval=0)
        assert calls == [5002, 5002, 5002]
        assert server_control.RESTART_MARKER not in os.environ

    def test_gives_up_at_the_timeout(self, monkeypatch):
        monkeypatch.setenv(server_control.RESTART_MARKER, '1')
        monkeypatch.setattr(launcher, '_port_is_serving', lambda *a, **k: True)
        launcher._wait_for_restart_release(5002, timeout=0.05, interval=0.01)
        assert server_control.RESTART_MARKER not in os.environ

    def test_without_the_marker_it_does_not_probe(self, monkeypatch):
        monkeypatch.delenv(server_control.RESTART_MARKER, raising=False)

        def probe(*a, **k):
            raise AssertionError('probed without a restart marker')
        monkeypatch.setattr(launcher, '_port_is_serving', probe)
        launcher._wait_for_restart_release(5002)

    def test_main_waits_before_the_already_serving_check(self, monkeypatch):
        order = []
        monkeypatch.setattr(launcher, '_wait_for_restart_release',
                            lambda port: order.append('wait'))

        def probe(*a, **k):
            order.append('probe')
            return True
        monkeypatch.setattr(launcher, '_port_is_serving', probe)
        monkeypatch.setattr(launcher, 'open_url', lambda url: None)
        monkeypatch.delenv('PORT', raising=False)
        assert launcher.main() == 0
        assert order == ['wait', 'probe']
