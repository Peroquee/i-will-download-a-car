"""The search routes (issue #88, overview #86). Mounted by `api.register`.

GET  /api/search/sources          any account: every source with name, label, on/off, kinds,
                                  allowed hosts (the page checks result links against them) and
                                  default target. No secrets, no internals.
POST /api/search                  any account: {"query", "sources"?: [names],
                                  "page"?: {name: 1..10}} (50 hits per page, 500 per source) ->
                                  {"results": [...], "warnings": [{"source", "message"}],
                                   "sources": [the ones asked],
                                   "more": {name: a next page exists},
                                   "capped": {name: it exists but the 500 cap stops it},
                                   "total": {name: hits of the whole query, or null when
                                             the source does not say}}
                                  422 bad query, unknown source or bad page, 429 a search of
                                  this account is still running, 503 no source is switched on
GET  /api/search/thumb?source=&item_id=
                                  any account: the picture of a hit of a recent search (#135), from
                                  the disk cache or fetched from the source; PNG, JPEG or WebP,
                                  `nosniff`, cached for a day. The address is never the browser's:
                                  it is looked up here. 404 for anything that cannot be served (an
                                  unknown or expired hit, a source without thumbnails, a refused or
                                  broken picture), 503 when too many are being fetched.
PATCH /api/settings/search        admins only: {"source", "enabled"} -> the sources list above
                                  422 bad body or unknown source, 409 {"reason"} switching on a
                                  source that is unavailable (no API key, #136), 503 without a
                                  database
POST /api/search/subscribe, /api/search/episodes, /api/search/episode-download
                                  podcasts in the search (#136): see search_podcasts.py

The browser never sends a download address: a result's `item_id` is all it will give back
(`POST /api/search/download`, #90). The same-origin middleware and the login policy (`auth.POLICY`)
apply like for every other route; there is no new CSP exception.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr

from . import search_download, search_podcasts
from .apiutil import problem
from .search.base import InvalidQuery
from .search.service import (
    InvalidPage,
    NoSourceEnabled,
    SearchBusy,
    SearchService,
    SourceUnavailable,
    StateUnavailable,
    UnknownSource,
)
from .thumbs import ThumbBusy, ThumbMiss

logger = logging.getLogger(__name__)

MAX_SOURCES = 32


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: StrictStr
    # Left out = every switched-on source. Names only; the service refuses unknown ones (422).
    sources: list[StrictStr] | None = None
    # The page (1-based, 50 hits each) of the sources that are not on their first: {"name": 2}.
    # Strict integers; the range (1..MAX_PAGES) and the names are checked by the service (422).
    page: dict[StrictStr, StrictInt] | None = None


class SourceSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    enabled: StrictBool


def _service(request: Request) -> SearchService | None:
    return getattr(request.app.state, "search", None)


async def list_sources(request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    return JSONResponse({"sources": service.sources_view()})


async def search(body: SearchRequest, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    if body.sources is not None and len(body.sources) > MAX_SOURCES:
        return problem(422, "too many sources")
    if body.page is not None and len(body.page) > MAX_SOURCES:
        return problem(422, "too many sources in page")
    try:
        outcome = await service.search(
            body.query, request.state.account.id, sources=body.sources, pages=body.page
        )
    except (InvalidQuery, InvalidPage, UnknownSource) as error:
        return problem(422, str(error))
    except SearchBusy as error:
        return problem(429, str(error))
    except NoSourceEnabled as error:
        return problem(503, str(error))
    return JSONResponse(outcome.as_dict())


async def thumbnail(
    request: Request,
    source: str = Query(max_length=64),
    item_id: str = Query(max_length=200),
) -> Response:
    """One hit's thumbnail (#135). Every failure is a 404 without a body that says why (the
    page shows a placeholder); the reason is logged at INFO with the source, never with the
    address's query string or any search text."""
    thumbs = getattr(request.app.state, "thumbs", None)
    if thumbs is None:
        return problem(404, "no thumbnail")
    try:
        found = await asyncio.get_running_loop().run_in_executor(
            thumbs.executor, thumbs.get, source, item_id
        )
    except ThumbMiss as miss:
        logger.info("thumbnail not served", extra={"source": source[:40], "reason": miss.reason})
        return problem(404, "no thumbnail")
    except ThumbBusy as busy:
        logger.info("thumbnail busy", extra={"source": source[:40], "reason": str(busy)})
        return problem(503, "thumbnails are busy; try again in a moment")
    return Response(
        content=found.body,
        media_type=found.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=86400",
        },
    )


async def switch_source(body: SourceSwitch, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None or request.app.state.db is None:
        return problem(503, "The database is not available; see /health.")
    try:
        service.set_enabled(body.source, body.enabled)
    except UnknownSource as error:
        return problem(422, str(error))
    except SourceUnavailable as error:
        # e.g. the Podcast Index without its API key (#136): listed as unavailable, not an error
        return JSONResponse(
            {"detail": "this source cannot be used now", "reason": error.reason}, status_code=409
        )
    except StateUnavailable as error:
        return problem(503, str(error))
    logger.info(
        "search source switched",
        extra={
            "source": body.source,
            "enabled": body.enabled,
            "account_id": request.state.account.id,
        },
    )
    return JSONResponse({"sources": service.sources_view()})


def register(app: FastAPI) -> None:
    app.add_api_route("/api/search/sources", list_sources, methods=["GET"])
    app.add_api_route("/api/search", search, methods=["POST"])
    app.add_api_route("/api/search/thumb", thumbnail, methods=["GET"])
    app.add_api_route("/api/settings/search", switch_source, methods=["PATCH"])
    search_download.register(app)
    search_podcasts.register(app)
