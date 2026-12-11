"""The Spotify playlist import (issue #162): `/api/spotify/*`, for every logged-in account.

**Unofficial**: the playlist is read from Spotify's public embed page, see `ytp.spotify` (it can
break without notice and shows at most 100 tracks). Three calls, each short:

    POST /api/spotify/playlist {"link"}                    read it: name, tracks, how many were seen
    POST /api/spotify/match    {"playlist", "tracks": []}  match up to 10 tracks to YouTube videos
    POST /api/spotify/import/preview {"playlist", "tracks"?}  what a big import would take
    POST /api/spotify/import   {"playlist", "tracks"?}     queue the matched ones as music jobs

Queueing: fewer than `PACED_FROM` (50) videos that the queue does not know yet are queued at once;
from 50 on the import is a paced run of the playlist machinery (#156: a few at a time, slowly,
paused by a bot check or a full disk), key `spotify:<id>`; `/import/preview` is its confirmation
(how many, how big, how slowly). The run's controls are the playlist run routes with that key.

Errors: 422 not a Spotify playlist link, 404 not found or private, 502 Spotify changed its page or
did not answer, 409 `expired` (the playlist is no longer in memory: read it again).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from . import backcatalog, jobs, playlist_store
from .apiutil import job_options, problem
from .backcatalog import Candidate, create_playlist_run, estimate_bytes
from .metadata import sanitize_name
from .playlist_runs import PACED_FROM
from .spotify import EMBED_LIMIT, SpotifyError, parse_playlist_link
from .spotify_import import MAX_CHUNK, Expired, Queued, SpotifyImporter, TrackMatch
from .submit import queue_job
from .youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id, spotify_playlist_key

logger = logging.getLogger(__name__)

STATUS = {"invalid": 422, "not_found": 404, "changed": 502, "network": 502}
TrackId = Annotated[StrictStr, Field(min_length=22, max_length=22, pattern=r"^[A-Za-z0-9]{22}$")]


class PlaylistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link: StrictStr = Field(max_length=500)


class MatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    playlist: StrictStr = Field(min_length=22, max_length=22, pattern=r"^[A-Za-z0-9]{22}$")
    tracks: list[TrackId] = Field(min_length=1, max_length=MAX_CHUNK)


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    playlist: StrictStr = Field(min_length=22, max_length=22, pattern=r"^[A-Za-z0-9]{22}$")
    tracks: list[TrackId] | None = Field(default=None, max_length=200)


def _importer(request: Request) -> SpotifyImporter | None:
    return request.app.state.spotify


def _error(error: SpotifyError) -> JSONResponse:
    body = {"detail": error.message, "kind": error.kind}
    return JSONResponse(body, status_code=STATUS.get(error.kind, 502))


def _expired() -> JSONResponse:
    return JSONResponse(
        {"detail": "The playlist is no longer in memory; read it again.", "kind": "expired"},
        status_code=409,
    )


def _match_view(match: TrackMatch) -> dict:
    video = match.video
    return {
        "track_id": match.track_id,
        "album": match.album,
        "error": match.error,
        "video": None
        if video is None
        else {
            "id": video.video_id,
            "title": video.title,
            "channel": video.channel,
            "duration": video.duration,
        },
    }


async def playlist(body: PlaylistRequest, request: Request) -> JSONResponse:
    importer = _importer(request)
    if importer is None:
        return problem(503, "The Spotify import is not available; see /health.")
    try:
        playlist_id = parse_playlist_link(body.link)
        found = await asyncio.to_thread(importer.load, playlist_id)
    except SpotifyError as error:
        logger.info("spotify playlist not read", extra={"kind": error.kind})
        return _error(error)
    return JSONResponse(
        {
            "playlist": found.playlist_id,
            "name": found.name,
            "owner": found.owner,
            "limit": EMBED_LIMIT,
            "paced_from": PACED_FROM,
            "total": found.total,
            "truncated": found.truncated,
            "tracks": [
                {
                    "id": t.track_id,
                    "title": t.title,
                    "artists": list(t.artists),
                    "duration": t.duration,
                }
                for t in found.tracks
            ],
        }
    )


async def match(body: MatchRequest, request: Request) -> JSONResponse:
    importer = _importer(request)
    if importer is None:
        return problem(503, "The Spotify import is not available; see /health.")
    try:
        matches = await asyncio.to_thread(importer.match, body.playlist, list(body.tracks))
    except Expired:
        return _expired()
    return JSONResponse({"matches": [_match_view(m) for m in matches]})


def _payload(item: Queued, sponsorblock: str | None) -> dict:
    """What a music job of this track is: the names are Spotify's (a paced run stores this)."""
    assert item.match.video is not None
    data = {
        "channel": sanitize_name(item.artist, "Unknown artist"),
        "title": sanitize_name(item.track.title, item.match.video.video_id),
        "target": "music",
        "audio_only": True,
        "album": sanitize_name(item.album, "Singles"),
    }
    if sponsorblock is not None:
        data["sponsorblock"] = sponsorblock
    return data


def _plan(db, items: list[Queued], sponsorblock: str | None) -> tuple[list[Candidate], int]:
    """(the videos the queue does not know yet, how many it knows): the paced run's candidates."""
    known_ids = {
        row["external_id"]
        for row in db.query("SELECT external_id FROM jobs WHERE type = ?", (JOB_TYPE,))
    }
    candidates, known = [], 0
    for item in items:
        video = item.match.video
        assert video is not None
        if job_external_id(video.video_id, "music") in known_ids:
            known += 1
            continue
        payload = json.dumps(
            _payload(item, sponsorblock), ensure_ascii=False, separators=(",", ":")
        )
        duration = video.duration if video.duration is not None else item.track.duration
        candidates.append(Candidate(video.video_id, item.track.title, int(duration or 0), payload))
    return candidates, known


async def import_preview(body: ImportRequest, request: Request) -> JSONResponse:
    """The confirmation of a paced import: the same answer as a playlist run's preview."""
    importer = _importer(request)
    db = request.app.state.db
    runs = request.app.state.playlist_runs
    if importer is None or db is None or runs is None:
        return problem(503, "The Spotify import is not available; see /health.")
    options = job_options(request, None, None)
    if isinstance(options, JSONResponse):
        return options
    try:
        found, items = importer.chosen(body.playlist, body.tracks)
    except Expired:
        return _expired()
    candidates, known = await asyncio.to_thread(_plan, db, items, options[1])
    size, partial = estimate_bytes([c.duration for c in candidates], 1080, True)
    return JSONResponse(
        {
            "count": len(candidates),
            "listed": len(found.tracks),
            "known": known,
            "skipped": {"live": 0, "premiere": 0, "short": 0},
            "missing": 0,
            "estimate_bytes": size,
            "estimate_partial": partial,
            "free_bytes": runs.free_bytes(),
            "rate_limit": runs.rate_limit,
            "paced_from": PACED_FROM,
        }
    )


async def import_playlist(body: ImportRequest, request: Request) -> JSONResponse:
    importer = _importer(request)
    db = request.app.state.db
    worker = request.app.state.youtube_worker
    if importer is None or db is None or worker is None:
        return problem(503, "The Spotify import is not available; see /health.")
    options = job_options(request, None, None)
    if isinstance(options, JSONResponse):
        return options
    try:
        found, items = importer.chosen(body.playlist, body.tracks)
    except Expired:
        return _expired()
    if not items:
        return JSONResponse(
            {"detail": "None of these tracks has a matching video.", "kind": "nothing"},
            status_code=409,
        )
    account = request.state.account
    key = spotify_playlist_key(found.playlist_id)
    candidates, known = await asyncio.to_thread(_plan, db, items, options[1])
    if len(candidates) >= PACED_FROM:
        return await _paced(request, found, key, candidates, known, account.id)
    playlist_store.remember(db, key, found.name, found.owner)
    queued = duplicates = 0
    for item in items:
        metadata = YoutubeJobMetadata.model_validate(
            {**_payload(item, options[1]), "video_id": item.match.video.video_id, "playlist": key}
        )
        _, outcome = await asyncio.to_thread(
            queue_job,
            db,
            account.id,
            lambda m=metadata: jobs.submit_job(
                db, JOB_TYPE, job_external_id(m.video_id, "music"), m.to_json()
            ),
            event="spotify job",
            details={"video_id": metadata.video_id},
            wake=worker.wake,
        )
        if outcome == "duplicate":
            duplicates += 1
        else:
            queued += 1
    return JSONResponse(
        {"queued": queued, "duplicates": duplicates, "playlist": found.name, "paced": False},
        status_code=201,
    )


async def _paced(request, found, key, candidates, known, account_id) -> JSONResponse:
    """From `PACED_FROM` videos on: a paced run of the playlist machinery (#156), never 100 jobs at
    once. The run queues the videos a few at a time with `BACKCATALOG_RATE_LIMIT`."""
    db = request.app.state.db
    if request.app.state.playlist_runs is None:
        return problem(503, "The back catalogue is not available; see /health.")
    row = playlist_store.remember(db, key, found.name, found.owner)
    try:
        run = await asyncio.to_thread(
            create_playlist_run, db, row.id, tuple(candidates), account_id
        )
    except backcatalog.RunActive:
        return JSONResponse(
            {"detail": "this playlist is already being loaded", "kind": "active"}, status_code=409
        )
    logger.info("spotify run started", extra={"run_id": run.id, "videos": run.total})
    worker = request.app.state.youtube_worker
    if worker is not None:
        worker.wake()
    view = await asyncio.to_thread(backcatalog.view, db, run)
    return JSONResponse(
        {
            "paced": True,
            "queued": 0,
            "duplicates": known,
            "playlist": found.name,
            "total": run.total,
            "run": view,
        },
        status_code=201,
    )


def register(app: FastAPI) -> None:
    app.add_api_route("/api/spotify/playlist", playlist, methods=["POST"])
    app.add_api_route("/api/spotify/match", match, methods=["POST"])
    app.add_api_route("/api/spotify/import/preview", import_preview, methods=["POST"])
    app.add_api_route("/api/spotify/import", import_playlist, methods=["POST"])
