"""Where each download target belongs (issue #119).

One table for the words a target can have and the library each one means. A new target is one
entry here, not a change in four routes and two workers.

`YOUTUBE_TARGETS` is a mapping because a YouTube video may not go into the torrent/film targets;
`.get(target)` returning None is the refusal.
"""

from __future__ import annotations

TORRENT_TARGETS = ("movies", "series", "audiobooks", "music")
YOUTUBE_TARGETS = {"video": "video", "podcast": "podcast", "music": "music"}
DIRECT_TARGETS = ("movies", "series", "audiobooks", "music", "video")
# Every target a search source may suggest; the order is the one the forms use.
TARGETS = ("movies", "series", "audiobooks", "music", "podcast", "video")
# The library folder (Settings.library_dirs key) a filed download goes into.
LIBRARY_KEYS = {
    "movies": "movies",
    "series": "series",
    "audiobooks": "audiobooks",
    "music": "music",
    "podcast": "podcasts",
    "video": "youtube",
}
