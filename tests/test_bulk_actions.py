"""Acting on every ticked contact at once: tags, stars and the vCard of a
selection (CL-0303). Bulk delete is tested in test_routes.py."""

from __future__ import annotations

import re

import pytest

import models

TAG = '/contacts/bulk-tag'
STAR = '/contacts/bulk-favourite'
EXPORT = '/contacts/export/selected'


@pytest.fixture()
def post(client):
    """Post a bulk action with a valid token, and return the page it leads to."""
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        token = sess['_csrf_token']

    def run(url: str, ids: list[int], **fields: str):
        return client.post(url, data={
            '_csrf_token': token, 'selected': [str(i) for i in ids], **fields,
        }, follow_redirects=True)
    return run


@pytest.fixture()
def people(db) -> list[int]:
    return [models.create_contact(db, 'individual', name, tags=['old'])
            for name in ('Ann', 'Ben', 'Cal')]


def _tags(db, ids: list[int]) -> list[list[str]]:
    return [models.get_contact_tags(db, cid) for cid in ids]


class TestBulkTag:
    def test_add_keeps_the_tags_already_there(self, post, db, people):
        page = post(TAG, people[:2], tag_names='gym, OLD', tag_action='add')
        assert b'Tagged 2 contacts.' in page.data
        assert _tags(db, people) == [['gym', 'old'], ['gym', 'old'], ['old']]

    def test_remove_ignores_letter_case_and_drops_an_unused_tag(self, post, db, people):
        post(TAG, people, tag_names='Gym', tag_action='add')
        page = post(TAG, people[:2], tag_names='OLD', tag_action='remove')
        assert b'Untagged 2 contacts.' in page.data
        assert _tags(db, people) == [['Gym'], ['Gym'], ['Gym', 'old']]
        post(TAG, people, tag_names='old', tag_action='remove')
        assert [t['name'] for t in models.get_all_tags(db)] == ['Gym']
        assert db.execute('SELECT COUNT(*) FROM tags').fetchone()[0] == 1

    def test_removing_a_tag_nobody_has_says_so(self, post, db, people):
        page = post(TAG, people, tag_names='gym', tag_action='remove')
        assert b'None of the selected contacts had that tag.' in page.data

    def test_a_contact_never_passes_the_tag_limit(self, post, db, people, monkeypatch):
        monkeypatch.setattr(models, 'MAX_TAGS', 2)
        models.set_contact_tags(db, people[0], ['a', 'b'])
        db.commit()
        page = post(TAG, people[:2], tag_names='b, new', tag_action='add')
        assert _tags(db, people[:2]) == [['a', 'b'], ['b', 'old']]
        assert b'2 contacts could not take every tag' in page.data
        assert db.execute("SELECT 1 FROM tags WHERE name = 'new'").fetchone() is None

    def test_no_tag_typed(self, post, db, people):
        page = post(TAG, people, tag_names=' , ', tag_action='add')
        assert b'Type a tag first.' in page.data
        assert _tags(db, people) == [['old']] * 3

    def test_tagging_is_not_an_edit_to_send_to_google(self, post, db, people):
        """Tags stay on this computer, as stars do."""
        db.execute('DELETE FROM contact_edits')
        db.commit()
        post(TAG, people, tag_names='gym', tag_action='add')
        assert db.execute('SELECT COUNT(*) FROM contact_edits').fetchone()[0] == 0


class TestBulkFavourite:
    def test_star_then_unstar(self, post, db, people):
        def starred() -> list[bool]:
            return [models.is_favourite(db, cid) for cid in people]

        post(STAR, people[:1], favourite='1')
        page = post(STAR, people[:2], favourite='1')
        assert b'Starred 2 contacts.' in page.data
        assert starred() == [True, True, False]
        page = post(STAR, people[1:], favourite='0')
        assert b'Unstarred 2 contacts.' in page.data
        assert starred() == [True, False, False]


class TestExportSelected:
    def test_holds_only_the_ticked_contacts_with_their_fields(self, post, db, people):
        dee = models.create_contact(db, 'individual', 'Dee', custom_fields=[('Nickname', 'D')])
        resp = post(EXPORT, [people[1], dee, 999])
        assert resp.mimetype == 'text/vcard'
        assert 'filename=contacts.vcf' in resp.headers['Content-Disposition']
        body = resp.get_data(as_text=True)
        assert re.findall(r'FN:(.*)\r', body) == ['Ben', 'Dee']
        assert 'X-LABEL=Nickname:D' in body


@pytest.mark.parametrize(('url', 'fields'), [
    (TAG, {'tag_names': 'gym', 'tag_action': 'add'}), (STAR, {'favourite': '1'}), (EXPORT, {}),
])
class TestEveryAction:
    def test_nothing_ticked(self, post, url, fields):
        assert b'No contacts selected.' in post(url, [], **fields).data

    def test_over_the_limit_changes_nothing(self, post, db, people, monkeypatch, url, fields):
        monkeypatch.setattr(models, 'MAX_BULK_CONTACTS', 2)
        page = post(url, people, **fields)
        assert b'Too many contacts selected. At most 2 contacts at once.' in page.data
        assert _tags(db, people) == [['old']] * 3
        assert not any(models.is_favourite(db, cid) for cid in people)

    def test_returns_to_the_list_it_came_from_and_nowhere_else(self, post, url, fields):
        assert post(url, [], ref='/contacts?q=A', **fields).request.full_path == '/contacts?q=A'
        assert post(url, [], ref='//evil.example', **fields).request.path == '/contacts'

    def test_needs_a_token_and_a_post(self, client, url, fields):
        assert client.post(url, data=fields).status_code == 403
        assert client.get(url).status_code in (404, 405)
