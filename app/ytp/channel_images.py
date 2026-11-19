"""A channel's avatar and banner as `folder.jpg` and `backdrop.jpg` in its folder (issue #148).

Jellyfin reads both as local images on its next scan: `folder.*` is the cover of the channel
folder, `backdrop.*` its background. The app writes them into `<Youtube>/<channel>/`; no Jellyfin
API call and no new right is involved.

**When.** `request()` is called when a video has been filed into a channel folder (a subscription
or a single video alike) and is one insert, so the download queue never waits for it. Every
existing channel folder gets one row too, once (`discover()`, which reads the channel id from the
`.info.json` next to the videos, never from the folder name). The work itself runs in `tick()`,
a scheduler job: ONE channel lookup per `LOOKUP_INTERVAL_SECONDS`, whatever is due.

**State** (`channel_images`, migration 0027): per folder `due_at`. A new row is due at once; a
success is due again after `REFRESH_DAYS` (30), a failed lookup or fetch after `RETRY_DAYS` (3),
never earlier and never in a loop. A channel without a banner (or avatar) is a success for that
image: there is nothing to retry.

**What is fetched.** One channel lookup (the one of #133) gives avatar and banner. The avatar is
taken from the stored #133 logo when a subscription has one, else fetched. Both go through the
`SafeFetcher` over `YTDLP_PROXY` that the logos use (public addresses only, size and time limits),
and only PNG, JPEG or WebP are kept, decided by the magic bytes. The browser fetches nothing.

**Writing** is safe: the folder must resolve inside the library; the file names are fixed
(`folder.<ext>`, `backdrop.<ext>`, the extension from the magic bytes), nothing from the channel
is used; a temporary file in the same folder is renamed over the target; the mode is the one of the
videos beside it; an old file with another extension is removed. An existing image, also a
hand-placed one, is overwritten. Only when a file really changed the library refresh is asked for.

Nothing here ever fails a download, a filing, a subscription or a poll: every step is caught and
logged once, without the address's query string.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import db as dbmod
from .channels import CHANNEL_ID, ChannelRef, ChannelResolver
from .clients.jellyfin import LibraryRefresher
from .db import Database
from .logos import IMAGE_EXTENSIONS, LogoService, safe_url, sniff_image
from .safefetch import FetchError, SafeFetcher
from .state_keys import CHANNEL_IMAGES_DISCOVERED
from .timeutil import now_text

logger = logging.getLogger(__name__)

# One channel lookup per minute: the scheduler runs `tick` at this interval and a tick works on
# at most one folder, so the first pass over many existing folders is slow on purpose (#148).
LOOKUP_INTERVAL_SECONDS = 60
REFRESH_DAYS = 30  # after a success
RETRY_DAYS = 3  # after a failed lookup or fetch (a bot check, the network)
MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_BANNER_BYTES = 4 * 1024 * 1024
MAX_INFO_BYTES = 5 * 1024 * 1024  # an `.info.json` larger than this is not read
COVER_STEM = "folder"
BACKDROP_STEM = "backdrop"
FALLBACK_MODE = 0o664


@dataclass(frozen=True)
class Row:
    folder: str
    channel_id: str
    due_at: str


def image_files(folder: Path, stem: str) -> list[Path]:
    """The existing `<stem>.png|jpg|webp` files of a folder."""
    return [
        path
        for path in (folder / f"{stem}{extension}" for extension in IMAGE_EXTENSIONS)
        if path.is_file() or path.is_symlink()
    ]


def _file_mode(folder: Path) -> int:
    """The permission bits of a file beside the new image (the videos), so Jellyfin, which reads
    through the "other" bits, can read it too; a safe default when the folder holds nothing else."""
    try:
        for path in sorted(folder.iterdir()):
            if (
                path.is_file()
                and not path.name.startswith(".")
                and path.stem
                not in (
                    COVER_STEM,
                    BACKDROP_STEM,
                )
            ):
                return stat.S_IMODE(path.stat().st_mode) & 0o666
    except OSError:
        pass
    return FALLBACK_MODE


def write_image(folder: Path, stem: str, data: bytes) -> bool:
    """Make `<stem>.<ext>` in `folder` hold `data`; True when a file was written or removed.

    The extension comes from the magic bytes (ValueError for anything but PNG, JPEG, WebP).
    The new file is written under a temporary name in the same folder and renamed over the
    target, so a reader never sees half a picture. A file with another extension is removed. The
    existing file is left alone (False) when it already holds exactly these bytes."""
    detected = sniff_image(data)
    if detected is None:
        raise ValueError("not a PNG, JPEG or WebP picture")
    extension = detected[1]
    target = folder / f"{stem}{extension}"
    changed = False
    same = False
    try:
        same = target.is_file() and not target.is_symlink() and target.read_bytes() == data
    except OSError:
        same = False
    if not same:
        handle, temporary_name = tempfile.mkstemp(dir=folder, prefix=f".{stem}.", suffix=".tmp")
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            os.chmod(temporary, _file_mode(folder))
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        changed = True
    for other in image_files(folder, stem):
        if other.name != target.name:
            other.unlink(missing_ok=True)
            changed = True
    return changed


class ChannelImageService:
    """Keeps `folder.*` and `backdrop.*` in the channel folders of the YouTube library.

    `logos` supplies the SafeFetcher over `YTDLP_PROXY` (None with a socks5 proxy: then nothing
    is looked up, as for the logos of #133) and the stored avatars. `resolver` is the channel
    lookup. The collaborators are plain attributes so a test can replace them."""

    def __init__(
        self,
        db: Database,
        library: Path,
        library_name: str,
        *,
        logos: LogoService | None,
        resolver: ChannelResolver | None,
        refresher: LibraryRefresher | None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.db = db
        self.library = library
        self.library_name = library_name
        self.logos = logos
        self.resolver = resolver
        self.refresher = refresher
        self._now = now

    # -- what asks for work ----------------------------------------------------------------------

    def request(self, folder: str, channel_id: str) -> None:
        """A video was filed into `folder`: make sure the folder has a row. A new row is due at
        once; an existing one is left alone, the 30 and 3 day rules decide. One insert; never
        raises."""
        try:
            if not CHANNEL_ID.fullmatch(channel_id or "") or not _plain_name(folder):
                return
            self._insert(folder, channel_id)
        except Exception:
            logger.warning("channel images not requested", exc_info=True, extra={"folder": folder})

    def _insert(self, folder: str, channel_id: str) -> bool:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO channel_images (folder, channel_id, due_at) "
                "VALUES (?, ?, ?)",
                (folder, channel_id, now_text(self._now())),
            )
            return cursor.rowcount > 0

    def discover(self) -> int:
        """Once ever: a row for every existing channel folder whose `.info.json` names the
        channel. A folder without a readable one is skipped (and counted in one log line), the
        channel is never guessed from the folder name. Returns the number of rows added."""
        if dbmod.get_state(self.db, CHANNEL_IMAGES_DISCOVERED):
            return 0
        added = skipped = 0
        try:
            folders = sorted(path for path in self.library.iterdir() if path.is_dir())
        except OSError:
            logger.warning("channel folders could not be listed", exc_info=True)
            return 0  # not marked done: the next tick tries again
        for folder in folders:
            channel_id = _channel_id_of(folder)
            if channel_id is None:
                skipped += 1
                continue
            if self._insert(folder.name, channel_id):
                added += 1
        dbmod.set_state(self.db, CHANNEL_IMAGES_DISCOVERED, now_text(self._now()))
        logger.info(
            "channel folders found for their images",
            extra={"added": added, "skipped_without_info": skipped},
        )
        return added

    # -- the scheduler job ---------------------------------------------------------------------

    def tick(self) -> bool:
        """Work on the one folder that is due, if any. True when a channel was looked at."""
        if self.logos is None or self.logos.channel_fetcher is None or self.resolver is None:
            return False  # no HTTP egress for it (a socks5 proxy): nothing could be fetched
        self.discover()
        row = self._next_due()
        if row is None:
            return False
        folder = self._folder_path(row.folder)
        if folder is None:
            self._delete(row.folder)  # gone, or not inside the library any more
            return False
        try:
            outcome, changed = self._run(row, folder)
        except Exception:  # a bug here must never reach the scheduler's other jobs
            logger.warning("channel images crashed", exc_info=True, extra={"folder": row.folder})
            outcome, changed = "failed", False
        self._finish(row, outcome, changed)
        if changed and self.refresher is not None:
            self.refresher.request_refresh(self.library_name)
        return True

    def _next_due(self) -> Row | None:
        rows = self.db.query(
            "SELECT folder, channel_id, due_at FROM channel_images WHERE due_at <= ? "
            "ORDER BY due_at, folder LIMIT 1",
            (now_text(self._now()),),
        )
        if not rows:
            return None
        return Row(rows[0]["folder"], rows[0]["channel_id"], rows[0]["due_at"])

    def _delete(self, folder: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM channel_images WHERE folder = ?", (folder,))

    def _finish(self, row: Row, outcome: str, changed: bool) -> None:
        now = self._now()
        days = RETRY_DAYS if outcome == "failed" else REFRESH_DAYS
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE channel_images SET due_at = ?, last_attempt_at = ?, last_result = ?, "
                "last_written_at = CASE WHEN ? THEN ? ELSE last_written_at END "
                "WHERE folder = ?",
                (
                    now_text(now + timedelta(days=days)),
                    now_text(now),
                    outcome,
                    1 if changed else 0,
                    now_text(now),
                    row.folder,
                ),
            )

    # -- one channel ---------------------------------------------------------------------------

    def _folder_path(self, name: str) -> Path | None:
        """The channel folder inside the library, or None when it is missing, not a real folder
        or would resolve outside the library."""
        if not _plain_name(name):
            return None
        folder = self.library / name
        try:
            if folder.is_symlink() or not folder.is_dir():
                return None
            if not folder.resolve().is_relative_to(self.library.resolve()):
                return None
        except OSError:
            return None
        return folder

    def _run(self, row: Row, folder: Path) -> tuple[str, bool]:
        """Look the channel up, fetch what it has and write it. ("ok" | "failed", changed)."""
        assert self.resolver is not None
        extra = {"folder": row.folder, "channel_id": row.channel_id}
        try:
            channel = self.resolver.resolve_blocking(ChannelRef("id", row.channel_id))
        except Exception as error:  # ProbeError (a bot check, a timeout) and a bug alike
            logger.info(
                "channel images not fetched: lookup failed",
                extra={**extra, "kind": getattr(error, "kind", type(error).__name__)},
            )
            return "failed", False
        failed = False
        changed = False
        avatar = self._stored_avatar(row.channel_id)
        steps = [
            (COVER_STEM, avatar, channel.avatar_url, MAX_AVATAR_BYTES),
            (BACKDROP_STEM, None, channel.banner_url, MAX_BANNER_BYTES),
        ]
        for stem, stored, url, limit in steps:
            data = stored if stored is not None else self._fetch(url, limit, extra)
            if data is None:
                # No address at all is a channel without that picture (nothing to retry);
                # an address that gave nothing is a failure.
                failed = failed or (stored is None and url is not None)
                continue
            try:
                changed = write_image(folder, stem, data) or changed
            except ValueError:
                logger.info(
                    "channel image refused (not PNG, JPEG or WebP)", extra={**extra, "image": stem}
                )
                failed = True
            except OSError:
                logger.warning(
                    "channel image not written", exc_info=True, extra={**extra, "image": stem}
                )
                failed = True
        return ("failed" if failed else "ok"), changed

    def _stored_avatar(self, channel_id: str) -> bytes | None:
        """The #133 logo of a subscription of this channel: reused, not fetched a second time."""
        if self.logos is None:
            return None
        try:
            rows = self.db.query(
                "SELECT id FROM subscriptions WHERE channel_id = ? ORDER BY id", (channel_id,)
            )
            for found in rows:
                stored = self.logos.read("channel", found["id"])
                if stored is not None and len(stored[0]) <= MAX_AVATAR_BYTES:
                    return stored[0]
        except Exception:
            logger.info("stored channel logo not usable", exc_info=True)
        return None

    def _fetch(self, url: str | None, limit: int, extra: dict[str, str]) -> bytes | None:
        if not url:
            return None
        fetcher: SafeFetcher | None = self.logos.channel_fetcher if self.logos else None
        if fetcher is None:
            return None
        try:
            return fetcher.fetch_bytes(url, kind="image", max_bytes=limit).body
        except FetchError as error:
            logger.info(
                "channel image not fetched",
                extra={**extra, "url": safe_url(url), "kind": error.kind},
            )
        except Exception:
            logger.warning(
                "channel image fetch crashed",
                exc_info=True,
                extra={**extra, "url": safe_url(url)},
            )
        return None


def _plain_name(name: str) -> bool:
    """A single folder name: no separator, no dot-name, nothing that climbs out."""
    return (
        bool(name)
        and name not in {".", ".."}
        and "/" not in name
        and "\\" not in name
        and "\0" not in name
    )


def _channel_id_of(folder: Path) -> str | None:
    """The channel id in the first readable `.info.json` of a folder (the videos filed by this
    app have one), or None."""
    try:
        names = sorted(path for path in folder.iterdir() if path.name.endswith(".info.json"))
    except OSError:
        return None
    for path in names:
        try:
            if not path.is_file() or path.stat().st_size > MAX_INFO_BYTES:
                continue
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        value = info.get("channel_id") if isinstance(info, dict) else None
        if isinstance(value, str) and CHANNEL_ID.fullmatch(value):
            return value
    return None
