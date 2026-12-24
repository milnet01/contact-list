"""CSV / vCard import and export routes (CL-0022, CL-0023).

These views attach to the shared ``contacts`` blueprint defined in
``routes.contacts`` so their endpoint names (``contacts.export``,
``contacts.import_view`` …) and URLs are unchanged — this module is a pure
organisational split of routes/contacts.py, not a new blueprint (CL-0036).
"""
from __future__ import annotations

import csv
import io
import itertools
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator

from flask import (
    Response,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    stream_with_context,
    url_for,
)
from flask.typing import ResponseReturnValue

import ics
import importer
import vcard
from config import VALID_CONTACT_TYPES, Config, megabytes_text
from db import get_db
from models import (
    MAX_CUSTOM_FIELDS,
    MAX_EXTRAS,
    MAX_IMPORTED_LEN,
    MAX_LABEL_LEN,
    MAX_NAME_LEN,
    MAX_TAGS,
    add_imported_tags,
    export_birthdays,
    export_contacts,
    export_contacts_with_fields,
    get_custom_fields,
    get_import_profile,
    import_contact,
    import_transaction,
    last_contact_id,
    most_extras,
    sanitize_field_name,
    save_import_profile,
    unix_lines,
)
from routes.contacts import (
    bp,
    bulk_return,
    bulk_selection,
    list_filters,
    validate_core_fields,
)


@bp.route('/contacts/export')
def export() -> ResponseReturnValue:
    """Export the contacts the list's filters match, or all of them without any,
    as a CSV download, streamed row by row (DESIGN.md §7.2)."""
    filters = list_filters()

    def rows() -> Iterator[str]:
        # The connection is opened in here, not in the view: Flask closes the
        # view's connection before the first chunk is sent (CL-0067).
        buf = io.StringIO()
        # Quote every field: a spreadsheet that splits on ';' ignores the commas,
        # so an unquoted 'x;=1+1' would open a cell '=1+1' that _csv_safe never
        # saw. Quoted, each field stays one cell whatever the separator (CL-0139).
        writer = csv.writer(buf, quoting=csv.QUOTE_ALL)

        def take() -> str:
            chunk = buf.getvalue()
            buf.seek(0)
            buf.truncate()
            return chunk

        db = get_db()
        # One snapshot for both reads: a contact given another phone meanwhile
        # would have more columns than the header.
        db.execute('BEGIN')
        most = most_extras(db, filters)
        writer.writerow([
            'Name', 'Type', 'Email', 'Phone', 'Notes', 'Created', 'Updated', 'Tags',
            *(f'{kind.capitalize()} {n + 2}' for kind in most for n in range(most[kind]))])
        yield take()
        for c in export_contacts(db, filters):
            extras: dict[str, list[str]] = {kind: [] for kind in most}
            for kind, _, value in json.loads(c['extras']):
                extras[kind].append(value)
            writer.writerow([
                _csv_safe(c['name']), _csv_safe(c['type']), _csv_safe(c['email']),
                _csv_safe(c['phone']), _csv_safe(c['notes']),
                c['created_at'], c['updated_at'], _csv_safe(c['tags']),
                *(_csv_safe(value) for kind in most for value in
                  extras[kind] + [''] * (most[kind] - len(extras[kind]))),
            ])
            yield take()
        db.rollback()       # end the snapshot; nothing was written

    return Response(
        stream_with_context(rows()),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=contacts.csv'},
    )


# Leading characters a spreadsheet treats as the start of a formula. A contact
# field beginning with one of these executes when the exported CSV is opened in
# Excel or LibreOffice (OWASP CSV injection / CWE-1236). The contact data is not
# ours -- it arrives from an imported file or a Google sync pull -- so this is a
# trust boundary on the way OUT, which DESIGN.md §6.1 (input handling) does not
# cover.
_CSV_FORMULA_LEADERS = ('=', '@', '\t', '\r')
# `+` and `-` lead a formula too, but they also lead every E.164 phone number
# (phoneutil.normalize_e164 always emits one) and every negative number. Quoting
# those would mangle the most common field in the export, so they are escaped
# only when what follows is not phone- or number-shaped.
_CSV_AMBIGUOUS_LEADERS = ('+', '-')
_CSV_NUMERIC_TAIL = re.compile(r'^[0-9\s()+.\-]*$')


def _csv_safe(value: object) -> str:
    """Neutralise a spreadsheet formula leader on one exported CSV field.

    Prefixes a single quote, which every major spreadsheet reads as "treat the
    rest as text". Non-destructive for every value that does not start with a
    formula character -- including international phone numbers, which is why the
    `+`/`-` case is narrowed rather than blanket-quoted.
    """
    text = '' if value is None else str(value)
    if text.startswith(_CSV_FORMULA_LEADERS):
        return "'" + text
    if text.startswith(_CSV_AMBIGUOUS_LEADERS) and not _CSV_NUMERIC_TAIL.match(text[1:]):
        return "'" + text
    return text


def _csv_unsafe(text: str) -> str:
    """The value _csv_safe wrote as ``text``: a file this app exported imports
    without the quotes it added (CL-0343)."""
    return text[1:] if text[:1] == "'" and _csv_safe(text[1:]) == text else text


# Columns the mapping page can show. Each is a form field, and Flask refuses a
# form of more than 1000.
_MAX_COLUMNS = 500


def _read_csv(text: str) -> tuple[list[str], list[list[str]]] | None:
    """(headers, rows) of a CSV file, or None after saying why it cannot be used."""
    try:
        headers, rows = importer.parse_csv(text)
    except csv.Error:
        flash('Could not parse that CSV file.', 'error')
        return None
    if not headers:
        flash('That file has no columns to import.', 'error')
        return None
    if len(headers) > _MAX_COLUMNS:
        flash(f'That file has too many columns to import (limit {_MAX_COLUMNS}).', 'error')
        return None
    return headers, [[_csv_unsafe(cell) for cell in row] for row in rows]


def _as_the_form_stores(key: str, value: str) -> str | None:
    """An email or phone as the contact form would store it, or None when the
    form would refuse it. ``key`` is 'emails' or 'phones'."""
    emails, phones = ([(value, '')] if key == kind else [] for kind in ('emails', 'phones'))
    checked, errors = validate_core_fields('individual', 'any name', emails, phones, None)
    return None if errors else checked[key][0][0]


def _check_email_phone(
    fields: dict, custom_fields: list[tuple[str, str]],
) -> tuple[dict, list[tuple[str, str]], list[tuple[str, str]]]:
    """Hold the imported emails and phones to the contact form's rules: a phone is
    formatted, and a value the form refuses moves to the row's next free
    'Email 2' or 'Phone 2' field. Kept as an email or phone, it would block
    every later edit of the contact (CL-0147). Returns (fields, custom_fields,
    moved), ``moved`` being the (label, value) pairs also put first in
    custom_fields, so that the field limit drops them last."""
    fields = dict(fields)
    moved: list[tuple[str, str]] = []
    used = {label.lower() for label, _ in custom_fields}
    for key, kind in (('emails', 'Email'), ('phones', 'Phone')):
        kept: list[tuple[str, str]] = []
        n = 2
        for value, label in fields[key]:
            stored = _as_the_form_stores(key, value)
            if stored is not None:
                kept.append((stored, label))
                continue
            while f'{kind} {n}'.lower() in used:
                n += 1
            used.add(f'{kind} {n}'.lower())
            moved.append((f'{kind} {n}', value))
        fields[key] = kept
    return fields, moved + custom_fields, moved


def _moved_warnings(
    db: sqlite3.Connection, contact_id: int, moved: list[tuple[str, str]],
) -> list[str]:
    """One warning per value _check_email_phone moved, read back from the saved
    contact: a matched contact may already use that field name, or be full."""
    if not moved:
        return []
    saved = {r['field_name'].lower(): r['field_value']
             for r in get_custom_fields(db, contact_id)}
    warnings = []
    for label, value in moved:
        problem = f'"{value[:40]}" is not a valid {label.split()[0].lower()}'
        if saved.get(label.lower()) == unix_lines(value):   # as import_contact stores it
            warnings.append(f'{problem}, so it was put in "{label}".')
        else:
            warnings.append(
                f'{problem} and was not saved: the contact has no free "{label}" field.')
    return warnings


def _shorten(
    fields: dict, custom_fields: list[tuple[str, str]],
) -> tuple[dict, list[tuple[str, str]], list[str]]:
    """Cut each value import_contact would refuse the row for. Returns (fields,
    custom_fields, warnings). A long email or phone is not cut: _check_email_phone
    moves it whole."""
    cut: list[str] = []

    def fit(label: str, value: str, cap: int) -> str:
        if len(value) <= cap:
            return value
        cut.append(f'{label} was too long and was cut to {cap} characters.')
        return value[:cap]

    fields = {**fields, 'name': fit('Name', fields['name'], MAX_NAME_LEN),
              'notes': fit('Notes', fields['notes'] or '', MAX_IMPORTED_LEN) or None}
    for key, kind in (('emails', 'Email'), ('phones', 'Phone')):
        fields[key] = [(fit(kind, value, MAX_IMPORTED_LEN),
                        fit(f'The label of "{value[:40]}"', label, MAX_LABEL_LEN))
                       for value, label in fields[key]]
    return fields, [(label, fit(f'"{label}"', value, MAX_IMPORTED_LEN))
                    for label, value in custom_fields], cut


# Rows imported per save. A save costs far more than a row, so one per row made a
# large import slow; one for a whole file would keep other saves waiting (CL-0220).
_ROWS_PER_SAVE = 500


def _import_rows(
    db: sqlite3.Connection, rows: Iterable[tuple[dict, list[tuple[str, str]]]],
) -> dict:
    """Run ``import_contact`` over (fields, custom_fields) rows, for both import
    paths. A row it refuses (ValueError) counts as ``refused`` and gets a warning
    naming it, so the summary never reads as an unqualified success. Custom
    fields that would take a contact past ``MAX_CUSTOM_FIELDS``, emails and phones past
    ``MAX_EXTRAS``, and tags past ``MAX_TAGS``, are dropped, and an email or phone the
    form would refuse is moved (_check_email_phone), each with a warning naming the row.

    Returns the keyword arguments the summary page takes, minus ``skipped``:
    the caller adds the rows it dropped before this point.
    """
    created = updated = refused = 0
    last_id: int | None = None
    updated_names: list[str] = []
    warnings: list[str] = []
    for batch in itertools.batched(rows, _ROWS_PER_SAVE):
        with import_transaction(db):
            if last_id is None:     # read under the lock, so a second import sees this one
                last_id = last_contact_id(db)
            for fields, cfs in batch:
                name = fields['name'] or '(unnamed)'
                fields, cfs, cut = _shorten(fields, cfs)
                warnings.extend(f'{name[:40]}: {text}' for text in cut)
                fields, cfs, moved = _check_email_phone(fields, cfs)
                try:
                    cid, action, dropped = import_contact(db, fields, cfs, last_id)
                except ValueError as exc:
                    refused += 1
                    warnings.append(f'{name[:40]}: {exc}')
                    continue
                warnings.extend(f'{name[:40]}: {text}' for text in _moved_warnings(db, cid, moved))
                if dropped:
                    warnings.append(
                        f'{name[:40]}: {dropped} value(s) past the limit of '
                        f'{MAX_CUSTOM_FIELDS} custom fields, or of {MAX_EXTRAS + 1} emails or '
                        'phones, were dropped.')
                lost_tags = add_imported_tags(db, cid, fields['tags'])
                if lost_tags:
                    warnings.append(
                        f'{name[:40]}: {lost_tags} tag(s) past '
                        f'the limit of {MAX_TAGS} were dropped.')
                if action == 'created':
                    created += 1
                else:
                    updated += 1
                    updated_names.append(fields['name'])
    return {
        'created': created, 'updated': updated, 'updated_names': updated_names,
        'refused': refused, 'warnings': warnings,
    }


def _render_summary(outcome: dict, dropped: int, warnings: list[str]) -> ResponseReturnValue:
    """The import summary page. ``dropped`` counts rows never handed to
    ``import_contact``; ``warnings`` lists them ahead of the refusals."""
    return render_template(
        'import.html', stage='summary', created=outcome['created'],
        updated=outcome['updated'], updated_names=outcome['updated_names'],
        skipped=dropped + outcome['refused'], warnings=warnings + outcome['warnings'],
    )


def _import_vcard_text(text: str) -> ResponseReturnValue:
    """Import a vCard document immediately (no mapping needed) and show the
    summary. Additive import (import_contact) is non-destructive, so there is
    nothing to preview-gate."""
    cards = vcard.parse(text)
    found = vcard.count_cards(text)
    if not found:
        flash('No contacts found in the file.', 'error')
        return redirect(url_for('contacts.import_view'))

    # vcard.parse drops a card with no usable name or no END:VCARD (a file cut
    # short, whose last value may be half there), and those are skips the user is
    # entitled to hear about; the cards import_contact refuses are counted by
    # _import_rows.
    unusable = found - len(cards)
    warnings: list[str] = []
    if unusable > 0:
        warnings.append(
            f'{unusable} card(s) had no usable name or were cut short, and were skipped.')

    rows = []
    for card in cards:
        # Sanitise externally-supplied custom-field names and number a repeated
        # one ('Nickname 2'), as the CSV path does, so one odd label can't fail
        # the whole contact's import and numbering drops no value. Only fields
        # past MAX_CUSTOM_FIELDS are dropped, by import_contact, with a warning.
        used: dict[str, int] = {}
        cfs: list[tuple[str, str]] = []
        for name, value in card['custom_fields']:
            clean = sanitize_field_name(name)
            if not clean or not value:
                continue
            cfs.append((importer.unique_label(clean, used), value))
        fields = {
            'type': card['type'], 'name': card['name'], 'emails': card['emails'],
            'phones': card['phones'], 'notes': card['notes'],
            'tags': ', '.join(card['tags']),
        }
        rows.append((fields, cfs))
    return _render_summary(_import_rows(get_db(), rows), max(unusable, 0), warnings)


@bp.route('/contacts/import', methods=['GET', 'POST'])
def import_view() -> ResponseReturnValue:
    if request.method == 'GET':
        return render_template('import.html', stage='upload')

    file = request.files.get('file')
    if file is None or not file.filename:
        flash('No file selected.', 'error')
        return redirect(url_for('contacts.import_view'))

    raw = file.read()
    limit = current_app.config.get('MAX_IMPORT_BYTES', Config.MAX_IMPORT_BYTES)
    if len(raw) > limit:
        flash(f'That file is too large to import (limit {megabytes_text(limit)}).', 'error')
        return redirect(url_for('contacts.import_view'))
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        flash('Could not read file — please save it as UTF-8.', 'error')
        return redirect(url_for('contacts.import_view'))

    if file.filename.lower().endswith('.vcf') or text.lstrip().upper().startswith('BEGIN:VCARD'):
        return _import_vcard_text(text)

    parsed = _read_csv(text)
    if parsed is None:
        return redirect(url_for('contacts.import_view'))
    headers, rows = parsed

    mapping = importer.guess_mapping(headers)
    db = get_db()
    profile = get_import_profile(db, importer.header_signature(headers))
    if profile:
        saved = profile['mapping']
        if isinstance(saved, dict):
            # Saved before CL-0097, keyed by header text: two columns sharing a
            # header got one choice between them.
            saved = [saved.get(h) for h in headers]
        for i, target in enumerate(saved[:len(headers)]):
            if target in importer.TARGETS:
                mapping[i] = target
        default_type = profile['default_type']
    else:
        default_type = g.settings['default_type']

    return render_template(
        'import.html', stage='map', headers=headers, mapping=mapping,
        preview=rows[:5], csv_text=text, targets=importer.TARGETS,
        default_type=default_type,
    )


@bp.route('/contacts/import/apply', methods=['POST'])
def import_apply() -> ResponseReturnValue:
    csv_text = request.form.get('csv_text', '')
    default_type = request.form.get('default_type', 'individual')
    if default_type not in VALID_CONTACT_TYPES:
        default_type = 'individual'
    parsed = _read_csv(csv_text)
    if parsed is None:
        return redirect(url_for('contacts.import_view'))
    headers, rows = parsed

    mapping: dict[int, str] = {}
    for i in range(len(headers)):
        target = request.form.get(f'map_{i}', 'ignore')
        mapping[i] = target if target in importer.TARGETS else 'ignore'

    built, blank, bad_types = importer.apply_mapping(headers, rows, mapping, default_type)
    db = get_db()
    outcome = _import_rows(db, built)

    save_import_profile(
        db, importer.header_signature(headers),
        [mapping[i] for i in range(len(headers))], default_type,
    )
    warnings = [f'{blank} row(s) had no name or email and were skipped.'] if blank else []
    warnings += [
        f'Type "{value[:40]}" is not known: {count} row(s) read as {default_type}.'
        for value, count in bad_types.items()
    ]
    return _render_summary(outcome, blank, warnings)


@bp.route('/contacts/export/vcard')
def export_vcard() -> ResponseReturnValue:
    """Export the contacts the list's filters match, or all of them without any,
    with their custom fields, as a vCard download, streamed card by card
    (DESIGN.md §7.2)."""
    filters = list_filters()

    def cards() -> Iterator[str]:
        # Opened in here for the same reason as the CSV export's rows().
        yield from vcard.iter_emit(export_contacts_with_fields(get_db(), filters))

    return Response(
        stream_with_context(cards()),
        mimetype='text/vcard',
        headers={'Content-Disposition': 'attachment; filename=contacts.vcf'},
    )


@bp.route('/contacts/export/selected', methods=['POST'])
def export_selected() -> ResponseReturnValue:
    """Export the ticked contacts as a vCard download (CL-0303)."""
    ids = bulk_selection()
    if not ids:
        return redirect(bulk_return())

    def cards() -> Iterator[str]:
        # Opened in here for the same reason as the CSV export's rows().
        yield from vcard.iter_emit(export_contacts_with_fields(get_db(), contact_ids=ids))

    return Response(
        stream_with_context(cards()),
        mimetype='text/vcard',
        headers={'Content-Disposition': 'attachment; filename=contacts.vcf'},
    )


@bp.route('/contacts/<int:contact_id>/vcard')
def contact_vcard(contact_id: int) -> ResponseReturnValue:
    """Download one contact as a vCard (CL-0304)."""
    contacts = list(export_contacts_with_fields(get_db(), contact_ids=[contact_id]))
    if not contacts:
        abort(404)
    return Response(
        ''.join(vcard.iter_emit(contacts)),
        mimetype='text/vcard',
        # A fixed name: no contact data in a header (DESIGN.md §6).
        headers={'Content-Disposition': 'attachment; filename=contact.vcf'},
    )


@bp.route('/contacts/birthdays.ics')
def birthdays_calendar() -> ResponseReturnValue:
    """Every birthday as a calendar file, streamed (CL-0306). A calendar app on
    this computer can also subscribe to the address."""
    def events() -> Iterator[str]:
        # Opened in here for the same reason as the CSV export's rows().
        yield from ics.iter_calendar(export_birthdays(get_db()))

    return Response(
        stream_with_context(events()),
        mimetype='text/calendar',
        headers={'Content-Disposition': 'attachment; filename=birthdays.ics'},
    )
