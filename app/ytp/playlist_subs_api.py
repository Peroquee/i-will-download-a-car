"""Subscribing to YouTube playlists (issue #156, part 4). The rules are in `ytp.playlist_subs` and
`ytp.playlist_poller`. Mounted by `api`.

A subscription is shared by everybody who follows it (the rule of the channels): the settings are
the first subscriber's, a later subscriber just follows, and it ends with its last follower. The
right is the one of subscribing: signed in; to act on one you follow, or be an admin. A subscription
the account may not see is the same 404 as one that does not exist.

POST /api/playlist-subscriptions
    {"playlist": "<id>", "target": "video"|"music", "max_height", "sponsorblock", "whole": false}
    The `playlist` is the id the input probe answered (checked against the playlist pattern; mixes
    and personal lists are refused with their kind). The playlist is listed afresh: everything that
    is in it now is the **baseline**, never loaded by a poll. `target` is `music` for audio only
    (always) or `video`; resolution and SponsorBlock follow the rules of a single download
    (`apiutil.job_options`, 403 without the right). With `"whole": true` the paced run of the
    whole playlist (part 1) starts at once with the same options. 201 {"subscription", "created",
    "run"} for a new subscription, 200 for one that already exists (the account now follows it);
    409 `too_many`; the listing errors as the probe's (404 private/not_found, 502 bot_check ...).

GET /api/playlist-subscriptions
    {"playlist_subscriptions": [...]}: the account's (an admin: all) with title, target, the last
    check, what the poller has seen (`known`, `queued`, `skipped`, `absent`), the followers and the
    run of "Load whole playlist" (`backcatalog`).

GET  /api/playlist-subscriptions/{id}/videos?offset=&limit=
    The tiles of the playlist (the popup of a subscription's "All videos"); the same answer as
    `GET /api/playlists/{playlist_id}/videos`.
DELETE /api/playlist-subscriptions/{id}[?everyone=1]
    Stop following (an admin can end it for everybody). The files and the Jellyfin items stay.
POST /api/playlist-subscriptions/{id}/poll
    Check now. 200 {"queued"}, 429 another check is running, the listing errors as above.
POST /api/playlist-subscriptions/{id}/backcatalog/preview | "" | /pause | /continue | /cancel
    "Load whole playlist": the paced run of part 1 with the subscription's options, owned by its
    followers (the answers of the channels' back catalogue, `ytp.backcatalog_api`).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr

from . import accounts, backcatalog, playlist_subs
from .apiutil import job_options, may_use, problem
from .feeds import FeedError
from .playlist_runs import NothingToDownload, PlaylistRuns, RunOptions
from .playlist_subs import PlaylistSubscription, TooManyPlaylistSubscriptions
from .playlists_api import checked_playlist_id, listing_error, tile_page
from .subscription_poller import PollBusy
from .youtube import ProbeError
from .youtube_jobs import is_spotify_playlist_key

logger = logging.getLogger(__name__)

FEED_STATUS = {
    "network": 502,
    "not_found": 404,
    "private": 404,
    "temporary": 503,
    "bot_check": 502,
    "bad_feed": 502,
}


class SubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    playlist: StrictStr
    target: Literal["video", "music"] = "video"
    max_height: object = None
    sponsorblock: object = None
    whole: StrictBool = False


def _runs(request: Request) -> PlaylistRuns | None:
    return getattr(request.app.state, "playlist_runs", None)


def options_of(sub: PlaylistSubscription) -> RunOptions:
    return RunOptions(
        target=sub.target,
        audio_only=sub.audio_only,
        max_height=sub.max_height,
        sponsorblock=sub.sponsorblock,
    )


async def _view(request: Request, sub: PlaylistSubscription) -> dict:
    db = request.app.state.db
    run = await asyncio.to_thread(backcatalog.get_playlist_run, db, sub.id)
    names = await asyncio.to_thread(accounts.follower_names_by_subscription, db, "playlist")
    account = request.state.account
    followed_by = names.get(sub.id, [])
    return {
        "kind": "playlist",
        "id": sub.id,
        "title": sub.title,
        "owner": sub.owner_name,
        "source": "spotify" if is_spotify_playlist_key(sub.playlist_id) else "youtube",
        "playlist_url": (
            f"https://open.spotify.com/playlist/{sub.playlist_id.partition(':')[2]}"
            if is_spotify_playlist_key(sub.playlist_id)
            else f"https://www.youtube.com/playlist?list={sub.playlist_id}"
        ),
        "target": sub.target,
        "audio_only": sub.audio_only,
        "max_height": sub.max_height,
        "enabled": sub.enabled,
        "created_at": sub.created_at,
        "last_checked": sub.last_checked,
        "last_error": sub.last_error,
        "counts": await asyncio.to_thread(playlist_subs.counts, db, sub.id),
        "follower_count": len(followed_by),
        "following": account.username in followed_by,
        # the names are the admin's to see, like on the channels' rows
        "followers": followed_by if account.is_admin else None,
        "backcatalog": await asyncio.to_thread(backcatalog.view, db, run),
    }


def _not_for_spotify(sub: PlaylistSubscription) -> JSONResponse | None:
    """The YouTube-only routes (its videos, "load the whole playlist") of a Spotify subscription."""
    if is_spotify_playlist_key(sub.playlist_id):
        return JSONResponse(
            {"detail": "this is a Spotify playlist: it has no YouTube listing", "kind": "spotify"},
            status_code=409,
        )
    return None


async def _subscription(request: Request, subscription_id: int):
    """(subscription, None) for one the asker may act on, else (None, the 404 / 503 answer)."""
    db = request.app.state.db
    if db is None or _runs(request) is None:
        return None, problem(503, "The database is not available; see /health.")
    sub = await asyncio.to_thread(playlist_subs.get, db, subscription_id)
    if sub is None or not await may_use(db, "playlist", subscription_id, request.state.account):
        return None, problem(404, "no such subscription")
    return sub, None


# ---------------------------------------------------------------------------------- routes


async def subscribe(body: SubscribeRequest, request: Request) -> JSONResponse:
    runs = _runs(request)
    db = request.app.state.db
    if runs is None or db is None:
        return problem(503, "The database is not available; see /health.")
    checked = checked_playlist_id(body.playlist)
    if isinstance(checked, JSONResponse):
        return checked
    chosen = job_options(request, body.max_height, body.sponsorblock)
    if isinstance(chosen, JSONResponse):
        return chosen
    max_height, sponsorblock_mode = chosen
    try:
        listing = await asyncio.to_thread(runs.relist, checked)
    except ProbeError as error:
        return listing_error(error)
    account = request.state.account
    try:
        sub, created = await asyncio.to_thread(
            lambda: playlist_subs.subscribe(
                db,
                account.id,
                checked,
                listing.title,
                listing.owner,
                [entry.video_id for entry in listing.entries],
                target=body.target,
                max_height=max_height,
                sponsorblock=sponsorblock_mode,
            )
        )
    except TooManyPlaylistSubscriptions:
        return JSONResponse(
            {"detail": "too many playlist subscriptions", "kind": "too_many"}, status_code=409
        )
    run = None
    if body.whole:
        try:
            started = await asyncio.to_thread(
                runs.start, checked, "all", options_of(sub), account.id
            )
            run = await asyncio.to_thread(backcatalog.view, db, started)
        except NothingToDownload:
            run = None
        except backcatalog.RunActive:
            current = await asyncio.to_thread(backcatalog.get_playlist_run, db, sub.id)
            run = await asyncio.to_thread(backcatalog.view, db, current)
        worker = request.app.state.youtube_worker
        if worker is not None:
            worker.wake()
    answer = {"subscription": await _view(request, sub), "created": created, "run": run}
    return JSONResponse(answer, status_code=201 if created else 200)


async def list_subscriptions(request: Request) -> JSONResponse:
    db = request.app.state.db
    if db is None:
        return problem(503, "The database is not available; see /health.")
    account = request.state.account
    if account.is_admin:
        subs = await asyncio.to_thread(playlist_subs.list_all, db)
    else:
        subs = await asyncio.to_thread(playlist_subs.list_for, db, account.id)
    return JSONResponse({"playlist_subscriptions": [await _view(request, sub) for sub in subs]})


async def subscription_videos(
    subscription_id: int, request: Request, offset: int = 0, limit: int = 24
) -> JSONResponse:
    sub, failure = await _subscription(request, subscription_id)
    if failure is not None:
        return failure
    if (refused := _not_for_spotify(sub)) is not None:
        return refused
    page = await tile_page(request, sub.playlist_id, max(0, offset), max(1, min(limit, 48)))
    if isinstance(page, JSONResponse):
        return page
    # the id the server knows: the page sends it back for a download (it is not trusted there)
    return JSONResponse({**page, "playlist_id": sub.playlist_id})


async def unsubscribe(subscription_id: int, request: Request, everyone: int = 0) -> Response:
    db = request.app.state.db
    if db is None:
        return problem(503, "The database is not available; see /health.")
    account = request.state.account
    if everyone and account.is_admin:
        if not await asyncio.to_thread(playlist_subs.end, db, subscription_id):
            return problem(404, "no such subscription")
        return Response(status_code=204)
    outcome = await asyncio.to_thread(playlist_subs.unfollow, db, subscription_id, account.id)
    if outcome == "none":
        return problem(404, "no such subscription")  # not following looks like not existing
    return Response(status_code=204)


async def poll_now(subscription_id: int, request: Request) -> JSONResponse:
    sub, failure = await _subscription(request, subscription_id)
    if failure is not None:
        return failure
    spotify = is_spotify_playlist_key(sub.playlist_id)
    poller = getattr(request.app.state, "spotify_poller" if spotify else "playlist_poller", None)
    if poller is None:
        return problem(503, "The playlist check is not available; see /health.")
    try:
        queued = await asyncio.to_thread(poller.poll_now, sub)
    except PollBusy:
        return problem(429, "Another check is running; try again in a moment.")
    except FeedError as error:
        return JSONResponse(
            {"detail": error.message, "kind": error.kind},
            status_code=FEED_STATUS.get(error.kind, 502),
        )
    return JSONResponse({"queued": queued})


# ------------------------------------------------------------------ the whole playlist (a run)


async def backcatalog_preview(subscription_id: int, request: Request) -> JSONResponse:
    sub, failure = await _subscription(request, subscription_id)
    if failure is not None:
        return failure
    if (refused := _not_for_spotify(sub)) is not None:
        return refused
    runs = _runs(request)
    try:
        found = await asyncio.to_thread(runs.preview, sub.playlist_id, "all", options_of(sub))
    except ProbeError as error:
        return listing_error(error)
    run = await asyncio.to_thread(backcatalog.get_playlist_run, request.app.state.db, sub.id)
    answer = found.as_dict(runs.free_bytes(), runs.rate_limit)
    answer["run"] = await asyncio.to_thread(backcatalog.view, request.app.state.db, run)
    return JSONResponse(answer)


async def backcatalog_start(subscription_id: int, request: Request) -> JSONResponse:
    sub, failure = await _subscription(request, subscription_id)
    if failure is not None:
        return failure
    if (refused := _not_for_spotify(sub)) is not None:
        return refused
    runs = _runs(request)
    try:
        run = await asyncio.to_thread(
            runs.start, sub.playlist_id, "all", options_of(sub), request.state.account.id
        )
    except ProbeError as error:
        return listing_error(error)
    except backcatalog.RunActive:
        return JSONResponse(
            {"detail": "this playlist is already being loaded", "kind": "active"}, status_code=409
        )
    except NothingToDownload:
        return JSONResponse({"detail": "nothing to load", "kind": "nothing"}, status_code=409)
    worker = request.app.state.youtube_worker
    if worker is not None:
        worker.wake()
    view = await asyncio.to_thread(backcatalog.view, request.app.state.db, run)
    return JSONResponse({"run": view}, status_code=201)


async def _control(subscription_id: int, request: Request, action: str) -> JSONResponse:
    sub, failure = await _subscription(request, subscription_id)
    if failure is not None:
        return failure
    db = request.app.state.db
    run = await asyncio.to_thread(backcatalog.get_playlist_run, db, sub.id)
    if run is None:
        return problem(404, "no such run")
    if action == "pause":
        changed = await asyncio.to_thread(backcatalog.pause, db, run, "manual")
    elif action == "continue":
        changed = await asyncio.to_thread(backcatalog.resume, db, run)
    else:
        changed = await asyncio.to_thread(backcatalog.cancel, db, run) is not None
    if not changed:
        return problem(409, f"the run cannot be {action}d in its state")
    current = await asyncio.to_thread(backcatalog.get_playlist_run, db, sub.id)
    return JSONResponse({"run": await asyncio.to_thread(backcatalog.view, db, current)})


async def backcatalog_pause(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "pause")


async def backcatalog_continue(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "continue")


async def backcatalog_cancel(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "cancel")


def register(app: FastAPI) -> None:
    base = "/api/playlist-subscriptions"
    app.add_api_route(base, subscribe, methods=["POST"])
    app.add_api_route(base, list_subscriptions, methods=["GET"])
    app.add_api_route(base + "/{subscription_id}/videos", subscription_videos, methods=["GET"])
    app.add_api_route(base + "/{subscription_id}", unsubscribe, methods=["DELETE"])
    app.add_api_route(base + "/{subscription_id}/poll", poll_now, methods=["POST"])
    run = base + "/{subscription_id}/backcatalog"
    app.add_api_route(run + "/preview", backcatalog_preview, methods=["POST"])
    app.add_api_route(run, backcatalog_start, methods=["POST"])
    app.add_api_route(run + "/pause", backcatalog_pause, methods=["POST"])
    app.add_api_route(run + "/continue", backcatalog_continue, methods=["POST"])
    app.add_api_route(run + "/cancel", backcatalog_cancel, methods=["POST"])
