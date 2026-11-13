"""Direct downloads from the search page: one file over HTTPS, filed into a library (issue #91).

A search source like the public broadcasters' Mediathek or a single-file item of the Internet
Archive offers a plain file. `POST /api/search/download` (#90) records a job of type `direct`,
keyed by `<source>:<item_id>`, and this worker runs it like `PodcastWorker` runs an episode:

    queued -> downloading -> organizing -> done          any of them -> failed (readable reason)

Rules (see #86):

* The file is fetched with `SafeFetcher.download` through the VPN proxy (`PODCAST_PROXY`): public
  addresses only, every redirect checked again, markup refused. The address was checked against
  the source's `allowed_hosts` when the job was made and is checked AGAIN here before the fetch:
  a stored address is not trusted because it was stored.
* Only `video/*`, `audio/*` and `application/octet-stream` answers; an m3u8 playlist (by address,
  content type or first bytes) is refused: it is a stream description, not a file.
* At most `SEARCH_DIRECT_MAX_GB`, with `MIN_FREE_BYTES` free on the media volume, 4 hours.
* The work folder is `downloads/incomplete/direct/<key>`; the final name comes from OUR metadata
  (`safe_path_component` through the metadata models), never from Content-Disposition.
* Filing goes through the organizer's planners (movies, series, audiobooks, music) or into the
  YouTube library as `<channel>/<title>.<ext>`. A failure leaves nothing in the library and the
  work folder is removed.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, StrictInt, ValidationError, model_validator

from . import jobs
from .clients.jellyfin import LibraryRefresher
from .config import Settings
from .db import Database
from .job_worker import QueueWorker
from .jobs import Job
from .metadata import (
    MovieMetadata,
    Name,
    SeriesMetadata,
    Year,
    sanitize_name,
)
from .organizer import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    OrganizeError,
    execute,
    plan_audio,
    plan_movie,
    plan_series,
)
from .podcasts import TYPE_EXTENSIONS, PodcastError, file_into
from .safefetch import FetchError

logger = logging.getLogger(__name__)

JOB_TYPE = "direct"
MIN_FREE_BYTES = 1024**3  # refuse to start with less than 1 GiB free
DEADLINE_SECONDS = 4 * 3600.0
# target -> the library it is filed into (the LIBRARY_VARS keys of config.py)
LIBRARY_KEYS = {
    "movies": "movies",
    "series": "series",
    "audiobooks": "audiobooks",
    "music": "music",
    "video": "youtube",
}
Target = Literal["movies", "series", "audiobooks", "music", "video"]

_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
_TYPE_EXTENSIONS = {
    **TYPE_EXTENSIONS,
    "video/x-matroska": ".mkv",
    "video/quicktime": ".mov",
    "video/mpeg": ".mpg",
    "video/mp2t": ".ts",
    "audio/x-m4b": ".m4b",
    "audio/mp4a-latm": ".m4a",
}
_PLAYLIST_TYPES = ("mpegurl", "x-mpegurl", "dash+xml", "vnd.ms-sstr")
_PLAYLIST_SUFFIXES = (".m3u8", ".m3u", ".mpd", ".ism")


class DirectJobMetadata(BaseModel):
    """What `jobs.metadata` holds for a direct job. The names become folder and file names."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["direct"] = "direct"
    source: str  # the search source (ytp.search.REGISTRY name)
    item_id: str
    url: str  # the resolved address; re-checked against the source's hosts before the fetch
    title: Name
    target: Target
    extension_hint: str = ""  # from the DownloadPlan, e.g. "mp4"; a hint, never trusted alone
    size_bytes: int | None = None
    # per target (the organizer's metadata, see ytp.metadata)
    year: Year | None = None  # movies
    season: StrictInt | None = None  # series
    episode: StrictInt | None = None  # series
    author: Name | None = None  # audiobooks
    artist: Name | None = None  # music
    album: Name | None = None  # music
    channel: Name | None = None  # video: the folder in the YouTube library (the show or sender)

    @model_validator(mode="after")
    def _per_target(self) -> DirectJobMetadata:
        needed = {
            "movies": ("year",),
            "series": ("season", "episode"),
            "audiobooks": ("author",),
            "music": ("artist", "album"),
            "video": ("channel",),
        }[self.target]
        for field_name in needed:
            if getattr(self, field_name) is None:
                raise ValueError(f"a {self.target} download needs {field_name}")
        if self.target == "series" and not (
            0 <= self.season <= 9999 and 1 <= self.episode <= 9999  # type: ignore[operator]
        ):
            raise ValueError("season must be 0..9999 and episode 1..9999")
        return self

    def to_json(self) -> str:
        return self.model_dump_json(exclude_none=True)


def job_external_id(source: str, item_id: str) -> str:
    return f"{source}:{item_id}"


def workdir_key(external_id: str) -> str:
    """A short, file-system-safe folder name for a job (an item id may hold slashes)."""
    return hashlib.sha256(external_id.encode()).hexdigest()[:24]


def choose_extension(hint: str, url: str, final_url: str, content_type: str) -> str | None:
    """`.mp4`, `.mkv`, `.mp3` ...: from the plan's hint, the addresses and the content type, in
    that order, and only from the fixed list of video and audio extensions."""
    candidates: list[str] = []
    if hint:
        candidates.append("." + hint.lower().lstrip("."))
    for address in (url, final_url):
        candidates.append(Path(urlsplit(address).path).suffix.lower())
    main = content_type.split(";", 1)[0].strip().lower()
    candidates.append(_TYPE_EXTENSIONS.get(main, ""))
    for candidate in candidates:
        if candidate in _EXTENSIONS:
            return candidate
    return None


def looks_like_playlist(url: str, content_type: str, head: bytes) -> bool:
    """An HLS/DASH playlist is a description of a stream, not a file to keep."""
    main = content_type.split(";", 1)[0].strip().lower()
    if any(marker in main for marker in _PLAYLIST_TYPES):
        return True
    if Path(urlsplit(url).path).suffix.lower() in _PLAYLIST_SUFFIXES:
        return True
    return head.lstrip().startswith((b"#EXTM3U", b"<?xml", b"<MPD"))


class DirectWorker(QueueWorker):
    """The direct-download queue (see `QueueWorker` for the loop)."""

    job_type = JOB_TYPE
    label = "direct"
    workdir_name = "direct"

    def __init__(
        self,
        db: Database,
        settings: Settings,
        fetcher,  # ytp.safefetch.SafeFetcher (through the VPN proxy)
        refresher: LibraryRefresher,
        *,
        host_allowed: Callable[[str, str], bool],
        idle_seconds: float = 5.0,
        min_free_bytes: int = MIN_FREE_BYTES,
        on_done: Callable[[], None] | None = None,
    ):
        super().__init__(db, settings, refresher, idle_seconds=idle_seconds, on_done=on_done)
        self.fetcher = fetcher
        self._host_allowed = host_allowed  # (source name, host) -> may we download from it?
        self._min_free = min_free_bytes

    # ------------------------------------------------------------------ one job

    def _process(self, job: Job) -> None:
        try:
            meta = DirectJobMetadata.model_validate(job.metadata)
        except ValidationError:
            self._fail(job, "the stored job data is not valid any more; pick the result again")
            return
        if job.external_id != job_external_id(meta.source, meta.item_id):
            self._fail(job, "the stored job data does not match its result; pick it again")
            return
        parts = urlsplit(meta.url)
        host = parts.hostname or ""
        # The address was checked when the job was made; it is checked again now, with the
        # current registry, because a stored address is not trusted for being stored (#86).
        if (
            parts.scheme != "https"
            or not host
            or parts.username is not None
            or parts.password is not None
            or not self._host_allowed(meta.source, host)
        ):
            self._fail(job, "the download address is not one this source may use")
            return
        if looks_like_playlist(meta.url, "", b""):
            self._fail(job, "the result is a stream playlist, not a file")
            return
        library_key = LIBRARY_KEYS[meta.target]
        library = self.settings.library_path(library_key)
        if not library.is_dir():
            self._fail(job, f"the library folder {library.name} does not exist (run make layout)")
            return
        max_bytes = self.settings.search_direct_max_bytes
        if meta.size_bytes is not None and meta.size_bytes > max_bytes:
            self._fail(
                job,
                f"the file is larger than SEARCH_DIRECT_MAX_GB "
                f"({self.settings.search_direct_max_gb} GB)",
            )
            return
        workdir = self._workdir(workdir_key(job.external_id))
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
        try:
            free = shutil.disk_usage(workdir).free
            needed = max(self._min_free, (meta.size_bytes or 0) + self._min_free)
            if free < needed:
                self._fail(
                    job,
                    f"not enough free space on the media volume ({free // 1024**2} MiB left, "
                    f"{needed // 1024**2} MiB needed to start)",
                )
                return
            logger.info("direct download starts", extra={"job_id": job.id, "source": meta.source})
            part = workdir / "download.part"
            try:
                fetched = self.fetcher.download(
                    meta.url,
                    part,
                    kind="media",
                    max_bytes=max_bytes,
                    deadline_seconds=DEADLINE_SECONDS,
                    progress=self._progress(job),
                )
            except FetchError as error:
                self._fail(job, error.message)
                return
            with part.open("rb") as handle:
                head = handle.read(64)
            if looks_like_playlist(fetched.url, fetched.content_type, head):
                self._fail(job, "the server sent a stream playlist, not a file")
                return
            extension = choose_extension(
                meta.extension_hint, meta.url, fetched.url, fetched.content_type
            )
            if extension is None:
                self._fail(job, "the file type of this download is not recognised")
                return
            if not jobs.transition(self.db, job.id, "organizing", expected=("downloading",)):
                return  # someone else changed the job; leave it alone
            # The planners pick video or audio files by extension: give the file its real one.
            # The name is ours (the title), never the server's.
            source_file = workdir / f"{sanitize_name(meta.title, 'download')}{extension}"
            part.rename(source_file)
            try:
                note = self._file(meta, source_file, library)
            except (OrganizeError, PodcastError) as error:
                self._fail(job, getattr(error, "message", None) or str(error))
                return
            except OSError as error:
                self._fail(job, f"could not file it: {error.strerror or error}")
                return
            if jobs.transition(self.db, job.id, "done", expected=("organizing",), note=note):
                logger.info("job done", extra={"job_id": job.id})
                self.refresher.request_refresh(
                    self.settings.library_dirs[library_key],
                    immediate=job.priority > 0,  # high priority skips the debounce once (#51)
                )
                if self._on_done is not None:
                    self._on_done()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _file(self, meta: DirectJobMetadata, source: Path, library: Path) -> str | None:
        """Put the one file where the torrent organizer would put it. Returns the job note."""
        if meta.target == "video":
            file_into(source, library, (meta.channel or "",), source.name)
            return None
        if meta.target == "movies":
            plan = plan_movie(
                MovieMetadata(type="movies", title=meta.title, year=meta.year), source, library
            )
        elif meta.target == "series":
            plan = plan_series(
                SeriesMetadata(
                    type="series", title=meta.title, season=[meta.season], episode=meta.episode
                ),
                source,
                library,
            )
        elif meta.target == "audiobooks":
            plan = plan_audio(meta.author or "", meta.title, source, library)
        else:
            plan = plan_audio(meta.artist or "", meta.album or "", source, library)
        result = execute(plan, library, self.settings.downloads_dir)
        if result.conflicts:
            return (
                f"already in the library with other content, not overwritten: {result.conflicts[0]}"
            )
        return None

    def _progress(self, job: Job):
        reached = {"quarter": 0}
        started = time.monotonic()

        def hook(done: int, total: int | None) -> None:
            if not total:
                return
            self.progress[job.id] = min(int(done * 100 / total), 100)
            elapsed = time.monotonic() - started
            speed = int(done / elapsed) if elapsed > 0 and done > 0 else None
            self.details[job.id] = {
                "done_bytes": int(done),
                "total_bytes": int(total),
                "speed": speed,
                "eta": int((total - done) / speed) if speed else None,
            }
            quarter = int(done * 4 / total)
            if quarter > reached["quarter"]:
                reached["quarter"] = quarter
                logger.info(
                    "direct download progress",
                    extra={"job_id": job.id, "percent": min(quarter * 25, 100)},
                )

        return hook
