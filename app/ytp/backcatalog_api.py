"""Loading a channel's whole back catalogue (issue #137); the idea and the rules are in
`ytp.backcatalog`. Mounted by `api`.

POST /api/subscriptions/{id}/backcatalog/preview
    Lists the channel with yt-dlp (nothing is downloaded; this can take a minute for a big
    channel) and answers what a run would take: 200 {"count": videos not downloaded yet,
    "listed": videos the channel has, "known": already in the queue, "skipped": {live, premiere,
    short}, "estimate_bytes": a rough size or null, "estimate_partial": true when some videos
    have no length (the size is then a minimum), "free_bytes": free space or null,
    "rate_limit": bytes per second of a back-catalogue download,
    "run": the channel's current run or null}. 404 unknown subscription (or not followed by the
    asker); 502/503/504/429 {"detail", "kind"}: YouTube could not be asked (a bot check is
    reported as it is: the app does not work around it).

POST /api/subscriptions/{id}/backcatalog
    Starts the run with the list of the preview (a fresh listing if the preview is older than
    10 minutes). 201 {"run": {...}}; 409 the channel already has a running or paused run;
    404 and the listing errors as above.

POST /api/subscriptions/{id}/backcatalog/pause | /continue | /cancel
    200 {"run": {...}} or 409 if the run is not in a state that allows it (pause: running;
    continue: paused; cancel: running or paused); 404 if there is no run. Cancelling deletes the
    run's waiting jobs; the download that is running finishes, finished files stay.

The run is part of `GET /api/subscriptions` (`backcatalog`: null, or {status running|paused|done|
cancelled, reason manual|bot_check|network|disk|null, paused_until, total, done, failed, waiting,
started_at}). The right is the one for subscribing: a follower of the channel, or an admin; the
run belongs to the subscription, so everybody who follows it sees and controls it.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import backcatalog, subscriptions
from .apiutil import PROBE_STATUS, may_use, problem
from .youtube import ProbeError

logger = logging.getLogger(__name__)


async def _context(request: Request, subscription_id: int):
    """(db, service, subscription, None) or (None, None, None, error response)."""
    db = request.app.state.db
    service = request.app.state.backcatalog
    if db is None or service is None:
        return None, None, None, problem(503, "The back catalogue is not available; see /health.")
    sub = await asyncio.to_thread(subscriptions.get, db, subscription_id)
    if sub is None or not await may_use(db, "channel", subscription_id, request.state.account):
        return None, None, None, problem(404, "no such subscription")
    return db, service, sub, None


def _listing_error(error: ProbeError) -> JSONResponse:
    logger.info("back catalogue listing failed", extra={"kind": error.kind})
    return JSONResponse(
        {"detail": error.message, "kind": error.kind}, status_code=PROBE_STATUS[error.kind]
    )


async def preview(subscription_id: int, request: Request) -> JSONResponse:
    db, service, sub, failure = await _context(request, subscription_id)
    if failure is not None:
        return failure
    try:
        found = await asyncio.to_thread(service.preview, sub)
    except ProbeError as error:
        return _listing_error(error)
    run = await asyncio.to_thread(
        lambda: backcatalog.view(db, backcatalog.get_run(db, subscription_id))
    )
    return JSONResponse(
        {**found.as_dict(service.free_bytes()), "rate_limit": service.rate_limit, "run": run}
    )


async def start(subscription_id: int, request: Request) -> JSONResponse:
    db, service, sub, failure = await _context(request, subscription_id)
    if failure is not None:
        return failure
    try:
        run = await asyncio.to_thread(service.start, sub, request.state.account.id)
    except backcatalog.RunActive:
        return problem(409, "this channel already has a back catalogue run")
    except ProbeError as error:
        return _listing_error(error)
    manager = request.app.state.backcatalog_manager
    if manager is not None:
        await asyncio.to_thread(manager.tick)  # the first videos are queued right away
    view = await asyncio.to_thread(backcatalog.view, db, run)
    return JSONResponse({"run": view}, status_code=201)


async def _control(subscription_id: int, request: Request, action: str) -> JSONResponse:
    db, _, _, failure = await _context(request, subscription_id)
    if failure is not None:
        return failure
    run = await asyncio.to_thread(backcatalog.get_run, db, subscription_id)
    if run is None:
        return problem(404, "this channel has no back catalogue run")
    if action == "pause":
        changed = await asyncio.to_thread(backcatalog.pause, db, run, "manual")
    elif action == "continue":
        changed = await asyncio.to_thread(backcatalog.resume, db, run)
    else:
        changed = await asyncio.to_thread(backcatalog.cancel, db, run) is not None
    if not changed:
        return problem(409, f"the run is {run.status}; it cannot be changed that way")
    logger.info("back catalogue " + action, extra={"subscription_id": subscription_id})
    fresh = await asyncio.to_thread(backcatalog.get_run, db, subscription_id)
    return JSONResponse({"run": await asyncio.to_thread(backcatalog.view, db, fresh)})


async def pause(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "pause")


async def resume(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "continue")


async def cancel(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "cancel")


def register(app: FastAPI) -> None:
    base = "/api/subscriptions/{subscription_id}/backcatalog"
    app.add_api_route(base + "/preview", preview, methods=["POST"])
    app.add_api_route(base, start, methods=["POST"])
    app.add_api_route(base + "/pause", pause, methods=["POST"])
    app.add_api_route(base + "/continue", resume, methods=["POST"])
    app.add_api_route(base + "/cancel", cancel, methods=["POST"])
