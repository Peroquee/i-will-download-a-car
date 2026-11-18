"""The LibriVox adapter (#98): the recorded answers, the download plan and every refusal.

The fixtures under tests/fixtures/search/librivox/ were recorded once with
scripts/dev/record_search_librivox.py (the hostile one is hand-written by that script). These
tests never use the network: a fake fetcher returns the files verbatim or hostile bytes.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from ytp.metadata import sanitize_name
from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext, find
from ytp.search.adapters import librivox as lv
from ytp.search.base import InvalidItemId, SourceError

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "search" / "librivox"
SEARCH_FIXTURE = FIXTURES / "search.json"
TORRENT_FIXTURE = FIXTURES / "resolve_314.json"
HOSTILE_FIXTURE = FIXTURES / "hostile.json"

TORRENT_ID = "314"
TORRENT_IA_ID = "adventures_holmes"

pytestmark = pytest.mark.security


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


class FixtureFetcher:
    """The SafeFetcher stand-in: it hands back one recorded answer and remembers the call."""

    def __init__(
        self,
        fixture: Path | None = None,
        *,
        body: bytes | None = None,
        error: FetchError | None = None,
    ):
        if body is None:
            body = fixture.read_bytes() if fixture is not None else b""
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


def adapter_for(fetcher: FixtureFetcher) -> lv.LibriVoxAdapter:
    return lv.LibriVoxAdapter(AdapterContext(settings=None, fetcher=fetcher))


def payload() -> dict:
    return json.loads(SEARCH_FIXTURE.read_text(encoding="utf-8"))


# --- the spec (the reviewer's paperwork) -------------------------------------------------------


def test_the_spec_states_the_source_and_the_rules():
    spec = lv.SPEC
    assert spec.name == "librivox"
    assert spec.label == "LibriVox"
    assert spec.homepage == "https://librivox.org"
    assert spec.api_docs == "https://librivox.org/api/info"
    assert spec.terms_url == "https://librivox.org/pages/public-domain/"
    assert "public domain" in spec.legal_basis.lower()
    assert spec.kinds == ("torrent", "direct")
    assert spec.default_target == "audiobooks"
    assert spec.allowed_hosts == ("librivox.org", "archive.org")


def test_a_search_without_matches_is_an_empty_result_not_a_warning():
    fetcher = FixtureFetcher(error=FetchError("not_found", "not found (HTTP 404)"))
    assert adapter_for(fetcher).search("no such book", 25, deadline()) == []
    assert fetcher.calls[0][1]["require_https"] is True


def test_an_unknown_id_answers_with_the_readable_search_again_message():
    fetcher = FixtureFetcher(error=FetchError("not_found", "not found (HTTP 404)"))
    with pytest.raises(SourceError, match="does not know this recording"):
        adapter_for(fetcher).resolve("314", deadline())


def test_the_rate_limit_is_at_most_one_request_per_second():
    assert lv.SPEC.rate_limit_per_second == 1.0
    assert lv.SPEC.burst == 1


def test_the_user_agent_is_honest_and_names_a_contact():
    agent = lv.SPEC.user_agent
    assert "youtube-premium" in agent
    assert "0.1.0" in agent  # the tool and its version
    assert "https://github.com/Peroquee/i-will-download-a-car" in agent


def test_the_allowed_hosts_cover_the_source_and_its_subdomains_only():
    assert lv.SPEC.allows_host("librivox.org")
    assert lv.SPEC.allows_host("www.librivox.org")
    assert lv.SPEC.allows_host("archive.org")
    assert lv.SPEC.allows_host("www.archive.org")
    assert lv.SPEC.allows_host("ia800504.us.archive.org")
    assert not lv.SPEC.allows_host("archive.org.evil.example")
    assert not lv.SPEC.allows_host("notlibrivox.org")
    assert not lv.SPEC.allows_host("evil.example")


def test_the_source_is_registered_and_the_factory_builds_the_adapter():
    entry = find("librivox")
    assert entry is not None
    assert entry.spec is lv.SPEC
    names = tuple(e.spec.name for e in REGISTRY)
    assert "librivox" in names
    assert names.index("librivox") == names.index("youtube") + 1, "appended after YouTube"
    built = entry.factory(AdapterContext(settings=None, fetcher=FixtureFetcher(SEARCH_FIXTURE)))
    assert isinstance(built, lv.LibriVoxAdapter)


# --- search: the recorded answer --------------------------------------------------------------


EXPECTED = [
    {
        "source": "librivox",
        "item_id": "314",
        "title": "Adventures of Sherlock Holmes",
        "page_url": "https://librivox.org/the-adventures-of-sherlock-holmes/",
        "size_bytes": None,
        "duration_s": 37079,
        "kind": "torrent",
        "suggested_target": "audiobooks",
        "suggested_metadata": {
            "author": "Sir Arthur Conan Doyle",
            "title": "Adventures of Sherlock Holmes",
        },
    },
    {
        "source": "librivox",
        "item_id": "22681",
        "title": "Adventures of Sherlock Holmes",
        # This catalogue entry has no page or Archive address in the API answer.
        "page_url": "",
        "size_bytes": None,
        "duration_s": None,
        "kind": "torrent",
        "suggested_target": "audiobooks",
        "suggested_metadata": {
            "author": "Sir Arthur Conan Doyle",
            "title": "Adventures of Sherlock Holmes",
        },
    },
]


def test_the_recorded_search_gives_exactly_the_expected_results():
    results = adapter_for(FixtureFetcher(SEARCH_FIXTURE)).search(
        "Adventures of Sherlock Holmes", 25, deadline()
    )
    # A hit's picture and description (#135): test_search_thumb_extraction.py.
    plain = [
        {
            key: value
            for key, value in result.as_dict().items()
            if key not in ("thumb", "description")
        }
        for result in results
    ]
    assert plain == EXPECTED


def test_the_search_uses_the_documented_api_parameters():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    adapter_for(fetcher).search("Adventures of Sherlock Holmes", 25, deadline())
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == lv.API_URL
    query = parse_qs(parts.query)
    assert query["title"] == ["Adventures of Sherlock Holmes"]
    assert query["format"] == ["json"]
    assert query["extended"] == ["1"]
    assert query["limit"] == ["25"]
    assert kwargs["kind"] == "json"
    assert kwargs["user_agent"] == lv.SPEC.user_agent
    assert kwargs["deadline_seconds"] > 0


def test_the_request_limit_is_capped_at_fifty_and_zero_asks_nobody():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    adapter_for(fetcher).search("Adventures of Sherlock Holmes", 99, deadline())
    ((url, _),) = fetcher.calls
    assert parse_qs(urlsplit(url).query)["limit"] == ["50"]

    never = FixtureFetcher(SEARCH_FIXTURE)
    assert adapter_for(never).search("Adventures of Sherlock Holmes", 0, deadline()) == []
    assert adapter_for(never).search("Adventures of Sherlock Holmes", -3, deadline()) == []
    assert never.calls == []


def test_every_hit_is_an_audiobook():
    results = adapter_for(FixtureFetcher(SEARCH_FIXTURE)).search("Adventures", 25, deadline())
    assert results
    for result in results:
        assert result.kind == "torrent"
        assert result.suggested_target == "audiobooks"
        assert set(result.suggested_metadata) == {"author", "title"}
        assert result.suggested_metadata["author"] == "Sir Arthur Conan Doyle"


def test_the_metadata_prefill_is_sanitized():
    result = lv._result(
        {
            "id": "42",
            "title": "A Title / With Slashes",
            "authors": [{"first_name": "Jane", "last_name": "Doe/Smith"}],
        }
    )
    assert result is not None
    assert result.title == "A Title / With Slashes"  # the display title stays as sent
    assert result.suggested_metadata == {
        "author": sanitize_name("Jane Doe/Smith", "LibriVox"),
        "title": sanitize_name("A Title / With Slashes", "42"),
    }
    assert "/" not in result.suggested_metadata["author"]
    assert "/" not in result.suggested_metadata["title"]


def test_markup_in_a_title_is_kept_as_text_and_a_foreign_page_is_dropped():
    result = lv._result(
        {
            "id": "7",
            "title": '<script>alert("x")</script>',
            "url_librivox": "https://evil.example/book",
        }
    )
    assert result is not None
    assert result.title == '<script>alert("x")</script>'
    assert result.page_url == ""


# --- hostile input -----------------------------------------------------------------------------


def test_the_hostile_fixture_gives_only_the_usable_hits_and_no_exception():
    results = adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).search("anything", 25, deadline())
    assert [result.item_id for result in results] == [
        "990001",
        "990003",
        "990004",
        "990005",
        "990006",
        "990007",
        "990008",
        "990009",
    ]
    by_id = {result.item_id: result for result in results}
    # Markup stays text; the foreign catalogue address is not linked.
    assert by_id["990001"].title == '<script>alert("x")</script> Böses Buch & <b>mehr</b>'
    assert by_id["990001"].page_url == ""
    # An absurd duration is dropped rather than shown as a number.
    assert by_id["990001"].duration_s is None
    assert by_id["990003"].duration_s is None
    assert by_id["990004"].duration_s == 3600


@pytest.mark.security
def test_a_non_utf8_answer_is_a_usable_source_error_not_a_crash():
    fetcher = FixtureFetcher(body=b'{"books": [{"id": "1", "title": "\xff\xfe"}]}')
    with pytest.raises(SourceError) as error:
        adapter_for(fetcher).search("x", 25, deadline())
    assert "not UTF-8" in str(error.value)


@pytest.mark.parametrize(
    "answer",
    [
        [],
        "x",
        {"books": "not a list"},
        {"books": None},
        {"error": "Audiobooks could not be found"},
    ],
)
def test_a_malformed_search_answer_is_a_readable_source_error(answer):
    with pytest.raises(SourceError, match="does not understand"):
        lv.parse_search(answer, 25)


def test_junk_entries_are_skipped_without_an_exception():
    answer = {
        "books": [
            None,
            1,
            "x",
            {"id": "12"},
            {"id": "12", "title": ""},
            {"id": "../../etc/passwd", "title": "bad id"},
            {"id": "12", "title": "T" * 600},
            {"id": "12", "title": "ok"},
        ]
    }
    (result,) = lv.parse_search(answer, 25)
    assert result.item_id == "12"


@pytest.mark.parametrize("absurd", [float("inf"), float("-inf"), float("nan"), 10**20, "9" * 30])
def test_absurd_durations_never_raise(absurd):
    result = lv._result({"id": "1", "title": "t", "totaltimesecs": absurd})
    assert result is not None
    assert result.duration_s is None


# --- resolve -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "..",
        "3.14",
        "abc",
        "a/b",
        "../etc/passwd",
        "314 ",
        "x" * 21,
        "1" * 21,
        None,
        42,
    ],
)
def test_an_invalid_id_is_refused_before_any_request(bad_id):
    fetcher = FixtureFetcher(TORRENT_FIXTURE)
    with pytest.raises(InvalidItemId):
        adapter_for(fetcher).resolve(bad_id, deadline())
    assert fetcher.calls == []


def test_a_book_resolves_to_its_archive_torrent():
    fetcher = FixtureFetcher(TORRENT_FIXTURE)
    plan = adapter_for(fetcher).resolve(TORRENT_ID, deadline())
    assert plan.kind == "torrent"
    assert plan.url == (
        f"https://archive.org/download/{TORRENT_IA_ID}/{TORRENT_IA_ID}_archive.torrent"
    )
    assert plan.title == "Adventures of Sherlock Holmes"
    assert plan.extension_hint == ""
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert parse_qs(parts.query)["id"] == [TORRENT_ID]
    assert kwargs["user_agent"] == lv.SPEC.user_agent


def test_an_unknown_but_well_formed_id_is_a_readable_error():
    with pytest.raises(SourceError, match="does not know"):
        adapter_for(FixtureFetcher(TORRENT_FIXTURE)).resolve("999", deadline())


def test_the_plans_pass_the_download_endpoints_own_gate():
    """The server checks every plan against the spec again (#90); both kinds must pass."""
    from ytp.search_download import check_plan

    torrent = adapter_for(FixtureFetcher(TORRENT_FIXTURE)).resolve(TORRENT_ID, deadline())
    check_plan(lv.SPEC, torrent)
    direct = adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990004", deadline())
    check_plan(lv.SPEC, direct)


def test_a_book_with_a_single_file_and_no_archive_identifier_falls_back_to_direct():
    plan = adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990004", deadline())
    assert plan.kind == "direct"
    assert plan.url == "https://www.archive.org/download/one_chapter/one_chapter.mp3"
    assert plan.extension_hint == "mp3"
    assert plan.title == "Ein einziges Kapitel"


def test_an_archive_identifier_may_also_come_from_the_zip_address():
    plan = adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990007", deadline())
    assert plan.kind == "torrent"
    assert plan.url == ("https://archive.org/download/zip_only_book/zip_only_book_archive.torrent")


def test_a_book_without_an_archive_identifier_and_with_several_files_is_refused():
    with pytest.raises(SourceError, match="no Archive BitTorrent and no single audio file"):
        adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990006", deadline())


def test_a_foreign_direct_host_is_refused_with_its_name_and_logged_without_the_address(caplog):
    fetcher = FixtureFetcher(HOSTILE_FIXTURE)
    with caplog.at_level(logging.WARNING), pytest.raises(SourceError) as error:
        adapter_for(fetcher).resolve("990005", deadline())
    assert "evil.example" in str(error.value)
    refused = [r for r in caplog.records if r.getMessage() == "librivox download host refused"]
    assert len(refused) == 1
    assert refused[0].source == "librivox"
    assert refused[0].host == "evil.example"
    assert "one.mp3" not in repr(refused[0].__dict__)


def test_a_non_https_direct_address_is_refused():
    with pytest.raises(SourceError, match="not https"):
        adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990009", deadline())


def test_a_foreign_archive_address_never_becomes_a_torrent():
    # `url_iarchive` points at evil.example; it is ignored, and there is no fallback file.
    with pytest.raises(SourceError, match="no Archive BitTorrent"):
        adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("990001", deadline())


@pytest.mark.parametrize(
    "url",
    [
        "http://archive.org/download/x/x_archive.torrent",
        "https://evil.example/download/x/x_archive.torrent",
        "https://archive.org.evil.example/download/x/x_archive.torrent",
        "https://user:pw@archive.org/download/x/x_archive.torrent",
        "file:///etc/passwd",
    ],
)
def test_the_adapter_itself_refuses_a_plan_url_outside_its_hosts(url):
    with pytest.raises(SourceError):
        lv._checked_url(url)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://www.archive.org/details/foo_bar", "foo_bar"),
        ("http://archive.org/download/foo", "foo"),
        ("https://archive.org/compress/foo/formats=64KBPS MP3", "foo"),
        ("https://evil.example/details/foo", ""),
        ("https://notarchive.org/details/foo", ""),
        ("https://librivox.org/details/foo", ""),
        ("https://archive.org/details/../../etc/passwd", ""),
        ("https://archive.org/details/", ""),
        ("not an address", ""),
        (None, ""),
        (42, ""),
    ],
)
def test_the_archive_identifier_is_only_taken_from_a_safe_archive_address(value, expected):
    assert lv._archive_identifier(value) == expected


def test_a_resolve_answer_without_a_books_list_is_a_source_error():
    with pytest.raises(SourceError, match="does not understand"):
        adapter_for(FixtureFetcher(body=b'{"books": "no"}')).resolve(TORRENT_ID, deadline())


# --- paging (#102) ---------------------------------------------------------------------------


def test_the_url_carries_limit_and_offset():
    query = parse_qs(urlsplit(lv.search_url("^the", 50, 100)).query)
    assert (query["limit"], query["offset"]) == (["50"], ["100"])
    assert parse_qs(urlsplit(lv.search_url("^the", 500)).query)["limit"] == ["50"]
    assert parse_qs(urlsplit(lv.search_url("^the", 5)).query)["offset"] == ["0"]


def test_the_recorded_second_page_is_asked_with_its_offset_and_says_more_may_follow():
    fetcher = FixtureFetcher(FIXTURES / "search_page2.json")
    results = adapter_for(fetcher).search("^the", 5, deadline(), offset=5)
    query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert (query["limit"], query["offset"]) == (["5"], ["5"])
    assert len(results) == 5
    assert results.more is True, "the API has no total: a full page may have a next one"


def test_a_short_page_is_the_last_one():
    book = json.loads((FIXTURES / "search_page2.json").read_text(encoding="utf-8"))
    book["books"] = book["books"][:2]
    results = adapter_for(FixtureFetcher(body=json.dumps(book).encode())).search(
        "^the", 5, deadline(), offset=5
    )
    assert len(results) == 2
    assert results.more is False


def test_past_the_end_the_api_says_not_found_and_that_is_an_empty_last_page():
    fetcher = FixtureFetcher(error=FetchError("not_found", "not found (HTTP 404)"))
    results = adapter_for(fetcher).search("^the", 50, deadline(), offset=500)
    assert (results, results.more) == ([], False)


# --- the total of the whole query (#104) -------------------------------------------------------


def test_the_api_has_no_total_so_there_is_none():
    results = adapter_for(FixtureFetcher(FIXTURES / "search_page2.json")).search(
        "^the", 5, deadline(), offset=5
    )
    assert results.total is None
