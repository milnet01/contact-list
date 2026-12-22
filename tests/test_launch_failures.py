"""Starts that go wrong still tell the user, or keep working (roadmap CL-0177 to
CL-0180). The run.sh tests use stand-ins for python3, pip and the venv's python,
so nothing is installed."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import werkzeug.serving

import app as app_module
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


def test_a_port_taken_at_the_last_moment_is_logged(monkeypatch, caplog):
    """CL-0178: werkzeug answers a taken port with SystemExit, not an Exception."""
    def taken(*args, **kwargs):
        raise SystemExit(1)

    monkeypatch.setattr(launcher, '_port_is_serving', lambda host, port, **kw: False)
    monkeypatch.setattr(app_module, 'create_app', lambda: object())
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

    def _run(self, folder: Path, *, old: str | None, pip: str):
        """Run run.sh in ``folder``. ``old`` is what the old venv's python does
        when given the app; ``pip`` is what the new venv's pip does."""
        shutil.copy(ROOT / 'run.sh', folder)
        (folder / 'requirements.txt').write_text('flask\n')
        if old is not None:
            self._script(folder / 'venv/bin/python', old)
            (folder / 'venv/marker').write_text('old')
            self._script(folder / 'venv/bin/pip', 'exit 0')
            (folder / 'venv/pyvenv.cfg').write_text('include-system-site-packages = false\n')
        # Stands in for "python3 -m venv --system-site-packages <folder>".
        template = folder / 'template'
        self._script(template / 'bin/python', self._started('new'))
        self._script(template / 'bin/pip', pip)
        (template / 'pyvenv.cfg').write_text('include-system-site-packages = true\n')
        self._script(folder / 'path/python3', f'cp -r "{template}" "$4"')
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

    def test_a_failed_first_install_leaves_nothing_half_built(self, tmp_path):
        done = self._run(tmp_path, old=None, pip='exit 1')
        assert done.returncode == 1
        assert 'could not set up' in done.stderr
        assert not (tmp_path / 'venv').exists()
