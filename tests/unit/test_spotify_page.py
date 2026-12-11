"""The Spotify playlist dialog (issue #162) in the node DOM: a Spotify link on the input page opens
its own dialog, which reads the playlist, matches the tracks to videos and queues what was found.
The server's side is tested in test_spotify_api.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, sent_bodies
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit

ID = "37i9dQZF1DXcBWIGoYBM5M"
LINK = f"https://open.spotify.com/playlist/{ID}"
A, B, C = "a" * 22, "b" * 22, "c" * 22

PLAYLIST = {
    "playlist": ID,
    "name": "Road trip",
    "owner": "Some Person",
    "limit": 100,
    "paced_from": 50,
    "total": None,
    "truncated": False,
    "tracks": [
        {
            "id": A,
            "title": "Get Lucky",
            "artists": ["Daft Punk", "Pharrell Williams"],
            "duration": 369,
        },
        {"id": B, "title": "Halo", "artists": ["Beyoncé"], "duration": 261},
        {"id": C, "title": "An Unknown Song", "artists": ["Nobody"], "duration": 200},
    ],
}
MATCHES = {
    "matches": [
        {
            "track_id": A,
            "album": "Random Access Memories",
            "error": "",
            "video": {
                "id": "luckyTopic1",
                "title": "Get Lucky",
                "channel": "Daft Punk - Topic",
                "duration": 369,
            },
        },
        {
            "track_id": B,
            "album": "",
            "error": "",
            "video": {
                "id": "haloOfficia",
                "title": "Beyoncé - Halo",
                "channel": "Beyoncé",
                "duration": 262,
            },
        },
        {"track_id": C, "album": "", "error": "", "video": None},
    ]
}
QUEUED = {"__status": 201, "body": {"queued": 2, "duplicates": 0, "playlist": "Road trip"}}


def run(steps, answers=None, language="en-US", link=LINK):
    out = page(
        "/",
        language=language,
        answers={
            "POST /api/spotify/playlist": PLAYLIST,
            "POST /api/spotify/match": MATCHES,
            "POST /api/spotify/import": QUEUED,
            **(answers or {}),
        },
        steps=[{"set": "#link", "value": link}, {"submit": "#form"}, *steps],
    )
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (LINK, {"kind": "spotify"}),
        (f"{LINK}?si=abc", {"kind": "spotify"}),
        (f"https://open.spotify.com/intl-de/playlist/{ID}", {"kind": "spotify"}),
        (f"https://open.spotify.com/embed/playlist/{ID}", {"kind": "spotify"}),
        (
            f"https://open.spotify.com/album/{ID}",
            {"kind": "invalid", "reason": "err.spotify_other"},
        ),
        (
            f"https://open.spotify.com/track/{ID}",
            {"kind": "invalid", "reason": "err.spotify_other"},
        ),
        (
            f"http://open.spotify.com/playlist/{ID}",
            {"kind": "invalid", "reason": "err.spotify_other"},
        ),
        (
            "https://open.spotify.com/playlist/short",
            {"kind": "invalid", "reason": "err.spotify_other"},
        ),
        ("https://spotify.com/", {"kind": "invalid", "reason": "err.spotify_other"}),
        (f"https://open.spotify.com.evil.example/playlist/{ID}", {"kind": "feed"}),
        (f"https://evil.example/open.spotify.com/playlist/{ID}", {"kind": "feed"}),
    ],
)
def test_only_a_public_playlist_link_is_a_spotify_link(link, expected):
    assert run_node(f"L.classifyInput({link!r})") == expected


@needs_node
def test_the_link_opens_the_dialog_reads_the_playlist_and_matches_the_tracks():
    out = run(
        [
            {"read": "#sp-dialog"},
            {"read": "#sp-title"},
            {"read": "#sp-playlist"},
            {"read": "#sp-tracks"},
            {"read": "#sp-status"},
            {"read": "#sp-submit"},
        ]
    )
    reads = out["reads"]
    assert reads["#sp-dialog"]["open"] is True
    assert reads["#sp-title"]["text"] == "Load a Spotify playlist as music"
    assert reads["#sp-playlist"]["text"] == "Road trip · Some Person · 3 tracks"
    tracks = reads["#sp-tracks"]["text"]
    assert "Daft Punk, Pharrell Williams \u2013 Get Lucky" in tracks
    assert "Get Lucky (Daft Punk - Topic, 6:09) · Random Access Memories" in tracks
    assert "Beyoncé - Halo (Beyoncé, 4:22)" in tracks
    assert "not found" in tracks
    assert reads["#sp-status"]["text"] == "2 of 3 tracks found, 1 not found."
    assert reads["#sp-submit"]["text"] == "Download the found tracks"
    assert reads["#sp-submit"]["disabled"] is False
    assert sent_bodies(out, "POST", "/api/spotify/playlist") == [{"link": LINK}]
    assert sent_bodies(out, "POST", "/api/spotify/match") == [{"playlist": ID, "tracks": [A, B, C]}]
    assert sent_bodies(out, "POST", "/api/spotify/import") == []  # looking queues nothing


@needs_node
def test_download_queues_what_was_found_and_says_so():
    out = run([{"submit": "#sp-form"}, {"read": "#sp-dialog"}])
    assert sent_bodies(out, "POST", "/api/spotify/import") == [{"playlist": ID}]
    assert out["reads"]["#sp-dialog"]["open"] is False


@needs_node
def test_the_dialog_and_its_texts_are_german_in_german():
    out = run(
        [{"read": "#sp-title"}, {"read": "#sp-status"}, {"read": "#sp-submit"}], language="de-DE"
    )
    assert out["reads"]["#sp-title"]["text"] == "Spotify-Playlist als Musik laden"
    assert out["reads"]["#sp-status"]["text"] == "2 von 3 Titeln gefunden, 1 nicht gefunden."
    assert out["reads"]["#sp-submit"]["text"] == "Gefundene laden"


@needs_node
def test_a_cut_playlist_says_how_much_was_read():
    cut = {**PLAYLIST, "total": 500, "truncated": True}
    out = run([{"read": "#sp-size"}], {"POST /api/spotify/playlist": cut})
    assert out["reads"]["#sp-size"]["text"] == "Only the first 3 of 500 tracks could be read."


@needs_node
def test_a_playlist_that_cannot_be_read_shows_the_servers_reason_and_offers_nothing():
    failed = {
        "__status": 404,
        "body": {"detail": "This playlist was not found.", "kind": "not_found"},
    }
    out = run(
        [{"read": "#sp-error"}, {"read": "#sp-submit"}], {"POST /api/spotify/playlist": failed}
    )
    assert (
        out["reads"]["#sp-error"]["text"]
        == "The playlist could not be read. This playlist was not found."
    )
    assert out["reads"]["#sp-submit"]["disabled"] is True
    assert sent_bodies(out, "POST", "/api/spotify/match") == []


@needs_node
def test_a_playlist_without_a_match_cannot_be_downloaded():
    none = {
        "matches": [
            {"track_id": t["id"], "album": "", "error": "", "video": None}
            for t in PLAYLIST["tracks"]
        ]
    }
    out = run([{"read": "#sp-submit"}, {"read": "#sp-status"}], {"POST /api/spotify/match": none})
    assert out["reads"]["#sp-submit"]["disabled"] is True
    assert out["reads"]["#sp-status"]["text"] == "0 of 3 tracks found, 3 not found."


@needs_node
def test_an_album_or_track_link_is_refused_under_the_field_and_nothing_is_asked():
    out = page(
        "/",
        steps=[
            {"set": "#link", "value": f"https://open.spotify.com/album/{ID}"},
            {"submit": "#form"},
            {"read": "#link-error"},
        ],
    )
    assert "Spotify playlist" in out["reads"]["#link-error"]["text"]
    assert out["sent"] == [] or all("spotify" not in item["url"] for item in out["sent"])


# --- from paced_from tracks on: the paced run's question (#156 rule) ---------------------


def big(n):
    tracks = [
        {"id": f"{i:022d}", "title": f"Song {i}", "artists": [f"Artist {i}"], "duration": 200}
        for i in range(n)
    ]
    matches = [
        {
            "track_id": t["id"],
            "album": "",
            "error": "",
            "video": {"id": f"vid{i:08d}", "title": t["title"], "channel": "C", "duration": 200},
        }
        for i, t in enumerate(tracks)
    ]
    return {**PLAYLIST, "tracks": tracks}, {"matches": matches}


PREVIEW = {
    "count": 50,
    "listed": 50,
    "known": 0,
    "skipped": {"live": 0, "premiere": 0, "short": 0},
    "missing": 0,
    "estimate_bytes": 400_000_000,
    "estimate_partial": False,
    "free_bytes": 100_000_000_000,
    "rate_limit": 1_048_576,
    "paced_from": 50,
}
RUN = {
    "__status": 201,
    "body": {"paced": True, "queued": 0, "duplicates": 0, "total": 50, "playlist": "Road trip"},
}


def run_big(n, steps, preview=PREVIEW, imported=RUN):
    playlist, matches = big(n)
    return run(
        steps,
        {
            "POST /api/spotify/playlist": playlist,
            "POST /api/spotify/match": matches,
            "POST /api/spotify/import/preview": preview,
            "POST /api/spotify/import": imported,
        },
    )


@needs_node
def test_below_the_threshold_the_tracks_are_queued_at_once_without_a_question():
    out = run_big(49, [{"submit": "#sp-form"}, {"read": "#sp-dialog"}])
    assert sent_bodies(out, "POST", "/api/spotify/import/preview") == []
    assert sent_bodies(out, "POST", "/api/spotify/import") == [{"playlist": ID}]
    assert out["reads"]["#sp-dialog"]["open"] is False


@needs_node
def test_from_the_threshold_on_download_asks_first_and_queues_nothing_before_start():
    out = run_big(
        50,
        [
            {"submit": "#sp-form"},
            {"read": "#sp-status"},
            {"read": "#sp-submit"},
            {"read": "#sp-cancel"},
            {"read": "#sp-dialog"},
        ],
    )
    reads = out["reads"]
    assert sent_bodies(out, "POST", "/api/spotify/import/preview") == [{"playlist": ID}]
    assert sent_bodies(out, "POST", "/api/spotify/import") == []
    assert "50" in reads["#sp-status"]["text"]
    assert "MB" in reads["#sp-status"]["text"] or "GB" in reads["#sp-status"]["text"]
    assert reads["#sp-submit"]["text"] == "Start"
    assert reads["#sp-cancel"]["text"] == "Not now"
    assert reads["#sp-dialog"]["open"] is True


@needs_node
def test_start_queues_the_paced_run_and_closes():
    out = run_big(
        50,
        [{"submit": "#sp-form"}, {"submit": "#sp-form"}, {"read": "#sp-dialog"}],
    )
    assert sent_bodies(out, "POST", "/api/spotify/import") == [{"playlist": ID}]
    assert out["reads"]["#sp-dialog"]["open"] is False


@needs_node
def test_when_most_tracks_are_known_already_there_is_no_question_and_they_go_at_once():
    few = {**PREVIEW, "count": 3, "known": 47}
    out = run_big(50, [{"submit": "#sp-form"}, {"read": "#sp-dialog"}], preview=few)
    assert len(sent_bodies(out, "POST", "/api/spotify/import/preview")) == 1
    assert sent_bodies(out, "POST", "/api/spotify/import") == [{"playlist": ID}]


@needs_node
def test_a_run_that_is_already_going_says_so_and_the_dialog_stays_open():
    active = {
        "__status": 409,
        "body": {"detail": "this playlist is already being loaded", "kind": "active"},
    }
    out = run_big(
        50,
        [
            {"submit": "#sp-form"},
            {"submit": "#sp-form"},
            {"read": "#sp-error"},
            {"read": "#sp-dialog"},
        ],
        imported=active,
    )
    assert out["reads"]["#sp-error"]["text"] == "This playlist is already being loaded."
    assert out["reads"]["#sp-dialog"]["open"] is True


# --- following the playlist (#162, part 2) ------------------------------------------------------

FOLLOWED = {"__status": 201, "body": {"id": 3, "created": True, "title": "Road trip"}}


@needs_node
def test_following_is_offered_and_sent_after_the_import():
    out = run(
        [
            {"read": "#sp-subscribe-row"},
            {"check": "#sp-subscribe", "value": True},
            {"submit": "#sp-form"},
            {"read": "#sp-dialog"},
        ],
        {"POST /api/spotify/subscribe": FOLLOWED},
    )
    assert out["reads"]["#sp-subscribe-row"]["hidden"] is False
    assert sent_bodies(out, "POST", "/api/spotify/import") == [{"playlist": ID}]
    assert sent_bodies(out, "POST", "/api/spotify/subscribe") == [{"playlist": ID}]
    assert out["reads"]["#sp-dialog"]["open"] is False


@needs_node
def test_without_the_tick_nothing_is_followed():
    out = run([{"submit": "#sp-form"}])
    assert sent_bodies(out, "POST", "/api/spotify/subscribe") == []


@needs_node
def test_a_playlist_at_the_limit_cannot_be_followed_and_says_why():
    full = {**big(100)[0], "limit": 100}
    out = run(
        [{"read": "#sp-subscribe-row"}, {"read": "#sp-subscribe-note"}],
        {"POST /api/spotify/playlist": full, "POST /api/spotify/match": big(100)[1]},
    )
    assert out["reads"]["#sp-subscribe-row"]["hidden"] is True
    assert "at most 100 tracks" in out["reads"]["#sp-subscribe-note"]["text"]
