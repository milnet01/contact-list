"""Tests for the hand-rolled vCard parser/emitter (CL-0023)."""

from __future__ import annotations

import time

import pytest

import vcard


def _emit(contacts):
    return ''.join(vcard.iter_emit(contacts))


def _one(text):
    cards = vcard.parse(text)
    assert len(cards) == 1
    return cards[0]


class TestEmit:
    def test_individual_has_fn_and_n(self):
        out = _emit([{'type': 'individual', 'name': 'Alice Smith',
                           'emails': [('a@b.com', '')], 'phones': [('555-1', '')], 'notes': None,
                           'custom_fields': []}])
        assert 'BEGIN:VCARD' in out and 'END:VCARD' in out
        assert 'VERSION:3.0' in out
        assert 'FN:Alice Smith' in out
        # Family name first: other apps sort and display by N (CL-0093).
        assert 'N:Smith;Alice;;;' in out
        assert 'EMAIL:a@b.com' in out
        assert 'TEL:555-1' in out

    def test_company_has_org(self):
        out = _emit([{'type': 'company', 'name': 'Acme Inc',
                           'emails': [], 'phones': [], 'notes': None,
                           'custom_fields': []}])
        assert 'ORG:Acme Inc' in out
        # RFC 2426 requires N in 3.0; a company's is all-empty so it re-imports
        # as a company, not a person (CL-0075).
        assert [ln for ln in out.splitlines() if ln.startswith('N:')] == ['N:;;;;']

    def test_n_splits_at_the_last_word(self):
        def n_line(name: str) -> str:
            out = _emit([{'type': 'individual', 'name': name, 'emails': [],
                               'phones': [], 'notes': None, 'custom_fields': []}])
            return next(ln for ln in out.splitlines() if ln.startswith('N:'))
        assert n_line('Mary Ann  Lee') == 'N:Lee;Mary Ann;;;'
        assert n_line('Cher') == 'N:;Cher;;;'
        assert n_line('Jo, Jr; Smith') == 'N:Smith;Jo\\, Jr\\;;;;'

    def test_split_name_round_trips_as_an_individual(self):
        out = _emit([{'type': 'individual', 'name': 'Cher', 'emails': [],
                           'phones': [], 'notes': None,
                           'custom_fields': [('organization', 'Acme')]}])
        card = vcard.parse(out)[0]
        assert card['name'] == 'Cher'
        assert card['type'] == 'individual'

    def test_custom_field_as_x_cl(self):
        out = _emit([{'type': 'individual', 'name': 'Bob', 'emails': [],
                           'phones': [], 'notes': None,
                           'custom_fields': [('Work Email', 'w@co.com')]}])
        assert 'X-CL;X-LABEL=Work Email:w@co.com' in out


class TestRoundTrip:
    def test_full_contact_roundtrips(self):
        original = {'type': 'individual', 'name': 'Carol Jones',
                    'emails': [('c@x.com', '')], 'phones': [('555-9', '')],
                    'notes': 'a note',
                    'custom_fields': [('Nickname', 'CJ'), ('City', 'Cape Town')]}
        card = _one(_emit([original]))
        assert card['name'] == 'Carol Jones'
        assert card['type'] == 'individual'
        assert card['emails'] == [('c@x.com', '')]
        assert card['phones'] == [('555-9', '')]
        assert card['notes'] == 'a note'
        assert set(card['custom_fields']) == {('Nickname', 'CJ'), ('City', 'Cape Town')}

    def test_a_field_named_email_2_stays_a_custom_field(self):
        # One can hold what is not an email, so it is not written as an EMAIL.
        original = {'type': 'individual', 'name': 'Dave', 'emails': [('d1@x.com', '')],
                    'phones': [], 'notes': None,
                    'custom_fields': [('Email 2', 'ask Bob')]}
        card = _one(_emit([original]))
        assert card['emails'] == [('d1@x.com', '')]
        assert card['custom_fields'] == [('Email 2', 'ask Bob')]

    def test_special_chars_escape_roundtrip(self):
        original = {'type': 'individual', 'name': 'Semi; Colon',
                    'emails': [], 'phones': [],
                    'notes': 'Hello, world; two\nlines',
                    'custom_fields': []}
        card = _one(_emit([original]))
        assert card['name'] == 'Semi; Colon'
        assert card['notes'] == 'Hello, world; two\nlines'


class TestParse:
    def test_every_email_and_phone_is_read_in_order(self):
        text = (
            'BEGIN:VCARD\nVERSION:3.0\nFN:Multi\n'
            'EMAIL:first@x.com\nEMAIL;TYPE=work:second@x.com\n'
            'TEL:555-1\nTEL:555-2\nEND:VCARD\n'
        )
        card = _one(text)
        assert card['emails'] == [('first@x.com', ''), ('second@x.com', 'work')]
        assert card['phones'] == [('555-1', ''), ('555-2', '')]
        assert card['custom_fields'] == []

    @pytest.mark.parametrize('line, label', [
        ('TEL;type=CELL;type=VOICE;type=pref:555-1', 'mobile'),
        ('TEL;TYPE="fax,home":555-1', 'homeFax'),
        ('TEL;WORK;FAX:555-1', 'workFax'),
        ('TEL;TYPE=VOICE,PREF:555-1', ''),
        ('item1.TEL;TYPE=WORK:555-1\nitem1.X-ABLabel:Holiday house', 'Holiday house'),
        ('item1.X-ABLabel:_$!<HomeFAX>!$_\nitem1.TEL:555-1', 'homeFax'),
        ('item1.TEL;TYPE=WORK:555-1\nitem2.X-ABLabel:Not this one', 'work'),
    ])
    def test_a_label_is_read(self, line, label):
        card = _one(f'BEGIN:VCARD\nVERSION:3.0\nFN:Multi\n{line}\nEND:VCARD\n')
        assert card['phones'] == [('555-1', label)]

    def test_tel_uri_becomes_a_plain_number(self):
        # CL-0151: vCard 4.0 writes a phone as a tel: URI.
        card = _one(
            'BEGIN:VCARD\nVERSION:4.0\nFN:Tess\n'
            'TEL;VALUE=uri:tel:+1-555-555-5555;ext=12\n'
            'TEL;VALUE=uri:TEL:+27821234567\nEND:VCARD\n')
        assert card['phones'] == [('+1-555-555-5555', ''), ('+27821234567', '')]
        assert card['custom_fields'] == [('Phone extension', '12')]

    def test_card_with_no_name_is_skipped(self):
        text = 'BEGIN:VCARD\nVERSION:3.0\nEMAIL:x@y.com\nEND:VCARD\n'
        assert vcard.parse(text) == []

    def test_name_from_n_when_no_fn(self):
        text = 'BEGIN:VCARD\nVERSION:3.0\nN:Smith;John;;;\nEND:VCARD\n'
        card = _one(text)
        assert 'John' in card['name'] and 'Smith' in card['name']

    def test_company_detected_from_org_without_n(self):
        text = 'BEGIN:VCARD\nVERSION:3.0\nFN:Acme\nORG:Acme\nEND:VCARD\n'
        assert _one(text)['type'] == 'company'

    def test_kind_org_is_company(self):
        text = 'BEGIN:VCARD\nVERSION:4.0\nFN:Globex\nKIND:org\nEND:VCARD\n'
        assert _one(text)['type'] == 'company'

    def test_individual_with_org_and_name_is_individual(self):
        text = 'BEGIN:VCARD\nVERSION:3.0\nFN:Jane Doe\nN:Doe;Jane;;;\nORG:BigCo\nEND:VCARD\n'
        assert _one(text)['type'] == 'individual'

    def test_each_card_keeps_its_own_values(self):
        cards = vcard.parse(
            'BEGIN:VCARD\nVERSION:3.0\nFN:Zara\nEMAIL:z@x.com\nNOTE:hers\nEND:VCARD\n'
            'BEGIN:VCARD\nVERSION:3.0\nFN:Yusuf\nTEL:555-2\nEND:VCARD\n')
        assert [(c['name'], c['emails'], c['phones'], c['notes']) for c in cards] == [
            ('Zara', [('z@x.com', '')], [], 'hers'), ('Yusuf', [], [('555-2', '')], None)]

    def test_empty_file_yields_nothing(self):
        assert vcard.parse('') == []

    def test_line_unfolding(self):
        # A continuation line (leading space) is joined to the previous line.
        text = 'BEGIN:VCARD\nVERSION:3.0\nFN:Very Long\n NoteName\nEND:VCARD\n'
        card = _one(text)
        assert card['name'] == 'Very LongNoteName'


class TestCRLFNotesRoundTrip:
    # Why this exists: _escape used to leave a bare \r unfolded, so a browser's
    # <textarea> (which normalises to CRLF) truncated every multi-line note to
    # its first line on export -> re-import, and a \r inside imported data could
    # splice fabricated cards into the exported document (INV-2 of
    # docs/specs/2026-07-01-import-export-merge-design.md).
    def test_crlf_notes_survive_roundtrip(self):
        original = {'type': 'individual', 'name': 'Rick', 'emails': [], 'phones': [],
                    'notes': 'line one\r\nline two\r\nline three', 'custom_fields': []}
        card = _one(_emit([original]))
        assert card['notes'].split('\n') == ['line one', 'line two', 'line three']

    def test_cr_in_notes_cannot_inject_a_second_card(self):
        # A bare \r followed by fabricated BEGIN/END:VCARD lines must not act as
        # a line terminator once folded to \n and escaped -- before the fix this
        # produced two cards, the second named "Fake Person".
        original = {
            'type': 'individual', 'name': 'Evil', 'emails': [], 'phones': [],
            'notes': 'x\rEND:VCARD\rBEGIN:VCARD\rVERSION:3.0\rFN:Fake Person\rEND:VCARD',
            'custom_fields': [],
        }
        cards = vcard.parse(_emit([original]))
        assert len(cards) == 1
        assert cards[0]['name'] == 'Evil'


class TestGroupPrefix:
    # Why this exists: RFC 6350 §3.3 lets a content line carry a "group." prefix
    # on the property name (item1.EMAIL, item2.TEL). Google Contacts and Apple
    # both emit this for custom-labelled entries; without stripping it,
    # "ITEM1.EMAIL" matched no known property and the value was dropped silently.
    def test_grouped_email_and_phone_are_parsed(self):
        text = (
            'BEGIN:VCARD\nVERSION:3.0\nFN:Grouped Gail\n'
            'item1.EMAIL;TYPE=INTERNET:ann@work.com\n'
            'item2.TEL:+15551234\nEND:VCARD\n'
        )
        card = _one(text)
        assert card['emails'] == [('ann@work.com', '')]
        assert card['phones'] == [('+15551234', '')]


# --- CL-0075: standard properties, folding, quoted-printable ---------------

def _card(**kw):
    base = {'type': 'individual', 'name': 'Pat Lee', 'emails': [], 'phones': [],
            'notes': None, 'custom_fields': []}
    base.update(kw)
    return base


def _lines(out: str) -> list[str]:
    return out.split('\r\n')


class TestStandardPropertyExport:
    def test_birthday_with_year(self):
        out = _emit([_card(custom_fields=[('birthday', '1990-05-01')])])
        assert 'BDAY;X-LABEL=birthday:1990-05-01' in _lines(out)
        assert 'X-CL' not in out

    def test_yearless_birthday(self):
        out = _emit([_card(custom_fields=[('Birthday', '05-01')])])
        assert 'BDAY;X-LABEL=Birthday:--05-01' in _lines(out)

    def test_non_date_birthday_stays_private(self):
        out = _emit([_card(custom_fields=[('birthday', 'sometime in May')])])
        assert 'BDAY' not in out
        assert 'X-CL;X-LABEL=birthday:sometime in May' in _lines(out)

    def test_address(self):
        out = _emit([_card(custom_fields=[('address', '1 Main St, Town')])])
        assert 'ADR;X-LABEL=address:;;1 Main St\\, Town;;;;' in _lines(out)

    def test_organization_on_an_individual(self):
        out = _emit([_card(custom_fields=[('organization', 'Acme')])])
        assert 'ORG;X-LABEL=organization:Acme' in _lines(out)

    def test_company_keeps_organization_private_and_carries_n(self):
        out = _emit([_card(type='company', name='Acme',
                                custom_fields=[('organization', 'Acme Holdings')])])
        lines = _lines(out)
        assert 'N:;;;;' in lines
        assert 'ORG:Acme' in lines
        assert 'X-CL;X-LABEL=organization:Acme Holdings' in lines

    def test_round_trip_keeps_names_and_values(self):
        # INV-2: every field comes back under its exact name.
        fields = [('Birthday', '1990-05-01'), ('address', '1 Main St; Flat 2, Town'),
                  ('Organization', 'Acme'), ('Nickname', 'P')]
        card = _one(_emit([_card(custom_fields=fields)]))
        assert card['type'] == 'individual'
        assert sorted(card['custom_fields']) == sorted(fields)

    def test_company_round_trip(self):
        original = _card(type='company', name='Acme',
                         custom_fields=[('organization', 'Acme Holdings')])
        card = _one(_emit([original]))
        assert card['type'] == 'company'
        assert card['custom_fields'] == [('organization', 'Acme Holdings')]


class TestStandardPropertyImport:
    def test_another_apps_card(self):
        card = _one(
            'BEGIN:VCARD\nVERSION:3.0\nFN:Sam Ray\nN:Ray;Sam;;;\nBDAY:19900501\n'
            'ADR;TYPE=HOME:;;1 Main;Town;;1234;ZA\nORG:Acme;Sales\nEND:VCARD\n')
        assert dict(card['custom_fields']) == {
            'birthday': '1990-05-01', 'address': '1 Main, Town, 1234, ZA',
            'organization': 'Acme, Sales',  # CL-0153
        }

    def test_birthday_forms(self):
        for raw, want in [('--0501', '05-01'), ('--05-01', '05-01'),
                          ('1990-05-01T00:00:00Z', '1990-05-01'), ('May 1st', 'May 1st')]:
            card = _one(f'BEGIN:VCARD\nFN:A\nBDAY:{raw}\nEND:VCARD\n')
            assert card['custom_fields'] == [('birthday', want)], raw

    def test_old_private_export_still_imports(self):
        card = _one('BEGIN:VCARD\nVERSION:3.0\nFN:Old\nN:Old;;;;\n'
                    'X-CL;X-LABEL=birthday:1990-05-01\nEND:VCARD\n')
        assert card['custom_fields'] == [('birthday', '1990-05-01')]

    def test_standard_property_wins_case_insensitively(self):
        card = _one('BEGIN:VCARD\nFN:A\nN:A;;;;\nBDAY:1990-05-01\n'
                    'X-CL;X-LABEL=Birthday:1980-01-01\nEND:VCARD\n')
        assert card['custom_fields'] == [('birthday', '1990-05-01')]

    def test_foreign_label_that_fails_validation_falls_back(self):
        card = _one('BEGIN:VCARD\nFN:A\nBDAY;X-LABEL=bad/label:1990-05-01\nEND:VCARD\n')
        assert card['custom_fields'] == [('birthday', '1990-05-01')]


class TestFolding:
    def test_long_lines_fold_and_round_trip(self):
        note = 'café ' * 60   # multi-byte characters across every fold point
        out = _emit([_card(notes=note.strip())])
        for line in _lines(out):
            assert len(line.encode('utf-8')) <= 75, line
        assert any(line.startswith(' ') for line in _lines(out))
        assert _one(out)['notes'] == note.strip()


class TestQuotedPrintable:
    def test_soft_break_decodes(self):
        card = _one('BEGIN:VCARD\r\nVERSION:3.0\r\nFN:A\r\n'
                    'NOTE;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Caf=C3=A9 =\r\nnoir\r\n'
                    'END:VCARD\r\n')
        assert card['notes'] == 'Café noir'

    def test_a_charset_that_cannot_decode_falls_back_to_utf8(self):
        # CL-0152: idna is a codec Python knows and raises UnicodeError for.
        # unicode_escape can yield half a character, which nothing can store.
        assert _one('BEGIN:VCARD\nFN;CHARSET=unicode_escape;QUOTED-PRINTABLE:'
                    'A=5Cud800\nEND:VCARD\n')['name'].encode('utf-8')
        for charset in ('idna', 'no-such-charset', 'a\0b'):
            card = _one(f'BEGIN:VCARD\nVERSION:2.1\nFN;CHARSET={charset};'
                        'QUOTED-PRINTABLE:Jos=C3=A9\nEND:VCARD\n')
            assert card['name'] == 'José', charset

    def test_vcard_21_bare_parameter(self):
        card = _one('BEGIN:VCARD\nVERSION:2.1\n'
                    'N;CHARSET=UTF-8;QUOTED-PRINTABLE:Garc=C3=ADa;Jos=C3=A9;;;\n'
                    'FN;CHARSET=UTF-8;QUOTED-PRINTABLE:Jos=C3=A9 Garc=C3=ADa\nEND:VCARD\n')
        assert card['name'] == 'José García'
        assert card['type'] == 'individual'


def test_a_parameter_is_found_whatever_the_case_of_its_name():
    """CL-0234: for the caller's key as well as the file's."""
    assert vcard._param_value(['charset=x'], 'charset') == 'x'


class TestOddFiles:
    """CL-0343."""

    def _card(self, *lines: str) -> dict:
        [card] = vcard.parse('\r\n'.join(['BEGIN:VCARD', *lines, 'END:VCARD', '']))
        return card

    def test_a_quoted_parameter_may_hold_a_colon(self):
        card = self._card('FN:Ann', 'ADR;GEO="geo:12.3;78.9";LABEL="a;b:c":;;1 Main Street;Town;;;')
        assert card['custom_fields'] == [('address', '1 Main Street, Town')]

    def test_a_quote_that_never_closes_is_read_as_before(self):
        assert self._card('FN:Ann', 'NOTE;X="a:some note')['notes'] == 'some note'

    def test_a_blank_fn_falls_back_to_n(self):
        assert self._card('FN: ', 'N:Lee;Ann;;;')['name'] == 'Ann Lee'

    @pytest.mark.parametrize(('charset', 'read'), [
        ('ISO-8859-1', 'caf\N{LATIN SMALL LETTER E WITH ACUTE}'),
        ('windows-1252', 'caf\N{LATIN SMALL LETTER E WITH ACUTE}'),
        ('punycode', 'caf\N{REPLACEMENT CHARACTER}'),
    ])
    def test_only_known_character_sets_are_used(self, charset, read):
        line = f'NOTE;ENCODING=QUOTED-PRINTABLE;CHARSET={charset}:caf=E9'
        assert self._card('FN:Ann', line)['notes'] == read

    def test_a_long_folded_line_is_not_slow(self):
        """Each piece used to be added to a copy of all before it."""
        started = time.process_time()
        assert len(self._card('FN:Ann', 'NOTE:', *[' ='] * 300_000)['notes']) == 300_000
        assert time.process_time() - started < 5
