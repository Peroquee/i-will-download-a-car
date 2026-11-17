"""The one target table (issue #119): every target names a library, and the route tables agree."""

from __future__ import annotations

from ytp.config import LIBRARY_VARS
from ytp.targets import DIRECT_TARGETS, LIBRARY_KEYS, TARGETS, TORRENT_TARGETS, YOUTUBE_TARGETS


def test_every_target_has_a_library():
    assert set(TARGETS) == set(LIBRARY_KEYS)
    assert LIBRARY_KEYS == {
        "movies": "movies",
        "series": "series",
        "audiobooks": "audiobooks",
        "music": "music",
        "podcast": "podcasts",
        "video": "youtube",
    }
    assert set(LIBRARY_KEYS.values()) == set(LIBRARY_VARS)


def test_the_route_tables_are_exactly_the_targets_they_accept():
    assert TORRENT_TARGETS == ("movies", "series", "audiobooks", "music")
    assert DIRECT_TARGETS == ("movies", "series", "audiobooks", "music", "video")
    assert YOUTUBE_TARGETS == {"video": "video", "podcast": "podcast", "music": "music"}
