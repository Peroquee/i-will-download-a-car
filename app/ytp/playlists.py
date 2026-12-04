"""Which pasted addresses name a YouTube playlist we may list, and the rows of known playlists
(issue #156).

Like `parse_video_url`, the parser takes the one thing that matters out of the pasted text, the
playlist id, and everything yt-dlp is given afterwards is rebuilt from it
(`https://www.youtube.com/playlist?list=<id>`): a start time, a tracking tail, the video of a
`watch?v=...&list=...` link are dropped. Only public and unlisted playlists are supported (no
login, no cookies, no workaround):

* `RD...` are YouTube's automatic **mixes** (they have no end and change on every visit);
* `WL` (Watch later), `LL` (Liked videos), `LM` (liked music) and `FL...` (favourites) are
  personal lists that need a login;
* a private playlist cannot be told from its id: the listing says so (`ProbeError` kind
  `private`).

Each refusal has its own `kind` so the page can say which one it was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs

from .youtube import SHORT_HOSTS, VIDEO_ID, WATCH_HOSTS, checked_youtube_url

# Playlists made by people (PL), a channel's uploads and its variants (UU...), and the albums and
# singles of YouTube Music (OLAK5uy_...). Anything else is not a list this feature knows.
LIST_ID = re.compile(r"(PL|UU|OLAK5uy_)[A-Za-z0-9_-]{10,60}")
MIX = re.compile(r"RD[A-Za-z0-9_-]*")
PERSONAL = re.compile(r"(WL|LL|LM|FL[A-Za-z0-9_-]*)")

SINGLES = "Singles"  # the album of a music track that has none; never the playlist's name

MAX_LIST_PARAMETER = 120  # longer than any real id; a long value is never worth a closer look


class InvalidPlaylistUrl(ValueError):
    """The text is not an address of a playlist we can list. `kind` is stable (`invalid`, `mix`,
    `personal`), the message is safe to show."""

    def __init__(self, message: str, kind: str = "invalid"):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class PlaylistRef:
    playlist_id: str

    @property
    def url(self) -> str:
        """The only address ever handed to yt-dlp: rebuilt from the id."""
        return f"https://www.youtube.com/playlist?list={self.playlist_id}"


def validate_playlist_id(value: str) -> str:
    """The id itself (for a route's path): the same rules as an address. Raises
    InvalidPlaylistUrl."""
    if not isinstance(value, str) or len(value) > MAX_LIST_PARAMETER:
        raise InvalidPlaylistUrl("this is not a playlist id")
    if MIX.fullmatch(value):
        raise InvalidPlaylistUrl(
            "this is a YouTube mix (an automatic list that never ends): "
            "open a real playlist instead",
            "mix",
        )
    if PERSONAL.fullmatch(value):
        raise InvalidPlaylistUrl(
            "this is a personal list (Watch later, Liked videos or favourites): "
            "it needs a YouTube login, so only public and unlisted playlists work",
            "personal",
        )
    if not LIST_ID.fullmatch(value):
        raise InvalidPlaylistUrl("this is not a playlist id")
    return value


def parse_playlist_url(text: str) -> PlaylistRef:
    """The playlist a pasted YouTube address names: `youtube.com/playlist?list=`, or a video
    link that carries `list=` (`watch?v=...&list=...`, `youtu.be/<id>?list=...`). Raises
    InvalidPlaylistUrl."""
    parts = checked_youtube_url(text, InvalidPlaylistUrl)
    host = (parts.hostname or "").lower()
    if host not in WATCH_HOSTS and host not in SHORT_HOSTS:
        raise InvalidPlaylistUrl("only youtube.com and youtu.be addresses are accepted")
    on_watch = host in WATCH_HOSTS and parts.path in {"/playlist", "/watch", "/embed/videoseries"}
    on_short = host in SHORT_HOSTS and VIDEO_ID.fullmatch(parts.path.strip("/") or "")
    if not (on_watch or on_short):
        raise InvalidPlaylistUrl("no playlist found in this address")
    values = parse_qs(parts.query).get("list", [])
    if len(values) != 1:
        raise InvalidPlaylistUrl("no playlist found in this address")
    return PlaylistRef(validate_playlist_id(values[0]))


def looks_like_playlist(text: str) -> bool:
    """Does the address carry a `list=` we would try? (The page decides on its own too; this is the
    server's word for the input probe.)"""
    try:
        parse_playlist_url(text)
    except InvalidPlaylistUrl:
        return False
    return True


_TOPIC = re.compile(r"\s*-\s*Topic\s*$", re.IGNORECASE)


def artist_of(channel: str) -> str:
    """The artist behind a YouTube Music channel name: "Daft Punk - Topic" is "Daft Punk" (YouTube
    makes such an automatic channel for every artist it gets music from). Any other name stays as
    it is; a name that is only the suffix stays too, so the result is never empty."""
    stripped = _TOPIC.sub("", channel or "").strip()
    return stripped or (channel or "").strip()
