"""Lazy TMDb poster lookup for search hits (#145).

The Pirate Bay's JSON answer carries a title, a year and sometimes an IMDb id, but never a
picture address. A result therefore keeps a `ThumbnailRef` server-side; this module turns that
reference into a TMDb poster URL only when the browser asks for the picture (or when the first
ten hits are pre-warmed). The search itself makes no TMDb request.

What is fetched, and how:

* `GET https://api.themoviedb.org/3/find/{imdb_id}?external_source=imdb_id` for an exact
  IMDb lookup, falling back to `GET .../search/movie` or `.../search/tv` when TMDb does not
  know the id yet. The title search is deliberately narrow: an exact normalised title, a title
  with only an extra suffix/country marker, and the parsed year as a ranking hint. It never
  uses a fuzzy free-text match. The token is sent only as `Authorization: Bearer ...` to
  exactly `api.themoviedb.org`; it is never put into a URL.
* Only TMDb's own `poster_path` is used, and only after its shape is checked. The image URL is
  built here as `https://image.tmdb.org/t/p/w342/<path>`, never taken from the answer.
* The TMDb API has its own token bucket (about five requests a second), a bounded positive
  cache (24 h), a short negative cache (10 min), and backoffs for 401/403 and 429. A network
  error is not cached. A single-flight map keeps prewarm and the browser from asking twice.
* Every failure becomes an empty string: a missing poster is never an error on the search page.
  Logs name the provider, host and status only; never the token, a title, a search query or an
  IMDb id.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from .. import __version__
from ..safefetch import FetchError
from .base import ThumbnailRef
from .service import TokenBucket, TtlMap

logger = logging.getLogger(__name__)

PROVIDER = "tmdb"
API_HOST = "api.themoviedb.org"
API_BASE = f"https://{API_HOST}/3"
IMAGE_HOST = "image.tmdb.org"
IMAGE_BASE = f"https://{IMAGE_HOST}/t/p/w342"
USER_AGENT = f"youtube-premium/{__version__} (TMDb posters; +https://github.com/Peroquee/i-will-download-a-car)"
RESOLVE_RATE = 5.0
RESOLVE_BURST = 5
FOUND_SECONDS = 24 * 3600.0
MISSING_SECONDS = 10 * 60.0
AUTH_BACKOFF_SECONDS = 5 * 60.0
THROTTLE_SECONDS = 60.0
MAX_RESULTS = 20
MAX_JSON_BYTES = 512 * 1024
API_SECONDS = 8.0
_POSTER_PATH = re.compile(r"/[A-Za-z0-9._-]{1,100}\.(?:jpg|jpeg|png|webp)")


class _Transient(Exception):
    """A lookup that failed for a reason worth retrying; it is never negatively cached."""


def _usable_token(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 1000
        and value.isprintable()
        and not any(char.isspace() for char in value)
    )


class TmdbResolver:
    """One TMDb API client, shared by all thumbnail requests of the app."""

    def __init__(
        self,
        token: str,
        fetcher: Any,
        *,
        user_agent: str = USER_AGENT,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not _usable_token(token):
            raise ValueError("the TMDb read token is not usable")
        self._token = token
        self._fetcher = fetcher
        self._user_agent = user_agent
        self._clock = clock
        self._sleep = sleep
        self._bucket = TokenBucket(RESOLVE_RATE, RESOLVE_BURST, clock=clock, sleep=sleep)
        self._found = TtlMap(2000, FOUND_SECONDS, clock=clock)
        self._missing = TtlMap(2000, MISSING_SECONDS, clock=clock)
        self._lock = threading.Lock()
        self._inflight: dict[ThumbnailRef, threading.Event] = {}
        self._not_before = 0.0

    def resolve(self, ref: ThumbnailRef, deadline: float) -> str:
        """The poster URL for `ref`, or "" when there is none. Never raises for a lookup."""
        if not isinstance(ref, ThumbnailRef) or ref.provider != PROVIDER:
            return ""
        with self._lock:
            found = self._found.get(ref)
            if found is not None:
                return found
            if self._missing.get(ref) is not None:
                return ""
            if self._clock() < self._not_before:
                return ""
            event = self._inflight.get(ref)
            owner = event is None
            if owner:
                event = threading.Event()
                self._inflight[ref] = event
        if not owner:
            remaining = deadline - self._clock()
            if remaining > 0:
                event.wait(remaining)
            with self._lock:
                found = self._found.get(ref)
            return found or ""

        url: str | None
        try:
            url = self._resolve_uncached(ref, deadline)
        except _Transient:
            url = None
        except Exception:
            logger.warning("tmdb lookup failed", extra={"provider": PROVIDER}, exc_info=True)
            url = None
        with self._lock:
            if url is not None:
                if url:
                    self._found.put(ref, url)
                else:
                    self._missing.put(ref, "")
            self._inflight.pop(ref, None)
        event.set()
        return url or ""

    def lookup_movie(
        self, title: str, year: int | None = None, timeout: float = 10.0
    ) -> tuple[str, int] | None:
        """TMDb's `(title, year)` for a film name, or None without a confident match (#161).

        Confident means the title equals TMDb's (or only has a suffix/country marker) and, with a
        year given, TMDb's release year is within one year. Any failure is None: the caller then
        keeps the cleaned file name.
        """
        wanted = _normalise(title)
        if not wanted:
            return None
        ref = ThumbnailRef(PROVIDER, "movie", title=title, year=year)
        params = {"query": title, "include_adult": "false"}
        if year is not None:
            params["year"] = str(year)
        try:
            payload = self._api("/search/movie", params, self._clock() + timeout)
        except _Transient:
            return None
        except Exception:
            logger.warning("tmdb lookup failed", extra={"provider": PROVIDER}, exc_info=True)
            return None
        candidates: list[tuple[tuple[int, int, float], tuple[str, int]]] = []
        for item in self._items(payload, "results"):
            name, date = item.get("title"), item.get("release_date")
            if not isinstance(name, str) or not isinstance(date, str) or not date[:4].isdigit():
                continue
            title_score = self._title_score(item, ref, wanted)
            if not title_score or (year is not None and not self._year_score(item, ref)):
                continue
            if year is None and title_score < 3:
                continue  # without a year only an exact title is safe
            popularity = item.get("popularity")
            if isinstance(popularity, bool) or not isinstance(popularity, (int, float)):
                popularity = 0.0
            score = (title_score, self._year_score(item, ref), float(popularity))
            candidates.append((score, (name, int(date[:4]))))
        if year is None and len({found for _, found in candidates}) > 1:
            return None  # two films with this title (a remake): picking one would be a guess
        return max(candidates)[1] if candidates else None

    def _resolve_uncached(self, ref: ThumbnailRef, deadline: float) -> str:
        if ref.imdb_id:
            payload = self._api(
                f"/find/{quote(ref.imdb_id, safe='')}",
                {"external_source": "imdb_id"},
                deadline,
            )
            if payload is not None:
                path = self._find_poster(payload, ref.kind)
                if path:
                    return self._image_url(path)
            # TMDb does not yet know every IMDb id (a new show, for example): fall through to
            # the title search instead of giving up.

        if not ref.title:
            return ""
        if ref.kind == "movie":
            params = {"query": ref.title, "include_adult": "false"}
            if ref.year is not None:
                params["year"] = str(ref.year)
            payload = self._api("/search/movie", params, deadline)
            path = self._best_poster(payload, ref)
            if not path and ref.year is not None:
                # A release year can be a festival year or one off; retry without the filter
                # and let the title/year score decide.
                params.pop("year")
                payload = self._api("/search/movie", params, deadline)
                path = self._best_poster(payload, ref)
            return self._image_url(path)

        # A series' year in a release name is often the episode's air year, not the show's
        # first-air year. Search by title and use the year only as a ranking hint.
        payload = self._api(
            "/search/tv",
            {"query": ref.title, "include_adult": "false"},
            deadline,
        )
        return self._image_url(self._best_poster(payload, ref))

    def _api(self, path: str, params: dict[str, str], deadline: float) -> Any | None:
        if not self._bucket.acquire(deadline):
            raise _Transient
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise _Transient
        url = f"{API_BASE}{path}?{urlencode(params)}"
        try:
            fetched = self._fetcher.fetch_bytes(
                url,
                kind="json",
                max_bytes=MAX_JSON_BYTES,
                deadline_seconds=max(0.1, min(API_SECONDS, remaining)),
                require_https=True,
                allow_host=lambda host: host == API_HOST,
                max_redirects=0,
                user_agent=self._user_agent,
                extra_headers={"Authorization": f"Bearer {self._token}"},
                extra_headers_host=API_HOST,
            )
        except FetchError as error:
            self._note_error(error)
            if error.status in (404, 410):
                return None
            raise _Transient from None
        try:
            payload = json.loads(fetched.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.info("tmdb sent an unreadable answer", extra={"provider": PROVIDER})
            raise _Transient from None
        if not isinstance(payload, dict):
            logger.info("tmdb sent an unexpected answer", extra={"provider": PROVIDER})
            raise _Transient from None
        return payload

    def _note_error(self, error: FetchError) -> None:
        if error.status in (401, 403):
            with self._lock:
                self._not_before = max(self._not_before, self._clock() + AUTH_BACKOFF_SECONDS)
            logger.warning(
                "tmdb refused the credentials",
                extra={"provider": PROVIDER, "status": error.status},
            )
        elif error.status == 429:
            with self._lock:
                self._not_before = max(self._not_before, self._clock() + THROTTLE_SECONDS)
            logger.info(
                "tmdb asked us to slow down",
                extra={"provider": PROVIDER, "status": error.status},
            )
        else:
            logger.info(
                "tmdb request failed",
                extra={"provider": PROVIDER, "status": error.status, "kind": error.kind},
            )

    @staticmethod
    def _items(payload: object, key: str) -> list[dict[str, Any]]:
        if not isinstance(payload, dict):
            return []
        value = payload.get(key)
        if not isinstance(value, list):
            return []
        return [item for item in value[:MAX_RESULTS] if isinstance(item, dict)]

    def _find_poster(self, payload: object, kind: str) -> str:
        key = "movie_results" if kind == "movie" else "tv_results"
        for item in self._items(payload, key):
            path = self._poster_path(item)
            if path:
                return path
        return ""

    def _best_poster(self, payload: object, ref: ThumbnailRef) -> str:
        """The poster of the nearest safe title match, or "".

        TMDb's order is popularity, not correctness: "Scrubs" returns the 2001 show before the
        2026 one. The score prefers an exact title, then a title that only has an extra suffix
        or country marker ("The Office" / "The Office US"), then the year hint, then popularity.
        A candidate with no title relation at all is never used.
        """
        wanted = _normalise(ref.title)
        if not wanted:
            return ""
        best_path = ""
        best_score: tuple[int, int, float] | None = None
        for item in self._items(payload, "results"):
            path = self._poster_path(item)
            if not path:
                continue
            title_score = self._title_score(item, ref, wanted)
            if not title_score:
                continue
            year_score = self._year_score(item, ref)
            # A film with a known year must agree within one year. A series' year is only a
            # hint: a release name often carries the episode's year, not the first-air year.
            if ref.kind == "movie" and ref.year is not None and year_score == 0:
                continue
            popularity = item.get("popularity")
            if isinstance(popularity, bool) or not isinstance(popularity, (int, float)):
                popularity = 0.0
            score = (title_score, year_score, float(popularity))
            if best_score is None or score > best_score:
                best_path = path
                best_score = score
        return best_path

    @staticmethod
    def _title_score(item: dict[str, Any], ref: ThumbnailRef, wanted: str) -> int:
        names = (
            (item.get("title"), item.get("original_title"))
            if ref.kind == "movie"
            else (item.get("name"), item.get("original_name"))
        )
        best = 0
        for name in names:
            if not isinstance(name, str):
                continue
            candidate = _normalise(name)
            if not candidate:
                continue
            if candidate == wanted:
                return 3
            if candidate.startswith(wanted + " ") or wanted.startswith(candidate + " "):
                best = max(best, 2)
        return best

    @staticmethod
    def _year_score(item: dict[str, Any], ref: ThumbnailRef) -> int:
        if ref.year is None:
            return 0
        date = item.get("release_date") if ref.kind == "movie" else item.get("first_air_date")
        if not isinstance(date, str) or not date[:4].isdigit():
            return 0
        difference = abs(int(date[:4]) - ref.year)
        if difference == 0:
            return 2
        return 1 if difference <= 1 else 0

    @staticmethod
    def _poster_path(item: dict[str, Any]) -> str:
        value = item.get("poster_path")
        if not isinstance(value, str) or len(value) > 128:
            return ""
        if ".." in value or "//" in value or not _POSTER_PATH.fullmatch(value):
            return ""
        return value

    @staticmethod
    def _image_url(path: str) -> str:
        if not path:
            return ""
        url = f"{IMAGE_BASE}{path}"
        try:
            parts = urlsplit(url)
        except ValueError:
            return ""
        if parts.scheme != "https" or parts.hostname != IMAGE_HOST:
            return ""
        return url


def _normalise(text: str) -> str:
    """Casefolded, accent-free, punctuation-free title for an exact comparison."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = "".join(char if char.isalnum() else " " for char in text.casefold())
    return " ".join(text.split())
