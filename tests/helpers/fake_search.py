"""Fake search sources for the tests of the search service and its API (#87, #88).

`fake_registry()` builds a registry of in-memory adapters: each answers `search()` from a list,
can be told to sleep, to fail, or to be off by default, and remembers what it was asked. Nothing
here touches the network.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from ytp.search import AdapterContext, RegisteredSource
from ytp.search.base import (
    DownloadPlan,
    EpisodeList,
    EpisodeResult,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
)


def spec_for(name: str, **overrides) -> SourceSpec:
    values = {
        "name": name,
        "label": name.replace("_", " ").title(),
        "homepage": f"https://{name}.example/",
        "api_docs": f"https://{name}.example/api",
        "legal_basis": "a test source: everything here is made up",
        "terms_url": f"https://{name}.example/terms",
        "rate_limit_per_second": 100.0,
        "user_agent": "youtube-premium tests",
        "allowed_hosts": (f"{name}.example", "cdn.example"),
        "kinds": ("direct",),
        "default_target": "movies",
    }
    values.update(overrides)
    return SourceSpec(**values)


def result(source: str, item_id: str, title: str | None = None, **overrides) -> SearchResult:
    values = {
        "source": source,
        "item_id": item_id,
        "title": title or f"{source} {item_id}",
        "page_url": f"https://{source}.example/details/{item_id}",
        "kind": "direct",
        "suggested_target": "movies",
    }
    values.update(overrides)
    return SearchResult(**values)


@dataclass
class FakeAdapter:
    spec: SourceSpec
    results: list[SearchResult] = field(default_factory=list)
    delay: float = 0.0  # seconds search() sleeps (in small steps, so it can stop at the deadline)
    error: Exception | None = None  # raised by search() instead of answering
    honour_deadline: bool = True
    total: object = None  # what the source says the whole query has (#104); None = it does not say
    unavailable: str | None = None  # why the source cannot be used (a missing key, #136)
    plans: dict[str, DownloadPlan] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)
    offsets: list[int] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        with self.lock:
            self.calls += 1
            self.queries.append(query)
            self.offsets.append(offset)
        if self.delay:
            end = time.monotonic() + self.delay
            while time.monotonic() < end:
                if self.honour_deadline and time.monotonic() > deadline:
                    raise SourceError(f"{self.spec.label} took too long")
                time.sleep(0.01)
        if self.error is not None:
            raise self.error
        # One page of the list, like a source with real paging; `more` tells a next page exists.
        page = SearchList(list(self.results)[offset : offset + limit])
        page.more = offset + limit < len(self.results)
        page.total = self.total
        return page

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        self.resolved.append(item_id)
        try:
            return self.plans[item_id]
        except KeyError:
            raise SourceError(f"{self.spec.label} does not know {item_id!r}") from None


def fake_registry(*adapters: FakeAdapter) -> tuple[RegisteredSource, ...]:
    """A registry whose factories hand out exactly these adapter objects."""
    return tuple(
        RegisteredSource(
            spec=adapter.spec,
            factory=(lambda ctx, a=adapter: a),
            unavailable=(lambda settings, a=adapter: a.unavailable)
            if adapter.unavailable
            else None,
        )
        for adapter in adapters
    )


def context() -> AdapterContext:
    return AdapterContext(settings=None, fetcher=None)


MEDIATHEK_QUERY = "mediathek"
SEASON_QUERY = (
    "staffelsuche"  # four episodes of one season, one of them twice, a pack, a film (#149)
)


@dataclass
class FakeMediathek(FakeAdapter):
    """A stand-in for MediathekView (#101): three episodes of one series, none of them numbered,
    listed newest first as the real API does. It answers only the query "mediathek" (and nothing
    for any other), so the other search tests keep their three hits; a download plan exists for
    each, and nothing is fetched (the test apps do not run the direct worker)."""

    season_results: list[SearchResult] = field(default_factory=list)

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if SEASON_QUERY in query.lower():  # the season of #149: named episodes, a pack and a film
            page = SearchList(list(self.season_results)[offset : offset + limit])
            page.more = offset + limit < len(self.season_results)
            return page
        if PROGRAMME_QUERY in query.lower():  # two hits that know their programme (#154)
            page = SearchList(
                [
                    result(
                        "mediathek",
                        item_id,
                        title=title,
                        page_url="",
                        kind="direct",
                        suggested_target="series",
                        suggested_metadata={"title": PROGRAMME},
                        published=published,
                        programme=PROGRAMME,
                        broadcaster=PROGRAMME_BROADCASTER,
                    )
                    for item_id, title, published in (
                        ("pg5", "Fünfte Folge", 1_795_500_000),
                        ("pg4", "Vierte Folge", 1_795_400_000),
                    )
                ][offset : offset + limit]
            )
            page.more = False
            return page
        if MEDIATHEK_QUERY not in query.lower():
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)

    def programme(self, topic, broadcaster, offset, deadline, size=50):
        """The programme's listing as the real adapter answers it (#154): one page of items."""
        from ytp.search.adapters.mediathekview import ProgrammePage

        found = [
            item
            for item in _programme_items()
            if item.topic == topic and (not broadcaster or item.channel == broadcaster)
        ]
        page = tuple(found[offset : offset + size])
        return ProgrammePage(page, len(found), len(page))

    def programme_of(self, item_id):
        if item_id in {item.api_id for item in _programme_items()}:
            return (PROGRAMME, PROGRAMME_BROADCASTER)
        return None


def mediathek_adapter() -> FakeMediathek:
    episodes = (("e3", "Das Finale", 300), ("e2", "Die Mitte", 200), ("e1", "Der Anfang", 100))
    adapter = FakeMediathek(
        spec_for(
            "mediathek",
            label="Mediathek",
            kinds=("direct",),
            allowed_hosts=("mediathek.example",),
            default_target="series",
        ),
        results=[
            result(
                "mediathek",
                item_id,
                title=title,
                page_url="",
                kind="direct",
                suggested_target="series",
                suggested_metadata={"title": "Die Serie"},
                published=published,
            )
            for item_id, title, published in episodes
        ],
    )
    seasons = (
        ("s0", "Ein Film ohne Folge", {"title": "Ein Film", "year": 2020}, "movies"),
        ("s3", "Die Serie S01E03 HD", {"title": "Die Serie"}, "series"),
        ("s1", "Die Serie S01E01 HD", {"title": "Die Serie"}, "series"),
        ("s2", "Die Serie S01E02 HD", {"title": "Die Serie"}, "series"),
        ("s2b", "Die Serie S01E02 Untertitel", {"title": "Die Serie"}, "series"),
        ("s4", "Die Serie S01E04 HD", {"title": "Die Serie"}, "series"),
        ("sp", "Die Serie S01 Komplett", {"title": "Die Serie"}, "series"),
    )
    adapter.season_results = [
        result(
            "mediathek",
            item_id,
            title=title,
            page_url="",
            kind="direct",
            suggested_target=target,
            suggested_metadata=metadata,
        )
        for item_id, title, metadata, target in seasons
    ]
    adapter.plans = {
        item_id: DownloadPlan(
            "direct", f"https://mediathek.example/{item_id}.mp4", title, extension_hint="mp4"
        )
        for item_id, title, _ in episodes
    }
    adapter.plans.update(
        {
            item_id: DownloadPlan(
                "direct", f"https://mediathek.example/{item_id}.mp4", title, extension_hint="mp4"
            )
            for item_id, title, _meta, _target in seasons
        }
    )
    adapter.plans.update(
        {
            item.api_id: DownloadPlan(
                "direct",
                f"https://mediathek.example/{item.api_id}.mp4",
                item.title,
                extension_hint="mp4",
            )
            for item in _programme_items()
        }
    )
    return adapter


PROGRAMME_QUERY = "sendungsuche"  # two episodes of one programme that can be subscribed (#154)
PROGRAMME = "Die Sendung"
PROGRAMME_BROADCASTER = "ARD"


def _programme_items():
    """The programme's whole listing, newest first: four on ARD, one on SWR (the dialog's
    broadcaster choice), none of them numbered."""
    from tests.helpers.mediathek import make_item

    def item(api_id, title, channel, published):
        # the addresses are on a host of the real adapter's list (the judge checks that one)
        return make_item(api_id, title, topic=PROGRAMME, channel=channel, published=published)

    return [
        item("pg5", "Fünfte Folge", PROGRAMME_BROADCASTER, 1_795_500_000),
        item("pg4", "Vierte Folge", PROGRAMME_BROADCASTER, 1_795_400_000),
        item("pg3", "Dritte Folge", "SWR", 1_795_300_000),
        item("pg2", "Zweite Folge", PROGRAMME_BROADCASTER, 1_795_200_000),
        item("pg1", "Erste Folge", PROGRAMME_BROADCASTER, 1_795_100_000),
    ]


MANY_QUERY = "viele"
MANY_HITS = 120


class FakeMany(FakeAdapter):
    """A source with 120 hits (#102): the page loads 50, then "load all" gets the rest. It answers
    only the query "viele", so the other search tests keep their three hits."""

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if MANY_QUERY not in query.lower():
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)


def many_adapter() -> FakeMany:
    return FakeMany(
        spec_for("many", label="Many", kinds=("direct",), allowed_hosts=("many.example",)),
        total=MANY_HITS,
        results=[
            result(
                "many",
                f"m{number:03d}",
                title=f"Folge {number}",
                page_url="",
                kind="direct",
                suggested_target="movies",
                suggested_metadata={"title": f"Folge {number}", "year": 2020},
            )
            for number in range(1, MANY_HITS + 1)
        ],
    )


PICTURES_QUERY = "bilder"
POSTER_QUERY = "poster"
POSTER_PICTURE = "poster"
POSTER_TITLE = "Poster Test"
PICTURE_HOST = "img.pics.example"
BROKEN_PICTURE = "broken"  # the item id of the hit whose picture never arrives (#135)


class FakePictures(FakeAdapter):
    """A source with thumbnails (#135): four hits with a picture (one whose picture is broken),
    answered only for the query "bilder" so the other search tests are not changed. Its pictures
    come from a stand-in fetcher (tests/ui/test_c60_ui_robot.py); nothing touches the network.
    The query "poster" answers one 2:3 hit for the portrait layout test (#145)."""

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        text = query.lower()
        if POSTER_QUERY in text:
            return SearchList([poster_result()], more=False)
        if PICTURES_QUERY not in text:
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)


def poster_result() -> SearchResult:
    return result(
        "pics",
        POSTER_PICTURE,
        title=POSTER_TITLE,
        page_url="",
        kind="direct",
        suggested_target="movies",
        suggested_metadata={"title": POSTER_TITLE, "year": 2020},
        thumbnail_url=f"https://{PICTURE_HOST}/{POSTER_PICTURE}.png?token=secret",
        thumbnail_shape="poster",
    )


def pictures_adapter() -> FakePictures:
    def picture(item_id: str, title: str, **extra) -> SearchResult:
        return result(
            "pics",
            item_id,
            title=title,
            page_url="",
            kind="direct",
            suggested_target="movies",
            suggested_metadata={"title": title, "year": 2012, **extra.pop("metadata", {})},
            thumbnail_url=f"https://{PICTURE_HOST}/{item_id}.png?token=secret",
            **extra,
        )

    hits = [
        picture(
            "bunny",
            "Big Buck Bunny",
            duration_s=635,
            size_bytes=276134947,
            published=1763100000,
            description=(
                "A large and lovable rabbit deals with three tiny bullies, "
                "led by a flying squirrel."
            ),
            metadata={"channel": "Blender Foundation"},
        ),
        picture(
            "long",
            "A very long title that goes on and on so that it needs two lines on a computer and "
            "perhaps three on a phone, and is cut after the second one",
            duration_s=3725,
            description="Words and more words. " * 30,
            metadata={"channel": "A channel with a rather long name as well"},
        ),
        picture(BROKEN_PICTURE, "The picture of this one never arrives", duration_s=61),
        picture("plain", "No duration and no description"),
    ]
    adapter = FakePictures(
        spec_for(
            "pics",
            label="Pictures",
            kinds=("direct",),
            allowed_hosts=("pics.example",),
            thumbnail_hosts=(PICTURE_HOST,),
        ),
        total=len(hits),
        results=hits,
    )
    adapter.plans = {
        hit.item_id: DownloadPlan(
            "direct", f"https://pics.example/{hit.item_id}.mp4", hit.title, extension_hint="mp4"
        )
        for hit in hits
    }
    poster = poster_result()
    adapter.plans[poster.item_id] = DownloadPlan(
        "direct", f"https://pics.example/{poster.item_id}.mp4", poster.title, extension_hint="mp4"
    )
    return adapter


PODCASTS_QUERY = "podcasts"
PODCAST_FEED = "https://feeds.example.org/fake-hour.xml"
SECOND_FEED = "https://feeds.example.org/second.xml"


@dataclass
class FakePodcasts(FakeAdapter):
    """The Podcast Index stand-in (#136): shows (kind "podcast") and their episodes, nothing from
    the network. `gate` limits it to one query so other tests keep their hits; `episode_items`
    maps a show's item id to its episodes, newest first; every `episodes()` call is recorded."""

    gate: str | None = None
    episode_items: dict[str, list[EpisodeResult]] = field(default_factory=dict)
    episode_calls: list[tuple[str, int, int]] = field(default_factory=list)
    episode_error: Exception | None = None

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if self.gate is not None and self.gate not in query.lower():
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)

    def episodes(self, item_id: str, offset: int, limit: int, deadline: float) -> EpisodeList:
        with self.lock:
            self.episode_calls.append((item_id, offset, limit))
        if self.episode_error is not None:
            raise self.episode_error
        every = self.episode_items.get(item_id, [])
        page = EpisodeList(every[offset : offset + limit])
        page.more = offset + limit < len(every)
        return page


def podcast_hit(item_id: str, title: str, feed: str, **extra) -> SearchResult:
    return result(
        "podcastindex",
        item_id,
        title=title,
        page_url=f"https://podcastindex.org/podcast/{item_id}",
        kind="podcast",
        suggested_target="podcast",
        suggested_metadata={"title": title, "author": "Fake Audio"},
        feed_url=feed,
        thumbnail_url=f"https://{PICTURE_HOST}/show-{item_id}.png",
        description=f"All about {title}.",
        episode_count=30,
        **extra,
    )


def podcast_episodes(show_id: str, count: int = 30, real_guids: tuple[str, ...] = ()):
    """`count` episodes, newest first. The first ones take `real_guids` (what the test's feed
    really has); the others are only in the directory."""
    episodes = []
    for number in range(1, count + 1):
        guid = real_guids[number - 1] if number <= len(real_guids) else f"ghost-{number}"
        episodes.append(
            EpisodeResult(
                source="podcastindex",
                item_id=f"{show_id}:{number}",
                title=f"Episode {number} of {show_id}",
                guid=guid,
                enclosure_url=f"https://media.example.org/{show_id}/{number}.mp3",
                published=1763000000 - number * 86400,
                duration_s=600 + number,
                size_bytes=1_000_000 + number,
                description=f"Notes of episode {number}.",
                thumbnail_url=f"https://{PICTURE_HOST}/ep-{show_id}-{number}.png",
            )
        )
    return episodes


def podcasts_adapter(*, gate: str | None = None, real_guids: tuple[str, ...] = ()) -> FakePodcasts:
    spec = spec_for(
        "podcastindex",
        label="Podcast Index",
        kinds=("podcast",),
        default_target="podcast",
        allowed_hosts=("podcastindex.org",),
        thumbnail_hosts=(),
        thumbnail_any_host=True,
    )
    adapter = FakePodcasts(
        spec,
        results=[
            podcast_hit("7001", "The Fake Hour", PODCAST_FEED),
            podcast_hit("7002", "Second Show", SECOND_FEED),
        ],
        gate=gate,
    )
    adapter.episode_items = {
        "7001": podcast_episodes("7001", 30, real_guids),
        "7002": podcast_episodes("7002", 3),
    }
    return adapter
