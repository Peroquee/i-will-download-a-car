"""The sources of the search page (issue #159): nothing ticked for a new user, the last choice of
the account ticked again, and "Select all" in step with the single boxes. The page's real scripts
run in the node DOM of tests/helpers/page_harness.js; the server side is test_search_choice.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, search_posts, sources_of

pytestmark = pytest.mark.unit

ALL = "#search-sources-all"
BOX = "#search-sources input"
SUBMIT = "#search-submit"
HINT = "#search-sources-hint"


def with_off(*, last=None):
    """alpha and beta are on, gamma is switched off by an admin."""
    answer = sources_of("alpha", "beta", "gamma")
    answer["sources"][2]["enabled"] = False
    if last is None:
        del answer["last_selected"]
    else:
        answer["last_selected"] = last
    return answer


def reads(*selectors):
    return [{"read": s} for s in selectors]


def tick(nth, value=True):
    return [
        {"check": BOX, "nth": nth, "value": value},
        {"fire": BOX, "nth": nth, "type": "change"},
    ]


def run(answer, steps):
    out = page("/search", answers={"/api/search/sources": answer}, steps=steps)
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
def test_nothing_is_ticked_without_a_choice_and_the_hint_waits_for_a_search_attempt():
    out = page(
        "/search",
        answers={"/api/search/sources": with_off(), "POST /api/search": {"__hold": True}},
        steps=[
            *reads(ALL, HINT, SUBMIT, "#search-options-toggle"),
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"read": HINT},
            {"read": SUBMIT},
        ],
    )
    assert out["errors"] == []
    r = out["reads"]
    assert r["#search-options-toggle"]["attrs"]["data-count"] == "0"
    assert (r[ALL]["checked"], r[ALL]["indeterminate"], r[ALL]["disabled"]) == (False, False, False)
    # (#160) The second reads of HINT and SUBMIT replace the first: the state after the attempt.
    assert r[HINT]["hidden"] is False, "the attempt shows the hint"
    assert r[SUBMIT]["disabled"] is False
    assert search_posts(out) == [], "nothing is searched with no source"


@needs_node
def test_the_hint_is_the_existing_pick_a_source_text_in_both_languages():
    en = run(with_off(), reads(HINT))
    assert en["reads"][HINT]["attrs"]["data-i18n"] == "search.no_source"
    html = Path("app/ytp/static/index.html").read_text(encoding="utf-8")
    assert '"search.no_source": "Please choose at least one source."' in html
    assert '"search.no_source": "Bitte mindestens eine Quelle wählen."' in html
    assert '"search.sources_all": "Select all"' in html
    assert '"search.sources_all": "Alle auswählen"' in html


@needs_node
def test_the_last_choice_is_ticked_again_and_names_that_do_not_exist_are_ignored():
    out = run(
        with_off(last=["beta", "ghost"]),
        [
            *reads(ALL, HINT, SUBMIT, "#search-options-toggle"),
            {"read": BOX},
        ],
    )
    r = out["reads"]
    assert r["#search-options-toggle"]["attrs"]["data-count"] == "1"
    assert (r[ALL]["checked"], r[ALL]["indeterminate"]) == (False, True), "some of two: half"
    assert r[HINT]["hidden"] is True
    assert r[SUBMIT]["disabled"] is False


@needs_node
def test_a_switched_off_source_is_never_ticked_even_if_the_server_lists_it():
    out = run(with_off(last=["alpha", "beta", "gamma"]), reads(ALL, "#search-options-toggle"))
    assert out["reads"]["#search-options-toggle"]["attrs"]["data-count"] == "2"
    assert out["reads"][ALL]["checked"] is True, "all of the usable ones are ticked"


@needs_node
def test_select_all_ticks_the_usable_sources_only_and_untick_clears_them():
    ticked = run(
        with_off(),
        [
            {"check": ALL, "value": True},
            {"fire": ALL, "type": "change"},
            *reads(ALL, HINT, SUBMIT, "#search-options-toggle"),
        ],
    )
    r = ticked["reads"]
    assert r["#search-options-toggle"]["attrs"]["data-count"] == "2", "gamma stays out"
    assert (r[ALL]["checked"], r[ALL]["indeterminate"]) == (True, False)
    assert r[HINT]["hidden"] is True
    assert r[SUBMIT]["disabled"] is False
    cleared = run(
        with_off(last=["alpha", "beta"]),
        [
            {"check": ALL, "value": False},
            {"fire": ALL, "type": "change"},
            *reads(ALL, HINT, SUBMIT, "#search-options-toggle"),
        ],
    )
    r = cleared["reads"]
    assert r["#search-options-toggle"]["attrs"]["data-count"] == "0"
    assert (r[ALL]["checked"], r[ALL]["indeterminate"]) == (False, False)
    assert r[HINT]["hidden"] is True, "unticking is no attempt: the hint waits (#160)"
    assert r[SUBMIT]["disabled"] is False, "the button stays on for the attempt (#160)"


@needs_node
def test_the_all_box_follows_the_single_boxes_through_none_some_and_all():
    states = []
    for steps in (
        [],
        tick(0),
        [*tick(0), *tick(1)],
        [*tick(0), *tick(1), *tick(1, False)],
        [*tick(0), *tick(1), *tick(0, False), *tick(1, False)],
    ):
        out = run(with_off(), [*steps, {"read": ALL}])
        read = out["reads"][ALL]
        states.append((read["checked"], read["indeterminate"]))
    assert states == [(False, False), (False, True), (True, False), (False, True), (False, False)]


@needs_node
def test_a_search_sends_exactly_the_ticked_sources_after_select_all():
    out = page(
        "/search",
        answers={
            "/api/search/sources": with_off(),
            "POST /api/search": {"__hold": True},
        },
        steps=[
            {"check": ALL, "value": True},
            {"fire": ALL, "type": "change"},
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert search_posts(out)[0]["sources"] == ["alpha", "beta"]


@needs_node
def test_with_no_usable_source_the_all_box_is_off_and_there_is_no_hint():
    only_off = sources_of("gamma")
    only_off["sources"][0]["enabled"] = False
    only_off["last_selected"] = []
    out = run(only_off, reads(ALL, HINT, SUBMIT))
    r = out["reads"]
    assert r[ALL]["disabled"] is True
    assert r[HINT]["hidden"] is True, "the 'no source' text of the page says it already"


@needs_node
def test_the_hint_shows_after_an_attempt_and_goes_when_one_is_ticked():
    attempt = [{"set": "#search-query", "value": "sendung"}, {"submit": "#search-form"}]
    out = page(
        "/search",
        answers={"/api/search/sources": with_off(), "POST /api/search": {"__hold": True}},
        steps=[*attempt, {"read": HINT}, {"read": "#search-options-toggle"}, {"read": ALL}],
    )
    assert out["errors"] == [], out["errors"]
    r = out["reads"]
    assert r[HINT]["hidden"] is False
    assert r["#search-options-toggle"]["attrs"]["aria-expanded"] == "true", (
        "the sources open for the attempt"
    )
    assert r[ALL]["active"] == "search-sources-all", "the focus goes to Select all"
    assert search_posts(out) == []

    ticked = run(with_off(), [*attempt, *tick(0), {"read": HINT}])
    assert ticked["reads"][HINT]["hidden"] is True

    again = run(with_off(), [*attempt, *tick(0), *tick(0, False), {"read": HINT}])
    assert again["reads"][HINT]["hidden"] is True, "unticking again is no new attempt"

    second = run(with_off(), [*attempt, *tick(0), *tick(0, False), *attempt, {"read": HINT}])
    assert second["reads"][HINT]["hidden"] is False, "the next attempt shows it again"


@needs_node
def test_a_search_with_a_ticked_source_is_not_stopped():
    out = page(
        "/search",
        answers={"/api/search/sources": with_off(), "POST /api/search": {"__hold": True}},
        steps=[
            *tick(0),
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"read": HINT},
        ],
    )
    assert search_posts(out)[0]["sources"] == ["alpha"]
    assert out["reads"][HINT]["hidden"] is True
