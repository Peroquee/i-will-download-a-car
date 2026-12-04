"""POST /api/search/download (issue #90): the server resolves the item itself, checks the plan's
address against the source's registration (the SSRF gate) and hands the job to qBittorrent, the
YouTube worker or the DirectWorker. Fake adapters, a fake qBittorrent and a fake fetcher; the one
real SafeFetcher test uses a fake resolver and never opens a connection."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.helpers.app import started_client, stop_download_workers
from tests.helpers.fake_qbittorrent import FakeQbittorrent, qbit_env
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, spec_for
from tests.helpers.torrentfile import encode
from ytp import torrentfile
from ytp.safefetch import Fetched, FetchError, SafeFetcher, content_type_ok
from ytp.search.base import DownloadPlan, SourceError, SourceSpec
from ytp.search.service import MAX_RESOLVING_PER_ACCOUNT, SearchService
from ytp.search_download import PlanRefused, check_plan

TORRENT_FILE = Path(__file__).resolve().parents[2] / "tests/fixtures/torrents/hello.torrent"
TORRENT_HASH = "1211a2552cbe5a70fcd0c61660d464b3f625624c"
TORRENT_URL = "https://archive.example/download/item1/item1_archive.torrent"
MAGNET_HASH = "0123456789abcdef0123456789abcdef01234567"
MAGNET = f"magnet:?xt=urn:btih:{MAGNET_HASH}&dn=Big%20Buck%20Bunny"
VIDEO_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
FILE_URL = "https://cdn.example/media/tatort.mp4"
MOVIE = {"title": "Big Buck Bunny", "year": 2008}


class FakeFetcher:
    def __init__(self):
        self.files: dict[str, bytes | FetchError] = {TORRENT_URL: TORRENT_FILE.read_bytes()}
        self.calls: list[tuple[str, str, int]] = []
        self.rules: list = []  # the allow_host of each call

    def fetch_bytes(
        self, url, *, kind, max_bytes, deadline_seconds=None, require_https=False, allow_host=None
    ):
        self.calls.append((kind, url, max_bytes))
        self.rules.append(allow_host)
        if allow_host is not None and not allow_host(urlsplit(url).hostname or ""):
            raise FetchError("blocked", "the address is not one this source may use")  # as _open
        answer = self.files.get(url)
        if answer is None:
            raise FetchError("not_found", "not found (HTTP 404)")
        if isinstance(answer, FetchError):
            raise answer
        return Fetched(url, "application/x-bittorrent", answer, len(answer))


def plan(kind: str, url: str, **extra) -> DownloadPlan:
    return DownloadPlan(kind=kind, url=url, title=extra.pop("title", "Big Buck Bunny"), **extra)


ALL_KINDS = ("torrent", "direct", "youtube")


@pytest.fixture
def fake_qbit() -> Iterator[FakeQbittorrent]:
    server = FakeQbittorrent().start()
    yield server
    server.stop()


@pytest.fixture
def world(tmp_path, fake_qbit, monkeypatch):
    stop_download_workers(monkeypatch)
    client = started_client(tmp_path, **qbit_env(fake_qbit))
    app = client.app
    archive = FakeAdapter(
        spec_for("archive", kinds=ALL_KINDS, allowed_hosts=("archive.example", "cdn.example"))
    )
    archive.plans = {
        "magnet1": plan("torrent", MAGNET),
        "file1": plan("torrent", TORRENT_URL),
        "video1": plan("youtube", VIDEO_URL),
        "direct1": plan("direct", FILE_URL, extension_hint="mp4", size_bytes=1234, title="Tatort"),
    }
    tube = FakeAdapter(spec_for("tube", kinds=("youtube",), allowed_hosts=("youtube.com",)))
    tube.plans = {"v1": plan("youtube", VIDEO_URL)}
    off = FakeAdapter(spec_for("off", enabled_by_default=False))
    off.plans = {"x": plan("direct", "https://off.example/x.mp4")}
    app.state.search = SearchService(
        fake_registry(archive, tube, off), app.state.settings, lambda: app.state.db, context()
    )
    app.state.fetcher = FakeFetcher()
    woken = {"youtube": 0, "direct": 0}
    app.state.youtube_worker.wake = lambda: woken.__setitem__("youtube", woken["youtube"] + 1)
    app.state.direct_worker.wake = lambda: woken.__setitem__("direct", woken["direct"] + 1)

    class World:
        pass

    w = World()
    w.client, w.app, w.qbit, w.archive, w.tube, w.off, w.woken = (
        client, app, fake_qbit, archive, tube, off, woken,
    )  # fmt: skip
    w.fetcher = app.state.fetcher
    yield w
    client.__exit__(None, None, None)


def post(world, source="archive", item_id="magnet1", target="movies", metadata=None, **extra):
    body = {
        "source": source,
        "item_id": item_id,
        "target": target,
        "metadata": MOVIE if metadata is None else metadata,
        **extra,
    }
    return world.client.post("/api/search/download", json=body)


def rows(world) -> list[dict]:
    return [dict(r) for r in world.app.state.db.query("SELECT * FROM jobs ORDER BY id")]


def nothing_happened(world):
    assert rows(world) == []
    assert world.qbit.calls("torrents/add") == []
    assert world.fetcher.calls == []
    assert world.woken == {"youtube": 0, "direct": 0}


# --- the gate ----------------------------------------------------------------------------------


def spec(**overrides) -> SourceSpec:
    values = {"kinds": ALL_KINDS, "allowed_hosts": ("cdn.example",), **overrides}
    return spec_for("s", **values)


@pytest.mark.security
@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("direct", "http://192.168.178.1/x.mp4"),
        ("direct", "https://192.168.178.1/x.mp4"),
        ("direct", "file:///etc/passwd"),
        ("direct", "https://user:pw@cdn.example/x.mp4"),
        ("direct", "https://evil.example/x.mp4"),
        ("direct", "https://cdn.example.evil.net/x.mp4"),
        ("direct", "http://cdn.example/x.mp4"),
        ("direct", "https://cdn.example/stream.m3u8"),
        ("direct", ""),
        ("torrent", "https://evil.example/x.torrent"),
        ("torrent", "http://cdn.example/x.torrent"),
        ("torrent", "magnet:?dn=nothing"),
        ("torrent", "ftp://cdn.example/x.torrent"),
        ("youtube", "https://evil.example/watch?v=aqz-KE-bpKQ"),
        ("youtube", "https://www.youtube.com/"),
        ("youtube", FILE_URL),
    ],
)
def test_the_gate_refuses_a_plan_that_leaves_the_sources_hosts_or_schemes(kind, url):
    with pytest.raises(PlanRefused):
        check_plan(spec(), plan(kind, url))


@pytest.mark.security
def test_the_gate_refuses_a_kind_the_source_is_not_registered_for():
    with pytest.raises(PlanRefused, match="may not hand out youtube"):
        check_plan(spec(kinds=("direct",)), plan("youtube", VIDEO_URL))
    with pytest.raises(PlanRefused, match="may not hand out torrent"):
        check_plan(spec(kinds=("direct",)), plan("torrent", MAGNET))


def test_the_gate_lets_the_right_plans_through():
    check_plan(spec(), plan("torrent", MAGNET))
    check_plan(spec(), plan("torrent", "https://cdn.example/x.torrent"))
    check_plan(spec(), plan("direct", "https://media.cdn.example/x.mp4"))
    check_plan(spec(), plan("youtube", VIDEO_URL))
    check_plan(spec(), plan("youtube", "https://youtu.be/aqz-KE-bpKQ"))


@pytest.mark.security
@pytest.mark.parametrize(
    "hostile",
    [
        plan("direct", "http://192.168.178.1/x.mp4"),
        plan("direct", "file:///etc/passwd"),
        plan("direct", "https://user:pw@cdn.example/x.mp4"),
        plan("direct", "https://evil.example/x.mp4"),
        plan("torrent", "https://evil.example/x.torrent"),
        plan("torrent", "https://user:pw@archive.example/x.torrent"),
        plan("youtube", "https://evil.example/watch?v=aqz-KE-bpKQ"),
    ],
)
def test_a_hostile_plan_is_a_502_and_no_downloader_is_called(world, hostile, caplog):
    world.archive.plans["bad"] = hostile
    with caplog.at_level(logging.WARNING):
        answer = post(world, item_id="bad", target="movies")
    assert answer.status_code == 502
    assert "not one this app may use" in answer.json()["detail"]
    nothing_happened(world)
    refused = [r for r in caplog.records if r.getMessage() == "download plan refused"]
    assert len(refused) == 1
    assert refused[0].source == "archive"
    assert "pw" not in f"{refused[0].__dict__}"


@pytest.mark.security
@pytest.mark.parametrize(
    "hostile",
    [
        DownloadPlan(kind="direct", url="https://[::1", title="T"),
        DownloadPlan(kind="youtube", url="https://[::1", title="T"),
        DownloadPlan(kind="direct", url=None, title="T"),  # type: ignore[arg-type]
        DownloadPlan(kind="torrent", url=f"magnet://[::1?xt=urn:btih:{MAGNET_HASH}", title="T"),
    ],
)
def test_a_malformed_plan_is_a_502_not_a_500(world, hostile, caplog):
    """A source (or an adapter bug) can hand back an address `urlsplit()` cannot read. The
    endpoint promises 502 and no downloader; it must not raise a 500 on the security boundary."""
    world.archive.plans["bad"] = hostile
    with caplog.at_level(logging.WARNING):
        answer = post(world, item_id="bad", target="movies")
    assert answer.status_code == 502, answer.text
    assert (
        "not one this app may use" in answer.json()["detail"]
        or "no usable" in answer.json()["detail"]
    )
    nothing_happened(world)


@pytest.mark.security
def test_a_kind_the_source_may_not_hand_out_is_refused(world):
    world.tube.plans["t"] = plan("torrent", MAGNET)
    assert post(world, source="tube", item_id="t").status_code == 502
    nothing_happened(world)


@pytest.mark.security
def test_a_torrent_file_whose_host_redirects_into_the_lan_is_refused_by_the_real_fetcher(world):
    """The real SafeFetcher with a resolver that says the host lives at a LAN address: the
    address check refuses before any connection; the dialer must never be called."""

    def never_dial(target, ip):
        raise AssertionError(f"dialled {ip}")

    world.app.state.fetcher = SafeFetcher(
        resolver=lambda host, port: ["192.168.178.1"], dialer=never_dial
    )
    answer = post(world, item_id="file1")
    assert answer.status_code == 502
    assert "could not be used" in answer.json()["detail"]
    assert rows(world) == []
    assert world.qbit.calls("torrents/add") == []


def test_the_browser_cannot_send_an_address(world):
    body = {"source": "archive", "item_id": "magnet1", "target": "movies", "metadata": MOVIE}
    assert (
        world.client.post("/api/search/download", json={**body, "url": FILE_URL}).status_code == 422
    )
    assert (
        world.client.post("/api/search/download", json={**body, "magnet": MAGNET}).status_code
        == 422
    )
    nothing_happened(world)


# --- unusable requests -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({"source": "nope", "item_id": "x", "target": "movies", "metadata": MOVIE}, "unknown"),
        ({"source": "off", "item_id": "x", "target": "movies", "metadata": MOVIE}, "switched off"),
        ({"source": "archive", "item_id": "a b", "target": "movies", "metadata": MOVIE}, "shape"),
        ({"source": "archive", "item_id": "../x", "target": "movies", "metadata": MOVIE}, "shape"),
        ({"source": "archive", "item_id": "magnet1", "target": "elsewhere", "metadata": MOVIE}, ""),
        ({"source": "archive", "item_id": "magnet1", "target": "movies", "metadata": []}, ""),
        ({"source": "archive", "item_id": "magnet1", "target": "movies"}, ""),
        ({"source": "archive", "item_id": "magnet1", "target": "movies", "metadata": {}}, "title"),
        (
            {
                "source": "archive",
                "item_id": "magnet1",
                "target": "movies",
                "metadata": {**MOVIE, "x": 1},
            },
            "metadata",
        ),
        (
            {"source": "archive", "item_id": "magnet1", "target": "video", "metadata": MOVIE},
            "torrent",
        ),
        (
            {"source": "archive", "item_id": "video1", "target": "movies", "metadata": MOVIE},
            "YouTube",
        ),
        (
            {"source": "archive", "item_id": "direct1", "target": "podcast", "metadata": MOVIE},
            "direct",
        ),
    ],
)
def test_a_bad_request_is_a_422_and_nothing_happens(world, body, fragment):
    answer = world.client.post("/api/search/download", json=body)
    assert answer.status_code == 422, answer.text
    assert fragment in answer.json()["detail"] or fragment in answer.text
    assert rows(world) == []
    assert world.qbit.calls("torrents/add") == []
    assert world.woken == {"youtube": 0, "direct": 0}


def test_an_item_the_source_does_not_know_is_a_502(world):
    answer = post(world, item_id="unknown9")
    assert answer.status_code == 502
    assert "does not know" in answer.json()["detail"]
    nothing_happened(world)


def test_a_source_that_fails_to_resolve_is_a_502(world):
    world.archive.resolve = lambda item_id, deadline: (_ for _ in ()).throw(SourceError("down"))
    assert post(world).status_code == 502
    nothing_happened(world)


def test_an_adapter_bug_while_resolving_is_a_502_not_a_500(world, caplog):
    world.archive.resolve = lambda item_id, deadline: (_ for _ in ()).throw(RuntimeError("boom"))
    with caplog.at_level(logging.ERROR):
        answer = post(world)
    assert answer.status_code == 502, answer.text
    assert "failed to resolve" in answer.json()["detail"]
    nothing_happened(world)
    assert any(r.getMessage() == "search adapter failed to resolve" for r in caplog.records)


# --- the handoffs ------------------------------------------------------------------------------


def test_a_magnet_plan_becomes_a_magnet_job_in_qbittorrent(world):
    answer = post(world, item_id="magnet1", target="movies", high_priority=True)
    assert answer.status_code == 201
    assert answer.json() == {
        "id": 1, "type": "magnet", "kind": "torrent", "target": "movies", "status": "queued",
        "duplicate": False, "infohash": MAGNET_HASH,
    }  # fmt: skip
    (call,) = world.qbit.calls("torrents/add")
    assert call.form == {"urls": [MAGNET], "category": ["movies"], "autoTMM": ["true"]}
    (row,) = rows(world)
    assert (row["type"], row["external_id"], row["priority"], row["source"]) == (
        "magnet", MAGNET_HASH, 1, MAGNET,
    )  # fmt: skip
    assert '"title":"Big Buck Bunny"' in row["metadata"]
    assert world.archive.resolved == ["magnet1"]
    again = post(world, item_id="magnet1")
    assert (again.status_code, again.json()["duplicate"]) == (200, True)
    assert len(world.qbit.calls("torrents/add")) == 1


def test_a_torrent_file_plan_is_fetched_hashed_uploaded_and_keyed_by_its_infohash(world):
    answer = post(
        world, item_id="file1", target="audiobooks", metadata={"author": "A", "title": "T"}
    )
    assert answer.status_code == 201, answer.text
    body = answer.json()
    assert (body["type"], body["kind"], body["infohash"], body["duplicate"]) == (
        "magnet", "torrent", TORRENT_HASH, False,
    )  # fmt: skip
    assert world.fetcher.calls == [("torrent", TORRENT_URL, 2 * 1024 * 1024)]
    (call,) = world.qbit.calls("torrents/add")
    assert call.form == {"category": ["audiobooks"], "autoTMM": ["true"]}
    assert call.files == {"torrents": (f"{TORRENT_HASH}.torrent", TORRENT_FILE.read_bytes())}
    (row,) = rows(world)
    assert (row["type"], row["external_id"], row["source"]) == (
        "magnet", TORRENT_HASH, f"torrent-url:archive@{TORRENT_URL}",
    )  # fmt: skip
    again = post(
        world, item_id="file1", target="audiobooks", metadata={"author": "A", "title": "T"}
    )
    assert (again.status_code, again.json()["duplicate"]) == (200, True)


def test_a_torrent_file_that_cannot_be_fetched_or_is_no_torrent_makes_no_job(world):
    world.fetcher.files[TORRENT_URL] = FetchError("too_large", "the answer is larger than 2 MiB")
    answer = post(world, item_id="file1")
    assert answer.status_code == 502
    assert "larger than 2 MiB" in answer.json()["detail"]
    world.fetcher.files[TORRENT_URL] = b"<html>not a torrent</html>"
    assert post(world, item_id="file1").status_code == 502
    assert rows(world) == []
    assert world.qbit.calls("torrents/add") == []


def test_qbittorrent_refusing_the_file_leaves_a_failed_job_to_retry(world):
    world.qbit.add_result = "Fails."
    answer = post(world, item_id="file1")
    assert answer.status_code == 502
    assert answer.json()["job_id"] == 1
    (row,) = rows(world)
    assert row["status"] == "failed"
    assert TORRENT_HASH in row["error"]


def test_a_failed_torrent_file_job_is_retried_by_fetching_the_file_again(world):
    world.qbit.add_result = "Fails."
    post(world, item_id="file1")
    world.qbit.add_result = "Ok."
    world.fetcher.calls.clear()
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "queued"
    assert world.fetcher.calls == [("torrent", TORRENT_URL, 2 * 1024 * 1024)]
    assert len(world.qbit.calls("torrents/add")) == 2
    assert world.qbit.calls("torrents/add")[1].files["torrents"][1] == TORRENT_FILE.read_bytes()


def _failed_torrent_file_job(world):
    world.qbit.add_result = "Fails."
    post(world, item_id="file1")
    world.qbit.add_result = "Ok."
    world.fetcher.calls.clear()
    world.fetcher.rules.clear()


def _search_with(world, *adapters):
    world.app.state.search = SearchService(
        fake_registry(*adapters), world.app.state.settings, lambda: world.app.state.db, context()
    )


def test_a_retry_applies_the_sources_host_rule_to_the_stored_address_and_its_redirects(world):
    """#114: the stored address is not trusted for being stored; the rule of the source named in
    `jobs.source` goes to the fetcher, which applies it to the first address and every redirect."""
    _failed_torrent_file_job(world)
    assert world.client.post("/api/jobs/1/retry").status_code == 200
    (rule,) = world.fetcher.rules
    assert rule is not None, "the retry fetched with no host rule at all"
    assert rule("archive.example")
    assert rule("cdn.example")
    assert not rule("evil.example")
    assert not rule("www.youtube.com"), "another source's host is not this source's"


def test_a_retry_whose_source_no_longer_allows_the_host_fails_and_fetches_nothing(world):
    _failed_torrent_file_job(world)
    narrower = FakeAdapter(spec_for("archive", kinds=ALL_KINDS, allowed_hosts=("cdn.example",)))
    _search_with(world, narrower)
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 502
    assert "not one this source may use" in answer.json()["detail"]
    assert rows(world)[0]["status"] == "failed"
    assert len(world.qbit.calls("torrents/add")) == 1, "nothing was handed to qBittorrent again"


def test_a_retry_whose_source_no_longer_exists_fails_clearly_and_changes_nothing(world):
    _failed_torrent_file_job(world)
    _search_with(world, world.tube)  # "archive" is gone from the registry
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 409
    assert answer.json()["job_id"] == 1
    assert "archive" in answer.json()["detail"]
    assert "no longer exists" in answer.json()["detail"]
    (row,) = rows(world)
    assert row["status"] == "failed", "the job is not queued again"
    assert world.fetcher.calls == []
    assert len(world.qbit.calls("torrents/add")) == 1


def test_a_job_from_before_the_source_was_stored_is_retried_under_the_torrent_sources_hosts(world):
    """`torrent-url:<url>` (no name): any source with torrent downloads may vouch for the host."""
    _failed_torrent_file_job(world)
    with world.app.state.db.transaction() as conn:
        conn.execute("UPDATE jobs SET source = ? WHERE id = 1", (f"torrent-url:{TORRENT_URL}",))
    assert world.client.post("/api/jobs/1/retry").status_code == 200
    (rule,) = world.fetcher.rules
    assert rule("archive.example")
    assert not rule("evil.example")
    assert not rule("www.youtube.com"), "a youtube-only source does not vouch for torrent hosts"


def test_an_old_job_with_no_torrent_source_left_fails_clearly(world):
    _failed_torrent_file_job(world)
    with world.app.state.db.transaction() as conn:
        conn.execute("UPDATE jobs SET source = ? WHERE id = 1", (f"torrent-url:{TORRENT_URL}",))
    _search_with(world, world.tube)
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 409
    assert "search for it again" in answer.json()["detail"]
    assert rows(world)[0]["status"] == "failed"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "torrent-url:archive@https://a.example/x.torrent",
            ("archive", "https://a.example/x.torrent"),
        ),
        (
            "torrent-url:librivox@https://a.example/p?a=b@c",
            ("librivox", "https://a.example/p?a=b@c"),
        ),
        ("torrent-url:https://a.example/x.torrent", (None, "https://a.example/x.torrent")),
        ("torrent-url:https://a.example/u@h.torrent", (None, "https://a.example/u@h.torrent")),
    ],
)
def test_the_stored_torrent_source_is_read_back_with_or_without_its_name(value, expected):
    from ytp.apiutil import parse_torrent_source, torrent_source

    assert parse_torrent_source(value) == expected
    name, url = expected
    if name is not None:
        assert torrent_source(name, url) == value


def test_a_retry_whose_file_now_has_another_infohash_fails_readably(world):
    world.qbit.add_result = "Fails."
    post(world, item_id="file1")
    world.qbit.add_result = "Ok."
    other = dict(torrentfile.decode(TORRENT_FILE.read_bytes()))
    other[b"info"] = {**other[b"info"], b"name": b"other.txt"}  # another name, another hash
    world.fetcher.files[TORRENT_URL] = encode(other)
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 502
    assert "another infohash" in answer.json()["detail"]
    assert rows(world)[0]["status"] == "failed"


def test_a_youtube_plan_becomes_a_youtube_job_and_wakes_the_worker(world):
    answer = post(
        world, item_id="video1", target="video",
        metadata={"channel": "Blender", "title": "Big Buck Bunny"},
    )  # fmt: skip
    assert answer.status_code == 201, answer.text
    assert answer.json() == {
        "id": 1, "type": "youtube", "kind": "youtube", "target": "video", "status": "queued",
        "duplicate": False, "video_id": "aqz-KE-bpKQ",
    }  # fmt: skip
    assert world.woken == {"youtube": 1, "direct": 0}
    (row,) = rows(world)
    assert row["external_id"] == "aqz-KE-bpKQ"
    assert '"channel":"Blender"' in row["metadata"]
    music = post(
        world, source="tube", item_id="v1", target="music",
        metadata={"channel": "Blender", "title": "Theme", "audio_only": True},
    )  # fmt: skip
    assert music.status_code == 201
    assert rows(world)[1]["external_id"] == "aqz-KE-bpKQ@music"
    assert '"album":"Theme"' in rows(world)[1]["metadata"]
    again = post(
        world, item_id="video1", target="video",
        metadata={"channel": "Blender", "title": "Big Buck Bunny"},
    )  # fmt: skip
    assert (again.status_code, again.json()["duplicate"]) == (200, True)
    assert world.woken["youtube"] == 2


def test_a_youtube_plan_without_a_channel_or_with_audio_only_video_is_a_422(world):
    assert post(world, item_id="video1", target="video", metadata={"title": "x"}).status_code == 422
    answer = post(
        world, item_id="video1", target="video",
        metadata={"channel": "B", "title": "x", "audio_only": True},
    )  # fmt: skip
    assert answer.status_code == 422
    assert rows(world) == []


def test_a_direct_plan_becomes_a_direct_job_and_wakes_the_worker(world):
    answer = post(world, item_id="direct1", target="series", metadata={"season": 1, "episode": 7})
    assert answer.status_code == 201, answer.text
    assert answer.json() == {
        "id": 1, "type": "direct", "kind": "direct", "target": "series", "status": "queued",
        "duplicate": False,
    }  # fmt: skip
    assert world.woken == {"youtube": 0, "direct": 1}
    (row,) = rows(world)
    assert row["external_id"] == "archive:direct1"
    meta = json.loads(row["metadata"])
    assert meta["title"] == "Tatort", "the plan's title is the default"
    assert (meta["url"], meta["extension_hint"], meta["size_bytes"]) == (FILE_URL, "mp4", 1234)
    assert (meta["season"], meta["episode"]) == (1, 7)
    again = post(world, item_id="direct1", target="series", metadata={"season": 1, "episode": 7})
    assert (again.status_code, again.json()["duplicate"]) == (200, True)


def test_the_title_in_the_metadata_wins_over_the_plans_title(world):
    post(world, item_id="direct1", target="video", metadata={"channel": "ARD", "title": "Mine"})
    assert '"title":"Mine"' in rows(world)[0]["metadata"]


def test_a_direct_job_needs_the_fields_of_its_target(world):
    assert post(world, item_id="direct1", target="movies", metadata={}).status_code == 422
    assert (
        post(world, item_id="direct1", target="series", metadata={"season": 1}).status_code == 422
    )
    assert post(world, item_id="direct1", target="video", metadata={"bogus": 1}).status_code == 422
    assert rows(world) == []


def test_every_job_is_owned_by_the_account_that_asked(world):
    post(world, item_id="magnet1")
    post(world, item_id="direct1", target="video", metadata={"channel": "ARD"})
    owners = world.app.state.db.query("SELECT job_id, account_id FROM job_owners ORDER BY job_id")
    assert [(r["job_id"], r["account_id"]) for r in owners] == [(1, 1), (2, 1)]
    listed = world.client.get("/api/jobs").json()["jobs"]
    assert [j["type"] for j in listed] == ["direct", "magnet"]


def test_without_qbittorrent_a_torrent_is_a_503_but_a_direct_download_still_works(
    tmp_path, monkeypatch
):
    stop_download_workers(monkeypatch)
    client = started_client(tmp_path)
    try:
        app = client.app
        archive = FakeAdapter(spec_for("archive", kinds=ALL_KINDS))
        archive.plans = {"m": plan("torrent", MAGNET), "d": plan("direct", FILE_URL, title="T")}
        app.state.search = SearchService(
            fake_registry(archive), app.state.settings, lambda: app.state.db, context()
        )
        body = {"source": "archive", "item_id": "m", "target": "movies", "metadata": MOVIE}
        assert client.post("/api/search/download", json=body).status_code == 503
        body = {
            "source": "archive",
            "item_id": "d",
            "target": "video",
            "metadata": {"channel": "A"},
        }
        assert client.post("/api/search/download", json=body).status_code == 201
    finally:
        client.__exit__(None, None, None)


def test_a_download_ask_respects_the_source_rate_limit(world):
    """`resolve()` uses the same token bucket as a search (#86): a page must not hammer a source."""
    slow = FakeAdapter(
        spec_for(
            "archive",
            kinds=ALL_KINDS,
            allowed_hosts=("archive.example", "cdn.example"),
            rate_limit_per_second=0.001,
            burst=1,
        )
    )
    slow.plans = {"direct1": plan("direct", FILE_URL, title="Tatort")}
    world.app.state.search = SearchService(
        fake_registry(slow), world.app.state.settings, lambda: world.app.state.db, context()
    )
    body = {
        "source": "archive",
        "item_id": "direct1",
        "target": "video",
        "metadata": {"channel": "ARD"},
    }
    assert world.client.post("/api/search/download", json=body).status_code == 201
    second = world.client.post("/api/search/download", json=body)
    assert second.status_code == 502, second.text
    assert "too often" in second.json()["detail"]


def test_too_many_resolves_of_one_account_are_a_429(world):
    world.app.state.search._resolving[1] = MAX_RESOLVING_PER_ACCOUNT
    answer = post(world, item_id="direct1", target="video", metadata={"channel": "ARD"})
    assert answer.status_code == 429, answer.text
    assert "still being prepared" in answer.json()["detail"]
    nothing_happened(world)


def test_a_duplicate_direct_job_reports_the_stored_target(world):
    first = post(world, item_id="direct1", target="video", metadata={"channel": "ARD"})
    assert first.status_code == 201, first.text
    again = post(world, item_id="direct1", target="movies", metadata={"year": 2008})
    assert again.status_code == 200, again.text
    assert again.json()["duplicate"] is True
    assert again.json()["target"] == "video", "the stored job is still a video, not a movie"
    (row,) = rows(world)
    assert json.loads(row["metadata"])["target"] == "video"


def test_a_duplicate_torrent_job_reports_the_stored_target(world):
    first = post(world, item_id="magnet1", target="movies", metadata=MOVIE)
    assert first.status_code == 201, first.text
    again = post(
        world, item_id="magnet1", target="audiobooks", metadata={"author": "A", "title": "T"}
    )
    assert again.status_code == 200, again.text
    assert again.json()["duplicate"] is True
    assert again.json()["target"] == "movies", "the stored job is still a movie"
    (row,) = rows(world)
    assert json.loads(row["metadata"])["type"] == "movies"


def test_retrying_a_torrent_file_without_a_fetcher_is_a_503_and_keeps_the_job_failed(world):
    world.qbit.add_result = "Fails."
    assert post(world, item_id="file1").status_code == 502
    world.app.state.fetcher = None
    answer = world.client.post("/api/jobs/1/retry")
    assert answer.status_code == 503, answer.text
    assert rows(world)[0]["status"] == "failed", "do not requeue a job we cannot hand over"


@pytest.mark.parametrize(
    ("content_type", "ok"),
    [
        ("application/x-bittorrent", True),
        ("application/x-bittorrent; charset=binary", True),
        ("application/octet-stream", True),
        ("", True),
        ("text/html", False),
        ("video/mp4", False),
        ("application/json", False),
    ],
)
def test_the_fetcher_knows_what_a_torrent_file_answer_looks_like(content_type, ok):
    assert content_type_ok("torrent", content_type) is ok


# --- a video picked in a playlist's popup (#156) -------------------------------------------

PLAYLIST = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"


class _ListedPlaylist:
    """What the playlist popup's cache holds after a listing: the title the SERVER saw."""

    def list_playlist_tiles(self, playlist_id, limit):
        from ytp.channel_videos import TileListing

        return TileListing([], 0, True, True, "Mix of 2026", "DJ Owner")


def _warm_playlist_cache(world):
    from ytp.channel_tiles import ChannelTiles, PlaylistTileLister

    world.app.state.playlist_tiles = ChannelTiles(PlaylistTileLister(_ListedPlaylist()))
    world.app.state.playlist_tiles.page(PLAYLIST, "videos", 0, 24)


def _video(world, target="video", **extra):
    metadata = {"channel": "Blender", "title": "Big Buck Bunny"}
    if target == "music":
        metadata["audio_only"] = True
    return post(world, item_id="video1", target=target, metadata=metadata, **extra)


def test_a_video_picked_in_a_playlist_carries_the_playlist_and_makes_its_row(world):
    _warm_playlist_cache(world)
    answer = _video(world, playlist=PLAYLIST)
    assert answer.status_code == 201, answer.text
    (row,) = rows(world)
    assert f'"playlist":"{PLAYLIST}"' in row["metadata"]
    (known,) = world.app.state.db.query("SELECT * FROM playlists")
    assert (known["playlist_id"], known["title"], known["owner_name"]) == (
        PLAYLIST, "Mix of 2026", "DJ Owner",
    )  # fmt: skip


def test_a_track_picked_in_a_playlist_carries_it_too(world):
    _warm_playlist_cache(world)
    assert _video(world, "music", playlist=PLAYLIST).status_code == 201
    assert f'"playlist":"{PLAYLIST}"' in rows(world)[0]["metadata"]


def test_the_title_is_the_servers_never_the_pages(world):
    # nothing listed (the cache is empty): the row is named by its id, not by anything the page says
    answer = _video(world, playlist=PLAYLIST, playlist_title="Bad name")
    assert answer.status_code == 422, "the page sends the id and nothing else of the playlist"
    assert rows(world) == []
    assert _video(world, playlist=PLAYLIST).status_code == 201
    (known,) = world.app.state.db.query("SELECT * FROM playlists")
    assert known["title"] == PLAYLIST


@pytest.mark.parametrize("bad", ["RDdQw4w9WgXcQ", "WL", "x", "../../etc", PLAYLIST + "/x", ""])
def test_a_playlist_that_is_no_playlist_id_is_a_422_and_nothing_is_queued(world, bad):
    assert _video(world, playlist=bad).status_code == 422
    nothing_happened(world)
    assert world.woken == {"youtube": 0, "direct": 0}


def test_a_podcast_episode_never_belongs_to_a_playlist(world):
    answer = post(
        world, item_id="video1", target="podcast",
        metadata={"channel": "Show", "title": "Episode", "audio_only": True},
        playlist=PLAYLIST,
    )  # fmt: skip
    assert answer.status_code == 201, answer.text
    assert "playlist" not in rows(world)[0]["metadata"]
    assert world.app.state.db.query("SELECT * FROM playlists") == []


def test_a_video_without_a_playlist_is_as_before(world):
    assert _video(world).status_code == 201
    assert "playlist" not in rows(world)[0]["metadata"]
    assert world.app.state.db.query("SELECT * FROM playlists") == []
