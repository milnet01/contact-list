"""Contacts deleted on Google go here too, even when Google's change list never
mentions the deletion (CL-0320)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import google_sync
import models
from db import get_db
from tests.test_two_way_sync import (
    _FakeService,
    _link,
    _make_dirty_edit,
    _person,
    _run_sync,
)

ROOT = Path(__file__).resolve().parent.parent
LONG_AGO = '2020-01-01T00:00:00Z'


class _NotFound(Exception):
    status_code = 404


class _Service(_FakeService):
    """Google with some contacts gone, and some it cannot answer for."""

    def __init__(self, listed=(), gone=(), broken=(), **kwargs):
        super().__init__(pull_pages=[{
            'connections': [_person(rn, None, rn) for rn in listed],
            'nextSyncToken': 'NEW'}], **kwargs)
        self.gone, self.broken = gone, broken
        self.asked: list[dict] = []

    def list(self, **kwargs):
        self.asked.append(kwargs)
        return super().list(**kwargs)

    def get(self, resourceName=None, personFields=None):
        if resourceName in self.gone:
            raise _NotFound
        if resourceName in self.broken:
            raise OSError('network')
        return super().get(resourceName, personFields)


def _linked(db, *names, seen=True) -> None:
    """Linked contacts, listed by this Google account before unless told not."""
    for name in names:
        _link(db, models.create_contact(db, 'individual', name), f'people/{name}')
    if seen:
        models.record_google_seen(db, [f'people/{name}' for name in names])
        db.commit()


def _state(db, token, last_synced=LONG_AGO) -> None:
    db.execute('INSERT INTO sync_state (id, sync_token, last_synced_at) VALUES (1, ?, ?)',
               [token, last_synced])
    # Not edited since that sync.
    db.execute("UPDATE contact_edits SET edited_at = '2019-01-01T00:00:00Z'")
    db.commit()


def _echo(db, name) -> None:
    models.record_push_echo(db, f'people/{name}')
    db.commit()


def _names(db) -> list[str]:
    return [r['name'] for r in db.execute('SELECT name FROM contacts ORDER BY name')]


def _echoes(db) -> set[str]:
    return set(models.get_push_echoes(db))


class TestAFullList:
    """A full list holds live contacts only, so a deletion shows as an absence."""

    def test_a_contact_google_no_longer_has_is_deleted(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        result = _run_sync(app, db, _Service(['people/ann'], gone=['people/lee']), monkeypatch)
        assert _names(db) == ['people/ann']
        assert result.error is None and result.deleted == 1

    def test_absence_alone_deletes_nothing(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        service = _Service(['people/ann'])
        result = _run_sync(app, db, service, monkeypatch)
        assert service.got == ['people/lee']
        assert _names(db) == ['lee', 'people/ann']
        assert result.error is None and result.deleted == 0

    def test_a_contact_google_could_not_answer_for_is_asked_about_again(
            self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        service = _Service(['people/ann'], broken=['people/lee'])
        result = _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['lee', 'people/ann']
        assert result.error is None and result.deleted == 0
        db.execute('UPDATE sync_state SET last_synced_at = ?', [LONG_AGO])
        db.commit()
        # Now a list of changes, which does not mention lee.
        result = _run_sync(app, db, _Service(gone=['people/lee']), monkeypatch)
        assert _names(db) == ['people/ann'] and result.deleted == 1

    def test_another_accounts_contacts_are_never_looked_for(self, app, db, monkeypatch):
        """ann is in the account connected now; lee came from an earlier one."""
        _linked(db, 'ann')
        _linked(db, 'lee', seen=False)
        _state(db, None)
        service = _Service(['people/ann'], gone=['people/lee'])
        _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['lee', 'people/ann']

    def test_a_listed_contact_can_be_missed_later(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee', seen=False)
        _state(db, None)
        _run_sync(app, db, _Service(['people/ann', 'people/lee']), monkeypatch)
        db.execute('UPDATE sync_state SET sync_token = NULL, last_synced_at = ?', [LONG_AGO])
        db.commit()
        _run_sync(app, db, _Service(['people/ann'], gone=['people/lee']), monkeypatch)
        assert _names(db) == ['people/ann']

    def test_a_renamed_contact_counts_as_listed(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        service = _Service(['people/ann'], gone=['people/lee'])
        service.pull_pages[0]['connections'][0]['metadata'] = {
            'previousResourceNames': ['people/lee']}
        _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['lee', 'people/ann']

    def test_an_edit_saved_during_the_sync_is_kept(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        lee = db.execute("SELECT id FROM contacts WHERE name = 'lee'").fetchone()['id']

        class _EditedMeanwhile(_Service):
            def list(self, **kwargs):
                models.update_contact(db, lee, 'individual', 'lee edited')
                return super().list(**kwargs)

        service = _EditedMeanwhile(['people/ann'], gone=['people/lee'])
        result = _run_sync(app, db, service, monkeypatch)
        row = models.get_contact(db, lee)
        assert row is not None, 'the edit was lost'
        assert (row['name'], row['google_id'], result.deleted) == ('lee edited', None, 0)

    def test_a_list_with_none_of_our_contacts_deletes_nothing(self, app, db, monkeypatch):
        """Another Google account's list: every contact here would be missing."""
        _linked(db, 'ann', 'lee')
        _echo(db, 'lee')
        _state(db, None)
        service = _Service(['people/stranger'], gone=['people/ann', 'people/lee'])
        result = _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['ann', 'lee', 'people/stranger']
        assert result.deleted == 0

    def test_an_edited_contact_is_kept_and_created_again(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, None)
        lee = db.execute("SELECT id FROM contacts WHERE name = 'lee'").fetchone()['id']
        _make_dirty_edit(db, lee)
        service = _Service(['people/ann'], gone=['people/lee'])
        result = _run_sync(app, db, service, monkeypatch)
        assert (result.created, result.deleted, result.skipped) == (1, 0, 0)
        assert models.get_contact(db, lee)['google_id'] == 'people/new1'


class TestAListOfChanges:
    def test_a_new_contact_deleted_before_google_lists_it(self, app, db, monkeypatch):
        """Google never lists a contact both added and deleted between two syncs."""
        _linked(db, 'ann', 'lee')
        _echo(db, 'lee')
        _state(db, 'OLD')
        result = _run_sync(app, db, _Service(gone=['people/lee']), monkeypatch)
        assert _names(db) == ['ann']
        assert result.deleted == 1
        assert _echoes(db) == set()

    def test_only_contacts_we_expected_back_are_asked_about(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _echo(db, 'lee')
        _state(db, 'OLD')
        service = _Service()
        _run_sync(app, db, service, monkeypatch)
        assert service.got == ['people/lee']
        assert _names(db) == ['ann', 'lee']
        assert _echoes(db) == {'people/lee'}, 'still expected back'

    @pytest.mark.parametrize('token', ['OLD', None])
    def test_a_contact_just_sent_is_left_alone(self, app, db, monkeypatch, token):
        """Google can take minutes to show a new contact everywhere."""
        _linked(db, 'ann', 'lee')
        _echo(db, 'lee')
        now = db.execute("SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now')").fetchone()[0]
        _state(db, token, now)
        service = _Service(['people/ann'], gone=['people/lee'])
        _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['lee', 'people/ann']
        assert _echoes(db) == {'people/lee'}

    def test_a_listed_deletion_is_counted(self, app, db, monkeypatch):
        _linked(db, 'ann', 'lee')
        _state(db, 'OLD')
        service = _Service()
        service.pull_pages = [{'connections': [
            {'resourceName': 'people/lee', 'metadata': {'deleted': True}}]}]
        result = _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['ann'] and result.deleted == 1

    @pytest.mark.parametrize('listed_as', [{'deleted': True}, {}], ids=['deleted', 'changed'])
    def test_an_edit_saved_during_the_sync_is_kept(
            self, app, db, monkeypatch, listed_as):
        """CL-0322: whatever Google's list says about that contact."""
        _linked(db, 'ann', 'lee')
        _state(db, 'OLD')
        lee = db.execute("SELECT id FROM contacts WHERE name = 'lee'").fetchone()['id']

        class _EditedMeanwhile(_Service):
            def list(self, **kwargs):
                models.update_contact(db, lee, 'individual', 'lee edited')
                return super().list(**kwargs)

        service = _EditedMeanwhile(['people/lee'])
        service.pull_pages[0]['connections'][0]['metadata'] = listed_as
        result = _run_sync(app, db, service, monkeypatch)
        row = models.get_contact(db, lee)
        assert row is not None, 'the contact was deleted, and the edit with it'
        assert (row['name'], result.deleted) == ('lee edited', 0)
        assert row['google_id'] == (None if listed_as else 'people/lee')
        # The next sync sends the edit to Google.
        service = _Service(get_responses={'people/lee': {
            'resourceName': 'people/lee', 'etag': 'e', 'metadata': {'sources': [
                {'type': 'CONTACT', 'updateTime': '2020-06-01T00:00:00Z'}]}}})
        result = _run_sync(app, db, service, monkeypatch)
        assert (result.created, result.updated) == ((1, 0) if listed_as else (0, 1))


def test_a_mid_sync_edit_is_compared_with_googles_from_the_syncs_start(
        app, db, monkeypatch):
    """CL-0322: Google's change can be the newer one, made later in that sync."""
    _linked(db, 'lee')
    _state(db, 'OLD')
    lee = db.execute('SELECT id FROM contacts').fetchone()['id']

    class _EditedMeanwhile(_Service):
        def list(self, **kwargs):
            models.update_contact(db, lee, 'individual', 'lee edited')
            time.sleep(1.1)     # the sync ends in a later second
            return super().list(**kwargs)

    _run_sync(app, db, _EditedMeanwhile(['people/lee']), monkeypatch)
    since = db.execute('SELECT since FROM sync_pending').fetchone()[0]
    assert since < db.execute('SELECT last_synced_at FROM sync_state').fetchone()[0]


class TestAContactGoogleRenamed:
    """CL-0323: Google can change a contact's resourceName. The contact here
    keeps its row, so its tags and favourite mark stay."""

    def _renamed(self, db, monkeypatch, token) -> tuple[_Service, int]:
        """lee is people/lee2 at Google now. Only a list of changes says so; a
        full list does not, but a read of the old name answers with the new one."""
        _linked(db, 'ann', 'lee')
        _state(db, token)
        lee = db.execute("SELECT id FROM contacts WHERE name = 'lee'").fetchone()['id']
        service = _Service(['people/ann', 'people/lee2'], get_responses={
            'people/lee': _person('people/lee2', None, 'Lee')})
        if token:
            service.pull_pages[0]['connections'][1]['metadata'] = {
                'previousResourceNames': ['people/lee']}
        return service, lee

    @pytest.mark.parametrize('token', ['OLD', None], ids=['changes', 'full list'])
    def test_it_is_followed_not_added_again(self, app, db, monkeypatch, token):
        service, lee = self._renamed(db, monkeypatch, token)
        models.set_favourite(db, lee, True)
        result = _run_sync(app, db, service, monkeypatch)
        links = {r['id']: r['google_id'] for r in db.execute('SELECT id, google_id FROM contacts')}
        assert links[lee] == 'people/lee2'
        assert len(links) == 2, 'added twice'
        assert db.execute('SELECT 1 FROM contact_favourites WHERE contact_id = ?', [lee]).fetchone()
        assert models.get_contact(db, lee)['name'] != 'lee', "Google's copy was not read"
        assert result.error is None and result.deleted == 0

    @pytest.mark.parametrize('token', ['OLD', None], ids=['changes', 'full list'])
    def test_an_edit_here_is_kept_for_the_next_sync(self, app, db, monkeypatch, token):
        service, lee = self._renamed(db, monkeypatch, token)
        models.update_contact(db, lee, 'individual', 'lee edited')
        db.execute("UPDATE contact_edits SET edited_at = '2021-01-01T00:00:00Z' "
                   'WHERE contact_id = ?', [lee])
        db.commit()
        _run_sync(app, db, service, monkeypatch)
        row = models.get_contact(db, lee)
        assert (row['name'], row['google_id']) == ('lee edited', 'people/lee2')
        assert service.updated == []
        # Nothing was edited after 2099, so only the contact left pending is listed.
        pending = models.get_dirty_linked(db, '2099-01-01T00:00:00Z')
        assert [(r['id'], r['since']) for r in pending] == [(lee, LONG_AGO)]

    @pytest.mark.parametrize('token', ['OLD', None], ids=['changes', 'full list'])
    def test_nothing_moves_when_both_names_are_already_here(
            self, app, db, monkeypatch, token):
        service, lee = self._renamed(db, monkeypatch, token)
        _linked(db, 'lee2')
        _run_sync(app, db, service, monkeypatch)
        assert models.get_contact(db, lee)['google_id'] == 'people/lee'
        assert db.execute('SELECT COUNT(*) FROM contacts').fetchone()[0] == 3

    def test_an_edit_waits_when_only_the_push_sees_the_new_name(self, app, db, monkeypatch):
        """CL-0349: Google's copy used to be stored as a second contact."""
        _service, lee = self._renamed(db, monkeypatch, 'OLD')
        _make_dirty_edit(db, lee, '2021-01-01T00:00:00Z')
        service = _Service([], get_responses={
            'people/lee': _person('people/lee2', '2022-01-01T00:00:00Z', 'Lee')})
        result = _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['ann', 'lee'] and result.skipped == 1
        assert [r['contact_id'] for r in db.execute('SELECT contact_id FROM sync_pending')] == [lee]

    def test_one_deleted_here_is_not_added_under_its_new_name(self, app, db, monkeypatch):
        service, lee = self._renamed(db, monkeypatch, 'OLD')
        _echo(db, 'lee')
        models.delete_contact(db, lee)
        _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['people/ann']

    @pytest.mark.parametrize('token', ['OLD', None], ids=['changes', 'full list'])
    def test_two_merged_at_google_both_stay(self, app, db, monkeypatch, token):
        """One of them takes the new name; the other's tags must not go."""
        service, lee = self._renamed(db, monkeypatch, token)
        _linked(db, 'moe')
        service.get_responses['people/moe'] = _person('people/lee2', None, 'Lee')
        if token:
            service.pull_pages[0]['connections'][1]['metadata'] = {
                'previousResourceNames': ['people/lee', 'people/moe']}
        _run_sync(app, db, service, monkeypatch)
        links = {r['google_id'] for r in db.execute('SELECT google_id FROM contacts')}
        assert models.get_contact(db, lee) is not None
        assert links == {'people/ann', 'people/lee2', 'people/moe'}

    def test_an_old_name_deleted_on_an_earlier_page_is_added_again(
            self, app, db, monkeypatch):
        service, _lee = self._renamed(db, monkeypatch, 'OLD')
        service.pull_pages.insert(0, {'nextPageToken': 'P2', 'connections': [
            {'resourceName': 'people/lee', 'metadata': {'deleted': True}}]})
        _run_sync(app, db, service, monkeypatch)
        assert 'people/lee2' in _names(db)

    def test_an_edit_to_the_old_copy_does_not_hold_back_the_new_one(
            self, app, db, monkeypatch):
        service, lee = self._renamed(db, monkeypatch, 'OLD')
        _linked(db, 'lee2')
        db.execute("UPDATE contact_edits SET edited_at = '2019-01-01T00:00:00Z'")
        _make_dirty_edit(db, lee)
        _run_sync(app, db, service, monkeypatch)
        assert 'people/lee2' in _names(db), "Google's change was dropped"

    def test_an_added_copy_edited_meanwhile_is_kept(self, app, db, monkeypatch):
        service, _lee = self._renamed(db, monkeypatch, None)

        def edit_it(config, db, contact_id, person):
            if person['resourceName'] == 'people/lee2':
                models.update_contact(db, contact_id, 'individual', 'typed just now')
        monkeypatch.setattr(google_sync, '_store_person_photo', edit_it)
        _run_sync(app, db, service, monkeypatch)
        assert 'typed just now' in _names(db)

    def test_a_contact_added_and_renamed_in_one_sync(self, app, db, monkeypatch):
        service, _lee = self._renamed(db, monkeypatch, 'OLD')
        service.pull_pages[0]['connections'][1]['metadata'] = {
            'previousResourceNames': ['people/new']}
        service.pull_pages.insert(0, {'nextPageToken': 'P2', 'connections': [
            _person('people/new', None, 'New')]})
        _run_sync(app, db, service, monkeypatch)
        assert _names(db) == ['lee', 'people/ann', 'people/lee2']

    def test_the_second_copy_leaves_no_photo_file(self, app, db, monkeypatch):
        service, _lee = self._renamed(db, monkeypatch, None)

        def store(config, db, contact_id, person):
            if person['resourceName'] == 'people/lee2':
                models.set_contact_photo(db, contact_id, 'png')
                db.commit()
                (Path(config['PHOTOS_DIR']) / f'{contact_id}.png').write_bytes(b'x')
        monkeypatch.setattr(google_sync, '_store_person_photo', store)
        _run_sync(app, db, service, monkeypatch)
        assert list(Path(app.config['PHOTOS_DIR']).glob('*.png')) == []


@pytest.mark.parametrize('how', ['listed as deleted', 'missing'])
def test_the_photo_goes_to_the_trash_too(app, db, monkeypatch, how):
    """Photos spec INV-7: the file stays, since a restore needs it."""
    _linked(db, 'ann', 'lee')
    _state(db, None)
    kept, lost = (r['id'] for r in db.execute('SELECT id FROM contacts ORDER BY name'))
    folder = Path(app.config['PHOTOS_DIR'])
    for cid in (kept, lost):
        db.execute("INSERT INTO contact_photos (contact_id, ext) VALUES (?, 'png')", [cid])
        (folder / f'{cid}.png').write_bytes(b'x')
    db.commit()
    service = _Service(['people/ann'], gone=['people/lee'])
    if how == 'listed as deleted':
        service.pull_pages[0]['connections'].append(
            {'resourceName': 'people/lee', 'metadata': {'deleted': True}})
    _run_sync(app, db, service, monkeypatch)
    assert sorted(p.name for p in folder.glob('*.png')) == [f'{kept}.png', f'{lost}.png']
    assert [tuple(r) for r in db.execute('SELECT contact_id, photo_ext FROM trash')] == [
        (lost, 'png')]


def test_the_pull_asks_for_the_field_that_marks_a_deletion(app, db, monkeypatch):
    service = _Service()
    _run_sync(app, db, service, monkeypatch)
    assert 'metadata' in service.asked[0]['personFields'].split(',')


def test_connecting_forgets_what_the_last_account_listed(client, app, monkeypatch):
    monkeypatch.setattr(google_sync, 'has_credentials', lambda config: True)
    monkeypatch.setattr('routes.sync._auth_command', lambda frozen: ['true'])
    with app.app_context():
        db = get_db()
        _linked(db, 'lee')
        _echo(db, 'lee')
        _state(db, 'OLD')
    client.get('/contacts/new')
    with client.session_transaction() as s:
        token = s['_csrf_token']

    def held() -> tuple:
        with app.app_context():
            db = get_db()
            state = db.execute('SELECT sync_token, last_synced_at FROM sync_state').fetchone()
            return (len(models.get_google_seen(db)), len(_echoes(db)), *state)

    before = held()
    lock = threading.Lock()
    lock.acquire()
    with monkeypatch.context() as patched:      # a sync is running (CL-0338)
        patched.setattr(google_sync, '_sync_lock', lock)
        page = client.post('/sync/authorize', data={'_csrf_token': token},
                           follow_redirects=True).get_data(as_text=True)
    assert google_sync.SYNC_RUNNING_MESSAGE in page
    assert held() == before
    client.post('/sync/authorize', data={'_csrf_token': token})
    assert held() == (0, 0, None, LONG_AGO)


def test_updating_the_app_asks_for_one_full_list(db):
    """Google wants a token used with the fields it was issued for."""
    _state(db, 'OLD')
    db.executescript((ROOT / 'migrations' / '016_google_seen.sql').read_text())
    row = db.execute('SELECT sync_token, last_synced_at FROM sync_state').fetchone()
    assert tuple(row) == (None, LONG_AGO)
