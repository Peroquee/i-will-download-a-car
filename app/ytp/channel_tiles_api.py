"""POST /api/channel/tiles: the tiles of a channel popup (issue #150, see channel_tiles.py).

    {"subscription": 5 | "source": "youtube", "item_id": "<video id>" | "channel": "<address>",
     "tab": "videos" | "streams", "offset": 0, "limit": 24}

The page names the channel by a subscription it follows (an admin: any), by a hit of a recent
search (`source` + `item_id`, the hit index the search keeps, like `/api/search/subscribe`) or, from
the input page, by the address that was pasted there (`channel`: a channel link, an @handle, a
channel id or the link of one of its videos, whatever `POST /api/subscriptions` takes). The server
resolves that address itself (the same lookup the subscription makes, kept for ten minutes so
scrolling does not repeat it); the page never sends a resolved id (`channel_id` is refused). An
unknown or forgotten hit and a subscription the account does not follow are the same 404.

200 `{tiles, more, available, tab, channel: {name, subscription_id, logo}}`. A tile is a hit of the
search (the same fields, so the download dialog takes it as it is) plus `views`, `approx` (its date
is YouTube's "3 weeks ago", coarse), `live` (a finished live stream) and `state` (`done` = already
downloaded, `active` = queued or running; with `can_redownload` for a finished one, #138).
`available` is false for a channel without that tab (no Streams tab). A lookup that fails (a
YouTube bot check, the network, an unknown channel) is the error answer of every other lookup:
`{detail, kind}` with the status of the kind (502 for a bot check, 404 for a missing channel, ...).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

from . import accounts, jobs, subscriptions
from .apiutil import PROBE_STATUS, may_use, problem
from .channel_tiles import MAX_TILES, PAGE_SIZE, ChannelTiles
from .channel_videos import TileEntry
from .channels import InvalidChannel, parse_channel_ref
from .search.base import InvalidItemId, SearchResult, validate_item_id
from .search.service import SearchService, UnknownSource
from .youtube import ProbeError
from .youtube_jobs import JOB_TYPE, job_external_id

logger = logging.getLogger(__name__)

SOURCE = "youtube"  # the tiles are hits of the YouTube search source


class TilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subscription: StrictInt | None = None
    source: StrictStr | None = None
    item_id: StrictStr | None = None
    channel: StrictStr | None = None
    tab: Literal["videos", "streams"] = "videos"
    offset: StrictInt = Field(default=0, ge=0, le=MAX_TILES)
    limit: StrictInt = Field(default=PAGE_SIZE, ge=1, le=PAGE_SIZE * 2)

    @model_validator(mode="after")
    def _one_way_to_name_the_channel(self) -> TilesRequest:
        by_hit = self.source is not None or self.item_id is not None
        ways = (self.subscription is not None) + by_hit + (self.channel is not None)
        if ways != 1:
            raise ValueError("name the channel in one way: a subscription, a hit or an address")
        if by_hit and (self.source is None or self.item_id is None):
            raise ValueError("a hit is named by source and item_id")
        if self.channel is not None:
            try:
                parse_channel_ref(self.channel)
            except InvalidChannel as error:
                raise ValueError(str(error)) from None
        return self


def _service(request: Request) -> SearchService | None:
    return getattr(request.app.state, "search", None)


async def _channel_of(request: Request, body: TilesRequest, service: SearchService):
    """(channel id, name, subscription id or None), or None when the asker may not name it.
    Raises ProbeError when an address cannot be resolved."""
    db = request.app.state.db
    account = request.state.account
    if body.channel is not None:
        return await _resolve(request, body.channel)
    if body.subscription is not None:
        sub = await asyncio.to_thread(subscriptions.get, db, body.subscription)
        if sub is None or sub.target != "video":
            return None
        if not await may_use(db, "channel", sub.id, account):
            return None  # never 403: a subscription of somebody else is just not there
        return sub.channel_id, sub.channel_name, sub.id
    try:
        service.spec(body.source or "")
        validate_item_id(body.item_id or "")
    except (UnknownSource, InvalidItemId):
        return None
    if not service.enabled(body.source or ""):
        return None
    ref = service.hit_index.get((body.source, body.item_id))
    if ref is None or ref.kind != "channel" or not ref.channel_id:
        return None
    return ref.channel_id, ref.title, None


async def _resolve(request: Request, address: str):
    """The channel an address names, from the server's own lookup (kept ten minutes)."""
    tiles: ChannelTiles = request.app.state.channel_tiles
    ref = parse_channel_ref(address)
    key = (ref.kind, ref.value)
    found = tiles.resolved.get(key)
    if found is None:
        resolver = request.app.state.channels
        if resolver is None:
            raise ProbeError("unknown", "The channel lookup is not available.")
        channel = await resolver.resolve(ref)
        found = (channel.channel_id, channel.name)
        tiles.resolved.put(key, found)
    return found[0], found[1], None


def _result(entry: TileEntry, source: str, channel_id: str, channel_name: str) -> SearchResult:
    """A tile as the search's own hit: the same shape the download dialog takes (#140)."""
    metadata: dict[str, object] = {"title": entry.title or entry.video_id}
    if channel_name:
        metadata["channel"] = channel_name
    return SearchResult(
        source=source,
        item_id=entry.video_id,
        title=entry.title or entry.video_id,
        # Rebuilt from the id, as the search does: nothing from the listing is trusted but the id.
        page_url=f"https://www.youtube.com/watch?v={entry.video_id}",
        thumbnail_url=f"https://i.ytimg.com/vi/{entry.video_id}/mqdefault.jpg",
        duration_s=entry.duration or None,
        kind="youtube",
        suggested_target="video",
        suggested_metadata=metadata,
        channel_id=channel_id,
        published=entry.timestamp,
    )


async def tiles(body: TilesRequest, request: Request) -> JSONResponse:
    service = _service(request)
    lister: ChannelTiles | None = getattr(request.app.state, "channel_tiles", None)
    db = request.app.state.db
    if service is None or lister is None or db is None:
        return problem(503, "the search is not available yet; see /health")
    try:
        named = await _channel_of(request, body, service)
    except ProbeError as error:
        logger.info("channel lookup failed", extra={"kind": error.kind})
        return JSONResponse(
            {"detail": error.message, "kind": error.kind},
            status_code=PROBE_STATUS.get(error.kind, 502),
        )
    if named is None:
        return problem(
            404, "this channel is not available; open it from a search or a subscription"
        )
    channel_id, name, subscription_id = named
    try:
        page = await asyncio.to_thread(lister.page, channel_id, body.tab, body.offset, body.limit)
    except ProbeError as error:
        logger.info("channel tiles failed", extra={"kind": error.kind, "tab": body.tab})
        return JSONResponse(
            {"detail": error.message, "kind": error.kind},
            status_code=PROBE_STATUS.get(error.kind, 502),
        )
    # The tiles are hits of the source the channel was opened from (the YouTube search); a
    # subscription has no hit, so its tiles are YouTube's.
    source = body.source if body.subscription is None else SOURCE
    results = [_result(entry, source or SOURCE, channel_id, name) for entry in page.tiles]
    try:
        kept = service.remember_hits(source or SOURCE, results)
    except UnknownSource:
        return problem(503, "the YouTube search source is not available; see /health")
    states = await asyncio.to_thread(
        jobs.states_for, db, JOB_TYPE, [job_external_id(r.item_id) for r in kept]
    )
    views = []
    for entry, result in zip(page.tiles, kept, strict=True):
        view = result.as_dict()
        view["views"] = entry.views
        if entry.timestamp is not None:
            view["approx"] = True
        if entry.finished_stream:
            view["live"] = True
        state = states.get(job_external_id(result.item_id))
        if state:
            view["state"] = state
            view["can_redownload"] = state == "done"
        views.append(view)
    followed = subscription_id
    if followed is None:
        try:
            followed = (
                await asyncio.to_thread(accounts.followed_refs, db, request.state.account.id)
            )[1].get(channel_id)
        except Exception:
            logger.warning("followed channels not read", exc_info=True)
    logos = request.app.state.logos
    return JSONResponse(
        {
            "tiles": views,
            "more": page.more,
            "available": page.available,
            "tab": body.tab,
            "channel": {
                "name": name,
                "subscription_id": followed,
                "logo": bool(followed and logos is not None and logos.has("channel", followed)),
            },
        }
    )


def register(app: FastAPI) -> None:
    app.add_api_route("/api/channel/tiles", tiles, methods=["POST"])
