"""Tests for CSV/vCard import, merge, and their data-layer helpers
(CL-0022, CL-0023, CL-0024)."""

from __future__ import annotations

import threading
import time

import pytest

import models
from db import get_db


class TestSanitizeFieldName:
    def test_valid_passthrough(self):
        assert models.sanitize_field_name('Work Email') == 'Work Email'

    def test_strips_illegal_chars(self):
        # Parentheses are rejected by valid_field_name; sanitising must remove
        # them so a derived label like a vCard TYPE never trips validation.
        assert models.sanitize_field_name('Email (work)') == 'Email work'

    def test_collapses_and_trims(self):
        assert models.sanitize_field_name('  a---b  ') == 'a b'

    def test_all_illegal_returns_empty(self):
        assert models.sanitize_field_name('!!!') == ''

    def test_truncates_to_64(self):
        assert models.sanitize_field_name('a' * 100) == 'a' * 64

    def test_result_passes_valid_field_name(self):
        for raw in ['Email (work)', 'a/b\\c', 'Ünïcodé', 'phone#1']:
            out = models.sanitize_field_name(raw)
            assert out == '' or models.valid_field_name(out)


class TestImportContact:
    def test_creates_new(self, db):
        cid, action, _dropped = models.import_contact(
            db, {'type': 'individual', 'name': 'Alice', 'emails': [('a@b.com', '')]}, []
        )
        assert action == 'created'
        assert models.get_contact(db, cid)['name'] == 'Alice'

    def test_matches_existing_by_email_case_insensitive(self, db):
        existing = models.create_contact(db, 'individual', 'Alice', [('a@b.com', '')])
        cid, action, _dropped = models.import_contact(
            db, {'type': 'individual', 'name': 'Alice Smith', 'emails': [('A@B.COM', '')]}, []
        )
        assert action == 'updated'
        assert cid == existing

    def test_matches_existing_by_name_when_no_email(self, db):
        existing = models.create_contact(db, 'individual', 'Bob')
        cid, action, _dropped = models.import_contact(db, {'type': 'individual', 'name': 'bob'}, [])
        assert action == 'updated'
        assert cid == existing

    def test_same_name_with_another_email_is_a_new_contact(self, db):
        # CL-0145: a name match for a row that has an email merged two people.
        models.create_contact(db, 'individual', 'John Smith', [('john1@y.com', '')])
        cid, action, _dropped = models.import_contact(
            db, {'type': 'individual', 'name': 'John Smith', 'emails': [('john2@y.com', '')]}, []
        )
        assert action == 'created'
        assert models.get_contact(db, cid)['email'] == 'john2@y.com'

    def test_same_row_imported_twice_at_once_makes_one_contact(self, app, db, monkeypatch):
        # CL-0149. The pause holds each import between its lookup and its write,
        # so without a lock around both, the two always overlap.
        find = models._find_import_match

        def slow_find(*args):
            match = find(*args)
            time.sleep(0.2)
            return match

        monkeypatch.setattr(models, '_find_import_match', slow_find)
        start = threading.Barrier(2)
        actions = []

        def run():
            with app.app_context():
                conn = get_db()
                start.wait(timeout=5)
                with models.import_transaction(conn):
                    actions.append(models.import_contact(
                        conn, {'type': 'individual', 'name': 'Alice'}, [])[1])

        threads = [threading.Thread(target=run) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert sorted(actions) == ['created', 'updated']
        assert db.execute('SELECT COUNT(*) FROM contacts').fetchone()[0] == 1

    def test_additive_fills_blank_only_never_overwrites(self, db):
        cid = models.create_contact(db, 'individual', 'Carol', [('c@x.com', '')], [])
        models.import_contact(
            db,
            {'type': 'individual', 'name': 'Carol', 'phones': [('555-9', '')], 'notes': 'hi'},
            [],
        )
        models.import_contact(
            db, {'type': 'individual', 'name': 'Carol', 'phones': [('555-0', '')]}, [])
        c = models.get_contact(db, cid)
        assert c['email'] == 'c@x.com'   # existing non-empty kept
        assert c['phone'] == '555-9'     # was blank -> filled
        assert c['notes'] == 'hi'        # was blank -> filled

    def test_additive_custom_fields_no_duplicate_name(self, db):
        cid = models.create_contact(
            db, 'individual', 'Dave', custom_fields=[('Nickname', 'D')]
        )
        models.import_contact(
            db, {'type': 'individual', 'name': 'Dave'},
            [('nickname', 'Davey'), ('City', 'Cape Town')],
        )
        cfs = {cf['field_name'].lower(): cf['field_value'] for cf in
               models.get_custom_fields(db, cid)}
        assert cfs['nickname'] == 'D'    # existing kept, case-insensitive
        assert cfs['city'] == 'Cape Town'  # new added

    @pytest.mark.parametrize(('row', 'wanted'), [
        ({'name': 'Bob', 'emails': [('home@x.com', '')]}, 'Bob'),
        ({'name': 'Ann', 'phones': [('+1 202-555-0111', '')]}, 'Ann 2'),
    ])
    def test_the_closest_of_several_matches(self, db, row, wanted):
        # CL-0330: the first one by id got the other person's details.
        ids = {
            'Ann': models.create_contact(db, 'individual', 'Ann', [('home@x.com', '')],
                                         [('+1 202-555-0100', '')]),
            'Bob': models.create_contact(db, 'individual', 'Bob', [('home@x.com', '')]),
            'Ann 2': models.create_contact(db, 'individual', 'Ann', [], [('+1 202-555-0111', '')]),
        }
        assert models.import_contact(db, {'type': 'individual', **row})[:2] == (
            ids[wanted], 'updated')

    def test_blank_email_falls_through_to_name(self, db):
        # An existing contact with an empty-string email must not match an
        # imported row whose email is also blank.
        existing = models.create_contact(db, 'individual', 'Erin')
        db.execute("UPDATE contacts SET email = '' WHERE id = ?", [existing])
        db.commit()
        cid, action, _dropped = models.import_contact(
            db, {'type': 'individual', 'name': 'Erin', 'emails': [('', '')]}, []
        )
        assert action == 'updated'
        assert cid == existing


class TestMergeContacts:
    def test_merges_and_deletes_losers(self, db):
        a = models.create_contact(db, 'individual', 'Ann', [('ann@x.com', '')])
        b = models.create_contact(db, 'individual', 'Ann', [], [('555-1', '')])
        models.merge_contacts(
            db, a, [b],
            {'type': 'individual', 'name': 'Ann', 'emails': [('ann@x.com', '')],
             'phones': [('555-1', '')], 'notes': None},
            [],
        )
        survivor = models.get_contact(db, a)
        assert survivor['email'] == 'ann@x.com'
        assert survivor['phone'] == '555-1'
        assert models.get_contact(db, b) is None

    def test_cascade_deletes_loser_custom_fields(self, db):
        a = models.create_contact(db, 'individual', 'Ann')
        b = models.create_contact(db, 'individual', 'Ann',
                                  custom_fields=[('X', '1')])
        b_cf_before = models.get_custom_fields(db, b)
        assert len(b_cf_before) == 1
        models.merge_contacts(db, a, [b],
                              {'type': 'individual', 'name': 'Ann',
                               'emails': [], 'phones': [], 'notes': None}, [])
        # Loser gone; its custom_fields row cascaded away (no orphan).
        orphan = db.execute(
            'SELECT COUNT(*) FROM custom_fields WHERE contact_id = ?', [b]
        ).fetchone()[0]
        assert orphan == 0

    def test_rejects_survivor_in_losers(self, db):
        a = models.create_contact(db, 'individual', 'Ann')
        with pytest.raises(ValueError):
            models.merge_contacts(db, a, [a],
                                  {'type': 'individual', 'name': 'Ann',
                                   'emails': [], 'phones': [], 'notes': None}, [])

    def test_rejects_empty_losers(self, db):
        a = models.create_contact(db, 'individual', 'Ann')
        with pytest.raises(ValueError):
            models.merge_contacts(db, a, [],
                                  {'type': 'individual', 'name': 'Ann',
                                   'emails': [], 'phones': [], 'notes': None}, [])

    @pytest.mark.parametrize('gone', ['survivor', 'loser'])
    def test_a_contact_already_deleted_stops_the_whole_merge(self, db, gone):
        # CL-0208: another tab can delete one between the preview and the merge.
        a = models.create_contact(db, 'individual', 'Ann')
        b = models.create_contact(db, 'individual', 'Bea')
        missing = models.create_contact(db, 'individual', 'Gone')
        models.delete_contact(db, missing)
        survivor, losers = (missing, [a, b]) if gone == 'survivor' else (a, [b, missing])
        with pytest.raises(ValueError, match=rf'not found: \[{missing}\]'):
            models.merge_contacts(db, survivor, losers,
                                  {'type': 'individual', 'name': 'Merged',
                                   'emails': [], 'phones': [], 'notes': None}, [])
        assert models.get_contact(db, a)['name'] == 'Ann'
        assert models.get_contact(db, b)['name'] == 'Bea'


class TestImportProfiles:
    def test_missing_returns_none(self, db):
        assert models.get_import_profile(db, 'nope') is None

    def test_save_then_get_roundtrip(self, db):
        models.save_import_profile(db, 'sig1', {'Name': 'name'}, 'company')
        prof = models.get_import_profile(db, 'sig1')
        assert prof['mapping'] == {'Name': 'name'}
        assert prof['default_type'] == 'company'

    def test_save_upserts(self, db):
        models.save_import_profile(db, 'sig1', {'Name': 'name'}, 'individual')
        models.save_import_profile(db, 'sig1', {'Full': 'name'}, 'company')
        prof = models.get_import_profile(db, 'sig1')
        assert prof['mapping'] == {'Full': 'name'}
        assert prof['default_type'] == 'company'
