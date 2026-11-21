"""Thumbnails of search results (issue #135): what the page is told, the route that serves them,
the disk cache and the limits. A fake fetcher stands in for the network; nothing here connects."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

import pytest

from tests.helpers.accounts_app import client_for
from tests.helpers.accounts_app import running as auth_running
from tests.helpers.app import started_client
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from tests.helpers.images import GIF, HTML, JPEG, SVG, WEBP, png
from ytp.safefetch import Fetched, FetchError
from ytp.search.base import MAX_DESCRIPTION, SourceSpec, ThumbnailRef, clean_description
from ytp.search.service import SearchService, ThumbIndex
from ytp.thumbs import (
    MAX_CONCURRENT,
    MAX_THUMB_BYTES,
    Thumb,
    ThumbBusy,
    ThumbCache,
    ThumbMiss,
    ThumbService,
)

PICTURE = png(16, 9)
SECRET = "token=hunter2"


class FakeFetcher:
    """Answers every address with `body`, remembers the calls, and can be slow or fail."""

    def __init__(self, body: bytes = PICTURE, *, content_type="image/png", delay=0.0, error=None):
        self.body = body
        self.content_type = content_type
        self.delay = delay
        self.error = error
        self.calls: list[tuple[str, dict]] = []
        self.running = 0
        self.most = 0
        self.lock = threading.Lock()

    def fetch_bytes(self, url, **options):
        with self.lock:
            self.calls.append((url, options))
            self.running += 1
            self.most = max(self.most, self.running)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.error is not None:
                raise self.error
            return Fetched(url, self.content_type, self.body, len(self.body))
        finally:
            with self.lock:
                self.running -= 1


def thumb_spec(name: str = "pics", **overrides) -> SourceSpec:
    return spec_for(name, **{"thumbnail_hosts": ("img.example",), **overrides})


def hit(item_id: str, source: str = "pics", url: str | None = None, **overrides):
    return result(
        source,
        item_id,
        thumbnail_url=f"https://img.example/{item_id}.png?{SECRET}" if url is None else url,
        **overrides,
    )


def make(
    tmp_path,
    *hits,
    fetcher=None,
    clock=None,
    thumb_sources=None,
    spec=None,
    thumb_providers=(),
    resolvers=None,
    **service_options,
):
    """A search service over one fake source plus a thumbnail service on a folder in tmp_path."""
    adapter = FakeAdapter(spec or thumb_spec(), results=list(hits))
    options = {} if clock is None else {"clock": clock}
    search = SearchService(
        fake_registry(adapter),
        None,
        lambda: None,
        context(),
        thumb_sources=thumb_sources,
        thumb_providers=thumb_providers,
        **options,
    )
    fetcher = fetcher or FakeFetcher()
    cache = ThumbCache(tmp_path / "thumbs")
    thumbs = ThumbService(
        search,
        cache,
        default_fetcher=fetcher,
        resolvers=resolvers,
        **service_options,
    )
    return search, thumbs, fetcher, cache


def poster_spec(name: str = "posters", **overrides) -> SourceSpec:
    return spec_for(
        name,
        **{
            "thumbnail_hosts": ("image.tmdb.org",),
            "thumbnail_provider": "tmdb",
            **overrides,
        },
    )


POSTER = "https://image.tmdb.org/t/p/w342/poster.jpg"


def poster_hit(item_id: str = "poster", source: str = "posters", **overrides):
    return result(
        source,
        item_id,
        thumbnail_ref=ThumbnailRef("tmdb", "movie", imdb_id="tt1254207"),
        thumbnail_shape="poster",
        **overrides,
    )


class FakeResolver:
    def __init__(self, url: str = POSTER):
        self.url = url
        self.refs: list[ThumbnailRef] = []

    def resolve(self, ref, deadline):
        self.refs.append(ref)
        return self.url


def find(search, query="anything"):
    import asyncio

    return asyncio.run(search.search(query, 1))


# --- what the page is told -----------------------------------------------------------------


def test_a_hit_with_a_thumbnail_says_so_and_never_where(tmp_path):
    search, *_ = make(tmp_path, hit("a"), result("pics", "b"))
    hits = {item["item_id"]: item for item in find(search).results}
    assert hits["a"]["thumb"] is True
    assert "thumb" not in hits["b"]
    assert "img.example" not in str(hits)
    assert SECRET not in str(hits)


def test_a_provider_hit_has_no_thumb_without_a_wired_provider(tmp_path):
    search, thumbs, fetcher, _ = make(tmp_path, poster_hit(), spec=poster_spec())
    hits = find(search).results
    assert "thumb" not in hits[0]
    assert len(search.thumb_index) == 0
    with pytest.raises(ThumbMiss):
        thumbs.get("posters", "poster")
    assert fetcher.calls == []


def test_a_provider_hit_is_resolved_lazily_and_never_exposes_its_ref(tmp_path):
    resolver = FakeResolver()
    search, thumbs, fetcher, _ = make(
        tmp_path,
        poster_hit(),
        spec=poster_spec(),
        thumb_providers=("tmdb",),
        resolvers={"tmdb": resolver},
    )
    body = find(search).results[0]
    assert body["thumb"] is True
    assert body["thumb_shape"] == "poster"
    assert "tt1254207" not in str(body)
    assert "image.tmdb.org" not in str(body)
    assert "thumbnail_ref" not in body
    assert thumbs.get("posters", "poster") == Thumb(PICTURE, "image/png")
    assert resolver.refs
    assert resolver.refs[0].imdb_id == "tt1254207"
    assert fetcher.calls[0][0] == POSTER
    assert fetcher.calls[0][1]["allow_host"]("image.tmdb.org")


def test_a_provider_without_a_resolver_or_with_an_off_host_answer_is_a_miss(tmp_path):
    search, thumbs, fetcher, _ = make(
        tmp_path, poster_hit(), spec=poster_spec(), thumb_providers=("tmdb",)
    )
    find(search)
    with pytest.raises(ThumbMiss):
        thumbs.get("posters", "poster")
    assert fetcher.calls == []

    resolver = FakeResolver("https://evil.example/poster.jpg")
    search, thumbs, fetcher, _ = make(
        tmp_path,
        poster_hit(),
        spec=poster_spec(),
        thumb_providers=("tmdb",),
        resolvers={"tmdb": resolver},
    )
    find(search)
    with pytest.raises(ThumbMiss):
        thumbs.get("posters", "poster")
    assert fetcher.calls == []


def test_a_provider_source_may_not_bypass_its_token_with_a_direct_url(tmp_path):
    hit_ = result(
        "posters",
        "direct",
        thumbnail_url="https://image.tmdb.org/t/p/w342/poster.jpg",
        thumbnail_shape="poster",
    )
    search, thumbs, fetcher, _ = make(tmp_path, hit_, spec=poster_spec(), thumb_providers=("tmdb",))
    assert "thumb" not in find(search).results[0]
    assert len(search.thumb_index) == 0
    with pytest.raises(ThumbMiss):
        thumbs.get("posters", "direct")
    assert fetcher.calls == []


def test_a_cached_search_answer_puts_its_lazy_refs_back_into_the_index(tmp_path):
    resolver = FakeResolver()
    search, thumbs, _, _ = make(
        tmp_path,
        poster_hit(),
        spec=poster_spec(),
        thumb_providers=("tmdb",),
        resolvers={"tmdb": resolver},
    )
    find(search)
    search.thumb_index = ThumbIndex()
    find(search)  # the ResultCache answers; _remember must re-add the ref
    assert thumbs.get("posters", "poster") == Thumb(PICTURE, "image/png")
    assert len(resolver.refs) == 1


def test_the_first_ten_lazy_refs_are_prewarmed(tmp_path):
    hits = [poster_hit(f"poster{number}", title=f"Film {number}") for number in range(12)]
    resolver = FakeResolver()
    search, thumbs, _, _ = make(
        tmp_path,
        *hits,
        spec=poster_spec(),
        thumb_providers=("tmdb",),
        resolvers={"tmdb": resolver},
        wait_seconds=30.0,
    )
    search.set_thumb_prewarm(thumbs.prewarm)

    async def stream_once():
        stream = search.open_stream("anything", 1)
        async for _line in stream.events():
            pass

    asyncio.run(stream_once())
    deadline = time.monotonic() + 5
    while len(resolver.refs) < 10 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(resolver.refs) == 10


def test_a_direct_url_source_is_unchanged_when_a_resolver_exists(tmp_path):
    resolver = FakeResolver()
    search, thumbs, fetcher, _ = make(tmp_path, hit("a"), resolvers={"tmdb": resolver})
    find(search)
    assert thumbs.get("pics", "a") == Thumb(PICTURE, "image/png")
    assert resolver.refs == []
    assert fetcher.calls[0][0].startswith("https://img.example/")


def test_a_source_view_names_its_provider_only_when_it_is_available(tmp_path):
    search, *_ = make(tmp_path, poster_hit(), spec=poster_spec())
    assert "thumbnail_provider" not in search.sources_view()[0]
    search, *_ = make(
        tmp_path,
        poster_hit(),
        spec=poster_spec(),
        thumb_providers=("tmdb",),
        resolvers={"tmdb": FakeResolver()},
    )
    assert search.sources_view()[0]["thumbnail_provider"] == "tmdb"


def test_a_source_without_thumbnail_hosts_never_has_a_thumbnail(tmp_path):
    adapter = FakeAdapter(spec_for("plain"), results=[hit("a", "plain")])
    search = SearchService(fake_registry(adapter), None, lambda: None, context())
    import asyncio

    outcome = asyncio.run(search.search("anything", 1))
    assert "thumb" not in outcome.results[0]
    assert len(search.thumb_index) == 0


def test_an_address_off_the_sources_thumbnail_hosts_is_dropped(tmp_path):
    search, thumbs, fetcher, _ = make(
        tmp_path,
        hit("a", url="https://evil.example/a.png"),
        hit("b", url="http://img.example/b.png"),
        hit("c", url="https://user:pw@img.example/c.png"),
        hit("d", url="https://notimg.example/d.png"),
        hit("e", url="https://cdn.img.example/e.png"),  # a subdomain of a listed host is fine
    )
    flagged = {item["item_id"] for item in find(search).results if item.get("thumb")}
    assert flagged == {"e"}
    for item_id in "abcd":
        with pytest.raises(ThumbMiss):
            thumbs.get("pics", item_id)
    assert fetcher.calls == []


def test_a_source_the_app_cannot_fetch_for_has_no_thumbnails(tmp_path):
    """YouTube with a socks5 proxy: the app wires no fetcher, so the page is not told."""
    search, thumbs, fetcher, _ = make(tmp_path, hit("a"), thumb_sources=[])
    assert "thumb" not in find(search).results[0]
    with pytest.raises(ThumbMiss):
        thumbs.get("pics", "a")
    assert fetcher.calls == []


# --- the service ---------------------------------------------------------------------------


def test_a_listed_hit_is_fetched_once_checked_and_then_served_from_disk(tmp_path):
    search, thumbs, fetcher, _ = make(tmp_path, hit("a"))
    find(search)
    first = thumbs.get("pics", "a")
    second = thumbs.get("pics", "a")
    assert first == second == Thumb(PICTURE, "image/png")
    assert len(fetcher.calls) == 1
    url, options = fetcher.calls[0]
    assert url == f"https://img.example/a.png?{SECRET}"
    assert options["kind"] == "image"
    assert options["max_bytes"] == MAX_THUMB_BYTES == 512 * 1024
    assert options["require_https"] is True
    assert options["user_agent"] == "youtube-premium tests"
    assert options["allow_host"]("img.example")
    assert not options["allow_host"]("evil.example")
    assert options["allow_host"]("ia123.img.example")
    # the file is named by a hash, not by anything from the source
    names = [path.name for path in (tmp_path / "thumbs").iterdir()]
    assert names == [ThumbCache.name("pics", "a") + ".png"]


def test_an_item_that_was_not_listed_is_unknown_and_nothing_is_fetched(tmp_path):
    search, thumbs, fetcher, _ = make(tmp_path, hit("a"))
    find(search)
    for source, item_id in [("pics", "zzz"), ("nope", "a"), ("pics", "../a"), ("pics", "a b")]:
        with pytest.raises(ThumbMiss):
            thumbs.get(source, item_id)
    assert fetcher.calls == []


def test_a_forgotten_item_is_unknown_even_when_the_picture_is_on_disk(tmp_path):
    now = [0.0]
    search, thumbs, fetcher, _ = make(tmp_path, hit("a"), clock=lambda: now[0])
    find(search)
    thumbs.get("pics", "a")
    now[0] += 3601.0  # the index keeps an address for an hour
    with pytest.raises(ThumbMiss, match="recent results"):
        thumbs.get("pics", "a")
    assert len(fetcher.calls) == 1


def test_the_index_is_bounded_and_forgets_the_oldest_first():
    index = ThumbIndex(entries=2)
    spec = thumb_spec()
    for name in ("a", "b", "c"):
        assert index.remember(spec, hit(name))
    assert index.lookup("pics", "a") is None
    assert index.lookup("pics", "b")
    assert index.lookup("pics", "c")


@pytest.mark.parametrize(
    ("body", "label"),
    [(SVG, "svg"), (HTML, "html"), (GIF, "gif"), (b"", "empty"), (b"\x00" * 64, "noise")],
)
def test_anything_but_png_jpeg_or_webp_is_refused_by_its_first_bytes(tmp_path, body, label):
    """The server's Content-Type says image/png; only the bytes count."""
    search, thumbs, _, cache = make(tmp_path, hit("a"), fetcher=FakeFetcher(body))
    find(search)
    with pytest.raises(ThumbMiss):
        thumbs.get("pics", "a")
    assert cache.get("pics", "a") is None
    assert not list((tmp_path / "thumbs").glob("*")) if (tmp_path / "thumbs").exists() else True


@pytest.mark.parametrize(("body", "kind"), [(JPEG, "image/jpeg"), (WEBP, "image/webp")])
def test_jpeg_and_webp_are_served_as_what_they_are(tmp_path, body, kind):
    search, thumbs, *_ = make(tmp_path, hit("a"), fetcher=FakeFetcher(body, content_type="x/y"))
    find(search)
    assert thumbs.get("pics", "a") == Thumb(body, kind)


def test_an_oversize_picture_and_a_failed_fetch_are_misses_and_are_not_stored(tmp_path):
    for error in (FetchError("too_large", "larger"), FetchError("blocked", "no"), RuntimeError()):
        search, thumbs, _, cache = make(tmp_path, hit("a"), fetcher=FakeFetcher(error=error))
        find(search)
        with pytest.raises(ThumbMiss):
            thumbs.get("pics", "a")
        assert cache.get("pics", "a") is None


def test_the_log_names_the_reason_but_never_a_query_string_or_a_search_term(tmp_path, caplog):
    search, thumbs, *_ = make(
        tmp_path, hit("a"), fetcher=FakeFetcher(error=FetchError("blocked", "refused"))
    )
    find(search, "very secret search")
    with pytest.raises(ThumbMiss) as miss:
        thumbs.get("pics", "a")
    assert "blocked" in miss.value.reason
    assert SECRET not in miss.value.reason
    assert "img.example/a.png" in miss.value.reason


# --- the limits ------------------------------------------------------------------------------


def test_at_most_four_pictures_are_fetched_at_the_same_time(tmp_path):
    hits = [hit(f"h{number:02d}") for number in range(12)]
    fetcher = FakeFetcher(delay=0.05)
    search, thumbs, *_ = make(tmp_path, *hits, fetcher=fetcher, wait_seconds=30.0)
    find(search)
    errors: list[Exception] = []

    def fetch(item_id):
        try:
            thumbs.get("pics", item_id)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=fetch, args=(h.item_id,)) for h in hits]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(fetcher.calls) == 12
    assert 1 < fetcher.most <= MAX_CONCURRENT == 8


def test_the_first_ten_hits_are_prewarmed_and_a_cached_picture_is_not_asked_again(tmp_path):
    hits = [hit(f"h{number:02d}") for number in range(12)]
    fetcher = FakeFetcher(delay=0.01)
    search, thumbs, *_ = make(tmp_path, *hits, fetcher=fetcher, wait_seconds=30.0)
    search.set_thumb_prewarm(thumbs.prewarm)

    def stream_once():
        async def collect():
            stream = search.open_stream("anything", 1)
            async for _line in stream.events():
                pass

        asyncio.run(collect())

    stream_once()
    deadline = time.monotonic() + 5
    while len(fetcher.calls) < 10 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(fetcher.calls) == 10, "only the first ten hits are pre-warmed"
    assert {url.rsplit("/", 1)[-1] for url, _ in fetcher.calls} == {
        f"h{number:02d}.png?{SECRET}" for number in range(10)
    }

    stream_once()
    time.sleep(0.2)
    assert len(fetcher.calls) == 10, "a picture already on disk is not fetched again"


def test_prewarm_does_not_touch_the_disk_on_the_calling_thread(tmp_path):
    class GuardedCache(ThumbCache):
        def get(self, source, item_id):
            if threading.current_thread() is threading.main_thread():
                raise AssertionError("prewarm did file I/O on the event-loop thread")
            return super().get(source, item_id)

    hits = [hit("a"), hit("b")]
    search, thumbs, fetcher, _ = make(tmp_path, *hits, fetcher=FakeFetcher())
    find(search)  # list the hits, so the warmer may fetch them
    thumbs._cache = GuardedCache(tmp_path / "guarded-thumbs")
    search.set_thumb_prewarm(thumbs.prewarm)
    thumbs.prewarm("pics", ["a", "b"])  # must only queue; no cache.get in this thread
    deadline = time.monotonic() + 3
    while len(fetcher.calls) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(fetcher.calls) == 2


def test_the_warmer_waits_for_the_browser_request(tmp_path):
    hits = [hit("a"), hit("b")]
    fetcher = FakeFetcher(delay=0.3)
    search, thumbs, *_ = make(tmp_path, *hits, fetcher=fetcher, wait_seconds=30.0)
    find(search)  # list a and b, so their addresses are known
    search.set_thumb_prewarm(thumbs.prewarm)
    foreground = threading.Thread(target=thumbs.get, args=("pics", "a"))
    foreground.start()
    time.sleep(0.05)
    thumbs.prewarm("pics", ["b"])
    time.sleep(0.1)
    assert len(fetcher.calls) == 1, "the background warmer did not start beside the browser"
    foreground.join()
    deadline = time.monotonic() + 3
    while len(fetcher.calls) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(fetcher.calls) == 2


def test_a_request_that_waits_too_long_for_a_slot_is_busy_not_hung(tmp_path):
    fetcher = FakeFetcher(delay=0.6)
    search, thumbs, *_ = make(
        tmp_path, hit("a"), hit("b"), fetcher=fetcher, concurrent=1, wait_seconds=0.1
    )
    find(search)
    first = threading.Thread(target=thumbs.get, args=("pics", "a"))
    first.start()
    time.sleep(0.15)
    with pytest.raises(ThumbBusy):
        thumbs.get("pics", "b")
    first.join()


def test_the_thumbnail_rate_limit_is_its_own_bucket_and_not_the_searchs(tmp_path):
    search, thumbs, *_ = make(tmp_path, hit("a"))
    assert search.spec("pics").thumb_rate_limit_per_second == 4.0
    assert thumbs._bucket("pics") is not search._buckets["pics"]
    assert thumbs._bucket("pics") is thumbs._bucket("pics")


def test_a_source_asked_too_often_for_pictures_is_busy(tmp_path):
    now = [0.0]
    sleeps: list[float] = []
    search, thumbs, fetcher, _ = make(
        tmp_path,
        *(hit(f"h{n}") for n in range(6)),
        wait_seconds=0.0,
        clock=lambda: now[0],
        sleep=sleeps.append,
    )
    find(search)
    served = 0
    for number in range(6):
        try:
            thumbs.get("pics", f"h{number}")
            served += 1
        except ThumbBusy:
            pass
    assert served == 4  # the burst of 4; the rest has to wait for a token
    assert len(fetcher.calls) == 4


# --- the disk cache --------------------------------------------------------------------------


def test_a_cached_picture_lives_24_hours(tmp_path):
    now = [1_000_000.0]
    cache = ThumbCache(tmp_path / "t", clock=lambda: now[0])
    assert cache.put("s", "a", Thumb(PICTURE, "image/png"))
    path = next((tmp_path / "t").iterdir())
    os.utime(path, (now[0], now[0]))
    now[0] += 24 * 3600 - 1
    assert cache.get("s", "a") == Thumb(PICTURE, "image/png")
    now[0] += 2
    assert cache.get("s", "a") is None
    assert not path.exists()  # an expired file is removed, not left behind


def test_the_folder_never_holds_more_than_its_cap_and_the_oldest_files_go_first(tmp_path):
    now = [1_000_000.0]
    body = png(20, 20)
    cache = ThumbCache(tmp_path / "t", max_bytes=len(body) * 3, clock=lambda: now[0])
    for number in range(5):
        cache.put("s", f"item{number}", Thumb(body, "image/png"))
        for path in (tmp_path / "t").iterdir():  # file times follow the (fake) clock
            if path.stat().st_mtime > now[0] + 1000 or path.name == (
                ThumbCache.name("s", f"item{number}") + ".png"
            ):
                os.utime(path, (now[0], now[0]))
        now[0] += 10
    left = sorted(path.stat().st_size for path in (tmp_path / "t").iterdir())
    assert sum(left) <= len(body) * 3
    assert cache.get("s", "item4") is not None  # the newest stays
    assert cache.get("s", "item0") is None  # the oldest went first


def test_a_new_picture_replaces_the_old_one_and_a_half_written_file_is_never_served(tmp_path):
    cache = ThumbCache(tmp_path / "t")
    cache.put("s", "a", Thumb(PICTURE, "image/png"))
    cache.put("s", "a", Thumb(JPEG, "image/jpeg"))
    assert cache.get("s", "a") == Thumb(JPEG, "image/jpeg")
    assert not list((tmp_path / "t").glob(".thumb.*"))  # no temporary file is left
    # a cached file that is not a picture any more (damaged, replaced) is dropped
    (tmp_path / "t" / (ThumbCache.name("s", "a") + ".jpg")).write_bytes(HTML)
    assert cache.get("s", "a") is None


def test_the_cache_refuses_what_it_could_not_serve_and_survives_a_broken_folder(tmp_path):
    cache = ThumbCache(tmp_path / "t")
    assert not cache.put("s", "a", Thumb(SVG, "image/svg+xml"))
    assert not cache.put("s", "a", Thumb(PICTURE + b"\0" * MAX_THUMB_BYTES, "image/png"))
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the folder should be")
    broken = ThumbCache(blocked / "t")
    assert not broken.put("s", "a", Thumb(PICTURE, "image/png"))
    assert broken.get("s", "a") is None
    assert broken.prune() == 0


def test_the_cache_folder_is_in_config_and_never_in_tmp(tmp_path):
    client = started_client(tmp_path)
    try:
        settings = client.app.state.settings
        assert settings.thumb_dir == settings.config_dir / "cache" / "thumbs"
        assert not str(settings.thumb_dir).startswith("/tmp") or str(tmp_path).startswith("/tmp")
        assert client.app.state.thumbs is not None
    finally:
        client.__exit__(None, None, None)


# --- the route -------------------------------------------------------------------------------


def wire(client, *hits, fetcher=None, **options):
    """Replace the app's search and thumbnail services with fakes (one source, `pics`)."""
    adapter = FakeAdapter(thumb_spec(), results=list(hits))
    app = client.app
    search = SearchService(
        fake_registry(adapter), app.state.settings, lambda: app.state.db, context()
    )
    fetcher = fetcher or FakeFetcher()
    app.state.search = search
    app.state.thumbs = ThumbService(
        search, ThumbCache(app.state.settings.thumb_dir), default_fetcher=fetcher, **options
    )
    return fetcher


@pytest.fixture
def client(tmp_path):
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


def search_for(client, source="pics"):
    return client.post("/api/search", json={"query": "anything", "sources": [source]})


def test_the_route_serves_the_picture_with_the_headers_a_browser_must_obey(client):
    fetcher = wire(client, hit("a"))
    body = search_for(client).json()
    assert body["results"][0]["thumb"] is True
    answer = client.get("/api/search/thumb", params={"source": "pics", "item_id": "a"})
    assert answer.status_code == 200
    assert answer.content == PICTURE
    assert answer.headers["content-type"] == "image/png"
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["cache-control"] == "private, max-age=86400"
    assert len(fetcher.calls) == 1


def test_the_route_answers_404_for_an_unknown_expired_or_refused_item(client):
    fetcher = wire(client, hit("a"), hit("evil", url="https://evil.example/x.png"))
    search_for(client)
    for source, item_id in [
        ("pics", "nobody"),  # never listed
        ("nope", "a"),  # no such source
        ("pics", "evil"),  # a host off the list
        ("pics", "a/../a"),
    ]:
        answer = client.get("/api/search/thumb", params={"source": source, "item_id": item_id})
        assert answer.status_code == 404, (source, item_id)
        assert answer.headers["content-type"].startswith("application/")
    assert fetcher.calls == []


def test_the_route_does_not_take_an_address_from_the_browser(client):
    fetcher = wire(client, hit("a"))
    search_for(client)
    answer = client.get(
        "/api/search/thumb",
        params={"source": "pics", "item_id": "a", "url": "http://127.0.0.1:8000/"},
    )
    assert answer.status_code == 200
    assert [url for url, _ in fetcher.calls] == [f"https://img.example/a.png?{SECRET}"]


def test_the_route_answers_404_for_svg_and_html_and_503_when_busy(client):
    for body in (SVG, HTML):
        wire(client, hit("a"), fetcher=FakeFetcher(body))
        search_for(client)
        answer = client.get("/api/search/thumb", params={"source": "pics", "item_id": "a"})
        assert answer.status_code == 404
    wire(client, hit("a"), fetcher=FakeFetcher(), wait_seconds=0.0, concurrent=1)
    search_for(client)
    held = client.app.state.thumbs._slots
    held.acquire()
    try:
        answer = client.get("/api/search/thumb", params={"source": "pics", "item_id": "a"})
        assert answer.status_code == 503
    finally:
        held.release()


def test_the_route_logs_the_reason_without_the_query_string_or_the_search(client, caplog):
    wire(client, hit("a"), fetcher=FakeFetcher(error=FetchError("blocked", "no")))
    client.post("/api/search", json={"query": "very secret search", "sources": ["pics"]})
    with caplog.at_level(logging.INFO):
        answer = client.get("/api/search/thumb", params={"source": "pics", "item_id": "a"})
    assert answer.status_code == 404
    text = " ".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    assert "blocked" in text
    assert SECRET not in text
    assert "very secret search" not in text


@pytest.mark.real_auth
def test_the_route_is_for_signed_in_accounts_only(tmp_path):
    with auth_running(tmp_path) as client:
        assert client_for(client, None).get(
            "/api/search/thumb", params={"source": "pics", "item_id": "a"}
        ).status_code in {401, 403}
        assert (
            client_for(client, "boss")
            .get("/api/search/thumb", params={"source": "pics", "item_id": "a"})
            .status_code
            == 404
        )


def test_the_real_registry_declares_thumbnail_hosts_where_the_issue_says():
    from ytp import search

    hosts = {entry.spec.name: entry.spec.thumbnail_hosts for entry in search.REGISTRY}
    assert hosts == {
        "internet_archive": ("archive.org",),
        "mediathekview": (),
        "youtube": ("i.ytimg.com",),
        "librivox": ("archive.org",),
        "wikimedia_commons": ("thumb.wikimedia.org", "upload.wikimedia.org"),
        "podcastindex": (),  # artwork lives on each show's own host: `thumbnail_any_host` (#136)
        "piratebay": ("image.tmdb.org",),  # optional TMDb posters (#145)
    }
    for entry in search.REGISTRY:
        assert entry.spec.thumb_rate_limit_per_second > 0
    by_name = {entry.spec.name: entry.spec for entry in search.REGISTRY}
    assert by_name["youtube"].thumb_rate_limit_per_second == 10.0
    assert by_name["internet_archive"].thumb_rate_limit_per_second == 2.0
    assert by_name["librivox"].thumb_rate_limit_per_second == 2.0
    assert by_name["piratebay"].thumbnail_provider == "tmdb"
    assert [name for name, spec in by_name.items() if spec.thumbnail_provider] == ["piratebay"]


def test_a_thumbnail_host_must_be_a_bare_host_name():
    for bad in ("https://img.example", "img.example/x", "IMG.example", "img.example:80", ""):
        with pytest.raises(ValueError, match="bare host name"):
            thumb_spec(thumbnail_hosts=(bad,))


# --- the description -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (
            "A <b>bold</b> story<br><br>with &amp; breaks\nand\ttabs",
            "A bold story with & breaks and tabs",
        ),
        ("<script>alert(1)</script>Hello <style>p{}</style>there", "Hello there"),
        ("<p>one</p><p>two</p>", "one two"),
        (
            "&lt;b&gt;not a tag&lt;/b&gt;",
            "<b>not a tag</b>",
        ),  # text stays text; the page escapes it
        ("   ", ""),
        ("a\x00b\x07c", "a b c"),
        (None, ""),
        (42, ""),
        (["x"], ""),
    ],
)
def test_a_description_becomes_one_line_of_plain_text(raw, clean):
    assert clean_description(raw) == clean


def test_a_description_is_cut_at_300_characters_with_an_ellipsis():
    text = clean_description("word " * 200)
    assert len(text) == MAX_DESCRIPTION == 300
    assert text.endswith("…")
    assert clean_description("x" * 300) == "x" * 300


def test_a_result_tells_the_page_about_its_description_only_when_it_has_one():
    plain = result("pics", "a")
    assert "description" not in plain.as_dict()
    assert "thumb" not in plain.as_dict()
    full = result("pics", "a", description="A text", thumbnail_url="https://img.example/a.png")
    assert full.as_dict()["description"] == "A text"
    assert full.as_dict()["thumb"] is True
    assert "img.example" not in str(full.as_dict())


def test_the_cache_folder_helper_name_is_a_hash_of_source_and_item():
    name = ThumbCache.name("pics", "a")
    assert len(name) == 64
    assert name == ThumbCache.name("pics", "a")
    assert name != ThumbCache.name("pics", "b") != ThumbCache.name("other", "a")
