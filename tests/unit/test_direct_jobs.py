"""The direct-download worker (issue #91) with a fake fetcher and a real database: filing into
every library, the limits, refusals that leave nothing behind, and migration 0020."""

from __future__ import annotations

import logging
import sqlite3
import threading

import pytest

from tests.helpers.app import ENV
from ytp import db as dbmod
from ytp import jobs
from ytp.config import Settings
from ytp.db import Database
from ytp.direct_jobs import (
    DEADLINE_SECONDS,
    FREE_SPACE_CHECK_BYTES,
    JOB_TYPE,
    DirectJobMetadata,
    DirectWorker,
    choose_extension,
    job_external_id,
    looks_like_playlist,
    workdir_key,
)
from ytp.safefetch import Fetched, FetchError
from ytp.search.service import UnknownSource
from ytp.workdir import MARKER

URL = "https://cdn.example/media/episode-7.mp4"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200


class FakeFetcher:
    """Stands in for SafeFetcher: files come from a dict, every call is recorded."""

    def __init__(self):
        self.files: dict[str, bytes | FetchError] = {URL: MP4}
        self.calls: list[tuple[str, str, int, float]] = []
        self.content_type = "video/mp4"
        self.final_url: str | None = None
        self.gate: threading.Event | None = None
        self.require_https: list[bool] = []
        self.allow_host: list = []

    def download(
        self, url, destination, *, kind, max_bytes, deadline_seconds=0, progress=None,
        require_https=False, allow_host=None,
    ):  # fmt: skip
        self.calls.append((kind, url, max_bytes, deadline_seconds))
        self.require_https.append(require_https)
        self.allow_host.append(allow_host)
        if self.gate is not None:
            self.gate.wait(5)
        answer = self.files.get(url)
        if answer is None:
            raise FetchError("not_found", "not found (HTTP 404)")
        if isinstance(answer, FetchError):
            raise answer
        with destination.open("xb") as out:
            out.write(answer)
        if progress:
            progress(len(answer) // 2, len(answer))
            progress(len(answer), len(answer))
        return Fetched(self.final_url or url, self.content_type, b"", len(answer))


class Refresher:
    def __init__(self):
        self.asked: list[str | None] = []
        self.immediate: list[bool] = []

    def request_refresh(self, folder=None, *, immediate=False):
        self.asked.append(folder)
        self.immediate.append(immediate)


class World:
    def __init__(self, tmp_path, **env):
        self.tmp = tmp_path
        for name in ENV.values():
            (tmp_path / name).mkdir()
        (tmp_path / "config").mkdir()
        self.settings = Settings.from_env(
            {**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(tmp_path / "config"), **env}
        )
        self.db = Database.open(self.settings.database_path)
        self.fetcher = FakeFetcher()
        self.refresher = Refresher()
        self.allowed = {("mediathek", "cdn.example"), ("mediathek", "media.cdn.example")}

    def host_allowed(self, source: str, host: str) -> bool:
        return (source, host) in self.allowed

    def worker(self, **kw) -> DirectWorker:
        kw.setdefault("min_free_bytes", 1)
        return DirectWorker(
            self.db, self.settings, self.fetcher, self.refresher,
            host_allowed=self.host_allowed, **kw,
        )  # fmt: skip

    def queue(self, priority=0, **meta) -> jobs.Job:
        values = {
            "source": "mediathek",
            "item_id": "abc/7",
            "url": URL,
            "title": "Tatort",
            "target": "series",
            "season": 1,
            "episode": 7,
        }
        values.update(meta)
        metadata = DirectJobMetadata(**values)
        job, _ = jobs.submit_job(
            self.db,
            JOB_TYPE,
            job_external_id(metadata.source, metadata.item_id),
            metadata.to_json(),
            priority=priority,
        )
        return job

    def run(self, **meta) -> tuple[str, str | None]:
        job = self.queue(**meta)
        assert self.worker().run_one()
        return self.status(job.id)

    def status(self, job_id):
        job = jobs.get_job(self.db, job_id)
        return job.status, job.error

    def tree(self, library: str) -> list[str]:
        root = self.tmp / library
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())

    def leftovers(self) -> list[str]:
        """Files anywhere under downloads/, and ANY entry (also an empty folder) under the
        worker's own incomplete/direct folder: a finished job leaves nothing of itself."""
        root = self.tmp / "downloads"
        own = root / "incomplete" / "direct"
        return sorted(
            str(p.relative_to(root))
            for p in root.rglob("*")
            if p.is_file() or (p != own and p.is_relative_to(own))
        )


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.db.close()


# --- the metadata -----------------------------------------------------------------------------


def test_the_metadata_needs_the_fields_of_its_target():
    DirectJobMetadata(source="s", item_id="i", url=URL, title="T", target="movies", year=2008)
    for target, missing in [
        ("movies", {}),
        ("series", {"season": 1}),
        ("audiobooks", {}),
        ("music", {"artist": "A"}),
        ("video", {}),
    ]:
        with pytest.raises(ValueError, match=f"a {target} download needs"):
            DirectJobMetadata(source="s", item_id="i", url=URL, title="T", target=target, **missing)
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        DirectJobMetadata(
            source="s", item_id="i", url=URL, title="T", target="series", season=1, episode=0
        )
    # The existing metadata form sends the season as text ("1"); it must not be a 422.
    meta = DirectJobMetadata(
        source="s", item_id="i", url=URL, title="T", target="series", season="1", episode="7"
    )
    assert (meta.season, meta.episode) == (1, 7)
    with pytest.raises(ValueError, match="true/false"):
        DirectJobMetadata(
            source="s", item_id="i", url=URL, title="T", target="series", season=True, episode=7
        )
    with pytest.raises(ValueError, match=r"Must not contain"):
        DirectJobMetadata(
            source="s", item_id="i", url=URL, title="../etc", target="movies", year=2008
        )
    with pytest.raises(ValueError, match="target"):
        DirectJobMetadata(source="s", item_id="i", url=URL, title="T", target="podcast")


def test_the_work_folder_name_is_short_and_safe():
    key = workdir_key("mediathek:a/b/../c")
    assert len(key) == 24
    assert key.isalnum()
    assert workdir_key("x") != workdir_key("y")


@pytest.mark.parametrize(
    ("hint", "url", "final", "ctype", "expected"),
    [
        ("mp4", "https://a/x", "https://a/x", "", ".mp4"),
        ("", "https://a/x.MKV", "https://a/y", "", ".mkv"),
        ("", "https://a/x", "https://a/y.webm", "", ".webm"),
        ("", "https://a/x", "https://a/y", "video/x-matroska", ".mkv"),
        ("", "https://a/x", "https://a/y", "audio/mpeg; charset=binary", ".mp3"),
        # What the server sent outranks a hint: audio/mp4 with hint "mp4" is .m4a, not .mp4.
        ("mp4", "https://a/x", "https://a/y", "audio/mp4", ".m4a"),
        ("mp4", "https://a/x.mp4", "https://a/y.webm", "", ".webm"),
        ("exe", "https://a/x.php", "https://a/y", "application/octet-stream", None),
        ("", "https://a/x.html", "https://a/y", "text/html", None),
    ],
)
def test_the_extension_comes_from_the_hint_the_addresses_or_the_type_but_only_known_ones(
    hint, url, final, ctype, expected
):
    assert choose_extension(hint, url, final, ctype) == expected


@pytest.mark.parametrize(
    ("url", "ctype", "head"),
    [
        ("https://a/stream.m3u8", "", b""),
        ("https://a/stream.mpd", "", b""),
        ("https://a/x", "application/vnd.apple.mpegurl", b""),
        ("https://a/x", "audio/x-mpegurl", b""),
        ("https://a/x", "application/dash+xml", b""),
        ("https://a/x", "video/mp4", b"#EXTM3U\n#EXT-X-VERSION:3"),
        ("https://a/x", "video/mp4", b"\xef\xbb\xbf#EXTM3U\n#EXT-X-VERSION:3"),
        ("https://a/x", "video/mp4", b"<?xml version"),
    ],
)
def test_a_playlist_is_recognised(url, ctype, head):
    assert looks_like_playlist(url, ctype, head)


def test_a_media_file_is_not_a_playlist():
    assert not looks_like_playlist(URL, "video/mp4", MP4)
    assert not looks_like_playlist(URL, "application/octet-stream", b"ID3\x04")


# --- filing ------------------------------------------------------------------------------------


def test_a_series_episode_is_filed_like_a_torrent_episode_and_nothing_is_left_behind(world):
    status = world.run()
    assert status == ("done", None)
    assert world.tree("Serien") == ["Tatort/Season 01/Tatort - S01E07.mp4"]
    assert (world.tmp / "Serien/Tatort/Season 01/Tatort - S01E07.mp4").read_bytes() == MP4
    assert world.leftovers() == []
    assert not (world.tmp / "downloads/incomplete/direct").exists() or not any(
        (world.tmp / "downloads/incomplete/direct").iterdir()
    )
    assert world.refresher.asked == ["Serien"]
    assert world.refresher.immediate == [False]
    ((kind, url, max_bytes, deadline),) = world.fetcher.calls
    assert (kind, url) == ("media", URL)
    assert max_bytes == 90_000_000_000
    assert deadline == DEADLINE_SECONDS == 4 * 3600
    assert world.fetcher.require_https == [True], "a redirect must not downgrade to http"
    (allowed,) = world.fetcher.allow_host
    assert allowed("cdn.example") is True
    assert allowed("evil.example") is False, "a redirect must stay on the source's hosts"


def test_a_movie_is_filed_as_title_year(world):
    assert world.run(target="movies", title="Big Buck Bunny", year=2008) == ("done", None)
    assert world.tree("Filme") == ["Big Buck Bunny (2008)/Big Buck Bunny (2008).mp4"]


def test_an_audiobook_and_a_music_track_keep_their_audio_extension(world):
    world.fetcher.files["https://cdn.example/a.mp3"] = b"ID3" + b"\x00" * 100
    world.fetcher.content_type = "audio/mpeg"
    url = "https://cdn.example/a.mp3"
    assert world.run(target="audiobooks", title="Faust", author="Goethe", url=url, item_id="1") == (
        "done",
        None,
    )
    assert world.tree("Hörbücher") == ["Goethe/Faust/Faust.mp3"]
    assert world.run(
        target="music", title="Track", artist="Band", album="Album", url=url, item_id="2"
    ) == ("done", None)
    assert world.tree("Musik") == ["Band/Album/Track.mp3"]


def test_a_video_target_goes_into_the_youtube_library_under_its_channel(world):
    assert world.run(target="video", channel="ARD", title="Tagesschau") == ("done", None)
    assert world.tree("Youtube") == ["ARD/Tagesschau.mp4"]
    assert world.refresher.asked == ["Youtube"]


def test_the_file_name_is_ours_not_the_servers(world):
    """The server's name (Content-Disposition is never read) and the address's name do not
    appear; the title does. (A title with a slash is refused by the metadata itself.)"""
    world.fetcher.files["https://cdn.example/dl.php?id=9"] = MP4
    status = world.run(
        target="video", channel="ZDF", title="Heute Journal", url="https://cdn.example/dl.php?id=9",
        extension_hint="mp4",
    )  # fmt: skip
    assert status == ("done", None)
    assert world.tree("Youtube") == ["ZDF/Heute Journal.mp4"]


def test_a_high_priority_job_asks_for_the_refresh_at_once(world):
    job = world.queue(priority=1)
    assert world.worker().run_one()
    assert world.status(job.id) == ("done", None)
    assert world.refresher.immediate == [True]


def test_an_existing_file_is_not_overwritten_and_the_job_says_so(world):
    target = world.tmp / "Serien/Tatort/Season 01/Tatort - S01E07.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"other content")
    status = world.run()
    assert status[0] == "failed"
    assert "already exist" in status[1]
    assert target.read_bytes() == b"other content"
    assert world.leftovers() == []


def test_progress_and_details_are_reported_while_downloading_and_cleared_after(world):
    seen: dict[str, object] = {}
    worker = world.worker()
    world.fetcher.gate = threading.Event()
    job = world.queue()
    thread = threading.Thread(target=worker.run_one)
    thread.start()
    world.fetcher.gate.set()
    thread.join(5)
    assert world.status(job.id) == ("done", None)
    assert worker.progress == {}
    assert worker.details == {}
    hook = worker._progress(job)
    hook(50, 200)
    seen = worker.details[job.id]
    assert worker.progress[job.id] == 25
    assert seen["done_bytes"] == 50
    assert seen["total_bytes"] == 200


@pytest.mark.parametrize(
    ("target", "extra", "library"),
    [
        ("movies", {"year": 2008}, "Filme"),
        ("series", {"season": 1, "episode": 7}, "Serien"),
        ("audiobooks", {"author": "Autor"}, "Hörbücher"),
        ("music", {"artist": "Band", "album": "Album"}, "Musik"),
        ("video", {"channel": "ARD"}, "Youtube"),
    ],
)
def test_a_long_non_ascii_title_still_files_and_fits_the_file_system(
    tmp_path, target, extra, library
):
    """`Name` counts characters, the file system counts bytes. 200 CJK characters are 600
    bytes; the finished download used to be lost in `os.rename` (review #91)."""
    world = World(tmp_path)
    try:
        if target in {"audiobooks", "music"}:
            url = "https://cdn.example/a.mp3"
            world.fetcher.files[url] = b"ID3" + b"\x00" * 100
            world.fetcher.content_type = "audio/mpeg"
            extra = {**extra, "url": url}
        status = world.run(target=target, title="龍" * 200, **extra)
        assert status == ("done", None), status
        files = [p for p in (world.tmp / library).rglob("*") if p.is_file()]
        assert len(files) == 1
        relative = files[0].relative_to(world.tmp / library)
        assert all(len(part.encode()) <= 255 for part in relative.parts), relative
    finally:
        world.db.close()


def test_a_title_with_the_word_sample_is_still_filed(world):
    """The sample filter is for torrent packs; our one downloaded file is trusted (review #91)."""
    assert world.run(target="movies", title="The Sample", year=2008) == ("done", None)
    assert world.tree("Filme") == ["The Sample (2008)/The Sample (2008).mp4"]


@pytest.mark.parametrize(
    ("target", "extra", "library"),
    [
        ("movies", {"year": 2008}, "Filme"),
        ("series", {"season": 1, "episode": 7}, "Serien"),
        ("audiobooks", {"author": "Goethe"}, "Hörbücher"),
        ("music", {"artist": "Band", "album": "Album"}, "Musik"),
        ("video", {"channel": "ARD"}, "Youtube"),
    ],
)
def test_a_job_filed_before_a_crash_finishes_on_the_next_run(tmp_path, target, extra, library):
    """A crash between the hardlink into the library and the `done` row used to make the job
    fail forever (the re-download is a new inode; `execute` saw a conflict). Review #91."""
    world = World(tmp_path)
    try:
        if target in {"audiobooks", "music"}:
            url = "https://cdn.example/a.mp3"
            world.fetcher.files[url] = b"ID3" + b"\x00" * 100
            world.fetcher.content_type = "audio/mpeg"
            extra = {**extra, "url": url}
        job = world.queue(target=target, **extra)
        assert world.worker().run_one()
        assert world.status(job.id) == ("done", None)
        with world.db.transaction() as conn:
            conn.execute("UPDATE jobs SET status = 'queued' WHERE id = ?", (job.id,))
        assert world.worker().run_one()
        assert world.status(job.id) == ("done", None), world.status(job.id)
        assert len(world.tree(library)) == 1
    finally:
        world.db.close()


def test_a_source_removed_from_the_registry_fails_readably(world):
    job = world.queue()

    def gone(source: str, host: str) -> bool:
        raise UnknownSource(source)

    world.host_allowed = gone
    assert world.worker().run_one()
    assert world.status(job.id) == (
        "failed",
        "the search source is no longer available; pick the result again",
    )
    assert world.fetcher.calls == []


def test_the_worker_removes_stale_incomplete_folders_at_start(world):
    root = world.tmp / "downloads/incomplete/direct"
    (root / "deadbeef").mkdir(parents=True)
    (root / "deadbeef/download.part").write_bytes(b"x")
    (root / "deadbeef" / MARKER).write_bytes(b"")  # a folder this worker made (#128)
    world.worker()._sweep_workdirs()
    assert list(root.iterdir()) == []


def test_the_progress_hook_stops_before_the_volume_is_full(world, monkeypatch):
    class Usage:
        free = 0
        total = 0
        used = 0

    worker = world.worker()
    job = world.queue()
    monkeypatch.setattr("ytp.direct_jobs.shutil.disk_usage", lambda path: Usage())
    with pytest.raises(FetchError, match="not enough free space"):
        worker._progress(job)(FREE_SPACE_CHECK_BYTES, 2 * FREE_SPACE_CHECK_BYTES)


# --- refusals: the library and the incomplete folder stay empty ------------------------------


def nothing_left(world, library="Serien"):
    assert world.tree(library) == []
    assert world.leftovers() == []


def test_a_file_over_the_size_limit_is_refused_before_the_download(tmp_path):
    world = World(tmp_path, SEARCH_DIRECT_MAX_GB="1")
    try:
        status = world.run(size_bytes=2_000_000_000)
        assert status[0] == "failed"
        assert "SEARCH_DIRECT_MAX_GB (1 GB)" in status[1]
        assert world.fetcher.calls == []
        nothing_left(world)
    finally:
        world.db.close()


def test_a_file_that_turns_out_too_large_is_refused_during_the_download(world):
    world.fetcher.files[URL] = FetchError("too_large", "the file is larger than 90 GB")
    status = world.run()
    assert status == ("failed", "the file is larger than 90 GB")
    nothing_left(world)


def test_a_download_that_breaks_off_leaves_nothing(world):
    world.fetcher.files[URL] = FetchError("network", "cdn.example stopped answering")
    assert world.run() == ("failed", "cdn.example stopped answering")
    nothing_left(world)


def test_a_wrong_content_type_or_a_playlist_is_refused(world):
    world.fetcher.content_type = "application/vnd.apple.mpegurl"
    status = world.run()
    assert status == ("failed", "the server sent a stream playlist, not a file")
    nothing_left(world)
    world.fetcher.content_type = "video/mp4"
    world.fetcher.files[URL] = b"#EXTM3U\n#EXT-X-STREAM-INF\nchunk.ts\n"
    assert world.run(item_id="2") == ("failed", "the server sent a stream playlist, not a file")
    nothing_left(world)
    world.fetcher.files["https://cdn.example/x.m3u8"] = MP4
    assert world.run(item_id="3", url="https://cdn.example/x.m3u8") == (
        "failed",
        "the result is a stream playlist, not a file",
    )
    assert len(world.fetcher.calls) == 2, "the .m3u8 address was refused before any fetch"
    nothing_left(world)


def test_an_unknown_file_type_is_refused(world):
    world.fetcher.files["https://cdn.example/blob"] = b"\x00" * 50
    world.fetcher.content_type = "application/octet-stream"
    assert world.run(url="https://cdn.example/blob") == (
        "failed",
        "the file type of this download is not recognised",
    )
    nothing_left(world)


def test_an_audio_file_cannot_become_a_movie(world):
    world.fetcher.files["https://cdn.example/a.mp3"] = b"ID3" + b"\x00" * 50
    world.fetcher.content_type = "audio/mpeg"
    status = world.run(target="movies", year=2008, url="https://cdn.example/a.mp3")
    assert status == ("failed", "no video file found in the torrent")
    nothing_left(world, "Filme")


@pytest.mark.security
@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.example/x.mp4",  # not https
        "https://evil.example/x.mp4",  # not a host of the source
        "https://cdn.example.evil.net/x.mp4",
        "https://192.168.178.1/x.mp4",
        "https://user:pw@cdn.example/x.mp4",
        "file:///etc/passwd",
    ],
)
def test_an_address_the_source_may_not_use_is_refused_without_a_fetch(world, url):
    world.fetcher.files[url] = MP4
    status = world.run(url=url)
    assert status == ("failed", "the download address is not one this source may use")
    assert world.fetcher.calls == []
    nothing_left(world)


@pytest.mark.security
def test_the_host_check_is_asked_with_the_current_registry_not_the_stored_answer(world):
    """A source whose allowed hosts shrank after the job was made: the stored address is checked
    again when the job runs."""
    job = world.queue()
    world.allowed.clear()
    assert world.worker().run_one()
    assert world.status(job.id) == ("failed", "the download address is not one this source may use")
    assert world.fetcher.calls == []


def test_a_subdomain_of_an_allowed_host_passes_when_the_registry_says_so(world):
    url = "https://media.cdn.example/x.mp4"
    world.fetcher.files[url] = MP4
    assert world.run(url=url) == ("done", None)


def test_not_enough_free_space_fails_before_the_download(world):
    job = world.queue()
    assert world.worker(min_free_bytes=10**18).run_one()
    status = world.status(job.id)
    assert status[0] == "failed"
    assert "not enough free space" in status[1]
    assert world.fetcher.calls == []
    nothing_left(world)


def test_a_missing_library_folder_fails_with_a_hint(world):
    (world.tmp / "Serien").rmdir()
    status = world.run()
    assert status == ("failed", "the library folder Serien does not exist (run make layout)")


def test_stored_data_that_is_no_longer_valid_fails_readably(world):
    job, _ = jobs.submit_job(world.db, JOB_TYPE, "mediathek:x", '{"type":"direct","nope":1}')
    assert world.worker().run_one()
    assert world.status(job.id) == (
        "failed",
        "the stored job data is not valid any more; pick the result again",
    )
    job2, _ = world.queue(item_id="y"), None
    with world.db.transaction() as conn:
        conn.execute("UPDATE jobs SET external_id = 'mediathek:z' WHERE id = ?", (job2.id,))
    assert world.worker().run_one()
    assert world.status(job2.id) == (
        "failed",
        "the stored job data does not match its result; pick it again",
    )


def test_a_user_password_in_the_address_never_reaches_the_log(world, caplog):
    url = "https://user:secretpw@cdn.example/x.mp4"
    with caplog.at_level(logging.DEBUG):
        world.run(url=url)
    text = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "secretpw" not in text


def test_an_interrupted_job_is_run_again_from_the_start(world):
    job = world.queue()
    with world.db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'downloading' WHERE id = ?", (job.id,))
    assert jobs.requeue_interrupted(world.db, JOB_TYPE) == 1
    assert world.worker().run_one()
    assert world.status(job.id) == ("done", None)


# --- migration 0021 ----------------------------------------------------------------------------


def test_migration_0021_allows_direct_jobs_and_keeps_rows_ids_indexes_and_triggers(tmp_path):
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    before = [m for m in migrations if m.version < 21]
    dbmod.migrate(conn, before)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO jobs (id, type, external_id, metadata, status, priority, note) VALUES "
        "(1, 'magnet', 'aaaa', '{\"type\":\"movies\"}', 'done', 1, 'n'), "
        "(2, 'youtube', 'bbbb', '{}', 'failed', 0, NULL)"
    )
    conn.execute("DELETE FROM jobs WHERE id = 2")
    conn.execute(
        "INSERT INTO accounts (id, username, password_hash, role) VALUES (5, 'alice', 'x', 'user')"
    )
    conn.execute("INSERT INTO job_owners (job_id, account_id) VALUES (1, 5)")
    conn.execute("COMMIT")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO jobs (type, external_id) VALUES ('direct', 'm:1')")

    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 21])[0] == (
        "0021_direct_jobs.sql"
    )

    rows = conn.execute("SELECT id, type, external_id, status, priority, note FROM jobs").fetchall()
    assert [tuple(r) for r in rows] == [(1, "magnet", "aaaa", "done", 1, "n")]
    assert conn.execute("SELECT account_id FROM job_owners WHERE job_id = 1").fetchone()[0] == 5
    cursor = conn.execute("INSERT INTO jobs (type, external_id) VALUES ('direct', 'm:1')")
    assert cursor.lastrowid == 3, "the AUTOINCREMENT counter survived (id 2 is not reused)"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO jobs (type, external_id) VALUES ('scraper', 'x')")
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(jobs)")}
    assert {"jobs_type_external_id", "jobs_status_priority", "jobs_status_updated_at"} <= indexes
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert {"jobs_touch_updated_at", "job_dismissals_cleared"} <= triggers
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


# --- wiring: health, job list, retry, dashboard ----------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    from tests.helpers.app import started_client, stop_download_workers

    stop_download_workers(monkeypatch)
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


def queue_in(client, **meta) -> jobs.Job:
    values = {
        "source": "mediathek", "item_id": "abc/7", "url": URL, "title": "Tatort",
        "target": "series", "season": 1, "episode": 7,
    }  # fmt: skip
    values.update(meta)
    metadata = DirectJobMetadata(**values)
    job, _ = jobs.submit_job(
        client.app.state.db, JOB_TYPE, job_external_id("mediathek", values["item_id"]),
        metadata.to_json(),
    )  # fmt: skip
    return job


def test_the_direct_worker_runs_with_the_app_and_health_watches_its_thread(client):
    state = client.app.state
    assert state.direct_worker is not None
    assert state.direct_worker_thread.is_alive()
    assert client.get("/health").json()["checks"]["workers"] == "ok"
    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    state.direct_worker_thread = dead
    answer = client.get("/health")
    assert answer.status_code == 503
    assert answer.json()["checks"]["workers"] == "not running: direct"


def test_the_jobs_of_a_direct_season_are_told_apart_by_season_and_episode(client):
    """#101: three episodes of one show must not all read "Direct - Die Serie"."""
    for number in (1, 2, 3):
        queue_in(
            client,
            item_id=f"episode{number}xyz",
            target="series",
            title="Die Serie",
            season=1,
            episode=number,
        )
    labels = sorted(job["label"] for job in client.get("/api/jobs").json()["jobs"])
    assert labels == [
        "Direct - Die Serie S01E01",
        "Direct - Die Serie S01E02",
        "Direct - Die Serie S01E03",
    ]


def test_a_direct_job_has_a_label_a_kind_and_the_workers_progress_in_the_job_list(client):
    job = queue_in(client)
    (row,) = client.get("/api/jobs").json()["jobs"]
    assert (row["type"], row["kind"], row["label"]) == (
        "direct",
        "direct",
        "Direct - Tatort S01E07",
    )
    assert row["progress"] is None
    with client.app.state.db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'downloading' WHERE id = ?", (job.id,))
    client.app.state.direct_worker.progress[job.id] = 42
    client.app.state.direct_worker.details[job.id] = {
        "done_bytes": 42, "total_bytes": 100, "speed": 7, "eta": 8,
    }  # fmt: skip
    (row,) = client.get("/api/jobs").json()["jobs"]
    assert row["progress"] == 42
    (active,) = client.get("/api/dashboard").json()["active"]
    assert (active["progress"], active["done_bytes"], active["speed"]) == (42, 42, 7)


def test_a_failed_direct_job_is_retried_through_its_worker(client):
    job = queue_in(client)
    jobs.mark_failed(client.app.state.db, job.id, "boom")
    woken = []
    client.app.state.direct_worker.wake = lambda: woken.append(True)
    answer = client.post(f"/api/jobs/{job.id}/retry")
    assert answer.status_code == 200
    assert answer.json()["status"] == "queued"
    assert woken == [True]
    client.app.state.direct_worker = None
    jobs.mark_failed(client.app.state.db, job.id, "boom")
    assert client.post(f"/api/jobs/{job.id}/retry").status_code == 503


def test_migration_0021_keeps_every_column_index_trigger_and_the_sequence_of_jobs(tmp_path):
    """A table rebuild must carry everything a LATER migration added before it (0020 adds
    `queue_position`, #85): the columns are the same set, no index or trigger is lost, and the
    AUTOINCREMENT counter is unchanged. Generic on purpose: it reads the schema, it does not
    list it."""
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 21])
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO jobs (id, type, external_id, queue_position) VALUES (7, 'magnet', 'aaaa', 3)"
    )
    conn.execute("COMMIT")

    def schema():
        columns = {
            (r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
            for r in conn.execute("PRAGMA table_info(jobs)")
        }
        indexes = {}
        for index in conn.execute("PRAGMA index_list(jobs)"):
            if index["origin"] != "c":  # named indexes, not the ones a constraint makes
                continue
            cols = tuple(r["name"] for r in conn.execute(f"PRAGMA index_info({index['name']})"))
            indexes[index["name"]] = (cols, index["unique"])
        triggers = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'jobs'"
            )
        }
        sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jobs'").fetchone()
        return columns, indexes, triggers, sequence[0] if sequence else None

    columns_before, indexes_before, triggers_before, sequence_before = schema()
    assert {"id", "type", "external_id", "priority", "note", "queue_position"} <= {
        c[0] for c in columns_before
    }
    assert "jobs_queue_order" in indexes_before
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 21]) == [
        "0021_direct_jobs.sql"
    ]
    columns_after, indexes_after, triggers_after, sequence_after = schema()
    assert columns_after == columns_before, "0021 dropped or changed a column of jobs"
    assert set(indexes_before) <= set(indexes_after), "0021 lost an index of jobs"
    for name, definition in indexes_before.items():
        assert indexes_after[name] == definition, f"index {name} changed"
    assert triggers_before <= triggers_after, "0021 lost a trigger of jobs"
    assert sequence_after == sequence_before == 7
    assert tuple(conn.execute("SELECT id, queue_position FROM jobs").fetchone()) == (7, 3)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO jobs (type, external_id, queue_position) VALUES ('direct', 'q', 0)"
        )
    conn.close()
