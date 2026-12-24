import datetime
import sqlite3
import unicodedata

import pytest

import models
import phoneutil
from app import create_app
from db import get_db


class TestCreateContact:
    def test_basic(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', [('a@b.com', '')],
                                    [('555-1234', '')])
        assert cid is not None

        c = models.get_contact(db, cid)
        assert c['name'] == 'Alice'
        assert c['email'] == 'a@b.com'
        assert c['type'] == 'individual'

    def test_with_custom_fields(self, db):
        cid = models.create_contact(
            db, 'company', 'Acme Inc', custom_fields=[('industry', 'Tech'), ('size', '500')]
        )
        cfs = models.get_custom_fields(db, cid)
        assert len(cfs) == 2
        names = {cf['field_name'] for cf in cfs}
        assert names == {'industry', 'size'}


class TestListContacts:
    def test_empty(self, db):
        contacts, total = models.list_contacts(db)
        assert total == 0
        assert contacts == []

    def test_pagination(self, db):
        for i in range(10):
            models.create_contact(db, 'individual', f'Person {i}')

        page1, total = models.list_contacts(db, page=1, per_page=3)
        assert total == 10
        assert len(page1) == 3

        page4, _ = models.list_contacts(db, page=4, per_page=3)
        assert len(page4) == 1

    def test_search(self, db):
        models.create_contact(db, 'individual', 'Alice Smith', [('alice@example.com', '')])
        models.create_contact(db, 'individual', 'Bob Jones', [('bob@example.com', '')])

        results, total = models.list_contacts(db, search='alice')
        assert total == 1
        assert results[0]['name'] == 'Alice Smith'

    def test_search_matches_notes(self, db):
        # Search should look inside a contact's notes, not just name/email/phone
        # (CL-0025). "plumber" appears only in the notes here.
        models.create_contact(db, 'individual', 'Alice Smith', notes='Great plumber')
        models.create_contact(db, 'individual', 'Bob Jones')

        results, total = models.list_contacts(db, search='plumber')
        assert total == 1
        assert results[0]['name'] == 'Alice Smith'

    def test_search_matches_custom_field_value(self, db):
        # Search should look inside custom field values (CL-0025). "Acme" appears
        # only in a custom field's value here.
        models.create_contact(
            db, 'individual', 'Alice Smith', custom_fields=[('employer', 'Acme Corp')]
        )
        models.create_contact(db, 'individual', 'Bob Jones')

        results, total = models.list_contacts(db, search='acme')
        assert total == 1
        assert results[0]['name'] == 'Alice Smith'

    def test_search_no_duplicate_rows_across_custom_fields(self, db):
        # A contact whose search term appears in several custom fields must still
        # be returned exactly once (CL-0025 — no row fan-out from the join).
        cid = models.create_contact(
            db, 'individual', 'Zoe Zed',
            custom_fields=[('nick', 'Zed'), ('team', 'Zed Squad')],
        )
        results, total = models.list_contacts(db, search='zed')
        assert total == 1
        assert results[0]['id'] == cid

    def test_what_a_contact_holds_does_not_inflate_the_total(self, db):
        # Favourites spec INV-3, and the same for photos, edits, tags and fields:
        # a JOIN would list a contact once per row it has there.
        cid = models.create_contact(
            db, 'individual', 'Alice', custom_fields=[('A', '1'), ('B', '2')], tags=['x', 'y'])
        models.set_contact_photo(db, cid, 'png')
        models.set_favourite(db, cid, True)
        models.create_contact(db, 'individual', 'Bob')
        rows, total = models.list_contacts(db)
        assert total == 2
        assert sorted(r['name'] for r in rows) == ['Alice', 'Bob']

    def test_filter_type(self, db):
        models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'company', 'Acme')

        results, total = models.list_contacts(db, contact_type='company')
        assert total == 1
        assert results[0]['name'] == 'Acme'

    def test_over_range_page_clamped_to_last(self, db):
        # An over-range page returns the last populated page's rows (not empty),
        # so the route can reuse this total instead of a second COUNT (CL-0017).
        for i in range(10):
            models.create_contact(db, 'individual', f'Person {i}')

        page99, total = models.list_contacts(db, page=99, per_page=3)
        assert total == 10
        assert len(page99) == 1  # last page (4 of 4) holds the 10th contact


class TestPerPageCeiling:
    """The ceiling is Config.MAX_CONTACTS_PER_PAGE everywhere it is applied."""

    @pytest.fixture(autouse=True)
    def _five_contacts_and_a_ceiling_of_three(self, db, monkeypatch):
        import config
        monkeypatch.setattr(config.Config, 'MAX_CONTACTS_PER_PAGE', 3)
        for i in range(5):
            models.create_contact(db, 'individual', f'Person {i}')

    def test_list_contacts_follows_it(self, db):
        rows, _total = models.list_contacts(db, per_page=50)
        assert len(rows) == 3

    def test_the_contact_list_page_follows_it(self, client):
        html = client.get('/contacts?per_page=50').data
        assert b'Person 2' in html and b'Person 3' not in html

    def test_the_settings_page_offers_no_more(self, client):
        assert b'max="3"' in client.get('/settings').data


def test_custom_fields_keep_the_order_they_were_saved_in(db):
    # CL-0334: they were sorted by name, so moving one had no effect.
    cid = models.create_contact(db, 'individual', 'Ann', custom_fields=[('A', '1'), ('Z', '2')])
    models.update_contact(db, cid, 'individual', 'Ann', custom_fields=[('Z', '2'), ('A', '1')])
    assert [r['field_name'] for r in models.get_custom_fields(db, cid)] == ['Z', 'A']
    assert [c['custom_fields'] for c in models.export_contacts_with_fields(db)] == [
        [('Z', '2'), ('A', '1')]]


class TestUpdateContact:
    def test_update_fields(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.update_contact(db, cid, 'company', 'Alice Corp', emails=[('a@corp.com', '')])

        c = models.get_contact(db, cid)
        assert c['type'] == 'company'
        assert c['name'] == 'Alice Corp'
        assert c['email'] == 'a@corp.com'

    def test_replace_custom_fields(self, db):
        cid = models.create_contact(
            db, 'individual', 'Alice', custom_fields=[('birthday', '1990-01-01')]
        )
        models.update_contact(
            db, cid, 'individual', 'Alice', custom_fields=[('hobby', 'Reading')]
        )
        cfs = models.get_custom_fields(db, cid)
        assert len(cfs) == 1
        assert cfs[0]['field_name'] == 'hobby'


class TestDeleteContact:
    def test_delete(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.delete_contact(db, cid)
        assert models.get_contact(db, cid) is None

    def test_cascade_custom_fields(self, db):
        cid = models.create_contact(
            db, 'individual', 'Alice', custom_fields=[('x', 'y')]
        )
        models.delete_contact(db, cid)
        cfs = models.get_custom_fields(db, cid)
        assert len(cfs) == 0


class TestValidFieldName:
    def test_valid(self):
        assert models.valid_field_name('birthday')
        assert models.valid_field_name('Bank Account')
        assert models.valid_field_name('field_1')

    def test_invalid(self):
        assert not models.valid_field_name('')
        assert not models.valid_field_name('a' * 65)
        assert not models.valid_field_name('field<script>')
        assert not models.valid_field_name('field;DROP')

    def test_trailing_newline_rejected(self):
        # `$` also matches before a final newline, so a `.match` with `^...$`
        # accepted 'abc\n'. The vCard export writes the name raw into an
        # X-LABEL parameter, where that newline ends the property early and
        # can start a forged one (found while gating DESIGN §6.4).
        assert not models.valid_field_name('abc\n')

    def test_a_contact_with_a_trailing_newline_name_is_refused(self, db):
        with pytest.raises(ValueError):
            models.create_contact(db, 'individual', 'Nl', custom_fields=[('abc\n', 'v')])


class TestOrdering:
    def test_default_name_order(self, db):
        models.create_contact(db, 'individual', 'Zebra')
        models.create_contact(db, 'individual', 'Apple')
        models.create_contact(db, 'individual', 'Mango')
        contacts, _ = models.list_contacts(db)
        assert contacts[0]['name'] == 'Apple'
        assert contacts[1]['name'] == 'Mango'
        assert contacts[2]['name'] == 'Zebra'

    def test_sort_by_type(self, db):
        models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'company', 'Acme')
        contacts, _ = models.list_contacts(db, sort='type', sort_dir='asc')
        assert contacts[0]['type'] == 'company'
        assert contacts[1]['type'] == 'individual'

    def test_sort_descending(self, db):
        models.create_contact(db, 'individual', 'Apple')
        models.create_contact(db, 'individual', 'Zebra')
        contacts, _ = models.list_contacts(db, sort='name', sort_dir='desc')
        assert contacts[0]['name'] == 'Zebra'
        assert contacts[1]['name'] == 'Apple'


class TestFindDuplicates:
    def test_no_duplicates(self, db):
        models.create_contact(db, 'individual', 'Alice')
        warnings = models.find_duplicates(db, 'Bob')
        assert warnings == []

    def test_name_duplicate(self, db):
        models.create_contact(db, 'individual', 'Alice')
        warnings = models.find_duplicates(db, 'Alice')
        assert len(warnings) == 1
        assert 'Alice' in warnings[0]

    def test_phone_duplicate(self, db):
        models.create_contact(db, 'individual', 'Alice', phones=[('+27 11 555 0001', '')])
        warnings = models.find_duplicates(db, 'Bob', phones=['+27 11 555 0001'])
        assert len(warnings) == 1
        assert 'Phone' in warnings[0]

    def test_exclude_self(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', phones=[('+27 11 555 0001', '')])
        warnings = models.find_duplicates(db, 'Alice', phones=['+27 11 555 0001'], exclude_id=cid)
        assert warnings == []


class TestFindAllDuplicates:
    def test_no_duplicates(self, db):
        models.create_contact(db, 'individual', 'Alice', [('a@b.com', '')], [('555-0001', '')])
        models.create_contact(db, 'individual', 'Bob', [('b@b.com', '')], [('555-0002', '')])
        dupes = models.find_all_duplicates(db)
        assert dupes['name'] == []
        assert dupes['email'] == []
        assert dupes['phone'] == []

    def test_duplicate_names(self, db):
        models.create_contact(db, 'individual', 'Alice', [('a1@b.com', '')])
        models.create_contact(db, 'individual', 'Alice', [('a2@b.com', '')])
        dupes = models.find_all_duplicates(db)
        assert len(dupes['name']) == 1
        assert len(dupes['name'][0]) == 2

    def test_duplicate_emails(self, db):
        models.create_contact(db, 'individual', 'Alice', [('shared@b.com', '')])
        models.create_contact(db, 'individual', 'Bob', [('shared@b.com', '')])
        dupes = models.find_all_duplicates(db)
        assert len(dupes['email']) == 1
        assert len(dupes['email'][0]) == 2

    def test_duplicate_phones(self, db):
        models.create_contact(db, 'individual', 'Alice', phones=[('555-0001', '')])
        models.create_contact(db, 'individual', 'Bob', phones=[('555-0001', '')])
        dupes = models.find_all_duplicates(db)
        assert len(dupes['phone']) == 1
        assert len(dupes['phone'][0]) == 2

    def test_ignores_null_email_phone(self, db):
        models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'individual', 'Bob')
        dupes = models.find_all_duplicates(db)
        assert dupes['email'] == []
        assert dupes['phone'] == []

    def test_duplicate_phones_normalized(self, db):
        # Same ZA number typed two different ways must land in one group, the
        # same way the on-create warning normalizes (find_duplicates) — CL-0027.
        # CL-0066: the region is no longer a parameter -- each contact's E.164
        # key is derived on write from the stored phone_region setting, whose
        # default is ZA.
        models.create_contact(db, 'individual', 'Alice', phones=[('+27 11 555 0001', '')])
        models.create_contact(db, 'individual', 'Bob', phones=[('0115550001', '')])
        dupes = models.find_all_duplicates(db)
        assert len(dupes['phone']) == 1
        assert len(dupes['phone'][0]) == 2


class TestExportContacts:
    def test_export(self, db):
        models.create_contact(db, 'individual', 'Alice', [('a@b.com', '')], notes='Test note')
        models.create_contact(db, 'company', 'Acme')
        cursor = models.export_contacts(db)
        # A cursor, not a list: the CSV export streams rows off it (CL-0067).
        assert isinstance(cursor, sqlite3.Cursor)
        rows = list(cursor)
        assert len(rows) == 2
        assert rows[0]['name'] == 'Acme'  # alphabetical
        assert rows[0]['notes'] is None
        assert rows[1]['notes'] == 'Test note'


class TestContactTypeGuard:
    def test_create_rejects_bad_type(self, db):
        import pytest
        with pytest.raises(ValueError, match='Invalid contact type'):
            models.create_contact(db, 'alien', 'Bad')

    def test_update_rejects_bad_type(self, db):
        import pytest
        cid = models.create_contact(db, 'individual', 'Alice')
        with pytest.raises(ValueError, match='Invalid contact type'):
            models.update_contact(db, cid, 'alien', 'Alice')


class TestPhoneNormalizedDuplicates:
    # CL-0066: the region is no longer a find_duplicates argument. Each
    # contact's E.164 key is derived on write from the stored phone_region, and
    # the lookup reads the same setting -- so these tests set it the way the
    # settings form does, which is also what makes them exercise the real
    # single-source-of-truth path.
    @staticmethod
    def _set_region(db, region):
        db.execute(
            'INSERT INTO settings (key, value) VALUES (?, ?) '
            'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
            ('phone_region', region),
        )
        db.commit()

    def test_same_number_different_format_flagged(self, db):
        self._set_region(db, 'US')
        models.create_contact(db, 'individual', 'Alice', phones=[('+1 202-555-0123', '')])
        # A differently-typed form of the same US number.
        warnings = models.find_duplicates(db, 'Bob', ['2025550123'])
        assert any('already used by "Alice"' in w for w in warnings)

    def test_different_number_not_flagged(self, db):
        self._set_region(db, 'US')
        models.create_contact(db, 'individual', 'Alice', phones=[('+1 202-555-0123', '')])
        warnings = models.find_duplicates(db, 'Bob', ['+1 202-555-9999'])
        assert not any('already used' in w for w in warnings)

    def test_unparseable_phone_falls_back_to_exact(self, db):
        # 'ext-12345' parses to nothing under US, so both the stored key and the
        # lookup key fall back to the raw string and still match.
        self._set_region(db, 'US')
        models.create_contact(db, 'individual', 'Alice', phones=[('ext-12345', '')])
        warnings = models.find_duplicates(db, 'Bob', ['ext-12345'])
        assert any('already used by "Alice"' in w for w in warnings)


class TestAccentFoldedNav:
    def test_accented_initial_buckets_under_base_letter(self, db):
        models.create_contact(db, 'individual', 'Élodie')
        models.create_contact(db, 'individual', 'Eric')
        counts = models.get_letter_counts(db)
        assert counts.get('E') == 2  # both fold to 'E'
        assert '#' not in counts

    def test_letter_filter_matches_accented(self, db):
        models.create_contact(db, 'individual', 'Élodie')
        results, total = models.list_contacts(db, letter='E')
        assert total == 1
        assert results[0]['name'] == 'Élodie'

    def test_non_latin_buckets_under_hash(self, db):
        models.create_contact(db, 'individual', '你好')
        counts = models.get_letter_counts(db)
        assert counts.get('#') == 1
        _results, total = models.list_contacts(db, letter='#')
        assert total == 1


class TestTypeCounts:
    def test_breakdown(self, db):
        models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'individual', 'Bob')
        models.create_contact(db, 'company', 'Acme')
        assert models.get_type_counts(db) == {'individual': 2, 'company': 1}

    def test_empty(self, db):
        assert models.get_type_counts(db) == {}


class TestEscapeLike:
    @pytest.mark.parametrize('column', ['name', 'notes', 'custom field'])
    @pytest.mark.parametrize(('typed', 'decoy'), [
        ('100%', '1000'),
        ('a_b', 'axb'),
        ('c\\d', 'cd'),
    ])
    def test_a_special_character_matches_only_itself(self, db, typed, decoy, column):
        def add(text):
            if column == 'name':
                return models.create_contact(db, 'individual', text)
            if column == 'notes':
                return models.create_contact(db, 'individual', 'Someone', notes=text)
            return models.create_contact(
                db, 'individual', 'Someone', custom_fields=[('Code', text)])

        wanted = add(typed)
        add(decoy)
        results, _total = models.list_contacts(db, search=typed)
        assert [r['id'] for r in results] == [wanted]


class TestCustomFieldValidation:
    def test_create_rejects_bad_field_name(self, db):
        with pytest.raises(ValueError):
            models.create_contact(
                db, 'individual', 'X', custom_fields=[('bad;name', 'v')]
            )

    def test_update_rejects_bad_field_name_without_deleting(self, db):
        cid = models.create_contact(
            db, 'individual', 'X', custom_fields=[('Phone2', '555')]
        )
        with pytest.raises(ValueError):
            models.update_contact(
                db, cid, 'individual', 'X', custom_fields=[('bad;name', 'v')]
            )
        # The rejected update must run before any mutation, so the existing
        # custom field survives.
        cfs = models.get_custom_fields(db, cid)
        assert any(cf['field_name'] == 'Phone2' for cf in cfs)


class TestUpdateAtomicity:
    def test_failed_update_does_not_wipe_existing_custom_fields(self, db):
        cid = models.create_contact(
            db, 'individual', 'Alice', custom_fields=[('Phone2', '555')]
        )
        # Force the custom-field re-insert to fail *after* the UPDATE + DELETE.
        # Without a rolled-back transaction this would leave Alice renamed and
        # her custom field gone. A trigger, not a bad value: since the model
        # validates field sizes up front (CL-0068), a bad value is rejected
        # before any write and never reaches the rollback (found in CL-0062).
        db.execute(
            "CREATE TEMP TRIGGER fail_cf_insert BEFORE INSERT ON custom_fields "
            "BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match='forced failure'):
            models.update_contact(
                db, cid, 'individual', 'Renamed', custom_fields=[('Birthday', '1990-01-01')]
            )
        db.execute('DROP TRIGGER fail_cf_insert')
        contact = models.get_contact(db, cid)
        assert contact['name'] == 'Alice'
        cfs = models.get_custom_fields(db, cid)
        assert any(cf['field_name'] == 'Phone2' for cf in cfs)

    def test_duplicate_field_name_rejected(self, db):
        with pytest.raises(ValueError):
            models.create_contact(
                db, 'individual', 'X',
                custom_fields=[('Phone', '1'), ('phone', '2')],
            )


class TestLetterBucketConsistency:
    def test_bucket_and_filter_agree(self, db):
        # Whatever bucket get_letter_counts reports a name under, clicking that
        # letter must return it. Accented initials fold to their base letter
        # ('Élodie' -> 'E', CL-0014); non-Latin initials fall under '#'.
        models.create_contact(db, 'individual', 'Élodie')  # -> 'E'
        models.create_contact(db, 'individual', '你好')      # -> '#'
        counts = models.get_letter_counts(db)
        assert counts.get('E') == 1
        assert counts.get('#') == 1
        assert 'É' not in counts and 'é' not in counts
        # count and filter agree for every bucket
        for bucket, cnt in counts.items():
            _, total = models.list_contacts(db, letter=bucket)
            assert total == cnt, f'bucket {bucket!r}: count {cnt} != filter {total}'


class TestContactPhotos:
    def test_set_and_get_ext(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_contact_photo(db, cid, 'png')
        assert models.get_contact_photo_ext(db, cid) == 'png'

    def test_set_is_upsert(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_contact_photo(db, cid, 'png')
        models.set_contact_photo(db, cid, 'jpg')
        assert models.get_contact_photo_ext(db, cid) == 'jpg'

    def test_get_none_when_absent(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        assert models.get_contact_photo_ext(db, cid) is None

    def test_clear_returns_old_ext_and_removes_row(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_contact_photo(db, cid, 'gif')
        assert models.clear_contact_photo(db, cid) == 'gif'
        assert models.get_contact_photo_ext(db, cid) is None

    def test_clear_when_absent_returns_none(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        assert models.clear_contact_photo(db, cid) is None

    def test_cascade_on_contact_delete(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_contact_photo(db, cid, 'png')
        db.commit()
        models.delete_contact(db, cid)
        assert models.get_contact_photo_ext(db, cid) is None

    def test_list_contacts_has_photo_flag(self, db):
        with_photo = models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'individual', 'Bob')
        models.set_contact_photo(db, with_photo, 'png')
        results, _total = models.list_contacts(db)
        by_id = {r['id']: r['has_photo'] for r in results}
        assert by_id[with_photo] == 1
        assert all(v == 0 for k, v in by_id.items() if k != with_photo)


class TestUpcomingBirthdays:
    """CL-0038: surface contacts whose 'birthday' custom field is near."""

    def _mk(self, db, name, bday):
        return models.create_contact(
            db, 'individual', name, custom_fields=[('birthday', bday)]
        )

    def test_full_date_gives_days_and_age(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Alice', '1990-03-14')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert len(rows) == 1
        r = rows[0]
        assert r['name'] == 'Alice'
        assert r['days_until'] == 4
        assert r['age'] == 36
        assert (r['month'], r['day']) == (3, 14)

    def test_mmdd_has_no_age(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Bob', '03-14')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert rows[0]['age'] is None

    def test_birthday_today_is_included(self, db):
        today = datetime.date(2026, 3, 14)
        self._mk(db, 'Cara', '03-14')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert rows[0]['days_until'] == 0

    def test_year_wraps_december_to_january(self, db):
        today = datetime.date(2026, 12, 28)
        self._mk(db, 'Dan', '01-02')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert len(rows) == 1
        assert rows[0]['days_until'] == 5

    def test_outside_window_excluded(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Eve', '05-01')
        assert models.upcoming_birthdays(db, within_days=30, today=today) == []

    def test_window_boundary_is_inclusive(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Fay', '04-09')  # exactly 30 days out
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert len(rows) == 1 and rows[0]['days_until'] == 30

    def test_invalid_values_skipped(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Bad', 'not-a-date')
        self._mk(db, 'Empty', '')
        self._mk(db, 'Impossible', '13-40')
        assert models.upcoming_birthdays(db, within_days=30, today=today) == []

    def test_sorted_by_days_until(self, db):
        today = datetime.date(2026, 3, 10)
        self._mk(db, 'Later', '03-25')
        self._mk(db, 'Sooner', '03-12')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert [r['name'] for r in rows] == ['Sooner', 'Later']

    def test_leap_day_celebrated_feb28_in_non_leap_year(self, db):
        today = datetime.date(2027, 2, 1)  # 2027 is not a leap year
        self._mk(db, 'Leap', '2000-02-29')
        rows = models.upcoming_birthdays(db, within_days=30, today=today)
        assert len(rows) == 1
        assert rows[0]['next_date'] == datetime.date(2027, 2, 28)
        assert rows[0]['age'] == 27

    def test_contact_without_birthday_ignored(self, db):
        today = datetime.date(2026, 3, 10)
        models.create_contact(db, 'individual', 'NoBday')
        assert models.upcoming_birthdays(db, within_days=30, today=today) == []


class TestEditedAt:
    """CL-0033: honest 'last edited by you' timestamp in contact_edits."""

    def test_create_sets_edited_at(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        assert models.get_edited_at(db, cid) is not None

    def test_update_sets_edited_at(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        # Back-dated, because create_contact has already set it.
        db.execute("UPDATE contact_edits SET edited_at = '2020-01-01T00:00:00Z'")
        db.commit()
        models.update_contact(db, cid, 'individual', 'Alice Updated')
        assert models.get_edited_at(db, cid) > '2020-01-01T00:00:00Z'

    def test_merge_marks_survivor_edited(self, db):
        keep = models.create_contact(db, 'individual', 'Alice', [('a@x.com', '')])
        loser = models.create_contact(db, 'individual', 'Alice', [('a2@x.com', '')])
        # Clear both edited rows to isolate what merge does.
        db.execute('DELETE FROM contact_edits')
        db.commit()
        models.merge_contacts(
            db, keep, [loser],
            {'type': 'individual', 'name': 'Alice', 'emails': [('a@x.com', '')]},
        )
        assert models.get_edited_at(db, keep) is not None

    def test_pull_does_not_set_edited_at(self, app, db):
        import google_sync
        person = {'resourceName': 'people/c1',
                  'names': [{'displayName': 'Pulled Person'}]}
        google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        cid = db.execute(
            "SELECT id FROM contacts WHERE name = 'Pulled Person'"
        ).fetchone()['id']
        assert models.get_edited_at(db, cid) is None

    def test_import_create_sets_edited_at(self, db):
        cid, action, _dropped = models.import_contact(
            db, {'name': 'Imported', 'type': 'individual'})
        assert action == 'created'
        assert models.get_edited_at(db, cid) is not None

    def test_import_noop_does_not_set_edited_at(self, app, db):
        # A Google-imported contact (no edited_at). Importing identical data must
        # not mark it edited (nothing changed).
        import google_sync
        person = {'resourceName': 'people/c2', 'names': [{'displayName': 'Nora'}],
                  'emailAddresses': [{'value': 'nora@x.com'}]}
        google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        db.commit()
        cid, action, _dropped = models.import_contact(
            db, {'name': 'Nora', 'emails': [('nora@x.com', '')], 'type': 'individual'})
        assert action == 'updated'
        assert models.get_edited_at(db, cid) is None

    def test_import_additive_change_sets_edited_at(self, app, db):
        import google_sync
        person = {'resourceName': 'people/c3', 'names': [{'displayName': 'Omar'}]}
        google_sync._upsert_person(db, person, 'US', '2026-01-01T00:00:00Z')
        db.commit()
        cid, action, _dropped = models.import_contact(
            db, {'name': 'Omar', 'phones': [('+1 202-555-0111', '')], 'type': 'individual'})
        assert action == 'updated'
        assert models.get_edited_at(db, cid) is not None

    def test_list_exposes_edited_at(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        rows, _ = models.list_contacts(db)
        row = next(r for r in rows if r['id'] == cid)
        assert row['edited_at'] is not None


class TestFavourites:
    """CL-0039 favourite / pinned contacts."""

    def test_set_and_is_favourite(self, db):  # INV-1
        cid = models.create_contact(db, 'individual', 'Alice')
        assert models.is_favourite(db, cid) is False
        models.set_favourite(db, cid, True)
        assert models.is_favourite(db, cid) is True

    def test_unset_favourite(self, db):  # INV-1
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_favourite(db, cid, True)
        models.set_favourite(db, cid, False)
        assert models.is_favourite(db, cid) is False

    def test_set_favourite_is_idempotent(self, db):  # INV-1
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_favourite(db, cid, True)
        models.set_favourite(db, cid, True)
        rows = db.execute(
            'SELECT COUNT(*) FROM contact_favourites WHERE contact_id = ?', [cid]
        ).fetchone()[0]
        assert rows == 1
        assert models.is_favourite(db, cid) is True

    def test_unset_when_absent_is_noop(self, db):  # INV-1
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_favourite(db, cid, False)
        assert models.is_favourite(db, cid) is False

    def test_list_exposes_is_favourite_flag(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_favourite(db, cid, True)
        models.create_contact(db, 'individual', 'Bob')
        contacts, _ = models.list_contacts(db)
        flags = {c['name']: c['is_favourite'] for c in contacts}
        assert flags['Alice'] == 1
        assert flags['Bob'] == 0

    def test_favourites_pinned_first_across_sorts(self, db):  # INV-2
        # Zoe sorts last by name-asc, but a star pins it to the top for every
        # sort column and both directions.
        models.create_contact(db, 'individual', 'Alice')
        models.create_contact(db, 'company', 'Mid Co')
        zoe = models.create_contact(db, 'individual', 'Zoe')
        models.set_favourite(db, zoe, True)
        for sort in ('name', 'type', 'created', 'updated'):
            for sort_dir in ('asc', 'desc'):
                contacts, _ = models.list_contacts(db, sort=sort, sort_dir=sort_dir)
                assert contacts[0]['name'] == 'Zoe', (sort, sort_dir)

    def test_favourite_block_internally_sorted(self, db):  # INV-2
        a = models.create_contact(db, 'individual', 'Aaron')
        z = models.create_contact(db, 'individual', 'Zara')
        models.create_contact(db, 'individual', 'Mid')
        models.set_favourite(db, a, True)
        models.set_favourite(db, z, True)
        contacts, _ = models.list_contacts(db, sort='name', sort_dir='asc')
        assert [c['name'] for c in contacts[:2]] == ['Aaron', 'Zara']
        assert contacts[2]['name'] == 'Mid'

    def test_filter_can_exclude_a_favourite(self, db):  # INV-2 (within filtered set)
        comp = models.create_contact(db, 'company', 'Acme')
        models.set_favourite(db, comp, True)
        models.create_contact(db, 'individual', 'Bob')
        contacts, total = models.list_contacts(db, contact_type='individual')
        names = [c['name'] for c in contacts]
        assert 'Acme' not in names
        assert names == ['Bob']
        assert total == 1

    def test_cascade_on_contact_delete(self, db):  # INV-4
        cid = models.create_contact(db, 'individual', 'Alice')
        models.set_favourite(db, cid, True)
        models.delete_contact(db, cid)
        row = db.execute(
            'SELECT 1 FROM contact_favourites WHERE contact_id = ?', [cid]
        ).fetchone()
        assert row is None


class TestFieldCaps:
    """CL-0067: server-side length/count caps on the core fields and custom
    fields, enforced by _validate_field_lengths / _validate_custom_field_names
    and called from every writer -- including import_contact.

    Why this exists: the 50-custom-field cap used to live only in
    routes.contacts, and the core-field lengths existed only as browser
    ``maxlength`` attributes. Both are ignored by a direct POST, and
    import_contact (the CSV/vCard import path, which ingests untrusted files)
    called neither -- so an imported row could store an unbounded name, notes
    or custom-field value. These tests exercise import_contact specifically,
    since that was the path the cap did not reach.
    """

    def test_import_rejects_overlong_name(self, db):
        overlong = 'A' * (models.MAX_NAME_LEN + 1)
        with pytest.raises(ValueError):
            models.import_contact(db, {'name': overlong, 'type': 'individual'})

    def test_import_rejects_overlong_notes(self, db):
        overlong = 'N' * (models.MAX_IMPORTED_LEN + 1)
        with pytest.raises(ValueError):
            models.import_contact(
                db, {'name': 'X', 'type': 'individual', 'notes': overlong}
            )

    def test_import_keeps_no_more_than_the_cap_of_custom_fields(self, db):
        custom_fields = [
            (f'Field{i}', 'v') for i in range(models.MAX_CUSTOM_FIELDS + 1)
        ]
        cid, _action, dropped = models.import_contact(
            db, {'name': 'X', 'type': 'individual'}, custom_fields=custom_fields
        )
        assert dropped == 1
        assert len(models.get_custom_fields(db, cid)) == models.MAX_CUSTOM_FIELDS

    def test_import_counts_only_new_fields_against_the_cap(self, db):
        # CL-0291: 40 names the contact has already, then 11 new ones. Only the
        # last new one is past the cap.
        have = [(f'Old{i}', 'v') for i in range(40)]
        models.create_contact(db, 'individual', 'Alice', custom_fields=have)
        new = [(f'New{i}', 'v') for i in range(11)]
        cid, action, dropped = models.import_contact(
            db, {'name': 'Alice', 'type': 'individual'}, custom_fields=have + new)
        names = {r['field_name'] for r in models.get_custom_fields(db, cid)}
        assert action == 'updated' and dropped == 1
        assert 'New9' in names and 'New10' not in names

    def test_a_field_that_is_dropped_anyway_cannot_refuse_the_row(self, db):
        fields = [(f'F{i}', 'v') for i in range(models.MAX_CUSTOM_FIELDS)]
        fields.append(('Last', 'V' * (models.MAX_IMPORTED_LEN + 1)))
        row = {'name': 'X', 'type': 'individual'}
        assert models.import_contact(db, row, custom_fields=fields)[1:] == ('created', 1)
        assert models.import_contact(db, row, custom_fields=fields)[1:] == ('updated', 1)

    def test_a_refused_field_leaves_a_matched_contact_unchanged(self, db):
        cid = models.create_contact(db, 'individual', 'Alice')
        with pytest.raises(ValueError):
            models.import_contact(
                db, {'name': 'Alice', 'type': 'individual', 'phones': [('0115550001', '')]},
                custom_fields=[('Bio', 'V' * (models.MAX_IMPORTED_LEN + 1))])
        assert models.get_contact(db, cid)['phone'] is None

    def test_import_rejects_overlong_custom_field_value(self, db):
        overlong_value = [('Bio', 'V' * (models.MAX_IMPORTED_LEN + 1))]
        with pytest.raises(ValueError):
            models.import_contact(
                db, {'name': 'X', 'type': 'individual'}, custom_fields=overlong_value
            )

    def test_import_takes_longer_values_than_the_form(self, db):
        """CL-0331: a Google sync stores such values, and an export holds them."""
        notes, value = 'N' * 5000, 'V' * 5000
        row = {'name': 'X', 'type': 'individual', 'notes': notes}
        cid, _action, _dropped = models.import_contact(db, row, custom_fields=[('Bio', value)])
        assert models.get_contact(db, cid)['notes'] == notes
        assert models.get_custom_fields(db, cid)[0]['field_value'] == value

    def test_import_normal_contact_still_succeeds(self, db):
        # A rejection-only test would pass even if the cap rejected everything,
        # so lock that a within-bounds import is unaffected.
        cid, action, _dropped = models.import_contact(
            db,
            {
                'name': 'Normal Person',
                'type': 'individual',
                'emails': [('normal@example.com', '')],
                'notes': 'Well within every cap.',
            },
            custom_fields=[('Nickname', 'Norm')],
        )
        assert action == 'created'
        contact = models.get_contact(db, cid)
        assert contact['name'] == 'Normal Person'
        assert contact['email'] == 'normal@example.com'
        cfs = models.get_custom_fields(db, cid)
        assert any(cf['field_name'] == 'Nickname' and cf['field_value'] == 'Norm'
                   for cf in cfs)


class TestLookupKeys:
    """CL-0066: the derived letter/phone keys stored in contact_lookup.

    These lock the maintenance contract, not the speed: every path that writes
    a name or a phone must leave the keys correct, because the alpha nav and
    duplicate detection now read them instead of recomputing per row.
    """

    @staticmethod
    def _keys(db, contact_id):
        return db.execute(
            'SELECT letter, phone_key FROM contact_lookup WHERE contact_id = ?',
            [contact_id],
        ).fetchone()

    def test_create_stores_both_keys(self, db):
        cid = models.create_contact(
            db, 'individual', 'Élodie', phones=[('+27 11 555 0001', '')]
        )
        row = self._keys(db, cid)
        assert row['letter'] == 'E'          # accent folded, as the nav expects
        assert row['phone_key'] == '+27115550001'

    def test_update_rewrites_both_keys(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', phones=[('0115550001', '')])
        models.update_contact(db, cid, 'individual', 'Zoë', phones=[('0115550002', '')])
        row = self._keys(db, cid)
        assert row['letter'] == 'Z'
        assert row['phone_key'] == '+27115550002'

    def test_letter_counts_match_the_letter_filter(self, db):
        # CL-0014's guarantee, now resting on one stored column rather than on
        # two call sites of the same SQLite function.
        for name in ('Élodie', 'Eve', 'alice', '42 Ltd'):
            models.create_contact(db, 'individual', name)
        counts = models.get_letter_counts(db)
        assert counts == {'E': 2, 'A': 1, '#': 1}
        for letter, expected in counts.items():
            _rows, total = models.list_contacts(db, letter=letter)
            assert total == expected, f'letter {letter!r} filter disagrees with its count'

    def test_delete_reaps_the_lookup_row(self, db):
        cid = models.create_contact(db, 'individual', 'Alice', phones=[('0115550001', '')])
        models.delete_contact(db, cid)
        assert self._keys(db, cid) is None

    def test_backfill_covers_a_contact_inserted_outside_the_app(self, db):
        # A restored dump or a hand-written INSERT leaves no lookup row. Without
        # the backfill that contact is absent from the alpha nav and invisible
        # to duplicate detection.
        cur = db.execute(
            "INSERT INTO contacts (type, name, phone) VALUES "
            "('individual', 'Ömer', '0115550009')"
        )
        db.commit()
        cid = cur.lastrowid
        assert self._keys(db, cid) is None

        assert models.backfill_lookup(db) == 1
        row = self._keys(db, cid)
        assert row['letter'] == 'O'
        assert row['phone_key'] == '+27115550009'
        assert models.backfill_lookup(db) == 0   # idempotent

    def test_changing_the_phone_region_rebuilds_the_keys(self, db):
        import settings as settings_mod

        # Stored under the ZA default, where these digits parse as a possible
        # ZA number and key to a +27 form -- the wrong bucket for a US number.
        cid = models.create_contact(db, 'individual', 'Alice', phones=[('2025550123', '')])
        assert self._keys(db, cid)['phone_key'] == '+272025550123'

        assert settings_mod.update_settings(db, {'phone_region': 'US'}) == []

        assert self._keys(db, cid)['phone_key'] == '+12025550123'

    def test_duplicates_are_found_under_a_changed_phone_region(self, db):
        import settings as settings_mod
        models.create_contact(db, 'individual', 'Alice', phones=[('2025550123', '')])
        assert settings_mod.update_settings(db, {'phone_region': 'US'}) == []
        # The same number typed another way.
        warnings = models.find_duplicates(db, 'Bob', ['+1 202-555-0123'])
        assert any('already used by "Alice"' in w for w in warnings)

    def test_search_finds_a_phone_however_it_is_typed(self, db):
        # CL-0154
        models.create_contact(db, 'individual', 'Alice', phones=[('+27 82 123 4567', '')])
        models.create_contact(db, 'individual', 'Bob', phones=[('+27 82 999 9999', '')])
        for typed in ('0821234567', '082 123 4567', '+27821234567', '82 123'):
            rows, _total = models.list_contacts(db, search=typed)
            assert [r['name'] for r in rows] == ['Alice'], typed

    def test_a_search_with_words_is_not_read_as_a_phone(self, db):
        models.create_contact(db, 'individual', 'Alice', phones=[('+27 82 123 4567', '')])
        assert models.list_contacts(db, search='Bob 0821234567')[1] == 0

    def test_accented_names_match_in_any_case(self, db):
        # CL-0156: SQLite's own case folding covers A-Z only.
        cid = models.create_contact(db, 'individual', 'Élodie')
        assert models.find_duplicates(db, 'élodie')
        assert not models.find_duplicates(db, 'élodie', exclude_id=cid)
        # NFD: the same letter typed as e plus a separate accent.
        for typed in ('élod', 'ÉLOD', unicodedata.normalize('NFD', 'élod')):
            assert models.list_contacts(db, search=typed)[1] == 1, typed
        assert models.import_contact(
            db, {'name': 'ÉLODIE', 'type': 'individual'})[:2] == (cid, 'updated')
        models.create_contact(db, 'individual', 'élodie')
        assert [len(g) for g in models.find_all_duplicates(db)['name']] == [2]

    def test_an_older_database_gets_name_keys_on_start(self, app):
        with app.app_context():
            db = get_db()
            models.create_contact(db, 'individual', 'Élodie')
            with open('migrations/009_lookup_keys.sql', encoding='utf-8') as f:
                db.executescript('DROP TABLE contact_lookup;' + f.read())
            db.execute("INSERT INTO contact_lookup SELECT id, 'E', NULL FROM contacts")
            db.execute("DELETE FROM schema_version WHERE filename = '013_name_key.sql'")
            db.commit()
        again = create_app({**app.config})
        with again.app_context():
            db = get_db()
            assert models.list_contacts(db, search='élod')[1] == 1
            assert models.get_letter_counts(db) == {'E': 1}

    def test_unchanged_phone_region_does_not_rebuild(self, db, monkeypatch):
        import settings as settings_mod

        # A rebuild would write the same keys back, so watch the call itself.
        rebuilt = []
        monkeypatch.setattr(models, 'rebuild_phone_keys',
                            lambda _db, region: rebuilt.append(region))
        assert settings_mod.update_settings(db, {'phone_region': 'ZA'}) == []
        assert rebuilt == []


class TestListBounds:
    """CL-0066: DESIGN 7.2 requires every list endpoint to bound its results."""

    def test_duplicate_groups_are_capped(self, db):
        for i in range(5):
            for _ in range(2):
                models.create_contact(db, 'individual', f'Dup {i}')
        assert len(models.find_all_duplicates(db)['name']) == 5
        assert len(models.find_all_duplicates(db, limit=3)['name']) == 3

    def test_upcoming_birthdays_are_capped_keeping_the_soonest(self, db):
        today = datetime.date(2026, 1, 1)
        # Three contacts, birthdays 1/2/3 days out; a cap of 2 must keep the
        # two soonest, not an arbitrary prefix.
        for day in (2, 3, 4):
            cid = models.create_contact(db, 'individual', f'B{day}')
            db.execute(
                'INSERT INTO custom_fields (contact_id, field_name, field_value) '
                "VALUES (?, 'birthday', ?)",
                [cid, f'01-{day:02d}'],
            )
        db.commit()
        rows = models.upcoming_birthdays(db, within_days=30, today=today, limit=2)
        assert [r['name'] for r in rows] == ['B2', 'B3']


class TestSmallDataFaults:
    """CL-0346, and the name's line breaks from CL-0343."""

    @pytest.mark.parametrize(('typed', 'region', 'stored', 'key'), [
        ('10111', 'ZA', '10111', None),
        ('112', 'ZA', '112', None),
        ('555-1234', 'US', '555-1234', None),               # no area code
        ('0821234567', 'ZA', '+27 82 123 4567', '+27821234567'),
        ('+27 10111', 'ZA', '+27 10111', '+2710111'),       # typed that way
    ])
    def test_only_a_whole_number_gets_a_country_code(self, typed, region, stored, key):
        assert phoneutil.format_phone(typed, region) == stored
        assert phoneutil.normalize_e164(typed, region) == key

    @pytest.mark.parametrize(('name', 'letter'), [
        ('\N{LATIN SMALL LETTER SHARP S}eta', 'S'), ('\N{LATIN SMALL LIGATURE FI}n', 'F')])
    def test_a_letter_that_becomes_two_is_under_the_first(self, db, name, letter):
        models.create_contact(db, 'individual', name)
        assert models.get_letter_counts(db) == {letter: 1}

    def test_a_cut_tag_does_not_end_in_a_space(self):
        long = 'x' * (models.MAX_TAG_LEN - 1) + ' yyy'
        once = models._normalize_tags(long)
        assert models._normalize_tags(once[0]) == once == ['x' * (models.MAX_TAG_LEN - 1)]

    @pytest.mark.parametrize(('born', 'age'), [('1986', 41), ('2062', None), ('0000', None)])
    def test_an_impossible_birth_year_gives_no_age(self, db, born, age):
        models.create_contact(db, 'individual', 'Ann',
                              custom_fields=[('birthday', f'{born}-01-05')])
        found = models.upcoming_birthdays(db, today=datetime.date(2026, 12, 24))
        assert [b['age'] for b in found] == [age]

    def test_an_import_of_custom_fields_alone_moves_updated_at(self, db):
        cid = models.create_contact(db, 'individual', 'Ann')
        db.execute("UPDATE contacts SET updated_at = '2020-01-01T00:00:00Z'")
        models.import_contact(db, {'name': 'Ann', 'type': 'individual'}, [('Nick', 'A')])
        assert models.get_contact(db, cid)['updated_at'] > '2026'

    def test_a_group_of_duplicates_is_capped(self, db, monkeypatch):
        monkeypatch.setattr(models, 'MAX_DUPLICATE_GROUP_SIZE', 2)
        for _ in range(5):
            models.create_contact(db, 'individual', 'Ann', [('a@x.com', '')],
                                  [('0821234567', '')])
        found = models.find_all_duplicates(db)
        assert {key: [len(g) for g in groups] for key, groups in found.items()} == {
            'name': [3], 'email': [3], 'phone': [3]}

    def test_an_edit_is_sent_after_the_clock_moved_back(self, db):
        later = '2099-01-01T00:00:00Z'
        cid = models.create_contact(db, 'individual', 'Ann')
        db.execute("UPDATE contacts SET google_id = 'people/a'")
        db.execute('INSERT INTO sync_state (id, last_synced_at) VALUES (1, ?)', [later])
        db.commit()
        models.update_contact(db, cid, 'individual', 'Ann B', [], [], None)
        assert models.get_edited_at(db, cid) == later

    def test_an_imported_name_is_one_line(self, db):
        cid, _action, _dropped = models.import_contact(
            db, {'name': 'Ann \r\n Lee  Ray', 'type': 'individual'})
        assert models.get_contact(db, cid)['name'] == 'Ann Lee  Ray'
