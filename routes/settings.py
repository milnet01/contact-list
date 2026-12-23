from __future__ import annotations

import logging
import os
import sqlite3

import phonenumbers
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

import backup
import server_control
import settings as settings_mod
from config import Config
from db import get_db

log = logging.getLogger(__name__)

bp = Blueprint('settings', __name__)

# The page's tabs, in order; each names its panel, tab-<name>.
_TABS = ('appearance', 'dates', 'contacts', 'backup', 'server')

_BACKUP_KINDS = {
    'daily': 'Daily', 'manual': 'Made by you', 'before-restore': 'Before a restore'}

# Keys the form is allowed to submit (the full settings surface).
_FORM_KEYS = tuple(settings_mod.SETTINGS_DEFAULTS.keys())


def _page_data() -> dict:
    """What the page shows besides the settings: the choice lists for its <select>
    controls, the backups, and the tab to open."""
    tab = request.args.get('tab')
    return {
        'open_tab': tab if tab in _TABS else _TABS[0],
        'backups': backup.list_backups(current_app.config['BACKUPS_DIR']),
        'backups_dir': current_app.config['BACKUPS_DIR'],
        # Restarting would escape the process manager that started it (CL-0345).
        'managed': os.environ.get('LWSM_MANAGED') == '1',
        'backup_kinds': _BACKUP_KINDS,
        'timezones': settings_mod.timezones(),
        'date_formats': settings_mod.DATE_FORMATS,
        'themes': list(settings_mod.THEMES),
        'densities': settings_mod.DENSITIES,
        'views': settings_mod.VIEWS,
        'sorts': settings_mod.SORTS,
        'sort_dirs': settings_mod.SORT_DIRS,
        'regions': sorted(phonenumbers.SUPPORTED_REGIONS),
        'birthday_reminders': settings_mod.BIRTHDAY_REMINDERS,
        'max_per_page': Config.MAX_CONTACTS_PER_PAGE,
    }


@bp.route('/about')
def about() -> ResponseReturnValue:
    return render_template('about.html')


@bp.route('/settings')
def settings_page() -> ResponseReturnValue:
    return render_template('settings.html', settings=g.settings, **_page_data())


@bp.route('/settings', methods=['POST'])
def save_settings() -> ResponseReturnValue:
    updates = {k: request.form[k] for k in _FORM_KEYS if k in request.form}
    errors = settings_mod.update_settings(get_db(), updates)
    if errors:
        # Re-render with the SUBMITTED values + the same choice lists as GET.
        submitted = dict(g.settings)
        submitted.update(updates)
        return render_template(
            'settings.html', settings=submitted, errors=errors, **_page_data()
        ), 400
    flash('Settings saved.', 'success')
    return redirect(url_for('settings.settings_page'))


@bp.route('/settings/backup', methods=['POST'])
def back_up_now() -> ResponseReturnValue:
    """Make a backup now (CL-0301)."""
    try:
        backup.make_backup(current_app.config, current_app.extensions['backups'])
    except (backup.BackupError, OSError, sqlite3.Error) as exc:
        log.exception('The backup failed')
        flash(f'No backup was made: {backup.reason(exc)}.', 'error')
    else:
        flash('Your contacts and photos are backed up.', 'success')
    return redirect(url_for('settings.settings_page', tab='backup'))


@bp.route('/settings/restore', methods=['POST'])
def restore_backup() -> ResponseReturnValue:
    """Replace the contacts, photos and settings with a listed backup (CL-0301)."""
    state = current_app.extensions['backups']
    try:
        count = backup.restore(current_app.config, get_db(), request.form.get('name', ''))
    except backup.RestoreUnfinished:
        log.exception('The restore failed part-way')
        state.restore_failed = True     # every page says so
    except (backup.BackupError, OSError, sqlite3.Error) as exc:
        log.exception('The restore failed')
        flash(f'Nothing was restored: {backup.reason(exc)}.', 'error')
    else:
        state.restore_failed = False
        flash(f'{count} contact{"s are" if count != 1 else " is"} back. What you had before '
              'is in the list as "Before a restore".', 'success')
    return redirect(url_for('settings.settings_page', tab='backup'))


@bp.route('/settings/server', methods=['POST'])
def server_control_route() -> ResponseReturnValue:
    """Restart or shut down the local server (CL-0046).

    Named ``server_control_route`` so it does not shadow the imported
    ``server_control`` module. CSRF is enforced by the global ``_check_csrf``
    before_request; the action allow-list makes ``schedule``'s own ValueError
    unreachable from here (belt-and-braces for direct callers)."""
    action = request.form.get('action', '')
    if action not in ('restart', 'shutdown'):
        abort(400)
    server_control.schedule(action)
    return render_template('server_action.html', action=action)
