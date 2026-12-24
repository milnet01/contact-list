"""Several emails and phones per contact, each with a label (CL-0299). A test of an
invariant of docs/specs/CL-0299-several-phones-emails.md is named by its id."""

from __future__ import annotations

import copy
import csv
import html
import io
import json
import sqlite3
import time

import pytest

import db as db_module
import google_sync
import models
import vcard
from settings import stored_region, update_settings
from tests.test_lost_create_replies import _LosesReplies
from tests.test_two_way_sync import _FakeService, _pending, _run_sync

MIGRATION = '021_several_phones.sql'
# One number and one address, each written two ways.
PHONE, PHONE_AGAIN = '+27 82 123 4567', '082-123-4567'
EMAIL, EMAIL_AGAIN = 'ann@example.com', 'Ann@Example.com'
OTHER_PHONE = '+27 82 000 0002'


def _post(client, url: str, follow: bool = False, **fields):
    client.get('/contacts/new')
    with client.session_transaction() as session:
        token = session['_csrf_token']
    return client.post(url, data={'_csrf_token': token, **fields}, follow_redirects=follow,
                       content_type='multipart/form-data')


def _rows(kind: str, *pairs: tuple[str, str]) -> dict[str, str]:
    """The form fields of extra rows."""
    fields = {f'{kind}_count': str(len(pairs))}
    for i, (value, label) in enumerate(pairs):
        fields |= {f'{kind}_value_{i}': value, f'{kind}_label_{i}': label}
    return fields


def _phones(db, contact_id: int = 1) -> list[tuple[str, str]]:
    return models.contact_values(db, contact_id, 'phone')


def _emails(db, contact_id: int = 1) -> list[tuple[str, str]]:
    return models.contact_values(db, contact_id, 'email')


def _marks(db, contact_id: int = 1) -> dict[str, int]:
    return {r['value']: r['at_google'] for r in models.get_extras(db, contact_id)}


def _link(db, contact_id: int = 1) -> None:
    models.link_google_contact(db, contact_id, f'people/{contact_id}', 'e')
    db.commit()


# --- INV-1 ---------------------------------------------------------------------


def _assert_inv_1(db) -> None:
    """A main value beside every extra, no key twice, and each stored key right."""
    region = stored_region(db)
    ids = [r['id'] for r in db.execute('SELECT id FROM contacts')]
    assert ids
    for contact_id in ids:
        contact = models.get_contact(db, contact_id)
        for kind in ('email', 'phone'):
            extras = [r for r in models.get_extras(db, contact_id) if r['kind'] == kind]
            assert contact[kind] or not extras
            keys = [models.value_key(kind, v, region)
                    for v, _ in models.contact_values(db, contact_id, kind)]
            assert len(set(keys)) == len(keys), keys
            assert [r['match_key'] for r in extras] == [k.split(';ext=')[0] for k in keys[1:]]


@pytest.mark.parametrize('editing', [False, True])
def test_inv_1_form_save(client, db, editing):
    if editing:
        models.create_contact(db, 'individual', 'Ann', [('old@example.com', '')], [('111', '')])
    resp = _post(client, '/contacts/1' if editing else '/contacts', type='individual', name='Ann',
                 email='', phone='',
                 **_rows('email', (EMAIL, 'work'), ('', 'Home'), (EMAIL_AGAIN, '')),
                 **_rows('phone', (PHONE, 'Mobile'), (PHONE_AGAIN, ''), (OTHER_PHONE, 'Holiday')))
    assert resp.status_code == 302
    _assert_inv_1(db)
    assert _emails(db) == [(EMAIL, 'work')]
    assert _phones(db) == [(PHONE, 'mobile'), (OTHER_PHONE, 'Holiday')]


@pytest.mark.parametrize('into', ['a new contact', 'a match with no phone', 'a match with one'])
@pytest.mark.parametrize('kind', ['csv', 'vcf'])
def test_inv_1_import(client, db, kind, into):
    if into != 'a new contact':
        models.create_contact(db, 'individual', 'Ann', [(EMAIL, '')],
                              [(PHONE, '')] if into == 'a match with one' else [])
    if kind == 'csv':
        text = (f'Name,Email,Email 2,Phone,Phone 2,Phone 3,Phone 4\n'
                f'Ann,,{EMAIL},,{PHONE_AGAIN},{PHONE},{OTHER_PHONE}\n')
        targets = ('name', 'email', 'email', 'phone', 'phone', 'phone', 'phone')
        resp = _post(client, '/contacts/import/apply', csv_text=text, default_type='individual',
                     **{f'map_{i}': t for i, t in enumerate(targets)})
    else:
        text = (f'BEGIN:VCARD\nVERSION:3.0\nFN:Ann\nEMAIL:\nEMAIL:{EMAIL_AGAIN}\nEMAIL:{EMAIL}\n'
                f'TEL:\nTEL:{PHONE}\nTEL:{PHONE_AGAIN}\nTEL:{OTHER_PHONE}\nEND:VCARD\n')
        resp = _post(client, '/contacts/import', file=(io.BytesIO(text.encode()), 'c.vcf'))
    assert resp.status_code == 200
    _assert_inv_1(db)
    assert models.list_contacts(db)[1] == 1
    assert len(_emails(db)) == 1
    assert _phones(db) == [(PHONE, ''), (OTHER_PHONE, '')]


def test_inv_1_merge(client, db):
    models.create_contact(db, 'individual', 'Ann')
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, '')], [(PHONE, ''), (OTHER_PHONE, '')])
    models.create_contact(db, 'individual', 'Ann', [(EMAIL_AGAIN, '')], [(PHONE_AGAIN, 'work')])
    _post(client, '/contacts/merge/apply', survivor_id='1', loser_id=['2', '3'],
          field_type='individual', field_name='Ann', field_email='', field_phone='', cf_count='0')
    assert models.list_contacts(db)[1] == 1
    _assert_inv_1(db)
    assert _emails(db) == [(EMAIL, '')]
    assert _phones(db) == [(PHONE, 'work'), (OTHER_PHONE, '')]


def test_inv_1_restore(db):
    models.create_contact(db, 'individual', 'Ann', [], [(PHONE, ''), (OTHER_PHONE, 'work')])
    models.delete_contact(db, 1)
    data = json.loads(db.execute('SELECT data FROM trash').fetchone()['data'])
    data |= {'phone': None, 'extras': [['phone', '', PHONE, 1], ['phone', '', PHONE_AGAIN, 0],
                                       *data['extras']]}
    db.execute('UPDATE trash SET data = ?', [json.dumps(data)])
    db.commit()
    models.restore_contacts(db, [1], lambda i, ext: False)
    _assert_inv_1(db)
    assert _phones(db) == [(PHONE, ''), (OTHER_PHONE, 'work')]
    assert db.execute('SELECT phone_key FROM contact_lookup').fetchone()[0] == '+27821234567'


# --- INV-6 and the first start -------------------------------------------------


@pytest.fixture()
def old_db(tmp_path, monkeypatch):
    """A database from before migration 021, not yet brought up to date."""
    db = sqlite3.connect(tmp_path / 'old.db')
    db.row_factory = sqlite3.Row
    files = db_module._migration_files()
    with monkeypatch.context() as patch:
        patch.setattr(db_module, '_migration_files',
                      lambda: [f for f in files if f < MIGRATION])
        db_module.migrate(db)
    yield db
    db.close()


def _old_contact(db, name: str, email: str | None, phone: str | None,
                 fields: list[tuple[str, str]]) -> int:
    with db:
        contact_id = db.execute(
            "INSERT INTO contacts (type, name, email, phone) VALUES ('individual', ?, ?, ?)",
            [name, email, phone]).lastrowid
        models.insert_custom_fields(db, contact_id, fields)
    return contact_id


def _fields(db, contact_id: int) -> list[tuple[str, str]]:
    return [(r['field_name'], r['field_value']) for r in models.get_custom_fields(db, contact_id)]


def test_inv_6_the_migration_keeps_every_value(old_db):
    stay = [('Phone extension', '12'), ('Phone 3', 'call me'), ('Phone', '1'), ('Phones 2', '1'),
            ('Phone 4b', '1'), ('Phone 6', '()'), ('Email 3', 'two words@example.com'),
            ('Email 4', 'a@b@example.com'), ('Email 5', '@example.com'), ('Email 7', 'a@b\nc'),
            ('Nick', PHONE)]
    ann = _old_contact(old_db, 'Ann', EMAIL, PHONE, [
        ('phone 10', '+27 (0)82 000.0010'), ('Phone 2', OTHER_PHONE),
        ('EMAIL 2', 'ann@example.org'), *stay])
    ben = _old_contact(old_db, 'Ben', None, None, [('Phone 2', PHONE), ('Email 2', EMAIL)])
    old_db.execute(
        "INSERT INTO sync_state (id, sync_token, last_synced_at) VALUES (1, 'T', 'then')")
    old_db.commit()
    db_module.migrate(old_db)
    assert [tuple(r)[2:] for r in models.get_extras(old_db, ann)] == [
        ('email', 1, '', 'ann@example.org', None, 0),
        ('phone', 1, '', OTHER_PHONE, None, 0),
        ('phone', 2, '', '+27 (0)82 000.0010', None, 0)]
    assert _fields(old_db, ann) == stay
    assert _fields(old_db, ben) == [('Phone 2', PHONE), ('Email 2', EMAIL)]
    assert models.get_extras(old_db, ben) == []
    assert tuple(old_db.execute(
        'SELECT sync_token, last_synced_at FROM sync_state').fetchone()) == (None, 'then')


def test_inv_1_first_start_after_the_upgrade(old_db):
    """A moved number that repeats another goes, and each other one gets its key."""
    _old_contact(old_db, 'Ann', EMAIL, PHONE, [
        ('Phone 2', PHONE_AGAIN), ('Phone 3', OTHER_PHONE), ('Phone 4', '0820000002'),
        ('Email 2', EMAIL_AGAIN)])
    _old_contact(old_db, 'Ben', None, None, [('Phone 2', PHONE)])
    old_db.execute("INSERT INTO settings (key, value) VALUES ('phone_region', 'ZA')")
    old_db.commit()
    db_module.migrate(old_db)
    models.backfill_extra_keys(old_db)
    _assert_inv_1(old_db)
    assert _phones(old_db) == [(PHONE, ''), (OTHER_PHONE, '')]
    assert _emails(old_db) == [(EMAIL, '')]


def test_a_start_fills_the_keys(app, db):
    from app import create_app
    models.create_contact(db, 'individual', 'Ann', [], [(PHONE, ''), (OTHER_PHONE, '')])
    db.execute('UPDATE contact_extras SET match_key = NULL')
    db.commit()
    create_app({**app.config})
    _assert_inv_1(db)


# --- INV-7 ---------------------------------------------------------------------


def test_inv_7_a_vcard_gives_back_values_order_and_labels(client, db):
    labels = [*models.LABELS, 'Zoë: a;b,c "d" \\e', '']
    emails = [(f'a{i}@example.com', label) for i, label in enumerate(labels)]
    phones = [(f'+27 82 000 {i:04}', label) for i, label in enumerate(reversed(labels))]
    models.create_contact(db, 'individual', 'Ann', emails, phones)
    text = client.get('/contacts/export/vcard').get_data()
    with db:
        db.execute('DELETE FROM contacts')
    _post(client, '/contacts/import', file=(io.BytesIO(text), 'c.vcf'))
    new_id = models.list_contacts(db)[0][0]['id']
    assert (_emails(db, new_id), _phones(db, new_id)) == (emails, phones)


def test_each_label_is_written_as_the_spec_says():
    labels = ['home', 'work', 'mobile', 'homeFax', 'workFax', 'pager', 'Holiday house']
    card = ''.join(vcard.iter_emit([{
        'type': 'individual', 'name': 'Ann', 'emails': [], 'notes': None,
        'phones': [('1', label) for label in labels]}]))
    assert card.split('\r\n')[4:12] == [
        'TEL;TYPE=HOME:1', 'TEL;TYPE=WORK:1', 'TEL;TYPE=CELL:1', 'TEL;TYPE=HOME,FAX:1',
        'TEL;TYPE=WORK,FAX:1', 'TEL;TYPE=PAGER:1', 'item1.TEL:1',
        'item1.X-ABLabel:Holiday house']


# --- INV-9 ---------------------------------------------------------------------


def test_inv_9_values_and_labels_are_escaped(client, db):
    bad = "<script>alert('x')</script>"
    models.create_contact(db, 'individual', 'Ann')
    form = {'type': 'individual', 'name': 'Ann', 'phone': PHONE, 'phone_label': bad,
            **_rows('phone', (OTHER_PHONE, bad))}
    assert _post(client, '/contacts/1', **form).status_code == 302
    assert _phones(db) == [(PHONE, bad), (OTHER_PHONE, bad)]
    with db:        # as a sync stores it: the form would refuse such an email
        models.write_values(db, 1, [(bad, ''), (bad + '2', bad)], _phones(db))
    models.create_contact(db, 'individual', 'Ann', [(bad + '2', '')])
    pages = {
        'contact': client.get('/contacts/1'),
        'form': client.get('/contacts/1/edit'),
        'refused form': _post(client, '/contacts/1', **{**form, 'name': ''}),
        'list': client.get('/contacts'),
        'duplicates': client.get('/contacts/duplicates'),
        'merge': _post(client, '/contacts/merge', selected=['1', '2']),
        'search': client.get('/contacts', query_string={'q': bad + '2'}),
    }
    for name, resp in pages.items():
        page = resp.get_data(as_text=True)
        assert '<script>alert' not in page, name
        assert bad in html.unescape(page), name


# --- The form and the contact page ---------------------------------------------


def test_the_form_shows_every_value_and_saves_the_same(client, db):
    emails = [(EMAIL, 'work'), ('ann@example.org', 'My own')]
    phones = [(PHONE, 'homeFax'), (OTHER_PHONE, ''), ('+27 82 000 0003', 'mobile')]
    models.create_contact(db, 'individual', 'Ann', emails, phones)
    page = client.get('/contacts/1/edit').get_data(as_text=True)
    rows = {**_rows('email', ('ann@example.org', 'My own')),
            **_rows('phone', (OTHER_PHONE, ''), ('+27 82 000 0003', 'Mobile'))}
    for name, value in {'email': EMAIL, 'email_label': 'Work', 'phone': PHONE,
                        'phone_label': 'Home fax', **rows}.items():
        tag = page.split(f'name="{name}"', 1)[1].split('>', 1)[0]
        assert f'value="{html.escape(value)}"' in tag, name
    assert '<option value="Home fax">' in page
    _post(client, '/contacts/1', type='individual', name='Ann', email=EMAIL, email_label='WORK',
          phone=PHONE, phone_label='home FAX', **rows)
    assert (_emails(db), _phones(db)) == (emails, phones)


def test_a_removed_row_leaves_a_gap(client, db):
    _post(client, '/contacts', type='individual', name='Ann', phone=PHONE, phone_count='3',
          phone_value_2=OTHER_PHONE, phone_label_2='Work')
    assert _phones(db) == [(PHONE, ''), (OTHER_PHONE, 'work')]


@pytest.mark.parametrize('rows, message', [
    (_rows('phone', ('call me', '')), 'Invalid phone number: "call me".'),
    (_rows('email', ('nobody', '')), 'Invalid email address: "nobody".'),
    (_rows('phone', (OTHER_PHONE, 'L' * 51)),
     f'The label of "{OTHER_PHONE}" must be 50 characters or fewer.'),
    (_rows('phone', *((f'+27 82 000 {i:04}', '') for i in range(21))),
     'A contact can have at most 21 phones, and this one would have 22.'),
])
def test_a_refused_row_is_named_and_kept_on_the_form(client, db, rows, message):
    resp = _post(client, '/contacts', type='individual', name='Ann', phone=PHONE, **rows)
    page = html.unescape(resp.get_data(as_text=True))
    assert resp.status_code == 400
    assert message in page
    assert all(f'value="{value}"' in page for name, value in rows.items() if '_value_' in name)
    assert models.list_contacts(db)[1] == 0


def test_a_contact_past_the_limits_through_google_can_be_edited(client, db):
    held = [(PHONE, ''), ('*111#', 'L' * 60), *((f'+27 82 000 {i:04}', '') for i in range(23))]
    models.create_contact(db, 'individual', 'Ann')
    with db:
        models.write_values(db, 1, [], held)
    form = {'type': 'individual', 'name': 'Ann B', 'phone': PHONE}
    assert _post(client, '/contacts/1', **form, **_rows('phone', *held[1:])).status_code == 302
    assert _phones(db) == held
    new = _post(client, '/contacts/1', **form, **_rows('phone', *held[2:], ('+27 82 111 1111', '')))
    assert new.status_code == 400
    with pytest.raises(ValueError, match='at most 21 phones'):
        models.update_contact(db, 1, 'individual', 'Ann', [], [*held, ('+27 82 111 1111', '')])


def test_the_contact_page_links_every_value(client, db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, ''), ('a?b@example.com', 'homeFax')],
                          [(PHONE, 'mobile'), (OTHER_PHONE, 'Holiday')])
    page = client.get('/contacts/1').get_data(as_text=True)
    order = [page.index(text) for text in (
        f'<a href="mailto:{EMAIL}">{EMAIL}</a>',
        '<a href="mailto:a%3Fb@example.com">a?b@example.com</a> <small>Home fax</small>',
        f'<a href="tel:{PHONE}">{PHONE}</a> <small>Mobile</small>',
        f'<a href="tel:{OTHER_PHONE}">{OTHER_PHONE}</a> <small>Holiday</small>')]
    assert order == sorted(order)


@pytest.mark.parametrize('label', ['work', 'mobile'])
def test_a_form_opened_before_an_extra_changed_is_not_saved(client, db, label):
    """An extra and its label count as what the form showed (CL-0339)."""
    models.create_contact(db, 'individual', 'Ann', [], [(PHONE, ''), (OTHER_PHONE, 'work')])
    version = models.contact_version(db, [1])
    with db:
        models.write_values(db, 1, [], [(PHONE, ''), (OTHER_PHONE, label)])
    resp = _post(client, '/contacts/1', type='individual', name='Ann', phone=PHONE,
                 version=version, **_rows('phone', (OTHER_PHONE, 'work')))
    page = html.unescape(resp.get_data(as_text=True))
    assert (resp.status_code, f'Phone 2 is now: {OTHER_PHONE} (Mobile)' in page) == (
        (302, False) if label == 'work' else (400, True))


def test_store_label():
    assert [models.store_label(t) for t in ('Home Fax', 'homefax', ' MOBILE ', 'My\n Own\x00', '')
            ] == ['homeFax', 'homeFax', 'mobile', 'My Own', '']


# --- What Google holds ----------------------------------------------------------


def test_an_extra_keeps_its_google_mark_through_an_edit(db):
    models.create_contact(db, 'individual', 'Ann', [], [
        (PHONE, ''), (OTHER_PHONE, ''), ('+27 82 000 0003', '')])
    _link(db)
    db.execute('UPDATE contact_extras SET at_google = 1 WHERE position = 1')
    # The main number becomes an extra: it was at Google. The new one never was.
    models.update_contact(db, 1, 'individual', 'Ann', [], [
        ('+27 82 000 0004', ''), ('082 000 0002', 'work'), ('+27 82 000 0003', ''), (PHONE, ''),
        ('+27 82 000 0005', '')])
    assert _marks(db) == {'082 000 0002': 1, '+27 82 000 0003': 0, PHONE: 1, '+27 82 000 0005': 0}


def test_a_main_number_never_at_google_is_not_marked(db):
    models.create_contact(db, 'individual', 'Ann', [], [(PHONE, '')])
    models.update_contact(db, 1, 'individual', 'Ann', [], [(OTHER_PHONE, ''), (PHONE, '')])
    assert _marks(db) == {PHONE: 0}


def test_every_removed_value_of_a_linked_contact_is_recorded(db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, ''), ('b@example.com', '')], [
        (PHONE, ''), (OTHER_PHONE, ''), ('+27 82 000 0003', '')])
    _link(db)
    models.update_contact(db, 1, 'individual', 'Ann', [(EMAIL_AGAIN, '')], [
        ('+27 82 000 0003', ''), (PHONE_AGAIN, '')])
    assert sorted(models.get_replaced_values(db, 1)) == [
        ('email', 'b@example.com'), ('phone', OTHER_PHONE)]


# --- The Google sync ------------------------------------------------------------

THIRD_PHONE, UNSENT = '+27 82 000 0003', '+27 82 000 0004'


class _Google(_FakeService):
    """One contact at Google. Every pull lists it, and an update changes it."""

    def __init__(self, phones: list[dict], emails: list[dict] = ()):
        self.person = {
            'resourceName': 'people/ann', 'etag': 'e', 'names': [{'displayName': 'Ann'}],
            'phoneNumbers': phones, 'emailAddresses': list(emails)}
        super().__init__(get_responses={'people/ann': self.person})
        self.changed_seconds_ago(1_000_000)

    def changed_seconds_ago(self, seconds: int) -> None:
        when = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - seconds))
        self.person['metadata'] = {'sources': [{'type': 'CONTACT', 'updateTime': when}]}

    def list(self, **kwargs):
        self.pull_pages = [{'connections': [copy.deepcopy(self.person)], 'nextSyncToken': 'T'}]
        return super().list(**kwargs)

    def updateContact(self, resourceName=None, updatePersonFields=None, body=None):
        call = super().updateContact(resourceName, updatePersonFields, body)
        real = call._fn

        def run():
            self.person |= {name: body[name] for name in updatePersonFields.split(',')}
            return real()
        call._fn = run
        return call

    def phones(self) -> list[tuple[str, str]]:
        return [(p['value'], p.get('type', '')) for p in self.person['phoneNumbers']]


def _entries(*pairs: tuple[str, str]) -> list[dict]:
    return [{'value': value, 'type': label} for value, label in pairs]


@pytest.fixture()
def sync(app, db, monkeypatch):
    """Runs one sync two minutes after the last. An edit made since that one is a
    minute old, and one it dealt with is too old to be sent again."""
    def ago(seconds: int) -> str:
        return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - seconds))

    def run(google: _FakeService):
        db.execute("UPDATE contact_edits SET edited_at = ? WHERE edited_at > '2002'", [ago(60)])
        db.execute('INSERT INTO sync_state (id, last_synced_at) VALUES (1, :at) '
                   'ON CONFLICT(id) DO UPDATE SET last_synced_at = :at', {'at': ago(120)})
        db.commit()
        result = _run_sync(app, db, google, monkeypatch, stored_region(db))
        assert (result.error, result.skipped, result.not_imported) == (None, 0, 0)
        _assert_inv_1(db)
        db.execute("UPDATE contact_edits SET edited_at = '2001-01-01T00:00:00Z'")
        db.commit()
        return result
    return run


def _assert_settled(db, sync, google) -> None:
    """INV-5: a further sync sends nothing and changes nothing."""
    before = (len(google.updated), _phones(db), _emails(db))
    sync(google)
    assert (len(google.updated), _phones(db), _emails(db)) == before
    assert _pending(db) == {}


@pytest.mark.parametrize('here', [
    None, ([], []), ([(EMAIL, '')], [(PHONE, '')]), ([], [(OTHER_PHONE, ''), (PHONE, '')])])
def test_inv_1_pull(db, sync, here):
    google = _Google(_entries(('', 'home'), (PHONE_AGAIN, ''), (PHONE, 'work'), (OTHER_PHONE, '')),
                     _entries((' ', ''), (EMAIL_AGAIN, 'home'), (EMAIL, 'work')))
    if here is not None:
        models.create_contact(db, 'individual', 'Ann', *here)
        db.execute("UPDATE contacts SET google_id = 'people/ann'")
        db.execute('DELETE FROM contact_edits')
    sync(google)
    first, second = (PHONE, 'work'), (OTHER_PHONE, '')
    kept_main = here is not None and here[1][:1] == [(OTHER_PHONE, '')]
    assert _phones(db) == ([second, first] if kept_main else [first, second])
    assert _emails(db) == [(EMAIL_AGAIN, 'home')]
    assert db.execute('SELECT phone_key FROM contact_lookup').fetchone()[0] == models.value_key(
        'phone', _phones(db)[0][0], stored_region(db))


A, B, C = (PHONE, 'mobile'), (OTHER_PHONE, 'work'), (THIRD_PHONE, 'Holiday')


@pytest.mark.parametrize(('google_now', 'here'), [
    ([A, B, C], [A, B, C]),                         # added
    ([C, B, A], [A, B, C]),                         # added first, and moved
    ([A], [A]),                                     # removed
    ([B], [B]),                                     # the main one removed
    ([C, B], [C, B]),                               # and another put before the rest
    ([], []),
    ([(PHONE, 'home'), (OTHER_PHONE, '')], [(PHONE, 'home'), (OTHER_PHONE, '')]),   # relabelled
])
def test_inv_2_and_5_an_unedited_contact_follows_google(db, sync, google_now, here):
    google = _Google(_entries(A, B), _entries((EMAIL, 'home')))
    sync(google)
    assert (_phones(db), _emails(db)) == ([A, B], [(EMAIL, 'home')])
    google.person['phoneNumbers'] = _entries(*google_now)
    sync(google)
    assert _phones(db) == here
    assert _emails(db) == [(EMAIL, 'home')]
    assert set(_marks(db).values()) <= {1}
    _assert_settled(db, sync, google)
    assert google.updated == []


@pytest.mark.parametrize(('google_now', 'here'), [([A, C], [A, C]), ([], [])])
def test_inv_2_and_5_an_extra_google_never_had_is_kept_and_sent(db, sync, google_now, here):
    google = _Google(_entries(A, B))
    sync(google)
    with db:        # as migration 021 leaves one
        models.write_values(db, 1, [], [A, B, (UNSENT, '')])
    google.person['phoneNumbers'] = _entries(*google_now)
    sync(google)
    assert _phones(db) == [*here, (UNSENT, '')]
    assert list(_pending(db)) == [1] and google.updated == []
    sync(google)
    assert google.phones() == [*google_now, (UNSENT, '')]
    assert len(google.updated) == 1 and _pending(db) == {}
    assert set(_marks(db).values()) <= {1}
    _assert_settled(db, sync, google)
    google.person['phoneNumbers'] = _entries(A)     # it has been there, so now it was removed
    sync(google)
    assert _phones(db) == [A]


def test_inv_2_an_extra_added_here_survives_a_newer_change_at_google(db, sync):
    google = _Google(_entries(A, B))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann B', [], [A, B, (UNSENT, 'home')])
    google.person['phoneNumbers'] = _entries(A, C)
    google.changed_seconds_ago(30)
    assert sync(google).conflicts_google == 1
    assert models.get_contact(db, 1)['name'] == 'Ann'
    assert _phones(db) == [A, C, (UNSENT, 'home')]
    assert google.updated == [] and list(_pending(db)) == [1]
    sync(google)
    assert google.phones() == [A, C, (UNSENT, 'home')]
    _assert_settled(db, sync, google)


def test_an_extra_waits_when_google_gives_no_time(db, sync):
    google = _Google(_entries(A))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann', [], [A, (UNSENT, '')])
    del google.person['metadata']
    for _ in range(google_sync.NO_TIME_GIVE_UP):
        assert list(_pending(db)) in ([], [1])
        result = sync(google)
    assert result.no_time_google == ['Ann']
    assert _phones(db) == [A, (UNSENT, '')]
    assert _marks(db) == {UNSENT: 0} and _pending(db) == {}
    google.changed_seconds_ago(1000)
    sync(google)        # brings the contact in again
    sync(google)
    assert google.phones() == [A, (UNSENT, '')]


@pytest.mark.parametrize(('kept', 'google_now', 'after'), [
    # B removed here, C added at Google meanwhile.
    ([A], [A, B, C], [A, C]),
    ([A], [C, ('082 000 0002', 'work'), A], [C, A]),
    ([], [A, C, B], [C]),
    # Nothing removed here.
    ([A, B], [A, C], [A, C, B]),
    ([B, A], [A, B, C], [A, B, C]),
    # The same number twice at Google.
    ([A], [A, (PHONE_AGAIN, 'home'), B], [A, (PHONE_AGAIN, 'home')]),
])
def test_inv_3_and_5_only_what_was_removed_here_goes_at_google(
        db, sync, kept, google_now, after):
    google = _Google(_entries(A, B))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann', [], kept)
    google.person['phoneNumbers'] = _entries(*google_now)
    sync(google)
    assert google.phones() == after
    sync(google)
    assert sorted(_phones(db)) == sorted(v for v in after if v[0] != PHONE_AGAIN)
    _assert_settled(db, sync, google)
    assert len(google.updated) == 1


def test_inv_3_a_number_removed_and_typed_in_again_is_not_removed(db, sync):
    google = _Google(_entries(A, B))
    sync(google)
    for phones in ([B], [B, A]):
        models.update_contact(db, 1, 'individual', 'Ann', [], phones)
    google.person['phoneNumbers'] = twice = _entries(A, (PHONE_AGAIN, 'home'), B)
    sync(google)
    assert google.person['phoneNumbers'] == twice


@pytest.mark.parametrize(('now', 'sent'), [
    (EMAIL_AGAIN, None),        # the same email: nothing to send
    ('b@example.com', [{'value': 'b@example.com', 'type': 'work'}]),
    ('', []),
])
def test_inv_3_an_email_is_the_same_in_any_case(db, sync, now, sent):
    google = _Google([], _entries((EMAIL, 'work')))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann', [(now, 'work')])
    google.person['emailAddresses'] = _entries((EMAIL.upper(), 'work'))
    sync(google)
    assert google.updated[0][2].get('emailAddresses') == sent


def test_inv_4_an_entry_keeps_googles_other_keys_and_spelling(db, sync):
    extra = {'metadata': {'primary': True}, 'displayName': 'Ann at work'}
    google = _Google(
        [{'value': PHONE_AGAIN, 'type': 'home', **extra}, {'value': '082 000 0002', **extra},
         {'value': THIRD_PHONE, 'type': 'pager', **extra}],
        [{'value': EMAIL, 'type': 'home', **extra}])
    sync(google)
    models.update_contact(
        db, 1, 'individual', 'Ann', [('b@example.com', '')],
        [(UNSENT, 'Holiday'), (PHONE, 'work'), (THIRD_PHONE, ''), ('+27 82 000 0005', '')])
    sync(google)
    assert google.person['phoneNumbers'] == [
        {'value': PHONE_AGAIN, 'type': 'work', **extra},
        {'value': UNSENT, 'type': 'Holiday', **extra},      # an edited number
        {'value': THIRD_PHONE, 'type': 'pager', **extra},   # an empty label says nothing
        {'value': '+27 82 000 0005'}]
    assert google.person['emailAddresses'] == [
        {'value': 'b@example.com', 'type': 'home', **extra}]


def test_two_extensions_of_one_number_are_two_phones(db, sync):
    google = _Google(_entries(('+27 11 555 0001 ext. 12', 'work'), ('+27 11 555 0001 ext. 13', '')))
    sync(google)
    assert _phones(db) == [('+27 11 555 0001 ext. 12', 'work'), ('+27 11 555 0001 ext. 13', '')]
    models.update_contact(db, 1, 'individual', 'Ann', [], [
        ('+27 11 555 0001 ext. 34', 'work'), ('+27 11 555 0001 ext. 13', '')])
    sync(google)
    assert google.phones() == [('+27 11 555 0001 ext. 34', 'work'), ('+27 11 555 0001 ext. 13', '')]
    _assert_settled(db, sync, google)
    # Search and duplicates still go by the number alone.
    assert {r['match_key'] for r in models.get_extras(db, 1)} == {'+27115550001'}


@pytest.mark.parametrize('kept', [[A, B], [A]])
def test_googles_own_spelling_is_known_under_another_region(db, sync, kept):
    """Google holds a number without its country code, and the region changed since."""
    entries = _entries((PHONE_AGAIN, 'mobile'), ('082 000 0002', 'work'))
    google = _Google(entries)
    sync(google)
    assert _phones(db) == [A, B]
    assert update_settings(db, {'phone_region': 'US'}) == []
    models.update_contact(db, 1, 'individual', 'Ann', [], kept, 'new note')
    sync(google)
    assert google.person['phoneNumbers'] == entries[:len(kept)]


def test_an_edit_does_not_go_into_an_entry_of_the_profile(db, sync):
    """Google ignores a change to what comes from the person's own profile."""
    profile = {'value': EMAIL, 'metadata': {'source': {'type': 'PROFILE'}}}
    google = _Google([], [profile])
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann', [('b@example.com', '')])
    sync(google)
    assert {'value': 'b@example.com'} in google.person['emailAddresses']


def test_a_field_google_already_holds_is_not_written(db, sync):
    google = _Google([{'value': PHONE_AGAIN, 'type': 'mobile'}], _entries((EMAIL, '')))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann B', [(EMAIL, '')], [A])
    sync(google)
    assert [fields for _name, fields, _body in google.updated] == ['names']


def test_a_created_contact_sends_every_value_and_marks_it(db, sync):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, 'home')], [A, (OTHER_PHONE, '')])
    google = _FakeService()
    sync(google)
    assert google.created[0]['emailAddresses'] == _entries((EMAIL, 'home'))
    assert google.created[0]['phoneNumbers'] == [*_entries(A), {'value': OTHER_PHONE}]
    assert _marks(db) == {OTHER_PHONE: 1}


def test_an_extra_added_while_its_contact_is_sent_is_not_marked(db, sync):
    google = _Google(_entries(A))
    sync(google)
    models.update_contact(db, 1, 'individual', 'Ann', [], [A, B])
    send = google.updateContact

    def edit_meanwhile(*args, **kwargs):
        models.update_contact(db, 1, 'individual', 'Ann', [], [A, B, (UNSENT, '')])
        return send(*args, **kwargs)
    google.updateContact = edit_meanwhile
    sync(google)
    assert google.phones() == [A, B]
    assert _marks(db) == {OTHER_PHONE: 1, UNSENT: 0}


@pytest.mark.parametrize('edited', [False, True])
def test_a_lost_create_is_known_by_all_its_values_in_any_order(db, sync, app, monkeypatch, edited):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, '')], [A, B])
    lost = _LosesReplies()
    _run_sync(app, db, lost, monkeypatch, stored_region(db))
    google = _Google(lost.created[0]['phoneNumbers'][::-1], lost.created[0]['emailAddresses'])
    google.person['names'] = [{**lost.created[0]['names'][0], 'displayName': 'Ann'}]
    db.execute("UPDATE contact_edits SET edited_at = '2001-01-01T00:00:00Z'")
    if edited:
        models.update_contact(db, 1, 'individual', 'Ann B', [(EMAIL, '')], [A, B])
    db.execute("UPDATE creates_sent SET sent_at = '2020-01-01T00:00:00Z'")
    sync(google)
    assert google.created == [] and models.list_contacts(db)[1] == 1
    assert (models.get_contact(db, 1)['google_id'], _phones(db)) == ('people/ann', [A, B])
    assert _marks(db) == {OTHER_PHONE: 1}
    assert list(_pending(db)) == ([1] if edited else [])


def test_a_create_sent_before_the_upgrade_still_matches():
    """The old app saved the name, first email and first phone."""
    person = {'names': [{'unstructuredName': 'Ann'}], 'emailAddresses': [{'value': EMAIL}],
              'phoneNumbers': [{'value': PHONE, 'type': 'mobile'}]}
    assert google_sync._sent_identity(person) == f'["Ann", "{EMAIL}", "{PHONE}"]'


def test_inv_9_a_value_and_label_from_google_are_escaped(client, db, sync):
    bad = "<script>alert('x')</script>"
    sync(_Google(_entries(A, (bad, bad)), _entries((bad, bad))))
    assert (_phones(db), _emails(db)) == ([A, (bad, bad)], [(bad, bad)])
    for url in ('/contacts/1', '/contacts/1/edit', '/contacts'):
        page = client.get(url).get_data(as_text=True)
        assert '<script>alert' not in page and bad in html.unescape(page), url


# --- Search and duplicates ------------------------------------------------------


@pytest.mark.parametrize('typed', ['example.org', '000 0002', '082 0000 002'])
def test_search_finds_an_extra(db, typed):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, ''), ('ann@example.org', '')],
                          [(PHONE, ''), (OTHER_PHONE, '')])
    models.create_contact(db, 'individual', 'Ben', [('b@example.com', '')], [('+27 82 9', '')])
    assert [c['name'] for c in models.list_contacts(db, search=typed)[0]] == ['Ann']


def test_a_new_contact_is_warned_of_for_each_phone(db):
    models.create_contact(db, 'individual', 'Ann', [], [(PHONE, ''), (OTHER_PHONE, '')])
    assert models.find_duplicates(db, 'Ben', ['082 0000 002', PHONE_AGAIN, '123']) == [
        'Phone number 082 0000 002 already used by "Ann".',
        f'Phone number {PHONE_AGAIN} already used by "Ann".']
    assert models.find_duplicates(db, 'Ben', [OTHER_PHONE], exclude_id=1) == []


def test_the_duplicates_page_compares_extras(client, db):
    ann = models.create_contact(db, 'individual', 'Ann', [(EMAIL, ''), ('b@example.com', '')],
                                [(PHONE, ''), (OTHER_PHONE, '')])
    ben = models.create_contact(db, 'individual', 'Ben', [('B@example.com', '')],
                                [('+27 82 9', ''), ('0820000002', '')])
    cat = models.create_contact(db, 'individual', 'Cat', [], [('1', ''), (OTHER_PHONE, '')])
    groups = models.find_all_duplicates(db)
    assert {key: [[r['id'] for r in group] for group in found] for key, found in groups.items()} \
        == {'name': [], 'email': [[ann, ben]], 'phone': [[ann, ben, cat]]}
    page = client.get('/contacts/duplicates').get_data(as_text=True)
    assert f'<strong>{OTHER_PHONE}</strong>' in page     # the number they share, not Ann's main one
    assert f'<strong>{PHONE}</strong>' not in page


def test_a_new_phone_region_changes_the_keys_of_extras(db):
    models.create_contact(db, 'individual', 'Ann', [], [('1', ''), ('0412345678', '')])
    assert update_settings(db, {'phone_region': 'AU'}) == []
    assert models.get_extras(db, 1)[0]['match_key'] == '+61412345678'


# --- Import and export ----------------------------------------------------------


def _import(db, **fields):
    return models.import_contact(db, {'type': 'individual', 'name': 'Other', **fields})


def test_an_import_adds_what_a_contact_lacks_and_changes_nothing(db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, ''), ('b@example.com', 'home')],
                          [(PHONE, 'mobile'), (OTHER_PHONE, '')])
    got = _import(db, emails=[('B@example.com', 'work'), ('c@example.com', 'work')],
                  phones=[('+27 82 000 0003', ''), (PHONE_AGAIN, 'work'), ('082 000 0002', 'home')])
    assert got == (1, 'updated', 0)     # matched on the extra email
    assert _emails(db) == [(EMAIL, ''), ('b@example.com', 'home'), ('c@example.com', 'work')]
    assert _phones(db) == [(PHONE, 'mobile'), (OTHER_PHONE, 'home'), ('+27 82 000 0003', '')]


def test_an_import_that_adds_nothing_is_not_an_edit(db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, '')], [(PHONE, 'work'), ('1', '')])
    db.execute('DELETE FROM contact_edits')
    _import(db, emails=[(EMAIL, '')], phones=[('1', ''), (PHONE_AGAIN, 'home')])
    assert models.get_edited_at(db, 1) is None


@pytest.mark.parametrize('matched', [True, False])
def test_an_import_stops_at_the_limit(db, matched):
    numbers = [(f'+27 82 000 {i:04}', '') for i in range(25)]
    if matched:
        models.create_contact(db, 'individual', 'Ann', [(EMAIL, '')], numbers[:2])
    assert _import(db, emails=[(EMAIL, '')], phones=numbers)[2] == 4
    assert _phones(db) == numbers[:21]


def test_an_imported_label_is_cut_at_its_limit(client, db):
    card = f'BEGIN:VCARD\nFN:Ann\nitem1.TEL:{PHONE}\nitem1.X-ABLabel:{"L" * 60}\nEND:VCARD\n'
    page = _post(client, '/contacts/import', file=(io.BytesIO(card.encode()), 'c.vcf'))
    assert 'was cut to 50 characters' in page.get_data(as_text=True)
    assert _phones(db) == [(PHONE, 'L' * 50)]


def test_the_csv_export_has_a_column_for_each_extra(client, db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, 'work')], [
        (PHONE, ''), (OTHER_PHONE, 'home'), ('+27 82 000 0003', '')])
    models.create_contact(db, 'individual', 'Ben', [
        ('b@example.com', ''), ('=1+1@example.com', '')])
    rows = list(csv.reader(io.StringIO(client.get('/contacts/export').get_data(as_text=True))))
    assert rows[0][7:] == ['Tags', 'Email 2', 'Phone 2', 'Phone 3']
    assert [r[8:] for r in rows[1:]] == [
        ['', OTHER_PHONE, '+27 82 000 0003'], ["'=1+1@example.com", '', '']]
    only_ben = client.get('/contacts/export?q=Ben').get_data(as_text=True)
    assert next(csv.reader(io.StringIO(only_ben)))[7:] == ['Tags', 'Email 2']


# --- Merge ----------------------------------------------------------------------


def test_a_merge_keeps_every_value_with_its_label(client, db):
    models.create_contact(db, 'individual', 'Ann', [(EMAIL, 'home')], [
        (PHONE, 'work'), (OTHER_PHONE, 'mobile')])
    models.create_contact(db, 'individual', 'Ann', [], [
        ('+27 82 000 0003', 'Holiday'), (PHONE_AGAIN, 'main'), ('+27 82 000 0004', 'pager')])
    _post(client, '/contacts/merge/apply', survivor_id='1', loser_id=['2'], cf_count='0',
          field_type='individual', field_name='Ann', field_email=EMAIL,
          field_phone='+27 82 000 0003')
    assert _emails(db) == [(EMAIL, 'home')]
    assert _phones(db) == [('+27 82 000 0003', 'Holiday'), (PHONE, 'work'),
                           (OTHER_PHONE, 'mobile'), ('+27 82 000 0004', 'pager')]


def test_a_merge_past_the_limit_is_refused(client, db):
    for start in (0, 11):
        models.create_contact(db, 'individual', 'Ann', [], [
            (f'+27 82 000 {i:04}', '') for i in range(start, start + 11)])
    page = _post(client, '/contacts/merge/apply', follow=True, survivor_id='1', loser_id=['2'],
                 cf_count='0', field_type='individual', field_name='Ann',
                 field_phone='+27 82 000 0000').get_data(as_text=True)
    assert 'at most 21 phones, and this one would have 22' in page
    assert models.list_contacts(db)[1] == 2


# --- Speed (DESIGN.md §7.1) -----------------------------------------------------


def _best_ms(client, url: str) -> float:
    times = []
    for _ in range(3):
        start = time.perf_counter()
        assert client.get(url).status_code == 200
        times.append((time.perf_counter() - start) * 1000)
    return min(times)


def test_the_list_and_a_search_stay_fast_with_many_extras(client, db):
    with db:
        db.executemany(
            "INSERT INTO contacts (type, name, phone) VALUES ('individual', ?, ?)",
            [(f'Person {i:05}', f'+27 82 1{i:02}') for i in range(10_000)])
        # The first phone of each contact is its main one.
        db.executemany(
            'INSERT INTO contact_extras (contact_id, kind, position, value, match_key) '
            "VALUES (?, 'phone', ?, ?, ?)",
            [(i, p, f'+27 8{p} 2{i:06}', f'+278{p}2{i:06}')
             for i in range(1, 10_001) for p in (1, 2)])
    models.backfill_lookup(db)
    assert b'Person 09998' in client.get('/contacts?q=081+2009999').data
    assert _best_ms(client, '/contacts?per_page=100') < 100
    assert _best_ms(client, '/contacts?q=2009999') < 200
