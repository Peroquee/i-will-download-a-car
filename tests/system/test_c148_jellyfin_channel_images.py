"""A channel folder's `folder.jpg` and `backdrop.jpg` become its cover and background in the real
Jellyfin (issue #148).

    YTP_NETWORK_TESTS=1 YTP_JELLYFIN_URL=http://192.168.178.108:8096 YTP_JELLYFIN_API_KEY=... \
      YTP_JELLYFIN_TEST_FOLDER=/data/Youtube \
      pytest tests/system/test_c148_jellyfin_channel_images.py

`YTP_JELLYFIN_TEST_FOLDER` is the YouTube library folder on THIS machine that Jellyfin also sees.
The test makes a channel folder in it with a one-second video (made with ffmpeg; the test is
skipped without it), writes `folder.jpg` and `backdrop.jpg` with the app's own writer, lets the
app's `LibraryRefresher` ask Jellyfin to refresh, waits until the folder's item has a Primary and a
Backdrop image, and removes everything again (with one more refresh). The key is never printed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from tests.helpers.images import JPEG
from tests.system.test_c11_jellyfin_discovery import (
    FOLDER,
    KEY,
    URL,
    WAIT_SECONDS,
    items_below,
    library_with_folder,
    wait_until,
)
from ytp.channel_images import BACKDROP_STEM, COVER_STEM, write_image
from ytp.clients.jellyfin import JellyfinClient, LibraryRefresher

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs a real Jellyfin)",
    ),
    pytest.mark.skipif(
        not (URL and KEY and FOLDER),
        reason="set YTP_JELLYFIN_URL, YTP_JELLYFIN_API_KEY and YTP_JELLYFIN_TEST_FOLDER",
    ),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg makes the test video"),
]


def make_video(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
        timeout=60,
    )  # fmt: skip


def folder_item(library_id: str, name: str) -> dict | None:
    for item in items_below(library_id):
        if str(item.get("Path", "")).rstrip("/").endswith(f"/{name}"):
            return item
    return None


def has_images(library_id: str, name: str) -> bool:
    item = folder_item(library_id, name)
    return bool(item and item.get("ImageTags", {}).get("Primary") and item.get("BackdropImageTags"))


def test_the_folder_images_become_primary_and_backdrop_in_jellyfin():
    client = JellyfinClient(URL, KEY)
    library_folder = Path(FOLDER)
    assert library_folder.is_dir(), f"{FOLDER} is not a folder on this machine"
    library = library_with_folder(library_folder.name)
    assert library, f"no Jellyfin library has a location ending in {library_folder.name!r}"
    library_id = str(library["ItemId"])

    token = uuid.uuid4().hex[:10]
    name = f"ytp-channel-images-test-{token}"
    channel = library_folder / name
    refresher = LibraryRefresher(client, quiet_seconds=0)
    try:
        channel.mkdir(mode=0o755)
        make_video(channel / f"Test video [{token}].mp4")
        (channel / f"Test video [{token}].mp4").chmod(0o644)  # Jellyfin reads through "other"
        assert write_image(channel, COVER_STEM, JPEG + b"cover")
        assert write_image(channel, BACKDROP_STEM, JPEG + b"backdrop")
        channel.chmod(0o755)
        assert not has_images(library_id, name), "images listed before any refresh"
        refresher.request_refresh(library_folder.name)
        assert refresher.flush_due(), "the refresher did not send the refresh"
        assert wait_until(lambda: has_images(library_id, name), WAIT_SECONDS), (
            f"the item of {name} has no Primary and Backdrop image within {WAIT_SECONDS:.0f} s; "
            f"item: {folder_item(library_id, name)}"
        )
    finally:
        shutil.rmtree(channel, ignore_errors=True)
        refresher.request_refresh(library_folder.name)  # let Jellyfin forget it; best effort
        refresher.flush_due()
