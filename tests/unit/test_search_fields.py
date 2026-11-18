"""The shared gates for untrusted search answers (issue #120).

Tested once here, parametrised over the values that used to be handled four times.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ytp.metadata import MIN_YEAR
from ytp.search.adapters._fields import positive_int, raw_text, text, year

LIMIT = 10


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        [],
        {},
        object(),
        b"bytes",
        "",
        "   ",
        "a\x00b",  # a control character
        "a\x1fb",
        "a\x7fb",  # DEL
        "a\x9fb",  # a C1 control character
        "\ud800",  # a lone surrogate from a broken answer
        "x" * (LIMIT + 1),  # over-long
        " " + "x" * (LIMIT + 1) + " ",
    ],
    # A stable id: the repr of a plain `object()` holds its address, which differs in every process
    # (pytest-xdist needs the same test ids in all workers, #143).
    ids=lambda value: "an object" if type(value) is object else repr(value)[:30],
)
def test_raw_text_refuses_strings_we_must_not_show(value):
    assert raw_text(value, LIMIT) == ""


def test_raw_text_keeps_normal_text_and_numbers():
    assert raw_text("  hello  ", LIMIT) == "hello"
    assert raw_text(123, LIMIT) == "123"
    assert raw_text("x" * LIMIT, LIMIT) == "x" * LIMIT
    assert raw_text("Hörbücher", LIMIT) == "Hörbücher"


def test_text_collapses_whitespace_but_still_refuses_control_characters():
    assert text("  a   b\tc  ", LIMIT) == ""
    assert text("  a   b  c  ", LIMIT) == "a b c"
    assert text(None, LIMIT) == ""


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        [],
        b"12",
        "1.5",
        "12a",
        "9" * 21,  # absurdly long digit string
        "²" * 3,  # `.isdigit()` but not `int()` (superscript two)
        float("nan"),
        float("inf"),
        float("-inf"),
        10**20,
        -1,
        0,
    ],
    ids=lambda value: repr(value)[:30],
)
def test_positive_int_refuses_what_is_not_a_usable_number(value):
    assert positive_int(value, 10**6) is None


def test_positive_int_accepts_every_digit_string_the_old_gates_accepted():
    # `int()` accepts these decimal digits; the three identical copies did too.
    assert positive_int("١٢٣", 10**6) == 123  # Arabic-Indic digits
    assert positive_int("１２３", 10**6) == 123  # fullwidth digits  # noqa: RUF001


def test_positive_int_honours_its_switches():
    assert positive_int(12, 10**6) == 12
    assert positive_int(" 12 ", 10**6) == 12
    assert positive_int(1.9, 10**6) == 1  # allow_float by default, like the APIs' values
    assert positive_int(1.9, 10**6, allow_float=False) is None
    assert positive_int(0, 10**6) is None
    assert positive_int(0, 10**6, allow_zero=True) == 0
    assert positive_int(11, 10) is None  # above maximum
    assert positive_int(10, 10) == 10


def test_year_is_the_range_the_metadata_form_accepts():
    assert year(MIN_YEAR) == MIN_YEAR
    assert year(datetime.now(UTC).year + 1) == datetime.now(UTC).year + 1
    assert year(MIN_YEAR - 1) is None
    assert year(datetime.now(UTC).year + 2) is None
    assert year(0) is None
