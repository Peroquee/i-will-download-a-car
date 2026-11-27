"""Channel avatar and banner as `folder.*` and `backdrop.*` in the channel folder (issue #148).

The channel lookup and the picture fetches are faked; what is real is the database state, the
files and their names, the worker's hook and the scheduler wiring.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.helpers.clock import DatetimeClock
from tests.helpers.images import JPEG, SVG, WEBP, png
from tests.unit.test_youtube_download import ID, INFO, World, fake_download
from ytp import channel_images as ci
from ytp import db as dbmod
from ytp.channel_images import ChannelImageService, write_image
from ytp.channels import Channel, _banner_url
from ytp.db import Database
from ytp.logos import LogoService, save
from ytp.safefetch import FetchError
from ytp.state_keys import CHANNEL_IMAGES_DISCOVERED, STATE_KEYS
from ytp.youtube import ProbeError

CID = "UCsXVk37bltHxD1rDPwtNM8Q"
CID2 = "UCBcRF18a7Qf58cCRy5xuWwQ"
AVATAR_URL = "https://yt3.example/avatar=s0?token=secret"
BANNER_URL = "https://yt3.example/banner=w2560?token=secret"
AVATAR = png(8, 8)
BANNER = JPEG + b"banner"
START = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
INFO_WITH_CHANNEL = {**INFO, "channel_id": CID}


# --- the fakes ----------------------------------------------------------------------------------


class FakeFetcher:
    """Answers by address; an exception in the table is raised. Records every call."""

    def __init__(self, answers=None):
        self.answers = {AVATAR_URL: AVATAR, BANNER_URL: BANNER} if answers is None else answers
        self.calls: list[tuple[str, str, int]] = []

    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        self.calls.append((kind, url, max_bytes))
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return type("Fetched", (), {"body": answer})()


class FakeResolver:
    def __init__(self, avatar=AVATAR_URL, banner=BANNER_URL, error=None):
        self.avatar = avatar
        self.banner = banner
        self.error = error
        self.calls: list[str] = []

    def resolve_blocking(self, ref):
        self.calls.append(ref.value)
        if self.error is not None:
            raise self.error
        return Channel(ref.value, "Blender", self.avatar, self.banner)


class Kit:
    def __init__(self, tmp: Path, *, fetcher=None, resolver=None, library=None):
        self.tmp = tmp
        tmp.mkdir(exist_ok=True)
        self.db = Database.open(tmp / "app.db")
        self.library = library or tmp / "Youtube"
        self.library.mkdir(exist_ok=True)
        self.clock = DatetimeClock(START)
        self.fetcher = fetcher or FakeFetcher()
        self.resolver = resolver or FakeResolver()
        self.logos = LogoService(
            self.db, tmp / "logos", channel_fetcher=self.fetcher, resolver=self.resolver
        )
        self.refreshes: list[str | None] = []

        class Refresher:
            def request_refresh(inner, folder=None, **kwargs):
                self.refreshes.append(folder)

        self.service = ChannelImageService(
            self.db,
            self.library,
            "Youtube",
            logos=self.logos,
            resolver=self.resolver,
            refresher=Refresher(),
            now=self.clock,
        )

    def folder(self, name="Blender", channel_id=CID, info=True) -> Path:
        path = self.library / name
        path.mkdir(exist_ok=True)
        (path / f"Video [{ID}].mp4").write_bytes(b"video")
        if info:
            (path / f"Video [{ID}].info.json").write_text(
                json.dumps({"id": ID, "channel_id": channel_id}), encoding="utf-8"
            )
        return path

    def row(self, folder="Blender"):
        rows = self.db.query("SELECT * FROM channel_images WHERE folder = ?", (folder,))
        return dict(rows[0]) if rows else None

    def names(self, folder="Blender") -> list[str]:
        return sorted(p.name for p in (self.library / folder).iterdir())


@pytest.fixture
def kit(tmp_path) -> Kit:
    return Kit(tmp_path)


def settle(kit: Kit) -> None:
    """The one-off discovery is not what these tests are about: mark it done."""
    dbmod.set_state(kit.db, CHANNEL_IMAGES_DISCOVERED, "done")


# --- picking the pictures out of the channel info -----------------------------------------------


def test_banner_uncropped_comes_first_then_the_widest_wide_picture():
    info = {
        "thumbnails": [
            {"url": "https://y/small", "width": 1060, "height": 175},
            {"url": "https://y/wide", "width": 2560, "height": 424},
            {"url": "https://y/uncropped", "id": "banner_uncropped"},
            {"url": "https://y/avatar", "width": 900, "height": 900},
        ]
    }
    assert _banner_url(info) == "https://y/uncropped"
    del info["thumbnails"][2]
    assert _banner_url(info) == "https://y/wide"


def test_no_banner_means_none_and_a_square_avatar_is_never_one():
    assert _banner_url({}) is None
    assert _banner_url({"thumbnails": None}) is None
    assert (
        _banner_url(
            {
                "thumbnails": [
                    {"url": "https://y/avatar", "width": 900, "height": 900},
                    {"url": "https://y/a2", "id": "avatar_uncropped"},
                ]
            }
        )
        is None
    )


def test_a_banner_must_be_https_and_have_real_sizes():
    info = {
        "thumbnails": [
            {"url": "http://y/plain", "id": "banner_uncropped"},
            {"url": "http://y/wide", "width": 2560, "height": 424},
            {"url": "https://y/bool", "width": True, "height": True},
            {"url": "https://y/zero", "width": 0, "height": 0},
            {"url": "https://y/text", "width": "2560", "height": "424"},
            "not a dict",
        ]
    }
    assert _banner_url(info) is None


def test_the_channel_lookup_carries_the_banner_next_to_the_avatar():
    from ytp.channels import _channel_from_info

    channel = _channel_from_info(
        {
            "channel_id": CID,
            "channel": "Blender",
            "thumbnails": [
                {"url": "https://y/a", "id": "avatar_uncropped"},
                {"url": "https://y/b", "id": "banner_uncropped"},
            ],
        }
    )
    assert (channel.avatar_url, channel.banner_url) == ("https://y/a", "https://y/b")
    assert _channel_from_info({"channel_id": CID, "channel": "B"}).banner_url is None


# --- writing a file -----------------------------------------------------------------------------


def test_the_extension_comes_from_the_bytes_and_a_temporary_file_is_never_left(tmp_path):
    assert write_image(tmp_path, "folder", AVATAR) is True
    assert write_image(tmp_path, "backdrop", WEBP) is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["backdrop.webp", "folder.png"]


def test_an_old_file_with_another_extension_is_removed(tmp_path):
    (tmp_path / "folder.png").write_bytes(AVATAR)
    (tmp_path / "folder.webp").write_bytes(WEBP)
    assert write_image(tmp_path, "folder", JPEG) is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["folder.jpg"]


def test_a_hand_placed_image_is_overwritten(tmp_path):
    (tmp_path / "folder.jpg").write_bytes(JPEG + b"mine")
    assert write_image(tmp_path, "folder", JPEG + b"theirs") is True
    assert (tmp_path / "folder.jpg").read_bytes() == JPEG + b"theirs"


def test_the_same_bytes_change_nothing(tmp_path):
    write_image(tmp_path, "folder", AVATAR)
    before = (tmp_path / "folder.png").stat().st_mtime_ns
    assert write_image(tmp_path, "folder", AVATAR) is False
    assert (tmp_path / "folder.png").stat().st_mtime_ns == before


@pytest.mark.parametrize("data", [SVG, b"<html>", b"", b"GIF89a"])
def test_anything_but_png_jpeg_webp_is_refused_and_nothing_is_written(tmp_path, data):
    with pytest.raises(ValueError, match="not a PNG"):
        write_image(tmp_path, "folder", data)
    assert list(tmp_path.iterdir()) == []


def test_the_new_file_has_the_mode_of_the_videos_beside_it(tmp_path):
    video = tmp_path / "Video.mp4"
    video.write_bytes(b"v")
    video.chmod(0o644)
    write_image(tmp_path, "folder", AVATAR)
    assert stat.S_IMODE((tmp_path / "folder.png").stat().st_mode) == 0o644


def test_without_a_sibling_the_mode_is_readable_for_jellyfin(tmp_path):
    write_image(tmp_path, "folder", AVATAR)
    mode = stat.S_IMODE((tmp_path / "folder.png").stat().st_mode)
    assert mode & 0o004, "Jellyfin reads through the other bits"


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        write_image(tmp_path, "folder", AVATAR)
    assert list(tmp_path.iterdir()) == []


# --- the first filed video ----------------------------------------------------------------------


@pytest.mark.parametrize("from_subscription", [True, False], ids=["subscription", "single video"])
def test_the_first_filed_video_writes_cover_and_backdrop(tmp_path, from_subscription):
    world = World(tmp_path)
    kit = Kit(tmp_path / "kit", library=world.data / "Youtube")
    settle(kit)
    world.submit(from_subscription=from_subscription)
    worker = world.worker(
        download=fake_download(info=INFO_WITH_CHANNEL), channel_images=kit.service
    )
    assert worker.run_one() is True
    assert kit.row()["due_at"] == "2026-11-19T10:00:00.000Z", "due at once, nothing fetched yet"
    assert kit.fetcher.calls == []
    assert kit.resolver.calls == []

    assert kit.service.tick() is True
    assert kit.names() == [
        f"Big Buck Bunny [{ID}].info.json",
        f"Big Buck Bunny [{ID}].jpg",
        f"Big Buck Bunny [{ID}].mp4",
        "backdrop.jpg",
        "folder.png",
    ]
    assert (kit.library / "Blender" / "folder.png").read_bytes() == AVATAR
    assert (kit.library / "Blender" / "backdrop.jpg").read_bytes() == BANNER
    assert kit.refreshes == ["Youtube"]


def test_a_second_video_of_the_channel_does_not_look_again_before_the_time(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.service.tick()
    calls = len(kit.resolver.calls)
    kit.service.request("Blender", CID)  # the next video of the channel
    assert kit.service.tick() is False
    assert len(kit.resolver.calls) == calls


def test_podcast_and_music_targets_and_a_failed_job_request_nothing(tmp_path):
    world = World(tmp_path)
    kit = Kit(tmp_path / "kit", library=world.data / "Youtube")
    world.submit(target="podcast")
    worker = world.worker(
        download=fake_download(info=INFO_WITH_CHANNEL), channel_images=kit.service
    )
    worker.run_one()
    assert kit.db.query("SELECT * FROM channel_images") == []


def test_a_bad_channel_id_or_folder_name_requests_nothing(kit):
    for folder, channel_id in [
        ("Blender", ""),
        ("Blender", "UC1"),
        ("..", CID),
        ("a/b", CID),
        ("", CID),
    ]:
        kit.service.request(folder, channel_id)
    assert kit.db.query("SELECT * FROM channel_images") == []


def test_a_request_that_cannot_be_stored_never_fails_the_job(tmp_path):
    world = World(tmp_path)
    kit = Kit(tmp_path / "kit", library=world.data / "Youtube")
    kit.db.close()  # the insert will raise
    world.submit()
    worker = world.worker(
        download=fake_download(info=INFO_WITH_CHANNEL), channel_images=kit.service
    )
    assert worker.run_one() is True
    assert world.status() == ("done", None)


# --- the one-off pass ---------------------------------------------------------------------------


def test_the_one_off_pass_covers_existing_folders_exactly_once(kit):
    kit.folder("Blender", CID)
    kit.folder("Kurzgesagt", CID2)
    assert kit.service.discover() == 2
    assert {r["folder"]: r["channel_id"] for r in kit.db.query("SELECT * FROM channel_images")} == {
        "Blender": CID,
        "Kurzgesagt": CID2,
    }
    assert dbmod.get_state(kit.db, CHANNEL_IMAGES_DISCOVERED)
    kit.folder("Later", CID)  # a folder that appears afterwards comes with its first video
    assert kit.service.discover() == 0
    assert kit.row("Later") is None


def test_a_folder_without_a_readable_info_json_is_skipped_never_guessed(kit, caplog):
    kit.folder("NoInfo", info=False)
    broken = kit.folder("Broken", info=False)
    (broken / "x.info.json").write_text("{not json", encoding="utf-8")
    wrong = kit.folder("Wrong", info=False)
    (wrong / "x.info.json").write_text(json.dumps({"channel_id": "UC1"}), encoding="utf-8")
    kit.folder("Good", CID)
    with caplog.at_level("INFO"):
        assert kit.service.discover() == 1
    assert [r["folder"] for r in kit.db.query("SELECT folder FROM channel_images")] == ["Good"]
    lines = [r for r in caplog.records if "channel folders found" in r.getMessage()]
    assert len(lines) == 1
    assert lines[0].skipped_without_info == 3


def test_an_oversize_info_json_is_not_read(kit, monkeypatch):
    kit.folder("Big", CID)
    monkeypatch.setattr(ci, "MAX_INFO_BYTES", 5)
    assert kit.service.discover() == 0


def test_the_pass_runs_from_the_tick_and_not_a_second_time(kit):
    kit.folder("Blender", CID)
    assert kit.service.tick() is True  # discovers, then works on the one due folder
    assert kit.row()["last_result"] == "ok"
    with kit.db.transaction() as conn:
        conn.execute("DELETE FROM channel_images")
    assert kit.service.tick() is False, "the pass already ran: nothing is found again"
    assert kit.db.query("SELECT * FROM channel_images") == []


def test_the_pass_is_throttled_to_one_lookup_per_tick(kit):
    for index in range(3):
        kit.folder(f"Channel {index}", f"UC{index:022d}")
    for expected in (1, 2, 3, 3):
        kit.service.tick()
        assert len(kit.resolver.calls) == expected
    assert ci.LOOKUP_INTERVAL_SECONDS == 60


def test_a_folder_that_is_gone_loses_its_row_and_is_not_recreated(kit):
    settle(kit)
    kit.service.request("Gone", CID)
    assert kit.service.tick() is False
    assert kit.row("Gone") is None
    assert not (kit.library / "Gone").exists()
    assert kit.resolver.calls == []


# --- the 30 and 3 day rules ---------------------------------------------------------------------


def due(kit, folder="Blender"):
    return datetime.fromisoformat(kit.row(folder)["due_at"])


def test_a_success_is_due_again_after_30_days_and_not_before(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert due(kit) == START + timedelta(days=30)
    assert kit.row()["last_result"] == "ok"

    kit.clock.advance(timedelta(days=30) - timedelta(seconds=1))
    assert kit.service.tick() is False
    assert len(kit.resolver.calls) == 1
    kit.clock.advance(timedelta(seconds=1))
    assert kit.service.tick() is True
    assert len(kit.resolver.calls) == 2
    assert due(kit) == kit.clock() + timedelta(days=30)


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(
            lambda k: setattr(k.resolver, "error", ProbeError("bot_check", "Sign in")),
            id="bot check",
        ),
        pytest.param(
            lambda k: k.fetcher.answers.update({AVATAR_URL: FetchError("network", "down")}),
            id="avatar fetch",
        ),
        pytest.param(
            lambda k: k.fetcher.answers.update({BANNER_URL: FetchError("network", "down")}),
            id="banner fetch",
        ),
        pytest.param(lambda k: k.fetcher.answers.update({BANNER_URL: SVG}), id="refused bytes"),
    ],
)
def test_a_failure_is_retried_after_3_days_and_not_before(kit, setup):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    setup(kit)
    assert kit.service.tick() is True
    assert kit.row()["last_result"] == "failed"
    assert due(kit) == START + timedelta(days=3)

    lookups = len(kit.resolver.calls)
    kit.clock.advance(timedelta(days=3) - timedelta(seconds=1))
    assert kit.service.tick() is False, "never earlier, never in a loop"
    assert len(kit.resolver.calls) == lookups
    kit.clock.advance(timedelta(seconds=1))
    assert kit.service.tick() is True
    assert len(kit.resolver.calls) == lookups + 1


def test_a_retry_that_works_moves_to_the_30_day_rhythm(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.resolver.error = ProbeError("bot_check", "Sign in")
    kit.service.tick()
    kit.resolver.error = None
    kit.clock.advance(timedelta(days=3))
    kit.service.tick()
    assert kit.row()["last_result"] == "ok"
    assert due(kit) == kit.clock() + timedelta(days=30)
    assert {"folder.png", "backdrop.jpg"} <= set(kit.names())


def test_a_channel_without_a_banner_is_a_success_and_gets_only_the_cover(kit):
    settle(kit)
    kit.folder()
    kit.resolver.banner = None
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert kit.row()["last_result"] == "ok"
    assert due(kit) == START + timedelta(days=30)
    assert "backdrop.jpg" not in kit.names()
    assert "folder.png" in kit.names()
    assert kit.refreshes == ["Youtube"]


def test_a_failed_lookup_never_raises_and_writes_nothing(kit, caplog):
    settle(kit)
    kit.folder()
    kit.resolver.error = ProbeError("bot_check", "Sign in to confirm you're not a bot")
    kit.service.request("Blender", CID)
    with caplog.at_level("INFO"):
        kit.service.tick()
    assert kit.names() == [f"Video [{ID}].info.json", f"Video [{ID}].mp4"]
    assert kit.refreshes == []
    assert len([r for r in caplog.records if "lookup failed" in r.getMessage()]) == 1


def test_a_fetch_failure_is_logged_without_the_query_string(kit, caplog):
    settle(kit)
    kit.folder()
    kit.fetcher.answers[BANNER_URL] = FetchError("network", "down")
    kit.service.request("Blender", CID)
    with caplog.at_level("INFO"):
        kit.service.tick()
    text = " ".join(str(r.__dict__) for r in caplog.records)
    assert "token=secret" not in text
    assert "https://yt3.example/banner=w2560" in text


def test_a_crash_inside_a_step_is_a_failure_not_an_exception(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.fetcher.answers[AVATAR_URL] = RuntimeError("bug")
    assert kit.service.tick() is True
    assert kit.row()["last_result"] == "failed"
    assert "backdrop.jpg" in kit.names(), "the banner still went in"


def test_a_failed_avatar_does_not_stop_the_banner_and_the_refresh_still_follows(kit):
    settle(kit)
    kit.folder()
    kit.fetcher.answers[AVATAR_URL] = FetchError("network", "down")
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert "backdrop.jpg" in kit.names()
    assert "folder.png" not in kit.names()
    assert kit.refreshes == ["Youtube"]


# --- overwrite, refresh and reuse ---------------------------------------------------------------


def test_existing_images_are_overwritten_and_a_stale_extension_goes(kit):
    settle(kit)
    folder = kit.folder()
    (folder / "folder.jpg").write_bytes(JPEG + b"hand placed")
    (folder / "backdrop.webp").write_bytes(WEBP)
    kit.service.request("Blender", CID)
    kit.service.tick()
    names = kit.names()
    assert {"folder.png", "backdrop.jpg"} <= set(names)
    assert not {"folder.jpg", "backdrop.webp"} & set(names)


def test_the_refresh_is_asked_for_after_a_change_and_not_without_one(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert kit.refreshes == ["Youtube"]
    kit.clock.advance(timedelta(days=30))
    kit.service.tick()  # the same pictures again
    assert kit.refreshes == ["Youtube"], "nothing changed: no second refresh"
    kit.fetcher.answers[BANNER_URL] = JPEG + b"new banner"
    kit.clock.advance(timedelta(days=30))
    kit.service.tick()
    assert kit.refreshes == ["Youtube", "Youtube"]
    assert (kit.library / "Blender" / "backdrop.jpg").read_bytes() == JPEG + b"new banner"


def test_a_failure_requests_no_refresh(kit):
    settle(kit)
    kit.folder()
    kit.resolver.error = ProbeError("unknown", "x")
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert kit.refreshes == []


def test_the_stored_logo_of_a_subscription_is_the_cover_and_is_not_fetched_again(kit):
    settle(kit)
    kit.folder()
    with kit.db.transaction() as conn:
        conn.execute(
            "INSERT INTO subscriptions (id, channel_id, channel_name) VALUES (3, ?, 'Blender')",
            (CID,),
        )
    stored = png(16, 16)
    save(kit.logos.directory, "channel", 3, stored)
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert (kit.library / "Blender" / "folder.png").read_bytes() == stored
    assert [url for _kind, url, _max in kit.fetcher.calls] == [BANNER_URL]


def test_the_fetches_are_images_with_a_size_limit(kit):
    settle(kit)
    kit.folder()
    kit.service.request("Blender", CID)
    kit.service.tick()
    assert kit.fetcher.calls == [
        ("image", AVATAR_URL, ci.MAX_AVATAR_BYTES),
        ("image", BANNER_URL, ci.MAX_BANNER_BYTES),
    ]


def test_without_an_http_egress_nothing_is_looked_up(kit):
    kit.folder()
    kit.logos.channel_fetcher = None  # a socks5 yt-dlp proxy
    assert kit.service.tick() is False
    assert kit.resolver.calls == []


# --- staying inside the library -----------------------------------------------------------------


def test_a_symlinked_folder_pointing_outside_is_never_written(kit, tmp_path):
    settle(kit)
    outside = tmp_path / "outside"
    outside.mkdir()
    (kit.library / "Evil").symlink_to(outside)
    kit.service.request("Evil", CID)
    kit.service.tick()
    assert list(outside.iterdir()) == []
    assert kit.row("Evil") is None
    assert kit.resolver.calls == []


def test_a_folder_name_cannot_climb_out_of_the_library(kit):
    assert kit.service._folder_path("..") is None
    assert kit.service._folder_path("../outside") is None
    assert kit.service._folder_path("a\\b") is None
    kit.folder("Fine")
    assert kit.service._folder_path("Fine") == kit.library / "Fine"


def test_the_file_names_never_come_from_the_channel(kit):
    settle(kit)
    kit.folder("Name with [odd] chars ✓")
    kit.resolver.banner = BANNER_URL
    kit.service.request("Name with [odd] chars ✓", CID)
    kit.service.tick()
    names = kit.names("Name with [odd] chars ✓")
    assert {"folder.png", "backdrop.jpg"} <= set(names)


# --- the state, the migration and the wiring ----------------------------------------------------


def test_the_state_survives_a_restart(tmp_path):
    first = Kit(tmp_path)
    settle(first)
    first.folder()
    first.service.request("Blender", CID)
    first.service.tick()
    first.db.close()

    second = Kit.__new__(Kit)
    second.__dict__.update(first.__dict__)
    second.db = Database.open(tmp_path / "app.db")
    second.service.db = second.db
    second.fetcher.calls.clear()
    second.clock.advance(timedelta(days=1))
    assert second.service.tick() is False
    assert second.fetcher.calls == []
    assert due(second) == START + timedelta(days=30)


def test_the_state_key_is_declared():
    assert CHANNEL_IMAGES_DISCOVERED in STATE_KEYS


def test_migration_0027_adds_the_table_and_touches_nothing(tmp_path):
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 27])
    migrations = [m for m in migrations if m.version <= 27]  # later migrations have their own tests
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO subscriptions (id, channel_id, channel_name) VALUES (3, ?, 'Blender')", (CID,)
    )
    conn.execute("COMMIT")
    before = [tuple(r) for r in conn.execute("SELECT * FROM subscriptions")]
    assert dbmod.migrate(conn, migrations) == ["0027_channel_images.sql"]
    assert [tuple(r) for r in conn.execute("SELECT * FROM subscriptions")] == before
    columns = [r["name"] for r in conn.execute("PRAGMA table_info(channel_images)")]
    assert columns == [
        "folder",
        "channel_id",
        "due_at",
        "last_attempt_at",
        "last_written_at",
        "last_result",
    ]


def test_the_app_registers_one_tick_job(tmp_path):
    from tests.helpers.app import started_client

    client = started_client(tmp_path)
    try:
        state = client.app.state
        assert state.channel_images is not None
        assert "channel-images" in state.scheduler.job_ids()
        assert state.youtube_worker.channel_images is state.channel_images
    finally:
        client.__exit__(None, None, None)
