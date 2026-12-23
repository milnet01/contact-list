import re

import pytest

import models
import settings as settings_mod
from db import get_db


class TestGetSettings:
    def test_defaults_on_empty_table(self, db):
        s = settings_mod.get_settings(db)
        assert s == settings_mod.SETTINGS_DEFAULTS
        assert s is not settings_mod.SETTINGS_DEFAULTS  # a copy, not the module dict

    def test_overlays_saved_row(self, db):
        settings_mod.update_settings(db, {'theme': 'dark'})
        s = settings_mod.get_settings(db)
        assert s['theme'] == 'dark'
        assert s['timezone'] == 'UTC'  # untouched default

    def test_ignores_unknown_stored_key(self, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('bogus', 'x')")
        db.commit()
        s = settings_mod.get_settings(db)
        assert 'bogus' not in s


class TestUpdateSettings:
    def test_saves_valid_values(self, db):
        errors = settings_mod.update_settings(
            db, {'theme': 'nord', 'per_page': '25', 'phone_region': 'US'}
        )
        assert errors == []
        s = settings_mod.get_settings(db)
        assert s['theme'] == 'nord'
        assert s['per_page'] == '25'
        assert s['phone_region'] == 'US'

    @pytest.mark.parametrize('key,value', [
        ('timezone', 'Mars/Phobos'),
        ('theme', 'neon'),
        ('per_page', '0'),
        ('per_page', '9999'),
        ('per_page', 'lots'),
        ('phone_region', 'ZZ'),
        ('sort', 'haircolor'),
        ('default_type', 'alien'),
    ])
    def test_rejects_invalid_value(self, db, key, value):
        errors = settings_mod.update_settings(db, {key: value})
        assert errors  # non-empty
        assert settings_mod.get_settings(db)[key] == settings_mod.SETTINGS_DEFAULTS[key]

    def test_all_or_nothing(self, db):
        # one bad key among good ones -> none persisted
        errors = settings_mod.update_settings(
            db, {'theme': 'dark', 'per_page': 'nope'}
        )
        assert errors
        s = settings_mod.get_settings(db)
        assert s['theme'] == settings_mod.SETTINGS_DEFAULTS['theme']  # default, NOT 'dark'


class TestSettingListsAgree:
    """CL-0212: a setting is written in several lists; half an entry fails here."""

    def test_every_setting_has_a_default_and_a_validator(self):
        assert settings_mod.SETTINGS_VALIDATORS.keys() == settings_mod.SETTINGS_DEFAULTS.keys()

    def test_choice_sets_belong_to_real_settings(self):
        # Only the settings picked from a fixed list have a set here.
        assert settings_mod._ALLOWED.keys() <= settings_mod.SETTINGS_DEFAULTS.keys()

    @pytest.mark.parametrize('key', settings_mod.SETTINGS_DEFAULTS)
    def test_the_default_can_be_saved(self, db, key):
        # Also runs each validator, so one with no _ALLOWED row raises here.
        default = settings_mod.SETTINGS_DEFAULTS[key]
        assert settings_mod.update_settings(db, {key: default}) == []


class TestFriendlyDate:
    def _render(self, app, db, value):
        # Exercise the filter through the app's Jinja env, inside a request so
        # g.settings is populated by the before_request hook.
        with app.test_request_context('/'):
            app.preprocess_request()  # runs before_request hooks -> g.settings
            tmpl = app.jinja_env.from_string("{{ value|friendly_date }}")
            return tmpl.render(value=value)

    def test_default_format_utc(self, app, db):
        out = self._render(app, db, '2026-06-30T14:30:00Z')
        assert out == '30 Jun 2026, 14:30'

    def test_timezone_shifts_hour(self, app, db):
        settings_mod.update_settings(db, {'timezone': 'Asia/Kolkata'})  # UTC+5:30
        out = self._render(app, db, '2026-06-30T14:30:00Z')
        assert out == '30 Jun 2026, 20:00'

    def test_custom_format_key(self, app, db):
        settings_mod.update_settings(db, {'date_format': 'iso'})
        out = self._render(app, db, '2026-06-30T14:30:00Z')
        assert out == '2026-06-30 14:30'

    def test_bad_value_falls_back_to_raw(self, app, db):
        out = self._render(app, db, 'not-a-date')
        assert out == 'not-a-date'

    def test_empty_value(self, app, db):
        out = self._render(app, db, '')
        assert out == ''


class TestPhoneUtil:
    def test_formats_za_number(self):
        import phoneutil
        assert phoneutil.format_phone('0821234567', 'ZA') == '+27 82 123 4567'

    def test_formats_us_number(self):
        import phoneutil
        assert phoneutil.format_phone('2025550123', 'US') == '+1 202-555-0123'

    def test_unparseable_returns_raw(self):
        import phoneutil
        assert phoneutil.format_phone('not a phone', 'ZA') == 'not a phone'


class TestChoicesHaveOneHome:
    """CL-0109: each enum-like choice list is written once, in settings.py."""

    def test_sort_columns_cover_exactly_the_sort_choices(self):
        assert set(models.SORT_COLUMNS) == set(settings_mod.SORTS)

    @pytest.mark.parametrize('key', settings_mod._ALLOWED)
    def test_page_offers_exactly_the_allowed_values(self, app, key):
        html = app.test_client().get('/settings').get_data(as_text=True)
        select = re.search(
            rf'<select id="{key}" name="{key}"[^>]*>(.*?)</select>', html, re.S,
        )
        assert select is not None
        offered = re.findall(r'<option value="([^"]*)"', select.group(1))
        assert len(offered) == len(set(offered))
        assert set(offered) == settings_mod._ALLOWED[key]


class TestSettingsRoute:
    def _csrf(self, client):
        client.get('/settings')
        with client.session_transaction() as sess:
            return sess.get('_csrf_token', '')

    def test_get_renders(self, client):
        resp = client.get('/settings')
        assert resp.status_code == 200
        assert b'Settings' in resp.data

    # CL-0047: the page works without JavaScript, so the server renders every tab.
    @pytest.mark.parametrize('panel', ['appearance', 'dates', 'contacts', 'backup', 'server'])
    def test_every_tab_panel_is_rendered(self, client, panel):
        assert f'id="tab-{panel}"' in client.get('/settings').get_data(as_text=True)

    @pytest.mark.parametrize('control', ['theme', 'timezone', 'per_page'])
    def test_a_control_from_each_form_tab_is_rendered(self, client, control):
        assert f'name="{control}"' in client.get('/settings').get_data(as_text=True)

    def test_no_tab_button_submits_the_form(self, client):
        page = client.get('/settings').get_data(as_text=True)
        tabs = re.findall(r'<button[^>]*role="tab"[^>]*>', page)
        assert len(tabs) == 5
        assert all('type="button"' in tab for tab in tabs)

    def test_post_persists_and_redirects(self, client, db):
        token = self._csrf(client)
        resp = client.post('/settings', data={
            '_csrf_token': token,
            'theme': 'dark',
            'timezone': 'UTC',
            'date_format': 'iso',
            'density': 'compact',
            'view': 'card',
            'phone_region': 'US',
            'per_page': '25',
            'sort': 'created',
            'sort_dir': 'desc',
            'default_type': 'company',
        })
        assert resp.status_code == 302
        assert settings_mod.get_settings(db)['theme'] == 'dark'

    def test_post_invalid_returns_400(self, client):
        token = self._csrf(client)
        resp = client.post('/settings', data={
            '_csrf_token': token,
            'theme': 'neon',  # invalid
        })
        assert resp.status_code == 400
        assert b'Invalid value' in resp.data

    def test_post_without_csrf_403(self, client):
        resp = client.post('/settings', data={'theme': 'dark'})
        assert resp.status_code == 403


class TestThemeRendering:
    def test_auto_theme_omits_attribute(self, client):
        resp = client.get('/contacts')
        assert b'data-theme=""' not in resp.data
        assert b'<html lang="en">' in resp.data

    def test_explicit_theme_emits_attribute(self, client, db):
        settings_mod.update_settings(db, {'theme': 'dark'})
        resp = client.get('/contacts')
        assert b'data-theme="dark"' in resp.data

    def test_body_layout_classes(self, client, db):
        settings_mod.update_settings(db, {'density': 'compact', 'view': 'card'})
        resp = client.get('/contacts')
        assert b'density-compact' in resp.data
        assert b'view-card' in resp.data


class TestDefaultsConsumed:
    def _seed(self, client, db, n):
        # Create n contacts directly via the model for speed.
        import models
        for i in range(n):
            models.create_contact(db, 'individual', f'Person {i:03d}')

    def test_per_page_default_from_settings(self, client, db):
        settings_mod.update_settings(db, {'per_page': '5'})
        self._seed(client, db, 8)
        resp = client.get('/contacts')
        # With per_page=5 and 8 contacts there must be a second page.
        assert b'Page 1 of 2' in resp.data

    def test_explicit_query_arg_overrides_setting(self, client, db):
        settings_mod.update_settings(db, {'per_page': '5'})
        self._seed(client, db, 8)
        resp = client.get('/contacts?per_page=50')
        assert b'Page 1 of 2' not in resp.data  # all on one page

    def test_new_contact_preselects_default_type(self, client, db):
        settings_mod.update_settings(db, {'default_type': 'company'})
        resp = client.get('/contacts/new')
        # the company option is selected, the individual option is not
        assert b'value="company" selected' in resp.data
        assert b'value="individual" selected' not in resp.data


def test_day_month_formats_cover_every_date_format():
    # The birthdays page looks its format up by the date_format key, so a new
    # DATE_FORMATS entry with no DAY_MONTH_FORMATS row would fall back silently.
    import settings
    assert settings.DAY_MONTH_FORMATS.keys() == settings.DATE_FORMATS.keys()


def test_zone_database_is_walked_once(app, monkeypatch):
    # CL-0079: the Settings page walked the whole zone database on every render
    # and again for every submitted timezone -- about 12 ms a walk.
    import zoneinfo
    real = zoneinfo.available_timezones
    walks: list[int] = []

    def counting() -> set[str]:
        walks.append(1)
        return real()

    monkeypatch.setattr(zoneinfo, 'available_timezones', counting)
    if hasattr(settings_mod, 'timezones'):
        settings_mod.timezones.cache_clear()
    client = app.test_client()
    client.get('/settings')
    client.get('/settings')
    with app.app_context():
        assert settings_mod.update_settings(get_db(), {'timezone': 'Europe/London'}) == []
    assert len(walks) == 1
