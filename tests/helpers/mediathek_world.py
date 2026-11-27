"""A whole Mediathek subscription world for the tests (#154): the fake listing, the queuer, the
service, the poller and the back-catalogue manager over one database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from tests.helpers.accounts_app import fast_hash
from tests.helpers.mediathek import FakeClient, make_item
from ytp import accounts, backcatalog, jobs, subscriptions
from ytp.direct_jobs import DirectJobMetadata
from ytp.mediathek_core import MediathekRuns, Queuer
from ytp.mediathek_match import Filters
from ytp.mediathek_poller import MediathekPoller
from ytp.mediathek_service import MediathekService

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
BASE = 1_795_000_000  # a broadcast time; episodes are one day apart from here


class Moments:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class Worker:
    def __init__(self):
        self.woken = 0

    def wake(self):
        self.woken += 1


def account(db, name="alice"):
    return accounts.create_with_hash(db, name, fast_hash(), "user")


def episodes(count, *, first=0, topic="Tatort", channel="ARD", **kw):
    """`count` numberless episodes, newest first: broadcast a day apart."""
    return [
        make_item(
            f"ep{n:06d}x",
            f"Fall {n}",
            topic=topic,
            channel=channel,
            published=BASE + n * 86400,
            **kw,
        )
        for n in range(first + count - 1, first - 1, -1)
    ]


class World:
    def __init__(self, db, moments, items):
        self.db = db
        self.moments = moments
        self.client = FakeClient(items)
        self.worker = Worker()
        self.queuer = Queuer(db, BERLIN, now=moments)
        self.service = MediathekService(db, self.client, self.queuer, now=moments)
        self.poller = MediathekPoller(
            db,
            self.client,
            self.worker,
            self.queuer,
            poll_minutes=360,
            zone=BERLIN,
            now=moments,
            sleep=lambda seconds: None,
        )
        self.runs = MediathekRuns(db, self.queuer, self.worker)
        self.manager = backcatalog.BackcatalogManager(
            db, subscriptions.get, None, clock=moments, mediathek=self.runs
        )

    def subscribe(self, who, *, topic="Tatort", broadcaster="ARD", mode="new", **kw):
        kw.setdefault("filters", Filters())
        kw.setdefault("quality", "hd")
        kw.setdefault("poll_minutes", None)
        return self.service.subscribe(topic, broadcaster, mode=mode, account_id=who.id, **kw)

    def jobs(self):
        return _all_jobs(self.db)


def _all_jobs(db):
    return [jobs.Job.from_row(r) for r in db.query("SELECT * FROM jobs ORDER BY id")]


def meta(job) -> DirectJobMetadata:
    return DirectJobMetadata.model_validate(job.metadata)
