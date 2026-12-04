"""Small pieces shared by the API modules (issues #13, #26)."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import accounts, jobs, resolution, smart_info, sponsorblock
from .clients.qbittorrent import QbitAuthError, QbitClient, QbitError, QbitUnavailable, Torrent
from .db import Database
from .jobs import Job
from .poll_schedule import effective
from .safefetch import FetchError
from .torrentfile import inspect as inspect_torrent

logger = logging.getLogger(__name__)


# HTTP status per probe failure kind: the video itself (404), a restriction on it (403), the
# upstream or the VPN path (502/504), our own limit (429).
PROBE_STATUS = {
    "private": 404, "unavailable": 404, "not_found": 404, "unsupported": 422,
    "region": 403, "age": 403, "members": 403, "live": 409,
    "bot_check": 502, "network": 502, "unknown": 502, "timeout": 504, "busy": 429,
}  # fmt: skip


def visible_to(request: Request) -> int | None:
    """What a query must be limited to: None for an admin (sees everything), else the account id."""
    account = request.state.account
    return None if account.is_admin else account.id


def problem(status: int, detail: str, job_id: int | None = None) -> JSONResponse:
    body: dict[str, Any] = {"detail": detail}
    if job_id is not None:
        body["job_id"] = job_id
    return JSONResponse(body, status_code=status)


async def hand_to_qbittorrent(
    db: Database, qbit: QbitClient, job: Job, magnet: str, category: str
) -> JSONResponse | None:
    """Give a freshly queued magnet job to qBittorrent. None = fine, else the error answer.

    On failure the job is marked `failed` with the reason (so it shows in the job list and can be
    retried) and the answer is 503 (unreachable or login refused) or 502 (it refused the torrent).
    The magnet itself is never logged: it can carry a tracker passkey.
    """
    try:
        await asyncio.to_thread(qbit.add_magnet, magnet, category)
    except QbitError as exc:
        reason = str(exc)
        await asyncio.to_thread(jobs.mark_failed, db, job.id, reason)
        logger.warning(
            "adding the torrent failed",
            extra={"job_id": job.id, "infohash": job.external_id, "error": reason},
        )
        unavailable = isinstance(exc, (QbitUnavailable, QbitAuthError))
        return problem(
            503 if unavailable else 502, f"qBittorrent did not take the torrent: {reason}", job.id
        )
    return None


TORRENT_URL_PREFIX = "torrent-url:"  # jobs.source of a torrent that came as a .torrent file (#90)


def torrent_source(source: str, url: str) -> str:
    """The `jobs.source` of a torrent that came as a .torrent file: `torrent-url:<source>@<url>`.

    The source's registered name is kept so a retry can apply that source's host rule to the stored
    address again (#114). (Jobs made before had `torrent-url:<url>`, see `parse_torrent_source`.)"""
    return f"{TORRENT_URL_PREFIX}{source}@{url}"


_NAMED_TORRENT_SOURCE = re.compile(r"([a-z0-9_]+)@(https://.+)", re.DOTALL)


def parse_torrent_source(value: str) -> tuple[str | None, str]:
    """(source name or None, address) from a `torrent-url:` value. A job from before the name was
    stored has `torrent-url:https://...` and no name."""
    rest = value[len(TORRENT_URL_PREFIX) :]
    named = _NAMED_TORRENT_SOURCE.fullmatch(rest)
    return (named.group(1), named.group(2)) if named else (None, rest)


MAX_TORRENT_FILE_BYTES = 2 * 1024 * 1024


async def fetch_torrent_file(fetcher, url: str, *, allow_host=None) -> bytes:
    """A .torrent file through the SafeFetcher (public addresses only, through the VPN proxy,
    2 MiB at most, every redirect re-checked), checked to be a well-formed torrent. Raises
    FetchError or ValueError with a readable message. `allow_host` is the source's host rule
    and is applied to every hop; the caller has already checked the initial address."""
    fetched = await asyncio.to_thread(
        fetcher.fetch_bytes,
        url,
        kind="torrent",
        max_bytes=MAX_TORRENT_FILE_BYTES,
        require_https=True,  # the gate allows https only; a redirect must not downgrade (#90)
        allow_host=allow_host,  # ... and must not leave the source's hosts either
    )
    inspect_torrent(fetched.body)
    return fetched.body


async def hand_torrent_file_to_qbittorrent(
    db: Database, qbit: QbitClient, fetcher, job: Job, url: str, category: str, *, allow_host=None
) -> JSONResponse | None:
    """Fetch a .torrent file again and give it to qBittorrent for a retried job (#90).

    Its infohash must be the job's external_id, or the source handed out another torrent than
    the one the job was made for. None = fine, else the error answer; like `hand_to_qbittorrent`
    the job is then `failed` with the reason.
    """
    try:
        data = await fetch_torrent_file(fetcher, url, allow_host=allow_host)
        if inspect_torrent(data).infohash != job.external_id.lower():
            raise ValueError("the source gave a torrent with another infohash than it announced")
    except (FetchError, ValueError) as exc:
        reason = getattr(exc, "message", None) or str(exc)
        await asyncio.to_thread(jobs.mark_failed, db, job.id, f"the .torrent file: {reason}")
        logger.warning(
            "fetching the torrent file failed",
            extra={"job_id": job.id, "infohash": job.external_id, "error": reason},
        )
        return problem(502, f"the .torrent file could not be used: {reason}", job.id)
    return await upload_torrent_file(db, qbit, job, data, category)


async def upload_torrent_file(
    db: Database, qbit: QbitClient, job: Job, data: bytes, category: str
) -> JSONResponse | None:
    """`add_torrent_file` for a queued job, with the failure handling of `hand_to_qbittorrent`."""
    try:
        await asyncio.to_thread(qbit.add_torrent_file, data, category)
    except (QbitError, ValueError) as exc:
        reason = str(exc)
        await asyncio.to_thread(jobs.mark_failed, db, job.id, reason)
        logger.warning(
            "adding the torrent file failed",
            extra={"job_id": job.id, "infohash": job.external_id, "error": reason},
        )
        unavailable = isinstance(exc, (QbitUnavailable, QbitAuthError))
        return problem(
            503 if unavailable else 502, f"qBittorrent did not take the torrent: {reason}", job.id
        )
    return None


async def restart_torrent(qbit: QbitClient, job: Job, add) -> JSONResponse | None:
    """Hand a RE-QUEUED torrent job (a retry, a re-submit, a download again, #138) to qBittorrent.

    The reconciler leaves a finished torrent in qBittorrent, so for a job that was `done` (or
    failed in the organizer) the torrent is usually still there, and adding its magnet again would
    be refused ("Fails.") and fail the job. So ask first: a torrent that is still there is revived
    (re-checked when qBittorrent calls it broken or its files are gone, resumed when paused) and
    the reconciler organizes it again; nothing is downloaded twice, and the organizer hard-links
    only what is missing from the library (a file that is there is "already there", never a copy).
    Only when qBittorrent no longer has it is `add` (a coroutine function that adds the magnet or
    the .torrent file and returns None or an error answer) called: a real new download.
    """
    try:
        existing = await asyncio.to_thread(qbit.list_torrents, hashes=[job.external_id.lower()])
    except QbitError as exc:
        logger.warning(
            "could not ask qBittorrent whether the torrent is still there",
            extra={"job_id": job.id, "error": str(exc)},
        )
        existing = []
    if existing:
        await revive_torrent(qbit, existing[0], job.id)
        return None
    return await add()


async def revive_torrent(qbit: QbitClient, torrent: Torrent, job_id: int) -> None:
    """Make a torrent that is still in qBittorrent usable for a retried job (#69, #138).

    An error state would make the reconciler fail the job again at its next run, so the torrent
    is re-checked; a paused one is resumed. A refusal is only logged: the job stays `queued`
    and the reconciler says what is wrong with the torrent.
    """
    try:
        if torrent.failed:
            await asyncio.to_thread(qbit.recheck_torrents, [torrent.hash])
        elif torrent.paused:
            await asyncio.to_thread(qbit.resume_torrents, [torrent.hash])
    except QbitError as exc:
        logger.warning(
            "could not revive the torrent of a retried job",
            extra={"job_id": job_id, "infohash": torrent.hash, "error": str(exc)},
        )


# --- who follows what (issue #44): shared by the channel and the podcast subscription routes ---


async def followed_view(db: Database, kind: str, rows: list[Any], account) -> list[dict[str, Any]]:
    """The subscriptions an account may see, as dicts with `following` and (admin) `followers`.

    An admin sees every subscription, a user only the ones they follow. The names of the other
    followers are for admins only. The follower names of every subscription come from ONE
    grouped query, not two queries per row (#76)."""
    mine = await asyncio.to_thread(accounts.followed_ids, db, kind, account.id)
    names = await asyncio.to_thread(accounts.follower_names_by_subscription, db, kind)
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
        result.append(entry)
    return result


async def may_use(db: Database, kind: str, subscription_id: int, account) -> bool:
    """May this account act on the subscription (follow it, or be an admin)?"""
    if account.is_admin:
        return True
    return await asyncio.to_thread(accounts.follows, db, kind, subscription_id, account.id)


async def logo_response(request: Request, kind: str, subscription_id: int) -> Response:
    """A subscription's stored logo (#133), with the same access as the subscription list.

    The content type is the one detected from the stored bytes (the extension chosen when it
    was saved), `nosniff` stops the browser from re-reading the bytes as something else, and the
    private cache keeps the picture out of shared caches. A subscription that the account may
    not see, and one without a logo, both answer 404: nothing is revealed.
    """
    db = request.app.state.db
    service = request.app.state.logos
    if db is None or service is None:
        return problem(503, "The database is not available; see /health.")
    if not await may_use(db, kind, subscription_id, request.state.account):
        return problem(404, "no such subscription")
    stored = await asyncio.to_thread(service.read, kind, subscription_id)
    if stored is None:
        return problem(404, "no logo")
    body, content_type = stored
    return Response(
        content=body,
        media_type=content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


def smart_views(defaults, db: Database, kind: str, rows: dict[int, Any]) -> dict[int, dict]:
    """What the smart mode knows about each listed subscription (`smart_info.describe`), by id.
    A failure for one subscription leaves it out: the list must not break because of it (#80)."""
    now = datetime.now(UTC)
    settings = defaults.smart_settings()
    base = defaults.schedule(kind)
    found: dict[int, dict] = {}
    for subscription_id, row in rows.items():
        try:
            schedule = effective(
                row.poll_minutes, row.poll_at, base.minutes, base.at, row.poll_mode, base.mode
            )
            found[subscription_id] = smart_info.describe(
                db, kind, subscription_id, schedule, settings, defaults.zone, now
            )
        except Exception:
            logger.exception("smart info failed", extra={"subscription_id": subscription_id})
    return found


def job_options(
    request: Request, chosen_height: object, chosen_sponsorblock: object
) -> tuple[int | None, str | None] | JSONResponse:
    """The resolution cap and the SponsorBlock mode a YouTube download of this account gets:
    `(max_height, sponsorblock_mode)`, or the error answer (400 for a value that is not one of the
    choices, 403 for a choice the account may not make, #65, #152). The one place every route that
    queues a YouTube download asks, so a playlist run cannot be allowed more than a single video."""
    if chosen_height is not None and not resolution.valid(chosen_height):
        return problem(400, resolution.DETAIL)
    if chosen_sponsorblock is not None and not sponsorblock.valid_mode(chosen_sponsorblock):
        return problem(400, sponsorblock.DETAIL_MODE)
    account = request.state.account
    try:
        allowed = resolution.may_choose(account.is_admin, account.can_set_resolution)
        max_height = resolution.for_download(
            allowed=allowed,
            default_max_height=account.default_max_height,
            chosen=chosen_height,
            server_default=request.app.state.defaults.max_height(),
        )
        mode = sponsorblock.for_download(
            allowed=allowed,
            chosen=chosen_sponsorblock,
            server_default=request.app.state.defaults.sponsorblock_mode(),
        )
    except (resolution.NotAllowed, sponsorblock.NotAllowed) as error:
        return problem(403, str(error))
    return max_height, mode
