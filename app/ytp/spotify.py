"""Reading a public Spotify playlist without the Spotify API (issue #162).

**Unofficial, and it can break.** Spotify's Web API no longer gives the tracks of other people's
playlists to an app without a Premium owner (February 2026), and the owner has no Premium, so the
playlist is read from the page Spotify itself serves for its embedded player,
`https://open.spotify.com/embed/playlist/<id>`. That page carries a JSON document (`__NEXT_DATA__`)
with the playlist's name and its tracks. Spotify may change it at any time; then the import says so
(`SpotifyError("changed", ...)`) and nothing else breaks. The nightly network test
(`tests/network/test_spotify_live.py`) shows such a change in night-watch.

What the page gives, measured on 2026-12-11:

* **At most 100 tracks**, however long the playlist is. The playlist's real size is not in the
  embed; the playlist's own page has it in `<meta name="music:song_count">` (read from its first
  bytes only), so the import can say "only the first 100 of 500 tracks could be read".
* Per track: id, title, the artists as one text ("A, B"), the duration in milliseconds. No album
  and no ISRC. The album comes from the track's own page, `<meta property="og:description">`
  ("Artist · Album · Song · 2025"), read from its first bytes, best effort: a track without one is
  filed by what YouTube says, else as a single.
* A playlist that is private, deleted or editorial answers with a 404 page: "not found or
  private". Only public playlists work; nothing here logs in.

Safety: the host is fixed (`open.spotify.com`, https, every redirect hop checked by the shared
`SafeFetcher`), the id is checked before it is put into an address, sizes and time are limited and
the JSON is untrusted: every value is type-checked and shortened, nothing is executed or followed.
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .safefetch import FetchError

logger = logging.getLogger(__name__)

HOST = "open.spotify.com"
EMBED_LIMIT = 100  # what the embed page lists, measured (see the module text)
MAX_TRACKS = 200
MAX_TEXT = 300
PAGE_BYTES = 1_000_000  # the embed page is about 155 kB
HEAD_BYTES = 49_152  # the <meta> tags of a playlist or track page are in the first 20 kB
FETCH_SECONDS = 15.0
CHANGED = "Spotify changed its page, the playlist could not be read."

_ID = re.compile(r"[A-Za-z0-9]{22}")
_LOCALE = re.compile(r"intl-[a-z]{2,3}(?:-[A-Za-z]{2,4})?")
_NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.DOTALL
)
_TRACK_URI = re.compile(r"spotify:track:([A-Za-z0-9]{22})")
_META = re.compile(r"<meta\s+[^>]*>", re.IGNORECASE)
_ATTRIBUTE = re.compile(r'([a-zA-Z:_-]+)\s*=\s*"([^"]*)"')


class SpotifyError(Exception):
    """`kind`: invalid (not a playlist link), not_found (private, deleted, editorial), changed
    (the page is not what it was), network (Spotify did not answer)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class SpotifyTrack:
    track_id: str
    title: str
    artists: tuple[str, ...]  # the names as the page lists them, in order
    duration: float | None  # seconds
    album: str = ""  # "" = not known


@dataclass(frozen=True)
class SpotifyPlaylist:
    playlist_id: str
    name: str
    owner: str
    tracks: tuple[SpotifyTrack, ...] = field(default_factory=tuple)
    total: int | None = None  # the playlist's real size when its page said so

    @property
    def truncated(self) -> bool:
        """Spotify showed fewer tracks than the playlist has."""
        return self.total is not None and self.total > len(self.tracks)


def parse_playlist_link(text: str) -> str:
    """The playlist id of `https://open.spotify.com/playlist/<id>` (also `/embed/playlist/<id>` and
    a language prefix such as `/intl-de/`; a query like `?si=` is ignored). Anything else, another
    host, a user or an album link is `SpotifyError("invalid")`."""
    invalid = SpotifyError(
        "invalid", "This is not a Spotify playlist link (open.spotify.com/playlist/...)."
    )
    if not isinstance(text, str) or len(text) > 500:
        raise invalid
    try:
        parts = urlsplit(text.strip())
        port = parts.port
    except ValueError:
        raise invalid from None
    if parts.scheme != "https" or parts.hostname != HOST or port is not None or parts.username:
        raise invalid
    segments = [s for s in parts.path.split("/") if s]
    if segments and _LOCALE.fullmatch(segments[0]):
        segments = segments[1:]
    if segments and segments[0] == "embed":
        segments = segments[1:]
    if len(segments) != 2 or segments[0] != "playlist" or not _ID.fullmatch(segments[1]):
        raise invalid
    return segments[1]


def _text(value: object) -> str:
    return " ".join(value.split())[:MAX_TEXT] if isinstance(value, str) else ""


def _next_data(page: str) -> dict:
    found = _NEXT_DATA.search(page)
    if found is None:
        raise SpotifyError("changed", CHANGED)
    try:
        data = json.loads(found.group(1))
    except ValueError:
        raise SpotifyError("changed", CHANGED) from None
    if not isinstance(data, dict):
        raise SpotifyError("changed", CHANGED)
    return data


def parse_embed(page: str, playlist_id: str) -> SpotifyPlaylist:
    """The playlist of an embed page. `not_found` for Spotify's 404 page, `changed` for any page
    that is not shaped as expected."""
    data = _next_data(page)
    props = data.get("props")
    page_props = props.get("pageProps") if isinstance(props, dict) else None
    if not isinstance(page_props, dict):
        raise SpotifyError("changed", CHANGED)
    if page_props.get("status") == 404:
        raise SpotifyError(
            "not_found",
            "This playlist was not found. Only public playlists can be read: a private or "
            "deleted one, or one made by Spotify itself, cannot.",
        )
    state = page_props.get("state")
    entity = state.get("data", {}).get("entity") if isinstance(state, dict) else None
    if not isinstance(entity, dict) or not isinstance(entity.get("trackList"), list):
        raise SpotifyError("changed", CHANGED)
    tracks = []
    for item in entity["trackList"][:MAX_TRACKS]:
        track = _track(item)
        if track is not None:
            tracks.append(track)
    if entity["trackList"] and not tracks:
        raise SpotifyError("changed", CHANGED)  # tracks were listed but none could be read
    return SpotifyPlaylist(
        playlist_id=playlist_id,
        name=_text(entity.get("name")) or _text(entity.get("title")) or "Spotify playlist",
        owner=_text(entity.get("subtitle")),
        tracks=tuple(tracks),
    )


def _track(item: object) -> SpotifyTrack | None:
    if not isinstance(item, dict):
        return None
    if item.get("entityType", "track") != "track":  # a podcast episode
        return None
    uri = item.get("uri")
    found = _TRACK_URI.fullmatch(uri) if isinstance(uri, str) else None
    title = _text(item.get("title"))
    if found is None or not title:
        return None
    artists = tuple(a for a in (_text(p) for p in _text(item.get("subtitle")).split(",")) if a)
    ms = item.get("duration")
    duration = (
        ms / 1000 if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0 else None
    )
    return SpotifyTrack(found[1], title, artists, duration)


def _meta_tags(head: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for tag in _META.findall(head):
        attrs = dict(_ATTRIBUTE.findall(tag))
        key = attrs.get("property") or attrs.get("name")
        if key and "content" in attrs and key not in tags:
            tags[key] = html.unescape(attrs["content"])
    return tags


def parse_song_count(head: str) -> int | None:
    value = _meta_tags(head).get("music:song_count", "")
    return int(value) if value.isdigit() and int(value) <= 100_000 else None


def parse_album(head: str) -> str:
    """The album from a track page's description ("Artist · Album · Song · 2025"), or ""."""
    description = _meta_tags(head).get("og:description", "")
    parts = [p.strip() for p in description.split("·")]
    if len(parts) < 4 or parts[-2] != "Song":
        return ""
    return _text(" · ".join(parts[1:-2]))


class SpotifyReader:
    """The network side: `playlist(id)` and `album(track_id)`; `fetcher` is the app SafeFetcher."""

    def __init__(self, fetcher, *, user_agent: str = "youtube-premium"):
        self._fetcher = fetcher
        self._user_agent = user_agent

    def _get(self, path: str, limit: int, *, truncate: bool = False) -> str:
        try:
            fetched = self._fetcher.fetch_bytes(
                f"https://{HOST}{path}",
                kind="page",
                max_bytes=limit,
                deadline_seconds=FETCH_SECONDS,
                require_https=True,
                allow_host=lambda host: host == HOST,
                max_redirects=0,
                user_agent=self._user_agent,
                extra_headers={"Accept-Language": "en"},
                extra_headers_host=HOST,
                truncate=truncate,
            )
        except FetchError as error:
            if error.status in (404, 410):
                raise SpotifyError("not_found", "This Spotify page was not found.") from None
            logger.info("spotify page not read", extra={"kind": error.kind, "status": error.status})
            raise SpotifyError("network", "Spotify did not answer; try again later.") from None
        return fetched.body.decode("utf-8", errors="replace")

    def playlist(self, playlist_id: str) -> SpotifyPlaylist:
        if not _ID.fullmatch(playlist_id):
            raise SpotifyError("invalid", "This is not a Spotify playlist id.")
        result = parse_embed(self._get(f"/embed/playlist/{playlist_id}", PAGE_BYTES), playlist_id)
        total = None
        if len(result.tracks) >= EMBED_LIMIT:  # only then the size matters
            try:
                total = parse_song_count(
                    self._get(f"/playlist/{playlist_id}", HEAD_BYTES, truncate=True)
                )
            except SpotifyError:
                total = None
        return SpotifyPlaylist(result.playlist_id, result.name, result.owner, result.tracks, total)

    def album(self, track_id: str) -> str:
        """The album of a track, or "" (never raises: the album is a nicety)."""
        if not _ID.fullmatch(track_id):
            return ""
        try:
            return parse_album(self._get(f"/track/{track_id}", HEAD_BYTES, truncate=True))
        except SpotifyError:
            return ""


AlbumLookup = Callable[[str], str]
