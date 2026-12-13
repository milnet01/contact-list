"""CL-0138: files that hold secrets or contact data are git-ignored, so they
cannot be committed and published by accident."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    shutil.which('git') is None or not (ROOT / '.git').exists(),
    reason='needs a git checkout',
)


def _ignored(name: str) -> bool:
    # --no-index: answer from the patterns alone, even if a file of that name
    # were tracked.
    result = subprocess.run(
        ['git', 'check-ignore', '-q', '--no-index', name],
        cwd=ROOT, check=False,
    )
    return result.returncode == 0


@pytest.mark.parametrize('name', [
    'client_secret_123-abc.apps.googleusercontent.com.json',  # Google's download name
    'credentials.json',
    'token.json',
    'contacts.db',
    'backup.db',
    'backup.db-wal',
    'backup.db-shm',
    'export.vcf',
    'export.csv',
    'sub/folder/export.csv',
])
def test_private_file_is_ignored(name: str) -> None:
    assert _ignored(name), f'{name} is not git-ignored'


@pytest.mark.parametrize('name', ['requirements.txt', 'photos.py', 'tests/test_photos.py'])
def test_source_file_is_not_ignored(name: str) -> None:
    assert not _ignored(name), f'{name} is git-ignored'
