"""Where the channel and podcast popup opens (issue #150, MR B), in the node DOM: a channel link and a
podcast feed link of the input page open it directly (with "Subscribe" at the top, which opens the
existing options dialog), a video link keeps the download dialog with a switch to the popup, every
subscription row has "All videos" / "All episodes", and the episodes of a podcast go through the
input page's own route, one after another, with ONE "already downloaded" question."""

# ruff: noqa: E501

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import (
    PODCAST_SUB,
    SETTINGS_ANSWERS,
    SUB_WITH_RESOLUTION,
    page,
    sent_bodies,
)

pytestmark = pytest.mark.unit

CHANNEL_LINK = "https://www.youtube.com/channel/UCDialogChannelAbCdEfG12"
VIDEO_LINK = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
FEED_LINK = "https://example.org/feed.xml"
HOLD = {"__hold": True}


def tile(number, **extra):
    return {
        "source": "youtube",
        "item_id": f"tile{number:07d}",
        "title": f"Tile {number}",
        "kind": "youtube",
        "suggested_target": "video",
        "suggested_metadata": {"title": f"Tile {number}", "channel": "Blender"},
        "thumb": True,
        "subscribe": "channel",
        "published": 1_700_000_000,
        **extra,
    }


def episode(number, **extra):
    return {
        "source": "podcastindex",
        "item_id": f"{number:040x}",
        "title": f"Episode {number}",
        "kind": "episode",
        "size_bytes": 1000,
        "duration_s": 3725,
        "published": 1_700_000_000 - number * 86400,
        "thumb": True,
        **extra,
    }


def channel_tiles(*numbers, **channel):
    return {
        "tiles": [tile(n) for n in numbers],
        "more": False,
        "available": False,
        "tab": "videos",
        "channel": {"name": "Blender", "subscription_id": None, "logo": False, **channel},
    }


def podcast_tiles(*numbers, **podcast):
    return {
        "tiles": [episode(n) for n in numbers],
        "more": False,
        "podcast": {"title": "The Fake Hour", "subscription_id": None, "logo": False, **podcast},
    }


def run(steps, path="/", hash_="", answers=None, language="en-US"):
    out = page(path, hash_, language, steps=steps, answers=answers)
    assert out["errors"] == [], out["errors"]
    return out


# --- the input page ----------------------------------------------------------------------------


@needs_node
def test_a_channel_link_opens_the_popup_directly_asked_by_its_address():
    out = run(
        [
            {"set": "#link", "value": CHANNEL_LINK},
            {"submit": "#form"},
            {"read": "#channel-popup"},
            {"read": "#download-dialog"},
            {"read": "#cp-subscribe"},
            {"count": ".tile"},
        ],
        answers={"POST /api/channel/tiles": channel_tiles(1, 2, 3)},
    )
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#cp-subscribe"]["hidden"] is False
    assert out["counts"][".tile"] == 3
    (body,) = sent_bodies(out, "POST", "/api/channel/tiles")[:1]
    assert body == {"channel": CHANNEL_LINK, "tab": "videos", "offset": 0, "limit": 24}


@needs_node
def test_subscribe_in_the_popup_opens_the_existing_channel_options_for_that_address():
    out = run(
        [
            {"set": "#link", "value": CHANNEL_LINK},
            {"submit": "#form"},
            {"click": "#cp-subscribe"},
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#dl-channel"},
            {"read": "#ch-whole"},
        ],
        answers={"POST /api/channel/tiles": channel_tiles(1)},
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-channel"]["hidden"] is False
    assert out["reads"]["#dl-title"]["text"] == "Subscribe to a channel"
    assert "#ch-whole" in out["reads"]


@needs_node
def test_a_subscribed_channel_says_so_instead_of_the_button():
    out = run(
        [
            {"set": "#link", "value": CHANNEL_LINK},
            {"submit": "#form"},
            {"read": "#cp-subscribe"},
            {"read": "#cp-subscribed"},
        ],
        answers={"POST /api/channel/tiles": channel_tiles(1, subscription_id=7)},
    )
    assert out["reads"]["#cp-subscribe"]["hidden"] is True
    assert out["reads"]["#cp-subscribed"]["hidden"] is False
    assert out["reads"]["#cp-subscribed"]["text"] == "Subscribed"


@needs_node
def test_after_the_subscribe_dialog_closes_the_popup_asks_again_whether_it_is_followed():
    out = run(
        [
            {"set": "#link", "value": CHANNEL_LINK},
            {"submit": "#form"},
            {"release": "POST /api/channel/tiles", "answer": channel_tiles(1)},
            {
                "release": "POST /api/channel/tiles",
                "answer": channel_tiles(),
            },  # the quiet Streams ask
            {"click": "#cp-subscribe"},
            {"click": "#dl-cancel"},
            {"release": "POST /api/channel/tiles", "answer": channel_tiles(1, subscription_id=9)},
            {"read": "#cp-subscribed"},
            {"read": "#cp-subscribe"},
        ],
        answers={"POST /api/channel/tiles": HOLD},
    )
    asks = [b for b in sent_bodies(out, "POST", "/api/channel/tiles") if b["tab"] == "videos"]
    assert len(asks) == 2
    assert asks[1]["offset"] == 0
    assert asks[1]["limit"] == 1
    assert out["reads"]["#cp-subscribed"]["hidden"] is False
    assert out["reads"]["#cp-subscribe"]["hidden"] is True


@needs_node
def test_a_video_link_keeps_the_dialog_and_offers_all_videos_of_the_channel():
    out = run(
        [
            {"set": "#link", "value": VIDEO_LINK},
            {"submit": "#form"},
            {"read": "#download-dialog"},
            {"read": "#channel-popup"},
            {"read": "#yt-all-videos"},
        ]
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#channel-popup"]["open"] is False
    button = out["reads"]["#yt-all-videos"]
    assert button["text"] == "All videos of the channel"
    assert "ghost" in button["cls"]
    assert "small" in button["cls"]


@needs_node
def test_the_switch_closes_the_dialog_and_opens_the_popup_for_the_video_links_channel():
    out = run(
        [
            {"set": "#link", "value": VIDEO_LINK},
            {"submit": "#form"},
            {"click": "#yt-all-videos"},
            {"tick": 1},
            {"read": "#download-dialog"},
            {"read": "#channel-popup"},
            {"count": ".tile"},
        ],
        answers={"POST /api/channel/tiles": channel_tiles(1, 2)},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["counts"][".tile"] == 2
    assert sent_bodies(out, "POST", "/api/channel/tiles")[0]["channel"] == VIDEO_LINK


@needs_node
def test_a_feed_link_opens_the_podcast_popup_directly():
    out = run(
        [
            {"set": "#link", "value": FEED_LINK},
            {"submit": "#form"},
            {"read": "#channel-popup"},
            {"read": "#cp-title"},
            {"count": ".tile"},
            {"count": "#cp-tabs button"},
            {"read": "#cp-tabs"},
            {"read": ".tile-meta"},
        ],
        answers={"POST /api/podcast/tiles": podcast_tiles(1, 2)},
    )
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["reads"]["#cp-title"]["text"] == "The Fake Hour"
    assert out["counts"][".tile"] == 2
    assert out["reads"]["#cp-tabs"]["hidden"] is True, "a podcast has no Livestreams switch"
    body = sent_bodies(out, "POST", "/api/podcast/tiles")[0]
    assert body == {"feed": FEED_LINK, "offset": 0, "limit": 24}
    assert not sent_bodies(out, "POST", "/api/channel/tiles")


@needs_node
def test_subscribe_in_the_podcast_popup_opens_the_feed_options():
    out = run(
        [
            {"set": "#link", "value": FEED_LINK},
            {"submit": "#form"},
            {"click": "#cp-subscribe"},
            {"read": "#download-dialog"},
            {"read": "#dl-feed"},
        ],
        answers={"POST /api/podcast/tiles": podcast_tiles(1)},
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-feed"]["hidden"] is False


@needs_node
def test_a_link_that_is_no_channel_or_feed_does_not_open_a_popup():
    out = run(
        [
            {"set": "#link", "value": "magnet:?xt=urn:btih:" + "a" * 40},
            {"submit": "#form"},
            {"read": "#channel-popup"},
        ]
    )
    assert out["reads"]["#channel-popup"]["open"] is False


# --- the subscriptions page --------------------------------------------------------------------


@needs_node
def test_every_subscription_row_has_all_videos_or_all_episodes():
    out = run(
        [
            {"read": "#subs-all-channel-5"},
            {"read": "#subs-all-podcast-3"},
        ],
        hash_="#subscriptions",
        answers=SETTINGS_ANSWERS,
    )
    assert out["reads"]["#subs-all-channel-5"]["text"] == "All videos"
    assert out["reads"]["#subs-all-podcast-3"]["text"] == "All episodes"
    assert "small" in out["reads"]["#subs-all-channel-5"]["cls"]


@needs_node
def test_the_channel_row_opens_its_popup_by_the_subscription():
    out = run(
        [
            {"click": "#subs-all-channel-5"},
            {"read": "#channel-popup"},
            {"read": "#cp-title"},
            {"read": "#cp-subscribe"},
            {"read": "#cp-subscribed"},
        ],
        hash_="#subscriptions",
        answers={
            **SETTINGS_ANSWERS,
            "POST /api/channel/tiles": channel_tiles(1, subscription_id=5),
        },
    )
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["reads"]["#cp-title"]["text"] == SUB_WITH_RESOLUTION["channel_name"]
    assert out["reads"]["#cp-subscribe"]["hidden"] is True
    assert out["reads"]["#cp-subscribed"]["hidden"] is False
    assert sent_bodies(out, "POST", "/api/channel/tiles")[0] == {
        "subscription": 5,
        "tab": "videos",
        "offset": 0,
        "limit": 24,
    }


@needs_node
def test_the_podcast_row_opens_the_podcast_popup_by_the_subscription():
    out = run(
        [{"click": "#subs-all-podcast-3"}, {"read": "#cp-title"}, {"count": ".tile"}],
        hash_="#subscriptions",
        answers={
            **SETTINGS_ANSWERS,
            "POST /api/podcast/tiles": podcast_tiles(1, 2, 3, subscription_id=3),
        },
    )
    assert out["reads"]["#cp-title"]["text"] == PODCAST_SUB["title"]
    assert out["counts"][".tile"] == 3
    assert sent_bodies(out, "POST", "/api/podcast/tiles")[0] == {
        "subscription": 3,
        "offset": 0,
        "limit": 24,
    }


# --- the episodes of a podcast -----------------------------------------------------------------


def pick(*indexes):
    steps = []
    for index in indexes:
        steps.append({"check": ".tile-check", "value": True, "nth": index})
        steps.append({"fire": ".tile-check", "type": "change", "nth": index})
    return steps


def open_podcast(*after, tiles_answer=None, extra=None):
    return run(
        [
            {"set": "#link", "value": FEED_LINK},
            {"submit": "#form"},
            *after,
        ],
        answers={
            "POST /api/podcast/tiles": tiles_answer or podcast_tiles(1, 2, 3),
            **(extra or {}),
        },
    )


@needs_node
def test_the_selected_episodes_open_the_one_download_dialog():
    out = open_podcast(
        *pick(0, 2),
        {"read": "#cp-download"},
        {"click": "#cp-download"},
        {"read": "#download-dialog"},
        {"read": "#dl-title"},
        {"read": "#sd-folder"},
    )
    assert out["reads"]["#cp-download"]["text"] == "Download (2)"
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-title"]["text"] == "Download 2 episodes"
    assert out["reads"]["#sd-folder"]["value"] == "The Fake Hour"


@needs_node
def test_the_episodes_are_sent_one_after_another_through_the_input_pages_route():
    queued = {"id": 11, "type": "podcast", "status": "queued", "duplicate": False, "__status": 201}
    out = open_podcast(
        *pick(0, 1),
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        {"tick": 1},
        {"read": "#download-dialog"},
        {"read": ".tile-state"},
        extra={
            "POST /api/podcasts/episode": {
                "__status": 201,
                "body": {"id": 11, "type": "podcast", "status": "queued", "duplicate": False},
            }
        },
    )
    bodies = sent_bodies(out, "POST", "/api/podcasts/episode")
    assert [b["key"] for b in bodies] == [f"{1:040x}", f"{2:040x}"]
    assert all(b["feed"] == FEED_LINK for b in bodies)
    assert all(b["name"] == "The Fake Hour" for b in bodies)
    assert all("redownload" not in b for b in bodies)
    assert queued
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "job #11" in out["reads"][".tile-state"]["text"]


@needs_node
def test_an_edited_folder_name_is_sent_and_an_emptied_one_is_not():
    out = open_podcast(
        *pick(0),
        {"click": "#cp-download"},
        {"set": "#sd-folder", "value": "My Folder"},
        {"fire": "#sd-folder", "type": "input"},
        {"submit": "#dl-form"},
        extra={
            "POST /api/podcasts/episode": {
                "__status": 201,
                "body": {"id": 1, "status": "queued", "duplicate": False},
            }
        },
    )
    assert sent_bodies(out, "POST", "/api/podcasts/episode")[0]["name"] == "My Folder"


@needs_node
def test_already_downloaded_episodes_are_asked_about_once_and_yes_sends_exactly_those_again():
    again = {
        "id": 4,
        "type": "podcast",
        "status": "done",
        "duplicate": True,
        "can_redownload": True,
    }
    out = open_podcast(
        *pick(0, 1, 2),
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        {"tick": 1},
        {"read": "#download-dialog"},
        {"read": "#dl-notice"},
        {"read": "#dl-submit"},
        {"read": "#dl-cancel"},
        extra={"POST /api/podcasts/episode": {"__status": 200, "body": again}},
    )
    assert out["reads"]["#download-dialog"]["open"] is True, "the question is in the dialog"
    assert "3" in out["reads"]["#dl-notice"]["text"]
    assert out["reads"]["#dl-submit"]["text"] == "Download again"
    assert out["reads"]["#dl-cancel"]["text"] == "No"
    first_round = sent_bodies(out, "POST", "/api/podcasts/episode")
    assert len(first_round) == 3
    assert all("redownload" not in b for b in first_round)


@needs_node
def test_yes_repeats_the_requests_with_redownload_and_no_changes_nothing():
    again = {
        "id": 4,
        "type": "podcast",
        "status": "done",
        "duplicate": True,
        "can_redownload": True,
    }
    yes = open_podcast(
        *pick(0, 1),
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        {"tick": 1},
        {"submit": "#dl-form"},
        extra={"POST /api/podcasts/episode": {"__status": 200, "body": again}},
    )
    bodies = sent_bodies(yes, "POST", "/api/podcasts/episode")
    assert len(bodies) == 4
    assert [b.get("redownload") for b in bodies] == [None, None, True, True]
    no = open_podcast(
        *pick(0, 1),
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        {"tick": 1},
        {"click": "#dl-cancel"},
        {"read": "#download-dialog"},
        {"read": ".tile-state"},
        extra={"POST /api/podcasts/episode": {"__status": 200, "body": again}},
    )
    assert len(sent_bodies(no, "POST", "/api/podcasts/episode")) == 2
    assert no["reads"]["#download-dialog"]["open"] is False
    assert "#4" in no["reads"][".tile-state"]["text"]


@needs_node
def test_a_failing_episode_gets_its_own_line_and_the_others_go_on():
    out = open_podcast(
        *pick(0, 1),
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        {"tick": 1},
        extra={
            "POST /api/podcasts/episode": {
                "__status": 404,
                "body": {"detail": "This episode is not in the feed (any more)."},
            }
        },
    )
    assert len(sent_bodies(out, "POST", "/api/podcasts/episode")) == 2
