"""The two small formatting rules of the channel popup (#150) in logic.js: the date as YouTube
words it ("3 weeks ago") and the view count the short way."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit

DAY = 86400
NOW = 1_790_000_000


def when(days: float, lang="en"):
    return run_node(f"L.relativeDate({NOW - days * DAY}, {NOW}, {lang!r})")


@needs_node
@pytest.mark.parametrize(
    ("days", "english", "german"),
    [
        (0, "today", "heute"),
        (1, "yesterday", "gestern"),
        (5, "5 days ago", "vor 5 Tagen"),
        (14, "2 weeks ago", "vor 2 Wochen"),
        (35, "last month", "letzten Monat"),
        (200, "7 months ago", "vor 7 Monaten"),
        (800, "2 years ago", "vor 2 Jahren"),
    ],
)
def test_the_date_is_worded_relatively_in_both_languages(days, english, german):
    assert when(days, "en") == english
    assert when(days, "de") == german


@needs_node
def test_a_moment_in_the_future_is_today_and_a_bad_value_is_empty():
    assert when(-3) == "today"
    assert run_node(f"L.relativeDate(null, {NOW}, 'en')") == ""
    assert run_node(f"L.relativeDate('x', {NOW}, 'en')") == ""
    assert run_node(f"L.relativeDate(NaN, {NOW}, 'en')") == ""


@needs_node
@pytest.mark.parametrize(
    ("number", "english", "german"),
    [(12, "12", "12"), (1234, "1.2K", "1234"), (5_600_000, "5.6M", "5,6\u00a0Mio.")],
)
def test_the_views_are_counted_the_short_way(number, english, german):
    assert run_node(f"L.compactCount({number}, 'en')") == english
    assert run_node(f"L.compactCount({number}, 'de')") == german


@needs_node
def test_a_view_count_that_is_no_number_is_empty():
    assert run_node("L.compactCount('many', 'en')") == ""
    assert run_node("L.compactCount(null, 'en')") == ""
