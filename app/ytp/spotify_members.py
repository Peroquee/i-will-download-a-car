"""A Spotify track whose video is known already still belongs to the playlist (issue #162).

The import and the nightly poll queue a music job per new video. A video the queue knows already
(an earlier import, another Spotify playlist, a download by hand, a YouTube playlist) makes no new
job, but the track is part of this Spotify playlist, so its file has to reach this playlist's
Jellyfin playlist as well. `add_known` does that:

* the file is known (`filed_files`, filled by every download since this release, or, for an older
  finished job, found by the names the job was filed under): the playlist gets it at once
  (`playlist_files`, which the Jellyfin step finds by path);
* the job is still waiting or downloading: the playlist `want`s the video and the filing of that
  job adds the file (`youtube_jobs._note_filed`);
* anything else (a failed or cancelled job, a file that cannot be found): nothing, and `unknown`
  says so (it is logged, never an error).
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import jobs, playlist_files
from .db import Database
from .music import track_filename
from .youtube_jobs import JOB_TYPE, job_external_id

logger = logging.getLogger(__name__)

WAITING = ("queued", "downloading", "organizing")


def _derived(job: jobs.Job, library: Path) -> str | None:
    """Where a finished job of before this release was filed: `<artist>/<album>/<title>.<ext>` from
    the names it carries, whatever its extension. None if nothing is there."""
    meta = job.metadata if isinstance(job.metadata, dict) else {}
    artist, album, title = meta.get("channel"), meta.get("album"), meta.get("title")
    if not (isinstance(artist, str) and isinstance(album, str) and isinstance(title, str)):
        return None
    folder = library / artist / album
    stem = Path(track_filename(title, "")).name
    try:
        for path in sorted(folder.glob("*")):
            if path.is_file() and path.stem == stem:
                return path.relative_to(library).as_posix()
    except OSError:
        return None
    return None


def add_known(
    db: Database, music_library: Path, playlist_ref: int, video_id: str, position: int | None
) -> str:
    """ "recorded", "waiting" or "unknown" (see the module text)."""
    job = jobs.find_job(db, JOB_TYPE, job_external_id(video_id, "music"))
    relpath = playlist_files.filed(db, video_id, "music")
    if relpath is None and job is not None and job.status == "done":
        relpath = _derived(job, music_library)
    if relpath is not None:
        playlist_files.record(
            db, job.id if job is not None else 0, playlist_ref, video_id, "music", relpath, position
        )
        return "recorded"
    if job is not None and job.status in WAITING:
        playlist_files.want(db, playlist_ref, video_id, "music", position)
        return "waiting"
    logger.info("spotify: a known video has no file to add", extra={"video_id": video_id})
    return "unknown"
