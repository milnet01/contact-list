"""Starts that go wrong still tell the user, or keep working (roadmap CL-0177 to
CL-0180). The run.sh tests use stand-ins for python3, pip and the venv's python,
so nothing is installed."""
from __future__ import annotations

import concurrent.futures
import contextlib
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import werkzeug.serving

import launcher
import tray

ROOT = Path(__file__).resolve().parent.parent


def test_a_tray_that_fails_once_up_is_reported(monkeypatch):
    """CL-0177: pystray runs the setup callback on its own thread, where an
    exception reaches nobody."""
    class _Icon:
        def __init__(self, *args):
            self._stopped = threading.Event()

        @property
        def visible(self):
            return False

        @visible.setter
        def visible(self, value):
            raise RuntimeError('no tray host')

        def run(self, setup):
            def guarded():
                try:
                    setup(self)
                except RuntimeError:
                    pass
            threading.Thread(target=guarded).start()
            assert self._stopped.wait(2), 'the icon loop was left running'

        def stop(self):
            self._stopped.set()

    monkeypatch.setitem(sys.modules, 'pystray', SimpleNamespace(
        Icon=_Icon, Menu=lambda *a: None, MenuItem=lambda *a: None))
    monkeypatch.setattr(tray, '_load_icon_image', lambda: None)
    with pytest.raises(RuntimeError, match='no tray host'):
        tray.run_tray(SimpleNamespace(shutdown=lambda: None), 5002, tray.TrayStopper())


@pytest.mark.parametrize('drawn', [True, False])
def test_a_linux_icon_that_cannot_be_drawn_is_reported(monkeypatch, drawn):
    """CL-0296: pystray's GTK backend draws later, on its own loop, and drops any
    error there. This stand-in does the same; _icon_valid is what pystray sets
    once an icon is drawn."""
    loop: queue.Queue = queue.Queue()

    class _Icon:
        _icon_valid = False

        def __init__(self, *args):
            pass

        def _draw(self):
            if not drawn:
                raise OSError('no space left on device')
            self._icon_valid = True

        @property
        def visible(self):
            return False

        @visible.setter
        def visible(self, value):
            loop.put(self._draw)

        def run(self, setup):
            threading.Thread(target=setup, args=(self,)).start()
            for _ in range(2):      # the drawing, then the check on it
                job = loop.get(timeout=2)
                if job is None:
                    return
                with contextlib.suppress(OSError):
                    job()
            if not drawn:
                assert loop.get(timeout=2) is None, 'the icon loop was left running'
            assert loop.empty()

        def stop(self):
            loop.put(None)

    monkeypatch.setitem(sys.modules, 'pystray', SimpleNamespace(
        Icon=_Icon, Menu=lambda *a: None, MenuItem=lambda *a: None))
    monkeypatch.setitem(sys.modules, 'pystray._util.gtk', SimpleNamespace(
        GLib=SimpleNamespace(idle_add=loop.put)))
    monkeypatch.setattr(tray, '_load_icon_image', lambda: None)
    expected = contextlib.nullcontext() if drawn else pytest.raises(RuntimeError, match='drawn')
    with expected:
        tray.run_tray(SimpleNamespace(shutdown=lambda: None), 5002, tray.TrayStopper())


def test_a_port_taken_at_the_last_moment_is_logged(monkeypatch, caplog, fake_start):
    """CL-0178: werkzeug answers a taken port with SystemExit, not an Exception."""
    def taken(*args, **kwargs):
        raise SystemExit(1)

    monkeypatch.setattr(werkzeug.serving, 'make_server', taken)
    assert launcher.main() == 1
    assert 'Server startup failed' in caplog.text


@pytest.mark.parametrize('managed', [True, False])
def test_a_managed_start_on_a_busy_port_opens_no_browser(monkeypatch, capsys, managed):
    """CL-0179: INV-9 of the tray-delivery spec."""
    if managed:
        monkeypatch.setenv('LWSM_MANAGED', '1')
    opened = []
    monkeypatch.setattr(launcher, '_port_is_serving', lambda host, port, **kw: True)
    monkeypatch.setattr(launcher, 'open_url', opened.append)
    assert launcher.main() == 0
    assert len(opened) == (0 if managed else 1)
    assert ('already running' in capsys.readouterr().out) is managed


@pytest.mark.skipif(sys.platform == 'win32', reason='run.sh is for Linux and macOS')
class TestRebuildingTheVenv:
    """CL-0180."""

    @staticmethod
    def _script(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)

    @staticmethod
    def _started(which: str) -> str:
        # run.sh also calls python to see whether it works: say nothing then.
        return f'[ "$1" != launcher.py ] || echo "started {which}"'

    def _run(self, folder: Path, *, old: str | None, pip: str,
             old_has_system_packages: bool = False, python3_check: int = 0):
        """Run run.sh in ``folder``. ``old`` is what the old venv's python does
        when given the app; ``pip`` is what the new venv's pip does;
        ``python3_check`` is how python3 answers "are you new enough?"."""
        shutil.copy(ROOT / 'run.sh', folder)
        (folder / 'requirements.txt').write_text('flask\n')
        if old is not None:
            self._script(folder / 'venv/bin/python', old)
            (folder / 'venv/marker').write_text('old')
            self._script(folder / 'venv/bin/pip', 'exit 0')
            (folder / 'venv/pyvenv.cfg').write_text(
                f'include-system-site-packages = {str(old_has_system_packages).lower()}\n')
        # Stands in for "python3 -m venv --system-site-packages <folder>".
        template = folder / 'template'
        self._script(template / 'bin/python', self._started('new'))
        self._script(template / 'bin/pip', pip)
        (template / 'pyvenv.cfg').write_text('include-system-site-packages = true\n')
        self._script(folder / 'path/python3',
                     f'[ "$1" = -m ] || exit {python3_check}\ncp -r "{template}" "$4"')
        return subprocess.run(
            ['bash', str(folder / 'run.sh')], capture_output=True, text=True,
            timeout=30, check=False,
            env={'PATH': f'{folder / "path"}{os.pathsep}{os.environ["PATH"]}'})

    def test_a_failed_rebuild_starts_the_old_one(self, tmp_path):
        done = self._run(tmp_path, old=self._started('old'), pip='exit 1')
        assert done.returncode == 0, done.stderr
        assert 'started old' in done.stdout
        assert 'could not rebuild' in done.stderr
        assert not (tmp_path / 'venv.old').exists()

    def test_a_good_rebuild_replaces_the_old_one(self, tmp_path):
        done = self._run(tmp_path, old=self._started('old'), pip='exit 0')
        assert done.returncode == 0, done.stderr
        assert 'started new' in done.stdout
        assert not (tmp_path / 'venv.old').exists()

    def test_a_dead_old_venv_and_a_failed_rebuild_say_so(self, tmp_path):
        done = self._run(tmp_path, old='exit 127', pip='exit 1')
        assert done.returncode == 1
        assert 'could not set up' in done.stderr

    def test_ctrl_c_during_the_rebuild_stops_and_keeps_the_old_one(self, tmp_path):
        # pip catches Ctrl-C itself and returns an ordinary failure.
        done = self._run(tmp_path, old=self._started('old'),
                         pip='kill -INT "$PPID"; exit 1')
        assert done.returncode == 130
        assert 'started' not in done.stdout
        assert (tmp_path / 'venv/marker').read_text() == 'old'
        assert not (tmp_path / 'venv.old').exists()

    def test_a_python_upgraded_under_the_venv_rebuilds_it(self, tmp_path):
        """CL-0351: after 3.13 became 3.14 the venv's python still runs, and looks
        for its packages in a folder that is not there. The real check runs here,
        in a real python told that its packages are elsewhere."""
        old = (f'[ "$1" = -c ] || {{ echo "started old"; exit; }}\n'
               f'exec "{sys.executable}" -c "import sysconfig\n'
               f'sysconfig.get_path = lambda name: \'/nowhere/python3.99\'\n$2"')
        done = self._run(tmp_path, old=old, pip='exit 0', old_has_system_packages=True)
        assert 'started new' in done.stdout, done.stdout + done.stderr

    def test_a_good_venv_is_kept(self, tmp_path):
        old = (f'[ "$1" = -c ] || {{ echo "started old"; exit; }}\n'
               f'exec "{sys.executable}" "$@"')
        done = self._run(tmp_path, old=old, pip='exit 0', old_has_system_packages=True)
        assert 'started old' in done.stdout, done.stdout + done.stderr
        assert 'Rebuilding' not in done.stdout

    def test_a_python_that_is_too_old_is_named(self, tmp_path):
        """CL-0351: the app needs 3.12, and nothing said so."""
        done = self._run(tmp_path, old=None, pip='exit 0', python3_check=1)
        assert done.returncode == 1
        assert '3.12 or newer' in done.stderr
        assert 'started' not in done.stdout
        assert not (tmp_path / 'venv').exists()

    def test_a_build_cut_off_by_a_power_cut_is_undone(self, tmp_path):
        """CL-0351: the half-built venv looked usable, and the old one was lost."""
        self._script(tmp_path / 'venv.old/bin/python', self._started('old'))
        self._script(tmp_path / 'venv.old/bin/pip', 'exit 0')
        (tmp_path / 'venv.old/pyvenv.cfg').write_text('include-system-site-packages = true\n')
        (tmp_path / 'venv.building').touch()
        done = self._run(tmp_path, old=self._started('half-built'), pip='exit 1',
                         old_has_system_packages=True)
        assert 'started old' in done.stdout, done.stdout + done.stderr
        assert not (tmp_path / 'venv.building').exists()
        assert not (tmp_path / 'venv.old').exists()

    @pytest.mark.skipif(shutil.which('flock') is None, reason='needs flock')
    def test_a_second_start_waits_for_the_first_build(self, tmp_path):
        """CL-0351: it ran the app from the half-built venv."""
        built = tmp_path / 'built'
        # Only the build passes both of these; the later check for updates does not.
        pip = (f'case "$*" in *--ignore-installed*" -r "*) echo x >>"{tmp_path}/building"; '
               f'sleep 1.5; touch "{built}";; esac')
        with concurrent.futures.ThreadPoolExecutor() as pool:
            first = pool.submit(self._run, tmp_path, old=None, pip=pip)
            deadline = time.monotonic() + 10
            while not (tmp_path / 'building').exists():
                assert time.monotonic() < deadline, 'the first start never built'
                time.sleep(0.05)
            second = self._again(tmp_path)
            assert built.exists(), 'the second start did not wait'
            assert 'started new' in second.stdout, second.stdout + second.stderr
            assert 'started new' in first.result().stdout

    @pytest.mark.skipif(shutil.which('flock') is None, reason='needs flock')
    def test_the_running_app_does_not_hold_the_lock(self, tmp_path):
        app = (f'[ "$1" = launcher.py ] || exit 0\n'
               f'flock -n "{tmp_path}/run.sh" true && echo "lock is free"')
        done = self._run(tmp_path, old=app, pip='exit 1')
        assert 'lock is free' in done.stdout, done.stdout + done.stderr

    def test_a_stamp_that_cannot_be_written_does_not_stop_the_start(self, tmp_path):
        """CL-0351: the check is a warning, not a stop."""
        pip = f'mkdir -p "{tmp_path}/venv/.last-dependency-check"'
        done = self._run(tmp_path, old=None, pip=pip)
        assert 'started new' in done.stdout, done.stdout + done.stderr

    @staticmethod
    def _again(folder: Path):
        return subprocess.run(
            ['bash', str(folder / 'run.sh')], capture_output=True, text=True,
            timeout=30, check=False,
            env={'PATH': f'{folder / "path"}{os.pathsep}{os.environ["PATH"]}'})

    def _launches(self, folder: Path, pip: str, between=lambda: None) -> list[int]:
        """Launch twice, with `between` run in the middle; how many times each
        launch called pip. The first builds the venv, so it always does."""
        log = folder / 'pip.log'
        counts = []
        (folder / 'today').write_text('2026-01-01\n')
        self._script(folder / 'path/date', f'cat "{folder / "today"}"')
        done = self._run(folder, old=None, pip=f'echo x >>"{log}"; {pip}')
        for relaunch in (False, True):
            if relaunch:
                between()
                log.write_text('')
                done = self._again(folder)
            assert 'started new' in done.stdout, done.stderr
            counts.append(len(log.read_text().splitlines()))
        assert counts[0] > 0
        return counts

    def test_a_second_launch_the_same_day_calls_no_pip(self, tmp_path):
        """CL-0222."""
        assert self._launches(tmp_path, 'exit 0')[1] == 0

    @pytest.mark.parametrize('change', ['requirements', 'day'])
    def test_a_change_brings_the_check_back(self, tmp_path, change):
        def between() -> None:
            if change == 'requirements':
                (tmp_path / 'requirements.txt').write_text('flask\npystray\n')
            else:
                (tmp_path / 'today').write_text('2026-01-02\n')
        assert self._launches(tmp_path, 'exit 0', between)[1] > 0

    @pytest.mark.parametrize('pip', [
        # Offline, pip warns and still succeeds.
        'echo "WARNING: Retrying (Retry(total=0))" >&2',
        'case "$*" in *--upgrade*) exit 1;; esac',
    ], ids=['offline', 'failed'])
    def test_a_check_that_did_not_work_is_tried_again(self, tmp_path, pip):
        assert self._launches(tmp_path, pip)[1] > 0

    def test_a_failed_first_install_leaves_nothing_half_built(self, tmp_path):
        done = self._run(tmp_path, old=None, pip='exit 1')
        assert done.returncode == 1
        assert 'could not set up' in done.stderr
        assert not (tmp_path / 'venv').exists()


@pytest.mark.parametrize('platform', ['win32', 'linux'])
def test_two_copies_cannot_share_the_port_on_windows(monkeypatch, fake_start, platform):
    """CL-0345: there, address reuse lets a second program take a port in use."""
    monkeypatch.setattr(werkzeug.serving.BaseWSGIServer, 'allow_reuse_address', True)
    monkeypatch.setattr(launcher.sys, 'platform', platform)
    launcher.main()
    assert werkzeug.serving.BaseWSGIServer.allow_reuse_address is (platform == 'linux')


def test_a_closed_output_pipe_does_not_stop_the_start(monkeypatch):
    """CL-0345."""
    def closed(*args, **kwargs):
        raise BrokenPipeError

    monkeypatch.setattr(sys, 'stdout', SimpleNamespace(write=closed, flush=closed))
    launcher._emit('Listening')


def test_the_tray_does_not_change_the_language_of_dates(monkeypatch):
    """CL-0345: starting GTK takes over the desktop's language."""
    monkeypatch.setitem(sys.modules, 'pystray', SimpleNamespace(
        Icon=lambda *a: SimpleNamespace(run=lambda setup: None),
        Menu=lambda *a: None, MenuItem=lambda *a: None))
    monkeypatch.setattr(tray, '_load_icon_image', lambda: None)
    chosen = []
    monkeypatch.setattr(tray.locale, 'setlocale', lambda *args: chosen.append(args))
    tray.run_tray(SimpleNamespace(shutdown=lambda: None), 5002, tray.TrayStopper())
    assert chosen == [(tray.locale.LC_TIME, 'C')]
