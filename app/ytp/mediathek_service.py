"""Subscribing to a Mediathek programme (issue #154): the question and the subscription itself.

`preview` answers "how many episodes are there?" before subscribing: it reads the programme's
listing (topic only, up to `PREVIEW_PAGES` pages = 1000 hits, one request per second) and counts the
items per broadcaster and after the filters. `subscribe` makes the subscription **with everything
that is already there recorded as known, in one transaction**: a poll can never see the new
subscription without its baseline, so "only new" really is only new. With `mode="all"` the items
that pass the filters become a throttled run (`backcatalog_runs`, the #137 machinery); the rest is
recorded as skipped with the filter that left it out.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from . import accounts, backcatalog, mediathek_match, mediathek_subscriptions
from .db import Database
from .mediathek_core import PREVIEW_PAGES, MediathekClient, Queuer, Scan, scan
from .mediathek_match import Filters, Item
from .mediathek_subscriptions import Baseline, MediathekSubscription
from .timeutil import now_text

logger = logging.getLogger(__name__)

PREVIEW_SECONDS = 600  # a listing read for the question is reused by "subscribe" for this long
MODES = ("new", "all")


@dataclass(frozen=True)
class Preview:
    topic: str
    broadcasters: tuple[tuple[str, int], ...]  # (name, hits), most hits first
    selected: int  # items of the chosen broadcaster (or all) that the filters would take
    listed: int  # items of the programme that were read
    total: int | None  # the API's hit count for the programme
    truncated: bool  # more hits than were read

    def as_dict(self) -> dict[str, object]:
        return {
            "topic": self.topic,
            "broadcasters": [{"name": name, "count": count} for name, count in self.broadcasters],
            "count": self.selected,
            "listed": self.listed,
            "total": self.total,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class Subscribed:
    subscription: MediathekSubscription
    created: bool
    run: backcatalog.Run | None
    candidates: int
    skipped: dict[str, int]


class MediathekService:
    def __init__(
        self,
        db: Database,
        client: MediathekClient,
        queuer: Queuer,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.db = db
        self.client = client
        self.queuer = queuer
        self._clock = clock
        self._now = now
        self._scans: dict[str, tuple[float, Scan]] = {}
        self._lock = threading.Lock()

    # -- reading the programme ---------------------------------------------------------------------

    def _listing(self, topic: str, *, fresh: bool = False) -> Scan:
        """The programme's items from every broadcaster, newest first (a listing read lately is
        reused: the question and the subscribe click are one conversation)."""
        key = mediathek_match.fold(topic)
        now = self._clock()
        with self._lock:
            kept = None if fresh else self._scans.get(key)
        if kept is not None and now - kept[0] <= PREVIEW_SECONDS:
            return kept[1]
        found = scan(self.client, topic, "", max_pages=PREVIEW_PAGES)
        with self._lock:
            self._scans[key] = (now, found)
            for old in [k for k, (at, _) in self._scans.items() if now - at > PREVIEW_SECONDS]:
                del self._scans[old]
        return found

    def preview(self, topic: str, broadcaster: str = "", filters: Filters | None = None) -> Preview:
        """Raises MediathekError."""
        listing = self._listing(topic)
        chosen = [
            item for item in listing.items if mediathek_match.belongs(item, topic, broadcaster)
        ]
        names: Counter[str] = Counter()
        for item in listing.items:
            names[item.channel] += 1
        taken, _ = self._select(chosen, filters or Filters(), [])
        return Preview(
            topic=topic,
            broadcasters=tuple(names.most_common()),
            selected=len(taken),
            listed=len(listing.items),
            total=listing.total,
            truncated=not listing.complete,
        )

    @staticmethod
    def _select(
        items: list[Item], filters: Filters, known: list[mediathek_match.Known]
    ) -> tuple[list[Item], list[tuple[Item, str]]]:
        """Split items (newest first) into the ones a subscription takes and the ones it leaves out
        with the reason. Duplicates among the taken ones are left out too."""
        taken: list[Item] = []
        left: list[tuple[Item, str]] = []
        seen = list(known)
        for item in items:
            reason = mediathek_match.judge(item, filters)
            if reason is None and mediathek_match.is_duplicate(item, seen):
                reason = "duplicate"
            if reason is not None:
                left.append((item, reason))
                continue
            taken.append(item)
            seen.append(
                mediathek_match.Known(
                    mediathek_match.title_key(item.title), item.duration_s, item.published
                )
            )
        return taken, left

    # -- subscribing -------------------------------------------------------------------------

    def subscribe(
        self,
        topic: str,
        broadcaster: str,
        *,
        filters: Filters,
        quality: str,
        mode: str,
        poll_minutes: int | None,
        account_id: int,
    ) -> Subscribed:
        """Subscribe the account. An identical subscription is joined (the account becomes a
        follower and an owner of its queued jobs). Raises MediathekError and
        TooManyMediathekSubscriptions."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        existing = mediathek_subscriptions.find(self.db, topic, broadcaster)
        if existing is not None:
            self._join(existing, account_id)
            return Subscribed(existing, False, None, 0, {})
        listing = self._listing(topic)
        if broadcaster and not listing.complete:
            # a programme too big to read whole: this broadcaster's own listing is smaller
            listing = scan(self.client, topic, broadcaster, max_pages=PREVIEW_PAGES)
        items = [
            item for item in listing.items if mediathek_match.belongs(item, topic, broadcaster)
        ]
        rows: list[tuple[Item, str, str]]
        candidates: list[Item] = []
        if mode == "all":
            candidates, left = self._select(items, filters, [])
            rows = [(item, "skipped", reason) for item, reason in left]
            rows += [(item, "todo", "") for item in candidates]
        else:
            rows = [(item, "skipped", "before") for item in items]
        baseline = Baseline(
            tuple(rows),
            listing.total,
            None if listing.complete else listing.oldest,
            now_text(self._now()),
        )
        with self.db.transaction() as conn:
            sub, created = mediathek_subscriptions.add_in(
                conn,
                topic,
                broadcaster,
                filters=filters,
                quality=quality,
                poll_minutes=poll_minutes,
                baseline=baseline,
            )
            if created:
                conn.execute(
                    "INSERT OR IGNORE INTO mediathek_followers (subscription_id, account_id) "
                    "VALUES (?, ?)",
                    (sub.id, account_id),
                )
            run = None
            if created and candidates:
                run = backcatalog.store_run_in(
                    conn,
                    "mediathek_id",
                    sub.id,
                    tuple(
                        backcatalog.Candidate(
                            item.api_id,
                            item.title[:300],
                            item.duration_s or 0,
                            _payload(item),
                        )
                        for item in candidates
                    ),
                    account_id,
                )
        if not created:
            self._join(sub, account_id)
            return Subscribed(sub, False, None, 0, {})
        skipped = Counter(reason for _, state, reason in rows if state == "skipped")
        logger.info(
            "mediathek subscription made",
            extra={
                "subscription_id": sub.id,
                "mode": mode,
                "known": len(rows),
                "candidates": len(candidates),
            },
        )
        return Subscribed(sub, True, run, len(candidates), dict(skipped))

    def _join(self, sub: MediathekSubscription, account_id: int) -> None:
        """An identical subscription exists: follow it, and own the jobs it has queued so far."""
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO mediathek_followers (subscription_id, account_id) "
                "VALUES (?, ?)",
                (sub.id, account_id),
            )
        for row in self.db.query(
            "SELECT job_id FROM mediathek_episodes WHERE subscription_id = ? "
            "AND state = 'queued' AND job_id IS NOT NULL",
            (sub.id,),
        ):
            accounts.add_job_owner(self.db, row["job_id"], account_id)


def _payload(item: Item) -> str:
    return json.dumps(item.as_payload(), ensure_ascii=False)


# ------------------------------------------------------------------------------ a run for an
# existing subscription ("load all" later, from the subscriptions page)


def _run_items(
    service: MediathekService, sub: MediathekSubscription
) -> tuple[list[Item], int, int]:
    """(items a run would take, how many the listing held, how many were known already)."""
    listing = service._listing(sub.topic, fresh=True)
    if sub.broadcaster and not listing.complete:
        listing = scan(service.client, sub.topic, sub.broadcaster, max_pages=PREVIEW_PAGES)
    items = [
        item for item in listing.items if mediathek_match.belongs(item, sub.topic, sub.broadcaster)
    ]
    # what the subscription skipped (before it began, or by a filter) is judged again: a person who
    # subscribed for new episodes only can still decide to load everything, with the filters of now
    known = mediathek_subscriptions.settled_ids(service.db, sub.id)
    fresh = [item for item in items if item.api_id not in known]
    return fresh, len(items), len(items) - len(fresh)


def run_preview(service: MediathekService, sub: MediathekSubscription) -> dict[str, object]:
    """What "load all" would take for an existing subscription. Raises MediathekError."""
    fresh, listed, known = _run_items(service, sub)
    taken, left = service._select(
        fresh, sub.filters, mediathek_subscriptions.known_items(service.db, sub.id)
    )
    return {
        "count": len(taken),
        "listed": listed,
        "known": known,
        "skipped": dict(Counter(reason for _, reason in left)),
    }


def start_run(
    service: MediathekService, sub: MediathekSubscription, account_id: int
) -> backcatalog.Run:
    """Start a throttled run over everything the subscription does not know yet. Raises
    MediathekError and `backcatalog.RunActive`."""
    fresh, _, _ = _run_items(service, sub)
    taken, left = service._select(
        fresh, sub.filters, mediathek_subscriptions.known_items(service.db, sub.id)
    )
    with service.db.transaction() as conn:
        run = backcatalog.store_run_in(
            conn,
            "mediathek_id",
            sub.id,
            tuple(
                backcatalog.Candidate(
                    item.api_id, item.title[:300], item.duration_s or 0, _payload(item)
                )
                for item in taken
            ),
            account_id,
        )
        for item, reason in left:
            mediathek_subscriptions._insert_episode(conn, sub.id, item, "skipped", reason)
        for item in taken:
            mediathek_subscriptions._insert_episode(conn, sub.id, item, "todo")
    return run
