# ruff: noqa: E501
"""The download dialog of the input page (issue #140, step A).

Two halves: the pure rules in logic.js (what an address is, which parts of the dialog a kind shows,
what a confirmed dialog sends: the payload parity table is the most important test of this file,
every kind and option sends exactly what the old form sent) and the page's scripts in the node DOM
(the dialog opens, shows only what the kind needs, keeps errors inside, closes on success)."""

from __future__ import annotations

import json

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import (
    MAGNET_LINK,
    VIDEO,
    open_dialog,
    page,
    posts,
    sent_bodies,
)
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit

CHANNEL_URL = "https://www.youtube.com/@blender"
FEED = "https://podcast.example/feed.xml"


def logic(expression: str):
    return run_node(expression)


# --- what an address is -------------------------------------------------------------------------------


@needs_node
@pytest.mark.parametrize(
    ("text", "kind", "reason"),
    [
        ("", "empty", "err.required"),
        ("   ", "empty", "err.required"),
        ("magnet:?xt=urn:btih:" + "a" * 40, "magnet", None),
        ("MAGNET:?xt=urn:btih:abc", "magnet", None),
        ("https://www.youtube.com/watch?v=aqz-KE-bpKQ", "video", None),
        ("https://youtu.be/aqz-KE-bpKQ", "video", None),
        ("https://www.youtube.com/shorts/aqz-KE-bpKQ", "video", None),
        ("https://m.youtube.com/watch?v=aqz-KE-bpKQ&t=3s", "video", None),
        ("https://www.youtube.com/channel/UCSMOQeBJ2RAnuFungnQOxLg", "channel", None),
        ("https://www.youtube.com/channel/UCSMOQeBJ2RAnuFungnQOxLg/videos", "channel", None),
        ("https://www.youtube.com/@blender", "channel", None),
        ("https://www.youtube.com/@blender/featured", "channel", None),
        ("https://www.youtube.com/c/BlenderFoundation", "channel", None),
        ("https://www.youtube.com/user/blender", "channel", None),
        ("https://www.youtube.com/playlist?list=PL123", "invalid", "err.playlist_invalid"),
        ("https://www.youtube.com/playlist", "invalid", "err.playlist_invalid"),
        ("https://www.youtube.com/playlist?list=RDdQw4w9WgXcQ", "invalid", "err.playlist_mix"),
        ("https://www.youtube.com/playlist?list=WL", "invalid", "err.playlist_personal"),
        ("https://www.youtube.com/playlist?list=LL", "invalid", "err.playlist_personal"),
        (
            "https://www.youtube.com/playlist?list=FLUCsXVk37bltHxD1rDPwtNM8Q",
            "invalid",
            "err.playlist_personal",
        ),
        ("https://www.youtube.com/", "invalid", "err.youtube_other"),
        ("https://www.youtube.com/channel/short", "invalid", "err.youtube_other"),
        ("https://example.org/feed.xml", "feed", None),
        ("http://example.org/feed.xml", "feed", None),
        ("ftp://example.org/feed", "invalid", "err.link_unknown"),
        ("hello world", "invalid", "err.link_unknown"),
        ("www.example.org/feed.xml", "invalid", "err.link_unknown"),
        ("javascript:alert(1)", "invalid", "err.link_unknown"),
    ],
)
def test_the_input_is_classified(text, kind, reason):
    found = logic(f"L.classifyInput({json.dumps(text)})")
    assert found["kind"] == kind
    assert found.get("reason") == reason


# --- which parts of the dialog a kind shows --------------------------------------------------------------

VIDEO_BASE = {"target": "video", "audioOnly": False, "subscribe": False, "canChoose": True}


@needs_node
@pytest.mark.parametrize(
    ("kind", "state", "expected"),
    [
        (
            "video",
            VIDEO_BASE,
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "follow",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "subscribe": True},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "follow",
                "subResolution",
                "backfill",
                "whole",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "subscribe": True, "canChoose": False},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "follow",
                "backfill",
                "whole",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "podcast"},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "sponsorblock",
                "audio",
                "subscribe",
                "follow",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "podcast", "subscribe": True},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "sponsorblock",
                "audio",
                "subscribe",
                "follow",
                "backfill",
                "whole",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "podcast", "audioOnly": True},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "sponsorblock",
                "audio",
                "subscribe",
                "follow",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "music"},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "audio",
                "album",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "music", "audioOnly": True, "subscribe": True},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "sponsorblock",
                "audio",
                "album",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "followed": {"id": 4, "run": None}},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "followed",
                "whole",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "subscribe": True, "followed": {"id": 4, "run": {"status": "done"}}},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "followed",
                "whole",
                "priority",
            ],
        ),
        (
            "video",
            {
                **VIDEO_BASE,
                "followed": {"id": 4, "run": {"status": "running", "done": 3, "total": 9}},
            },
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "followed",
                "run",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "followed": {"id": 4, "run": {"status": "paused", "reason": "manual"}}},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "subscribe",
                "followed",
                "run",
                "priority",
            ],
        ),
        (
            "video",
            {**VIDEO_BASE, "target": "music", "followed": {"id": 4, "run": None}},
            [
                "target",
                "channel",
                "allvideos",
                "title",
                "duration",
                "resolution",
                "sponsorblock",
                "audio",
                "album",
                "priority",
            ],
        ),
        (
            "channel",
            {"target": "video", "canChoose": True},
            ["name", "target", "subResolution", "backfill", "whole"],
        ),
        (
            "channel",
            {"target": "video", "canChoose": False},
            ["name", "target", "backfill", "whole"],
        ),
        (
            "channel",
            {"target": "podcast", "canChoose": True},
            ["name", "target", "audio", "backfill", "whole"],
        ),
        ("feed", {}, ["status", "name", "episode", "subscribe", "backfill", "all", "priority"]),
        ("magnet", {"mediaType": ""}, ["mediaType"]),
        ("magnet", {}, ["mediaType"]),
        ("magnet", {"mediaType": "movies"}, ["mediaType", "type:movies", "priority"]),
        ("magnet", {"mediaType": "series"}, ["mediaType", "type:series", "priority"]),
        ("magnet", {"mediaType": "audiobooks"}, ["mediaType", "type:audiobooks", "priority"]),
        ("magnet", {"mediaType": "music"}, ["mediaType", "type:music", "priority"]),
        ("magnet", {"mediaType": "nonsense"}, ["mediaType"]),
    ],
)
def test_the_dialog_shows_only_what_the_kind_needs(kind, state, expected):
    assert logic(f"L.dialogFields({json.dumps(kind)}, {json.dumps(state)})") == expected


@needs_node
def test_the_back_catalogue_option_belongs_to_a_subscription_and_to_nothing_else():
    """The channel variant has it; a video's dialog has it only with the subscription ticked or for a
    followed channel (#144); a feed and a magnet never."""
    for kind, state in (
        ("video", VIDEO_BASE),
        ("video", {**VIDEO_BASE, "target": "music", "subscribe": True}),
        ("feed", {}),
        ("magnet", {"mediaType": "movies"}),
    ):
        assert "whole" not in logic(f"L.dialogFields({json.dumps(kind)}, {json.dumps(state)})")
    assert "whole" in logic('L.dialogFields("channel", {"target": "video"})')
    assert "whole" in logic(
        f'L.dialogFields("video", {json.dumps({**VIDEO_BASE, "subscribe": True})})'
    )


# --- what a confirmed dialog sends: the parity table -------------------------------------------------------
# Every row is what the old input form sent for the same choices (the helpers it used are unchanged).

DOWNLOAD = "/api/youtube/download"
SUBSCRIBE = "/api/subscriptions"
V = {
    "link": VIDEO, "target": "video", "audioOnly": False, "channel": "Blender", "title": "Big Buck Bunny",
    "album": "", "maxHeight": None, "highPriority": False, "subscribe": False, "backfill": "0", "subMaxHeight": None,
}  # fmt: skip
BASE_BODY = {"url": VIDEO, "channel": "Blender", "title": "Big Buck Bunny"}


def dl(body):
    return {"role": "download", "path": DOWNLOAD, "body": body}


def sub(body):
    return {"role": "subscribe", "path": SUBSCRIBE, "after": "download", "body": body}


VIDEO_CASES = [
    ("a plain video", V, [dl(BASE_BODY)]),
    ("a chosen resolution", {**V, "maxHeight": "720"}, [dl({**BASE_BODY, "max_height": 720})]),
    ("the best resolution", {**V, "maxHeight": "0"}, [dl({**BASE_BODY, "max_height": 0})]),
    ("high priority", {**V, "highPriority": True}, [dl({**BASE_BODY, "high_priority": True})]),
    (
        "channel and title are trimmed",
        {**V, "channel": "  Blender ", "title": " Big Buck Bunny  "},
        [dl(BASE_BODY)],
    ),
    ("as a podcast episode", {**V, "target": "podcast"}, [dl({**BASE_BODY, "target": "podcast"})]),
    (
        "a podcast episode ignores the resolution",
        {**V, "target": "podcast", "maxHeight": "720"},
        [dl({**BASE_BODY, "target": "podcast"})],
    ),
    (
        "a podcast episode, audio only",
        {**V, "target": "podcast", "audioOnly": True},
        [dl({**BASE_BODY, "target": "podcast", "audio_only": True})],
    ),
    (
        "a track, audio only",
        {**V, "target": "music", "audioOnly": True},
        [dl({**BASE_BODY, "target": "music", "audio_only": True})],
    ),
    (
        "a track with an album",
        {**V, "target": "music", "audioOnly": True, "album": " Autobahn "},
        [dl({**BASE_BODY, "target": "music", "audio_only": True, "album": "Autobahn"})],
    ),
    (
        "a track as video keeps the resolution",
        {**V, "target": "music", "maxHeight": "480"},
        [dl({**BASE_BODY, "target": "music", "max_height": 480})],
    ),
    (
        "audio only never sends a resolution",
        {**V, "target": "podcast", "audioOnly": True, "maxHeight": "720"},
        [dl({**BASE_BODY, "target": "podcast", "audio_only": True})],
    ),
    (
        "with the subscription",
        {**V, "subscribe": True, "backfill": "5"},
        [dl(BASE_BODY), sub({"channel": VIDEO, "name": "Blender", "backfill": 5})],
    ),
    (
        "with the subscription, no older videos typed",
        {**V, "subscribe": True, "backfill": ""},
        [dl(BASE_BODY), sub({"channel": VIDEO, "name": "Blender", "backfill": 0})],
    ),
    (
        "with the subscription and its own resolution",
        {**V, "subscribe": True, "backfill": "15", "subMaxHeight": 720},
        [
            dl(BASE_BODY),
            sub({"channel": VIDEO, "name": "Blender", "backfill": 15, "max_height": 720}),
        ],
    ),
    (
        "with the subscription as a podcast",
        {
            **V,
            "target": "podcast",
            "audioOnly": True,
            "subscribe": True,
            "backfill": "2",
            "subMaxHeight": 720,
        },
        [
            dl({**BASE_BODY, "target": "podcast", "audio_only": True}),
            sub(
                {
                    "channel": VIDEO,
                    "name": "Blender",
                    "backfill": 2,
                    "target": "podcast",
                    "audio_only": True,
                }
            ),
        ],
    ),
    (
        "a music track is never subscribed",
        {**V, "target": "music", "audioOnly": True, "subscribe": True},
        [dl({**BASE_BODY, "target": "music", "audio_only": True})],
    ),
    (
        "everything together",
        {
            **V,
            "maxHeight": "1080",
            "highPriority": True,
            "subscribe": True,
            "backfill": "1",
            "subMaxHeight": 480,
        },
        [
            dl({**BASE_BODY, "max_height": 1080, "high_priority": True}),
            sub({"channel": VIDEO, "name": "Blender", "backfill": 1, "max_height": 480}),
        ],
    ),
]


@needs_node
@pytest.mark.parametrize(
    ("label", "values", "expected"), VIDEO_CASES, ids=[c[0] for c in VIDEO_CASES]
)
def test_a_video_sends_what_the_form_sent(label, values, expected):
    assert logic(f"L.dialogRequests('video', {json.dumps(values)})") == expected


CH = {
    "link": CHANNEL_URL,
    "name": "",
    "target": "video",
    "audioOnly": False,
    "backfill": "0",
    "subMaxHeight": None,
}


def chan(body):
    return [{"role": "subscribe", "path": SUBSCRIBE, "body": {"channel": CHANNEL_URL, **body}}]


CHANNEL_CASES = [
    ("a channel", CH, chan({"backfill": 0})),
    (
        "with a folder name",
        {**CH, "name": "  Blender Films "},
        chan({"name": "Blender Films", "backfill": 0}),
    ),
    ("with older videos", {**CH, "backfill": "15"}, chan({"backfill": 15})),
    ("no older videos typed", {**CH, "backfill": ""}, chan({"backfill": 0})),
    (
        "with its own resolution",
        {**CH, "subMaxHeight": 720},
        chan({"backfill": 0, "max_height": 720}),
    ),
    ("as a podcast", {**CH, "target": "podcast"}, chan({"backfill": 0, "target": "podcast"})),
    (
        "as a podcast, audio only, no resolution",
        {**CH, "target": "podcast", "audioOnly": True, "subMaxHeight": 720},
        chan({"backfill": 0, "target": "podcast", "audio_only": True}),
    ),
]


@needs_node
@pytest.mark.parametrize(
    ("label", "values", "expected"), CHANNEL_CASES, ids=[c[0] for c in CHANNEL_CASES]
)
def test_a_channel_sends_the_subscription_of_the_subscribe_options(label, values, expected):
    assert logic(f"L.dialogRequests('channel', {json.dumps(values)})") == expected


KEY = "k" * 40
F = {
    "link": FEED,
    "name": "Test Cast",
    "episode": "",
    "subscribe": False,
    "backfill": "0",
    "all": False,
    "highPriority": False,
}


def ep(body):
    return {"role": "episode", "path": "/api/podcasts/episode", "body": {"feed": FEED, **body}}


def psub(body):
    return {"role": "subscribe", "path": "/api/podcasts", "body": {"feed": FEED, **body}}


def backlog(body):
    return {"role": "backlog", "path": "/api/podcasts/backlog", "body": {"feed": FEED, **body}}


FEED_CASES = [
    ("one episode", {**F, "episode": KEY}, [ep({"key": KEY, "name": "Test Cast"})]),
    (
        "an episode with high priority",
        {**F, "episode": KEY, "highPriority": True},
        [ep({"key": KEY, "name": "Test Cast", "high_priority": True})],
    ),
    ("a subscription", {**F, "subscribe": True}, [psub({"backfill": 0, "name": "Test Cast"})]),
    (
        "a subscription with older episodes",
        {**F, "subscribe": True, "backfill": "20"},
        [psub({"backfill": 20, "name": "Test Cast"})],
    ),
    (
        "high priority does not touch a subscription",
        {**F, "subscribe": True, "highPriority": True},
        [psub({"backfill": 0, "name": "Test Cast"})],
    ),
    ("all episodes", {**F, "all": True}, [backlog({"name": "Test Cast"})]),
    (
        "an episode and the subscription",
        {**F, "episode": KEY, "subscribe": True, "backfill": "3"},
        [ep({"key": KEY, "name": "Test Cast"}), psub({"backfill": 3, "name": "Test Cast"})],
    ),
    (
        "everything, in this order",
        {**F, "episode": KEY, "subscribe": True, "all": True, "highPriority": True},
        [
            ep({"key": KEY, "name": "Test Cast", "high_priority": True}),
            psub({"backfill": 0, "name": "Test Cast"}),
            backlog({"name": "Test Cast"}),
        ],
    ),
    ("without a name", {**F, "name": "  ", "episode": KEY}, [ep({"key": KEY})]),
]


@needs_node
@pytest.mark.parametrize(
    ("label", "values", "expected"), FEED_CASES, ids=[c[0] for c in FEED_CASES]
)
def test_a_podcast_feed_sends_what_the_form_sent(label, values, expected):
    assert logic(f"L.dialogRequests('feed', {json.dumps(values)})") == expected


def mg(media, fields, extra=None, **flags):
    return {
        "link": MAGNET_LINK,
        "mediaType": media,
        "fields": fields,
        "highPriority": False,
        **flags,
        **(extra or {}),
    }


def magnet(metadata, **extra):
    return [
        {
            "role": "magnet",
            "path": "/api/magnet",
            "body": {"magnet": MAGNET_LINK, "metadata": metadata, **extra},
        }
    ]


MAGNET_CASES = [
    (
        "a movie",
        mg("movies", {"title": "A Film", "year": "2000"}),
        magnet({"type": "movies", "title": "A Film", "year": 2000}),
    ),
    (
        "a movie package",
        mg("movies", {"title": "A Film", "year": "2000", "paket": True}),
        magnet({"type": "movies", "title": "A Film", "year": 2000, "paket": True}),
    ),
    (
        "a movie with high priority",
        mg("movies", {"title": "A Film", "year": "2000"}, highPriority=True),
        magnet({"type": "movies", "title": "A Film", "year": 2000}, high_priority=True),
    ),
    (
        "a season",
        mg("series", {"title": "A Show", "season": "2"}),
        magnet({"type": "series", "title": "A Show", "season": "2"}),
    ),
    (
        "an episode",
        mg("series", {"title": "A Show", "season": "2", "episode": "5"}),
        magnet({"type": "series", "title": "A Show", "season": "2", "episode": 5}),
    ),
    (
        "seasons as a range, a pack",
        mg("series", {"title": "A Show", "season": "1-3", "pack": True, "episode": "4"}),
        magnet({"type": "series", "title": "A Show", "season": "1-3"}),
    ),
    (
        "an audiobook",
        mg("audiobooks", {"author": "Ann", "title": "A Book"}),
        magnet({"type": "audiobooks", "author": "Ann", "title": "A Book"}),
    ),
    (
        "an album",
        mg("music", {"artist": "Kraftwerk", "album": "Autobahn"}),
        magnet({"type": "music", "artist": "Kraftwerk", "album": "Autobahn"}),
    ),
]


@needs_node
@pytest.mark.parametrize(
    ("label", "values", "expected"), MAGNET_CASES, ids=[c[0] for c in MAGNET_CASES]
)
def test_a_magnet_sends_what_the_form_sent(label, values, expected):
    assert logic(f"L.dialogRequests('magnet', {json.dumps(values)})") == expected


@needs_node
def test_every_kind_sends_through_the_helpers_the_form_used():
    """The same bodies as the old helpers build them, field for field."""
    video = json.dumps(
        {**V, "target": "music", "audioOnly": True, "album": "X", "highPriority": True}
    )
    both = logic(
        f"(function () {{ var v = {video}; return [L.dialogRequests('video', v)[0].body,"
        " L.youtubePayload(v.link, v.channel, v.title, v.target, v.audioOnly, v.album, v.maxHeight, v.highPriority)]; })()"
    )
    assert both[0] == both[1]
    series = json.dumps(mg("series", {"title": "A", "season": "1"}, highPriority=True))
    both = logic(
        f"(function () {{ var v = {series}; return [L.dialogRequests('magnet', v)[0].body,"
        " L.magnetPayload(v.link, v.mediaType, v.fields, v.highPriority)]; })()"
    )
    assert both[0] == both[1]


# --- what is checked before anything is sent --------------------------------------------------------------


@needs_node
@pytest.mark.parametrize(
    ("kind", "values", "expected"),
    [
        (
            "video",
            {**V, "channel": "", "title": ""},
            {"channel": "err.required", "title": "err.required"},
        ),
        ("video", {**V, "subscribe": True, "backfill": "16"}, {"backfill": "err.int_out_of_range"}),
        ("video", {**V, "subscribe": False, "backfill": "16"}, {}),
        ("video", V, {}),
        ("channel", CH, {}),
        ("channel", {**CH, "backfill": "16"}, {"backfill": "err.int_out_of_range"}),
        ("channel", {**CH, "backfill": "x"}, {"backfill": "err.int_out_of_range"}),
        ("feed", F, {"name": None, "episode": "pc.nothing"}),
        (
            "feed",
            {**F, "name": "", "subscribe": True, "backfill": "21"},
            {"name": "err.required", "backfill": "err.int_out_of_range_20"},
        ),
        ("magnet", mg("", {}), {"mediaType": "err.required"}),
        (
            "magnet",
            mg("movies", {"title": "", "year": ""}),
            {"title": "err.required", "year": "err.required"},
        ),
        ("magnet", mg("movies", {"title": "A", "year": "1066"}), {"year": "err.year_out_of_range"}),
        ("magnet", mg("series", {"title": "A", "season": "x"}), {"season": "err.season_invalid"}),
    ],
)
def test_the_dialog_is_checked_before_it_sends(kind, values, expected):
    got = logic(f"L.dialogErrors({json.dumps(kind)}, {json.dumps(values)}, 2026)")
    if kind == "feed" and values is F:
        expected = {"episode": "pc.nothing"}
    assert got == expected


# --- what a lookup fills in -----------------------------------------------------------------------------------


@needs_node
def test_the_lookup_answer_is_mapped_into_the_dialog():
    video = logic(
        'L.prefillFromProbe("video", {"channel": "Blender", "title": "Big Buck Bunny", "duration_text": "10:35", "thumbnail": "x"})'
    )
    assert video == {"channel": "Blender", "title": "Big Buck Bunny", "duration": "10:35"}
    assert logic('L.prefillFromProbe("video", {})') == {"channel": "", "title": "", "duration": ""}
    assert logic('L.prefillFromProbe("video", null)') == {}
    feed = logic(
        'L.prefillFromProbe("feed", {"folder": "Test Cast", "title": "T", "subscribed": false, "episodes": [], "catalogue": {"episodes": 3}})'
    )
    assert feed["name"] == "Test Cast"
    assert feed["subscribe"] is True
    assert feed["catalogue"] == {"episodes": 3}
    withs = logic(
        'L.prefillFromProbe("feed", {"title": "T", "subscribed": false, "episodes": [{"key": "k"}]})'
    )
    assert withs["name"] == "T"
    assert withs["subscribe"] is False
    already = logic(
        'L.prefillFromProbe("feed", {"title": "T", "subscribed": true, "episodes": []})'
    )
    assert already["subscribe"] is False


# --- the page: the dialog opens and shows only what its kind needs ----------------------------------------------


def hidden(out, selector):
    return out["reads"][selector]["hidden"]


@needs_node
def test_the_input_page_is_one_field_and_one_button_and_the_dialog_starts_closed():
    out = page(
        "/",
        steps=[
            {"read": "#download-dialog"},
            {"read": "#submit"},
            {"count": "#form input"},
            {"count": "#form select"},
            {"count": "#form textarea"},
            {"count": "#form input[type=radio]"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#download-dialog"]["open"] is False
    # An icon button inside the link field (#160): its name is the accessible label, not text.
    assert out["reads"]["#submit"]["text"] == ""
    assert out["reads"]["#submit"]["attrs"]["aria-label"] == "Continue"
    assert out["counts"] == {
        "#form input": 1,
        "#form select": 0,
        "#form textarea": 0,
        "#form input[type=radio]": 0,
    }


@needs_node
def test_the_button_says_weiter_in_german_and_the_dialog_titles_too():
    out = page(
        "/",
        language="de-DE",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"read": "#submit"},
            {"read": "#dl-title"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
        ],
    )
    assert out["reads"]["#submit"]["attrs"]["aria-label"] == "Weiter"
    assert out["reads"]["#dl-title"]["text"] == "Magnet-Link hinzufügen"
    assert out["reads"]["#dl-submit"]["text"] == "Hinzufügen"
    assert out["reads"]["#dl-cancel"]["text"] == "Abbrechen"


@needs_node
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Please fill this in."),
        ("   ", "Please fill this in."),
        ("hello world", "The app cannot use this."),
        ("ftp://example.org/feed", "The app cannot use this."),
        ("https://www.youtube.com/playlist?list=PL1", "incomplete or not valid"),
        ("https://www.youtube.com/playlist?list=WL", "needs a login for it"),
        ("https://www.youtube.com/playlist?list=RDdQw4w9WgXcQ", "automatic list without an end"),
        ("https://www.youtube.com/feed/history", "neither a video nor a channel nor a playlist"),
    ],
)
def test_something_the_app_cannot_use_is_a_message_under_the_field_and_never_a_dialog(
    text, message
):
    out = page(
        "/",
        steps=[
            {"set": "#link", "value": text},
            {"submit": "#form"},
            {"read": "#link-error"},
            {"read": "#link"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert message in out["reads"]["#link-error"]["text"]
    assert out["reads"]["#link"]["attrs"]["aria-invalid"] == "true"
    assert out["reads"]["#link"]["active"] == "link", "the field gets the focus back"
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["fetched"].count(["POST", "/api/youtube/probe"]) == 0


@needs_node
def test_typing_takes_the_message_away():
    out = page(
        "/",
        steps=[
            {"set": "#link", "value": "x"},
            {"submit": "#form"},
            {"fire": "#link", "type": "input"},
            {"read": "#link-error"},
        ],
    )
    assert out["reads"]["#link-error"]["text"] == ""


PANELS = ("#dl-video", "#dl-channel", "#dl-feed", "#dl-magnet", "#dl-catalogue")


def panels(out):
    return {selector: not hidden(out, selector) for selector in PANELS}


@needs_node
@pytest.mark.parametrize(
    ("link", "shown", "title"),
    [
        (MAGNET_LINK, "#dl-magnet", "Add a magnet link"),
        (VIDEO, "#dl-video", "Download a video"),
        (CHANNEL_URL, "#dl-channel", "Subscribe to a channel"),
        (FEED, "#dl-feed", "Add a podcast"),
    ],
)
def test_each_kind_opens_the_dialog_with_its_own_panel_only(link, shown, title):
    out = page(
        "/",
        steps=[
            *open_dialog(link),
            {"tick": 1},
            *[{"read": p} for p in PANELS],
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#dl-source"},
            {"read": "#body"} if False else {"read": "#dl-error"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#download-dialog"]["open"] is True
    assert panels(out) == {p: p == shown for p in PANELS}
    assert out["reads"]["#dl-title"]["text"] == title
    assert link in out["reads"]["#dl-source"]["text"]
    assert out["reads"]["#dl-error"]["text"] == ""


# --- a magnet: first only the media type, then only its fields -----------------------------------------------


@needs_node
def test_a_magnet_asks_only_for_the_media_type_first_and_the_button_waits():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"read": "#media-type"},
            {"read": '[data-dlg="mediaType"]'},
            {"read": '[data-dlg="type:movies"]'},
            {"read": '[data-dlg="type:series"]'},
            {"read": '[data-dlg="priority"]'},
            {"read": "#dl-submit"},
            {"read": "#f-movie-title"},
        ],
    )
    assert out["reads"]["#media-type"]["value"] == ""
    assert hidden(out, '[data-dlg="mediaType"]') is False
    for part in ('[data-dlg="type:movies"]', '[data-dlg="type:series"]', '[data-dlg="priority"]'):
        assert hidden(out, part) is True, part
    assert out["reads"]["#dl-submit"]["disabled"] is True
    assert out["reads"]["#media-type"]["active"] == "media-type", (
        "the focus starts at the first field"
    )


@needs_node
@pytest.mark.parametrize(
    ("media", "shown"),
    [
        ("movies", "#f-movie-title"),
        ("series", "#f-series-title"),
        ("audiobooks", "#f-author"),
        ("music", "#f-artist"),
    ],
)
def test_choosing_the_media_type_shows_its_fields_and_enables_the_button(media, shown):
    others = {"movies", "series", "audiobooks", "music"} - {media}
    steps = [
        *open_dialog(MAGNET_LINK),
        {"set": "#media-type", "value": media},
        {"fire": "#media-type", "type": "change"},
        {"read": f'[data-dlg="type:{media}"]'},
        {"read": '[data-dlg="priority"]'},
        {"read": "#dl-submit"},
        *[{"read": f'[data-dlg="type:{other}"]'} for other in sorted(others)],
    ]
    out = page("/input", steps=steps)
    assert out["errors"] == [], out["errors"]
    assert hidden(out, f'[data-dlg="type:{media}"]') is False
    assert hidden(out, '[data-dlg="priority"]') is False
    assert out["reads"]["#dl-submit"]["disabled"] is False
    for other in others:
        assert hidden(out, f'[data-dlg="type:{other}"]') is True
    assert shown.startswith("#f-")


@needs_node
def test_the_package_checkbox_is_only_for_movies_and_the_pack_box_disables_the_episode():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "series"},
            {"fire": "#media-type", "type": "change"},
            {"check": "#pack", "value": True},
            {"fire": "#pack", "type": "change"},
            {"read": "#f-episode"},
            {"read": '[data-dlg="type:movies"]'},
        ],
    )
    assert out["reads"]["#f-episode"]["disabled"] is True
    assert hidden(out, '[data-dlg="type:movies"]') is True


@needs_node
def test_a_magnet_is_sent_from_the_dialog_and_the_dialog_closes_with_the_result_on_the_page():
    out = page(
        "/",
        answers={
            "POST /api/magnet": {
                "__status": 201,
                "body": {"id": 1, "status": "queued", "duplicate": False},
            }
        },
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "movies"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-movie-title", "value": "A Film"},
            {"set": "#f-year", "value": "2000"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": "#result"},
            {"read": "#link"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert sent_bodies(out, "POST", "/api/magnet") == [
        {"magnet": MAGNET_LINK, "metadata": {"type": "movies", "title": "A Film", "year": 2000}}
    ]
    assert out["reads"]["#download-dialog"]["open"] is False
    assert "Job #1" in out["reads"]["#result"]["text"]
    assert out["reads"]["#link"]["value"] == "", "a queued job clears the field"


@needs_node
def test_an_answer_that_says_already_there_keeps_the_link():
    out = page(
        "/",
        answers={
            "POST /api/magnet": {
                "__status": 200,
                "body": {"id": 4, "status": "done", "duplicate": True},
            }
        },
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "movies"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-movie-title", "value": "A Film"},
            {"set": "#f-year", "value": "2000"},
            {"submit": "#dl-form"},
            {"read": "#link"},
            {"read": "#result"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["reads"]["#link"]["value"] == MAGNET_LINK
    assert out["reads"]["#result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


# --- errors stay inside the dialog and the dialog stays open ---------------------------------------------------


@needs_node
def test_a_missing_field_is_marked_in_the_dialog_and_nothing_is_sent():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "movies"},
            {"fire": "#media-type", "type": "change"},
            {"submit": "#dl-form"},
            {"read": "#f-movie-title-error"},
            {"read": "#f-year-error"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
            {"read": "#f-movie-title"},
        ],
    )
    assert out["reads"]["#f-movie-title-error"]["text"] == "Please fill this in."
    assert out["reads"]["#f-year-error"]["text"] == "Please fill this in."
    assert out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#f-movie-title"]["attrs"]["aria-invalid"] == "true"
    assert out["reads"]["#f-movie-title"]["active"] == "f-movie-title", (
        "the first marked field has the focus"
    )
    assert posts(out, "/api/magnet") == []


@needs_node
def test_a_refusal_of_the_server_for_the_link_is_the_line_at_the_top_and_the_dialog_stays_open():
    refusal = {
        "__status": 422,
        "body": {"detail": [{"loc": ["body", "magnet"], "type": "magnet_invalid", "msg": "bad"}]},
    }
    out = page(
        "/",
        answers={"POST /api/magnet": refusal},
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "movies"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-movie-title", "value": "A Film"},
            {"set": "#f-year", "value": "2000"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
            {"read": "#dl-submit"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert "magnet" in out["reads"]["#dl-error"]["text"].lower()
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-submit"]["disabled"] is False, "the person can fix it and try again"


@needs_node
def test_a_failed_request_says_why_inside_the_dialog_and_keeps_it_open():
    out = page(
        "/",
        answers={
            "POST /api/magnet": {
                "__status": 502,
                "body": {"detail": "qBittorrent is not reachable"},
            }
        },
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "movies"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-movie-title", "value": "A Film"},
            {"set": "#f-year", "value": "2000"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
            {"read": "#result"},
        ],
    )
    assert "qBittorrent is not reachable" in out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#result"]["text"] == ""


# --- closing: Esc, Cancel, the focus --------------------------------------------------------------------------------


@needs_node
def test_cancel_closes_the_dialog_and_the_focus_returns_to_the_button():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"read": "#download-dialog"},
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#submit"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#submit"]["active"] == "submit"
    assert "modal-open" not in out["reads"]["#submit"]["bodyCls"]


@needs_node
def test_esc_does_what_cancel_does():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"read": "#submit"},
            {"close": "#download-dialog"},
            {"read": "#download-dialog"},
            {"read": "#link"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert "modal-open" in out["reads"]["#submit"]["bodyCls"], (
        "the page behind does not scroll while it is open"
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#link"]["value"] == MAGNET_LINK, "what was pasted is still there"
    assert (
        out["reads"]["#link"]["bodyCls"] == ""
        or "modal-open" not in out["reads"]["#link"]["bodyCls"]
    )


@needs_node
def test_every_opening_starts_with_empty_fields():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "series"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-series-title", "value": "Typed"},
            {"check": "#high-priority", "value": True},
            {"click": "#dl-cancel"},
            {"submit": "#form"},
            {"read": "#media-type"},
            {"read": "#f-series-title"},
            {"read": "#high-priority"},
        ],
    )
    assert out["reads"]["#media-type"]["value"] == ""
    assert out["reads"]["#f-series-title"]["value"] == ""
    assert out["reads"]["#high-priority"]["checked"] is False


@needs_node
def test_the_dialog_has_a_title_a_label_for_every_field_and_a_notice_slot():
    out = page(
        "/",
        steps=[
            {"read": "#download-dialog"},
            {"count": "#download-dialog input[type=text]"},
            {"count": "#dl-notice"},
            {"count": "#dl-error"},
        ],
    )
    assert out["reads"]["#download-dialog"]["attrs"]["aria-labelledby"] == "dl-title"
    assert out["counts"]["#dl-notice"] == 1, (
        "the place of the 'already downloaded' question of #138"
    )
    assert out["counts"]["#dl-error"] == 1


def test_every_field_of_the_dialog_has_a_label_and_the_buttons_are_the_existing_ones():
    import re

    from ytp.web import STATIC_DIR as static

    html = (static / "index.html").read_text(encoding="utf-8")
    dialog = html[
        html.index('<dialog id="download-dialog"') : html.index(
            "</dialog>", html.index('<dialog id="download-dialog"')
        )
    ]
    for field in re.findall(r'<(?:input|select)[^>]*\bid="([^"]+)"', dialog):
        assert f'for="{field}"' in dialog, f"{field} has no label"
    assert 'class="primary" id="dl-submit"' in dialog
    assert 'class="ghost" id="dl-cancel"' in dialog
    assert 'role="alert"' in dialog


# --- a video ---------------------------------------------------------------------------------------------------------


@needs_node
def test_a_video_is_prefilled_and_only_its_parts_show_and_change_with_the_target():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"read": "#f-channel"},
            {"read": "#f-yt-title"},
            {"read": '[data-dlg="resolution"]'},
            {"read": '[data-dlg="audio"]'},
            {"read": '[data-dlg="album"]'},
            {"read": '[data-dlg="subscribe"]'},
            {"read": '[data-dlg="backfill"]'},
            {"read": '[data-dlg="whole"]'},
            {"set": "#yt-target", "value": "music"},
            {"fire": "#yt-target", "type": "change"},
            {"read": '[data-dlg="album"]'},
            {"read": '[data-dlg="subscribe"]'},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-channel"]["value"] == "Blender"
    assert out["reads"]["#f-yt-title"]["value"] == "Big Buck Bunny"
    # the last read of a selector wins: album and subscribe now show the music state
    assert hidden(out, '[data-dlg="album"]') is False
    assert hidden(out, '[data-dlg="subscribe"]') is True, "a music track is not subscribed"
    assert hidden(out, '[data-dlg="whole"]') is True


@needs_node
def test_the_channel_variant_is_not_part_of_the_video_dialog_even_with_the_subscription_ticked():
    video = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"read": "#dl-channel"},
            {"read": "#ch-whole-row"},
        ],
    )
    assert hidden(video, "#dl-channel") is True
    channel = page(
        "/",
        steps=[
            *open_dialog(CHANNEL_URL),
            {"read": "#dl-channel"},
            {"read": "#ch-whole-row"},
            {"read": "#ch-whole"},
        ],
    )
    assert hidden(channel, "#dl-channel") is False
    assert hidden(channel, "#ch-whole-row") is False
    assert channel["reads"]["#ch-whole"]["checked"] is False


@needs_node
def test_a_video_with_the_subscription_sends_both_and_the_result_says_so():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": {
                "__status": 201,
                "body": {"channel_name": "Blender", "duplicate": False, "other_followers": 0},
            }
        },
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-backfill", "value": "5"},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"read": "#result"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert sent_bodies(out, "POST", "/api/youtube/download") == [
        {"url": VIDEO, "channel": "Blender", "title": "Big Buck Bunny"}
    ]
    assert sent_bodies(out, "POST", "/api/subscriptions") == [
        {"channel": VIDEO, "name": "Blender", "backfill": 5}
    ]
    assert "Job #1" in out["reads"]["#result"]["text"]
    assert 'Subscribed to the channel "Blender".' in out["reads"]["#result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


# --- a channel and the whole back catalogue (#137) --------------------------------------------------------------------

CHANNEL_ANSWER = {
    "__status": 201,
    "body": {"id": 5, "channel_name": "Blender", "duplicate": False, "other_followers": 0},
}
PREVIEW = {
    "count": 840, "listed": 900, "known": 50, "skipped": {"live": 4, "premiere": 1, "short": 5},
    "estimate_bytes": 300 * 1024**3, "estimate_partial": False, "free_bytes": 900 * 1024**3,
    "rate_limit": 1048576, "run": None,
}  # fmt: skip


@needs_node
def test_a_channel_is_subscribed_from_the_dialog_with_its_options():
    out = page(
        "/",
        answers={"POST /api/subscriptions": CHANNEL_ANSWER},
        steps=[
            *open_dialog(CHANNEL_URL),
            {"set": "#ch-name", "value": "Blender Films"},
            {"set": "#ch-backfill", "value": "7"},
            {"set": "#ch-resolution", "value": "720"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": "#result"},
            {"read": "#link"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    body = sent_bodies(out, "POST", "/api/subscriptions")[0]
    assert body["channel"] == CHANNEL_URL
    assert body["name"] == "Blender Films"
    assert body["backfill"] == 7
    assert out["reads"]["#download-dialog"]["open"] is False
    assert 'Subscribed to the channel "Blender".' in out["reads"]["#result"]["text"]
    assert out["reads"]["#link"]["value"] == ""
    assert not [f for f in out["fetched"] if f[1].endswith("/backcatalog/preview")], (
        "nothing is counted unless asked"
    )


@needs_node
def test_the_back_catalogue_is_asked_about_after_the_subscription_and_started_on_start():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": PREVIEW,
            "POST /api/subscriptions/5/backcatalog": {
                "__status": 201,
                "body": {"run": {"status": "running"}},
            },
        },
        steps=[
            *open_dialog(CHANNEL_URL),
            {"check": "#ch-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#dl-catalogue"},
            {"read": "#dl-catalogue-lines"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": "#result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert posts(out, "/api/subscriptions/5/backcatalog/preview") == [
        ["POST", "/api/subscriptions/5/backcatalog/preview"]
    ]
    assert out["fetched"].count(["POST", "/api/subscriptions/5/backcatalog"]) == 1
    assert "Subscribed to the channel" in out["reads"]["#result"]["text"]
    assert "Loading the older videos has started" in out["reads"]["#result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


@needs_node
def test_the_question_names_the_count_the_estimate_and_the_wait_and_offers_start_and_not_now():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": PREVIEW,
        },
        steps=[
            *open_dialog(CHANNEL_URL),
            {"check": "#ch-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"read": "#dl-title"},
            {"read": "#dl-catalogue-subscribed"},
            {"read": "#dl-catalogue-lines"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"read": "#dl-channel"},
        ],
    )
    assert out["reads"]["#dl-title"]["text"] == "Load the whole channel"
    assert (
        'Subscribed to the channel "Blender".' in out["reads"]["#dl-catalogue-subscribed"]["text"]
    )
    lines = out["reads"]["#dl-catalogue-lines"]["text"]
    assert "840 videos are not downloaded yet, about 300 GB (estimate)." in lines
    assert "New videos wait at most until the video that is downloading has finished." in lines
    assert out["reads"]["#dl-submit"]["text"] == "Start"
    assert out["reads"]["#dl-submit"]["disabled"] is False
    assert out["reads"]["#dl-cancel"]["text"] == "Not now"
    assert hidden(out, "#dl-channel") is True, "only the question is left"


@needs_node
def test_not_now_keeps_the_subscription_and_starts_nothing():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": PREVIEW,
        },
        steps=[
            *open_dialog(CHANNEL_URL),
            {"check": "#ch-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"click": "#dl-cancel"},
            {"read": "#download-dialog"},
            {"read": "#result"},
        ],
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert 'Subscribed to the channel "Blender".' in out["reads"]["#result"]["text"]
    assert out["fetched"].count(["POST", "/api/subscriptions/5/backcatalog"]) == 0


@needs_node
def test_with_nothing_to_load_start_is_disabled():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": {
                **PREVIEW,
                "count": 0,
                "estimate_bytes": None,
            },
        },
        steps=[
            *open_dialog(CHANNEL_URL),
            {"check": "#ch-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"read": "#dl-catalogue-lines"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
        ],
    )
    assert "Nothing to load" in out["reads"]["#dl-catalogue-lines"]["text"]
    assert out["reads"]["#dl-submit"]["disabled"] is True
    assert out["reads"]["#dl-cancel"]["text"] == "Close"


@needs_node
def test_a_failed_count_is_said_in_the_dialog():
    out = page(
        "/",
        answers={
            "POST /api/subscriptions": CHANNEL_ANSWER,
            "POST /api/subscriptions/5/backcatalog/preview": {
                "__status": 502,
                "body": {"detail": "YouTube asks for a check", "kind": "bot_check"},
            },
        },
        steps=[
            *open_dialog(CHANNEL_URL),
            {"check": "#ch-whole", "value": True},
            {"submit": "#dl-form"},
            {"tick": 1},
            {"read": "#dl-catalogue-lines"},
            {"read": "#download-dialog"},
        ],
    )
    assert "The channel could not be counted." in out["reads"]["#dl-catalogue-lines"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is True


# --- a podcast feed ----------------------------------------------------------------------------------------------------

FEED_PROBE = {
    "feed_url": FEED, "title": "Test Cast", "folder": "Test Cast", "subscribed": False,
    "episodes": [{"key": "k" * 40, "title": "One", "published": "2026-10-01"}], "catalogue": None,
}  # fmt: skip


@needs_node
def test_a_feed_is_prefilled_and_sends_the_episode_from_the_dialog():
    out = page(
        "/",
        answers={
            "POST /api/podcasts/probe": FEED_PROBE,
            "POST /api/podcasts/episode": {
                "__status": 201,
                "body": {"id": 3, "status": "queued", "duplicate": False},
            },
        },
        steps=[
            *open_dialog(FEED),
            {"tick": 1},
            {"read": "#f-podcast"},
            {"read": "#pc-status"},
            {"read": "#pc-episode"},
            {"set": "#pc-episode", "value": "k" * 40},
            {"submit": "#dl-form"},
            {"read": "#result"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-podcast"]["value"] == "Test Cast"
    assert "Found" in out["reads"]["#pc-status"]["text"]
    assert sent_bodies(out, "POST", "/api/podcasts/episode") == [
        {"feed": FEED, "key": "k" * 40, "name": "Test Cast"}
    ]
    assert "Episode queued" in out["reads"]["#result"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is False


# --- the video's subscription block (#144): the requests and the shared builders --------------------------------


@needs_node
def test_the_video_requests_with_the_whole_channel_or_a_followed_channel():
    base = {**V, "subscribe": True, "backfill": "5"}
    plain = logic(f"L.dialogRequests('video', {json.dumps(base)})")
    assert [r["role"] for r in plain] == ["download", "subscribe"]
    assert "whole" not in plain[1], "the request is byte for byte what it was without the option"
    whole = logic(f"L.dialogRequests('video', {json.dumps({**base, 'whole': True})})")
    assert whole[0] == plain[0]
    assert whole[1]["body"] == plain[1]["body"]
    assert whole[1]["whole"] is True
    followed = {**V, "subscribe": True, "whole": True, "followed": {"id": 4, "run": None}}
    asked = logic(f"L.dialogRequests('video', {json.dumps(followed)})")
    assert [r["role"] for r in asked] == ["download", "catalogue"]
    assert asked[1] == {"role": "catalogue", "id": 4, "after": "download"}
    nothing = logic(f"L.dialogRequests('video', {json.dumps({**followed, 'whole': False})})")
    assert [r["role"] for r in nothing] == ["download"], (
        "a followed channel is never subscribed again"
    )
    running = {**followed, "followed": {"id": 4, "run": {"status": "running"}}}
    assert [r["role"] for r in logic(f"L.dialogRequests('video', {json.dumps(running)})")] == [
        "download"
    ]
    music = {**followed, "target": "music"}
    assert [r["role"] for r in logic(f"L.dialogRequests('video', {json.dumps(music)})")] == [
        "download"
    ]


@needs_node
def test_the_search_subscription_body_is_one_builder_for_the_channel_action_and_the_video_block():
    hit = {"source": "yt", "item_id": "v1"}

    def build(options):
        return logic(f"L.searchSubscribePayload({json.dumps(hit)}, {json.dumps(options)})")

    assert build({"name": " Blender ", "backfill": "3", "target": "video", "maxHeight": 720}) == {
        "source": "yt", "item_id": "v1", "backfill": 3, "name": "Blender", "target": "video", "max_height": 720,
    }  # fmt: skip
    assert build({"name": "", "backfill": "", "target": "video", "maxHeight": None}) == {
        "source": "yt", "item_id": "v1", "backfill": 0, "target": "video",
    }  # fmt: skip
    assert build({"name": "Show", "backfill": 2}) == {
        "source": "yt", "item_id": "v1", "backfill": 2, "name": "Show",
    }, "a show: no channel options"  # fmt: skip
    assert build({"name": "C", "backfill": 0, "target": "podcast", "audioOnly": True}) == {
        "source": "yt", "item_id": "v1", "backfill": 0, "name": "C", "target": "podcast", "audio_only": True,
    }  # fmt: skip


@needs_node
@pytest.mark.parametrize(
    ("value", "bad"),
    [
        ("", False),
        ("0", False),
        ("15", False),
        (" 7 ", False),
        (3, False),
        ("16", True),
        ("-1", True),
        ("x", True),
        ("1.5", True),
    ],
)
def test_the_older_videos_of_a_subscription_are_checked_by_one_function(value, bad):
    errors = logic(f"L.subscribeErrors({json.dumps(value)})")
    assert (errors == {"backfill": "err.int_out_of_range"}) is bad
    if not bad:
        assert errors == {}
