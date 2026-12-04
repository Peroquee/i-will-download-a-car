"""The Jellyfin client's calls for the collection and the shared playlist of a YouTube playlist
(issue #156), against the fake Jellyfin: the users, the items of a library by path (paged), BoxSets
and playlists (`IsPublic`, the owner, the order), the quoting of names, and the errors."""

from __future__ import annotations

import json
from collections.abc import Iterator
from urllib.parse import parse_qs

import pytest

from tests.helpers.fake_jellyfin import API_KEY, MUSIC_ID, YOUTUBE_ID, FakeJellyfin
from ytp.clients.jellyfin import (
    JellyfinAuthError,
    JellyfinClient,
    JellyfinRequestError,
    JellyfinUnavailable,
)


@pytest.fixture
def fake() -> Iterator[FakeJellyfin]:
    server = FakeJellyfin().start()
    yield server
    server.stop()


@pytest.fixture
def client(fake) -> JellyfinClient:
    return JellyfinClient(fake.url, API_KEY, timeout=3.0)


def disk(fake, *paths):
    fake.disk = list(paths)
    fake.scan()


def test_the_users_say_who_is_an_administrator_and_who_is_disabled(client):
    users = {u.name: u for u in client.users()}
    assert users["admin"].administrator
    assert not users["admin"].disabled
    assert not users["viewer"].administrator
    assert users["gone"].disabled


def test_the_library_folders_are_found_by_their_location(client):
    roots = client.library_roots()
    assert roots["/media/jellyfin/Youtube"] == YOUTUBE_ID
    assert roots["/media/jellyfin/Musik"] == MUSIC_ID
    assert roots["/media/jellyfin/Hörbücher"], "a trailing slash is not part of the key"


def test_the_items_of_a_library_come_by_path_a_page_at_a_time(fake, client):
    paths = [f"/media/jellyfin/Youtube/Chan/Video {n:02d} [vid{n:08d}].mp4" for n in range(1, 8)]
    disk(fake, *paths, "/media/jellyfin/Musik/A/B/Track.m4a")
    found = client.items_under(YOUTUBE_ID, page=3)
    assert sorted(found) == sorted(paths), "the music is another library"
    asked = [parse_qs(c.query) for c in fake.calls("/Items")]
    assert [q["StartIndex"][0] for q in asked] == ["0", "3", "6"]
    assert all(q["Fields"] == ["Path"] and q["Recursive"] == ["true"] for q in asked)
    assert all(q["IncludeItemTypes"] == ["Video,Audio"] for q in asked)


def test_an_item_that_is_there_exists_and_one_that_is_not_does_not(fake, client):
    disk(fake, "/media/jellyfin/Youtube/C/a [vid00000001].mp4")
    (item,) = fake.items
    assert client.item_exists(item)
    assert not client.item_exists("f" * 32)


def test_a_collection_is_made_filled_and_emptied_by_id(fake, client):
    disk(fake, "/media/jellyfin/Youtube/C/a [vid00000001].mp4", "/media/jellyfin/Youtube/C/b.mp4")
    first, second = sorted(fake.items)
    collection = client.create_collection("Mix & Match: Ärger/Freude", [first])
    assert fake.collections[collection]["name"] == "Mix & Match: Ärger/Freude", "quoted on the way"
    assert client.collection_members(collection) == [first]
    client.add_to_collection(collection, [second])
    assert sorted(client.collection_members(collection)) == sorted([first, second])
    client.remove_from_collection(collection, [first])
    assert client.collection_members(collection) == [second]
    assert client.item_exists(collection)
    client.add_to_collection(collection, [])  # nothing to say: nothing is sent
    calls = [c for c in fake.seen if c.path.endswith("/Items") and c.method != "GET"]
    assert len(calls) == 2


def test_a_playlist_is_made_for_the_owner_and_shared_with_everybody(fake, client):
    disk(fake, "/media/jellyfin/Musik/A/B/t1.m4a", "/media/jellyfin/Musik/A/B/t2.m4a")
    ids = sorted(fake.items)
    playlist = client.create_playlist("Road trip", ids, "a1" * 16)
    (call,) = fake.calls("/Playlists")
    body = json.loads(call.body)
    assert body == {
        "Name": "Road trip",
        "Ids": ids,
        "UserId": "a1" * 16,
        "MediaType": "Audio",
        "IsPublic": True,
        "Users": [],
    }
    assert fake.playlists[playlist]["public"] is True
    assert [i for i, _ in client.playlist_items(playlist, "a1" * 16)] == ids


def test_a_playlist_can_be_made_public_again_filled_and_reordered(fake, client):
    disk(fake, *[f"/media/jellyfin/Musik/A/B/t{n}.m4a" for n in (1, 2, 3)])
    one, two, three = sorted(fake.items)
    playlist = client.create_playlist("Road trip", [one, two], "a1" * 16)
    fake.playlists[playlist]["public"] = False
    client.set_playlist_public(playlist)
    assert fake.playlists[playlist]["public"] is True
    client.add_to_playlist(playlist, [three], "a1" * 16)
    entries = client.playlist_items(playlist, "a1" * 16)
    assert [i for i, _ in entries] == [one, two, three]
    client.move_in_playlist(playlist, entries[2][1], 0)
    assert [i for i, _ in client.playlist_items(playlist, "a1" * 16)] == [three, one, two]


def test_the_key_is_in_the_header_and_never_in_the_address(fake, client):
    client.users()
    client.create_collection("Name with spaces", [])
    for seen in fake.seen:
        assert seen.headers["authorization"] == f'MediaBrowser Token="{API_KEY}"'
        assert API_KEY not in seen.path + seen.query + seen.body


def test_errors_are_the_clients_own(fake, client):
    with pytest.raises(JellyfinRequestError) as missing:
        client.add_to_collection("f" * 32, ["a" * 32])
    assert missing.value.status == 404
    with pytest.raises(JellyfinAuthError):
        JellyfinClient(fake.url, "wrong-key").users()
    fake.status_override = 503
    with pytest.raises(JellyfinUnavailable):
        client.users()


def test_an_answer_without_an_id_is_an_error_not_a_crash(fake, client, monkeypatch):
    monkeypatch.setattr(fake, "playlist_api", lambda *args: (200, {"Name": "x"}))
    with pytest.raises(JellyfinRequestError, match="no id"):
        client.create_collection("x", [])
