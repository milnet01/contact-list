from __future__ import annotations

import contextlib
import hmac
import logging
import os
import secrets
import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Flask, Response, abort, g, render_template, request, session
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import SecurityError

import backup
import config as config_mod
import photos
import settings as settings_mod
from config import APP_VERSION, Config, ensure_private_dir, megabytes_text
from db import close_db, get_db, init_db
from models import (
    LABELS,
    MAX_CF_NAME_LEN,
    MAX_CF_VALUE_LEN,
    MAX_CUSTOM_FIELDS,
    backfill_extra_keys,
    backfill_lookup,
    backfill_tag_keys,
    show_label,
)
from resources import resource_path


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=resource_path('templates'),
        static_folder=resource_path('static'),
    )

    app.config.from_mapping(config_mod.WEB_SECURITY)
    if test_config is None:
        app.config.from_object(Config)
    else:
        app.config.update(test_config)

    # Logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    # basicConfig pins the ROOT level, which is the level Werkzeug's request
    # logger uses -- and that logger writes the full request line including the
    # query string. Contact search covers name, email, phone and notes, so on a
    # frozen build the search terms persisted to a rotating log file under the
    # config directory, undocumented and unredacted (CL-0072). Our own INFO
    # lines are still wanted, so raise Werkzeug's alone rather than the root's.
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    log = logging.getLogger(__name__)

    # The credentials dir holds credentials.json and the OAuth token. Lock it
    # before the photos dir is made inside it; otherwise it is left at the
    # umask's 0755 whenever SECRET_KEY is set, since persisting the key is what
    # used to tighten it (CL-0069).
    creds_dir = app.config.get('GOOGLE_CREDENTIALS_DIR', Config.GOOGLE_CREDENTIALS_DIR)
    ensure_private_dir(creds_dir)
    # Contact photos dir (CL-0026). Default it from the credentials dir when a
    # test_config didn't set it explicitly (test_config uses update(), not
    # from_object, so Config.PHOTOS_DIR isn't present), then create it 0700.
    # The backups dir likewise. The README says to put a backup in it on a new
    # computer, so it is there from the start; making a backup says what is wrong.
    app.config.setdefault('PHOTOS_DIR', os.path.join(creds_dir, 'photos'))
    app.config.setdefault('BACKUPS_DIR', os.path.join(creds_dir, 'backups'))
    ensure_private_dir(app.config['PHOTOS_DIR'])
    with contextlib.suppress(OSError):
        ensure_private_dir(app.config['BACKUPS_DIR'])

    # Before the database is opened: a restore may have been killed part-way.
    backups = backup.DailyState(restore_failed=not backup.finish_restore(app.config))
    app.extensions['backups'] = backups

    # Database lifecycle
    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()
        # CL-0066: contacts written before migration 013 -- or by anything
        # outside the app, such as a restored dump -- have no derived lookup
        # row, which would leave them out of the alpha nav's counts and out of
        # duplicate detection. One indexed anti-join; a no-op once every
        # contact has a row.
        backfill_lookup(get_db())
        backfill_tag_keys(get_db())
        backfill_extra_keys(get_db())

    log.info('App initialized — database: %s', app.config['DATABASE'])

    # ------------------------------------------------------------------
    # Request hooks, template globals and filters
    # ------------------------------------------------------------------

    # CSRF: csrf_token() mints the per-session token; _check_csrf rejects any
    # unsafe request that does not echo it.
    def csrf_token() -> str:
        if '_csrf_token' not in session:
            session['_csrf_token'] = secrets.token_hex(32)
        return session['_csrf_token']

    @app.before_request
    def _log_request() -> None:
        log.debug('%s %s', request.method, request.path)

    @app.before_request
    def _load_settings() -> None:
        try:
            g.settings = settings_mod.get_settings(get_db())
        except sqlite3.Error:
            # Never let a settings-load failure 500 the request; fall back to
            # defaults so the page (and error pages) still render. Logged, so a
            # broken settings table does not silently revert them forever.
            log.warning('Could not load settings; using defaults', exc_info=True)
            g.settings = dict(settings_mod.SETTINGS_DEFAULTS)

    @app.before_request
    def _check_csrf() -> None:
        # Exempt the safe methods rather than list the unsafe ones, so a route
        # added later under PATCH or any other method is protected by default.
        if request.method in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            return
        if isinstance(request.routing_exception, SecurityError):
            return      # an unknown Host: Flask answers it next with 400
        # Another program on 127.0.0.1 can read our cookie and its CSRF token,
        # so the browser's own word on where the request came from is checked
        # too (CL-0131). A client that sends neither header is not a browser.
        origin = request.headers.get('Origin')
        if origin is not None and origin != f'{request.scheme}://{request.host}':
            abort(403)
        if request.headers.get('Sec-Fetch-Site', 'same-origin') not in (
            'same-origin', 'none',
        ):
            abort(403)
        token = request.form.get('_csrf_token', '')
        expected = session.get('_csrf_token', '')
        # Bytes: compare_digest raises TypeError on a non-ASCII str (CL-0142).
        if not token or not expected or not hmac.compare_digest(
            token.encode(), expected.encode()
        ):
            abort(403)

    def current_settings() -> dict:
        """The request's settings, or the defaults when ``_load_settings`` did
        not run -- e.g. an error raised before the before_request hooks."""
        return getattr(g, 'settings', None) or settings_mod.SETTINGS_DEFAULTS

    def contact_count() -> int:
        """Total contacts for the nav badge, cached on ``g`` for the request.

        The badge renders on every page (base.html), so the count is needed
        widely — but the contacts-list route already computes the same total.
        Caching it on ``g`` lets that route pre-seed the value and skip the
        second COUNT, and dedups the query if several templates render in one
        request (CL-0031)."""
        count = getattr(g, 'contact_count', None)
        if count is None:
            try:
                count = get_db().execute('SELECT COUNT(*) FROM contacts').fetchone()[0]
            except sqlite3.Error:
                log.warning('Could not count contacts', exc_info=True)
                count = 0
            g.contact_count = count
        return count

    def last_synced() -> str | None:
        """Google's last-sync timestamp for the footer, memoised on ``g``.

        Runs on every response (including error pages), so a DB failure must
        degrade to None/"Never" rather than recurse into another 500 — the same
        defensive shape as ``contact_count()`` (CL-0033)."""
        # hasattr (not a None check) distinguishes "not yet computed" from
        # "computed as None" — None is a valid cached value here.
        if not hasattr(g, 'last_synced'):
            try:
                row = get_db().execute(
                    'SELECT last_synced_at FROM sync_state WHERE id = 1'
                ).fetchone()
                g.last_synced = row['last_synced_at'] if row else None
            except sqlite3.Error:
                log.warning('Could not read the last sync time', exc_info=True)
                g.last_synced = None
        return g.last_synced

    @app.context_processor
    def _inject_globals() -> dict:
        return {
            'csrf_token': csrf_token,
            'active_nav': request.path,
            'app_version': APP_VERSION,
            'contact_count': contact_count(),
            'last_synced': last_synced(),
            'settings': current_settings(),
            'photo_limit': megabytes_text(photos.MAX_PHOTO_BYTES),
            'contact_types': config_mod.VALID_CONTACT_TYPES,
            'backup_notices': backups.notices(),
            'cf_limits': {
                'count': MAX_CUSTOM_FIELDS,
                'name': MAX_CF_NAME_LEN,
                'value': MAX_CF_VALUE_LEN,
            },
            'value_labels': list(LABELS.values()),
        }

    app.add_template_filter(show_label)

    @app.template_filter('friendly_date')
    def friendly_date(value: str) -> str:
        """Convert an ISO-8601 UTC timestamp to the user's timezone and format."""
        if not value:
            return ''
        s = current_settings()
        try:
            dt = datetime.fromisoformat(value)  # 3.11+ reads a trailing Z
            dt = dt.astimezone(ZoneInfo(s['timezone']))
            fmt = settings_mod.DATE_FORMATS.get(
                s['date_format'], settings_mod.DATE_FORMATS['dmy_hm']
            )
            return dt.strftime(fmt)
        except (ValueError, AttributeError, ZoneInfoNotFoundError):
            return value

    @app.template_filter('day_month')
    def day_month(value: date) -> str:
        """A yearless date (a birthday) in the day-and-month form of the
        user's date format, so it reads like every other date in the app."""
        s = current_settings()
        fmt = settings_mod.DAY_MONTH_FORMATS.get(
            s['date_format'], settings_mod.DAY_MONTH_FORMATS['dmy_hm']
        )
        return value.strftime(fmt)

    # ------------------------------------------------------------------
    # Security headers
    # ------------------------------------------------------------------

    @app.after_request
    def _security_headers(response: Response) -> Response:
        csp = (
            "default-src 'self'; "
            "style-src 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            "object-src 'none'; "
            "base-uri 'self'"
        )
        response.headers['Content-Security-Policy'] = csp
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        # Without it any website can load /contacts/<id>/photo as an <img> and
        # learn which contacts have photos (CL-0132).
        response.headers['Cross-Origin-Resource-Policy'] = 'same-origin'
        # Contact pages carry names, numbers and notes; without this they sit in
        # the browser's on-disk cache after the tab is closed (CL-0072).
        # setdefault, so the photo route's deliberate one-day max-age (CL-0034)
        # is left alone -- an image the user already has is not the exposure,
        # and re-downloading every avatar per navigation is what CL-0034 fixed.
        response.headers.setdefault('Cache-Control', 'no-store')
        return response

    @app.after_request
    def _daily_backup(response: Response) -> Response:
        """Make the daily copy once this page has been sent (CL-0301). A file answer
        never runs the callback, so only a page may set it."""
        if (app.config.get('AUTO_BACKUP') and request.method == 'GET'
                and response.mimetype == 'text/html' and backup.daily_due(backups)):
            response.call_on_close(lambda: backup.make_daily(app.config, backups))
        return response

    # ------------------------------------------------------------------
    # Error handlers
    # ------------------------------------------------------------------

    @app.errorhandler(403)
    def forbidden(e: Exception) -> ResponseReturnValue:
        return render_template('error.html', code=403, message='Forbidden.'), 403

    @app.errorhandler(404)
    def not_found(e: Exception) -> ResponseReturnValue:
        return render_template('error.html', code=404, message='Page not found.'), 404

    @app.errorhandler(413)
    def too_large(e: Exception) -> ResponseReturnValue:
        return render_template(
            'error.html', code=413, message='That is too large to upload.'
        ), 413

    @app.errorhandler(500)
    def server_error(e: Exception) -> ResponseReturnValue:
        log.error('500 Internal Server Error: %s', e, exc_info=e)
        return render_template(
            'error.html', code=500, message='Something went wrong.'
        ), 500

    # ------------------------------------------------------------------
    # Blueprints
    # ------------------------------------------------------------------

    # import_export, merge and trash attach their routes to contacts_bp; importing them
    # runs the @bp.route decorators so the routes exist before registration.
    from routes import import_export, merge, trash  # noqa: F401
    from routes.contacts import RowIdConverter
    from routes.contacts import bp as contacts_bp
    from routes.settings import bp as settings_bp
    from routes.sync import bp as sync_bp

    app.url_map.converters['int'] = RowIdConverter  # before any route is added
    app.register_blueprint(contacts_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(sync_bp)

    with app.app_context():
        try:
            trash.purge_trash(app.config, get_db())
        except sqlite3.Error:
            log.warning('Could not remove old contacts from the trash', exc_info=True)

    return app


if __name__ == '__main__':
    import sys

    from config import PortError, resolve_port

    app = create_app()
    # PORT (a process manager) overrides CONTACT_LIST_PORT → 5002; an invalid
    # PORT exits non-zero rather than falling back silently (CL-0056). Resolved
    # here rather than in the Config class body so a bad value is a clear error
    # at startup, not an import-time traceback.
    try:
        port, _ = resolve_port(app.config['PORT'])
    except PortError as exc:
        print(f'error: {exc}', file=sys.stderr, flush=True)
        sys.exit(2)
    print(f'Listening on http://127.0.0.1:{port}', flush=True)
    # Bind the literal loopback address, not 'localhost' — the latter can
    # resolve to ::1 or, under an unusual /etc/hosts, a broader interface.
    # Matches the localhost-only contract in DESIGN.md §6.3 (CL-0021).
    app.run(host='127.0.0.1', port=port, debug=False)
