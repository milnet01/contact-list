import sys
from pathlib import Path
from types import SimpleNamespace

import tray


def test_open_opens_browser_at_port(monkeypatch):
    opened = {}
    monkeypatch.setattr(tray, 'open_url', lambda url: opened.setdefault('url', url))
    tray._open(5002)
    assert opened['url'] == 'http://127.0.0.1:5002'


def test_restart_calls_schedule(monkeypatch):
    called = {}
    monkeypatch.setattr(tray.server_control, 'schedule',
                        lambda action: called.setdefault('action', action))
    tray._restart()
    assert called['action'] == 'restart'


def test_quit_shuts_down_then_stops_icon():
    calls = []

    class FakeServer:
        def shutdown(self):
            calls.append('shutdown')

    class FakeIcon:
        def stop(self):
            calls.append('stop')

    tray._quit(FakeIcon(), FakeServer())
    # order matters: unblock serve_forever, then return Icon.run()
    assert calls == ['shutdown', 'stop']


def test_icon_image_is_the_committed_one():
    # packaging/contact-list.png is generated, so a fresh clone does not have it.
    with tray._load_icon_image() as image:
        image.load()    # Pillow opens lazily: this decodes it
        assert Path(image.filename) == Path(tray.__file__).parent / 'packaging' / 'icon.png'


def test_run_tray_shows_the_icon_and_wires_each_menu_item(monkeypatch):
    calls = []

    class FakeIcon:
        visible = False

        def __init__(self, name, image, title, menu):
            self.image, self.menu = image, dict(menu)

        def run(self, setup):
            setup(self)
            assert self.visible
            assert self.image == 'the image'
            for label in ('Open Contact List', 'Restart', 'Quit'):
                calls.append(label)
                self.menu[label](self, None)

        def stop(self):
            calls.append('icon stopped')

    monkeypatch.setitem(sys.modules, 'pystray', SimpleNamespace(
        Icon=FakeIcon, Menu=lambda *items: items,
        MenuItem=lambda label, action: (label, action)))
    monkeypatch.delitem(sys.modules, 'pystray._util.gtk', raising=False)
    monkeypatch.setattr(tray, '_load_icon_image', lambda: 'the image')
    monkeypatch.setattr(tray, 'open_url', calls.append)
    monkeypatch.setattr(tray.server_control, 'schedule', calls.append)
    server = SimpleNamespace(shutdown=lambda: calls.append('server stopped'))

    tray.run_tray(server, 5005, tray.TrayStopper())
    assert calls == ['Open Contact List', 'http://127.0.0.1:5005',
                     'Restart', 'restart',
                     'Quit', 'server stopped', 'icon stopped']


class _StoppableIcon:
    def __init__(self) -> None:
        self.visible = False
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class TestTrayStopper:
    """The stop can arrive before or after the icon is up; both must stop it."""

    def test_stop_after_ready_stops_the_icon(self) -> None:
        stopper = tray.TrayStopper()
        icon = _StoppableIcon()
        tray._on_ready(icon, stopper)
        assert icon.visible
        assert not icon.stopped
        stopper.stop()
        assert icon.stopped

    def test_stop_before_ready_stops_the_icon_when_it_comes_up(self) -> None:
        stopper = tray.TrayStopper()
        stopper.stop()  # the server died before the icon's loop started
        icon = _StoppableIcon()
        tray._on_ready(icon, stopper)
        assert icon.stopped
