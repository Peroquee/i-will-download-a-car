"""The DirectWorker with the real SafeFetcher against a small real file (issue #91).

    YTP_NETWORK_TESTS=1 make test-system                                          # directly
    YTP_NETWORK_TESTS=1 YTP_YTDLP_PROXY=http://127.0.0.1:8888 make test-system    # via the proxy

Needs internet; skipped unless asked, never part of the pipeline. It proves what the unit tests
(which fake the fetcher) cannot: a real HTTPS download through the proxy ends up as one file in
the library and nothing is left in downloads/incomplete. The file is the Blender Foundation's
Creative Commons film "Elephants Dream" (47 MB) from the Internet Archive.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.helpers.app import ENV
from ytp import jobs
from ytp.config import Settings
from ytp.db import Database
from ytp.direct_jobs import JOB_TYPE, DirectJobMetadata, DirectWorker, job_external_id
from ytp.safefetch import SafeFetcher

pytestmark = [
    pytest.mark.network,
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs internet)",
    ),
]

PROXY = os.environ.get("YTP_YTDLP_PROXY", "")
SAMPLE = "https://archive.org/download/ElephantsDream/ed_1024_512kb.mp4"  # 47 MB, CC BY 2.5


class Refresher:
    def request_refresh(self, folder=None, *, immediate=False):
        pass


def test_a_real_file_is_fetched_through_the_proxy_and_filed(tmp_path: Path):
    for name in ENV.values():
        (tmp_path / name).mkdir()
    (tmp_path / "config").mkdir()
    settings = Settings.from_env(
        {**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(tmp_path / "config")}
    )
    db = Database.open(settings.database_path)
    try:
        worker = DirectWorker(
            db,
            settings,
            SafeFetcher(PROXY),
            Refresher(),
            host_allowed=lambda source, host: host.endswith("archive.org"),
        )
        meta = DirectJobMetadata(
            source="internet_archive",
            item_id="ElephantsDream",
            url=SAMPLE,
            title="Elephants Dream",
            target="movies",
            year=2006,
        )
        job, _ = jobs.submit_job(
            db, JOB_TYPE, job_external_id(meta.source, meta.item_id), meta.to_json()
        )
        assert worker.run_one()
        done = jobs.get_job(db, job.id)
        assert (done.status, done.error) == ("done", None)
        filed = tmp_path / "Filme" / "Elephants Dream (2006)" / "Elephants Dream (2006).mp4"
        assert filed.is_file()
        assert filed.stat().st_size == 47_065_346
        assert not any((tmp_path / "downloads").rglob("*.part"))
    finally:
        db.close()
