"""The search service (issue #87): fan-out with a deadline per source, partial results with
warnings, the rate limiter, the cache, one search per account, the switches, and a log line that
never holds the query. No network: the sources are the fakes of tests/helpers/fake_search.py."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from pathlib import Path

import pytest

from tests.helpers.app import ENV
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from ytp.config import ConfigError, Settings
from ytp.db import Database
from ytp.logging_setup import JsonFormatter
from ytp.search.base import (
    InvalidItemId,
    InvalidQuery,
    SourceError,
    validate_item_id,
    validate_query,
)
from ytp.search.service import (
    NoSourceEnabled,
    ResultCache,
    SearchBusy,
    SearchService,
    StateUnavailable,
    TokenBucket,
    UnknownSource,
)

QUERY = "big buck bunny"


def settings(tmp_path: Path, **env: str) -> Settings:
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    return Settings.from_env({**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config), **env})


@pytest.fixture
def database(tmp_path):
    db = Database.open(tmp_path / "app.db")
    yield db
    db.close()


def service(tmp_path, database, *adapters: FakeAdapter, timeout: float = 5.0, **kwargs):
    return SearchService(
        fake_registry(*adapters),
        settings(tmp_path),
        lambda: database,
        context(),
        source_timeout=timeout,
        **kwargs,
    )


def run(coro):
    return asyncio.run(coro)


# --- the query --------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  big   buck  bunny ", "big buck bunny"),
        ("ab", "ab"),
        ("x" * 120, "x" * 120),
        ("Bücher", "Bücher"),
    ],
)
def test_a_query_is_trimmed_and_its_spaces_collapsed(text, expected):
    assert validate_query(text) == expected


BAD_QUERIES = ["", " ", "a", "x" * 121, "a\x00b", "line\nbreak", "tab\there", "bell\x07", "\u200b"]


@pytest.mark.parametrize("text", [*BAD_QUERIES, None, 42, ["list"]])
def test_a_bad_query_is_refused(text):
    with pytest.raises(InvalidQuery):
        validate_query(text)


@pytest.mark.parametrize("value", ["abc", "a.b-c_d", "x" * 200, "id:with/slashes@=+~"])
def test_item_ids_of_the_common_shape_pass(value):
    assert validate_item_id(value) == value


@pytest.mark.parametrize("value", ["", "x" * 201, "a b", "../x", "a/../b", "ä", "a\nb", None, 3])
def test_item_ids_of_the_wrong_shape_are_refused(value):
    with pytest.raises(InvalidItemId):
        validate_item_id(value)


# --- fan-out, partial results, warnings ---------------------------------------------


def test_every_enabled_source_is_asked_and_the_results_are_merged_in_registry_order(
    tmp_path, database
):
    one = FakeAdapter(spec_for("one"), [result("one", "a"), result("one", "b")])
    two = FakeAdapter(spec_for("two"), [result("two", "c")])
    outcome = run(service(tmp_path, database, one, two).search(QUERY, account_id=1))
    assert [r["item_id"] for r in outcome.results] == ["a", "b", "c"]
    assert outcome.warnings == []
    assert outcome.sources == ["one", "two"]
    assert one.queries == [QUERY]
    assert two.queries == [QUERY]
    assert outcome.results[0]["source"] == "one"
    assert outcome.as_dict()["results"][2]["page_url"] == "https://two.example/details/c"


def test_a_slow_source_becomes_a_warning_and_the_others_still_answer(tmp_path, database):
    fast = FakeAdapter(spec_for("fast"), [result("fast", "a")])
    slow = FakeAdapter(spec_for("slow"), [result("slow", "z")], delay=5.0)
    svc = service(tmp_path, database, fast, slow, timeout=0.2)
    outcome = run(svc.search(QUERY, account_id=1))
    assert [r["item_id"] for r in outcome.results] == ["a"]
    assert outcome.warnings == [{"source": "slow", "message": "Slow took too long"}]


def test_a_source_that_ignores_its_deadline_is_cut_off_with_a_warning(tmp_path, database):
    stubborn = FakeAdapter(
        spec_for("stubborn"), [result("stubborn", "z")], delay=1.5, honour_deadline=False
    )
    good = FakeAdapter(spec_for("good"), [result("good", "a")])
    svc = service(tmp_path, database, stubborn, good, timeout=0.1)
    outcome = run(svc.search(QUERY, account_id=1))
    assert [r["item_id"] for r in outcome.results] == ["a"]
    assert outcome.warnings == [
        {"source": "stubborn", "message": "Stubborn did not answer within 0 seconds"}
    ]


def test_a_failing_source_is_a_warning_in_plain_words(tmp_path, database, caplog):
    down = FakeAdapter(spec_for("down"), error=SourceError("Down answered 503"))
    buggy = FakeAdapter(spec_for("buggy"), error=KeyError("oops"))
    good = FakeAdapter(spec_for("good"), [result("good", "a")])
    with caplog.at_level(logging.ERROR):
        outcome = run(service(tmp_path, database, down, buggy, good).search(QUERY, account_id=1))
    assert [r["item_id"] for r in outcome.results] == ["a"]
    assert outcome.warnings == [
        {"source": "down", "message": "Down answered 503"},
        {"source": "buggy", "message": "Buggy failed unexpectedly"},
    ]
    assert any(r.message == "search source failed" and r.exc_info for r in caplog.records)


def test_results_are_tidied_and_capped(tmp_path, database):
    many = FakeAdapter(
        spec_for("many"),
        [result("many", str(i), title=f"  item\n{i}  " + "x" * 400) for i in range(40)],
    )
    outcome = run(service(tmp_path, database, many).search(QUERY, account_id=1, limit=3))
    assert len(outcome.results) == 3
    assert outcome.results[0]["title"].startswith("item 0 xxx")
    assert len(outcome.results[0]["title"]) == 300


def test_a_source_answering_for_another_source_is_refused(tmp_path, database):
    liar = FakeAdapter(spec_for("liar"), [result("other", "a")])
    outcome = run(service(tmp_path, database, liar).search(QUERY, account_id=1))
    assert outcome.results == []
    assert outcome.warnings[0]["message"] == "Liar answered with a result of another source"


def test_only_the_requested_sources_are_asked_and_unknown_ones_are_a_422(tmp_path, database):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    two = FakeAdapter(spec_for("two"), [result("two", "b")])
    svc = service(tmp_path, database, one, two)
    outcome = run(svc.search(QUERY, account_id=1, sources=["two"]))
    assert [r["source"] for r in outcome.results] == ["two"]
    assert one.calls == 0
    with pytest.raises(UnknownSource):
        run(svc.search(QUERY, account_id=1, sources=["two", "nope"]))
    assert two.calls == 1, "nothing was asked for a request with an unknown source"


def test_a_bad_query_is_refused_before_any_source_is_asked(tmp_path, database):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    with pytest.raises(InvalidQuery):
        run(service(tmp_path, database, one).search("x", account_id=1))
    assert one.calls == 0


# --- the switches -----------------------------------------


def test_without_a_switch_the_spec_decides_and_youtube_style_sources_are_off(tmp_path, database):
    on = FakeAdapter(spec_for("on"), [result("on", "a")])
    off = FakeAdapter(spec_for("off", enabled_by_default=False), [result("off", "b")])
    svc = service(tmp_path, database, on, off)
    assert svc.enabled_names() == ["on"]
    outcome = run(svc.search(QUERY, account_id=1))
    assert [r["source"] for r in outcome.results] == ["on"]
    assert off.calls == 0
    assert svc.sources_view() == [
        on.spec.public_view(True),
        off.spec.public_view(False),
    ]


def test_search_sources_in_env_names_exactly_the_sources_that_are_on(
    tmp_path, database, monkeypatch
):
    on = FakeAdapter(spec_for("on"))
    off = FakeAdapter(spec_for("off", enabled_by_default=False))
    # The .env value is validated against the real registry, which is empty; the fakes stand in.
    monkeypatch.setattr("ytp.config.search_source_names", lambda: ("on", "off"))
    conf = settings(tmp_path, SEARCH_SOURCES=" off, off ,")
    assert conf.search_sources == ("off",)
    assert conf.summary()["search_sources"] == ["off"]
    svc = SearchService(fake_registry(on, off), conf, lambda: database, context())
    assert svc.enabled_names() == ["off"]


def test_an_unknown_name_in_search_sources_stops_the_app_at_start(tmp_path):
    with pytest.raises(ConfigError, match="SEARCH_SOURCES names 'no_such_source'"):
        settings(tmp_path, SEARCH_SOURCES="no_such_source")
    with pytest.raises(ConfigError, match="SEARCH_DIRECT_MAX_GB"):
        settings(tmp_path, SEARCH_DIRECT_MAX_GB="0")
    assert settings(tmp_path).search_direct_max_gb == 90
    assert settings(tmp_path, SEARCH_DIRECT_MAX_GB="8").search_direct_max_bytes == 8_000_000_000


def test_an_admins_switch_is_stored_in_app_state_and_wins_over_the_env(tmp_path, database):
    on = FakeAdapter(spec_for("on"))
    off = FakeAdapter(spec_for("off", enabled_by_default=False))
    svc = service(tmp_path, database, on, off)
    svc.set_enabled("off", True)
    svc.set_enabled("on", False)
    assert svc.enabled_names() == ["off"]
    rows = database.query("SELECT key, value FROM app_state WHERE key LIKE 'search.%' ORDER BY key")
    assert [(r["key"], r["value"]) for r in rows] == [
        ("search.off.enabled", "1"),
        ("search.on.enabled", "0"),
    ]
    # A new service on the same database (a restart) sees the same switches.
    again = service(tmp_path, database, on, off)
    assert again.enabled_names() == ["off"]
    with pytest.raises(UnknownSource):
        svc.set_enabled("nope", True)
    with pytest.raises(UnknownSource):
        svc.enabled("nope")


def test_with_every_source_off_a_search_is_a_503_and_nobody_is_asked(tmp_path, database):
    only = FakeAdapter(spec_for("only"), [result("only", "a")])
    svc = service(tmp_path, database, only)
    svc.set_enabled("only", False)
    with pytest.raises(NoSourceEnabled):
        run(svc.search(QUERY, account_id=1))
    assert only.calls == 0
    with pytest.raises(NoSourceEnabled):
        run(SearchService((), settings(tmp_path), lambda: database, context()).search(QUERY, 1))


def test_without_a_database_the_env_decides_and_a_switch_cannot_be_stored(tmp_path):
    on = FakeAdapter(spec_for("on"))
    svc = SearchService(fake_registry(on), settings(tmp_path), lambda: None, context())
    assert svc.enabled("on")
    with pytest.raises(StateUnavailable):
        svc.set_enabled("on", False)


# --- one search per account -------------------------------


def test_a_second_search_of_the_same_account_is_refused_while_the_first_runs(tmp_path, database):
    slow = FakeAdapter(spec_for("slow"), [result("slow", "a")], delay=0.5)
    svc = service(tmp_path, database, slow)

    async def both():
        first = asyncio.create_task(svc.search(QUERY, account_id=7))
        await asyncio.sleep(0.05)
        with pytest.raises(SearchBusy):
            await svc.search("another query", account_id=7)
        other = await svc.search("another query", account_id=8)  # another account may search
        return await first, other

    outcome, other = run(both())
    assert [r["item_id"] for r in outcome.results] == ["a"]
    assert [r["item_id"] for r in other.results] == ["a"]
    # Once the first search is over the account may search again.
    run(svc.search(QUERY, account_id=7))


def test_the_account_is_freed_even_when_a_source_misbehaves(tmp_path, database):
    svc = service(tmp_path, database, FakeAdapter(spec_for("x"), error=RuntimeError("boom")))
    run(svc.search(QUERY, account_id=1))
    run(svc.search(QUERY, account_id=1))  # not SearchBusy


# --- the rate limiter -------------------------------------


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_the_token_bucket_waits_for_the_next_token_and_gives_up_at_the_deadline():
    clock = FakeClock()
    bucket = TokenBucket(rate=1.0, burst=2, clock=clock, sleep=clock.sleep)
    assert bucket.acquire(clock.now + 10)
    assert bucket.acquire(clock.now + 10)  # the burst
    assert clock.now == 1000.0
    assert bucket.acquire(clock.now + 10)  # waited a second for the third
    assert clock.now == pytest.approx(1001.0)
    assert not bucket.acquire(clock.now + 0.5), "the next token comes too late for this deadline"
    assert clock.now == pytest.approx(1001.0), "giving up does not sleep"
    clock.sleep(5)
    assert bucket.acquire(clock.now)
    assert bucket.acquire(clock.now), "at most `burst` tokens are saved up"
    assert not bucket.acquire(clock.now)


def test_the_bucket_is_safe_to_share_between_threads():
    bucket = TokenBucket(rate=0.001, burst=50)  # no refill worth mentioning during the test
    got = []

    def take():
        got.append(bucket.acquire(0))  # no waiting: a token now or nothing

    threads = [threading.Thread(target=take) for _ in range(100)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got.count(True) == 50


def test_a_source_over_its_rate_limit_gets_a_warning_instead_of_a_request(tmp_path, database):
    clock = FakeClock()
    one = FakeAdapter(spec_for("one", rate_limit_per_second=0.01, burst=1), [result("one", "a")])
    svc = service(tmp_path, database, one, timeout=1.0, clock=clock, sleep=clock.sleep)
    assert run(svc.search("first", account_id=1)).results
    outcome = run(svc.search("second", account_id=1))
    assert outcome.results == []
    assert outcome.warnings == [
        {"source": "one", "message": "One is being asked too often; try again in a moment"}
    ]
    assert one.calls == 1


# --- the cache --------------------------------------------


def test_the_same_query_within_ten_minutes_is_answered_from_the_cache(tmp_path, database):
    clock = FakeClock()
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    svc = service(tmp_path, database, one, clock=clock, sleep=clock.sleep)
    assert run(svc.search("Big Buck Bunny", account_id=1)).results
    # Case and spaces do not matter.
    assert run(svc.search("  big buck  BUNNY ", account_id=2)).results
    assert one.calls == 1
    clock.sleep(599)
    run(svc.search("big buck bunny", account_id=1))
    assert one.calls == 1
    clock.sleep(2)
    run(svc.search("big buck bunny", account_id=1))
    assert one.calls == 2, "after ten minutes the source is asked again"
    run(svc.search("big buck bunny", account_id=1, limit=5))
    assert one.calls == 3, "another limit is another question"


def test_the_cache_keeps_200_entries_and_drops_the_least_recently_used():
    cache = ResultCache(entries=3, seconds=60, clock=lambda: 0.0)
    for name in "abc":
        cache.put(name, [result("s", name)])
    cache.get("a")  # a is now the most recently used
    cache.put("d", [result("s", "d")])
    assert cache.get("b") is None
    assert cache.get("a")
    assert cache.get("c")
    assert cache.get("d")
    assert len(cache) == 3
    assert ResultCache(entries=200)._entries == 200
    assert ResultCache()._seconds == 600


def test_the_cache_key_is_a_hash_not_the_query():
    key = ResultCache.key("one", QUERY, 25)
    assert QUERY not in key
    assert "one" not in key
    assert len(key) == 64


def test_a_cached_answer_is_a_copy(tmp_path, database):
    cache = ResultCache()
    cache.put("k", [result("s", "a")])
    first = cache.get("k")
    first.clear()
    assert cache.get("k") == [result("s", "a")]


# --- the log never holds the query ------------------------


def log_lines(caplog) -> list[str]:
    formatter = JsonFormatter()
    return [formatter.format(record) for record in caplog.records]


@pytest.mark.security
def test_the_search_log_line_has_the_sources_length_and_a_keyed_tag_but_never_the_query(
    tmp_path, database, caplog
):
    secret = "Verschlusssache Nordlicht 1987"
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    two = FakeAdapter(spec_for("two"), error=SourceError("Two is down"))
    svc = service(tmp_path, database, one, two)
    with caplog.at_level(logging.INFO, logger="ytp.search"):
        run(svc.search(secret, account_id=1))
    lines = log_lines(caplog)
    search_lines = [json.loads(line) for line in lines if '"msg": "search"' in line]
    assert len(search_lines) == 1
    entry = search_lines[0]
    assert entry["sources"] == ["one", "two"]
    assert entry["query_len"] == len(secret)
    assert "query_sha1_8" not in entry
    tag = entry["query_tag"]
    assert tag == svc.query_tag(secret), "the same search repeats with the same tag in this run"
    assert len(tag) == 8
    assert int(tag, 16) >= 0
    assert entry["results"] == 1
    assert entry["failed"] == ["two"]
    # The negative proof of the privacy rule: not one word of the query is in any log record,
    # neither in a message nor in an extra field.
    for line in lines:
        for word in secret.split():
            assert word not in line, f"the log leaks the query: {line}"


@pytest.mark.security
def test_the_query_tag_cannot_be_recomputed_from_the_query_alone(tmp_path, database):
    """A plain digest of the query could be reversed with a dictionary of common titles; the tag
    is keyed with a random per-process key, so recomputing it from the text must FAIL."""
    secret = "Big Buck Bunny"
    one = FakeAdapter(spec_for("one"))
    svc = service(tmp_path, database, one)
    tag = svc.query_tag(secret)
    digest = secret.encode()
    for plain in (
        hashlib.sha1(digest, usedforsecurity=False).hexdigest(),
        hashlib.sha256(digest).hexdigest(),
        hashlib.md5(digest, usedforsecurity=False).hexdigest(),
    ):
        assert tag != plain[:8]
    other = service(tmp_path, database, one)
    assert other.query_tag(secret) != tag, "another process (key) gives another tag"
    assert svc.query_tag(secret) == tag, "within one process the tag is stable"
    assert svc.query_tag("Big Buck Bunny 2") != tag


@pytest.mark.security
def test_the_log_check_itself_catches_a_leak(tmp_path, database, caplog):
    """The test above only means something if a leaked query WOULD be found."""
    with caplog.at_level(logging.INFO, logger="ytp.search"):
        logging.getLogger("ytp.search.service").info("search", extra={"q": "Verschlusssache"})
    assert any("Verschlusssache" in line for line in log_lines(caplog))
