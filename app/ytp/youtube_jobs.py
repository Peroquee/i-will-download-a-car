"""YouTube download jobs: the queue in the database and the worker that runs it (issue #18).

`POST /api/youtube/download` only records a job (type `youtube`, keyed by the video id, status
`queued`) and wakes the worker; the download happens in the background, one at a time, and the
job's status says where it is:

    queued -> downloading -> organizing -> done          any of them -> failed (readable reason)

The database is the queue, so nothing is lost when the app restarts: at start, jobs that were
`downloading` or `organizing` go back to `queued` and run again from the beginning (the work
folder is thrown away and made fresh). One failed download does not stop the next. A failed job
is retried by submitting the same video again, as for magnets.

**Targets** (issues #35, #36). The same queue serves three destinations, chosen when the video is
submitted and stored in the job's metadata:

* `video` (the default, what the jobs of #18 are): `<Youtube>/<channel>/<title> [<id>].mp4`;
* `podcast`: filed like an RSS episode of #34, `<Podcasts>/<podcast>/<YYYY-MM-DD> - <title>.<ext>`,
  so a podcast fed from YouTube and one fed from RSS share a folder. With `audio_only` the file is
  the audio stream (m4a/opus, no re-encode) with tags and cover; without it the video goes into the
  podcast folder with its thumbnail beside it.

* `music`: `<Musik>/<artist>/<album>/<title>.<ext>` like a torrent album (`channel` is the
  artist, `album` the album, `title` the track); audio only is optional here too, and the file gets
  the artist/album/title tags Jellyfin's music library reads.

The job's `external_id` is the video id for the `video` target (unchanged) and `<id>@<target>` for
the others, so the same video can be a video AND a podcast episode, but is queued once per target.

**Resolution** (#47): a job may carry `max_height` (0 = best, or one of 2160, 1440, 1080, 720, 480,
360), chosen in the input form. It caps the video stream of that job only; without it, and for
podcast or audio-only downloads, the server default (`YOUTUBE_MAX_HEIGHT`) applies.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import jobs
from .audiotags import Tags, embed_tags
from .channel_images import ChannelImageService
from .clients.jellyfin import LibraryRefresher
from .config import Settings
from .db import Database
from .job_worker import QueueWorker
from .jobs import Job
from .metadata import Name
from .music import names_from_info, place_track
from .playlist_files import note_filed, take_wants
from .playlist_files import record as record_playlist_file
from .playlist_store import find as find_playlist
from .playlist_store import remember as remember_playlist
from .playlists import validate_playlist_id
from .podcasts import PodcastError, place_episode
from .resolution import MAX_HEIGHTS
from .targets import LIBRARY_KEYS
from .youtube import InvalidVideoUrl, ProbeError, VideoRef, parse_video_url
from .youtube_download import (
    Downloaded,
    DownloadFailed,
    YoutubeDownloader,
    place,
    upload_date,
)

logger = logging.getLogger(__name__)

JOB_TYPE = "youtube"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class YoutubeJobMetadata(BaseModel):
    """What `jobs.metadata` holds for a YouTube job: the CONFIRMED names, which become folders.

    `channel` is the folder-level name: the channel for a video, the podcast for a podcast
    episode. `title` is the video's or the episode's title. Jobs made before the targets existed
    have neither `target` nor `audio_only` and mean "video".
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["youtube"] = "youtube"
    video_id: str
    channel: Name
    title: Name
    target: Literal["video", "podcast", "music"] = "video"
    audio_only: bool = False
    # The cap chosen in the input form (#47); absent = the server default (YOUTUBE_MAX_HEIGHT).
    max_height: int | None = None
    # SponsorBlock mode of this job (#152): off | mark | remove; absent = the server default at the
    # time the job runs (a subscription's own value is copied here by the poller / a run).
    sponsorblock: Literal["off", "mark", "remove"] | None = None
    album: Name | None = None  # music only (issue #36)
    # YYYY-MM-DD, when the feed told us (the poller); the download's own upload date wins.
    published: str | None = None
    # A job queued by the channel poller, not by a person (#131): a members-only failure of such
    # a job is dismissed right away. Absent (false) for manual submissions and older jobs.
    from_subscription: bool = False
    # A video of a back-catalogue run (#137): its download is throttled (BACKCATALOG_RATE_LIMIT).
    # Together with the job's `backcatalog_run_id` (a hand-made retry keeps one of the two).
    backcatalog: bool = False
    # The YouTube playlist this video was downloaded from (#156): its id, checked against the
    # playlist pattern; or `spotify:<id>`, a Spotify playlist imported as music (#162). A finished
    # file of such a job is told to Jellyfin (a collection of the playlist's videos, a shared
    # playlist of its music).
    playlist: str | None = None
    # The track's place in a Spotify playlist (#162): Jellyfin's playlist follows it.
    playlist_position: int | None = Field(default=None, ge=0, le=100_000)

    @field_validator("playlist")
    @classmethod
    def _playlist(cls, value: str | None) -> str | None:
        if value is not None and not is_spotify_playlist_key(value):
            validate_playlist_id(value)  # raises an error that is a ValueError: a bad value fails
        return value

    @field_validator("max_height")
    @classmethod
    def _max_height(cls, value: int | None) -> int | None:
        if value is not None and value not in MAX_HEIGHTS:
            choices = ", ".join(str(height) for height in MAX_HEIGHTS[1:])
            raise ValueError(f"max_height must be 0 (best) or one of {choices}")
        return value

    @field_validator("published")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        if value is not None:
            if not _DATE.fullmatch(value):
                raise ValueError("published must be YYYY-MM-DD")
            date.fromisoformat(value)
        return value

    def to_json(self) -> str:
        """The text stored in `jobs.metadata`: without nulls and without the defaults of the
        fields added later, so a plain video job looks exactly as it did before the targets."""
        data = self.model_dump(mode="json", exclude_none=True)
        if self.target == "video":
            del data["target"]
        if not self.audio_only:
            del data["audio_only"]
        if self.from_subscription:
            data["from_subscription"] = True
        else:
            data.pop("from_subscription", None)
        if not self.backcatalog:
            data.pop("backcatalog", None)
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    @model_validator(mode="after")
    def _audio_needs_a_target(self) -> YoutubeJobMetadata:
        if self.audio_only and self.target == "video":
            raise ValueError("audio_only needs a target other than video")
        if self.target == "music" and self.album is None:
            raise ValueError("a music track needs an album")
        if self.target != "music" and self.album is not None:
            raise ValueError("an album is for music only")
        return self


_SPOTIFY_KEY = re.compile(r"spotify:[A-Za-z0-9]{22}")


def spotify_playlist_key(playlist_id: str) -> str:
    """The `playlists` row key of a Spotify playlist (#162): never a YouTube id."""
    return f"spotify:{playlist_id}"


def is_spotify_playlist_key(value: str) -> bool:
    return bool(_SPOTIFY_KEY.fullmatch(value))


def job_external_id(video_id: str, target: str = "video") -> str:
    """The job key: the video id, plus `@<target>` for anything but the plain video."""
    return video_id if target == "video" else f"{video_id}@{target}"


class YoutubeWorker(QueueWorker):
    """The YouTube queue (see `QueueWorker` for the loop)."""

    job_type = JOB_TYPE
    label = "youtube"
    workdir_name = "youtube"

    def __init__(
        self,
        db: Database,
        settings: Settings,
        downloader: YoutubeDownloader,
        refresher: LibraryRefresher,
        *,
        idle_seconds: float = 5.0,
        on_done: Callable[[], None] | None = None,
        channel_images: ChannelImageService | None = None,
    ):
        super().__init__(db, settings, refresher, idle_seconds=idle_seconds, on_done=on_done)
        self.downloader = downloader
        # The channel's avatar and banner for Jellyfin (#148); None: no such upkeep.
        self.channel_images = channel_images

    # ------------------------------------------------------------------ one job

    def _process(self, job: Job) -> None:
        try:
            meta = YoutubeJobMetadata.model_validate(job.metadata)
            video_id = job.external_id.partition("@")[0]
            ref = parse_video_url(f"https://www.youtube.com/watch?v={video_id}")
        except (ValidationError, InvalidVideoUrl):
            # Only data that really is invalid. Anything else is a bug and is logged (with its
            # traceback) by `run_one`, instead of hiding as "the stored data is not valid" (#69).
            self._fail(job, "the stored job data is not valid any more; submit the video again")
            return
        if meta.video_id != ref.video_id or job.external_id != job_external_id(
            ref.video_id, meta.target
        ):
            self._fail(job, "the stored job data does not match its video; submit it again")
            return
        library_key = LIBRARY_KEYS[meta.target]
        library = self.settings.library_path(library_key)
        if not library.is_dir():
            self._fail(job, f"the library folder {library.name} does not exist (run make layout)")
            return
        workdir = self._workdir(ref.video_id)
        logger.info("youtube download starts", extra={"job_id": job.id, "video_id": ref.video_id})
        try:
            downloaded = self.downloader.download(
                ref,
                workdir,
                self._progress(job),
                audio_only=meta.audio_only,
                # Audio-only streams have no height, and podcast downloads keep the default;
                # a video job without the key keeps the default too (#47).
                max_height=(
                    None if meta.audio_only or meta.target == "podcast" else meta.max_height
                ),
                # A job's own SponsorBlock mode; without one the downloader asks the server (#152).
                **({} if meta.sponsorblock is None else {"sponsorblock": meta.sponsorblock}),
                cancel=self._token(job),  # a cancel stops yt-dlp and its ffmpeg (#128)
                **self._throttle(job, meta),
            )
            if not jobs.transition(self.db, job.id, "organizing", expected=("downloading",)):
                return  # someone else changed the job; leave it alone
            self._file(job, ref, meta, downloaded, library)
        except (ProbeError, DownloadFailed) as exc:
            message = exc.message if isinstance(exc, ProbeError) else str(exc)
            kind = exc.kind if isinstance(exc, ProbeError) else None
            if self._fail(job, message, kind=kind) and kind == "members" and meta.from_subscription:
                # Expected for a subscription: keep the failed row with its reason, but hide it
                # from the follower's "recently failed" list and its failure count (#131).
                jobs.dismiss_for_owners(self.db, job.id)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _throttle(self, job: Job, meta: YoutubeJobMetadata) -> dict[str, int]:
        """The speed limit of a back-catalogue download (#137), whoever queued it. The job row's
        run id survives a resubmit and the metadata flag survives a retry, so either one keeps a
        download throttled. Nothing for every other job: normal downloads are not limited."""
        if meta.backcatalog or job.backcatalog_run_id is not None:
            return {"rate_limit": self.settings.backcatalog_rate_limit}
        return {}

    def _file(
        self,
        job: Job,
        ref: VideoRef,
        meta: YoutubeJobMetadata,
        downloaded: Downloaded,
        library: Path,
    ) -> None:
        filed: Path | None = None
        try:
            if meta.target == "podcast":
                self._file_podcast(ref, meta, downloaded, library)
            elif meta.target == "music":
                filed = self._file_music(ref, meta, downloaded, library)
            else:
                filed = place(downloaded, library, meta.channel, meta.title, ref.video_id)[-1]
        except (DownloadFailed, PodcastError, OSError) as exc:
            self._fail(job, getattr(exc, "message", None) or str(exc))
            return
        if jobs.transition(self.db, job.id, "done", expected=("organizing",)):
            logger.info("job done", extra={"job_id": job.id, "video_id": ref.video_id})
            self._note_filed(job, ref, meta, filed, library)
            self._note_playlist_file(job, ref, meta, filed, library)
            self.refresher.request_refresh(
                self.settings.library_dirs[LIBRARY_KEYS[meta.target]],
                immediate=job.priority > 0,  # a high-priority job skips the debounce once (#51)
            )
            if meta.target == "video":
                self._request_channel_images(meta, downloaded)
            if self._on_done is not None:
                self._on_done()

    def _note_filed(
        self, job: Job, ref: VideoRef, meta: YoutubeJobMetadata, filed: Path | None, library: Path
    ) -> None:
        """Remember where a video or a track was filed, and give the file to every playlist that
        asked for this video while it was downloading (#162). Never fails the job."""
        if filed is None or meta.target not in ("video", "music"):
            return
        try:
            relpath = filed.relative_to(library).as_posix()
            note_filed(self.db, ref.video_id, meta.target, relpath, job.id)
            for playlist_ref, position in take_wants(self.db, ref.video_id, meta.target):
                record_playlist_file(
                    self.db, job.id, playlist_ref, ref.video_id, meta.target, relpath, position
                )
        except Exception:
            logger.warning("filed file not noted", exc_info=True)

    def _note_playlist_file(
        self, job: Job, ref: VideoRef, meta: YoutubeJobMetadata, filed: Path | None, library: Path
    ) -> None:
        """A file that came from a YouTube playlist is noted with its path, so that Jellyfin can be
        told (#156). One database insert; whatever goes wrong is only logged, the job is done."""
        if meta.playlist is None or filed is None or meta.target not in ("video", "music"):
            return
        try:
            row = find_playlist(self.db, meta.playlist) or remember_playlist(
                self.db, meta.playlist, meta.playlist
            )
            record_playlist_file(
                self.db,
                job.id,
                row.id,
                ref.video_id,
                meta.target,
                filed.relative_to(library).as_posix(),
                meta.playlist_position,
            )
        except Exception:
            logger.warning("playlist file not noted", exc_info=True)

    def _request_channel_images(self, meta: YoutubeJobMetadata, downloaded: Downloaded) -> None:
        """Note the channel folder for its avatar and banner (#148), for a subscription's video
        and a single one alike. One database insert; whatever goes wrong is only logged, the job
        is done already."""
        if self.channel_images is None:
            return
        try:
            channel_id = downloaded.info.get("channel_id")
            self.channel_images.request(
                meta.channel, channel_id if isinstance(channel_id, str) else ""
            )
        except Exception:
            logger.warning("channel images not requested", exc_info=True)

    def _file_music(
        self, ref: VideoRef, meta: YoutubeJobMetadata, downloaded: Downloaded, library: Path
    ) -> Path:
        """A video as a track: `<artist>/<album>/<title>.<ext>`, tagged when it is audio only. A
        track of a playlist (#156) is filed under what YouTube Music itself says where the names
        are still the suggested ones."""
        artist, album, title = meta.channel, meta.album or "", meta.title
        if meta.playlist is not None:
            artist, album, title = names_from_info(
                artist, album, title, ref.video_id, downloaded.info
            )
        published = upload_date(downloaded.info)
        if downloaded.audio_only:
            tagged = embed_tags(
                downloaded.video,
                Tags(
                    title=title,
                    artist=artist,
                    album=album,
                    album_artist=artist,
                    published=published,
                    comment=ref.url,
                ),
                downloaded.thumbnail,
            )
            if not tagged:
                logger.warning("track filed without tags", extra={"video_id": ref.video_id})
        target = place_track(
            downloaded.video, library, artist, album, title,
            downloaded.video.suffix.lower(),
        )  # fmt: skip
        self._sidecar(downloaded, target, ref)
        return target

    def _file_podcast(
        self, ref: VideoRef, meta: YoutubeJobMetadata, downloaded: Downloaded, library: Path
    ) -> None:
        """A video as a podcast episode: the same names and folder as an RSS episode (#34).

        Audio only: tags (podcast = album, title = episode) and the thumbnail as the cover are
        written into the file. A video episode gets its thumbnail beside it, named like it.
        """
        published = (
            upload_date(downloaded.info)
            or (date.fromisoformat(meta.published) if meta.published else None)
            or date.today()
        )
        if downloaded.audio_only:
            tagged = embed_tags(
                downloaded.video,
                Tags(
                    title=meta.title,
                    artist=meta.channel,
                    album=meta.channel,
                    album_artist=meta.channel,
                    published=published,
                    genre="Podcast",
                    comment=ref.url,
                ),
                downloaded.thumbnail,
            )
            if not tagged:
                logger.warning("episode filed without tags", extra={"video_id": ref.video_id})
        target = place_episode(
            downloaded.video, library, meta.channel, published, meta.title,
            downloaded.video.suffix.lower(),
        )  # fmt: skip
        self._sidecar(downloaded, target, ref)

    def _sidecar(self, downloaded: Downloaded, target: Path, ref: VideoRef) -> None:
        """The thumbnail beside the media file. A failure here never fails the job (#69).

        The media file is already in the library at this point; failing the job would only
        make a retry file it a second time or hit a conflict. The podcast cover is handled
        the same way (see `podcast_jobs.PodcastWorker._cover`).
        """
        if downloaded.thumbnail is None or downloaded.audio_only:
            return
        sidecar = target.with_suffix(".jpg")
        try:
            if not sidecar.exists() and not sidecar.is_symlink():
                shutil.move(str(downloaded.thumbnail), str(sidecar))
        except OSError:
            logger.warning(
                "thumbnail not filed beside the media file",
                exc_info=True,
                extra={"video_id": ref.video_id, "target": str(sidecar)},
            )

    def _progress(self, job: Job):
        """A yt-dlp progress hook that logs each quarter once (not every chunk)."""
        reached = {"quarter": 0}
        token = self._token(job)

        def hook(data: dict[str, Any]) -> None:
            token.check()  # raises JobCancelled once a stop was asked for (#128, #117)
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes")
            if data.get("status") != "downloading" or not total or not done:
                return
            self.progress[job.id] = min(int(done * 100 / total), 100)
            speed, eta = data.get("speed"), data.get("eta")
            self.details[job.id] = {
                "done_bytes": int(done),
                "total_bytes": int(total),
                "speed": int(speed) if isinstance(speed, (int, float)) and speed > 0 else None,
                "eta": int(eta) if isinstance(eta, (int, float)) and eta >= 0 else None,
            }
            quarter = int(done * 4 / total)
            if quarter > reached["quarter"]:
                reached["quarter"] = quarter
                logger.info(
                    "youtube download progress",
                    extra={"job_id": job.id, "percent": min(quarter * 25, 100)},
                )

        return hook
