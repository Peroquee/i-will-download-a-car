"""The Pirate Bay as a search source, for testing the search pipeline.

!!! LEGAL WARNING !!!
Only download content from The Pirate Bay that you are legally allowed to download: Linux and
other free-software images, public-domain films and recordings, Creative-Commons works and the
like. The Pirate Bay states no licence for anything; every hit must be checked by hand before
it is downloaded (no hit carries a licence since #121, so the only warning on the page is this
source's label). BitTorrent
always uploads while it downloads, so fetching a copyrighted work means distributing it; in
Germany that regularly leads to expensive cease-and-desist letters (Abmahnungen), even when the VPN
killswitch fails for only a moment. This source is OFF by default; an admin switches it on.

The adapter asks only the JSON API that the site's own front end uses, never its HTML pages:

* search: `GET https://apibay.org/q.php?q=<query>&cat=` - a JSON list of up to 100 torrents
  (`id`, `name`, `info_hash`, `size`, `seeders`, `leechers`, `num_files`, `added`, `category`,
  `imdb`, all as strings). An empty search is NOT an empty list but one placeholder entry with
  `id "0"` and the name "No results returned"; it is filtered out here.
* resolve: `GET https://apibay.org/t.php?id=<id>` - the one torrent again, so a result can still
  be downloaded after a restart. A hit that is still in the recent-search memory is resolved
  from that raw entry instead, so a bulk download does not make one request per hit.

The API pages nothing: one search answers with every hit at once. The service asks for pages of
`limit` hits from `offset`; the adapter cuts that page out of the answer (`SPEC.max_hits` = 100)
and keeps the parsed answer of a query for ten minutes (in memory, keyed by a hash of the query,
at most 20 queries), so paging through one search asks the API once, not once per page.

**Downloading.** There is no .torrent file. The magnet link is built HERE from the validated
40-hex `info_hash`, the sanitised name and a fixed list of public trackers - nothing of the
answer goes into it unchecked. `search_download.check_plan()` then validates it again with
`infohash_from_magnet()`; from there it runs like every other magnet: qBittorrent behind the VPN
killswitch, then the normal Jellyfin library.

**Fairness.** One request per second (`burst=1`), the service's ten-minute cache, an honest
User-Agent. A `429` sets an adapter-wide cooldown (the `Retry-After` header when present, at
least 30 seconds and at most an hour); until it expires, uncached searches and resolves answer
with a clear "try again in N seconds" warning instead of asking apibay again. Other failures
become a `SourceError` warning; nothing is retried automatically.

**Posters (#145).** The answer's `imdb` field is untrusted and only used to build a server-side
`ThumbnailRef` for a film or series hit; the adapter never calls TMDb and never puts a picture
address on a result. `main.py` wires the resolver only when `TMDB_READ_TOKEN` is set; without it
the refs are cleared and the compact rows stay.

**Untrusted answers.** Every field is treated as hostile: titles with markup stay text, over-long
or non-text values are dropped, ids and hashes of the wrong shape are skipped, non-UTF-8 answers
become a `SourceError`. No exception of another type escapes `search()` or `resolve()`.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from ... import __version__
from ...metadata import MIN_YEAR, sanitize_name
from ..base import (
    DownloadPlan,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
    ThumbnailRef,
    validate_item_id,
)
from ._http import get_json

if TYPE_CHECKING:  # no import at runtime: `ytp.search.__init__` imports this module
    from .. import AdapterContext

NAME = "piratebay"
LABEL = "The Pirate Bay (nur legale Inhalte!)"
HOMEPAGE = "https://thepiratebay.org"
API_DOCS = "https://apibay.org/q.php?q=ubuntu"  # undocumented; the front end's own JSON API
TERMS_URL = "https://thepiratebay.org/policy"
REPO_URL = "https://github.com/Peroquee/i-will-download-a-car"
USER_AGENT = f"youtube-premium/{__version__} (+{REPO_URL})"

SEARCH_URL = "https://apibay.org/q.php"
TORRENT_URL = "https://apibay.org/t.php"
DESCRIPTION_URL = "https://thepiratebay.org/description.php"

MAX_HITS = 100  # the API answers with at most 100 torrents and has no paging
MAX_ID = 12
MAX_TITLE = 500
MAX_SIZE = 10**15
ANSWER_TTL = 600.0  # seconds; the same ten minutes as the service's page cache
ANSWER_CACHE_SIZE = 20
TORRENT_CACHE_SIZE = 2000  # recent raw entries, so a download does not need `/t.php` again

ID = re.compile(r"[1-9][0-9]{0,11}")
IMDB_ID = re.compile(r"tt[0-9]{7,10}")
INFO_HASH = re.compile(r"[0-9A-Fa-f]{40}")
ZERO_HASH = "0" * 40

# Public open trackers the site's own magnet links carry, so a fresh torrent finds peers before
# DHT does. Fixed here: nothing from an answer is ever put into a magnet link unchecked.
TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
)

# apibay's category numbers -> the library a hit suggests (the user can always change it).
CATEGORY_TARGETS: dict[str, str] = {
    "101": "music",
    "102": "audiobooks",
    "104": "music",  # FLAC
    "201": "movies",
    "202": "movies",  # DVDR
    "205": "series",
    "207": "movies",  # HD movies
    "208": "series",  # HD TV
    "209": "movies",  # 3D
    "211": "movies",  # UHD movies
    "212": "series",  # UHD TV
}

# Four digits that may be a release year. A resolution token is not one: `1920x1080`,
# `2048x1080`, `1280x1920` (an `x` next to a picture height) and `2000p`/`1920i` (a scan-mode
# suffix). A codec after an `x` (`2008x264`) stays a year.
YEAR_RE = re.compile(
    r"(?<![0-9])(?<![0-9][xX])((?:19|20)[0-9]{2})"
    r"(?![0-9]|[xX](?:[4-9][0-9]{2}|[1-9][0-9]{3})(?![0-9])|[pPiI](?![A-Za-z]))"
)
EPISODE_RE = re.compile(r"\bS([0-9]{1,2})(?:E([0-9]{1,3}))?\b", re.IGNORECASE)
SEPARATORS = re.compile(r"[._]+")

SPEC = SourceSpec(
    name=NAME,
    label=LABEL,
    homepage=HOMEPAGE,
    api_docs=API_DOCS,
    legal_basis=(
        "WARNING: The Pirate Bay states no licence. Only content that may legally be downloaded "
        "(free software, public domain, Creative Commons) may be fetched through this source; "
        "BitTorrent also uploads, so a copyrighted work would be distributed. Every hit must be "
        "checked by hand. For testing; off by default."
    ),
    terms_url=TERMS_URL,
    rate_limit_per_second=1.0,
    user_agent=USER_AGENT,
    # Only the item pages are links; downloads are magnet links built here (no host involved).
    allowed_hosts=("thepiratebay.org", "apibay.org"),
    kinds=("torrent",),
    default_target="movies",
    enabled_by_default=False,
    burst=1,
    max_hits=MAX_HITS,
    # Optional TMDb posters (#145). The search answer carries no picture address; the adapter
    # only writes a `ThumbnailRef` and main.py wires the resolver when TMDB_READ_TOKEN is set.
    thumbnail_hosts=("image.tmdb.org",),
    thumbnail_provider="tmdb",
)


def search_url(query: str) -> str:
    return f"{SEARCH_URL}?{urlencode([('q', query), ('cat', '')])}"


def resolve_url(torrent_id: str) -> str:
    return f"{TORRENT_URL}?{urlencode([('id', torrent_id)])}"


def page_url(torrent_id: str) -> str:
    return f"{DESCRIPTION_URL}?{urlencode([('id', torrent_id)])}"


def _raw_text(value: object, limit: int) -> str:
    """A usable, trimmed text or "" - never raises, however odd the value."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > limit:
        return ""
    if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in text):
        return ""
    if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        return ""
    return text


def _text(value: object, limit: int) -> str:
    text = _raw_text(value, limit)
    return " ".join(text.split()) if text else ""


def _positive_int(
    value: object,
    maximum: int = MAX_SIZE,
    *,
    allow_zero: bool = False,
    allow_float: bool = True,
) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not allow_float:
            return None
        try:
            number = int(value)
        except (ValueError, OverflowError):
            return None
    elif isinstance(value, str):
        text = value.strip()
        if not (text.isascii() and text.isdigit()) or len(text) > 20:
            return None
        number = int(text)
    else:
        return None
    if allow_zero:
        return number if 0 <= number <= maximum else None
    return number if 0 < number <= maximum else None


def _torrent_id(value: object) -> str:
    text = _text(value, MAX_ID)
    return text if ID.fullmatch(text) else ""


def _info_hash(value: object) -> str:
    text = _text(value, 40)
    if not INFO_HASH.fullmatch(text) or text == ZERO_HASH:
        return ""
    return text.lower()


def _imdb_id(value: object) -> str:
    """The answer's `imdb` field as a validated id, or "" for anything else (untrusted)."""
    text = _text(value, 12).lower()
    return text if text and IMDB_ID.fullmatch(text) else ""


def _year_match(name: str) -> re.Match[str] | None:
    """The release year in a torrent name, as the ONE match both the year and the title use.

    Only a year the metadata form accepts (MIN_YEAR..next year) counts. The last such year after
    the first character wins, so a title that carries a year ("Wonder Woman 1984", "Death Race
    2000") keeps it and the release year after it is used; a name that holds nothing but a
    leading year uses that one.
    """
    latest = datetime.now(UTC).year + 1
    matches = [
        match
        for match in YEAR_RE.finditer(SEPARATORS.sub(" ", name))
        if MIN_YEAR <= int(match.group(1)) <= latest
    ]
    non_leading = [match for match in matches if match.start() > 0]
    if non_leading:
        return non_leading[-1]
    return matches[0] if matches else None


def _year(name: str) -> int | None:
    match = _year_match(name)
    return int(match.group(1)) if match is not None else None


def _clean_title(name: str) -> str:
    """'Some.Film.2008.1080p.x264' -> 'Some Film': separators to spaces, cut at year/episode.

    The title is cut only at the year `_year()` returns, never at another four-digit token.
    """
    text = SEPARATORS.sub(" ", name)
    cut = len(text)
    for match in (_year_match(name), EPISODE_RE.search(text)):
        if match is not None and 0 < match.start() < cut:
            cut = match.start()
    return (
        " ".join(
            text[:cut]
            .replace("(", " ")
            .replace(")", " ")
            .replace("[", " ")
            .replace("]", " ")
            .split()
        )
        or name
    )


def _suggestion(name: str, category: str, fallback: str) -> tuple[str, dict[str, Any]]:
    """The library a hit suggests and the metadata fields prefilled for it."""
    target = CATEGORY_TARGETS.get(category, SPEC.default_target)
    title = sanitize_name(_clean_title(name), fallback)
    metadata: dict[str, Any] = {"title": title}
    if target in ("movies", "series"):
        episode = EPISODE_RE.search(SEPARATORS.sub(" ", name))
        if episode is not None:
            target = "series"
            metadata["season"] = [int(episode.group(1))]
            number = int(episode.group(2)) if episode.group(2) else 0
            if number >= 1:  # the form refuses episode 0; such a hit stays a season pack
                metadata["episode"] = number
        if target == "movies":  # the series form has no year field
            year = _year(name)
            if year is not None:
                metadata["year"] = year
    elif target in ("music", "audiobooks"):
        left, sep, right = SEPARATORS.sub(" ", name).partition(" - ")
        who = sanitize_name(" ".join(left.split()), "") if sep else ""
        what = sanitize_name(_clean_title(right), fallback) if sep else title
        key = "artist" if target == "music" else "author"
        other = "album" if target == "music" else "title"
        metadata = {key: who or "Unbekannt", other: what}
    return target, metadata


def _thumbnail_ref(
    name: str, target: str, metadata: dict[str, Any], raw_imdb: object
) -> ThumbnailRef | None:
    """A lazy TMDb lookup key for a film or series hit, or None (#145).

    The release name gives the title; a year is used when the name has one (for a series it
    may be an episode's air year, so TMDb treats it as a ranking hint, not a filter). A film
    without an IMDb id still needs a year; a series title can be looked up without one.
    """
    if target not in ("movies", "series"):
        return None
    title = metadata.get("title")
    if not isinstance(title, str):
        title = ""
    year = metadata.get("year") if target == "movies" else _year(name)
    if not isinstance(year, int) or isinstance(year, bool):
        year = None
    imdb_id = _imdb_id(raw_imdb)
    if not imdb_id:
        if not title:
            return None
        if target == "movies" and year is None:
            return None
    try:
        return ThumbnailRef(
            provider="tmdb",
            kind="series" if target == "series" else "movie",
            imdb_id=imdb_id,
            title=title,
            year=year,
        )
    except ValueError:  # a hostile or unusable value never takes the result down
        return None


def _result(entry: object) -> SearchResult | None:
    """One API torrent as a result, or None when it cannot be shown safely."""
    if not isinstance(entry, dict):
        return None
    torrent_id = _torrent_id(entry.get("id"))
    if not torrent_id or not _info_hash(entry.get("info_hash")):
        return None  # also the "No results returned" placeholder (id "0", zero hash)
    title = _text(entry.get("name"), MAX_TITLE)
    if not title:
        return None
    category = _text(entry.get("category"), 4)
    target, metadata = _suggestion(title, category, torrent_id)
    added = _positive_int(entry.get("added"), 10**11)
    thumbnail_ref = _thumbnail_ref(title, target, metadata, entry.get("imdb"))
    return SearchResult(
        source=NAME,
        item_id=torrent_id,
        title=title,
        page_url=page_url(torrent_id),
        size_bytes=_positive_int(entry.get("size")),
        duration_s=None,
        kind="torrent",
        suggested_target=target,
        suggested_metadata=metadata,
        published=added,
        seeders=_positive_int(entry.get("seeders"), 10**9, allow_zero=True, allow_float=False),
        leechers=_positive_int(entry.get("leechers"), 10**9, allow_zero=True, allow_float=False),
        thumbnail_ref=thumbnail_ref,
        thumbnail_shape="poster" if thumbnail_ref is not None else "wide",
    )


def _entries(payload: object) -> list[Any]:
    if not isinstance(payload, list):
        raise SourceError("The Pirate Bay sent an answer this app does not understand")
    return payload


def parse_search(payload: object) -> list[SearchResult]:
    """Every usable torrent of a search answer, in the API's order (at most MAX_HITS)."""
    results: list[SearchResult] = []
    for entry in _entries(payload)[: MAX_HITS * 2]:
        result = _result(entry)
        if result is not None:
            results.append(result)
            if len(results) >= MAX_HITS:
                break
    return results


def magnet_link(info_hash: str, name: str) -> str:
    """A single-line magnet link built from a validated hash, a sanitised name and TRACKERS."""
    params = [f"xt=urn:btih:{info_hash.lower()}", f"dn={quote(name, safe='')}"]
    params.extend(f"tr={quote(tracker, safe='')}" for tracker in TRACKERS)
    return "magnet:?" + "&".join(params)


def _plan(entry: object, torrent_id: str) -> DownloadPlan:
    if not isinstance(entry, dict):
        raise SourceError("The Pirate Bay sent an answer this app does not understand")
    if _torrent_id(entry.get("id")) != torrent_id:
        raise SourceError("The Pirate Bay does not know this torrent; please search again")
    info_hash = _info_hash(entry.get("info_hash"))
    if not info_hash:
        raise SourceError("The Pirate Bay sent no usable info hash for this torrent")
    title = _text(entry.get("name"), MAX_TITLE)
    title = sanitize_name(title, torrent_id) if title else torrent_id
    return DownloadPlan(
        kind="torrent",
        url=magnet_link(info_hash, title),
        title=title,
        size_bytes=_positive_int(entry.get("size")),
    )


class PirateBayAdapter:
    """The `SourceAdapter` for `ytp.search.REGISTRY`; all HTTP goes through the shared fetcher."""

    spec = SPEC

    def __init__(self, context: AdapterContext):
        self._fetcher = context.fetcher
        self._lock = threading.Lock()
        # query hash -> (expires at, every hit of the answer); never the query itself
        self._answers: dict[str, tuple[float, list[SearchResult]]] = {}
        # item id -> (expires at, the raw API entry of a recent search). A download of a hit that
        # is still in this map needs no `/t.php` request; that request is what a bulk download
        # used to repeat for every hit and what made apibay answer 429.
        self._torrents: dict[str, tuple[float, dict[str, Any]]] = {}
        # After a 429, stop asking apibay until this monotonic time. Its Cloudflare edge limits
        # the shared VPN address, not one query; retrying immediately only extends the block.
        self._cooldown_until = 0.0

    def _check_cooldown(self) -> None:
        now = time.monotonic()
        with self._lock:
            until = self._cooldown_until
        if now < until:
            wait = max(1, int(until - now + 0.999))
            raise SourceError(
                f"The Pirate Bay is rate-limiting this connection; try again in {wait} seconds",
                status=429,
                retry_after=until - now,
            )

    def _request_json(self, url: str, deadline: float) -> Any:
        """One API request with the site's 429 cooldown (Retry-After when it gives one)."""
        self._check_cooldown()
        try:
            return get_json(self._fetcher, url, user_agent=USER_AGENT, deadline=deadline)
        except SourceError as error:
            if error.status != 429:
                raise
            delay = float(error.retry_after or 60.0)
            delay = max(30.0, min(delay, 3600.0))
            with self._lock:
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + delay)
            seconds = int(delay + 0.999)
            raise SourceError(
                f"The Pirate Bay is rate-limiting this connection; try again in {seconds} seconds",
                status=429,
                retry_after=delay,
            ) from None

    def _all_hits(self, query: str, deadline: float) -> list[SearchResult]:
        """Every hit of one query: from the ten-minute memory, else one request to the API."""
        key = hashlib.sha256(query.casefold().encode("utf-8", "surrogatepass")).hexdigest()
        now = time.monotonic()
        with self._lock:
            kept = self._answers.get(key)
            if kept is not None and kept[0] > now:
                return kept[1]
        payload = self._request_json(search_url(query), deadline)
        entries = _entries(payload)
        hits = parse_search(payload)
        stored_at = time.monotonic()
        with self._lock:
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                torrent_id = _torrent_id(entry.get("id"))
                if torrent_id and _info_hash(entry.get("info_hash")):
                    self._torrents[torrent_id] = (stored_at + ANSWER_TTL, entry)
            for old_id in [
                item_id for item_id, (expires, _) in self._torrents.items() if expires <= stored_at
            ]:
                del self._torrents[old_id]
            while len(self._torrents) > TORRENT_CACHE_SIZE:
                del self._torrents[next(iter(self._torrents))]
            for old_key in [k for k, (expires, _) in self._answers.items() if expires <= now]:
                del self._answers[old_key]
            while len(self._answers) >= ANSWER_CACHE_SIZE:
                del self._answers[next(iter(self._answers))]
            self._answers[key] = (stored_at + ANSWER_TTL, hits)
        return hits

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        try:
            wanted = max(0, min(int(limit), MAX_HITS))
            start = max(0, int(offset))
        except (TypeError, ValueError, OverflowError):
            wanted, start = 0, 0
        if wanted == 0 or start >= MAX_HITS:
            return SearchList(more=False)
        hits = self._all_hits(query, deadline)
        return SearchList(hits[start : start + wanted], more=start + wanted < len(hits))

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        wanted = validate_item_id(item_id)
        if not ID.fullmatch(wanted):
            raise InvalidItemId("this Pirate Bay torrent id has the wrong shape")
        now = time.monotonic()
        with self._lock:
            kept = self._torrents.get(wanted)
            if kept is not None and kept[0] > now:
                return _plan(kept[1], wanted)
        payload = self._request_json(resolve_url(wanted), deadline)
        return _plan(payload, wanted)


def build(context: AdapterContext) -> PirateBayAdapter:
    """The registry factory (`ytp.search.AdapterContext` holds the shared SafeFetcher)."""
    return PirateBayAdapter(context)
