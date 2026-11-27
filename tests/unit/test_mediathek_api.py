# ruff: noqa: E501
"""The Mediathek subscription routes and their rights (issue #154): `ytp.mediathek_api`. The app
is real (login, database, scheduler); the listing is a fake that answers like the API."""

from __future__ import annotations

import pytest

from tests.helpers.accounts_app import ADMIN, add_account, client_for, running
from tests.helpers.app import stop_download_workers
from tests.helpers.mediathek import FakeClient, fixture_items, make_item, source_error
from tests.helpers.mediathek_world import BASE, episodes
from ytp import accounts, backcatalog, mediathek_subscriptions

pytestmark = [pytest.mark.real_auth, pytest.mark.security]

HIT = "HITID0000001"


@pytest.fixture
def app(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        fake = FakeClient(episodes(12))
        fake.hits[HIT] = ("Tatort", "ARD")
        client.app.state.mediathek_client = fake
        client.app.state.mediathek.client = fake
        client.app.state.mediathek_poller.client = fake
        client.fake = fake
        yield client


def who(app, name="alice"):
    return client_for(app, add_account(app, name))


def boss(app):
    return client_for(app, ADMIN)


def subscribe(client, **body):
    return client.post("/api/mediathek", json={"topic": "Tatort", "broadcaster": "ARD", **body})


# --- rights -----------------------------------------------------------------------------------------


def test_every_route_needs_a_login(app):
    nobody = client_for(app, None)
    calls = [
        ("POST", "/api/mediathek/preview"),
        ("POST", "/api/mediathek"),
        ("GET", "/api/mediathek"),
        ("PATCH", "/api/mediathek/1"),
        ("DELETE", "/api/mediathek/1"),
        ("POST", "/api/mediathek/1/poll"),
        ("POST", "/api/mediathek/1/backcatalog/preview"),
        ("POST", "/api/mediathek/1/backcatalog"),
        ("POST", "/api/mediathek/1/backcatalog/pause"),
        ("POST", "/api/mediathek/1/backcatalog/continue"),
        ("POST", "/api/mediathek/1/backcatalog/cancel"),
    ]
    for method, path in calls:
        assert nobody.request(method, path, json={}).status_code == 401, (method, path)


def test_a_user_sees_and_controls_only_the_programmes_they_follow(app):
    alice, bob = who(app, "alice"), who(app, "bob")
    sub = subscribe(alice).json()
    assert [e["id"] for e in alice.get("/api/mediathek").json()["mediathek"]] == [sub["id"]]
    assert bob.get("/api/mediathek").json() == {"mediathek": []}
    for method, path in (
        ("PATCH", f"/api/mediathek/{sub['id']}"),
        ("POST", f"/api/mediathek/{sub['id']}/poll"),
        ("POST", f"/api/mediathek/{sub['id']}/backcatalog/preview"),
        ("POST", f"/api/mediathek/{sub['id']}/backcatalog"),
        ("POST", f"/api/mediathek/{sub['id']}/backcatalog/pause"),
    ):
        assert bob.request(method, path, json={"quality": "low"}).status_code == 404, path
    assert bob.delete(f"/api/mediathek/{sub['id']}").status_code == 404
    entry = boss(app).get("/api/mediathek").json()["mediathek"][0]
    assert entry["followers"] == ["alice"]
    assert entry["follower_count"] == 1


# --- the question and subscribing -----------------------------------------------------------------------


def test_the_question_names_the_broadcasters_and_counts_what_would_be_taken(app):
    app.fake.items = fixture_items("programme_unnumbered.json") + episodes(
        3, channel="SRF", first=300
    )
    answer = who(app).post("/api/mediathek/preview", json={"topic": "Tatort", "broadcaster": "ARD"})
    assert answer.status_code == 200
    body = answer.json()
    assert body["topic"] == "Tatort"
    assert body["count"] == 3
    assert body["listed"] == 11
    assert {b["name"]: b["count"] for b in body["broadcasters"]} == {"ARD": 8, "SRF": 3}
    assert body["truncated"] is False
    assert body["total"] == 11


def test_a_search_hit_gives_the_programme_and_its_broadcaster(app):
    alice = who(app)
    made = alice.post("/api/mediathek", json={"item_id": HIT})
    assert made.status_code == 201
    assert (made.json()["topic"], made.json()["broadcaster"]) == ("Tatort", "ARD")
    anyone = alice.post("/api/mediathek", json={"item_id": HIT, "any_broadcaster": True})
    assert anyone.json()["broadcaster"] == ""
    assert anyone.json()["id"] != made.json()["id"]


def test_a_hit_that_is_gone_from_the_memory_or_has_no_programme_is_422(app):
    alice = who(app)
    for body in ({"item_id": "UNKNOWN00001"}, {"item_id": "not an id!"}, {}, {"topic": "x"}):
        assert alice.post("/api/mediathek", json=body).status_code == 422, body
        assert alice.post("/api/mediathek/preview", json=body).status_code == 422, body


def test_subscribing_makes_the_subscription_with_the_owners_defaults(app):
    made = subscribe(who(app))
    assert made.status_code == 201
    body = made.json()
    assert body["kind"] == "mediathek"
    assert body["title"] == "Tatort"
    assert (body["min_minutes"], body["quality"], body["poll_minutes"]) == (10, "hd", None)
    assert (body["skip_audio_description"], body["skip_sign_language"], body["skip_extras"]) == (
        True,
        True,
        True,
    )
    assert body["skip_words"] == []
    assert body["candidates"] == 0
    assert body["backcatalog"] is None
    assert body["duplicate"] is False
    assert body["following"] is True


def test_the_same_programme_again_joins_it(app):
    alice, bob = who(app, "alice"), who(app, "bob")
    first = subscribe(alice).json()
    again = subscribe(bob)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["id"] == first["id"]
    assert again.json()["other_followers"] == 1
    assert [e["id"] for e in bob.get("/api/mediathek").json()["mediathek"]] == [first["id"]]


def test_subscribing_for_everything_starts_the_run_and_queues_the_first_three(app):
    made = subscribe(who(app), mode="all")
    assert made.status_code == 201
    body = made.json()
    assert body["candidates"] == 12
    assert body["backcatalog"]["status"] == "running"
    assert body["backcatalog"]["total"] == 12
    rows = app.app.state.db.query(
        "SELECT COUNT(*) AS n FROM jobs WHERE backcatalog_run_id IS NOT NULL"
    )
    assert rows[0]["n"] == 3  # the manager ran once: three waiting, as for a channel


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({"min_minutes": -1}, "min_minutes"),
        ({"min_minutes": 601}, "min_minutes"),
        ({"min_minutes": True}, "min_minutes"),
        ({"quality": "ultra"}, "quality"),
        ({"skip_extras": "yes"}, "skip_extras"),
        ({"mode": "some"}, "mode"),
        ({"unknown": 1}, "unknown"),
        ({"skip_words": [f"w{n}" for n in range(21)]}, "at most"),
        ({"skip_words": ["x" * 41]}, "characters"),
    ],
)
def test_bad_choices_are_422(app, body, fragment):
    answer = subscribe(who(app), **body)
    assert answer.status_code == 422
    assert fragment in answer.json()["detail"]


def test_a_bad_interval_is_refused(app):
    alice = who(app)
    for value in (30, 1441, -5, True):
        assert subscribe(alice, poll_minutes=value).status_code in (400, 422), value
    assert subscribe(alice, poll_minutes=0).status_code == 201


def test_the_choices_are_stored_and_used(app):
    alice = who(app)
    body = subscribe(
        alice,
        min_minutes=30,
        skip_extras=False,
        skip_words=["Wiederholung"],
        quality="low",
        poll_minutes=120,
    ).json()
    assert (body["min_minutes"], body["skip_extras"], body["skip_words"], body["quality"], body["poll_minutes"]) == (
        30, False, ["Wiederholung"], "low", 120,
    )  # fmt: skip


def test_a_listing_that_fails_makes_no_subscription_and_says_why(app):
    app.fake.error = source_error("MediathekView did not answer")
    answer = subscribe(who(app))
    assert answer.status_code == 502
    assert answer.json()["kind"] == "source"
    assert boss(app).get("/api/mediathek").json() == {"mediathek": []}


def test_no_more_than_the_limit_of_programmes(app, monkeypatch):
    monkeypatch.setattr(mediathek_subscriptions, "MAX_SUBSCRIPTIONS", 1)
    alice = who(app)
    assert subscribe(alice).status_code == 201
    over = alice.post("/api/mediathek", json={"topic": "Polizeiruf 110", "broadcaster": "ZDF"})
    assert over.status_code == 409


# --- the list ----------------------------------------------------------------------------------------------


def test_the_list_has_what_the_page_shows_and_never_an_address(app):
    alice = who(app)
    subscribe(alice)
    app.fake.items = [make_item("nw00000001", "Neu", published=BASE + 400 * 86400), *app.fake.items]
    entry = alice.get("/api/mediathek").json()["mediathek"][0]
    for key in ("topic", "broadcaster", "last_checked", "next_check", "last_error", "episodes",
                "skipped_by", "backcatalog", "following", "min_minutes", "quality"):  # fmt: skip
        assert key in entry, key
    assert entry["episodes"]["skipped"] == 12
    assert entry["last_error"] is None
    assert entry["next_check"] is not None
    assert entry["last_checked"] is not None
    assert "http" not in str(entry)


def test_a_paused_programme_has_no_next_check(app):
    alice = who(app)
    subscribe(alice, poll_minutes=0)
    assert alice.get("/api/mediathek").json()["mediathek"][0]["next_check"] is None


# --- change, check now, remove --------------------------------------------------------------------------------------


def test_the_settings_can_be_changed_by_a_follower(app):
    alice = who(app)
    sub = subscribe(alice).json()
    answer = alice.patch(
        f"/api/mediathek/{sub['id']}",
        json={
            "min_minutes": 0,
            "skip_audio_description": False,
            "skip_words": [" a  b "],
            "quality": "normal",
            "poll_minutes": None,
            "enabled": False,
        },
    )
    assert answer.status_code == 200
    body = answer.json()
    assert (body["min_minutes"], body["skip_audio_description"], body["skip_words"], body["quality"], body["enabled"]) == (
        0, False, ["a b"], "normal", False,
    )  # fmt: skip


@pytest.mark.parametrize(
    "body",
    [
        {"quality": "ultra"},
        {"min_minutes": 99999},
        {"skip_words": "x"},
        {"poll_minutes": 59},
        {"poll_at": "6:00"},
        {"enabled": "no"},
    ],
)
def test_a_bad_setting_is_400_and_changes_nothing(app, body):
    alice = who(app)
    sub = subscribe(alice).json()
    assert alice.patch(f"/api/mediathek/{sub['id']}", json=body).status_code == 400
    assert alice.get("/api/mediathek").json()["mediathek"][0]["quality"] == "hd"


def test_unknown_fields_and_empty_bodies_are_422(app):
    alice = who(app)
    sub = subscribe(alice).json()
    for body in ({}, {"topic": "Other"}, {"quality": "low", "id": 9}):
        assert alice.patch(f"/api/mediathek/{sub['id']}", json=body).status_code == 422


def test_the_settings_need_the_right_to_change_settings(app):
    alice = who(app)
    sub = subscribe(alice).json()
    accounts.update(app.app.state.db, alice_id(app), can_set_resolution=False)
    assert alice.patch(f"/api/mediathek/{sub['id']}", json={"quality": "low"}).status_code == 403
    assert (
        boss(app).patch(f"/api/mediathek/{sub['id']}", json={"quality": "low"}).status_code == 200
    )


def alice_id(app):
    return accounts.find(app.app.state.db, "alice")[0].id


def test_check_now_queues_what_is_new_and_says_how_many(app):
    alice = who(app)
    sub = subscribe(alice).json()
    app.fake.items = [
        make_item("nw00000002", "Frisch", published=BASE + 401 * 86400),
        *app.fake.items,
    ]
    answer = alice.post(f"/api/mediathek/{sub['id']}/poll")
    assert answer.status_code == 200
    assert answer.json()["queued"] == 1
    assert alice.post(f"/api/mediathek/{sub['id']}/poll").json()["queued"] == 0


def test_check_now_reports_a_source_that_does_not_answer(app):
    alice = who(app)
    sub = subscribe(alice).json()
    app.fake.error = source_error("MediathekView did not answer")
    answer = alice.post(f"/api/mediathek/{sub['id']}/poll")
    assert answer.status_code == 502
    assert answer.json() == {
        "detail": "MediathekView did not answer",
        "kind": "source",
    }
    assert (
        alice.get("/api/mediathek").json()["mediathek"][0]["last_error"]
        == "MediathekView did not answer"
    )


def test_removing_stops_following_and_the_subscription_ends_with_its_last_follower(app):
    alice, bob = who(app, "alice"), who(app, "bob")
    sub = subscribe(alice).json()
    subscribe(bob)
    assert alice.delete(f"/api/mediathek/{sub['id']}").status_code == 204
    assert [e["id"] for e in bob.get("/api/mediathek").json()["mediathek"]] == [sub["id"]]
    assert bob.delete(f"/api/mediathek/{sub['id']}").status_code == 204
    assert boss(app).get("/api/mediathek").json() == {"mediathek": []}


def test_an_admin_can_end_it_for_everybody_and_its_waiting_downloads_go_with_it(app):
    alice, bob = who(app, "alice"), who(app, "bob")
    sub = subscribe(alice, mode="all").json()
    subscribe(bob)
    db = app.app.state.db
    assert db.query("SELECT COUNT(*) AS n FROM jobs WHERE status = 'queued'")[0]["n"] == 3
    # `everyone=1` is an admin's switch: for anybody else it is the plain unfollow
    assert alice.delete(f"/api/mediathek/{sub['id']}?everyone=1").status_code == 204
    assert [e["id"] for e in bob.get("/api/mediathek").json()["mediathek"]] == [sub["id"]]
    assert boss(app).delete(f"/api/mediathek/{sub['id']}?everyone=1").status_code == 204
    assert db.query("SELECT COUNT(*) AS n FROM jobs WHERE status = 'queued'")[0]["n"] == 0
    assert boss(app).delete(f"/api/mediathek/{sub['id']}?everyone=1").status_code == 404


# --- "load all" for an existing subscription ------------------------------------------------------------------------


def test_load_all_later_counts_then_starts_and_is_controlled_like_a_channels(app):
    alice = who(app)
    sub = subscribe(alice).json()
    base = f"/api/mediathek/{sub['id']}/backcatalog"
    assert alice.post(base + "/pause").status_code == 404  # no run yet
    app.fake.items = [
        make_item("later00001", "Später", published=BASE + 500 * 86400),
        *app.fake.items,
    ]
    preview = alice.post(base + "/preview")
    assert preview.status_code == 200
    # subscribed for new episodes only: what was there then is judged again, so all 13 are offered
    found = preview.json()
    assert (found["count"], found["listed"], found["known"]) == (13, 13, 0)
    started = alice.post(base)
    assert started.status_code == 201
    assert started.json()["run"]["total"] == 13
    assert alice.post(base).status_code == 409
    paused = alice.post(base + "/pause")
    assert paused.status_code == 200
    assert paused.json()["run"]["status"] == "paused"
    assert alice.post(base + "/pause").status_code == 409
    assert alice.post(base + "/continue").json()["run"]["status"] == "running"
    assert alice.post(base + "/cancel").json()["run"]["status"] == "cancelled"
    assert backcatalog.get_mediathek_run(app.app.state.db, sub["id"]).status == "cancelled"


def test_a_failing_listing_for_load_all_is_reported_not_a_crash(app):
    alice = who(app)
    sub = subscribe(alice).json()
    app.fake.error = source_error("MediathekView did not answer")
    assert alice.post(f"/api/mediathek/{sub['id']}/backcatalog/preview").status_code == 502
    assert alice.post(f"/api/mediathek/{sub['id']}/backcatalog").status_code == 502


def test_a_hostile_title_is_a_plain_name_in_the_job(app):
    alice = who(app)
    sub = subscribe(alice).json()
    evil = make_item("evil0000001", "../../etc/<b>x</b>\x00 & more", published=BASE + 600 * 86400)
    app.fake.items = [evil, *app.fake.items]
    assert alice.post(f"/api/mediathek/{sub['id']}/poll").json()["queued"] == 1
    (row,) = app.app.state.db.query("SELECT metadata FROM jobs")
    import json

    meta = json.loads(row["metadata"])
    assert "/" not in meta["episode_title"]
    assert "\x00" not in meta["episode_title"]
    assert meta["title"] == "Tatort"


def test_a_hostile_programme_name_becomes_a_plain_folder_name(app):
    alice = who(app)
    made = alice.post("/api/mediathek", json={"topic": "../../etc/<b>x</b>", "broadcaster": ""})
    assert made.status_code == 201
    assert "/" not in made.json()["title"]
    assert "\\" not in made.json()["title"]
    assert (
        made.json()["topic"] == "../../etc/<b>x</b>"
    )  # the name as given; the folder is the safe one


# --- the episodes list and the hits (the page, MR B) -----------------------------------------------------


def test_the_episodes_list_shows_what_was_taken_newest_first_and_only_counts_the_rest(app):
    alice = who(app)
    sub = subscribe(alice, mode="all").json()
    app.fake.items = [
        make_item("gone000001", "Fort", published=BASE + 700 * 86400),
        *app.fake.items,
    ]
    alice.post(f"/api/mediathek/{sub['id']}/poll")
    answer = alice.get(f"/api/mediathek/{sub['id']}/episodes?limit=5")
    assert answer.status_code == 200
    body = answer.json()
    assert len(body["episodes"]) == 5
    published = [e["published"] for e in body["episodes"]]
    assert published == sorted(published, reverse=True)
    assert {e["state"] for e in body["episodes"]} <= {"queued", "todo", "gone"}
    assert set(body["counts"]) == {"todo", "queued", "skipped", "gone"}
    assert "http" not in str(body)  # no address is ever part of it


def test_the_number_of_taken_episodes_is_what_the_list_can_show(app):
    """The toggle says queued + waiting + gone; the list has exactly that many entries."""
    alice = who(app)
    sub = subscribe(alice, mode="all").json()
    app.fake.items = [
        make_item("gone000002", "Fort", published=BASE + 700 * 86400),
        *app.fake.items,
    ]
    alice.post(f"/api/mediathek/{sub['id']}/poll")
    (entry,) = alice.get("/api/mediathek").json()["mediathek"]
    taken = entry["episodes"]["queued"] + entry["episodes"]["todo"] + entry["episodes"]["gone"]
    listed = alice.get(f"/api/mediathek/{sub['id']}/episodes?limit=30").json()["episodes"]
    assert taken > 0
    assert len(listed) == taken


def test_the_episodes_list_is_for_followers_and_admins_only(app):
    alice, bob = who(app, "alice"), who(app, "bob")
    sub = subscribe(alice).json()
    assert bob.get(f"/api/mediathek/{sub['id']}/episodes").status_code == 404
    assert boss(app).get(f"/api/mediathek/{sub['id']}/episodes").status_code == 200
    assert client_for(app, None).get(f"/api/mediathek/{sub['id']}/episodes").status_code == 401
    assert alice.get(f"/api/mediathek/{sub['id']}/episodes?limit=100000").status_code == 200


def test_a_search_hit_of_a_programme_says_it_can_be_subscribed_and_whether_it_is(
    tmp_path, monkeypatch
):
    """The page's row action: `subscribe: "mediathek"`, `subscribed` per account, never the names."""
    from ytp.search.base import SearchResult

    hit = SearchResult(
        source="mediathekview",
        item_id="HITID0000001",
        title="Schattenkinder",
        suggested_target="series",
        programme="Tatort",
        broadcaster="ARD",
    )
    assert hit.subscribe_kind == "mediathek"
    assert "Tatort" not in str(hit.as_dict()["subscribe"])
    movie = SearchResult(source="mediathekview", item_id="MOVIEID00001", title="Ein Film")
    assert movie.subscribe_kind == ""
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        alice = client_for(client, add_account(client, "alice"))
        db = client.app.state.db
        service = client.app.state.search
        view = lambda who_id: service._views([hit], who_id)[0]  # noqa: E731
        alice_id = accounts.find(db, "alice")[0].id
        assert view(alice_id)["subscribed"] is False
        assert "subscription_id" not in view(alice_id)
        sub = mediathek_subscriptions.add(db, "Tatort", "ARD")[0]
        accounts.follow(db, "mediathek", sub.id, alice_id)
        assert view(alice_id)["subscribed"] is True
        assert view(alice_id)["subscription_id"] == sub.id
        other = SearchResult(
            source="mediathekview", item_id="SRFHIT000001", title="x", suggested_target="series",
            programme="Tatort", broadcaster="SRF",
        )  # fmt: skip
        assert service._views([other], alice_id)[0]["subscribed"] is False  # another broadcaster
        any_sub = mediathek_subscriptions.add(db, "Tatort", "")[0]
        accounts.follow(db, "mediathek", any_sub.id, alice_id)
        assert (
            service._views([other], alice_id)[0]["subscribed"] is True
        )  # "any broadcaster" covers it
        del alice


def test_a_page_of_programme_hits_reads_the_followed_programmes_once(tmp_path, monkeypatch):
    """One query for the whole page, not one per hit (#154 review)."""
    from ytp.search.base import SearchResult

    def episode(number: int, programme: str) -> SearchResult:
        return SearchResult(
            source="mediathekview",
            item_id=f"PAGEHIT{number:05d}",
            title=f"Folge {number}",
            suggested_target="series",
            programme=programme,
            broadcaster="ARD",
        )

    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        db = client.app.state.db
        service = client.app.state.search
        alice_id = accounts.find(db, "boss")[0].id
        sub = mediathek_subscriptions.add(db, "Tatort", "ARD")[0]
        accounts.follow(db, "mediathek", sub.id, alice_id)
        hits = [episode(n, "Tatort" if n % 2 else "Polizeiruf") for n in range(1, 9)]
        statements = []
        real_query = db.query
        monkeypatch.setattr(
            db, "query", lambda sql, params=(): statements.append(sql) or real_query(sql, params)
        )
        views = service._views(hits, alice_id)
        assert [v["subscribed"] for v in views] == [True, False] * 4
        assert [s for s in statements if "mediathek_followers" in s] == statements
        assert len(statements) == 1


def test_no_route_is_registered_twice(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        seen = [
            (method, route.path)
            for route in client.app.routes
            for method in sorted(getattr(route, "methods", None) or ())
        ]
        duplicates = sorted({pair for pair in seen if seen.count(pair) > 1})
        assert duplicates == []
