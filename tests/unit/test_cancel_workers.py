"""Cancelling a running download (issue #128): the workers stop, clean up and leave `cancelled`."""

from __future__ import annotations

import contextlib
import http.server
import subprocess
import threading
import time
from pathlib import Path

import pytest

from tests.unit.test_direct_jobs import FakeFetcher as DirectFetcher
from tests.unit.test_direct_jobs import World as DirectWorld
from tests.unit.test_podcast_jobs import FakeFetcher as PodcastFetcher
from tests.unit.test_podcast_jobs import World as PodcastWorld
from tests.unit.test_youtube_download import ID, INFO, World
from ytp import jobs
from ytp.cancel import CancelToken, JobCancelled
from ytp.safefetch import Fetched, FetchError
from ytp.workdir import MARKER
from ytp.youtube import ProbeError, VideoRef
from ytp.youtube_download import _CANCEL, YoutubeDownloader, _download_with_ytdlp, popen_timeout

JOIN_SECONDS = 10


def run_in_thread(worker) -> tuple[threading.Thread, list]:
    handled: list = []
    thread = threading.Thread(target=lambda: handled.append(worker.run_one()), daemon=True)
    thread.start()
    return thread, handled


def cancel_when(started: threading.Event, db, worker, job_id: int) -> None:
    """What the API does: the database first, then the worker that runs the job."""
    assert started.wait(JOIN_SECONDS), "the download never started"
    assert jobs.cancel(db, job_id)
    assert worker.cancel(job_id) is True


def finished(thread: threading.Thread) -> None:
    thread.join(JOIN_SECONDS)
    assert not thread.is_alive(), "the worker did not stop"


# --- YouTube ---------------------------------------------------------------------------------


def endless_ytdlp(started: threading.Event, seen: dict):
    """A yt-dlp that never ends by itself: it writes a .part file and keeps reporting progress."""

    def download(url, options):
        home = Path(options["paths"]["home"])
        (home / f"{ID}.f137.mp4.part").write_bytes(b"half")
        seen["home"] = home
        started.set()
        for step in range(1, 3000):
            for hook in options["progress_hooks"]:
                hook({"status": "downloading", "downloaded_bytes": step, "total_bytes": 10**6})
            time.sleep(0.01)
        return dict(INFO)

    return download


def test_a_running_youtube_download_stops_and_leaves_nothing(tmp_path):
    world = World(tmp_path)
    started, seen = threading.Event(), {}
    worker = world.worker(download=endless_ytdlp(started, seen))
    job = world.submit()
    thread, handled = run_in_thread(worker)
    cancel_when(started, world.db, worker, job.id)
    finished(thread)
    assert handled == [True]
    assert world.status(job.id) == ("cancelled", None)  # not failed, no reason
    assert not seen["home"].exists(), "the half-finished file is still there"
    assert world.library() == []
    assert world.requested == []  # Jellyfin is not asked to scan
    assert worker.progress == {}
    assert worker.details == {}
    world.db.close()


def test_the_worker_goes_on_with_the_next_job_after_a_cancel(tmp_path):
    world = World(tmp_path)
    started, seen = threading.Event(), {}
    first_run = {"done": False}

    def download(url, options):
        if not first_run["done"]:
            first_run["done"] = True
            return endless_ytdlp(started, seen)(url, options)
        home = Path(options["paths"]["home"])
        (home / f"{url[-11:]}.mp4").write_bytes(b"video")
        return dict(INFO)

    worker = world.worker(download=download)
    cancelled = world.submit(video_id=ID)
    thread, _ = run_in_thread(worker)
    cancel_when(started, world.db, worker, cancelled.id)
    finished(thread)
    second = world.submit(video_id="bbbbbbbbbbb", title="Second")
    assert worker.run_one() is True
    assert world.status(second.id) == ("done", None)
    assert world.status(cancelled.id) == ("cancelled", None)
    world.db.close()


def test_a_cancel_between_the_claim_and_the_start_is_not_lost(tmp_path, monkeypatch):
    """The API found no running job to tell (the worker had only claimed it): the stored status
    is what counts, and the download never starts."""
    world = World(tmp_path)
    calls: list[str] = []
    worker = world.worker(download=lambda url, options: calls.append(url) or dict(INFO))
    job = world.submit()
    claim = jobs.claim_next_queued

    def claim_then_cancel(db, job_type):
        claimed = claim(db, job_type)
        assert jobs.cancel(db, claimed.id)  # the API's compare-and-set, right after the claim
        assert worker.cancel(claimed.id) is False  # ... and the worker has no token yet
        return claimed

    monkeypatch.setattr(jobs, "claim_next_queued", claim_then_cancel)
    assert worker.run_one() is True
    assert calls == []
    assert world.status(job.id) == ("cancelled", None)
    world.db.close()


def test_a_cancel_that_comes_after_the_download_does_not_file_anything(tmp_path):
    """The download had finished when the cancel arrived: the move to `organizing` loses."""
    world = World(tmp_path)

    def download(url, options):
        home = Path(options["paths"]["home"])
        (home / f"{url[-11:]}.mp4").write_bytes(b"video")
        assert jobs.cancel(world.db, 1)  # the API, with the file already complete
        return dict(INFO)

    worker = world.worker(download=download)
    job = world.submit()
    assert worker.run_one() is True
    assert world.status(job.id) == ("cancelled", None)
    assert world.library() == []
    assert not (world.data / "downloads" / "incomplete" / "youtube" / ID).exists()
    world.db.close()


def test_a_helper_that_dies_because_of_the_cancel_is_not_a_failure(tmp_path):
    """yt-dlp reports the killed ffmpeg as an error: after a cancel that is the cancel."""
    token = CancelToken()

    def download(url, options):
        token.cancel()
        raise ProbeError("other", "ffmpeg exited with code -9")

    downloader = YoutubeDownloader(download=download, min_free_bytes=0)
    with pytest.raises(JobCancelled):
        downloader.download(VideoRef(ID), tmp_path / "w", cancel=token)


def test_without_a_cancel_the_same_error_is_still_a_failure(tmp_path):
    def download(url, options):
        raise ProbeError("other", "ffmpeg exited with code 1")

    downloader = YoutubeDownloader(download=download, min_free_bytes=0)
    with pytest.raises(ProbeError):
        downloader.download(VideoRef(ID), tmp_path / "w", cancel=CancelToken())


# --- the real yt-dlp ------------------------------------------------------------------------


class SlowVideo(http.server.BaseHTTPRequestHandler):
    """Serves a 50 MB "video" slowly, so a download is still running when it is cancelled."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(50 * 1024 * 1024))
        self.end_headers()
        with contextlib.suppress(OSError):
            for _ in range(500):
                self.wfile.write(b"x" * 100_000)
                time.sleep(0.02)

    do_HEAD = do_GET


def test_the_real_ytdlp_lets_the_hooks_cancellation_through_and_leaves_only_a_part_file(tmp_path):
    """The whole feature rests on this: an exception raised in a progress hook ends yt-dlp itself
    (not only our fake of it) and is not turned into some other error on the way out."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowVideo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token = CancelToken()

    def hook(data):
        token.check()
        if data.get("downloaded_bytes", 0) > 300_000:
            token.cancel()

    options = {
        "quiet": True,
        "noprogress": True,
        "outtmpl": str(tmp_path / "%(id)s.%(ext)s"),
        "progress_hooks": [hook],
    }
    marker = _CANCEL.set(token)
    started = time.monotonic()
    try:
        with pytest.raises(JobCancelled):
            _download_with_ytdlp(f"http://127.0.0.1:{server.server_address[1]}/video.mp4", options)
    finally:
        _CANCEL.reset(marker)
        server.shutdown()
    assert time.monotonic() - started < 10
    assert [p.suffix for p in tmp_path.iterdir()] == [
        ".part"
    ]  # what the work folder's removal takes


# --- the helper programs ---------------------------------------------------------------------


def test_cancelling_kills_the_ffmpeg_of_the_download(tmp_path):
    from yt_dlp.utils import Popen

    token = CancelToken()
    result: dict = {}

    def merge():
        with popen_timeout(60, token):
            started = time.monotonic()
            result["out"] = Popen.run(["sleep", "30"])
            result["seconds"] = time.monotonic() - started

    thread = threading.Thread(target=merge, daemon=True)
    thread.start()
    time.sleep(0.5)
    token.cancel()
    finished(thread)
    assert result["seconds"] < 10, "the helper ran to the end"
    assert result["out"][2] != 0


def test_a_helper_started_after_the_cancel_is_killed_at_once():
    from yt_dlp.utils import Popen

    token = CancelToken()
    token.cancel()
    started = time.monotonic()
    with popen_timeout(60, token):
        Popen.run(["sleep", "30"])
    assert time.monotonic() - started < 10


def test_the_patch_is_undone_and_other_threads_are_left_alone():
    from yt_dlp.utils import Popen

    original = Popen.__init__
    token = CancelToken()
    other: dict = {}

    def elsewhere():  # another thread starts a process while the download's patch is active
        process = subprocess.Popen(["sleep", "1"])
        other["alive"] = process.poll() is None
        process.wait()

    with popen_timeout(60, token):
        helper = threading.Thread(target=elsewhere)
        helper.start()
        helper.join(JOIN_SECONDS)
        token.cancel()
    assert other["alive"] is True
    assert Popen.__init__ is original


# --- podcasts and direct downloads -----------------------------------------------------------


class EndlessPodcastFetcher(PodcastFetcher):
    def __init__(self, started: threading.Event, seen: dict):
        super().__init__()
        self.started, self.seen = started, seen

    def download(self, url, destination, *, kind, max_bytes, deadline_seconds=0, progress=None):
        destination.write_bytes(b"half")
        self.seen["part"] = destination
        self.started.set()
        for step in range(1, 3000):
            progress(step, 10**6)
            time.sleep(0.01)
        return Fetched(url, "audio/mpeg", b"", 1)


def test_a_running_podcast_download_stops_and_leaves_nothing(tmp_path):
    world = PodcastWorld(tmp_path)
    started, seen = threading.Event(), {}
    world.fetcher = world.feeds.fetcher = EndlessPodcastFetcher(started, seen)
    worker = world.worker()
    job = world.queue()
    thread, handled = run_in_thread(worker)
    cancel_when(started, world.db, worker, job.id)
    finished(thread)
    assert handled == [True]
    assert world.status(job.id) == ("cancelled", None)
    assert not seen["part"].exists()
    assert not seen["part"].parent.exists()
    assert world.tree() == []
    assert worker.progress == {}
    world.db.close()


class EndlessDirectFetcher(DirectFetcher):
    def __init__(self, started: threading.Event, seen: dict):
        super().__init__()
        self.started, self.seen = started, seen

    def download(self, url, destination, *, progress=None, **kw):
        destination.write_bytes(b"half")
        self.seen["part"] = destination
        self.started.set()
        for step in range(1, 3000):
            progress(step, 10**6)
            time.sleep(0.01)
        return Fetched(url, "video/mp4", b"", 1)


def test_a_running_direct_download_stops_and_leaves_nothing(tmp_path):
    world = DirectWorld(tmp_path)
    started, seen = threading.Event(), {}
    world.fetcher = EndlessDirectFetcher(started, seen)
    worker = world.worker()
    job = world.queue()
    thread, handled = run_in_thread(worker)
    cancel_when(started, world.db, worker, job.id)
    finished(thread)
    assert handled == [True]
    assert world.status(job.id) == ("cancelled", None)
    assert not seen["part"].parent.exists()
    assert [p for p in tmp_path.rglob("*") if p.is_file() and p.suffix in {".mp4", ".part"}] == []
    world.db.close()


# --- the token and the work folders ----------------------------------------------------------


def test_a_worker_that_is_not_running_the_job_says_so(tmp_path):
    world = World(tmp_path)
    worker = world.worker()
    assert worker.cancel(12345) is False
    world.db.close()


def test_the_token_raises_in_the_hook_only_after_the_cancel():
    token = CancelToken()
    token.check()  # nothing yet
    token.cancel()
    with pytest.raises(JobCancelled):
        token.check()


def test_a_start_removes_only_the_work_folders_the_worker_made(tmp_path):
    """downloads/incomplete/ is qBittorrent's temp path too: a torrent whose root folder is called
    `youtube` (or `podcasts`, `direct`) keeps its half-finished files across an app start."""
    world = World(tmp_path)
    root = world.data / "downloads" / "incomplete" / "youtube"
    mine = root / "leftover"
    mine.mkdir(parents=True)
    (mine / "x.part").write_bytes(b"half")
    (mine / MARKER).write_bytes(b"")  # what the worker wrote when it made the folder
    torrent = root / "Some Torrent"
    torrent.mkdir()
    (torrent / "movie.mkv.!qB").write_bytes(b"half")
    (root / "loose.txt").write_text("a person put this here")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep")
    (outside / MARKER).write_bytes(b"")  # even a marked target is not followed through a link
    (root / "link").symlink_to(outside, target_is_directory=True)
    (root / "marker-link").mkdir()
    (outside / "elsewhere").write_text("keep")
    (root / "marker-link" / MARKER).symlink_to(outside / "elsewhere")  # a link, not a file
    worker = world.worker()
    stop = threading.Event()
    stop.set()
    worker.run(stop)  # the sweep is the first thing it does
    assert sorted(p.name for p in root.iterdir()) == [
        "Some Torrent",
        "link",
        "loose.txt",
        "marker-link",
    ]
    assert (torrent / "movie.mkv.!qB").read_bytes() == b"half"
    assert (outside / "precious.txt").read_text() == "keep"
    assert (outside / "elsewhere").read_text() == "keep"
    world.db.close()


def test_every_worker_marks_the_work_folder_it_makes(tmp_path):
    """The sweep can only find what carries the marker, so each worker must write it."""
    seen: dict[str, bool] = {}

    def youtube(url, options):
        home = Path(options["paths"]["home"])
        seen["youtube"] = (home / MARKER).is_file()
        raise ProbeError("other", "stop here")

    world = World(tmp_path / "y")
    world.submit()
    world.worker(download=youtube).run_one()
    world.db.close()

    class Looking(PodcastFetcher):
        def download(self, url, destination, **kw):
            seen["podcast"] = (destination.parent / MARKER).is_file()
            raise FetchError("network", "stop here")

    (tmp_path / "p").mkdir()
    podcasts = PodcastWorld(tmp_path / "p")
    podcasts.fetcher = podcasts.feeds.fetcher = Looking()
    podcasts.queue()
    podcasts.worker().run_one()
    podcasts.db.close()

    class LookingDirect(DirectFetcher):
        def download(self, url, destination, **kw):
            seen["direct"] = (destination.parent / MARKER).is_file()
            raise FetchError("network", "stop here")

    (tmp_path / "d").mkdir()
    direct = DirectWorld(tmp_path / "d")
    direct.fetcher = LookingDirect()
    direct.queue()
    direct.worker().run_one()
    direct.db.close()
    assert seen == {"youtube": True, "podcast": True, "direct": True}
