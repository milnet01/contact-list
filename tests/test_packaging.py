import logging
import os
import stat
import sys

import pytest

import config
import google_auth
import launcher
import resources
from resources import resource_path
from routes import sync as sync_module

# Test isolation (SECRET_KEY) lives in tests/conftest.py so it applies before any
# test module imports config/app.


def test_resource_path_from_source():
    # From source: base is the repo root (resources.py's dir).
    got = resource_path('migrations')
    assert got == os.path.join(os.path.dirname(os.path.abspath(resources.__file__)), 'migrations')


def test_resource_path_uses_meipass_when_set(monkeypatch):
    monkeypatch.setattr(sys, '_MEIPASS', '/tmp/frozen', raising=False)
    assert resource_path('templates') == os.path.join('/tmp/frozen', 'templates')


def test_default_db_path_from_source():
    assert config._default_db_path().endswith('contacts.db')
    # From source it is next to the code, NOT under ~/.config.
    assert '.config/contact-list' not in config._default_db_path()


def test_default_db_path_when_frozen(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    got = config._default_db_path()
    assert got == os.path.join(config._CONFIG_DIR, 'contacts.db')


def test_auth_command_from_source():
    cmd = sync_module._auth_command(False)
    assert cmd[0] == sys.executable
    assert cmd[1].endswith('google_auth.py')


def test_auth_command_when_frozen():
    assert sync_module._auth_command(True) == [sys.executable, '--google-auth']


def test_frozen_google_auth_signs_in_instead_of_starting_the_app(monkeypatch):
    # A frozen build has no google_auth.py to run, so the program calls itself
    # with this flag (_auth_command above).
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'argv', ['contact-list', '--google-auth'])
    monkeypatch.setattr(google_auth, 'main', lambda: 7)

    def started(*args, **kwargs):
        raise AssertionError('went on to start the app')
    monkeypatch.setattr(launcher, '_port_is_serving', started)
    assert launcher.main() == 7     # sign-in's own exit code


class TestFileLogging:
    """CL-0208: a frozen build has no console, so this file is its only record."""

    @pytest.fixture()
    def log_dir(self, tmp_path, monkeypatch):
        root = logging.getLogger()
        before, level = list(root.handlers), root.level
        folder = tmp_path / 'home' / 'contact-list'
        monkeypatch.setattr(config, '_CONFIG_DIR', str(folder))
        launcher._install_file_logging()
        yield folder
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
            handler.close()
        root.setLevel(level)

    def test_info_lines_reach_the_file(self, log_dir):
        logging.getLogger('some.module').info('it happened')
        line = (log_dir / 'contact-list.log').read_text()
        assert 'INFO some.module: it happened' in line

    def test_the_file_is_rotated_not_grown_forever(self, log_dir):
        for letter in 'ab':
            logging.getLogger('some.module').info(letter * 600_000)
        assert 'aaa' in (log_dir / 'contact-list.log.1').read_text()
        assert 'aaa' not in (log_dir / 'contact-list.log').read_text()

    @pytest.mark.skipif(sys.platform == 'win32', reason='no POSIX file modes (CL-0122)')
    def test_the_folder_is_private(self, log_dir):
        assert stat.S_IMODE(log_dir.stat().st_mode) == 0o700


def test_launcher_single_instance_opens_browser(monkeypatch):
    opened = {}
    monkeypatch.setattr(launcher, '_port_is_serving', lambda h, p: True)
    monkeypatch.setattr(launcher, 'open_url', lambda url: opened.setdefault('url', url))

    def _should_not_build():
        raise AssertionError('should not build app')

    # The already-serving path must short-circuit before building the app.
    monkeypatch.setattr('app.create_app', _should_not_build)
    assert launcher.main() == 0
    assert opened['url'].endswith(':5002')


def test_launcher_uses_make_server_threaded_loopback(monkeypatch):
    monkeypatch.setattr(launcher, '_port_is_serving', lambda h, p: False)
    monkeypatch.setattr('app.create_app', lambda: object())

    rec = {}

    class FakeServer:
        def serve_forever(self):
            return None

        def shutdown(self):
            pass

    def fake_make_server(host, port, app, **kwargs):
        rec['host'] = host
        rec['threaded'] = kwargs.get('threaded')
        return FakeServer()

    monkeypatch.setattr('werkzeug.serving.make_server', fake_make_server)
    # Tray returns immediately (as if Quit was pressed) → main() reaps the thread.
    monkeypatch.setattr('tray.run_tray', lambda server, port, stopper: None)

    assert launcher.main() == 0
    assert rec['host'] == '127.0.0.1'
    assert rec['threaded'] is True  # locks in the anti-serialize guard (spec §5)


def test_launcher_returns_1_when_server_bind_fails(monkeypatch):
    monkeypatch.setattr(launcher, '_port_is_serving', lambda h, p: False)
    monkeypatch.setattr('app.create_app', lambda: object())

    def fake_make_server(host, port, app, **kwargs):
        raise OSError('address in use')

    monkeypatch.setattr('werkzeug.serving.make_server', fake_make_server)

    assert launcher.main() == 1


def test_launcher_falls_back_to_headless_when_tray_fails(monkeypatch):
    monkeypatch.setattr(launcher, '_port_is_serving', lambda h, p: False)
    monkeypatch.setattr('app.create_app', lambda: object())
    # Since CL-0060 this branch opens the browser as a last-resort fallback, so the
    # stub is required — without it every run of the suite spawns a real window.
    monkeypatch.setattr(launcher, 'open_url', lambda url: None)

    class FakeServer:
        def serve_forever(self):
            return None

        def shutdown(self):
            pass

    monkeypatch.setattr('werkzeug.serving.make_server', lambda *a, **k: FakeServer())

    def boom(server, port, stopper):
        raise RuntimeError('no tray here')

    monkeypatch.setattr('tray.run_tray', boom)
    # Fallback must not raise and must still return 0 (headless server ran).
    assert launcher.main() == 0


def test_pystray_in_requirements():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'requirements.txt')) as f:
        reqs = f.read()
    assert 'pystray' in reqs
