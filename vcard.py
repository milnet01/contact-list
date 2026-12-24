"""Minimal hand-rolled vCard 3.0/4.0 parser and emitter (CL-0023).

Our contact record is small (one name, some emails and phones, plus custom
fields), and vCard is a line-based text format, so a dedicated library would be
more surface area than value. Export writes vCard 3.0; import reads 3.0 and 4.0,
plus vCard 2.1's quoted-printable values (CL-0075). The birthday, address and
organization custom fields travel as the standard BDAY, ADR and ORG so other
apps read them; every other custom field round-trips via
`X-CL;X-LABEL=<name>:<value>`. Custom-field names are constrained to a
param-safe character set, so X-LABEL needs no quoting. Tags travel as the
standard CATEGORIES (CL-0302). The label of an email or phone is a TYPE where
vCard has one for it, else the X-ABLabel line that Apple and Google write (CL-0299).
"""

from __future__ import annotations

import codecs
import quopri
import re
from collections.abc import Iterable, Iterator

from models import (
    _BIRTHDAY_RE,
    STANDARD_CUSTOM_FIELDS,
    classify_contact_type,
    show_label,
    store_label,
    unix_lines,
    valid_field_name,
)

# The property each of STANDARD_CUSTOM_FIELDS travels as (CL-0075).
_STANDARD_FIELDS = dict(zip(STANDARD_CUSTOM_FIELDS, ('BDAY', 'ADR', 'ORG'), strict=True))
# The TYPE of a label (models.LABELS). A label not here is written as X-ABLabel.
_LABEL_TYPES = {
    'home': 'HOME', 'work': 'WORK', 'mobile': 'CELL',
    'homeFax': 'HOME,FAX', 'workFax': 'WORK,FAX', 'pager': 'PAGER',
}
# Read back in this order: a TYPE often names more than one thing.
_TYPE_LABELS = (
    ({'home', 'fax'}, 'homeFax'), ({'work', 'fax'}, 'workFax'), ({'pager'}, 'pager'),
    ({'cell'}, 'mobile'), ({'home'}, 'home'), ({'work'}, 'work'),
    ({'main'}, 'main'), ({'other'}, 'other'),
)
_APPLE_LABEL_RE = re.compile(r'_\$!<(.*)>!\$_')
_FOLD_OCTETS = 75  # RFC 6350 §3.2
# BDAY forms read on import: YYYY-MM-DD, YYYYMMDD, --MM-DD, --MMDD.
_BDAY_IN_RE = re.compile(r'(\d{4})-?(\d{2})-?(\d{2})|--(\d{2})-?(\d{2})')


def _escape(value: str) -> str:
    """Escape a property value per RFC 6350/2426 (backslash first).

    Every CR is folded to LF before LF is escaped: a CR written as it stands ends
    the line, which cuts a note short and lets imported text add whole cards
    (import-merge spec INV-2).
    """
    return (
        value.replace('\\', '\\\\')
        .replace('\r\n', '\n')
        .replace('\r', '\n')
        .replace('\n', '\\n')
        .replace(',', '\\,')
        .replace(';', '\\;')
    )


def _unescape(value: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(value):
        c = value[i]
        if c == '\\' and i + 1 < len(value):
            nxt = value[i + 1]
            out.append({'n': '\n', 'N': '\n', ',': ',', ';': ';', '\\': '\\'}.get(nxt, nxt))
            i += 2
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _split_structured(value: str, separator: str = ';') -> list[str]:
    """Split a structured value (N, ADR, ORG) on unescaped ';', or a list value
    (CATEGORIES) on unescaped ','."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(value):
        c = value[i]
        if c == '\\' and i + 1 < len(value):
            buf.append(value[i:i + 2])
            i += 2
        elif c == separator:
            parts.append(''.join(buf))
            buf = []
            i += 1
        else:
            buf.append(c)
            i += 1
    parts.append(''.join(buf))
    return parts


def _fold(line: str) -> str:
    """Fold a content line to at most 75 octets per physical line (RFC 6350
    §3.2): CRLF plus one space before each continuation, never splitting a
    multi-byte UTF-8 character."""
    if len(line.encode('utf-8')) <= _FOLD_OCTETS:
        return line
    pieces: list[str] = []
    buf = ''
    size = 0
    limit = _FOLD_OCTETS
    for ch in line:
        width = len(ch.encode('utf-8'))
        if size + width > limit:
            pieces.append(buf)
            buf, size = '', 0
            limit = _FOLD_OCTETS - 1  # the leading space counts
        buf += ch
        size += width
    pieces.append(buf)
    return '\r\n '.join(pieces)


def _standard_property(name: str, value: str, contact_type: str | None) -> str | None:
    """The BDAY/ADR/ORG line for a custom field, or None when it stays X-CL."""
    prop = _STANDARD_FIELDS.get(name.lower())
    if prop == 'BDAY':
        match = _BIRTHDAY_RE.fullmatch(value)
        if not match:
            return None
        year, month, day = match.groups()
        date = f'{year}-{month}-{day}' if year else f'--{month}-{day}'
        return f'BDAY;X-LABEL={name}:{date}'
    if prop == 'ADR':
        return f'ADR;X-LABEL={name}:;;{_escape(value)};;;;'
    if prop == 'ORG' and contact_type != 'company':
        # A company's ORG is its own name, so its organization field stays X-CL.
        return f'ORG;X-LABEL={name}:{_escape(value)}'
    return None


def _value_lines(contact: dict) -> list[str]:
    """The EMAIL and TEL lines, main ones first, each with its label (CL-0299)."""
    lines: list[str] = []
    groups = 0
    for prop, values in (('EMAIL', contact['emails']), ('TEL', contact['phones'])):
        for value, label in values:
            kind = _LABEL_TYPES.get(label)
            if kind or not label:
                lines.append(f'{prop}{f";TYPE={kind}" if kind else ""}:{_escape(value)}')
                continue
            groups += 1
            lines.append(f'item{groups}.{prop}:{_escape(value)}')
            lines.append(f'item{groups}.X-ABLabel:{_escape(show_label(label))}')
    return lines


def iter_emit(contacts: Iterable[dict]) -> Iterator[str]:
    """Yield one serialised vCard 3.0 per contact, CRLF-terminated, so an export can
    stream card by card (CL-0067). Each contact is a dict with keys type, name,
    emails and phones (lists of (value, label), main one first), notes,
    custom_fields (list of (name, value)) and tags (list)."""
    for c in contacts:
        name = c['name']
        lines = ['BEGIN:VCARD', 'VERSION:3.0', f'FN:{_escape(name)}']
        if c.get('type') == 'company':
            # RFC 2426 makes N required in 3.0; empty parts keep it a company.
            lines.append('N:;;;;')
            lines.append(f'ORG:{_escape(name)}')
        else:
            # Family name is the last word, given the rest: other apps sort and
            # display by N, while our own import reads FN first (CL-0093).
            *given, family = name.split() or ['']
            if not given:
                given, family = [family], ''
            lines.append(f'N:{_escape(family)};{_escape(" ".join(given))};;;')
        lines += _value_lines(c)
        if c.get('notes'):
            lines.append(f'NOTE:{_escape(c["notes"])}')
        for fn, fv in c.get('custom_fields', []):
            # Field names are already [A-Za-z0-9_ ] — all vCard param SAFE-CHARs
            # — so X-LABEL needs no quoting/escaping.
            lines.append(
                _standard_property(fn, fv, c.get('type'))
                or f'X-CL;X-LABEL={fn}:{_escape(fv)}'
            )
        if c.get('tags'):
            lines.append('CATEGORIES:' + ','.join(_escape(t) for t in c['tags']))
        lines.append('END:VCARD')
        yield ''.join(_fold(line) + '\r\n' for line in lines)


def _finalize(card: dict) -> dict | None:
    """Turn accumulated properties into a contact dict, or None to skip."""
    name = (card['fn'] or '').strip()
    if not name and card['n_raw'] is not None:
        parts = [_unescape(p) for p in _split_structured(card['n_raw'])]
        family = parts[0] if len(parts) > 0 else ''
        given = parts[1] if len(parts) > 1 else ''
        name = ' '.join(x for x in (given, family) if x).strip()
    if not name:
        return None

    has_personal_name = bool(card['n_given'] or card['n_family'])
    # A vCard can also say outright that it is an organization.
    contact_type = 'company' if card['kind'] == 'org' else classify_contact_type(
        card['org'], has_personal_name)

    def labelled(values: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
        return [(value.strip(), card['labels'].get(group) or label)
                for value, label, group in values if value.strip()]

    standard: list[tuple[str, str]] = []
    if card['bday'] is not None:
        standard.append((card['bday'][0], _normalise_bday(card['bday'][1])))
    if card['adr'] is not None:
        address = _join_structured(card['adr'][1])
        if address:
            standard.append((card['adr'][0], address))
    if card['org'] and card['org_label'] and contact_type != 'company':
        standard.append((card['org_label'], card['org']))
    # A standard property beats an X-CL of the same name, compared as
    # idx_cf_unique compares them, so the pair cannot collide on insert.
    taken = {n.lower() for n, _ in standard}
    private = [(n, v) for n, v in card['custom'] if n.lower() not in taken]

    return {
        'type': contact_type,
        'name': name,
        'emails': labelled(card['emails']),
        'phones': labelled(card['phones']),
        'notes': card['notes'],
        'custom_fields': standard + private,
        'tags': card['tags'],
    }


def _normalise_bday(raw: str) -> str:
    """A BDAY value in the app's stored form (YYYY-MM-DD or MM-DD), or the raw
    text when it is not a date form this reads. A trailing time is dropped."""
    value = raw.strip().split('T', 1)[0]
    match = _BDAY_IN_RE.fullmatch(value)
    if not match:
        return raw.strip()
    year, month, day, ymonth, yday = match.groups()
    return f'{year}-{month}-{day}' if year else f'{ymonth}-{yday}'


def _param_value(params: list[str], key: str) -> str | None:
    """The value of the parameter named `key`, in any letter case."""
    for p in params:
        if p.upper().startswith(key.upper() + '='):
            return p[len(key) + 1:]
    return None


def _is_quoted_printable(params: list[str]) -> bool:
    # 3.0 spells it ENCODING=QUOTED-PRINTABLE; 2.1 allows the bare token.
    return any(p.upper() in ('ENCODING=QUOTED-PRINTABLE', 'QUOTED-PRINTABLE') for p in params)


# A quoted parameter value may hold ':' and ';' (RFC 6350 §3.3).
_HEAD_RE = re.compile(r'(?:[^":]++|"[^"]*+")*+(?=:)')
_SEGMENT_RE = re.compile(r'(?:"[^"]*"|[^;])+')


def _split_line(line: str) -> tuple[list[str], str]:
    """([property, *parameters], value) of a content line that holds a ':'."""
    match = _HEAD_RE.match(line)
    end = match.end() if match else line.index(':')     # a quote that never closes
    return _SEGMENT_RE.findall(line[:end]) or [''], line[end + 1:]


def _head_params(line: str) -> list[str]:
    return _split_line(line)[0][1:] if ':' in line else []


# The character sets real address books use, by Python's names for them. Any
# other is read as UTF-8: some of Python's codecs take very long.
_CHARSETS = frozenset({
    'utf-8', 'utf-16', 'ascii', 'big5', 'gb2312', 'gbk', 'gb18030', 'shift_jis', 'cp932',
    'euc_jp', 'iso2022_jp', 'euc_kr', 'cp949', 'koi8-r', 'koi8-u', 'mac-roman',
})


def _known_charset(name: str) -> bool:
    try:
        found = codecs.lookup(name).name
    except (LookupError, ValueError):       # ValueError: a name with a NUL in it
        return False
    return found in _CHARSETS or found.startswith(('iso8859-', 'cp125'))


def _decode_quoted_printable(value: str, params: list[str]) -> str:
    raw = quopri.decodestring(value.encode('utf-8'))
    charset = _param_value(params, 'CHARSET') or ''
    try:
        text = raw.decode(charset if _known_charset(charset) else 'utf-8', errors='replace')
        text.encode('utf-8')  # half a character decodes, but cannot be stored
        return text
    except ValueError:      # UnicodeError is one (CL-0152)
        return raw.decode('utf-8', errors='replace')


def _label(params: list[str], default: str) -> str:
    """The X-LABEL param's name when it is a valid field name, else ``default``
    -- a label from another app is not trusted to pass validation
    (import-merge spec INV-4)."""
    label = _param_value(params, 'X-LABEL')
    return label if label and valid_field_name(label) else default


def _type_label(params: list[str]) -> str:
    """The label a TYPE stands for, or '' when it says nothing the app shows, such as
    VOICE. A card may repeat TYPE, or list several in one; 2.1 writes them bare."""
    types: set[str] = set()
    for param in params:
        key, equals, value = param.partition('=')
        if not equals or key.upper() == 'TYPE':
            types.update((value if equals else key).strip('"').lower().split(','))
    return next((label for wanted, label in _TYPE_LABELS if wanted <= types), '')


def _custom_label(text: str) -> str:
    """The label an X-ABLabel line gives. Apple wraps its own words: _$!<Mobile>!$_"""
    wrapped = _APPLE_LABEL_RE.fullmatch(text.strip())
    return store_label(wrapped[1] if wrapped else text)


# A property's name and parameters are looked for in this much of a line.
_MAX_HEAD = 2000


def _unfold(text: str) -> list[str]:
    """Split a vCard document into logical content lines. A line starting with
    space/tab continues the previous line, and a quoted-printable line ending
    in '=' (a soft break) continues onto the next line, which has no leading
    space."""
    lines: list[str] = []
    pieces: list[str] = []      # of the line being read; joined once, or a long one is slow
    quoted_printable: bool | None = None       # of that line, once asked
    for raw in unix_lines(text).split('\n'):
        if pieces and pieces[-1].endswith('='):
            if quoted_printable is None:
                line = ''.join(pieces)
                if ':' in line or len(line) > _MAX_HEAD:
                    quoted_printable = _is_quoted_printable(_head_params(line))
            if quoted_printable:
                pieces[-1] = pieces[-1][:-1]
                pieces.append(raw)
                continue
        if raw[:1] in (' ', '\t') and pieces:
            pieces.append(raw[1:])
        else:
            if pieces:
                lines.append(''.join(pieces))
            pieces, quoted_printable = [raw], None
    lines.append(''.join(pieces))
    return lines


def _join_structured(value: str) -> str:
    """A raw structured value's non-empty parts as one line: 'Acme;Sales' reads
    'Acme, Sales'."""
    parts = [_unescape(p).strip() for p in _split_structured(value)]
    return ', '.join(p for p in parts if p)


def _split_tel_uri(value: str) -> tuple[str, str | None]:
    """(number, extension) from a TEL value. vCard 4.0 writes a phone as a URI,
    'tel:+1-555-555-5555;ext=12', which the contact form refuses (CL-0151). Any
    other value comes back unchanged, with no extension."""
    if not value.lower().startswith('tel:'):
        return value, None
    number, *params = value[len('tel:'):].split(';')
    return number, _param_value(params, 'EXT')


def count_cards(text: str) -> int:
    """How many cards the document starts, read line by line as ``parse`` reads
    it. Less len(parse(text)), it is the number of cards parse skipped."""
    return sum(1 for line in _unfold(text) if line.upper().startswith('BEGIN:VCARD'))


def parse(text: str) -> list[dict]:
    """Parse a vCard 3.0/4.0 document into contact dicts. Cards with no usable
    name, and a card with no END:VCARD, are skipped.

    While a card is read it is a dict of raw properties, which _finalize turns
    into the contact. Its keys:
      fn, n_raw     FN text, unescaped; the raw N value (re-split by _finalize).
      n_given,
      n_family      the N parts, unescaped; decide company vs. person.
      org           ORG parts joined with ', '; org_label is its custom-field name.
      kind          KIND, lower-cased.
      notes         NOTE text, unescaped.
      bday          (label, unescaped value); _finalize normalises the value.
      adr           (label, RAW value); _finalize splits and unescapes it.
      emails,
      phones        (unescaped value, its TYPE's label, its group) in file order.
      labels        X-ABLabel text by group; it wins over the TYPE.
      custom        (label, unescaped value) per X-CL line or phone extension.
      tags          unescaped CATEGORIES values, of every such line.
    A single-valued property keeps its first occurrence for ORG, BDAY and ADR
    and its last for FN, N, KIND and NOTE; a line is read once and not compared.
    """
    lines = _unfold(text)

    cards: list[dict] = []
    card: dict | None = None
    for line in lines:
        if not line.strip():
            continue
        upper = line.upper()
        if upper.startswith('BEGIN:VCARD'):
            card = {
                'fn': None, 'n_raw': None, 'n_given': '', 'n_family': '',
                'org': None, 'org_label': None, 'kind': None, 'notes': None,
                'bday': None, 'adr': None,
                'emails': [], 'phones': [], 'labels': {}, 'custom': [], 'tags': [],
            }
            continue
        if upper.startswith('END:VCARD'):
            if card is not None:
                finalised = _finalize(card)
                if finalised is not None:
                    cards.append(finalised)
            card = None
            continue
        if card is None or ':' not in line:
            continue

        segments, value = _split_line(line)
        # RFC 6350 §3.3 allows a group prefix on a content line:
        # [group "."] name *(";" param) ":" value. Google Contacts and Apple
        # both emit grouped properties for custom-labelled entries
        # (item1.EMAIL;TYPE=INTERNET:..., item2.TEL:...). Without the strip,
        # "ITEM1.EMAIL" matched no branch below and the property was dropped
        # silently -- losing exactly the emails and phones that carried a
        # custom label from a real phone or Google export.
        group, _, prop = segments[0].upper().rpartition('.')
        params = segments[1:]
        if _is_quoted_printable(params):
            value = _decode_quoted_printable(value, params)

        if prop == 'FN':
            card['fn'] = _unescape(value)
        elif prop == 'N':
            card['n_raw'] = value
            parts = [_unescape(p) for p in _split_structured(value)]
            card['n_family'] = parts[0] if len(parts) > 0 else ''
            card['n_given'] = parts[1] if len(parts) > 1 else ''
        elif prop == 'ORG':
            if card['org'] is None:
                card['org'] = _join_structured(value)
                card['org_label'] = _label(params, 'organization')
        elif prop == 'BDAY':
            if card['bday'] is None:
                card['bday'] = (_label(params, 'birthday'), _unescape(value))
        elif prop == 'ADR':
            if card['adr'] is None:
                card['adr'] = (_label(params, 'address'), value)
        elif prop == 'KIND':
            card['kind'] = _unescape(value).strip().lower()
        elif prop == 'EMAIL':
            card['emails'].append((_unescape(value), _type_label(params), group))
        elif prop == 'TEL':
            number, extension = _split_tel_uri(_unescape(value))
            card['phones'].append((number, _type_label(params), group))
            if extension:
                card['custom'].append(('Phone extension', extension))
        elif prop == 'X-ABLABEL' and group:
            card['labels'][group] = _custom_label(_unescape(value))
        elif prop == 'NOTE':
            card['notes'] = _unescape(value)
        elif prop == 'CATEGORIES':
            card['tags'] += [_unescape(t) for t in _split_structured(value, ',')]
        elif prop == 'X-CL':
            # Not _label: the route sanitises a name from another app.
            label = _param_value(params, 'X-LABEL')
            if label:
                card['custom'].append((label, _unescape(value)))

    return cards
