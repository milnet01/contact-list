"""End-to-end route tests for import, vCard export, and merge
(CL-0022, CL-0023, CL-0024)."""

from __future__ import annotations

import csv
import html
import io
import re

import pytest

import models
from db import get_db
from routes import import_export


def _csrf(client) -> str:
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        return sess.get('_csrf_token', '')


def _upload(csv_bytes: bytes, filename: str = 'contacts.csv'):
    return {'file': (io.BytesIO(csv_bytes), filename)}


def _trace_statements(monkeypatch) -> list[str]:
    # Every connection db.get_db opens records its SQL here. PRAGMAs are
    # connection setup, not export work, so they are left out.
    import db as db_module
    real_connect = db_module.sqlite3.connect
    statements: list[str] = []

    def connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(
            lambda sql: None if sql.lstrip().upper().startswith('PRAGMA')
            else statements.append(sql)
        )
        return conn

    monkeypatch.setattr(db_module.sqlite3, 'connect', connect)
    return statements


class TestImportUpload:
    def test_get_shows_form(self, client):
        resp = client.get('/contacts/import')
        assert resp.status_code == 200
        assert b'Import' in resp.data

    def test_post_csv_shows_mapping(self, client):
        token = _csrf(client)
        data = _upload(b'Name,Email\nAlice,a@x.com\n')
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert resp.status_code == 200
        assert b'map_0' in resp.data     # a mapping select per column
        assert b'csv_text' in resp.data  # carried CSV
        assert b'Alice' in resp.data     # preview

    def _refused(self, client, app, content, filename):
        """Upload a file that must create no contact; return the page shown."""
        data = _upload(content, filename)
        data['_csrf_token'] = _csrf(client)
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        with app.app_context():
            assert models.list_contacts(get_db())[1] == 0
        return resp.data

    def test_a_file_that_is_not_utf8_says_how_to_fix_it(self, client, app):
        page = self._refused(client, app, 'Name\nZoë\n'.encode('latin-1'), 'contacts.csv')
        assert b'please save it as UTF-8' in page
        assert b'map_0' not in page

    def test_a_vcf_file_that_holds_no_card_is_refused(self, client, app):
        page = self._refused(client, app, b'Name,Email\nAlice,a@x.com\n', 'contacts.vcf')
        assert b'No contacts found in the file' in page

    def test_a_vcard_under_another_extension_is_still_read_as_one(self, client, app):
        data = _upload(b'\nbegin:vcard\nFN:Zara\nEND:VCARD\n', 'contacts.txt')
        data['_csrf_token'] = _csrf(client)
        client.post('/contacts/import', data=data, content_type='multipart/form-data')
        with app.app_context():
            contacts, _total = models.list_contacts(get_db())
            assert [c['name'] for c in contacts] == ['Zara']

    def test_missing_csrf_rejected(self, client):
        resp = client.post('/contacts/import', data=_upload(b'Name\nAlice\n'),
                           content_type='multipart/form-data')
        assert resp.status_code == 403

    def test_request_over_max_content_length_413(self, client, app):
        # Flask enforces MAX_CONTENT_LENGTH before the handler runs (production
        # sets 5 MiB via Config; pin a small cap here to exercise the path).
        app.config['MAX_CONTENT_LENGTH'] = 2048
        token = _csrf(client)
        data = _upload(b'Name\n' + b'x' * 4096)
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert resp.status_code == 413

    @pytest.mark.parametrize('configured_mb', [None, 2])
    def test_oversize_file_is_refused_naming_the_limit(self, client, app, configured_mb):
        if configured_mb is not None:
            app.config['MAX_IMPORT_BYTES'] = configured_mb * 1024 * 1024
        limit = configured_mb or 1      # Config's own limit
        page = self._refused(client, app, b'Name\n' + b'x' * (limit * 1024 * 1024),
                             'contacts.csv')
        assert f'too large to import (limit {limit} MB)'.encode() in page


class TestImportApply:
    def test_applies_and_creates(self, client, app):
        token = _csrf(client)
        resp = client.post('/contacts/import/apply', data={
            '_csrf_token': token,
            'csv_text': 'Name,Email\nAlice,a@x.com\nBob,b@x.com\n',
            'default_type': 'individual',
            'map_0': 'name',
            'map_1': 'email',
        }, follow_redirects=True)
        assert resp.status_code == 200
        with app.app_context():
            contacts, total = models.list_contacts(get_db())
            assert total == 2
            assert {c['name'] for c in contacts} == {'Alice', 'Bob'}

    def test_csv_row_over_the_field_cap_imports_with_a_warning(self, client, app):
        token = _csrf(client)
        n = models.MAX_CUSTOM_FIELDS + 1
        head = 'Name,' + ','.join(f'C{i}' for i in range(n))
        row = 'Alice,' + ','.join(f'v{i}' for i in range(n))
        form = {'_csrf_token': token, 'csv_text': f'{head}\n{row}\n',
                'default_type': 'individual', 'map_0': 'name'}
        form.update({f'map_{i + 1}': 'custom' for i in range(n)})
        resp = client.post('/contacts/import/apply', data=form, follow_redirects=True)
        assert b'Alice' in resp.data and b'custom field' in resp.data
        with app.app_context():
            db = get_db()
            cid = models.list_contacts(db)[0][0]['id']
            assert len(models.get_custom_fields(db, cid)) == models.MAX_CUSTOM_FIELDS

    def test_refused_row_is_counted_and_named(self, client, app, monkeypatch):
        # A row import_contact refuses counts as skipped and the warning names the
        # row, as it does for a refused vCard. A long name is cut first (CL-0331),
        # so that is switched off here.
        monkeypatch.setattr(import_export, 'MAX_NAME_LEN', 10 ** 6)
        token = _csrf(client)
        resp = client.post('/contacts/import/apply', data={
            '_csrf_token': token,
            'csv_text': 'Name\nAlice\n' + 'Z' * 201 + '\n',
            'default_type': 'individual',
            'map_0': 'name',
        }, follow_redirects=True)
        assert b'Skipped: 1' in resp.data
        assert b'Name exceeds 200 characters' in resp.data
        assert b'ZZZZZ' in resp.data  # the warning names the row
        with app.app_context():
            assert models.list_contacts(get_db())[1] == 1

    def test_additive_update_reported(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Alice', [('a@x.com', '')])
        token = _csrf(client)
        resp = client.post('/contacts/import/apply', data={
            '_csrf_token': token,
            'csv_text': 'Name,Phone\nAlice,555-1\n',
            'default_type': 'individual',
            'map_0': 'name',
            'map_1': 'phone',
        }, follow_redirects=True)
        assert b'updated' in resp.data.lower()
        with app.app_context():
            c = models.list_contacts(get_db())[0][0]
            assert c['phone'] == '555-1'   # blank filled

    def test_missing_csrf_rejected(self, client):
        resp = client.post('/contacts/import/apply', data={
            'csv_text': 'Name\nAlice\n', 'default_type': 'individual', 'map_0': 'name',
        })
        assert resp.status_code == 403


class TestImportFixes:
    """The import bugs from the 2026-12-12 full review (CL-0144 to CL-0150)."""

    def _apply(self, client, csv_text, *targets, multipart=False):
        data = {'_csrf_token': _csrf(client), 'csv_text': csv_text,
                'default_type': 'individual'}
        data.update({f'map_{i}': t for i, t in enumerate(targets)})
        kind = {'content_type': 'multipart/form-data'} if multipart else {}
        return client.post('/contacts/import/apply', data=data, **kind)

    def test_csv_near_the_import_limit_can_be_applied(self, client, app):
        # CL-0144: Flask's own 500 kB cap on a form field refused the CSV the
        # mapping page carries, although the upload had accepted it.
        rows = ''.join(f'P{i},{"x" * 100_000}\r\n' for i in range(9))
        resp = self._apply(client, 'Name,Junk\r\n' + rows, 'name', 'ignore', multipart=True)
        assert resp.status_code == 200
        with app.app_context():
            assert models.list_contacts(get_db())[1] == 9

    def test_oversize_request_gets_a_readable_page(self, client, app):
        token = _csrf(client)
        app.config['MAX_CONTENT_LENGTH'] = 2048
        data = _upload(b'Name\n' + b'x' * 4096)
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert resp.status_code == 413
        assert b'too large' in resp.data and b'Back to contacts' in resp.data

    def test_import_into_a_full_contact_stops_at_the_cap_and_warns(self, client, app):
        # CL-0146: past the cap, the contact's own edit form refused to save it.
        with app.app_context():
            cid = models.create_contact(
                get_db(), 'individual', 'Alice',
                custom_fields=[(f'F{i}', 'v') for i in range(models.MAX_CUSTOM_FIELDS)])
        resp = self._apply(client, 'Name,Extra\nAlice,e\n', 'name', 'custom')
        assert b'1 value(s) past the limit' in resp.data
        with app.app_context():
            assert len(models.get_custom_fields(get_db(), cid)) == models.MAX_CUSTOM_FIELDS

    def test_values_the_form_refuses_are_kept_as_numbered_fields(self, client, app):
        # CL-0147: stored as typed, they blocked every later edit of the contact.
        resp = self._apply(
            client, 'Name,Email,Email,Phone\nAlice,a@b.com; c@d.com,e@f.com,call me\n',
            'name', 'email', 'email', 'phone')
        page = resp.get_data(as_text=True)
        assert 'Email 2' in page and 'Phone 2' in page
        with app.app_context():
            db = get_db()
            contact = models.list_contacts(db)[0][0]
            fields = {r['field_name']: r['field_value']
                      for r in models.get_custom_fields(db, contact['id'])}
        assert contact['email'] == 'e@f.com' and contact['phone'] is None
        assert fields == {'Email 2': 'a@b.com; c@d.com', 'Phone 2': 'call me'}
        names = sorted(fields)
        saved = client.post(f'/contacts/{contact["id"]}', data={
            '_csrf_token': _csrf(client), 'type': 'individual', 'name': 'Alice',
            'field_name': names, 'field_value': [fields[n] for n in names]})
        assert saved.status_code == 302

    def test_a_refused_phone_with_no_free_field_is_reported_as_not_saved(self, client, app):
        # The summary must not say "put in Phone 2" when that field was taken.
        for phone in ('call me', 'ask bob'):    # two rows of one file never match (CL-0330)
            resp = self._apply(client, f'Name,Phone\nAlice,{phone}\n', 'name', 'phone')
            page = html.unescape(resp.get_data(as_text=True))
            assert ('"call me" is not a valid phone, so it was put in "Phone 2".' in page) \
                == (phone == 'call me')
        assert '"ask bob" is not a valid phone and was not saved' in page
        with app.app_context():
            db = get_db()
            contact = models.list_contacts(db)[0][0]
            assert [r['field_value'] for r in models.get_custom_fields(db, contact['id'])] \
                == ['call me']

    def test_a_refused_phone_on_a_full_contact_is_reported_as_not_saved(self, client, app):
        with app.app_context():
            models.create_contact(
                get_db(), 'individual', 'Alice',
                custom_fields=[(f'F{i}', 'v') for i in range(models.MAX_CUSTOM_FIELDS)])
        resp = self._apply(client, 'Name,Phone\nAlice,call me\n', 'name', 'phone')
        page = html.unescape(resp.get_data(as_text=True))
        assert '"call me" is not a valid phone and was not saved' in page
        assert 'put in' not in page

    def test_a_value_longer_than_the_form_allows_still_moves(self, client):
        resp = self._apply(client, 'Name,Phone\nAlice,' + 'x' * 501 + '\n', 'name', 'phone')
        page = html.unescape(resp.get_data(as_text=True))
        assert 'put in "Phone 2"' in page and 'Created: 1' in page

    def test_imported_phone_is_formatted_like_the_form(self, client, app):
        self._apply(client, 'Name,Phone\nAlice,0821234567\n', 'name', 'phone')
        with app.app_context():
            assert models.list_contacts(get_db())[0][0]['phone'] == '+27 82 123 4567'

    def test_rows_are_saved_in_batches(self, client, app, monkeypatch):
        # CL-0220: a save costs far more than a row, so one per row was slow.
        monkeypatch.setattr(import_export, '_ROWS_PER_SAVE', 2)
        statements = _trace_statements(monkeypatch)
        csv_text = 'Name\n' + ''.join(f'P{i}\n' for i in range(5))
        assert self._apply(client, csv_text, 'name').status_code == 200
        inserts = [i for i, sql in enumerate(statements)
                   if sql.startswith('INSERT INTO contacts ')]
        saves = statements[inserts[0]:inserts[-1]].count('COMMIT')
        assert (len(inserts), saves) == (5, 2)
        with app.app_context():
            assert models.list_contacts(get_db())[1] == 5

    def test_a_refused_row_leaves_the_rest_of_its_batch_saved(self, client, app, monkeypatch):
        # Bob's note is written before his field is found too long. Such a value
        # is cut first (CL-0331), so that is switched off here.
        monkeypatch.setattr(import_export, 'MAX_IMPORTED_LEN', 10 ** 6)
        with app.app_context():
            bob = models.create_contact(get_db(), 'individual', 'Bob')
        too_long = 'x' * (models.MAX_IMPORTED_LEN + 1)
        resp = self._apply(
            client, f'Name,Notes,Extra\nAlice,a,1\nBob,b,{too_long}\nCarol,c,3\n',
            'name', 'notes', 'custom')
        assert b'Bob: Custom field' in resp.data
        with app.app_context():
            db = get_db()
            assert {c['name'] for c in models.list_contacts(db)[0]} == {'Alice', 'Bob', 'Carol'}
            assert models.get_contact(db, bob)['notes'] is None

    def test_a_value_too_long_is_cut_and_the_contact_kept(self, client, app):
        """CL-0331: the whole contact used to be refused."""
        name, note = 'N' * (models.MAX_NAME_LEN + 1), 'x' * (models.MAX_IMPORTED_LEN + 1)
        resp = self._apply(client, f'Name,Notes,Email\n{name},{note},a@x.com\n',
                           'name', 'notes', 'email')
        page = resp.get_data(as_text=True)
        assert 'Name was too long and was cut to 200 characters' in page
        assert 'Notes was too long and was cut to 20000 characters' in page
        with app.app_context():
            [row] = models.list_contacts(get_db())[0]
            assert (row['name'], row['email']) == (name[:-1], 'a@x.com')
            assert models.get_contact(get_db(), row['id'])['notes'] == note[:-1]

    def test_an_exported_file_imports_without_its_guard_quotes(self, client, app):
        """CL-0343."""
        self._apply(client, "Name,Notes\n'@Ann,'- met at the fair\n'Tis Bob,'quoted'\n",
                    'name', 'notes')
        with app.app_context():
            db = get_db()
            found = {c['name']: models.get_contact(db, c['id'])['notes']
                     for c in models.list_contacts(db)[0]}
        assert found == {'@Ann': '- met at the fair', "'Tis Bob": "'quoted'"}

    @pytest.mark.parametrize(('commas', 'refused'), [(500, True), (499, False)])
    def test_a_file_with_too_many_columns_is_refused(self, client, commas, refused):
        data = _upload((',' * commas + '\n').encode(), 'contacts.csv')
        data['_csrf_token'] = _csrf(client)
        page = client.post('/contacts/import', data=data, content_type='multipart/form-data',
                           follow_redirects=True).get_data(as_text=True)
        assert ('too many columns' in page) == refused

    def test_unknown_type_is_reported(self, client):
        # CL-0148
        resp = self._apply(client, 'Name,Type\nA,Friend\nB,Friend\nC,Company\n',
                           'name', 'type')
        page = resp.get_data(as_text=True)
        assert 'Friend' in page and '2 row(s) read as individual' in page
        assert 'Company' not in page

    def test_folded_begin_vcard_text_is_not_a_skipped_card(self, client):
        # CL-0150: a folded note line that reads BEGIN:VCARD is not a card.
        vcf = (b'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\nNOTE:see\n'
               b' BEGIN:VCARD tail\nEND:VCARD\n')
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = _csrf(client)
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert b'Created: 1' in resp.data
        assert b'no usable name' not in resp.data


    def test_a_card_cut_short_is_not_blamed_on_its_name(self, client):
        # CL-0292
        vcf = b'BEGIN:VCARD\nFN:Zara\nEND:VCARD\nBEGIN:VCARD\nFN:Yusuf\nTEL:+278'
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = _csrf(client)
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert b'1 card(s) had no usable name or were cut short' in resp.data

    def test_a_file_whose_only_card_is_cut_short_says_so(self, client):
        data = _upload(b'BEGIN:VCARD\nFN:Yusuf\nTEL:+278', 'contacts.vcf')
        data['_csrf_token'] = _csrf(client)
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data')
        assert b'1 card(s) had no usable name or were cut short' in resp.data


class TestVcardImportExport:
    def test_import_vcf_immediately(self, client, app):
        token = _csrf(client)
        vcf = b'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\nEMAIL:z@x.com\nEND:VCARD\n'
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        with app.app_context():
            contacts, total = models.list_contacts(get_db())
            assert total == 1 and contacts[0]['name'] == 'Zara'

    def test_people_who_share_an_email_or_a_name_stay_apart(self, client, app):
        # CL-0330, INV-2: the second card filled in the first one's blanks.
        people = [('Ann', 'home@x.com', '+1 202-555-0100'), ('Ben', 'home@x.com', None),
                  ('John', None, '+1 202-555-0111'), ('John', None, '+1 202-555-0122')]

        def held() -> list[tuple]:
            with app.app_context():
                return [tuple(r) for r in get_db().execute(
                    'SELECT name, email, phone FROM contacts ORDER BY name, phone')]

        with app.app_context():
            for name, email, phone in people:
                models.create_contact(get_db(), 'individual', name,
                                      [(email, '')] if email else [],
                                      [(phone, '')] if phone else [])
        before = held()
        vcf = client.get('/contacts/export/vcard').get_data()
        for keep in (False, True):      # into an empty book, then onto the same people
            if not keep:
                with app.app_context(), get_db() as db:
                    db.execute('DELETE FROM contacts')
            data = _upload(vcf, 'contacts.vcf')
            data['_csrf_token'] = _csrf(client)
            client.post('/contacts/import', data=data, content_type='multipart/form-data')
            assert held() == before

    def test_import_vcf_keeps_a_repeated_label_as_a_numbered_field(self, client, app):
        # The CSV path renumbers a repeated label ('Nickname 2'); the vCard path
        # must keep the later value too rather than drop it silently.
        token = _csrf(client)
        vcf = (b'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\n'
               b'X-CL;X-LABEL=Nickname:Zee\nX-CL;X-LABEL=Nickname:Z\nEND:VCARD\n')
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = token
        client.post('/contacts/import', data=data,
                    content_type='multipart/form-data', follow_redirects=True)
        with app.app_context():
            db = get_db()
            cid = models.list_contacts(db)[0][0]['id']
            fields = {r['field_name']: r['field_value']
                      for r in models.get_custom_fields(db, cid)}
        assert fields == {'Nickname': 'Zee', 'Nickname 2': 'Z'}

    def test_import_vcf_numbers_a_label_already_at_the_length_cap(self, client, app):
        token = _csrf(client)
        label = 'L' * models.MAX_CF_NAME_LEN
        vcf = (f'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\n'
               f'X-CL;X-LABEL={label}:one\nX-CL;X-LABEL={label}:two\nEND:VCARD\n').encode()
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert b'Created: 1<' in resp.data
        assert b'Skipped' not in resp.data
        with app.app_context():
            db = get_db()
            cid = models.list_contacts(db)[0][0]['id']
            fields = {r['field_name']: r['field_value']
                      for r in models.get_custom_fields(db, cid)}
        # The second label is cut back to make room for its number.
        assert fields == {label: 'one', label[:-2] + ' 2': 'two'}

    def test_import_vcf_over_the_field_cap_drops_extras_and_warns(self, client, app):
        token = _csrf(client)
        n = models.MAX_CUSTOM_FIELDS + 1
        lines = ''.join(f'X-CL;X-LABEL=F{i}:v{i}\n' for i in range(n))
        vcf = f'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\n{lines}END:VCARD\n'.encode()
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert b'Zara' in resp.data and b'custom field' in resp.data
        with app.app_context():
            db = get_db()
            cid = models.list_contacts(db)[0][0]['id']
            assert len(models.get_custom_fields(db, cid)) == models.MAX_CUSTOM_FIELDS

    def test_export_vcard(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Alice', [('a@x.com', '')],
                                  custom_fields=[('Nickname', 'Al')])
        resp = client.get('/contacts/export/vcard')
        assert resp.status_code == 200
        assert resp.mimetype == 'text/vcard'
        assert b'BEGIN:VCARD' in resp.data
        assert b'FN:Alice' in resp.data
        assert b'X-CL;X-LABEL=Nickname:Al' in resp.data

    def test_import_reports_skipped_cards_with_no_usable_name(self, client, app):
        # Why this exists: the summary used to hardcode skipped=0, warnings=[],
        # so a card vcard.parse silently dropped (no usable name) vanished from
        # the count entirely -- a 200-card file where 150 were refused rendered
        # as an unqualified "50 created".
        token = _csrf(client)
        vcf = (
            b'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\nEMAIL:z@x.com\nEND:VCARD\n'
            b'BEGIN:VCARD\nVERSION:3.0\nEMAIL:noname@x.com\nEND:VCARD\n'
        )
        data = _upload(vcf, 'contacts.vcf')
        data['_csrf_token'] = token
        resp = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        assert b'Skipped' in resp.data
        assert b'no usable name' in resp.data
        with app.app_context():
            contacts, total = models.list_contacts(get_db())
            assert total == 1 and contacts[0]['name'] == 'Zara'


class TestMerge:
    def _two_dupes(self, app):
        with app.app_context():
            db = get_db()
            a = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
            b = models.create_contact(db, 'individual', 'Ann', [], [('555-1', '')])
            return a, b

    def test_merge_button_on_contacts_list(self, client, app):
        self._two_dupes(app)
        resp = client.get('/contacts')
        assert b'Merge selected' in resp.data
        assert b'/contacts/merge' in resp.data

    def test_merge_button_on_duplicates_page(self, client, app):
        self._two_dupes(app)
        resp = client.get('/contacts/duplicates')
        assert b'Merge selected' in resp.data

    def test_preview_requires_two(self, client, app):
        a, _ = self._two_dupes(app)
        token = _csrf(client)
        resp = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': [str(a)],
        }, follow_redirects=True)
        assert b'at least two' in resp.data.lower()

    def test_preview_renders_field_choices(self, client, app):
        a, b = self._two_dupes(app)
        token = _csrf(client)
        resp = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': [str(a), str(b)],
        })
        assert resp.status_code == 200
        assert b'ann@x.com' in resp.data
        assert b'555-1' in resp.data
        assert b'<div class="form-actions">' in resp.data
        assert b'<div class="actions">' not in resp.data

    def test_preview_warns_google_copies_of_removed_contacts_stay(
        self, client, app,
    ):
        # CL-0123: merge never deletes on Google (two-way sync spec INV-4), so
        # the page names each removed contact that is on Google. The survivor
        # keeps its own link, so a linked survivor is not named.
        with app.app_context():
            db = get_db()
            keep = models.create_contact(db, 'individual', 'Keeper Linked')
            linked = models.create_contact(db, 'individual', 'Gone Linked')
            local = models.create_contact(db, 'individual', 'Gone Local')
            models.link_google_contact(db, keep, 'people/c1', 'e1')
            models.link_google_contact(db, linked, 'people/c2', 'e2')
            db.commit()
        token = _csrf(client)
        resp = client.post('/contacts/merge', data={
            '_csrf_token': token,
            'selected': [str(keep), str(linked), str(local)],
        })
        assert resp.status_code == 200
        page = resp.data.decode()
        warning = re.search(
            r'<div class="[^"]*\bmerge-google-note\b[^"]*"[^>]*>(.*?)</div>',
            page, re.S,
        )
        assert warning, 'no Google-copies warning on the merge page'
        text = warning.group(1)
        assert 'Gone Linked' in text
        assert 'Gone Local' not in text
        assert 'Keeper Linked' not in text
        assert 'stay' in text and 'Google' in text

    def test_preview_has_no_google_warning_when_no_removed_contact_is_linked(
        self, client, app,
    ):
        a, b = self._two_dupes(app)
        with app.app_context():
            db = get_db()
            models.link_google_contact(db, a, 'people/c1', 'e1')
            db.commit()
        token = _csrf(client)
        resp = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': [str(a), str(b)],
        })
        assert resp.status_code == 200
        assert b'Ann' in resp.data
        assert b'merge-google-note' not in resp.data

    def test_apply_merges(self, client, app):
        a, b = self._two_dupes(app)
        token = _csrf(client)
        resp = client.post('/contacts/merge/apply', data={
            '_csrf_token': token,
            'survivor_id': str(a),
            'loser_id': [str(b)],
            'field_type': 'individual',
            'field_name': 'Ann',
            'field_email': 'ann@x.com',
            'field_phone': '555-1',
            'cf_count': '0',
        }, follow_redirects=True)
        assert resp.status_code == 200
        with app.app_context():
            db = get_db()
            assert models.get_contact(db, a)['phone'] == '555-1'
            assert models.get_contact(db, b) is None

    def test_apply_preserves_non_chosen_phone_as_an_extra(self, client, app):
        with app.app_context():
            db = get_db()
            a = models.create_contact(db, 'individual', 'Zed', [], [('111', '')])
            b = models.create_contact(db, 'individual', 'Zed', [], [('222', '')])
        token = _csrf(client)
        client.post('/contacts/merge/apply', data={
            '_csrf_token': token, 'survivor_id': str(a), 'loser_id': [str(b)],
            'field_type': 'individual', 'field_name': 'Zed',
            'field_phone': '222', 'cf_count': '0',
        }, follow_redirects=True)
        with app.app_context():
            db = get_db()
            # The chosen phone is the main one, and the other is kept.
            assert models.contact_values(db, a, 'phone') == [('222', ''), ('111', '')]
            assert models.get_custom_fields(db, a) == []

    def test_apply_rejects_what_the_contact_form_rejects(self, client, app):
        # CL-0079: merge had its own copy of the field checks and never got
        # the email/phone validation the contact form has.
        a, b = self._two_dupes(app)
        token = _csrf(client)
        resp = client.post('/contacts/merge/apply', data={
            '_csrf_token': token, 'survivor_id': str(a), 'loser_id': [str(b)],
            'field_type': 'individual', 'field_name': 'Ann',
            'field_email': 'not-an-email', 'cf_count': '0',
        }, follow_redirects=True)
        assert b'Invalid email address' in resp.data
        with app.app_context():
            assert models.get_contact(get_db(), b) is not None   # nothing merged

    def test_apply_formats_the_phone_like_the_contact_form(self, client, app):
        with app.app_context():
            db = get_db()
            import settings
            assert settings.update_settings(db, {'phone_region': 'AU'}) == []
            a = models.create_contact(db, 'individual', 'Pat', [], [('0412345678', '')])
            b = models.create_contact(db, 'individual', 'Pat', [], [('0412345678', '')])
        token = _csrf(client)
        client.post('/contacts/merge/apply', data={
            '_csrf_token': token, 'survivor_id': str(a), 'loser_id': [str(b)],
            'field_type': 'individual', 'field_name': 'Pat',
            'field_phone': '0412345678', 'cf_count': '0',
        }, follow_redirects=True)
        with app.app_context():
            db = get_db()
            assert models.get_contact(db, a)['phone'] == '+61 412 345 678'
            # The raw copy on the loser is the same number, not an extra one.
            assert models.get_extras(db, a) == []

    def test_apply_missing_csrf_rejected(self, client, app):
        a, b = self._two_dupes(app)
        resp = client.post('/contacts/merge/apply', data={
            'survivor_id': str(a), 'loser_id': [str(b)],
            'field_type': 'individual', 'field_name': 'Ann', 'cf_count': '0',
        })
        assert resp.status_code == 403

    def test_preview_missing_csrf_rejected(self, client, app):
        a, b = self._two_dupes(app)
        resp = client.post('/contacts/merge', data={
            'selected': [str(a), str(b)],
        })
        assert resp.status_code == 403


class TestMergeCustomFieldCap:
    """CL-0118: a merge never drops custom fields past the cap silently, and
    says plainly when the merged contact would hold too many."""

    def _over_cap_pair(self, app) -> tuple[int, int]:
        # Between them the two contacts hold one field more than the cap.
        half = models.MAX_CUSTOM_FIELDS // 2 + 1
        with app.app_context():
            db = get_db()
            a = models.create_contact(db, 'individual', 'Ann', custom_fields=[
                (f'A{i}', 'v') for i in range(half)])
            b = models.create_contact(db, 'individual', 'Ann', custom_fields=[
                (f'B{i}', 'v') for i in range(models.MAX_CUSTOM_FIELDS + 1 - half)])
        return a, b

    def test_preview_refuses_a_union_over_the_cap(self, client, app):
        a, b = self._over_cap_pair(app)
        resp = client.post('/contacts/merge', data={
            '_csrf_token': _csrf(client), 'selected': [str(a), str(b)],
        }, follow_redirects=True)
        assert b'name="cf_count"' not in resp.data   # no merge form offered
        assert f'{models.MAX_CUSTOM_FIELDS + 1} custom fields'.encode() in resp.data

    def test_apply_refuses_more_fields_than_the_cap(self, client, app):
        a, b = self._over_cap_pair(app)
        n = models.MAX_CUSTOM_FIELDS + 1
        data = {
            '_csrf_token': _csrf(client), 'survivor_id': str(a),
            'loser_id': [str(b)], 'field_type': 'individual',
            'field_name': 'Ann', 'cf_count': str(n),
        }
        for i in range(n):
            data[f'cf_name_{i}'] = f'F{i}'
            data[f'cf_value_{i}'] = 'v'
        resp = client.post('/contacts/merge/apply', data=data,
                           follow_redirects=True)
        assert f'{n} custom fields'.encode() in resp.data
        with app.app_context():
            db = get_db()
            assert models.get_contact(db, b) is not None   # nothing merged
            assert len(models.get_custom_fields(db, a)) < n

    def test_apply_explains_when_kept_numbered_fields_push_it_over(self, client, app):
        cap = models.MAX_CUSTOM_FIELDS
        with app.app_context():
            db = get_db()
            a = models.create_contact(db, 'individual', 'Ann', [('a@x.com', '')],
                                      custom_fields=[(f'F{i}', 'v') for i in range(cap)])
            b = models.create_contact(db, 'individual', 'Ann',
                                      custom_fields=[('Email 2', 'ask Bob')])
        data = {
            '_csrf_token': _csrf(client), 'survivor_id': str(a),
            'loser_id': [str(b)], 'field_type': 'individual',
            'field_name': 'Ann', 'field_email': 'a@x.com', 'cf_count': str(cap),
        }
        for i in range(cap):
            data[f'cf_name_{i}'] = f'F{i}'
            data[f'cf_value_{i}'] = 'v'
        resp = client.post('/contacts/merge/apply', data=data,
                           follow_redirects=True)
        # "Email 2" would be the 51st field.
        assert f'{cap + 1} custom fields'.encode() in resp.data
        assert b'numbered emails and phones' in resp.data
        with app.app_context():
            assert models.get_contact(get_db(), b) is not None   # nothing merged


class TestExportStreaming:
    """CL-0067: DESIGN.md §7.2 requires both exports to stream, and the vCard
    export used to run one custom-field query per contact (an N+1)."""

    @staticmethod
    def _dispatch(app, url: str) -> list[bytes]:
        # The test client joins every body into one WSGI iterator, which hides
        # how the view produced it. Dispatch directly and keep the chunks the
        # view's own Response yields.
        with app.test_request_context(url):
            resp = app.full_dispatch_request()
            return [c if isinstance(c, bytes) else c.encode() for c in resp.response]

    @pytest.mark.parametrize('url, needle', [
        ('/contacts/export', b'Carol'),
        ('/contacts/export/vcard', b'FN:Carol'),
    ])
    def test_export_yields_a_chunk_per_contact(self, app, url, needle):
        # A buffered body wrapped in a one-yield generator would still report
        # is_streamed, so the chunk count is the check that can fail.
        with app.app_context():
            for name in ('Alice', 'Bob', 'Carol'):
                models.create_contact(get_db(), 'individual', name)
        chunks = self._dispatch(app, url)
        assert len(chunks) >= 3
        assert needle in b''.join(chunks)

    def test_vcard_export_query_count_does_not_grow_with_contacts(
        self, client, app, monkeypatch,
    ):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Solo',
                                  custom_fields=[('Nickname', 'S')])
        statements = _trace_statements(monkeypatch)
        client.get('/contacts/export/vcard').get_data()
        one = len(statements)

        with app.app_context():
            for i in range(5):
                models.create_contact(get_db(), 'individual', f'Extra {i}',
                                      custom_fields=[('Nickname', f'E{i}')])
        statements.clear()
        client.get('/contacts/export/vcard').get_data()
        assert len(statements) == one, statements

    def test_vcard_custom_fields_stay_with_their_contact(self, client, app):
        # Two contacts whose names tie under NOCASE ordering: grouping the
        # joined rows must not bleed one contact's fields into the other.
        with app.app_context():
            db = get_db()
            models.create_contact(db, 'individual', 'sam', custom_fields=[('Nickname', 'lower')])
            models.create_contact(db, 'individual', 'Sam', custom_fields=[('Nickname', 'upper')])
            models.create_contact(db, 'individual', 'Bare')
        body = client.get('/contacts/export/vcard').get_data(as_text=True)
        cards = [c for c in body.split('BEGIN:VCARD') if c.strip()]
        by_name = {
            next(line[3:] for line in c.splitlines() if line.startswith('FN:')): c
            for c in cards
        }
        assert set(by_name) == {'sam', 'Sam', 'Bare'}
        assert 'X-CL;X-LABEL=Nickname:lower' in by_name['sam']
        assert 'upper' not in by_name['sam']
        assert 'X-CL;X-LABEL=Nickname:upper' in by_name['Sam']
        assert 'X-CL' not in by_name['Bare']


class TestAccessibleNames:
    """CL-0084: controls a screen reader announced with no name, choices
    announced without their question, and state changes it never heard."""

    def test_import_file_input_is_labelled(self, client):
        html = client.get('/contacts/import').get_data(as_text=True)
        assert '<label for="import-file"' in html
        assert 'id="import-file"' in html

    def test_mapping_selects_name_their_column(self, client):
        token = _csrf(client)
        data = _upload(b'Full Name,E-mail\nAlice,a@x.com\n')
        data['_csrf_token'] = token
        html = client.post('/contacts/import', data=data,
                           content_type='multipart/form-data').get_data(as_text=True)
        assert 'aria-label="Field for column Full Name"' in html
        assert 'aria-label="Field for column E-mail"' in html
        assert re.search(r'<label>\s*Default type for rows without one:', html)

    def test_merge_page_names_its_groups_and_tags(self, client, app):
        with app.app_context():
            db = get_db()
            a = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
            b = models.create_contact(db, 'company', 'Ann', [('ann@y.com', '')])
        token = _csrf(client)
        html = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': [str(a), str(b)],
        }).get_data(as_text=True)
        assert '<label for="merge-tags"' in html and 'id="merge-tags"' in html
        # Each radio group is labelled by its own heading.
        for field in ('email', 'type'):
            assert f'role="radiogroup" aria-labelledby="merge-{field}"' in html
            assert f'id="merge-{field}"' in html

    def test_sorted_column_carries_aria_sort(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Ann')
        html = client.get('/contacts?sort=name&dir=desc').get_data(as_text=True)
        assert re.search(r'<th [^>]*aria-sort="descending"><a [^>]*sort=name', html)
        assert 'aria-sort="ascending"' not in html

    @pytest.mark.parametrize('url', ['/contacts', '/contacts/duplicates'])
    def test_selection_count_has_a_live_region(self, client, app, url):
        with app.app_context():
            db = get_db()
            models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
            models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        html = client.get(url).get_data(as_text=True)
        # Outside the bulk bar, which is hidden until the first selection: a
        # live region must exist before it changes to be announced.
        assert re.search(
            r'<span id="bulk-status" class="visually-hidden" role="status"></span>', html)
        assert html.index('id="bulk-status"') < html.index('id="bulk-bar"')


class TestImportProfileColumns:
    """CL-0097: the saved mapping was keyed by header text, so two columns
    sharing a header kept one choice between them."""

    @staticmethod
    def _map_stage(client, csv_bytes: bytes) -> str:
        data = _upload(csv_bytes)
        data['_csrf_token'] = _csrf(client)
        return client.post('/contacts/import', data=data,
                           content_type='multipart/form-data').get_data(as_text=True)

    @staticmethod
    def _selected(html: str, col: int) -> str:
        select = re.search(rf'<select name="map_{col}".*?</select>', html, re.S)
        assert select, f'no select for column {col}'
        return re.search(r'<option value="(\w+)" selected', select.group(0)).group(1)

    def test_duplicate_header_choices_are_remembered_per_column(self, client):
        csv_bytes = b'Name,Email,Email\nAda,a@x.com,b@x.com\n'
        self._map_stage(client, csv_bytes)
        client.post('/contacts/import/apply', data={
            '_csrf_token': _csrf(client), 'csv_text': csv_bytes.decode(),
            'map_0': 'name', 'map_1': 'email', 'map_2': 'custom',
            'default_type': 'individual',
        })
        html = self._map_stage(client, csv_bytes)
        assert self._selected(html, 1) == 'email'
        assert self._selected(html, 2) == 'custom'

    def test_header_keyed_profile_saved_before_the_fix_still_prefills(self, client, app):
        import importer
        with app.app_context():
            models.save_import_profile(
                get_db(), importer.header_signature(['Name', 'Col B']),
                {'Name': 'name', 'Col B': 'notes'}, 'individual')
        html = self._map_stage(client, b'Name,Col B\nAda,hi\n')
        assert self._selected(html, 1) == 'notes'

    def test_apply_form_posts_multipart(self, client):
        # A urlencoded re-post of csv_text can grow a 1 MiB file to six times
        # its size (line breaks become %0D%0A), past MAX_CONTENT_LENGTH.
        html = self._map_stage(client, b'Name\nAda\n')
        form = re.search(r'<form[^>]*contacts/import/apply[^>]*>', html)
        assert form and 'enctype="multipart/form-data"' in form.group(0)


class TestExportFilters:
    """CL-0304: one contact, or the filtered list."""

    @pytest.fixture()
    def ids(self, app) -> dict[str, int]:
        with app.app_context():
            db = get_db()
            return {
                'Alice': models.create_contact(
                    db, 'individual', 'Alice', phones=[('+27 82 123 4567', '')],
                    tags=['work', 'gym'], custom_fields=[('Nickname', 'Al')]),
                'Bob': models.create_contact(db, 'individual', 'Bob', tags=['work']),
                'Acme': models.create_contact(db, 'company', 'Acme'),
            }

    @pytest.mark.parametrize(('query', 'expected'), [
        ('', {'Alice', 'Bob', 'Acme'}),
        ('?q=ali', {'Alice'}),
        ('?q=0821234567', {'Alice'}),
        ('?type=company', {'Acme'}),
        ('?letter=B', {'Bob'}),
        ('?tag=work', {'Alice', 'Bob'}),
        ('?tag=work&tag=gym', {'Alice'}),
        ('?q=nobody', set()),
    ])
    def test_both_exports_follow_the_filters(self, client, ids, query, expected):
        rows = csv.DictReader(io.StringIO(
            client.get('/contacts/export' + query).get_data(as_text=True)))
        assert {r['Name'] for r in rows} == expected
        cards = client.get('/contacts/export/vcard' + query).get_data(as_text=True)
        assert set(re.findall(r'^FN:(.*)\r$', cards, re.M)) == expected

    def test_the_list_links_carry_the_filters(self, client, ids):
        page = client.get('/contacts?q=li&type=individual&letter=A&tag=work&page=1')
        links = [html.unescape(h) for h in
                 re.findall(r'href="(/contacts/export[^"]*)"', page.get_data(as_text=True))]
        assert links == [
            f'/contacts/export{path}?q=li&type=individual&letter=A&tag=work'
            for path in ('', '/vcard')]

    def test_one_contact_downloads_alone(self, client, ids):
        url = f'/contacts/{ids["Alice"]}/vcard'
        assert f'href="{url}"' in client.get(f'/contacts/{ids["Alice"]}').get_data(as_text=True)
        resp = client.get(url)
        assert resp.mimetype == 'text/vcard'
        assert resp.headers['Content-Disposition'] == 'attachment; filename=contact.vcf'
        body = resp.get_data(as_text=True)
        assert body.count('BEGIN:VCARD') == 1
        assert 'FN:Alice' in body and 'X-LABEL=Nickname:Al' in body
        assert 'CATEGORIES:gym,work' in body

    def test_a_missing_contact_is_not_found(self, client):
        assert client.get('/contacts/999/vcard').status_code == 404
