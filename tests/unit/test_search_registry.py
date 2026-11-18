"""No search source ships without its paperwork (issue #87, rules in #86).

Every adapter module is registered, every registry entry has every field filled and a fixtures
folder, and the spec refuses sloppy values. Sources are a reviewed code change: there is no
runtime way to add one, so this is where the review is pinned.
"""

from __future__ import annotations

import dataclasses
import importlib
import pkgutil
from pathlib import Path

import pytest

from tests.helpers.fake_search import spec_for
from ytp import search
from ytp.search import adapters
from ytp.search.base import (
    ANY_THUMBNAIL_HOST_SOURCES,
    KINDS,
    TARGETS,
    SearchResult,
    SourceSpec,
    ThumbnailRef,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "search"

pytestmark = pytest.mark.security


def adapter_modules() -> list[str]:
    found = (info.name for info in pkgutil.iter_modules(adapters.__path__))
    return sorted(name for name in found if not name.startswith("_"))


def test_the_module_scan_finds_modules():
    """The scan itself must work, or an empty folder would pass every check below."""
    found = sorted(info.name for info in pkgutil.iter_modules(search.__path__))
    assert {"base", "service", "adapters"} <= set(found)


def test_every_adapter_module_is_registered():
    registered = set(search.names())
    for module_name in adapter_modules():
        module = importlib.import_module(f"ytp.search.adapters.{module_name}")
        spec = getattr(module, "SPEC", None)
        assert isinstance(spec, SourceSpec), f"adapters/{module_name}.py has no SPEC"
        assert spec.name in registered, f"adapters/{module_name}.py ({spec.name}) is not registered"


def test_every_registered_source_has_an_adapter_module_and_a_fixtures_folder():
    modules = set(adapter_modules())
    for entry in search.REGISTRY:
        name = entry.spec.name
        assert name in modules, f"{name} is registered but has no adapters/{name}.py"
        folder = FIXTURES / name
        assert folder.is_dir(), f"{name} has no fixtures folder {folder}"
        assert any(p.is_file() for p in folder.iterdir()), f"{folder} is empty"


@pytest.mark.parametrize("entry", search.REGISTRY, ids=lambda e: e.spec.name)
def test_every_registry_entry_has_its_paperwork(entry):
    spec = entry.spec
    for item in dataclasses.fields(SourceSpec):
        value = getattr(spec, item.name)
        if isinstance(value, bool):
            continue
        if item.name in ("thumbnail_hosts", "thumbnail_provider"):
            continue  # only a source with pictures has them (#135, #145)
        assert value not in ("", (), None, 0), f"{spec.name}: {item.name} is empty"
    for url in (spec.homepage, spec.api_docs, spec.terms_url):
        assert url.startswith("https://"), f"{spec.name}: {url} is not an https address"
    assert "youtube-premium" in spec.user_agent, "the user agent names this project"
    assert spec.rate_limit_per_second <= 5, "no source is asked more than 5 times a second"
    assert callable(entry.factory)


def test_registered_names_are_unique():
    names = search.names()
    assert len(names) == len(set(names))
    assert search.find("nobody_has_this_name") is None


# --- the spec itself refuses sloppy values ----------------


def good_spec(**overrides) -> SourceSpec:
    values = {
        "name": "test_source",
        "label": "Test",
        "homepage": "https://example.org/",
        "api_docs": "https://example.org/api",
        "legal_basis": "made up",
        "terms_url": "https://example.org/terms",
        "rate_limit_per_second": 1.0,
        "user_agent": "youtube-premium tests",
        "allowed_hosts": ("example.org",),
        "kinds": ("direct",),
        "default_target": "movies",
    }
    values.update(overrides)
    return SourceSpec(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Bad Name"},
        {"name": "bad-name"},
        {"kinds": ("ftp",)},
        {"kinds": ()},
        {"default_target": "anywhere"},
        {"rate_limit_per_second": 0},
        {"allowed_hosts": ("Example.org",)},
        {"allowed_hosts": ("example.org/path",)},
        {"allowed_hosts": ("example.org:443",)},
        {"allowed_hosts": ("",)},
    ],
)
def test_a_sloppy_spec_is_refused(overrides):
    with pytest.raises(ValueError, match=r"."):
        good_spec(**overrides)


def test_allowed_hosts_match_the_host_and_its_subdomains_only():
    spec = good_spec(allowed_hosts=("example.org", "cdn.example"))
    assert spec.allows_host("example.org")
    assert spec.allows_host("EXAMPLE.ORG.")
    assert spec.allows_host("dl.example.org")
    assert spec.allows_host("a.b.cdn.example")
    assert not spec.allows_host("example.org.evil.net")
    assert not spec.allows_host("notexample.org")
    assert not spec.allows_host("example.com")
    assert not spec.allows_host("")


def test_the_public_view_holds_no_internals():
    view = good_spec().public_view(enabled=True)
    assert view == {
        "name": "test_source",
        "label": "Test",
        "homepage": "https://example.org/",
        "enabled": True,
        "enabled_by_default": True,
        "kinds": ["direct"],
        "allowed_hosts": ["example.org"],
        "default_target": "movies",
    }
    assert "user_agent" not in view


def test_a_result_and_a_plan_refuse_unknown_kinds_and_targets():
    assert set(KINDS) == {"torrent", "direct", "youtube", "podcast"}
    assert "movies" in TARGETS
    with pytest.raises(ValueError, match="kind must be"):
        SearchResult(source="s", item_id="i", title="t", kind="stream")
    with pytest.raises(ValueError, match="suggested_target"):
        SearchResult(source="s", item_id="i", title="t", suggested_target="elsewhere")


@pytest.mark.parametrize("bad", [-1, True, "12", 1.5, object()])
def test_bad_seeder_values_become_none_and_zero_stays(bad):
    result = SearchResult(source="s", item_id="i", title="t", seeders=bad, leechers=bad)
    assert result.seeders is None
    assert result.leechers is None
    assert "seeders" not in result.as_dict()

    dead = SearchResult(source="s", item_id="i", title="t", seeders=0, leechers=0)
    assert dead.seeders == 0
    assert dead.as_dict()["seeders"] == 0
    assert dead.as_dict()["leechers"] == 0


# --- the one source that may fetch thumbnails from any host (#136) -------------------------------


def test_only_the_podcast_index_may_fetch_pictures_from_any_host():
    """The flag is a reviewed exception: nothing else has it, and no other name can set it."""
    having = [entry.spec.name for entry in search.REGISTRY if entry.spec.thumbnail_any_host]
    assert having == ["podcastindex"]
    assert ANY_THUMBNAIL_HOST_SOURCES == ("podcastindex",)
    for entry in search.REGISTRY:
        if entry.spec.name != "podcastindex":
            assert not entry.spec.thumbnail_any_host
            assert not entry.spec.allows_thumbnail_host("anything.example")


@pytest.mark.parametrize("name", ["archive", "youtube", "podcasts", "podcastindex2", "x"])
def test_the_any_host_flag_is_refused_for_every_other_source_name(name):
    with pytest.raises(ValueError, match="thumbnail_any_host is not for this source"):
        spec_for(name, thumbnail_any_host=True)


def test_the_podcast_index_spec_allows_any_host_but_is_otherwise_exact():
    spec = podcast_spec()
    assert spec.has_thumbnails
    assert spec.allows_thumbnail_host("cdn.some-show.example")
    assert not spec.allows_thumbnail_host("")
    assert spec.kinds == ("podcast",)
    assert spec.allowed_hosts == ("podcastindex.org",)
    assert spec.max_hits == 100


def podcast_spec():
    from ytp.search.adapters import podcastindex

    return podcastindex.SPEC


# --- lazy thumbnail providers (#145) -----------------------------------------------------------


def test_only_the_pirate_bay_has_a_thumbnail_provider():
    having = [entry.spec.name for entry in search.REGISTRY if entry.spec.thumbnail_provider]
    assert having == ["piratebay"]
    assert search.find("piratebay").spec.thumbnail_provider == "tmdb"
    assert search.find("piratebay").spec.thumbnail_hosts == ("image.tmdb.org",)
    assert not search.find("piratebay").spec.thumbnail_any_host


@pytest.mark.parametrize(
    "overrides",
    [
        {"thumbnail_provider": "unknown"},
        {"thumbnail_provider": "tmdb"},  # no thumbnail_hosts
        {
            "name": "podcastindex",
            "thumbnail_provider": "tmdb",
            "thumbnail_hosts": ("image.tmdb.org",),
            "thumbnail_any_host": True,
        },
    ],
)
def test_a_sloppy_thumbnail_provider_is_refused(overrides):
    with pytest.raises(ValueError, match="thumbnail_provider"):
        good_spec(**overrides)


def test_a_thumbnail_ref_takes_an_imdb_id_or_a_title_and_year():
    by_id = ThumbnailRef("tmdb", "movie", imdb_id="TT1254207")
    assert (by_id.imdb_id, by_id.title, by_id.year) == ("tt1254207", "", None)
    by_title = ThumbnailRef("tmdb", "series", title="  The   Example Show ", year=2011)
    assert (by_title.title, by_title.year) == ("The Example Show", 2011)
    title_only = ThumbnailRef("tmdb", "series", title="Scrubs")
    assert (title_only.title, title_only.year) == ("Scrubs", None)
    with pytest.raises(ValueError, match="IMDb id or a title"):
        ThumbnailRef("tmdb", "movie")
    with pytest.raises(ValueError, match="IMDb"):
        ThumbnailRef("tmdb", "movie", imdb_id="https://evil.example/tt1")
    with pytest.raises(ValueError, match="kind"):
        ThumbnailRef("tmdb", "episode", imdb_id="tt1254207")
    with pytest.raises(ValueError, match="year"):
        ThumbnailRef("tmdb", "movie", title="Old", year=20000)
