from __future__ import annotations

import re

import phonenumbers


def _parse(raw: str, region: str) -> phonenumbers.PhoneNumber | None:
    """The number ``raw`` holds, or None when it is not one to rewrite.

    A number that is merely "possible" counts, so a real but unusual one still
    gets formatted. One typed without its area code does not, nor does a short
    service number such as 10111: with a country code neither can be dialled
    (CL-0346).
    """
    try:
        parsed = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if phonenumbers.is_valid_number(parsed):
        return parsed
    possible = (phonenumbers.is_possible_number_with_reason(parsed)
                == phonenumbers.ValidationResult.IS_POSSIBLE)
    typed_short = '+' not in raw and len(str(parsed.national_number)) <= _SERVICE_DIGITS
    return parsed if possible and not typed_short else None


# The longest service number, such as 116 117 (Europe's doctor on call).
_SERVICE_DIGITS = 6


def format_phone(raw: str, region: str) -> str:
    """``raw`` in international format, or unchanged when _parse gives nothing.
    normalize_e164 reads it the same way: displayed numbers and duplicate keys
    must agree."""
    parsed = _parse(raw, region)
    if parsed is None:
        return raw
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def extension(raw: str, region: str) -> str:
    """The digits after "ext." in ``raw``, or ''. The E.164 form leaves them out."""
    parsed = _parse(raw, region)
    return (parsed.extension or '') if parsed else ''


def national_digits(raw: str) -> str:
    """The digits dialled inside the number's own country, or ''. ``raw`` is in
    international format (+27 82 ...) or, without its country code, is those digits
    already. '' also for one with an extension or other text."""
    if '+' in raw:
        parsed = _parse(raw, 'ZZ')      # no region: the number names its country
        if parsed is None or parsed.extension:
            return ''
        raw = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.NATIONAL)
    return '' if re.search(r'[^\d\s().\-/]', raw) else re.sub(r'\D', '', raw)


def normalize_e164(raw: str, region: str) -> str | None:
    """Return the E.164 form of ``raw`` (e.g. ``+12025550123``), or ``None`` when
    _parse gives nothing.

    Used to compare two phone numbers for equality regardless of how they were
    typed or formatted (CL-0013).
    """
    parsed = _parse(raw, region)
    if parsed is None:
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
