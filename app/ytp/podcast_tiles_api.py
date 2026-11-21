"""POST /api/podcast/tiles: the episodes of a podcast as tiles (issue #150, the popup of a feed).

    {"subscription": 5 | "feed": "<address>", "offset": 0, "limit": 24}

The same popup as a channel's, for a podcast: every episode of the feed, newest first, a page at a
time (24, the feed's own limit of `podcasts.MAX_EPISODES` at most). The page names the podcast by a
podcast subscription it follows (an admin: any; another account's is a 404, never a 403) or by the
feed address that was pasted on the input page, validated exactly like `POST /api/podcasts/probe`
(`normalise_feed_url`, then the feed client's own checks and limits). The feed is read by the
app (`SafeFetcher`, over the podcast egress) and kept ten minutes, so scrolling does not read it
again; at most a few feed lookups run at once, like the probe.

200 `{tiles, more, podcast: {title, subscription_id, logo}}`. A tile has the shape of a podcast
episode of the search (`kind: "episode"`, the app's own `item_id` = the episode key, `title`,
`published`, `duration_s`, `size_bytes`) plus `thumb` (the episode's own picture, else the show's
cover) and the #138 mark `state` (`done` / `active`, with `can_redownload`). The pictures are only
the thumbnail service's: each address goes into the search's thumbnail index (https, public
addresses only, the fetcher's size and redirect limits), nothing else. Downloading an episode is the
input page's route (`POST /api/podcasts/episode`), which reads the feed itself.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from . import jobs, podcast_subscriptions
from .apiutil import may_use, problem
from .channel_tiles import MAX_TILES, PAGE_SIZE
from .podcast_jobs import JOB_TYPE
from .podcasts import Episode, Podcast, PodcastError, normalise_feed_url
from .podcasts_api import _busy, _context, _load, _subscription_for, failure
from .search.base import EpisodeResult
from .search.service import SearchService, TtlMap

logger = logging.getLogger(__name__)

SOURCE = "podcastindex"  # the source whose thumbnail rule is "any public https host" (#136)
CACHE_SECONDS = 600.0
CACHE_ENTRIES = 100


class PodcastTilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subscription: StrictInt | None = None
    feed: StrictStr | None = None
    offset: StrictInt = Field(default=0, ge=0, le=MAX_TILES)
    limit: StrictInt = Field(default=PAGE_SIZE, ge=1, le=PAGE_SIZE * 2)

    @field_validator("feed")
    @classmethod
    def _feed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return normalise_feed_url(value)
        except PodcastError as error:
            raise PydanticCustomError(
                "feed_invalid", "{reason}", {"reason": error.message}
            ) from None

    @model_validator(mode="after")
    def _one_way(self) -> PodcastTilesRequest:
        if (self.subscription is None) == (self.feed is None):
            raise ValueError("name the podcast by a subscription or by a feed address")
        return self


class FeedCache:
    """The parsed feeds of the popups, ten minutes, one read at a time per feed."""

    def __init__(self, *, clock=time.monotonic, seconds: float = CACHE_SECONDS):
        self._podcasts = TtlMap(CACHE_ENTRIES, seconds, clock=clock)
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def get(self, feeds, feed_url: str) -> Podcast:
        """The feed, from the cache or read now (blocking). Raises PodcastError."""
        with self._guard:
            lock = self._locks.setdefault(feed_url, threading.Lock())
        with lock:
            found = self._podcasts.get(feed_url)
            if found is None:
                found = _load(feeds, feed_url)
                self._podcasts.put(feed_url, found)
            return found


def _service(request: Request) -> SearchService | None:
    return getattr(request.app.state, "search", None)


def _episode_result(episode: Episode, podcast: Podcast) -> EpisodeResult:
    return EpisodeResult(
        source=SOURCE,
        item_id=episode.key,
        title=" ".join(episode.title.split())[:300] or "(untitled)",
        published=int(episode.published.timestamp()),
        duration_s=episode.duration,
        size_bytes=episode.size,
        thumbnail_url=episode.image_url or podcast.image_url or "",
    )


async def tiles(body: PodcastTilesRequest, request: Request) -> JSONResponse:
    service = _service(request)
    cache: FeedCache | None = getattr(request.app.state, "feed_cache", None)
    db, feeds, failed = _context(request)
    if failed is not None:
        return failed
    if service is None or cache is None:
        return problem(503, "the search is not available yet; see /health")
    account = request.state.account
    subscription = None
    if body.subscription is not None:
        subscription = await asyncio.to_thread(podcast_subscriptions.get, db, body.subscription)
        if subscription is None or not await may_use(db, "podcast", subscription.id, account):
            return problem(404, "this podcast is not available; open it from a subscription")
        feed_url = subscription.feed_url
    else:
        feed_url = body.feed or ""
    try:
        podcast = await asyncio.to_thread(cache.get, feeds, feed_url)
    except PodcastError as error:
        if error.kind == "busy":
            return _busy()
        logger.info("podcast tiles failed", extra={"kind": error.kind})
        return failure(error)
    episodes = podcast.episodes[:MAX_TILES]
    page = episodes[body.offset : body.offset + body.limit]
    results = [_episode_result(episode, podcast) for episode in page]
    spec = service.spec(SOURCE)
    kept: list[EpisodeResult] = []
    for result in results:
        if result.thumbnail_url and not (
            service.serves_thumbnails(SOURCE) and service.thumb_index.remember(spec, result)
        ):
            result = EpisodeResult(**{**result.__dict__, "thumbnail_url": ""})
        kept.append(result)
    states = await asyncio.to_thread(jobs.states_for, db, JOB_TYPE, [e.key for e in page])
    views = []
    for result in kept:
        view = result.as_dict()
        state = states.get(result.item_id)
        if state:
            view["state"] = state
            view["can_redownload"] = state == "done"
        views.append(view)
    if subscription is None:
        subscription = await asyncio.to_thread(_subscription_for, db, feed_url)
        if subscription is not None and not await may_use(db, "podcast", subscription.id, account):
            subscription = None
    logos = request.app.state.logos
    followed = subscription.id if subscription else None
    return JSONResponse(
        {
            "tiles": views,
            "more": body.offset + body.limit < len(episodes),
            "podcast": {
                "title": podcast.title,
                "subscription_id": followed,
                "logo": bool(followed and logos is not None and logos.has("podcast", followed)),
            },
        }
    )


def register(app: FastAPI) -> None:
    app.add_api_route("/api/podcast/tiles", tiles, methods=["POST"])
