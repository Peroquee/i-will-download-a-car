"""The files of YouTube playlists that Jellyfin has to be told about (issue #156).

A finished download of a job that carries `playlist` in its metadata is noted here with the path it
was filed under; `ytp.playlist_sync` finds the Jellyfin item by that path once Jellyfin has scanned
it, puts it into the playlist's collection (videos) or playlist (music) and marks the row synced.
Every value goes in as a query parameter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .db import Database
from .timeutil import now_text

GIVE_UP_DAYS = 3  # a file Jellyfin has not shown after this long is left alone (it logs once)


@dataclass(frozen=True)
class PlaylistFile:
    job_id: int
    playlist_ref: int
    video_id: str
    target: str
    relpath: str
    filed_at: str
    synced_at: str | None


def _from_row(row) -> PlaylistFile:
    return PlaylistFile(
        job_id=row["job_id"],
        playlist_ref=row["playlist_ref"],
        video_id=row["video_id"],
        target=row["target"],
        relpath=row["relpath"],
        filed_at=row["filed_at"],
        synced_at=row["synced_at"],
    )


def record(
    db: Database, job_id: int, playlist_ref: int, video_id: str, target: str, relpath: str
) -> None:
    """Note a filed file. A video downloaded again replaces its row (new path, pending again)."""
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM playlist_files WHERE playlist_ref = ? AND video_id = ? AND target = ?",
            (playlist_ref, video_id, target),
        )
        conn.execute(
            "INSERT OR REPLACE INTO playlist_files "
            "(job_id, playlist_ref, video_id, target, relpath) VALUES (?, ?, ?, ?, ?)",
            (job_id, playlist_ref, video_id, target, relpath),
        )


def pending_playlists(db: Database, now: datetime | None = None) -> list[int]:
    """The playlists (ids of the `playlists` table) with a file still to be told to Jellyfin,
    that is not older than `GIVE_UP_DAYS`."""
    since = now_text((now or datetime.now(UTC)) - timedelta(days=GIVE_UP_DAYS))
    rows = db.query(
        "SELECT DISTINCT playlist_ref FROM playlist_files "
        "WHERE synced_at IS NULL AND filed_at >= ? ORDER BY playlist_ref",
        (since,),
    )
    return [row["playlist_ref"] for row in rows]


def of_playlist(db: Database, playlist_ref: int, target: str) -> list[PlaylistFile]:
    """Every file of one kind of a playlist (the synced ones too), oldest first."""
    rows = db.query(
        "SELECT * FROM playlist_files WHERE playlist_ref = ? AND target = ? ORDER BY job_id",
        (playlist_ref, target),
    )
    return [_from_row(row) for row in rows]


def mark_synced(db: Database, job_ids: list[int]) -> None:
    if not job_ids:
        return
    with db.transaction() as conn:
        for start in range(0, len(job_ids), 400):
            chunk = job_ids[start : start + 400]
            marks = ",".join("?" for _ in chunk)
            conn.execute(
                "UPDATE playlist_files SET synced_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                f"WHERE job_id IN ({marks})",
                chunk,
            )
