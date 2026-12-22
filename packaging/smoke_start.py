"""Start a built launcher and check that its pages work (CL-0298).

release.yml runs this on each download after building it. A build can succeed
while the app inside is broken: PyInstaller only warns about a library it could
not find, and the page that needs it then answers 500.

    python packaging/smoke_start.py <launcher> [argument ...]

It runs on a throwaway home folder and database, and never contacts Google.
Standard library only; needs Python 3.10 or newer.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

START_SECONDS = 90      # a CI runner unpacks a cold one-file .exe slowly
PAGE_SECONDS = 30

# Each page, and text its answer must hold. "Sync Now" is shown only when the
# Google library loaded the token below, so it also catches a failure that the
# app turns into "not connected" with a 200.
PAGES = (('/', '<html'), ('/sync', 'Sync Now'))

# Fake, and valid until 2099, so the app has no reason to refresh it online.
TOKEN = {
    'token': 'fake', 'refresh_token': 'fake', 'client_id': 'fake', 'client_secret': 'fake',
    'token_uri': 'https://oauth2.googleapis.com/token',
    'scopes': ['https://www.googleapis.com/auth/contacts'],
    'expiry': '2099-01-01T00:00:00Z',
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port: int = sock.getsockname()[1]
        return port


def _environment(home: Path, port: int) -> dict[str, str]:
    env = dict(os.environ)
    for name in ('SECRET_KEY', 'CONTACT_LIST_PORT', 'CONTACT_LIST_RESTARTING'):
        env.pop(name, None)
    # System folders only: the build machine's own Python must not lend the
    # download a library it is missing.
    if sys.platform == 'win32':
        env['PATH'] = os.path.join(os.environ['SYSTEMROOT'], 'System32')
    else:
        env['PATH'] = '/usr/bin:/bin'
    temp = home / 'tmp'
    temp.mkdir()
    env.update({
        'HOME': str(home), 'USERPROFILE': str(home),    # USERPROFILE: Windows
        'CONTACT_LIST_DB': str(home / 'contacts.db'),
        'PORT': str(port),
        'LWSM_MANAGED': '1',                # no tray icon and no browser page
        'APPIMAGE_EXTRACT_AND_RUN': '1',    # an AppImage then needs no FUSE
        # Killing a one-file build leaves its unpacked copy behind: keep it here.
        'TMPDIR': str(temp), 'TEMP': str(temp), 'TMP': str(temp),
    })
    return env


def _wait_until_serving(process: subprocess.Popen[bytes], port: int) -> str | None:
    """None once the port answers, else what went wrong."""
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return f'the app exited with code {process.returncode} before serving'
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                return None
        except OSError:
            time.sleep(0.25)
    return f'the app did not serve within {START_SECONDS} seconds'


def _check_page(url: str, expected: str) -> str | None:
    """None when the page answers 200 and holds the text, else what went wrong."""
    try:
        with urllib.request.urlopen(url, timeout=PAGE_SECONDS) as reply:  # noqa: S310 -- our own http://127.0.0.1 URL
            status, body = reply.status, reply.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        return f'answered {exc.code}'
    except OSError as exc:
        return f'did not answer: {exc}'
    if status != 200:
        return f'answered {status}'
    return None if expected in body else f'answered 200 but without {expected!r}'


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Stop the launcher and its children: a one-file .exe and an AppImage both
    run the real app as a child, which would outlive a plain kill."""
    if sys.platform == 'win32':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)],
                       capture_output=True, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass    # it had already exited
    process.wait(timeout=30)


def smoke(command: list[str]) -> list[str]:
    """Start ``command``, fetch each page, stop it, and return the problems."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        home = Path(folder)
        config_dir = home / '.config' / 'contact-list'
        config_dir.mkdir(parents=True)
        (config_dir / 'token.json').write_text(json.dumps(TOKEN))
        # The page asks only whether this file exists.
        (config_dir / 'credentials.json').write_text('{}')
        port = _free_port()
        # In full, because Wine does not find a relative path written with "/".
        launcher = os.path.abspath(command[0])
        process = subprocess.Popen([launcher, *command[1:]], env=_environment(home, port),
                                   start_new_session=True)
        try:
            problem = _wait_until_serving(process, port)
            if problem:
                problems = [problem]
            else:
                problems = []
                for page, expected in PAGES:
                    problem = _check_page(f'http://127.0.0.1:{port}{page}', expected)
                    print(f'{page}: {problem or "ok"}', flush=True)
                    if problem:
                        problems.append(f'{page} {problem}')
        finally:
            _stop(process)
        log = config_dir / 'contact-list.log'
        if problems and log.exists():
            print(f'--- {log.name}\n{log.read_text(errors="replace")}---', flush=True)
        return problems


def main() -> int:
    if len(sys.argv) < 2:
        print(f'usage: {sys.argv[0]} <launcher> [argument ...]', file=sys.stderr)
        return 2
    problems = smoke(sys.argv[1:])
    for problem in problems:
        print(f'error: {problem}', file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
