"""A real browser against the real app (issue #43). Gated: needs Docker and internet.

    YTP_NETWORK_TESTS=1 pytest tests/system/test_c43_browser.py

The app runs in this process (uvicorn on 127.0.0.1, a temp data folder, a stand-in for the YouTube
lookup and for the download so nothing leaves the machine). Headless Chromium runs in the Playwright
container with the host's network and executes `browser/ui_checks.py`: the form makes a job, the
navigation and the VPN bar go where they say, a page without its scripts ends on the reload page,
and an update while a page is open gets a banner. Since #44 it also covers the sign-in: a visitor
sees only the form, a wrong password is refused and braked, the session cookie is HttpOnly and
SameSite=Strict, logout ends the session, an admin and a user see different tabs, and the admin
makes the user on the accounts page. Since #79 it opens a subscription's Settings window, changes
the resolution and the check interval, and saves the server defaults. Since #80 it switches the
check mode in that window and saves the smart-mode numbers on the accounts page. Since #95/#96 it
also drives the search page with fake sources (#96): a hostile title stays text, a source that
times out warns next to the hits, a disallowed host gets no link, and a YouTube or torrent hit
becomes a job (the fake qBittorrent receives the magnet). Since #100 it ticks three hits, downloads
them together with one shared target and one failing hit, and checks the summary and the two jobs.
Not part of the pipeline: the image is
large; run it on the VM. `YTP_PLAYWRIGHT_IMAGE` overrides the image (Python
and the browsers); the matching `playwright` package is installed with pip inside the container
(`YTP_PLAYWRIGHT_VERSION`).
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from tests.helpers import docker
from tests.helpers.accounts_app import ADMIN, PASSWORD, fast_hash
from tests.helpers.fake_qbittorrent import FakeQbittorrent, qbit_env
from tests.helpers.fake_search import (
    FakeAdapter,
    context,
    fake_registry,
    many_adapter,
    mediathek_adapter,
    result,
    spec_for,
)
from tests.helpers.net import free_port
from ytp import subscriptions
from ytp.config import Settings
from ytp.main import create_app
from ytp.search.base import DownloadPlan
from ytp.search.service import SearchService
from ytp.youtube import VideoInfo

pytestmark = [
    pytest.mark.real_auth,  # the real sign-in, not the test admin of tests/conftest.py
    pytest.mark.docker,
    pytest.mark.network,
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs internet)",
    ),
]

# The image has the browsers, not the Python package: the same version is installed with pip
# inside the container first (the browsers and the package must match).
PLAYWRIGHT_VERSION = os.environ.get("YTP_PLAYWRIGHT_VERSION", "1.49.1")
IMAGE = os.environ.get(
    "YTP_PLAYWRIGHT_IMAGE", f"mcr.microsoft.com/playwright/python:v{PLAYWRIGHT_VERSION}-jammy"
)
CHECKS = Path(__file__).parent / "browser" / "ui_checks.py"
ENV = {
    "MEDIA_DIR_MOVIES": "Filme",
    "MEDIA_DIR_SERIES": "Serien",
    "MEDIA_DIR_AUDIOBOOKS": "Hörbücher",
    "MEDIA_DIR_MUSIC": "Musik",
    "MEDIA_DIR_PODCASTS": "Podcasts",
    "MEDIA_DIR_YOUTUBE": "Youtube",
    "SUBSCRIPTION_POLL_MINUTES": "0",
    "PODCAST_POLL_MINUTES": "0",
}


class StandInProbe:
    async def probe(self, ref):
        return VideoInfo(
            video_id=ref.video_id,
            url=ref.url,
            title="Big Buck Bunny",
            channel="Blender Foundation",
            channel_id="UCSMOQeBJ2RAnuFungnQOxLg",
            duration=635,
            thumbnail="",
        )


class NoDownload:
    def download(self, *args, **kwargs):
        raise RuntimeError("the browser test downloads nothing")


VIDEO_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
MAGNET = "magnet:?xt=urn:btih:" + "e" * 40 + "&dn=Big%20Buck%20Bunny"


def search_service(app):
    """The fake sources of the search page (#95, #96): three hits and one source that times out.

    Built like in the unit tests (`tests/helpers/fake_search.py`); nothing here uses the network.
    `slow` misses its deadline, so the page must show its warning next to the hits.
    """
    archive = FakeAdapter(
        spec_for(
            "archive",
            label="Archive",
            kinds=("torrent", "direct", "youtube"),
            allowed_hosts=("archive.example",),
        ),
        results=[
            result(
                "archive",
                "hostile1",
                title="<img src=x onerror=alert(1)>",
                page_url="https://archive.example/item/hostile1",
                size_bytes=1234,
                licence="",
                kind="torrent",
                seeders=0,
                suggested_target="movies",
                suggested_metadata={
                    "title": "Hostile",
                    "year": 2024,
                    "artist": "Artist",
                    "album": "Album",
                },
            ),
            result(
                "archive",
                "magnet1",
                title="Big Buck Bunny",
                page_url="https://archive.example/item/magnet1",
                size_bytes=1234,
                licence="CC BY 3.0",
                kind="torrent",
                seeders=42,
                suggested_target="movies",
                suggested_metadata={
                    "title": "Big Buck Bunny",
                    "year": 2008,
                    "artist": "Artist",
                    "album": "Album",
                },
            ),
            result(
                "archive",
                "video1",
                title="Blender Open Movie",
                page_url="https://evil.example/item/video1",
                duration_s=635,
                licence="CC BY 4.0",
                kind="youtube",
                suggested_target="video",
                suggested_metadata={
                    "title": "Blender Open Movie",
                    "channel": "Blender",
                    "album": "Album",
                },
            ),
        ],
    )
    archive.plans = {
        "magnet1": DownloadPlan("torrent", MAGNET, "Big Buck Bunny"),
        "video1": DownloadPlan("youtube", VIDEO_URL, "Blender Open Movie"),
    }
    slow = FakeAdapter(spec_for("slow", label="Slow"), delay=5.0)
    off = FakeAdapter(spec_for("off", label="Off", enabled_by_default=False))
    return SearchService(
        fake_registry(archive, slow, off, mediathek_adapter(), many_adapter()),
        app.state.settings,
        lambda: app.state.db,
        context(),
        source_timeout=0.8,
    )


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("browser-app")
    (root / "config").mkdir()
    (root / "downloads").mkdir()
    for name in ("Filme", "Serien", "Hörbücher", "Musik", "Podcasts", "Youtube"):
        (root / name).mkdir()
    qbit = FakeQbittorrent().start()
    settings = Settings.from_env(
        {
            **ENV,
            **qbit_env(qbit),
            "DATA_ROOT": str(root),
            "CONFIG_DIR": str(root / "config"),
            "APP_ADMIN_USER": ADMIN,
            "APP_ADMIN_PASSWORD_HASH": fast_hash(),
        }
    )
    app = create_app(settings)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.1)
    assert server.started, "the app did not start"
    app.state.youtube = StandInProbe()
    app.state.youtube_worker.downloader = NoDownload()
    # The search page's sources and the fake qBittorrent for a torrent hit (#96).
    app.state.search = search_service(app)
    # The fake Mediathek episodes are queued but never fetched (#101).
    app.state.direct_worker.run_one = lambda: False
    # one channel to open the Settings window of (#79); the admin sees every subscription
    subscriptions.add(app.state.db, "UCSMOQeBJ2RAnuFungnQOxLg", "Blender")
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=15)
    qbit.stop()


def test_the_page_works_in_a_real_browser(base_url):
    install_and_run = (
        "python -m pip install --quiet --disable-pip-version-check "
        f"playwright=={PLAYWRIGHT_VERSION}"
        ' && exec python /checks/ui_checks.py "$0"'
    )
    result = docker.run(
        [
            "run", "--rm", "--network", "host", "--ipc", "host",
            "-e", f"YTP_ADMIN={ADMIN}", "-e", f"YTP_ADMIN_PASSWORD={PASSWORD}",
            "-v", f"{CHECKS}:/checks/ui_checks.py:ro",
            IMAGE, "sh", "-c", install_and_run, base_url,
        ],
        timeout=900,
    )  # fmt: skip
    output = result.stdout + "\n" + result.stderr
    assert result.returncode == 0, output
    assert re.search(r"all \d+ checks passed", output), output
    assert output.count("ok  ") >= 33, output
