"""POST /api/search/download: a search result becomes a job (issue #90, overview #86).

    {"source": "internet_archive", "item_id": "...", "target": "movies",
     "metadata": {"title": "Big Buck Bunny", "year": 2008}, "high_priority": false}

**There is no URL field.** The server asks the source's adapter to `resolve(item_id)` and gets a
`DownloadPlan`; the plan's address is then checked here, before anything is fetched:

* the plan's `kind` is one the source is registered for;
* a torrent is a `magnet:` link, or an `https://` address of a .torrent file on one of the
  source's `allowed_hosts`;
* a direct download is `https://` on one of the `allowed_hosts`, without credentials in the
  address and not a stream playlist;
* a YouTube video is a YouTube watch address (`ytp.youtube.parse_video_url`).

A plan that fails this is refused with 502 and logged by source and host; no downloader is
called. Then the job is handed over the way the existing routes do it:

* torrent by magnet: `jobs.submit_magnet_job` and qBittorrent, like `POST /api/magnet`;
* torrent by .torrent file: the file is fetched through SafeFetcher (2 MiB at most), its infohash
  computed locally and used as the job key, the file uploaded with `add_torrent_file`; the job's
  `source` is `torrent-url:<url>` so a retry fetches it again;
* youtube: `jobs.submit_job(YOUTUBE_JOB_TYPE)` and the worker is woken, like
  `POST /api/youtube/download`;
* direct: a `direct` job for the DirectWorker (#91).

The answer has the shape of the magnet and YouTube routes:
201 {"id", "type", "kind", "target", "status": "queued", "duplicate": false}, 200 with
`duplicate: true` (and the target the STORED job uses) and `can_redownload` (true for a finished
job: the client asks the person and sends the same body again with `"redownload": true`, #138),
422 for a bad body, an unknown or switched-off source, an item id of the wrong shape or metadata
that does not fit the target, 429 when too many downloads of one account are being prepared, 502
when the source or its plan is unusable, 503 when the needed downloader is not configured. Every
account may call it.
`resolve()` acquires the source's token bucket, so a download is as fair to sources as a search.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, ValidationError

from . import jobs, playlist_store, resolution
from .apiutil import (
    fetch_torrent_file,
    hand_to_qbittorrent,
    problem,
    restart_torrent,
    torrent_source,
    upload_torrent_file,
)
from .direct_jobs import JOB_TYPE as DIRECT_JOB_TYPE
from .direct_jobs import DirectJobMetadata, looks_like_playlist
from .direct_jobs import job_external_id as direct_external_id
from .magnet import InvalidMagnet, infohash_from_magnet
from .metadata import metadata_to_json, parse_metadata
from .playlists import InvalidPlaylistUrl, validate_playlist_id
from .safefetch import FetchError
from .search.base import DownloadPlan, InvalidItemId, SourceError, SourceSpec, validate_item_id
from .search.service import SearchBusy, SearchService, UnknownSource
from .submit import duplicate_fields, queue_job
from .targets import DIRECT_TARGETS, TORRENT_TARGETS, YOUTUBE_TARGETS
from .torrentfile import inspect as inspect_torrent
from .youtube import InvalidVideoUrl, parse_video_url
from .youtube_jobs import JOB_TYPE as YOUTUBE_JOB_TYPE
from .youtube_jobs import YoutubeJobMetadata, job_external_id

logger = logging.getLogger(__name__)

RESOLVE_SECONDS = 20.0


class DownloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: StrictStr
    item_id: StrictStr
    target: Literal["movies", "series", "audiobooks", "music", "video", "podcast"]
    metadata: dict[str, Any]
    high_priority: StrictBool = False
    # The person's answer to "already downloaded, download again?" (#138): only for a finished job.
    redownload: StrictBool = False
    # A YouTube video that was picked in a playlist's popup (#156): the playlist's id. Only used for
    # the video and music targets; it makes the finished file part of the playlist's Jellyfin
    # collection / playlist. Checked against the playlist pattern; nothing else comes from the page.
    playlist: StrictStr | None = None


class PlanRefused(Exception):
    """The adapter's plan is not one this app may act on (wrong kind, scheme or host)."""


def _safe_host(url: object) -> str:
    """The host of a (possibly malformed) plan address, for a log line. Never raises."""
    if not isinstance(url, str):
        return ""
    try:
        return (urlsplit(url).hostname or "")[:80]
    except ValueError:
        return ""


def check_plan(spec: SourceSpec, plan: DownloadPlan) -> None:
    """The SSRF gate: raises PlanRefused unless the plan's address is one the source may use.

    Every failure mode is a `PlanRefused`; a malformed address from a source (or one of another
    type than `str`) must be a 502, not an uncaught `ValueError`/`AttributeError` (review #90).
    """
    if plan.kind not in spec.kinds:
        raise PlanRefused(f"{spec.label} may not hand out {plan.kind} downloads")
    if not isinstance(plan.url, str):
        raise PlanRefused("the plan has no usable address")
    url = plan.url.strip()
    if plan.kind == "youtube":
        try:
            parse_video_url(url)
        except (InvalidVideoUrl, ValueError, TypeError) as exc:
            raise PlanRefused("not a YouTube video address") from exc
        return
    if plan.kind == "torrent" and url.lower().startswith("magnet:"):
        try:
            infohash_from_magnet(url)
        except (InvalidMagnet, ValueError, TypeError) as exc:
            raise PlanRefused("not a usable magnet link") from exc
        return
    try:
        parts = urlsplit(url)
        parts_host = parts.hostname
    except ValueError as exc:
        raise PlanRefused("the address cannot be read") from exc
    if parts.scheme != "https":
        raise PlanRefused("the address is not https")
    if parts.username is not None or parts.password is not None:
        raise PlanRefused("the address carries credentials")
    host = (parts_host or "").lower()
    if not host or not spec.allows_host(host):
        raise PlanRefused(f"the host {host[:80] or '(none)'} is not one {spec.label} may use")
    if plan.kind == "direct" and looks_like_playlist(url, "", b""):
        raise PlanRefused("the address is a stream playlist, not a file")


def _metadata_problem(error: ValidationError, target: str = "") -> JSONResponse:
    first = error.errors()[0]
    # The discriminated union puts the type tag into the location; it is not a field name.
    where = ".".join(str(part) for part in first.get("loc", ()) if part not in ("type", target))
    return problem(422, f"metadata{'.' + where if where else ''}: {first.get('msg')}")


def _stored_target(job: jobs.Job, fallback: str) -> str:
    """The target the STORED job uses. A duplicate must not report the target that was asked for
    when the existing job was made for another one (review #90)."""
    if job.type == "magnet":
        return job.metadata.get("type", fallback)  # the organizer's `type` is the category
    if job.type == "direct":
        return job.metadata.get("target", fallback)
    if job.type == "youtube":
        return job.metadata.get("target", "video")
    return fallback


def _answer(job: jobs.Job, kind: str, target: str, duplicate: bool, **extra: Any) -> JSONResponse:
    body = {
        "id": job.id,
        "type": job.type,
        "kind": kind,
        "target": _stored_target(job, target),
        "status": job.status,
        **(duplicate_fields(job) if duplicate else {"duplicate": False}),
        **extra,
    }
    return JSONResponse(body, status_code=200 if duplicate else 201)


async def download(body: DownloadRequest, request: Request) -> JSONResponse:
    state = request.app.state
    service: SearchService | None = getattr(state, "search", None)
    if service is None or state.db is None:
        return problem(503, "The database is not available; see /health.")
    try:
        spec = service.spec(body.source)
        item_id = validate_item_id(body.item_id)
    except (UnknownSource, InvalidItemId) as error:
        return problem(422, str(error))
    if not service.enabled(body.source):
        return problem(422, f"the source {spec.label} is switched off")
    account = request.state.account

    # 1. The adapter turns the id into a plan; the browser never sent an address. The service
    # also acquires the source's token bucket (the same one a search uses) and caps how many
    # resolves one account may have in flight (#86 fairness; review #90).
    deadline = time.monotonic() + RESOLVE_SECONDS
    try:
        plan = await asyncio.wait_for(
            asyncio.to_thread(service.resolve, body.source, item_id, deadline, account.id),
            timeout=RESOLVE_SECONDS + 1.0,
        )
    except InvalidItemId as error:
        return problem(422, str(error))
    except SourceError as error:
        return problem(502, f"{spec.label}: {error}")
    except SearchBusy as error:
        return problem(429, str(error))
    except TimeoutError:
        return problem(502, f"{spec.label} did not answer in time")
    except Exception:  # a bug in an adapter must not become a 500 on the security boundary
        logger.exception("search adapter failed to resolve", extra={"source": body.source})
        return problem(502, f"{spec.label} failed to resolve the result")
    if not isinstance(plan, DownloadPlan):
        logger.error("adapter returned no plan", extra={"source": body.source})
        return problem(502, f"{spec.label} gave no usable download")

    # 2. The gate: scheme, host and kind against the source's registration. A malformed plan
    # is a refusal (502), never an uncaught exception; the log line only carries the host.
    try:
        check_plan(spec, plan)
    except PlanRefused as error:
        logger.warning(
            "download plan refused",
            extra={
                "source": body.source,
                "kind": plan.kind,
                "host": _safe_host(plan.url),
                "reason": str(error),
            },
        )
        return problem(502, f"the address {spec.label} gave is not one this app may use")
    except Exception:  # belt and braces: a plan is untrusted input to this boundary
        logger.exception("download plan could not be checked", extra={"source": body.source})
        return problem(502, f"the address {spec.label} gave is not one this app may use")

    # 3. The handoff, per kind.
    if plan.kind == "torrent":
        return await _torrent(request, body, plan, spec)
    if plan.kind == "youtube":
        return await _youtube(request, body, plan, account)
    return await _direct(request, body, plan, item_id)


async def _torrent(
    request: Request, body: DownloadRequest, plan: DownloadPlan, spec: SourceSpec
) -> JSONResponse:
    state = request.app.state
    if body.target not in TORRENT_TARGETS:
        return problem(422, "a torrent goes into movies, series, audiobooks or music")
    if state.qbit is None:
        return problem(503, "qBittorrent is not configured (QBIT_PASSWORD is empty).")
    try:
        meta = parse_metadata({**body.metadata, "type": body.target})
    except ValidationError as error:
        return _metadata_problem(error, body.target)
    metadata_json = metadata_to_json(meta)
    priority = 1 if body.high_priority else 0
    url = plan.url.strip()
    if url.lower().startswith("magnet:"):
        infohash = infohash_from_magnet(url)
        job, outcome = await asyncio.to_thread(
            queue_job,
            state.db,
            request.state.account.id,
            lambda: jobs.submit_magnet_job(
                state.db,
                infohash,
                metadata_json,
                url,
                redownload=body.redownload,
                priority=priority,
            ),
            event="search magnet job",
            details={"infohash": infohash, "source": body.source},
        )
        if outcome == "duplicate":
            return _answer(job, "torrent", body.target, True, infohash=infohash)
        if outcome == "requeued":
            # A failed or finished job again: the torrent may still be in qBittorrent (#138).
            failure = await restart_torrent(
                state.qbit,
                job,
                lambda: hand_to_qbittorrent(state.db, state.qbit, job, url, body.target),
            )
        else:
            failure = await hand_to_qbittorrent(state.db, state.qbit, job, url, body.target)
        return failure or _answer(job, "torrent", body.target, False, infohash=infohash)

    # A .torrent file: fetch it first, so the job is keyed by its real infohash.
    if state.fetcher is None:
        return problem(503, "the fetcher is not available; see /health")
    try:
        data = await fetch_torrent_file(state.fetcher, url, allow_host=spec.allows_host)
        info = inspect_torrent(data)
    except (FetchError, ValueError) as exc:
        reason = getattr(exc, "message", None) or str(exc)
        logger.warning(
            "torrent file unusable",
            extra={"source": body.source, "host": _safe_host(url), "error": reason},
        )
        return problem(502, f"the .torrent file could not be used: {reason}")
    job, outcome = await asyncio.to_thread(
        queue_job,
        state.db,
        request.state.account.id,
        lambda: jobs.submit_job(
            state.db,
            "magnet",
            info.infohash,
            metadata_json,
            torrent_source(body.source, url),
            redownload=body.redownload,
            priority=priority,
        ),
        event="search torrent-file job",
        details={"infohash": info.infohash, "source": body.source},
    )
    if outcome == "duplicate":
        return _answer(job, "torrent", body.target, True, infohash=info.infohash)
    if outcome == "requeued":
        failure = await restart_torrent(
            state.qbit,
            job,
            lambda: upload_torrent_file(state.db, state.qbit, job, data, body.target),
        )
    else:
        failure = await upload_torrent_file(state.db, state.qbit, job, data, body.target)
    return failure or _answer(job, "torrent", body.target, False, infohash=info.infohash)


def _remember_playlist(state, playlist: str) -> None:
    """The row of the playlist a picked video came from, with the title the server itself saw when
    it listed it (the popup's cache); never a title the page sent. Failures are only logged."""
    try:
        tiles = getattr(state, "playlist_tiles", None)
        title, owner = (tiles.known(playlist, "videos") if tiles is not None else None) or ("", "")
        playlist_store.remember(state.db, playlist, title, owner)
    except Exception:
        logger.warning("playlist row not made", exc_info=True)


async def _youtube(
    request: Request, body: DownloadRequest, plan: DownloadPlan, account
) -> JSONResponse:
    state = request.app.state
    target = YOUTUBE_TARGETS.get(body.target)
    if target is None:
        return problem(422, "a YouTube video goes into video, podcast or music")
    worker = state.youtube_worker
    if worker is None:
        return problem(503, "The database is not available; see /health.")
    ref = parse_video_url(plan.url.strip())
    playlist = None
    if body.playlist is not None and target in ("video", "music"):
        try:
            playlist = validate_playlist_id(body.playlist)
        except InvalidPlaylistUrl as error:
            return problem(422, f"playlist: {error}")
    fields = dict(body.metadata)
    fields.setdefault("title", plan.title)
    audio_only = fields.pop("audio_only", False)
    if not isinstance(audio_only, bool):
        return problem(422, "metadata.audio_only: must be true or false")
    if target == "video" and audio_only:
        return problem(422, "audio only is for podcast episodes and music, not for videos")
    max_height = resolution.for_download(
        allowed=False,
        default_max_height=account.default_max_height,
        chosen=None,
        server_default=state.defaults.max_height(),
    )
    try:
        meta = YoutubeJobMetadata(
            video_id=ref.video_id,
            channel=fields.get("channel"),
            title=fields.get("title"),
            target=target,
            audio_only=audio_only,
            max_height=max_height,
            album=(fields.get("album") or fields.get("title")) if target == "music" else None,
            playlist=playlist,
        )
    except ValidationError as error:
        return _metadata_problem(error)
    if playlist is not None:
        await asyncio.to_thread(_remember_playlist, state, playlist)
    job, outcome = await asyncio.to_thread(
        queue_job,
        state.db,
        account.id,
        lambda: jobs.submit_job(
            state.db,
            YOUTUBE_JOB_TYPE,
            job_external_id(ref.video_id, target),
            meta.to_json(),
            redownload=body.redownload,
            priority=1 if body.high_priority else 0,
        ),
        event="search youtube job",
        details={"video_id": ref.video_id, "source": body.source},
        wake=worker.wake,
    )
    if outcome == "duplicate":
        return _answer(job, "youtube", body.target, True, video_id=ref.video_id)
    return _answer(job, "youtube", body.target, False, video_id=ref.video_id)


async def _direct(
    request: Request, body: DownloadRequest, plan: DownloadPlan, item_id: str
) -> JSONResponse:
    state = request.app.state
    if body.target not in DIRECT_TARGETS:
        return problem(
            422, "a direct download goes into movies, series, audiobooks, music or video"
        )
    worker = state.direct_worker
    if worker is None:
        return problem(503, "The database is not available; see /health.")
    fields = dict(body.metadata)
    fields.setdefault("title", plan.title)
    try:
        meta = DirectJobMetadata(
            source=body.source,
            item_id=item_id,
            url=plan.url.strip(),
            target=body.target,
            extension_hint=plan.extension_hint,
            size_bytes=plan.size_bytes,
            **fields,
        )
    except (ValidationError, TypeError) as error:
        if isinstance(error, ValidationError):
            return _metadata_problem(error)
        return problem(422, "metadata: unknown field")
    job, outcome = await asyncio.to_thread(
        queue_job,
        state.db,
        request.state.account.id,
        lambda: jobs.submit_job(
            state.db,
            DIRECT_JOB_TYPE,
            direct_external_id(body.source, item_id),
            meta.to_json(),
            redownload=body.redownload,
            priority=1 if body.high_priority else 0,
        ),
        event="search direct job",
        details={"source": body.source, "host": _safe_host(plan.url)},
        wake=worker.wake,
    )
    if outcome == "duplicate":
        return _answer(job, "direct", body.target, True)
    return _answer(job, "direct", body.target, False)


def register(app: FastAPI) -> None:
    app.add_api_route("/api/search/download", download, methods=["POST"])
