"""BUG-3 (CL-0157 to CL-0163): saving or merging a contact near a limit gives a
message or works; it never gives an error page and never drops data silently."""

from __future__ import annotations

import html
import io
import re
from typing import ClassVar

import pytest

import models
from db import get_db
from routes.contacts import selected_ids, validate_core_fields

LONG_VALUE = 'V' * (models.MAX_CF_VALUE_LEN + 100)
LONG_NOTES = 'line\n' * (models.MAX_NOTES_LEN // 4)


@pytest.fixture()
def app(app):
    app.config['PROPAGATE_EXCEPTIONS'] = False   # a crash is a 500 response, as for a user
    return app


def _post(client, url: str, follow: bool = False, **fields):
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        token = sess.get('_csrf_token', '')
    return client.post(url, data={'_csrf_token': token, **fields}, follow_redirects=follow)


def _contact(app, name: str = 'Ann', **kwargs) -> int:
    with app.app_context():
        return models.create_contact(get_db(), 'individual', name, **kwargs)


def _synced_value(app, cid: int, field: str, value: str) -> None:
    """Store a custom value the way a Google sync does: with no length check."""
    with app.app_context():
        db = get_db()
        with db:
            models.insert_custom_fields(db, cid, [(field, value)])


def _values(app, cid: int) -> dict[str, str]:
    with app.app_context():
        return {r['field_name']: r['field_value']
                for r in models.get_custom_fields(get_db(), cid)}


class TestLongCustomValue:
    """CL-0157."""

    def _edit(self, client, cid: int, value: str, **extra):
        return _post(client, f'/contacts/{cid}', type='individual', name='Ann',
                     cf_name=['address'], cf_value=[value], **extra)

    def test_an_unchanged_long_value_saves(self, app, client):
        cid = _contact(app)
        _synced_value(app, cid, 'address', LONG_VALUE)
        assert self._edit(client, cid, LONG_VALUE, email='a@x.com').status_code == 302
        with app.app_context():
            assert models.get_contact(get_db(), cid)['email'] == 'a@x.com'
        assert _values(app, cid) == {'address': LONG_VALUE}

    @pytest.mark.parametrize('stored', ['\n', '\r'], ids=['LF', 'CR'])
    def test_a_long_value_with_line_breaks_saves(self, app, client, stored):
        cid = _contact(app)
        _synced_value(app, cid, 'address', f'Street{stored}{LONG_VALUE}')
        assert self._edit(client, cid, f'Street\r\n{LONG_VALUE}').status_code == 302
        assert _values(app, cid) == {'address': f'Street\n{LONG_VALUE}'}

    def test_line_breaks_added_to_a_held_value_give_no_allowance(self, app):
        cid = _contact(app, custom_fields=[('address', 'ab')])
        with app.app_context(), pytest.raises(ValueError, match='exceeds'):
            models.update_contact(get_db(), cid, 'individual', 'Ann', custom_fields=[
                ('address', 'a' + '\n' * models.MAX_CF_VALUE_LEN + 'b')])

    def test_a_changed_long_value_is_a_form_error(self, app, client):
        cid = _contact(app)
        _synced_value(app, cid, 'address', LONG_VALUE)
        resp = self._edit(client, cid, LONG_VALUE + 'x')
        assert resp.status_code == 400
        assert f'must be {models.MAX_CF_VALUE_LEN} characters or fewer' in resp.data.decode()

    def test_a_new_contact_with_a_long_value_is_a_form_error(self, client):
        resp = _post(client, '/contacts', type='individual', name='Ann',
                     cf_name=['address'], cf_value=[LONG_VALUE])
        assert resp.status_code == 400

    def test_another_contacts_long_value_gives_no_allowance(self, app, client):
        _synced_value(app, _contact(app, 'Bob'), 'address', LONG_VALUE)
        assert self._edit(client, _contact(app), LONG_VALUE).status_code == 400


class TestNotesLineBreaks:
    """CL-0158: a browser sends each line break as two characters."""

    NOTE = '\n'.join(['x' * 99] * 20)     # 1999 characters, 19 line breaks

    def test_a_note_under_the_limit_is_accepted(self, app):
        sent = self.NOTE.replace('\n', '\r\n')
        assert len(self.NOTE) < models.MAX_NOTES_LEN < len(sent)
        with app.app_context():
            fields, errors = validate_core_fields('individual', 'Ann', [], [], sent)
        assert errors == []
        assert fields['notes'] == self.NOTE

    def test_it_is_stored_with_single_line_breaks(self, app, client):
        resp = _post(client, '/contacts', type='individual', name='Ann',
                     notes=self.NOTE.replace('\n', '\r\n'))
        assert resp.status_code == 302
        with app.app_context():
            assert models.get_contact(get_db(), 1)['notes'] == self.NOTE


    def test_an_imported_note_is_counted_the_same_way(self, app):
        # The CSV preview form re-posts the whole file, line breaks included.
        with app.app_context():
            db = get_db()
            cid, _, _ = models.import_contact(
                db, {'name': 'Ann', 'notes': self.NOTE.replace('\n', '\r\n')},
                [('address', 'a\r\nb')])
            assert models.get_contact(db, cid)['notes'] == self.NOTE
        assert _values(app, cid) == {'address': 'a\nb'}

    def test_a_moved_phone_with_a_line_break_is_reported_as_saved(self, app, client):
        text = 'Name,Phone\nAnn,"012 345 6789\nask for Bob"\n'
        page = _post(client, '/contacts/import/apply', csv_text=text.replace('\n', '\r\n'),
                     map_0='name', map_1='phone').data.decode()
        assert 'was put in' in page
        assert 'was not saved' not in page


class TestMergeLongValues:
    """CL-0159: merge accepts a long value one of the contacts already holds."""

    def _pair(self, app) -> tuple[int, int]:
        a, b = _contact(app), _contact(app)
        with app.app_context():
            db = get_db()
            with db:
                db.execute('UPDATE contacts SET notes = ? WHERE id = ?', [LONG_NOTES, b])
        return a, b

    def _merge(self, client, a: int, b: int, **fields):
        return _post(client, '/contacts/merge/apply', survivor_id=str(a),
                     loser_id=[str(b)], field_type='individual', field_name='Ann', **fields)

    def test_long_notes_from_the_other_contact(self, app, client):
        a, b = self._pair(app)
        self._merge(client, a, b, field_notes=LONG_NOTES.replace('\n', '\r\n'))
        with app.app_context():
            db = get_db()
            assert models.get_contact(db, b) is None
            assert models.get_contact(db, a)['notes'] == LONG_NOTES.strip()

    def test_notes_neither_contact_holds_are_still_refused(self, app, client):
        a, b = self._pair(app)
        self._merge(client, a, b, field_notes=LONG_NOTES + 'x')
        with app.app_context():
            assert models.get_contact(get_db(), b) is not None

    def test_a_long_custom_value_from_the_other_contact(self, app, client):
        a, b = self._pair(app)
        value = f'Street\n{LONG_VALUE}'
        _synced_value(app, b, 'address', value)
        self._merge(client, a, b, cf_count='1', cf_name_0='address',
                    cf_value_0=value.replace('\n', '\r\n'))
        assert _values(app, a) == {'address': value}

    def test_a_long_phone_from_the_other_contact(self, app, client):
        phone = '+27 82 123 4567 (0)  +27 83 765 4321'
        assert len(phone) > models.MAX_PHONE_LEN
        a, b = self._pair(app)
        with app.app_context():
            db = get_db()
            with db:
                db.execute('UPDATE contacts SET phone = ? WHERE id = ?', [phone, b])
        self._merge(client, a, b, field_phone=phone)
        with app.app_context():
            assert models.get_contact(get_db(), a)['phone'] == phone

    def test_a_long_email_not_chosen_is_kept_as_an_extra(self, app, client):
        email = 'x' * models.MAX_CF_VALUE_LEN + '@x.com'
        a, b = self._pair(app)
        with app.app_context():
            db = get_db()
            with db:
                db.execute('UPDATE contacts SET email = ? WHERE id = ?', [email, b])
        self._merge(client, a, b, field_email='a@x.com')
        with app.app_context():
            assert models.contact_values(get_db(), a, 'email') == [('a@x.com', ''), (email, '')]
        assert _values(app, a) == {}


class TestMergeKeepsEverythingItPromises:
    """CL-0336."""

    def _pair(self, app, first: str, second: str) -> tuple[int, int]:
        with app.app_context():
            db = get_db()
            return tuple(models.create_contact(
                db, 'individual', 'Ann', phones=[('+27 82 000 0001', '')],
                custom_fields=[('Phone 2', phone), ('Nick', phone)])
                for phone in (first, second))

    def _merge(self, client, a: int, b: int) -> None:
        _post(client, '/contacts/merge/apply', survivor_id=str(a), loser_id=[str(b)],
              field_type='individual', field_name='Ann', field_phone='+27 82 000 0001',
              cf_count='2', cf_name_0='Phone 2', cf_value_0='+27 82 000 0002',
              cf_name_1='Nick', cf_value_1='+27 82 000 0002')

    def test_two_different_second_phones_are_both_kept(self, app, client):
        a, b = self._pair(app, '+27 82 000 0002', '+27 82 000 0003')
        self._merge(client, a, b)
        assert _values(app, a) == {'Phone 2': '+27 82 000 0002', 'Nick': '+27 82 000 0002',
                                   'Phone 3': '+27 82 000 0003'}

    def test_the_same_second_phone_is_kept_once(self, app, client):
        a, b = self._pair(app, '+27 82 000 0002', '+27 82 000 0002')
        self._merge(client, a, b)
        assert _values(app, a) == {'Phone 2': '+27 82 000 0002', 'Nick': '+27 82 000 0002'}

    @pytest.mark.parametrize('starred', ['neither', 'kept', 'other'])
    def test_a_star_on_either_is_kept(self, app, client, starred):
        a, b = self._pair(app, '1', '2')
        with app.app_context():
            if starred != 'neither':
                models.set_favourite(get_db(), a if starred == 'kept' else b, True)
        self._merge(client, a, b)
        with app.app_context():
            assert models.is_favourite(get_db(), a) == (starred != 'neither')


class TestAContactThatChangedMeanwhile:
    """CL-0339: a form opened before a sync used to undo what the sync brought in."""

    def _version(self, page: str) -> str:
        return re.search(r'name="version" value="(\w+)"', page)[1]

    def _change(self, app, cid: int) -> None:
        with app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE contacts SET phone = '+27 82 000 0009' WHERE id = ?", [cid])

    def _phone_and_notes(self, app, cid: int) -> tuple:
        with app.app_context():
            row = models.get_contact(get_db(), cid)
            return row['phone'], row['notes']

    def test_an_edit_shows_what_changed_and_saves_the_second_time(self, app, client):
        cid = _contact(app, tags=['gym'], custom_fields=[('Nick', 'A')])
        form = {'type': 'individual', 'name': 'Ann', 'notes': 'new', 'tags': 'gym',
                'cf_name': 'Nick', 'cf_value': 'A'}
        version = self._version(client.get(f'/contacts/{cid}/edit').get_data(as_text=True))
        self._change(app, cid)
        resp = _post(client, f'/contacts/{cid}', version=version, **form)
        page = html.unescape(resp.get_data(as_text=True))
        assert resp.status_code == 400
        assert 'Phone is now: +27 82 000 0009' in page and 'Notes is now: (empty)' in page
        assert 'Tags is now' not in page and 'Nick is now' not in page
        assert self._phone_and_notes(app, cid) == ('+27 82 000 0009', None)
        assert _post(client, f'/contacts/{cid}', version=self._version(page),
                     **form).status_code == 302
        assert self._phone_and_notes(app, cid) == (None, 'new')

    def test_an_error_on_the_form_does_not_hide_the_change(self, app, client):
        cid = _contact(app)
        version = self._version(client.get(f'/contacts/{cid}/edit').get_data(as_text=True))
        self._change(app, cid)
        page = _post(client, f'/contacts/{cid}', version=version, type='individual',
                     name='').get_data(as_text=True)
        assert self._version(page) == version

    def test_a_sync_that_changed_nothing_does_not_stop_a_save(self, app, client):
        cid = _contact(app)
        version = self._version(client.get(f'/contacts/{cid}/edit').get_data(as_text=True))
        with app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE contacts SET updated_at = '2030-01-01T00:00:00Z', etag = 'x'")
        assert _post(client, f'/contacts/{cid}', version=version, type='individual',
                     name='Ann').status_code == 302

    @pytest.mark.parametrize('changed', [True, False])
    def test_a_merge_stops_when_one_of_them_changed(self, app, client, changed):
        a, b = _contact(app), _contact(app)
        version = self._version(_post(client, '/contacts/merge',
                                      selected=[str(a), str(b)]).get_data(as_text=True))
        if changed:
            self._change(app, b)
        page = _post(client, '/contacts/merge/apply', follow=True, survivor_id=str(a),
                     loser_id=[str(b)], field_type='individual', field_name='Ann',
                     version=version).get_data(as_text=True)
        assert ('Nothing was merged' in page) == changed
        with app.app_context():
            assert (models.get_contact(get_db(), b) is None) != changed


def test_a_refused_form_asks_for_the_photo_again(app, client):
    """CL-0341: a browser never sends back the file that was chosen."""
    for photo, asked in (((io.BytesIO(b'x'), 'me.png'), True), ((io.BytesIO(b''), ''), False)):
        page = _post(client, '/contacts', type='individual', name='', photo=photo)
        assert page.status_code == 400
        assert ('choose the photo again' in page.get_data(as_text=True)) == asked


def test_an_email_link_is_encoded(app, client):
    """CL-0341: "?" in an address used to start the message's own settings."""
    cid = _contact(app, emails=[('a?b&c@example.com', '')])
    assert 'href="mailto:a%3Fb%26c@example.com"' in client.get(
        f'/contacts/{cid}').get_data(as_text=True)


class TestValuesTheFormWouldRefuse:
    """CL-0335: Google may hold one, and it blocked every edit of the contact."""

    HELD: ClassVar = {'phone': '*111#', 'email': 'ann at home'}

    def _held(self, app) -> int:
        cid = _contact(app)
        with app.app_context():
            db = get_db()
            with db:
                db.execute('UPDATE contacts SET phone = :phone, email = :email WHERE id = :id',
                           {**self.HELD, 'id': cid})
        return cid

    def _core(self, app, cid: int) -> dict:
        with app.app_context():
            row = models.get_contact(get_db(), cid)
            return {key: row[key] for key in ('phone', 'email', 'notes')}

    def test_an_unchanged_one_does_not_block_an_edit(self, app, client):
        cid = self._held(app)
        resp = _post(client, f'/contacts/{cid}', type='individual', name='Ann',
                     notes='new', **self.HELD)
        assert resp.status_code == 302
        assert self._core(app, cid) == {**self.HELD, 'notes': 'new'}

    @pytest.mark.parametrize('changed', [{'phone': '*112#'}, {'email': 'ann at work'}])
    def test_a_new_one_is_still_refused(self, app, client, changed):
        cid = self._held(app)
        resp = _post(client, f'/contacts/{cid}', type='individual', name='Ann',
                     **{**self.HELD, **changed})
        assert resp.status_code == 400

    def test_it_does_not_block_a_merge(self, app, client):
        cid = _contact(app)
        other = self._held(app)
        _post(client, '/contacts/merge/apply', survivor_id=str(cid), loser_id=[str(other)],
              field_type='individual', field_name='Ann', field_phone='*111#')
        assert self._core(app, cid)['phone'] == '*111#'


class TestTamperedIds:
    """CL-0160 and CL-0161."""

    def test_selected_ids_reads_a_zero_padded_id(self):
        assert selected_ids(['0' * 5000 + '1']) == [1]
        assert selected_ids(['0' * 5000]) == [0]

    def test_bulk_delete_survives_a_zero_padded_id(self, client):
        resp = _post(client, '/contacts/bulk-delete', selected=['0' * 5000 + '7'])
        assert resp.status_code == 302

    @pytest.mark.parametrize('bad', ['9' * 30, '-1', 'x', ''])
    def test_a_bad_id_refuses_the_whole_merge(self, app, client, bad):
        a, b = _contact(app), _contact(app)
        for survivor, losers in ((str(a), [str(b), bad]), (bad, [str(b)])):
            resp = _post(client, '/contacts/merge/apply', follow=True, survivor_id=survivor,
                         loser_id=losers, field_type='individual', field_name='Ann')
            assert resp.status_code == 200
            assert b'Invalid merge request' in resp.data
        with app.app_context():
            assert models.get_contact(get_db(), b) is not None

    def test_a_zero_padded_address_finds_the_contact(self, app, client):
        assert client.get(f'/contacts/{_contact(app):030}').status_code == 200

    def test_a_huge_id_in_an_address_is_not_found(self, client):
        for digits in (30, 5000):
            resp = client.get('/contacts/' + '9' * digits)
            assert resp.status_code == 404, digits
            assert b'<nav' in resp.data      # the app's own page, not a bare one


class TestMergeTagLimit:
    """CL-0162."""

    def _preview(self, app, client, per_contact: int) -> str:
        a = _contact(app, tags=[f'a{i:02}' for i in range(per_contact)])
        b = _contact(app, tags=[f'b{i:02}' for i in range(per_contact)])
        resp = _post(client, '/contacts/merge', selected=[str(a), str(b)])
        assert resp.status_code == 200
        return html.unescape(resp.data.decode())

    def test_tags_past_the_limit_are_named(self, app, client):
        page = self._preview(app, client, 30)
        note = page.split('merge-tags-note', 1)[1].split('</div>', 1)[0]
        assert [f'b{i}' for i in range(20, 30)] == [
            t for t in (f'b{i:02}' for i in range(30)) if t in note]

    def test_no_warning_when_every_tag_fits(self, app, client):
        assert 'merge-tags-note' not in self._preview(app, client, 25)


def test_a_duplicate_name_note_is_a_warning_not_an_error(app, client):
    # CL-0163: the contact was saved, so the note must not look like a failure.
    _contact(app)
    page = _post(client, '/contacts', follow=True, type='individual', name='Ann').data.decode()
    assert 'flash flash-warning' in page
    assert 'flash-error' not in page
