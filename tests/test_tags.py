"""Tests for contact tags / labels (CL-0037).

Covers the invariants in docs/specs/2026-07-03-tags-labels-design.md §10:
normalization (INV-1), case-insensitive uniqueness (INV-2), orphan GC across
all delete paths (INV-3/4), transaction composition (INV-5), the AND filter with
no fan-out (INV-6), filter-view treatment (INV-7), and merge tag-union (INV-8).
"""
from __future__ import annotations

import csv
import html
import io
import re
from urllib.parse import parse_qs, urlparse

import pytest

import models
from app import create_app
from db import get_db


def _get_csrf(client) -> str:
    client.get('/contacts/new')
    with client.session_transaction() as sess:
        return sess.get('_csrf_token', '')


# --- Schema / migration ------------------------------------------------------

class TestSchema:
    def test_tables_and_index_exist(self, db):
        names = {
            r['name']
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')"
            )
        }
        assert {'tags', 'contact_tags', 'idx_contact_tags_tag'} <= names

    def test_migration_idempotent(self, app):
        # A second init_db run must not error (CREATE ... IF NOT EXISTS).
        with app.app_context():
            from db import init_db
            init_db()
            db = get_db()
            assert db.execute('SELECT COUNT(*) FROM tags').fetchone()[0] == 0


# --- Normalization (INV-1) ---------------------------------------------------

class TestNormalizeTags:
    def test_split_strip_collapse(self):
        assert models._normalize_tags('  close  friends , work ') == [
            'close friends', 'work'
        ]

    def test_drop_empty_pieces(self):
        assert models._normalize_tags('a,,b, ,c') == ['a', 'b', 'c']

    def test_truncate_over_length(self):
        long = 'x' * 80
        assert models._normalize_tags(long) == ['x' * models.MAX_TAG_LEN]

    def test_count_cap(self):
        raw = ','.join(f'tag{i}' for i in range(60))
        out = models._normalize_tags(raw)
        assert len(out) == models.MAX_TAGS
        assert out[0] == 'tag0'

    def test_case_insensitive_dedup_first_casing_wins(self):
        assert models._normalize_tags('Work, work, WORK') == ['Work']

    def test_blank_field(self):
        assert models._normalize_tags('') == []
        assert models._normalize_tags('  ,  ,') == []


# --- set/get helpers (INV-2, INV-3) ------------------------------------------

class TestSetContactTags:
    def test_create_and_read_back(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', tags=['work', 'gym'])
        assert models.get_contact_tags(db, cid) == ['gym', 'work']  # NOCASE order

    def test_replace_gcs_orphan(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', tags=['solo'])
        assert any(t['name'] == 'solo' for t in models.get_all_tags(db))
        models.set_contact_tags(db, cid, ['other'])
        db.commit()
        names = {t['name'] for t in models.get_all_tags(db)}
        assert names == {'other'}  # 'solo' reaped, INV-3

    def test_case_insensitive_reuse(self, db):
        a = models.create_contact(db, 'individual', 'A', tags=['Work'])
        b = models.create_contact(db, 'individual', 'B', tags=['work'])
        rows = db.execute("SELECT COUNT(*) FROM tags WHERE name = 'Work' COLLATE NOCASE").fetchone()
        assert rows[0] == 1  # one row, INV-2
        assert models.get_contact_tags(db, a) == ['Work']
        assert models.get_contact_tags(db, b) == ['Work']  # reused casing

    def test_idempotent_set(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', tags=['x'])
        models.set_contact_tags(db, cid, ['x'])
        db.commit()
        assert models.get_contact_tags(db, cid) == ['x']
        assert db.execute(
            'SELECT COUNT(*) FROM contact_tags WHERE contact_id = ?', [cid]).fetchone()[0] == 1

    def test_get_all_tags_counts(self, db):
        models.create_contact(db, 'individual', 'A', tags=['shared'])
        models.create_contact(db, 'individual', 'B', tags=['shared', 'solo'])
        counts = {t['name']: t['cnt'] for t in models.get_all_tags(db)}
        assert counts == {'shared': 2, 'solo': 1}

    def test_get_all_tags_excludes_orphan(self, db):
        # Manufacture an orphan tag directly (bypassing set_contact_tags' GC) to
        # isolate the inner-join guard from the GC guard.
        db.execute("INSERT INTO tags (name) VALUES ('ghost')")
        db.commit()
        assert all(t['name'] != 'ghost' for t in models.get_all_tags(db))


# --- Transaction composition (INV-5) -----------------------------------------

class TestAccentedCase:
    """CL-0293: SQLite's NOCASE folds A-Z only."""

    def _names(self, db) -> list[str]:
        return [r['name'] for r in db.execute('SELECT name FROM tags ORDER BY id')]

    @pytest.mark.parametrize('second', [
        'élite', 'e\N{COMBINING ACUTE ACCENT}lite', 'E\N{COMBINING ACUTE ACCENT}LITE'])
    def test_one_tag_however_it_is_typed(self, db, second):
        models.create_contact(db, 'individual', 'A', tags=['Élite'])
        b = models.create_contact(db, 'individual', 'B', tags=[second])
        assert self._names(db) == ['Élite']
        assert models.get_contact_tags(db, b) == ['Élite']
        assert models._normalize_tags(f'Élite, {second}') == ['Élite']

    def test_an_unaccented_tag_stays_its_own(self, db):
        models.create_contact(db, 'individual', 'A', tags=['Élite', 'Elite'])
        assert self._names(db) == ['Élite', 'Elite']

    def test_the_filter_and_its_chip_match(self, client, db):
        models.create_contact(db, 'individual', 'Ann', tags=['Straße'])
        models.create_contact(db, 'individual', 'Bob', tags=['other'])
        html = client.get('/contacts?tag=STRASSE').get_data(as_text=True)
        assert 'Ann' in html and 'Bob' not in html
        chip = html.split('<nav class="tag-filter')[1].split('Straße')[0].rsplit('<a ', 1)[1]
        assert 'tag-chip active' in chip
        assert 'tag=' not in chip   # the chip takes the filter off again

    def test_a_tag_stored_without_its_key_is_found(self, db):
        """An older copy of the app may add one while this one runs."""
        with db:
            db.execute("INSERT INTO tags (name) VALUES ('Work')")
        cid = models.create_contact(db, 'individual', 'Ann', tags=['work'])
        assert models.get_contact_tags(db, cid) == ['Work']
        assert models.list_contacts(db, tags=['work'])[1] == 1

    def test_tags_stored_twice_are_joined_at_the_next_start(self, app, db):
        ann = models.create_contact(db, 'individual', 'Ann', tags=['x'])
        bob = models.create_contact(db, 'individual', 'Bob', tags=['y'])
        both = models.create_contact(db, 'individual', 'Cat', tags=['z'])
        # A database from before this fix: two spellings, and no keys.
        with db:
            db.execute('DELETE FROM tags')
            db.execute("INSERT INTO tags (id, name) VALUES (1, 'Élite'), (2, 'élite'), (3, 'Work')")
            db.executemany('INSERT INTO contact_tags VALUES (?, ?)',
                           [(ann, 1), (bob, 2), (both, 1), (both, 2), (bob, 3)])
        create_app(dict(app.config))
        assert self._names(db) == ['Élite', 'Work']
        assert models.get_contact_tags(db, ann) == ['Élite']
        assert models.get_contact_tags(db, bob) == ['Work', 'Élite']
        assert models.get_contact_tags(db, both) == ['Élite']
        assert {r['name']: r['cnt'] for r in models.get_all_tags(db)} == {'Élite': 3, 'Work': 1}


class TestTransactionComposition:
    def test_failed_write_rolls_back_tags(self, db, monkeypatch):
        # Force a failure after set_contact_tags inside create_contact's `with db:`
        # — the whole write, tags included, must roll back.
        monkeypatch.setattr(
            models, '_mark_edited',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
        with pytest.raises(RuntimeError):
            models.create_contact(db, 'individual', 'Doomed', tags=['ephemeral'])
        assert db.execute("SELECT COUNT(*) FROM contacts WHERE name = 'Doomed'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM tags WHERE name = 'ephemeral'").fetchone()[0] == 0


# --- AND filter, no fan-out (INV-6) ------------------------------------------

class TestFilter:
    def test_and_semantics(self, db):
        both = models.create_contact(db, 'individual', 'Both', tags=['family', 'local'])
        models.create_contact(db, 'individual', 'OnlyFamily', tags=['family'])
        rows, total = models.list_contacts(db, tags=['family', 'local'])
        assert total == 1
        assert [r['id'] for r in rows] == [both]

    def test_single_tag(self, db):
        models.create_contact(db, 'individual', 'A', tags=['family'])
        models.create_contact(db, 'individual', 'B', tags=['family'])
        _, total = models.list_contacts(db, tags=['family'])
        assert total == 2

    def test_unknown_tag_empty(self, db):
        models.create_contact(db, 'individual', 'A', tags=['family'])
        _, total = models.list_contacts(db, tags=['nope'])
        assert total == 0

    def test_case_insensitive_match(self, db):
        models.create_contact(db, 'individual', 'A', tags=['work'])
        _, total = models.list_contacts(db, tags=['WORK'])
        assert total == 1

    def test_no_fan_out(self, db):
        # A contact carrying both selected tags must appear once, counted once —
        # the id-IN membership test can't fan out the way a JOIN would.
        models.create_contact(db, 'individual', 'Multi', tags=['a', 'b'])
        rows, total = models.list_contacts(db, tags=['a'])
        assert total == 1
        assert len(rows) == 1


# --- Merge (INV-8) + merge-path GC (INV-3) -----------------------------------

class TestMergeTags:
    def _fields(self, name='Survivor', ctype='individual'):
        return {'type': ctype, 'name': name, 'email': None, 'phone': None, 'notes': None}

    def test_union_default(self, client, db):
        # The merge page pre-fills the union, and applying it unchanged keeps it.
        s = models.create_contact(db, 'individual', 'S', tags=['b'])
        loser = models.create_contact(db, 'individual', 'L', tags=['a'])
        token = _get_csrf(client)
        page = client.post('/contacts/merge', data={
            '_csrf_token': token, 'selected': [str(s), str(loser)],
        }).get_data(as_text=True)
        prefilled = re.search(r'<input id="merge-tags"[^>]* value="([^"]*)"', page).group(1)
        client.post('/contacts/merge/apply', data={
            '_csrf_token': token, 'survivor_id': str(s), 'loser_id': [str(loser)],
            'field_type': 'individual', 'field_name': 'S', 'tags': prefilled,
        })
        assert models.get_contact(db, loser) is None
        assert models.get_contact_tags(db, s) == ['a', 'b']

    def test_prune_drops_and_gcs(self, db):
        s = models.create_contact(db, 'individual', 'S', tags=['b'])
        loser = models.create_contact(db, 'individual', 'L', tags=['a'])
        # User prunes 'a' out of the pre-filled union.
        models.merge_contacts(db, s, [loser], self._fields(), tags=['b'])
        assert models.get_contact_tags(db, s) == ['b']
        # 'a' had no other user (the loser is deleted) → reaped (INV-3 merge path).
        assert all(t['name'] != 'a' for t in models.get_all_tags(db))


# --- Delete GC (INV-4) -------------------------------------------------------

class TestDeleteGC:
    def test_single_delete_reaps_sole_tag(self, db):
        cid = models.create_contact(db, 'individual', 'A', tags=['only'])
        models.delete_contact(db, cid)
        assert all(t['name'] != 'only' for t in models.get_all_tags(db))

    def test_bulk_delete_reaps(self, client, db):
        token = _get_csrf(client)
        cid = models.create_contact(db, 'individual', 'BulkVictim', tags=['gone'])
        resp = client.post('/contacts/bulk-delete', data={
            '_csrf_token': token, 'selected': [str(cid)], 'ref': '/contacts',
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert all(t['name'] != 'gone' for t in models.get_all_tags(db))


# --- Routes: round-trip + filter preservation (INV-7) ------------------------

class TestTagRoutes:
    def _create_tagged(self, client, db) -> int:
        client.post('/contacts', data={
            '_csrf_token': _get_csrf(client), 'type': 'individual', 'name': 'Tagged',
            'tags': 'alpha, beta',
        }, follow_redirects=True)
        return db.execute("SELECT id FROM contacts WHERE name = 'Tagged'").fetchone()['id']

    def test_create_stores_the_tags(self, client, db):
        cid = self._create_tagged(client, db)
        assert models.get_contact_tags(db, cid) == ['alpha', 'beta']

    def test_update_replaces_the_tags_and_drops_unused_ones(self, client, db):
        cid = self._create_tagged(client, db)
        client.post(f'/contacts/{cid}', data={
            '_csrf_token': _get_csrf(client), 'type': 'individual', 'name': 'Tagged',
            'tags': 'beta, gamma',
        }, follow_redirects=True)
        assert models.get_contact_tags(db, cid) == ['beta', 'gamma']
        assert [t['name'] for t in models.get_all_tags(db)] == ['beta', 'gamma']

    def test_error_rerender_echoes_tags(self, client):
        token = _get_csrf(client)
        resp = client.post('/contacts', data={
            '_csrf_token': token, 'type': 'individual', 'name': '',
            'tags': 'keepme',
        })
        assert resp.status_code == 400
        assert b'keepme' in resp.data

    def test_detail_shows_chips(self, client, db):
        cid = models.create_contact(db, 'individual', 'Chippy', tags=['vip'])
        resp = client.get(f'/contacts/{cid}')
        assert b'vip' in resp.data
        assert b'tag-chip' in resp.data

    def test_filter_bar_and_active_state(self, client, db):
        models.create_contact(db, 'individual', 'A', tags=['friends'])
        resp = client.get('/contacts?tag=friends')
        assert resp.status_code == 200
        assert b'tag-filter' in resp.data
        assert b'friends' in resp.data

    def test_filtered_empty_state(self, client, db):
        models.create_contact(db, 'individual', 'A', tags=['x'])
        models.create_contact(db, 'individual', 'B', tags=['y'])
        # AND of two disjoint tags → zero matches → filtered-empty copy.
        resp = client.get('/contacts?tag=x&tag=y')
        assert b'No contacts match your filters' in resp.data
        assert b'No contacts yet' not in resp.data

    def test_sort_link_preserves_tag(self, client, db):
        models.create_contact(db, 'individual', 'A', tags=['keep'])
        page = client.get('/contacts?tag=keep').get_data(as_text=True)
        head = re.search(r'<thead.*?</thead>', page, re.S).group(0)
        links = [parse_qs(urlparse(html.unescape(h)).query)
                 for h in re.findall(r'href="([^"]*)"', head)]
        assert [(q['sort'], q.get('tag')) for q in links] == [
            (['name'], ['keep']), (['type'], ['keep'])]

    def test_pagination_preserves_tag(self, client, db):
        for i in range(3):
            models.create_contact(db, 'individual', f'C{i}', tags=['many'])
        page = client.get('/contacts?tag=many&per_page=2').get_data(as_text=True)
        nxt = re.search(r'<a href="([^"]*)">Next', page)
        assert nxt, 'no Next link'
        query = parse_qs(urlparse(html.unescape(nxt.group(1))).query)
        assert query['page'] == ['2']
        assert query.get('tag') == ['many']


# --- Tags in export and import (CL-0302) --------------------------------------

class TestTagsTravelInFiles:
    @staticmethod
    def _import(client, body: bytes, filename: str):
        return client.post('/contacts/import', data={
            '_csrf_token': _get_csrf(client), 'file': (io.BytesIO(body), filename),
        }, content_type='multipart/form-data')

    @staticmethod
    def _import_csv(client, text: str, *targets: str):
        data = {'_csrf_token': _get_csrf(client), 'csv_text': text}
        data.update({f'map_{i}': target for i, target in enumerate(targets)})
        return client.post('/contacts/import/apply', data=data)

    @staticmethod
    def _tags(app, name: str) -> list[str]:
        with app.app_context():
            db = get_db()
            return next(models.get_contact_tags(db, c['id'])
                        for c in models.list_contacts(db)[0] if c['name'] == name)

    def test_csv_has_one_tags_column(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Alice', tags=['work', 'Family'])
            models.create_contact(get_db(), 'individual', 'Bob')
        rows = list(csv.DictReader(
            io.StringIO(client.get('/contacts/export').get_data(as_text=True))))
        assert [r['Tags'] for r in rows] == ['Family, work', '']
        # Tools read the columns by position, so a new one goes last (CL-0332).
        assert list(rows[0]) == ['Name', 'Type', 'Email', 'Phone', 'Notes', 'Created',
                                 'Updated', 'Tags']

    def test_csv_tag_cannot_run_as_a_formula(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Alice', tags=['=1+1'])
        assert b'"\'=1+1"' in client.get('/contacts/export').data

    def test_csv_import_offers_and_adds_tags(self, client, app):
        page = self._import(client, b'Name,Tags\nAlice,"work, Family"\n', 'c.csv')
        assert '<option value="tags" selected>' in page.get_data(as_text=True)
        self._import_csv(client, 'Name,Tags\nAlice,"work, Family"\n', 'name', 'tags')
        assert self._tags(app, 'Alice') == ['Family', 'work']

    def test_vcard_round_trip(self, client, app):
        tags = ['a;b', 'back\\slash', 'work']
        with app.app_context():
            cid = models.create_contact(get_db(), 'individual', 'Alice', tags=tags)
        body = client.get('/contacts/export/vcard').data
        assert b'CATEGORIES:a\\;b,back\\\\slash,work\r\n' in body
        with app.app_context():
            models.delete_contact(get_db(), cid)
        self._import(client, body, 'c.vcf')
        assert self._tags(app, 'Alice') == tags

    def test_vcard_without_tags_has_no_categories(self, client, app):
        with app.app_context():
            models.create_contact(get_db(), 'individual', 'Alice')
        assert b'CATEGORIES' not in client.get('/contacts/export/vcard').data

    def test_import_adds_to_the_tags_already_there(self, client, app):
        # Tags are not sent to Google, so adding one is not an edit to send.
        with app.app_context():
            db = get_db()
            cid = models.create_contact(db, 'individual', 'Alice', tags=['Work'])
            db.execute('DELETE FROM contact_edits')
            db.commit()
        self._import_csv(client, 'Name,Tags\nAlice,"work, gym"\n', 'name', 'tags')
        assert self._tags(app, 'Alice') == ['gym', 'Work']
        with app.app_context():
            assert models.get_edited_at(get_db(), cid) is None

    def test_import_stops_at_the_cap_and_says_so(self, client, app):
        many = ', '.join(f't{i:02}' for i in range(models.MAX_TAGS + 3))
        resp = self._import_csv(client, f'Name,Tags\nAlice,"{many}"\n', 'name', 'tags')
        assert len(self._tags(app, 'Alice')) == models.MAX_TAGS
        assert f'3 tag(s) past the limit of {models.MAX_TAGS} were dropped' \
            in resp.get_data(as_text=True)
