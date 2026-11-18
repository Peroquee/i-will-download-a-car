"""The Pirate Bay source inside the app: the switch, the search route and the download route.

LEGAL WARNING: this source exists for testing the app. Only content that may legally be
downloaded (free software, public domain, Creative Commons) may be fetched through it.

The adapter's own behaviour is in test_search_adapter_piratebay.py. Here the REAL registry entry
runs inside the app, with a fetcher that answers from tests/fixtures/search/piratebay/ and a fake
qBittorrent: off by default, switched on by `.env` or by an admin, a search through
`POST /api/search`, and a hit that becomes a magnet job. No network.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

import pytest

from tests.helpers.app import ENV, started_client, stop_download_workers
from tests.helpers.fake_qbittorrent import FakeQbittorrent, qbit_env
from ytp.config import Settings
from ytp.magnet import infohash_from_magnet
from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext
from ytp.search.adapters import piratebay as tpb
from ytp.search.service import SearchService

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "search" / "piratebay"
BUNNY_HASH = "c39fe3eefbdb62da9c27eb6398ff4a7d2e26e7ab"
SUGGESTED = {"title": "Big Buck Bunny BDRip XviD-MEDiC"}
MOVIE = {"title": "Big Buck Bunny", "year": 2008}


class ApibayFetcher:
    """The SafeFetcher stand-in: apibay's two routes answer from the fixtures, nothing else."""

    ROUTES: ClassVar[dict[str, str]] = {"/q.php": "search.json", "/t.php": "resolve_5316077.json"}

    def __init__(self):
        self.calls: list[str] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append(url)
        parts = urlsplit(url)
        name = self.ROUTES.get(parts.path) if parts.hostname == "apibay.org" else None
        if name is None:
            raise FetchError("not_found", "not found (HTTP 404)")
        body = (FIXTURES / name).read_bytes()
        return Fetched(url, "application/json", body, len(body))


@pytest.fixture
def fake_qbit() -> Iterator[FakeQbittorrent]:
    server = FakeQbittorrent().start()
    yield server
    server.stop()


def start(tmp_path, fake_qbit, monkeypatch, **env):
    """The app with the real registry, whose adapters get the fixture fetcher."""
    stop_download_workers(monkeypatch)
    client = started_client(tmp_path, **qbit_env(fake_qbit), **env)
    app = client.app
    fetcher = ApibayFetcher()
    app.state.search = SearchService(
        REGISTRY,
        app.state.settings,
        lambda: app.state.db,
        AdapterContext(settings=app.state.settings, fetcher=fetcher),
        thumb_providers=("tmdb",) if app.state.settings.tmdb_configured else (),
    )
    return client, fetcher


@pytest.fixture
def world(tmp_path, fake_qbit, monkeypatch):
    client, fetcher = start(tmp_path, fake_qbit, monkeypatch)
    yield client, fetcher, fake_qbit
    client.__exit__(None, None, None)


def source_view(client) -> dict:
    sources = client.get("/api/search/sources").json()["sources"]
    return next(source for source in sources if source["name"] == "piratebay")


def download(client, item_id="5316077", target="movies", metadata=None):
    body = {
        "source": "piratebay",
        "item_id": item_id,
        "target": target,
        "metadata": MOVIE if metadata is None else metadata,
    }
    return client.post("/api/search/download", json=body)


def job_rows(client) -> list[dict]:
    return [dict(row) for row in client.app.state.db.query("SELECT * FROM jobs ORDER BY id")]


# --- the switch -------------------------------------------------------------------------------


@pytest.mark.security
def test_the_source_is_off_by_default_and_its_label_carries_the_warning(world):
    client, _fetcher, _qbit = world
    view = source_view(client)
    assert view["enabled"] is False
    assert "nur legale Inhalte" in view["label"]
    assert view["kinds"] == ["torrent"]
    assert "piratebay" not in client.app.state.search.enabled_names()


@pytest.mark.security
def test_a_switched_off_source_downloads_nothing(world):
    client, fetcher, qbit = world
    assert download(client).status_code == 422
    assert fetcher.calls == []
    assert qbit.calls("torrents/add") == []
    assert job_rows(client) == []


def test_search_sources_in_env_switches_it_on(tmp_path, fake_qbit, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    values = {**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(config)}
    chosen = Settings.from_env({**values, "SEARCH_SOURCES": "piratebay"})
    assert chosen.search_sources == ("piratebay",)

    client, _fetcher = start(tmp_path, fake_qbit, monkeypatch, SEARCH_SOURCES="piratebay")
    try:
        assert client.app.state.search.enabled_names() == ["piratebay"]
        assert source_view(client)["enabled"] is True
    finally:
        client.__exit__(None, None, None)


def test_an_admins_switch_turns_it_on_and_off_again(world):
    client, _fetcher, _qbit = world
    service = client.app.state.search
    on = client.patch("/api/settings/search", json={"source": "piratebay", "enabled": True})
    assert on.status_code == 200
    assert service.enabled("piratebay")
    assert source_view(client)["enabled"] is True
    off = client.patch("/api/settings/search", json={"source": "piratebay", "enabled": False})
    assert off.status_code == 200
    assert not service.enabled("piratebay")


# --- search and download through the app ----------------------------------------------------


def test_a_search_through_the_api_answers_the_hits_as_torrents(world):
    client, fetcher, _qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    answer = client.post("/api/search", json={"query": "big buck bunny", "sources": ["piratebay"]})
    assert answer.status_code == 200
    body = answer.json()
    assert body["warnings"] == []
    hits = body["results"]
    assert len(hits) == 22
    assert [hit["item_id"] for hit in hits[:6]] == [
        "5316077", "5317685", "6225770", "5421757", "5426602", "5975688",
    ]  # fmt: skip
    assert {hit["source"] for hit in hits} == {"piratebay"}
    assert {hit["kind"] for hit in hits} == {"torrent"}
    assert hits[0]["suggested_metadata"] == SUGGESTED
    assert [urlsplit(url).path for url in fetcher.calls] == ["/q.php"]


def test_with_a_tmdb_token_the_search_announces_refs_but_makes_no_tmdb_call(
    tmp_path, fake_qbit, monkeypatch
):
    client, fetcher = start(
        tmp_path, fake_qbit, monkeypatch, SEARCH_SOURCES="piratebay", TMDB_READ_TOKEN="fake-token"
    )
    try:
        answer = client.post(
            "/api/search", json={"query": "big buck bunny", "sources": ["piratebay"]}
        )
        assert answer.status_code == 200
        hits = {hit["item_id"]: hit for hit in answer.json()["results"]}
        assert hits["5317685"]["thumb"] is True
        assert hits["5317685"]["thumb_shape"] == "poster"
        assert "image.tmdb.org" not in answer.text
        assert "tt1254207" not in answer.text
        source = source_view(client)
        assert source["thumbnail_provider"] == "tmdb"
        assert [urlsplit(url).path for url in fetcher.calls] == ["/q.php"]
    finally:
        client.__exit__(None, None, None)


def test_a_hit_becomes_a_magnet_job_in_qbittorrent(world):
    client, fetcher, qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    answer = download(client)
    assert answer.status_code == 201
    body = answer.json()
    assert (body["type"], body["kind"], body["target"], body["duplicate"]) == (
        "magnet", "torrent", "movies", False,
    )  # fmt: skip
    assert body["infohash"] == BUNNY_HASH
    assert [urlsplit(url).path for url in fetcher.calls] == ["/t.php"]

    (call,) = qbit.calls("torrents/add")
    (magnet,) = call.form["urls"]
    assert infohash_from_magnet(magnet) == BUNNY_HASH
    assert magnet.startswith("magnet:?xt=urn:btih:" + BUNNY_HASH)
    assert call.form["category"] == ["movies"]

    (row,) = job_rows(client)
    assert (row["type"], row["external_id"], row["source"]) == ("magnet", BUNNY_HASH, magnet)
    assert '"title":"Big Buck Bunny"' in row["metadata"]

    again = download(client)
    assert (again.status_code, again.json()["duplicate"]) == (200, True)
    assert len(qbit.calls("torrents/add")) == 1


@pytest.mark.security
def test_the_browser_cannot_send_a_magnet_link_of_its_own(world):
    client, _fetcher, qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    body = {"source": "piratebay", "item_id": "5316077", "target": "movies", "metadata": MOVIE}
    smuggled = f"magnet:?xt=urn:btih:{'b' * 40}"
    assert client.post("/api/search/download", json={**body, "magnet": smuggled}).status_code == 422
    assert client.post("/api/search/download", json={**body, "url": smuggled}).status_code == 422
    assert qbit.calls("torrents/add") == []


@pytest.mark.parametrize("item_id", ["0", "abc", "../1"])
def test_an_item_id_of_the_wrong_shape_is_a_422_and_asks_nobody(world, item_id):
    client, fetcher, qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    assert download(client, item_id=item_id).status_code == 422
    assert fetcher.calls == []
    assert qbit.calls("torrents/add") == []


def test_a_torrent_the_source_does_not_know_is_a_502_and_queues_nothing(world):
    client, _fetcher, qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    # The fixture answers every id with torrent 5316077, like an answer for another torrent.
    assert download(client, item_id="99999").status_code == 502
    assert qbit.calls("torrents/add") == []
    assert job_rows(client) == []


def test_a_target_a_torrent_cannot_go_into_is_refused(world):
    client, _fetcher, qbit = world
    client.app.state.search.set_enabled("piratebay", True)
    assert download(client, target="video").status_code == 422
    assert qbit.calls("torrents/add") == []


def test_the_adapter_of_the_running_app_is_the_registered_one(world):
    client, _fetcher, _qbit = world
    assert isinstance(client.app.state.search.adapter("piratebay"), tpb.PirateBayAdapter)
