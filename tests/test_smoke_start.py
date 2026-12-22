"""packaging/smoke_start.py, the check release.yml runs on each download
(CL-0298): it passes on a working app and fails on each kind of broken one."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Stands in for a broken download: "/" works, "/sync" does what SYNC says.
BROKEN_APP = '''
import http.server, os

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = (200, b"<html>") if self.path == "/" else SYNC
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

http.server.HTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
'''


def _smoke(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / 'packaging/smoke_start.py'), *command],
        capture_output=True, text=True, timeout=120, check=False)


def _smoke_broken(tmp_path, sync: tuple[int, bytes]) -> subprocess.CompletedProcess[str]:
    app = tmp_path / 'broken.py'
    app.write_text(BROKEN_APP.replace('SYNC', repr(sync)))
    return _smoke(sys.executable, str(app))


def test_the_real_app_passes():
    result = _smoke(sys.executable, str(ROOT / 'launcher.py'))
    assert result.returncode == 0, result.stdout + result.stderr
    assert '/sync: ok' in result.stdout


def test_a_page_that_answers_500_fails(tmp_path):
    result = _smoke_broken(tmp_path, (500, b'broken'))
    assert result.returncode == 1
    assert 'error: /sync answered 500' in result.stderr


def test_a_sync_page_that_could_not_load_the_token_fails(tmp_path):
    result = _smoke_broken(tmp_path, (200, b'Connect Google Account'))
    assert result.returncode == 1
    assert "error: /sync answered 200 but without 'Sync Now'" in result.stderr


def test_an_app_that_exits_at_once_fails():
    result = _smoke(sys.executable, '-c', 'raise SystemExit(3)')
    assert result.returncode == 1
    assert 'exited with code 3 before serving' in result.stderr


def test_every_release_build_is_started():
    jobs = (ROOT / '.github/workflows/release.yml').read_text().split('\n  build-')[1:]
    assert len(jobs) == 3
    for job in jobs:
        assert 'packaging/smoke_start.py' in job.split('\n  release:')[0]
