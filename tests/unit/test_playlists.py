"""Which pasted addresses name a YouTube playlist we may list (issue #156): the accepted forms, the
refusals with their own kind (mixes, personal lists), odd inputs, and the artist of a YouTube
Music channel. Pure functions; nothing touches the network."""

from __future__ import annotations

import pytest

from ytp.playlists import (
    InvalidPlaylistUrl,
    artist_of,
    looks_like_playlist,
    parse_playlist_url,
    validate_playlist_id,
)

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
UU = "UUsXVk37bltHxD1rDPwtNM8Q"
ALBUM = "OLAK5uy_kPmxXZ4UBqXXLsyTtEn3nXpWdeVmmtk0w"


@pytest.mark.parametrize(
    "link",
    [
        f"https://www.youtube.com/playlist?list={PL}",
        f"https://youtube.com/playlist?list={PL}",
        f"https://m.youtube.com/playlist?list={PL}&si=tracking",
        f"https://music.youtube.com/playlist?list={PL}",
        f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&list={PL}",
        f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&list={PL}&index=3&t=40s",
        f"https://youtu.be/dQw4w9WgXcQ?list={PL}",
        f"https://www.youtube.com/embed/videoseries?list={PL}",
        f"  https://www.youtube.com/playlist?list={PL}  ",
        f"http://www.youtube.com/playlist?list={PL}",
    ],
)
def test_the_forms_of_a_playlist_link(link):
    assert parse_playlist_url(link).playlist_id == PL


@pytest.mark.parametrize("playlist_id", [PL, UU, ALBUM])
def test_the_kinds_of_ids_that_are_listed(playlist_id):
    assert validate_playlist_id(playlist_id) == playlist_id
    ref = parse_playlist_url(f"https://www.youtube.com/playlist?list={playlist_id}")
    assert ref.url == f"https://www.youtube.com/playlist?list={playlist_id}"


def test_the_address_yt_dlp_gets_is_rebuilt_from_the_id():
    ref = parse_playlist_url(
        f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&list={PL}&index=3&t=40s&pp=abc"
    )
    assert ref.url == f"https://www.youtube.com/playlist?list={PL}"


@pytest.mark.parametrize(
    ("link", "kind"),
    [
        ("https://www.youtube.com/playlist?list=RDdQw4w9WgXcQ", "mix"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ&start_radio=1", "mix"),
        ("https://www.youtube.com/playlist?list=RDCLAK5uy_kPmxXZ4UBqXXLsyTtEn3nXpWdeVmmtk0w", "mix"),
        ("https://www.youtube.com/playlist?list=WL", "personal"),
        ("https://www.youtube.com/playlist?list=LL", "personal"),
        ("https://www.youtube.com/playlist?list=LM", "personal"),
        ("https://www.youtube.com/playlist?list=FLUCsXVk37bltHxD1rDPwtNM8Q", "personal"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=WL&index=2", "personal"),
        ("https://www.youtube.com/playlist?list=PLshort", "invalid"),
        ("https://www.youtube.com/playlist?list=XXabcdefghijklmnop", "invalid"),
        ("https://www.youtube.com/playlist?list=", "invalid"),
        ("https://www.youtube.com/playlist", "invalid"),
        (f"https://www.youtube.com/playlist?list={PL}&list={PL}", "invalid"),
        (f"https://www.youtube.com/playlist?list={PL}%2F..%2Fx", "invalid"),
        (f"https://www.youtube.com/playlist?list={PL};rm", "invalid"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "invalid"),
        ("https://www.youtube.com/@channel", "invalid"),
        (f"https://www.youtube.com/channel/UCsXVk37bltHxD1rDPwtNM8Q?list={PL}", "invalid"),
        (f"https://www.youtube.com/results?list={PL}", "invalid"),
        (f"https://youtu.be/?list={PL}", "invalid"),
        (f"https://youtu.be/short?list={PL}", "invalid"),
        (f"https://example.com/playlist?list={PL}", "invalid"),
        (f"https://www.youtube.com.evil.test/playlist?list={PL}", "invalid"),
        (f"https://evil.test/www.youtube.com/playlist?list={PL}", "invalid"),
        (f"https://user:pw@www.youtube.com/playlist?list={PL}", "invalid"),
        (f"https://www.youtube.com:8443/playlist?list={PL}", "invalid"),
        (f"ftp://www.youtube.com/playlist?list={PL}", "invalid"),
        (f"https://www.youtube.com/playlist?list={PL} x", "invalid"),
        (f"https://www.youtube.com/playlist?list={PL}\nx", "invalid"),
        ("https://www.youtube.com/playlist?list=" + "P" * 400, "invalid"),
        ("", "invalid"),
        ("not a link", "invalid"),
    ],
)
def test_what_is_refused_and_why(link, kind):
    with pytest.raises(InvalidPlaylistUrl) as error:
        parse_playlist_url(link)
    assert error.value.kind == kind
    assert str(error.value)  # every refusal has a message to show
    assert looks_like_playlist(link) is False


def test_a_mix_and_a_personal_list_have_their_own_messages():
    with pytest.raises(InvalidPlaylistUrl, match="mix") as mix:
        validate_playlist_id("RDdQw4w9WgXcQ")
    with pytest.raises(InvalidPlaylistUrl, match="login") as personal:
        validate_playlist_id("WL")
    assert str(mix.value) != str(personal.value)


@pytest.mark.parametrize("value", [None, 5, b"PL", ["PL"]])
def test_an_address_that_is_not_text_is_refused(value):
    with pytest.raises(InvalidPlaylistUrl):
        parse_playlist_url(value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value", ["../etc", "PL/../x" + "a" * 20, "PL" + "a" * 100, "pl" + "a" * 20, " " + PL, PL + " "]
)
def test_an_id_of_a_route_is_checked_as_strictly_as_an_address(value):
    with pytest.raises(InvalidPlaylistUrl):
        validate_playlist_id(value)


@pytest.mark.parametrize(
    ("channel", "artist"),
    [
        ("Daft Punk - Topic", "Daft Punk"),
        ("Daft Punk - topic", "Daft Punk"),
        ("Daft Punk -Topic", "Daft Punk"),
        ("Daft Punk – Topic", "Daft Punk – Topic"),  # only the plain hyphen YouTube uses
        ("Topic Records", "Topic Records"),
        ("The Topic - Topic", "The Topic"),
        ("- Topic", "- Topic"),  # never empty
        ("", ""),
        ("Blender", "Blender"),
    ],
)
def test_the_artist_of_a_youtube_music_channel(channel, artist):
    assert artist_of(channel) == artist
