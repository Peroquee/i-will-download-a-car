"""The TMDb poster resolver (#145): exact IMDb lookups, strict title fallback, caches and safety.

Nothing here touches the network. The fixtures under tests/fixtures/tmdb/ are hand-written from
the documented response shapes; the token in every test is made up.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import pytest

from ytp.safefetch import Fetched, FetchError
from ytp.search.base import ThumbnailRef
from ytp.search.tmdb import TmdbResolver

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "tmdb"
TOKEN = "fake-tmdb-read-token"
POSTER = "https://image.tmdb.org/t/p/w342/big-buck-bunny-poster.jpg"


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def advance(self, seconds):
        self.now += seconds


class FakeFetcher:
    def __init__(self, name: str = "find_movie.json", *, error: FetchError | None = None):
        self.body = (FIXTURES / name).read_bytes()
        self.error = error
        self.calls: list[tuple[str, dict]] = []
        self.lock = threading.Lock()

    def fetch_bytes(self, url, **options):
        with self.lock:
            self.calls.append((url, options))
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


class RoutedFetcher:
    """A fetcher that answers by path, for the IMDb → title fallback."""

    def __init__(self, routes: dict[str, str]):
        self.routes = {path: (FIXTURES / name).read_bytes() for path, name in routes.items()}
        self.calls: list[str] = []

    def fetch_bytes(self, url, **options):
        self.calls.append(url)
        for path, body in self.routes.items():
            if path in url:
                return Fetched(url, "application/json", body, len(body))
        raise AssertionError(f"unexpected TMDb URL {url}")


def resolver(fetcher, clock=None):
    clock = clock or FakeClock()
    return TmdbResolver(TOKEN, fetcher, clock=clock, sleep=clock.sleep)


def deadline(clock):
    return clock() + 10.0


def movie_ref(imdb="tt1254207", title="", year=None):
    return ThumbnailRef("tmdb", "movie", imdb_id=imdb, title=title, year=year)


def test_an_exact_imdb_lookup_returns_the_validated_poster_url():
    fetcher = FakeFetcher("find_movie.json")
    clock = FakeClock()
    url = resolver(fetcher, clock).resolve(movie_ref(), deadline(clock))
    assert url == POSTER
    called, options = fetcher.calls[0]
    assert called.startswith("https://api.themoviedb.org/3/find/tt1254207?")
    assert "external_source=imdb_id" in called
    assert options["extra_headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert options["extra_headers_host"] == "api.themoviedb.org"
    assert options["allow_host"]("api.themoviedb.org")
    assert not options["allow_host"]("evil.example")
    assert options["max_redirects"] == 0
    assert options["require_https"] is True


def test_a_series_imdb_lookup_uses_only_tv_results():
    fetcher = FakeFetcher("find_tv.json")
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "series", imdb_id="tt0944947", title="The Example Show")
    url = resolver(fetcher, clock).resolve(ref, deadline(clock))
    assert url.endswith("/example-show-poster.jpg")


def test_the_title_fallback_needs_an_exact_title_and_year():
    fetcher = FakeFetcher("search_movie.json")
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "movie", title="Big Buck Bunny", year=2008)
    url = resolver(fetcher, clock).resolve(ref, deadline(clock))
    assert url == POSTER
    called = fetcher.calls[0][0]
    assert "/3/search/movie?" in called
    assert "year=2008" in called
    assert "include_adult=false" in called

    wrong_year = ThumbnailRef("tmdb", "movie", title="Big Buck Bunny", year=1999)
    fetcher = FakeFetcher("search_movie.json")
    clock = FakeClock()
    assert resolver(fetcher, clock).resolve(wrong_year, deadline(clock)) == ""
    assert len(fetcher.calls) == 2, "the unfiltered retry is made, but its 2008 match is far off"


def test_a_series_year_is_only_a_ranking_hint():
    fetcher = FakeFetcher("search_tv.json")
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "series", title="The Example Show", year=2011)
    url = resolver(fetcher, clock).resolve(ref, deadline(clock))
    assert url.endswith("/example-show-poster.jpg")
    called = fetcher.calls[0][0]
    assert "/3/search/tv?" in called
    assert "first_air_date_year" not in called


def test_a_title_without_a_year_searches_without_a_year_filter():
    fetcher = FakeFetcher("search_movie.json")
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "movie", title="Big Buck Bunny")
    assert resolver(fetcher, clock).resolve(ref, deadline(clock)) == POSTER
    assert "year=" not in fetcher.calls[0][0]


def test_scrubs_uses_the_year_to_pick_the_2026_show():
    fetcher = FakeFetcher("search_tv_scrubs.json")
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "series", title="Scrubs", year=2026)
    url = resolver(fetcher, clock).resolve(ref, deadline(clock))
    assert url == "https://image.tmdb.org/t/p/w342/scrubs-2026.jpg"


def test_an_unknown_imdb_id_falls_back_to_the_title_search():
    fetcher = RoutedFetcher({"/find/": "find_empty.json", "/search/tv": "search_tv_scrubs.json"})
    clock = FakeClock()
    ref = ThumbnailRef("tmdb", "series", imdb_id="tt40197357", title="Scrubs", year=2026)
    url = resolver(fetcher, clock).resolve(ref, deadline(clock))
    assert url == "https://image.tmdb.org/t/p/w342/scrubs-2026.jpg"
    assert "/find/tt40197357" in fetcher.calls[0]
    assert "/search/tv" in fetcher.calls[1]


def test_hostile_or_unsafe_poster_paths_are_skipped():
    fetcher = FakeFetcher("hostile.json")
    clock = FakeClock()
    url = resolver(fetcher, clock).resolve(movie_ref(), deadline(clock))
    assert url == "https://image.tmdb.org/t/p/w342/valid-poster.jpg"


@pytest.mark.parametrize(
    ("path", "url"),
    [
        ("https://evil.example/poster.jpg", ""),
        ("//evil.example/poster.jpg", ""),
        ("/../outside.jpg", ""),
        ("/poster.jpg?x=1", ""),
        ("/poster.svg", ""),
        ("/" + "a" * 200 + ".jpg", ""),
        (None, ""),
        (42, ""),
    ],
)
def test_only_a_plain_poster_path_becomes_an_image_url(path, url):
    assert TmdbResolver._image_url(TmdbResolver._poster_path({"poster_path": path})) == url


def test_a_positive_lookup_is_cached_for_the_day_and_a_negative_for_ten_minutes():
    fetcher = FakeFetcher("find_movie.json")
    clock = FakeClock()
    resolver_ = resolver(fetcher, clock)
    ref = movie_ref()
    assert resolver_.resolve(ref, deadline(clock)) == POSTER
    assert resolver_.resolve(ref, deadline(clock)) == POSTER
    assert len(fetcher.calls) == 1

    empty = (FIXTURES / "find_movie.json").read_text().replace("/big-buck-bunny-poster.jpg", "null")
    missing = FakeFetcher("find_movie.json")
    missing.body = empty.encode()
    resolver_ = resolver(missing, clock)
    ref = movie_ref("tt0000000")
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(missing.calls) == 1
    clock.advance(601.0)
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(missing.calls) == 2


def test_401_and_403_pause_the_api_instead_of_hammering_it():
    for status in (401, 403):
        clock = FakeClock()
        fetcher = FakeFetcher(error=FetchError("bad_response", "no", status=status))
        resolver_ = resolver(fetcher, clock)
        ref = movie_ref()
        assert resolver_.resolve(ref, deadline(clock)) == ""
        assert resolver_.resolve(ref, deadline(clock)) == ""
        assert len(fetcher.calls) == 1
        clock.advance(301.0)
        assert resolver_.resolve(ref, deadline(clock)) == ""
        assert len(fetcher.calls) == 2


def test_a_429_pauses_for_a_minute_and_a_network_error_is_not_cached():
    clock = FakeClock()
    fetcher = FakeFetcher(error=FetchError("temporary", "slow down", status=429))
    resolver_ = resolver(fetcher, clock)
    ref = movie_ref()
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(fetcher.calls) == 1
    clock.advance(61.0)
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(fetcher.calls) == 2

    clock = FakeClock()
    fetcher = FakeFetcher(error=FetchError("network", "down"))
    resolver_ = resolver(fetcher, clock)
    ref = movie_ref()
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(fetcher.calls) == 2


def test_the_token_is_never_in_a_url_or_a_log(caplog):
    fetcher = FakeFetcher("find_movie.json")
    clock = FakeClock()
    with caplog.at_level(logging.DEBUG):
        assert resolver(fetcher, clock).resolve(movie_ref(), deadline(clock)) == POSTER
    assert all(TOKEN not in call[0] for call in fetcher.calls)
    assert TOKEN not in caplog.text
    assert "big buck bunny" not in caplog.text.lower()
    assert "tt1254207" not in caplog.text


def test_two_threads_wait_for_one_lookup():
    clock = FakeClock()

    class SlowFetcher(FakeFetcher):
        started = threading.Event()
        release = threading.Event()

        def fetch_bytes(self, url, **options):
            self.started.set()
            self.release.wait(2.0)
            return super().fetch_bytes(url, **options)

    fetcher = SlowFetcher("find_movie.json")
    resolver_ = resolver(fetcher, clock)
    ref = movie_ref()
    found: list[str] = []

    first = threading.Thread(target=lambda: found.append(resolver_.resolve(ref, deadline(clock))))
    second = threading.Thread(target=lambda: found.append(resolver_.resolve(ref, deadline(clock))))
    first.start()
    assert fetcher.started.wait(2.0)
    second.start()
    time.sleep(0.05)
    fetcher.release.set()
    first.join()
    second.join()
    assert found == [POSTER, POSTER]
    assert len(fetcher.calls) == 1


def test_a_malformed_answer_is_not_cached_as_a_missing_poster():
    clock = FakeClock()
    fetcher = FakeFetcher("find_movie.json")
    fetcher.body = json.dumps(["not", "an", "object"]).encode()
    resolver_ = resolver(fetcher, clock)
    ref = movie_ref()
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert resolver_.resolve(ref, deadline(clock)) == ""
    assert len(fetcher.calls) == 2


def test_an_unusable_token_is_refused_at_construction():
    with pytest.raises(ValueError, match="token"):
        TmdbResolver("", FakeFetcher())
    with pytest.raises(ValueError, match="token"):
        TmdbResolver("has a space", FakeFetcher())


# --- lookup_movie: a film name from a series pack (#161) ---------------------------------------


class JsonFetcher:
    def __init__(self, payload=None, *, error: FetchError | None = None):
        self.body = json.dumps(payload).encode()
        self.error = error
        self.calls: list[str] = []

    def fetch_bytes(self, url, **options):
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


def _film(title, date, popularity=1.0):
    return {"title": title, "release_date": date, "popularity": popularity}


def test_lookup_movie_returns_the_exact_title_and_its_year():
    fetcher = JsonFetcher(
        {"results": [_film("The Movie Sequel", "2021-05-01", 90), _film("The Movie", "2019-03-02")]}
    )
    assert resolver(fetcher).lookup_movie("The Movie") == ("The Movie", 2019)
    assert "/search/movie" in fetcher.calls[0]


def test_lookup_movie_with_a_year_accepts_a_neighbouring_year_only():
    results = {"results": [_film("The Movie", "2019-03-02")]}
    assert resolver(JsonFetcher(results)).lookup_movie("The Movie", 2020) == ("The Movie", 2019)
    assert resolver(JsonFetcher(results)).lookup_movie("The Movie", 2022) is None


def test_lookup_movie_without_a_year_refuses_a_remake_instead_of_guessing():
    fetcher = JsonFetcher(
        {"results": [_film("Dune", "1984-12-14"), _film("Dune", "2021-09-15", 500)]}
    )
    assert resolver(fetcher).lookup_movie("Dune") is None


def test_lookup_movie_without_a_year_needs_an_exact_title():
    fetcher = JsonFetcher({"results": [_film("Frozen II", "2019-11-20")]})
    assert resolver(fetcher).lookup_movie("Frozen") is None


def test_lookup_movie_no_hit_and_errors_are_none():
    assert resolver(JsonFetcher({"results": []})).lookup_movie("Nothing") is None
    assert (
        resolver(JsonFetcher(error=FetchError("network", "down"))).lookup_movie("The Movie") is None
    )
    assert resolver(JsonFetcher({"results": []})).lookup_movie("   ") is None
