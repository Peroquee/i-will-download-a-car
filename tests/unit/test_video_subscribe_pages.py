# ruff: noqa: E501
"""Subscribe and "Load whole channel" in the download dialog of ONE YouTube video (#144), in the node DOM.

The input page's video dialog and the search's dialog of a single YouTube hit hold the same block
(one DOM node, moved into the search dialog and back): the checkbox, its options, "Load whole channel",
or "Channel already followed" with the run of the back catalogue. The order is the download first, then
the subscription, then the question of #137. The server's side (the hit names its subscription, never
the channel) is in test_search_podcasts.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_download_dialog import CHANNEL_ANSWER, PREVIEW
from tests.unit.test_page_scripts import (
    PROBE,
    VIDEO,
    open_dialog,
    page,
    posts,
    sent_bodies,
)
from tests.unit.test_search_dialog import mix, mixed_page

pytestmark = pytest.mark.unit

CHANNEL_ID = PROBE["channel_id"]
START = {"__status": 201, "body": {"run": {"status": "running"}}}
RUNNING = {"status": "running", "done": 120, "total": 840, "failed": 0}
FOLLOWING = {"id": 4, "channel_id": CHANNEL_ID, "channel_name": "Blender", "following": True}
NOT_MINE = {"id": 9, "channel_id": CHANNEL_ID, "channel_name": "Blender", "following": False}


def subscriptions(*subs):
    return {"/api/subscriptions": {"subscriptions": list(subs)}}


def hidden(out, selector):
    return out["reads"][selector]["hidden"]


def reads(*selectors):
    return [{"read": selector} for selector in selectors]


# --- the input page ------------------------------------------------------------------------------------------


@needs_node
def test_the_video_dialog_offers_the_subscription_and_the_whole_channel_only_when_ticked():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            *reads("#yt-follow-box", "#yt-followed", "#yt-whole-row", "#yt-backfill-row"),
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"read": "#yt-whole-row"},
            {"read": "#yt-backfill-row"},
            {"read": "#yt-whole"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert hidden(out, "#yt-follow-box") is False
    assert hidden(out, "#yt-followed") is True
    # the second read of a selector overwrites the first: the ticked state
    assert hidden(out, "#yt-whole-row") is False
    assert hidden(out, "#yt-backfill-row") is False
    assert out["reads"]["#yt-whole"]["checked"] is False
    unticked = page("/input", steps=[*open_dialog(VIDEO), {"tick": 1}, *reads("#yt-whole-row")])
    assert hidden(unticked, "#yt-whole-row") is True


@needs_node
def test_a_music_track_has_no_subscription_block():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"set": "#yt-target", "value": "music"},
            {"fire": "#yt-target", "type": "change"},
            *reads("#yt-subscribe-row"),
        ],
    )
    assert hidden(out, "#yt-subscribe-row") is True


@needs_node
def test_a_followed_channel_says_so_and_offers_the_whole_channel_instead_of_the_checkbox():
    out = page(
        "/",
        answers=subscriptions(FOLLOWING),
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            *reads(
                "#yt-follow-box", "#yt-followed", "#yt-whole-row", "#yt-run", "#yt-backfill-row"
            ),
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert hidden(out, "#yt-follow-box") is True
    assert hidden(out, "#yt-followed") is False
    assert out["reads"]["#yt-followed"]["text"] == "Channel already followed."
    assert hidden(out, "#yt-whole-row") is False
    assert hidden(out, "#yt-run") is True
    assert hidden(out, "#yt-backfill-row") is True


@needs_node
@pytest.mark.parametrize(
    ("run", "line"),
    [
        (RUNNING, "Back catalogue: 120 / 840 · running"),
        (
            {"status": "paused", "reason": "manual", "done": 5, "total": 9, "failed": 0},
            "Back catalogue: 5 / 9 · paused",
        ),
    ],
)
def test_a_followed_channel_with_an_active_run_shows_the_run_and_no_second_start(run, line):
    out = page(
        "/",
        answers=subscriptions({**FOLLOWING, "backcatalog": run}),
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            *reads("#yt-whole-row", "#yt-run", "#yt-followed"),
        ],
    )
    assert hidden(out, "#yt-run") is False
    assert out["reads"]["#yt-run"]["text"] == line
    assert hidden(out, "#yt-whole-row") is True
    assert hidden(out, "#yt-followed") is False


@needs_node
def test_a_finished_run_does_not_count_as_a_run():
    out = page(
        "/",
        answers=subscriptions(
            {**FOLLOWING, "backcatalog": {"status": "done", "done": 9, "total": 9}}
        ),
        steps=[*open_dialog(VIDEO), {"tick": 1}, *reads("#yt-whole-row", "#yt-run")],
    )
    assert hidden(out, "#yt-whole-row") is False
    assert hidden(out, "#yt-run") is True


@needs_node
def test_a_channel_somebody_else_follows_still_offers_the_checkbox_to_this_account():
    out = page(
        "/",
        answers=subscriptions(NOT_MINE),
        steps=[*open_dialog(VIDEO), {"tick": 1}, *reads("#yt-follow-box", "#yt-followed")],
    )
    assert hidden(out, "#yt-follow-box") is False
    assert hidden(out, "#yt-followed") is True


@needs_node
def test_download_subscription_and_the_question_follow_each_other_and_start_starts_the_run():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": PREVIEW,
            "POST /api/subscriptions/5/backcatalog": START,
        },
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-backfill", "value": "5"},
            {"check": "#yt-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads(
                "#download-dialog", "#dl-title", "#dl-catalogue-lines", "#dl-submit", "#dl-cancel"
            ),
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#result", "#link"),
        ],
    )
    assert out["errors"] == [], out["errors"]
    order = [
        (m, u)
        for m, u in out["fetched"]
        if m == "POST" and u.startswith(("/api/youtube/download", "/api/subscriptions"))
    ]
    assert order == [
        ("POST", "/api/youtube/download"),
        ("POST", "/api/subscriptions"),
        ("POST", "/api/subscriptions/5/backcatalog/preview"),
        ("POST", "/api/subscriptions/5/backcatalog"),
    ]
    # the bodies are those of the dialog without the whole channel
    assert sent_bodies(out, "POST", "/api/youtube/download") == [
        {"url": VIDEO, "channel": "Blender", "title": "Big Buck Bunny"}
    ]
    assert sent_bodies(out, "POST", "/api/subscriptions") == [
        {"channel": VIDEO, "name": "Blender", "backfill": 5}
    ]
    assert out["reads"]["#dl-title"]["text"] == "Load the whole channel"
    assert "840 videos are not downloaded yet" in out["reads"]["#dl-catalogue-lines"]["text"]
    assert out["reads"]["#dl-submit"]["text"] == "Start"
    assert out["reads"]["#dl-cancel"]["text"] == "Not now"
    result = out["reads"]["#result"]["text"]
    assert "Job #1" in result, "the page says the video too"
    assert 'Subscribed to the channel "Blender".' in result
    assert "Loading the older videos has started" in result
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#link"]["value"] == ""


@needs_node
def test_without_the_whole_channel_the_dialog_closes_at_once_and_nothing_is_counted():
    out = page(
        "/",
        answers={"POST /api/subscriptions": CHANNEL_ANSWER},
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#result"),
        ],
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert posts(out, "/api/subscriptions/5/backcatalog/preview") == []
    assert 'Subscribed to the channel "Blender".' in out["reads"]["#result"]["text"]


@needs_node
def test_a_followed_channel_sends_no_second_subscription_and_goes_straight_to_the_question():
    out = page(
        "/",
        answers={
            **subscriptions(FOLLOWING),
            "POST /api/subscriptions/4/backcatalog/preview": PREVIEW,
        },
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#yt-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#dl-title", "#dl-catalogue-subscribed", "#dl-submit", "#download-dialog"),
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert posts(out, "/api/subscriptions") == [], "the channel is followed already"
    assert len(posts(out, "/api/youtube/download")) == 1
    assert len(posts(out, "/api/subscriptions/4/backcatalog/preview")) == 1
    assert out["reads"]["#dl-title"]["text"] == "Load the whole channel"
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-submit"]["text"] == "Start"


@needs_node
def test_a_followed_channel_with_a_run_sends_neither_a_subscription_nor_a_question():
    out = page(
        "/",
        answers=subscriptions({**FOLLOWING, "backcatalog": RUNNING}),
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#result"),
        ],
    )
    assert posts(out, "/api/subscriptions") == []
    assert [u for m, u in out["fetched"] if m == "POST" and "backcatalog" in u] == []
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "Job #1" in out["reads"]["#result"]["text"]


@needs_node
@pytest.mark.parametrize("whole", [False, True])
def test_a_refused_subscription_leaves_the_queued_video_and_the_page_says_both(whole):
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": {
                "__status": 409,
                "body": {"detail": "At most 50 channels can be subscribed."},
            }
        },
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            *([{"check": "#yt-whole", "value": True}] if whole else []),
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#result"),
        ],
    )
    assert out["errors"] == [], out["errors"]
    result = out["reads"]["#result"]
    assert len(posts(out, "/api/youtube/download")) == 1
    assert "Job #1" in result["text"], "the video stays queued and is named"
    assert "Subscribing did not work. At most 50 channels can be subscribed." in result["text"]
    assert "bad" in result["cls"] or "error" in result["cls"]
    assert out["reads"]["#download-dialog"]["open"] is False
    assert [u for m, u in out["fetched"] if m == "POST" and "backcatalog" in u] == [], (
        "no question after a refusal"
    )


@needs_node
def test_a_wrong_number_of_older_videos_is_shown_at_the_field_and_nothing_is_sent():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-backfill", "value": "99"},
            {"submit": "#dl-form"},
            *reads("#yt-backfill-error", "#download-dialog"),
        ],
    )
    assert out["reads"]["#yt-backfill-error"]["text"] != ""
    assert posts(out, "/api/youtube/download") == []
    assert out["reads"]["#download-dialog"]["open"] is True


# --- the search ------------------------------------------------------------------------------------------------


def video_hit(number=1, **extra):
    found = mix("youtube", number, "video", title=f"Video {number}", channel="Blender")
    found.update({"subscribe": "channel", "subscribed": False, **extra})
    return found


SEARCH_SUBSCRIBED = {"__status": 201, "body": CHANNEL_ANSWER["body"]}


def search_page(hits, steps, **answers):
    return mixed_page(hits, steps, **answers)


@needs_node
def test_the_block_is_in_the_dialog_of_one_youtube_hit_and_goes_home_when_it_closes():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"count": "#dl-video #yt-subscribe-row"},
            *reads("#yt-follow-box", "#yt-whole-row"),
            {"click": "#dl-cancel"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"count": "#dl-video #yt-subscribe-row"},
        ],
    )
    assert out["counts"]["#dl-search #yt-subscribe-row"] == 0, "the second count: closed again"
    assert out["counts"]["#dl-video #yt-subscribe-row"] == 1, "back where the input page has it"
    shown = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"count": "#dl-search #yt-subscribe-row"},
            *reads("#yt-follow-box", "#yt-whole-row"),
        ],
    )
    assert shown["counts"]["#dl-search #yt-subscribe-row"] == 1
    assert hidden(shown, "#yt-follow-box") is False
    assert hidden(shown, "#yt-whole-row") is True, "the options come with the tick"


@needs_node
def test_a_selection_of_videos_a_music_track_and_other_kinds_have_no_block():
    two = search_page(
        [video_hit(1), video_hit(2)],
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"count": "#dl-search #yt-subscribe-row"},
        ],
    )
    assert two["counts"]["#dl-search #yt-subscribe-row"] == 0
    direct = search_page(
        [mix("direct", 1, "movies", title="Film 1", year=2001)],
        [{"click": "#search-download-1"}, {"count": "#dl-search #yt-subscribe-row"}],
    )
    assert direct["counts"]["#dl-search #yt-subscribe-row"] == 0
    music = mix("youtube", 2, "music", title="A Song", channel="A Channel", album="An Album")
    music.update({"subscribe": "channel", "subscribed": False})
    song = search_page(
        [music], [{"click": "#search-download-1"}, {"count": "#dl-search #yt-subscribe-row"}]
    )
    assert song["counts"]["#dl-search #yt-subscribe-row"] == 0, (
        "a track's section has no channel to follow"
    )
    unknown = mix("youtube", 3, "video", title="No channel", channel="x")
    plain = search_page(
        [unknown], [{"click": "#search-download-1"}, {"count": "#dl-search #yt-subscribe-row"}]
    )
    assert plain["counts"]["#dl-search #yt-subscribe-row"] == 0, "a hit the server cannot follow"


@needs_node
def test_a_video_among_other_hits_of_a_selection_has_no_block_and_sends_as_before():
    torrent = mix("torrent", 1, "movies", title="Big Movie", year=1999)
    out = search_page(
        [torrent, video_hit()],
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog"),
        ],
    )
    assert out["counts"]["#dl-search #yt-subscribe-row"] == 0
    assert [b["item_id"] for b in sent_bodies(out, "POST", "/api/search/download")] == [
        "torrent1",
        "youtube1",
    ]
    assert posts(out, "/api/search/subscribe") == []


@needs_node
def test_the_block_follows_the_target_of_the_hit_away_and_back():
    both = mix("youtube", 1, "video", title="Video 1", channel="Blender", album="An Album")
    both.update({"subscribe": "channel", "subscribed": False})
    out = search_page(
        [both],
        [
            {"click": "#search-download-1"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"set": "#sd0-target", "value": "music"},
            {"fire": "#sd0-target", "type": "change"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"count": "#dl-video #yt-subscribe-row"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog"),
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["counts"]["#dl-search #yt-subscribe-row"] == 0, (
        "a music track has no channel to follow (second count)"
    )
    assert out["counts"]["#dl-video #yt-subscribe-row"] == 1
    assert posts(out, "/api/search/subscribe") == []
    back = search_page(
        [both],
        [
            {"click": "#search-download-1"},
            {"set": "#sd0-target", "value": "music"},
            {"fire": "#sd0-target", "type": "change"},
            {"set": "#sd0-target", "value": "video"},
            {"fire": "#sd0-target", "type": "change"},
            {"count": "#dl-search #yt-subscribe-row"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
        ],
        **{"POST /api/search/subscribe": SEARCH_SUBSCRIBED},
    )
    assert back["errors"] == [], back["errors"]
    assert back["counts"]["#dl-search #yt-subscribe-row"] == 1
    assert len(posts(back, "/api/search/subscribe")) == 1


@needs_node
def test_the_download_body_is_the_same_with_and_without_the_subscription():
    plain = search_page(
        [video_hit()], [{"click": "#search-download-1"}, {"submit": "#dl-form"}, {"tick": 1}]
    )
    ticked = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
        ],
        **{"POST /api/search/subscribe": SEARCH_SUBSCRIBED},
    )
    assert sent_bodies(ticked, "POST", "/api/search/download") == sent_bodies(
        plain, "POST", "/api/search/download"
    )


@needs_node
def test_download_subscription_and_question_in_the_search_dialog_then_start():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-backfill", "value": "3"},
            {"check": "#yt-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#dl-title", "#dl-catalogue-lines", "#dl-submit"),
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#search-group-mix-hits"),
            {"count": "#dl-video #yt-subscribe-row"},
        ],
        **{
            "POST /api/search/subscribe": SEARCH_SUBSCRIBED,
            "POST /api/subscriptions/5/backcatalog/preview": PREVIEW,
            "POST /api/subscriptions/5/backcatalog": START,
        },
    )
    assert out["errors"] == [], out["errors"]
    order = [
        u
        for m, u in out["fetched"]
        if m == "POST"
        and u.startswith(("/api/search/download", "/api/search/subscribe", "/api/subscriptions"))
    ]
    assert order == [
        "/api/search/download",
        "/api/search/subscribe",
        "/api/subscriptions/5/backcatalog/preview",
        "/api/subscriptions/5/backcatalog",
    ]
    assert sent_bodies(out, "POST", "/api/search/subscribe") == [
        {
            "source": "mix",
            "item_id": "youtube1",
            "backfill": 3,
            "name": "Blender",
            "target": "video",
        }
    ], "the page names the hit, never the channel"
    assert out["reads"]["#dl-title"]["text"] == "Load the whole channel"
    assert "840 videos" in out["reads"]["#dl-catalogue-lines"]["text"]
    row = out["reads"]["#search-group-mix-hits"]["text"]
    assert "queued (job #7)" in row
    assert 'Subscribed to the channel "Blender".' in row
    assert "Loading the older videos has started" in row
    assert "Subscribed" in row, "the row's own action says it too"
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["counts"]["#dl-video #yt-subscribe-row"] == 1


@needs_node
def test_the_search_dialog_closes_after_a_plain_subscription_and_the_row_says_both():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#search-group-mix-hits"),
        ],
        **{"POST /api/search/subscribe": SEARCH_SUBSCRIBED},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    row = out["reads"]["#search-group-mix-hits"]["text"]
    assert "queued (job #7)" in row
    assert 'Subscribed to the channel "Blender".' in row
    assert posts(out, "/api/subscriptions/5/backcatalog/preview") == []


@needs_node
def test_a_followed_hit_says_so_shows_its_run_and_asks_the_question_without_a_second_subscription():
    followed = video_hit(subscribed=True, subscription_id=4)
    out = search_page(
        [followed],
        [
            {"click": "#search-download-1"},
            {"tick": 1},
            *reads("#yt-followed", "#yt-follow-box", "#yt-whole-row", "#yt-run"),
            {"check": "#yt-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#dl-title", "#download-dialog"),
        ],
        **{**subscriptions(FOLLOWING), "POST /api/subscriptions/4/backcatalog/preview": PREVIEW},
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-followed"]["text"] == "Channel already followed."
    assert hidden(out, "#yt-follow-box") is True
    assert posts(out, "/api/search/subscribe") == []
    assert len(posts(out, "/api/search/download")) == 1
    assert len(posts(out, "/api/subscriptions/4/backcatalog/preview")) == 1
    assert out["reads"]["#dl-title"]["text"] == "Load the whole channel"
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_a_followed_hit_with_a_running_back_catalogue_shows_the_run_and_no_question():
    followed = video_hit(subscribed=True, subscription_id=4)
    out = search_page(
        [followed],
        [
            {"click": "#search-download-1"},
            {"tick": 1},
            *reads("#yt-run", "#yt-whole-row"),
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog"),
        ],
        **subscriptions({**FOLLOWING, "backcatalog": RUNNING}),
    )
    assert out["reads"]["#yt-run"]["text"] == "Back catalogue: 120 / 840 · running"
    assert hidden(out, "#yt-whole-row") is True
    assert out["reads"]["#download-dialog"]["open"] is False
    assert posts(out, "/api/search/subscribe") == []
    assert [u for m, u in out["fetched"] if m == "POST" and "backcatalog" in u] == []


@needs_node
def test_a_refused_subscription_keeps_the_queued_video_and_the_row_names_both():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#search-group-mix-hits"),
        ],
        **{
            "POST /api/search/subscribe": {
                "__status": 409,
                "body": {"detail": "At most 50 channels can be subscribed."},
            }
        },
    )
    assert out["errors"] == [], out["errors"]
    row = out["reads"]["#search-group-mix-hits"]["text"]
    assert "queued (job #7)" in row
    assert "Subscribing did not work. At most 50 channels can be subscribed." in row
    assert out["reads"]["#download-dialog"]["open"] is False
    assert len(posts(out, "/api/search/download")) == 1


@needs_node
def test_a_wrong_number_of_older_videos_blocks_the_search_download_too():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-backfill", "value": "99"},
            {"submit": "#dl-form"},
            *reads("#yt-backfill-error", "#download-dialog"),
        ],
    )
    assert out["reads"]["#yt-backfill-error"]["text"] != ""
    assert posts(out, "/api/search/download") == []
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_a_failed_download_does_not_subscribe_and_the_dialog_stays_for_a_new_try():
    out = search_page(
        [video_hit()],
        [
            {"click": "#search-download-1"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"submit": "#dl-form"},
            {"tick": 1},
            *reads("#download-dialog", "#subscribe"),
        ],
        **{"POST /api/search/download": {"__status": 502, "body": {"detail": "nope"}}},
    )
    assert posts(out, "/api/search/subscribe") == []
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#subscribe"]["checked"] is True, "the choice is still there"


@needs_node
def test_the_question_of_download_again_comes_first_and_the_subscription_follows_yes_or_no():
    asked = {
        "__status": 200,
        "body": {"id": 4, "status": "done", "duplicate": True, "can_redownload": True},
    }
    for answer_step in ({"submit": "#dl-form"}, {"click": "#dl-cancel"}):
        out = search_page(
            [video_hit()],
            [
                {"click": "#search-download-1"},
                {"check": "#subscribe", "value": True},
                {"fire": "#subscribe", "type": "change"},
                {"submit": "#dl-form"},
                {"tick": 1},
                *reads("#dl-notice", "#download-dialog"),
                answer_step,
                {"tick": 1},
                *reads("#download-dialog", "#search-group-mix-hits"),
            ],
            **{"POST /api/search/download": asked, "POST /api/search/subscribe": SEARCH_SUBSCRIBED},
        )
        assert out["errors"] == [], out["errors"]
        assert len(posts(out, "/api/search/subscribe")) == 1, "the subscription is made either way"
        order = [u for m, u in out["fetched"] if m == "POST" and u.startswith("/api/search/")]
        assert order[-1] == "/api/search/subscribe"
        assert (
            'Subscribed to the channel "Blender".' in out["reads"]["#search-group-mix-hits"]["text"]
        )
