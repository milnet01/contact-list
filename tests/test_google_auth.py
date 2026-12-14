"""google_auth.main: where the sign-in listener binds and how the browser opens."""

from __future__ import annotations

import subprocess
import webbrowser
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import google_auth_oauthlib.flow
import pytest

import browser
import google_auth


class _FakeCreds:
    def to_json(self) -> str:
        return '{}'


class _FakeFlow:
    """Stands in for InstalledAppFlow. Records run_local_server's arguments and,
    when ``opens_browser`` is set, opens the sign-in page the way the real one
    does: webbrowser.get(browser).open(...)."""
    calls: ClassVar[list[dict[str, Any]]] = []
    opens_browser: ClassVar[bool] = False

    @classmethod
    def from_client_secrets_file(cls, path: str, scopes: list[str]) -> _FakeFlow:
        return cls()

    def run_local_server(self, **kwargs: Any) -> _FakeCreds:
        _FakeFlow.calls.append(kwargs)
        if _FakeFlow.opens_browser and kwargs.get('open_browser', True):
            webbrowser.get(kwargs.get('browser')).open(
                'https://accounts.example/auth', new=1, autoraise=True)
        return _FakeCreds()


@pytest.fixture
def fake_flow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    creds = tmp_path / 'credentials.json'
    creds.write_text('{}')
    monkeypatch.setattr(google_auth, 'CREDS_FILE', str(creds))
    monkeypatch.setattr(google_auth, 'TOKEN_FILE', str(tmp_path / 'cfg' / 'token.json'))
    monkeypatch.setattr(google_auth_oauthlib.flow, 'InstalledAppFlow', _FakeFlow)
    monkeypatch.setattr(_FakeFlow, 'calls', [])
    monkeypatch.setattr(_FakeFlow, 'opens_browser', False)
    return _FakeFlow.calls


def test_listener_binds_loopback_address(fake_flow: list[dict[str, Any]]) -> None:
    # CL-0141: the name "localhost" can resolve elsewhere (RFC 8252 §8.3); the
    # app binds 127.0.0.1 for the same reason (CL-0021).
    assert google_auth.main() == 0
    assert fake_flow[0].get('host') == '127.0.0.1'


def test_browser_opens_through_open_url_on_frozen_linux(
    fake_flow: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    # CL-0143: in the Linux download, stdlib webbrowser inherits the bundle's
    # library path and can die; browser.open_url starts xdg-open without it.
    monkeypatch.setattr(_FakeFlow, 'opens_browser', True)
    monkeypatch.setattr(browser.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(browser.sys, 'platform', 'linux')
    # browser.py gets its own fake subprocess, and every stdlib browser's open()
    # fails the test, so only the open_url route can pass.
    spawned: list[list[str]] = []
    monkeypatch.setattr(browser, 'subprocess', SimpleNamespace(
        Popen=lambda cmd, **kw: spawned.append(cmd), DEVNULL=subprocess.DEVNULL))
    for cls in vars(webbrowser).values():
        if isinstance(cls, type) and issubclass(cls, webbrowser.BaseBrowser):
            monkeypatch.setattr(cls, 'open',
                                lambda *a, **k: pytest.fail('stdlib browser opened'))
    assert google_auth.main() == 0
    assert spawned == [['xdg-open', 'https://accounts.example/auth']]
