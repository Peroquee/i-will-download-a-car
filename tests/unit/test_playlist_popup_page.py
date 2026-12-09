"""The playlist popup and its entries (issue #156), in the node DOM: a playlist link of the input page
opens the popup directly (the address is probed, the tiles come by the playlist's id, in the
playlist's order); a video link with a list keeps the dialog with a "Whole playlist" switch;
"Select all" takes every video; a selection goes to the one download dialog, one request per video
below the threshold and a paced run from it (question first, nothing queued before Start); a link
that cannot be loaded says why. The server's side is in test_playlists_api.py."""

# ruff: noqa: E501

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, sent_bodies

pytestmark = pytest.mark.unit

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
LINK = f"https://www.youtube.com/playlist?list={PL}"
VIDEO_LINK = f"https://www.youtube.com/watch?v=aqz-KE-bpKQ&list={PL}&index=2"
PLAIN_VIDEO = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
VIDEOS = f"GET /api/playlists/{PL}/videos"
HOLD = {"__hold": True}


def track(number, **extra):
    return {
        "source": "youtube",
        "item_id": f"vid{number:08d}",
        "title": f"Track {number}",
        "page_url": f"https://www.youtube.com/watch?v=vid{number:08d}",
        "duration_s": 200 + number,
        "kind": "youtube",
        "suggested_target": "video",
        "suggested_metadata": {
            "title": f"Track {number}",
            "channel": f"Artist {number % 2} - Topic",
            "artist": f"Artist {number % 2}",
            "album": "Singles",
            "audio_only": True,
        },
        "thumb": True,
        "views": 1000 + number,
        **extra,
    }


def tiles(first, last, more=False, title="Mix of 2026"):
    return {
        "tiles": [track(n) for n in range(first, last + 1)],
        "more": more,
        "available": True,
        "title": title,
        "owner": "DJ Owner",
    }


def probe(paced_from=50, title="Mix of 2026"):
    return {"playlist_id": PL, "title": title, "owner": "DJ Owner", "paced_from": paced_from}


ANSWERS = {"POST /api/playlists/probe": probe(), VIDEOS: tiles(1, 5)}


def run(steps, answers=None, language="en-US"):
    out = page("/input", "", language, steps=steps, answers={**ANSWERS, **(answers or {})})
    assert out["errors"] == [], out["errors"]
    return out


def open_playlist(*after, link=LINK):
    return [{"set": "#link", "value": link}, {"submit": "#form"}, *after]


def tick(*numbers):
    steps = []
    for n in numbers:
        steps += [
            {"check": ".tile-check", "value": True, "nth": n},
            {"fire": ".tile-check", "type": "change", "nth": n},
        ]
    return steps


# --- the entry: a playlist link ------------------------------------------------------------------


@needs_node
def test_a_playlist_link_opens_the_popup_directly_probed_and_asked_by_the_id():
    out = run(
        open_playlist(
            {"read": "#channel-popup"},
            {"read": "#download-dialog"},
            {"read": "#cp-title"},
            {"count": ".tile"},
            {"read": "#cp-tabs"},
            {"read": "#cp-subscribe"},
            {"read": "#cp-select-all"},
        )
    )
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#cp-title"]["text"] == "Mix of 2026"
    assert out["counts"][".tile"] == 5
    assert out["reads"]["#cp-tabs"]["hidden"] is True, "a playlist has no Livestreams switch"
    assert out["reads"]["#cp-select-all"]["hidden"] is False
    assert out["reads"]["#cp-select-all"]["text"] == "Select all"
    assert sent_bodies(out, "POST", "/api/playlists/probe") == [{"link": LINK}]
    urls = [item["url"] for item in out["sent"] if item["method"] == "GET"]
    assert f"/api/playlists/{PL}/videos?offset=0&limit=24" in urls
    assert not sent_bodies(out, "POST", "/api/channel/tiles")


@needs_node
def test_the_tiles_are_in_the_playlists_order_and_each_names_its_own_channel():
    out = run(open_playlist({"read": ".tile-title"}, {"read": ".tile-meta"}, {"count": ".tile"}))
    assert out["reads"][".tile-title"]["text"] == "Track 1"
    assert out["reads"][".tile-meta"]["text"] == "Artist 1 - Topic · 1K views"


@needs_node
def test_the_next_page_is_asked_with_the_number_of_tiles_it_already_has():
    out = run(
        open_playlist(
            {"click": "#cp-more"},
            {"count": ".tile"},
        ),
        answers={VIDEOS: tiles(1, 5, more=True)},
    )
    urls = [item["url"] for item in out["sent"] if item["method"] == "GET"]
    assert f"/api/playlists/{PL}/videos?offset=5&limit=24" in urls
    assert sent_bodies(out, "POST", "/api/playlists/probe") == [{"link": LINK}], "probed once"


@needs_node
def test_the_title_comes_from_the_probe_while_the_tiles_load():
    out = run(
        open_playlist({"read": "#cp-title"}, {"read": "#cp-status"}),
        answers={VIDEOS: HOLD},
    )
    assert out["reads"]["#cp-title"]["text"] == "Mix of 2026"
    assert out["reads"]["#cp-status"]["text"] == "Loading videos …"


@needs_node
@pytest.mark.parametrize(
    ("status", "data", "text"),
    [
        (422, {"kind": "mix", "detail": "mix"}, "YouTube mix"),
        (422, {"kind": "personal", "detail": "personal"}, "needs a login"),
        (404, {"kind": "private", "detail": "private"}, "This playlist is private"),
        (404, {"kind": "not_found", "detail": "gone"}, "does not exist"),
        (502, {"kind": "bot_check", "detail": "check"}, "asking for a confirmation"),
    ],
)
def test_a_playlist_that_cannot_be_loaded_says_why_in_the_popup(status, data, text):
    out = run(
        open_playlist({"read": "#cp-error"}, {"count": ".tile"}),
        answers={"POST /api/playlists/probe": {"__status": status, "body": data}},
    )
    assert text in out["reads"]["#cp-error"]["text"]
    assert out["counts"][".tile"] == 0


# --- the video link with a list -------------------------------------------------------------------


@needs_node
def test_a_video_link_with_a_list_keeps_the_dialog_and_offers_the_whole_playlist():
    out = run(
        [
            {"set": "#link", "value": VIDEO_LINK},
            {"submit": "#form"},
            {"read": "#download-dialog"},
            {"read": "#yt-whole-playlist"},
            {"read": "#yt-all-videos"},
        ],
        answers={"POST /api/youtube/probe": HOLD},
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    whole = out["reads"]["#yt-whole-playlist"]
    assert whole["text"] == "Whole playlist"
    assert whole["attrs"]["aria-haspopup"] == "dialog"
    assert "ghost" in whole["cls"]
    assert not sent_bodies(out, "POST", "/api/playlists/probe")


@needs_node
def test_a_video_link_without_a_list_has_no_such_switch():
    out = run(
        [
            {"set": "#link", "value": PLAIN_VIDEO},
            {"submit": "#form"},
            {"read": "[data-dlg=wholeplaylist]"},
        ],
        answers={"POST /api/youtube/probe": HOLD},
    )
    assert out["reads"]["[data-dlg=wholeplaylist]"]["hidden"] is True


@needs_node
def test_whole_playlist_closes_the_dialog_and_opens_the_popup_for_that_address():
    out = run(
        [
            {"set": "#link", "value": VIDEO_LINK},
            {"submit": "#form"},
            {"click": "#yt-whole-playlist"},
            {"tick": True},
            {"read": "#download-dialog"},
            {"read": "#channel-popup"},
            {"count": ".tile"},
        ],
        answers={"POST /api/youtube/probe": HOLD},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#channel-popup"]["open"] is True
    assert out["counts"][".tile"] == 5
    assert sent_bodies(out, "POST", "/api/playlists/probe") == [{"link": VIDEO_LINK}]


@needs_node
def test_a_video_link_with_a_mix_is_just_the_video():
    link = "https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=RDaqz-KE-bpKQ"
    out = run(
        [
            {"set": "#link", "value": link},
            {"submit": "#form"},
            {"read": "[data-dlg=wholeplaylist]"},
        ],
        answers={"POST /api/youtube/probe": HOLD},
    )
    assert out["reads"]["[data-dlg=wholeplaylist]"]["hidden"] is True


@needs_node
def test_a_mix_or_a_personal_list_is_a_message_under_the_field_and_no_popup():
    out = run(
        [
            {"set": "#link", "value": "https://www.youtube.com/playlist?list=WL"},
            {"submit": "#form"},
            {"read": "#link-error"},
            {"read": "#channel-popup"},
            {"read": "#download-dialog"},
        ]
    )
    assert "needs a login" in out["reads"]["#link-error"]["text"]
    assert out["reads"]["#channel-popup"]["open"] is False
    assert out["reads"]["#download-dialog"]["open"] is False
    assert not out["sent"] or not sent_bodies(out, "POST", "/api/playlists/probe")


# --- select all and the selection -----------------------------------------------------------------


@needs_node
def test_select_all_loads_the_rest_of_the_playlist_and_selects_every_video():
    out = run(
        open_playlist(
            {"release": VIDEOS, "answer": tiles(1, 3, more=True)},
            {"read": "#cp-select-all"},
            {"click": "#cp-select-all"},
            {"read": "#cp-status"},
            {"read": "#cp-select-all"},
            {"release": VIDEOS, "answer": tiles(4, 6)},
            {"read": "#cp-download"},
            {"read": "#cp-select-all"},
            {"count": ".tile"},
            {"count": ".tile-check"},
        ),
        answers={VIDEOS: HOLD},
    )
    urls = [item["url"] for item in out["sent"] if item["method"] == "GET"]
    assert f"/api/playlists/{PL}/videos?offset=3&limit=24" in urls, "the rest was asked for"
    assert out["counts"][".tile"] == 6
    assert out["reads"]["#cp-download"]["text"] == "Download (6)"
    assert out["reads"]["#cp-select-all"]["text"] == "Clear selection"


@needs_node
def test_select_all_says_it_is_loading_and_cannot_be_clicked_again_meanwhile():
    out = run(
        open_playlist(
            {"release": VIDEOS, "answer": tiles(1, 3, more=True)},
            {"click": "#cp-select-all"},
            {"read": "#cp-status"},
            {"read": "#cp-select-all"},
        ),
        answers={VIDEOS: HOLD},
    )
    assert out["reads"]["#cp-status"]["text"] == "Loading the whole playlist … 3 videos"
    assert out["reads"]["#cp-select-all"]["disabled"] is True


@needs_node
def test_a_page_that_adds_nothing_ends_select_all_and_what_is_loaded_is_selected():
    out = run(
        open_playlist(
            {"release": VIDEOS, "answer": tiles(1, 3, more=True)},
            {"click": "#cp-select-all"},
            {"release": VIDEOS, "answer": tiles(1, 3, more=True)},
            {"read": "#cp-download"},
        ),
        answers={VIDEOS: HOLD},
    )
    assert out["reads"]["#cp-download"]["text"] == "Download (3)"


@needs_node
def test_select_all_of_a_playlist_that_is_loaded_selects_at_once_and_a_second_click_clears():
    out = run(
        open_playlist(
            {"click": "#cp-select-all"},
            {"read": "#cp-download"},
            {"click": "#cp-select-all"},
            {"read": "#cp-download"},
            {"read": "#cp-select-all"},
        )
    )
    assert out["reads"]["#cp-download"]["text"] == "Download (0)"
    assert out["reads"]["#cp-select-all"]["text"] == "Select all"


@needs_node
def test_a_single_selection_is_ticked_by_the_box_and_counted_in_the_footer():
    out = run(open_playlist(*tick(0, 2), {"read": "#cp-download"}))
    assert out["reads"]["#cp-download"]["text"] == "Download (2)"
    assert out["reads"]["#cp-download"]["disabled"] is False


# --- the download: below the threshold, one request per video -------------------------------------------


@needs_node
def test_a_selection_below_the_threshold_is_the_ordinary_download_of_the_dialog():
    out = run(
        open_playlist(
            *tick(0, 1),
            {"click": "#cp-download"},
            {"read": "#download-dialog"},
            {"submit": "#dl-form"},
        ),
        answers={"POST /api/search/download": {"id": 7, "status": "queued", "duplicate": False}},
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    bodies = sent_bodies(out, "POST", "/api/search/download")
    assert [b["item_id"] for b in bodies] == ["vid00000001", "vid00000002"]
    assert all(b["source"] == "youtube" and b["target"] == "video" for b in bodies)
    assert all(b["playlist"] == PL for b in bodies), "the server learns which playlist it came from"
    assert not sent_bodies(out, "POST", f"/api/playlists/{PL}/run/preview")


@needs_node
def test_as_music_a_track_of_a_playlist_is_its_artist_a_single_and_audio_only():
    out = run(
        open_playlist(
            *tick(0),
            {"click": "#cp-download"},
            {"set": ".search-dialog-target", "value": "music"},
            {"fire": ".search-dialog-target", "type": "change"},
            {"read": "#dl-search [data-field=channel]"},
            {"read": "#dl-search [data-field=album]"},
            {"submit": "#dl-form"},
        ),
        answers={"POST /api/search/download": {"id": 7, "status": "queued", "duplicate": False}},
    )
    assert out["reads"]["#dl-search [data-field=channel]"]["value"] == "Artist 1"
    assert out["reads"]["#dl-search [data-field=album]"]["value"] == "Singles"
    (body,) = sent_bodies(out, "POST", "/api/search/download")
    assert body["target"] == "music"
    assert body["playlist"] == PL
    assert body["metadata"] == {
        "channel": "Artist 1",
        "title": "Track 1",
        "album": "Singles",
        "audio_only": True,
    }


# --- the download: from the threshold, a paced run ---------------------------------------------------------


PACED = {"POST /api/playlists/probe": probe(paced_from=3)}
RUN_PREVIEW = f"POST /api/playlists/{PL}/run/preview"
RUN_START = f"POST /api/playlists/{PL}/run"
PREVIEW = {
    "count": 5,
    "listed": 5,
    "known": 0,
    "skipped": {"live": 0, "premiere": 0, "short": 0},
    "missing": 0,
    "estimate_bytes": 5 * 1024**3,
    "estimate_partial": False,
    "free_bytes": 500 * 1024**3,
    "rate_limit": 1024**2,
    "paced_from": 3,
}


def paced_steps(*after):
    return open_playlist(
        {"click": "#cp-select-all"},
        {"click": "#cp-download"},
        {"submit": "#dl-form"},
        *after,
    )


@needs_node
def test_from_the_threshold_the_dialog_asks_before_anything_is_queued():
    out = run(
        paced_steps(
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"read": "#download-dialog"},
        ),
        answers={**PACED, RUN_PREVIEW: PREVIEW},
    )
    (preview,) = sent_bodies(out, "POST", f"/api/playlists/{PL}/run/preview")
    assert preview == {
        "videos": [f"vid{n:08d}" for n in range(1, 6)],
        "target": "video",
    }
    assert not sent_bodies(out, "POST", f"/api/playlists/{PL}/run")
    assert not sent_bodies(out, "POST", "/api/search/download")
    notice = out["reads"]["#dl-notice"]["text"]
    assert "5 videos are not downloaded yet" in notice
    assert "5.0 GB" in notice
    assert out["reads"]["#dl-notice"]["hidden"] is False
    assert out["reads"]["#dl-submit"]["text"] == "Start"
    assert out["reads"]["#dl-cancel"]["text"] == "Not now"
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_start_sends_the_run_and_closes_the_dialog_and_the_tiles_say_it():
    out = run(
        paced_steps(
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"read": ".tile-state"},
        ),
        answers={
            **PACED,
            RUN_PREVIEW: PREVIEW,
            RUN_START: {"__status": 201, "body": {"run": {"status": "running", "total": 5}}},
        },
    )
    (start,) = sent_bodies(out, "POST", f"/api/playlists/{PL}/run")
    assert start["target"] == "video"
    assert len(start["videos"]) == 5
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"][".tile-state"]["text"] == "Loading bit by bit (playlist)"


@needs_node
def test_a_music_run_is_audio_only_with_the_shared_artist_and_album():
    out = run(
        open_playlist(
            {"click": "#cp-select-all"},
            {"click": "#cp-download"},
            {"set": ".search-dialog-target", "value": "music"},
            {"fire": ".search-dialog-target", "type": "change"},
            {"set": "#dl-search [data-field=channel]", "value": "Various"},
            {"fire": "#dl-search [data-field=channel]", "type": "input"},
            {"set": "#dl-search [data-field=album]", "value": "Road trip"},
            {"fire": "#dl-search [data-field=album]", "type": "input"},
            {"submit": "#dl-form"},
        ),
        answers={**PACED, RUN_PREVIEW: PREVIEW},
    )
    (preview,) = sent_bodies(out, "POST", f"/api/playlists/{PL}/run/preview")
    assert preview["target"] == "music"
    assert preview["audio_only"] is True
    assert preview["channel"] == "Various"
    assert preview["album"] == "Road trip"
    assert "title" not in preview, "every video keeps its own title in a run"


@needs_node
def test_a_changed_choice_withdraws_the_question():
    out = run(
        paced_steps(
            {"set": ".search-dialog-target", "value": "music"},
            {"fire": ".search-dialog-target", "type": "change"},
            {"read": "#dl-notice"},
            {"read": "#dl-submit"},
            {"submit": "#dl-form"},
        ),
        answers={**PACED, RUN_PREVIEW: PREVIEW},
    )
    assert out["reads"]["#dl-submit"]["text"] == "Download (5)"
    assert len(sent_bodies(out, "POST", f"/api/playlists/{PL}/run/preview")) == 2, "asked again"
    assert not sent_bodies(out, "POST", f"/api/playlists/{PL}/run")


@needs_node
def test_not_now_queues_nothing():
    out = run(
        paced_steps({"click": "#dl-cancel"}, {"read": "#download-dialog"}),
        answers={**PACED, RUN_PREVIEW: PREVIEW},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert not sent_bodies(out, "POST", f"/api/playlists/{PL}/run")


@needs_node
def test_nothing_to_load_says_so_and_offers_only_close():
    nothing = {**PREVIEW, "count": 0, "known": 5}
    out = run(
        paced_steps({"read": "#dl-notice"}, {"read": "#dl-cancel"}),
        answers={**PACED, RUN_PREVIEW: nothing},
    )
    assert "nothing to load" in out["reads"]["#dl-notice"]["text"].lower()
    assert out["reads"]["#dl-cancel"]["text"] == "Close"


@needs_node
def test_a_run_that_is_already_going_is_said_in_the_dialog():
    out = run(
        paced_steps(
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
        ),
        answers={
            **PACED,
            RUN_PREVIEW: PREVIEW,
            RUN_START: {"__status": 409, "body": {"kind": "active", "detail": "x"}},
        },
    )
    assert "already being loaded" in out["reads"]["#dl-error"]["text"]
    assert out["reads"]["#download-dialog"]["open"] is True


@needs_node
def test_a_failed_question_stays_in_the_dialog_with_the_reason():
    out = run(
        paced_steps({"read": "#dl-error"}, {"read": "#download-dialog"}),
        answers={
            **PACED,
            RUN_PREVIEW: {
                "__status": 502,
                "body": {"kind": "bot_check", "detail": "YouTube asks for a check"},
            },
        },
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-error"]["text"] != ""
    assert not sent_bodies(out, "POST", f"/api/playlists/{PL}/run")


# --- German ---------------------------------------------------------------------------------------


@needs_node
def test_the_page_speaks_german_too():
    out = run(
        [
            {"set": "#link", "value": VIDEO_LINK},
            {"submit": "#form"},
            {"read": "#yt-whole-playlist"},
        ],
        answers={"POST /api/youtube/probe": HOLD},
        language="de-DE",
    )
    assert out["reads"]["#yt-whole-playlist"]["text"] == "Ganze Playlist"
