# ruff: noqa: E501
"""The page's real scripts against the real index.html in a small DOM (needs node).

`tests/helpers/page_harness.js` loads index.html, runs dashboard.js, auth.js and app.js as the
browser does and reports script errors, the requests made and what the page shows. This is
what found that `renderHowtoSources` was still called after its function had been removed:
`init()` threw before it attached a single handler, the warning stayed on the page, and the
owner's form was submitted natively (issue #43). The unit tests of the helpers and of
dashboard.js never ran `app.js`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers.node import NODE, needs_node
from ytp.web import STATIC_DIR

pytestmark = pytest.mark.unit

HARNESS = STATIC_DIR.parents[2] / "tests" / "helpers" / "page_harness.js"
VIDEO = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
PLACEHOLDER = "__STATIC_VERSION__"  # the raw file; the server fills it in

PROBE = {
    "video_id": "aqz-KE-bpKQ",
    "url": VIDEO,
    "title": "Big Buck Bunny",
    "channel": "Blender",
    "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
    "duration": 635,
    "duration_text": "10:35",
    "thumbnail": "",
}
ACCOUNT = {"id": 1, "username": "boss", "role": "admin", "disabled": False, "last_login": None}
ANSWERS = {
    "/api/auth/me": {"account": ACCOUNT},
    "/api/vpn": {"state": "ok", "egress": "ok", "egress_country": "Switzerland"},
    "/api/jobs": {"jobs": [], "counts": {}},
    "/api/subscriptions": {"subscriptions": []},
    "/api/podcasts": {"podcasts": []},
    "/api/mediathek": {"mediathek": []},
    "/api/playlist-subscriptions": {"playlist_subscriptions": []},
    "/api/alerts": {"alerts": [], "unread": 0},
    "/api/version": {"version": PLACEHOLDER},
    "/api/youtube/options": {
        "max_height": 1080,
        "choices": [0, 2160, 1440, 1080, 720, 480, 360],
        "can_choose": True,
    },
    "/api/search/sources": {"sources": []},
    "/api/dashboard": {
        "active": [],
        "recent": [],
        "disk": None,
        "deploy": None,
        "vpn": {"current": {"state": "ok"}, "history": []},
    },
    "POST /api/youtube/probe": PROBE,
    # the popup of a channel / feed link (#150): no tiles, "Subscribe" opens the options
    "POST /api/channel/tiles": {
        "tiles": [],
        "more": False,
        "available": False,
        "tab": "videos",
        "channel": {},
    },
    "POST /api/podcast/tiles": {"tiles": [], "more": False, "podcast": {}},
    "POST /api/youtube/download": {
        "id": 1,
        "video_id": "aqz-KE-bpKQ",
        "type": "youtube",
        "target": "video",
        "status": "queued",
        "duplicate": False,
    },
}


def page(path="/", hash_="", language="en-US", steps=None, answers=None) -> dict:
    result = subprocess.run(
        [
            NODE,
            str(HARNESS),
            str(STATIC_DIR),
            path,
            hash_,
            language,
            json.dumps({**ANSWERS, **(answers or {})}),
            json.dumps(steps or []),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


MAGNET_LINK = "magnet:?xt=urn:btih:" + "a" * 40


_CHANNEL_LINK = re.compile(r"^https?://([a-z0-9-]+\.)*youtube\.com/(channel/UC|@|c/|user/)", re.I)


def opens_a_popup(link):
    """A channel link and a podcast feed link open the popup with all videos / episodes (#150); a
    video link and a magnet link open the download dialog."""
    text = link.strip().lower()
    if text.startswith("magnet:"):
        return False
    if _CHANNEL_LINK.match(link.strip()):
        return True
    if "youtube.com" in text or "youtu.be" in text:
        return False
    return text.startswith(("http://", "https://"))


def open_dialog(link, *more):
    """Paste an address and press "Continue": the download dialog (#140) opens. For a channel or a
    feed link that is the popup's "Subscribe" (#150): its options are this same dialog."""
    steps = [{"set": "#link", "value": link}, {"submit": "#form"}]
    if opens_a_popup(link):
        steps.append({"click": "#cp-subscribe"})
    return [*steps, *more]


def submit_dialog(*more):
    return [{"submit": "#dl-form"}, *more]


@needs_node
@pytest.mark.parametrize(
    ("path", "hash_", "language"),
    [
        ("/", "", "en-US"),
        ("/", "", "de-DE"),
        ("/", "#subscriptions", "en"),
        ("/dashboard", "", "en-GB"),
        ("/dashboard", "#vpn", "de"),
        ("/dashboard", "#alert-7", "en"),
        ("/search", "", "en"),
        ("/search", "", "de-DE"),
    ],
)
def test_the_scripts_run_to_the_end_without_an_error(path, hash_, language):
    out = page(path, hash_, language)
    assert out["errors"] == [], out["errors"]
    assert out["warningHidden"] is True, "the 'scripts did not load' notice is hidden at the end"


@needs_node
def test_the_page_asks_the_server_for_what_it_shows():
    fetched = page("/input")["fetched"]
    for path in ("/api/vpn", "/api/jobs?limit=50", "/api/subscriptions", "/api/podcasts"):
        assert ["GET", path] in fetched
    assert ["GET", "/api/dashboard"] not in fetched
    assert ["GET", "/api/dashboard"] in page("/dashboard")["fetched"]


@needs_node
def test_the_search_page_asks_for_its_sources_only_there():
    assert ["GET", "/api/search/sources"] not in page("/input")["fetched"]
    search = page("/search")
    assert ["GET", "/api/search/sources"] in search["fetched"]
    assert ["GET", "/api/search/sources"] in page("/")["fetched"], "`/` is the search (#160)"
    assert search["errors"] == [], search["errors"]


@needs_node
def test_a_running_batch_survives_a_new_search_and_counts_the_server_answers():
    """#100 review: the batch snapshots its hits; a new search neither stops nor changes it."""
    sources = {
        "last_selected": ["archive"],
        "sources": [
            {
                "name": "archive",
                "label": "Archive",
                "enabled": True,
                "kinds": ["direct", "torrent", "youtube"],
                "allowed_hosts": ["archive.example"],
                "default_target": "movies",
            }
        ],
    }
    first = {
        "results": [
            {
                "source": "archive",
                "item_id": "direct1",
                "title": "Direct One",
                "kind": "direct",
                "suggested_target": "movies",
                "suggested_metadata": {"title": "Direct One", "artist": "Artist", "album": "Album"},
            },
            {
                "source": "archive",
                "item_id": "magnet1",
                "title": "Magnet One",
                "kind": "torrent",
                "suggested_target": "movies",
                "suggested_metadata": {"title": "Magnet One", "artist": "Artist", "album": "Album"},
            },
            {
                "source": "archive",
                "item_id": "video1",
                "title": "Video One",
                "kind": "youtube",
                "suggested_target": "video",
                "suggested_metadata": {
                    "title": "Video One",
                    "channel": "Channel",
                    "album": "Album",
                },
            },
        ],
        "warnings": [],
        "sources": ["archive"],
    }
    second = {
        "results": [
            {
                "source": "archive",
                "item_id": "other",
                "title": "Other",
                "kind": "direct",
                "suggested_target": "movies",
                "suggested_metadata": {"title": "Other"},
            }
        ],
        "warnings": [],
        "sources": ["archive"],
    }
    queued = {
        "__status": 201,
        "body": {
            "id": 1,
            "type": "direct",
            "kind": "direct",
            "target": "music",
            "status": "queued",
            "duplicate": False,
        },
    }
    duplicate = {
        "__status": 200,
        "body": {
            "id": 2,
            "type": "direct",
            "kind": "direct",
            "target": "music",
            "status": "queued",
            "duplicate": True,
        },
    }
    failed = {"__status": 502, "body": {"detail": "source said no"}}
    out = page(
        "/search",
        answers={
            "/api/search/sources": sources,
            "POST /api/search": {"__hold": True},
            "POST /api/search/download": {"__hold": True},
        },
        steps=[
            {"set": "#search-query", "value": "bunny"},
            {"submit": "#search-form"},
            {"release": "POST /api/search", "answer": first},
            {"click": "#search-select-all"},
            {"read": "#search-selection-count"},
            {"read": "#search-float-download"},
            {"click": "#search-float-download"},
            # one section per kind (torrent, direct, YouTube), each with its own target (#140)
            {"count": ".search-dialog-section"},
            {"set": "#sd0-target", "value": "music"},
            {"fire": "#sd0-target", "type": "change"},
            {"set": "#sd1-target", "value": "music"},
            {"fire": "#sd1-target", "type": "change"},
            {"set": "#sd2-target", "value": "music"},
            {"fire": "#sd2-target", "type": "change"},
            {"submit": "#dl-form"},
            # The batch's first request is still held: a new search replaces the list now.
            {"set": "#search-query", "value": "other"},
            {"submit": "#search-form"},
            {"release": "POST /api/search", "answer": second},
            {"release": "POST /api/search/download", "answer": queued},
            {"release": "POST /api/search/download", "answer": duplicate},
            {"release": "POST /api/search/download", "answer": failed},
            {"read": "#search-bulk-result"},
            {"read": "#search-results"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-selection-count"]["text"] == "3 selected"
    assert out["reads"]["#search-float-download"]["text"] == "Download (3)"
    assert out["counts"][".search-dialog-section"] == 3
    bodies = sent_bodies(out, "POST", "/api/search/download")
    assert [body["item_id"] for body in bodies] == ["magnet1", "direct1", "video1"]
    assert all(body["target"] == "music" for body in bodies)
    assert bodies[2]["metadata"]["channel"] == "Channel"
    assert out["reads"]["#search-bulk-result"]["text"] == (
        "1 queued, 1 duplicate, 1 failed (source said no)"
    )
    assert "Other" in out["reads"]["#search-results"]["text"], "the new search replaced the list"


MEDIATHEK_SOURCES = {
    "last_selected": ["mediathekview"],
    "sources": [
        {
            "name": "mediathekview",
            "label": "MediathekView",
            "enabled": True,
            "kinds": ["direct"],
            "allowed_hosts": ["zdf.de"],
            "default_target": "movies",
        }
    ],
}


def episode_hit(item_id, title, published, **suggested):
    return {
        "source": "mediathekview",
        "item_id": item_id,
        "title": title,
        "kind": "direct",
        "published": published,
        "suggested_target": "series",
        "suggested_metadata": {"title": "Die Sendung", **suggested},
    }


# Listed newest first, as the API sends them; the page shows a group oldest first, so the field ids
# (search-field-<n>-...) follow the broadcast order: e3 is 1, e2 is 2, e1 is 3.
UNNUMBERED = [
    episode_hit("e1", "Das Finale", 300),
    episode_hit("e2", "Mitte", 200),
    episode_hit("e3", "Der Anfang", 100),
]
QUEUED = {
    "__status": 201,
    "body": {"id": 1, "type": "direct", "kind": "direct", "target": "series", "status": "queued"},
}
# The selection opens the one download dialog; its only section is the direct files, target series.
SEARCH_STEPS = [
    {"set": "#search-query", "value": "sendung"},
    {"submit": "#search-form"},
    {"click": "#search-select-all"},
    {"click": "#search-float-download"},
    {"set": "#sd0-target", "value": "series"},
    {"fire": "#sd0-target", "type": "change"},
]


def search_page(results, steps, **answers):
    return page(
        "/search",
        answers={
            "/api/search/sources": MEDIATHEK_SOURCES,
            "POST /api/search": {"results": results, "warnings": [], "sources": ["mediathekview"]},
            "POST /api/search/download": QUEUED,
            **answers,
        },
        steps=[*SEARCH_STEPS, *steps],
    )


@needs_node
def test_the_numbered_episodes_are_sent_with_the_numbers_in_the_fields_including_edits():
    out = search_page(
        UNNUMBERED,
        [
            {"click": "#sd0-apply"},
            # The user changes the number of the middle episode before sending.
            {"set": "#sd0-h1-episode", "value": "9"},
            {"fire": "#sd0-h1-episode", "type": "input"},
            {"submit": "#dl-form"},
            {"read": "#search-bulk-result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    bodies = sent_bodies(out, "POST", "/api/search/download")
    sent = {body["item_id"]: body["metadata"] for body in bodies}
    assert sent == {
        "e1": {"title": "Die Sendung", "season": 1, "episode": 3},
        "e2": {"title": "Die Sendung", "season": 1, "episode": 9},
        "e3": {"title": "Die Sendung", "season": 1, "episode": 1},
    }
    assert all(body["target"] == "series" for body in bodies)
    assert out["reads"]["#search-bulk-result"]["text"] == "3 queued"


@needs_node
def test_numbers_read_from_the_title_stay_and_only_the_gaps_are_numbered():
    hits = [
        episode_hit("e1", "Das Finale", 300),
        episode_hit("e2", "Folge 2: Mitte", 200, season=1, episode=2),
        episode_hit("e3", "Der Anfang", 100),
    ]
    out = search_page(
        hits,
        [
            {"click": "#sd0-apply"},
            {"read": "#sd0-h0-episode"},
            {"submit": "#dl-form"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    sent = {b["item_id"]: b["metadata"] for b in sent_bodies(out, "POST", "/api/search/download")}
    assert sent["e2"]["episode"] == 2, "the recognised number is never overwritten"
    assert (sent["e3"]["episode"], sent["e1"]["episode"]) == (1, 3), "2 is taken: 1, then 3"
    assert out["reads"]["#sd0-h0-episode"]["value"] == "1", "shown in the hit's own field"


@needs_node
def test_a_choice_of_start_number_and_season_applies_to_the_numbered_hits_only():
    out = search_page(
        UNNUMBERED,
        [
            {"set": "#sd0-start", "value": "10"},
            {"set": "#sd0-season", "value": "2"},
            {"click": "#sd0-apply"},
            {"submit": "#dl-form"},
        ],
    )
    sent = {b["item_id"]: b["metadata"] for b in sent_bodies(out, "POST", "/api/search/download")}
    assert {key: (m["season"], m["episode"]) for key, m in sent.items()} == {
        "e3": (2, 10), "e2": (2, 11), "e1": (2, 12),
    }  # fmt: skip


@needs_node
def test_a_bad_start_number_says_so_and_sends_nothing():
    out = search_page(
        UNNUMBERED,
        [
            {"set": "#sd0-start", "value": "abc"},
            {"click": "#sd0-apply"},
            {"read": "#dl-error"},
            {"read": "#dl-submit"},
            {"count": ".search-dialog-hit"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert "from 1 to 9999" in out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#dl-submit"]["disabled"] is False
    # the three unnumbered episodes are still listed as incomplete, nothing was numbered
    assert out["counts"][".search-dialog-hit"] == 3
    assert sent_bodies(out, "POST", "/api/search/download") == []


@needs_node
def test_the_numbering_is_offered_only_for_a_direct_series_with_a_missing_episode():
    numbered = [
        episode_hit("e1", "Folge 1", 100, season=1, episode=1),
        episode_hit("e2", "Folge 2", 200, season=1, episode=2),
    ]
    out = search_page(numbered, [{"count": "#sd0-apply"}, {"count": ".search-dialog-hit"}])
    assert out["counts"]["#sd0-apply"] == 1, "a direct series: the numbering is there"
    assert out["counts"][".search-dialog-hit"] == 0, (
        "every episode has its number: nothing is missing"
    )
    # Another target: no numbering either.
    movies = page(
        "/search",
        answers={
            "/api/search/sources": MEDIATHEK_SOURCES,
            "POST /api/search": {
                "results": UNNUMBERED,
                "warnings": [],
                "sources": ["mediathekview"],
            },
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"set": "#sd0-target", "value": "movies"},
            {"fire": "#sd0-target", "type": "change"},
            {"count": "#sd0-apply"},
        ],
    )
    assert movies["counts"]["#sd0-apply"] == 0


@needs_node
def test_an_emptied_number_blocks_the_send_and_names_the_hit():
    out = search_page(
        UNNUMBERED,
        [
            {"click": "#sd0-apply"},
            {"set": "#sd0-h0-episode", "value": ""},
            {"fire": "#sd0-h0-episode", "type": "input"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert sent_bodies(out, "POST", "/api/search/download") == [], (
        "an emptied number blocks the send"
    )
    assert "Der Anfang" in out["reads"]["#dl-error"]["text"]


@needs_node
def test_the_search_page_shows_the_episode_label_for_direct_series_in_both_languages():
    en = search_page(UNNUMBERED, [{"click": "#sd0-apply"}, {"read": "#dl-search"}])
    assert "Episode (number)" in en["reads"]["#dl-search"]["text"]
    assert "whole season" not in en["reads"]["#dl-search"]["text"]
    de = page(
        "/search",
        language="de-DE",
        answers={
            "/api/search/sources": MEDIATHEK_SOURCES,
            "POST /api/search": {
                "results": UNNUMBERED,
                "warnings": [],
                "sources": ["mediathekview"],
            },
        },
        steps=[
            *SEARCH_STEPS[:2],
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"set": "#sd0-target", "value": "series"},
            {"fire": "#sd0-target", "type": "change"},
            {"click": "#sd0-apply"},
            {"read": "#dl-search"},
        ],
    )
    assert "Folge (Nummer)" in de["reads"]["#dl-search"]["text"]
    assert "ganzer Staffel" not in de["reads"]["#dl-search"]["text"]


# --- grouped by source, more hits, no licence (#102) -------------------------------------------


def sources_of(*names):
    """The answer of GET /api/search/sources for an account whose last search used all of them
    (`last_selected`, #159: without it nothing would be ticked)."""
    return {
        "last_selected": list(names),
        "sources": [
            {
                "name": name,
                "label": name.title(),
                "enabled": True,
                "kinds": ["direct"],
                "allowed_hosts": ["archive.example"],
                "default_target": "movies",
            }
            for name in names
        ],
    }


def hit(source, number, **extra):
    return {
        "source": source,
        "item_id": f"{source}{number:04d}",
        "title": f"{source} hit {number}",
        "kind": "direct",
        "suggested_target": "movies",
        "suggested_metadata": {"title": f"{source} hit {number}", "year": 2020},
        **extra,
    }


@needs_node
def test_a_streamed_source_appears_while_another_source_is_still_loading():
    stream = {
        "__stream": [
            {"type": "start", "sources": ["alpha", "beta"], "offset": 0, "limit": 10},
            {
                "type": "source",
                "source": "alpha",
                "results": [hit("alpha", number) for number in range(10)],
                "more": True,
                "capped": False,
                "total": 120,
            },
            {
                "type": "source",
                "source": "beta",
                "results": [],
                "more": False,
                "capped": False,
                "total": None,
                "warning": "Beta is down",
            },
            {"type": "done", "results": 10, "failed": ["beta"]},
        ]
    }
    out = page(
        "/search",
        answers={
            "/api/search/sources": sources_of("alpha", "beta"),
            "POST /api/search": stream,
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"read": "#search-group-alpha-hits"},
            {"read": "#search-group-beta-warning"},
            {"read": "#search-status"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-group-alpha-hits"]["children"] == 10
    assert "Beta is down" in out["reads"]["#search-group-beta-warning"]["text"]
    assert out["reads"]["#search-status"]["text"] == "10 hits"


@needs_node
def test_load_more_takes_the_next_25_from_the_server_slice():
    stream = {
        "__stream": [
            {"type": "start", "sources": ["alpha"], "offset": 0, "limit": 10},
            {
                "type": "source",
                "source": "alpha",
                "results": [hit("alpha", number) for number in range(10)],
                "more": True,
                "capped": False,
                "total": 120,
            },
            {"type": "done", "results": 10, "failed": []},
        ]
    }
    out = page(
        "/search",
        answers={
            "/api/search/sources": sources_of("alpha"),
            "POST /api/search": stream,
            "POST /api/search/slice": page_answer("alpha", 10, 25, more=True, total=120),
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"click": "#search-group-alpha-more"},
            {"read": "#search-group-alpha-hits"},
            {"read": "#search-group-alpha-count"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-group-alpha-hits"]["children"] == 35
    assert out["reads"]["#search-group-alpha-count"]["text"] == "35 of 120"


def page_answer(source, start, count, *, more, capped=False, warnings=(), total=None):
    """The answer of POST /api/search for one source's page: `count` hits from number `start`.
    `total` is what the source says the whole query has (#104), None when it does not say."""
    return {
        "results": [hit(source, number) for number in range(start, start + count)],
        "warnings": list(warnings),
        "sources": [source],
        "more": {source: more},
        "capped": {source: capped},
        "total": {source: total},
    }


def grouped_page(steps, first, *names, **answers):
    """Search once (the answer `first`), then run `steps`. Later searches wait for a release."""
    return page(
        "/search",
        answers={
            "/api/search/sources": sources_of(*names),
            "POST /api/search": {"__hold": True},
            **answers,
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"release": "POST /api/search", "answer": first},
            *steps,
        ],
    )


def search_posts(out):
    return sent_bodies(out, "POST", "/api/search")


def slice_posts(out):
    return sent_bodies(out, "POST", "/api/search/slice")


def release(answer):
    return {"release": "POST /api/search", "answer": answer}


FIRST_FIFTY = page_answer("big", 1, 50, more=True)


@needs_node
def test_the_hits_are_grouped_by_source_with_a_heading_a_count_and_the_sources_warning():
    first = {
        "results": [hit("alpha", 1), hit("beta", 1), hit("alpha", 2)],
        "warnings": [{"source": "gamma", "message": "Gamma is down"}],
        "sources": ["alpha", "beta", "gamma", "delta"],
        "more": {"alpha": False, "beta": False},
        "capped": {"alpha": False, "beta": False},
    }
    out = grouped_page(
        [
            {"read": "#search-group-alpha"},
            {"read": "#search-group-alpha-count"},
            {"read": "#search-group-alpha-hits"},
            {"read": "#search-group-beta-hits"},
            {"read": "#search-group-gamma-warning"},
            {"read": "#search-group-gamma-hits"},
            {"read": "#search-results"},
            {"read": "#search-status"},
        ],
        first,
        "alpha", "beta", "gamma", "delta",
    )  # fmt: skip
    assert out["errors"] == [], out["errors"]
    reads = out["reads"]
    assert reads["#search-group-alpha-hits"]["children"] == 2
    assert reads["#search-group-beta-hits"]["children"] == 1
    assert reads["#search-group-gamma-hits"]["children"] == 0
    assert "Alpha" in reads["#search-group-alpha"]["text"]
    assert reads["#search-group-alpha-count"]["text"] == "2", "no total, no more: just the number"
    assert "Gamma is down" in reads["#search-group-gamma-warning"]["text"]
    everything = reads["#search-results"]["text"]
    assert "Delta" not in everything, "a source with neither hits nor a warning is no group"
    assert reads["#search-status"]["text"] == "3 hits"
    assert everything.index("Alpha") < everything.index("Beta") < everything.index("Gamma")


@needs_node
def test_a_youtube_hit_shows_its_channel_in_the_meta_line_as_plain_text():
    channel = "Blender & Co <img src=x onerror=alert(1)>"
    first = {
        "results": [
            hit(
                "youtube",
                1,
                kind="youtube",
                suggested_target="video",
                suggested_metadata={"title": "A video", "channel": channel},
            )
        ],
        "warnings": [],
        "sources": ["youtube"],
        "more": {"youtube": False},
        "capped": {"youtube": False},
    }
    out = grouped_page(
        [{"read": "#search-results"}, {"count": "#search-results img"}],
        first,
        "youtube",
    )
    assert out["errors"] == [], out["errors"]
    # The channel is text, never markup: the page has no image from the hostile channel name.
    assert channel in out["reads"]["#search-results"]["text"]
    assert out["counts"]["#search-results img"] == 0


@needs_node
def test_a_group_with_dated_hits_is_oldest_first_and_the_download_follows_the_shown_order():
    first = {
        "results": [
            hit("mv", 1, published=300),
            hit("mv", 2, published=100),
            hit("mv", 3, published=200),
            hit("plain", 1),
            hit("plain", 2),
        ],
        "warnings": [],
        "sources": ["mv", "plain"],
        "more": {"mv": False, "plain": False},
        "capped": {"mv": False, "plain": False},
    }
    out = grouped_page(
        [{"click": "#search-select-all"}, {"click": "#search-float-download"}, {"submit": "#dl-form"}],
        first,
        "mv", "plain",
        **{"POST /api/search/download": QUEUED},
    )  # fmt: skip
    assert out["errors"] == [], out["errors"]
    order = [body["item_id"] for body in sent_bodies(out, "POST", "/api/search/download")]
    assert order == ["mv0002", "mv0003", "mv0001", "plain0001", "plain0002"]


@needs_node
@pytest.mark.parametrize("language", ["en-GB", "de-DE"])
def test_no_licence_is_shown_in_any_language(language):
    out = page(
        "/search",
        language=language,
        answers={
            "/api/search/sources": sources_of("alpha"),
            "POST /api/search": page_answer("alpha", 1, 2, more=False),
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            {"read": "#search-results"},
        ],
    )
    text = out["reads"]["#search-results"]["text"]
    assert "alpha hit 1" in text
    for word in ("CC BY", "Licen", "Lizenz"):
        assert word not in text, word


@needs_node
def test_while_a_page_loads_nothing_else_can_be_asked():
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            {"read": "#search-group-big-more"},
            {"read": "#search-group-big-all"},
            {"read": "#search-submit"},
            {"read": "#search-group-big-status"},
        ],
        FIRST_FIFTY,
        "big",
    )
    reads = out["reads"]
    assert reads["#search-group-big-more"]["disabled"] is True
    assert reads["#search-group-big-all"]["disabled"] is True
    assert reads["#search-submit"]["disabled"] is True
    assert "Loading hits from Big" in reads["#search-group-big-status"]["text"]


@needs_node
def test_load_all_shows_its_progress_and_a_cancel_button_while_it_runs():
    out = grouped_page(
        [
            {"click": "#search-group-big-all"},
            {"read": "#search-group-big-cancel"},
            {"read": "#search-group-big-more"},
            {"read": "#search-group-big-status"},
        ],
        FIRST_FIFTY,
        "big",
    )
    reads = out["reads"]
    assert reads["#search-group-big-cancel"]["hidden"] is False
    assert reads["#search-group-big-more"]["hidden"] is True
    assert "50 hits loaded" in reads["#search-group-big-status"]["text"]


@needs_node
def test_cancel_stops_load_all_after_the_running_page_and_keeps_what_was_loaded():
    out = grouped_page(
        [
            {"click": "#search-group-big-all"},
            {"click": "#search-group-big-cancel"},
            release(page_answer("big", 51, 50, more=True)),
            {"read": "#search-group-big-hits"},
            {"read": "#search-group-big-status"},
            {"read": "#search-group-big-more"},
            {"read": "#search-submit"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["errors"] == [], out["errors"]
    assert len(slice_posts(out)) == 1, "no third request after the cancel"
    reads = out["reads"]
    assert reads["#search-group-big-hits"]["children"] == 100
    assert reads["#search-group-big-status"]["text"] == "Stopped at 100 hits."
    assert reads["#search-group-big-more"]["hidden"] is False, "the user may go on later"
    assert reads["#search-submit"]["disabled"] is False


@needs_node
def test_the_cap_ends_the_loading_with_a_note_and_no_buttons():
    out = grouped_page(
        [
            {"click": "#search-group-big-all"},
            release(page_answer("big", 51, 50, more=False, capped=True)),
            {"read": "#search-group-big-status"},
            {"read": "#search-group-big-more"},
            {"read": "#search-group-big-all"},
        ],
        FIRST_FIFTY,
        "big",
    )
    reads = out["reads"]
    assert "100 hits loaded." in reads["#search-group-big-status"]["text"]
    assert "no more per search" in reads["#search-group-big-status"]["text"]
    assert reads["#search-group-big-more"]["hidden"] is True
    assert reads["#search-group-big-all"]["hidden"] is True


@needs_node
def test_a_failed_page_is_the_groups_warning_and_keeps_the_hits_and_the_buttons():
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release({"__status": 429, "body": {"detail": "a search of this account is running"}}),
            {"read": "#search-group-big-hits"},
            {"read": "#search-group-big-warning"},
            {"read": "#search-group-big-more"},
            {"read": "#search-submit"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True)),
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["errors"] == [], out["errors"]
    reads = out["reads"]
    assert "a search of this account is running" in reads["#search-group-big-warning"]["text"]
    assert reads["#search-group-big-more"]["disabled"] is False
    assert reads["#search-submit"]["disabled"] is False
    assert [post.get("offset") for post in slice_posts(out)] == [50, 50]


@needs_node
def test_a_source_warning_on_a_later_page_keeps_the_page_number_for_a_retry():
    slow = {"source": "big", "message": "Big is slow"}
    out = grouped_page(
        [
            {"click": "#search-group-big-all"},
            release(page_answer("big", 0, 0, more=False, warnings=[slow])),
            {"read": "#search-group-big-warning"},
            {"read": "#search-group-big-hits"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=False)),
            {"read": "#search-group-big-warning"},
            {"read": "#search-group-big-hits"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["errors"] == [], out["errors"]
    assert [post.get("offset") for post in slice_posts(out)] == [50, 50]
    assert out["reads"]["#search-group-big-hits"]["children"] == 100
    assert out["reads"]["#search-group-big-warning"]["text"] == "", "a good page clears the warning"


@needs_node
def test_a_hit_that_comes_again_is_not_listed_twice():
    again = page_answer("big", 40, 20, more=False)
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release(again),
            {"read": "#search-group-big-hits"},
            {"read": "#search-group-big"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["reads"]["#search-group-big-hits"]["children"] == 59, "50 + 20 - the 11 repeated"
    assert "59 hits" in out["reads"]["#search-group-big"]["text"]


@needs_node
def test_select_all_of_a_source_selects_only_its_hits_and_select_all_every_loaded_hit():
    first = {
        "results": [
            hit("alpha", 1),
            hit("alpha", 2),
            hit("beta", 1),
            hit("beta", 2),
            hit("beta", 3),
        ],
        "warnings": [],
        "sources": ["alpha", "beta"],
        "more": {"alpha": False, "beta": False},
        "capped": {"alpha": False, "beta": False},
    }
    out = grouped_page(
        [
            {"click": "#search-group-alpha-select"},
            {"read": "#search-selection-count"},
            {"click": "#search-group-beta-select"},
            {"read": "#search-group-beta"},
            {"click": "#search-select-none"},
            {"click": "#search-select-all"},
            {"read": "#search-selection-count"},
        ],
        first,
        "alpha", "beta",
    )  # fmt: skip
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-selection-count"]["text"] == "5 selected"


@needs_node
def test_a_source_selection_counts_only_that_source():
    first = {
        "results": [hit("alpha", 1), hit("alpha", 2), hit("beta", 1)],
        "warnings": [],
        "sources": ["alpha", "beta"],
        "more": {"alpha": False, "beta": False},
        "capped": {"alpha": False, "beta": False},
    }
    out = grouped_page(
        [{"click": "#search-group-alpha-select"}, {"read": "#search-selection-count"}],
        first,
        "alpha", "beta",
    )  # fmt: skip
    assert out["reads"]["#search-selection-count"]["text"] == "2 selected"


@needs_node
def test_a_selection_survives_loading_more_and_select_all_then_takes_the_new_hits_too():
    out = grouped_page(
        [
            {"click": "#search-select-all"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True)),
            {"read": "#search-selection-count"},
            {"click": "#search-select-all"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-selection-count"]["text"] == "50 selected"
    again = grouped_page(
        [
            {"click": "#search-select-all"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True)),
            {"click": "#search-select-all"},
            {"read": "#search-selection-count"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert again["reads"]["#search-selection-count"]["text"] == "100 selected"


@needs_node
def test_a_new_search_replaces_the_groups_and_asks_page_one_again():
    out = grouped_page(
        [
            {"set": "#search-query", "value": "other"},
            {"submit": "#search-form"},
            release(page_answer("big", 200, 3, more=False)),
            {"read": "#search-group-big-hits"},
            {"read": "#search-group-big-more"},
        ],
        FIRST_FIFTY,
        "big",
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-group-big-hits"]["children"] == 3
    assert out["reads"]["#search-group-big-more"]["hidden"] is True
    assert [post["query"] for post in search_posts(out)] == ["sendung", "other"]


@needs_node
def test_loading_more_asks_for_the_query_of_the_search_not_for_what_is_typed_now():
    out = grouped_page(
        [
            {"set": "#search-query", "value": "something else entirely"},
            {"click": "#search-group-big-more"},
            release(page_answer("big", 51, 50, more=True)),
        ],
        FIRST_FIFTY,
        "big",
    )
    assert slice_posts(out)[0]["query"] == "sendung"


@needs_node
def test_the_resolution_dropdown_preselects_the_server_default():
    out = page("/input", steps=[{"read": "#yt-resolution"}])
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-resolution"]["value"] == "1080"


@needs_node
def test_the_resolution_dropdown_follows_a_configured_default():
    out = page(
        "/",
        answers={
            "/api/youtube/options": {
                "max_height": 720,
                "choices": [0, 2160, 1440, 1080, 720, 480, 360],
            }
        },
        steps=[{"read": "#yt-resolution"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-resolution"]["value"] == "720"


@needs_node
def test_every_resolution_list_is_built_from_the_server_choices():
    choices = [0, 1080, 720]
    options = {"max_height": 720, "choices": choices, "can_choose": True}
    input_page = page(
        "/",
        answers={"/api/youtube/options": options},
        steps=[
            {"read": "#yt-resolution"},
            {"read": "#yt-sub-resolution"},
            {"click": "#account-open"},
            {"read": "#account-resolution"},
        ],
    )
    assert input_page["errors"] == [], input_page["errors"]
    assert input_page["reads"]["#yt-resolution"]["value"] == "720"
    for selector in ("#yt-resolution", "#yt-sub-resolution", "#account-resolution"):
        text = input_page["reads"][selector]["text"]
        assert "1080p (Full HD)" in text, (selector, text)
        assert "720p (HD)" in text, (selector, text)
        for gone in ("2160", "1440", "480", "360"):
            assert gone not in text, (selector, gone, text)
    accounts_page = page(
        "/accounts",
        answers={
            "/api/youtube/options": options,
            "/api/accounts": {"accounts": [ACCOUNT, {**USER_ACCOUNT, "last_login": None}]},
        },
        steps=[{"read": "#accounts-resolution-2"}],
    )
    assert accounts_page["errors"] == [], accounts_page["errors"]
    text = accounts_page["reads"]["#accounts-resolution-2"]["text"]
    assert "1080p (Full HD)" in text, text
    assert "720p (HD)" in text, text
    for gone in ("2160", "1440", "480", "360"):
        assert gone not in text, (gone, text)


CHOICES = {"max_height": 1080, "choices": [0, 2160, 1440, 1080, 720, 480, 360], "can_choose": True}


@needs_node
def test_options_arriving_late_fill_the_account_menu_selects():
    """#109 review: the account selects built before the answer get the choices, in place."""
    out = page(
        "/accounts",
        answers={
            "/api/youtube/options": {"__hold": True},
            "/api/accounts": {"accounts": [ACCOUNT, {**USER_ACCOUNT, "last_login": None}]},
        },
        steps=[
            {"click": "#account-open"},
            {"release": "/api/youtube/options", "answer": CHOICES},
            {"read": "#account-resolution"},
            {"read": "#accounts-resolution-2"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    for selector in ("#account-resolution", "#accounts-resolution-2"):
        text = out["reads"][selector]["text"]
        assert "1080p (Full HD)" in text, (selector, text)
        assert "480p" in text, (selector, text)


@needs_node
def test_the_resolution_dropdown_is_hidden_for_podcast_and_audio_only():
    video = page("/input", steps=[*open_dialog(VIDEO), {"read": "#yt-resolution-row"}])
    assert video["errors"] == [], video["errors"]
    assert video["reads"]["#yt-resolution-row"]["hidden"] is False

    podcast = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"set": "#yt-target", "value": "podcast"},
            {"fire": "#yt-target", "type": "change"},
            {"read": "#yt-resolution-row"},
        ],
    )
    assert podcast["errors"] == [], podcast["errors"]
    assert podcast["reads"]["#yt-resolution-row"]["hidden"] is True

    audio = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"set": "#yt-target", "value": "podcast"},
            {"fire": "#yt-target", "type": "change"},
            {"check": "#yt-audio", "value": True},
            {"fire": "#yt-audio", "type": "change"},
            {"read": "#yt-resolution-row"},
        ],
    )
    assert audio["errors"] == [], audio["errors"]
    assert audio["reads"]["#yt-resolution-row"]["hidden"] is True


@needs_node
def test_a_bad_season_is_a_field_error_and_nothing_is_sent():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "series"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-series-title", "value": "Tatort"},
            {"set": "#f-season", "value": "x"},
            {"submit": "#dl-form"},
            {"read": "#f-season-error"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-season-error"]["text"] == (
        "Invalid season. Use for example 2, 1-3 or 1,2,5 (0-9999, at most 50 seasons)."
    )
    assert ["POST", "/api/magnet"] not in out["fetched"]


@needs_node
def test_a_multi_season_spec_with_an_episode_is_a_field_error_and_nothing_is_sent():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "series"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-series-title", "value": "Tatort"},
            {"set": "#f-season", "value": "1-3"},
            {"set": "#f-episode", "value": "5"},
            {"submit": "#dl-form"},
            {"read": "#f-episode-error"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-episode-error"]["text"] == (
        "An episode belongs to exactly one season. Leave it empty for several seasons."
    )
    assert ["POST", "/api/magnet"] not in out["fetched"]


@needs_node
def test_a_season_range_is_submitted():
    out = page(
        "/",
        steps=[
            *open_dialog(MAGNET_LINK),
            {"set": "#media-type", "value": "series"},
            {"fire": "#media-type", "type": "change"},
            {"set": "#f-series-title", "value": "Tatort"},
            {"set": "#f-season", "value": "1-3"},
            {"submit": "#dl-form"},
            {"read": "#f-season-error"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-season-error"]["text"] == ""
    assert ["POST", "/api/magnet"] in out["fetched"]


@needs_node
def test_the_high_priority_checkbox_marks_the_job():
    steps = [
        *open_dialog(MAGNET_LINK),
        {"set": "#media-type", "value": "movies"},
        {"fire": "#media-type", "type": "change"},
        {"set": "#f-movie-title", "value": "A Film"},
        {"set": "#f-year", "value": "2000"},
        {"check": "#high-priority", "value": True},
        {"submit": "#dl-form"},
    ]
    out = page("/input", steps=steps)
    assert out["errors"] == [], out["errors"]
    (post,) = [s for s in out["sent"] if s["method"] == "POST" and s["url"] == "/api/magnet"]
    assert json.loads(post["body"])["high_priority"] is True

    normal_steps = [step for step in steps if step.get("check") != "#high-priority"]
    out = page("/input", steps=normal_steps)
    (post,) = [s for s in out["sent"] if s["method"] == "POST" and s["url"] == "/api/magnet"]
    assert "high_priority" not in json.loads(post["body"]), "a normal job sends no marker"


def test_a_youtube_link_is_looked_up_and_submitted_without_a_native_submit():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"tick": 1},
            {"read": "#f-yt-title"},
            {"read": "#f-channel"},
            {"submit": "#dl-form"},
            {"read": "#result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/youtube/probe"] in out["fetched"]
    assert out["reads"]["#f-yt-title"]["value"] == "Big Buck Bunny"
    assert out["reads"]["#f-channel"]["value"] == "Blender"
    assert ["POST", "/api/youtube/download"] in out["fetched"], "the job was requested"
    assert out["prevented"]["#form"] is True, "the browser's own form submission is stopped"
    assert out["prevented"]["#dl-form"] is True, "and the dialog's too"
    assert "Job #1" in out["reads"]["#result"]["text"]


@needs_node
def test_the_guard_stops_a_native_submit_even_if_the_rest_of_the_script_is_broken(tmp_path):
    """Whatever else fails, a submit must never reach the browser (it would put the link in the
    address): run only the first lines of app.js."""
    code = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    cut = code.index("function t(")
    broken = tmp_path / "static"
    shutil.copytree(STATIC_DIR, broken)
    (broken / "app.js").write_text(
        code[:cut] + "\n  throw new Error('broken on purpose');\n})();\n"
    )
    result = subprocess.run(
        [
            NODE,
            str(HARNESS),
            str(broken),
            "/",
            "",
            "en-US",
            "{}",
            json.dumps([{"submit": "#form"}]),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    out = json.loads(result.stdout)
    assert out["errors"], "the broken script was reported"
    assert out["prevented"]["#form"] is True
    assert out["warningHidden"] is False, "and the page still says that its scripts are not alive"


@needs_node
def test_a_language_switch_and_a_vpn_answer_render_without_error():
    out = page(
        "/",
        steps=[
            {"click": "#lang"},
            {"read": "#vpn-text"},
            {"click": "#lang"},
            {"read": "#vpn-text"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#vpn-text"]["text"], "the bar says something"


@needs_node
def test_a_newer_server_version_shows_the_reload_banner_and_the_same_version_does_not():
    newer = page(
        "/input", steps=[{"tick": 1}], answers={"/api/version": {"version": "ffffffffffff"}}
    )
    assert newer["banner"] is False, "the banner is shown (hidden is false)"
    same = page("/input", steps=[{"tick": 1}])
    assert same["banner"] is True
    offline = page("/input", steps=[{"tick": 1}], answers={"/api/version": None})
    assert offline["banner"] is True, "a server that does not answer is no reason for a banner"


@needs_node
def test_the_page_names_its_version_in_the_meta_tag():
    assert page("/input")["version"] == PLACEHOLDER


# --- the lookup of a YouTube address: why it failed, and the fields stay open (issue: the owner saw
# nothing when YouTube answered "not a bot") -----------------------------------------------------


def probe_steps(*extra):
    """Paste the video address, press "Continue" and let the lookup of the dialog answer."""
    return [
        *open_dialog(VIDEO),
        {"tick": 1},
        {"read": "#probe-status"},
        *extra,
    ]


def posts(out, path):
    return [f for f in out["fetched"] if f == ["POST", path]]


BOT = {"__status": 502, "body": {"detail": "YouTube wants proof", "kind": "bot_check"}}


@needs_node
def test_a_bot_check_is_explained_in_the_dialog_in_german_and_the_fields_stay_editable():
    out = page(
        "/",
        language="de-DE",
        answers={"POST /api/youtube/probe": BOT},
        steps=probe_steps({"read": "#f-channel"}, {"read": "#f-yt-title"}),
    )
    assert out["errors"] == [], out["errors"]
    status = out["reads"]["#probe-status"]
    assert status["text"] == (
        "YouTube verlangt einen Nachweis, dass du kein Bot bist; das passiert oft über VPN. "
        "Kanal und Titel kannst du selbst eintragen."
    )
    assert "probe-failed" in status["cls"]
    for field in ("#f-channel", "#f-yt-title"):
        assert out["reads"][field]["disabled"] is False
        assert out["reads"][field]["value"] == ""


@needs_node
def test_after_a_failed_lookup_the_job_can_be_submitted_with_channel_and_title_typed_by_hand():
    out = page(
        "/",
        answers={"POST /api/youtube/probe": BOT},
        steps=probe_steps(
            {"set": "#f-channel", "value": "Blender Foundation"},
            {"set": "#f-yt-title", "value": "Big Buck Bunny"},
            {"submit": "#dl-form"},
            {"read": "#result"},
        ),
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/youtube/download"] in out["fetched"]
    assert "Job #1" in out["reads"]["#result"]["text"]


@needs_node
@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (504, "timeout", "YouTube did not answer"),
        (502, "network", "YouTube could not be reached"),
        (404, "unavailable", "deleted or no longer available"),
        (502, "something_new", "The lookup at YouTube did not work."),
    ],
)
def test_every_failure_of_the_lookup_says_why_and_that_it_can_be_typed_in(status, kind, expected):
    out = page(
        "/",
        answers={
            "POST /api/youtube/probe": {"__status": status, "body": {"detail": "x", "kind": kind}}
        },
        steps=probe_steps(),
    )
    text = out["reads"]["#probe-status"]["text"]
    assert expected.lower() in text.lower() or (
        kind == "unavailable" and "deleted" in text.lower()
    ), text
    assert text.endswith("You can enter channel and title yourself.")
    assert "probe-failed" in out["reads"]["#probe-status"]["cls"]


@needs_node
def test_the_lookup_starts_when_the_dialog_opens_and_not_while_typing_or_pasting():
    quiet = [{"set": "#link", "value": VIDEO}]
    for event in ("input", "change", "blur", "paste"):
        quiet += [{"fire": "#link", "type": event}, {"tick": 1}]
    out = page("/input", steps=quiet)
    assert out["errors"] == [], out["errors"]
    assert posts(out, "/api/youtube/probe") == [], "nothing is asked until the person continues"
    out = page("/input", steps=[*quiet, {"submit": "#form"}, {"tick": 1}, {"read": "#f-yt-title"}])
    assert len(posts(out, "/api/youtube/probe")) == 1
    assert out["reads"]["#f-yt-title"]["value"] == "Big Buck Bunny"


@needs_node
def test_a_lookup_is_made_once_for_each_opening_of_the_dialog():
    close = [{"click": "#dl-cancel"}]
    twice = page("/input", steps=[*probe_steps(), *close, {"submit": "#form"}, {"tick": 1}])
    assert len(posts(twice, "/api/youtube/probe")) == 2
    once = page("/input", steps=[*probe_steps(), {"tick": 1}, {"tick": 1}])
    assert len(posts(once, "/api/youtube/probe")) == 1


@needs_node
def test_a_different_address_is_looked_up_again():
    other = "https://youtu.be/dQw4w9WgXcQ"
    out = page(
        "/",
        steps=[*probe_steps(), {"click": "#dl-cancel"}, *open_dialog(other), {"tick": 1}],
    )
    assert [
        json.loads(item["body"]) for item in out["sent"] if item["url"] == "/api/youtube/probe"
    ] == [{"url": VIDEO}, {"url": other}]


@needs_node
def test_an_answer_that_comes_after_the_dialog_was_closed_fills_nothing():
    out = page(
        "/",
        answers={"POST /api/youtube/probe": {"__hold": True}},
        steps=[
            *open_dialog(VIDEO),
            {"click": "#dl-cancel"},
            {"release": "POST /api/youtube/probe", "answer": {"title": "Late", "channel": "Late"}},
            {"tick": 1},
            {"read": "#f-yt-title"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#f-yt-title"]["value"] == ""
    assert out["reads"]["#download-dialog"]["open"] is False


@needs_node
def test_what_the_person_typed_while_the_lookup_ran_is_kept():
    out = page(
        "/",
        answers={"POST /api/youtube/probe": {"__hold": True}},
        steps=[
            *open_dialog(VIDEO),
            {"set": "#f-yt-title", "value": "My own title"},
            {
                "release": "POST /api/youtube/probe",
                "answer": {"title": "Big Buck Bunny", "channel": "Blender"},
            },
            {"tick": 1},
            {"read": "#f-yt-title"},
            {"read": "#f-channel"},
        ],
    )
    assert out["reads"]["#f-yt-title"]["value"] == "My own title"
    assert out["reads"]["#f-channel"]["value"] == "Blender"


def test_the_lookup_answer_sits_at_the_top_of_the_dialog_before_the_fields():
    from ytp.web import STATIC_DIR as static

    html = (static / "index.html").read_text(encoding="utf-8")
    assert (
        html.index('id="dl-title"')
        < html.index('id="dl-source"')
        < html.index('id="probe-status"')
        < html.index('id="dl-error"')
        < html.index('id="dl-video"')
    )
    assert html.count('id="probe-status"') == 1


# --- sign-in, the account menu and the accounts page (#44) ------------------------------------

USER_ACCOUNT = {**ACCOUNT, "id": 2, "username": "alice", "role": "user"}
SIGNED_OUT = {"/api/auth/me": {"__status": 401, "body": {"detail": "login required"}}}
NO_ADMIN_YET = {
    "/api/auth/me": {"__status": 401, "body": {"detail": "login required", "setup": True}}
}
ACCOUNTS = {
    "/api/accounts": {
        "accounts": [
            ACCOUNT,
            {**USER_ACCOUNT, "last_login": "2026-11-01T10:00:00.000Z"},
            {**USER_ACCOUNT, "id": 3, "username": "bob", "disabled": True},
        ]
    },
    "/api/youtube/cookies": {"present": False, "updated_at": None, "cookie_count": 0},
}


def requests_made(out) -> list[str]:
    return [url for _, url in out["fetched"]]


def sent_bodies(out, method, url):
    """The JSON bodies of every request to method+url, in order."""
    return [
        json.loads(item["body"])
        for item in out["sent"]
        if item["method"] == method and item["url"] == url
    ]


def sent_body(out, method, url):
    """The JSON body of the last request to method+url (the harness keeps it as text)."""
    bodies = [
        json.loads(item["body"])
        for item in out["sent"]
        if item["method"] == method and item["url"] == url
    ]
    assert bodies, f"no {method} {url}"
    return bodies[-1]


@needs_node
def test_signed_in_the_page_starts_and_knows_the_role():
    out = page("/input")
    assert out["errors"] == [], out["errors"]
    assert (out["auth"], out["role"]) == ("in", "admin")
    assert "/api/auth/me" in requests_made(out)
    assert "/api/jobs?limit=50" in requests_made(out)
    assert ["GET", "/api/alerts?limit=50"] in out["fetched"]


@needs_node
def test_a_user_gets_the_page_without_the_admin_requests():
    out = page("/input", answers={"/api/auth/me": {"account": USER_ACCOUNT}})
    assert out["errors"] == [], out["errors"]
    assert (out["auth"], out["role"]) == ("in", "user")
    assert "/api/jobs?limit=50" in requests_made(out)
    assert not [u for u in requests_made(out) if u.startswith("/api/alerts")]
    assert not [u for u in requests_made(out) if u.startswith("/api/accounts")]


@needs_node
def test_the_dashboard_marks_a_high_priority_job():
    job = {
        "id": 7,
        "type": "magnet",
        "kind": "movies",
        "label": "A Film (2000)",
        "status": "queued",
        "high_priority": True,
        "progress": None,
        "created_at": "2026-11-09T00:00:00.000Z",
        "updated_at": "2026-11-09T00:00:00.000Z",
    }
    out = page(
        "/dashboard",
        answers={
            "/api/dashboard": {
                "active": [job],
                "recent": [],
                "disk": None,
                "deploy": None,
                "vpn": {"current": {"state": "ok"}, "history": []},
            }
        },
        steps=[{"read": "#dash-active-list"}],
    )
    assert out["errors"] == [], out["errors"]
    text = out["reads"]["#dash-active-list"]["text"]
    assert "A Film (2000)" in text
    assert "High priority" in text, "the job list marks high-priority jobs (#51)"


@needs_node
def test_a_user_on_the_dashboard_does_not_break_on_the_reduced_answer():
    reduced = {"active": [], "recent": [], "disk": None, "deploy": None, "vpn": {"current": {}}}
    out = page(
        "/dashboard",
        answers={"/api/auth/me": {"account": USER_ACCOUNT}, "/api/dashboard": reduced},
    )
    assert out["errors"] == [], out["errors"]


@needs_node
def test_nobody_signed_in_means_the_form_and_nothing_else():
    out = page("/input", answers=SIGNED_OUT)
    assert out["errors"] == [], out["errors"]
    assert (out["auth"], out["role"]) == ("out", None)
    # nothing but the question "who am I" and the version check leaves the page
    assert set(requests_made(out)) <= {"/api/auth/me", "/api/version"}


@needs_node
def test_without_any_account_the_page_says_how_to_make_the_admin_in_german():
    out = page(
        "/",
        language="de-DE",
        answers=NO_ADMIN_YET,
        steps=[{"read": "#login-setup"}, {"read": "#login-form"}],
    )
    assert out["errors"] == [], out["errors"]
    setup = out["reads"]["#login-setup"]
    assert setup["hidden"] is False
    assert "make admin-password" in setup["text"]
    assert "docker compose up -d" in setup["text"]
    assert out["reads"]["#login-form"]["hidden"] is True, "no dead login form"


@needs_node
def test_with_accounts_the_setup_notice_stays_away():
    out = page(
        "/input", answers=SIGNED_OUT, steps=[{"read": "#login-setup"}, {"read": "#login-form"}]
    )
    assert out["reads"]["#login-setup"]["hidden"] is True
    assert out["reads"]["#login-form"]["hidden"] is False


def sign_in(user="boss", password="a long test password"):  # a test value
    return [
        {"set": "#login-user", "value": user},
        {"set": "#login-password", "value": password},
        {"submit": "#login-form"},
        {"read": "#login-error"},
    ]


@needs_node
def test_a_good_login_reloads_the_page_without_a_native_submit():
    out = page(
        "/",
        answers={**SIGNED_OUT, "POST /api/auth/login": {"account": ACCOUNT}},
        steps=sign_in(),
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/auth/login"] in out["fetched"]
    assert out["prevented"]["#login-form"] is True
    assert out["reloads"] == 1
    assert "a long test password" not in json.dumps(out["fetched"]), "never in an address"


@needs_node
@pytest.mark.parametrize(
    ("reply", "text"),
    [
        (
            {"__status": 401, "body": {"detail": "wrong name or password"}},
            "Wrong name or password.",
        ),
        (
            {"__status": 429, "body": {"retry_after": 45}},
            "Too many attempts. Please wait 45 seconds.",
        ),
        ({"__status": 500, "body": {}}, "Signing in did not work."),
    ],
)
def test_a_failed_login_says_why_and_stays(reply, text):
    out = page("/input", answers={**SIGNED_OUT, "POST /api/auth/login": reply}, steps=sign_in())
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#login-error"]["text"] == text
    assert out["reloads"] == 0
    assert out["auth"] == "out"


@needs_node
def test_an_empty_login_is_not_sent():
    out = page("/input", answers=SIGNED_OUT, steps=sign_in("", ""))
    assert ["POST", "/api/auth/login"] not in out["fetched"]
    assert out["reads"]["#login-error"]["text"] == "Please enter a name and a password."


@needs_node
def test_the_german_login_texts_exist():
    out = page(
        "/",
        language="de-DE",
        answers={**SIGNED_OUT, "POST /api/auth/login": {"__status": 401, "body": {}}},
        steps=sign_in(),
    )
    assert out["reads"]["#login-error"]["text"] == "Name oder Passwort falsch."


@needs_node
def test_the_empty_sign_in_note_stays_hidden_over_the_name_field():
    """#49: the banner is red by design; empty, it looked like a broken field above the name."""
    out = page("/input", answers=SIGNED_OUT, steps=[{"read": "#login-note"}])
    assert out["errors"] == [], out["errors"]
    note = out["reads"]["#login-note"]
    assert note["text"] == ""
    assert note["hidden"] is True


@needs_node
def test_a_session_that_ends_while_the_page_is_open_shows_the_login_again():
    out = page(
        "/",
        answers={"/api/jobs": {"__status": 401, "body": {"detail": "login required"}}},
        steps=[{"tick": 1}, {"read": "#login-note"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["auth"] == "out"
    note = out["reads"]["#login-note"]
    assert note["text"] == "Your session has ended. Please sign in again."
    assert note["hidden"] is False, "a note with a reason is shown"


@needs_node
def test_logout_ends_the_session_on_the_server_and_reloads():
    out = page("/input", steps=[{"click": "#account-logout"}])
    assert ["POST", "/api/auth/logout"] in out["fetched"]
    assert out["reloads"] == 1


@needs_node
def test_the_account_button_shows_the_initial_and_the_dialog_the_name():
    out = page("/input", steps=[{"read": "#account-open"}, {"read": "#account-who"}])
    assert out["reads"]["#account-open"]["text"] == "B"
    assert out["reads"]["#account-who"]["text"] == "Signed in as boss (Administrator)"


def change_password(current, new, repeat):
    return [
        {"set": "#account-current", "value": current},
        {"set": "#account-new", "value": new},
        {"set": "#account-repeat", "value": repeat},
        {"submit": "#account-form"},
        {"read": "#account-result"},
    ]


@needs_node
@pytest.mark.parametrize(
    ("current", "new", "repeat", "text"),
    [
        ("old password!!", "new password one", "new password two", "The two new passwords differ."),
        ("old password!!", "short", "short", "The new password needs at least 12 characters."),
        ("", "new password one", "new password one", "Please enter a name and a password."),
    ],
)
def test_the_password_form_checks_before_it_sends(current, new, repeat, text):
    out = page("/input", steps=change_password(current, new, repeat))
    assert ["POST", "/api/auth/password"] not in out["fetched"]
    assert out["reads"]["#account-result"]["text"] == text


@needs_node
@pytest.mark.parametrize(
    ("reply", "text"),
    [
        ({"ok": True}, "The password was changed. You are signed out on other devices."),
        ({"__status": 403, "body": {"detail": "x"}}, "The current password is wrong."),
        ({"__status": 500, "body": {}}, "Changing the password did not work."),
    ],
)
def test_the_password_change_reports_the_answer(reply, text):
    out = page(
        "/",
        answers={"POST /api/auth/password": reply},
        steps=change_password("old password!!", "new password one", "new password one"),
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/auth/password"] in out["fetched"]
    assert out["reads"]["#account-result"]["text"] == text


@needs_node
def test_the_accounts_page_lists_the_accounts_for_an_admin():
    out = page(
        "/accounts",
        answers=ACCOUNTS,
        steps=[{"read": "#accounts-list"}, {"read": "#cookies-status"}],
    )
    assert out["errors"] == [], out["errors"]
    assert ["GET", "/api/accounts"] in out["fetched"]
    assert ["GET", "/api/youtube/cookies"] in out["fetched"]
    assert out["reads"]["#accounts-list"]["children"] == 3
    assert out["reads"]["#cookies-status"]["text"] == "No cookies stored."


@needs_node
def test_the_accounts_page_shows_how_many_youtube_cookies_are_stored():
    out = page(
        "/accounts",
        answers={
            **ACCOUNTS,
            "/api/youtube/cookies": {
                "present": True,
                "updated_at": "2026-11-08T10:00:00+00:00",
                "cookie_count": 3,
            },
        },
        steps=[{"read": "#cookies-status"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#cookies-status"]["text"].startswith("Stored: 3 cookies")


@needs_node
def test_a_user_on_the_old_accounts_link_gets_settings_without_admin_data():
    out = page(
        "/accounts",
        answers={"/api/auth/me": {"account": USER_ACCOUNT}},
        steps=[{"read": "#settings-account"}, {"read": "#settings-users"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#settings-account"]["hidden"] is False
    assert out["reads"]["#settings-users"]["hidden"] is True
    assert out["href"] == "http://page.test/accounts"
    assert ["GET", "/api/accounts"] not in out["fetched"]
    assert ["GET", "/api/youtube/cookies"] not in out["fetched"]
    assert ["GET", "/api/search/sources"] not in out["fetched"]


@needs_node
def test_the_settings_page_switches_the_stable_and_experimental_sources():
    sources = {
        "sources": [
            {
                "name": "archive", "label": "Archive", "enabled": True,
                "enabled_by_default": True, "kinds": ["torrent"],
                "allowed_hosts": ["archive.example"], "default_target": "movies",
            },
            {
                "name": "youtube", "label": "YouTube", "enabled": False,
                "enabled_by_default": False, "kinds": ["torrent"],
                "allowed_hosts": ["youtube.example"], "default_target": "movies",
            },
            {
                "name": "piratebay", "label": "The Pirate Bay", "enabled": False,
                "enabled_by_default": False, "kinds": ["torrent"],
                "allowed_hosts": ["piratebay.example"], "default_target": "movies",
            },
        ]
    }  # fmt: skip
    after = {
        "sources": [
            sources["sources"][0],
            {**sources["sources"][1], "enabled": True},
            sources["sources"][2],
        ]
    }
    out = page(
        "/settings",
        "#experimental",
        answers={"/api/search/sources": sources, "PATCH /api/settings/search": after},
        steps=[
            {"check": "#settings-source-youtube", "value": True},
            {"fire": "#settings-source-youtube", "type": "change"},
            {"tick": 1},
            {"read": "#settings-sources-list"},
            {"read": "#settings-experimental-sources"},
            {"read": "#settings-experimental-status"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    stable = out["reads"]["#settings-sources-list"]["text"].replace(" ", "")
    experimental = out["reads"]["#settings-experimental-sources"]["text"].replace(" ", "")
    assert "ArchiveOn" in stable, "on-by-default sources are under Search & sources"
    assert "YouTubeOn" in experimental, "off-by-default sources are under Experimental"
    assert "PirateBayOff" in experimental
    assert out["reads"]["#settings-experimental-status"]["text"] == "The source was switched."
    assert sent_body(out, "PATCH", "/api/settings/search") == {
        "source": "youtube",
        "enabled": True,
    }


@needs_node
def test_creating_an_account_posts_it_and_reloads_the_list():
    out = page(
        "/accounts",
        answers={
            **ACCOUNTS,
            "POST /api/accounts": {
                "__status": 201,
                "body": {"account": {**USER_ACCOUNT, "username": "carol"}},
            },
        },
        steps=[
            {"set": "#accounts-name", "value": "carol"},
            {"set": "#accounts-password", "value": "carol has a long password"},
            {"set": "#accounts-role", "value": "user"},
            {"submit": "#accounts-form"},
            {"read": "#accounts-result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/accounts"] in out["fetched"]
    assert out["fetched"].count(["GET", "/api/accounts"]) == 2
    assert out["reads"]["#accounts-result"]["text"] == 'Account "carol" created.'
    assert "carol has a long password" not in json.dumps(out["fetched"])


@needs_node
@pytest.mark.parametrize(
    ("reply", "text"),
    [
        (
            {"__status": 409, "body": {"kind": "exists", "detail": "x"}},
            "That name is already taken.",
        ),
        (
            {"__status": 422, "body": {"kind": "invalid", "detail": "the name needs 3"}},
            "The name needs 3 to 64 letters, digits, dots, underscores or dashes.",
        ),
    ],
)
def test_account_creation_errors_are_explained(reply, text):
    out = page(
        "/accounts",
        answers={**ACCOUNTS, "POST /api/accounts": reply},
        steps=[
            {"set": "#accounts-name", "value": "boss"},
            {"set": "#accounts-password", "value": "a long test password"},
            {"submit": "#accounts-form"},
            {"read": "#accounts-result"},
        ],
    )
    assert out["reads"]["#accounts-result"]["text"] == text


@needs_node
def test_the_followers_of_a_subscription_show_for_the_admin_and_only_a_count_for_a_user():
    channel = {
        "id": 1,
        "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
        "channel_name": "Blender",
        "enabled": True,
        "backfill": 0,
        "created_at": "2026-10-01T00:00:00.000Z",
        "last_checked": None,
        "last_error": None,
        "target": "video",
        "audio_only": False,
        "following": True,
        "follower_count": 2,
    }
    admin = page(
        "/",
        answers={
            "/api/subscriptions": {"subscriptions": [{**channel, "followers": ["alice", "boss"]}]}
        },
        steps=[{"read": "#subs-list"}],
    )
    assert admin["errors"] == [], admin["errors"]
    assert "Followed by: alice, boss" in admin["reads"]["#subs-list"]["text"]
    user = page(
        "/",
        answers={
            "/api/auth/me": {"account": USER_ACCOUNT},
            "/api/subscriptions": {"subscriptions": [channel]},
        },
        steps=[
            {"read": "#subs-list"},
            {"read": "#subs-youtube-list"},
            {"read": "#subs-podcast-group"},
        ],
    )
    assert user["errors"] == [], user["errors"]
    assert user["reads"]["#subs-youtube-list"]["children"] == 1
    assert user["reads"]["#subs-podcast-group"]["hidden"] is True
    assert "1 other person(s) follow this too" in user["reads"]["#subs-list"]["text"]
    assert "alice" not in user["reads"]["#subs-list"]["text"]


@needs_node
def test_subscriptions_are_grouped_into_youtube_channels_and_podcasts():
    channel = {
        "id": 1,
        "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
        "channel_name": "Blender",
        "enabled": True,
        "backfill": 0,
        "created_at": "2026-10-01T00:00:00.000Z",
        "last_checked": None,
        "last_error": None,
        "target": "video",
        "audio_only": False,
        "following": True,
        "follower_count": 1,
    }
    podcast = {
        "id": 7,
        "kind": "podcast",
        "title": "Serial",
        "last_checked": None,
        "last_error": None,
        "target": "podcast",
        "audio_only": True,
        "following": True,
        "follower_count": 1,
    }
    out = page(
        "/",
        answers={
            "/api/subscriptions": {"subscriptions": [channel]},
            "/api/podcasts": {"podcasts": [podcast]},
        },
        steps=[
            {"read": "#subs-youtube-group"},
            {"read": "#subs-podcast-group"},
            {"read": "#subs-youtube-title"},
            {"read": "#subs-podcast-title"},
            {"read": "#subs-youtube-list"},
            {"read": "#subs-podcast-list"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#subs-youtube-group"]["hidden"] is False
    assert out["reads"]["#subs-podcast-group"]["hidden"] is False
    assert out["reads"]["#subs-youtube-title"]["text"] == "YouTube channels"
    assert out["reads"]["#subs-podcast-title"]["text"] == "Podcasts"
    assert out["reads"]["#subs-youtube-list"]["children"] == 1
    assert out["reads"]["#subs-podcast-list"]["children"] == 1
    assert "Blender" in out["reads"]["#subs-youtube-list"]["text"]
    assert "Serial" in out["reads"]["#subs-podcast-list"]["text"]


@needs_node
def test_the_fallback_circle_keeps_a_whole_emoji_character():
    """#133: the circle shows the first character of the name, not half of a surrogate pair."""
    channel = {
        "id": 1,
        "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
        "channel_name": "\U0001f3ac Movies",
        "enabled": True,
        "backfill": 0,
        "created_at": "2026-10-01T00:00:00.000Z",
        "last_checked": None,
        "last_error": None,
        "target": "video",
        "audio_only": False,
        "following": True,
        "follower_count": 1,
        "logo": False,
    }
    out = page(
        "/",
        answers={"/api/subscriptions": {"subscriptions": [channel]}},
        steps=[{"read": "#subs-youtube-list"}],
    )
    assert out["errors"] == [], out["errors"]
    assert "\U0001f3ac" in out["reads"]["#subs-youtube-list"]["text"]


# --- the input page, the subscriptions view and the downloads line ------------------------------

JOBS = {
    "jobs": [
        {"id": 1, "status": "downloading", "progress": 30, "label": "A"},
        {"id": 2, "status": "downloading", "progress": 50, "label": "B"},
        {"id": 3, "status": "queued", "progress": None, "label": "C"},
    ],
    "counts": {"downloading": 2, "queued": 1, "failed": 1},
}


@needs_node
def test_the_input_page_shows_the_downloads_in_one_line_with_the_progress():
    out = page(
        "/",
        answers={"/api/jobs": JOBS},
        steps=[{"read": "#jobs-mini-text"}, {"read": "#jobs-mini-bar"}, {"read": "#jobs-mini"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#jobs-mini-text"]["text"] == "running: 2 · waiting: 1 · failed: 1"
    assert out["reads"]["#jobs-mini-bar"]["hidden"] is False
    assert out["reads"]["#jobs-mini-bar"]["value"] == "40"
    assert "jobs-mini-has-failed" in out["reads"]["#jobs-mini"]["cls"]


@needs_node
def test_with_nothing_running_the_line_says_so_and_has_no_bar():
    out = page("/input", steps=[{"read": "#jobs-mini-text"}, {"read": "#jobs-mini-bar"}])
    assert out["reads"]["#jobs-mini-text"]["text"] == "nothing running right now"
    assert out["reads"]["#jobs-mini-bar"]["hidden"] is True


@needs_node
def test_the_subscriptions_view_shows_the_list_and_not_the_form():
    out = page(
        "/",
        "#subscriptions",
        steps=[
            {"read": "#form"},
            {"read": "#subscriptions"},
            {"read": "#jobs-mini"},
            {"read": "#nav-subs"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#form"]["hidden"] is True
    assert out["reads"]["#jobs-mini"]["hidden"] is True
    assert out["reads"]["#subscriptions"]["hidden"] is False


@needs_node
def test_the_input_page_shows_the_form_and_not_the_subscriptions():
    out = page(
        "/input", steps=[{"read": "#form"}, {"read": "#subscriptions"}, {"read": "#jobs-mini"}]
    )
    assert out["reads"]["#form"]["hidden"] is False
    assert out["reads"]["#jobs-mini"]["hidden"] is False
    assert out["reads"]["#subscriptions"]["hidden"] is True


SUBSCRIBED = {
    "POST /api/subscriptions": {
        "__status": 201,
        "body": {"channel_name": "Blender", "duplicate": False, "other_followers": 0},
    }
}


def subscribe_steps(backfill):
    return probe_steps(
        {"check": "#subscribe", "value": True},
        {"fire": "#subscribe", "type": "change"},
        {"read": "#yt-backfill-row"},
        {"set": "#yt-backfill", "value": backfill},
        {"submit": "#dl-form"},
        {"read": "#result"},
        {"read": "#yt-backfill-error"},
    )


@needs_node
def test_ticking_subscribe_offers_the_older_videos_and_subscribes_after_the_download():
    out = page("/input", answers=SUBSCRIBED, steps=subscribe_steps("5"))
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-backfill-row"]["hidden"] is False
    assert ["POST", "/api/youtube/download"] in out["fetched"]
    assert ["POST", "/api/subscriptions"] in out["fetched"]
    assert 'Subscribed to the channel "Blender".' in out["reads"]["#result"]["text"]


@needs_node
def test_too_many_older_videos_are_refused_before_anything_is_sent():
    out = page("/input", answers=SUBSCRIBED, steps=subscribe_steps("16"))
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/youtube/download"] not in out["fetched"]
    assert out["reads"]["#yt-backfill-error"]["text"] == "A number from 0 to 15."


@needs_node
def test_the_page_scrolls_to_its_anchor_once_the_sign_in_is_known():
    """The browser scrolls to #subscriptions on load, when that part is still hidden (the
    sign-in is not known yet): the script has to do it afterwards (found in the real browser)."""
    out = page("/", "#subscriptions")
    assert out["errors"] == [], out["errors"]
    assert "subscriptions" in out["scrolled"]


@needs_node
def test_a_visitor_is_not_scrolled_anywhere():
    out = page("/input", "#subscriptions", answers=SIGNED_OUT)
    assert out["scrolled"] == []


@needs_node
def test_an_odd_hash_scrolls_nowhere_and_breaks_nothing():
    for hash_ in ("#", "#nope", "#a b", "#" + "x" * 50):
        out = page("/input", hash_)
        assert out["errors"] == [], out["errors"]
        assert out["scrolled"] == []


# --- the whole back catalogue of a podcast (#45) -----------------------------------------------

FEED_URL = "https://podcast.example/feed.xml"
CATALOGUE = {
    "episodes": 312,
    "to_download": 312,
    "skipped": 0,
    "size": 18 * 1024**3,
    "sized": 312,
    "space_ok": True,
}
FEED_ANSWER = {
    "feed_url": FEED_URL,
    "title": "Test Cast",
    "folder": "Test Cast",
    "image": False,
    "subscribed": False,
    "subscription_id": None,
    "episodes": [
        {"key": "k" * 40, "title": "One", "published": "2026-10-01", "size": 1, "media_type": ""}
    ],
    "catalogue": CATALOGUE,
}
STARTED = {
    "started": True,
    "joined": False,
    "backlog": {"id": 7, "folder": "Test Cast", "state": "running", "total": 312, "done": 0},
}


def podcast_feed_steps(*more):
    """Paste a feed address and let the lookup answer."""
    return [
        *open_dialog(FEED_URL),
        {"tick": 1},
        {"read": "#pc-all-note"},
        *more,
    ]


def podcast_page(catalogue=None, steps=(), answers=None):
    feed = {**FEED_ANSWER, "catalogue": {**CATALOGUE, **(catalogue or {})}}
    return page(
        "/",
        steps=podcast_feed_steps(*steps),
        answers={"POST /api/podcasts/probe": feed, **(answers or {})},
    )


@needs_node
def test_the_podcast_form_says_how_many_episodes_and_how_much_space_all_would_take():
    out = podcast_page()
    assert out["errors"] == [], out["errors"]
    assert (
        out["reads"]["#pc-all-note"]["text"]
        == "In the feed: 312 episodes to download, about 18.0 GB."
    )


@needs_node
def test_it_also_says_how_many_are_skipped_and_what_it_does_not_know():
    out = podcast_page({"to_download": 300, "skipped": 12, "size": None, "sized": 0})
    assert out["reads"]["#pc-all-note"]["text"] == (
        "In the feed: 300 episodes to download, size unknown; 12 already there or in the system "
        "and skipped."
    )


@needs_node
def test_when_everything_is_there_it_says_so():
    out = podcast_page({"to_download": 0, "skipped": 312})
    assert out["reads"]["#pc-all-note"]["text"] == (
        "Everything in this feed is already there or in the system."
    )


@needs_node
def test_the_german_note_is_german():
    out = page(
        "/",
        language="de-DE",
        steps=podcast_feed_steps(),
        answers={"POST /api/podcasts/probe": FEED_ANSWER},
    )
    assert out["reads"]["#pc-all-note"]["text"].startswith("Im Feed: 312 Folgen zum Laden")


def submit_all(*extra):
    return [
        {"check": "#pc-all", "value": True},
        {"submit": "#dl-form"},
        {"read": "#pc-all-confirm"},
        {"read": "#result"},
        *extra,
    ]


@needs_node
def test_all_episodes_asks_first_and_only_the_second_press_starts_it():
    out = podcast_page(
        steps=submit_all({"submit": "#dl-form"}, {"read": "#result"}),
        answers={"POST /api/podcasts/backlog": {"__status": 201, "body": STARTED}},
    )
    assert out["errors"] == [], out["errors"]
    confirm = out["reads"]["#pc-all-confirm"]
    assert confirm["hidden"] is False
    assert "312 episodes, about 18.0 GB, newest first" in confirm["text"]
    assert out["fetched"].count(["POST", "/api/podcasts/backlog"]) == 1, "only after the 2nd press"
    assert "Back catalogue started: 312 episodes" in out["reads"]["#result"]["text"]


@needs_node
def test_ticking_the_box_again_takes_the_question_back():
    out = podcast_page(
        steps=[
            {"check": "#pc-all", "value": True},
            {"submit": "#dl-form"},
            {"fire": "#pc-all", "type": "change"},
            {"read": "#pc-all-confirm"},
            {"submit": "#dl-form"},
        ],
    )
    assert out["reads"]["#pc-all-confirm"]["hidden"] is True
    assert ["POST", "/api/podcasts/backlog"] not in out["fetched"], "asked again, not started"


@needs_node
def test_with_too_little_room_it_says_so_and_never_starts():
    out = podcast_page(
        {"space_ok": False},
        steps=submit_all({"submit": "#dl-form"}),
    )
    text = out["reads"]["#pc-all-confirm"]["text"]
    assert "not enough free space" in text
    assert ["POST", "/api/podcasts/backlog"] not in out["fetched"]


@needs_node
def test_nothing_new_in_the_feed_goes_straight_to_the_server_which_says_nothing_to_do():
    out = podcast_page(
        {"to_download": 0, "skipped": 312},
        steps=submit_all(),
        answers={"POST /api/podcasts/backlog": {"started": False, "total": 0, "skipped": 312}},
    )
    assert out["reads"]["#pc-all-confirm"]["hidden"] is True
    assert "Nothing to download" in out["reads"]["#result"]["text"]


@needs_node
def test_a_refusal_for_lack_of_space_is_explained():
    refusal = {"__status": 409, "body": {"detail": "x", "kind": "not_enough_space"}}
    out = page(
        "/",
        steps=podcast_feed_steps(*submit_all({"submit": "#dl-form"}, {"read": "#dl-error"})),
        answers={
            "POST /api/podcasts/probe": {**FEED_ANSWER, "catalogue": None},
            "POST /api/podcasts/backlog": refusal,
        },
    )
    text = out["reads"]["#dl-error"]["text"]
    assert "could not be started" in text
    assert "not enough free space" in text


@needs_node
def test_joining_a_run_that_goes_is_said():
    joined = {**STARTED, "started": False, "joined": True}
    out = podcast_page(
        steps=submit_all({"submit": "#dl-form"}, {"read": "#result"}),
        answers={"POST /api/podcasts/backlog": joined},
    )
    assert "already running; you are part of it" in out["reads"]["#result"]["text"]


@needs_node
def test_all_episodes_works_together_with_subscribing_and_without_one():
    out = podcast_page(
        steps=[
            {"check": "#pc-subscribe", "value": True},
            {"check": "#pc-all", "value": True},
            {"submit": "#dl-form"},
            {"submit": "#dl-form"},
            {"read": "#result"},
        ],
        answers={
            "POST /api/podcasts": {
                "__status": 201,
                "body": {"title": "Test Cast", "duplicate": False},
            },
            "POST /api/podcasts/backlog": {"__status": 201, "body": STARTED},
        },
    )
    assert ["POST", "/api/podcasts"] in out["fetched"]
    assert ["POST", "/api/podcasts/backlog"] in out["fetched"]


@needs_node
def test_all_episodes_alone_is_enough_to_send_the_form():
    out = podcast_page(
        steps=[
            {"check": "#pc-all", "value": True},
            {"submit": "#dl-form"},
            {"read": "#pc-episode-error"},
        ]
    )
    assert out["reads"]["#pc-episode-error"]["text"] == ""


@needs_node
def test_without_any_choice_the_form_still_asks_for_one():
    out = podcast_page(steps=[{"submit": "#dl-form"}, {"read": "#pc-episode-error"}])
    assert (
        out["reads"]["#pc-episode-error"]["text"]
        == "Please choose an episode or subscribe to the podcast."
    )


RUN = {
    "id": 7, "folder": "Test Cast", "state": "running", "total": 312, "done": 40, "failed": 0,
    "waiting": 270, "skipped": 0, "size": None, "paused_reason": None, "created_at": "",
}  # fmt: skip


def dashboard_with(runs, *steps):
    answers = {
        "/api/dashboard": {**ANSWERS["/api/dashboard"], "backlogs": runs},
        "DELETE /api/podcasts/backlog/7": {"ok": True},
    }
    return page("/dashboard", hash_="#jobs", answers=answers, steps=[*steps])


@needs_node
def test_the_dashboard_shows_the_progress_of_a_run():
    out = dashboard_with([RUN], {"read": "#dash-backlog-list"}, {"read": "#dash-backlog-box"})
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#dash-backlog-box"]["hidden"] is False
    text = out["reads"]["#dash-backlog-list"]["text"]
    assert "Back catalogue: 40 of 312" in text
    assert "270 not queued yet" in text
    assert "running" in text


@needs_node
def test_without_runs_the_section_stays_away():
    out = dashboard_with([], {"read": "#dash-backlog-box"})
    assert out["reads"]["#dash-backlog-box"]["hidden"] is True


@needs_node
def test_a_run_with_failures_a_pause_and_a_finish_say_so():
    paused = {**RUN, "state": "paused", "failed": 2, "skipped": 5}
    out = dashboard_with([paused], {"read": "#dash-backlog-list"})
    text = out["reads"]["#dash-backlog-list"]["text"]
    assert "paused: not enough free space, it continues by itself" in text
    assert "2 failed" in text
    assert "5 already there" in text
    done = {**RUN, "state": "done", "done": 312, "waiting": 0}
    out = dashboard_with([done], {"read": "#dash-backlog-list"})
    assert "finished" in out["reads"]["#dash-backlog-list"]["text"]


@needs_node
def test_a_run_can_be_stopped_from_the_dashboard():
    out = dashboard_with(
        [RUN], {"click": "#dash-backlog-list button"}, {"read": "#dash-backlog-list"}
    )
    assert out["errors"] == [], out["errors"]
    assert ["DELETE", "/api/podcasts/backlog/7"] in out["fetched"]


@needs_node
def test_a_finished_run_has_no_stop_button():
    done = {**RUN, "state": "done"}
    out = dashboard_with([done], {"read": "#dash-backlog-list"})
    assert ["DELETE", "/api/podcasts/backlog/7"] not in out["fetched"]
    assert out["errors"] == []


# --- dismissing failed jobs: the dashboard buttons and the input page's red line ---

FAILED_JOB = {
    "id": 7, "type": "youtube", "kind": "youtube", "label": "Blender - Big Buck Bunny",
    "status": "failed", "error": "HTTP 403", "can_retry": True, "dismissed": False,
    "created_at": "", "updated_at": "",
}  # fmt: skip
DONE_JOB = {**FAILED_JOB, "id": 8, "status": "done", "error": None, "can_retry": False}


def dashboard_jobs(recent, dismissed=0, *steps, language="en-US"):
    answers = {
        "/api/dashboard": {**ANSWERS["/api/dashboard"], "dismissed": dismissed},
        "/api/jobs": {"jobs": recent, "counts": {"dismissed": dismissed}},
        "POST /api/jobs/7/dismiss": {"id": 7, "dismissed": True},
        "DELETE /api/jobs/7/dismiss": {"id": 7, "dismissed": False},
        "POST /api/jobs/dismiss-failed": {"dismissed": 1},
    }
    return page("/dashboard", hash_="#jobs", language=language, answers=answers, steps=[*steps])


@needs_node
def test_a_failed_job_can_be_dismissed_from_the_dashboard():
    out = dashboard_jobs([FAILED_JOB], 0, {"click": "#dash-recent-list .dismiss"})
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/jobs/7/dismiss"] in out["fetched"]
    # The list is fetched again afterwards, so the row goes away.
    assert out["fetched"].count(["GET", "/api/jobs?limit=50"]) >= 2


@needs_node
def test_the_dismiss_button_says_ausblenden_in_german_and_names_the_job():
    out = dashboard_jobs([FAILED_JOB], 0, {"read": "#dash-recent-list"}, language="de")
    assert "Ausblenden" in out["reads"]["#dash-recent-list"]["text"]
    out = dashboard_jobs([FAILED_JOB], 0, {"read": "#dash-recent-list"})
    assert "Dismiss" in out["reads"]["#dash-recent-list"]["text"]


@needs_node
def test_a_finished_job_has_no_dismiss_button():
    out = dashboard_jobs([DONE_JOB], 0, {"read": "#dash-recent-list"})
    assert "Dismiss" not in out["reads"]["#dash-recent-list"]["text"]
    out = dashboard_jobs([DONE_JOB], 0, {"read": "#dash-dismiss-all"})
    assert out["reads"]["#dash-dismiss-all"]["hidden"] is True


@needs_node
def test_dismiss_all_failed_shows_only_with_failed_jobs_and_posts():
    out = dashboard_jobs([FAILED_JOB, DONE_JOB], 0, {"read": "#dash-dismiss-all"})
    assert out["reads"]["#dash-dismiss-all"]["hidden"] is False
    assert "Dismiss all failed" in out["reads"]["#dash-dismiss-all"]["text"]
    out = dashboard_jobs([FAILED_JOB], 0, {"click": "#dash-dismiss-all"})
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/jobs/dismiss-failed"] in out["fetched"]


@needs_node
def test_the_show_dismissed_toggle_appears_only_when_there_are_dismissed_jobs():
    out = dashboard_jobs([DONE_JOB], 0, {"read": "#dash-show-dismissed"})
    assert out["reads"]["#dash-show-dismissed"]["hidden"] is True
    out = dashboard_jobs([DONE_JOB], 2, {"read": "#dash-show-dismissed"})
    assert out["reads"]["#dash-show-dismissed"]["hidden"] is False
    assert out["reads"]["#dash-show-dismissed"]["text"] == "Show dismissed (2)"
    out = dashboard_jobs([DONE_JOB], 2, {"read": "#dash-show-dismissed"}, language="de")
    assert out["reads"]["#dash-show-dismissed"]["text"] == "Ausgeblendete anzeigen (2)"


@needs_node
def test_the_show_dismissed_toggle_reveals_the_dismissed_job_and_it_can_be_shown_again():
    shown = {**FAILED_JOB, "dismissed": True}
    out = dashboard_jobs(
        [shown],
        1,
        {"click": "#dash-show-dismissed"},
        {"read": "#dash-recent-list"},
        {"read": "#dash-dismiss-all"},
        {"click": "#dash-recent-list .dismiss"},
    )
    assert out["errors"] == [], out["errors"]
    assert "Show again" in out["reads"]["#dash-recent-list"]["text"]
    assert out["reads"]["#dash-dismiss-all"]["hidden"] is True  # nothing left to dismiss
    assert ["DELETE", "/api/jobs/7/dismiss"] in out["fetched"]


@needs_node
def test_finished_downloads_show_ten_by_default_and_up_to_fifty():
    jobs = [
        {"id": i, "type": "magnet", "kind": "movies", "label": f"Finished {i}",
         "status": "done", "error": None, "can_retry": False, "dismissed": False,
         "created_at": "x", "updated_at": "x"}
        for i in range(1, 16)
    ]  # fmt: skip
    default = dashboard_jobs(jobs, 0, {"read": "#dash-recent-list"}, {"read": "#dash-limit"})
    assert default["errors"] == [], default["errors"]
    assert default["reads"]["#dash-recent-list"]["children"] == 10
    assert default["reads"]["#dash-limit"]["text"] == "Show 50"
    expanded = dashboard_jobs(
        jobs, 0, {"click": "#dash-limit"}, {"read": "#dash-recent-list"}, {"read": "#dash-limit"}
    )
    assert expanded["reads"]["#dash-recent-list"]["children"] == 15
    assert expanded["reads"]["#dash-limit"]["text"] == "Show 10"
    collapsed = dashboard_jobs(
        jobs, 0, {"click": "#dash-limit"}, {"click": "#dash-limit"}, {"read": "#dash-recent-list"}
    )
    assert collapsed["reads"]["#dash-recent-list"]["children"] == 10


@needs_node
def test_a_dismissed_failed_job_does_not_colour_the_input_line_red():
    gone = {"jobs": [], "counts": {"queued": 0, "failed": 0, "dismissed": 1}}
    out = page("/input", answers={"/api/jobs": gone}, steps=[
        {"read": "#jobs-mini"}, {"read": "#jobs-mini-text"},
    ])  # fmt: skip
    assert "failed" not in out["reads"]["#jobs-mini-text"]["text"]
    assert "jobs-mini-has-failed" not in out["reads"]["#jobs-mini"]["cls"]
    still = {"jobs": [], "counts": {"queued": 0, "failed": 1, "dismissed": 0}}
    out = page("/input", answers={"/api/jobs": still}, steps=[
        {"read": "#jobs-mini"}, {"read": "#jobs-mini-text"},
    ])  # fmt: skip
    assert "failed: 1" in out["reads"]["#jobs-mini-text"]["text"]
    assert "jobs-mini-has-failed" in out["reads"]["#jobs-mini"]["cls"]


# --- the resolution right (#65) -----------------------------------------------------------------


def options(max_height=1080, can_choose=True):
    return {
        "max_height": max_height,
        "choices": [0, 2160, 1440, 1080, 720, 480, 360],
        "can_choose": can_choose,
    }


@needs_node
def test_the_download_resolution_dropdown_is_disabled_with_a_note_without_the_right():
    out = page(
        "/",
        answers={"/api/youtube/options": options(720, can_choose=False)},
        steps=[{"read": "#yt-resolution"}, {"read": "#yt-resolution-note"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-resolution"]["value"] == "720"
    assert out["reads"]["#yt-resolution"]["disabled"] is True
    assert out["reads"]["#yt-resolution-note"]["hidden"] is False
    assert "admin decides" in out["reads"]["#yt-resolution-note"]["text"]


@needs_node
def test_the_download_resolution_dropdown_is_usable_with_the_right():
    out = page(
        "/",
        answers={"/api/youtube/options": options(720)},
        steps=[{"read": "#yt-resolution"}, {"read": "#yt-resolution-note"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-resolution"]["disabled"] is False
    assert out["reads"]["#yt-resolution-note"]["hidden"] is True


@needs_node
def test_the_subscription_resolution_field_is_offered_when_subscribing_to_a_channel():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"read": "#yt-sub-resolution-row"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-sub-resolution-row"]["hidden"] is False
    assert "Resolution" in out["reads"]["#yt-sub-resolution-row"]["text"]


@needs_node
def test_a_podcast_subscription_has_no_resolution_field():
    out = page(
        "/",
        steps=[
            *open_dialog(VIDEO),
            {"set": "#yt-target", "value": "podcast"},
            {"fire": "#yt-target", "type": "change"},
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"read": "#yt-sub-resolution-row"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-sub-resolution-row"]["hidden"] is True


@needs_node
def test_without_the_right_the_subscription_resolution_field_is_not_offered():
    out = page(
        "/",
        answers={"/api/youtube/options": options(can_choose=False)},
        steps=[
            *open_dialog(VIDEO),
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"read": "#yt-sub-resolution-row"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-sub-resolution-row"]["hidden"] is True


@needs_node
def test_the_accounts_page_offers_a_resolution_dropdown_and_the_right_checkbox():
    out = page(
        "/accounts",
        answers={
            "/api/accounts": {
                "accounts": [
                    {**ACCOUNT, "default_max_height": None, "can_set_resolution": True},
                    {**USER_ACCOUNT, "default_max_height": 720, "can_set_resolution": False},
                ]
            },
            "/api/youtube/cookies": {"present": False, "updated_at": None, "cookie_count": 0},
        },
        steps=[
            {"read": "#accounts-resolution-1"},
            {"read": "#accounts-can-choose-1"},
            {"read": "#accounts-resolution-2"},
            {"read": "#accounts-can-choose-2"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#accounts-resolution-1"]["value"] == ""
    assert out["reads"]["#accounts-can-choose-1"]["checked"] is True
    assert out["reads"]["#accounts-resolution-2"]["value"] == "720"
    assert out["reads"]["#accounts-can-choose-2"]["checked"] is False


@needs_node
def test_changing_a_users_resolution_on_the_accounts_page_sends_a_patch():
    out = page(
        "/accounts",
        answers={
            "/api/accounts": {
                "accounts": [
                    {**USER_ACCOUNT, "default_max_height": None, "can_set_resolution": True}
                ]
            },
            "/api/youtube/cookies": {"present": False, "updated_at": None, "cookie_count": 0},
            "PATCH /api/accounts/2": {
                "account": {**USER_ACCOUNT, "default_max_height": 720, "can_set_resolution": True}
            },
        },
        steps=[
            {"set": "#accounts-resolution-2", "value": "720"},
            {"fire": "#accounts-resolution-2", "type": "change"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert ["PATCH", "/api/accounts/2"] in out["fetched"]
    assert sent_body(out, "PATCH", "/api/accounts/2") == {"default_max_height": 720}


SUB_WITH_RESOLUTION = {
    "id": 5,
    "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
    "channel_name": "Blender",
    "channel_url": "https://www.youtube.com/channel/UCSMOQeBJ2RAnuFungnQOxLg",
    "enabled": True,
    "backfill": 0,
    "created_at": "2026-10-01T00:00:00.000Z",
    "last_checked": None,
    "last_error": None,
    "target": "video",
    "audio_only": False,
    "max_height": 720,
    "following": True,
    "follower_count": 1,
    "skipped": {"count": 0, "by_reason": {}, "recent": []},
}


DEFAULTS = {
    "max_height": 1080,
    "subscription_poll_minutes": 60,
    "subscription_poll_at": None,
    "podcast_poll_minutes": 240,
    "podcast_poll_at": None,
    "poll_mode": "smart",
    "smart_before_minutes": 10,
    "smart_after_minutes": 60,
    "smart_step_minutes": 5,
    "smart_base_minutes": 360,
    "custom": {
        "max_height": False,
        "subscription_poll_minutes": False,
        "subscription_poll_at": False,
        "podcast_poll_minutes": False,
        "podcast_poll_at": False,
        "poll_mode": False,
        "smart_before_minutes": False,
        "smart_after_minutes": False,
        "smart_step_minutes": False,
        "smart_base_minutes": False,
    },
    "timezone": "Europe/Berlin",
    "limits": {
        "choices": [0, 2160, 1440, 1080, 720, 480, 360],
        "min_minutes": {"channel": 15, "podcast": 30},
        "max_minutes": 1440,
        "modes": ["smart", "fixed"],
        "smart": {
            "smart_before_minutes": {"min": 0, "max": 60},
            "smart_after_minutes": {"min": 5, "max": 240},
            "smart_step_minutes": {"min": 5, "max": 60},
            "smart_base_minutes": {"min": 60, "max": 1440},
        },
    },
}
SUB_WITH_RESOLUTION = {
    **SUB_WITH_RESOLUTION,
    "kind": "channel",
    "poll_minutes": None,
    "poll_at": None,
    "poll_mode": None,
    "smart": {
        "mode": "smart",
        "regular": False,
        "confidence": 0.0,
        "events": 0,
        "slots": [],
        "next_window": None,
    },
}
PODCAST_SUB = {
    "id": 3,
    "kind": "podcast",
    "feed_url": "https://example.org/feed.xml",
    "title": "Cast",
    "enabled": True,
    "backfill": 0,
    "created_at": "2026-10-01T00:00:00.000Z",
    "last_checked": None,
    "last_error": None,
    "poll_minutes": None,
    "poll_at": None,
    "poll_mode": None,
    "smart": {
        "mode": "smart",
        "regular": False,
        "confidence": 0.0,
        "events": 0,
        "slots": [],
        "next_window": None,
    },
    "following": True,
    "follower_count": 1,
}
SETTINGS_ANSWERS = {
    "/api/subscriptions": {"subscriptions": [SUB_WITH_RESOLUTION]},
    "/api/podcasts": {"podcasts": [PODCAST_SUB]},
    "/api/settings/defaults": DEFAULTS,
    "PATCH /api/subscriptions/5": SUB_WITH_RESOLUTION,
    "PATCH /api/podcasts/3": PODCAST_SUB,
}
OPEN_CHANNEL = {"click": "#subs-settings-channel-5"}
OPEN_PODCAST = {"click": "#subs-settings-podcast-3"}


def settings_page(steps, answers=None, **kw):
    out = page("/input", answers={**SETTINGS_ANSWERS, **(answers or {})}, steps=steps, **kw)
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
def test_a_subscription_row_shows_its_resolution_and_checks_and_has_a_settings_button():
    out = settings_page([{"read": "#subs-youtube-list"}, {"read": "#subs-podcast-list"}])
    channel = out["reads"]["#subs-youtube-list"]["text"]
    assert "Resolution: 720p (HD)" in channel
    assert "Checks: smart, still learning: Server default (every 1 h)" in channel
    assert "Settings" in channel, "next to Check now and Remove"
    assert (
        "Checks: smart, still learning: Server default (every 4 h)"
        in out["reads"]["#subs-podcast-list"]["text"]
    )


@needs_node
def test_a_subscription_with_its_own_checks_shows_them():
    own = {**SUB_WITH_RESOLUTION, "poll_minutes": 360, "poll_at": "06:00"}
    paused = {**PODCAST_SUB, "poll_minutes": 0}
    out = settings_page(
        [{"read": "#subs-youtube-list"}, {"read": "#subs-podcast-list"}],
        answers={
            "/api/subscriptions": {"subscriptions": [own]},
            "/api/podcasts": {"podcasts": [paused]},
        },
    )
    assert (
        "Checks: smart, still learning: every 6 h \u00b7 from 06:00"
        in out["reads"]["#subs-youtube-list"]["text"]
    )
    assert "Checks: paused" in out["reads"]["#subs-podcast-list"]["text"]


TWICE_A_WEEK = [{"weekday": 1, "minute": 1020}, {"weekday": 4, "minute": 1020}]


def a_regular_subscription(slots, last_checked=None, **extra):
    """A channel the smart mode knows a regular pattern for (#80)."""
    return {
        **SUB_WITH_RESOLUTION,
        "last_checked": last_checked,
        "poll_mode": "smart",
        "smart": {
            **SUB_WITH_RESOLUTION["smart"],
            "regular": True,
            "confidence": 0.8,
            "events": 12,
            "slots": slots,
        },
        **extra,
    }


def checked_minutes_ago(minutes: int) -> str:
    moment = datetime.now(UTC) - timedelta(minutes=minutes, seconds=30)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


@needs_node
def test_a_regular_channel_shows_when_it_uploads_before_the_last_check():
    sub = a_regular_subscription(TWICE_A_WEEK, last_checked=checked_minutes_ago(25))
    out = settings_page(
        [{"read": "#subs-youtube-list"}],
        answers={"/api/subscriptions": {"subscriptions": [sub]}},
    )
    text = out["reads"]["#subs-youtube-list"]["text"]
    assert re.search(r"Usually uploads Tue and Fri 5 pm, last checked 2[56] min ago", text), text


@needs_node
def test_a_regular_channel_that_was_never_checked_says_so():
    out = settings_page(
        [{"read": "#subs-youtube-list"}],
        answers={"/api/subscriptions": {"subscriptions": [a_regular_subscription(TWICE_A_WEEK)]}},
    )
    assert (
        "Usually uploads Tue and Fri 5 pm, never checked"
        in out["reads"]["#subs-youtube-list"]["text"]
    )


@needs_node
def test_the_upload_statistic_follows_the_page_language_and_fits_several_slots():
    three_days = [
        {"weekday": 0, "minute": 540},
        {"weekday": 2, "minute": 540},
        {"weekday": 4, "minute": 540},
    ]
    sub = a_regular_subscription(three_days, last_checked=checked_minutes_ago(25))
    out = settings_page(
        [{"read": "#subs-youtube-list"}],
        answers={"/api/subscriptions": {"subscriptions": [sub]}},
        language="de-DE",
    )
    text = out["reads"]["#subs-youtube-list"]["text"]
    assert re.search(
        r"L\u00e4dt meist Mo, Mi und Fr 9 Uhr hoch, zuletzt gepr\u00fcft vor 2[56] Min\.", text
    ), text


@needs_node
def test_without_a_regular_pattern_the_row_keeps_the_plain_last_check():
    sub = {**SUB_WITH_RESOLUTION, "last_checked": checked_minutes_ago(25)}
    out = settings_page(
        [{"read": "#subs-youtube-list"}],
        answers={"/api/subscriptions": {"subscriptions": [sub]}},
    )
    text = out["reads"]["#subs-youtube-list"]["text"]
    assert "Usually uploads" not in text
    assert re.search(r"checked 2[56] min ago", text), text


@needs_node
def test_the_inline_resolution_row_is_gone_from_the_list():
    out = page(
        "/",
        answers={**SETTINGS_ANSWERS},
        steps=[{"read": "#subs-resolution-5"}],
    )
    assert any("no element for #subs-resolution-5" in e["message"] for e in out["errors"])


@needs_node
def test_the_settings_window_opens_with_focus_inside_and_the_page_locked():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"read": "#sub-settings"},
            {"read": "#sub-settings-resolution"},
            {"read": "#sub-settings-interval"},
            {"read": "#sub-settings-at-mode"},
            {"read": "#sub-settings-title"},
            {"read": "#sub-settings-tz"},
            {"read": "#sub-settings-rule"},
        ]
    )
    reads = out["reads"]
    opened = reads["#sub-settings"]
    assert opened["open"] is True
    assert opened["active"] == "sub-settings-resolution", "focus moves into the window"
    assert "modal-open" in opened["bodyCls"], "the background does not scroll"
    assert reads["#sub-settings-resolution"]["value"] == "720"
    assert "Server default (1080p)" in reads["#sub-settings-resolution"]["text"]
    assert reads["#sub-settings-interval"]["value"] == "", "following the server default"
    assert "Server default (every 1 h)" in reads["#sub-settings-interval"]["text"]
    assert "Paused (never checked automatically)" in reads["#sub-settings-interval"]["text"]
    assert "Server default (no start time)" in reads["#sub-settings-at-mode"]["text"]
    assert reads["#sub-settings-title"]["text"] == "Settings: Blender"
    assert (
        reads["#sub-settings-tz"]["text"] == "Times are in the server's time zone: Europe/Berlin."
    )
    assert "every 5 h from 06:00" in reads["#sub-settings-rule"]["text"]


@needs_node
@pytest.mark.parametrize("chosen", ["fixed", "smart"])
def test_saving_sends_the_chosen_check_mode(chosen):
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-mode", "value": chosen},
            {"click": "#sub-settings-save"},
        ]
    )
    body = sent_body(out, "PATCH", "/api/subscriptions/5")
    assert body["poll_mode"] == chosen


@needs_node
def test_a_fixed_subscription_shows_its_mode_in_the_window_and_the_plain_row():
    fixed = {
        **SUB_WITH_RESOLUTION,
        "poll_mode": "fixed",
        "poll_minutes": 360,
        "poll_at": "06:00",
        "smart": {**SUB_WITH_RESOLUTION["smart"], "mode": "fixed"},
    }
    out = settings_page(
        [{"read": "#subs-youtube-list"}, OPEN_CHANNEL, {"read": "#sub-settings-mode"}],
        answers={"/api/subscriptions": {"subscriptions": [fixed]}},
    )
    assert "Checks: every 6 h · from 06:00" in out["reads"]["#subs-youtube-list"]["text"]
    assert "smart" not in out["reads"]["#subs-youtube-list"]["text"].lower()
    assert out["reads"]["#sub-settings-mode"]["value"] == "fixed"


@needs_node
@pytest.mark.parametrize(
    ("smart", "expected"),
    [
        (
            {},
            "Not enough regular uploads yet to learn a pattern: it is checked by the interval.",
        ),
        (
            {"regular": True, "slots": TWICE_A_WEEK},
            "Usually uploads Tue and Fri 5 pm.",
        ),
        (
            {
                "regular": True,
                "slots": TWICE_A_WEEK,
                "next_window": {
                    "start": "2026-11-10T15:50:00Z",
                    "expected": "2026-11-10T16:00:00Z",
                    "active": False,
                },
            },
            "Usually uploads Tue and Fri 5 pm. Next intensive check: Tue 4:50 pm.",
        ),
        (
            {
                "regular": True,
                "slots": TWICE_A_WEEK,
                "next_window": {
                    "start": "2026-11-10T15:50:00Z",
                    "expected": "2026-11-10T16:00:00Z",
                    "active": True,
                },
            },
            "Usually uploads Tue and Fri 5 pm. Intensive checking is on now.",
        ),
        (
            {
                "mode": "fixed",
                "regular": True,
                "slots": TWICE_A_WEEK,
                "next_window": {
                    "start": "2026-11-10T15:50:00Z",
                    "expected": "2026-11-10T16:00:00Z",
                    "active": True,
                },
            },
            "Usually uploads Tue and Fri 5 pm.",
            # fixed mode never runs an intensive check, so it is not announced
        ),
    ],
)
def test_the_settings_window_says_what_smart_learned(smart, expected):
    sub = {
        **SUB_WITH_RESOLUTION,
        "poll_mode": "smart",
        "smart": {**SUB_WITH_RESOLUTION["smart"], **smart},
    }
    out = settings_page(
        [OPEN_CHANNEL, {"read": "#sub-settings-learned"}],
        answers={"/api/subscriptions": {"subscriptions": [sub]}},
    )
    assert out["reads"]["#sub-settings-learned"]["text"] == expected


@needs_node
@pytest.mark.parametrize("closer", ["close-button", "cancel", "escape", "backdrop"])
def test_the_settings_window_closes_and_the_focus_goes_back_to_its_button(closer):
    close = {
        "close-button": {"click": "#sub-settings-close"},
        "cancel": {"click": "#sub-settings-cancel"},
        "escape": {"close": "#sub-settings"},  # Esc: the browser closes it, then sends "close"
        "backdrop": {"click": "#sub-settings"},
    }[closer]
    out = settings_page([OPEN_CHANNEL, close, {"read": "#sub-settings"}])
    closed = out["reads"]["#sub-settings"]
    assert closed["open"] is False
    assert closed["active"] == "subs-settings-channel-5", "focus returns to the button"
    assert "modal-open" not in closed["bodyCls"], "the page scrolls again"
    assert not [call for call in out["fetched"] if call[0] == "PATCH"], "nothing was saved"


@needs_node
def test_a_late_close_event_of_the_previous_closing_does_not_undo_the_next_open():
    """Browsers send "close" after the dialog is closed, as a task of its own: it can arrive when
    the window was already opened again (an automated browser clicks that fast)."""
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"click": "#sub-settings-close"},
            OPEN_CHANNEL,
            {"fire": "#sub-settings", "type": "close"},  # the late event of the first closing
            {"read": "#sub-settings"},
            {"set": "#sub-settings-interval", "value": "custom"},
            {"fire": "#sub-settings-interval", "type": "change"},
            {"read": "#sub-settings-minutes"},
        ]
    )
    opened = out["reads"]["#sub-settings"]
    assert opened["open"] is True
    assert "modal-open" in opened["bodyCls"], "the page behind stays locked"
    assert out["reads"]["#sub-settings-minutes"]["hidden"] is False, "the minutes field shows"


@needs_node
def test_a_second_click_while_the_window_opens_does_not_rebuild_it():
    out = settings_page(
        [
            OPEN_CHANNEL,
            OPEN_CHANNEL,  # a double click: the second one must not start another opening
            {"set": "#sub-settings-interval", "value": "custom"},
            {"fire": "#sub-settings-interval", "type": "change"},
            {"read": "#sub-settings-minutes"},
        ]
    )
    defaults_asked = [call for call in out["fetched"] if call == ["GET", "/api/settings/defaults"]]
    assert len(defaults_asked) <= 2, "once for the list refresh, once for the opening"
    assert out["reads"]["#sub-settings-minutes"]["hidden"] is False


@needs_node
def test_the_input_event_also_shows_the_minutes_field():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-interval", "value": "custom"},
            {"fire": "#sub-settings-interval", "type": "input"},
            {"read": "#sub-settings-minutes"},
        ]
    )
    assert out["reads"]["#sub-settings-minutes"]["hidden"] is False


@needs_node
def test_saving_server_defaults_and_none_send_null_and_empty():
    own = {**SUB_WITH_RESOLUTION, "poll_minutes": 0, "poll_at": "06:00"}
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"read": "#sub-settings-interval"},
            {"read": "#sub-settings-at-mode"},
            {"set": "#sub-settings-resolution", "value": ""},
            {"set": "#sub-settings-interval", "value": ""},
            {"set": "#sub-settings-at-mode", "value": ""},
            {"click": "#sub-settings-save"},
        ],
        answers={"/api/subscriptions": {"subscriptions": [own]}},
    )
    assert out["reads"]["#sub-settings-interval"]["value"] == "0", "paused shows as paused"
    assert out["reads"]["#sub-settings-at-mode"]["value"] == "time"
    assert sent_body(out, "PATCH", "/api/subscriptions/5") == {
        "poll_minutes": None,
        "poll_at": None,
        "poll_mode": None,
        "max_height": None,
        "sponsorblock": None,  # follows the server default (#152)
    }
    none = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-at-mode", "value": "none"},
            {"set": "#sub-settings-interval", "value": "0"},
            {"click": "#sub-settings-save"},
        ]
    )
    body = sent_body(none, "PATCH", "/api/subscriptions/5")
    assert (body["poll_minutes"], body["poll_at"]) == (0, ""), "'' = explicitly no start time"


@needs_node
def test_a_failed_save_is_shown_inside_the_window_which_stays_open():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-interval", "value": "60"},
            {"click": "#sub-settings-save"},
            {"read": "#sub-settings"},
            {"read": "#sub-settings-error"},
            {"read": "#sub-settings-save"},
        ],
        answers={"PATCH /api/subscriptions/5": {"__status": 403, "body": {"detail": "no way"}}},
    )
    assert out["reads"]["#sub-settings"]["open"] is True
    assert out["reads"]["#sub-settings-error"]["text"] == "The settings could not be saved. no way"
    assert out["reads"]["#sub-settings-save"]["disabled"] is False, "it can be tried again"


@needs_node
def test_a_custom_interval_is_checked_before_it_is_sent():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-interval", "value": "custom"},
            {"fire": "#sub-settings-interval", "type": "change"},
            {"read": "#sub-settings-minutes"},
            {"set": "#sub-settings-minutes", "value": "10"},
            {"click": "#sub-settings-save"},
            {"read": "#sub-settings-error"},
            {"set": "#sub-settings-minutes", "value": "20"},
            {"click": "#sub-settings-save"},
        ]
    )
    assert out["reads"]["#sub-settings-minutes"]["hidden"] is False
    assert out["reads"]["#sub-settings-error"]["text"] == "Enter whole minutes from 15 to 1440."
    assert [b for b in sent_bodies(out, "PATCH", "/api/subscriptions/5")] == [
        {
            "poll_minutes": 20,
            "poll_at": None,
            "poll_mode": None,
            "max_height": 720,
            "sponsorblock": None,
        }
    ], "only the valid one was sent"


@needs_node
def test_a_start_time_must_be_filled_in():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"set": "#sub-settings-at-mode", "value": "time"},
            {"fire": "#sub-settings-at-mode", "type": "change"},
            {"click": "#sub-settings-save"},
            {"read": "#sub-settings-error"},
        ]
    )
    assert out["reads"]["#sub-settings-error"]["text"] == "Enter a time of day (hh:mm)."
    assert not [call for call in out["fetched"] if call[0] == "PATCH"]


@needs_node
def test_a_podcast_has_the_interval_only_and_a_longer_minimum():
    out = settings_page(
        [
            OPEN_PODCAST,
            {"read": "#sub-settings-resolution-row"},
            {"read": "#sub-settings-interval"},
            {"set": "#sub-settings-interval", "value": "custom"},
            {"fire": "#sub-settings-interval", "type": "change"},
            {"set": "#sub-settings-minutes", "value": "20"},
            {"click": "#sub-settings-save"},
            {"read": "#sub-settings-error"},
            {"set": "#sub-settings-minutes", "value": "45"},
            {"click": "#sub-settings-save"},
        ]
    )
    assert out["reads"]["#sub-settings-resolution-row"]["hidden"] is True
    interval = out["reads"]["#sub-settings-interval"]["text"]
    assert "every 30 min" in interval
    assert "every 15 min" not in interval, "podcasts start at 30"
    assert out["reads"]["#sub-settings-error"]["text"] == "Enter whole minutes from 30 to 1440."
    assert sent_bodies(out, "PATCH", "/api/podcasts/3") == [
        {"poll_minutes": 45, "poll_at": None, "poll_mode": None}
    ]


@needs_node
def test_without_the_right_the_settings_are_shown_read_only():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"read": "#sub-settings-readonly"},
            {"read": "#sub-settings-save"},
            {"read": "#sub-settings-mode"},
            {"read": "#sub-settings-interval"},
            {"read": "#sub-settings-resolution"},
            {"click": "#sub-settings-save"},
        ],
        answers={"/api/auth/me": {"account": {**USER_ACCOUNT, "can_set_resolution": False}}},
    )
    assert out["reads"]["#sub-settings-readonly"]["hidden"] is False
    assert out["reads"]["#sub-settings-save"]["hidden"] is True
    assert out["reads"]["#sub-settings-mode"]["disabled"] is True
    assert out["reads"]["#sub-settings-interval"]["disabled"] is True
    assert out["reads"]["#sub-settings-resolution"]["disabled"] is True
    assert not [call for call in out["fetched"] if call[0] == "PATCH"]


@needs_node
def test_the_settings_window_switches_language_while_it_is_open():
    out = settings_page(
        [
            OPEN_CHANNEL,
            {"click": "#lang"},
            {"read": "#sub-settings-title"},
            {"read": "#sub-settings-interval"},
        ],
        language="en-US",
    )
    assert out["reads"]["#sub-settings-title"]["text"] == "Einstellungen: Blender"
    assert "Server-Standard (alle 1 Std.)" in out["reads"]["#sub-settings-interval"]["text"]


@needs_node
def test_the_admin_defaults_panel_shows_the_values_and_saves_them():
    custom = {**DEFAULTS, "max_height": 720, "subscription_poll_minutes": 120, "subscription_poll_at": "06:00",
              "podcast_poll_minutes": 0,
              "custom": {**DEFAULTS["custom"], "max_height": True, "subscription_poll_minutes": True,
                         "subscription_poll_at": True, "podcast_poll_minutes": True}}  # fmt: skip
    out = settings_page(
        [
            {"read": "#sd-resolution"},
            {"read": "#sd-channel-mode"},
            {"read": "#sd-channel-interval"},
            {"read": "#sd-channel-at"},
            {"read": "#sd-podcast-interval"},
            {"read": "#sd-smart_before_minutes"},
            {"read": "#sd-smart_after_minutes"},
            {"read": "#sd-smart_step_minutes"},
            {"read": "#sd-smart_base_minutes"},
            {"read": "#sd-tz"},
            {"set": "#sd-resolution", "value": "480"},
            {"set": "#sd-channel-interval", "value": "60"},
            {"set": "#sd-channel-at-mode", "value": "none"},
            {"set": "#sd-podcast-interval", "value": ""},
            {"click": "#sd-save"},
            {"read": "#sd-result"},
        ],
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "/api/settings/defaults": custom,
            "PATCH /api/settings/defaults": {**custom, "max_height": 480},
        },
    )
    reads = out["reads"]
    assert reads["#sd-resolution"]["value"] == "720", "read before the edits: the saved value"
    assert reads["#sd-channel-mode"]["value"] == "smart"
    assert reads["#sd-channel-interval"]["value"] == "120"
    assert reads["#sd-channel-at"]["value"] == "06:00"
    assert reads["#sd-podcast-interval"]["value"] == "0"
    assert reads["#sd-smart_before_minutes"]["value"] == "10"
    assert reads["#sd-smart_after_minutes"]["value"] == "60"
    assert reads["#sd-smart_step_minutes"]["value"] == "5"
    assert reads["#sd-smart_base_minutes"]["value"] == "360"
    assert sent_body(out, "PATCH", "/api/settings/defaults") == {
        "max_height": 480,
        "sponsorblock": None,  # the factory setting (#152)
        "subscription_poll_minutes": 60,
        "subscription_poll_at": None,
        "podcast_poll_minutes": None,
        "podcast_poll_at": None,
    }
    assert reads["#sd-result"]["text"] == "The server defaults were saved."
    assert reads["#sd-tz"]["text"] == "Times are in the server's time zone: Europe/Berlin."


@needs_node
def test_the_admin_defaults_panel_starts_from_the_saved_values_and_none_means_initial():
    custom = {**DEFAULTS, "subscription_poll_minutes": 120, "subscription_poll_at": "06:00",
              "custom": {**DEFAULTS["custom"], "subscription_poll_minutes": True, "subscription_poll_at": True}}  # fmt: skip
    out = settings_page(
        [
            {"read": "#sd-resolution"},
            {"read": "#sd-channel-interval"},
            {"read": "#sd-channel-at-mode"},
            {"read": "#sd-channel-at"},
            {"read": "#sd-podcast-interval"},
        ],
        answers={"/api/accounts": {"accounts": [ACCOUNT]}, "/api/settings/defaults": custom},
    )
    reads = out["reads"]
    assert reads["#sd-resolution"]["value"] == "", "nothing saved: the initial .env value"
    assert reads["#sd-channel-interval"]["value"] == "120"
    assert reads["#sd-channel-at-mode"]["value"] == "time"
    assert reads["#sd-channel-at"]["value"] == "06:00"
    assert reads["#sd-podcast-interval"]["value"] == ""
    assert "Initial setting (.env)" in reads["#sd-podcast-interval"]["text"]


@needs_node
def test_a_failed_save_of_the_defaults_is_shown():
    out = settings_page(
        [{"set": "#sd-resolution", "value": "480"}, {"click": "#sd-save"}, {"read": "#sd-result"}],
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "PATCH /api/settings/defaults": {"__status": 400, "body": {"detail": "bad value"}},
        },
    )
    assert out["reads"]["#sd-result"]["text"] == "The server defaults could not be saved. bad value"
    assert "bad" in out["reads"]["#sd-result"]["cls"]


@needs_node
def test_the_smart_panel_stays_hidden_until_the_defaults_arrive():
    held = page(
        "/settings",
        "#experimental",
        answers={**SETTINGS_ANSWERS, "/api/settings/defaults": {"__hold": True}},
        steps=[{"read": "#smart-settings"}],
    )
    assert held["errors"] == [], held["errors"]
    assert held["reads"]["#smart-settings"]["hidden"] is True

    loaded = page(
        "/settings",
        "#experimental",
        answers=SETTINGS_ANSWERS,
        steps=[{"tick": 1}, {"read": "#smart-settings"}, {"read": "#sd-smart_before_minutes"}],
    )
    assert loaded["errors"] == [], loaded["errors"]
    assert loaded["reads"]["#smart-settings"]["hidden"] is False
    assert loaded["reads"]["#sd-smart_before_minutes"]["value"] == "10"


@needs_node
@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("smart_before_minutes", "61", "0 to 60"),
        ("smart_before_minutes", "-1", "0 to 60"),
        ("smart_after_minutes", "4", "5 to 240"),
        ("smart_step_minutes", "0", "5 to 60"),
        ("smart_step_minutes", "lots", "5 to 60"),
        ("smart_base_minutes", "1441", "60 to 1440"),
    ],
)
def test_a_bad_smart_number_is_refused_before_anything_is_sent(field, value, message):
    out = settings_page(
        [
            {"set": "#sd-" + field, "value": value},
            {"submit": "#sd-smart-form"},
            {"read": "#sd-smart-result"},
        ],
        answers={"/api/accounts": {"accounts": [ACCOUNT]}},
    )
    assert message in out["reads"]["#sd-smart-result"]["text"]
    assert not [call for call in out["fetched"] if call[0] == "PATCH"]


@needs_node
def test_the_defaults_panel_is_for_admins_only():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<section id="server-defaults"[^>]*data-admin-only', html), "hidden for users"
    out = page(
        "/",
        answers={**SETTINGS_ANSWERS, "/api/auth/me": {"account": USER_ACCOUNT}},
        steps=[{"read": "#sd-channel-interval"}],
    )
    assert any("no element for #sd-channel-interval" in e["message"] for e in out["errors"]), (
        "a user's page does not even build the controls"
    )


@needs_node
def test_the_own_default_resolution_is_offered_only_with_the_right():
    without = page(
        "/",
        answers={
            "/api/auth/me": {
                "account": {**USER_ACCOUNT, "can_set_resolution": False, "default_max_height": 720}
            }
        },
        steps=[{"read": "#account-resolution-row"}, {"read": "#account-resolution"}],
    )
    assert without["errors"] == [], without["errors"]
    assert without["reads"]["#account-resolution-row"]["hidden"] is True

    with_right = page(
        "/",
        answers={
            "/api/auth/me": {
                "account": {**USER_ACCOUNT, "can_set_resolution": True, "default_max_height": 720}
            }
        },
        steps=[
            {"click": "#account-open"},
            {"read": "#account-resolution-row"},
            {"read": "#account-resolution"},
        ],
    )
    assert with_right["errors"] == [], with_right["errors"]
    assert with_right["reads"]["#account-resolution-row"]["hidden"] is False
    assert with_right["reads"]["#account-resolution"]["value"] == "720"


@needs_node
def test_changing_the_own_default_resolution_sends_a_patch():
    out = page(
        "/",
        answers={
            "/api/auth/me": {
                "account": {
                    **USER_ACCOUNT,
                    "can_set_resolution": True,
                    "default_max_height": None,
                }
            },
            "PATCH /api/me/settings": {
                "account": {
                    **USER_ACCOUNT,
                    "can_set_resolution": True,
                    "default_max_height": 720,
                }
            },
        },
        steps=[
            {"click": "#account-open"},
            {"set": "#account-resolution", "value": "720"},
            {"fire": "#account-resolution", "type": "change"},
            {"read": "#account-result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert ["PATCH", "/api/me/settings"] in out["fetched"]
    assert out["reads"]["#account-result"]["text"] == "The default resolution was saved."


@needs_node
def test_the_subscription_resolution_is_sent_with_the_subscription():
    out = page(
        "/",
        answers=SUBSCRIBED,
        steps=probe_steps(
            {"check": "#subscribe", "value": True},
            {"fire": "#subscribe", "type": "change"},
            {"set": "#yt-sub-resolution", "value": "720"},
            {"submit": "#dl-form"},
        ),
    )
    assert out["errors"] == [], out["errors"]
    assert sent_body(out, "POST", "/api/subscriptions")["max_height"] == 720


@needs_node
def test_a_deep_link_expands_the_navigation_group():
    out = page(
        "/dashboard",
        "#jobs",
        steps=[
            {"read": "#nav-dashboard-toggle"},
            {"read": "#nav-dashboard-sub"},
            {"read": "#dash-tab-jobs"},
            {"read": "#nav-dashboard"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#nav-dashboard-toggle"]["attrs"]["aria-expanded"] == "true"
    assert out["reads"]["#nav-dashboard-sub"]["hidden"] is False
    assert out["reads"]["#dash-tab-jobs"]["attrs"]["aria-current"] == "page"
    assert "nav-group-current" in out["reads"]["#nav-dashboard"]["cls"]

    settings = page(
        "/settings",
        "#experimental",
        steps=[
            {"read": "#nav-settings-toggle"},
            {"read": "#nav-settings-sub"},
            {"read": "#settings-tab-experimental"},
        ],
    )
    assert settings["errors"] == [], settings["errors"]
    assert settings["reads"]["#nav-settings-toggle"]["attrs"]["aria-expanded"] == "true"
    assert settings["reads"]["#nav-settings-sub"]["hidden"] is False
    assert settings["reads"]["#settings-tab-experimental"]["attrs"]["aria-current"] == "page"


@needs_node
def test_a_chevron_toggles_only_its_group_and_the_label_expands_it():
    closed = page(
        "/input", steps=[{"read": "#nav-dashboard-sub"}, {"read": "#nav-dashboard-toggle"}]
    )
    assert closed["reads"]["#nav-dashboard-sub"]["hidden"] is True
    assert closed["reads"]["#nav-dashboard-toggle"]["attrs"]["aria-expanded"] == "false"

    opened = page(
        "/",
        steps=[
            {"click": "#nav-dashboard-toggle"},
            {"read": "#nav-dashboard-sub"},
            {"read": "#nav-dashboard-toggle"},
            {"read": "#nav-settings-sub"},
        ],
    )
    assert opened["errors"] == [], opened["errors"]
    assert opened["reads"]["#nav-dashboard-sub"]["hidden"] is False
    assert opened["reads"]["#nav-dashboard-toggle"]["attrs"]["aria-expanded"] == "true"
    assert opened["reads"]["#nav-settings-sub"]["hidden"] is True, "only this group opened"

    label = page(
        "/dashboard",
        steps=[
            {"click": "#nav-dashboard-toggle"},
            {"click": "#nav-dashboard"},
            {"read": "#nav-dashboard-sub"},
        ],
    )
    assert label["errors"] == [], label["errors"]
    assert label["reads"]["#nav-dashboard-sub"]["hidden"] is False


@needs_node
def test_the_phone_menu_opens_and_closes_after_a_choice():
    opened = page(
        "/",
        steps=[{"click": "#menu-open"}, {"read": "#topnav"}, {"read": "#menu-open"}],
    )
    assert opened["errors"] == [], opened["errors"]
    assert "open" in opened["reads"]["#topnav"]["cls"].split()
    assert opened["reads"]["#menu-open"]["attrs"]["aria-expanded"] == "true"

    chosen = page(
        "/",
        steps=[
            {"click": "#menu-open"},
            {"click": "#nav-settings"},
            {"read": "#topnav"},
            {"read": "#menu-open"},
        ],
    )
    assert chosen["errors"] == [], chosen["errors"]
    assert "open" not in chosen["reads"]["#topnav"]["cls"].split()
    assert chosen["reads"]["#menu-open"]["attrs"]["aria-expanded"] == "false"


# --- the notification settings (admin, #153) --------------------------------------------------

NOTIFY = {
    "configured": True,
    "host": "ntfy",
    "events": "both",
    "choices": ["both", "done", "failed", "off"],
    "language": "de",
}


@needs_node
def test_the_notifications_tab_without_a_server_says_how_to_set_it_up_and_disables_the_controls():
    out = page(
        "/settings",
        "#notifications",
        answers={"/api/settings/notifications": {**NOTIFY, "configured": False, "host": None}},
        steps=[{"read": "#notify-server"}, {"read": "#notify-events"}, {"read": "#notify-test"}],
    )
    assert out["errors"] == [], out["errors"]
    assert "NOTIFY_URL is empty" in out["reads"]["#notify-server"]["text"]
    assert "docs/ntfy.md" in out["reads"]["#notify-server"]["text"]
    assert out["reads"]["#notify-events"]["disabled"] is True
    assert out["reads"]["#notify-test"]["disabled"] is True


@needs_node
def test_the_notifications_tab_names_the_server_and_offers_the_four_choices():
    out = page(
        "/settings",
        "#notifications",
        answers={"/api/settings/notifications": NOTIFY},
        steps=[{"read": "#notify-server"}, {"read": "#notify-events"}, {"read": "#notify-test"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#notify-server"]["text"] == "Notification server: ntfy"
    choices = out["reads"]["#notify-events"]["text"]
    for text in ("When finished and on errors", "Only when finished", "Only on errors", "Off"):
        assert text in choices
    assert out["reads"]["#notify-events"]["disabled"] is False
    assert out["reads"]["#notify-test"]["disabled"] is False


@needs_node
def test_the_notifications_tab_is_in_german_too():
    out = page(
        "/settings",
        "#notifications",
        language="de-DE",
        answers={"/api/settings/notifications": NOTIFY},
        steps=[{"read": "#notify-server"}, {"read": "#notify-events"}, {"read": "#notify-test"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#notify-server"]["text"] == "Mitteilungs-Server: ntfy"
    assert "Bei fertig und bei Fehler" in out["reads"]["#notify-events"]["text"]
    assert out["reads"]["#notify-test"]["text"] == "Test-Mitteilung senden"


@needs_node
def test_choosing_what_to_be_told_about_is_saved_at_once():
    out = page(
        "/settings",
        "#notifications",
        answers={
            "/api/settings/notifications": NOTIFY,
            "PATCH /api/settings/notifications": {**NOTIFY, "events": "failed"},
        },
        steps=[
            {"set": "#notify-events", "value": "failed"},
            {"fire": "#notify-events", "type": "change"},
            {"tick": 1},
            {"read": "#notify-result"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert sent_body(out, "PATCH", "/api/settings/notifications") == {"events": "failed"}
    assert out["reads"]["#notify-result"]["text"] == "Saved."


@needs_node
def test_a_refused_choice_is_reported_and_the_old_one_stays():
    out = page(
        "/settings",
        "#notifications",
        answers={
            "/api/settings/notifications": NOTIFY,
            "PATCH /api/settings/notifications": {"__status": 400, "body": {"detail": "no"}},
        },
        steps=[
            {"set": "#notify-events", "value": "off"},
            {"fire": "#notify-events", "type": "change"},
            {"tick": 1},
            {"read": "#notify-result"},
            {"read": "#notify-events"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#notify-result"]["text"] == "The setting could not be saved."
    assert out["reads"]["#notify-result"]["cls"].endswith("bad")


@needs_node
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"__status": 200, "body": {"ok": True}}, "The test message was sent."),
        (
            {
                "__status": 502,
                "body": {"detail": "the notification server did not take it (HTTP 403)"},
            },
            "The server did not accept the test message (the notification server did not take it (HTTP 403)).",
        ),
        ({"__status": 429, "body": {"detail": "wait"}}, "One moment please, then try again."),
    ],
)
def test_the_test_button_posts_and_shows_what_the_server_said(answer, expected):
    out = page(
        "/settings",
        "#notifications",
        answers={
            "/api/settings/notifications": NOTIFY,
            "POST /api/settings/notifications/test": answer,
        },
        steps=[{"click": "#notify-test"}, {"tick": 1}, {"read": "#notify-result"}],
    )
    assert out["errors"] == [], out["errors"]
    assert ["POST", "/api/settings/notifications/test"] in out["fetched"]
    assert out["reads"]["#notify-result"]["text"].startswith(expected.split(" (")[0])
    assert out["reads"]["#notify-result"]["text"].replace("  ", " ").startswith(expected[:30])


@needs_node
def test_a_user_who_is_no_admin_never_asks_for_the_notification_settings():
    out = page(
        "/settings",
        "#notifications",
        answers={"/api/auth/me": {"account": USER_ACCOUNT}},
        steps=[{"read": "#settings-notifications"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#settings-notifications"]["hidden"] is True
    assert ["GET", "/api/settings/notifications"] not in out["fetched"]
