"""A YouTube playlist in Jellyfin (issue #156): the collection of its videos and the shared playlist
of its music, against the fake Jellyfin. The steps (file, refresh, find the ids by path, create or
update), items that are not scanned yet, idempotence, the owner of a playlist, the order, a
collection that was deleted, and every way Jellyfin can fail."""

from __future__ import annotations

import json
import logging
import unicodedata
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers.fake_jellyfin import API_KEY, FakeJellyfin
from ytp import accounts, playlist_files, playlist_store, playlist_subs
from ytp.clients.jellyfin import JellyfinClient
from ytp.db import Database
from ytp.playlist_sync import PlaylistSync

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
OTHER = "PLbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
DIRS = {"youtube": "Youtube", "music": "Musik"}
YT = "/media/jellyfin/Youtube"
MU = "/media/jellyfin/Musik"


def vid(n: int) -> str:
    return f"vid{n:08d}"


class FakeRuns:
    """The `order` of PlaylistRuns: the playlist's order, or None when YouTube cannot be asked."""

    def __init__(self, order=None):
        self.order_of = order
        self.asked: list[str] = []

    def order(self, playlist_id):
        self.asked.append(playlist_id)
        return self.order_of


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture
def fake() -> Iterator[FakeJellyfin]:
    server = FakeJellyfin().start()
    yield server
    server.stop()


class Setup:
    def __init__(self, db, fake, runs=None, user_name=""):
        self.db, self.fake = db, fake
        self.runs = runs or FakeRuns()
        self.client = JellyfinClient(fake.url, API_KEY, timeout=3.0)
        self.user_name = user_name
        self.sync = self.new_sync()
        self.row = playlist_store.remember(db, PL, "Mix of 2026", "DJ")
        self.jobs = 0

    def new_sync(self) -> PlaylistSync:
        return PlaylistSync(self.db, self.client, self.runs, DIRS, user_name=self.user_name)

    def file(self, n, target="video", ref=None, rel=None):
        """A finished download of video `n`: on disk (not yet scanned) and noted for Jellyfin."""
        self.jobs += 1
        if rel is None:
            rel = (
                f"Chan/Track {n} [{vid(n)}].mp4"
                if target == "video"
                else f"Artist/Singles/Track {n}.m4a"
            )
        root = YT if target == "video" else MU
        self.fake.disk.append(f"{root}/{rel}")
        playlist_files.record(self.db, self.jobs, ref or self.row.id, vid(n), target, rel)
        return f"{root}/{rel}"

    def scan(self):
        self.fake.scan()

    def synced(self, target="video"):
        files = playlist_files.of_playlist(self.db, self.row.id, target)
        return [f.synced_at is not None for f in files]

    def posts(self, path):
        return [c for c in self.fake.calls(path) if c.method == "POST"]


@pytest.fixture
def setup(db, fake) -> Setup:
    return Setup(db, fake)


def item(fake, path):
    return fake.item_id(path)


# --- the videos: a collection ----------------------------------------------------------------


def test_the_videos_become_a_collection_named_after_the_playlist(setup):
    paths = [setup.file(n) for n in (1, 2, 3)]
    setup.scan()
    assert setup.sync.tick() == 3
    ((cid, collection),) = setup.fake.collections.items()
    assert collection["name"] == "Mix of 2026"
    assert sorted(collection["members"]) == sorted(item(setup.fake, p) for p in paths)
    assert playlist_store.get(setup.db, setup.row.id).jellyfin_collection == cid
    assert setup.synced() == [True, True, True]


def test_an_item_jellyfin_has_not_scanned_yet_waits_for_the_next_run(setup):
    first = setup.file(1)
    setup.scan()
    second = setup.file(2)  # on disk, but the scan has not come yet
    assert setup.sync.tick() == 1
    assert setup.synced() == [True, False]
    (collection,) = setup.fake.collections.values()
    assert collection["members"] == [item(setup.fake, first)]
    setup.scan()
    assert setup.sync.tick() == 1
    assert sorted(collection["members"]) == sorted(item(setup.fake, p) for p in (first, second))
    assert setup.synced() == [True, True]


def test_nothing_scanned_means_nothing_is_made(setup):
    setup.file(1)
    assert setup.sync.tick() == 0
    assert setup.fake.collections == {}
    assert playlist_store.get(setup.db, setup.row.id).jellyfin_collection is None
    assert setup.synced() == [False]


def test_the_same_playlist_updates_and_never_duplicates(setup):
    setup.file(1)
    setup.scan()
    setup.sync.tick()
    setup.sync.tick()
    setup.sync.tick()
    assert len(setup.posts("/Collections")) == 1
    setup.file(2)
    setup.scan()
    setup.sync.tick()
    setup.sync = setup.new_sync()  # a restart: everything is read from the database
    setup.file(3)
    setup.scan()
    setup.sync.tick()
    assert len(setup.fake.collections) == 1
    assert len(setup.posts("/Collections")) == 1
    (collection,) = setup.fake.collections.values()
    assert len(collection["members"]) == 3 == len(set(collection["members"]))


def test_an_item_that_left_the_collection_is_put_back_while_something_is_pending(setup):
    first = setup.file(1)
    setup.scan()
    setup.sync.tick()
    (collection,) = setup.fake.collections.values()
    collection["members"].clear()  # somebody took it out
    setup.file(2)
    setup.scan()
    setup.sync.tick()
    assert item(setup.fake, first) in collection["members"]


def test_a_collection_deleted_in_jellyfin_is_made_again(setup):
    setup.file(1)
    setup.scan()
    setup.sync.tick()
    (old,) = setup.fake.collections
    del setup.fake.collections[old]
    setup.file(2)
    setup.scan()
    setup.sync.tick()
    (new,) = setup.fake.collections
    assert new != old
    assert playlist_store.get(setup.db, setup.row.id).jellyfin_collection == new
    assert len(setup.fake.collections[new]["members"]) == 2


def test_two_playlists_with_the_same_name_are_two_collections(setup):
    other = playlist_store.remember(setup.db, OTHER, "Mix of 2026", "")
    setup.file(1)
    setup.file(2, ref=other.id)
    setup.scan()
    setup.sync.tick()
    assert len(setup.fake.collections) == 2


def test_a_path_with_umlauts_is_found_however_it_is_normalised(setup):
    rel = unicodedata.normalize("NFC", "Künstler/Schöne Größe [vid00000001].mp4")
    setup.file(1, rel=rel)
    setup.fake.disk[:] = [f"{YT}/" + unicodedata.normalize("NFD", rel)]  # Jellyfin says NFD
    setup.scan()
    assert setup.sync.tick() == 1


def test_the_playlists_order_is_not_needed_for_a_collection_and_is_asked_once_per_run(setup):
    setup.runs.order_of = {vid(2): 0, vid(1): 1}
    setup.file(1)
    setup.file(2)
    setup.scan()
    setup.sync.tick()
    assert setup.runs.asked == [PL]


# --- the music: a shared playlist ------------------------------------------------------------


def music_playlist(setup):
    ((pid, playlist),) = setup.fake.playlists.items()
    return pid, playlist


def test_the_music_becomes_a_playlist_shared_with_everybody_in_the_playlists_order(setup):
    setup.runs.order_of = {vid(3): 0, vid(1): 1, vid(2): 2}
    paths = {n: setup.file(n, "music") for n in (1, 2, 3)}
    setup.scan()
    assert setup.sync.tick() == 3
    pid, playlist = music_playlist(setup)
    assert playlist["name"] == "Mix of 2026"
    assert playlist["public"] is True
    assert playlist["media"] == "Audio"
    assert [i for i, _ in playlist["entries"]] == [item(setup.fake, paths[n]) for n in (3, 1, 2)]
    assert playlist_store.get(setup.db, setup.row.id).jellyfin_playlist == pid
    assert setup.fake.collections == {}, "music is no collection"
    body = json.loads(setup.posts("/Playlists")[0].body)
    assert body["IsPublic"] is True


def test_the_first_enabled_administrator_owns_the_playlist(setup):
    setup.file(1, "music")
    setup.scan()
    setup.sync.tick()
    _, playlist = music_playlist(setup)
    assert playlist["user"] == "a1" * 16, "not the viewer, not the disabled administrator"


def test_a_named_user_owns_it_instead(db, fake):
    s = Setup(db, fake, user_name="Viewer")
    s.file(1, "music")
    s.scan()
    s.sync.tick()
    (playlist,) = fake.playlists.values()
    assert playlist["user"] == "u" * 32
    assert playlist["public"] is True, "shared with every user whoever owns it"


def test_a_user_that_does_not_exist_leaves_the_music_pending_and_says_so(db, fake, caplog):
    s = Setup(db, fake, user_name="nobody")
    s.file(1, "music")
    s.scan()
    with caplog.at_level(logging.WARNING):
        assert s.sync.tick() == 0
    assert fake.playlists == {}
    assert s.synced("music") == [False]
    assert any("nobody" in str(getattr(r, "error", "")) for r in caplog.records)


def test_new_tracks_are_added_and_the_order_follows_the_playlist(setup):
    setup.runs.order_of = {vid(1): 0, vid(2): 1}
    setup.file(1, "music")
    setup.file(2, "music")
    setup.scan()
    setup.sync.tick()
    # the playlist now has a new track at its start; the app has it filed last
    setup.runs.order_of = {vid(3): 0, vid(1): 1, vid(2): 2}
    third = setup.file(3, "music")
    setup.scan()
    setup.sync.tick()
    _, playlist = music_playlist(setup)
    ids = [i for i, _ in playlist["entries"]]
    assert ids[0] == item(setup.fake, third)
    assert len(ids) == 3 == len(set(ids))
    assert len(setup.posts("/Playlists")) == 1, "the same playlist, never another"


def test_an_existing_playlist_is_made_public_again_and_only_what_is_missing_is_added(setup):
    setup.file(1, "music")
    setup.scan()
    setup.sync.tick()
    _, playlist = music_playlist(setup)
    playlist["public"] = False
    setup.file(2, "music")
    setup.scan()
    setup.sync.tick()
    assert playlist["public"] is True
    adds = [c for c in setup.fake.seen if c.method == "POST" and c.path.endswith("/Items")]
    assert len(adds) == 1, "track 1 was not added a second time"


def test_a_playlist_deleted_in_jellyfin_is_made_again(setup):
    setup.file(1, "music")
    setup.scan()
    setup.sync.tick()
    (old,) = setup.fake.playlists
    del setup.fake.playlists[old]
    setup.file(2, "music")
    setup.scan()
    setup.sync.tick()
    (new,) = setup.fake.playlists
    assert new != old


def test_videos_and_music_of_one_playlist_are_a_collection_and_a_playlist(setup):
    setup.file(1)
    setup.file(2, "music")
    setup.scan()
    assert setup.sync.tick() == 2
    assert len(setup.fake.collections) == 1
    assert len(setup.fake.playlists) == 1


# --- when Jellyfin is not there --------------------------------------------------------------


def test_without_a_client_nothing_happens(db, fake):
    s = Setup(db, fake)
    s.file(1)
    s.scan()
    assert PlaylistSync(db, None, FakeRuns(), DIRS).tick() == 0
    assert not PlaylistSync(db, None, FakeRuns(), DIRS).enabled
    assert fake.collections == {}


def test_a_jellyfin_that_is_down_is_tried_again_and_never_raises(setup, caplog):
    setup.file(1)
    setup.scan()
    setup.fake.status_override = 503
    with caplog.at_level(logging.WARNING):
        assert setup.sync.tick() == 0
    assert setup.synced() == [False]
    assert any("will retry" in r.getMessage() for r in caplog.records)
    setup.fake.status_override = None
    assert setup.sync.tick() == 1
    assert setup.synced() == [True]


def test_a_revoked_key_is_said_once_and_stops_the_pass(db, fake, caplog):
    s = Setup(db, fake)
    s.file(1)
    other = playlist_store.remember(db, OTHER, "Second", "")
    s.file(2, ref=other.id)
    s.scan()
    s.client = JellyfinClient(fake.url, "revoked", timeout=3.0)
    s.sync = s.new_sync()
    with caplog.at_level(logging.ERROR):
        assert s.sync.tick() == 0
    assert [r for r in caplog.records if "not updated" in r.getMessage()].__len__() == 1


def test_a_server_without_the_library_leaves_the_files_pending(db, fake):
    s = Setup(db, fake)
    fake.libraries = [lib for lib in fake.libraries if lib["Name"] != "Youtube"]
    s.file(1)
    s.scan()
    assert s.sync.tick() == 0
    assert s.synced() == [False]


# --- what is looked for ----------------------------------------------------------------------


def test_only_recent_files_are_looked_for_and_a_file_is_noted_once_per_video(db):
    row = playlist_store.remember(db, PL, "Mix", "")
    playlist_files.record(db, 1, row.id, vid(1), "video", "C/a.mp4")
    playlist_files.record(db, 2, row.id, vid(1), "video", "C/b.mp4")  # downloaded again
    (only,) = playlist_files.of_playlist(db, row.id, "video")
    assert (only.job_id, only.relpath) == (2, "C/b.mp4")
    assert playlist_files.pending_playlists(db) == [row.id]
    later = datetime.now(UTC) + timedelta(days=playlist_files.GIVE_UP_DAYS + 1)
    assert playlist_files.pending_playlists(db, later) == []
    playlist_files.mark_synced(db, row.id, playlist_files.of_playlist(db, row.id, "video"))
    assert playlist_files.pending_playlists(db) == []


def test_a_playlist_that_is_deleted_takes_its_files_with_it(db):
    row = playlist_store.remember(db, PL, "Mix", "")
    playlist_files.record(db, 1, row.id, vid(1), "video", "C/a.mp4")
    with db.transaction() as conn:
        conn.execute("DELETE FROM playlists")
    assert playlist_files.of_playlist(db, row.id, "video") == []


# --- a subscribed playlist: videos that leave it and come back -------------------------------


def subscribed(setup, *numbers):
    """The playlist is subscribed to and its files `numbers` are in the collection / playlist."""
    account = accounts.create_with_hash(setup.db, "alice", "x", "user")
    playlist_subs.subscribe(
        setup.db, account.id, PL, "Mix of 2026", "DJ", [vid(n) for n in numbers], target="video"
    )
    return account


def leave(setup, *numbers, times=2):
    """`numbers` are missing from `times` complete listings of the playlist."""
    present = {vid(n) for n in (1, 2, 3, 4) if n not in numbers}
    for _ in range(times):
        playlist_subs.settle_absence(setup.db, setup.row.id, present, True)


def test_a_video_that_left_the_playlist_leaves_the_collection_but_never_jellyfin(setup):
    paths = {n: setup.file(n) for n in (1, 2, 3)}
    setup.scan()
    subscribed(setup, 1, 2, 3)
    setup.sync.tick()
    (collection,) = setup.fake.collections.values()
    assert len(collection["members"]) == 3
    leave(setup, 3)
    assert playlist_subs.dirty(setup.db) == [setup.row.id]
    setup.sync.tick()
    assert sorted(collection["members"]) == sorted(item(setup.fake, paths[n]) for n in (1, 2))
    assert item(setup.fake, paths[3]) in setup.fake.items, "the item and the file stay"
    assert len(setup.fake.collections) == 1, "the collection is never deleted"
    assert playlist_subs.dirty(setup.db) == [], "looked at once, not every minute"


def test_nothing_is_asked_of_jellyfin_while_there_is_nothing_to_do(setup):
    setup.file(1)
    setup.scan()
    subscribed(setup, 1)
    setup.sync.tick()
    calls = len(setup.fake.seen)
    for _ in range(3):
        setup.sync.tick()
    assert len(setup.fake.seen) == calls


def test_one_missing_listing_changes_nothing_in_jellyfin(setup):
    setup.file(1)
    setup.file(2)
    setup.scan()
    subscribed(setup, 1, 2)
    setup.sync.tick()
    (collection,) = setup.fake.collections.values()
    leave(setup, 2, times=1)
    setup.sync.tick()
    assert len(collection["members"]) == 2


def test_a_video_that_comes_back_is_in_the_collection_again(setup):
    paths = {n: setup.file(n) for n in (1, 2)}
    setup.scan()
    subscribed(setup, 1, 2)
    setup.sync.tick()
    (collection,) = setup.fake.collections.values()
    leave(setup, 2)
    setup.sync.tick()
    assert collection["members"] == [item(setup.fake, paths[1])]
    playlist_subs.settle_absence(setup.db, setup.row.id, {vid(1), vid(2)}, True)
    setup.sync.tick()
    assert sorted(collection["members"]) == sorted(item(setup.fake, p) for p in paths.values())


def test_an_absent_video_is_not_put_back_while_another_file_is_pending(setup):
    first = setup.file(1)
    setup.file(2)
    setup.scan()
    subscribed(setup, 1, 2)
    setup.sync.tick()
    leave(setup, 2)
    setup.file(3)
    setup.scan()
    setup.sync.tick()
    (collection,) = setup.fake.collections.values()
    assert sorted(collection["members"]) == sorted(
        [item(setup.fake, first), item(setup.fake, setup.fake.disk[2])]
    )


def test_music_that_left_the_playlist_leaves_the_jellyfin_playlist_and_the_order_holds(setup):
    setup.runs.order_of = {vid(1): 0, vid(2): 1, vid(3): 2}
    paths = {n: setup.file(n, "music") for n in (1, 2, 3)}
    setup.scan()
    account = accounts.create_with_hash(setup.db, "alice", "x", "user")
    playlist_subs.subscribe(
        setup.db, account.id, PL, "Mix", "", [vid(n) for n in (1, 2, 3)], target="music"
    )
    setup.sync.tick()
    _, playlist = music_playlist(setup)
    leave(setup, 2)
    setup.runs.order_of = {vid(1): 0, vid(3): 1}
    setup.sync.tick()
    entries = [i for i, _ in playlist["entries"]]
    assert entries == [item(setup.fake, paths[1]), item(setup.fake, paths[3])]
    assert item(setup.fake, paths[2]) in setup.fake.items


def test_a_collection_that_is_not_there_is_not_made_for_videos_that_all_left(setup):
    setup.file(1)
    setup.scan()
    subscribed(setup, 1)
    leave(setup, 1)
    playlist_files.mark_synced(
        setup.db, setup.row.id, playlist_files.of_playlist(setup.db, setup.row.id, "video")
    )  # told earlier; the collection was deleted since
    setup.sync.tick()
    assert setup.fake.collections == {}


def test_a_spotify_playlist_is_never_asked_of_youtube_and_keeps_the_filing_order(db, fake):
    runs = FakeRuns({vid(1): 5})
    setup = Setup(db, fake, runs)
    spotify = playlist_store.remember(db, "spotify:37i9dQZF1DXcBWIGoYBM5M", "Road trip", "Me")
    paths = {n: setup.file(n, "music", ref=spotify.id) for n in (2, 1, 3)}  # filed in this order
    setup.scan()
    assert setup.sync.tick() == 3
    _, playlist = music_playlist(setup)
    assert playlist["name"] == "Road trip"
    assert [i for i, _ in playlist["entries"]] == [item(fake, paths[n]) for n in (2, 1, 3)]
    assert runs.asked == []


def test_a_spotify_playlist_follows_the_track_positions_not_the_filing_order(db, fake):
    setup = Setup(db, fake)
    spotify = playlist_store.remember(db, "spotify:37i9dQZF1DXcBWIGoYBM5M", "Road trip", "Me")
    paths = {}
    for job_id, (n, position) in enumerate([(1, 2), (2, 0), (3, 1)], start=1):
        rel = f"Artist/Singles/Track {n}.m4a"
        fake.disk.append(f"{MU}/{rel}")
        paths[n] = f"{MU}/{rel}"
        playlist_files.record(db, job_id, spotify.id, vid(n), "music", rel, position)
    setup.scan()
    assert setup.sync.tick() == 3
    _, playlist = music_playlist(setup)
    assert [i for i, _ in playlist["entries"]] == [item(fake, paths[n]) for n in (2, 3, 1)]


def test_a_video_in_two_playlists_reaches_both_jellyfin_playlists(db, fake):
    setup = Setup(db, fake)
    spotify = playlist_store.remember(db, "spotify:37i9dQZF1DXcBWIGoYBM5M", "Road trip", "Me")
    path = setup.file(1, "music")  # the YouTube playlist's file
    playlist_files.record(db, 1, spotify.id, vid(1), "music", "Artist/Singles/Track 1.m4a", 0)
    setup.scan()
    assert setup.sync.tick() == 2
    names = sorted(p["name"] for p in fake.playlists.values())
    assert names == ["Mix of 2026", "Road trip"]
    for playlist in fake.playlists.values():
        assert [i for i, _ in playlist["entries"]] == [item(fake, path)]
