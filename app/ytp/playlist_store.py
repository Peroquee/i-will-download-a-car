"""The `playlists` table (issue #156): one row per YouTube playlist id the system knows.

A row is made when something refers to a playlist: today a paced download of a big playlist
(`playlist_runs.py`); the subscription and the Jellyfin collection of later parts hang on the same
row. The playlist id is what YouTube calls it and is checked by `playlists.validate_playlist_id`
before it gets here; every value goes in as a query parameter.
"""

from __future__ import annotations

from dataclasses import dataclass

from .db import Database

MAX_TITLE = 300


@dataclass(frozen=True)
class Playlist:
    id: int
    playlist_id: str
    title: str
    owner_name: str
    created_at: str
    # the Jellyfin items of this playlist (#156): the collection of its videos, the shared playlist
    # of its music; None until the first one was made
    jellyfin_collection: str | None = None
    jellyfin_playlist: str | None = None


def _from_row(row) -> Playlist:
    return Playlist(
        id=row["id"],
        playlist_id=row["playlist_id"],
        title=row["title"],
        owner_name=row["owner_name"],
        created_at=row["created_at"],
        jellyfin_collection=row["jellyfin_collection"],
        jellyfin_playlist=row["jellyfin_playlist"],
    )


def remember(db: Database, playlist_id: str, title: str, owner_name: str = "") -> Playlist:
    """The row of a playlist, made if it is new; a known one gets the title and owner YouTube
    names now (a playlist is renamed now and then). An empty title keeps the old one, or the id
    for a new row, so the row is never nameless."""
    title = title.strip()[:MAX_TITLE]
    owner_name = owner_name.strip()[:MAX_TITLE]
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM playlists WHERE playlist_id = ?", (playlist_id,)
        ).fetchone()
        if row is None:
            cursor = conn.execute(
                "INSERT INTO playlists (playlist_id, title, owner_name) VALUES (?, ?, ?)",
                (playlist_id, title or playlist_id, owner_name),
            )
            row = conn.execute(
                "SELECT * FROM playlists WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        elif (title and title != row["title"]) or (owner_name and owner_name != row["owner_name"]):
            conn.execute(
                "UPDATE playlists SET title = ?, owner_name = ? WHERE id = ?",
                (title or row["title"], owner_name or row["owner_name"], row["id"]),
            )
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (row["id"],)).fetchone()
    return _from_row(row)


def get(db: Database, ref_id: int) -> Playlist | None:
    rows = db.query("SELECT * FROM playlists WHERE id = ?", (ref_id,))
    return _from_row(rows[0]) if rows else None


def find(db: Database, playlist_id: str) -> Playlist | None:
    rows = db.query("SELECT * FROM playlists WHERE playlist_id = ?", (playlist_id,))
    return _from_row(rows[0]) if rows else None


def set_jellyfin(
    db: Database, ref_id: int, *, collection: str | None = None, playlist: str | None = None
) -> None:
    """Remember the Jellyfin item that holds this playlist's videos and/or music."""
    with db.transaction() as conn:
        if collection is not None:
            conn.execute(
                "UPDATE playlists SET jellyfin_collection = ? WHERE id = ?", (collection, ref_id)
            )
        if playlist is not None:
            conn.execute(
                "UPDATE playlists SET jellyfin_playlist = ? WHERE id = ?", (playlist, ref_id)
            )
