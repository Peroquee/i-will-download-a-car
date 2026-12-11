"""A YouTube playlist in Jellyfin: a collection of its videos and a shared playlist of its music
(issue #156). No plugin: the plain API of Jellyfin 10.9 and later (`ytp.clients.jellyfin`).

The order of the steps is the owner's:

1. **File.** The download puts the file where it always goes (videos by channel, music per
   artist and album) and notes it in `playlist_files` (`youtube_jobs`).
2. **Refresh.** The existing, debounced `POST /Library/Refresh` every finished download asks for.
3. **Find the item ids by path.** The files are matched to Jellyfin's items by their path in
   the library (`/media/jellyfin/<library folder>/<relative path>`; the app sees the same folder as
   `/data/<library folder>`, so only the part below the library folder is compared).
4. **Create or update.** A BoxSet (collection) named after the playlist holds the videos; a
   playlist named after it, in the playlist's order and **shared with every user**, holds the music.

An item Jellyfin has not scanned yet is simply not found: its file stays pending and is looked for
again at the next run (`tick`, a scheduled job); after `playlist_files.GIVE_UP_DAYS` it is left
alone. The step is **idempotent**: the Jellyfin item id of a playlist's collection / playlist is
stored (`playlists.jellyfin_*`) and checked before use, only what is missing is added, and the same
playlist id updates and never duplicates. A collection or playlist that was deleted in Jellyfin is
made again. Nothing here ever deletes a file or an item.

Everything **fails soft**: a Jellyfin that is down, refuses the key or answers oddly is logged and
tried again at the next run; a download never depends on it.

**Who owns the playlist.** A Jellyfin playlist belongs to a user and an API key is none:
`JELLYFIN_PLAYLIST_USER` names one, else the first administrator. Whoever it is, the playlist is
made with `IsPublic`, so every user sees it.
"""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass

from . import playlist_files, playlist_store, playlist_subs
from .clients.jellyfin import (
    JellyfinAuthError,
    JellyfinClient,
    JellyfinError,
    JellyfinRequestError,
)
from .db import Database
from .playlist_files import PlaylistFile
from .playlist_store import Playlist
from .targets import LIBRARY_KEYS
from .youtube_jobs import is_spotify_playlist_key

logger = logging.getLogger(__name__)

TICK_SECONDS = 60  # how often the scheduler looks for files Jellyfin has not been told about
AFTER_THE_END = 10**9  # a video the listing no longer has goes behind the others


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


@dataclass
class _Found:
    file: PlaylistFile
    item_id: str


class PlaylistSync:
    """`tick()`: tell Jellyfin about the files of every playlist that has some it has not been told
    about. Never raises."""

    def __init__(
        self,
        db: Database,
        client: JellyfinClient | None,
        runs,
        library_dirs: dict[str, str],
        *,
        user_name: str = "",
    ):
        self.db = db
        self.client = client
        self._runs = runs  # `order(playlist_id)`: the playlist's order, or None
        self._library_dirs = library_dirs  # "youtube" / "music" -> the library's folder name
        self._user_name = user_name.strip()
        self._user_id: str | None = None
        # per tick: target -> (Jellyfin's folder of the library, {path: item id}); None = no library
        self._paths: dict[str, tuple[str, dict[str, str]] | None] = {}

    @property
    def enabled(self) -> bool:
        return self.client is not None

    # ------------------------------------------------------------------ the scheduled part

    def tick(self) -> int:
        """One pass over the playlists with pending files. Returns how many files were added to a
        collection or playlist."""
        client = self.client
        if client is None:
            return 0
        self._paths = {}
        added = 0
        looks = set(playlist_subs.dirty(self.db))  # videos left or came back (#156 D)
        for ref in sorted(set(playlist_files.pending_playlists(self.db)) | looks):
            try:
                added += self._sync(client, ref, ref in looks)
            except JellyfinAuthError as exc:
                # a revoked key does not fix itself in a minute: say so and stop this pass
                logger.error("jellyfin: playlists not updated", extra={"error": str(exc)})
                break
            except JellyfinError as exc:
                self._user_id = None
                logger.warning(
                    "jellyfin: playlist not updated, will retry",
                    extra={"playlist_ref": ref, "error": str(exc)},
                )
            except Exception:  # one playlist must not stop the others
                logger.exception("jellyfin: playlist sync failed", extra={"playlist_ref": ref})
        return added

    # ------------------------------------------------------------------ one playlist

    def _sync(self, client: JellyfinClient, ref: int, look: bool = False) -> int:
        """One playlist: add what is pending and, when videos left the playlist (or came back),
        take them out of the collection / playlist (never off the disk, never out of Jellyfin)."""
        playlist = playlist_store.get(self.db, ref)
        if playlist is None:
            return 0
        absent = playlist_subs.absent_ids(self.db, ref)
        added = 0
        for target in ("video", "music"):
            files = playlist_files.of_playlist(self.db, ref, target)
            if not (look or any(f.synced_at is None for f in files)):
                continue
            found = self._find(client, target, files)
            if not found:
                continue  # nothing of it scanned yet: the next run looks again
            present = self._in_order(
                playlist, [item for item in found if item.file.video_id not in absent]
            )
            gone = [item for item in found if item.file.video_id in absent]
            if target == "video":
                self._collection(client, playlist, present, gone)
            else:
                self._playlist(client, playlist, present, gone)
            playlist_files.mark_synced(self.db, ref, [item.file for item in found])
            added += sum(1 for item in present if item.file.synced_at is None)
        if look:
            playlist_subs.clear_dirty(self.db, ref)
        return added

    def _find(self, client: JellyfinClient, target: str, files: list[PlaylistFile]) -> list[_Found]:
        """The files Jellyfin has scanned, with their item ids."""
        library = self._library(client, target)
        if library is None:
            return []
        root, lookup = library
        found = []
        for file in files:
            item_id = lookup.get(_nfc(f"{root}/{file.relpath}"))
            if item_id is not None:
                found.append(_Found(file, item_id))
        return found

    def _library(self, client: JellyfinClient, target: str) -> tuple[str, dict[str, str]] | None:
        """(Jellyfin's folder of this kind's library, `{path: item id}` of its items), asked
        once per run; None when Jellyfin has no such library."""
        if target in self._paths:
            return self._paths[target]
        folder = _nfc(self._library_dirs.get(LIBRARY_KEYS[target], ""))
        library = None
        for location, library_id in client.library_roots().items():
            if folder and _nfc(location).rsplit("/", 1)[-1] == folder:
                items = client.items_under(library_id)
                library = (_nfc(location), {_nfc(path): item for path, item in items.items()})
                break
        else:
            logger.warning("jellyfin: no library for a playlist", extra={"folder": folder})
        self._paths[target] = library
        return library

    def _in_order(self, playlist: Playlist, found: list[_Found]) -> list[_Found]:
        """The playlist's own order where it is known: YouTube's listing, or a Spotify playlist's
        track positions (#162); else the order they were filed."""
        if is_spotify_playlist_key(playlist.playlist_id):
            return sorted(
                found,
                key=lambda item: (
                    item.file.position if item.file.position is not None else AFTER_THE_END,
                    item.file.job_id,
                ),
            )
        order = self._runs.order(playlist.playlist_id) if self._runs is not None else None
        if not order:
            return sorted(found, key=lambda item: item.file.job_id)
        return sorted(
            found,
            key=lambda item: (order.get(item.file.video_id, AFTER_THE_END), item.file.job_id),
        )

    # ------------------------------------------------------------------ the videos: a collection

    def _collection(
        self, client: JellyfinClient, playlist: Playlist, found: list[_Found], gone: list[_Found]
    ) -> None:
        ids = [item.item_id for item in found]
        collection = playlist.jellyfin_collection
        if collection and not client.item_exists(collection):
            collection = None  # deleted in Jellyfin: made again
        if collection is None:
            if not ids:
                return  # nothing to hold
            collection = client.create_collection(playlist.title, ids)
            playlist_store.set_jellyfin(self.db, playlist.id, collection=collection)
            logger.info("jellyfin: collection made", extra={"playlist_ref": playlist.id})
            return
        have = set(client.collection_members(collection))
        client.add_to_collection(collection, [i for i in ids if i not in have])
        client.remove_from_collection(
            collection, [item.item_id for item in gone if item.item_id in have]
        )

    # ------------------------------------------------------------------ the music: a playlist

    def _owner(self, client: JellyfinClient) -> str:
        """The Jellyfin user that owns the playlists: the one named in `JELLYFIN_PLAYLIST_USER`,
        else the first administrator."""
        if self._user_id is not None:
            return self._user_id
        users = [user for user in client.users() if not user.disabled]
        if self._user_name:
            wanted = [u for u in users if u.name.casefold() == self._user_name.casefold()]
        else:
            wanted = [u for u in users if u.administrator]
        if not wanted:
            raise JellyfinRequestError(
                f"no Jellyfin user {self._user_name!r}"
                if self._user_name
                else "no Jellyfin administrator to own the playlist"
            )
        self._user_id = wanted[0].id
        return self._user_id

    def _playlist(
        self, client: JellyfinClient, playlist: Playlist, found: list[_Found], gone: list[_Found]
    ) -> None:
        user = self._owner(client)
        ids = [item.item_id for item in found]
        shared = playlist.jellyfin_playlist
        if shared and not client.item_exists(shared):
            shared = None  # deleted in Jellyfin: made again
        if shared is None:
            if not ids:
                return  # nothing to hold
            shared = client.create_playlist(playlist.title, ids, user)
            playlist_store.set_jellyfin(self.db, playlist.id, playlist=shared)
            logger.info("jellyfin: playlist made", extra={"playlist_ref": playlist.id})
        else:
            try:
                client.set_playlist_public(shared)
            except JellyfinRequestError as exc:  # an older Jellyfin: it stays as it is
                logger.warning("jellyfin: playlist not shared", extra={"error": str(exc)})
            entries = client.playlist_items(shared, user)
            have = {item for item, _ in entries}
            client.add_to_playlist(shared, [i for i in ids if i not in have], user)
            leaving = {item.item_id for item in gone}
            client.remove_from_playlist(
                shared, [entry for item, entry in entries if item in leaving and entry]
            )
        self._order(client, shared, user, ids)

    @staticmethod
    def _order(client: JellyfinClient, playlist_id: str, user: str, want: list[str]) -> None:
        """The app's tracks first and in the playlist's order, moving only what is out of place."""
        items = client.playlist_items(playlist_id, user)
        for index, item_id in enumerate(want):
            if index < len(items) and items[index][0] == item_id:
                continue
            position = next((i for i, (known, _) in enumerate(items) if known == item_id), None)
            if position is None or not items[position][1]:
                continue
            client.move_in_playlist(playlist_id, items[position][1], index)
            items.insert(index, items.pop(position))
