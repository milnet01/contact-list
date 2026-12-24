"""The Trash page: deleted contacts, kept for 30 days (CL-0300).

These views attach to the shared ``contacts`` blueprint, as routes/merge.py's do.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from flask import current_app, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue

import photos
from db import get_db
from models import (
    TRASH_DAYS,
    contact_values,
    count_trash,
    delete_trashed,
    empty_trash,
    find_duplicates,
    get_contact,
    list_trash,
    restore_contacts,
)
from routes.contacts import bp, contacts_text, selected_ids

_PER_PAGE = 200
_NAMES_SHOWN = 3    # the message travels in the session cookie, which is small


def _delete_for_good(
    config: Mapping[str, Any], delete: Callable[[], list[tuple[int, str | None]]],
) -> int:
    """Run a delete from the trash, then remove the photo files of what it returns."""
    with photos.change_lock:
        gone = delete()
        for contact_id, ext in gone:
            photos.discard_photo(config, contact_id, ext)
    return len(gone)


def purge_trash(config: Mapping[str, Any], db: sqlite3.Connection) -> None:
    """Delete for good what has been in the trash for TRASH_DAYS."""
    _delete_for_good(config, lambda: empty_trash(db, older_than_days=TRASH_DAYS))


@bp.route('/contacts/trash')
def trash() -> ResponseReturnValue:
    db = get_db()
    purge_trash(current_app.config, db)
    total = count_trash(db)
    pages = max(1, -(-total // _PER_PAGE))
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    return render_template(
        'trash.html', contacts=list_trash(db, page, _PER_PAGE), total=total,
        page=page, total_pages=pages, days=TRASH_DAYS)


def _already_here_text(names: list[str]) -> str:
    if len(names) > _NAMES_SHOWN:
        return (f'{len(names)} of the contacts are already in your contacts, '
                'so they were not restored.')
    return ' '.join(f'{name[:40]} is already in your contacts, so it was not restored.'
                    for name in names)


@bp.route('/contacts/trash/restore', methods=['POST'])
def trash_restore() -> ResponseReturnValue:
    ids = selected_ids(request.form.getlist('selected'))
    if not ids:
        flash('No contacts selected.', 'error')
        return redirect(url_for('contacts.trash'))
    db = get_db()
    with photos.change_lock:
        restored, already_here = restore_contacts(
            db, ids, lambda i, ext: photos.photo_file_exists(current_app.config, i, ext))
    if restored:
        text = f'Restored {contacts_text(len(restored))}.'
        contacts = [c for c in (get_contact(db, i) for i in restored) if c]
        if any(find_duplicates(db, c['name'], [p for p, _ in contact_values(db, c['id'], 'phone')],
                               c['id']) for c in contacts):
            text += ' Some may now be here twice: see Duplicates.'
        flash(text, 'success')
    if already_here:
        flash(_already_here_text(already_here), 'warning')
    return redirect(url_for('contacts.trash'))


@bp.route('/contacts/trash/delete', methods=['POST'])
def trash_delete() -> ResponseReturnValue:
    ids = selected_ids(request.form.getlist('selected'))
    if not ids:
        flash('No contacts selected.', 'error')
        return redirect(url_for('contacts.trash'))
    db = get_db()
    gone = _delete_for_good(current_app.config, lambda: delete_trashed(db, ids))
    flash(f'Deleted {contacts_text(gone)} for good.', 'success')
    return redirect(url_for('contacts.trash'))


@bp.route('/contacts/trash/empty', methods=['POST'])
def trash_empty() -> ResponseReturnValue:
    db = get_db()
    gone = _delete_for_good(current_app.config, lambda: empty_trash(db))
    flash(f'Deleted {contacts_text(gone)} for good.', 'success')
    return redirect(url_for('contacts.trash'))
