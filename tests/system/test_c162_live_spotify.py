"""Spotify's public embed page against the real thing (issue #162, the nightly network run).

    YTP_NETWORK_TESTS=1 pytest tests/system/test_c162_live_spotify.py

The unit tests read recorded pages (`tests/fixtures/spotify/`). This is what they cannot say: that
Spotify still serves the playlist in the shape `ytp.spotify` parses. The import is unofficial and
reads a page Spotify may change at any time; when that happens this test fails in the nightly run
and night-watch shows it, long before a person tries a playlist. One playlist, one track page, a
few requests, gentle on purpose.

The playlist is a long-lived public one of a normal user ("500 Greatest Songs Of All Time", 500
tracks): if it is ever deleted this test fails with `not_found`: pick another public playlist of
more than 100 tracks and change `PLAYLIST`.
"""

from __future__ import annotations

import os

import pytest

from ytp.safefetch import SafeFetcher
from ytp.spotify import EMBED_LIMIT, SpotifyReader

pytestmark = [
    pytest.mark.network,
    pytest.mark.nightly,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs internet)",
    ),
]

PLAYLIST = "5Rrf7mqN8uus2AaQQQNdc1"


def test_the_embed_page_still_gives_the_tracks_of_a_public_playlist():
    playlist = SpotifyReader(SafeFetcher()).playlist(PLAYLIST)
    assert playlist.name
    assert len(playlist.tracks) == EMBED_LIMIT, "the embed shows 100 tracks of a longer playlist"
    for track in playlist.tracks[:10]:
        assert len(track.track_id) == 22
        assert track.title
        assert track.artists
        assert track.duration is not None
        assert 30 < track.duration < 3600
    assert playlist.total is not None
    assert playlist.total > EMBED_LIMIT
    assert playlist.truncated


def test_a_track_page_still_names_its_album():
    playlist = SpotifyReader(SafeFetcher()).playlist(PLAYLIST)
    reader = SpotifyReader(SafeFetcher())
    albums = [reader.album(track.track_id) for track in playlist.tracks[:3]]
    assert any(albums), albums
