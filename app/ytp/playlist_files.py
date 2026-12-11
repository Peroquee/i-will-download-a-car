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
    position: int | None = None  # a Spotify track's place in its playlist (#162)


def _from_row(row) -> PlaylistFile:
    return PlaylistFile(
        job_id=row["job_id"],
        playlist_ref=row["playlist_ref"],
        video_id=row["video_id"],
        target=row["target"],
        relpath=row["relpath"],
        filed_at=row["filed_at"],
        synced_at=row["synced_at"],
        position=row["position"],
    )


def record(
    db: Database,
    job_id: int,
    playlist_ref: int,
    video_id: str,
    target: str,
    relpath: str,
    position: int | None = None,
) -> None:
    """Note a filed file. A video downloaded again replaces its row (new path, pending again).
    One row per (playlist, video, target): the same video may belong to several playlists."""
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM playlist_files WHERE playlist_ref = ? AND video_id = ? AND target = ?",
            (playlist_ref, video_id, target),
        )
        conn.execute(
            "INSERT INTO playlist_files "
            "(job_id, playlist_ref, video_id, target, relpath, position) VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, playlist_ref, video_id, target, relpath, position),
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
        "SELECT * FROM playlist_files WHERE playlist_ref = ? AND target = ? "
        "ORDER BY job_id, video_id",
        (playlist_ref, target),
    )
    return [_from_row(row) for row in rows]


def mark_synced(db: Database, playlist_ref: int, files: list[PlaylistFile]) -> None:
    """The files of ONE playlist that Jellyfin has been told about (a video of two playlists is
    two rows with one job: only this playlist's row is marked)."""
    if not files:
        return
    with db.transaction() as conn:
        conn.executemany(
            "UPDATE playlist_files SET synced_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE playlist_ref = ? AND video_id = ? AND target = ?",
            [(playlist_ref, file.video_id, file.target) for file in files],
        )


# ---------------------------------------------------------------------- where files were filed


def note_filed(db: Database, video_id: str, target: str, relpath: str, job_id: int | None) -> None:
    """Remember where a finished download was filed (`filed_files`), so that a playlist that wants
    the same video later can be given the file (#162)."""
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO filed_files (video_id, target, relpath, job_id) "
            "VALUES (?, ?, ?, ?)",
            (video_id, target, relpath, job_id),
        )


def filed(db: Database, video_id: str, target: str) -> str | None:
    rows = db.query(
        "SELECT relpath FROM filed_files WHERE video_id = ? AND target = ?", (video_id, target)
    )
    return rows[0]["relpath"] if rows else None


def want(db: Database, playlist_ref: int, video_id: str, target: str, position: int | None) -> None:
    """A playlist wants a video whose download has not finished: its filing adds the file."""
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO playlist_wants (playlist_ref, video_id, target, position) "
            "VALUES (?, ?, ?, ?)",
            (playlist_ref, video_id, target, position),
        )


def take_wants(db: Database, video_id: str, target: str) -> list[tuple[int, int | None]]:
    """The playlists (`(playlist_ref, position)`) that wanted this video; the wants are deleted."""
    with db.transaction() as conn:
        rows = conn.execute(
            "SELECT playlist_ref, position FROM playlist_wants WHERE video_id = ? AND target = ?",
            (video_id, target),
        ).fetchall()
        conn.execute(
            "DELETE FROM playlist_wants WHERE video_id = ? AND target = ?", (video_id, target)
        )
    return [(row["playlist_ref"], row["position"]) for row in rows]
