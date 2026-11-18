"""The snappy search (#142): source-by-source delivery, 10 then +25 from the same cached page,
the YouTube first page and the prewarm hook. No network: the fakes of tests/helpers/fake_search.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.helpers.app import ENV, started_client
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from ytp.config import Settings
from ytp.db import Database
from ytp.search.service import SOURCE_TIMEOUT, SearchBusy, SearchService


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def service(tmp_path, database, *adapters, **kwargs):
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    settings = Settings.from_env({**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config)})
    timeout = kwargs.pop("source_timeout", 5.0)
    return SearchService(
        fake_registry(*adapters),
        settings,
        lambda: database,
        context(),
        source_timeout=timeout,
        **kwargs,
    )


@pytest.fixture
def database(tmp_path):
    db = Database.open(tmp_path / "app.db")
    yield db
    db.close()


def many(source: str, count: int, **extra):
    return [
        result(source, f"id{number:04d}", f"{source} {number}", **extra) for number in range(count)
    ]


def events(stream):
    async def collect():
        found = []
        async for line in stream.events():
            found.append(json.loads(line))
        return found

    return asyncio.run(collect())


def source_events(items):
    return [item for item in items if item["type"] == "source"]


def test_the_fast_source_is_delivered_before_the_slow_one(tmp_path, database):
    fast = FakeAdapter(spec_for("fast"), [result("fast", "a")])
    slow = FakeAdapter(spec_for("slow"), [result("slow", "b")], delay=0.4)
    stream = service(tmp_path, database, fast, slow).open_stream("bunny", 1)
    found = events(stream)
    assert found[0]["type"] == "start"
    order = [item["source"] for item in source_events(found)]
    assert order == ["fast", "slow"]
    assert found[-1] == {"type": "done", "results": 2, "failed": []}


def test_a_slow_source_becomes_its_own_warning_event(tmp_path, database):
    fast = FakeAdapter(spec_for("fast"), [result("fast", "a")])
    slow = FakeAdapter(spec_for("slow"), [result("slow", "b")], delay=1.5, honour_deadline=False)
    stream = service(tmp_path, database, fast, slow, source_timeout=0.1).open_stream("bunny", 1)
    found = events(stream)
    by_source = {item["source"]: item for item in source_events(found)}
    assert by_source["fast"]["results"][0]["item_id"] == "a"
    assert "did not answer within" in by_source["slow"]["warning"]
    assert found[-1]["failed"] == ["slow"]


def test_an_abandoned_stream_slot_expires_and_a_broken_stream_releases_it(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 20))
    clock = FakeClock()
    svc = service(tmp_path, database, one, clock=clock, sleep=clock.sleep)
    abandoned = svc.open_stream("bunny", 7)
    with pytest.raises(SearchBusy):
        svc.open_stream("bunny", 7)
    # A response that was never iterated must not block the account for ever.
    clock.now += SOURCE_TIMEOUT + 11.0
    fresh = svc.open_stream("bunny", 7)
    fresh.close()
    abandoned.close()  # the old generation must not release the fresh slot
    svc.open_stream("bunny", 7).close()

    # A stream that breaks off after its first event releases the slot in the generator's finally.
    async def first_event_then_close():
        stream = svc.open_stream("bunny", 7)
        lines = stream.events()
        await lines.__anext__()
        await lines.aclose()

    asyncio.run(first_event_then_close())
    svc.open_stream("bunny", 7).close()


def test_one_initial_search_but_its_slices_are_the_same_search(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 80))
    svc = service(tmp_path, database, one)
    stream = svc.open_stream("bunny", 7)
    with pytest.raises(SearchBusy):
        svc.open_stream("bunny", 7)
    # A slice of the same query is allowed while the stream holds the account; a slice of another
    # query is not another search.
    outcome = asyncio.run(svc.slice("bunny", 7, sources=["one"], offset=10, limit=25))
    assert [hit["item_id"] for hit in outcome.results][:2] == ["id0010", "id0011"]
    with pytest.raises(SearchBusy):
        asyncio.run(svc.slice("other", 7, sources=["one"], offset=10, limit=25))
    stream.close()
    svc.open_stream("bunny", 7).close()


def test_ten_then_25_come_from_one_cached_source_page(tmp_path, database):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    svc = service(tmp_path, database, one)
    first = source_events(events(svc.open_stream("bunny", 1)))[0]
    assert len(first["results"]) == 10
    assert first["results"][0]["item_id"] == "id0000"
    assert first["more"] is True

    more = asyncio.run(svc.slice("bunny", 1, sources=["one"], offset=10, limit=25))
    assert [hit["item_id"] for hit in more.results[:2]] == ["id0010", "id0011"]
    assert len(more.results) == 25
    assert one.offsets == [0], "the +25 slice is taken from the cached 50-hit page"

    next_page = asyncio.run(svc.slice("bunny", 1, sources=["one"], offset=35, limit=25))
    assert [hit["item_id"] for hit in next_page.results[:2]] == ["id0035", "id0036"]
    assert one.offsets == [0, 50], "only the slice that runs past the page asks the source again"


class RecordingLimits(FakeAdapter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.limits: list[tuple[int, int]] = []

    def search(self, query, limit, deadline, offset=0):
        self.limits.append((limit, offset))
        return super().search(query, limit, deadline, offset)


def test_youtube_asks_ten_first_then_a_larger_n_once(tmp_path, database):
    tube = RecordingLimits(spec_for("youtube", max_hits=100), many("youtube", 120))
    svc = service(tmp_path, database, tube)
    first = source_events(events(svc.open_stream("bunny", 1)))[0]
    assert len(first["results"]) == 10
    assert tube.limits == [(10, 0)]

    asyncio.run(svc.slice("bunny", 1, sources=["youtube"], offset=10, limit=25))
    assert tube.limits == [(10, 0), (50, 0)]

    asyncio.run(svc.slice("bunny", 1, sources=["youtube"], offset=35, limit=25))
    assert tube.limits == [(10, 0), (50, 0), (100, 0)]


def test_the_first_ten_are_offered_to_the_background_warmer(tmp_path, database):
    picture = "https://img.example/a.png"
    hits = [
        result(
            "pics",
            f"id{number:02d}",
            thumbnail_url=f"{picture}?{number}",
            **{"description": ""},
        )
        for number in range(12)
    ]
    adapter = FakeAdapter(spec_for("pics", thumbnail_hosts=("img.example",)), results=hits)
    warmed: list[tuple[str, list[str]]] = []
    svc = service(tmp_path, database, adapter)
    svc.set_thumb_prewarm(lambda source, ids: warmed.append((source, ids)))
    events(svc.open_stream("bunny", 1))
    assert warmed == [("pics", [f"id{number:02d}" for number in range(10)])]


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


def test_the_route_streams_ndjson_for_the_page_and_slices_later(client):
    one = FakeAdapter(spec_for("one"), many("one", 120))
    two = FakeAdapter(spec_for("two"), many("two", 30))
    install(client, one, two)
    answer = client.post(
        "/api/search",
        json={"query": "big buck"},
        headers={"Accept": "application/x-ndjson"},
    )
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("application/x-ndjson")
    found = [json.loads(line) for line in answer.text.splitlines() if line.strip()]
    assert found[0]["type"] == "start"
    assert found[0]["sources"] == ["one", "two"]
    by_source = {item["source"]: item for item in source_events(found)}
    assert len(by_source["one"]["results"]) == len(by_source["two"]["results"]) == 10
    assert found[-1]["type"] == "done"

    more = client.post(
        "/api/search/slice",
        json={"query": "big buck", "sources": ["one"], "offset": 10, "limit": 25},
    )
    assert more.status_code == 200
    body = more.json()
    assert [hit["item_id"] for hit in body["results"]][:2] == ["id0010", "id0011"]
    assert body["more"] == {"one": True}
    assert one.offsets == [0], "the slice came from the cached first page"


def test_the_slice_route_refuses_a_bad_offset_and_limit(client):
    install(client, FakeAdapter(spec_for("one"), many("one", 5)))
    for body in (
        {"query": "big buck", "offset": -1},
        {"query": "big buck", "offset": True},
        {"query": "big buck", "limit": 0},
        {"query": "big buck", "limit": 51},
        {"query": "big buck", "limit": "25"},
        {"query": "big buck", "page": {"one": 2}},
    ):
        answer = client.post("/api/search/slice", json=body)
        assert answer.status_code == 422, (body, answer.text)
