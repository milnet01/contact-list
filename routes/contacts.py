from __future__ import annotations

import re
import sqlite3
from collections.abc import Set
from urllib.parse import urlparse

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask.typing import ResponseReturnValue
from werkzeug.datastructures import MultiDict
from werkzeug.routing import IntegerConverter, ValidationError

import phoneutil
import photos
from config import VALID_CONTACT_TYPES, Config, megabytes_text
from db import get_db
from models import (
    MAX_CF_NAME_LEN,
    MAX_CF_VALUE_LEN,
    MAX_CUSTOM_FIELDS,
    MAX_DUPLICATE_GROUP_SIZE,
    MAX_DUPLICATE_GROUPS,
    MAX_TAGS,
    MAX_UPCOMING_BIRTHDAYS,
    SORT_COLUMNS,
    ContactFilters,
    HeldFields,
    LabelledValues,
    _normalize_tags,
    add_tags,
    clear_contact_photo,
    clear_photo_source,
    contact_values,
    contact_version,
    create_contact,
    custom_value_over_cap,
    delete_contact,
    delete_contacts,
    existing_contacts,
    fields_over_cap,
    find_all_duplicates,
    find_duplicates,
    fold_key,
    get_all_tags,
    get_contact,
    get_contact_names,
    get_contact_photo_ext,
    get_contact_tags,
    get_custom_fields,
    get_edited_at,
    get_letter_counts,
    get_type_counts,
    held_fields,
    held_values,
    is_favourite,
    list_contacts,
    remove_tags,
    set_contact_photo,
    set_favourite,
    set_favourites,
    show_label,
    store_label,
    too_many_values,
    unix_lines,
    upcoming_birthdays,
    update_contact,
    valid_field_name,
)

bp = Blueprint('contacts', __name__)

_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
# No upper length here: field_over_cap holds it, with its stored-value exception.
_PHONE_RE = re.compile(r'^[\d\s\+\-\(\)\.]{3,}$')
# Search text past this is cut: SQLite refuses a LIKE pattern over 50,000 bytes,
# which made a very long search an error page (CL-0155).
_MAX_SEARCH_LEN = 200
# More than static/app.js keeps for "Recently viewed" (MAX_RECENT there).
_MAX_NAMES = 50


def _validate_custom_fields(
    form: MultiDict[str, str], held: Set[str] = frozenset(),
) -> tuple[list[tuple[str, str]], list[str]]:
    """Parse and validate custom fields from the form. Returns (custom_fields, errors).
    `held` is models.held_values of the contact being edited."""
    cf_names = form.getlist('cf_name')
    cf_values = form.getlist('cf_value')
    custom_fields: list[tuple[str, str]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for cn, cv in zip(cf_names, cf_values, strict=False):
        cn, cv = cn.strip(), unix_lines(cv).strip()
        if not (cn and cv):
            continue
        if not valid_field_name(cn):
            errors.append(
                f'Invalid field name: "{cn}" (letters, numbers, spaces, '
                f'underscores only, max {MAX_CF_NAME_LEN} chars).'
            )
        elif cn.lower() in seen:
            errors.append(f'Duplicate field name: "{cn}".')
        elif custom_value_over_cap(cv, held):
            errors.append(f'"{cn}" must be {MAX_CF_VALUE_LEN} characters or fewer.')
        else:
            seen.add(cn.lower())
            custom_fields.append((cn, cv))
    if len(custom_fields) > MAX_CUSTOM_FIELDS:
        errors.append(f'Maximum {MAX_CUSTOM_FIELDS} custom fields allowed.')
    return custom_fields, errors


def _submitted_custom_fields(form: MultiDict[str, str]) -> list[dict[str, str]]:
    """Every non-empty custom-field row as submitted, for an error re-render.

    Not the validated list: that drops the rows that failed, so the error named
    a field no longer on the page and the user's input was lost (CL-0079).
    """
    return [
        {'field_name': cn.strip(), 'field_value': cv.strip()}
        for cn, cv in zip(form.getlist('cf_name'), form.getlist('cf_value'), strict=False)
        if cn.strip() and cv.strip()
    ]


_MAX_ID = 2 ** 63 - 1  # SQLite's largest integer
_MAX_ID_DIGITS = len(str(_MAX_ID))  # checked before int(), which refuses 4300+ digits


def _row_id(digits: str) -> int | None:
    """The id written as ``digits``, or None when it is past SQLite's largest
    integer. The length is checked first because ``int`` refuses a very long
    text, and it counts leading zeros, so they go before that (CL-0160)."""
    digits = digits.lstrip('0') or '0'
    if len(digits) > _MAX_ID_DIGITS or int(digits) > _MAX_ID:
        return None
    return int(digits)


def selected_ids(raw: list[str]) -> list[int]:
    """Contact ids from a form's repeated ``selected`` field, in order, without
    repeats. Anything that is not a plain decimal number is ignored:
    ``isdecimal``, not ``isdigit``, because '²' is a digit that ``int`` refuses,
    and ``int`` alone would accept '-1' and '1_000'. A number no row can have
    is ignored too (_row_id)."""
    ids = (_row_id(v) for v in raw if v.isdecimal())
    return list(dict.fromkeys(i for i in ids if i is not None))


class RowIdConverter(IntegerConverter):
    """The ``<int:...>`` of every address: a number no row can have as its id
    matches nothing, so the page is a 404 and not a crash (CL-0161)."""

    def to_python(self, value: str) -> int:
        row_id = _row_id(value)
        if row_id is None:
            raise ValidationError
        return row_id


def validate_core_fields(
    contact_type: str, name: str, emails: LabelledValues, phones: LabelledValues,
    notes: str | None, held: HeldFields | None = None,
) -> tuple[dict, list[str]]:
    """Check and normalise the core contact fields. Returns (fields, errors). The
    `emails` and `phones` come back in the same order, the phones formatted.

    The one copy of these checks: the contact form, the merge screen and both
    imports call it, so none can write a value the form would reject (CL-0079).
    `held` is the models.held_fields whose values are not refused for their length or
    form: the contact's when editing, every contact involved when merging. A sync
    stores what Google holds, such as the phone "*111#" (models.field_over_cap,
    CL-0335).
    """
    held = held or {}
    errors: list[str] = []
    if notes:
        notes = unix_lines(notes)

    if contact_type not in VALID_CONTACT_TYPES:
        errors.append('Type must be individual or company.')
    if not name:
        errors.append('Name is required.')
    # The model enforces these for every caller (CL-0067); checking here too
    # turns a raw ValueError into a message on the form the user is looking at.
    for what, cap in fields_over_cap(name, emails, phones, notes, held):
        errors.append(f'{what} must be {cap} characters or fewer.')
    for email, _ in emails:
        if not _EMAIL_RE.match(email) and email not in held.get('email', ()):
            errors.append(f'Invalid email address: "{email[:40]}".')
    formatted = []
    for phone, label in phones:
        if _PHONE_RE.match(phone) or phone in held.get('phone', ()):
            phone = phoneutil.format_phone(phone, g.settings['phone_region'])
        else:
            errors.append(f'Invalid phone number: "{phone[:40]}".')
        formatted.append((phone, label))

    fields = {
        'type': contact_type,
        'name': name,
        'emails': list(emails),
        'phones': formatted,
        'notes': notes,
    }
    return fields, errors


# More rows than a browser may send: Flask refuses a form of more than 1000 fields.
_MAX_ROWS = 1000


def _submitted_values(form: MultiDict[str, str], kind: str) -> list[tuple[str, str]]:
    """The emails or phones of the form that are not empty, each with its label: the
    main input, then the rows. A row removed on the page leaves a gap in the numbers."""
    try:
        count = min(int(form.get(f'{kind}_count', 0)), _MAX_ROWS)
    except ValueError:
        count = 0
    rows = [(kind, f'{kind}_label'),
            *((f'{kind}_value_{i}', f'{kind}_label_{i}') for i in range(count))]
    return [(value, store_label(form.get(label, '')))
            for name, label in rows if (value := form.get(name, '').strip())]


def _validate_form(
    form: MultiDict[str, str], contact_id: int | None = None,
) -> tuple[dict, list[tuple[str, str]], list[str]]:
    """Parse and validate the contact form. Returns (fields, custom_fields, errors).
    `contact_id` is the contact being edited, whose own values are not refused."""
    db = get_db()
    ids = [contact_id] if contact_id is not None else []
    fields, errors = validate_core_fields(
        form.get('type', '').strip(),
        form.get('name', '').strip(),
        _submitted_values(form, 'email'),
        _submitted_values(form, 'phone'),
        form.get('notes', '').strip() or None,
        held_fields(db, ids),
    )
    errors.extend(too_many_values(db, fields['emails'], fields['phones'], contact_id))
    custom_fields, cf_errors = _validate_custom_fields(form, held_values(db, ids))
    errors.extend(cf_errors)
    return fields, custom_fields, errors


@bp.route('/')
def index() -> ResponseReturnValue:
    return redirect(url_for('contacts.contact_list'))


def list_filters() -> ContactFilters:
    """The list's filters from the address. Both exports read them too."""
    return {
        'search': request.args.get('q', '').strip()[:_MAX_SEARCH_LEN],
        'contact_type': request.args.get('type', '').strip(),
        'letter': request.args.get('letter', '').strip(),
        # CL-0037: repeated ?tag= params, normalized (dedup/clean) via the same
        # choke-point the write path uses.
        'tags': _normalize_tags(', '.join(request.args.getlist('tag'))),
    }


@bp.route('/contacts')
def contact_list() -> ResponseReturnValue:
    s = g.settings
    page = max(request.args.get('page', 1, type=int), 1)

    per_page_arg = request.args.get('per_page', type=int)
    per_page = per_page_arg if per_page_arg is not None else int(s['per_page'])
    per_page = max(1, min(per_page, Config.MAX_CONTACTS_PER_PAGE))

    filters = list_filters()
    tags = filters['tags'] or []

    db = get_db()
    sort = request.args.get('sort') or s['sort']
    sort_dir = request.args.get('dir') or s['sort_dir']
    # list_contacts falls back the same way; the page must mark what it did (CL-0225).
    sort = sort if sort in SORT_COLUMNS else 'name'
    sort_dir = 'desc' if sort_dir == 'desc' else 'asc'

    contacts, total = list_contacts(
        db, page, per_page, sort=sort, sort_dir=sort_dir, **filters,
    )
    # list_contacts returns only the rows and the total; the total saves a second
    # COUNT (CL-0017). Derive total_pages and clamp the page here exactly as
    # list_contacts does, or the page number shown would disagree with the rows.
    total_pages = max((total + per_page - 1) // per_page, 1)
    # When the list is unfiltered, `total` is the full contact count — seed the
    # nav-badge cache so the context processor skips its own COUNT (CL-0031). An
    # active tag filter is a filtered view, so it must not seed the badge (INV-7).
    if not any(filters.values()):
        g.contact_count = total
    page = min(max(page, 1), total_pages)
    letter_counts = get_letter_counts(db)
    type_counts = get_type_counts(db)

    return render_template(
        'contacts.html',
        contacts=contacts,
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
        search=filters['search'],
        contact_type=filters['contact_type'],
        letter=filters['letter'],
        letter_counts=letter_counts,
        sort=sort,
        sort_dir=sort_dir,
        type_counts=type_counts,
        all_tags=get_all_tags(db),
        active_tags=tags,
        active_by_key={fold_key(t): t for t in tags},
    )


@bp.route('/contacts/duplicates')
def duplicates() -> ResponseReturnValue:
    """Scan all contacts and show duplicate names, emails, and phone numbers."""
    db = get_db()
    # Ask for one group more than we show, per category, so a full page is
    # distinguishable from a truncated one. The scan reads each contact's stored
    # E.164 key (re-derived when the phone region changes), so it takes no region.
    cap = MAX_DUPLICATE_GROUPS
    dupes = find_all_duplicates(db, limit=cap + 1)
    truncated = any(len(groups) > cap for groups in dupes.values())
    dupes = {key: groups[:cap] for key, groups in dupes.items()}
    total = sum(len(groups) for groups in dupes.values())
    return render_template(
        'duplicates.html', dupes=dupes, total=total,
        truncated=truncated, cap=cap, group_cap=MAX_DUPLICATE_GROUP_SIZE,
    )


@bp.route('/contacts/birthdays')
def birthdays() -> ResponseReturnValue:
    """Contacts whose 'birthday' custom field falls within the next N days (CL-0038)."""
    db = get_db()
    try:
        days = int(request.args.get('days', 30))
    except (TypeError, ValueError):
        days = 30
    days = min(max(days, 1), 366)
    # CL-0066: one more than we will show, so a full page is distinguishable
    # from a truncated one.
    cap = MAX_UPCOMING_BIRTHDAYS
    upcoming = upcoming_birthdays(db, within_days=days, limit=cap + 1)
    truncated = len(upcoming) > cap
    upcoming = upcoming[:cap]
    return render_template(
        'birthdays.html', upcoming=upcoming, days=days,
        truncated=truncated, cap=cap,
    )


def _get_ref() -> str:
    """Get the list page URL carried through the navigation chain."""
    return request.args.get('ref', '') or request.form.get('ref', '')


def _safe_ref(ref: str) -> str:
    """Only allow local paths as return targets. Also used by routes/merge.py.

    Rejects protocol-relative URLs (``//host``) and the backslash variant
    (``/\\host``) that browsers normalise to ``//host`` — both would otherwise
    redirect off-site. Also rejects any control character (CR/LF etc.) so the
    value can never carry a header-splitting payload.
    """
    if (
        ref.startswith('/')
        and not ref.startswith('//')
        and '\\' not in ref
        and ref.isprintable()
    ):
        return ref
    return ''


@bp.route('/contacts/new')
def new_contact() -> ResponseReturnValue:
    ref = _safe_ref(_get_ref())
    return render_template(
        'contact_form.html', contact=None, custom_fields=[], editing=False,
        emails=[], phones=[], ref=ref, default_type=g.settings['default_type'], tags_str='',
    )


def _photo_again() -> list[str]:
    """For a refused form: a browser never sends back the file that was chosen."""
    photo = request.files.get('photo')
    return ['Please choose the photo again.'] if photo and photo.filename else []


def _apply_photo(db: sqlite3.Connection, contact_id: int) -> None:
    """Apply a photo upload or removal from the current request to a contact.

    Upload wins over remove: if a new file is present it is stored (ignoring
    remove_photo); otherwise a ticked remove_photo clears the photo. A bad
    upload flashes a friendly error but never blocks saving the contact.
    """
    stale_ext: str | None = None    # a photo this change replaces or removes
    with photos.change_lock:    # a sync may be storing this contact's photo (CL-0294)
        # The write lock keeps the contact from going to the trash meanwhile. Its
        # photo there must not be replaced, nor one be stored that nothing names.
        db.execute('BEGIN IMMEDIATE')
        if get_contact(db, contact_id) is None:
            db.rollback()
            return
        file = request.files.get('photo')
        if file and file.filename:
            old_ext = get_contact_photo_ext(db, contact_id)
            # Read one byte past the cap so an oversize body is detectable without
            # buffering the whole stream; save_photo rejects len > MAX_PHOTO_BYTES.
            data = file.read(photos.MAX_PHOTO_BYTES + 1)
            try:
                ext = photos.save_photo(current_app.config, contact_id, data)
            except ValueError:
                limit = megabytes_text(photos.MAX_PHOTO_BYTES)
                flash(f'Photo must be a JPEG, PNG, GIF or WebP under {limit}.', 'error')
            except OSError:
                # A full disk or an unwritable PHOTOS_DIR must not become a 500 after
                # the contact is written: tell the user the contact was saved.
                current_app.logger.exception('Could not store photo for contact %s', contact_id)
                flash('Contact saved, but the photo could not be stored.', 'error')
            else:
                set_contact_photo(db, contact_id, ext)
                # No longer Google's photo, so the next sync must not skip it (CL-0088).
                clear_photo_source(db, contact_id)
                if old_ext != ext:
                    stale_ext = old_ext
        elif request.form.get('remove_photo'):
            stale_ext = clear_contact_photo(db, contact_id)
            clear_photo_source(db, contact_id)
        # set_contact_photo / clear_contact_photo no longer commit themselves (they
        # run inside the Google-sync savepoint too — CL-0045); the manual route owns
        # the commit. A no-op branch above makes this a harmless flush.
        db.commit()
        photos.discard_photo(current_app.config, contact_id, stale_ext)


@bp.route('/contacts/<int:contact_id>/photo')
def photo(contact_id: int) -> ResponseReturnValue:
    db = get_db()
    ext = get_contact_photo_ext(db, contact_id)
    if not ext:
        abort(404)
    # Serve the 256 px thumbnail (CL-0035), lazily generating it from the
    # original if missing and falling back to the full-size original if it can't
    # be made. avatar_filename returns a basename built from the int id + our own
    # allow-listed ext (no request string), so send_from_directory still rejects
    # any escaping path and 404s a missing file. max_age lets browsers cache
    # avatars for a day instead of revalidating on every navigation; the
    # ETag/Last-Modified send_file sets still allow conditional revalidation once
    # the cache entry expires.
    filename = photos.avatar_filename(current_app.config, contact_id, ext)
    return send_from_directory(
        current_app.config['PHOTOS_DIR'],
        filename,
        mimetype=photos.mime_for_ext(ext),
        max_age=86400,
    )


@bp.route('/contacts', methods=['POST'])
def create() -> ResponseReturnValue:
    ref = _safe_ref(_get_ref())
    fields, custom_fields, errors = _validate_form(request.form)

    if errors:
        return render_template(
            'contact_form.html',
            contact=fields,
            emails=fields['emails'],
            phones=fields['phones'],
            custom_fields=_submitted_custom_fields(request.form),
            editing=False,
            errors=[*errors, *_photo_again()],
            ref=ref,
            tags_str=request.form.get('tags', ''),
        ), 400

    db = get_db()
    # find_duplicates takes no region: it reads the stored setting, the region
    # the stored phone keys were derived under.
    for warning in find_duplicates(db, fields['name'], [p for p, _ in fields['phones']]):
        flash(f'Note: {warning}', 'warning')

    contact_id = create_contact(
        db, fields['type'], fields['name'],
        fields['emails'], fields['phones'], fields['notes'],
        custom_fields, _normalize_tags(request.form.get('tags', '')),
    )
    _apply_photo(db, contact_id)
    return redirect(url_for('contacts.detail', contact_id=contact_id, ref=ref))


@bp.route('/contacts/names')
def names() -> ResponseReturnValue:
    """The current name of each `selected` contact that still exists, as JSON
    keyed by id. static/app.js keeps "Recently viewed" true with it (CL-0192)."""
    ids = selected_ids(request.args.getlist('selected'))[:_MAX_NAMES]
    return {str(cid): name for cid, name in get_contact_names(get_db(), ids).items()}


@bp.route('/contacts/<int:contact_id>')
def detail(contact_id: int) -> ResponseReturnValue:
    db = get_db()
    contact = get_contact(db, contact_id)
    if not contact:
        abort(404)
    cfs = get_custom_fields(db, contact_id)
    # Carry ref from query param, or capture from referrer if arriving from list
    ref = _safe_ref(_get_ref())
    if not ref:
        referrer = request.referrer or ''
        parsed = urlparse(referrer)
        if parsed.path == '/contacts' and parsed.query:
            ref = f'{parsed.path}?{parsed.query}'
    list_url = ref or url_for('contacts.contact_list')
    photo_ext = get_contact_photo_ext(db, contact_id)
    return render_template(
        'contact_detail.html', contact=contact, custom_fields=cfs,
        emails=contact_values(db, contact_id, 'email'),
        phones=contact_values(db, contact_id, 'phone'),
        ref=ref, list_url=list_url, photo_ext=photo_ext,
        edited_at=get_edited_at(db, contact_id),
        is_favourite=is_favourite(db, contact_id),
        tags=get_contact_tags(db, contact_id),
    )


@bp.route('/contacts/<int:contact_id>/edit')
def edit(contact_id: int) -> ResponseReturnValue:
    db = get_db()
    contact = get_contact(db, contact_id)
    if not contact:
        abort(404)
    cfs = get_custom_fields(db, contact_id)
    ref = _safe_ref(_get_ref())
    photo_ext = get_contact_photo_ext(db, contact_id)
    return render_template(
        'contact_form.html', contact=contact, custom_fields=cfs, editing=True,
        emails=contact_values(db, contact_id, 'email'),
        phones=contact_values(db, contact_id, 'phone'),
        ref=ref, photo_ext=photo_ext,
        tags_str=', '.join(get_contact_tags(db, contact_id)),
        version=contact_version(db, [contact_id]),
    )


def _numbered(kind: str, values: LabelledValues) -> dict[str, str]:
    """{'Email': 'a@example.com (Work)', 'Email 2': ...}, for _changed_meanwhile."""
    return {
        kind.capitalize() + (f' {n}' if n > 1 else ''):
            value + (f' ({show_label(label)})' if label else '')
        for n, (value, label) in enumerate(values, start=1)}


def _changed_meanwhile(
    db: sqlite3.Connection, contact: sqlite3.Row, fields: dict,
    custom_fields: list[tuple[str, str]],
) -> list[str]:
    """The message for a form opened before the contact last changed, naming what
    is stored now and differs from the form (CL-0339)."""
    core = ('type', 'name', 'notes')
    now = {key.capitalize(): contact[key] for key in core}
    form = {key.capitalize(): fields[key] for key in core}
    for kind in ('email', 'phone'):
        now |= _numbered(kind, contact_values(db, contact['id'], kind))
        form |= _numbered(kind, fields[f'{kind}s'])
    now |= {cf['field_name']: cf['field_value'] for cf in get_custom_fields(db, contact['id'])}
    now['Tags'] = ', '.join(get_contact_tags(db, contact['id']))
    form |= dict(custom_fields)
    form['Tags'] = ', '.join(sorted(_normalize_tags(request.form.get('tags', '')),
                                    key=str.casefold))
    return [
        'This contact changed while the form was open, in a sync or another tab. '
        'Nothing is saved yet. Save again to keep what the form says, or Cancel to '
        'keep the contact as it is now.',
        *(f'{label} is now: {now.get(label) or "(empty)"}' for label in {**now, **form}
          if (now.get(label) or '') != (form.get(label) or '')),
    ]


@bp.route('/contacts/<int:contact_id>', methods=['POST'])
def update(contact_id: int) -> ResponseReturnValue:
    db = get_db()
    contact = get_contact(db, contact_id)
    if not contact:
        abort(404)

    ref = _safe_ref(_get_ref())
    fields, custom_fields, errors = _validate_form(request.form, contact_id)

    version = contact_version(db, [contact_id])
    opened = request.form.get('version', version)
    if not errors and opened != version:
        errors, opened = _changed_meanwhile(db, contact, fields, custom_fields), version

    if errors:
        return render_template(
            'contact_form.html',
            contact={**fields, 'id': contact_id},
            emails=fields['emails'],
            phones=fields['phones'],
            custom_fields=_submitted_custom_fields(request.form),
            editing=True,
            errors=[*errors, *_photo_again()],
            ref=ref,
            tags_str=request.form.get('tags', ''),
            # Without these the photo preview and the Remove checkbox vanish,
            # and a ticked Remove is lost on resubmit (CL-0079).
            photo_ext=get_contact_photo_ext(db, contact_id),
            remove_photo=bool(request.form.get('remove_photo')),
            version=opened,
        ), 400

    update_contact(
        db, contact_id, fields['type'], fields['name'],
        fields['emails'], fields['phones'], fields['notes'],
        custom_fields, _normalize_tags(request.form.get('tags', '')),
    )
    _apply_photo(db, contact_id)
    return redirect(url_for('contacts.detail', contact_id=contact_id, ref=ref))


def bulk_return() -> str:
    """The page a bulk action's form came from, or the contact list."""
    return _safe_ref(request.form.get('ref', '')) or url_for('contacts.contact_list')


def bulk_selection() -> list[int]:
    """The contacts ticked in a bulk action's form that exist. When there are
    none, or too many, says so on the next page and returns none."""
    try:
        ids = existing_contacts(get_db(), selected_ids(request.form.getlist('selected')))
    except ValueError as exc:
        flash(f'Too many contacts selected. {exc}.', 'error')
        return []
    if not ids:
        flash('No contacts selected.', 'error')
    return ids


def contacts_text(count: int) -> str:
    return f'{count} contact{"s" if count != 1 else ""}'


@bp.route('/contacts/bulk-tag', methods=['POST'])
def bulk_tag() -> ResponseReturnValue:
    """Add the typed tags to the ticked contacts, or take them off when
    `tag_action` is `remove` (CL-0303)."""
    ids = bulk_selection()
    if not ids:
        return redirect(bulk_return())
    tags = _normalize_tags(request.form.get('tag_names', ''))
    if not tags:
        flash('Type a tag first.', 'error')
    elif request.form.get('tag_action') == 'remove':
        had = remove_tags(get_db(), ids, tags)
        if had:
            flash(f'Untagged {contacts_text(had)}.', 'success')
        else:
            flash('None of the selected contacts had that tag.', 'warning')
    else:
        short = add_tags(get_db(), ids, tags)
        if short < len(ids):
            flash(f'Tagged {contacts_text(len(ids) - short)}.', 'success')
        if short:
            flash(f'{contacts_text(short)} could not take every tag: '
                  f'a contact can have at most {MAX_TAGS}.', 'warning')
    return redirect(bulk_return())


@bp.route('/contacts/bulk-favourite', methods=['POST'])
def bulk_favourite() -> ResponseReturnValue:
    """Star the ticked contacts, or un-star them: `favourite` as in
    toggle_favourite (CL-0303)."""
    ids = bulk_selection()
    if ids:
        favourite = request.form.get('favourite') == '1'
        set_favourites(get_db(), ids, favourite)
        flash(f'{"Starred" if favourite else "Unstarred"} {contacts_text(len(ids))}.', 'success')
    return redirect(bulk_return())


@bp.route('/contacts/bulk-delete', methods=['POST'])
def bulk_delete() -> ResponseReturnValue:
    ids = request.form.getlist('selected')
    redirect_to = bulk_return()
    if not ids:
        flash('No contacts selected.', 'error')
        return redirect(redirect_to)
    int_ids = selected_ids(ids)
    with photos.change_lock:
        try:
            deleted = delete_contacts(get_db(), int_ids)
        except ValueError as exc:
            flash(f'Too many contacts selected. {exc}.', 'error')
            return redirect(redirect_to)
    flash(f'Moved {contacts_text(deleted)} to the trash.', 'success')
    return redirect(redirect_to)


@bp.route('/contacts/<int:contact_id>/delete', methods=['POST'])
def delete(contact_id: int) -> ResponseReturnValue:
    db = get_db()
    contact = get_contact(db, contact_id)
    if not contact:
        abort(404)
    with photos.change_lock:
        delete_contact(db, contact_id)
    flash(f'Moved {contacts_text(1)} to the trash.', 'success')
    ref = _safe_ref(_get_ref())
    if ref:
        return redirect(ref)
    return redirect(url_for('contacts.contact_list'))


@bp.route('/contacts/<int:contact_id>/favourite', methods=['POST'])
def toggle_favourite(contact_id: int) -> ResponseReturnValue:
    """Star / un-star a contact (CL-0039). Sets the posted desired end-state
    (`favourite=1` stars, anything else un-stars); returns to the carried list
    `ref` or, when none, back to the contact's detail page."""
    db = get_db()
    if not get_contact(db, contact_id):
        abort(404)
    set_favourite(db, contact_id, request.form.get('favourite') == '1')
    ref = _safe_ref(_get_ref())
    if ref:
        return redirect(ref)
    return redirect(url_for('contacts.detail', contact_id=contact_id))
