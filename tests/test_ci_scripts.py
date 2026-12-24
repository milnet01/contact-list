"""local-ci.sh and the pre-push hook (roadmap CL-0182 to CL-0184), run in a
throwaway repository where every tool they call is a stand-in."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYTHONS = ('3.12', '3.13', '3.14', '3.15')     # ci.yml's matrix

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='bash scripts')


def _script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/usr/bin/env bash\n{body}\n')
    path.chmod(0o755)


@pytest.fixture()
def repo(tmp_path):
    """A repository holding the real scripts, run with the stand-ins on PATH."""
    folder = tmp_path / 'repo'
    for name in ('local-ci.sh', '.githooks/pre-push'):
        _script(folder / name, '')
        (folder / name).write_text((ROOT / name).read_text())
    workflow = folder / '.github/workflows/ci.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text((ROOT / '.github/workflows/ci.yml').read_text())
    for name in ('requirements.txt', 'requirements-dev.txt'):
        (folder / name).write_text('')
    (folder / '.gitignore').write_text('.ci-venvs/\n')
    (folder / 'code.py').write_text('print("hello")\n' * 5)
    _script(folder / 'scripts/gate.sh', 'exit 0')

    tools = tmp_path / 'tools'
    # "pythonX -m venv <folder>" makes a folder whose python and pip do nothing.
    fake_python = ('if [ "$2" = venv ]; then mkdir -p "$3/bin"; '
                   'for t in python pip; do printf "#!/bin/sh\\n" > "$3/bin/$t"; '
                   'chmod +x "$3/bin/$t"; done; else echo fake; fi')
    for version in PYTHONS:
        _script(tools / f'python{version}', fake_python)
    _script(tools / 'npm', 'exit 0')
    _script(tools / 'gh', 'echo success')
    home = tmp_path / 'home'
    _script(home / '.claude/githooks/pre-push', 'exit 0')     # the secret scan

    env = {
        'PATH': f'{tools}{os.pathsep}{os.environ["PATH"]}', 'HOME': str(home),
        'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.com',
        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.com',
    }

    class Repo:
        path = folder

        def run(self, *args, **kwargs):
            # Its own session, so a signal sent too widely cannot reach pytest.
            return subprocess.run(args, cwd=folder, env={**env, **kwargs.pop('env', {})},
                                  capture_output=True, text=True, timeout=60,
                                  check=False, start_new_session=True, **kwargs)

        def commit(self) -> str:
            self.run('git', 'add', '-A')
            assert self.run('git', 'commit', '-qm', 'x').returncode == 0
            return self.run('git', 'rev-parse', 'HEAD').stdout.strip()

    repo = Repo()
    repo.run('git', 'init', '-q', '-b', 'main')
    return repo


def test_an_inherited_pytest_addopts_does_not_reach_the_tests(repo):
    """CL-0182: "-k something" from the shell ran a few tests, and the run was
    still recorded as a full pass."""
    _script(repo.path / 'scripts/gate.sh', 'echo "ADDOPTS=[$PYTEST_ADDOPTS]"')
    repo.commit()
    done = repo.run('./local-ci.sh', env={'PYTEST_ADDOPTS': '-k nothing'})
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count('ADDOPTS=[') == len(PYTHONS) + 1     # and the JS step
    assert 'cache_dir=' in done.stdout
    python_legs = [line for line in done.stdout.splitlines() if 'cache_dir=' in line]
    assert len(python_legs) == len(PYTHONS)
    assert not any('nothing' in line for line in python_legs)
    assert 'Recorded a full pass' in done.stdout


def test_the_task_count_matches_the_tasks_finished(repo):
    """quiet-machine shows how far a run is: the total given first must equal
    the steps that then report, so a step added to gate.sh changes both."""
    (repo.path / 'scripts/gate.sh').write_text((ROOT / 'scripts/gate.sh').read_text())
    tools = repo.path.parent / 'tools'
    for name in ('ruff', 'mypy', 'djlint', 'pytest', 'npx'):
        _script(tools / name, 'exit 0')
    _script(tools / 'quiet-machine', 'echo "$*" >> "$HOME/tasks"')
    repo.commit()
    done = repo.run('./local-ci.sh')
    assert done.returncode == 0, done.stdout + done.stderr
    first, *rest = (repo.path.parent / 'home/tasks').read_text().splitlines()
    assert set(rest) == {'tasks +1'}
    assert first == f'tasks {len(rest)}'


@pytest.mark.parametrize('new_name', ['docs/code.md', 'code.md'])
def test_code_renamed_to_a_document_still_runs_the_checks(repo, new_name):
    """CL-0183: with rename detection git lists only the new name."""
    _script(repo.path / 'local-ci.sh', 'echo "CHECKS RAN"')
    before = repo.commit()
    (repo.path / 'docs').mkdir()
    repo.run('git', 'mv', 'code.py', new_name)
    after = repo.commit()
    done = repo.run('.githooks/pre-push', 'origin', 'url',
                    input=f'refs/heads/main {after} refs/heads/main {before}\n')
    assert 'CHECKS RAN' in done.stdout, done.stdout + done.stderr


def test_a_secret_scan_that_ignores_its_input_does_not_refuse_the_push(repo):
    """CL-0316: a pipe to the scan broke when the scan ended first, and the hook
    then refused the push without a word. More input than a pipe holds makes
    that certain, not a matter of timing."""
    _script(repo.path / 'local-ci.sh', 'echo "CHECKS RAN"')
    before = repo.commit()
    (repo.path / 'code.py').write_text('changed\n')
    after = repo.commit()
    deleted_branch = f'(delete) {"0" * 40} refs/heads/old {before}\n'
    done = repo.run('.githooks/pre-push', 'origin', 'url',
                    input=deleted_branch * 1000
                    + f'refs/heads/main {after} refs/heads/main {before}\n')
    assert 'CHECKS RAN' in done.stdout, (done.returncode, done.stderr)


def test_a_branch_that_moves_during_the_checks_is_not_pushed(repo):
    """CL-0325: git reads the branch again after the hook, so a commit made while
    the checks ran went out untested."""
    _script(repo.path / 'local-ci.sh', 'git commit -q --allow-empty -m late; echo "CHECKS RAN"')
    before = repo.commit()
    (repo.path / 'code.py').write_text('changed\n')
    after = repo.commit()
    done = repo.run('.githooks/pre-push', 'origin', 'url',
                    input=f'refs/heads/main {after} refs/heads/main {before}\n')
    assert 'CHECKS RAN' in done.stdout
    assert done.returncode == 1
    assert 'moved while the checks ran' in done.stderr


def test_a_scan_of_an_unknown_range_covers_the_whole_history(repo):
    """CL-0351: gitleaks scans nothing and succeeds when the remote's commit is
    not in this clone, so a push went out unscanned."""
    (repo.path.parent / 'home/.claude/githooks/pre-push').unlink()
    _script(repo.path.parent / 'tools/gitleaks', 'echo "SCAN $*"')
    _script(repo.path / 'local-ci.sh', 'exit 0')
    before = repo.commit()
    (repo.path / 'code.py').write_text('changed\n')
    after = repo.commit()
    for remote, scanned in ((before, f'{before}..{after}'), ('1' * 40, after),
                            ('0' * 40, after)):
        done = repo.run('.githooks/pre-push', 'origin', 'url',
                        input=f'refs/heads/main {after} refs/heads/main {remote}\n')
        assert f'--log-opts={scanned} ' in done.stdout, done.stdout + done.stderr


def test_new_files_hidden_by_a_git_setting_still_refuse_the_push(repo):
    """CL-0351: the checks would pass with a file the pushed commit lacks."""
    _script(repo.path / 'local-ci.sh', 'echo "CHECKS RAN"')
    before = repo.commit()
    (repo.path / 'code.py').write_text('changed\n')
    after = repo.commit()
    repo.run('git', 'config', 'status.showUntrackedFiles', 'no')
    (repo.path / 'forgotten.py').write_text('x = 1\n')
    done = repo.run('.githooks/pre-push', 'origin', 'url',
                    input=f'refs/heads/main {after} refs/heads/main {before}\n')
    assert done.returncode == 1
    assert 'forgotten.py' in done.stderr
    assert 'CHECKS RAN' not in done.stdout


@pytest.mark.parametrize('signal_name', ['TERM', 'HUP'])
def test_stopping_the_checks_leaves_their_caller_running(repo, signal_name):
    """CL-0184: and it stops the tools it started."""
    _script(repo.path / 'scripts/gate.sh', 'echo $$ >> "$HOME/started"; exec sleep 30')
    _script(repo.path / 'caller.sh', '''
./local-ci.sh > /dev/null 2>&1 &
checks=$!
for _ in $(seq 100); do
    [ "$(cat "$HOME/started" 2>/dev/null | wc -l)" = 3 ] && break
    sleep 0.1
done
kill -"$1" "$checks"
wait "$checks"
echo "caller survived, checks ended with $?"
sleep 0.5
for p in $(cat "$HOME/started"); do
    kill -0 "$p" 2>/dev/null && echo "still running: $p" && kill "$p"
done
exit 0''')
    repo.commit()
    done = repo.run('./caller.sh', signal_name)
    assert 'caller survived, checks ended with 130' in done.stdout, (done.returncode, done.stdout)
    assert 'still running' not in done.stdout
