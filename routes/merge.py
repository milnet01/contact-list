"""Contact merge routes (CL-0024).

These views attach to the shared ``contacts`` blueprint defined in
``routes.contacts`` so their endpoint names (``contacts.merge_preview``,
``contacts.merge_apply``) and URLs are unchanged — this module is a pure
organisational split of routes/contacts.py, not a new blueprint (CL-0036).
"""
from __future__ import annotations

import re

from flask import (
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

import photos
from config import VALID_CONTACT_TYPES
from db import get_db
from models import (
    MAX_CUSTOM_FIELDS,
    MAX_TAGS,
    LabelledValues,
    _normalize_tags,
    contact_values,
    contact_version,
    get_contact,
    get_contact_tags,
    get_custom_fields,
    held_fields,
    merge_contacts,
    unix_lines,
)
from routes.contacts import _safe_ref, bp, selected_ids, validate_core_fields


def _preserve_numbered(
    kind: str, values: LabelledValues, customs: list[tuple[str, str]], used: set[str],
    fields: list[tuple[str, str]],
) -> None:
    """Keep every distinct value the merged contacts hold in a custom field named
    `kind` and a number ('Phone 2'), so a merge never drops one: two "Phone 2" share
    a name (CL-0336). Such a field is an email or phone that could not be stored as
    one. `fields` holds every custom field of the merged contacts, and `values` the
    emails or phones the merged contact will have, which need no copy.

    Appends to `customs` and adds each new label to `used` (lower-case names
    already taken).
    """
    is_numbered = re.compile(rf'{kind} \d+', re.IGNORECASE).fullmatch
    kept = {value.lower() for value, _ in values}
    kept |= {value.lower() for label, value in customs if is_numbered(label)}
    for label, value in fields:
        value = unix_lines(value).strip()
        if not is_numbered(label) or not value or value.lower() in kept:
            continue
        kept.add(value.lower())
        n = 2
        label = f'{kind} {n}'
        while label.lower() in used:
            n += 1
            label = f'{kind} {n}'
        used.add(label.lower())
        customs.append((label, value))


def _too_many_fields(count: int, numbered: bool = False) -> str:
    """The message refusing a merge whose contact would pass MAX_CUSTOM_FIELDS.
    A merge is refused rather than trimmed, so no field is lost (CL-0118)."""
    why = ', counting the numbered emails and phones among them,' if numbered else ''
    return (
        f'These contacts would have {count} custom fields{why} and a contact '
        f'can hold at most {MAX_CUSTOM_FIELDS}. Remove some fields from one of '
        'them, then merge again.'
    )


@bp.route('/contacts/merge', methods=['POST'])
def merge_preview() -> ResponseReturnValue:
    ids = selected_ids(request.form.getlist('selected'))

    back = _safe_ref(request.form.get('ref', '')) or url_for('contacts.contact_list')
    db = get_db()
    contacts = [c for c in (get_contact(db, i) for i in ids) if c]
    if len(contacts) < 2:
        flash('Select at least two contacts to merge.', 'error')
        return redirect(back)

    # The lowest id (the oldest contact) survives and keeps its own photo. The
    # choice ignores Google links: merge_contacts takes any survivor.
    survivor_id = min(c['id'] for c in contacts)
    loser_ids = [c['id'] for c in contacts if c['id'] != survivor_id]
    # Merge never deletes on Google (two-way sync spec INV-4), so the page
    # names each removed contact whose Google copy will stay (CL-0123).
    google_losers = [
        c['name'] for c in contacts
        if c['id'] != survivor_id and c['google_id']
    ]

    def distinct(key: str) -> list[str]:
        seen: list[str] = []
        for c in contacts:
            v = c[key]
            if v and v not in seen:
                seen.append(v)
        return seen

    core = {k: distinct(k) for k in ('name', 'type', 'email', 'phone', 'notes')}

    union: dict[str, dict] = {}
    for c in contacts:
        for cf in get_custom_fields(db, c['id']):
            entry = union.setdefault(
                cf['field_name'].lower(), {'name': cf['field_name'], 'values': []}
            )
            if cf['field_value'] not in entry['values']:
                entry['values'].append(cf['field_value'])
    if len(union) > MAX_CUSTOM_FIELDS:
        flash(_too_many_fields(len(union)), 'error')
        return redirect(back)

    # CL-0037: pre-fill the merge form's tags field with the union of every
    # involved contact's tags, so the survivor keeps them all by default (the
    # user can prune before confirming). `tag_union`, not `union` — the latter is
    # already bound above for the custom-field aggregation.
    # Tags past the limit are left out of the field and named on the page (CL-0162).
    tag_union = _normalize_tags(
        ', '.join(name for c in contacts for name in get_contact_tags(db, c['id'])),
        limit=None,
    )

    return render_template(
        'merge.html', contacts=contacts, survivor_id=survivor_id,
        loser_ids=loser_ids, core=core, customs=list(union.values()),
        tags_str=', '.join(tag_union[:MAX_TAGS]), dropped_tags=tag_union[MAX_TAGS:],
        max_tags=MAX_TAGS, back=back, google_losers=google_losers,
        version=contact_version(db, [c['id'] for c in contacts]),
    )


@bp.route('/contacts/merge/apply', methods=['POST'])
def merge_apply() -> ResponseReturnValue:
    db = get_db()
    # Every refusal returns to the page the merge started from (CL-0120).
    back = _safe_ref(request.form.get('ref', '')) or url_for('contacts.duplicates')
    # selected_ids leaves out anything that cannot be an id, and any repeat; the
    # merge page sends neither, so a shorter list means a tampered request.
    raw_ids = [request.form.get('survivor_id', ''), *request.form.getlist('loser_id')]
    ids = selected_ids(raw_ids)
    if len(ids) != len(raw_ids):
        flash('Invalid merge request.', 'error')
        return redirect(back)
    survivor_id, *loser_ids = ids
    version = contact_version(db, ids)
    if request.form.get('version', version) != version:
        flash('One of these contacts changed while the merge page was open, in a sync '
              'or another tab. Nothing was merged. Please choose them again.', 'error')
        return redirect(back)
    # An unknown type falls back to individual rather than failing the merge:
    # the field is a <select>, so only a tampered request sends anything else.
    ctype = request.form.get('field_type')
    chosen = {kind: (request.form.get(f'field_{kind}') or '').strip()
              for kind in ('email', 'phone')}
    fields, errors = validate_core_fields(
        ctype if ctype in VALID_CONTACT_TYPES else 'individual',
        (request.form.get('field_name') or '').strip(),
        [(chosen['email'], '')] if chosen['email'] else [],
        [(chosen['phone'], '')] if chosen['phone'] else [],
        (request.form.get('field_notes') or '').strip() or None,
        held_fields(db, ids),
    )
    if errors:
        for error in errors:
            flash(error, 'error')
        return redirect(back)

    try:
        cf_count = max(int(request.form.get('cf_count', 0)), 0)
    except ValueError:
        cf_count = 0
    # This is a loop bound taken straight from the request body, so an unbounded
    # value spun a worker thread for as long as the caller liked (CL-0067). Past
    # the cap it is refused, not clamped: a clamp dropped the later fields
    # without a word (CL-0118). The cap is the model's, so merge and the contact
    # form agree on how many custom fields a contact may carry.
    if cf_count > MAX_CUSTOM_FIELDS:
        flash(_too_many_fields(cf_count), 'error')
        return redirect(back)
    customs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for i in range(cf_count):
        name = (request.form.get(f'cf_name_{i}') or '').strip()
        value = unix_lines(request.form.get(f'cf_value_{i}') or '').strip()
        if name and value and name.lower() not in seen:
            seen.add(name.lower())
            customs.append((name, value))

    used = {n.lower() for n, _ in customs}

    # Read before merge_contacts deletes the losers. Every email and phone of any of
    # them follows the chosen one, which takes its label from its own copy among them:
    # the model drops the repeats (split_main).
    held_customs = [(cf['field_name'], cf['field_value'])
                    for i in ids for cf in get_custom_fields(db, i)]
    for kind in ('email', 'phone'):
        values = fields[f'{kind}s']
        for i in ids:
            values += contact_values(db, i, kind)
        _preserve_numbered(kind.capitalize(), values, customs, used, held_customs)
    if len(customs) > MAX_CUSTOM_FIELDS:
        flash(_too_many_fields(len(customs), numbered=True), 'error')
        return redirect(back)

    tags = _normalize_tags(request.form.get('tags', ''))
    with photos.change_lock:
        try:
            merge_contacts(db, survivor_id, loser_ids, fields, customs, tags)
        except ValueError as exc:
            flash(f'Could not merge: {exc}', 'error')
            return redirect(back)

    flash(f'Merged {len(loser_ids) + 1} contacts into one.', 'success')
    return redirect(url_for('contacts.detail', contact_id=survivor_id))
