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
PATCH /api/settings/search        admins only: {"source", "enabled"} -> the sources list above
                                  422 bad body or unknown source, 503 without a database

The browser never sends a download address: a result's `item_id` is all it will give back
(`POST /api/search/download`, #90). The same-origin middleware and the login policy (`auth.POLICY`)
apply like for every other route; there is no new CSP exception.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr

from . import search_download
from .apiutil import problem
from .search.base import InvalidQuery
from .search.service import (
    InvalidPage,
    NoSourceEnabled,
    SearchBusy,
    SearchService,
    StateUnavailable,
    UnknownSource,
)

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


async def switch_source(body: SourceSwitch, request: Request) -> JSONResponse:
    service = _service(request)
    if service is None or request.app.state.db is None:
        return problem(503, "The database is not available; see /health.")
    try:
        service.set_enabled(body.source, body.enabled)
    except UnknownSource as error:
        return problem(422, str(error))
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
    app.add_api_route("/api/settings/search", switch_source, methods=["PATCH"])
    search_download.register(app)
