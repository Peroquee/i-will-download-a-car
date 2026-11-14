"""The Internet Archive search adapter (issue #92): contract, hostile input and paperwork.

The fixtures under tests/fixtures/search/internet_archive/ are real answers, recorded once with
scripts/dev/record_search_fixtures.py. These tests never use the network: a fake fetcher returns
the files verbatim (or hostile bytes).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from ytp.metadata import sanitize_name
from ytp.safefetch import Fetched
from ytp.search import REGISTRY, AdapterContext, find
from ytp.search.adapters import internet_archive as ia
from ytp.search.base import InvalidItemId, SearchResult, SourceError

FIXTURES = (
    Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "search" / "internet_archive"
)
SEARCH_FIXTURE = FIXTURES / "search.json"
TORRENT_FIXTURE = FIXTURES / "resolve_BigBuckBunny_124.json"
DIRECT_FIXTURE = FIXTURES / "resolve_336d9cb9d3b5211ca65b6007cd1b4e1f.mp4.json"
HOSTILE_FIXTURE = FIXTURES / "hostile.json"

TORRENT_ID = "BigBuckBunny_124"
DIRECT_ID = "336d9cb9d3b5211ca65b6007cd1b4e1f.mp4"
UNKNOWN = "Lizenz unbekannt"


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


class FixtureFetcher:
    """The SafeFetcher stand-in: it hands back one recorded answer and remembers the call."""

    def __init__(self, fixture: Path | str | None = None, body: bytes | None = None):
        if body is None:
            assert isinstance(fixture, Path)
            body = fixture.read_bytes()
        self.body = body
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        return Fetched(url, "application/json", self.body, len(self.body))


def adapter_for(fetcher: FixtureFetcher) -> ia.InternetArchiveAdapter:
    return ia.InternetArchiveAdapter(AdapterContext(settings=None, fetcher=fetcher))


def payload() -> dict:
    return json.loads(SEARCH_FIXTURE.read_text(encoding="utf-8"))


# --- the spec (the reviewer's paperwork) -------------------------------------------------------


def test_the_spec_states_the_source_and_the_rules():
    spec = ia.SPEC
    assert spec.name == "internet_archive"
    assert spec.label == "Internet Archive"
    assert spec.homepage == "https://archive.org"
    assert spec.api_docs == "https://archive.org/developers/"
    assert spec.terms_url == "https://archive.org/about/terms.php"
    assert "licen" in spec.legal_basis.lower()  # the uploader's licence is the legal basis
    assert spec.kinds == ("torrent", "direct")
    assert spec.default_target == "movies"
    assert spec.allowed_hosts == ("archive.org",)


def test_the_rate_limit_is_at_most_one_request_per_second():
    # The search service's token bucket uses these values; burst 1 means no two at once.
    assert ia.SPEC.rate_limit_per_second == 1.0
    assert ia.SPEC.burst == 1


def test_the_user_agent_is_honest_and_names_a_contact():
    agent = ia.SPEC.user_agent
    assert "youtube-premium" in agent
    assert "0.1.0" in agent  # the tool and its version
    assert "https://" in agent  # a way to reach the owner


def test_the_allowed_host_covers_archive_org_and_its_subdomains_only():
    assert ia.SPEC.allows_host("archive.org")
    assert ia.SPEC.allows_host("dn721601.ca.archive.org")
    assert ia.SPEC.allows_host("ia800504.us.archive.org")
    assert not ia.SPEC.allows_host("archive.org.evil.example")
    assert not ia.SPEC.allows_host("notarchive.org")


def test_the_source_is_registered_and_the_factory_builds_the_adapter():
    entry = find("internet_archive")
    assert entry is not None
    assert entry.spec is ia.SPEC
    assert "internet_archive" in tuple(e.spec.name for e in REGISTRY)
    built = entry.factory(AdapterContext(settings=None, fetcher=FixtureFetcher(SEARCH_FIXTURE)))
    assert isinstance(built, ia.InternetArchiveAdapter)


# --- search: the recorded answer --------------------------------------------------------------


# (identifier, title, size_bytes, licence, kind, suggested_target, author, year) — exactly what
# the recorded docs say, including "Lizenz unbekannt" where the uploader stated no CC/PD licence.
EXPECTED = [
    (
        "big_buck_bunny_720p_1mb-1754806537059",
        "Generic image",
        2194559,
        UNKNOWN,
        "torrent",
        "movies",
        "Generic creator",
        None,
    ),
    (
        "VOA_Africa_20190409_050000",
        "VOA [Voice of America] Africa : April 09, 2019 01:00AM-02:00AM EDT",
        29814013,
        UNKNOWN,
        "direct",
        "music",
        None,
        2019,
    ),
    (
        "VOA_Africa_20170906_060000",
        "VOA [Voice of America] Africa : September 06, 2017 02:00AM-03:00AM EDT",
        90379318,
        UNKNOWN,
        "direct",
        "music",
        None,
        2017,
    ),
    (
        "clideo_editor_2457765e194645ccbcff918f4f661857",
        'Michael Jackson "Beat It" (Pbs9944Loud & Friends Version)',
        14695008,
        UNKNOWN,
        "torrent",
        "movies",
        "Dream Island Records",
        1987,
    ),
    ("cftp-2023", "Crap From The Past - 2023", 129426, UNKNOWN, "direct", "music", None, 2023),
    (
        "big-buck-bunny-2008-4k-60fps",
        "Big Buck Bunny (2008) – 4K UHD 60 FPS",  # noqa: RUF001 - the recorded title contains an en dash
        1319420348,
        UNKNOWN,
        "torrent",
        "movies",
        "Blender Foundation",
        2013,
    ),
    (
        "watchonline43-bunny-preparation-test-excerpt-69258a6b7709",
        "Big Buck Bunny — preparation test excerpt",
        14246749,
        "https://creativecommons.org/licenses/by/3.0/",
        "torrent",
        "movies",
        None,
        None,
    ),
    ("stream-archiver-test", "Big Buck Bunny", 15794118, UNKNOWN, "torrent", "movies", None, None),
    (
        "rabbits-ducks-no-turkeys",
        "Rabbits, Ducks & No Turkeys (MeTV Toons 27-28.11.2025)",
        17933021285,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "the-best-medicine-video-archive",
        "The Best Medicine Video Archive",
        2682185789,
        UNKNOWN,
        "torrent",
        "movies",
        "The Best Medicine",
        2021,
    ),
    (
        "dreaming-the-reality-1991-moon-lee-yukari-oshima-final-uncut-dub-and-sub",
        "Dreaming The Reality (1991) Moon Lee & Yukari Oshima FINAL UNCUT Dubbed and Subtitled",
        3124188916,
        "https://creativecommons.org/publicdomain/mark/1.0/",
        "torrent",
        "movies",
        "KonCategory3",
        2025,
    ),
    (
        "funny_or_die_video_c40170a615",
        "Funny or Die Video c40170a615: Big Buck Bunny",
        145511112,
        UNKNOWN,
        "torrent",
        "movies",
        "Funny or Die",
        2008,
    ),
    (
        "big_buck_bunny_1080p_stereo",
        "big_buck_bunny_1080p_stereo",
        647208792,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "big-buck-bunny-trailer",
        "Big Buck Bunny Trailer",
        5271133,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "big-buck-bunny_202511",
        "Big Buck Bunny",
        159294345,
        UNKNOWN,
        "torrent",
        "movies",
        "Internet Archive Movies & Tv Shows",
        2001,
    ),
    (
        "big_buck_bunny_720p_20mb_202211",
        "big_buck_bunny_720p_20mb",
        43431359,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "big_buck_bunny_colab_manual_upload_v4",
        "Big Buck Bunny (Direct Colab Upload)",
        62831443,
        UNKNOWN,
        "torrent",
        "movies",
        "Blender Foundation",
        None,
    ),
    (
        "bbb_sunflower_2160p_60fps_normal",
        "bbb_sunflower_2160p_60fps_normal",
        1320241965,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "trms-cctest-bbb-20261112-01",
        "TRMS Cablecast test upload - Big Buck Bunny (edited, delete me)",
        10242400,
        "http://creativecommons.org/licenses/by/3.0/",
        "torrent",
        "movies",
        "Blender Foundation",
        2026,
    ),
    (
        "big_buck_bunny_720p_1mb.mp4",
        "big_buck_bunny_720p_1mb.mp4",
        14457,
        UNKNOWN,
        "torrent",
        "movies",
        None,
        None,
    ),
    (
        "TheCompleteClefVerveCountBasie",
        "The Complete Clef/Verve Count Basie Fifties Studio Recordings",
        1308475833,
        UNKNOWN,
        "direct",
        "music",
        None,
        None,
    ),
    (
        "youtube-aqz-KE-bpKQ",
        "Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film",
        1634998015,
        "https://creativecommons.org/licenses/by/3.0/",
        "torrent",
        "movies",
        "Blender",
        2014,
    ),
    (
        "wvmxag2kpulrhvwg5lzphkvs8hkblngechguqpnj",
        "1266: How to Build Muscle With Isometric Holds, the Benefits of Blood Flow Restriction "
        "Training, the Type of Person Who Adjusts Quickly to At-home Workouts & More",
        94821642,
        UNKNOWN,
        "direct",
        "music",
        "Mind Pump: Raw Fitness Truth",
        2020,
    ),
    (
        "PA6817318",
        "The Creative Good: Animation",
        2014142481,
        "http://creativecommons.org/licenses/by-nc/3.0/",
        "torrent",
        "movies",
        "David Bruce",
        2015,
    ),
    (
        "talking-hendrix-show-334-our-2022-halloween-fright-fest-show-10-28-2022",
        "Talking Hendrix Show 334 Our 2022 Halloween Fright Fest Show 10 28 2022",
        153970621,
        UNKNOWN,
        "direct",
        "music",
        "Ed Wrobleski",
        2022,
    ),
]


def expected_result(entry: tuple) -> dict:
    identifier, title, size, licence, kind, target, author, year = entry
    # The display title may contain a slash; the metadata form gets a Name (the download
    # endpoint validates it), so the suggested prefill is sanitized.
    metadata = {"title": sanitize_name(title, identifier)}
    if author is not None:
        metadata["author"] = author
    if year is not None:
        metadata["year"] = year
    return {
        "source": "internet_archive",
        "item_id": identifier,
        "title": title,
        "page_url": f"https://archive.org/details/{identifier}",
        "size_bytes": size,
        "duration_s": None,
        "licence": licence,
        "kind": kind,
        "suggested_target": target,
        "suggested_metadata": metadata,
    }


def test_the_recorded_search_gives_exactly_the_expected_results():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    results = adapter_for(fetcher).search("Big Buck Bunny", 25, deadline())
    assert [result.as_dict() for result in results] == [expected_result(e) for e in EXPECTED]
    assert all(isinstance(result, SearchResult) for result in results)
    assert all(result.source == "internet_archive" for result in results)


def test_the_search_uses_the_documented_api_and_fields():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    adapter_for(fetcher).search("Big Buck Bunny", 25, deadline())
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert (
        f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://archive.org/advancedsearch.php"
    )
    query = parse_qs(parts.query)
    assert query["q"] == ["Big Buck Bunny AND mediatype:(movies OR audio)"]
    assert query["fl[]"] == list(ia.SEARCH_FIELDS)
    assert query["rows"] == ["25"]
    assert query["output"] == ["json"]
    assert kwargs["kind"] == "json"
    assert kwargs["user_agent"] == ia.SPEC.user_agent
    assert kwargs["deadline_seconds"] > 0


def test_the_limit_is_honoured():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    assert len(adapter_for(fetcher).search("Big Buck Bunny", 3, deadline())) == 3
    assert adapter_for(FixtureFetcher(SEARCH_FIXTURE)).search("x", 0, deadline()) == []


def test_an_entry_without_a_licence_says_so_and_a_cc_entry_shows_the_url():
    results = ia.parse_search(payload(), 25)
    by_id = {result.item_id: result for result in results}
    assert by_id["big_buck_bunny_720p_1mb-1754806537059"].licence == UNKNOWN
    assert by_id["stream-archiver-test"].licence == UNKNOWN
    assert (
        by_id["watchonline43-bunny-preparation-test-excerpt-69258a6b7709"].licence
        == "https://creativecommons.org/licenses/by/3.0/"
    )
    assert (
        by_id["dreaming-the-reality-1991-moon-lee-yukari-oshima-final-uncut-dub-and-sub"].licence
        == "https://creativecommons.org/publicdomain/mark/1.0/"
    )


def test_the_search_requests_the_rights_field_and_a_licence_url_must_be_a_licence_page():
    assert "rights" in ia.SEARCH_FIELDS
    assert ia._licence({"licenseurl": "https://creativecommons.org/about/"}) == UNKNOWN
    assert ia._licence({"licenseurl": "https://example.org/?q=public-domain"}) == UNKNOWN


def test_a_year_outside_the_metadata_range_is_not_suggested():
    for date in ("1500-01-01", "2099-01-01"):
        result = ia._result(
            {"identifier": "old", "title": "Old film", "mediatype": "movies", "date": date}
        )
        assert result is not None
        assert "year" not in result.suggested_metadata


def test_a_search_doc_with_a_dotdot_identifier_is_skipped():
    assert ia._result({"identifier": "..", "title": "T", "mediatype": "movies"}) is None


def test_a_licence_may_also_come_from_free_text_rights():
    doc = {
        "identifier": "rights_item",
        "title": "A public domain film",
        "mediatype": "movies",
        "rights": "Public Domain",
    }
    assert ia._licence(doc) == "Public Domain"
    assert ia._licence({**doc, "rights": "All rights reserved"}) == UNKNOWN
    assert ia._licence({**doc, "licenseurl": "https://example.org/some-licence"}) == UNKNOWN


def test_markup_in_a_title_is_kept_as_text_and_not_treated_as_a_host():
    doc = {
        "identifier": "markup_item",
        "title": '<script>alert("x")</script>',
        "mediatype": "movies",
        "item_size": 10,
    }
    (result,) = ia.parse_search({"response": {"docs": [doc]}}, 25)
    assert result.title == '<script>alert("x")</script>'
    assert result.page_url == "https://archive.org/details/markup_item"


# --- hostile input -----------------------------------------------------------------------------


@pytest.mark.security
def test_the_hostile_fixture_gives_no_hit_and_no_exception():
    fetcher = FixtureFetcher(HOSTILE_FIXTURE)
    assert adapter_for(fetcher).search("anything", 25, deadline()) == []
    # The answer was fetched exactly once; nothing in it reached a result.
    assert len(fetcher.calls) == 1


@pytest.mark.security
def test_a_non_utf8_answer_is_a_usable_source_error_not_a_crash():
    fetcher = FixtureFetcher(body=b'{"response": {"docs": [{"title": "\xff\xfe"}]}}')
    with pytest.raises(SourceError) as error:
        adapter_for(fetcher).search("x", 25, deadline())
    assert "not UTF-8" in str(error.value)


@pytest.mark.security
@pytest.mark.parametrize(
    "answer",
    [
        [],
        {"response": "not an object"},
        {"response": {"docs": "not a list"}},
        {"response": {"docs": [None, 1, "x", {"identifier": 42}]}},
    ],
)
def test_malformed_search_answers_are_skipped_without_an_exception(answer):
    assert ia.parse_search(answer, 25) == []


@pytest.mark.parametrize("absurd", [float("inf"), float("-inf"), float("nan")])
def test_absurd_numbers_never_raise(absurd):
    doc = {"identifier": "n", "title": "t", "mediatype": "movies", "item_size": absurd}
    (result,) = ia.parse_search({"response": {"docs": [doc]}}, 25)
    assert result.size_bytes is None


# --- resolve -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "..",
        "a/b",
        "../etc/passwd",
        "with space",
        "x" * 101,
        "evil.example/item",
        "bad\udcff",
        "big$buck",
        None,
        42,
    ],
)
def test_an_invalid_identifier_is_refused_before_any_request(bad_id):
    fetcher = FixtureFetcher(TORRENT_FIXTURE)
    with pytest.raises(InvalidItemId):
        adapter_for(fetcher).resolve(bad_id, deadline())
    assert fetcher.calls == []


def test_a_multi_file_item_resolves_to_its_archive_torrent():
    fetcher = FixtureFetcher(TORRENT_FIXTURE)
    plan = adapter_for(fetcher).resolve(TORRENT_ID, deadline())
    assert plan.kind == "torrent"
    assert (
        plan.url == "https://archive.org/download/BigBuckBunny_124/BigBuckBunny_124_archive.torrent"
    )
    assert plan.title == "Big Buck Bunny"
    assert plan.size_bytes == 441554361
    ((url, kwargs),) = fetcher.calls
    assert url == f"https://archive.org/metadata/{TORRENT_ID}"
    assert kwargs["user_agent"] == ia.SPEC.user_agent


def test_several_media_files_without_an_archive_torrent_are_refused():
    answer = {
        "metadata": {"title": "Two files, no archive torrent"},
        "files": [
            {"name": "one.mp4", "format": "h.264"},
            {"name": "two.mp4", "format": "h.264"},
        ],
    }
    with pytest.raises(SourceError, match="no Archive BitTorrent"):
        ia._plan(answer, "an-item")


def test_a_single_video_file_resolves_to_a_direct_download():
    # The item also has an <id>_archive.torrent entry; a single media file still means direct.
    fetcher = FixtureFetcher(DIRECT_FIXTURE)
    plan = adapter_for(fetcher).resolve(DIRECT_ID, deadline())
    assert plan.kind == "direct"
    assert plan.url == (
        "https://archive.org/download/"
        "336d9cb9d3b5211ca65b6007cd1b4e1f.mp4/"
        "336d9cb9d3b5211ca65b6007cd1b4e1f.mp4"
    )
    assert plan.size_bytes == 4309126
    assert plan.extension_hint == "mp4"
    assert plan.title == DIRECT_ID


def test_a_file_name_inside_a_subfolder_is_kept_and_encoded():
    answer = {
        "metadata": {"title": "A film"},
        "files": [
            {
                "name": "Content/My Film (1080p).mp4",
                "source": "original",
                "format": "MPEG4",
                "size": "42",
            }
        ],
    }
    plan = ia._plan(answer, "item1")
    assert plan.kind == "direct"
    assert plan.url == ("https://archive.org/download/item1/Content/My%20Film%20%281080p%29.mp4")
    assert plan.size_bytes == 42
    assert plan.extension_hint == "mp4"


@pytest.mark.security
@pytest.mark.parametrize(
    "files",
    [
        [],
        [{"name": "cover.jpg", "format": "JPEG", "size": "1"}],
        [{"name": "item_meta.xml", "format": "Metadata", "size": "1"}],
        [{"name": "../escape.mp4", "format": "MPEG4", "size": "1"}],
        [{"name": "/absolute.mp4", "format": "MPEG4", "size": "1"}],
        [{"name": "https://evil.example/x.mp4", "format": "MPEG4", "size": "1"}],
        [{"name": "a\\b.mp4", "format": "MPEG4", "size": "1"}],
        "not a list",
    ],
)
def test_metadata_without_a_usable_media_file_never_yields_a_plan(files):
    answer = {"metadata": {"title": "x"}, "files": files}
    with pytest.raises(SourceError):
        ia._plan(answer, "item1")


@pytest.mark.security
def test_the_metadata_identifier_cannot_redirect_the_download_host():
    answer = {
        "metadata": {"identifier": "evil.example/item", "title": "x"},
        "files": [{"name": "a.mp4", "format": "MPEG4", "size": "1"}],
    }
    plan = ia._plan(answer, "valid_id")
    assert plan.url == "https://archive.org/download/valid_id/a.mp4"


@pytest.mark.security
@pytest.mark.parametrize(
    "url",
    [
        "http://archive.org/download/x/x_archive.torrent",  # not https
        "https://evil.example/download/x/x_archive.torrent",  # foreign host
        "https://archive.org.evil.example/x",  # deceptively prefixed
        "file:///etc/passwd",
    ],
)
def test_the_adapter_itself_refuses_a_plan_url_outside_its_hosts(url):
    with pytest.raises(SourceError):
        ia._checked_url(url)


def test_a_resolve_answer_that_is_not_an_object_or_has_no_media_is_refused():
    for answer in ([], "x", {}, {"metadata": "no", "files": []}, {"files": [None, 1]}):
        with pytest.raises(SourceError):
            ia._plan(answer, "item1")


# --- paging (#102) ---------------------------------------------------------------------------


def test_the_page_is_the_apis_own_rows_and_page_numbers():
    parts = [parse_qs(urlsplit(ia.search_url("x", 50, page)).query) for page in (1, 2, 5)]
    assert [(p["rows"], p["page"]) for p in parts] == [
        (["50"], ["1"]),
        (["50"], ["2"]),
        (["50"], ["5"]),
    ]
    assert ia.SEARCH_ROWS == 50
    assert parse_qs(urlsplit(ia.search_url("x")).query)["page"] == ["1"]


def test_an_offset_becomes_the_page_of_that_many_rows():
    fetcher = FixtureFetcher(FIXTURES / "search_page2.json")
    adapter_for(fetcher).search("Big Buck Bunny", 50, deadline(), offset=50)
    query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert (query["rows"], query["page"]) == (["50"], ["2"])
    adapter_for(fetcher).search("Big Buck Bunny", 20, deadline(), offset=40)
    query = parse_qs(urlsplit(fetcher.calls[1][0]).query)
    assert (query["rows"], query["page"]) == (["20"], ["3"])


def test_the_recorded_second_page_has_fifty_hits_and_more_follow():
    results = adapter_for(FixtureFetcher(FIXTURES / "search_page2.json")).search(
        "Big Buck Bunny", 50, deadline(), offset=50
    )
    assert 1 <= len(results) <= 50
    assert len({result.item_id for result in results}) == len(results)
    assert results.more is True, "50 + 50 of 203 (numFound)"


def test_the_recorded_last_page_has_the_rest_and_nothing_follows():
    results = adapter_for(FixtureFetcher(FIXTURES / "search_last_page.json")).search(
        "Big Buck Bunny", 50, deadline(), offset=200
    )
    assert len(results) == 3
    assert results.more is False, "200 + 3 of 203"


def test_a_page_without_a_total_is_judged_by_its_size():
    body = json.dumps({"response": {"docs": []}}).encode()
    results = adapter_for(FixtureFetcher(body=body)).search("x", 50, deadline())
    assert (results, results.more) == ([], False)


def test_an_answer_of_another_shape_has_no_more_and_no_hits():
    results = adapter_for(FixtureFetcher(body=b"[]")).search("x", 50, deadline())
    assert (results, results.more) == ([], False)


# --- the total of the whole query (#104) -------------------------------------------------------


def test_the_total_is_the_numfound_of_the_answer():
    results = adapter_for(FixtureFetcher(FIXTURES / "search_page2.json")).search(
        "Big Buck Bunny", 50, deadline(), offset=50
    )
    assert results.total == 203
    last = adapter_for(FixtureFetcher(FIXTURES / "search_last_page.json")).search(
        "Big Buck Bunny", 50, deadline(), offset=200
    )
    assert last.total == 203


@pytest.mark.parametrize("found", [None, -1, True, "203", 2.5, [203]])
def test_a_missing_or_unusable_numfound_is_no_total(found):
    answer = json.loads((FIXTURES / "search_page2.json").read_text(encoding="utf-8"))
    if found is None:
        del answer["response"]["numFound"]
    else:
        answer["response"]["numFound"] = found
    results = adapter_for(FixtureFetcher(body=json.dumps(answer).encode())).search(
        "Big Buck Bunny", 50, deadline(), offset=50
    )
    assert results.total is None


def test_an_empty_page_asks_for_no_count_and_has_no_total():
    results = adapter_for(FixtureFetcher(body=b"[]")).search("x", 50, deadline())
    assert results.total is None
    assert adapter_for(FixtureFetcher(body=b"{}")).search("x", 0, deadline()).total is None
