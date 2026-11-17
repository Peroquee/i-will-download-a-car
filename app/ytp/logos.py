"""Stored logos of channel and podcast subscriptions (issue #133).

A subscription shows its channel avatar or podcast cover as a circle. The browser never loads
that picture from YouTube or the podcast host: the app fetches it once, stores the bytes under
`/config/logos/` and serves them from its own routes (`/api/subscriptions/{id}/logo`,
`/api/podcasts/{id}/logo`).

The bytes are untrusted, so they are treated like every other download:

* fetched through `SafeFetcher` (public addresses only, no redirect out of the checked path,
  size and time limits) and over the same egress as the feed or the channel request: a podcast
  logo through `PODCAST_PROXY`, a channel logo through `YTDLP_PROXY`;
* only PNG, JPEG or WebP are kept, decided by the magic bytes, never by the server's
  `Content-Type`; at most 2 MiB;
* the file is named after the subscription id and a fixed extension
  (`channel-12.png`, `podcast-7.jpg`), never after anything the feed says.

A logo is fetched when a subscription is created (if the lookup already gave an address) and on
a poll when there is none yet. Once stored, it is refreshed at most once every 30 days
(`logo_fetched_at`). A failed or empty attempt is recorded too and retried after `RETRY_HOURS`,
so a broken picture never costs one lookup per poll. A failure is logged at INFO without the
address's query string and never fails the subscription or the poll: the row simply shows its
fallback circle.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import podcast_subscriptions, subscriptions
from .channels import ChannelRef, ChannelResolver
from .db import Database
from .safefetch import FetchError, SafeFetcher, is_jpeg, is_png, is_webp
from .timeutil import parse_time_or_none

logger = logging.getLogger(__name__)

MAX_LOGO_BYTES = 2 * 1024 * 1024
REFRESH_DAYS = 30
# A subscription without a logo is looked at again after this; a failed attempt must not turn
# into one full channel lookup per poll, forever (#133 review).
RETRY_HOURS = 6
# A subscribe request waits for its logo, but not on a host that trickles: the body read gets
# this deadline instead of SafeFetcher's 60 s default (#133 review).
SUBSCRIBE_DEADLINE_SECONDS = 10.0
IMAGE_EXTENSIONS = (".png", ".jpg", ".webp")
CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}
KINDS = frozenset({"channel", "podcast"})
_FILE_NAME = re.compile(r"(channel|podcast)-(\d+)\.(png|jpg|webp)")


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """(content type, extension) of a PNG, JPEG or WebP file, decided by its first bytes; None
    for anything else (an SVG, an HTML page, a GIF, ...)."""
    if is_png(data[:8]):
        return "image/png", ".png"
    if is_jpeg(data[:3]):
        return "image/jpeg", ".jpg"
    if is_webp(data[:12]):
        return "image/webp", ".webp"
    return None


def safe_url(url: str) -> str:
    """An address for the log: no query string (it can carry a token), no login."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"


def _prefix(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown subscription kind {kind!r}")
    return kind


def logo_path(directory: Path, kind: str, subscription_id: int) -> Path | None:
    """The stored file of a subscription, or None when it has none. The name is built here from
    the kind, the id and a fixed extension; nothing from a feed is ever used."""
    prefix = _prefix(kind)
    number = int(subscription_id)
    for extension in IMAGE_EXTENSIONS:
        path = directory / f"{prefix}-{number}{extension}"
        if path.is_file():
            return path
    return None


def save(directory: Path, kind: str, subscription_id: int, data: bytes) -> Path | None:
    """Keep `data` as the subscription's logo and return its path; None when it is not a PNG,
    JPEG or WebP or larger than `MAX_LOGO_BYTES`. Written atomically, so a serving request never
    sees half a picture; an older file with another extension is removed."""
    prefix = _prefix(kind)
    number = int(subscription_id)
    if len(data) > MAX_LOGO_BYTES:
        return None
    detected = sniff_image(data)
    if detected is None:
        return None
    _content_type, extension = detected
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{prefix}-{number}{extension}"
    # A unique name per write: two threads storing the same subscription must not share (and
    # delete) each other's temporary file (#133 review).
    handle, temporary_name = tempfile.mkstemp(
        dir=directory, prefix=f".{target.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    for other in IMAGE_EXTENSIONS:
        if other != extension:
            (directory / f"{prefix}-{number}{other}").unlink(missing_ok=True)
    return target


def remove(directory: Path, kind: str, subscription_id: int) -> bool:
    """Delete every stored file of the subscription. True when there was one."""
    prefix = _prefix(kind)
    number = int(subscription_id)
    removed = False
    for extension in IMAGE_EXTENSIONS:
        path = directory / f"{prefix}-{number}{extension}"
        if path.is_file() or path.is_symlink():
            path.unlink(missing_ok=True)
            removed = True
    return removed


class LogoService:
    """Fetches, stores and serves the logos of subscriptions.

    `channel_fetcher` goes through `YTDLP_PROXY` (the same way as the channel lookup), the
    `podcast_fetcher` through `PODCAST_PROXY` (the same way as the feed). `resolver` is the
    channel lookup the poller already uses; it reads the avatar from the channel info. The two
    fetchers and the resolver are plain attributes so a test can replace them.
    """

    def __init__(
        self,
        db: Database | None,
        directory: Path,
        *,
        channel_fetcher: SafeFetcher | None = None,
        podcast_fetcher: SafeFetcher | None = None,
        resolver: ChannelResolver | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.db = db
        self.directory = directory
        self.channel_fetcher = channel_fetcher
        self.podcast_fetcher = podcast_fetcher
        self.resolver = resolver
        self._now = now

    # -- what the API and the page ask -------------------------------------------------------

    def has(self, kind: str, subscription_id: int) -> bool:
        try:
            return logo_path(self.directory, kind, subscription_id) is not None
        except (OSError, ValueError):
            return False

    def read(self, kind: str, subscription_id: int) -> tuple[bytes, str] | None:
        """The stored picture and its content type (from the extension chosen when it was
        stored), or None. Never raises for a file that vanished under a running request."""
        try:
            path = logo_path(self.directory, kind, subscription_id)
            if path is None:
                return None
            return path.read_bytes(), CONTENT_TYPES[path.suffix]
        except (OSError, ValueError):
            return None

    def clear(self, kind: str, subscription_id: int) -> None:
        """Forget a subscription's logo (it was removed). Never raises."""
        try:
            remove(self.directory, kind, subscription_id)
        except (OSError, ValueError):
            logger.warning(
                "subscription logo could not be removed",
                extra={"subscription": f"{kind}:{subscription_id}"},
            )

    def prune_orphans(self) -> int:
        """Delete files whose subscription no longer exists (an account deletion or a crash can
        end a subscription without the API route that removes the logo)."""
        if self.db is None or not self.directory.is_dir():
            return 0
        removed = 0
        try:
            entries = list(self.directory.iterdir())
        except OSError:
            return 0
        for path in entries:
            match = _FILE_NAME.fullmatch(path.name)
            if match is None or not path.is_file():
                continue
            kind, number = match.group(1), int(match.group(2))
            try:
                row = (
                    subscriptions.get(self.db, number)
                    if kind == "channel"
                    else podcast_subscriptions.get(self.db, number)
                )
            except Exception:
                # The account deletion that asked for this sweep has already committed; a
                # database hiccup must not turn it into a 500 (#133 review).
                logger.warning(
                    "orphaned subscription logo not checked",
                    exc_info=True,
                    extra={"file": path.name},
                )
                continue
            if row is None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning(
                        "orphaned subscription logo not removed", extra={"file": path.name}
                    )
                    continue
                removed += 1
        if removed:
            logger.info("orphaned subscription logos removed", extra={"count": removed})
        return removed

    # -- fetching ------------------------------------------------------------------------------

    def store(
        self,
        kind: str,
        subscription_id: int,
        url: str | None,
        *,
        deadline_seconds: float | None = None,
    ) -> bool:
        """Fetch `url`, check and keep it as the subscription's logo. False when there is no
        address, no fetcher, or the answer is unusable. Never raises.

        `deadline_seconds` bounds the body read for the subscribe request, which waits for the
        picture; a poll uses the fetcher's own, longer limit. A failed attempt is recorded, so
        the next one waits `RETRY_HOURS` instead of running on every poll."""
        if not url:
            return False
        fetcher = self.channel_fetcher if kind == "channel" else self.podcast_fetcher
        if fetcher is None:
            logger.info(
                "subscription logo not fetched: no fetcher for this kind",
                extra={"subscription": f"{kind}:{subscription_id}", "url": safe_url(url)},
            )
            return False
        extra = {"subscription": f"{kind}:{subscription_id}", "url": safe_url(url)}
        try:
            if deadline_seconds is None:
                fetched = fetcher.fetch_bytes(url, kind="image", max_bytes=MAX_LOGO_BYTES)
            else:
                fetched = fetcher.fetch_bytes(
                    url,
                    kind="image",
                    max_bytes=MAX_LOGO_BYTES,
                    deadline_seconds=deadline_seconds,
                )
        except FetchError as error:
            self._mark(kind, subscription_id)
            logger.info(
                "subscription logo not fetched",
                extra={**extra, "kind": error.kind},
            )
            return False
        except Exception:
            self._mark(kind, subscription_id)
            logger.warning(
                "subscription logo fetch crashed",
                exc_info=True,
                extra=extra,
            )
            return False
        try:
            stored = save(self.directory, kind, subscription_id, fetched.body)
        except OSError:
            self._mark(kind, subscription_id)
            # The config folder is full or read-only: the subscription still works, without a
            # logo. Never let a picture problem look like a failed subscription.
            logger.warning(
                "subscription logo not written",
                exc_info=True,
                extra=extra,
            )
            return False
        if stored is None:
            self._mark(kind, subscription_id)
            logger.info(
                "subscription logo refused (not a PNG, JPEG or WebP, or too large)",
                extra=extra,
            )
            return False
        self._mark(kind, subscription_id)
        logger.info(
            "subscription logo stored",
            extra={
                **extra,
                "bytes": len(fetched.body),
                "type": CONTENT_TYPES[stored.suffix],
            },
        )
        return True

    def refresh_channel(self, sub: subscriptions.Subscription) -> bool:
        """On a poll: look up the channel's avatar when the subscription has no logo yet or the
        stored one is older than `REFRESH_DAYS`."""
        if self.channel_fetcher is None:
            # A socks5 yt-dlp proxy cannot be used by SafeFetcher; do not run a lookup whose
            # picture could never be fetched (#133 review).
            return False
        if not self._due("channel", sub.id, sub.logo_fetched_at) or self.resolver is None:
            return False
        try:
            channel = self.resolver.resolve_blocking(ChannelRef("id", sub.channel_id))
        except Exception as error:  # ProbeError and a bug alike: a logo is never important
            logger.info(
                "channel logo lookup failed",
                extra={
                    "subscription_id": sub.id,
                    "kind": getattr(error, "kind", type(error).__name__),
                },
            )
            return False
        if not channel.avatar_url:
            # The channel info has no usable avatar: do not look it up again on every poll.
            self._mark("channel", sub.id)
            return False
        return self.store("channel", sub.id, channel.avatar_url)

    def refresh_podcast(
        self, sub: podcast_subscriptions.PodcastSubscription, image_url: str | None
    ) -> bool:
        """On a poll: fetch the feed's image when the podcast has no logo yet or the stored one
        is older than `REFRESH_DAYS`."""
        if not self._due("podcast", sub.id, sub.logo_fetched_at):
            return False
        return self.store("podcast", sub.id, image_url)

    def _due(self, kind: str, subscription_id: int, fetched_at: str | None) -> bool:
        """With a logo: refresh it only when the stored one is at least 30 days old. Without
        one: try again after `RETRY_HOURS` (the very first poll has no timestamp and is due)."""
        parsed = parse_time_or_none(fetched_at)
        if not self.has(kind, subscription_id):
            if parsed is None:
                return True
            return self._now() - parsed >= timedelta(hours=RETRY_HOURS)
        if parsed is None:
            return True
        return self._now() - parsed >= timedelta(days=REFRESH_DAYS)

    def _mark(self, kind: str, subscription_id: int) -> None:
        if self.db is None:
            return
        when = self._now()
        try:
            if kind == "channel":
                subscriptions.mark_logo_fetched(self.db, subscription_id, when)
            else:
                podcast_subscriptions.mark_logo_fetched(self.db, subscription_id, when)
        except Exception:
            # The picture is stored; a timestamp that cannot be written only means the next
            # poll looks at it again.
            logger.warning(
                "subscription logo timestamp not saved",
                exc_info=True,
                extra={"subscription": f"{kind}:{subscription_id}"},
            )

    def __repr__(self) -> str:
        channel = "yes" if self.channel_fetcher else "no"
        return f"LogoService(directory={self.directory}, channel={channel})"
