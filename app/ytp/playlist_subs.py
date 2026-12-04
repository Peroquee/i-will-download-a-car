"""Subscriptions to YouTube playlists (issue #156, part 4): the rows of `playlists` with
`subscribed = 1`, their followers and what the poller has seen of each (`playlist_videos`).

A subscription is shared by everybody who follows it (the rule of the channel, podcast and
Mediathek subscriptions): the settings are the first subscriber's, a second follower just joins, and
the subscription ends, with its memory, when the last follower leaves. The row of the playlist
itself stays (it also holds its paced runs, its files and its Jellyfin ids). Every value goes in
as a query parameter.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .db import Database
from .timeutil import now_text

MAX_ERROR_LENGTH = 500
MAX_PLAYLIST_SUBSCRIPTIONS = 200
ABSENT_AFTER = 2  # complete listings in a row without a video before it counts as "removed"


class TooManyPlaylistSubscriptions(Exception):
    pass


@dataclass(frozen=True)
class PlaylistSubscription:
    id: int
    playlist_id: str
    title: str
    owner_name: str
    enabled: bool
    target: str  # "video" or "music"
    max_height: int | None  # None = the server default
    sponsorblock: str | None  # None = the server default
    poll_minutes: int | None  # None = the server default, 0 = paused
    poll_at: str | None
    poll_errors: int
    last_checked: str | None
    last_error: str | None
    baseline_at: str | None
    created_at: str
    jellyfin_collection: str | None = None
    jellyfin_playlist: str | None = None

    kind = "playlist"
    poll_mode = None  # a playlist has no learned publishing times: always the fixed interval

    @property
    def audio_only(self) -> bool:
        return self.target == "music"

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> PlaylistSubscription:
        return cls(
            id=row["id"],
            playlist_id=row["playlist_id"],
            title=row["title"],
            owner_name=row["owner_name"],
            enabled=bool(row["enabled"]),
            target=row["target"],
            max_height=row["max_height"],
            sponsorblock=row["sponsorblock"],
            poll_minutes=row["poll_minutes"],
            poll_at=row["poll_at"],
            poll_errors=row["poll_errors"],
            last_checked=row["last_checked"],
            last_error=row["last_error"],
            baseline_at=row["baseline_at"],
            created_at=row["created_at"],
            jellyfin_collection=row["jellyfin_collection"],
            jellyfin_playlist=row["jellyfin_playlist"],
        )


@dataclass(frozen=True)
class SeenVideo:
    state: str  # baseline | queued | skipped
    absent: bool
    misses: int


# ------------------------------------------------------------------------------------ reading


def get(db: Database, ref_id: int) -> PlaylistSubscription | None:
    """The subscription with this row id; None if there is none (or the playlist is no
    subscription)."""
    rows = db.query("SELECT * FROM playlists WHERE id = ? AND subscribed = 1", (ref_id,))
    return PlaylistSubscription.from_row(rows[0]) if rows else None


def list_all(db: Database) -> list[PlaylistSubscription]:
    rows = db.query(
        "SELECT * FROM playlists WHERE subscribed = 1 ORDER BY title COLLATE NOCASE, id"
    )
    return [PlaylistSubscription.from_row(row) for row in rows]


def list_for(db: Database, account_id: int) -> list[PlaylistSubscription]:
    rows = db.query(
        "SELECT p.* FROM playlists p JOIN playlist_followers f ON f.subscription_id = p.id "
        "WHERE p.subscribed = 1 AND f.account_id = ? ORDER BY p.title COLLATE NOCASE, p.id",
        (account_id,),
    )
    return [PlaylistSubscription.from_row(row) for row in rows]


def followed_ref(db: Database, playlist_id: str, account_id: int) -> int | None:
    """The row id of the subscription to this YouTube playlist that the account follows."""
    rows = db.query(
        "SELECT p.id AS id FROM playlists p JOIN playlist_followers f ON f.subscription_id = p.id "
        "WHERE p.playlist_id = ? AND p.subscribed = 1 AND f.account_id = ?",
        (playlist_id, account_id),
    )
    return rows[0]["id"] if rows else None


# ------------------------------------------------------------------------------------ writing


def subscribe(
    db: Database,
    account_id: int,
    playlist_id: str,
    title: str,
    owner_name: str,
    video_ids: list[str],
    *,
    target: str = "video",
    max_height: int | None = None,
    sponsorblock: str | None = None,
    when: datetime | None = None,
) -> tuple[PlaylistSubscription, bool]:
    """Make the account a follower of the playlist's subscription and, if there was none, make
    it one: the settings are the ones given, and `video_ids` (what the playlist holds now, in its
    order) become the baseline: nothing that is there already is ever loaded by a poll. Returns
    (subscription, created); an existing subscription keeps its settings."""
    assert target in ("video", "music")
    title = (title or "").strip()[:300] or playlist_id
    owner_name = (owner_name or "").strip()[:300]
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM playlists WHERE playlist_id = ?", (playlist_id,)
        ).fetchone()
        if row is None:
            cursor = conn.execute(
                "INSERT INTO playlists (playlist_id, title, owner_name) VALUES (?, ?, ?)",
                (playlist_id, title, owner_name),
            )
            ref = cursor.lastrowid
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (ref,)).fetchone()
        created = not row["subscribed"]
        if created:
            taken = conn.execute("SELECT COUNT(*) FROM playlists WHERE subscribed = 1").fetchone()
            if taken[0] >= MAX_PLAYLIST_SUBSCRIPTIONS:
                raise TooManyPlaylistSubscriptions
            conn.execute(
                "UPDATE playlists SET subscribed = 1, enabled = 1, target = ?, max_height = ?, "
                "sponsorblock = ?, poll_minutes = NULL, poll_at = NULL, poll_errors = 0, "
                "last_checked = NULL, last_error = NULL, baseline_at = ?, title = ?, "
                "owner_name = ? WHERE id = ?",
                (target, max_height, sponsorblock, now_text(when), title, owner_name, row["id"]),
            )
            conn.execute("DELETE FROM playlist_videos WHERE playlist_ref = ?", (row["id"],))
            conn.executemany(
                "INSERT OR IGNORE INTO playlist_videos (playlist_ref, video_id, position, state) "
                "VALUES (?, ?, ?, 'baseline')",
                [(row["id"], video_id, index) for index, video_id in enumerate(video_ids)],
            )
        conn.execute(
            "INSERT OR IGNORE INTO playlist_followers (subscription_id, account_id) VALUES (?, ?)",
            (row["id"], account_id),
        )
        fresh = conn.execute("SELECT * FROM playlists WHERE id = ?", (row["id"],)).fetchone()
    return PlaylistSubscription.from_row(fresh), created


def _end(conn: sqlite3.Connection, ref_id: int) -> None:
    conn.execute("DELETE FROM playlist_followers WHERE subscription_id = ?", (ref_id,))
    conn.execute("DELETE FROM playlist_videos WHERE playlist_ref = ?", (ref_id,))
    # A finished or cancelled run of "Load whole playlist" goes with the subscription (a later
    # subscription must not show it); a run still going, started by hand in the popup, carries on.
    conn.execute(
        "DELETE FROM backcatalog_runs WHERE playlist_ref = ? AND status IN ('done', 'cancelled')",
        (ref_id,),
    )
    conn.execute(
        "UPDATE playlists SET subscribed = 0, last_checked = NULL, last_error = NULL, "
        "poll_errors = 0, baseline_at = NULL, jellyfin_dirty = 0 WHERE id = ?",
        (ref_id,),
    )


def unfollow(db: Database, ref_id: int, account_id: int) -> str:
    """Remove a follower: "ended" if nobody follows any more (the subscription ends, its memory
    goes, its files and its Jellyfin items stay), "kept" if others do, "none" if the account was
    not following."""
    with db.transaction() as conn:
        removed = conn.execute(
            "DELETE FROM playlist_followers WHERE subscription_id = ? AND account_id = ?",
            (ref_id, account_id),
        ).rowcount
        if not removed:
            return "none"
        left = conn.execute(
            "SELECT COUNT(*) FROM playlist_followers WHERE subscription_id = ?", (ref_id,)
        ).fetchone()[0]
        if left == 0:
            _end(conn, ref_id)
            return "ended"
        return "kept"


def end(db: Database, ref_id: int) -> bool:
    """End a subscription for everybody (an admin's remove). False if there was none."""
    with db.transaction() as conn:
        if not conn.execute(
            "SELECT 1 FROM playlists WHERE id = ? AND subscribed = 1", (ref_id,)
        ).fetchone():
            return False
        _end(conn, ref_id)
        return True


def end_without_followers(conn: sqlite3.Connection) -> None:
    """Called inside the transaction that deletes an account: a subscription nobody follows any
    more ends, like the channels, podcasts and programmes."""
    for row in conn.execute(
        "SELECT id FROM playlists WHERE subscribed = 1 "
        "AND id NOT IN (SELECT subscription_id FROM playlist_followers)"
    ).fetchall():
        _end(conn, row["id"])


def record_poll(
    db: Database, ref_id: int, error: str | None = None, when: datetime | None = None
) -> None:
    """Note that the playlist was just polled; an error is kept (and counted, which makes the next
    try wait longer), None clears it."""
    message = None if error is None else error[:MAX_ERROR_LENGTH]
    with db.transaction() as conn:
        conn.execute(
            "UPDATE playlists SET last_checked = ?, last_error = ?, "
            "poll_errors = CASE WHEN ? IS NULL THEN 0 ELSE poll_errors + 1 END WHERE id = ?",
            (now_text(when), message, message, ref_id),
        )


def set_title(db: Database, ref_id: int, title: str, owner_name: str) -> None:
    """The title YouTube names now (a playlist is renamed now and then)."""
    title = (title or "").strip()[:300]
    if not title:
        return
    with db.transaction() as conn:
        conn.execute(
            "UPDATE playlists SET title = ?, owner_name = COALESCE(NULLIF(?, ''), owner_name) "
            "WHERE id = ?",
            (title, (owner_name or "").strip()[:300], ref_id),
        )


# ------------------------------------------------------------------------------------ the memory


def videos(db: Database, ref_id: int) -> dict[str, SeenVideo]:
    rows = db.query(
        "SELECT video_id, state, absent, misses FROM playlist_videos WHERE playlist_ref = ?",
        (ref_id,),
    )
    return {r["video_id"]: SeenVideo(r["state"], bool(r["absent"]), r["misses"]) for r in rows}


def note_videos(db: Database, ref_id: int, rows: list[tuple[str, int, str, str]]) -> None:
    """Remember videos the poll has just judged: `(video_id, position, state, reason)`."""
    if not rows:
        return
    with db.transaction() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO playlist_videos "
            "(playlist_ref, video_id, position, state, reason) VALUES (?, ?, ?, ?, ?)",
            [(ref_id, *row) for row in rows],
        )


def settle_absence(db: Database, ref_id: int, listed: set[str], complete: bool) -> int:
    """After a look: a video that was in the playlist and is not in this COMPLETE listing gets a
    miss (`ABSENT_AFTER` in a row make it absent, and the Jellyfin step is asked to look once); one
    that is listed again loses its misses and its absence (also a reason to look). An incomplete
    listing decides nothing. Returns how many videos changed between present and absent."""
    if not complete:
        return 0
    changed = 0
    with db.transaction() as conn:
        for row in conn.execute(
            "SELECT video_id, absent, misses FROM playlist_videos WHERE playlist_ref = ?",
            (ref_id,),
        ).fetchall():
            if row["video_id"] in listed:
                if row["absent"] or row["misses"]:
                    conn.execute(
                        "UPDATE playlist_videos SET absent = 0, misses = 0 "
                        "WHERE playlist_ref = ? AND video_id = ?",
                        (ref_id, row["video_id"]),
                    )
                    changed += 1 if row["absent"] else 0
            elif not row["absent"]:
                misses = row["misses"] + 1
                absent = 1 if misses >= ABSENT_AFTER else 0
                conn.execute(
                    "UPDATE playlist_videos SET misses = ?, absent = ? "
                    "WHERE playlist_ref = ? AND video_id = ?",
                    (misses, absent, ref_id, row["video_id"]),
                )
                changed += absent
        if changed:
            conn.execute("UPDATE playlists SET jellyfin_dirty = 1 WHERE id = ?", (ref_id,))
    return changed


def absent_ids(db: Database, ref_id: int) -> set[str]:
    rows = db.query(
        "SELECT video_id FROM playlist_videos WHERE playlist_ref = ? AND absent = 1", (ref_id,)
    )
    return {row["video_id"] for row in rows}


def counts(db: Database, ref_id: int) -> dict[str, int]:
    rows = db.query(
        "SELECT state, absent, COUNT(*) AS n FROM playlist_videos WHERE playlist_ref = ? "
        "GROUP BY state, absent",
        (ref_id,),
    )
    result = {"known": 0, "queued": 0, "skipped": 0, "absent": 0}
    for row in rows:
        result["known"] += row["n"]
        if row["state"] in ("queued", "skipped"):
            result[row["state"]] += row["n"]
        if row["absent"]:
            result["absent"] += row["n"]
    return result


def dirty(db: Database) -> list[int]:
    """The subscriptions whose collection / playlist in Jellyfin has to be looked at once
    because videos left the playlist or came back."""
    rows = db.query(
        "SELECT id FROM playlists WHERE subscribed = 1 AND jellyfin_dirty = 1 ORDER BY id"
    )
    return [row["id"] for row in rows]


def clear_dirty(db: Database, ref_id: int) -> None:
    with db.transaction() as conn:
        conn.execute("UPDATE playlists SET jellyfin_dirty = 0 WHERE id = ?", (ref_id,))
