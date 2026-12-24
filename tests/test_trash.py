"""The trash (CL-0300). Each test names the rule of docs/specs/CL-0300-trash.md it
holds."""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

import backup
import google_sync
import models
import photos
import routes.contacts as contacts_routes
from app import create_app
from db import get_db
from routes.sync import _summary_parts
from tests.test_backup import LONG_AGO, RED, _contact, _full_list, _image
from tests.test_deleted_on_google import _Service
from tests.test_two_way_sync import (
    _link,
    _make_dirty_edit,
    _person,
    _run_sync,
    _set_prev_sync,
)

FIELDS = [('birthday', '1980-02-01'), ('Nickname', 'Zed')]


def _trash(db) -> dict[int, str]:
    return {r['contact_id']: r['reason'] for r in db.execute('SELECT * FROM trash')}


def _names(db) -> list[str]:
    return [r['name'] for r in db.execute('SELECT name FROM contacts ORDER BY name')]


def _files(app) -> list[str]:
    return sorted(p.name for p in Path(app.config['PHOTOS_DIR']).iterdir())


def _restore(db, *ids):
    return models.restore_contacts(db, ids, lambda i, ext: True)


def _age(db, contact_id: int, ago: str) -> None:
    db.execute("UPDATE trash SET deleted_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?) "
               'WHERE contact_id = ?', [ago, contact_id])
    db.commit()


def _token(client) -> str:
    client.get('/contacts')
    with client.session_transaction() as session:
        return session['_csrf_token']


def _post(client, path: str, **data):
    return client.post(path, data={'_csrf_token': _token(client), **data}, follow_redirects=True)


def _tombstone(name: str) -> dict:
    return {'resourceName': name, 'metadata': {'deleted': True}}


class _Google(_Service):
    """A list of changes holding `people`, or the given pages."""

    def __init__(self, *people, pages=None, gone=()):
        super().__init__(gone=gone)
        self.pull_pages = pages or [{'connections': list(people), 'nextSyncToken': 'T'}]


def _token_set(db) -> None:
    """The next sync asks for changes, not a full list."""
    db.execute("UPDATE sync_state SET sync_token = 'OLD'")
    db.commit()


# --- Going in ------------------------------------------------------------------


@pytest.mark.parametrize('how', ['one', 'selected', 'merged', 'google'])
def test_each_path_moves_the_contact(app, db, client, monkeypatch, how):
    """INV-1 and INV-8: the row moves, and the photo files stay."""
    keep = _contact(app, db, 'Ann')
    gone = _contact(app, db, 'Bob', RED)
    files = _files(app)
    if how == 'one':
        _post(client, f'/contacts/{gone}/delete')
    elif how == 'selected':
        _post(client, '/contacts/bulk-delete', selected=[gone])
    elif how == 'merged':
        _post(client, '/contacts/merge/apply', survivor_id=keep, loser_id=[gone],
              field_name='Ann', field_type='individual', cf_count=0)
    else:
        _link(db, gone, 'people/bob')
        _make_dirty_edit(db, gone, '2019-01-01T00:00:00Z')     # so, not edited since
        _set_prev_sync(db, LONG_AGO)
        _token_set(db)
        assert _run_sync(app, db, _Google(_tombstone('people/bob')), monkeypatch).deleted == 1
    assert _names(db) == ['Ann']
    assert _trash(db) == {gone: {'one': 'deleted', 'selected': 'deleted'}.get(how, how)}
    assert _files(app) == files


def test_a_failed_delete_changes_nothing(app, db):
    """INV-1: the copy and the delete are one transaction."""
    cid = _contact(app, db, 'Ann')
    db.execute("CREATE TRIGGER stop BEFORE DELETE ON contacts BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(Exception, match='no'):
        models.delete_contact(db, cid)
    assert (_names(db), _trash(db)) == (['Ann'], {})


def test_a_trashed_contact_is_shown_nowhere(app, db, client, monkeypatch):
    """INV-2. Each place finds Zed before the delete, and not after."""
    monkeypatch.setattr(models, '_next_birthday', lambda month, day, today: today)
    cid = _contact(app, db, 'Zed Zulu', emails=[('zed@x.com', '')],
                   phones=[('+27 11 555 0001', '')], custom_fields=FIELDS, tags=['Zoo'])
    twin = _contact(app, db, 'Zed Zulu', emails=[('zed@x.com', '')])
    models.delete_contact(db, twin)     # so the scan below needs both of them

    def shown() -> dict[str, bool]:
        def page(path: str) -> bool:
            return b'Zed' in client.get(path).data
        return {
            'list': page('/contacts'),
            'search': page('/contacts?type=individual'),
            'export csv': page('/contacts/export'),
            'export vcard': page('/contacts/export/vcard'),
            'calendar': page('/contacts/birthdays.ics'),
            'birthdays': page('/contacts/birthdays'),
            'names': page(f'/contacts/names?selected={cid}'),
            'its page': client.get(f'/contacts/{cid}').status_code == 200,
            'letters': 'Z' in models.get_letter_counts(db),
            'tags': any(t['name'] == 'Zoo' for t in models.get_all_tags(db)),
            'warning': bool(models.find_duplicates(db, 'Zed Zulu')),
            'push': cid in models.get_local_only_ids(db),
        }

    before = shown()
    assert all(before.values()), before
    models.delete_contact(db, cid)
    after = shown()
    assert not any(after.values()), after


# --- Coming back ---------------------------------------------------------------


def _everything(app, db, cid: int) -> dict:
    tables = ('contact_favourites', 'contact_edits', 'contact_photos', 'contact_photo_sources',
              'contact_lookup')
    return {
        'contact': dict(db.execute('SELECT * FROM contacts WHERE id = ?', [cid]).fetchone()),
        'fields': [(r['field_name'], r['field_value']) for r in models.get_custom_fields(db, cid)],
        'tags': models.get_contact_tags(db, cid),
        'extras': [tuple(r)[2:] for r in models.get_extras(db, cid)],
        'files': _files(app),
        **{t: [r[1] for r in db.execute(f'SELECT * FROM {t} WHERE contact_id = ?', [cid])]
           for t in tables if t != 'contact_favourites'},
        'favourite': models.is_favourite(db, cid),
    }


def test_restore_brings_everything_back(app, db):
    """INV-3."""
    cid = _contact(app, db, 'Ann', RED, notes='Hi', custom_fields=FIELDS, tags=['Family', 'Zoo'],
                   emails=[('a@x.com', 'home'), ('b@x.com', 'work'), ('c@x.com', 'My own')],
                   phones=[('+27 11 555 0001', 'mobile'), ('+27 11 555 0002', 'homeFax'),
                           ('+27 11 555 0003', '')])
    db.execute("UPDATE contact_extras SET at_google = 1 WHERE position = 1")
    photos.avatar_filename(app.config, cid, 'png')      # makes the thumbnail
    models.set_favourite(db, cid, True)
    models.set_photo_source(db, cid, 'https://example.org/p')
    _make_dirty_edit(db, cid, LONG_AGO)
    _link(db, cid, 'people/ann')
    db.execute("UPDATE contacts SET created_at = ?, updated_at = ?", [LONG_AGO, LONG_AGO])
    db.commit()
    before = _everything(app, db, cid)
    assert [(kind, at_google) for kind, *_, at_google in before['extras']] == [
        ('email', 1), ('email', 0), ('phone', 1), ('phone', 0)]
    models.delete_contact(db, cid)
    assert models.get_all_tags(db) == []
    assert _restore(db, cid) == ([cid], [])
    assert _everything(app, db, cid) == before
    assert _trash(db) == {}


def test_the_trash_keeps_every_column_and_table(app, db):
    """INV-3. Fails when a migration adds something a restore would lose: keep it in
    models.trash_contacts and _insert_trashed, then name it here."""
    columns = {r['name'] for r in db.execute('PRAGMA table_info(contacts)')}
    assert columns == {'id', 'google_id', *models._TRASHED_COLUMNS}
    tables = {r['name'] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    linked = {t for t in tables
              if any(r['table'] == 'contacts' for r in db.execute(f'PRAGMA foreign_key_list({t})'))}
    assert linked == {
        'custom_fields', 'contact_photos', 'contact_edits', 'contact_favourites', 'contact_tags',
        'contact_lookup', 'contact_photo_sources', 'creates_sent', 'contact_extras',
        'sync_pending',     # not kept: a restore sets its own mark
        'replaced_values',  # not kept: a cleared phone Google still has comes back
    }


def test_a_missing_photo_file_does_not_stop_a_restore(app, db):
    cid = _contact(app, db, 'Ann', RED)
    models.delete_contact(db, cid)
    models.restore_contacts(db, [cid], lambda i, ext: False)
    assert _names(db) == ['Ann']
    assert models.get_contact_photo_ext(db, cid) is None


def test_one_that_google_brought_back_stays_in_the_trash(app, db, client):
    """INV-6."""
    ann, bob = _contact(app, db, 'Ann'), _contact(app, db, 'Bob')
    _link(db, ann, 'people/ann')
    models.delete_contacts(db, [ann, bob])
    _link(db, _contact(app, db, 'Ann'), 'people/ann')
    page = _post(client, '/contacts/trash/restore', selected=[ann, bob])
    assert b'Restored 1 contact.' in page.data
    assert b'Ann is already in your contacts, so it was not restored.' in page.data
    assert (_names(db), _trash(db)) == (['Ann', 'Bob'], {ann: 'deleted'})


# --- Restoring and Google ------------------------------------------------------


@pytest.mark.parametrize('case', [
    'never linked', 'still there', 'newer there', 'newer here', 'gone there', 'gone, listed',
    'answer lost',
])
def test_a_restored_contact_is_never_doubled(app, db, monkeypatch, case):
    """INV-4: two syncs later there is one here and one at Google."""
    cid = _contact(app, db, 'Ann Lee', emails=[('ann@x.com', '')], tags=['Family'])
    _set_prev_sync(db, '2020-01-01T00:00:00Z')
    _make_dirty_edit(db, cid, LONG_AGO)
    there = {**_person('people/ann', '2019-06-01T00:00:00Z'),
             'names': [{'unstructuredName': 'Ann Lee', 'displayName': 'Ann Lee'}],
             'emailAddresses': [{'value': 'ann@x.com'}]}
    if case == 'answer lost':
        models.record_creates_sent(db, {cid: google_sync.create_identity(db, cid)})
        db.execute('UPDATE creates_sent SET sent_at = ?', [LONG_AGO])
        db.commit()
    elif case != 'never linked':
        _link(db, cid, 'people/ann')
    if case == 'newer there':
        there['metadata']['sources'][0]['updateTime'] = '2021-01-01T00:00:00Z'
        there['emailAddresses'] = [{'value': 'new@x.com'}]
    elif case == 'newer here':
        _make_dirty_edit(db, cid, '2022-01-01T00:00:00Z')
        there['emailAddresses'] = [{'value': 'old@x.com'}]
    models.delete_contact(db, cid)
    _restore(db, cid)
    _token_set(db)

    created: list = []
    updated: list = []
    for number in (1, 2):
        if case.startswith('gone'):
            people = [_tombstone('people/ann')] if case == 'gone, listed' and number == 1 else []
            service = _Google(*people, gone=['people/ann'])
        elif case == 'never linked':
            service = _Google()
        else:
            service = _Google(*([there] if case == 'answer lost' else []))
            service.get_responses = {'people/ann': there}
        _run_sync(app, db, service, monkeypatch)
        created += service.created
        updated += service.updated

    row = db.execute('SELECT id, google_id, email FROM contacts').fetchall()
    assert [r['id'] for r in row] == [cid]
    assert models.get_contact_tags(db, cid) == ['Family']
    if case == 'never linked' or case.startswith('gone'):
        assert len(created) == 1
        assert row[0]['google_id'] == 'people/new1'
    else:
        assert created == []
        assert row[0]['google_id'] == 'people/ann'
    if case == 'newer there':
        assert row[0]['email'] == 'new@x.com'
    elif case == 'newer here':
        assert (row[0]['email'], len(updated)) == ('ann@x.com', 1)


def _restores_between_pages(app, cid: int, *pages) -> _Service:
    """A sync during which the user restores \`cid\`, after the first page."""
    class Service(_Google):
        def list(self, **kwargs):
            if kwargs.get('pageToken'):
                with app.app_context():
                    _restore(get_db(), cid)
            return super().list(**kwargs)
    first = {'connections': [], 'nextPageToken': 'NEXT'}
    return Service(pages=[first, *pages])


@pytest.mark.parametrize('listed', ['changed', 'deleted'])
def test_a_contact_restored_during_a_sync_keeps_its_values(app, db, monkeypatch, listed):
    """INV-4."""
    cid = _contact(app, db, 'Ann', emails=[('ann@x.com', '')])
    _link(db, cid, 'people/ann')
    _make_dirty_edit(db, cid, LONG_AGO)
    _set_prev_sync(db, LONG_AGO)
    _token_set(db)
    models.delete_contact(db, cid)
    person = (_tombstone('people/ann') if listed == 'deleted'
              else {**_person('people/ann', '2030-01-01T00:00:00Z', 'Changed')})
    service = _restores_between_pages(app, cid, {'connections': [person], 'nextSyncToken': 'T'})
    service.get_responses = {'people/ann': person}
    _run_sync(app, db, service, monkeypatch)
    row = models.get_contact(db, cid)
    assert (row['name'], row['email']) == ('Ann', 'ann@x.com')


def test_a_rename_during_a_sync_does_not_drop_a_restored_contact(app, db, monkeypatch):
    """INV-4: Google renames Ben to the name Ann holds, just after Ann came back."""
    ann, ben = _contact(app, db, 'Ann'), _contact(app, db, 'Ben')
    _link(db, ann, 'people/ann')
    _link(db, ben, 'people/ben')
    db.execute('DELETE FROM contact_edits')
    _set_prev_sync(db, LONG_AGO)
    _token_set(db)
    models.delete_contact(db, ann)
    person = _person('people/ann', '2019-01-01T00:00:00Z', 'Ben')
    person['metadata']['previousResourceNames'] = ['people/ben']
    service = _restores_between_pages(app, ann, {'connections': [person], 'nextSyncToken': 'T'})
    _run_sync(app, db, service, monkeypatch)
    assert models.get_contact(db, ann) is not None


# --- What a sync adds back -----------------------------------------------------


@pytest.mark.parametrize('case,back', [
    ('deleted', False), ('merged', False), ('google', True), ('renamed', False),
])
def test_what_a_sync_adds_back(app, db, monkeypatch, case, back):
    """INV-5."""
    ann, ben = _contact(app, db, 'Ann'), _contact(app, db, 'Ben')
    _link(db, ben, 'people/ben')
    _make_dirty_edit(db, ben, '2019-01-01T00:00:00Z')      # so, not edited since
    _set_prev_sync(db, LONG_AGO)
    _token_set(db)
    if case == 'merged':
        models.merge_contacts(db, ann, [ben], {'type': 'individual', 'name': 'Ann'})
    elif case == 'google':
        _run_sync(app, db, _Google(_tombstone('people/ben')), monkeypatch)
    else:
        models.delete_contact(db, ben)
    assert _trash(db) == {ben: 'deleted' if case == 'renamed' else case}
    person = _person('people/ben', '2030-01-01T00:00:00Z', 'Ben')
    if case == 'renamed':
        person = _person('people/new-name', '2030-01-01T00:00:00Z', 'Ben')
        person['metadata']['previousResourceNames'] = ['people/ben']
        _run_sync(app, db, _Google(person), monkeypatch)
        del person['metadata']['previousResourceNames']
    _run_sync(app, db, _Google(person), monkeypatch)
    assert ('Ben' in _names(db)) == back


def test_deleted_while_it_was_being_sent(app, db, monkeypatch):
    """INV-5: Google's answer to a create comes after the delete."""
    cid = _contact(app, db, 'Ann')
    _set_prev_sync(db, LONG_AGO)

    class Service(_Google):
        def createContact(self, body=None):
            with app.app_context():
                models.delete_contact(get_db(), cid)
            return super().createContact(body)
    _run_sync(app, db, Service(), monkeypatch)
    assert _trash(db) == {cid: 'deleted'}
    for _ in range(2):      # the first is the app's own write coming back (CL-0295)
        _run_sync(app, db, _Google(_person('people/new1', '2030-01-01T00:00:00Z', 'Ann')),
                  monkeypatch)
        assert _names(db) == []


@pytest.mark.parametrize('refused', [False, True])
def test_deleted_with_the_answer_lost(app, db, monkeypatch, refused):
    """INV-5: Google's copy is found by its values, unless Google refused to make one."""
    cid = _contact(app, db, 'Ann Lee', emails=[('ann@x.com', '')])
    models.record_creates_sent(db, {cid: google_sync.create_identity(db, cid)})
    db.commit()
    models.delete_contact(db, cid)
    if refused:
        models.forget_creates_sent(db, [cid])
        db.commit()
    copy = {**_person('people/ann', '2019-06-01T00:00:00Z'),
            'names': [{'unstructuredName': 'Ann Lee', 'displayName': 'Ann Lee'}],
            'emailAddresses': [{'value': 'ann@x.com'}]}
    _run_sync(app, db, _full_list(copy), monkeypatch)
    assert _names(db) == (['Ann Lee'] if refused else [])


def test_a_new_contact_is_not_linked_to_one_in_the_trash(app, db, monkeypatch):
    """Ann was deleted here, then typed in again and sent, and that answer was lost."""
    old = _contact(app, db, 'Ann Lee')
    _link(db, old, 'people/old')
    models.delete_contact(db, old)
    new = _contact(app, db, 'Ann Lee')
    models.record_creates_sent(db, {new: google_sync.create_identity(db, new)})
    db.commit()
    names = [{'unstructuredName': 'Ann Lee', 'displayName': 'Ann Lee'}]
    _run_sync(app, db, _full_list(
        {**_person('people/old', '2019-06-01T00:00:00Z'), 'names': names},
        {**_person('people/new', '2019-06-01T00:00:00Z'), 'names': names}), monkeypatch)
    assert [tuple(r) for r in db.execute('SELECT id, google_id FROM contacts')] == [
        (new, 'people/new')]


# --- The end of the 30 days ----------------------------------------------------


@pytest.mark.parametrize('when', ['start', 'page'])
def test_the_purge(app, db, client, when):
    """INV-7 and INV-8."""
    old, young = _contact(app, db, 'Old', RED), _contact(app, db, 'Young', RED)
    models.delete_contacts(db, [old, young])
    _age(db, old, '-30 days')
    _age(db, young, '-43199 minutes')
    if when == 'start':
        create_app(dict(app.config))
    else:
        page = client.get('/contacts/trash')
        assert b'Young' in page.data
        assert b'Old' not in page.data
    assert _trash(db) == {young: 'deleted'}
    assert _files(app) == [f'{young}.png', f'{young}_thumb.png']


@pytest.mark.parametrize('how', ['delete', 'empty'])
def test_deleting_for_good_removes_the_photo(app, db, client, how):
    """INV-8. A live contact with a photo is not touched."""
    ann, bob, cat = (_contact(app, db, name, RED) for name in ('Ann', 'Bob', 'Cat'))
    models.delete_contacts(db, [ann, bob])
    page = _post(client, f'/contacts/trash/{how}', selected=[ann, cat])
    left = {'delete': [bob, cat], 'empty': [cat]}[how]
    assert (b'Deleted 1 contact for good.' if how == 'delete'
            else b'Deleted 2 contacts for good.') in page.data
    assert _files(app) == sorted(f'{i}{end}.png' for i in left for end in ('', '_thumb'))
    assert _names(db) == ['Cat']


def test_a_late_upload_does_not_replace_a_trashed_photo(app, db, client, monkeypatch):
    """Spec §4.2: the contact is deleted as its edit form is saved."""
    cid = _contact(app, db, 'Ann', RED)
    stored = Path(app.config['PHOTOS_DIR'], f'{cid}.png').read_bytes()
    token = _token(client)
    real = contacts_routes.update_contact

    def update_then_delete(db, contact_id, *args):
        real(db, contact_id, *args)
        models.delete_contact(db, contact_id)
    monkeypatch.setattr(contacts_routes, 'update_contact', update_then_delete)
    client.post(f'/contacts/{cid}', content_type='multipart/form-data', data={
        '_csrf_token': token, 'name': 'Ann', 'type': 'individual',
        'photo': (io.BytesIO(_image('PNG', (0, 255, 0))), 'new.png')})
    assert Path(app.config['PHOTOS_DIR'], f'{cid}.png').read_bytes() == stored


# --- The page ------------------------------------------------------------------


@pytest.mark.parametrize('action', ['restore', 'delete', 'empty'])
def test_the_forms_need_the_token_and_post(app, db, client, action):
    """INV-9."""
    cid = _contact(app, db, 'Ann')
    models.delete_contact(db, cid)
    path = f'/contacts/trash/{action}'
    assert client.post(path, data={'selected': cid}).status_code == 403
    assert client.get(path).status_code in (404, 405)
    assert _trash(db) == {cid: 'deleted'}


def test_the_page_escapes_names_and_says_what_is_left(app, db, client):
    """INV-9."""
    cid = _contact(app, db, '<script>x</script>', emails=[('a@x.com', '')])
    models.delete_contact(db, cid)
    _age(db, cid, '-3 days')
    page = client.get('/contacts/trash').get_data(as_text=True)
    assert '<script>x' not in page
    assert '&lt;script&gt;x' in page
    assert 'You deleted it' in page
    assert re.search(r'data-label="Days left">27<', page)


def test_the_page_when_empty(client):
    assert b'The trash is empty.' in client.get('/contacts/trash').data


def test_a_restore_warns_of_a_twin(app, db, client):
    cid = _contact(app, db, 'Ann')
    models.delete_contact(db, cid)
    _contact(app, db, 'Ann')
    page = _post(client, '/contacts/trash/restore', selected=[cid])
    assert b'Some may now be here twice: see Duplicates.' in page.data


def test_the_sync_report():
    assert '2 moved to the trash (no longer on Google)' in _summary_parts(
        google_sync.SyncResult(deleted=2))


# --- Backups -------------------------------------------------------------------


def test_a_backup_holds_the_trash_and_its_photos(app, db):
    cid = _contact(app, db, 'Ann', RED)
    models.delete_contact(db, cid)
    backup.make_backup(app.config, app.extensions['backups'])
    name = backup.list_backups(app.config['BACKUPS_DIR'])[0].name
    models.delete_trashed(db, [cid])
    Path(app.config['PHOTOS_DIR'], f'{cid}.png').unlink()
    backup.restore(app.config, db, name)
    assert _trash(db) == {cid: 'deleted'}
    assert f'{cid}.png' in _files(app)


def test_restoring_a_backup_uses_the_links_of_the_trash(app, db):
    """Ann was sent to Google and then deleted, both since the backup. Bob was in the
    trash then, and has been restored and renamed at Google since."""
    ann, bob = _contact(app, db, 'Ann'), _contact(app, db, 'Bob')
    _link(db, bob, 'people/old')
    models.delete_contact(db, bob)
    backup.make_backup(app.config, app.extensions['backups'])
    name = backup.list_backups(app.config['BACKUPS_DIR'])[0].name
    _link(db, ann, 'people/ann')
    models.delete_contact(db, ann)
    _restore(db, bob)
    _link(db, bob, 'people/bob')
    backup.restore(app.config, db, name)
    assert models.get_contact(db, ann)['google_id'] == 'people/ann'
    assert [tuple(r) for r in db.execute('SELECT contact_id, google_id FROM trash')] == [
        (bob, 'people/bob')]


def test_data_of_an_older_version_still_restores(app, db):
    """Spec §4.1: a key a later version adds is missing from an older row."""
    cid = _contact(app, db, 'Ann')
    models.delete_contact(db, cid)
    db.execute('UPDATE trash SET data = ?', [json.dumps({'type': 'individual', 'name': 'Ann'})])
    db.commit()
    _restore(db, cid)
    row = models.get_contact(db, cid)
    assert row['name'] == 'Ann'
    assert row['created_at']
