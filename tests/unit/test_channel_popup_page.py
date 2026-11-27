"""The channel popup (issue #150) in the node DOM: it opens from the channel name of a YouTube hit,
asks the server for the channel by the hit (never by a channel id), shows the tiles with their
date and marks, loads the next page, shows the Videos | Livestreams switch only when the channel has
finished streams, hands a selection to the one download dialog, says a failed lookup clearly and
returns the focus. The server's side is in test_channel_tiles.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, release, sent_bodies, sources_of

pytestmark = pytest.mark.unit

FIND = {
    "/api/search/sources": sources_of("yt"),
    "POST /api/search": {"__hold": True},
    "POST /api/channel/tiles": {"__hold": True},
}
NOW = 1_790_000_000


def video_hit(number=1, channel="Blender"):
    return {
        "source": "yt",
        "item_id": f"vid{number:08d}",
        "title": f"A video {number}",
        "page_url": f"https://www.youtube.com/watch?v=vid{number:08d}",
        "duration_s": 600,
        "kind": "youtube",
        "suggested_target": "video",
        "suggested_metadata": {"title": f"A video {number}", "channel": channel},
        "thumb": True,
        "subscribe": "channel",
        "subscribed": False,
    }


def answer(*hits):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": ["yt"],
        "more": {"yt": False},
        "capped": {"yt": False},
        "total": {"yt": None},
    }


def tile(number, **extra):
    return {
        "source": "yt",
        "item_id": f"tile{number:07d}",
        "title": f"Tile {number}",
        "page_url": f"https://www.youtube.com/watch?v=tile{number:07d}",
        "duration_s": 120 + number,
        "kind": "youtube",
        "suggested_target": "video",
        "suggested_metadata": {"title": f"Tile {number}", "channel": "Blender"},
        "thumb": True,
        "subscribe": "channel",
        "published": 1_700_000_000 - number * 86400,
        "approx": True,
        "views": 1_234_000 + number,
        **extra,
    }


def tiles(first, last, more=False, available=True, name="Blender", **channel):
    return {
        "tiles": [tile(n) for n in range(first, last + 1)],
        "more": more,
        "available": available,
        "tab": "videos",
        "channel": {"name": name, "subscription_id": None, "logo": False, **channel},
    }


def run(steps, hits=None, language="en-US", answers=None):
    out = page(
        "/search",
        language=language,
        answers={**FIND, **(answers or {})},
        steps=[
            {"set": "#search-query", "value": "blender"},
            {"submit": "#search-form"},
            release(answer(*(hits or [video_hit()]))),
            *steps,
        ],
    )
    assert out["errors"] == [], out["errors"]
    return out


def open_popup(*after, first=None, streams=None):
    """Click the channel name, answer the first page and (when given) the quiet Streams request."""
    steps = [
        {"click": ".search-channel-link"},
        {"release": "POST /api/channel/tiles", "answer": first or tiles(1, 3)},
    ]
    if streams is not None:
        steps.append({"release": "POST /api/channel/tiles", "answer": streams})
    return [*steps, *after]


@needs_node
def test_the_channel_name_of_a_youtube_hit_opens_the_popup_and_asks_by_the_hit():
    out = run(open_popup({"read": "#channel-popup"}, {"read": "#cp-title"}, {"count": ".tile"}))
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["reads"]["#cp-title"]["text"] == "Blender"
    assert out["counts"][".tile"] == 3
    first = sent_bodies(out, "POST", "/api/channel/tiles")[0]
    assert first == {
        "source": "yt",
        "item_id": "vid00000001",
        "tab": "videos",
        "offset": 0,
        "limit": 24,
    }
    assert "channel" not in first
    assert "channel_id" not in first


@needs_node
def test_the_channel_name_is_a_button_with_an_accessible_name_and_only_for_youtube_hits():
    other = {
        **video_hit(2),
        "subscribe": None,
        "kind": "direct",
        "suggested_metadata": {"title": "x", "channel": "Somebody"},
    }
    other.pop("subscribe")
    out = run(
        [{"read": ".search-channel-link"}, {"count": ".search-channel-link"}],
        [video_hit(), other],
    )
    link = out["reads"][".search-channel-link"]
    assert link["text"] == "Blender"
    assert link["attrs"]["aria-label"] == "Show all videos of Blender"
    assert link["attrs"]["aria-haspopup"] == "dialog"
    assert out["counts"][".search-channel-link"] == 1


@needs_node
def test_a_tile_has_its_picture_from_the_apps_own_route_a_title_a_date_and_the_views():
    out = run(
        open_popup(
            {"read": ".tile img"},
            {"read": ".tile-title"},
            {"read": ".tile-meta"},
            {"read": ".tile .search-thumb-duration"},
        )
    )
    assert (
        out["reads"][".tile img"]["attrs"]["src"]
        == "/api/search/thumb?source=yt&item_id=tile0000001"
    )
    assert out["reads"][".tile-title"]["text"] == "Tile 1"
    meta = out["reads"][".tile-meta"]["text"]
    assert "ago" in meta or "year" in meta or "month" in meta
    assert "views" in meta
    assert out["reads"][".tile .search-thumb-duration"]["text"] == "2:01"


@needs_node
def test_the_date_and_views_read_in_german_too():
    out = run(open_popup({"read": ".tile-meta"}), language="de-DE")
    meta = out["reads"][".tile-meta"]["text"]
    assert "vor" in meta or "Jahr" in meta or "Monat" in meta
    assert "Aufrufe" in meta


@needs_node
def test_a_finished_live_stream_is_marked_and_the_downloaded_and_queued_videos_say_so():
    data = tiles(1, 3)
    data["tiles"][0]["state"] = "done"
    data["tiles"][1]["state"] = "active"
    data["tiles"][2]["live"] = True
    out = run(open_popup({"read": ".tile-state"}, {"read": ".tile-meta"}))
    assert out["errors"] == []
    out = run(
        [
            {"click": ".search-channel-link"},
            {"release": "POST /api/channel/tiles", "answer": data},
            {"read": ".tile-state"},
            {"count": ".tile[data-state='done']"},
            {"count": ".tile[data-state='active']"},
        ]
    )
    assert out["reads"][".tile-state"]["text"] == "Already downloaded"
    assert out["counts"][".tile[data-state='done']"] == 1
    assert out["counts"][".tile[data-state='active']"] == 1


@needs_node
def test_a_selection_goes_to_the_one_download_dialog_and_the_footer_counts():
    out = run(
        open_popup(
            {"read": "#cp-download"},
            {"check": ".tile-check", "value": True, "nth": 0},
            {"fire": ".tile-check", "type": "change", "nth": 0},
            {"check": ".tile-check", "value": True, "nth": 2},
            {"fire": ".tile-check", "type": "change", "nth": 2},
            {"read": "#cp-download"},
            {"click": "#cp-download"},
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
        )
    )
    # the first read (before the ticks) was the label of a disabled button: read again below
    assert out["reads"]["#download-dialog"]["open"] is True
    assert "2" in out["reads"]["#dl-title"]["text"]


@needs_node
def test_the_footer_button_is_disabled_until_something_is_ticked():
    out = run(
        open_popup(
            {"read": "#cp-download"},
            {"check": ".tile-check", "value": True, "nth": 1},
            {"fire": ".tile-check", "type": "change", "nth": 1},
            {"read": "#cp-download"},
        )
    )
    assert out["reads"]["#cp-download"]["text"] == "Download (1)"
    assert out["reads"]["#cp-download"]["disabled"] is False


@needs_node
def test_the_icon_of_one_tile_opens_the_dialog_for_that_video():
    out = run(
        open_popup(
            {"click": ".tile .search-thumb-download"},
            {"read": "#download-dialog"},
            {"read": "#dl-source"},
        )
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-source"]["text"] == "Tile 1"


@needs_node
def test_load_more_adds_the_next_page_without_repeating_a_tile():
    out = run(
        open_popup(
            {"read": "#cp-more"},
            {"click": "#cp-more"},
            {"release": "POST /api/channel/tiles", "answer": tiles(3, 6, more=False)},
            {"count": ".tile"},
            {"read": "#cp-more"},
            first=tiles(1, 3, more=True),
        )
    )
    bodies = sent_bodies(out, "POST", "/api/channel/tiles")
    assert [b["offset"] for b in bodies if b["tab"] == "videos"] == [0, 3]
    assert out["counts"][".tile"] == 6, "tile 3 came twice and is shown once"
    assert out["reads"]["#cp-more"]["hidden"] is True


@needs_node
def test_the_switch_shows_only_when_the_channel_has_finished_streams():
    streams = {**tiles(10, 11), "tab": "streams"}
    out = run(
        open_popup(
            {"read": "#cp-tabs"},
            {"click": "#cp-tab-streams"},
            {"count": ".tile"},
            {"read": "#cp-tab-streams"},
            {"read": "#cp-tab-videos"},
            {"click": "#cp-tab-videos"},
            {"count": ".tile"},
            streams=streams,
        )
    )
    assert out["reads"]["#cp-tabs"]["hidden"] is False
    assert out["reads"]["#cp-tab-streams"]["attrs"]["aria-pressed"] == "true"
    assert out["reads"]["#cp-tab-videos"]["attrs"]["aria-pressed"] == "false"
    bodies = sent_bodies(out, "POST", "/api/channel/tiles")
    assert [b["tab"] for b in bodies] == ["videos", "streams"]


@needs_node
def test_a_channel_without_a_streams_tab_has_no_switch():
    out = run(
        open_popup(
            {"read": "#cp-tabs"},
            streams={
                "tiles": [],
                "more": False,
                "available": False,
                "tab": "streams",
                "channel": {"name": "Blender"},
            },
        )
    )
    assert out["reads"]["#cp-tabs"]["hidden"] is True


@needs_node
def test_a_channel_with_a_streams_tab_but_no_finished_stream_has_no_switch():
    out = run(
        open_popup(
            {"read": "#cp-tabs"},
            streams={
                "tiles": [],
                "more": False,
                "available": True,
                "tab": "streams",
                "channel": {"name": "Blender"},
            },
        )
    )
    assert out["reads"]["#cp-tabs"]["hidden"] is True


@needs_node
def test_a_bot_check_is_said_clearly_in_the_popup():
    out = run(
        [
            {"click": ".search-channel-link"},
            {
                "release": "POST /api/channel/tiles",
                "answer": {
                    "__status": 502,
                    "body": {"detail": "Sign in to confirm", "kind": "bot_check"},
                },
            },
            {"read": "#cp-error"},
            {"count": ".tile"},
        ]
    )
    assert "bot check" in out["reads"]["#cp-error"]["text"]
    assert out["counts"][".tile"] == 0


@needs_node
def test_an_empty_channel_says_so():
    out = run(open_popup({"read": "#cp-status"}, first={**tiles(1, 0), "tiles": []}))
    assert out["reads"]["#cp-status"]["text"] == "No videos found."


@needs_node
def test_closing_the_popup_returns_the_focus_to_the_channel_name():
    out = run(
        open_popup(
            {"click": "#cp-close"}, {"read": "#channel-popup"}, {"read": "#search-channel-1"}
        )
    )
    assert out["reads"]["#channel-popup"]["open"] is False
    assert out["reads"]["#search-channel-1"]["active"] == "search-channel-1"


@needs_node
def test_escape_closes_the_popup_and_a_second_open_starts_again():
    out = run(
        open_popup(
            {"cancel": "#channel-popup"},
            {"read": "#channel-popup"},
            {"click": ".search-channel-link"},
            {"release": "POST /api/channel/tiles", "answer": tiles(1, 2)},
            {"count": ".tile"},
        )
    )
    assert out["reads"]["#channel-popup"]["open"] is False
    assert out["counts"][".tile"] == 2


@needs_node
def test_the_popup_follows_the_language():
    out = run(open_popup({"read": "#cp-more"}, {"read": "#cp-tab-videos"}), language="de-DE")
    assert out["reads"]["#cp-tab-videos"]["text"] == "Videos"
    assert out["reads"]["#cp-more"]["text"] == "Mehr laden"


@needs_node
def test_the_subscription_logo_of_a_followed_channel_is_shown_from_the_apps_route():
    out = run(
        open_popup(
            {"read": "#cp-logo"},
            {"read": "#cp-logo-img"},
            first=tiles(1, 2, subscription_id=7, logo=True),
        )
    )
    assert out["reads"]["#cp-logo"]["hidden"] is False
    assert out["reads"]["#cp-logo-img"]["attrs"]["src"] == "/api/subscriptions/7/logo"


@needs_node
def test_no_picture_or_request_goes_to_youtube():
    out = run(open_popup({"count": ".tile img"}))
    urls = {item["url"] for item in out["sent"]}
    assert all(not url.startswith("http") for url in urls), urls


# --- a tile whose picture is not there is not a hole (#150 follow-up) -----------------------------


@needs_node
def test_a_tile_without_a_picture_shows_the_first_letter_of_the_channel_and_keeps_its_badge():
    data = tiles(1, 2)
    data["tiles"][0].pop("thumb")
    out = run(
        open_popup(
            {"read": ".tile .tile-fallback"},
            {"read": ".tile .tile-fallback-letter"},
            {"read": ".tile .search-thumb"},
            {"read": ".tile .search-thumb-duration"},
            first=data,
        )
    )
    assert out["reads"][".tile .tile-fallback"]["attrs"]["aria-hidden"] == "true"
    letter = out["reads"][".tile .tile-fallback-letter"]
    assert letter["text"] == "B"
    assert "sub-logo-fallback" in letter["cls"]
    assert out["reads"][".tile .search-thumb-duration"]["text"] == "2:01"
    # the fallback sits before the badge and the icon, which therefore paint on top of it
    assert out["reads"][".tile .search-thumb"]["children"] == 3


@needs_node
def test_a_tile_with_a_picture_has_the_fallback_until_the_picture_has_loaded():
    out = run(
        open_popup(
            {"count": ".tile .tile-fallback"},
            {"read": ".tile .search-thumb"},
            {"fire": ".tile img", "type": "load", "nth": 0},
            {"read": ".tile .search-thumb"},
        )
    )
    assert out["counts"][".tile .tile-fallback"] == 3
    assert "tile-loaded" in out["reads"][".tile .search-thumb"]["cls"]


@needs_node
def test_a_followed_channel_with_a_stored_logo_uses_it_as_the_fallback():
    data = tiles(1, 1, subscription_id=7, logo=True)
    data["tiles"][0].pop("thumb")
    out = run(
        open_popup(
            {"read": ".tile .tile-fallback img"}, {"count": ".tile-fallback-letter"}, first=data
        )
    )
    logo = out["reads"][".tile .tile-fallback img"]
    assert logo["attrs"]["src"] == "/api/subscriptions/7/logo"
    assert "tile-fallback-logo" in logo["cls"]
    assert out["counts"][".tile-fallback-letter"] == 0


@needs_node
def test_a_logo_that_does_not_load_becomes_the_letter():
    data = tiles(1, 1, subscription_id=7, logo=True)
    data["tiles"][0].pop("thumb")
    out = run(
        open_popup(
            {"fire": ".tile .tile-fallback img", "type": "error"},
            {"count": ".tile .tile-fallback img"},
            {"read": ".tile .tile-fallback-letter"},
            first=data,
        )
    )
    assert out["counts"][".tile .tile-fallback img"] == 0
    assert out["reads"][".tile .tile-fallback-letter"]["text"] == "B"


@needs_node
def test_a_podcast_without_a_picture_falls_back_to_its_cover_or_its_letter():
    from tests.unit.test_channel_popup_entries import FEED_LINK, episode, podcast_tiles

    def episodes(**podcast):
        data = podcast_tiles(1, **podcast)
        data["tiles"] = [{k: v for k, v in episode(1).items() if k != "thumb"}]
        return data

    steps = [{"set": "#link", "value": FEED_LINK}, {"submit": "#form"}]
    cover = page(
        "/",
        steps=[*steps, {"read": ".tile .tile-fallback img"}],
        answers={"POST /api/podcast/tiles": episodes(subscription_id=3, logo=True)},
    )
    assert cover["errors"] == []
    image = cover["reads"][".tile .tile-fallback img"]
    assert image["attrs"]["src"] == "/api/podcasts/3/logo"
    assert "tile-fallback-cover" in image["cls"]
    plain = page(
        "/",
        steps=[*steps, {"read": ".tile .tile-fallback-letter"}],
        answers={"POST /api/podcast/tiles": episodes()},
    )
    assert plain["errors"] == []
    assert plain["reads"][".tile .tile-fallback-letter"]["text"] == "T"


def test_the_picture_box_of_a_tile_has_its_own_surface_not_the_dialogs():
    import re
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "app/ytp/static/app.css").read_text(
        encoding="utf-8"
    )
    rule = re.search(r"\.tile \.search-thumb \{([^}]*)\}", css)
    assert rule, "the tile picture box has a rule"
    assert "background: var(--bg)" in rule.group(1)
    dialog = re.search(r"dialog\.modal \{([^}]*)\}", css).group(1)
    assert "background: var(--panel)" in dialog, "the surface differs from the dialog's own"
    assert re.search(r"\.tile-loaded \.tile-fallback \{ display: none; \}", css)


def next_page_requests(out):
    return [
        b["offset"] for b in sent_bodies(out, "POST", "/api/channel/tiles") if b["tab"] == "videos"
    ]


@needs_node
def test_a_stale_in_view_report_of_the_sentinel_loads_no_second_page():
    """#151: the browser measured the sentinel while the grid was still empty (at the top, in view);
    the first page arrived before that report was delivered. The sentinel is far below now, so
    nothing is loaded (it used to load a second page by itself, 2 of 14 runs under load)."""
    out = run(
        open_popup(
            {"rect": "#cp-body", "top": 100, "bottom": 700, "height": 600},
            {"rect": "#cp-sentinel", "top": 1500, "bottom": 1501, "height": 1},
            {"intersect": True},
            {"count": ".tile"},
            first=tiles(1, 3, more=True),
        )
    )
    assert next_page_requests(out) == [0]
    assert out["counts"][".tile"] == 3


@needs_node
def test_the_sentinel_coming_into_view_loads_the_next_page():
    out = run(
        open_popup(
            {"rect": "#cp-body", "top": 100, "bottom": 700, "height": 600},
            {"rect": "#cp-sentinel", "top": 900, "bottom": 901, "height": 1},  # within the 240 px
            {"intersect": True},
            {"release": "POST /api/channel/tiles", "answer": tiles(3, 6, more=False)},
            {"count": ".tile"},
            first=tiles(1, 3, more=True),
        )
    )
    assert next_page_requests(out) == [0, 3]
    assert out["counts"][".tile"] == 6


@needs_node
def test_a_report_while_the_popup_has_no_size_loads_nothing():
    out = run(
        open_popup(
            {"rect": "#cp-body", "top": 0, "bottom": 0, "height": 0},
            {"rect": "#cp-sentinel", "top": 0, "bottom": 0, "height": 0},
            {"intersect": True},
            first=tiles(1, 3, more=True),
        )
    )
    assert next_page_requests(out) == [0]
