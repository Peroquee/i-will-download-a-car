"""Gates for values that come from a search source's answer (issue #120).

Every adapter's input is untrusted. These are the one place that decides what a usable text,
number or year is, so a fix (a control character, a NaN, an absurd length) is made once and not
in every adapter.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ...metadata import MIN_YEAR

MAX_INT = 10**15


def raw_text(value: object, limit: int) -> str:
    """A usable, trimmed text or "" — never raises, however odd the value."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > limit:
        return ""
    # Control and format characters (including lone surrogates from a broken answer) are not
    # text we can show or log. Normal punctuation and markup are fine: the page escapes them.
    if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in text):
        return ""
    if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        return ""
    return text


def text(value: object, limit: int) -> str:
    """A usable single-line text: whitespace collapsed, or "" — never raises."""
    raw = raw_text(value, limit)
    return " ".join(raw.split()) if raw else ""


def positive_int(
    value: object,
    maximum: int = MAX_INT,
    *,
    allow_zero: bool = False,
    allow_float: bool = True,
) -> int | None:
    """A positive integer from an int/float/string, or None; never raises on absurd values."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not allow_float:
            return None
        try:
            number = int(value)
        except (ValueError, OverflowError):  # NaN or infinity from a non-standard answer
            return None
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped.isdigit() or len(stripped) > 20:
            return None
        try:
            number = int(stripped)
        except ValueError:  # a character `.isdigit()` accepts but `int()` does not
            return None
    else:
        return None
    lowest = 0 if allow_zero else 1
    return number if lowest <= number <= maximum else None


def year(value: int) -> int | None:
    """A year the metadata form accepts (MIN_YEAR..next year), or None.

    Each adapter extracts the candidate from its own answer format (a date, a timestamp); this
    is the one rule for whether it may be prefilled.
    """
    return value if MIN_YEAR <= value <= datetime.now(UTC).year + 1 else None
