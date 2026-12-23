"""Tests for the in-app Restart / Shutdown server controls (CL-0046).

Test safety: NO test ever execs or exits the process. Two safeguards —
(1) the route tests patch ``server_control.schedule`` and the ``schedule`` unit
test patches ``threading.Thread`` (so the real body never runs); (2)
``_run_after_delay`` returns early when ``PYTEST_CURRENT_TEST`` is set, so even a
missed patch cannot replace/kill the pytest interpreter. Only
``TestRunAfterDelay`` switches (2) off, after replacing sleep, Popen and _exit.
"""

import os
import sys
from types import SimpleNamespace
from typing import ClassVar

import pytest

import server_control


def _get_csrf(client) -> str:
    client.get('/settings')
    with client.session_transaction() as sess:
        return sess.get('_csrf_token', '')


class _ThreadRecorder:
    """Stand-in for threading.Thread that records construction but never starts,
    so the real _run_after_delay body cannot run in a test."""

    instances: ClassVar[list['_ThreadRecorder']] = []

    def __init__(self, *, target=None, args=(), daemon=None):
        self.target, self.args, self.daemon = target, args, daemon
        _ThreadRecorder.instances.append(self)

    def start(self):
        pass  # deliberately does NOT invoke target


class TestSchedule:
    def test_unknown_action_raises(self):
        with pytest.raises(ValueError):
            server_control.schedule('bogus')

    @pytest.mark.parametrize('action', ['restart', 'shutdown'])
    def test_spawns_one_daemon_thread(self, action, monkeypatch):
        _ThreadRecorder.instances = []
        monkeypatch.setattr(server_control.threading, 'Thread', _ThreadRecorder)
        server_control.schedule(action)
        assert len(_ThreadRecorder.instances) == 1
        t = _ThreadRecorder.instances[0]
        assert t.daemon is True
        assert t.target is server_control._run_after_delay
        assert t.args == (action,)

    def test_run_after_delay_is_inert_under_pytest(self, monkeypatch):
        # PYTEST_CURRENT_TEST is set by pytest during this call, so the guard
        # must return before spawning/exiting. Make either path fail loudly.
        def boom(*a, **k):
            raise AssertionError('process-control call fired under pytest')

        monkeypatch.setattr(server_control.subprocess, 'Popen', boom)
        monkeypatch.setattr(server_control.os, '_exit', boom)
        server_control._run_after_delay('restart')   # must return, not raise
        server_control._run_after_delay('shutdown')


class TestRunAfterDelay:
    """CL-0207: the body that restarts or stops the app, run with recorders in
    place of the three calls that would touch the real process."""

    @pytest.fixture()
    def process(self, monkeypatch):
        """The calls made, in order. Set ``spawn_error`` to make Popen fail."""
        process = SimpleNamespace(calls=[], popen=None, spawn_error=None)

        def popen(argv, **kwargs):
            process.calls.append('spawn')
            process.popen = (argv, kwargs)
            if process.spawn_error is not None:
                raise process.spawn_error

        monkeypatch.setattr(server_control.time, 'sleep',
                            lambda seconds: process.calls.append(('sleep', seconds)))
        monkeypatch.setattr(server_control.subprocess, 'Popen', popen)
        monkeypatch.setattr(server_control.os, '_exit',
                            lambda code: process.calls.append(('exit', code)))
        monkeypatch.setattr(server_control, '_respawn_command',
                            lambda: (['the-app', '--flag'], {'MARK': '1'}))

        def run(action):
            # Not in the fixture body: pytest sets the variable again before the
            # test. From here on only the recorders protect the pytest process.
            monkeypatch.delenv('PYTEST_CURRENT_TEST')
            server_control._run_after_delay(action)
        process.run = run
        return process

    def test_restart_waits_then_spawns_then_exits(self, process):
        process.run('restart')
        assert process.calls == [
            ('sleep', server_control._FLUSH_DELAY_S), 'spawn', ('exit', 0)]
        assert server_control._FLUSH_DELAY_S > 0

    def test_the_new_copy_outlives_this_one_and_frees_the_port(self, process):
        process.run('restart')
        argv, kwargs = process.popen
        assert argv == ['the-app', '--flag']
        assert kwargs['env'] == {'MARK': '1'}
        assert kwargs['cwd'] == os.getcwd()
        assert kwargs['start_new_session'] is True
        # Inheriting the listening socket would keep the port taken.
        assert kwargs.get('close_fds', True) is True

    def test_shutdown_waits_then_exits_without_a_new_copy(self, process):
        process.run('shutdown')
        assert process.calls == [('sleep', server_control._FLUSH_DELAY_S), ('exit', 0)]

    def test_a_failed_restart_keeps_the_old_server(self, process, caplog):
        process.spawn_error = OSError('no such program')
        process.run('restart')
        assert process.calls == [('sleep', server_control._FLUSH_DELAY_S), 'spawn']
        assert 'restart (respawn) failed' in caplog.text


class TestServerControlRoute:
    def test_restart_schedules_and_renders(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(server_control, 'schedule', calls.append)
        token = _get_csrf(client)
        resp = client.post('/settings/server',
                           data={'_csrf_token': token, 'action': 'restart'})
        assert resp.status_code == 200
        assert b'Restarting' in resp.data
        assert calls == ['restart']

    def test_a_managed_run_does_not_offer_them(self, client, monkeypatch):
        """CL-0345: a restart would escape the program that started it."""
        assert b'Restart server' in client.get('/settings').data
        monkeypatch.setenv('LWSM_MANAGED', '1')
        page = client.get('/settings').data
        assert b'Restart server' not in page and b'Shut down server' not in page
        assert b'Another program started this server' in page

    def test_shutdown_schedules_and_renders(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(server_control, 'schedule', calls.append)
        token = _get_csrf(client)
        resp = client.post('/settings/server',
                           data={'_csrf_token': token, 'action': 'shutdown'})
        assert resp.status_code == 200
        assert b'<h1>Server stopped</h1>' in resp.data
        assert b'Contact&nbsp;List icon' in resp.data
        # The restart page's reload would land on a dead server.
        assert b'http-equiv="refresh"' not in resp.data
        assert calls == ['shutdown']

    def test_invalid_action_400_and_no_schedule(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(server_control, 'schedule', calls.append)
        token = _get_csrf(client)
        resp = client.post('/settings/server',
                           data={'_csrf_token': token, 'action': 'nuke'})
        assert resp.status_code == 400
        assert calls == []

    def test_missing_csrf_403_and_no_schedule(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(server_control, 'schedule', calls.append)
        resp = client.post('/settings/server', data={'action': 'restart'})
        assert resp.status_code == 403
        assert calls == []

    def test_settings_page_shows_both_buttons(self, client):
        resp = client.get('/settings')
        assert resp.status_code == 200
        assert b'value="restart"' in resp.data
        assert b'value="shutdown"' in resp.data


class TestRespawnCommand:
    """CL-0063, INV-9: the child's argv and env for each row of spec §2.1.1."""

    def _frozen(self, monkeypatch, exe, appimage=None, appdir=None):
        monkeypatch.setattr(sys, 'frozen', True, raising=False)
        monkeypatch.setattr(sys, 'executable', exe)
        monkeypatch.setattr(sys, 'argv', [exe, '--flag'])
        for key, value in (('APPIMAGE', appimage), ('APPDIR', appdir)):
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)
        monkeypatch.setenv('LD_LIBRARY_PATH', '/bundle/lib')
        monkeypatch.setenv('LD_LIBRARY_PATH_ORIG', '/usr/lib')

    def test_from_source_keeps_the_script_and_marks_the_child(self, monkeypatch):
        monkeypatch.delattr(sys, 'frozen', raising=False)
        monkeypatch.setattr(sys, 'argv', ['launcher.py', '--x'])
        argv, env = server_control._respawn_command()
        assert argv == [sys.executable, os.path.abspath('launcher.py'), '--x']
        assert env[server_control.RESTART_MARKER] == '1'
        assert server_control.RESTART_MARKER not in os.environ

    def test_appimage_reruns_the_appimage_file(self, monkeypatch, tmp_path):
        mount = tmp_path / 'mount'
        (mount / 'usr').mkdir(parents=True)
        self._frozen(monkeypatch, str(mount / 'usr' / 'contact-list'),
                     appimage='/home/u/Contact-List.AppImage', appdir=str(mount))
        argv, env = server_control._respawn_command()
        assert argv == ['/home/u/Contact-List.AppImage', '--flag']
        assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
        assert env['LD_LIBRARY_PATH'] == '/usr/lib'
        assert env[server_control.RESTART_MARKER] == '1'

    def test_inherited_appimage_from_another_app_is_ignored(
            self, monkeypatch, tmp_path):
        # APPIMAGE/APPDIR belong to some OTHER AppImage that started us.
        self._frozen(monkeypatch, '/opt/contact-list/contact-list',
                     appimage='/home/u/SomeOtherTool.AppImage',
                     appdir=str(tmp_path / 'other-mount'))
        argv, env = server_control._respawn_command()
        assert argv == ['/opt/contact-list/contact-list', '--flag']
        assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'

    def test_frozen_binary_is_not_passed_its_own_path(self, monkeypatch):
        self._frozen(monkeypatch, 'C:\\Apps\\contact-list.exe')
        argv, env = server_control._respawn_command()
        assert argv == ['C:\\Apps\\contact-list.exe', '--flag']
        assert env['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
        assert env[server_control.RESTART_MARKER] == '1'


class TestIsWithin:
    """CL-0208: decides whether an inherited APPIMAGE is this app's own."""

    @pytest.mark.parametrize(('path', 'expected'), [
        ('mount/usr/contact-list', True),
        ('mount', True),
        ('mount-2/contact-list', False),        # shares only the first letters
        ('mount/../other/contact-list', False),
    ])
    def test_inside_or_not(self, tmp_path, path, expected):
        inside = server_control._is_within(str(tmp_path / path), str(tmp_path / 'mount'))
        assert inside is expected

    @pytest.mark.skipif(sys.platform == 'win32', reason='symlinks need a privilege on Windows')
    def test_a_symlink_to_the_folder_counts(self, tmp_path):
        (tmp_path / 'real').mkdir()
        (tmp_path / 'link').symlink_to(tmp_path / 'real')
        assert server_control._is_within(
            str(tmp_path / 'link' / 'contact-list'), str(tmp_path / 'real'))

    def test_different_windows_drives_are_not_inside(self, monkeypatch):
        def commonpath(paths):
            raise ValueError("Paths don't have the same drive")
        monkeypatch.setattr(server_control.os.path, 'commonpath', commonpath)
        assert server_control._is_within('D:\\app.exe', 'C:\\mount') is False
