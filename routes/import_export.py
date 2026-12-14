"""CSV / vCard import and export routes (CL-0022, CL-0023).

These views attach to the shared ``contacts`` blueprint defined in
``routes.contacts`` so their endpoint names (``contacts.export``,
``contacts.import_view`` …) and URLs are unchanged — this module is a pure
organisational split of routes/contacts.py, not a new blueprint (CL-0036).
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
from collections.abc import Iterable, Iterator

from flask import (
    Response,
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

import importer
import vcard
from config import VALID_CONTACT_TYPES, Config, megabytes_text
from db import get_db
from models import (
    MAX_CUSTOM_FIELDS,
    export_contacts,
    export_contacts_with_fields,
    get_import_profile,
    import_contact,
    sanitize_field_name,
    save_import_profile,
)
from routes.contacts import bp


@bp.route('/contacts/export')
def export() -> ResponseReturnValue:
    """Export all contacts as a CSV download, streamed row by row (DESIGN.md §7.2)."""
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

        writer.writerow(['Name', 'Type', 'Email', 'Phone', 'Notes', 'Created', 'Updated'])
        yield take()
        for c in export_contacts(get_db()):
            writer.writerow([
                _csv_safe(c['name']), _csv_safe(c['type']), _csv_safe(c['email']),
                _csv_safe(c['phone']), _csv_safe(c['notes']),
                c['created_at'], c['updated_at'],
            ])
            yield take()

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


def _count_vcard_blocks(text: str) -> int:
    """Count BEGIN:VCARD markers, so a card the parser dropped can be reported.

    vcard.parse returns only cards it could finalise; the difference between
    this count and len(parse(...)) is the number silently discarded.
    """
    return sum(
        1 for line in text.splitlines()
        if line.strip().upper().startswith('BEGIN:VCARD')
    )


def _import_rows(
    db: sqlite3.Connection, rows: Iterable[tuple[dict, list[tuple[str, str]]]],
) -> dict:
    """Run ``import_contact`` over (fields, custom_fields) rows, for both import
    paths. A row it refuses (ValueError) counts as ``refused`` and gets a warning
    naming it, so the summary never reads as an unqualified success. A row with
    more custom fields than ``MAX_CUSTOM_FIELDS`` is imported without the extras,
    with a warning naming it.

    Returns the keyword arguments the summary page takes, minus ``skipped``:
    the caller adds the rows it dropped before this point.
    """
    created = updated = refused = 0
    updated_names: list[str] = []
    warnings: list[str] = []
    for fields, cfs in rows:
        name = fields['name'] or '(unnamed)'
        if len(cfs) > MAX_CUSTOM_FIELDS:
            # A card or row with more fields than a contact may hold still
            # imports; only the fields past the cap are dropped.
            warnings.append(
                f'{name[:40]}: {len(cfs) - MAX_CUSTOM_FIELDS} custom field(s) past '
                f'the limit of {MAX_CUSTOM_FIELDS} were dropped.')
            cfs = cfs[:MAX_CUSTOM_FIELDS]
        try:
            _cid, action = import_contact(db, fields, cfs)
        except ValueError as exc:
            refused += 1
            warnings.append(f'{name[:40]}: {exc}')
            continue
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
    if not cards:
        flash('No contacts found in the file.', 'error')
        return redirect(url_for('contacts.import_view'))

    # vcard.parse drops any card with no usable name, and those are skips the
    # user is entitled to hear about; the cards import_contact refuses are
    # counted by _import_rows.
    unusable = _count_vcard_blocks(text) - len(cards)
    warnings: list[str] = []
    if unusable > 0:
        warnings.append(f'{unusable} card(s) had no usable name and were skipped.')

    rows = []
    for card in cards:
        # Sanitise externally-supplied custom-field names and number a repeated
        # one ('Nickname 2'), as the CSV path does, so one odd label can't fail
        # the whole contact's import and numbering drops no value. Only fields
        # past MAX_CUSTOM_FIELDS are dropped, by _import_rows, with a warning.
        used: set[str] = set()
        cfs: list[tuple[str, str]] = []
        for name, value in card['custom_fields']:
            clean = sanitize_field_name(name)
            if not clean or not value:
                continue
            cfs.append((importer.unique_label(clean, used), value))
        fields = {
            'type': card['type'], 'name': card['name'], 'email': card['email'],
            'phone': card['phone'], 'notes': card['notes'],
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

    try:
        headers, rows = importer.parse_csv(text)
    except csv.Error:
        flash('Could not parse that CSV file.', 'error')
        return redirect(url_for('contacts.import_view'))
    if not headers:
        flash('That file has no columns to import.', 'error')
        return redirect(url_for('contacts.import_view'))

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
    try:
        headers, rows = importer.parse_csv(csv_text)
    except csv.Error:
        flash('Could not parse the CSV.', 'error')
        return redirect(url_for('contacts.import_view'))
    if not headers:
        flash('Nothing to import.', 'error')
        return redirect(url_for('contacts.import_view'))

    mapping: dict[int, str] = {}
    for i in range(len(headers)):
        target = request.form.get(f'map_{i}', 'ignore')
        mapping[i] = target if target in importer.TARGETS else 'ignore'

    built, blank = importer.apply_mapping(headers, rows, mapping, default_type)
    db = get_db()
    outcome = _import_rows(db, built)

    save_import_profile(
        db, importer.header_signature(headers),
        [mapping[i] for i in range(len(headers))], default_type,
    )
    warnings = [f'{blank} row(s) had no name or email and were skipped.'] if blank else []
    return _render_summary(outcome, blank, warnings)


@bp.route('/contacts/export/vcard')
def export_vcard() -> ResponseReturnValue:
    """Export all contacts (with their custom fields) as a vCard download,
    streamed card by card (DESIGN.md §7.2)."""
    def cards() -> Iterator[str]:
        # Opened in here for the same reason as the CSV export's rows().
        yield from vcard.iter_emit(export_contacts_with_fields(get_db()))

    return Response(
        stream_with_context(cards()),
        mimetype='text/vcard',
        headers={'Content-Disposition': 'attachment; filename=contacts.vcf'},
    )
