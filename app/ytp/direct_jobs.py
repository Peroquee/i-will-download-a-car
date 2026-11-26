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
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from . import jobs
from . import workdir as workdir_module
from .clients.jellyfin import LibraryRefresher
from .config import Settings
from .db import Database
from .fileplace import write_file
from .job_worker import QueueWorker
from .jobs import Job
from .mediathek_match import episode_nfo
from .metadata import (
    MovieMetadata,
    Name,
    SeriesMetadata,
    Year,
    sanitize_name,
)
from .organizer import (
    AUDIO_EXTENSIONS,
    MAX_NAME_BYTES,
    VIDEO_EXTENSIONS,
    OrganizeError,
    Plan,
    execute,
    plan_audio,
    plan_movie,
    plan_series,
)
from .podcasts import TYPE_EXTENSIONS, PodcastError, file_into
from .safefetch import FetchError
from .search.service import UnknownSource
from .targets import LIBRARY_KEYS

logger = logging.getLogger(__name__)

JOB_TYPE = "direct"
MIN_FREE_BYTES = 1024**3  # refuse to start with less than 1 GiB free
FREE_SPACE_CHECK_BYTES = 64 * 1024**2  # while streaming, look at the free space this often
DEADLINE_SECONDS = 4 * 3600.0
# A season this big is a year (a Mediathek programme without episode numbers is numbered by its
# broadcast date, docs/mediathek.md): its episode number has four digits (E0412).
DATE_SEASON_FROM = 1900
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


def _not_a_bool(value: object) -> object:
    """True/False would pass as 1/0; a season is never a flag (see ytp.metadata)."""
    if isinstance(value, bool):
        raise ValueError("Input should be a number, not true/false")
    return value


# Numeric text is what the existing metadata form sends ("season": "1"); the model accepts it
# and the range is the same as the organizer's (`ytp.metadata`).
SeasonNumber = Annotated[int, BeforeValidator(_not_a_bool), Field(ge=0, le=9999)]
EpisodeNumber = Annotated[int, BeforeValidator(_not_a_bool), Field(ge=1, le=9999)]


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
    season: SeasonNumber | None = None  # series
    episode: EpisodeNumber | None = None  # series
    author: Name | None = None  # audiobooks
    artist: Name | None = None  # music
    album: Name | None = None  # music
    channel: Name | None = None  # video: the folder in the YouTube library (the show or sender)
    # A Mediathek subscription's episode (#154): the name after the numbers in the file name, the
    # broadcast date and the description for the `.nfo` Jellyfin reads. Series only.
    episode_title: Name | None = None
    aired: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    plot: str | None = Field(default=None, max_length=1000)
    # Queued by a back-catalogue run (#137): the downloads of a run are slow and last in line.
    backcatalog: bool = False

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
        return self

    def to_json(self) -> str:
        return self.model_dump_json(exclude_none=True)


def failure_kind(error: FetchError) -> str | None:
    """What a failed download says about the item (#154): `gone` when the server says the file is
    not there (a depublished Mediathek item: never retried), `network` for a passing failure (a
    back-catalogue run pauses after a few in a row). Anything else says nothing."""
    if error.kind == "not_found":
        return "gone"
    if error.kind in {"temporary", "network"}:
        return "network"
    return None


def job_external_id(source: str, item_id: str) -> str:
    return f"{source}:{item_id}"


def workdir_key(external_id: str) -> str:
    """A short, file-system-safe folder name for a job (an item id may hold slashes)."""
    return hashlib.sha256(external_id.encode()).hexdigest()[:24]


def _already_filed(plan: Plan, source: Path) -> bool:
    """Is every planned target already a regular file of exactly this size?

    `execute` only recognises a hardlink to the same inode as "already there". After a crash
    between filing and `done` the job is downloaded again, so the target is a different inode
    with the same bytes; without this check the job would fail on every retry (review #91).
    Same name and size is the app's existing idempotency rule (`podcasts._unique_target`).
    """
    if not plan.links:
        return False
    try:
        size = source.stat().st_size
    except OSError:
        return False
    for link in plan.links:
        target = link.target
        try:
            if target.is_symlink() or not target.is_file() or target.stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def _fit_name(text: str, reserve: int = 0) -> str:
    """Cut a (already safe) name to what one file-system component can hold, in BYTES.

    `Name` limits a title to 200 characters, but a file name is limited to 255 *bytes*; 84 CJK
    characters plus ".mp4" already exceed that. Without this, the download finished and was
    then lost in `os.rename` (review of #91). `reserve` is for the extension and any suffix the
    planner adds around the name.
    """
    room = max(1, MAX_NAME_BYTES - reserve)
    fitted = text
    while len(fitted.encode()) > room:
        fitted = fitted[:-1]
    return fitted.rstrip() or "download"


def choose_extension(hint: str, url: str, final_url: str, content_type: str) -> str | None:
    """`.mp4`, `.mkv`, `.mp3` ...: from the final address, the answer's content type, the
    original address and the plan's hint, in that order, and only from the fixed list of video
    and audio extensions. What the server actually sent outranks a hint (review of #91)."""
    candidates: list[str] = [Path(urlsplit(final_url).path).suffix.lower()]
    main = content_type.split(";", 1)[0].strip().lower()
    candidates.append(_TYPE_EXTENSIONS.get(main, ""))
    candidates.append(Path(urlsplit(url).path).suffix.lower())
    if hint:
        candidates.append("." + hint.lower().lstrip("."))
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
    # A UTF-8 BOM is a legal start of the file and must not hide the first line (review #91).
    return head.removeprefix(b"\xef\xbb\xbf").lstrip().startswith((b"#EXTM3U", b"<?xml", b"<MPD"))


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
        redirect_allowed = self._check_address(job, meta)
        if redirect_allowed is None:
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
        workdir_module.create(workdir)
        try:
            downloaded = self._download(job, meta, workdir, max_bytes, redirect_allowed)
            if downloaded is None:
                return
            part, extension = downloaded
            if not jobs.transition(self.db, job.id, "organizing", expected=("downloading",)):
                return  # someone else changed the job; leave it alone
            try:
                named, note = self._name_and_file(job, meta, part, extension, workdir, library)
            except (OrganizeError, PodcastError) as error:
                self._fail(job, getattr(error, "message", None) or str(error))
                return
            except OSError as error:
                self._fail(job, f"could not file it: {error.strerror or error}")
                return
            if not named:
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

    def _check_address(self, job: Job, meta: DirectJobMetadata) -> Callable[[str], bool] | None:
        """Validate the stored address; the redirect rule, or None after failing the job.

        The address was checked when the job was made; it is checked again now, with the
        current registry, because a stored address is not trusted for being stored (#86).
        """
        try:
            parts = urlsplit(meta.url)
            host = parts.hostname or ""
        except ValueError:
            self._fail(job, "the download address is not one this source may use")
            return None
        try:
            host_allowed = self._host_allowed(meta.source, host)
        except UnknownSource:
            # The registry changed between queueing and running: say so, do not crash the job.
            self._fail(job, "the search source is no longer available; pick the result again")
            return None
        if (
            parts.scheme != "https"
            or not host
            or parts.username is not None
            or parts.password is not None
            or not host_allowed
        ):
            self._fail(job, "the download address is not one this source may use")
            return None

        def redirect_allowed(redirect_host: str) -> bool:
            """The same registry rule on every redirect hop (review of #91)."""
            try:
                return self._host_allowed(meta.source, redirect_host)
            except UnknownSource:
                return False

        if looks_like_playlist(meta.url, "", b""):
            self._fail(job, "the result is a stream playlist, not a file")
            return None
        return redirect_allowed

    def _download(
        self,
        job: Job,
        meta: DirectJobMetadata,
        workdir: Path,
        max_bytes: int,
        redirect_allowed: Callable[[str], bool],
    ) -> tuple[Path, str] | None:
        """Fetch the file into the work folder; `(part, extension)`, or None after failing."""
        free = shutil.disk_usage(workdir).free
        needed = max(self._min_free, (meta.size_bytes or 0) + self._min_free)
        if free < needed:
            self._fail(
                job,
                f"not enough free space on the media volume ({free // 1024**2} MiB left, "
                f"{needed // 1024**2} MiB needed to start)",
            )
            return None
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
                require_https=True,  # a redirect must not downgrade the download (#91 review)
                allow_host=redirect_allowed,  # ... and must stay on the source's hosts
            )
        except FetchError as error:
            self._fail(job, error.message, kind=failure_kind(error))
            return None
        with part.open("rb") as handle:
            head = handle.read(64)
        if looks_like_playlist(fetched.url, fetched.content_type, head):
            self._fail(job, "the server sent a stream playlist, not a file")
            return None
        extension = choose_extension(
            meta.extension_hint, meta.url, fetched.url, fetched.content_type
        )
        if extension is None:
            self._fail(job, "the file type of this download is not recognised")
            return None
        return part, extension

    def _name_and_file(
        self,
        job: Job,
        meta: DirectJobMetadata,
        part: Path,
        extension: str,
        workdir: Path,
        library: Path,
    ) -> tuple[bool, str | None]:
        """Give the download its final name, then file it; `(named, note)`.

        The planners pick video or audio files by extension: give the file its real one. The
        name is ours (the title), never the server's; cut it to the file system's BYTE limit so
        a long non-ASCII title cannot lose the finished download.
        """
        stem = _fit_name(
            sanitize_name(meta.title, "download"),
            len(extension.encode()) + (5 if meta.target == "video" else 0),
        )
        source_file = workdir / f"{stem}{extension}"
        try:
            part.rename(source_file)
        except OSError as error:
            self._fail(job, f"could not name the file: {error.strerror or error}")
            return False, None
        return True, self._file(meta, source_file, library)

    def _file(self, meta: DirectJobMetadata, source: Path, library: Path) -> str | None:
        """Put the one file where the torrent organizer would put it. Returns the job note.

        One file from our own download is not a torrent pack: the sample/junk filters must not
        throw a film called "The Sample" away. The names are cut to the file system's byte limit
        (the planners only check the final file name, not the folder it goes into).
        """
        extension = source.suffix
        if meta.target == "video":
            channel = _fit_name(meta.channel or "")
            file_into(source, library, (channel,), source.name)
            return None
        if meta.target == "movies":
            title = _fit_name(meta.title, len(extension.encode()) + len(f" ({meta.year})"))
            plan = plan_movie(
                MovieMetadata(type="movies", title=title, year=meta.year),
                source,
                library,
                ignore_sample=True,
            )
        elif meta.target == "series":
            title = _fit_name(meta.title, len(extension.encode()) + len(" - S9999E9999"))
            plan = plan_series(
                SeriesMetadata(
                    type="series", title=title, season=[meta.season], episode=meta.episode
                ),
                source,
                library,
                ignore_sample=True,
                episode_title=self._episode_title(meta, title, extension),
                episode_width=4 if (meta.season or 0) >= DATE_SEASON_FROM else 2,
            )
        elif meta.target == "audiobooks":
            plan = plan_audio(
                _fit_name(meta.author or ""),
                _fit_name(meta.title),
                source,
                library,
                ignore_sample=True,
            )
        else:
            plan = plan_audio(
                _fit_name(meta.artist or ""),
                _fit_name(meta.album or ""),
                source,
                library,
                ignore_sample=True,
            )
        if _already_filed(plan, source):
            # A crash (or a closed database) after the hardlink but before `done`: the library
            # already has this exact file. Do not call it a conflict and fail forever (#91).
            return None
        result = execute(plan, library, self.settings.downloads_dir)
        if result.conflicts:
            return (
                f"already in the library with other content, not overwritten: {result.conflicts[0]}"
            )
        if meta.target == "series" and meta.episode_title:
            self._nfo(meta, plan, library)
        return None

    @staticmethod
    def _episode_title(meta: DirectJobMetadata, title: str, extension: str) -> str | None:
        """The episode's name for the end of the file name, cut to what the file system's byte limit
        leaves after the show, the numbers and the extension; None if nothing is left (#154)."""
        if not meta.episode_title:
            return None
        used = len(extension.encode()) + len(title.encode()) + len(b" - S9999E9999 - ")
        room = MAX_NAME_BYTES - used
        if room < 8:
            return None
        return _fit_name(sanitize_name(meta.episode_title, "episode"), MAX_NAME_BYTES - room)

    def _nfo(self, meta: DirectJobMetadata, plan: Plan, library: Path) -> None:
        """The `.nfo` Jellyfin reads next to a Mediathek episode: title, show, season, episode, air
        date and description (#154). It is written like the video: through a temporary name in the
        same folder, with the video's permission bits and the process's owner, and only inside the
        library. It never fails a download: a problem is logged and the video stays."""
        try:
            video = next(link.target for link in plan.links if link.source.suffix.lower() in
                         VIDEO_EXTENSIONS)  # fmt: skip
            target = video.with_suffix(".nfo")
            if target.is_symlink() or not target.resolve().is_relative_to(library.resolve()):
                raise OSError("the .nfo would not be inside the library")
            aired = date.fromisoformat(meta.aired) if meta.aired else date.today()
            data = episode_nfo(
                title=meta.episode_title or "",
                show=meta.title,
                season=meta.season or 0,
                episode=meta.episode or 0,
                aired=aired,
                plot=meta.plot or "",
            )
            write_file(target, data, like=video)
        except (OSError, ValueError, StopIteration):
            logger.warning("episode .nfo not written", exc_info=True)

    def _progress(self, job: Job):
        reached = {"quarter": 0}
        checked = {"bytes": 0}
        started = time.monotonic()
        token = self._token(job)

        def hook(done: int, total: int | None) -> None:
            token.check()  # raises JobCancelled once a stop was asked for (#128, #117)
            # The start check used the plan's size, which can be absent or a lie. While the bytes
            # stream in, stop before the volume is actually full (review #91).
            if done - checked["bytes"] >= FREE_SPACE_CHECK_BYTES:
                checked["bytes"] = done
                try:
                    free = shutil.disk_usage(self.settings.downloads_dir).free
                except OSError:
                    free = None
                if free is not None and free < self._min_free:
                    raise FetchError(
                        "too_large", "not enough free space on the media volume; download stopped"
                    )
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
