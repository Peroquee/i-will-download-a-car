"""The music of a YouTube playlist becomes a playlist in the real Jellyfin that EVERY user sees, and
its videos a collection (issue #156). The one thing no fake can prove: that Jellyfin 10.11 makes a
playlist with `IsPublic` through an API key, that the app finds its items by path, and that the
order is kept.

    YTP_NETWORK_TESTS=1 YTP_JELLYFIN_URL=http://192.168.178.108:8096 YTP_JELLYFIN_API_KEY=... \
      YTP_JELLYFIN_MUSIC_FOLDER=/data/Musik \
      pytest tests/system/test_c156_jellyfin_playlists.py

`YTP_JELLYFIN_MUSIC_FOLDER` is the music library folder on THIS machine that Jellyfin also sees.
The test makes a folder with two one-second tracks (made with ffmpeg; skipped without it), notes
them like a finished download, lets the app's `LibraryRefresher` ask Jellyfin to scan, runs the
app's `PlaylistSync` until both are in a playlist, asks Jellyfin whether that playlist is open to
all users and in which order it holds the tracks, and removes the playlist, the files and the
folder again (with one more scan). The key is never printed. If Jellyfin cannot share a playlist
this way, the test says so and the feature must not be relied on (see docs/jellyfin.md).
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.system.test_c11_jellyfin_discovery import KEY, URL, WAIT_SECONDS, wait_until
from ytp import playlist_files, playlist_store
from ytp.clients.jellyfin import JellyfinClient, LibraryRefresher
from ytp.db import Database
from ytp.playlist_sync import PlaylistSync

MUSIC = os.environ.get("YTP_JELLYFIN_MUSIC_FOLDER", "")
PLAYLIST = "PLsystemtest" + "a" * 22

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs a real Jellyfin)",
    ),
    pytest.mark.skipif(
        not (URL and KEY and MUSIC),
        reason="set YTP_JELLYFIN_URL, YTP_JELLYFIN_API_KEY and YTP_JELLYFIN_MUSIC_FOLDER",
    ),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg makes the test tracks"),
]


class InOrder:
    """The playlist's order, as `PlaylistRuns.order` gives it: the second track first."""

    def order(self, playlist_id):
        return {"vidsystem02": 0, "vidsystem01": 1}


def make_track(path: Path, frequency: int) -> None:
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency={frequency}:d=1",
            "-c:a", "aac", str(path),
        ],
        check=True,
        timeout=60,
    )  # fmt: skip


def call(method: str, path: str):
    parts = urlsplit(URL)
    conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=20)
    try:
        conn.request(method, path, headers={"Authorization": f'MediaBrowser Token="{KEY}"'})
        response = conn.getresponse()
        text = response.read().decode()
        return response.status, (json.loads(text) if text.strip() else None)
    finally:
        conn.close()


def test_the_music_of_a_playlist_is_a_playlist_open_to_every_user_in_the_playlists_order(tmp_path):
    music = Path(MUSIC)
    assert music.is_dir(), f"{MUSIC} is not a folder on this machine"
    folder = music / f"ytp-test-{uuid.uuid4().hex[:8]}" / "Singles"
    folder.mkdir(parents=True)
    client = JellyfinClient(URL, KEY)
    refresher = LibraryRefresher(client, quiet_seconds=0, max_wait_seconds=0)
    db = Database.open(tmp_path / "app.db")
    playlist_id = None
    try:
        row = playlist_store.remember(db, PLAYLIST, f"ytp system test {folder.parent.name}", "")
        for number, frequency in ((1, 440), (2, 660)):
            make_track(folder / f"Track {number}.m4a", frequency)
            relpath = f"{folder.parent.name}/Singles/Track {number}.m4a"
            playlist_files.record(db, number, row.id, f"vidsystem0{number}", "music", relpath)
        sync = PlaylistSync(db, client, InOrder(), {"music": music.name})

        def made() -> bool:
            refresher.request_refresh(music.name, immediate=True)
            refresher.flush_due()
            sync.tick()
            current = playlist_store.get(db, row.id)
            return bool(current and current.jellyfin_playlist)

        assert wait_until(made, WAIT_SECONDS), "no playlist appeared: is the music scanned?"
        playlist_id = playlist_store.get(db, row.id).jellyfin_playlist

        def all_found() -> bool:
            sync.tick()
            files = playlist_files.of_playlist(db, row.id, "music")
            return all(f.synced_at for f in files)

        assert wait_until(all_found, WAIT_SECONDS), "the second track was not found in Jellyfin"
        # whether it is open to every user: Jellyfin's own answer
        status, info = call("GET", f"/Playlists/{playlist_id}")
        assert status == 200, f"Jellyfin 10.9+ answers GET /Playlists/<id>, this one said {status}"
        assert info.get("OpenAccess") is True, f"the playlist is not open to every user: {info}"
        owner = client.users()[0].id
        _, items = call("GET", f"/Playlists/{playlist_id}/Items?userId={owner}")
        names = [item["Name"] for item in items["Items"]]
        assert [n[:7] for n in names] == ["Track 2", "Track 1"], f"not in the order: {names}"
    finally:
        if playlist_id:
            call("DELETE", f"/Items/{playlist_id}")
        shutil.rmtree(folder.parent, ignore_errors=True)
        refresher.request_refresh(music.name, immediate=True)
        refresher.flush_due()
        db.close()
