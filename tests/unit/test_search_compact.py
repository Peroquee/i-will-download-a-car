"""The compact search page (#104): the helpers of logic.js and the page's behaviour in the node DOM.

The row height, the layout and the touch targets are CSS: the static tests are in test_web_ui.py and
the browser measurement is in the Robot cases `10_search` ("A Hit Row Is One Line ...", #106).
"""

# ruff: noqa: E501

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import (
    grouped_page,
    hit,
    page,
    page_answer,
    release,
    search_posts,
    sent_bodies,
    slice_posts,
    sources_of,
)
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit


# --- the helpers --------------------------------------------------------------------------------


@needs_node
@pytest.mark.parametrize(
    ("value", "lang", "expected"),
    [
        (0, "en", "0"), (7, "en", "7"), (999, "en", "999"), (1000, "en", "1,000"),
        (1234, "en", "1,234"), (1234, "de", "1.234"), (1234567, "de", "1.234.567"),
        (12.9, "en", "12"), (-3, "en", "0"), (None, "en", "0"), ("12", "en", "0"),
    ],
)  # fmt: skip
def test_a_count_groups_the_thousands_the_way_the_language_writes_them(value, lang, expected):
    assert run_node(f"L.searchCount({json.dumps(value)}, {json.dumps(lang)})") == expected


@needs_node
@pytest.mark.parametrize(
    ("seconds", "lang", "expected"),
    [
        (0, "en", None), (-5, "en", None), (None, "en", None), ("1763100000", "en", None),
        (1763100000, "de", "14.11.2025"), (1763100000, "en", "14/11/2025"),
        (1767225599, "de", "31.12.2025"), (1767225600, "de", "01.01.2026"),
    ],
)  # fmt: skip
def test_a_date_is_the_utc_day_in_the_languages_order(seconds, lang, expected):
    assert run_node(f"L.searchDate({json.dumps(seconds)}, {json.dumps(lang)})") == expected
    if expected:
        assert datetime.fromtimestamp(seconds, UTC).strftime("%d.%m.%Y") == expected.replace(
            "/", "."
        )


@needs_node
def test_the_meta_line_holds_size_duration_and_date_and_only_what_the_source_gave():
    full = {"size_bytes": 1572864, "duration_s": 5405, "published": 1763100000}
    assert run_node(f"L.searchMeta({json.dumps(full)}, 'en')") == "1.5 MB · 1:30:05 · 14/11/2025"
    assert run_node(f"L.searchMeta({json.dumps(full)}, 'de')") == "1,5 MB · 1:30:05 · 14.11.2025"
    assert run_node("L.searchMeta({duration_s: 90}, 'en')") == "1:30"
    assert run_node("L.searchMeta({published: 1763100000}, 'en')") == "14/11/2025"
    assert run_node("L.searchMeta({}, 'en')") == ""
    assert run_node("L.searchMeta({size_bytes: -1, duration_s: -1, published: 0}, 'en')") == ""


@needs_node
@pytest.mark.parametrize(
    ("loaded", "total", "more", "lang", "expected"),
    [
        (50, 1234, True, "en", "50 of 1,234"),
        (50, 1234, True, "de", "50 von 1.234"),
        (1234, 1234, False, "de", "1.234 von 1.234"),
        (50, None, True, "en", "50 · more available"),
        (50, None, True, "de", "50 · weitere verfügbar"),
        (50, None, False, "en", "50"),
        (50, None, False, "de", "50"),
        (50, 0, False, "en", "50 of 50"),
        (60, 55, True, "en", "60 of 60"),
    ],
)  # fmt: skip
def test_the_counter_says_n_of_total_or_n_with_more_or_just_n(loaded, total, more, lang, expected):
    table = {
        "en": {
            "search.group_counter": "{n} of {total}",
            "search.group_counter_more": "{n} · more available",
        },
        "de": {
            "search.group_counter": "{n} von {total}",
            "search.group_counter_more": "{n} · weitere verfügbar",
        },
    }[lang]
    script = (
        f"(function(){{var T={json.dumps(table)};"
        "function t(k,v){return T[k].replace(/\\{(\\w+)\\}/g,function(m,n){return v[n];});}"
        f"return L.searchCounter({loaded}, {json.dumps(total)}, {json.dumps(more)}, {json.dumps(lang)}, t);}})()"
    )
    assert run_node(script) == expected


@needs_node
def test_the_options_summary_counts_the_ticked_sources():
    script = (
        "(function(){function t(k,v){return k+(v?':'+v.n:'');}"
        "return [0,1,2,5].map(function(n){return L.searchOptionsSummary(n,t);});})()"
    )
    assert run_node(script) == [
        "search.options_summary_none", "search.options_summary_one:1",
        "search.options_summary:2", "search.options_summary:5",
    ]  # fmt: skip


# --- the options panel --------------------------------------------------------------------------

PANEL = [
    {"read": "#search-options-toggle"},
    {"read": "#search-options-panel"},
    {"read": "#search-options-summary"},
    {"read": "#search-options"},
]


def panel_read(out, key):
    return out["reads"][key]


@needs_node
def test_the_options_panel_is_closed_at_first_and_says_how_many_sources_are_on():
    out = page(
        "/search",
        answers={"/api/search/sources": sources_of("alpha", "beta", "gamma")},
        steps=PANEL,
    )
    assert out["errors"] == [], out["errors"]
    toggle = out["reads"]["#search-options-toggle"]
    assert toggle["attrs"]["aria-expanded"] == "false"
    assert toggle["attrs"]["aria-controls"] == "search-options-panel"
    assert out["reads"]["#search-options-panel"]["hidden"] is True
    assert out["reads"]["#search-options-summary"]["text"] == "3 sources"
    assert "open" not in out["reads"]["#search-options"]["cls"].split()


@needs_node
def test_the_toggle_opens_and_closes_the_panel_and_keeps_aria_expanded_in_step():
    out = page(
        "/search",
        answers={"/api/search/sources": sources_of("alpha", "beta")},
        steps=[
            {"click": "#search-options-toggle"},
            *PANEL,
        ],
    )
    toggle = out["reads"]["#search-options-toggle"]
    assert toggle["attrs"]["aria-expanded"] == "true"
    assert out["reads"]["#search-options-panel"]["hidden"] is False
    assert "open" in out["reads"]["#search-options"]["cls"].split()
    again = page(
        "/search",
        answers={"/api/search/sources": sources_of("alpha", "beta")},
        steps=[{"click": "#search-options-toggle"}, {"click": "#search-options-toggle"}, *PANEL],
    )
    assert again["reads"]["#search-options-toggle"]["attrs"]["aria-expanded"] == "false"
    assert again["reads"]["#search-options-panel"]["hidden"] is True


@needs_node
@pytest.mark.parametrize(
    ("language", "two", "one", "none"),
    [
        ("en-GB", "2 sources", "1 source", "No source"),
        ("de-DE", "2 Quellen", "1 Quelle", "Keine Quelle"),
    ],
)
def test_the_summary_follows_the_ticks_and_the_language(language, two, one, none):
    answers = {"/api/search/sources": sources_of("alpha", "beta")}
    sums = []
    for steps in (
        [],
        [{"check": "#search-sources input", "nth": 1, "value": False},
         {"fire": "#search-sources input", "nth": 1, "type": "change"}],
        [
            {"check": "#search-sources input", "nth": 1, "value": False},
            {"fire": "#search-sources input", "nth": 1, "type": "change"},
            {"check": "#search-sources input", "nth": 0, "value": False},
            {"fire": "#search-sources input", "nth": 0, "type": "change"},
        ],
    ):  # fmt: skip
        out = page(
            "/search",
            language=language,
            answers=answers,
            steps=[*steps, {"read": "#search-options-summary"}],
        )
        assert out["errors"] == [], out["errors"]
        sums.append(out["reads"]["#search-options-summary"]["text"])
    assert sums == [two, one, none]


@needs_node
def test_a_search_with_the_panel_closed_still_asks_the_ticked_sources():
    out = grouped_page(
        [],
        page_answer("alpha", 1, 2, more=False),
        "alpha", "beta",
    )  # fmt: skip
    assert out["errors"] == [], out["errors"]
    assert search_posts(out)[0]["sources"] == ["alpha", "beta"]


@needs_node
def test_a_source_list_that_fails_is_said_outside_the_closed_panel():
    out = page(
        "/search",
        answers={"/api/search/sources": {"__status": 500, "body": {}}},
        steps=[{"read": "#search-sources-error"}, {"read": "#search-options-panel"}],
    )
    assert out["reads"]["#search-sources-error"]["text"] == "The sources could not be loaded."
    assert out["reads"]["#search-options-panel"]["hidden"] is True


# --- the compact hit row ------------------------------------------------------------------------

TWO = {
    "results": [hit("alpha", 1), hit("alpha", 2)],
    "warnings": [],
    "sources": ["alpha"],
    "more": {"alpha": False},
    "capped": {"alpha": False},
    "total": {"alpha": None},
}
QUEUED = {"POST /api/search/download": {"id": 7, "status": "queued", "duplicate": False}}


def alpha(steps, first=TWO, **answers):
    out = grouped_page(steps, first, "alpha", **answers)
    assert out["errors"] == [], out["errors"]
    return out


def one_hit(**extra):
    return {
        "results": [hit("alpha", 1, **extra)],
        "warnings": [],
        "sources": ["alpha"],
        "more": {"alpha": False},
        "capped": {"alpha": False},
        "total": {"alpha": None},
    }


@needs_node
def test_a_torrent_hit_shows_seeders_and_zero_gets_the_warning():
    positive = alpha([{"read": ".search-seeders"}], one_hit(kind="torrent", seeders=1234))
    badge = positive["reads"][".search-seeders"]
    assert badge["text"] == "▲ 1,234"
    assert badge["attrs"]["aria-label"] == "1,234 seeders"
    assert badge["attrs"]["title"] == "1,234 seeders"
    assert "search-seeders-zero" not in badge["cls"]

    dead = alpha([{"read": ".search-seeders"}], one_hit(kind="torrent", seeders=0))
    badge = dead["reads"][".search-seeders"]
    assert badge["text"] == "▲ 0"
    assert "search-seeders-zero" in badge["cls"]
    assert badge["attrs"]["aria-label"] == "0 seeders"


@needs_node
def test_a_hit_without_seeders_or_not_a_torrent_shows_no_badge():
    none = alpha([{"count": ".search-seeders"}], one_hit(kind="torrent"))
    assert none["counts"][".search-seeders"] == 0
    direct = alpha([{"count": ".search-seeders"}], one_hit(kind="direct", seeders=99))
    assert direct["counts"][".search-seeders"] == 0, "only torrents show seeders"


@needs_node
def test_a_row_has_no_target_list_and_no_fields_until_download_is_clicked():
    out = alpha(
        [
            {"count": "#search-results .search-target"},
            {"count": "#search-results input[type=text]"},
            {"count": ".search-dialog-target"},
            {"read": "#download-dialog"},
            {"read": "#search-download-1"},
        ]
    )
    assert out["counts"]["#search-results .search-target"] == 0, (
        "no <select> for any hit before a click"
    )
    assert out["counts"]["#search-results input[type=text]"] == 0
    assert out["counts"][".search-dialog-target"] == 0, "the dialog is empty until it opens"
    assert out["reads"]["#download-dialog"]["open"] is False
    button = out["reads"]["#search-download-1"]
    assert button["attrs"]["aria-haspopup"] == "dialog"
    assert "aria-expanded" not in button["attrs"], "it opens a dialog, not an inline editor"
    assert button["text"] == "Download"


@needs_node
def test_download_opens_the_dialog_with_the_target_and_the_fields_of_that_hit_only():
    out = alpha(
        [
            {"click": "#search-download-1"},
            {"count": "#search-results .search-target"},
            {"count": ".search-dialog-section"},
            {"count": "#dl-search input"},
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#dl-source"},
            {"read": "#sd0-target"},
        ]
    )
    assert out["counts"]["#search-results .search-target"] == 0, "the row builds nothing"
    assert out["counts"][".search-dialog-section"] == 1
    assert out["counts"]["#dl-search input"] == 2, "movies: title and year"
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-title"]["text"] == "Download"
    assert out["reads"]["#dl-source"]["text"] == "alpha hit 1", "the hit's own title"
    assert out["reads"]["#sd0-target"]["value"] == "movies", "the source's suggestion"


@needs_node
def test_cancel_and_the_cross_close_the_dialog_send_nothing_and_give_the_focus_back():
    cancelled = alpha(
        [
            {"click": "#search-download-1"},
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#search-download-1"},
            {"count": ".search-dialog-section"},
        ]
    )
    assert cancelled["reads"]["#download-dialog"]["open"] is False
    assert cancelled["reads"]["#search-download-1"]["active"] == "search-download-1"
    assert cancelled["counts"][".search-dialog-section"] == 0, "what was built is gone"
    assert sent_bodies(cancelled, "POST", "/api/search/download") == []
    crossed = alpha(
        [
            {"click": "#search-download-1"},
            {"click": "#dl-close"},
            {"read": "#download-dialog"},
            {"read": "#search-download-1"},
        ]
    )
    assert crossed["reads"]["#download-dialog"]["open"] is False
    assert crossed["reads"]["#search-download-1"]["active"] == "search-download-1"
    escaped = alpha(
        [
            {"click": "#search-download-1"},
            {"cancel": "#download-dialog"},
            {"read": "#download-dialog"},
        ]
    )
    assert escaped["reads"]["#download-dialog"]["open"] is False


@needs_node
def test_a_new_target_rebuilds_the_fields_keeps_the_choice_and_the_focus_on_the_list():
    out = alpha(
        [
            {"click": "#search-download-1"},
            {"set": "#sd0-target", "value": "series"},
            {"fire": "#sd0-target", "type": "change"},
            {"count": "#dl-search input"},
            {"read": "#sd0-target"},
            {"read": "#dl-search"},
        ]
    )
    assert out["counts"]["#dl-search input"] == 3, "a direct series: show, season, episode"
    assert out["reads"]["#sd0-target"]["value"] == "series"
    assert out["reads"]["#sd0-target"]["active"] == "sd0-target"
    assert "Episode (number)" in out["reads"]["#dl-search"]["text"]


@needs_node
def test_the_chosen_target_and_the_fields_are_what_is_sent_and_a_success_closes_the_dialog():
    out = alpha(
        [
            {"click": "#search-download-1"},
            {"set": "#sd0-target", "value": "series"},
            {"fire": "#sd0-target", "type": "change"},
            {"set": "#sd0-f-season", "value": "2"},
            {"set": "#sd0-f-episode", "value": "5"},
            {"fire": "#sd0-f-season", "type": "input"},
            {"fire": "#sd0-f-episode", "type": "input"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": "#search-download-1"},
            {"read": "#search-group-alpha-hits"},
        ],
        **QUEUED,
    )
    (body,) = sent_bodies(out, "POST", "/api/search/download")
    assert (body["source"], body["item_id"], body["target"]) == ("alpha", "alpha0001", "series")
    assert body["metadata"]["season"] == 2
    assert body["metadata"]["episode"] == 5
    assert out["reads"]["#download-dialog"]["open"] is False, "the row is compact again"
    assert out["reads"]["#search-download-1"]["active"] == "search-download-1"
    assert "queued (job #7)" in out["reads"]["#search-group-alpha-hits"]["text"]


@needs_node
def test_a_refused_download_keeps_the_dialog_open_with_the_reason():
    out = alpha(
        [
            {"click": "#search-download-1"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": "#dl-search-note"},
            {"read": "#dl-search-failed"},
            {"read": "#search-group-alpha-hits"},
        ],
        **{
            "POST /api/search/download": {
                "__status": 422,
                "body": {"detail": "Not for this target"},
            }
        },
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert "Not for this target" in out["reads"]["#dl-search-failed"]["text"]
    assert "1 failed (Not for this target)" in out["reads"]["#dl-search-note"]["text"]
    assert "Not for this target" in out["reads"]["#search-group-alpha-hits"]["text"]


@needs_node
def test_the_selection_has_no_options_on_the_page_only_the_floating_button():
    out = alpha(
        [
            {"read": "#search-float-download"},
            {"click": "#search-select-all"},
            {"read": "#search-selection-count"},
            {"read": "#search-float-download"},
            {"count": "#search-results .search-target"},
            {"click": "#search-float-download"},
            {"read": "#sd0-target"},
            {"read": "#dl-title"},
            {"read": "#dl-submit"},
        ],
        **QUEUED,
    )
    assert out["reads"]["#search-selection-count"]["text"] == "2 selected"
    assert out["reads"]["#search-float-download"]["hidden"] is False
    assert out["reads"]["#sd0-target"]["value"] == "movies"
    assert out["counts"]["#search-results .search-target"] == 0, (
        "the per-row list is not built for a batch"
    )
    assert out["reads"]["#dl-title"]["text"] == "Download 2 results"
    assert out["reads"]["#dl-submit"]["text"] == "Download (2)"


@needs_node
def test_a_row_shows_size_duration_and_date_small_and_the_whole_title_as_a_tooltip():
    long_title = "A very long title " * 8
    first = {
        **TWO,
        "results": [
            hit(
                "alpha",
                1,
                title=long_title,
                size_bytes=1572864,
                duration_s=5405,
                published=1763100000,
            ),
            hit("alpha", 2),
        ],
    }
    out = alpha([{"read": "#search-hit-title-1"}, {"read": "#search-group-alpha-hits"}], first)
    assert out["reads"]["#search-hit-title-1"]["attrs"]["title"] == long_title
    assert out["reads"]["#search-hit-title-1"]["text"] == long_title, (
        "cut by CSS, not by the script"
    )
    assert "1.5 MB · 1:30:05 · 14/11/2025" in out["reads"]["#search-group-alpha-hits"]["text"]
    german = page(
        "/search", language="de-DE",
        answers={"/api/search/sources": sources_of("alpha"), "POST /api/search": {"__hold": True}},
        steps=[
            {"set": "#search-query", "value": "sendung"}, {"submit": "#search-form"},
            release(first), {"read": "#search-group-alpha-hits"},
        ],
    )  # fmt: skip
    assert "1,5 MB · 1:30:05 · 14.11.2025" in german["reads"]["#search-group-alpha-hits"]["text"]


@needs_node
def test_a_click_on_the_larger_hit_area_around_download_is_a_click_on_the_button():
    out = alpha(
        [
            {"click": "#search-group-alpha-hits .search-download-hit"},
            {"read": "#download-dialog"},
        ]
    )
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_the_download_button_is_described_by_its_title_and_the_name_stays_download():
    out = alpha([{"read": "#search-download-2"}])
    button = out["reads"]["#search-download-2"]
    assert button["attrs"]["aria-describedby"] == "search-hit-title-2"
    assert "aria-label" not in button["attrs"]


# --- the source cards: counter, progress and the buttons at the end -----------------------------


def counter_steps():
    return [{"read": "#search-group-big-count"}, {"read": "#search-group-big-foot"}]


@needs_node
def test_the_counter_names_the_total_and_the_bar_follows_it():
    first = page_answer("big", 1, 50, more=True, total=1234)
    out = grouped_page([*counter_steps(), {"read": ".search-group-progress"}], first, "big")
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-group-big-count"]["text"] == "50 of 1,234"
    bar = out["reads"][".search-group-progress"]
    assert bar["hidden"] is False
    assert (bar["attrs"]["max"], bar["attrs"]["value"]) == ("1234", "50")
    assert bar["attrs"]["aria-hidden"] == "true", "the text already says it"


@needs_node
def test_the_counter_is_in_german_with_the_german_thousands_mark():
    first = page_answer("big", 1, 50, more=True, total=1234)
    out = page(
        "/search", language="de-DE",
        answers={"/api/search/sources": sources_of("big"), "POST /api/search": {"__hold": True}},
        steps=[
            {"set": "#search-query", "value": "sendung"}, {"submit": "#search-form"},
            release(first), {"read": "#search-group-big-count"},
        ],
    )  # fmt: skip
    assert out["reads"]["#search-group-big-count"]["text"] == "50 von 1.234"


@needs_node
def test_without_a_total_the_counter_says_more_is_available_or_just_the_number():
    first = page_answer("big", 1, 50, more=True)
    out = grouped_page(
        [
            {"read": "#search-group-big-count"},
            {"read": ".search-group-progress"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 20, more=False)),
            {"read": "#search-group-big-count"},
        ],
        first, "big",
    )  # fmt: skip
    assert out["errors"] == [], out["errors"]
    # the reads of one selector overwrite each other: the last one is the end state
    assert out["reads"]["#search-group-big-count"]["text"] == "70"
    assert out["reads"][".search-group-progress"]["hidden"] is True, "no total, no bar"
    before = grouped_page([{"read": "#search-group-big-count"}], first, "big")
    assert before["reads"]["#search-group-big-count"]["text"] == "50 · more available"


@needs_node
def test_the_counter_updates_after_loading_more_and_after_load_all():
    first = page_answer("big", 1, 50, more=True, total=120)
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True, total=120)),
            {"read": "#search-group-big-count"},
            {"read": ".search-group-progress"},
        ],
        first, "big",
    )  # fmt: skip
    assert out["reads"]["#search-group-big-count"]["text"] == "100 of 120"
    assert out["reads"][".search-group-progress"]["attrs"]["value"] == "100"
    done = grouped_page(
        [
            {"click": "#search-group-big-all"},
            release(page_answer("big", 51, 50, more=True, total=120)),
            release(page_answer("big", 101, 20, more=False, total=120)),
            {"read": "#search-group-big-count"},
        ],
        first, "big",
    )  # fmt: skip
    assert done["reads"]["#search-group-big-count"]["text"] == "120 of 120"


@needs_node
def test_a_total_that_arrives_with_a_later_page_is_taken_and_a_missing_one_keeps_the_old():
    first = page_answer("big", 1, 50, more=True)
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True, total=5000)),
            {"click": "#search-group-big-more"},
            release(page_answer("big", 101, 50, more=True)),
            {"read": "#search-group-big-count"},
        ],
        first, "big",
    )  # fmt: skip
    assert out["reads"]["#search-group-big-count"]["text"] == "150 of 5,000"


@needs_node
def test_load_more_and_load_all_sit_at_the_end_of_the_source_not_in_its_header():
    first = page_answer("big", 1, 50, more=True, total=120)
    out = grouped_page(
        [
            {"count": "#search-group-big-foot .search-group-more"},
            {"count": "#search-group-big-foot .search-group-all"},
            {"count": "#search-group-big-foot .search-group-cancel"},
            {"count": ".search-group-head .search-group-more"},
            {"count": ".search-group-head .search-group-all"},
            {"count": ".search-group-head .search-group-select"},
            {"count": "#search-results .search-group-foot"},
        ],
        first, "big",
    )  # fmt: skip
    counts = out["counts"]
    assert counts["#search-group-big-foot .search-group-more"] == 1
    assert counts["#search-group-big-foot .search-group-all"] == 1
    assert counts["#search-group-big-foot .search-group-cancel"] == 1
    assert counts[".search-group-head .search-group-more"] == 0
    assert counts[".search-group-head .search-group-all"] == 0
    assert counts[".search-group-head .search-group-select"] == 1, (
        "select-all of the source stays up top"
    )


@needs_node
def test_every_source_has_its_own_load_more_and_each_loads_only_its_own_hits():
    first = {
        "results": [hit("alpha", n) for n in range(1, 51)] + [hit("beta", n) for n in range(1, 51)],
        "warnings": [], "sources": ["alpha", "beta"],
        "more": {"alpha": True, "beta": True}, "capped": {"alpha": False, "beta": False},
        "total": {"alpha": 300, "beta": None},
    }  # fmt: skip
    out = grouped_page(
        [
            {"count": "#search-group-alpha-foot .search-group-more"},
            {"count": "#search-group-beta-foot .search-group-more"},
            {"read": "#search-group-alpha-count"},
            {"read": "#search-group-beta-count"},
            {"click": "#search-group-beta-more"},
            release(page_answer("beta", 51, 10, more=False)),
            {"read": "#search-group-beta-count"},
            {"read": "#search-group-alpha-count"},
        ],
        first, "alpha", "beta",
    )  # fmt: skip
    assert out["counts"]["#search-group-alpha-foot .search-group-more"] == 1
    assert out["counts"]["#search-group-beta-foot .search-group-more"] == 1
    assert slice_posts(out)[0]["sources"] == ["beta"]
    assert slice_posts(out)[0]["offset"] == 50
    assert out["reads"]["#search-group-beta-count"]["text"] == "60"
    assert out["reads"]["#search-group-alpha-count"]["text"] == "50 of 300"


@needs_node
def test_a_card_without_more_and_without_a_message_has_no_last_row():
    out = alpha([{"read": "#search-group-alpha-foot"}])
    assert out["reads"]["#search-group-alpha-foot"]["hidden"] is True
    first = page_answer("big", 1, 50, more=True)
    shown = grouped_page([{"read": "#search-group-big-foot"}], first, "big")
    assert shown["reads"]["#search-group-big-foot"]["hidden"] is False
    finished = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 5, more=False)),
            {"read": "#search-group-big-foot"},
            {"read": "#search-group-big-status"},
        ],
        first, "big",
    )  # fmt: skip
    assert finished["reads"]["#search-group-big-status"]["text"] == "55 hits loaded."
    assert finished["reads"]["#search-group-big-foot"]["hidden"] is False, (
        "the message is still there"
    )


# --- the collapsible source sections (#130) ----------------------------------------------------


def tick(number, source="alpha"):
    """The steps that tick the checkbox of hit `number` of a source (the box fires `change`)."""
    selector = f"#search-group-{source}-hits input.search-select"
    return [
        {"check": selector, "nth": number, "value": True},
        {"fire": selector, "nth": number, "type": "change"},
    ]


@needs_node
def test_a_source_header_has_a_real_toggle_button_that_controls_the_body():
    out = alpha(
        [
            {"read": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-body"},
            {"count": "#search-group-alpha .search-group-title button"},
        ]
    )
    toggle = out["reads"]["#search-group-alpha-toggle"]
    assert toggle["attrs"]["aria-expanded"] == "true"
    assert toggle["attrs"]["aria-controls"] == "search-group-alpha-body"
    assert toggle["attrs"]["type"] == "button"
    assert toggle["text"] == "Alpha"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is False
    assert out["counts"]["#search-group-alpha .search-group-title button"] == 1


@needs_node
def test_the_toggle_closes_and_opens_the_body_and_keeps_aria_expanded_in_step():
    out = alpha(
        [
            {"click": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-body"},
            {"read": "#search-group-alpha-count"},
            {"read": "#search-group-alpha-select"},
            {"click": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-body"},
        ]
    )
    # The header (count, select all) is outside the body; only the body is hidden.
    assert out["reads"]["#search-group-alpha-count"]["text"] == "2"
    assert out["reads"]["#search-group-alpha-select"]["hidden"] is False
    # `read` keeps the last answer per selector: the second pair is the reopened state.
    assert out["reads"]["#search-group-alpha-toggle"]["attrs"]["aria-expanded"] == "true"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is False


@needs_node
def test_a_closed_section_hides_its_body_and_says_so_through_aria_expanded():
    out = alpha(
        [
            {"click": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-body"},
        ]
    )
    assert out["reads"]["#search-group-alpha-toggle"]["attrs"]["aria-expanded"] == "false"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is True


@needs_node
def test_the_closed_header_counts_the_selected_hits_and_the_open_one_does_not():
    out = alpha(
        [
            *tick(0),
            {"read": "#search-group-alpha-picked"},
            {"click": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-picked"},
            {"read": "#search-selection-count"},
        ]
    )
    # Opened: nothing in the header; closed: "1 selected", the bar above says the same.
    assert out["reads"]["#search-group-alpha-picked"]["text"] == "1 selected"
    assert out["reads"]["#search-selection-count"]["text"] == "1 selected"


@needs_node
def test_the_open_header_shows_no_selected_count():
    out = alpha([*tick(0), {"read": "#search-group-alpha-picked"}])
    assert out["reads"]["#search-group-alpha-picked"]["text"] == ""


@needs_node
def test_select_all_of_this_source_works_in_a_closed_header_and_the_count_follows():
    out = alpha(
        [
            {"click": "#search-group-alpha-toggle"},
            {"click": "#search-group-alpha-select"},
            {"read": "#search-group-alpha-picked"},
            {"read": "#search-selection-count"},
        ]
    )
    assert out["reads"]["#search-group-alpha-picked"]["text"] == "2 selected"
    assert out["reads"]["#search-selection-count"]["text"] == "2 selected"


@needs_node
def test_a_hit_selected_in_a_closed_section_is_part_of_the_bulk_download():
    out = alpha(
        [
            *tick(1),
            {"click": "#search-group-alpha-toggle"},
            {"click": "#search-float-download"},
            {"set": "#sd0-target", "value": "movies"},
            {"fire": "#sd0-target", "type": "change"},
            {"set": "#sd0-f-year", "value": "2001"},
            {"submit": "#dl-form"},
            {"wait": True},
        ],
        **QUEUED,
    )
    bodies = sent_bodies(out, "POST", "/api/search/download")
    assert [body["item_id"] for body in bodies] == ["alpha0002"]


@needs_node
def test_a_section_without_hits_can_be_closed_and_its_message_goes_with_it():
    first = {
        "results": [hit("alpha", 1)],
        "warnings": [{"source": "beta", "message": "Beta is down"}],
        "sources": ["alpha", "beta"],
        "more": {"alpha": False}, "capped": {"alpha": False}, "total": {"alpha": None},
    }  # fmt: skip
    out = grouped_page(
        [
            {"read": "#search-group-beta-warning"},
            {"click": "#search-group-beta-toggle"},
            {"read": "#search-group-beta-body"},
            {"read": "#search-group-beta-toggle"},
            {"read": "#search-group-alpha-body"},
        ],
        first, "alpha", "beta",
    )  # fmt: skip
    assert "Beta is down" in out["reads"]["#search-group-beta-warning"]["text"]
    assert out["reads"]["#search-group-beta-body"]["hidden"] is True
    assert out["reads"]["#search-group-beta-toggle"]["attrs"]["aria-expanded"] == "false"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is False, (
        "the others stay as they are"
    )


@needs_node
def test_a_new_search_opens_every_section_again():
    out = alpha(
        [
            {"click": "#search-group-alpha-toggle"},
            {"submit": "#search-form"},
            release(TWO),
            {"read": "#search-group-alpha-toggle"},
            {"read": "#search-group-alpha-body"},
        ]
    )
    assert out["reads"]["#search-group-alpha-toggle"]["attrs"]["aria-expanded"] == "true"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is False


@needs_node
def test_a_language_switch_keeps_a_section_closed_and_translates_the_count():
    out = alpha(
        [
            *tick(0),
            {"click": "#search-group-alpha-toggle"},
            {"click": "#lang"},
            {"read": "#search-group-alpha-picked"},
            {"read": "#search-group-alpha-body"},
            {"read": "#search-group-alpha-toggle"},
        ]
    )
    assert out["reads"]["#search-group-alpha-picked"]["text"] == "1 ausgewählt"
    assert out["reads"]["#search-group-alpha-body"]["hidden"] is True
    assert out["reads"]["#search-group-alpha-toggle"]["attrs"]["aria-expanded"] == "false"


# --- a result with a thumbnail (#135) ------------------------------------------------------------


def thumb_hit(number=1, **extra):
    duration = extra.pop("duration_s", 125)
    return hit(
        "alpha",
        number,
        thumb=True,
        duration_s=duration,
        size_bytes=1572864,
        description="A short <b>description</b> of the film.",
        suggested_metadata={"title": f"alpha hit {number}", "channel": "Blender"},
        **extra,
    )


def thumbs_answer(*hits):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": ["alpha"],
        "more": {"alpha": False},
        "capped": {"alpha": False},
        "total": {"alpha": None},
    }


@needs_node
def test_a_hit_with_a_thumbnail_is_a_picture_row_with_the_text_beside_it():
    out = alpha(
        [
            {"read": "#search-group-alpha-hits li.search-hit"},
            {"read": ".search-thumb img"},
            {"read": ".search-thumb-duration"},
            {"read": ".search-hit-description"},
            {"read": ".search-hit-meta"},
            {"count": ".search-hit-head .search-hit-select"},
            {"count": ".search-download-hit"},
        ],
        thumbs_answer(thumb_hit()),
    )
    assert "search-hit-with-thumb" in out["reads"]["#search-group-alpha-hits li.search-hit"]["cls"]
    image = out["reads"][".search-thumb img"]["attrs"]
    # the app's own route with the two names, never an address of the source
    assert image["src"] == "/api/search/thumb?source=alpha&item_id=alpha0001"
    assert image["loading"] == "lazy"
    assert image["alt"] == ""
    assert out["reads"][".search-thumb-duration"]["text"] == "2:05"
    # textContent only: the tag stays text, it is not markup
    assert (
        out["reads"][".search-hit-description"]["text"] == "A short <b>description</b> of the film."
    )
    assert out["reads"][".search-hit-meta"]["text"] == "Blender · 1.5 MB", "no duration in the line"
    assert out["counts"][".search-hit-head .search-hit-select"] == 1, "the checkbox heads the text"
    assert out["counts"][".search-download-hit"] == 0


@needs_node
def test_a_poster_hit_gets_the_portrait_class_and_no_duration_badge():
    out = alpha(
        [
            {"read": ".search-thumb"},
            {"count": ".search-thumb-poster"},
            {"count": ".search-thumb-duration"},
        ],
        thumbs_answer(thumb_hit(thumb_shape="poster", duration_s=None)),
    )
    assert "search-thumb-poster" in out["reads"][".search-thumb"]["cls"]
    assert out["counts"][".search-thumb-poster"] == 1
    assert out["counts"][".search-thumb-duration"] == 0


@needs_node
def test_the_download_icon_is_a_real_button_named_by_the_title_and_opens_the_dialog():
    out = alpha(
        [
            {"read": ".search-thumb .search-thumb-download"},
            {"click": "#search-download-1"},
            {"read": "#download-dialog"},
        ],
        thumbs_answer(thumb_hit()),
    )
    button = out["reads"][".search-thumb .search-thumb-download"]
    assert button["attrs"]["aria-label"] == "Download: alpha hit 1"
    assert button["attrs"]["title"] == "Download: alpha hit 1"
    assert button["attrs"]["type"] == "button"
    assert button["text"] == "", "an icon, no text"
    assert "aria-describedby" not in button["attrs"]
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_the_icon_label_is_german_in_the_german_page():
    out = page(
        "/search",
        language="de-DE",
        answers={
            "/api/search/sources": sources_of("alpha"),
            "POST /api/search": {"__hold": True},
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            release(thumbs_answer(thumb_hit())),
            {"read": "#search-download-1"},
        ],
    )
    assert out["errors"] == []
    assert out["reads"]["#search-download-1"]["attrs"]["aria-label"] == "Herunterladen: alpha hit 1"


@needs_node
def test_a_hit_without_a_thumbnail_looks_exactly_as_before():
    out = alpha(
        [
            {"read": "#search-group-alpha-hits li.search-hit"},
            {"read": "#search-download-1"},
            {"count": ".search-thumb"},
            {"count": ".search-hit-description"},
            {"count": ".search-download-hit"},
            {"count": ".search-hit-head"},
        ],
        thumbs_answer(hit("alpha", 1, description="Not shown without a picture", duration_s=125)),
    )
    assert (
        "search-hit-with-thumb" not in out["reads"]["#search-group-alpha-hits li.search-hit"]["cls"]
    )
    button = out["reads"]["#search-download-1"]
    assert button["text"] == "Download"
    assert "primary" in button["cls"]
    assert button["attrs"]["aria-describedby"] == "search-hit-title-1"
    assert out["counts"] == {
        ".search-thumb": 0,
        ".search-hit-description": 0,
        ".search-download-hit": 1,
        ".search-hit-head": 0,
    }


@needs_node
def test_a_picture_that_fails_leaves_the_same_box_with_the_icon():
    out = alpha(
        [
            {"fire": ".search-thumb img", "type": "error"},
            {"read": ".search-thumb"},
            {"count": ".search-thumb .search-thumb-download"},
        ],
        thumbs_answer(thumb_hit()),
    )
    assert "search-thumb-missing" in out["reads"][".search-thumb"]["cls"]
    assert out["counts"][".search-thumb .search-thumb-download"] == 1


@needs_node
def test_the_selection_of_a_thumbnail_hit_counts_for_the_bulk_download():
    out = alpha(
        [*tick(1), {"read": "#search-selection-count"}],
        thumbs_answer(thumb_hit(), thumb_hit(2)),
    )
    assert out["reads"]["#search-selection-count"]["text"] == "1 selected"


@needs_node
def test_a_mix_of_sources_with_and_without_thumbnails_shows_each_in_its_own_style():
    answer = {
        "results": [thumb_hit(), hit("beta", 1)],
        "warnings": [],
        "sources": ["alpha", "beta"],
        "more": {"alpha": False, "beta": False},
        "capped": {"alpha": False, "beta": False},
        "total": {"alpha": None, "beta": None},
    }
    out = grouped_page(
        [{"count": ".search-hit-with-thumb"}, {"count": ".search-hit"}], answer, "alpha", "beta"
    )
    assert out["errors"] == []
    assert out["counts"] == {".search-hit-with-thumb": 1, ".search-hit": 2}


@needs_node
def test_the_meta_line_shows_the_duration_only_when_there_is_no_badge():
    plain = "L.searchMeta({size_bytes: 1048576, duration_s: 90, published: 1763100000}, 'en')"
    assert run_node(plain) == "1.0 MB · 1:30 · 14/11/2025"
    badge = "L.searchMeta({size_bytes: 1048576, duration_s: 90, published: 1763100000}, 'en', {noDuration: true})"
    assert run_node(badge) == "1.0 MB · 14/11/2025"
