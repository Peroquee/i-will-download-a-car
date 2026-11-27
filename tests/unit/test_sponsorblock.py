"""SponsorBlock (issue #152): the yt-dlp options per mode, the proof that the lookup goes through the
proxy and sends only a hash prefix, that no failure of the service fails a download, and that a cut
never loses the downloaded file. Real yt-dlp objects and real sockets on 127.0.0.1; nothing here
reaches the internet. (The real ffmpeg is out of reach for a unit test: the cut is replaced by a stub
that writes a shorter file, everything around it, the marking and the file renaming, is yt-dlp's own.)"""

# ruff: noqa: E501

from __future__ import annotations

import hashlib
import http.server
import json
import logging
import re
import socket
import threading
from pathlib import Path
from typing import Any

import pytest

from ytp import sponsorblock
from ytp.youtube_download import download_options

pytestmark = pytest.mark.unit

VIDEO_ID = "dQw4w9WgXcQ"
PREFIX = hashlib.sha256(VIDEO_ID.encode()).hexdigest()[:4]
SEGMENT = {
    "videoID": VIDEO_ID,
    "segments": [
        {
            "segment": [10.0, 20.0],
            "category": "sponsor",
            "actionType": "skip",
            "videoDuration": 100.0,
        }
    ],
}


# --- a proxy that records what it is asked and answers as told -------------------------------------


class FakeProxy:
    """An HTTP proxy on 127.0.0.1. `answer` is (status, body bytes) for a plain GET through it;
    a CONNECT (an https address) is always refused with 502, after being recorded."""

    def __init__(self, answer: tuple[int, bytes] | None = None):
        self.answer = answer if answer is not None else (200, json.dumps([SEGMENT]).encode())
        self.seen: list[str] = []
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                proxy.seen.append(self.requestline)
                status, body = proxy.answer
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_CONNECT(self):
                proxy.seen.append(self.requestline)
                self.send_response(502)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def proxy():
    fake = FakeProxy()
    yield fake
    fake.close()


@pytest.fixture
def api_address(monkeypatch):
    """An address nobody can reach directly: only a proxy that answers for it can serve it."""
    monkeypatch.setattr(sponsorblock, "API", "http://sponsor.invalid")


def closed_port_url() -> str:
    """A proxy address that refuses connections."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def youtube_dl(proxy_url: str):
    import yt_dlp

    return yt_dlp.YoutubeDL(
        {
            "quiet": True,
            "no_warnings": True,
            "logger": None,
            "proxy": proxy_url,
            "extractor_retries": 1,
        }
    )


def lookup(proxy_url: str, categories=("sponsor",)):
    """Run the lookup the way a download does: the registered postprocessors on a YoutubeDL with the proxy."""
    plan = sponsorblock.plan_for("mark", categories)
    assert plan is not None
    with youtube_dl(proxy_url) as ydl:
        outcome = sponsorblock.register(ydl, plan)
        info = {"id": VIDEO_ID, "extractor_key": "Youtube", "duration": 100.0, "title": "t"}
        info = ydl.run_all_pps("after_filter", info)
    return info, outcome


# --- the options ------------------------------------------------------------------------------------


def same(opts: dict[str, Any]) -> dict[str, Any]:
    """The options for comparing: every download makes its own logger object."""
    return {key: type(value).__name__ if key == "logger" else value for key, value in opts.items()}


def options(tmp_path: Path, plan=None, **extra):
    return same(
        download_options(
            tmp_path,
            proxy="http://gluetun:8888",
            max_height=1080,
            socket_timeout=10,
            sponsorblock_plan=plan,
            **extra,
        )
    )


def test_off_adds_nothing_at_all_to_the_options(tmp_path):
    without = same(
        download_options(tmp_path, proxy="http://gluetun:8888", max_height=1080, socket_timeout=10)
    )
    assert options(tmp_path, None) == without
    assert options(tmp_path, sponsorblock.plan_for("off", ["sponsor"])) == without
    assert not any(key.startswith("_") or "sponsor" in key.lower() for key in without)
    assert all(
        "Sponsor" not in str(pp) and "Chapter" not in str(pp) for pp in without["postprocessors"]
    )


def test_a_mode_without_categories_is_off_too():
    assert sponsorblock.plan_for("mark", []) is None
    assert sponsorblock.plan_for("remove", ()) is None


@pytest.mark.parametrize("mode", ["mark", "remove"])
def test_the_plan_reaches_the_options_exactly(tmp_path, mode):
    plan = sponsorblock.plan_for(mode, ["sponsor", "intro"])
    got = options(tmp_path, plan)
    assert got["_sponsorblock"] == {
        "mode": mode,
        "categories": ["sponsor", "intro"],
        "api": "https://sponsor.ajay.app",
    }
    assert got["proxy"] == "http://gluetun:8888"  # the proxy of every other request stays
    assert {key: value for key, value in got.items() if key != "_sponsorblock"} == options(
        tmp_path, None
    )


def test_the_plan_is_also_kept_for_audio_only(tmp_path):
    plan = sponsorblock.plan_for("remove", ["sponsor"])
    got = options(tmp_path, plan, audio_only=True)
    assert got["_sponsorblock"]["mode"] == "remove"
    assert (
        got["postprocessors"][-1]["key"] == "FFmpegExtractAudio"
    )  # the cut comes after it (added later)


def test_modes_and_categories_validation():
    assert [sponsorblock.valid_mode(v) for v in ("off", "mark", "remove", "MARK", None, 1)] == [
        True,
        True,
        True,
        False,
        False,
        False,
    ]
    assert sponsorblock.normalise_categories(["selfpromo", "sponsor", "sponsor"]) == (
        "sponsor",
        "selfpromo",
    )
    assert sponsorblock.normalise_categories([]) == ()
    assert sponsorblock.normalise_categories(["sponsor", "nope"]) is None
    assert sponsorblock.normalise_categories("sponsor") is None
    assert sponsorblock.normalise_categories([1]) is None
    assert set(sponsorblock.DEFAULT_CATEGORIES) == {"sponsor", "selfpromo", "interaction"}
    assert set(sponsorblock.OPTIONAL_CATEGORIES) == {"intro", "outro", "preview", "filler"}


def test_the_real_ytdlp_accepts_the_options_and_the_registered_postprocessors(tmp_path):
    import yt_dlp

    for mode in ("mark", "remove"):
        plan = sponsorblock.plan_for(mode, ["sponsor", "selfpromo"])
        opts = download_options(
            tmp_path,
            proxy="http://gluetun:8888",
            max_height=1080,
            socket_timeout=10,
            sponsorblock_plan=plan,
        )
        opts.pop("_sponsorblock")
        with yt_dlp.YoutubeDL(opts) as ydl:
            sponsorblock.register(ydl, plan)
            assert [type(pp).__name__ for pp in ydl._pps["after_filter"]] == [
                "GuardedSponsorBlockPP"
            ]
            tail = [type(pp).__name__ for pp in ydl._pps["post_process"]]
            assert tail[-2:] == ["GuardedModifyChaptersPP", "GuardedMetadataPP"]


def test_the_registered_postprocessors_have_the_exact_configuration(tmp_path):
    import yt_dlp

    for mode in ("mark", "remove"):
        categories = ["sponsor", "selfpromo", "outro"]
        plan = sponsorblock.plan_for(mode, categories)
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            sponsorblock.register(ydl, plan)
            (lookup_pp,) = ydl._pps["after_filter"]
            modify, metadata = ydl._pps["post_process"][-2:]
        assert lookup_pp._categories == tuple(categories)
        assert lookup_pp._API_URL == "https://sponsor.ajay.app"
        assert modify._remove_sponsor_segments == (set(categories) if mode == "remove" else set())
        assert modify._force_keyframes is False  # never re-encode the whole video
        assert (metadata._add_chapters, metadata._add_metadata, metadata._add_infojson) == (
            True,
            False,
            False,
        )


# --- privacy: the lookup goes through the proxy, with a hash prefix, and never directly ----------------


def test_the_lookup_goes_through_the_proxy_and_sends_only_a_hash_prefix(proxy, api_address):
    info, outcome = lookup(proxy.url)
    (line,) = proxy.seen
    # The method and the target only (the protocol version at the end of the line depends on the
    # request handler yt-dlp and Python use). An absolute address as the target is what a proxy
    # gets: the address of the service is not resolved here.
    method, target = line.split()[:2]
    assert method == "GET"
    assert target.startswith("http://sponsor.invalid/api/skipSegments/")
    assert re.match(r"http://sponsor\.invalid/api/skipSegments/" + PREFIX + r"\?", target)
    assert len(PREFIX) == 4
    assert VIDEO_ID not in line  # the service never sees the video id
    assert "service=YouTube" in target
    assert outcome.segments == 1
    assert info["sponsorblock_chapters"][0]["category"] == "sponsor"


def test_the_https_address_is_reached_through_the_proxy_with_connect(proxy):
    """The real, unchanged address: a proxy is asked to CONNECT to it (and here refuses)."""
    info, outcome = lookup(proxy.url)
    assert proxy.seen
    # the method and the host:port only: the protocol version on the line depends on the request
    # handler yt-dlp and Python use (HTTP/1.0 or 1.1), which is not what is proven here
    assert {tuple(line.split()[:2]) for line in proxy.seen} == {
        ("CONNECT", "sponsor.ajay.app:443")
    }  # + yt-dlp's retry
    assert outcome.lookup_failed is True  # harmless: see below
    assert info["sponsorblock_chapters"] == []


def test_a_refusing_proxy_means_no_segments_and_no_direct_request(monkeypatch):
    """The 'direct' server answers for the API name if anyone reaches it without the proxy. Nobody may."""
    direct = FakeProxy()  # used as an origin server here: it records every request that reaches it
    real = socket.getaddrinfo

    def names(host, *args, **kwargs):
        return real("127.0.0.1" if host == "sponsor.test" else host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", names)
    monkeypatch.setattr(sponsorblock, "API", f"http://sponsor.test:{direct.server.server_port}")
    try:
        info, outcome = lookup(closed_port_url())
        assert direct.seen == [], "a request reached SponsorBlock without the proxy"
        assert outcome.lookup_failed is True
        assert info["sponsorblock_chapters"] == []
        # and when the proxy works, the very same setup reaches the server only through it
        working = FakeProxy()
        try:
            lookup(working.url)
            assert len(working.seen) == 1
            assert direct.seen == []
        finally:
            working.close()
    finally:
        direct.close()


def test_only_the_constant_names_the_service_and_no_other_http_client_does():
    app = Path(__file__).resolve().parents[2] / "app" / "ytp"
    hits = [
        path.relative_to(app).as_posix()
        for path in app.rglob("*")
        if path.suffix in {".py", ".js", ".html"}
        and "sponsor.ajay.app" in path.read_text(encoding="utf-8")
    ]
    assert hits == ["sponsorblock.py"]
    assert "skipSegments" not in "".join(
        path.read_text(encoding="utf-8")
        for path in app.rglob("*.py")
        if path.name != "sponsorblock.py"
    )


# --- failure is harmless -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "failed"),
    [
        (500, b"oops", True),
        (503, b"", True),
        (200, b"<html>not json</html>", True),
        (200, b'{"not": "a list"}', True),
        (200, b'[{"videoID": "other", "segments": []}]', False),
        (404, b"Not Found", False),  # SponsorBlock's own "no data for this video"
        (200, b"[]", False),
    ],
)
def test_nothing_the_service_answers_fails_the_download(
    proxy, api_address, caplog, status, body, failed
):
    proxy.answer = (status, body)
    with caplog.at_level(logging.INFO, logger="ytp.sponsorblock"):
        info, outcome = lookup(proxy.url)
    assert info["sponsorblock_chapters"] == []
    assert outcome.lookup_failed is failed
    assert outcome.segments == 0
    lines = [r for r in caplog.records if r.name == "ytp.sponsorblock"]
    assert len(lines) == (
        1 if failed else 0
    )  # one INFO line when it was not available, none otherwise
    assert all(r.levelno == logging.INFO for r in lines)


def test_an_unreachable_proxy_is_one_info_line_and_no_exception(caplog):
    with caplog.at_level(logging.INFO, logger="ytp.sponsorblock"):
        info, outcome = lookup(closed_port_url())
    assert info["sponsorblock_chapters"] == []
    assert outcome.lookup_failed is True
    assert [r.levelno for r in caplog.records if r.name == "ytp.sponsorblock"] == [logging.INFO]


# --- the cut never loses the downloaded file ---------------------------------------------------------


def make_video(folder: Path, content: bytes = b"V" * 4000) -> Path:
    path = folder / f"{VIDEO_ID}.mp4"
    path.write_bytes(content)
    return path


@pytest.fixture
def stub_ffmpeg(monkeypatch):
    """Everything of ModifyChapters that needs ffmpeg is replaced; the rest is yt-dlp's own code."""
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.utils import prepend_extension

    calls: list[Any] = []
    monkeypatch.setattr(
        ModifyChaptersPP, "_get_real_video_duration", lambda self, filepath, fatal=True: 100.0
    )

    def fake_remove_chapters(self, filename, ranges_to_cut, concat_opts, force_keyframes=False):
        calls.append((filename, len(ranges_to_cut), force_keyframes))
        out = prepend_extension(filename, "temp")
        Path(out).write_bytes(b"C" * 3000)  # the shorter, cut file
        return out

    monkeypatch.setattr(ModifyChaptersPP, "remove_chapters", fake_remove_chapters)
    return calls


def chapters_info(path: Path) -> dict[str, Any]:
    return {
        "id": VIDEO_ID,
        "title": "A video",
        "extractor_key": "Youtube",
        "duration": 100.0,
        "filepath": str(path),
        "ext": "mp4",
        "__real_download": True,
        "chapters": [{"start_time": 0, "end_time": 100.0, "title": "Everything"}],
        "sponsorblock_chapters": [
            {
                "start_time": 10.0,
                "end_time": 20.0,
                "category": "sponsor",
                "title": "Sponsor",
                "type": "skip",
                "_categories": [("sponsor", 10.0, 20.0, "Sponsor")],
            }
        ],
    }


def run_modify(tmp_path: Path, mode: str):
    import yt_dlp

    plan = sponsorblock.plan_for(mode, ["sponsor"])
    with yt_dlp.YoutubeDL(
        {"quiet": True, "no_warnings": True, "logger": None, "paths": {"home": str(tmp_path)}}
    ) as ydl:
        outcome = sponsorblock.register(ydl, plan)
        video = make_video(tmp_path)
        info = chapters_info(video)
        info = ydl.run_all_pps("post_process", info)
    return video, info, outcome


def test_remove_replaces_the_video_by_the_cut_one_and_deletes_the_uncut_original(
    tmp_path, stub_ffmpeg
):
    video, info, outcome = run_modify(tmp_path, "remove")
    assert video.read_bytes() == b"C" * 3000
    assert [p.name for p in tmp_path.iterdir() if p.suffix != ".meta"] == [
        video.name
    ]  # no .uncut, no temp left
    assert outcome.cut is True
    assert info["duration"] == 90.0  # yt-dlp's own bookkeeping: the video is 10 s shorter
    assert stub_ffmpeg == [(str(video), 1, False)]  # one cut, never with keyframe re-encoding


def test_mark_writes_chapters_and_cuts_nothing(tmp_path, stub_ffmpeg):
    video, info, outcome = run_modify(tmp_path, "mark")
    assert stub_ffmpeg == []
    assert video.read_bytes() == b"V" * 4000
    assert outcome.cut is False
    assert info["duration"] == 100.0
    titles = [chapter["title"] for chapter in info["chapters"]]
    assert any("Sponsor" in title for title in titles), titles


def test_a_failing_cut_keeps_the_downloaded_file_and_the_metadata(
    tmp_path, stub_ffmpeg, monkeypatch, caplog
):
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.utils import PostProcessingError

    def broken(self, *args, **kwargs):
        raise PostProcessingError("ffmpeg exited with code 1")

    monkeypatch.setattr(ModifyChaptersPP, "remove_chapters", broken)
    with caplog.at_level(logging.INFO, logger="ytp.sponsorblock"):
        video, info, outcome = run_modify(tmp_path, "remove")
    assert video.read_bytes() == b"V" * 4000  # exactly what was downloaded
    assert outcome.cut_failed is True
    assert info["duration"] == 100.0  # yt-dlp had already shortened it in its bookkeeping: put back
    assert [chapter["title"] for chapter in info["chapters"]] == ["Everything"]
    warnings = [r for r in caplog.records if r.name == "ytp.sponsorblock"]
    assert warnings
    assert all(r.levelno == logging.WARNING for r in warnings)
    assert any("could not change the video" in r.getMessage() for r in warnings)


def test_a_cut_that_dies_half_way_through_the_renaming_puts_the_original_back(
    tmp_path, stub_ffmpeg, monkeypatch
):
    import os

    real_replace = os.replace
    state = {"n": 0}

    def flaky(src, dst):
        state["n"] += 1
        if state["n"] == 2:  # the original is moved away, the cut file is not moved in
            raise OSError("disk went away")
        return real_replace(src, dst)

    monkeypatch.setattr("yt_dlp.postprocessor.modify_chapters.os.replace", flaky)
    video, _info, outcome = run_modify(tmp_path, "remove")
    assert video.read_bytes() == b"V" * 4000, "the downloaded file was lost"
    assert outcome.cut_failed is True


def test_a_failing_chapter_embed_keeps_the_file_too(tmp_path, monkeypatch):
    import yt_dlp
    from yt_dlp.postprocessor.ffmpeg import FFmpegMetadataPP

    def broken(self, info):
        raise RuntimeError("ffmpeg is gone")

    monkeypatch.setattr(FFmpegMetadataPP, "run", broken)
    plan = sponsorblock.plan_for("mark", ["sponsor"])
    video = make_video(tmp_path)
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "logger": None}) as ydl:
        sponsorblock.register(ydl, plan)
        info = chapters_info(video)
        ydl._pps["post_process"][-1].run(info)  # the guarded metadata step on its own
    assert video.read_bytes() == b"V" * 4000
