"""Rows of the `mediathek_*` tables (issue #154): the programmes that are polled.

A subscription is a programme (the API's `topic`) of the Mediathek, optionally one broadcaster
(`channel`): "Tatort . ARD". Same shape as `podcast_subscriptions` for what the poller reads
(`enabled`, `last_checked`, `last_error`, `poll_minutes`, `poll_at`, `poll_errors`), plus the
filters, the quality and the memory of what was seen (`mediathek_episodes`, see migration 0028).

`title` is the library folder (`Serien/<title>`): the programme through `sanitize_name`.
The pair (folded topic, folded broadcaster) is unique, so subscribing twice is a no-op.
Every value goes in as a query parameter.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from . import mediathek_match
from .db import Database
from .mediathek_match import Filters, Known
from .metadata import sanitize_name
from .timeutil import now_text

MAX_SUBSCRIPTIONS = 100
MAX_ERROR_LENGTH = 500
MAX_EPISODES = 5000  # rows kept per subscription (the baseline of a big programme is cut here)
POLL_MIN_MINUTES = 60  # the source allows one request per second; a look is a few requests
POLL_MAX_MINUTES = 1440
DEFAULT_POLL_MINUTES = 360  # six hours (the owner's default)

EPISODE_STATES = ("todo", "queued", "skipped", "gone")


class TooManyMediathekSubscriptions(Exception):
    pass


@dataclass(frozen=True)
class MediathekSubscription:
    id: int
    topic: str
    broadcaster: str  # '' = any broadcaster
    title: str  # the library folder
    enabled: bool
    created_at: str
    last_checked: str | None
    last_error: str | None
    min_minutes: int = mediathek_match.DEFAULT_MIN_MINUTES
    skip_audio_description: bool = True
    skip_sign_language: bool = True
    skip_extras: bool = True
    skip_words: tuple[str, ...] = ()
    quality: str = "hd"
    poll_minutes: int | None = None  # 0 = paused, None = the default (MEDIATHEK_POLL_MINUTES)
    poll_at: str | None = None
    poll_errors: int = 0
    last_total: int | None = None
    floor_ts: int | None = None
    # The poller of channels and podcasts reads this: a Mediathek has no learned publishing times,
    # so it is always scheduled by its interval.
    poll_mode: str = "fixed"

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> MediathekSubscription:
        try:
            words = tuple(str(word) for word in json.loads(row["skip_words"]))
        except (ValueError, TypeError):
            words = ()
        return cls(
            id=row["id"],
            topic=row["topic"],
            broadcaster=row["broadcaster"],
            title=row["title"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            last_checked=row["last_checked"],
            last_error=row["last_error"],
            min_minutes=row["min_minutes"],
            skip_audio_description=bool(row["skip_audio_description"]),
            skip_sign_language=bool(row["skip_sign_language"]),
            skip_extras=bool(row["skip_extras"]),
            skip_words=words,
            quality=row["quality"],
            poll_minutes=row["poll_minutes"],
            poll_at=row["poll_at"],
            poll_errors=row["poll_errors"],
            last_total=row["last_total"],
            floor_ts=row["floor_ts"],
        )

    @property
    def filters(self) -> Filters:
        return Filters(
            self.min_minutes,
            self.skip_audio_description,
            self.skip_sign_language,
            self.skip_extras,
            self.skip_words,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": "mediathek",
            "topic": self.topic,
            "broadcaster": self.broadcaster,
            "title": self.title,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "last_checked": self.last_checked,
            "last_error": self.last_error,
            "min_minutes": self.min_minutes,
            "skip_audio_description": self.skip_audio_description,
            "skip_sign_language": self.skip_sign_language,
            "skip_extras": self.skip_extras,
            "skip_words": list(self.skip_words),
            "quality": self.quality,
            "poll_minutes": self.poll_minutes,
            "poll_at": self.poll_at,
        }


def folder_for(topic: str) -> str:
    """The library folder of a programme (`Serien/<this>`)."""
    return sanitize_name(topic, "Mediathek")


@dataclass(frozen=True)
class Baseline:
    """What a new subscription already knows when it is made (everything that was there): the
    items as (item, state, reason) rows, the API's hit count and the broadcast time below which
    nothing is new (set only when the listing was cut short)."""

    rows: tuple[tuple[mediathek_match.Item, str, str], ...] = ()
    total: int | None = None
    floor_ts: int | None = None
    checked_at: str | None = None  # when the listing was read: the subscription's first look


def add(
    db: Database,
    topic: str,
    broadcaster: str = "",
    *,
    filters: Filters | None = None,
    quality: str = "hd",
    poll_minutes: int | None = None,
    baseline: Baseline | None = None,
) -> tuple[MediathekSubscription, bool]:
    """Subscribe. Returns (subscription, created); an existing one (same programme and
    broadcaster, case and accents ignored) is returned unchanged."""
    with db.transaction() as conn:
        return add_in(
            conn,
            topic,
            broadcaster,
            filters=filters,
            quality=quality,
            poll_minutes=poll_minutes,
            baseline=baseline,
        )


def add_in(
    conn: sqlite3.Connection,
    topic: str,
    broadcaster: str = "",
    *,
    filters: Filters | None = None,
    quality: str = "hd",
    poll_minutes: int | None = None,
    baseline: Baseline | None = None,
) -> tuple[MediathekSubscription, bool]:
    """`add` inside the caller's transaction. The subscription and its baseline are written
    together, so a poll can never see the subscription without what it already knows."""
    topic_key = mediathek_match.fold(topic)
    broadcaster_key = mediathek_match.fold(broadcaster)
    chosen = filters or Filters()
    known = baseline or Baseline()
    existing = conn.execute(
        "SELECT * FROM mediathek_subscriptions WHERE topic_key = ? AND broadcaster_key = ?",
        (topic_key, broadcaster_key),
    ).fetchone()
    if existing is not None:
        return MediathekSubscription.from_row(existing), False
    count = conn.execute("SELECT COUNT(*) FROM mediathek_subscriptions").fetchone()[0]
    if count >= MAX_SUBSCRIPTIONS:
        raise TooManyMediathekSubscriptions
    cursor = conn.execute(
        "INSERT INTO mediathek_subscriptions (topic, topic_key, broadcaster, broadcaster_key, "
        "title, min_minutes, skip_audio_description, skip_sign_language, skip_extras, "
        "skip_words, quality, poll_minutes, last_total, floor_ts, last_checked) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?)",
        (
            topic,
            topic_key,
            broadcaster,
            broadcaster_key,
            folder_for(topic),
            chosen.min_minutes,
            int(chosen.skip_audio_description),
            int(chosen.skip_sign_language),
            int(chosen.skip_extras),
            json.dumps(list(chosen.skip_words), ensure_ascii=False),
            quality,
            poll_minutes,
            known.total,
            known.floor_ts,
            known.checked_at,
        ),
    )
    subscription_id = cursor.lastrowid
    for item, state, reason in known.rows[:MAX_EPISODES]:
        _insert_episode(conn, subscription_id, item, state, reason)
    row = conn.execute(
        "SELECT * FROM mediathek_subscriptions WHERE id = ?", (subscription_id,)
    ).fetchone()
    return MediathekSubscription.from_row(row), True


def get(db: Database, subscription_id: int) -> MediathekSubscription | None:
    rows = db.query("SELECT * FROM mediathek_subscriptions WHERE id = ?", (subscription_id,))
    return MediathekSubscription.from_row(rows[0]) if rows else None


def find(db: Database, topic: str, broadcaster: str = "") -> MediathekSubscription | None:
    rows = db.query(
        "SELECT * FROM mediathek_subscriptions WHERE topic_key = ? AND broadcaster_key = ?",
        (mediathek_match.fold(topic), mediathek_match.fold(broadcaster)),
    )
    return MediathekSubscription.from_row(rows[0]) if rows else None


def followed_programmes(db: Database, account_id: int) -> dict[tuple[str, str], int]:
    """The programmes the account follows, as (topic key, broadcaster key) -> subscription id
    (broadcaster key '' = any broadcaster). One query for a whole page of search hits."""
    followed: dict[tuple[str, str], int] = {}
    for row in db.query(
        "SELECT s.id AS id, s.topic_key AS topic, s.broadcaster_key AS broadcaster "
        "FROM mediathek_subscriptions s JOIN mediathek_followers f ON f.subscription_id = s.id "
        "WHERE f.account_id = ? ORDER BY s.id",
        (account_id,),
    ):
        followed.setdefault((row["topic"], row["broadcaster"]), row["id"])
    return followed


def lookup_programme(
    followed: dict[tuple[str, str], int], topic: str, broadcaster: str
) -> int | None:
    """The subscription of `followed_programmes` for this programme on this broadcaster (or on
    any broadcaster), else None. The search page marks a hit "subscribed" with it."""
    key = mediathek_match.fold(topic)
    found = followed.get((key, mediathek_match.fold(broadcaster)))
    return found if found is not None else followed.get((key, ""))


def followed_programme(db: Database, account_id: int, topic: str, broadcaster: str) -> int | None:
    """`lookup_programme` for one programme (one query)."""
    return lookup_programme(followed_programmes(db, account_id), topic, broadcaster)


SETTINGS_COLUMNS = (
    "enabled",
    "min_minutes",
    "skip_audio_description",
    "skip_sign_language",
    "skip_extras",
    "skip_words",
    "quality",
    "poll_minutes",
    "poll_at",
)


def update_settings(
    db: Database, subscription_id: int, changes: dict[str, object]
) -> MediathekSubscription | None:
    """Change the given settings (`SETTINGS_COLUMNS`) in one step; None for `poll_minutes` or
    `poll_at` means "the default". None is returned if there is no such subscription. The caller
    has checked the values (the table's CHECK constraints are the last line)."""
    assert changes
    assert set(changes) <= set(SETTINGS_COLUMNS)
    stored = dict(changes)
    if "skip_words" in stored:
        stored["skip_words"] = json.dumps(list(stored["skip_words"]), ensure_ascii=False)  # type: ignore[arg-type]
    for flag in ("enabled", "skip_audio_description", "skip_sign_language", "skip_extras"):
        if flag in stored:
            stored[flag] = int(bool(stored[flag]))
    assignments = ", ".join(f"{column} = ?" for column in stored)
    with db.transaction() as conn:
        updated = conn.execute(
            f"UPDATE mediathek_subscriptions SET {assignments} WHERE id = ?",
            (*stored.values(), subscription_id),
        ).rowcount
        if updated != 1:
            return None
        row = conn.execute(
            "SELECT * FROM mediathek_subscriptions WHERE id = ?", (subscription_id,)
        ).fetchone()
    return MediathekSubscription.from_row(row)


def list_all(db: Database) -> list[MediathekSubscription]:
    rows = db.query("SELECT * FROM mediathek_subscriptions ORDER BY title COLLATE NOCASE, id")
    return [MediathekSubscription.from_row(row) for row in rows]


def delete(db: Database, subscription_id: int) -> bool:
    """Unsubscribe. Episodes already downloaded stay where they are. False if there was none."""
    with db.transaction() as conn:
        return (
            conn.execute(
                "DELETE FROM mediathek_subscriptions WHERE id = ?", (subscription_id,)
            ).rowcount
            == 1
        )


def record_poll(
    db: Database,
    subscription_id: int,
    error: str | None = None,
    when: datetime | None = None,
    *,
    total: int | None = None,
) -> None:
    """Note that the programme was just polled: `last_checked` = now (or `when`), `last_error` =
    the reason (None clears it). `total` (the API's hit count after a COMPLETE look) is stored;
    with an error it is left as it was."""
    message = None if error is None else error[:MAX_ERROR_LENGTH]
    stamp = now_text(when or datetime.now(UTC))
    with db.transaction() as conn:
        conn.execute(
            "UPDATE mediathek_subscriptions SET last_checked = ?, last_error = ?, "
            "poll_errors = CASE WHEN ? IS NULL THEN 0 ELSE poll_errors + 1 END, "
            "last_total = CASE WHEN ? IS NULL THEN last_total ELSE ? END WHERE id = ?",
            (stamp, message, message, total, total, subscription_id),
        )


# ------------------------------------------------------------------------------ the episodes


@dataclass(frozen=True)
class EpisodeRow:
    api_id: str
    title: str
    title_key: str
    duration_s: int | None
    published: int | None
    state: str
    reason: str
    season: int | None
    episode: int | None
    job_id: int | None
    first_seen: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> EpisodeRow:
        return cls(
            api_id=row["api_id"],
            title=row["title"],
            title_key=row["title_key"],
            duration_s=row["duration_s"],
            published=row["published"],
            state=row["state"],
            reason=row["reason"],
            season=row["season"],
            episode=row["episode"],
            job_id=row["job_id"],
            first_seen=row["first_seen"],
        )

    def known(self) -> Known:
        return Known(self.title_key, self.duration_s, self.published)


def known_ids(db: Database, subscription_id: int) -> set[str]:
    rows = db.query(
        "SELECT api_id FROM mediathek_episodes WHERE subscription_id = ?", (subscription_id,)
    )
    return {row["api_id"] for row in rows}


def settled_ids(db: Database, subscription_id: int) -> set[str]:
    """The items a "load all" must leave alone: queued (a job exists), waiting in a run, or gone.
    A skipped item (older than the subscription, or left out by a filter) is judged again."""
    rows = db.query(
        "SELECT api_id FROM mediathek_episodes WHERE subscription_id = ? "
        "AND state IN ('queued', 'todo', 'gone')",
        (subscription_id,),
    )
    return {row["api_id"] for row in rows}


def known_items(db: Database, subscription_id: int) -> list[Known]:
    """What the duplicate rule compares with: every item that was queued or is waiting in a run
    (not the skipped ones: a filtered audio-description twin must not hide its original)."""
    rows = db.query(
        "SELECT title_key, duration_s, published FROM mediathek_episodes "
        "WHERE subscription_id = ? AND state IN ('queued', 'todo')",
        (subscription_id,),
    )
    return [Known(r["title_key"], r["duration_s"], r["published"]) for r in rows]


def taken_numbers(db: Database, subscription_id: int) -> set[tuple[int, int]]:
    rows = db.query(
        "SELECT season, episode FROM mediathek_episodes "
        "WHERE subscription_id = ? AND season IS NOT NULL",
        (subscription_id,),
    )
    return {(r["season"], r["episode"]) for r in rows}


def record_episode(
    db: Database,
    subscription_id: int,
    item: mediathek_match.Item,
    state: str,
    reason: str = "",
    *,
    season: int | None = None,
    episode: int | None = None,
    job_id: int | None = None,
) -> bool:
    """Remember an item (once: a `queued` row never changes; a skipped or waiting one may later be
    queued or marked gone). Returns True if a row was written or changed."""
    with db.transaction() as conn:
        written = _insert_episode(
            conn, subscription_id, item, state, reason, season, episode, job_id
        )
        _trim(conn, subscription_id)
        return written


def _insert_episode(
    conn: sqlite3.Connection,
    subscription_id: int,
    item: mediathek_match.Item,
    state: str,
    reason: str = "",
    season: int | None = None,
    episode: int | None = None,
    job_id: int | None = None,
) -> bool:
    if state not in EPISODE_STATES:
        raise ValueError(f"unknown state {state!r}")
    cursor = conn.execute(
        "INSERT INTO mediathek_episodes (subscription_id, api_id, title, title_key, "
        "duration_s, published, state, reason, season, episode, job_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (subscription_id, api_id) DO UPDATE SET state = excluded.state, "
        "reason = excluded.reason, "
        "season = COALESCE(excluded.season, mediathek_episodes.season), "
        "episode = COALESCE(excluded.episode, mediathek_episodes.episode), "
        "job_id = excluded.job_id "
        "WHERE mediathek_episodes.state <> excluded.state "
        "AND mediathek_episodes.state <> 'queued'",
        (
            subscription_id,
            item.api_id,
            item.title[:300],
            mediathek_match.title_key(item.title),
            item.duration_s,
            item.published,
            state,
            reason,
            season,
            episode,
            job_id,
        ),
    )
    return cursor.rowcount == 1


def _trim(conn: sqlite3.Connection, subscription_id: int) -> None:
    """Keep at most `MAX_EPISODES` rows: the oldest first-seen skipped ones go first (the queued
    ones are what keeps a poll from downloading a file twice)."""
    over = (
        conn.execute(
            "SELECT COUNT(*) FROM mediathek_episodes WHERE subscription_id = ?",
            (subscription_id,),
        ).fetchone()[0]
        - MAX_EPISODES
    )
    if over > 0:
        conn.execute(
            "DELETE FROM mediathek_episodes WHERE subscription_id = ? AND api_id IN ("
            "SELECT api_id FROM mediathek_episodes WHERE subscription_id = ? "
            "AND state = 'skipped' ORDER BY first_seen, published LIMIT ?)",
            (subscription_id, subscription_id, over),
        )


def mark_gone(db: Database, subscription_id: int, api_id: str) -> None:
    """The item is not available any more: its row says so (a queued row keeps its number)."""
    with db.transaction() as conn:
        conn.execute(
            "UPDATE mediathek_episodes SET state = 'gone', reason = 'gone' "
            "WHERE subscription_id = ? AND api_id = ?",
            (subscription_id, api_id),
        )


def counts(db: Database, subscription_id: int) -> dict[str, int]:
    """`queued`, `skipped` and `gone` item counts of a subscription (the page's notes)."""
    result = {state: 0 for state in EPISODE_STATES}
    for row in db.query(
        "SELECT state, COUNT(*) AS n FROM mediathek_episodes WHERE subscription_id = ? "
        "GROUP BY state",
        (subscription_id,),
    ):
        result[row["state"]] = row["n"]
    return result


def skipped_by_reason(db: Database, subscription_id: int) -> dict[str, int]:
    """How many items each filter left out ('before' = older than the subscription is not
    counted: it is the baseline, not a filter)."""
    return {
        row["reason"]: row["n"]
        for row in db.query(
            "SELECT reason, COUNT(*) AS n FROM mediathek_episodes "
            "WHERE subscription_id = ? AND state = 'skipped' AND reason <> 'before' "
            "GROUP BY reason",
            (subscription_id,),
        )
    }


def episodes_of(
    db: Database, subscription_id: int, states: tuple[str, ...], limit: int = 1000
) -> list[EpisodeRow]:
    """The newest items of a subscription in the given states (broadcast time, newest first)."""
    marks = ", ".join("?" for _ in states)
    rows = db.query(
        f"SELECT * FROM mediathek_episodes WHERE subscription_id = ? AND state IN ({marks}) "
        "ORDER BY published DESC, api_id LIMIT ?",
        (subscription_id, *states, limit),
    )
    return [EpisodeRow.from_row(row) for row in rows]


def reconcile(db: Database, subscription_id: int) -> int:
    """Bring the episode rows in line with their jobs: a queued item whose download failed
    because the file is not there any more (`failure_kind = 'gone'`, a depublished item) becomes
    `gone`; a `gone` one whose job was finished by hand becomes `queued` again. Returns how many
    rows changed. The numbers stay with their rows either way."""
    with db.transaction() as conn:
        gone = conn.execute(
            "UPDATE mediathek_episodes SET state = 'gone', reason = 'gone' "
            "WHERE subscription_id = ? AND state = 'queued' AND job_id IN "
            "(SELECT id FROM jobs WHERE status = 'failed' AND failure_kind = 'gone')",
            (subscription_id,),
        ).rowcount
        back = conn.execute(
            "UPDATE mediathek_episodes SET state = 'queued', reason = '' "
            "WHERE subscription_id = ? AND state = 'gone' AND job_id IN "
            "(SELECT id FROM jobs WHERE status = 'done')",
            (subscription_id,),
        ).rowcount
    return gone + back
