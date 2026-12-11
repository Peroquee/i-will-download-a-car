"""The sources a user last searched with (issue #159): kept per account on the server, saved when
a search is submitted, handed out as `last_selected` with the sources list. Fake sources only."""

from __future__ import annotations

import json

import pytest

from tests.helpers.accounts_app import client_for, people, running
from tests.helpers.app import started_client
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, result, spec_for
from ytp import db as dbmod
from ytp import search_choice
from ytp.search.service import SearchService

NDJSON = {"Accept": "application/x-ndjson"}


def install(client, *names: str, off: tuple[str, ...] = ()) -> SearchService:
    adapters = [
        FakeAdapter(spec_for(name, enabled_by_default=name not in off), [result(name, "a")])
        for name in (*names, *off)
    ]
    app = client.app
    service = SearchService(
        fake_registry(*adapters), app.state.settings, lambda: app.state.db, context()
    )
    app.state.search = service
    return service


def last(who) -> list[str]:
    answer = who.get("/api/search/sources")
    assert answer.status_code == 200
    return answer.json()["last_selected"]


@pytest.fixture
def client(tmp_path):
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


def test_a_user_who_has_not_searched_has_nothing_selected(client):
    install(client, "one", "two")
    assert last(client) == []


@pytest.mark.parametrize("headers", [{}, NDJSON], ids=["json", "ndjson"])
def test_a_submitted_search_is_remembered_in_the_order_of_the_list(client, headers):
    install(client, "one", "two", "three")
    answer = client.post(
        "/api/search", json={"query": "bunny", "sources": ["three", "one"]}, headers=headers
    )
    assert answer.status_code == 200
    assert last(client) == ["one", "three"]
    client.post("/api/search", json={"query": "bunny", "sources": ["two"]}, headers=headers)
    assert last(client) == ["two"], "the last submit wins"


def test_a_search_without_a_source_list_changes_nothing(client):
    install(client, "one", "two")
    client.post("/api/search", json={"query": "bunny", "sources": ["two"]})
    assert client.post("/api/search", json={"query": "bunny"}).status_code == 200
    assert last(client) == ["two"]


def test_the_next_page_of_a_search_does_not_save(client):
    install(client, "one", "two")
    client.post("/api/search", json={"query": "bunny", "sources": ["one"]})
    answer = client.post("/api/search/slice", json={"query": "bunny", "sources": ["two"]})
    assert answer.status_code == 200
    assert last(client) == ["one"], "only a submitted search is a choice"


@pytest.mark.parametrize("headers", [{}, NDJSON], ids=["json", "ndjson"])
def test_an_empty_list_is_a_400_and_keeps_the_choice(client, headers):
    install(client, "one", "two")
    client.post("/api/search", json={"query": "bunny", "sources": ["one"]})
    answer = client.post("/api/search", json={"query": "bunny", "sources": []}, headers=headers)
    assert answer.status_code == 400
    assert "at least one source" in answer.json()["detail"]
    slice_answer = client.post("/api/search/slice", json={"query": "bunny", "sources": []})
    assert slice_answer.status_code == 400
    assert last(client) == ["one"]


@pytest.mark.parametrize(
    "body",
    [
        {"query": "x", "sources": ["nope"]},
        {"query": "bunny", "sources": ["one", "nope"]},
        {"query": "b", "sources": ["one"]},
    ],
)
def test_a_refused_search_saves_nothing(client, body):
    install(client, "one", "two")
    client.post("/api/search", json={"query": "bunny", "sources": ["two"]})
    assert client.post("/api/search", json=body).status_code == 422
    assert last(client) == ["two"]


def test_a_source_switched_off_later_is_not_offered_as_chosen_until_it_is_back(client):
    service = install(client, "one", "two", "three")
    client.post("/api/search", json={"query": "bunny", "sources": ["one", "two"]})
    service.set_enabled("two", False)
    assert last(client) == ["one"], "a switched-off source is not offered as chosen"
    service.set_enabled("two", True)
    assert last(client) == ["one", "two"], "switched on again: it is still the user's choice"


def test_stored_names_that_are_not_registered_are_dropped_and_new_sources_start_unticked(client):
    install(client, "one", "two")
    db = client.app.state.db
    with db.transaction() as conn:
        conn.execute(
            "UPDATE accounts SET search_sources = ? WHERE id = ?",
            (json.dumps(["gone", "one", 7, None]), 1),
        )
    assert last(client) == ["one"], "removed names and junk are dropped, 'two' was never chosen"
    install(client, "one", "two", "newcomer")
    assert last(client) == ["one"]


@pytest.mark.parametrize("stored", ["", "not json", "{}", '"one"', "null", "[]"])
def test_a_broken_stored_value_means_nothing_selected(client, stored):
    install(client, "one")
    with client.app.state.db.transaction() as conn:
        conn.execute("UPDATE accounts SET search_sources = ? WHERE id = 1", (stored,))
    assert last(client) == []


@pytest.mark.real_auth
def test_two_users_do_not_see_each_others_choice(tmp_path):
    with running(tmp_path) as app_client:
        install(app_client, "one", "two", "three")
        who = people(app_client)
        who.alice.post("/api/search", json={"query": "bunny", "sources": ["one"]})
        who.bob.post("/api/search", json={"query": "bunny", "sources": ["two", "three"]})
        assert last(who.alice) == ["one"]
        assert last(who.bob) == ["two", "three"]
        assert last(who.admin) == []
        who.alice.post("/api/search", json={"query": "bunny", "sources": ["three"]})
        assert last(who.alice) == ["three"]
        assert last(who.bob) == ["two", "three"]


@pytest.mark.real_auth
def test_the_choice_follows_the_user_to_another_browser(tmp_path):
    with running(tmp_path) as app_client:
        install(app_client, "one", "two")
        who = people(app_client)
        who.alice.post("/api/search", json={"query": "bunny", "sources": ["two"]})
        fresh = client_for(app_client, "alice")
        assert last(fresh) == ["two"]
        assert app_client.get("/api/search/sources").status_code == 401


def test_the_store_writes_only_when_the_choice_changed(client):
    install(client, "one", "two")
    db = client.app.state.db
    search_choice.save(db, 1, ["two", "one", "two"])
    assert search_choice.load(db, 1, ["one", "two"]) == ["one", "two"]
    changes = db.query("SELECT total_changes() AS n")[0]["n"]
    search_choice.save(db, 1, ["two", "one"])
    assert db.query("SELECT total_changes() AS n")[0]["n"] == changes
    search_choice.save(db, 1, [])
    assert search_choice.load(db, 1, ["one", "two"]) == ["one", "two"], "empty never wipes"
    assert search_choice.load(db, 99, ["one"]) == [], "no such account"


def test_0033_adds_a_nullable_column_and_leaves_the_accounts_alone(tmp_path):
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version <= 32])
    conn.execute(
        "INSERT INTO accounts (username, password_hash, role) VALUES ('alice', 'x', 'user')"
    )
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 33]) == [
        "0033_search_source_choice.sql"
    ]
    row = conn.execute("SELECT username, search_sources FROM accounts").fetchone()
    assert (row["username"], row["search_sources"]) == ("alice", None)
