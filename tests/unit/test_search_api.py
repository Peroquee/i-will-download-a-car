"""The search routes (issue #88): sources, search and the admin's switches, against fake adapters
hung on `app.state.search`. No network, no real source."""

from __future__ import annotations

import threading
import time

import pytest

from tests.helpers.accounts_app import people, running
from tests.helpers.app import started_client
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from ytp import search
from ytp.search.base import SourceError
from ytp.search.service import SearchService


def install(client, *adapters: FakeAdapter, timeout: float = 5.0) -> SearchService:
    """Replace the app's real-registry service with one over these fake adapters."""
    app = client.app
    service = SearchService(
        fake_registry(*adapters),
        app.state.settings,
        lambda: app.state.db,
        context(),
        source_timeout=timeout,
    )
    app.state.search = service
    return service


@pytest.fixture
def client(tmp_path):
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


# --- the sources ---------------------------------------------------------------------------


def test_the_sources_list_has_what_the_page_needs_and_nothing_internal(client):
    install(
        client,
        FakeAdapter(spec_for("archive", kinds=("torrent", "direct"))),
        FakeAdapter(spec_for("tube", enabled_by_default=False, kinds=("youtube",))),
    )
    answer = client.get("/api/search/sources")
    assert answer.status_code == 200
    assert answer.json() == {
        "sources": [
            {
                "name": "archive",
                "label": "Archive",
                "homepage": "https://archive.example/",
                "enabled": True,
                "enabled_by_default": True,
                "kinds": ["torrent", "direct"],
                "allowed_hosts": ["archive.example", "cdn.example"],
                "default_target": "movies",
            },
            {
                "name": "tube",
                "label": "Tube",
                "homepage": "https://tube.example/",
                "enabled": False,
                "enabled_by_default": False,
                "kinds": ["youtube"],
                "allowed_hosts": ["tube.example", "cdn.example"],
                "default_target": "movies",
            },
        ]
    }
    assert "user_agent" not in answer.text
    assert "legal_basis" not in answer.text


def test_the_real_app_starts_with_its_registered_sources(client):
    sources = client.get("/api/search/sources").json()["sources"]
    assert [source["name"] for source in sources] == list(search.names())
    by_name = {source["name"]: source for source in sources}
    assert {"internet_archive", "mediathekview", "youtube"} <= set(by_name)
    assert by_name["internet_archive"]["homepage"] == "https://archive.org"
    assert by_name["internet_archive"]["allowed_hosts"] == ["archive.org"]
    assert by_name["internet_archive"]["kinds"] == ["torrent", "direct"]
    assert by_name["mediathekview"]["enabled"] is True
    assert by_name["mediathekview"]["kinds"] == ["direct"]
    youtube = by_name["youtube"]
    assert youtube["enabled"] is False
    assert youtube["kinds"] == ["youtube"]

    # With every registered source switched off there is nothing to ask.
    service = client.app.state.search
    for name in service.names:
        service.set_enabled(name, False)
    answer = client.post("/api/search", json={"query": "anything"})
    assert answer.status_code == 503
    assert "switched on" in answer.json()["detail"]

    # A fake registry with nothing in it lists no source and refuses a search too.
    install(client)
    assert client.get("/api/search/sources").json() == {"sources": []}
    answer = client.post("/api/search", json={"query": "anything"})
    assert answer.status_code == 503
    assert "switched on" in answer.json()["detail"]


# --- the search ----------------------------------------------------------------------------


def test_a_search_answers_results_and_warnings_in_the_documented_shape(client):
    one = FakeAdapter(spec_for("one"), [result("one", "a", "Big Buck Bunny", licence="CC BY 3.0")])
    two = FakeAdapter(spec_for("two"), error=SourceError("Two is down"))
    install(client, one, two)
    answer = client.post("/api/search", json={"query": "big buck bunny"})
    assert answer.status_code == 200
    body = answer.json()
    assert body["sources"] == ["one", "two"]
    assert body["warnings"] == [{"source": "two", "message": "Two is down"}]
    assert body["results"] == [
        {
            "source": "one",
            "item_id": "a",
            "title": "Big Buck Bunny",
            "page_url": "https://one.example/details/a",
            "size_bytes": None,
            "duration_s": None,
            "licence": "CC BY 3.0",
            "kind": "direct",
            "suggested_target": "movies",
            "suggested_metadata": {},
        }
    ]
    assert one.queries == ["big buck bunny"]


def test_seeders_are_passed_through_and_kept_by_the_cache(client):
    hit = result("one", "a", "A torrent", kind="torrent", seeders=42, leechers=7)
    one = FakeAdapter(spec_for("one", kinds=("torrent",)), [hit])
    install(client, one)

    first = client.post("/api/search", json={"query": "bunny"}).json()["results"][0]
    assert (first["seeders"], first["leechers"]) == (42, 7)
    assert one.calls == 1

    again = client.post("/api/search", json={"query": "bunny"}).json()["results"][0]
    assert (again["seeders"], again["leechers"]) == (42, 7)
    assert one.calls == 1, "the second search came from the service cache"


def test_only_the_named_sources_are_asked(client):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    two = FakeAdapter(spec_for("two"), [result("two", "b")])
    install(client, one, two)
    answer = client.post("/api/search", json={"query": "bunny", "sources": ["two"]})
    assert answer.status_code == 200
    assert [r["item_id"] for r in answer.json()["results"]] == ["b"]
    assert one.calls == 0


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({"query": "a"}, "at least 2"),
        ({"query": "x" * 121}, "at most 120"),
        ({"query": "line\nbreak"}, "cannot be printed"),
        ({"query": "bunny", "sources": ["nope"]}, "unknown search source 'nope'"),
    ],
)
def test_a_bad_query_or_an_unknown_source_is_a_422_and_nobody_is_asked(client, body, fragment):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    install(client, one)
    answer = client.post("/api/search", json=body)
    assert answer.status_code == 422
    assert fragment in answer.json()["detail"]
    assert one.calls == 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": 5},
        {"query": ["a", "b"]},
        {"query": "bunny", "sources": "one"},
        {"query": "bunny", "sources": [1]},
        {"query": "bunny", "extra": True},
        {"query": "bunny", "sources": ["one"] * 33},
    ],
)
def test_a_body_of_the_wrong_shape_is_a_422(client, body):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    install(client, one)
    assert client.post("/api/search", json=body).status_code == 422
    assert one.calls == 0


def test_with_every_source_off_the_search_is_a_503(client):
    one = FakeAdapter(spec_for("one"), [result("one", "a")])
    service = install(client, one)
    service.set_enabled("one", False)
    answer = client.post("/api/search", json={"query": "bunny"})
    assert answer.status_code == 503
    assert one.calls == 0


def test_a_second_search_of_the_same_account_is_a_429_while_the_first_runs(client):
    slow = FakeAdapter(spec_for("slow"), [result("slow", "a")], delay=0.6)
    install(client, slow)
    answers: list[int] = []

    def first():
        answers.append(client.post("/api/search", json={"query": "bunny"}).status_code)

    thread = threading.Thread(target=first)
    thread.start()
    deadline = time.monotonic() + 2
    while slow.calls == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    second = client.post("/api/search", json={"query": "bunny again"})
    thread.join()
    assert second.status_code == 429
    assert "still running" in second.json()["detail"]
    assert answers == [200]
    assert client.post("/api/search", json={"query": "bunny"}).status_code == 200


# --- the switches: everyone may search, only an admin may switch --------------------------


@pytest.mark.real_auth
def test_every_account_may_list_and_search_but_only_an_admin_may_switch(tmp_path):
    with running(tmp_path) as app_client:
        one = FakeAdapter(spec_for("one"), [result("one", "a")])
        off = FakeAdapter(spec_for("off", enabled_by_default=False), [result("off", "b")])
        install(app_client, one, off)
        who = people(app_client)

        assert who.alice.get("/api/search/sources").status_code == 200
        found = who.alice.post("/api/search", json={"query": "bunny"})
        assert found.status_code == 200
        assert [r["source"] for r in found.json()["results"]] == ["one"]

        refused = who.alice.patch("/api/settings/search", json={"source": "off", "enabled": True})
        assert refused.status_code == 403
        assert "admin" in refused.json()["detail"]
        assert not app_client.app.state.search.enabled("off"), "nothing changed"

        switched = who.admin.patch("/api/settings/search", json={"source": "off", "enabled": True})
        assert switched.status_code == 200
        assert [s["enabled"] for s in switched.json()["sources"]] == [True, True]
        found = who.bob.post("/api/search", json={"query": "bunny"})
        assert [r["source"] for r in found.json()["results"]] == ["one", "off"]

        switched = who.admin.patch("/api/settings/search", json={"source": "one", "enabled": False})
        assert [s["enabled"] for s in switched.json()["sources"]] == [False, True]

        anonymous = app_client.post("/api/search", json={"query": "bunny"})
        assert anonymous.status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"source": "nope", "enabled": True},
        {"source": "one"},
        {"source": "one", "enabled": "yes"},
        {"source": 1, "enabled": True},
        {"source": "one", "enabled": True, "url": "https://evil.example"},
    ],
)
def test_a_bad_switch_is_a_422_and_changes_nothing(client, body):
    service = install(client, FakeAdapter(spec_for("one")))
    answer = client.patch("/api/settings/search", json=body)
    assert answer.status_code == 422
    assert service.enabled("one")


def test_a_switch_survives_a_new_service_over_the_same_database(client):
    service = install(client, FakeAdapter(spec_for("one")))
    client.patch("/api/settings/search", json={"source": "one", "enabled": False})
    again = install(client, FakeAdapter(spec_for("one")))
    assert again is not service
    assert again.enabled_names() == []


def test_without_a_database_the_switch_is_a_503(client):
    install(client, FakeAdapter(spec_for("one")))
    client.app.state.db = None
    answer = client.patch("/api/settings/search", json={"source": "one", "enabled": False})
    assert answer.status_code == 503
