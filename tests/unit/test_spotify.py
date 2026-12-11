"""app/ytp/spotify.py: reading a public playlist from Spotify's embed page (#162), on recorded
pages (tests/fixtures/spotify/). The live shape is checked by the nightly network test."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ytp.safefetch import Fetched, FetchError
from ytp.spotify import (
    CHANGED,
    SpotifyError,
    SpotifyReader,
    parse_album,
    parse_embed,
    parse_playlist_link,
    parse_song_count,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "spotify"
ID = "37i9dQZF1DXcBWIGoYBM5M"


def page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "link",
    [
        f"https://open.spotify.com/playlist/{ID}",
        f"https://open.spotify.com/playlist/{ID}?si=abc123",
        f"https://open.spotify.com/intl-de/playlist/{ID}",
        f"https://open.spotify.com/embed/playlist/{ID}?utm_source=generator",
        f"  https://open.spotify.com/playlist/{ID}/  ",
    ],
)
def test_a_playlist_link_gives_its_id(link):
    assert parse_playlist_link(link) == ID


@pytest.mark.parametrize(
    "link",
    [
        "",
        "spotify:playlist:" + ID,
        f"http://open.spotify.com/playlist/{ID}",
        f"https://open.spotify.com.evil.example/playlist/{ID}",
        f"https://evil.example/open.spotify.com/playlist/{ID}",
        f"https://user@open.spotify.com/playlist/{ID}",
        f"https://open.spotify.com:8443/playlist/{ID}",
        f"https://open.spotify.com/album/{ID}",
        f"https://open.spotify.com/user/someone/playlist/{ID}",
        "https://open.spotify.com/playlist/short",
        f"https://open.spotify.com/playlist/{ID}/../x",
        "https://open.spotify.com/playlist/" + "A" * 23,
        "x" * 600,
    ],
)
def test_anything_else_is_an_invalid_link(link):
    with pytest.raises(SpotifyError) as caught:
        parse_playlist_link(link)
    assert caught.value.kind == "invalid"


def test_the_embed_page_gives_name_owner_and_tracks_without_episodes():
    playlist = parse_embed(page("embed_playlist.html"), ID)
    assert (playlist.name, playlist.owner) == ("Road trip", "Some Person")
    assert [t.title for t in playlist.tracks] == ["DtMF", "Blinding Lights", "Cut To The Feeling"]
    first = playlist.tracks[0]
    assert first.track_id == "3sK8wGT43QFpWrvNQsrQya"
    assert first.artists == ("Bad Bunny",)
    assert first.duration == pytest.approx(237.117)
    assert playlist.tracks[2].artists == ("Carly Rae Jepsen", "Someone Else")
    assert playlist.total is None
    assert not playlist.truncated


def test_a_404_page_is_not_found_not_a_change():
    with pytest.raises(SpotifyError) as caught:
        parse_embed(page("embed_404.html"), ID)
    assert caught.value.kind == "not_found"
    assert "public" in caught.value.message


@pytest.mark.parametrize(
    "broken",
    [
        "",
        "<html>no data here</html>",
        '<script id="__NEXT_DATA__" type="application/json">not json</script>',
        '<script id="__NEXT_DATA__" type="application/json">[1]</script>',
        '<script id="__NEXT_DATA__" type="application/json">{"props":{}}</script>',
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"state":{"data":{"entity":{"trackList":"x"}}}}}}</script>',
    ],
)
def test_a_page_of_another_shape_says_spotify_changed(broken):
    with pytest.raises(SpotifyError) as caught:
        parse_embed(broken, ID)
    assert caught.value.kind == "changed"
    assert caught.value.message == CHANGED


def test_tracks_that_all_have_an_unreadable_shape_are_a_change():
    data = {"props": {"pageProps": {"state": {"data": {"entity": {"trackList": [{"x": 1}, "y"]}}}}}}
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    with pytest.raises(SpotifyError) as caught:
        parse_embed(html, ID)
    assert caught.value.kind == "changed"


def test_an_empty_playlist_is_not_an_error():
    data = {
        "props": {"pageProps": {"state": {"data": {"entity": {"name": "Empty", "trackList": []}}}}}
    }
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    assert parse_embed(html, ID).tracks == ()


def test_hostile_values_are_shortened_and_typechecked():
    track = {
        "uri": "spotify:track:3sK8wGT43QFpWrvNQsrQya",
        "title": "T" * 5000,
        "subtitle": 42,
        "duration": True,
        "entityType": "track",
    }
    data = {"props": {"pageProps": {"state": {"data": {"entity": {"trackList": [track]}}}}}}
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    got = parse_embed(html, ID).tracks[0]
    assert len(got.title) == 300
    assert got.artists == ()
    assert got.duration is None


def test_song_count_and_album_come_from_the_meta_tags():
    assert parse_song_count(page("playlist_head.html")) == 500
    assert parse_song_count("<html></html>") is None
    assert parse_album(page("track_head.html")) == "DeBÍ TiRAR MáS FOToS"
    assert (
        parse_album('<meta property="og:description" content="A · B · C · Song · 2020"/>')
        == "B · C"
    )
    assert parse_album('<meta property="og:description" content="Lied von A"/>') == ""
    assert parse_album("") == ""


class FakeFetcher:
    def __init__(self, pages: dict[str, str | FetchError]):
        self.pages = pages
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url, **options):
        self.calls.append((url, options))
        for path, body in self.pages.items():
            if url.endswith(path):
                if isinstance(body, FetchError):
                    raise body
                data = body.encode()
                return Fetched(url, "text/html", data, len(data))
        raise AssertionError(f"unexpected {url}")


def test_the_reader_asks_only_open_spotify_with_the_safe_options():
    fetcher = FakeFetcher({f"/embed/playlist/{ID}": page("embed_playlist.html")})
    got = SpotifyReader(fetcher).playlist(ID)
    assert len(got.tracks) == 3
    url, options = fetcher.calls[0]
    assert url == f"https://open.spotify.com/embed/playlist/{ID}"
    assert options["require_https"] is True
    assert options["max_redirects"] == 0
    assert options["allow_host"]("open.spotify.com")
    assert not options["allow_host"]("open.spotify.com.evil.example")
    assert options["kind"] == "page"
    assert options["max_bytes"] <= 1_000_000


def test_a_full_embed_asks_the_playlist_page_for_its_real_size():
    tracks = [
        {"uri": f"spotify:track:{i:022d}", "title": f"T{i}", "subtitle": "A", "duration": 1000}
        for i in range(100)
    ]
    data = {
        "props": {
            "pageProps": {"state": {"data": {"entity": {"name": "Big", "trackList": tracks}}}}
        }
    }
    embed = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    fetcher = FakeFetcher(
        {f"/embed/playlist/{ID}": embed, f"/playlist/{ID}": page("playlist_head.html")}
    )
    got = SpotifyReader(fetcher).playlist(ID)
    assert (len(got.tracks), got.total, got.truncated) == (100, 500, True)
    assert fetcher.calls[1][1]["truncate"] is True


def test_a_missing_size_does_not_fail_the_import():
    tracks = [
        {"uri": f"spotify:track:{i:022d}", "title": f"T{i}", "subtitle": "A", "duration": 1000}
        for i in range(100)
    ]
    data = {
        "props": {
            "pageProps": {"state": {"data": {"entity": {"name": "Big", "trackList": tracks}}}}
        }
    }
    embed = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    fetcher = FakeFetcher(
        {f"/embed/playlist/{ID}": embed, f"/playlist/{ID}": FetchError("network", "down")}
    )
    got = SpotifyReader(fetcher).playlist(ID)
    assert len(got.tracks) == 100
    assert got.total is None


def test_network_errors_and_404s_are_readable():
    down = FakeFetcher({f"/embed/playlist/{ID}": FetchError("network", "down")})
    with pytest.raises(SpotifyError) as caught:
        SpotifyReader(down).playlist(ID)
    assert caught.value.kind == "network"
    gone = FakeFetcher({f"/embed/playlist/{ID}": FetchError("http", "gone", status=404)})
    with pytest.raises(SpotifyError) as caught:
        SpotifyReader(gone).playlist(ID)
    assert caught.value.kind == "not_found"


def test_the_album_of_a_track_is_best_effort():
    track = "3sK8wGT43QFpWrvNQsrQya"
    ok = FakeFetcher({f"/track/{track}": page("track_head.html")})
    assert SpotifyReader(ok).album(track) == "DeBÍ TiRAR MáS FOToS"
    down = FakeFetcher({f"/track/{track}": FetchError("network", "down")})
    assert SpotifyReader(down).album(track) == ""
    assert SpotifyReader(ok).album("not an id") == ""
    assert ok.calls[0][1]["truncate"] is True
