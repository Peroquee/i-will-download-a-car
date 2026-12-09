"""The search routes (issue #88, overview #86). Mounted by `api.register`.

GET  /api/search/sources          any account: every source with name, label, on/off, kinds,
                                  allowed hosts (the page checks result links against them) and
                                  default target. No secrets, no internals. `last_selected`:
                                  the names this account searched with last (#159), only those
                                  still switched on; [] before its first search.
POST /api/search                  any account: {"query", "sources"?: [names]}. With
                                  `Accept: application/x-ndjson` the answer is NDJSON: a start
                                  event (10 hits per source, #142), one source event as soon as
                                  each source answers, then done. Without that header it is the
                                  older one-answer JSON (50 hits per page, `page` as before).
                                  400 an empty `sources` list (leave it out for "every source"),
                                  422 bad query/source/page, 429 a search of this account is
                                  still running, 503 no source is switched on. The names of an
                                  accepted search are saved as the account's `last_selected`.
POST /api/search/slice            any account: {"query", "sources"?: [names], "offset": 0..,
                                  "limit": 1..50} -> the next slice of the same search (25 more
                                  for "load more"), the JSON shape with results/warnings/more/
                                  capped/total. 422 bad query/source/offset/limit, 429 another
                                  query of this account is still running, 503 no source is on.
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
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr
from starlette.background import BackgroundTask

from . import search_choice, search_download, search_podcasts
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
    # The old JSON answer's page (1-based, 50 hits each); kept for clients that still use it.
    page: dict[StrictStr, StrictInt] | None = None


class SearchStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: StrictStr
    sources: list[StrictStr] | None = None


class SearchSliceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: StrictStr
    sources: list[StrictStr] | None = None
    # The slice of the same search: 0-based offset into the source's list and how many hits.
    offset: StrictInt = 0
    limit: StrictInt = 25


class SourceSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    enabled: StrictBool


def _service(request: Request) -> SearchService | None:
    return getattr(request.app.state, "search", None)


def _refused_sources(sources: list[str] | None) -> Response | None:
    """An empty list is a mistake (the page never sends one), not "every source" (that is: leave
    `sources` out). Too many names is a 422."""
    if sources is not None and not sources:
        return problem(400, "pick at least one source")
    if sources is not None and len(sources) > MAX_SOURCES:
        return problem(422, "too many sources")
    return None


def _remember_choice(request: Request, service: SearchService, sources: list[str] | None) -> None:
    """The sources of a submitted search are the user's choice next time (#159). A failure to
    store it never fails the search."""
    db = getattr(request.app.state, "db", None)
    if db is None or sources is None:
        return
    try:
        search_choice.save(
            db, request.state.account.id, [name for name in sources if service.enabled(name)]
        )
    except Exception:
        logger.warning("the search sources of the account were not saved", exc_info=True)


async def list_sources(request: Request) -> JSONResponse:
    """The sources, plus `last_selected`: the names this account searched with last time that are
    still switched on (#159). Empty for an account that has not searched yet."""
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    last: list[str] = []
    db = getattr(request.app.state, "db", None)
    if db is not None:
        last = search_choice.load(db, request.state.account.id, service.enabled_names())
    return JSONResponse({"sources": service.sources_view(), "last_selected": last})


async def search(body: SearchRequest, request: Request) -> Response:
    """The search. `Accept: application/x-ndjson` streams each source as it answers (#142); a
    client that does not ask for NDJSON gets the older one-answer JSON (50 hits per page)."""
    if "application/x-ndjson" in request.headers.get("accept", ""):
        return await search_stream(body, request)
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    refused = _refused_sources(body.sources)
    if refused is not None:
        return refused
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
    _remember_choice(request, service, body.sources)
    return JSONResponse(outcome.as_dict())


async def search_stream(body: SearchStreamRequest, request: Request) -> Response:
    """The first answer of the page, source by source (#142): NDJSON, each as soon as ready."""
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    refused = _refused_sources(body.sources)
    if refused is not None:
        return refused
    try:
        stream = service.open_stream(body.query, request.state.account.id, sources=body.sources)
    except (InvalidQuery, InvalidPage, UnknownSource) as error:
        return problem(422, str(error))
    except SearchBusy as error:
        return problem(429, str(error))
    except NoSourceEnabled as error:
        return problem(503, str(error))
    _remember_choice(request, service, body.sources)
    return StreamingResponse(
        stream.events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        background=BackgroundTask(stream.close),
    )


async def search_slice(body: SearchSliceRequest, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None:
        return problem(503, "the search is not available yet; see /health")
    refused = _refused_sources(body.sources)
    if refused is not None:
        return refused
    try:
        outcome = await service.slice(
            body.query,
            request.state.account.id,
            sources=body.sources,
            offset=body.offset,
            limit=body.limit,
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
    app.add_api_route("/api/search/slice", search_slice, methods=["POST"])
    app.add_api_route("/api/search/thumb", thumbnail, methods=["GET"])
    app.add_api_route("/api/settings/search", switch_source, methods=["PATCH"])
    search_download.register(app)
    search_podcasts.register(app)
