"""The playlist rules of the page's pure helpers (issue #156): what the input page makes of a
playlist address (a pure playlist link, a video link with a list, a mix, a personal list), which
parts the video dialog shows, what a music track of a playlist starts with, and the question of
a paced run. node only; the page's behaviour is in test_playlist_popup_page.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
VIDEO = "dQw4w9WgXcQ"
YT = "https://www.youtube.com"
AS_PLAYLIST = {"kind": "playlist", "playlist": PL}
AS_VIDEO_OF_LIST = {"kind": "video", "playlist": PL}


ARTIST_VALUES = {"channel": "Daft Punk", "title": "Track", "album": "Singles"}


def classify(text: str) -> dict:
    return run_node(f"L.classifyInput({text!r})")


@needs_node
@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (f"{YT}/playlist?list={PL}", AS_PLAYLIST),
        (f"https://music.youtube.com/playlist?list={PL}&si=x", AS_PLAYLIST),
        (f"{YT}/embed/videoseries?list={PL}", AS_PLAYLIST),
        (f"{YT}/watch?v={VIDEO}&list={PL}", AS_VIDEO_OF_LIST),
        (f"{YT}/watch?v={VIDEO}&list={PL}&index=3", AS_VIDEO_OF_LIST),
        (f"https://youtu.be/{VIDEO}?list={PL}", AS_VIDEO_OF_LIST),
        (f"{YT}/watch?v={VIDEO}", {"kind": "video"}),
        # a mix or a personal list around a video: the video alone, no "Whole playlist"
        (f"{YT}/watch?v={VIDEO}&list=RD{VIDEO}", {"kind": "video"}),
        (f"{YT}/watch?v={VIDEO}&list=WL", {"kind": "video"}),
        (f"{YT}/watch?v={VIDEO}&list=short", {"kind": "video"}),
    ],
)
def test_a_playlist_link_and_a_video_link_with_a_list(link, expected):
    assert classify(link) == expected


@needs_node
@pytest.mark.parametrize(
    ("link", "reason"),
    [
        (f"{YT}/playlist?list=RD{VIDEO}", "err.playlist_mix"),
        (f"{YT}/playlist?list=WL", "err.playlist_personal"),
        (f"{YT}/playlist?list=LL", "err.playlist_personal"),
        (f"{YT}/playlist?list=LM", "err.playlist_personal"),
        (f"{YT}/playlist?list=FLUCsXVk37bltHxD1rDPwtNM8Q", "err.playlist_personal"),
        (f"{YT}/playlist?list=PL1", "err.playlist_invalid"),
        (f"{YT}/playlist?list=", "err.playlist_invalid"),
        (f"{YT}/playlist", "err.playlist_invalid"),
        (f"{YT}/feed/history", "err.youtube_other"),
    ],
)
def test_a_list_that_cannot_be_loaded_says_why(link, reason):
    assert classify(link) == {"kind": "invalid", "reason": reason}


@needs_node
def test_a_channel_link_stays_a_channel_even_with_a_list():
    link = f"{YT}/@blender?list={PL}"
    assert classify(link) == {"kind": "channel"}


@needs_node
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"{YT}/watch?v={VIDEO}", None),
        ("https://example.org/playlist?list=" + PL, None),
        ("not a link", None),
        (f"{YT}/playlist?list={PL}", {"id": PL}),
        (f"{YT}/playlist?list=RD{VIDEO}", {"refused": "mix"}),
        (f"{YT}/playlist?list=WL", {"refused": "personal"}),
        (f"{YT}/playlist?list=xx", {"refused": "invalid"}),
    ],
)
def test_the_list_of_an_address(text, expected):
    assert run_node(f"L.playlistOf({text!r})") == expected


@needs_node
def test_whole_playlist_is_a_part_of_the_video_dialog_only_when_the_link_has_a_loadable_list():
    base = '{target: "video", audioOnly: false, subscribe: false, canChoose: true'
    with_list = run_node(f'L.dialogFields("video", {base}, playlist: true}})')
    without = run_node(f'L.dialogFields("video", {base}}})')
    assert "wholeplaylist" in with_list
    assert "wholeplaylist" not in without
    # next to "all videos of the channel", before the title
    place = with_list.index
    assert place("allvideos") < place("wholeplaylist") < place("title")
    channel = run_node('L.dialogFields("channel", {target: "video", playlist: true})')
    assert "wholeplaylist" not in channel


def hit(**metadata) -> str:
    base = {"title": "Track", "channel": "Daft Punk - Topic", **metadata}
    return (
        '{source: "youtube", item_id: "vid00000001", title: "Track", kind: "youtube", '
        f'suggested_target: "video", suggested_metadata: {base!r}}}'.replace("True", "true")
    )


@needs_node
def test_a_music_track_of_a_playlist_starts_with_the_artist_without_topic_and_as_a_single():
    playlist_hit = hit(artist="Daft Punk", album="Singles", audio_only=True)
    values = run_node(f'L.searchMetadataValues({playlist_hit}, "music")')
    assert values == {"channel": "Daft Punk", "title": "Track", "album": "Singles"}
    video = run_node(f'L.searchMetadataValues({playlist_hit}, "video")')
    assert video == {"channel": "Daft Punk - Topic", "title": "Track"}, "a video keeps its channel"


@needs_node
def test_audio_only_is_sent_for_a_playlist_track_and_never_for_an_ordinary_hit():
    playlist_hit = hit(artist="Daft Punk", album="Singles", audio_only=True)
    ordinary = hit()
    values = '{channel: "Daft Punk", title: "Track", album: "Singles"}'
    sent = run_node(f'L.searchMetadata({playlist_hit}, "music", {values})')
    assert sent == {**ARTIST_VALUES, "audio_only": True}
    other = run_node(f'L.searchMetadata({ordinary}, "music", {values})')
    assert "audio_only" not in other
    video = run_node(f'L.searchMetadata({playlist_hit}, "video", {values})')
    assert "audio_only" not in video


@needs_node
def test_the_artist_of_an_ordinary_music_hit_is_its_channel_as_before():
    values = run_node(f'L.searchMetadataValues({hit()}, "music")')
    assert values["channel"] == "Daft Punk - Topic"


@needs_node
def test_the_question_of_a_paced_run_says_how_many_how_big_and_how_slowly():
    preview = (
        "{count: 420, listed: 450, known: 20, skipped: {live: 0, premiere: 0, short: 10}, "
        "estimate_bytes: 5368709120, estimate_partial: false, free_bytes: 1073741824, "
        "rate_limit: 1048576}"
    )
    translate = "(key, vars) => key + JSON.stringify(vars || {})"
    lines = run_node(f'L.catalogueQuestion({preview}, {translate}, "en")')
    text = " ".join(lines)
    assert "subs.bc_ask" in text
    assert '"n":420' in text
    assert "5.0 GB" in text
    assert '"rate":"1.0 MB"' in text
    assert "subs.bc_skipped" in text
    assert "subs.bc_free" in text, "less than a fifth is left on the disk after it"


@needs_node
def test_the_download_names_the_playlist_only_for_a_video_or_a_track_picked_in_its_popup():
    in_popup = hit().replace("suggested_metadata:", 'playlist: "' + PL + '", suggested_metadata:')
    plain = hit()
    video = run_node(f'L.searchPayload({in_popup}, "video", {ARTIST_VALUES!r})')
    assert video["playlist"] == PL
    assert run_node(f'L.searchPayload({in_popup}, "music", {ARTIST_VALUES!r})')["playlist"] == PL
    assert "playlist" not in run_node(f'L.searchPayload({plain}, "video", {ARTIST_VALUES!r})')
    assert "playlist" not in run_node(f'L.searchPayload({in_popup}, "podcast", {ARTIST_VALUES!r})')
