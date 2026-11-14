"""The unit tests' app: the media-folder settings and one client builder (issue #77).

The same six `MEDIA_DIR_*` values and the same `Settings.from_env` call were copied into about
twenty test modules. A new required setting (or a renamed media folder) now needs one edit here.

`make_client(tmp_path, **env)` builds the app in `tmp_path/data` (the folders exist, also
`downloads/incomplete`). Any keyword overrides an environment value, e.g.
`make_client(tmp_path, QBIT_URL=fake.url)`. It is not started: use it as a context manager
(`with make_client(...) as client:`) or take `started_client(...)` when a test needs one that is
already entered. A test that needs only the settings takes `make_settings(tmp_path, **overrides)`
(the same folders and `ENV`, one place to change for a new setting, #126).
"""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from ytp.config import Settings
from ytp.main import create_app

ENV = {
    "MEDIA_DIR_MOVIES": "Filme",
    "MEDIA_DIR_SERIES": "Serien",
    "MEDIA_DIR_AUDIOBOOKS": "Hörbücher",
    "MEDIA_DIR_MUSIC": "Musik",
    "MEDIA_DIR_PODCASTS": "Podcasts",
    "MEDIA_DIR_YOUTUBE": "Youtube",
}


def make_settings(tmp_path: Path, **overrides: str) -> Settings:
    """The app's settings for a test, with its media folders created under `tmp_path`.

    This is the one place that knows the test `ENV` and the folder layout (#126): new settings and
    renamed media folders are changed here. Any keyword overrides an environment value, e.g.
    `make_settings(tmp_path, QBIT_URL=fake.url)`.
    """
    data = tmp_path / "data"
    for name in ENV.values():
        (data / name).mkdir(parents=True, exist_ok=True)
    (data / "downloads" / "incomplete").mkdir(parents=True, exist_ok=True)
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    values = {**ENV, "DATA_ROOT": str(data), "CONFIG_DIR": str(config), **overrides}
    return Settings.from_env(values)


def make_client(tmp_path: Path, **env: str) -> TestClient:
    """The app, not started: use it as a context manager (`with make_client(...)`) or through
    `running` / `started_client`."""
    return TestClient(create_app(make_settings(tmp_path, **env)))


def started_client(tmp_path: Path, **env: str) -> TestClient:
    """`make_client`, already entered. Close it with `client.__exit__()`."""
    client = make_client(tmp_path, **env)
    client.__enter__()
    return client


def stop_download_workers(monkeypatch) -> None:
    """Keep the app's real worker threads from claiming the test's own jobs.

    The worker threads start with the app (#18/#34). A test that only looks at the queue rows
    (dismissals, ownership) and replaces `app.state.*_worker` with a stub must also stop the
    running threads from taking a queued job: the real worker failed a test job in
    test_job_dismissals (see the !109 review note). Call this before the app is created.
    """
    monkeypatch.setattr("ytp.youtube_jobs.YoutubeWorker.run_one", lambda self: False)
    monkeypatch.setattr("ytp.podcast_jobs.PodcastWorker.run_one", lambda self: False)
    monkeypatch.setattr("ytp.direct_jobs.DirectWorker.run_one", lambda self: False)
