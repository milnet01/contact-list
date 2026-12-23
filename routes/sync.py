from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    url_for,
)
from flask.typing import ResponseReturnValue

import google_sync
import models
from db import get_db

log = logging.getLogger(__name__)

bp = Blueprint('sync', __name__)

# Absolute path to the standalone auth script, used from source by _auth_command.
auth_script = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'google_auth.py')


def _auth_command(frozen: bool) -> list[str]:
    """argv for the Google-auth child. Frozen: re-invoke this binary with the flag
    (launcher.py routes it to google_auth.main()). From source: run the .py."""
    if frozen:
        return [sys.executable, '--google-auth']
    return [sys.executable, auth_script]


@bp.route('/sync')
def sync_page() -> ResponseReturnValue:
    config = current_app.config
    db = get_db()

    sync_state = db.execute('SELECT * FROM sync_state WHERE id = 1').fetchone()

    return render_template(
        'sync.html',
        has_credentials=google_sync.has_credentials(config),
        credentials_path=config['GOOGLE_CREDENTIALS_FILE'],
        is_authenticated=google_sync.is_authenticated(config),
        needs_reconsent=google_sync.needs_reconsent(config),
        sync_state=sync_state,
    )


@bp.route('/sync/authorize', methods=['POST'])
def authorize() -> ResponseReturnValue:
    config = current_app.config

    if not google_sync.has_credentials(config):
        flash('Google credentials file not found. See setup instructions.', 'error')
        return redirect(url_for('sync.sync_page'))

    # A sync still running would write the old account's contacts back (CL-0338).
    with google_sync.sync_held_off() as held:
        if held:
            _sign_in()
        else:
            flash(google_sync.SYNC_RUNNING_MESSAGE, 'warning')
    return redirect(url_for('sync.sync_page'))


def _sign_in() -> None:
    """Sign in to Google in the browser, and say how it went."""
    # The user may choose another account. First, so a failure here changes nothing.
    models.forget_google_account(get_db())

    # Use InstalledAppFlow via the standalone auth script (or this binary, frozen)
    cmd = _auth_command(getattr(sys, 'frozen', False))
    try:
        # A file, not a pipe: a browser the script starts can keep a pipe open, and
        # the wait for its end then outlasts the sign-in (CL-0349).
        with tempfile.TemporaryFile() as said:
            result = subprocess.run(
                cmd, stdout=subprocess.DEVNULL, stderr=said, timeout=120,
                check=False,  # the return code is read below
            )
            said.seek(0)
            errors = said.read().decode('utf-8', errors='replace')
        if result.returncode == 0:
            log.info('Google authentication succeeded')
            flash('Successfully connected to Google.', 'success')
        else:
            log.error('Auth script failed (rc=%d): %s', result.returncode, errors)
            flash('Authentication failed. Check the logs for details.', 'error')
    except subprocess.TimeoutExpired:
        log.error('Auth script timed out after 120s')
        flash('Authentication timed out. Please try again.', 'error')
    except Exception:
        log.exception('Auth script error')
        flash('Authentication error. Check the logs for details.', 'error')


@bp.route('/sync/start', methods=['POST'])
def start_sync() -> ResponseReturnValue:
    config = current_app.config
    db = get_db()

    r = google_sync.sync_contacts(config, db, g.settings['phone_region'])
    summary = ', '.join(_summary_parts(r)) + '.'
    if r.error == google_sync.SYNC_RUNNING_MESSAGE:
        flash(r.error, 'warning')
    elif not r.error:
        flash('Sync complete: ' + summary, 'success')
    elif _did_any_work(r):
        # CL-0116: work committed before the error stays done, so say what it was.
        flash(f'Sync failed: {r.error} Before it stopped: {summary}', 'error')
    else:
        flash(f'Sync failed: {r.error}', 'error')

    return redirect(url_for('sync.sync_page'))


def _did_any_work(r: google_sync.SyncResult) -> bool:
    return any((r.pulled, r.deleted, r.created, r.updated, r.conflicts_local,
                r.conflicts_google, r.push_no_time, r.skipped, r.not_imported))


# The report travels in the session cookie, which a browser drops, report and
# all, past about 4 KB (CL-0175).
_NAMES_SHOWN = 10
_NAME_CHARS_SHOWN = 40


def _names_text(names: list[str]) -> str:
    text = ', '.join(
        n if len(n) <= _NAME_CHARS_SHOWN else n[:_NAME_CHARS_SHOWN - 1] + '…'
        for n in names[:_NAMES_SHOWN])
    if len(names) > _NAMES_SHOWN:
        log.info("Google's copy was kept for: %s", ', '.join(names))
        text += f' and {len(names) - _NAMES_SHOWN} more (the log names them all)'
    return text


def _summary_parts(r: google_sync.SyncResult) -> list[str]:
    """The counts of one sync run, as phrases for the flash message."""
    parts = [f'{r.pulled} imported from Google']
    if r.deleted:
        parts.append(f'{r.deleted} moved to the trash (no longer on Google)')
    if r.created:
        parts.append(f'{r.created} created on Google')
    if r.updated:
        parts.append(f'{r.updated} updated')
    conflicts = r.conflicts_local + r.conflicts_google
    if conflicts:
        parts.append(
            f'{conflicts} conflict{"s" if conflicts != 1 else ""} resolved '
            f'({r.conflicts_local} kept yours, {r.conflicts_google} kept Google)')
    if r.push_no_time:
        parts.append(
            f"{r.push_no_time} edit{'s' if r.push_no_time != 1 else ''} "
            "couldn't be pushed (Google's edit time was unavailable)")
    if r.no_time_google:
        # Spec §7, CL-0126: Google's copy won after repeated misses, so name
        # the contacts whose local edit was lost.
        parts.append(
            f"Google's copy was kept for {_names_text(r.no_time_google)}, since "
            'Google gave no edit time; redo those edits')
    if r.skipped:
        parts.append(f'{r.skipped} skipped')
    if r.not_imported:
        parts.append(f'{r.not_imported} could not be brought in from Google and will be '
                     'tried again (see the log)')
    return parts


@bp.route('/sync/disconnect', methods=['POST'])
def disconnect() -> ResponseReturnValue:
    if google_sync.revoke_credentials(current_app.config):
        flash('Disconnected from Google.', 'success')
    else:
        flash('Disconnected here, but Google did not confirm it. To be sure, remove this '
              "app's access in your Google Account, under third-party connections.", 'warning')
    return redirect(url_for('sync.sync_page'))
