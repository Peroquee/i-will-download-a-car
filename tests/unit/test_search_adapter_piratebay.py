"""The Pirate Bay adapter (testing source): the answers, the magnet plan and every refusal.

LEGAL WARNING: this source exists for testing the app. Only content that may legally be
downloaded (free software, public domain, Creative Commons) may be fetched through it.

The fixtures under tests/fixtures/search/piratebay/ have the shape of apibay.org's answers and
carry only freely licensed sample titles; scripts/dev/record_search_piratebay.py can replace
them with recorded answers. These tests never use the network.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest

from ytp.magnet import infohash_from_magnet
from ytp.metadata import parse_metadata
from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext, find
from ytp.search.adapters import piratebay as tpb
from ytp.search.base import InvalidItemId, SearchList, SourceError

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "search" / "piratebay"

pytestmark = pytest.mark.security


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


class FixtureFetcher:
    def __init__(self, name: str | None = None, *, body: bytes | None = None, error=None):
        if body is None:
            body = (FIXTURES / name).read_bytes() if name else b""
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


def adapter_for(fetcher: FixtureFetcher) -> tpb.PirateBayAdapter:
    return tpb.PirateBayAdapter(AdapterContext(settings=None, fetcher=fetcher))


# --- the spec ---------------------------------------------------------------------------------


def test_the_spec_carries_the_legal_warning_and_is_off_by_default():
    spec = tpb.SPEC
    assert spec.name == "piratebay"
    assert "legal" in spec.label.lower()
    assert "WARNING" in spec.legal_basis
    assert "legally" in spec.legal_basis
    assert spec.enabled_by_default is False
    assert spec.kinds == ("torrent",)
    assert spec.rate_limit_per_second == 1.0
    assert spec.burst == 1
    assert spec.max_hits == 100
    assert "youtube-premium" in spec.user_agent


def test_the_source_is_registered_last():
    entry = find("piratebay")
    assert entry is not None
    assert entry.spec is tpb.SPEC
    assert REGISTRY[-1].spec.name == "piratebay"
    built = entry.factory(AdapterContext(settings=None, fetcher=FixtureFetcher("search.json")))
    assert isinstance(built, tpb.PirateBayAdapter)


def test_the_allowed_hosts_are_the_site_and_its_api_only():
    assert tpb.SPEC.allows_host("thepiratebay.org")
    assert tpb.SPEC.allows_host("apibay.org")
    assert not tpb.SPEC.allows_host("thepiratebay.org.evil.example")
    assert not tpb.SPEC.allows_host("evil.example")


# --- search -----------------------------------------------------------------------------------


def test_search_asks_the_json_api_over_https():
    fetcher = FixtureFetcher("search.json")
    adapter_for(fetcher).search("big buck bunny", 25, deadline())
    url, kwargs = fetcher.calls[0]
    parts = urlsplit(url)
    assert (parts.scheme, parts.hostname, parts.path) == ("https", "apibay.org", "/q.php")
    assert parse_qs(parts.query, keep_blank_values=True) == {"q": ["big buck bunny"], "cat": [""]}
    assert kwargs["require_https"] is True
    assert kwargs["user_agent"] == tpb.USER_AGENT


def test_search_maps_the_answer_to_results():
    hits = adapter_for(FixtureFetcher("search.json")).search("x", 25, deadline())
    assert isinstance(hits, SearchList)
    assert hits.more is False
    assert len(hits) == 22
    assert [h.item_id for h in hits[:6]] == [
        "5316077", "5317685", "6225770", "5421757", "5426602", "5975688",
    ]  # fmt: skip
    first = hits[0]
    assert first.title == "Big.Buck.Bunny.BDRip.XviD-MEDiC"
    assert first.kind == "torrent"
    assert first.size_bytes == 183567938
    assert first.published == 1264712003
    assert first.seeders == 0  # a dead torrent is reported as 0, not hidden (#108)
    assert first.leechers == 1
    assert hits[3].seeders == 1
    assert first.page_url == "https://thepiratebay.org/description.php?id=5316077"
    assert first.suggested_target == "movies"
    assert first.suggested_metadata == {"title": "Big Buck Bunny BDRip XviD-MEDiC"}
    assert hits[2].suggested_metadata == {"title": "Big Buck Bunny", "year": 2008}


def test_imdb_ids_are_parsed_only_in_the_documented_shape():
    assert tpb._imdb_id("tt1254207") == "tt1254207"
    assert tpb._imdb_id("TT1254207") == "tt1254207"
    for value in ("", None, "0", 1254207, "tt123", "tt12345678901", "https://evil/tt1"):
        assert tpb._imdb_id(value) == ""


def test_film_hits_carry_a_lazy_tmdb_ref_and_never_a_url():
    payload = json.loads((FIXTURES / "search.json").read_text())
    hits = {hit.item_id: hit for hit in tpb.parse_search(payload)}
    by_imdb = hits["5317685"]
    assert by_imdb.thumbnail_url == ""
    assert by_imdb.thumbnail_ref is not None
    assert (by_imdb.thumbnail_ref.provider, by_imdb.thumbnail_ref.kind) == ("tmdb", "movie")
    assert by_imdb.thumbnail_ref.imdb_id == "tt1254207"
    by_title = hits["6225770"]
    assert by_title.thumbnail_ref is not None
    assert (by_title.thumbnail_ref.title, by_title.thumbnail_ref.year) == (
        "Big Buck Bunny",
        2008,
    )
    assert hits["5316077"].thumbnail_ref is None  # no year and no imdb
    assert hits["4294609"].thumbnail_ref is None  # music
    data = by_imdb.as_dict()
    assert data["thumb"] is True
    assert "thumbnail_ref" not in data
    assert "tt1254207" not in str(data)
    assert "image.tmdb.org" not in str(data)


def test_a_series_ref_falls_back_to_its_clean_title_without_an_imdb_id():
    entry = {
        "id": "9001",
        "name": "The.Example.Show.S01E02.1080p.WEB-DL",
        "info_hash": "1" * 40,
        "size": "1000",
        "category": "205",
        "imdb": "tt0944947",
    }
    hit = tpb._result(entry)
    assert hit is not None
    assert hit.suggested_target == "series"
    assert hit.thumbnail_ref is not None
    assert (hit.thumbnail_ref.kind, hit.thumbnail_ref.imdb_id) == ("series", "tt0944947")
    entry["imdb"] = ""
    fallback = tpb._result(entry)
    assert fallback.thumbnail_ref is not None
    assert (fallback.thumbnail_ref.kind, fallback.thumbnail_ref.title) == (
        "series",
        "The Example Show",
    )
    assert fallback.thumbnail_ref.year is None

    entry["name"] = "Scrubs 2026 S02E07 1080p WEB H264-CAKES"
    dated = tpb._result(entry)
    assert dated.thumbnail_ref is not None
    assert (dated.thumbnail_ref.title, dated.thumbnail_ref.year) == ("Scrubs", 2026)


def test_categories_and_names_suggest_the_library():
    found = adapter_for(FixtureFetcher("search.json")).search("x", 25, deadline())
    hits = {h.item_id: h for h in found}
    music = hits["4294609"]
    assert music.suggested_target == "music"
    assert music.suggested_metadata == {
        "artist": "Big Buck Bunny soundtracks",
        "album": "Stereo Extended mp3 MP3 Surround",
    }
    # 207 (HD movies) and an unknown category both suggest the default library.
    assert hits["6225770"].suggested_target == "movies"
    assert hits["4206613"].suggested_target == "movies"  # category 299: the default


@pytest.mark.parametrize(
    ("name", "title", "year"),
    [
        ("Some.Film.2008.1080p.x264", "Some Film", 2008),
        ("Some Film (2008) [1080p]", "Some Film", 2008),
        # A resolution is not a year, and the title is not cut at it.
        ("Some.Film.1920x1080.WEB-DL", "Some Film 1920x1080 WEB-DL", None),
        ("Some.Film.2048x1080.WEB-DL", "Some Film 2048x1080 WEB-DL", None),
        ("Some.Film.1280x1920.WEB-DL", "Some Film 1280x1920 WEB-DL", None),
        ("Some.Film.2000p.WEB-DL", "Some Film 2000p WEB-DL", None),
        ("Some.Film.1920i.WEB-DL", "Some Film 1920i WEB-DL", None),
        # The real year is still found next to a resolution, before or after it.
        ("Some.Film.2010.1920x1080.WEB-DL", "Some Film", 2010),
        ("Some.Film.1920x1080.2010.WEB-DL", "Some Film 1920x1080", 2010),
        ("Some.Film.2008.x264", "Some Film", 2008),
        ("Some.Film.2008.Xvid", "Some Film", 2008),
        # A codec after an `x` is not a resolution: the year stays.
        ("Some.Film.2008x264-GROUP", "Some Film", 2008),
        # `WIDTHxHEIGHT` is still not a year.
        ("Some.Film.2008x1080.WEB-DL", "Some Film 2008x1080 WEB-DL", None),
        # A title that carries a year keeps it; the release year after it wins.
        ("Wonder.Woman.1984.2020.1080p", "Wonder Woman 1984", 2020),
        ("Death.Race.2000.2008", "Death Race 2000", 2008),
        # A four-digit token the form would refuse as a year never cuts the title.
        ("Some.Film.2099.WEB-DL", "Some Film 2099 WEB-DL", None),
        # A title that starts with digits keeps them; the year is the one after it.
        ("2012.2009.1080p", "2012", 2009),
        ("1917.2019.1080p", "1917", 2019),
        ("2012", "2012", 2012),
        ("Some.Film.WEB-DL", "Some Film WEB-DL", None),
    ],
)
def test_the_year_and_the_title_cut_agree_and_skip_resolution_tokens(name, title, year):
    assert tpb._year(name) == year
    assert tpb._clean_title(name) == title
    target, metadata = tpb._suggestion(name, "201", "fallback")
    assert target == "movies"
    assert metadata.get("year") == year
    assert metadata["title"] == title


@pytest.mark.parametrize("value", ["²", "²³", "١٢", "1²", "  ", "-5", "0", "1" * 21])
def test_only_ascii_decimal_digits_are_numbers(value):
    assert tpb._positive_int(value) is None


def test_ascii_decimal_digits_are_still_numbers():
    assert tpb._positive_int("123") == 123


def test_the_no_results_placeholder_is_an_empty_list_not_a_hit():
    hits = adapter_for(FixtureFetcher("empty.json")).search("nothing", 25, deadline())
    assert hits == []
    assert hits.more is False


def test_paging_cuts_the_one_answer_into_pages():
    adapter = adapter_for(FixtureFetcher("search.json"))
    first = adapter.search("x", 4, deadline(), offset=0)
    second = adapter.search("x", 4, deadline(), offset=4)
    assert [h.item_id for h in first] == ["5316077", "5317685", "6225770", "5421757"]
    assert first.more is True
    assert [h.item_id for h in second] == ["5426602", "5975688", "4206613", "4224248"]
    assert second.more is True
    assert adapter.search("x", 4, deadline(), offset=100) == []


def test_a_download_from_a_recent_search_needs_no_second_api_request():
    fetcher = FixtureFetcher("search.json")
    adapter = adapter_for(fetcher)
    assert adapter.search("big buck bunny", 4, deadline())
    plan = adapter.resolve("5316077", deadline())
    assert plan.kind == "torrent"
    assert plan.url.startswith("magnet:?xt=urn:btih:")
    assert [urlsplit(url).path for url, _ in fetcher.calls] == ["/q.php"]


def test_paging_through_one_search_asks_the_api_only_once():
    fetcher = FixtureFetcher("search.json")
    adapter = adapter_for(fetcher)
    adapter.search("Sintel", 4, deadline(), offset=0)
    adapter.search("sintel", 4, deadline(), offset=4)  # the same query, another case and page
    assert len(fetcher.calls) == 1
    adapter.search("another query", 4, deadline())
    assert len(fetcher.calls) == 2


def test_a_429_sets_a_cooldown_and_cached_answers_keep_working(monkeypatch):
    fetcher = FixtureFetcher("search.json")
    adapter = adapter_for(fetcher)
    now = [1000.0]
    monkeypatch.setattr(tpb.time, "monotonic", lambda: now[0])
    assert adapter.search("cached query", 4, now[0] + 5)
    fetcher.error = FetchError("temporary", "slow down", status=429, retry_after=12)
    with pytest.raises(SourceError) as error:
        adapter.search("new query", 4, now[0] + 5)
    assert error.value.status == 429
    assert "try again in 30 seconds" in str(error.value)
    assert len(fetcher.calls) == 2

    # A cached answer is still served; another uncached query does not touch apibay.
    assert adapter.search("cached query", 4, now[0] + 5)
    with pytest.raises(SourceError, match="try again in"):
        adapter.search("another query", 4, now[0] + 5)
    assert len(fetcher.calls) == 2

    now[0] += 31.0
    fetcher.error = None
    assert adapter.search("another query", 4, now[0] + 5)
    assert len(fetcher.calls) == 3


def test_the_kept_answer_expires_after_ten_minutes_and_is_bounded(monkeypatch):
    fetcher = FixtureFetcher("search.json")
    adapter = adapter_for(fetcher)
    now = [1000.0]
    monkeypatch.setattr(tpb.time, "monotonic", lambda: now[0])
    adapter.search("sintel", 4, now[0] + 5)
    now[0] += tpb.ANSWER_TTL - 1
    adapter.search("sintel", 4, now[0] + 5)
    assert len(fetcher.calls) == 1
    now[0] += 2
    adapter.search("sintel", 4, now[0] + 5)
    assert len(fetcher.calls) == 2
    for number in range(tpb.ANSWER_CACHE_SIZE + 5):
        adapter.search(f"query {number}", 4, now[0] + 5)
    assert len(adapter._answers) <= tpb.ANSWER_CACHE_SIZE


def test_a_failed_request_is_not_kept():
    error = FetchError("temporary", "the source is down (HTTP 503)")
    fetcher = FixtureFetcher("search.json", error=error)
    adapter = adapter_for(fetcher)
    with pytest.raises(SourceError):
        adapter.search("sintel", 4, deadline())
    fetcher.error = None
    assert len(adapter.search("sintel", 4, deadline())) == 4
    assert len(fetcher.calls) == 2


def test_the_query_itself_is_never_kept():
    adapter = adapter_for(FixtureFetcher("search.json"))
    adapter.search("a very private query", 4, deadline())
    assert all("private" not in key for key in adapter._answers)


def test_a_search_past_its_deadline_is_a_source_warning_without_a_request():
    fetcher = FixtureFetcher("search.json")
    with pytest.raises(SourceError, match="in time"):
        adapter_for(fetcher).search("sintel", 4, time.monotonic() - 1)
    assert fetcher.calls == []


@pytest.mark.parametrize("fixture", ["search.json", "hostile.json"])
def test_the_prefilled_metadata_never_breaks_the_forms_own_rules(fixture):
    """Whatever the answer holds, the prefilled fields are ones the download endpoint accepts
    (a film without a year in its name only lacks the year the user must add)."""
    for hit in adapter_for(FixtureFetcher(fixture)).search("x", 100, deadline()):
        fields = {**hit.suggested_metadata, "type": hit.suggested_target}
        if hit.suggested_target == "movies":
            fields.setdefault("year", 2000)
        elif hit.suggested_target == "series":
            fields.setdefault("season", [1])
        parse_metadata(fields)


@pytest.mark.parametrize(
    ("name", "category", "expected"),
    [
        # A series has no year field: the year in the release name must not be suggested.
        (
            "The.Office.US.2005.S01E01.1080p",
            "208",
            {"title": "The Office US", "season": [1], "episode": 1},
        ),
        # A movie category with an episode in the name is a series, still without a year.
        ("Show.2005.S01E01.1080p", "201", {"title": "Show", "season": [1], "episode": 1}),
        # E00 is not an episode number the form accepts: the hit stays a season pack.
        ("Show.S00E00.1080p", "208", {"title": "Show", "season": [0]}),
        ("Show.S01E00.1080p", "205", {"title": "Show", "season": [1]}),
    ],
)
def test_a_series_suggestion_is_metadata_the_form_accepts(name, category, expected):
    target, metadata = tpb._suggestion(name, category, "1")
    assert target == "series"
    assert metadata == expected
    parse_metadata({**metadata, "type": target})


def test_an_audiobook_name_suggests_author_and_title():
    target, metadata = tpb._suggestion("LibriVox - Pride and Prejudice (Public Domain)", "102", "1")
    assert target == "audiobooks"
    assert metadata == {"author": "LibriVox", "title": "Pride and Prejudice Public Domain"}
    parse_metadata({**metadata, "type": target})


def test_a_hostile_answer_is_skipped_or_kept_as_plain_text():
    hits = adapter_for(FixtureFetcher("hostile.json")).search("x", 25, deadline())
    assert [h.item_id for h in hits] == ["20001", "20006", "20007"]
    assert hits[0].title.startswith("<script>")  # text; the page escapes it
    assert hits[1].size_bytes is None
    assert hits[1].published is None
    assert hits[1].suggested_target == "movies"
    # Unicode digits look like digits to `str.isdigit()` but are not numbers here.
    assert hits[2].size_bytes is None
    assert hits[2].published is None
    # Bad seeder/leecher values become None; a real 0 stays 0 (#108).
    assert hits[0].seeders is None
    assert hits[0].leechers is None
    assert hits[1].seeders is None
    assert hits[1].leechers is None
    assert hits[2].seeders == 0
    assert hits[2].leechers == 3


@pytest.mark.parametrize(
    "body", [b"\xff\xfe not utf-8", b"{not json", b'{"an": "object"}', b'"text"']
)
def test_answers_of_the_wrong_kind_become_a_source_warning(body):
    with pytest.raises(SourceError):
        adapter_for(FixtureFetcher(body=body)).search("x", 25, deadline())


def test_a_refusing_source_becomes_a_source_warning():
    error = FetchError("rate_limited", "the source asks us to slow down (HTTP 429)")
    with pytest.raises(SourceError, match="slow down"):
        adapter_for(FixtureFetcher(error=error)).search("x", 25, deadline())


# --- resolve ----------------------------------------------------------------------------------


def test_resolve_builds_a_magnet_link_from_the_validated_hash():
    fetcher = FixtureFetcher("resolve_5316077.json")
    plan = adapter_for(fetcher).resolve("5316077", deadline())
    parts = urlsplit(fetcher.calls[0][0])
    assert (parts.hostname, parts.path, parts.query) == ("apibay.org", "/t.php", "id=5316077")
    assert plan.kind == "torrent"
    assert plan.url.startswith("magnet:?xt=urn:btih:c39fe3eefbdb62da9c27eb6398ff4a7d2e26e7ab")
    assert infohash_from_magnet(plan.url) == "c39fe3eefbdb62da9c27eb6398ff4a7d2e26e7ab"
    trackers = [v for k, v in parse_qsl(plan.url.partition("?")[2]) if k == "tr"]
    assert trackers == list(tpb.TRACKERS)
    assert plan.size_bytes == 183567938


def test_the_servers_plan_gate_accepts_the_magnet_link():
    check_plan = pytest.importorskip("ytp.search_download").check_plan  # needs the app's deps
    plan = adapter_for(FixtureFetcher("resolve_5316077.json")).resolve("5316077", deadline())
    check_plan(tpb.SPEC, plan)


def test_a_hostile_name_cannot_smuggle_anything_into_the_magnet_link():
    entry = {
        "id": "20006",
        "name": "x&tr=http://evil.example/\u2028",
        "info_hash": "A" * 40,
    }
    plan = adapter_for(FixtureFetcher(body=json.dumps(entry).encode())).resolve("20006", deadline())
    assert "evil.example" not in [v for k, v in parse_qsl(plan.url.partition("?")[2]) if k == "tr"]
    assert not any(ch.isspace() for ch in plan.url)
    assert infohash_from_magnet(plan.url) == "a" * 40


@pytest.mark.parametrize("item_id", ["0", "abc", "1/2", "../1", "", "1" * 13])
def test_a_wrong_item_id_is_refused_before_any_request(item_id):
    fetcher = FixtureFetcher("resolve_5316077.json")
    with pytest.raises(InvalidItemId):
        adapter_for(fetcher).resolve(item_id, deadline())
    assert fetcher.calls == []


@pytest.mark.parametrize(
    "answer",
    [
        {"id": 10002, "name": "another torrent", "info_hash": "B" * 40},  # not the asked id
        {"id": 10001, "name": "no hash", "info_hash": "0" * 40},
        {"id": 10001, "name": "bad hash", "info_hash": "xyz"},
        [],
    ],
)
def test_an_unusable_resolve_answer_is_a_source_warning(answer):
    fetcher = FixtureFetcher(body=json.dumps(answer).encode())
    with pytest.raises(SourceError):
        adapter_for(fetcher).resolve("10001", deadline())
