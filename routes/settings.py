from __future__ import annotations

import phonenumbers
from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

import server_control
import settings as settings_mod
from config import Config
from db import get_db

bp = Blueprint('settings', __name__)

# Keys the form is allowed to submit (the full settings surface).
_FORM_KEYS = tuple(settings_mod.SETTINGS_DEFAULTS.keys())


def _choices() -> dict:
    """Choice lists for the template's <select> controls."""
    return {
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
    return render_template('settings.html', settings=g.settings, **_choices())


@bp.route('/settings', methods=['POST'])
def save_settings() -> ResponseReturnValue:
    updates = {k: request.form[k] for k in _FORM_KEYS if k in request.form}
    errors = settings_mod.update_settings(get_db(), updates)
    if errors:
        # Re-render with the SUBMITTED values + the same choice lists as GET.
        submitted = dict(g.settings)
        submitted.update(updates)
        return render_template(
            'settings.html', settings=submitted, errors=errors, **_choices()
        ), 400
    flash('Settings saved.', 'success')
    return redirect(url_for('settings.settings_page'))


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
