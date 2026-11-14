"""Paging of the search (issue #102): 50 hits per page, up to 500 per source, `page` in the API.

The service asks a source for one page at a time (`offset` = (page - 1) * 50), says per source
whether more hits exist, stops at the cap and keeps the source's rate limit while a client loads
page after page. No network: the sources are the fakes of tests/helpers/fake_search.py.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging

import pytest

from tests.helpers.app import ENV, started_client
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from tests.unit.test_search_service import FakeClock
from ytp.config import Settings
from ytp.db import Database
from ytp.logging_setup import JsonFormatter
from ytp.search.base import SearchList, SourceSpec
from ytp.search.service import (
    MAX_HITS,
    MAX_PAGES,
    PAGE_SIZE,
    InvalidPage,
    ResultCache,
    SearchService,
    UnknownSource,
)

pytestmark = pytest.mark.unit


def many(source: str, count: int):
    return [result(source, f"id{number:04d}", f"{source} {number}") for number in range(count)]


@pytest.fixture
def database(tmp_path):
    db = Database.open(tmp_path / "app.db")
    yield db
    db.close()


def service(tmp_path, database, *adapters, **kwargs):
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    settings = Settings.from_env({**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config)})
    return SearchService(
        fake_registry(*adapters),
        settings,
        lambda: database,
        context(),
        source_timeout=5.0,
        **kwargs,
    )


def run(coro):
    return asyncio.run(coro)


def ids(outcome):
    return [hit["item_id"] for hit in outcome.results]


def test_the_page_size_and_the_cap_are_the_owners_numbers():
    assert (PAGE_SIZE, MAX_HITS, MAX_PAGES) == (50, 500, 10)


# --- the pages --------------------------------------------------------------------------------


def test_page_one_is_the_first_fifty_and_says_that_more_exist(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    outcome = run(service(tmp_path, database, one).search("query", 1))
    assert len(outcome.results) == 50
    assert ids(outcome)[0] == "id0000"
    assert outcome.more == {"one": True}
    assert outcome.capped == {"one": False}
    assert one.offsets == [0]


def test_a_later_page_asks_the_source_for_its_own_offset(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    svc = service(tmp_path, database, one)
    second = run(svc.search("query", 1, pages={"one": 2}))
    assert ids(second)[0] == "id0050"
    assert len(second.results) == 50
    assert second.more == {"one": True}
    third = run(svc.search("query", 1, pages={"one": 3}))
    assert ids(third) == [f"id{n:04d}" for n in range(100, 120)]
    assert third.more == {"one": False}, "the last page says that nothing follows"
    assert one.offsets == [50, 100]


def test_only_the_named_source_moves_to_its_page(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    two = FakeAdapter(spec_for("two"), many("two", 120))
    run(service(tmp_path, database, one, two).search("query", 1, pages={"two": 3}))
    assert (one.offsets, two.offsets) == ([0], [100])


def test_every_page_is_cached_on_its_own(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    svc = service(tmp_path, database, one)
    run(svc.search("query", 1))
    run(svc.search("query", 2))
    run(svc.search("query", 1, pages={"one": 2}))
    run(svc.search("query", 2, pages={"one": 2}))
    assert one.offsets == [0, 50], "page one and page two are asked once each"
    assert ResultCache.key("one", "q", 50, 0) != ResultCache.key("one", "q", 50, 50)


def test_a_cached_page_keeps_its_more_flag(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    svc = service(tmp_path, database, one)
    run(svc.search("query", 1))
    again = run(svc.search("query", 2))
    assert again.more == {"one": True}


def test_an_adapter_that_cannot_tell_is_taken_at_its_word_by_the_page_size(tmp_path, database):
    class Blind(FakeAdapter):
        def search(self, query, limit, deadline, offset=0):
            return list(self.results)[offset : offset + limit]  # a plain list: no `more`

    full = Blind(spec_for("full"), many("full", 50))
    short = Blind(spec_for("short"), many("short", 49))
    outcome = run(service(tmp_path, database, full, short).search("query", 1))
    assert outcome.more == {"full": True, "short": False}


def test_an_adapters_own_more_wins_over_the_page_size(tmp_path, database):
    class Skipping(FakeAdapter):
        """It dropped unusable entries: a short page, but the source has more."""

        def search(self, query, limit, deadline, offset=0):
            return SearchList(list(self.results)[:3], more=True)

    outcome = run(
        service(tmp_path, database, Skipping(spec_for("one"), many("one", 3))).search("query", 1)
    )
    assert outcome.more == {"one": True}


def test_a_source_that_failed_has_no_more_entry_and_a_warning(tmp_path, database):
    from ytp.search.base import SourceError

    one = FakeAdapter(spec_for("one"), many("one", 120))
    bad = FakeAdapter(spec_for("bad"), error=SourceError("Bad is down"))
    outcome = run(service(tmp_path, database, one, bad).search("query", 1))
    assert set(outcome.more) == {"one"}
    assert outcome.warnings == [{"source": "bad", "message": "Bad is down"}]


def test_the_answer_dict_carries_more_and_capped(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 5))
    body = run(service(tmp_path, database, one).search("query", 1)).as_dict()
    assert body["more"] == {"one": False}
    assert body["capped"] == {"one": False}
    assert set(body) == {"results", "warnings", "sources", "more", "capped", "total"}


# --- the cap ----------------------------------------------------------------------------------


def test_the_cap_of_500_hits_stops_the_paging_at_page_ten(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 800))
    svc = service(tmp_path, database, one)
    ninth = run(svc.search("query", 1, pages={"one": 9}))
    assert (ninth.more, ninth.capped) == ({"one": True}, {"one": False})
    tenth = run(svc.search("query", 1, pages={"one": 10}))
    assert ids(tenth)[0] == "id0450"
    assert ids(tenth)[-1] == "id0499"
    assert tenth.more == {"one": False}
    assert tenth.capped == {"one": True}, "the source has more; the cap says no"


def test_a_source_with_exactly_500_hits_is_not_called_capped(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 500))
    tenth = run(service(tmp_path, database, one).search("query", 1, pages={"one": 10}))
    assert (tenth.more, tenth.capped) == ({"one": False}, {"one": False})


def test_a_source_may_lower_the_cap_and_no_request_goes_past_it(tmp_path, database):
    low = FakeAdapter(spec_for("low", max_hits=100), many("low", 300))
    svc = service(tmp_path, database, low)
    second = run(svc.search("query", 1, pages={"low": 2}))
    assert (second.more, second.capped) == ({"low": False}, {"low": True})
    third = run(svc.search("query", 1, pages={"low": 3}))
    assert third.results == []
    assert third.more == {"low": False}
    assert low.offsets == [50], "page three is past the cap: the source is not asked"


@pytest.mark.parametrize("hits", [0, 501, -1])
def test_a_spec_cap_is_one_to_five_hundred(hits):
    with pytest.raises(ValueError, match="max_hits"):
        SourceSpec(
            name="x", label="X", homepage="h", api_docs="a", legal_basis="l", terms_url="t",
            rate_limit_per_second=1.0, user_agent="u", allowed_hosts=("x.example",),
            kinds=("direct",), default_target="movies", max_hits=hits,
        )  # fmt: skip


# --- the page parameter -----------------------------------------------------------------------


@pytest.mark.parametrize("page", [0, -1, 11, 10**6, True, "2", 1.5, None])
def test_a_page_outside_one_to_ten_or_not_a_whole_number_is_refused(tmp_path, database, page):
    one = FakeAdapter(spec_for("one"), many("one", 5))
    with pytest.raises(InvalidPage):
        run(service(tmp_path, database, one).search("query", 1, pages={"one": page}))
    assert one.calls == 0


def test_a_page_for_an_unknown_or_unasked_source_is_refused(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 5))
    two = FakeAdapter(spec_for("two"), many("two", 5))
    svc = service(tmp_path, database, one, two)
    with pytest.raises(UnknownSource):
        run(svc.search("query", 1, pages={"nope": 2}))
    with pytest.raises(InvalidPage, match="not asked"):
        run(svc.search("query", 1, sources=["one"], pages={"two": 2}))
    assert (one.calls, two.calls) == (0, 0)


# --- the rate limit while a client loads all --------------------------------------------------


def test_loading_all_ten_pages_keeps_the_sources_rate_limit(tmp_path, database):
    """The page asks page after page; each is its own request through the one token bucket, so
    a source with one request per second sees at most one per second, however fast we ask."""
    clock = FakeClock()
    stamps: list[float] = []

    class Timed(FakeAdapter):
        def search(self, query, limit, deadline, offset=0):
            stamps.append(clock.now)
            return super().search(query, limit, deadline, offset)

    one = Timed(spec_for("one", rate_limit_per_second=1.0, burst=1), many("one", 800))
    svc = service(tmp_path, database, one, clock=clock, sleep=clock.sleep)
    loaded = []
    for page in range(1, MAX_PAGES + 1):
        outcome = run(svc.search("query", 1, pages={"one": page}))
        loaded.extend(ids(outcome))
        if not outcome.more["one"]:
            break
    assert len(loaded) == 500
    assert len(set(loaded)) == 500
    assert len(stamps) == 10
    gaps = [later - earlier for earlier, later in itertools.pairwise(stamps)]
    assert min(gaps) >= 1.0 - 1e-9, gaps


def test_a_cached_page_costs_no_request_and_no_token(tmp_path, database):
    clock = FakeClock()
    one = FakeAdapter(spec_for("one", rate_limit_per_second=0.01, burst=1), many("one", 120))
    svc = service(tmp_path, database, one, clock=clock, sleep=clock.sleep)
    assert run(svc.search("query", 1)).results
    assert run(svc.search("query", 1)).results, "the same page again comes from the cache"
    assert one.calls == 1


# --- the routes -------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


def install(client, *adapters):
    app = client.app
    svc = SearchService(
        fake_registry(*adapters), app.state.settings, lambda: app.state.db, context(),
        source_timeout=5.0,
    )  # fmt: skip
    app.state.search = svc
    return svc


def test_the_route_takes_a_page_per_source_and_answers_more_and_capped(client):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    two = FakeAdapter(spec_for("two"), many("two", 30))
    install(client, one, two)
    first = client.post("/api/search", json={"query": "big buck"}).json()
    assert first["more"] == {"one": True, "two": False}
    assert first["capped"] == {"one": False, "two": False}
    assert len(first["results"]) == 50 + 30
    second = client.post(
        "/api/search", json={"query": "big buck", "sources": ["one"], "page": {"one": 2}}
    ).json()
    assert [hit["item_id"] for hit in second["results"]][:2] == ["id0050", "id0051"]
    assert second["sources"] == ["one"]
    assert second["more"] == {"one": True}
    last = client.post(
        "/api/search", json={"query": "big buck", "sources": ["one"], "page": {"one": 3}}
    ).json()
    assert len(last["results"]) == 20
    assert last["more"] == {"one": False}


@pytest.mark.parametrize(
    "page",
    [
        {"one": 0}, {"one": 11}, {"one": -3}, {"one": "2"}, {"one": 2.5}, {"one": True},
        {"one": None}, {"one": [2]}, {"nope": 2}, {"two": 2}, [1], "2", 2,
    ],
)  # fmt: skip
def test_a_bad_page_is_a_422_and_no_source_is_asked(client, page):
    one = FakeAdapter(spec_for("one"), many("one", 5))
    two = FakeAdapter(spec_for("two"), many("two", 5))
    install(client, one, two)
    answer = client.post(
        "/api/search", json={"query": "big buck", "sources": ["one"], "page": page}
    )
    assert answer.status_code == 422, answer.text
    assert (one.calls, two.calls) == (0, 0)


def test_too_many_pages_entries_are_refused_and_extra_fields_still_are(client):
    install(client, FakeAdapter(spec_for("one"), many("one", 5)))
    crowd = {f"s{n}": 1 for n in range(33)}
    assert client.post("/api/search", json={"query": "big buck", "page": crowd}).status_code == 422
    extra = {"query": "big buck", "offset": 50}
    assert client.post("/api/search", json=extra).status_code == 422


def test_the_page_alone_does_not_skip_the_one_search_per_account_rule(client):
    # The rule is the service's, tested in test_search_service; the route only passes the page on.
    one = FakeAdapter(spec_for("one"), many("one", 120))
    svc = install(client, one)
    assert client.post("/api/search", json={"query": "ab", "page": {"one": 2}}).status_code == 200
    assert svc._busy == set(), "the account is free again after the request"


def test_the_log_line_names_the_pages_but_never_the_query(client, caplog):
    install(client, FakeAdapter(spec_for("one"), many("one", 120)))
    with caplog.at_level(logging.INFO, logger="ytp.search.service"):
        client.post(
            "/api/search",
            json={"query": "geheimes stichwort", "sources": ["one"], "page": {"one": 2}},
        )
    lines = [json.dumps(JsonFormatter().format(record)) for record in caplog.records]
    text = " ".join(lines)
    assert "geheimes" not in text
    assert "stichwort" not in text
    record = next(record for record in caplog.records if record.getMessage() == "search")
    assert record.pages == {"one": 2}


# --- the total of the whole query (#104) -------------------------------------------------------


def test_the_total_an_adapter_reports_is_passed_through_per_source(tmp_path, database):
    counted = FakeAdapter(spec_for("counted"), many("counted", 120), total=1234)
    silent = FakeAdapter(spec_for("silent"), many("silent", 5))
    outcome = run(service(tmp_path, database, counted, silent).search("query", 1))
    assert outcome.total == {"counted": 1234, "silent": None}
    assert outcome.as_dict()["total"] == {"counted": 1234, "silent": None}


def test_an_adapter_that_returns_a_plain_list_has_no_total(tmp_path, database):
    class Plain(FakeAdapter):
        def search(self, query, limit, deadline, offset=0):
            return list(self.results)[offset : offset + limit]

    plain = Plain(spec_for("one"), many("one", 5))
    outcome = run(service(tmp_path, database, plain).search("query", 1))
    assert outcome.total == {"one": None}


@pytest.mark.parametrize("value", [-1, True, False, "120", 1.5, [120], {"n": 1}, float("nan")])
def test_an_unusable_total_is_dropped_not_shown(tmp_path, database, value):
    one = FakeAdapter(spec_for("one"), many("one", 5), total=value)
    outcome = run(service(tmp_path, database, one).search("query", 1))
    assert outcome.total == {"one": None}


def test_a_total_of_zero_is_a_total(tmp_path, database):
    one = FakeAdapter(spec_for("one"), [], total=0)
    assert run(service(tmp_path, database, one).search("query", 1)).total == {"one": 0}


def test_a_cached_page_keeps_its_total(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120), total=120)
    svc = service(tmp_path, database, one)
    run(svc.search("query", 1))
    again = run(svc.search("query", 2))
    assert one.calls == 1, "the second answer came from the cache"
    assert again.total == {"one": 120}


def test_a_source_that_failed_has_no_total_entry(tmp_path, database):
    from ytp.search.base import SourceError

    one = FakeAdapter(spec_for("one"), many("one", 5), total=5)
    bad = FakeAdapter(spec_for("bad"), error=SourceError("Bad is down"))
    outcome = run(service(tmp_path, database, one, bad).search("query", 1))
    assert outcome.total == {"one": 5}


def test_the_route_answers_the_total_on_every_page(client):
    one = FakeAdapter(spec_for("one"), many("one", 120), total=120)
    two = FakeAdapter(spec_for("two"), many("two", 30))
    install(client, one, two)
    first = client.post("/api/search", json={"query": "big buck"}).json()
    assert first["total"] == {"one": 120, "two": None}
    second = client.post(
        "/api/search", json={"query": "big buck", "sources": ["one"], "page": {"one": 2}}
    ).json()
    assert second["total"] == {"one": 120}


def test_counting_costs_no_extra_request(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120), total=120)
    run(service(tmp_path, database, one).search("query", 1))
    assert one.calls == 1
