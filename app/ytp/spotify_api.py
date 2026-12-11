"""The Spotify playlist import (issue #162): `/api/spotify/*`, for every logged-in account.

**Unofficial**: the playlist is read from Spotify's public embed page, see `ytp.spotify` (it can
break without notice and shows at most 100 tracks). Three calls, each short:

    POST /api/spotify/playlist {"link"}                    read it: name, tracks, how many were seen
    POST /api/spotify/match    {"playlist", "tracks": []}  match up to 10 tracks to YouTube videos
    POST /api/spotify/import   {"playlist", "tracks"?}     queue the matched ones as music jobs

Errors: 422 not a Spotify playlist link, 404 not found or private, 502 Spotify changed its page or
did not answer, 409 `expired` (the playlist is no longer in memory: read it again).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from . import jobs, playlist_store
from .apiutil import job_options, problem
from .metadata import sanitize_name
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


def _metadata(playlist_id: str, item: Queued, options: tuple) -> YoutubeJobMetadata:
    assert item.match.video is not None
    return YoutubeJobMetadata(
        video_id=item.match.video.video_id,
        channel=sanitize_name(item.artist, "Unknown artist"),
        title=sanitize_name(item.track.title, item.match.video.video_id),
        target="music",
        audio_only=True,
        sponsorblock=options[1],
        album=sanitize_name(item.album, "Singles"),
        playlist=spotify_playlist_key(playlist_id),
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
    playlist_store.remember(db, spotify_playlist_key(found.playlist_id), found.name, found.owner)
    queued = duplicates = 0
    for item in items:
        metadata = _metadata(found.playlist_id, item, options)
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
        {"queued": queued, "duplicates": duplicates, "playlist": found.name}, status_code=201
    )


def register(app: FastAPI) -> None:
    app.add_api_route("/api/spotify/playlist", playlist, methods=["POST"])
    app.add_api_route("/api/spotify/match", match, methods=["POST"])
    app.add_api_route("/api/spotify/import", import_playlist, methods=["POST"])
