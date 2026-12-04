"""Filing a YouTube track into the music library (issue #36).

    <DATA_ROOT>/<MEDIA_DIR_MUSIC>/<artist>/<album>/<title>.<ext>

the layout the torrent organizer uses for music (`organizer.py`: `Musik/Artist/Album/files`), so a
track from YouTube and an album from a torrent sit side by side, and Jellyfin's music library reads
both. Artist, album and title are the names the user confirmed, already through
`safe_path_component`; the title is shortened if the file name would be too long. Nothing is
overwritten (`file_into`).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .metadata import sanitize_name
from .playlists import SINGLES, artist_of
from .podcasts import MAX_NAME_BYTES, file_into


def track_filename(title: str, extension: str) -> str:
    """`<title>.<ext>`, the title shortened so the name (with room for ` (99)`) fits."""
    room = MAX_NAME_BYTES - len((extension + " (99)").encode())
    shortened = sanitize_name(title, "Track")
    while len(shortened.encode()) > room:
        shortened = shortened[:-1]
    return f"{shortened.rstrip() or 'Track'}{extension}"


def place_track(
    source: Path, library: Path, artist: str, album: str, title: str, extension: str
) -> Path:
    """Move a finished download into `<library>/<artist>/<album>/` and return the final path."""
    return file_into(source, library, (artist, album), track_filename(title, extension))


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _first_artist(info: Mapping[str, Any]) -> str:
    """The main artist YouTube Music names (`artists` is a list, `artist` a "A, B" text)."""
    artists = info.get("artists")
    if isinstance(artists, list) and artists and _text(artists[0]):
        return _text(artists[0])
    return _text(info.get("artist")).split(",")[0].strip()


def names_from_info(
    artist: str, album: str, title: str, video_id: str, info: Mapping[str, Any]
) -> tuple[str, str, str]:
    """The artist, album and track a track **of a playlist** is filed under (#156), from what
    YouTube Music itself says (`artist`, `album`, `track`) where the names are still the ones the
    page suggested; a name the person changed in the dialog is never touched.

    * The suggested artist is the video's channel without " - Topic": it becomes yt-dlp's `artist`.
    * The suggested album is `Singles`: it becomes yt-dlp's `album` where there is one. The
      playlist's own name is never an album.
    * The suggested title is the video's title: it becomes yt-dlp's `track`.
    Everything goes through `sanitize_name`, so a name can never leave its folder.
    """
    channel = _text(info.get("channel")) or _text(info.get("uploader"))
    own_artist = _first_artist(info)
    if own_artist and artist == sanitize_name(artist_of(channel), artist):
        artist = sanitize_name(own_artist, artist)
    own_album = _text(info.get("album"))
    if own_album and album == SINGLES:
        album = sanitize_name(own_album, album)
    own_track = _text(info.get("track"))
    if own_track and title == sanitize_name(_text(info.get("title")), video_id):
        title = sanitize_name(own_track, title)
    return artist, album, title
