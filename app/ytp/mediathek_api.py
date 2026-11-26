"""Mediathek subscriptions over HTTP (issue #154). The rules are in `ytp.mediathek_match`,
`ytp.mediathek_core` and `ytp.mediathek_poller`; mounted by `api`. Every route is for a signed-in
account; the subscription is shared by its followers like the YouTube and podcast ones.

POST /api/mediathek/preview
    {"item_id": "<a MediathekView search hit>"} or {"topic": "Tatort", "broadcaster": "ARD"},
    optional filters (below). Reads the programme's listing (up to 1000 hits, one request per
    second: this takes up to about 20 seconds) and answers 200 {"topic", "broadcasters":
    [{"name", "count"}], "count": episodes the filters would take (for the chosen broadcaster, or
    all), "listed", "total", "truncated"}. 422 for a bad body or a hit that is no longer known
    (search again); 502/503 {"detail", "kind"} when MediathekView cannot be asked.

POST /api/mediathek
    Subscribe. {"item_id" | "topic" (+ "broadcaster"), "any_broadcaster": false, "mode": "new" |
    "all", "min_minutes": 10, "skip_audio_description": true, "skip_sign_language": true,
    "skip_extras": true, "skip_words": [], "quality": "hd" | "normal" | "low", "poll_minutes":
    null | 0 | 60..1440}. With an `item_id` the hit's broadcaster is used unless `any_broadcaster`.
    `mode: "new"` (default) takes only episodes that appear after subscribing; "all" also loads
    what is there, as a throttled run. 201 {subscription..., "candidates", "run"} for a new one,
    200 with "duplicate": true when the programme is already subscribed (the caller joins it).

GET /api/mediathek
    {"mediathek": [{... the subscription, "following", "follower_count", ("followers" for an
    admin), "next_check", "episodes": {"queued", "skipped", "gone", "todo"}, "skipped_by": {...},
    "backcatalog": run or null}]}. An admin sees all, a user the ones they follow.

PATCH /api/mediathek/{id}
    Any of enabled, min_minutes, skip_audio_description, skip_sign_language, skip_extras,
    skip_words, quality, poll_minutes (0 = paused, null = the default), poll_at.
DELETE /api/mediathek/{id}[?everyone=1]      stop following (an admin can end it for everybody)
POST   /api/mediathek/{id}/poll              check now: 200 {..., "queued": n}
GET    /api/mediathek/{id}/episodes?limit=30  what it has taken (queued, waiting, gone), newest first
POST   /api/mediathek/{id}/backcatalog/preview | "" | /pause | /continue | /cancel
    The throttled "load all" of #137 for this subscription, same answers as the YouTube routes.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from . import (
    accounts,
    backcatalog,
    mediathek_match,
    mediathek_service,
    mediathek_subscriptions,
    poll_schedule,
    resolution,
)
from .apiutil import may_use, problem
from .mediathek_core import MediathekError
from .mediathek_match import Filters
from .search.base import InvalidItemId, InvalidQuery, validate_item_id, validate_query
from .subscription_poller import PollBusy
from .timeutil import now_text, parse_time_or_none

logger = logging.getLogger(__name__)

STATUS = {"unavailable": 503, "source": 502}


class Choices(BaseModel):
    """The filters and settings of a subscription (all optional: the defaults of the owner)."""

    model_config = ConfigDict(extra="forbid")

    min_minutes: int | None = Field(
        default=None, ge=0, le=mediathek_match.MAX_MIN_MINUTES, strict=True
    )
    skip_audio_description: StrictBool | None = None
    skip_sign_language: StrictBool | None = None
    skip_extras: StrictBool | None = None
    skip_words: list[str] | None = None
    quality: Literal["hd", "normal", "low"] | None = None

    def filters(self) -> Filters:
        try:
            words = mediathek_match.clean_words(self.skip_words or ())
        except ValueError as error:
            raise ValueError(str(error)) from None
        return Filters(
            self.min_minutes
            if self.min_minutes is not None
            else mediathek_match.DEFAULT_MIN_MINUTES,
            True if self.skip_audio_description is None else self.skip_audio_description,
            True if self.skip_sign_language is None else self.skip_sign_language,
            True if self.skip_extras is None else self.skip_extras,
            words,
        )


class Programme(Choices):
    item_id: str | None = None
    topic: str | None = None
    broadcaster: str | None = None
    any_broadcaster: StrictBool = False


class PreviewRequest(Programme):
    pass


class SubscribeRequest(Programme):
    mode: Literal["new", "all"] = "new"
    poll_minutes: Annotated[int, Field(strict=True)] | None = None


def _poll_minutes_valid(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return (
        value == 0
        or mediathek_subscriptions.POLL_MIN_MINUTES
        <= value
        <= mediathek_subscriptions.POLL_MAX_MINUTES
    )


POLL_HELP = (
    "poll_minutes must be 0 (paused) or between "
    f"{mediathek_subscriptions.POLL_MIN_MINUTES} and "
    f"{mediathek_subscriptions.POLL_MAX_MINUTES} minutes"
)


def _failure(error: MediathekError) -> JSONResponse:
    return JSONResponse(
        {"detail": error.message, "kind": error.kind}, status_code=STATUS.get(error.kind, 502)
    )


def _programme(request: Request, body: Programme) -> tuple[str, str] | JSONResponse:
    """(topic, broadcaster) of the request, or the error answer (a hit's broadcaster by default)."""
    client = request.app.state.mediathek_client
    if body.item_id:
        try:
            validate_item_id(body.item_id)
        except InvalidItemId as error:
            return problem(422, str(error))
        found = client.programme_of(body.item_id) if client is not None else None
        if found is None:
            return problem(
                422, "this result is no longer known or has no programme; please search again"
            )
        topic, hit_broadcaster = found
        broadcaster = "" if body.any_broadcaster else (body.broadcaster or hit_broadcaster or "")
    elif body.topic:
        topic, broadcaster = body.topic, "" if body.any_broadcaster else (body.broadcaster or "")
    else:
        return problem(422, "send item_id, or topic (and broadcaster)")
    try:
        topic = validate_query(topic)
        broadcaster = validate_query(broadcaster) if broadcaster else ""
    except InvalidQuery as error:
        return problem(422, str(error))
    return topic, broadcaster


def _context(request: Request):
    db = request.app.state.db
    service = request.app.state.mediathek
    if db is None or service is None:
        return None, None, problem(503, "Mediathek subscriptions are not available; see /health.")
    return db, service, None


async def _body(request: Request, model):
    try:
        raw = await request.json()
    except ValueError:
        return problem(422, "the request is not JSON")
    try:
        return model.model_validate(raw)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "body"
        return problem(422, f"{where}: {first['msg']}")


async def preview(request: Request) -> JSONResponse:
    _db, service, failed = _context(request)
    if failed is not None:
        return failed
    body = await _body(request, PreviewRequest)
    if isinstance(body, JSONResponse):
        return body
    chosen = _programme(request, body)
    if isinstance(chosen, JSONResponse):
        return chosen
    try:
        filters = body.filters()
    except ValueError as error:
        return problem(422, str(error))
    try:
        found = await asyncio.to_thread(service.preview, *chosen, filters)
    except MediathekError as error:
        return _failure(error)
    return JSONResponse({**found.as_dict(), "broadcaster": chosen[1]})


async def subscribe(request: Request) -> JSONResponse:
    db, service, failed = _context(request)
    if failed is not None:
        return failed
    body = await _body(request, SubscribeRequest)
    if isinstance(body, JSONResponse):
        return body
    if body.poll_minutes is not None and not _poll_minutes_valid(body.poll_minutes):
        return problem(400, POLL_HELP)
    chosen = _programme(request, body)
    if isinstance(chosen, JSONResponse):
        return chosen
    try:
        filters = body.filters()
    except ValueError as error:
        return problem(422, str(error))
    account = request.state.account
    try:
        made = await asyncio.to_thread(
            service.subscribe,
            *chosen,
            filters=filters,
            quality=body.quality or "hd",
            mode=body.mode,
            poll_minutes=body.poll_minutes,
            account_id=account.id,
        )
    except MediathekError as error:
        return _failure(error)
    except mediathek_subscriptions.TooManyMediathekSubscriptions:
        return problem(
            409,
            f"At most {mediathek_subscriptions.MAX_SUBSCRIPTIONS} Mediathek programmes "
            "can be subscribed.",
        )
    manager = request.app.state.backcatalog_manager
    if made.run is not None and manager is not None:
        await asyncio.to_thread(manager.tick)  # the first episodes are queued right away
    others = (
        len(await asyncio.to_thread(accounts.followers, db, "mediathek", made.subscription.id)) - 1
    )
    view = await asyncio.to_thread(backcatalog.view, db, made.run)
    return JSONResponse(
        {
            **made.subscription.as_dict(),
            "duplicate": not made.created,
            "following": True,
            "other_followers": others,
            "candidates": made.candidates,
            "skipped_by": made.skipped,
            "backcatalog": view,
        },
        status_code=201 if made.created else 200,
    )


def _next_check(poller, sub) -> str | None:
    if poller is None:
        return None
    try:
        decision = poll_schedule.decide(
            now=datetime.now(UTC),
            last_checked=_parse(sub.last_checked),
            last_error=sub.last_error,
            schedule=poller.schedule_of(sub),
            key=poller._key(sub),
            zone=poller.zone,
            error_streak=sub.poll_errors,
        )
    except Exception:
        return None
    return now_text(decision.next_due) if decision.next_due else None


def _parse(text: str | None) -> datetime | None:
    return parse_time_or_none(text)


def _entries(db, poller, rows, mine, names, account) -> list[dict]:
    result = []
    for row in rows:
        if not account.is_admin and row.id not in mine:
            continue
        entry = row.as_dict()
        entry["following"] = row.id in mine
        followers = names.get(row.id, [])
        entry["follower_count"] = len(followers)
        if account.is_admin:
            entry["followers"] = followers
        entry["next_check"] = _next_check(poller, row)
        entry["episodes"] = mediathek_subscriptions.counts(db, row.id)
        entry["skipped_by"] = mediathek_subscriptions.skipped_by_reason(db, row.id)
        entry["backcatalog"] = backcatalog.view(db, backcatalog.get_mediathek_run(db, row.id))
        result.append(entry)
    return result


async def list_subscriptions(request: Request) -> JSONResponse:
    db, _, failed = _context(request)
    if failed is not None:
        return failed
    account = request.state.account
    rows = await asyncio.to_thread(mediathek_subscriptions.list_all, db)
    mine = await asyncio.to_thread(accounts.followed_ids, db, "mediathek", account.id)
    names = await asyncio.to_thread(accounts.follower_names_by_subscription, db, "mediathek")
    poller = request.app.state.mediathek_poller
    entries = await asyncio.to_thread(_entries, db, poller, rows, mine, names, account)
    return JSONResponse({"mediathek": entries})


async def update_subscription(subscription_id: int, request: Request) -> JSONResponse:
    db, _, failed = _context(request)
    if failed is not None:
        return failed
    account = request.state.account
    if not await may_use(db, "mediathek", subscription_id, account):
        return problem(404, "no such subscription")
    try:
        data = await request.json()
    except ValueError:
        return problem(422, "the request is not JSON")
    if (
        not isinstance(data, dict)
        or not data
        or not set(data) <= set(mediathek_subscriptions.SETTINGS_COLUMNS)
    ):
        return problem(422, "send some of: " + ", ".join(mediathek_subscriptions.SETTINGS_COLUMNS))
    try:
        changes = _check_changes(data)
    except ValueError as error:
        return problem(400, str(error))
    if not resolution.may_choose(account.is_admin, account.can_set_resolution):
        return problem(403, resolution.SETTINGS_NOT_ALLOWED)
    fresh = await asyncio.to_thread(
        mediathek_subscriptions.update_settings, db, subscription_id, changes
    )
    if fresh is None:
        return problem(404, "no such subscription")
    logger.info(
        "mediathek settings changed",
        extra={"subscription_id": subscription_id, "fields": sorted(changes)},
    )
    return JSONResponse(fresh.as_dict())


def _check_changes(data: dict) -> dict:
    """The PATCH body, validated (a ValueError says what is allowed)."""
    changes: dict[str, object] = {}
    for flag in ("enabled", "skip_audio_description", "skip_sign_language", "skip_extras"):
        if flag in data:
            if not isinstance(data[flag], bool):
                raise ValueError(f"{flag} must be true or false")
            changes[flag] = data[flag]
    if "min_minutes" in data:
        value = data["min_minutes"]
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= mediathek_match.MAX_MIN_MINUTES
        ):
            raise ValueError(f"min_minutes must be 0 to {mediathek_match.MAX_MIN_MINUTES}")
        changes["min_minutes"] = value
    if "skip_words" in data:
        if not isinstance(data["skip_words"], list):
            raise ValueError("skip_words must be a list of words")
        changes["skip_words"] = mediathek_match.clean_words(data["skip_words"])
    if "quality" in data:
        if data["quality"] not in mediathek_match.QUALITIES:
            raise ValueError("quality must be " + ", ".join(mediathek_match.QUALITIES))
        changes["quality"] = data["quality"]
    if "poll_minutes" in data:
        value = data["poll_minutes"]
        if value is not None and not _poll_minutes_valid(value):
            raise ValueError(POLL_HELP)
        changes["poll_minutes"] = value
    if "poll_at" in data:
        value = data["poll_at"]
        if value not in (None, "") and not poll_schedule.at_valid(value):
            raise ValueError(poll_schedule.AT_HELP)
        changes["poll_at"] = value
    return changes


async def unsubscribe(subscription_id: int, request: Request, everyone: int = 0) -> Response:
    db, _, failed = _context(request)
    if failed is not None:
        return failed
    account = request.state.account
    if everyone and account.is_admin:
        if not await asyncio.to_thread(mediathek_subscriptions.delete, db, subscription_id):
            return problem(404, "no such subscription")
        await asyncio.to_thread(backcatalog.sweep_orphans, db)  # its waiting jobs go with it
        return Response(status_code=204)
    outcome = await asyncio.to_thread(
        accounts.unfollow, db, "mediathek", subscription_id, account.id
    )
    if outcome == "none":
        return problem(404, "no such subscription")
    if outcome == "ended":
        await asyncio.to_thread(backcatalog.sweep_orphans, db)
    return Response(status_code=204)


async def poll_now(subscription_id: int, request: Request) -> JSONResponse:
    db, _, failed = _context(request)
    poller = request.app.state.mediathek_poller
    if failed is not None or poller is None:
        return failed or problem(503, "Mediathek subscriptions are not available; see /health.")
    sub = await asyncio.to_thread(mediathek_subscriptions.get, db, subscription_id)
    if sub is None or not await may_use(db, "mediathek", subscription_id, request.state.account):
        return problem(404, "no such subscription")
    try:
        queued = await asyncio.to_thread(poller.poll_now, sub)
    except PollBusy:
        return problem(429, "Another check is running; try again in a moment.")
    except MediathekError as error:
        return _failure(error)
    except Exception:
        logger.exception("manual mediathek poll crashed", extra={"subscription_id": sub.id})
        await asyncio.to_thread(
            mediathek_subscriptions.record_poll, db, sub.id, "internal error while polling"
        )
        return problem(500, "Checking the programme failed unexpectedly; see the logs.")
    fresh = await asyncio.to_thread(mediathek_subscriptions.get, db, sub.id)
    return JSONResponse({**(fresh or sub).as_dict(), "queued": queued})


# ------------------------------------------------------------------------------ the episodes

EPISODE_LIMIT = 100
SHOWN_STATES = ("queued", "todo", "gone")


async def list_episodes(subscription_id: int, request: Request, limit: int = 30) -> JSONResponse:
    """GET /api/mediathek/{id}/episodes?limit=30: what the subscription has taken (queued, waiting in
    a run, gone), newest first: {"episodes": [{title, published, duration_s, state, season, episode,
    job_id}], "counts": {queued, todo, skipped, gone}, "skipped_by": {reason: n}}. Filtered items
    are only counted (`skipped_by`), never listed. No address is ever part of it."""
    db, _, failed = _context(request)
    if failed is not None:
        return failed
    if not await may_use(db, "mediathek", subscription_id, request.state.account):
        return problem(404, "no such subscription")
    wanted = max(1, min(limit, EPISODE_LIMIT))
    rows = await asyncio.to_thread(
        mediathek_subscriptions.episodes_of, db, subscription_id, SHOWN_STATES, wanted
    )
    counts = await asyncio.to_thread(mediathek_subscriptions.counts, db, subscription_id)
    skipped = await asyncio.to_thread(
        mediathek_subscriptions.skipped_by_reason, db, subscription_id
    )
    return JSONResponse(
        {
            "episodes": [
                {
                    "title": row.title,
                    "published": row.published,
                    "duration_s": row.duration_s,
                    "state": row.state,
                    "season": row.season,
                    "episode": row.episode,
                    "job_id": row.job_id,
                }
                for row in rows
            ],
            "counts": counts,
            "skipped_by": skipped,
        }
    )


# ------------------------------------------------------------------------------ "load all"


async def _run_context(request: Request, subscription_id: int):
    db, service, failed = _context(request)
    if failed is not None:
        return None, None, None, failed
    sub = await asyncio.to_thread(mediathek_subscriptions.get, db, subscription_id)
    if sub is None or not await may_use(db, "mediathek", subscription_id, request.state.account):
        return None, None, None, problem(404, "no such subscription")
    return db, service, sub, None


async def run_preview(subscription_id: int, request: Request) -> JSONResponse:
    db, service, sub, failed = await _run_context(request, subscription_id)
    if failed is not None:
        return failed
    try:
        found = await asyncio.to_thread(mediathek_service.run_preview, service, sub)
    except MediathekError as error:
        return _failure(error)
    run = await asyncio.to_thread(
        lambda: backcatalog.view(db, backcatalog.get_mediathek_run(db, subscription_id))
    )
    return JSONResponse({**found, "run": run})


async def run_start(subscription_id: int, request: Request) -> JSONResponse:
    db, service, sub, failed = await _run_context(request, subscription_id)
    if failed is not None:
        return failed
    try:
        run = await asyncio.to_thread(
            mediathek_service.start_run, service, sub, request.state.account.id
        )
    except backcatalog.RunActive:
        return problem(409, "this programme already has a back catalogue run")
    except MediathekError as error:
        return _failure(error)
    manager = request.app.state.backcatalog_manager
    if manager is not None:
        await asyncio.to_thread(manager.tick)
    return JSONResponse(
        {"run": await asyncio.to_thread(backcatalog.view, db, run)}, status_code=201
    )


async def _control(subscription_id: int, request: Request, action: str) -> JSONResponse:
    db, _, _, failed = await _run_context(request, subscription_id)
    if failed is not None:
        return failed
    run = await asyncio.to_thread(backcatalog.get_mediathek_run, db, subscription_id)
    if run is None:
        return problem(404, "this programme has no back catalogue run")
    if action == "pause":
        changed = await asyncio.to_thread(backcatalog.pause, db, run, "manual")
    elif action == "continue":
        changed = await asyncio.to_thread(backcatalog.resume, db, run)
    else:
        changed = await asyncio.to_thread(backcatalog.cancel, db, run) is not None
    if not changed:
        return problem(409, f"the run is {run.status}; it cannot be changed that way")
    fresh = await asyncio.to_thread(backcatalog.get_mediathek_run, db, subscription_id)
    return JSONResponse({"run": await asyncio.to_thread(backcatalog.view, db, fresh)})


async def run_pause(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "pause")


async def run_continue(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "continue")


async def run_cancel(subscription_id: int, request: Request) -> JSONResponse:
    return await _control(subscription_id, request, "cancel")


def register(app: FastAPI) -> None:
    app.add_api_route("/api/mediathek/preview", preview, methods=["POST"])
    app.add_api_route("/api/mediathek", subscribe, methods=["POST"])
    app.add_api_route("/api/mediathek", list_subscriptions, methods=["GET"])
    app.add_api_route("/api/mediathek/{subscription_id}", update_subscription, methods=["PATCH"])
    app.add_api_route("/api/mediathek/{subscription_id}", unsubscribe, methods=["DELETE"])
    app.add_api_route("/api/mediathek/{subscription_id}/poll", poll_now, methods=["POST"])
    app.add_api_route("/api/mediathek/{subscription_id}/episodes", list_episodes, methods=["GET"])
    app.add_api_route("/api/mediathek/{subscription_id}/episodes", list_episodes, methods=["GET"])
    base = "/api/mediathek/{subscription_id}/backcatalog"
    app.add_api_route(base + "/preview", run_preview, methods=["POST"])
    app.add_api_route(base, run_start, methods=["POST"])
    app.add_api_route(base + "/pause", run_pause, methods=["POST"])
    app.add_api_route(base + "/continue", run_continue, methods=["POST"])
    app.add_api_route(base + "/cancel", run_cancel, methods=["POST"])
