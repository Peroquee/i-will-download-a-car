"""Podcasts and subscriptions in the search (issue #136, overview #86). Mounted by `search_api`.

POST /api/search/subscribe   {"source", "item_id", "name"?, "backfill"?, "target"?, "audio_only"?,
                              "max_height"?}
    Subscribes to the show of a podcast hit, or to the channel of a YouTube hit. The page names
    the hit only; the feed address or the channel id come from the server's own index of recent
    results (`SearchService.hit_index`), so an unknown or forgotten hit is a 404 and no address of
    the browser is ever used. The subscription itself is made by the SAME functions as the
    existing routes (`podcasts_api.subscribe_podcast`, `subscriptions_api.subscribe_channel`):
    same options, same limits, same follower logic, same errors and answers. A podcast takes
    `name` and `backfill` (0 to 20) only; a channel the options of `POST /api/subscriptions`.

POST /api/search/episodes    {"source", "item_id", "offset", "limit"}
    The episodes of a podcast hit, newest first: `limit` 5 (offset 0) or 20 (every "more"), at
    most 100 per show. 200 {"episodes": [...], "more": bool}; 404 unknown or forgotten hit, 409
    the source is unavailable (no API key) or switched off, 422 a page that is not allowed, 429
    too many requests of this account, 502 the directory failed (the message is safe to show).

POST /api/search/episode-download   {"source", "item_id", "high_priority"?}
    Downloads ONE episode listed by the call above. The app reads the show's feed itself (the
    existing podcast checks) and picks the episode by the app's own key, so an episode that the
    input page or a subscription already queued is a duplicate here too (200 `duplicate: true`).
    404 for an unknown or forgotten episode or one the feed no longer lists.

Every route is for signed-in accounts, like the subscription pages themselves.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, ValidationError

from . import podcast_subscriptions, podcasts_api, subscriptions, subscriptions_api
from .apiutil import problem
from .metadata import Name
from .podcasts import episode_key
from .search.base import InvalidItemId, SourceError, validate_item_id
from .search.service import (
    HitRef,
    InvalidPage,
    NoSourceEnabled,
    SearchBusy,
    SearchService,
    SourceUnavailable,
    UnknownHit,
    UnknownSource,
)

logger = logging.getLogger(__name__)

EPISODES_SECONDS = 20.0


class SubscribeHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    item_id: StrictStr
    name: Name | None = None
    backfill: int = Field(default=0, ge=0, le=podcast_subscriptions.MAX_BACKFILL, strict=True)
    # a channel's options (the same as `POST /api/subscriptions`); a podcast takes none of them
    target: Literal["video", "podcast"] = "video"
    audio_only: StrictBool = False
    max_height: object = None


class EpisodesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    item_id: StrictStr
    offset: StrictInt = 0
    limit: StrictInt


class EpisodeDownload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    item_id: StrictStr
    high_priority: StrictBool = False
    # The person's answer to "already downloaded, download again?" (#138): only for a finished job.
    redownload: StrictBool = False


def _service(request: Request) -> SearchService | None:
    return getattr(request.app.state, "search", None)


def _hit(service: SearchService, source: str, item_id: str) -> HitRef | None:
    """The server-side record of a hit the asker may name, or None: an unknown source, an item id
    of the wrong shape, a source that is off or unavailable, a hit not listed lately."""
    try:
        service.spec(source)
        validate_item_id(item_id)
    except (UnknownSource, InvalidItemId):
        return None
    if not service.enabled(source):
        return None
    return service.hit_index.get((source, item_id))


async def subscribe(body: SubscribeHit, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    ref = _hit(service, body.source, body.item_id)
    if ref is None or ref.kind not in ("podcast", "channel"):
        return problem(404, "this hit is not in a recent search; search again")
    if ref.kind == "podcast":
        if body.target != "video" or body.audio_only or body.max_height is not None:
            return problem(422, "a podcast takes a name and the number of older episodes only")
        logger.info("search subscribe", extra={"source": body.source, "kind": "podcast"})
        return await podcasts_api.subscribe_podcast(request, ref.feed_url, body.name, body.backfill)
    if body.backfill > subscriptions.MAX_BACKFILL:
        return problem(422, f"at most {subscriptions.MAX_BACKFILL} older videos")
    try:
        channel_request = subscriptions_api.SubscribeRequest(
            channel=ref.channel_id,
            name=body.name,
            backfill=body.backfill,
            target=body.target,
            audio_only=body.audio_only,
            max_height=body.max_height,
        )
    except ValidationError as error:
        first = error.errors()[0] if error.errors() else {}
        return problem(422, str(first.get("msg", "the subscription options are not valid")))
    logger.info("search subscribe", extra={"source": body.source, "kind": "channel"})
    return await subscriptions_api.subscribe_channel(request, channel_request)


async def episodes(body: EpisodesRequest, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    try:
        service.spec(body.source)
        validate_item_id(body.item_id)
    except (UnknownSource, InvalidItemId):
        return problem(404, "this podcast is not in a recent search; search again")
    deadline = time.monotonic() + EPISODES_SECONDS
    try:
        found = await asyncio.to_thread(
            service.episodes,
            body.source,
            body.item_id,
            body.offset,
            body.limit,
            deadline,
            request.state.account.id,
        )
    except UnknownHit as error:
        return problem(404, str(error))
    except (SourceUnavailable, NoSourceEnabled) as error:
        reason = error.reason if isinstance(error, SourceUnavailable) else "switched_off"
        return JSONResponse(
            {"detail": "this source cannot be used now", "reason": reason}, status_code=409
        )
    except InvalidPage as error:
        return problem(422, str(error))
    except SearchBusy as error:
        return problem(429, str(error))
    except SourceError as error:
        return problem(502, str(error))
    return JSONResponse({"episodes": [episode.as_dict() for episode in found], "more": found.more})


async def download_episode(body: EpisodeDownload, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    ref = _hit(service, body.source, body.item_id)
    if ref is None or ref.kind != "episode":
        return problem(404, "this episode is not in a recent search; open the podcast again")

    def pick(podcast):
        """The feed's own episode for the directory's: the same key as everywhere, else the file."""
        identity = ref.guid[:500] or ref.enclosure_url
        wanted = episode_key(podcast.feed_url, identity)
        found = next((e for e in podcast.episodes if e.key == wanted), None)
        if found is None and ref.enclosure_url:
            found = next(
                (e for e in podcast.episodes if e.enclosure_url == ref.enclosure_url), None
            )
        return found

    logger.info("search episode download", extra={"source": body.source})
    return await podcasts_api.queue_podcast_episode(
        request, ref.feed_url, pick, None, body.high_priority, redownload=body.redownload
    )


def register(app: FastAPI) -> None:
    app.add_api_route("/api/search/subscribe", subscribe, methods=["POST"])
    app.add_api_route("/api/search/episodes", episodes, methods=["POST"])
    app.add_api_route("/api/search/episode-download", download_episode, methods=["POST"])
