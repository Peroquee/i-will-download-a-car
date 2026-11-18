"""The search page's podcasts (issue #136), in the node DOM: a show is a picture row with Subscribe
and Episodes, the episodes come 5 then 20 at a time, one downloads on its own, a YouTube hit has
"Subscribe to channel", and a source without a key is greyed out with the hint. The server's side is
tested in test_search_podcasts.py."""

# ruff: noqa: E501

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import hit, page, release, sent_bodies, sources_of

pytestmark = pytest.mark.unit

FIND = {
    "/api/search/sources": sources_of("pods"),
    "POST /api/search": {"__hold": True},
}


def show(number=1, **extra):
    return {
        "source": "pods",
        "item_id": f"700{number}",
        "title": f"Show {number}",
        "page_url": "",
        "size_bytes": None,
        "duration_s": None,
        "kind": "podcast",
        "suggested_target": "podcast",
        "suggested_metadata": {"title": f"Show {number}", "author": "Fake Audio"},
        "thumb": True,
        "description": "All about <b>shows</b>.",
        "subscribe": "podcast",
        "episodes": True,
        "episode_count": 1234,
        "published": 1763100000,
        "subscribed": False,
        **extra,
    }


def answer(*hits, source="pods"):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": [source],
        "more": {source: False},
        "capped": {source: False},
        "total": {source: None},
    }


def episode(number, show_number=1, **extra):
    return {
        "source": "pods",
        "item_id": f"700{show_number}:{number}",
        "title": f"Episode {number}",
        "kind": "episode",
        "size_bytes": 1572864,
        "duration_s": 3725,
        "published": 1763100000,
        "description": f"Notes {number}",
        "thumb": True,
        **extra,
    }


def episodes_answer(first, last, more):
    return {"episodes": [episode(n) for n in range(first, last + 1)], "more": more}


def run(steps, first, answers=None, language="en-US"):
    out = page(
        "/search",
        language=language,
        answers={**FIND, **(answers or {})},
        steps=[
            {"set": "#search-query", "value": "radio"},
            {"submit": "#search-form"},
            release(first),
            *steps,
        ],
    )
    assert out["errors"] == [], out["errors"]
    return out


# --- the row of a show --------------------------------------------------------------------------------


@needs_node
def test_a_show_is_a_picture_row_with_subscribe_and_episodes_and_no_download():
    out = run(
        [
            {"read": "#search-group-pods-hits li.search-hit"},
            {"read": ".search-thumb img"},
            {"read": ".search-hit-meta"},
            {"read": ".search-hit-description"},
            {"read": "#search-subscribe-1"},
            {"read": "#search-episodes-toggle-1"},
            {"count": ".search-select"},
            {"count": ".search-download"},
            {"count": ".search-thumb-download"},
            {"count": ".search-hit-select"},
        ],
        answer(show()),
    )
    row = out["reads"]["#search-group-pods-hits li.search-hit"]["cls"]
    assert "search-hit-with-thumb" in row
    assert "search-hit-show" in row
    assert (
        out["reads"][".search-thumb img"]["attrs"]["src"]
        == "/api/search/thumb?source=pods&item_id=7001"
    )
    assert (
        out["reads"][".search-hit-meta"]["text"]
        == "Fake Audio · 1,234 episodes · Updated: 14/11/2025"
    )
    # textContent only: the tag stays text
    assert out["reads"][".search-hit-description"]["text"] == "All about <b>shows</b>."
    subscribe = out["reads"]["#search-subscribe-1"]
    assert subscribe["text"] == "Subscribe"
    assert subscribe["attrs"]["aria-label"] == "Subscribe: Show 1"
    assert "ghost" in subscribe["cls"]
    assert "small" in subscribe["cls"]
    toggle = out["reads"]["#search-episodes-toggle-1"]
    assert toggle["attrs"]["aria-expanded"] == "false"
    assert toggle["attrs"]["aria-controls"] == "search-episodes-1"
    assert toggle["attrs"]["aria-label"] == "Episodes of Show 1"
    assert out["counts"] == {
        ".search-select": 0,
        ".search-download": 0,
        ".search-thumb-download": 0,
        ".search-hit-select": 0,
    }


@needs_node
def test_a_show_without_artwork_still_has_the_neutral_box_and_no_image():
    out = run(
        [{"read": ".search-thumb"}, {"count": ".search-thumb img"}],
        answer(show(thumb=False)),
    )
    assert "search-thumb-missing" in out["reads"][".search-thumb"]["cls"]
    assert out["counts"][".search-thumb img"] == 0


@needs_node
def test_the_page_is_german_in_the_german_page():
    out = run(
        [
            {"read": "#search-subscribe-1"},
            {"read": "#search-episodes-toggle-1"},
            {"read": ".search-hit-meta"},
        ],
        answer(show()),
        language="de-DE",
    )
    assert out["reads"]["#search-subscribe-1"]["text"] == "Abonnieren"
    assert out["reads"]["#search-subscribe-1"]["attrs"]["aria-label"] == "Abonnieren: Show 1"
    assert out["reads"]["#search-episodes-toggle-1"]["attrs"]["aria-label"] == "Folgen von Show 1"
    assert (
        out["reads"][".search-hit-meta"]["text"]
        == "Fake Audio · 1.234 Folgen · Aktualisiert: 14.11.2025"
    )


@needs_node
def test_a_show_you_follow_says_subscribed_and_has_no_subscribe_button():
    out = run(
        [
            {"read": ".search-subscribed"},
            {"count": ".search-subscribe-button"},
            {"count": ".search-episodes-toggle"},
        ],
        answer(show(subscribed=True)),
    )
    assert out["reads"][".search-subscribed"]["text"] == "Subscribed"
    assert out["counts"] == {".search-subscribe-button": 0, ".search-episodes-toggle": 1}


@needs_node
def test_the_select_all_buttons_leave_the_shows_alone():
    out = run(
        [
            {"read": "#search-group-pods-select"},
            {"click": "#search-select-all"},
            {"read": "#search-selection-count"},
        ],
        answer(show(1), show(2)),
    )
    assert out["reads"]["#search-group-pods-select"]["hidden"] is True  # nothing to select
    assert out["reads"]["#search-selection-count"]["text"] in ("", "0 selected")


@needs_node
def test_a_mixed_group_selects_the_downloadable_hits_only():
    out = run(
        [{"click": "#search-group-pods-select"}, {"read": "#search-selection-count"}],
        answer(show(1), hit("pods", 2)),
    )
    assert out["reads"]["#search-selection-count"]["text"] == "1 selected"


# --- subscribing -------------------------------------------------------------------------------------------


@needs_node
def test_subscribe_opens_the_dialog_with_the_podcast_options_and_sends_the_hit_only():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#sh-name"},
            {"read": "#sh-backfill"},
            {"read": "#dl-submit"},
            {"set": "#sh-name", "value": "My Folder"},
            {"set": "#sh-backfill", "value": "3"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": ".search-subscribed"},
            {"read": ".search-sub-result"},
        ],
        answer(show()),
        {
            "POST /api/search/subscribe": {
                "__status": 201,
                "body": {"title": "My Folder", "duplicate": False, "other_followers": 0},
            }
        },
    )
    reads = out["reads"]
    assert reads["#download-dialog"]["open"] is False  # at the end: closed
    assert reads["#dl-title"]["text"] == "Subscribe to a podcast"
    assert reads["#sh-name"]["value"] == "Show 1"  # prefilled with the show's name
    assert reads["#sh-backfill"]["value"] == "0"
    assert reads["#dl-submit"]["text"] == "Subscribe"
    assert reads[".search-subscribed"]["text"] == "Subscribed"
    assert reads[".search-sub-result"]["text"] == 'Subscribed to the podcast "My Folder".'
    assert sent_bodies(out, "POST", "/api/search/subscribe") == [
        {"source": "pods", "item_id": "7001", "backfill": 3, "name": "My Folder"}
    ]


@needs_node
def test_the_subscribe_dialog_checks_the_number_before_it_asks_the_server():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"set": "#sh-backfill", "value": "21"},
            {"submit": "#dl-form"},
            {"read": "#sh-backfill-error"},
            {"set": "#sh-backfill", "value": "abc"},
            {"submit": "#dl-form"},
            {"read": "#sh-backfill-error"},
            {"read": "#download-dialog"},
        ],
        answer(show()),
    )
    assert out["reads"]["#sh-backfill-error"]["text"] == "A number from 0 to 20."
    assert out["reads"]["#download-dialog"]["open"] is True
    assert sent_bodies(out, "POST", "/api/search/subscribe") == []


@needs_node
def test_a_failed_subscribe_shows_the_servers_reason_in_the_dialog_and_keeps_the_button():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
            {"count": ".search-subscribed"},
        ],
        answer(show()),
        {
            "POST /api/search/subscribe": {
                "__status": 409,
                "body": {"detail": "At most 40 podcasts can be subscribed."},
            }
        },
    )
    assert "At most 40 podcasts can be subscribed." in out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["counts"][".search-subscribed"] == 0


@needs_node
def test_a_joined_subscription_says_so_like_the_subscription_pages():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"submit": "#dl-form"},
            {"read": ".search-sub-result"},
        ],
        answer(show()),
        {
            "POST /api/search/subscribe": {
                "__status": 200,
                "body": {"title": "Show 1", "duplicate": True, "other_followers": 2},
            }
        },
    )
    assert "now follow" in out["reads"][".search-sub-result"]["text"]
    assert "2 other" in out["reads"][".search-sub-result"]["text"]


@needs_node
def test_escape_closes_the_subscribe_dialog_and_returns_to_the_button():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"cancel": "#download-dialog"},
            {"read": "#download-dialog"},
            {"read": "#search-subscribe-1"},
        ],
        answer(show()),
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#search-subscribe-1"]["active"] == "search-subscribe-1"
    assert sent_bodies(out, "POST", "/api/search/subscribe") == []


# --- the episodes ------------------------------------------------------------------------------------------


@needs_node
def test_the_first_five_episodes_load_when_the_list_opens_then_twenty_per_click():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"read": "#search-episodes-1"},
            {"count": ".search-episode"},
            {"read": "#search-episodes-more-1"},
            {"read": "#search-episodes-toggle-1"},
        ],
        answer(show()),
        {"POST /api/search/episodes": episodes_answer(1, 5, True)},
    )
    assert out["reads"]["#search-episodes-1"]["hidden"] is False
    assert out["counts"][".search-episode"] == 5
    more = out["reads"]["#search-episodes-more-1"]
    assert more["hidden"] is False
    assert more["text"] == "+20 more"
    assert out["reads"]["#search-episodes-toggle-1"]["attrs"]["aria-expanded"] == "true"
    assert sent_bodies(out, "POST", "/api/search/episodes") == [
        {"source": "pods", "item_id": "7001", "offset": 0, "limit": 5}
    ]


@needs_node
def test_more_asks_for_the_next_twenty_and_goes_away_with_the_last_page():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"click": "#search-episodes-more-1"},
            {"count": ".search-episode"},
            {"read": "#search-episodes-more-1"},
        ],
        answer(show()),
        {"POST /api/search/episodes": episodes_answer(6, 10, False)},
    )
    assert out["counts"][".search-episode"] == 10  # the same canned answer twice: 5 and 5
    assert out["reads"]["#search-episodes-more-1"]["hidden"] is True
    assert sent_bodies(out, "POST", "/api/search/episodes") == [
        {"source": "pods", "item_id": "7001", "offset": 0, "limit": 5},
        {"source": "pods", "item_id": "7001", "offset": 5, "limit": 20},
    ]


@needs_node
def test_closing_and_reopening_the_list_does_not_load_it_again():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"click": "#search-episodes-toggle-1"},
            {"read": "#search-episodes-1"},
            {"click": "#search-episodes-toggle-1"},
            {"count": ".search-episode"},
        ],
        answer(show()),
        {"POST /api/search/episodes": episodes_answer(1, 5, True)},
    )
    assert out["counts"][".search-episode"] == 5
    assert len(sent_bodies(out, "POST", "/api/search/episodes")) == 1


@needs_node
def test_an_episode_is_a_picture_row_with_the_download_icon_like_a_hit():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"read": ".search-episode .search-thumb img"},
            {"read": ".search-episode .search-thumb-duration"},
            {"read": ".search-episode .search-thumb-download"},
            {"read": ".search-episode .search-hit-meta"},
            {"read": ".search-episode .search-hit-description"},
            {"read": ".search-episode h4"},
        ],
        answer(show()),
        {"POST /api/search/episodes": episodes_answer(1, 1, False)},
    )
    reads = out["reads"]
    assert (
        reads[".search-episode .search-thumb img"]["attrs"]["src"]
        == "/api/search/thumb?source=pods&item_id=7001%3A1"
    )
    assert reads[".search-episode .search-thumb-duration"]["text"] == "1:02:05"
    icon = reads[".search-episode .search-thumb-download"]
    assert icon["attrs"]["aria-label"] == "Download: Episode 1"
    assert icon["text"] == ""
    assert reads[".search-episode .search-hit-meta"]["text"] == "1.5 MB · 14/11/2025"
    assert reads[".search-episode .search-hit-description"]["text"] == "Notes 1"
    assert reads[".search-episode h4"]["text"] == "Episode 1"


@needs_node
def test_the_episode_icon_opens_the_dialog_and_downloads_through_the_podcast_flow():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"click": "#search-episode-download-1-1"},
            {"read": "#download-dialog"},
            {"read": "#dl-source"},
            {"read": "#dl-search"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": ".search-episode .search-hit-result"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": episodes_answer(1, 2, False),
            "POST /api/search/episode-download": {
                "__status": 201,
                "body": {"id": 41, "type": "podcast", "status": "queued", "duplicate": False},
            },
        },
    )
    assert out["reads"]["#dl-source"]["text"] == "Episode 1", "the dialog names the episode"
    assert "Show 1" in out["reads"]["#dl-search"]["text"], "and its show"
    assert out["reads"]["#download-dialog"]["open"] is False
    assert (
        out["reads"][".search-episode .search-hit-result"]["text"]
        == "Episode queued as job #41 (status: queued)."
    )
    assert sent_bodies(out, "POST", "/api/search/episode-download") == [
        {"source": "pods", "item_id": "7001:1"}
    ]


@needs_node
def test_a_duplicate_of_an_episode_download_is_said_in_its_row_and_an_error_in_the_dialog():
    duplicate = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"click": "#search-episode-download-1-1"},
            {"submit": "#dl-form"},
            {"read": ".search-episode .search-hit-result"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": episodes_answer(1, 1, False),
            "POST /api/search/episode-download": {
                "__status": 200,
                "body": {"id": 41, "status": "done", "duplicate": True},
            },
        },
    )
    assert "already" in duplicate["reads"][".search-episode .search-hit-result"]["text"]
    failed = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"click": "#search-episode-download-1-1"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": episodes_answer(1, 1, False),
            "POST /api/search/episode-download": {
                "__status": 404,
                "body": {"detail": "This episode is not in the feed (any more)."},
            },
        },
    )
    assert failed["reads"]["#dl-error"]["text"] == "This episode is not in the feed (any more)."
    assert failed["reads"]["#download-dialog"]["open"] is True, "the dialog stays open on an error"


@needs_node
def test_a_failing_episode_list_says_why_and_can_be_tried_again():
    out = run(
        [
            {"click": "#search-episodes-toggle-1"},
            {"read": ".search-episodes-status"},
            {"count": ".search-episode"},
        ],
        answer(show()),
        {
            "POST /api/search/episodes": {
                "__status": 502,
                "body": {"detail": "the Podcast Index refused the API key"},
            }
        },
    )
    assert (
        out["reads"][".search-episodes-status"]["text"] == "the Podcast Index refused the API key"
    )
    assert out["counts"][".search-episode"] == 0


@needs_node
def test_an_empty_list_says_there_are_no_episodes():
    out = run(
        [{"click": "#search-episodes-toggle-1"}, {"read": ".search-episodes-status"}],
        answer(show()),
        {"POST /api/search/episodes": {"episodes": [], "more": False}},
    )
    assert out["reads"][".search-episodes-status"]["text"] == "No episodes found."


# --- a YouTube video: subscribe to its channel --------------------------------------------------------------


def video(thumb=True, subscribed=False, **extra):
    return hit(
        "pods",
        1,
        kind="youtube",
        suggested_target="video",
        suggested_metadata={"title": "A video", "channel": "Fake Channel"},
        subscribe="channel",
        subscribed=subscribed,
        thumb=thumb,
        **extra,
    )


@needs_node
@pytest.mark.parametrize("thumb", [True, False])
def test_a_video_hit_offers_to_subscribe_to_its_channel_next_to_its_download(thumb):
    out = run(
        [
            {"read": "#search-subscribe-1"},
            {"count": ".search-episodes-toggle"},
            {"count": ".search-download"},
        ],
        answer(video(thumb)),
    )
    button = out["reads"]["#search-subscribe-1"]
    assert button["text"] == "Subscribe to channel"
    assert button["attrs"]["aria-label"] == "Subscribe to channel: Fake Channel"
    assert out["counts"][".search-episodes-toggle"] == 0
    assert out["counts"][".search-download"] == 1  # the video keeps its download


@needs_node
def test_the_channel_dialog_has_the_options_of_the_input_pages_channel_variant_and_sends_them():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"read": "#dl-title"},
            {"read": "#ch-name"},
            {"read": "#ch-target"},
            {"count": "#ch-whole"},
            {"set": "#ch-target", "value": "podcast"},
            {"fire": "#ch-target", "type": "change"},
            {"check": "#ch-audio", "value": True},
            {"set": "#ch-backfill", "value": "2"},
            {"submit": "#dl-form"},
            {"read": ".search-sub-result"},
        ],
        answer(video()),
        {
            "POST /api/search/subscribe": {
                "__status": 201,
                "body": {"channel_name": "Fake Channel", "duplicate": False, "other_followers": 0},
            }
        },
    )
    assert out["reads"]["#dl-title"]["text"] == "Subscribe to a channel"
    assert out["reads"]["#ch-name"]["value"] == "Fake Channel"
    assert out["counts"]["#ch-whole"] == 1, "the whole channel can be loaded from the search too"
    assert sent_bodies(out, "POST", "/api/search/subscribe") == [
        {
            "source": "pods",
            "item_id": "pods0001",
            "backfill": 2,
            "name": "Fake Channel",
            "target": "podcast",
            "audio_only": True,
        }
    ]
    assert out["reads"][".search-sub-result"]["text"] == 'Subscribed to the channel "Fake Channel".'


@needs_node
def test_the_channel_backfill_limit_is_15():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"set": "#ch-backfill", "value": "16"},
            {"submit": "#dl-form"},
            {"read": "#ch-backfill-error"},
        ],
        answer(video()),
    )
    assert out["reads"]["#ch-backfill-error"]["text"] == "A number from 0 to 15."
    assert sent_bodies(out, "POST", "/api/search/subscribe") == []


@needs_node
def test_a_followed_channel_says_subscribed():
    out = run(
        [{"read": ".search-subscribed"}, {"count": ".search-subscribe-button"}],
        answer(video(subscribed=True)),
    )
    assert out["reads"][".search-subscribed"]["text"] == "Subscribed"
    assert out["counts"][".search-subscribe-button"] == 0


# --- a source without its key ------------------------------------------------------------------------------


@needs_node
def test_a_source_without_a_key_is_greyed_out_with_the_hint_and_is_not_ticked():
    sources = {
        "sources": [
            {
                "name": "pods",
                "label": "Podcast Index",
                "enabled": False,
                "available": False,
                "unavailable_reason": "api_key_missing",
                "kinds": ["podcast"],
                "allowed_hosts": [],
                "default_target": "podcast",
            },
            {
                "name": "alpha",
                "label": "Alpha",
                "enabled": False,
                "kinds": ["direct"],
                "allowed_hosts": [],
                "default_target": "movies",
            },
        ]
    }
    out = page(
        "/search",
        answers={"/api/search/sources": sources},
        steps=[
            {"click": "#search-options-toggle"},
            {"read": "#search-sources .search-source-disabled .search-source-off"},
            {"read": "#search-sources input"},
        ],
    )
    assert out["errors"] == []
    assert (
        out["reads"]["#search-sources .search-source-disabled .search-source-off"]["text"]
        == "API key missing"
    )
    first = out["reads"]["#search-sources input"]
    assert first["disabled"] is True
    assert first["checked"] is False
    assert first["attrs"]["title"] == "API key missing"


@needs_node
def test_the_admins_switches_show_the_missing_key_and_cannot_switch_it_on():
    sources = {
        "sources": [
            {
                "name": "podcastindex",
                "label": "Podcast Index",
                "enabled": False,
                "available": False,
                "unavailable_reason": "api_key_missing",
                "enabled_by_default": True,
                "kinds": ["podcast"],
                "allowed_hosts": ["podcastindex.org"],
                "default_target": "podcast",
            },
            {
                "name": "archive",
                "label": "Archive",
                "enabled": True,
                "enabled_by_default": True,
                "kinds": ["direct"],
                "allowed_hosts": ["archive.example"],
                "default_target": "movies",
            },
        ]
    }
    out = page(
        "/settings",
        "#sources",
        answers={"/api/search/sources": sources},
        steps=[
            {"read": "#settings-sources-list"},
            {"read": "#settings-source-podcastindex"},
            {"read": "#settings-source-archive"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    text = out["reads"]["#settings-sources-list"]["text"]
    assert "API key missing (set it in .env)" in text
    assert out["reads"]["#settings-source-podcastindex"]["disabled"] is True
    assert out["reads"]["#settings-source-podcastindex"]["checked"] is False
    assert out["reads"]["#settings-source-archive"]["disabled"] is False
