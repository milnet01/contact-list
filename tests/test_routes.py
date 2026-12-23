import datetime
import io
import os
import re

import pytest
from markupsafe import escape

import google_sync
from config import APP_VERSION


def _get_csrf(client) -> str:
    """Fetch a page to populate the CSRF token in the session."""
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        return sess.get('_csrf_token', '')


class TestIndex:
    def test_redirect(self, client):
        resp = client.get('/')
        assert resp.status_code == 302
        assert '/contacts' in resp.headers['Location']


class TestContactList:
    def test_empty(self, client):
        resp = client.get('/contacts')
        assert resp.status_code == 200
        assert b'No contacts yet' in resp.data


class TestCreateContact:
    def test_success(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Alice Test',
            'email': 'alice@test.com',
            'phone': '555-0001',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Alice Test' in resp.data

    def test_missing_name(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': '',
        })
        assert resp.status_code == 400
        assert b'Name is required' in resp.data

    def test_csrf_required(self, client):
        resp = client.post('/contacts', data={
            'type': 'individual',
            'name': 'Hacker',
        })
        assert resp.status_code == 403

    def test_csrf_required_for_patch(self, client):
        # Every method that is not safe needs the token, PATCH included, even
        # where no route takes it yet: a PATCH route added later is covered.
        resp = client.patch('/contacts', data={'name': 'Hacker'})
        assert resp.status_code == 403

    def test_with_custom_fields(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Bob',
            'cf_name': ['birthday', 'workplace'],
            'cf_value': ['1990-05-15', 'Acme Corp'],
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'birthday' in resp.data
        assert b'1990-05-15' in resp.data

    def test_invalid_custom_field_name(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Eve',
            'cf_name': ['<script>'],
            'cf_value': ['bad'],
        })
        assert resp.status_code == 400


class TestContactDetail:
    def test_view(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'company',
            'name': 'Widgets Inc',
            'email': 'info@widgets.com',
        })
        resp = client.get('/contacts/1')
        assert resp.status_code == 200
        assert b'Widgets Inc' in resp.data

    def test_not_found(self, client):
        resp = client.get('/contacts/9999')
        assert resp.status_code == 404


class TestUpdateContact:
    def test_update(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Charlie',
        })
        resp = client.post('/contacts/1', data={
            '_csrf_token': token,
            'type': 'company',
            'name': 'Charlie Corp',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Charlie Corp' in resp.data
        assert b'<span class="badge badge-company">company</span>' in resp.data


class TestDeleteContact:
    def test_delete(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Doomed',
        })
        resp = client.post('/contacts/1/delete', data={
            '_csrf_token': token,
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Doomed' not in resp.data


class TestSearch:
    def test_search_by_name(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice Wonderland',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Bob Builder',
        })
        resp = client.get('/contacts?q=alice')
        assert resp.status_code == 200
        assert b'Alice Wonderland' in resp.data
        assert b'Bob Builder' not in resp.data

    def test_filter_type(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'company', 'name': 'Acme',
        })
        resp = client.get('/contacts?type=company')
        assert b'Acme' in resp.data
        assert b'Alice' not in resp.data


class TestSyncPage:
    def test_shows_setup(self, client):
        resp = client.get('/sync')
        assert resp.status_code == 200
        assert b'Setup Required' in resp.data

    def test_setup_says_where_the_key_file_goes_here(self, client):
        """CL-0317: '~' means nothing to a Windows user."""
        page = client.get('/sync').get_data(as_text=True)
        assert str(escape(client.application.config['GOOGLE_CREDENTIALS_FILE'])) in page
        assert 'Personal' in page


class TestAboutPage:
    # CL-0103. The site and the trailers quote this wording: change it there too.
    DISCLAIMER = (
        b'Contact List is an independent app. It is not made by, affiliated with '
        b'or endorsed by Google. Google Contacts is a Google product.'
    )

    def test_says_what_the_app_is(self, client):
        resp = client.get('/about')
        assert resp.status_code == 200
        assert f'Version {APP_VERSION}'.encode() in resp.data
        assert b'href="https://github.com/milnet01/contact-list"' in resp.data
        assert b'MIT' in resp.data
        assert self.DISCLAIMER in resp.data

    def test_every_page_links_to_it(self, client):
        resp = client.get('/contacts')
        assert b'href="/about"' in resp.data

    def test_sync_page_carries_the_disclaimer_before_setup(self, client):
        resp = client.get('/sync')
        assert b'Setup Required' in resp.data
        assert self.DISCLAIMER in resp.data

    def test_sync_page_carries_the_disclaimer_after_setup(self, app):
        os.makedirs(app.config['GOOGLE_CREDENTIALS_DIR'], exist_ok=True)
        with open(app.config['GOOGLE_CREDENTIALS_FILE'], 'w') as f:
            f.write('{}')
        resp = app.test_client().get('/sync')
        assert b'Connect Google Account' in resp.data
        assert self.DISCLAIMER in resp.data


class TestXSSPrevention:
    def test_name_escaped(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': '<img src=x onerror="alert(1)">',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'<img src=x' not in resp.data
        assert b'&lt;img' in resp.data


class TestCSVExport:
    def test_export_empty(self, client):
        resp = client.get('/contacts/export')
        assert resp.status_code == 200
        assert resp.content_type == 'text/csv; charset=utf-8'
        assert b'"Name","Type","Email","Phone"' in resp.data

    def test_export_with_data(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Alice Test',
            'email': 'alice@test.com',
        })
        resp = client.get('/contacts/export')
        assert b'Alice Test' in resp.data
        assert b'alice@test.com' in resp.data

    def test_export_quotes_every_field(self, client):
        # CL-0139: a spreadsheet that splits on ';' ignores the commas, so an
        # unquoted 'x;=1+1' would start a cell '=1+1' that _csv_safe never saw.
        # Quoted, the whole field stays one cell whatever the separator.
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'x;=1+1',
        })
        lines = client.get('/contacts/export').get_data(as_text=True).splitlines()
        assert lines[0].startswith('"Name","Type"')
        assert lines[1].startswith('"x;=1+1","individual"')


class TestSorting:
    def test_sort_by_type(self, client):
        token = _get_csrf(client)
        # Only the type order puts Zed first: Alice leads by name and was added first.
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'company', 'name': 'Zed',
        })
        resp = client.get('/contacts?sort=type&dir=asc')
        assert resp.status_code == 200
        rows = re.findall(r'class="row-select" aria-label="Select ([^"]*)"',
                          resp.get_data(as_text=True))
        assert rows == ['Zed', 'Alice']

    def test_sort_descending(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Apple',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Zebra',
        })
        resp = client.get('/contacts?sort=name&dir=desc')
        data = resp.data
        zebra_pos = data.find(b'Zebra')
        apple_pos = data.find(b'Apple')
        assert zebra_pos < apple_pos


class TestPaginationBoundary:
    def test_page_beyond_total(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.get('/contacts?page=9999')
        assert resp.status_code == 200
        assert b'Alice' in resp.data


class TestDuplicateDetection:
    def test_duplicate_name_warning(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'already exists' in resp.data


class TestDuplicatesPage:
    def test_no_duplicates(self, client):
        resp = client.get('/contacts/duplicates')
        assert resp.status_code == 200
        assert b'No duplicates found' in resp.data

    def test_duplicate_names(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
            'email': 'alice1@test.com',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
            'email': 'alice2@test.com',
        })
        resp = client.get('/contacts/duplicates')
        assert resp.status_code == 200
        assert b'Duplicate Names' in resp.data
        assert resp.data.count(b'Alice') >= 2

    def test_duplicate_emails(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
            'email': 'shared@test.com',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Bob',
            'email': 'shared@test.com',
        })
        resp = client.get('/contacts/duplicates')
        assert resp.status_code == 200
        assert b'Duplicate Emails' in resp.data

    def test_duplicate_phones(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
            'phone': '555-0001',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Bob',
            'phone': '555-0001',
        })
        resp = client.get('/contacts/duplicates')
        assert resp.status_code == 200
        assert b'Duplicate Phone' in resp.data


class TestBulkDelete:
    def test_bulk_delete(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Bob',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Charlie',
        })
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token,
            'selected': ['1', '2'],
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Deleted 2 contact' in resp.data
        assert b'Alice' not in resp.data
        assert b'Charlie' in resp.data

    def test_selected_ids_ignores_a_value_too_large_for_int(self):
        from routes.contacts import selected_ids
        assert selected_ids(['7', '9' * 5000, '99999999999999999999', '8']) == [7, 8]

    def test_bulk_delete_ignores_a_huge_selected_value(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token, 'selected': ['1', '9' * 5000]}, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Deleted 1 contact' in resp.data

    def test_merge_ignores_a_huge_selected_value(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': ['1', '9' * 5000]}, follow_redirects=True)
        assert resp.status_code == 200
        assert b'Select at least two contacts to merge' in resp.data

    def test_bulk_delete_empty(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token,
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b'No contacts selected' in resp.data


class TestBulkDeleteBounds:
    """CL-0068: bulk delete took an unbounded id list, and each id paid its own
    commit and its own orphan-tag sweep."""

    @staticmethod
    def _make(app, names: list[str]) -> list[int]:
        import models
        from db import get_db
        with app.app_context():
            return [models.create_contact(get_db(), 'individual', n) for n in names]

    def test_one_tag_sweep_for_many_ids(self, client, app, monkeypatch):
        import db as db_module
        ids = self._make(app, ['A', 'B', 'C'])
        real_connect = db_module.sqlite3.connect
        sweeps: list[str] = []

        def connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(
                lambda sql: sweeps.append(sql) if sql.startswith('DELETE FROM tags') else None
            )
            return conn

        monkeypatch.setattr(db_module.sqlite3, 'connect', connect)
        token = _get_csrf(client)
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token, 'selected': [str(i) for i in ids],
        }, follow_redirects=True)
        assert b'Deleted 3 contacts' in resp.data
        assert len(sweeps) == 1

    def test_over_cap_deletes_nothing(self, client, app, monkeypatch):
        import models
        ids = self._make(app, ['A', 'B', 'C'])
        monkeypatch.setattr(models, 'MAX_BULK_CONTACTS', 2)
        token = _get_csrf(client)
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token, 'selected': [str(i) for i in ids],
        }, follow_redirects=True)
        assert b'Too many contacts selected' in resp.data
        assert b'Deleted' not in resp.data
        from db import get_db
        with app.app_context():
            assert get_db().execute('SELECT COUNT(*) FROM contacts').fetchone()[0] == 3

    def test_photo_files_removed_for_deleted_contacts_only(self, client, app, monkeypatch):
        import models
        import photos
        from db import get_db
        ids = self._make(app, ['A', 'B'])
        with app.app_context():
            db = get_db()
            with db:
                models.set_contact_photo(db, ids[0], 'jpg')
        removed: list[tuple[int, object]] = []
        monkeypatch.setattr(photos, 'delete_photo',
                            lambda cfg, cid, ext: removed.append((cid, ext)))
        token = _get_csrf(client)
        client.post('/contacts/bulk-delete', data={
            '_csrf_token': token, 'selected': [str(ids[0]), '999999', 'x'],
        })
        assert removed == [(ids[0], 'jpg')]


class TestCustomFieldLimits:
    def test_duplicate_field_name(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Bob',
            'cf_name': ['birthday', 'birthday'],
            'cf_value': ['1990-01-01', '2000-01-01'],
        })
        assert resp.status_code == 400
        assert b'Duplicate field name' in resp.data


class TestLetterFilter:
    def test_hash_filter(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': '123 Corp',
        })
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.get('/contacts?letter=%23')
        assert b'123 Corp' in resp.data
        assert b'Alice' not in resp.data

    def test_letter_case_insensitive(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'alice',
        })
        resp = client.get('/contacts?letter=A')
        assert b'alice' in resp.data

    def test_clear_button_shown_for_letter_only_filter(self, client):
        # CL-0043: a letter-only filter must offer the toolbar Clear affordance;
        # the guard previously omitted `letter`, so alpha-nav had no way back.
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        resp = client.get('/contacts?letter=A')
        assert b'>Clear</a>' in resp.data


class TestFriendlyDate:
    def test_timestamp_formatted(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Alice',
        })
        with client.application.app_context():
            from db import get_db
            db = get_db()
            db.execute("UPDATE contacts SET created_at = '2026-03-01T14:05:00Z'")
            db.commit()
        resp = client.get('/contacts/1')
        assert resp.status_code == 200
        assert b'Created: 01 Mar 2026, 14:05' in resp.data


class TestSecurityHeaders:
    def test_csp_header(self, client):
        resp = client.get('/contacts')
        csp = resp.headers.get('Content-Security-Policy', '')
        assert "default-src 'self'" in csp
        assert "form-action 'self'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "object-src 'none'" in csp

    def test_other_headers(self, client):
        resp = client.get('/contacts')
        assert resp.headers['X-Content-Type-Options'] == 'nosniff'
        assert resp.headers['X-Frame-Options'] == 'DENY'
        assert 'Permissions-Policy' in resp.headers


class TestOpenRedirect:
    def test_safe_ref_rejects_protocol_relative(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Test User',
        })
        resp = client.post('/contacts/1/delete', data={
            '_csrf_token': token,
            'ref': '//evil.com',
        })
        assert resp.status_code == 302
        assert '//evil.com' not in resp.headers['Location']

    def test_safe_ref_allows_local_paths(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token,
            'type': 'individual',
            'name': 'Test User',
        })
        resp = client.post('/contacts/1/delete', data={
            '_csrf_token': token,
            'ref': '/contacts?page=3&letter=B',
        })
        assert resp.status_code == 302
        assert '/contacts?page=3&letter=B' in resp.headers['Location']


# --- Contact photos (CL-0026) ----------------------------------------------

_PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 40


def _real_png(w, h):
    """A genuinely decodable PNG (CL-0035 thumbnail path needs a real image)."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (w, h), (10, 120, 200)).save(buf, format='PNG')
    return buf.getvalue()


def _create_contact(client, token, name='Photo Person', photo=None):
    """POST create; return the new contact id parsed from the redirect."""
    data = {'_csrf_token': token, 'type': 'individual', 'name': name}
    if photo is not None:
        data['photo'] = (io.BytesIO(photo), 'a.png')
    resp = client.post('/contacts', data=data, content_type='multipart/form-data')
    assert resp.status_code == 302
    loc = resp.headers['Location']
    return int(loc.split('/contacts/')[1].split('?')[0])


class TestContactPhotos:
    def test_serve_404_without_photo(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token)
        assert client.get(f'/contacts/{cid}/photo').status_code == 404

    def test_upload_and_serve(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        resp = client.get(f'/contacts/{cid}/photo')
        assert resp.status_code == 200
        assert resp.mimetype == 'image/png'
        assert resp.data == _PNG

    def test_serves_downscaled_thumbnail(self, client):
        # CL-0035: a real >256 px upload is served as the 256 px thumbnail, not
        # the full-size original.
        from PIL import Image
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_real_png(512, 512))
        resp = client.get(f'/contacts/{cid}/photo')
        assert resp.status_code == 200
        with Image.open(io.BytesIO(resp.data)) as im:
            assert max(im.size) == 256

    def test_photo_response_is_cacheable(self, client):
        # CL-0034: browsers should cache avatars instead of revalidating each
        # navigation. The route sets a max-age; ETag/Last-Modified still allow
        # conditional revalidation once it expires.
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        resp = client.get(f'/contacts/{cid}/photo')
        assert resp.cache_control.max_age == 86400

    def test_detail_shows_img_when_photo(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        resp = client.get(f'/contacts/{cid}')
        assert f'/contacts/{cid}/photo'.encode() in resp.data

    def test_list_shows_img_when_photo(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        resp = client.get('/contacts')
        assert f'/contacts/{cid}/photo'.encode() in resp.data

    def test_upload_non_image_rejected_but_contact_saved(self, client):
        token = _get_csrf(client)
        data = {
            '_csrf_token': token, 'type': 'individual', 'name': 'No Photo',
            'photo': (io.BytesIO(b'this is not an image'), 'x.png'),
        }
        resp = client.post('/contacts', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        assert b'No Photo' in resp.data           # contact still saved
        assert b'Photo must be' in resp.data      # friendly flash shown

    def test_photo_rejection_names_the_current_size_limit(self, client, monkeypatch):
        import photos
        monkeypatch.setattr(photos, 'MAX_PHOTO_BYTES', 2 * 1024 * 1024)
        token = _get_csrf(client)
        data = {
            '_csrf_token': token, 'type': 'individual', 'name': 'No Photo',
            'photo': (io.BytesIO(b'this is not an image'), 'x.png'),
        }
        resp = client.post('/contacts', data=data,
                           content_type='multipart/form-data', follow_redirects=True)
        assert b'under 2 MB' in resp.data

    def test_remove_photo(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        assert client.get(f'/contacts/{cid}/photo').status_code == 200
        client.post(f'/contacts/{cid}', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Photo Person',
            'remove_photo': '1',
        }, content_type='multipart/form-data')
        assert client.get(f'/contacts/{cid}/photo').status_code == 404

    def test_delete_unlinks_file(self, client):
        import os
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_PNG)
        photos_dir = client.application.config['PHOTOS_DIR']
        assert os.path.exists(os.path.join(photos_dir, f'{cid}.png'))
        client.post(f'/contacts/{cid}/delete', data={'_csrf_token': token})
        assert not os.path.exists(os.path.join(photos_dir, f'{cid}.png'))

    def test_merge_unlinks_loser_file(self, client):
        import os
        token = _get_csrf(client)
        survivor = _create_contact(client, token, name='Survivor')
        loser = _create_contact(client, token, name='Loser', photo=_PNG)
        photos_dir = client.application.config['PHOTOS_DIR']
        assert os.path.exists(os.path.join(photos_dir, f'{loser}.png'))
        client.post('/contacts/merge/apply', data={
            '_csrf_token': token,
            'survivor_id': str(survivor),
            'loser_id': str(loser),
            'field_type': 'individual',
            'field_name': 'Survivor',
        })
        assert not os.path.exists(os.path.join(photos_dir, f'{loser}.png'))


# --- Upcoming birthdays (CL-0038) ------------------------------------------

class TestUpcomingBirthdaysView:
    def _create_with_birthday(self, client, token, name, bday):
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': name,
            'cf_name': ['birthday'], 'cf_value': [bday],
        }, follow_redirects=True)

    def test_nav_has_birthdays_link(self, client):
        resp = client.get('/contacts')
        assert b'/contacts/birthdays' in resp.data

    def test_todays_birthday_is_shown(self, client):
        token = _get_csrf(client)
        mmdd = datetime.date.today().strftime('%m-%d')
        self._create_with_birthday(client, token, 'Birthday Person', mmdd)
        resp = client.get('/contacts/birthdays')
        assert resp.status_code == 200
        assert b'Birthday Person' in resp.data

    def test_far_birthday_excluded_by_default(self, client):
        token = _get_csrf(client)
        far = (datetime.date.today() + datetime.timedelta(days=100)).strftime('%m-%d')
        self._create_with_birthday(client, token, 'Far Away', far)
        resp = client.get('/contacts/birthdays')
        assert b'Far Away' not in resp.data

    def test_days_param_widens_window(self, client):
        token = _get_csrf(client)
        d = (datetime.date.today() + datetime.timedelta(days=100)).strftime('%m-%d')
        self._create_with_birthday(client, token, 'Hundred Days', d)
        resp = client.get('/contacts/birthdays?days=200')
        assert b'Hundred Days' in resp.data

    @pytest.mark.parametrize('date_format, fmt', [
        ('dmy', '%d %b'), ('mdy', '%m/%d'), ('iso', '%m-%d'),
    ])
    def test_date_follows_the_date_format_setting(self, client, app, date_format, fmt):
        # CL-0079: this page printed '%B day' -- US order, full month name --
        # whatever the user picked in Settings.
        import settings
        from db import get_db
        with app.app_context():
            assert settings.update_settings(get_db(), {'date_format': date_format}) == []
        token = _get_csrf(client)
        soon = datetime.date.today() + datetime.timedelta(days=3)
        self._create_with_birthday(client, token, 'Formatted', soon.strftime('%m-%d'))
        resp = client.get('/contacts/birthdays')
        assert soon.strftime(fmt).encode() in resp.data
        if soon.strftime('%B') != soon.strftime('%b'):   # the same word for May
            assert soon.strftime('%B').encode() not in resp.data

    def test_empty_state(self, client):
        resp = client.get('/contacts/birthdays')
        assert resp.status_code == 200
        assert b'No upcoming birthdays' in resp.data


# --- Honest last-edited + last-synced display (CL-0033) ---------------------

class TestEditedDisplay:
    def test_footer_shows_last_synced(self, client):
        assert b'Last synced: Never' in client.get('/contacts').data
        with client.application.app_context():
            from db import get_db
            db = get_db()
            db.execute('INSERT INTO sync_state (id, last_synced_at) '
                       "VALUES (1, '2026-03-01T14:05:00Z')")
            db.commit()
        assert b'Last synced: 01 Mar 2026, 14:05' in client.get('/contacts').data

    def test_detail_hides_last_edited_for_pulled_contact(self, client):
        # A pull-imported contact has no contact_edits row -> no "Last edited".
        import google_sync
        with client.application.app_context():
            from db import get_db
            db = get_db()
            google_sync._upsert_person(
                db, {'resourceName': 'people/x1',
                     'names': [{'displayName': 'Synced Sam'}]},
                'US')
            db.commit()
            cid = db.execute(
                "SELECT id FROM contacts WHERE name='Synced Sam'").fetchone()['id']
        resp = client.get(f'/contacts/{cid}')
        assert resp.status_code == 200
        assert b'Created:' in resp.data
        assert b'Last edited' not in resp.data

    def test_detail_shows_last_edited_after_user_edit(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Editable Ed'})
        with client.application.app_context():
            from db import get_db
            db = get_db()
            cid = db.execute(
                "SELECT id FROM contacts WHERE name='Editable Ed'").fetchone()['id']
            # Force edited_at clearly after created_at so the != guard fires.
            db.execute(
                "UPDATE contact_edits SET edited_at='2099-01-01T00:00:00Z' "
                "WHERE contact_id=?", [cid])
            db.commit()
        resp = client.get(f'/contacts/{cid}')
        assert b'Last edited' in resp.data

    def test_list_shows_edited_hint(self, client):
        token = _get_csrf(client)
        client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Listed Liz'})
        resp = client.get('/contacts')
        assert b'edited-hint' in resp.data


class TestFavourites:
    """CL-0039 favourite / pinned contacts — route + display."""

    def _make(self, app, name='Alice', ctype='individual'):
        import models
        from db import get_db
        with app.app_context():
            return models.create_contact(get_db(), ctype, name)

    def _is_fav(self, app, cid):
        import models
        from db import get_db
        with app.app_context():
            return models.is_favourite(get_db(), cid)

    def test_star_sets_favourite(self, client, app):
        cid = self._make(app)
        token = _get_csrf(client)
        resp = client.post(f'/contacts/{cid}/favourite',
                           data={'_csrf_token': token, 'favourite': '1'})
        assert resp.status_code == 302
        assert self._is_fav(app, cid) is True

    def test_unstar_removes_favourite(self, client, app):
        cid = self._make(app)
        token = _get_csrf(client)
        client.post(f'/contacts/{cid}/favourite',
                    data={'_csrf_token': token, 'favourite': '1'})
        client.post(f'/contacts/{cid}/favourite',
                    data={'_csrf_token': token, 'favourite': '0'})
        assert self._is_fav(app, cid) is False

    def test_missing_csrf_rejected(self, client, app):
        cid = self._make(app)
        resp = client.post(f'/contacts/{cid}/favourite', data={'favourite': '1'})
        assert resp.status_code == 403
        assert self._is_fav(app, cid) is False

    def test_unknown_id_404(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts/99999/favourite',
                           data={'_csrf_token': token, 'favourite': '1'})
        assert resp.status_code == 404

    def test_missing_field_unstars(self, client, app):
        # 'favourite' absent resolves to un-star (desired-state, by design).
        cid = self._make(app)
        token = _get_csrf(client)
        client.post(f'/contacts/{cid}/favourite',
                    data={'_csrf_token': token, 'favourite': '1'})
        resp = client.post(f'/contacts/{cid}/favourite', data={'_csrf_token': token})
        assert resp.status_code == 302
        assert self._is_fav(app, cid) is False

    def test_safe_ref_honoured(self, client, app):
        cid = self._make(app)
        token = _get_csrf(client)
        resp = client.post(f'/contacts/{cid}/favourite',
                           data={'_csrf_token': token, 'favourite': '1',
                                 'ref': '/contacts?letter=A'})
        assert resp.status_code == 302
        assert 'letter=A' in resp.headers['Location']

    def test_unsafe_ref_falls_back_to_detail(self, client, app):
        cid = self._make(app)
        token = _get_csrf(client)
        resp = client.post(f'/contacts/{cid}/favourite',
                           data={'_csrf_token': token, 'favourite': '1',
                                 'ref': '//evil.com'})
        assert resp.status_code == 302
        assert f'/contacts/{cid}' in resp.headers['Location']
        assert 'evil.com' not in resp.headers['Location']

    def test_no_ref_redirects_to_detail(self, client, app):
        cid = self._make(app)
        token = _get_csrf(client)
        resp = client.post(f'/contacts/{cid}/favourite',
                           data={'_csrf_token': token, 'favourite': '1'})
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith(f'/contacts/{cid}')

    def test_list_star_is_a_button_of_the_bulk_form(self, client, app):
        """CL-0224: no form per row; the star posts through #bulk-form."""
        starred, plain = self._make(app, name='Zoe'), self._make(app, name='Amy')
        token = _get_csrf(client)
        client.post(f'/contacts/{starred}/favourite',
                    data={'_csrf_token': token, 'favourite': '1'})
        page = client.get('/contacts').get_data(as_text=True)
        assert 'id="fav-' not in page
        start = page.index('id="bulk-form"')
        form = page[start:page.index('</form>', start)]
        for cid, value, glyph in ((starred, '0', '★'), (plain, '1', '☆')):
            assert re.search(
                rf'<button type="submit" formaction="/contacts/{cid}/favourite" '
                rf'name="favourite" value="{value}" [^>]*>{glyph}</button>', form)

    def test_detail_shows_star_toggle(self, client, app):
        cid = self._make(app, name='Zoe')
        resp = client.get(f'/contacts/{cid}')
        assert resp.status_code == 200
        assert f'/contacts/{cid}/favourite'.encode() in resp.data
        assert '☆'.encode() in resp.data

    def test_favourite_pins_to_top_of_list(self, client, app):
        self._make(app, name='Aaron')
        zoe = self._make(app, name='Zoe')
        token = _get_csrf(client)
        client.post(f'/contacts/{zoe}/favourite',
                    data={'_csrf_token': token, 'favourite': '1'})
        body = client.get('/contacts').data.decode()
        assert body.index('Zoe') < body.index('Aaron')


class TestConfirmDialogSemantics:
    """CL-0073: the confirmation dialog must announce what it is confirming.

    Asserted against a RENDERED page, not the template file, so the test fails
    if base.html stops being the layout as much as if the attributes are
    dropped. The focus trap lives in static/app.js; test_app_js.py covers it.
    """

    def test_dialog_is_labelled_by_its_own_message(self, client):
        body = client.get('/contacts').data.decode()
        assert 'role="alertdialog"' in body, (
            'without a dialog role a screen reader announces "Confirm, button" '
            'and never reads what is being confirmed'
        )
        assert 'aria-modal="true"' in body
        assert 'aria-labelledby="confirm-message"' in body
        # The label must point at an element that exists, or it names nothing.
        assert 'id="confirm-message"' in body


class TestCustomFieldLabels:
    """CL-0092: a custom-field row's inputs had only placeholder text.

    Asserted against the rendered edit form. A row static/app.js adds is a copy
    of the page's template, which the same macro writes.
    """

    def test_existing_row_inputs_and_remove_are_labelled(self, client, app):
        import models
        from db import get_db
        with app.app_context():
            cid = models.create_contact(
                get_db(), 'individual', 'Ada', custom_fields=[('locker', '14B')])
        body = client.get(f'/contacts/{cid}/edit').data.decode()
        assert 'aria-label="Field name"' in body
        assert 'aria-label="Field value"' in body
        assert 'aria-label="Remove this custom field"' in body


class TestFormErrorRerender:
    """CL-0079: three ways a failed save lost what the user had entered."""

    def test_photo_write_failure_still_saves_the_contact(self, client, monkeypatch):
        import photos

        def boom(*args, **kwargs):
            raise OSError('disk full')

        monkeypatch.setattr(photos, 'save_photo', boom)
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Kept',
            'photo': (io.BytesIO(_PNG), 'a.png'),
        }, content_type='multipart/form-data', follow_redirects=True)
        assert resp.status_code == 200
        assert b'Contact saved, but the photo could not be stored' in resp.data
        assert b'Kept' in resp.data

    def test_invalid_custom_field_row_stays_on_the_form(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Row Keeper',
            'cf_name': ['Good', 'bad!name'], 'cf_value': ['one', 'two'],
        })
        assert resp.status_code == 400
        assert b'Invalid field name' in resp.data
        assert b'value="bad!name"' in resp.data
        assert b'>two</textarea>' in resp.data

    def test_ticked_remove_photo_survives_an_error(self, client):
        token = _get_csrf(client)
        cid = _create_contact(client, token, photo=_real_png(8, 8))
        resp = client.post(f'/contacts/{cid}', data={
            '_csrf_token': token, 'type': 'individual', 'name': 'Photo Person',
            'email': 'not-an-email', 'remove_photo': '1',
        }, content_type='multipart/form-data')
        assert resp.status_code == 400
        assert re.search(rb'name="remove_photo" value="1"\s+checked', resp.data)


def test_a_very_long_search_does_not_crash(client):
    # CL-0155: SQLite refuses a LIKE pattern this long, once there is a row to
    # compare it with.
    _create_contact(client, _get_csrf(client))
    assert client.get('/contacts?q=' + 'x' * 60_000).status_code == 200


@pytest.mark.parametrize(('path', 'category', 'kept'), [
    ('/sync', 'success', True),
    ('/settings', 'success', False),
    ('/settings', 'error', True),
    ('/settings', 'warning', True),
])
def test_which_messages_stay_until_closed(app, path, category, kept):
    """CL-0319, CL-0321: a problem stays on every page, a success on Sync only."""
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['_flashes'] = [(category, 'A message.')]
    page = client.get(path).get_data(as_text=True)
    assert 'A message.' in page
    assert ('data-keep' in page) is kept


class TestSyncFailedMessageShowsWhatWasDone:
    """CL-0116: a sync that stops part-way still reports what it committed."""

    def _start(self, app, monkeypatch, result):
        monkeypatch.setattr(google_sync, 'sync_contacts', lambda *a: result)
        client = app.test_client()
        client.get('/contacts/new')  # a page with a form issues the token
        with client.session_transaction() as sess:
            token = sess['_csrf_token']
        client.post('/sync/start', data={'_csrf_token': token})
        with client.session_transaction() as sess:
            return sess['_flashes']

    def test_counts_before_the_error_are_shown(self, app, monkeypatch):
        result = google_sync.SyncResult(
            pulled=12, created=3, error=google_sync._SCOPE_DENIED_MESSAGE)
        flashes = self._start(app, monkeypatch, result)
        assert flashes == [('error',
                            'Sync failed: Google needs the write permission — '
                            'reconnect. Before it stopped: 12 imported from '
                            'Google, 3 created on Google.')]

    def test_contacts_given_googles_copy_are_named(self, app, monkeypatch):
        # CL-0126: a lost edit is named, so the user can redo it (spec §7).
        result = google_sync.SyncResult(
            pulled=1, push_no_time=2, no_time_google=['Lee', 'Ann'])
        flashes = self._start(app, monkeypatch, result)
        assert len(flashes) == 1 and flashes[0][0] == 'success'
        assert ("Google's copy was kept for Lee, Ann, since Google gave no "
                "edit time; redo those edits") in flashes[0][1]

    def test_an_error_with_nothing_done_says_only_the_error(self, app, monkeypatch):
        result = google_sync.SyncResult(error='Not authenticated with Google.')
        flashes = self._start(app, monkeypatch, result)
        assert flashes == [('error', 'Sync failed: Not authenticated with Google.')]
