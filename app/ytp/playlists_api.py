"""YouTube playlists (issue #156): the input probe, the paged listing and the paced run of a big
download. The rules and the reasons are in `ytp.playlists`, `ytp.channel_videos` and
`ytp.playlist_runs`. Mounted by `api`.

Only public and unlisted playlists. The playlist id is the server's: it comes from the probe of
a pasted link, is checked against `playlists.LIST_ID` on every route (never trusted from the
browser), and the only address yt-dlp ever gets is rebuilt from it. Every route needs a signed-in
account, the same right as downloading a video (there is no finer one).

POST /api/playlists/probe {"link"}
    What a pasted address names: 200 {"playlist_id", "title", "owner", "paced_from"}; the first
    page of tiles is listed (and kept for ten minutes) at the same time. 422 {"detail", "kind"}
    for an address that is not a usable playlist (`invalid`, `mix`: an automatic RD list,
    `personal`: Watch later, Liked videos, favourites); 404 `private` / `not_found`, 502 `bot_check`
    / `network`, 504 `timeout` {"detail", "kind"} from the listing. A bot check is reported as
    it is: there is no workaround (no cookies, no login).

GET /api/playlists/{playlist_id}/videos?offset=0&limit=24
    The tiles of the playlist **in its order**, Shorts never, 24 a page (at most 48), the
    same hits the channel popup shows (`{tiles, more, available, title, owner}`, each tile with
    `state` `done`/`active` and `can_redownload`, #138). Kept ten minutes, one listing at a time per
    playlist. 404 for an id that does not look like a playlist id.

POST /api/playlists/{playlist_id}/run/preview
    {"videos": "all" | [video ids], "target": "video" | "music", "audio_only", "max_height",
     "sponsorblock", "channel", "album"}: what a paced run would take (the confirmation of a big
    download): 200 {"count", "listed", "known", "skipped": {live, premiere, short}, "missing",
    "estimate_bytes", "estimate_partial", "free_bytes", "paced_from"}. The names of the
    videos are the server's own (the playlist's listing); `channel` and `album` are the one
    override of the dialog. Resolution and SponsorBlock are the download's own rules (403 for a
    choice the account may not make).

POST /api/playlists/{playlist_id}/run
    The same body: start the run. 201 {"run": {...}}; 409 `active` (this playlist has a run that
    is running or paused) or `nothing` (every video is known, a Short or gone).

GET  /api/playlists/{playlist_id}/run
POST /api/playlists/{playlist_id}/run/pause | /continue | /cancel
    The run's state and its controls, the same answers as the back catalogue of a channel
    (`ytp.backcatalog_api`). The right: whoever started it, or an admin; others see 404.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    model_validator,
)
from pydantic_core import PydanticCustomError

from . import backcatalog, jobs, playlist_store, playlist_subs
from .apiutil import PROBE_STATUS, job_options, problem
from .channel_tiles import MAX_TILES, PAGE_SIZE, ChannelTiles
from .channel_videos import MAX_CATALOGUE, TileEntry
from .metadata import Name
from .playlist_runs import PACED_FROM, NothingToDownload, PlaylistRuns, RunOptions
from .playlists import (
    SINGLES,
    InvalidPlaylistUrl,
    PlaylistRef,
    artist_of,
    parse_playlist_url,
    validate_playlist_id,
)
from .search.base import SearchResult
from .search.service import SearchService, UnknownSource
from .youtube import VIDEO_ID, ProbeError
from .youtube_jobs import JOB_TYPE, is_spotify_playlist_key, job_external_id

logger = logging.getLogger(__name__)

SOURCE = "youtube"  # the tiles are hits of the YouTube search source
TAB = "videos"  # a playlist has one list; the cache keys it like a channel's Videos tab


def _video_id(value: str) -> str:
    if not VIDEO_ID.fullmatch(value):
        raise PydanticCustomError("video_id_invalid", "not a video id")
    return value


VideoId = Annotated[StrictStr, AfterValidator(_video_id)]


class ProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link: StrictStr = Field(max_length=2000)


class RunRequest(BaseModel):
    """The dialog's confirmed options for a whole run (the fields of a single download, minus the
    names of the videos, which are the server's)."""

    model_config = ConfigDict(extra="forbid")

    videos: Literal["all"] | Annotated[list[VideoId], Field(min_length=1, max_length=MAX_CATALOGUE)]
    target: Literal["video", "music"] = "video"
    audio_only: StrictBool = False
    max_height: object = None
    sponsorblock: object = None
    channel: Name | None = None  # the confirmed folder (a video) or artist (music), else each own
    album: Name | None = None  # music only; empty = "Singles"

    @model_validator(mode="after")
    def _target_rules(self) -> RunRequest:
        if self.audio_only and self.target == "video":
            raise PydanticCustomError(
                "audio_only_invalid", "Audio only is for music, not for videos"
            )
        if self.album is not None and self.target != "music":
            raise PydanticCustomError("album_invalid", "An album is only for music")
        return self

    def options(self, max_height: int | None, sponsorblock: str | None) -> RunOptions:
        return RunOptions(
            target=self.target,
            audio_only=self.audio_only,
            max_height=max_height,
            sponsorblock=sponsorblock,
            channel=self.channel,
            album=self.album,
        )

    def selection(self) -> str | tuple[str, ...]:
        return "all" if self.videos == "all" else tuple(dict.fromkeys(self.videos))


# ---------------------------------------------------------------------------------- helpers


def listing_error(error: ProbeError) -> JSONResponse:
    logger.info("playlist listing failed", extra={"kind": error.kind})
    return JSONResponse(
        {"detail": error.message, "kind": error.kind},
        status_code=PROBE_STATUS.get(error.kind, 502),
    )


def invalid_playlist(error: InvalidPlaylistUrl) -> JSONResponse:
    return JSONResponse({"detail": str(error), "kind": error.kind}, status_code=422)


def checked_playlist_id(value: str, *, spotify: bool = False) -> str | JSONResponse:
    """The id of a route's path, or the answer: the pattern is the server's, never the browser's.
    `spotify`: a Spotify playlist's key (`spotify:<id>`, #162) is fine too (the run controls)."""
    if spotify and is_spotify_playlist_key(value):
        return value
    try:
        return validate_playlist_id(value)
    except InvalidPlaylistUrl as error:
        if error.kind == "invalid":
            return problem(404, "no such playlist")
        return invalid_playlist(error)


def _tiles(request: Request) -> ChannelTiles | None:
    return getattr(request.app.state, "playlist_tiles", None)


def _runs(request: Request) -> PlaylistRuns | None:
    return getattr(request.app.state, "playlist_runs", None)


def _hit(entry: TileEntry):
    """A tile as the search's own hit: the same shape the download dialog takes (#140). The
    channel is the video's own (a playlist mixes channels); `artist` is the same without " - Topic"
    for the music dialog, and `album` / `audio_only` are what a music track of a playlist starts
    with."""
    metadata: dict[str, object] = {"title": entry.title or entry.video_id}
    if entry.channel:
        metadata["channel"] = entry.channel
        metadata["artist"] = artist_of(entry.channel)
    # As music a track of a playlist is audio only, with tags, and without an album it is a single:
    # what the dialog prefills (never the playlist's name).
    metadata["album"] = SINGLES
    metadata["audio_only"] = True
    return SearchResult(
        source=SOURCE,
        item_id=entry.video_id,
        title=entry.title or entry.video_id,
        # Rebuilt from the id, as the search does: nothing from the listing is trusted but the id.
        page_url=f"https://www.youtube.com/watch?v={entry.video_id}",
        thumbnail_url=f"https://i.ytimg.com/vi/{entry.video_id}/mqdefault.jpg",
        duration_s=entry.duration or None,
        kind="youtube",
        suggested_target="video",
        suggested_metadata=metadata,
        published=entry.timestamp,
    )


async def tile_page(request: Request, playlist_id: str, offset: int, limit: int):
    """The page as JSON, or the error answer."""
    tiles = _tiles(request)
    service: SearchService | None = getattr(request.app.state, "search", None)
    db = request.app.state.db
    if tiles is None or service is None or db is None:
        return problem(503, "the search is not available yet; see /health")
    try:
        page = await asyncio.to_thread(tiles.page, playlist_id, TAB, offset, limit)
    except ProbeError as error:
        return listing_error(error)
    results = [_hit(entry) for entry in page.tiles]
    try:
        kept = service.remember_hits(SOURCE, results)
    except UnknownSource:
        return problem(503, "the YouTube search source is not available; see /health")
    states = await asyncio.to_thread(
        jobs.states_for, db, JOB_TYPE, [job_external_id(r.item_id) for r in kept]
    )
    views = []
    for entry, result in zip(page.tiles, kept, strict=True):
        view = result.as_dict()
        view["views"] = entry.views
        if entry.timestamp is not None:
            view["approx"] = True
        if entry.finished_stream:
            view["live"] = True
        state = states.get(job_external_id(result.item_id))
        if state:
            view["state"] = state
            view["can_redownload"] = state == "done"
        views.append(view)
    account = request.state.account
    followed = await asyncio.to_thread(playlist_subs.followed_ref, db, playlist_id, account.id)
    return {
        "tiles": views,
        "more": page.more,
        "available": page.available,
        "title": page.title,
        "owner": page.owner,
        "subscription_id": followed,  # the asker's subscription to it, or None (#156)
    }


# ---------------------------------------------------------------------------------- routes


async def probe(body: ProbeRequest, request: Request) -> JSONResponse:
    try:
        ref: PlaylistRef = parse_playlist_url(body.link)
    except InvalidPlaylistUrl as error:
        return invalid_playlist(error)
    page = await tile_page(request, ref.playlist_id, 0, 1)
    if isinstance(page, JSONResponse):
        return page
    return JSONResponse(
        {
            "playlist_id": ref.playlist_id,
            "title": page["title"],
            "owner": page["owner"],
            "subscription_id": page["subscription_id"],
            "paced_from": PACED_FROM,
        }
    )


async def videos(
    playlist_id: str, request: Request, offset: int = 0, limit: int = PAGE_SIZE
) -> JSONResponse:
    checked = checked_playlist_id(playlist_id)
    if isinstance(checked, JSONResponse):
        return checked
    offset = max(0, min(offset, MAX_TILES))
    limit = max(1, min(limit, PAGE_SIZE * 2))
    page = await tile_page(request, checked, offset, limit)
    return page if isinstance(page, JSONResponse) else JSONResponse(page)


async def _run_context(request: Request, playlist_id: str, body: RunRequest):
    """(runs, id, options, None) or (None, None, None, error response)."""
    runs = _runs(request)
    if runs is None or request.app.state.db is None:
        return None, None, None, problem(503, "The back catalogue is not available; see /health.")
    checked = checked_playlist_id(playlist_id)
    if isinstance(checked, JSONResponse):
        return None, None, None, checked
    chosen = job_options(request, body.max_height, body.sponsorblock)
    if isinstance(chosen, JSONResponse):
        return None, None, None, chosen
    return runs, checked, body.options(*chosen), None


async def run_preview(playlist_id: str, body: RunRequest, request: Request) -> JSONResponse:
    runs, checked, options, failure = await _run_context(request, playlist_id, body)
    if failure is not None:
        return failure
    try:
        found = await asyncio.to_thread(runs.preview, checked, body.selection(), options)
    except ProbeError as error:
        return listing_error(error)
    return JSONResponse(found.as_dict(runs.free_bytes(), runs.rate_limit))


async def run_start(playlist_id: str, body: RunRequest, request: Request) -> JSONResponse:
    runs, checked, options, failure = await _run_context(request, playlist_id, body)
    if failure is not None:
        return failure
    db = request.app.state.db
    try:
        run = await asyncio.to_thread(
            runs.start, checked, body.selection(), options, request.state.account.id
        )
    except ProbeError as error:
        return listing_error(error)
    except backcatalog.RunActive:
        return JSONResponse(
            {"detail": "this playlist is already being loaded", "kind": "active"}, status_code=409
        )
    except NothingToDownload:
        return JSONResponse(
            {
                "detail": "nothing to download: every video is already known, a Short or gone",
                "kind": "nothing",
            },
            status_code=409,
        )
    worker = request.app.state.youtube_worker
    if worker is not None:
        worker.wake()
    view = await asyncio.to_thread(backcatalog.view, db, run)
    return JSONResponse({"run": view}, status_code=201)


async def _own_run(request: Request, playlist_id: str):
    """(run, None) for a run the asker started (an admin: any), else (None, error response)."""
    db = request.app.state.db
    if db is None or _runs(request) is None:
        return None, problem(503, "The back catalogue is not available; see /health.")
    checked = checked_playlist_id(playlist_id, spotify=True)
    if isinstance(checked, JSONResponse):
        return None, checked
    row = await asyncio.to_thread(playlist_store.find, db, checked)
    run = await asyncio.to_thread(backcatalog.get_playlist_run, db, row.id) if row else None
    account = request.state.account
    if run is None or not (account.is_admin or run.started_by == account.id):
        return None, problem(404, "no such run")  # never 403: somebody else's run is just not there
    return run, None


async def run_state(playlist_id: str, request: Request) -> JSONResponse:
    run, failure = await _own_run(request, playlist_id)
    if failure is not None:
        return failure
    view = await asyncio.to_thread(backcatalog.view, request.app.state.db, run)
    return JSONResponse({"run": view})


async def _control(playlist_id: str, request: Request, action: str) -> JSONResponse:
    run, failure = await _own_run(request, playlist_id)
    if failure is not None:
        return failure
    db = request.app.state.db
    if action == "pause":
        changed = await asyncio.to_thread(backcatalog.pause, db, run, "manual")
    elif action == "continue":
        changed = await asyncio.to_thread(backcatalog.resume, db, run)
    else:
        changed = await asyncio.to_thread(backcatalog.cancel, db, run) is not None
    if not changed:
        return problem(409, f"the run cannot be {action}d in its state")
    current = await asyncio.to_thread(backcatalog.get_playlist_run, db, run.playlist_ref)
    return JSONResponse({"run": await asyncio.to_thread(backcatalog.view, db, current)})


async def run_pause(playlist_id: str, request: Request) -> JSONResponse:
    return await _control(playlist_id, request, "pause")


async def run_continue(playlist_id: str, request: Request) -> JSONResponse:
    return await _control(playlist_id, request, "continue")


async def run_cancel(playlist_id: str, request: Request) -> JSONResponse:
    return await _control(playlist_id, request, "cancel")


def register(app: FastAPI) -> None:
    app.add_api_route("/api/playlists/probe", probe, methods=["POST"])
    app.add_api_route("/api/playlists/{playlist_id}/videos", videos, methods=["GET"])
    base = "/api/playlists/{playlist_id}/run"
    app.add_api_route(base + "/preview", run_preview, methods=["POST"])
    app.add_api_route(base, run_start, methods=["POST"])
    app.add_api_route(base, run_state, methods=["GET"])
    app.add_api_route(base + "/pause", run_pause, methods=["POST"])
    app.add_api_route(base + "/continue", run_continue, methods=["POST"])
    app.add_api_route(base + "/cancel", run_cancel, methods=["POST"])
