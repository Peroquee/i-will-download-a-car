"""The Wikimedia Commons adapter (issue #99): contract, hostile input and paperwork.

The real answers under `tests/fixtures/search/wikimedia_commons/` were recorded once with
`scripts/dev/record_search_wikimedia_commons.py`. These tests never use the network: a fake
fetcher hands the files back verbatim (or hostile bytes).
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
from ytp.search.adapters import wikimedia_commons as wc
from ytp.search.base import InvalidItemId, InvalidQuery, SearchResult, SourceError

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "search" / "wikimedia_commons"
SEARCH_FIXTURE = FIXTURES / "search.json"
RESOLVE_FIXTURE = FIXTURES / "resolve_40108642.json"
HOSTILE_FIXTURE = FIXTURES / "hostile.json"
REAL_ID = "40108642"
UNKNOWN = "Lizenz unbekannt"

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
        error: Exception | None = None,
    ):
        if body is None:
            assert fixture is not None
            body = fixture.read_bytes()
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


def adapter_for(fetcher: FixtureFetcher) -> wc.WikimediaCommonsAdapter:
    return wc.WikimediaCommonsAdapter(AdapterContext(settings=None, fetcher=fetcher))


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --- the spec (the reviewer's paperwork) -------------------------------------------------------


def test_the_spec_states_the_source_and_the_rules():
    spec = wc.SPEC
    assert spec.name == "wikimedia_commons"
    assert spec.label == "Wikimedia Commons"
    assert spec.homepage == "https://commons.wikimedia.org"
    assert spec.api_docs == "https://www.mediawiki.org/wiki/API:Main_page"
    assert spec.terms_url == "https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use"
    assert "free" in spec.legal_basis.lower() or "frei" in spec.legal_basis.lower()
    assert "LicenseShortName" in spec.legal_basis
    assert spec.kinds == ("direct",)
    assert spec.default_target == "movies"
    assert spec.allowed_hosts == ("upload.wikimedia.org",)


def test_the_rate_limit_is_one_sequential_request_per_second():
    # The service's token bucket uses these values; burst 1 means no two requests at once.
    assert wc.SPEC.rate_limit_per_second == 1.0
    assert wc.SPEC.burst == 1


def test_the_user_agent_is_honest_and_names_the_project_and_a_contact():
    agent = wc.SPEC.user_agent
    assert agent.startswith("youtube-premium/")
    assert "/0.1.0 " in agent
    assert "https://github.com/Peroquee/i-will-download-a-car" in agent


def test_only_upload_wikimedia_org_may_serve_a_download():
    spec = wc.SPEC
    assert spec.allows_host("upload.wikimedia.org")
    # SourceSpec itself accepts subdomains; the adapter's own gate is stricter (see below).
    assert not spec.allows_host("commons.wikimedia.org")
    assert not spec.allows_host("upload.wikimedia.org.evil.example")
    assert not spec.allows_host("evil.example")


def test_the_source_is_registered_after_youtube():
    entry = find("wikimedia_commons")
    assert entry is not None
    assert entry.spec is wc.SPEC
    names = tuple(e.spec.name for e in REGISTRY)
    assert names.index("wikimedia_commons") == names.index("piratebay") - 1
    assert names.index("youtube") < names.index("wikimedia_commons")
    built = entry.factory(AdapterContext(settings=None, fetcher=FixtureFetcher(SEARCH_FIXTURE)))
    assert isinstance(built, wc.WikimediaCommonsAdapter)


# --- search ------------------------------------------------------------------------------------


def test_the_search_url_is_the_documented_api_call():
    assert wc.search_url("Big Buck Bunny") == (
        "https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6"
        "&gsrsearch=Big+Buck+Bunny+filetype%3Avideo%7Caudio&gsrlimit=50&gsroffset=0"
        "&gsrinfo=totalhits&prop=imageinfo&iiprop=url%7Csize%7Cmime%7Cextmetadata&format=json"
    )


def test_search_goes_through_the_safe_fetcher_and_encodes_the_query():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    adapter_for(fetcher).search("Big Buck Bunny", 25, deadline())
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == wc.API_URL
    query = parse_qs(parts.query)
    assert query["action"] == ["query"]
    assert query["generator"] == ["search"]
    assert query["gsrnamespace"] == ["6"]
    assert query["gsrsearch"] == ["Big Buck Bunny filetype:video|audio"]
    assert query["prop"] == ["imageinfo"]
    assert query["iiprop"] == ["url|size|mime|extmetadata"]
    assert query["format"] == ["json"]
    assert kwargs["kind"] == "json"
    assert kwargs["user_agent"] == wc.SPEC.user_agent
    assert kwargs["deadline_seconds"] > 0


def test_a_query_with_reserved_characters_is_url_encoded():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    adapter_for(fetcher).search("a&b c=d", 25, deadline())
    ((url, _),) = fetcher.calls
    assert parse_qs(urlsplit(url).query)["gsrsearch"] == ["a&b c=d filetype:video|audio"]


# (item_id, title, size, duration, licence, target) — the recorded answer in search order,
# including float durations rounded to whole seconds and Ogg containers classified by extension.
EXPECTED = [
    (
        "40108642",
        "File:Big Buck Bunny 4K.webm",
        2964839055,
        635,
        "CC BY 3.0",
        "movies",
    ),
    ("39831142", "File:Big Buck Bunny extract.ogv", 1854041, 33, "CC BY 3.0", "movies"),
    ("10083668", "File:Big buck bunny zoom in.ogv", 2692808, 21, "CC BY 3.0", "movies"),
    ("7898178", "File:Big Buck Bunny Trailer 1080p.ogv", 27873937, 33, "CC BY 3.0", "movies"),
    (
        "79643446",
        "File:Big Buck Bunny with VTT acid test.webm",
        56976536,
        635,
        "CC BY 3.0",
        "movies",
    ),
    ("4171566", "File:Big Buck Bunny Trailer 400p.ogv", 4360399, 33, "CC BY 3.0", "movies"),
    (
        "96783294",
        "File:Big Buck Bunny soundtrack.flac",
        257265396,
        634,
        "CC BY 3.0",
        "music",
    ),
    (
        "138133626",
        "File:Big Buck Bunny - closing credits.webm",
        23016129,
        144,
        "CC BY 3.0",
        "movies",
    ),
    ("18716085", "File:Big buck bunny montage.ogv", 2673496, 15, "CC BY 3.0", "movies"),
    ("18716055", "File:Big buck bunny lift.ogv", 789788, 2, "CC BY 3.0", "movies"),
]


def expected_result(entry: tuple) -> dict:
    item_id, title, size, duration, licence, target = entry
    return {
        "source": "wikimedia_commons",
        "item_id": item_id,
        "title": title,
        # The description page is on commons.wikimedia.org, which is not a download host and not
        # on the spec's list: the UI would not be allowed to link it, so it stays empty.
        "page_url": "",
        "size_bytes": size,
        "duration_s": duration,
        "licence": licence,
        "kind": "direct",
        "suggested_target": target,
        "suggested_metadata": {"title": sanitize_name(title, item_id)},
    }


def test_the_recorded_search_gives_exactly_the_expected_results():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    results = adapter_for(fetcher).search("Big Buck Bunny", 25, deadline())
    assert [result.as_dict() for result in results] == [expected_result(e) for e in EXPECTED]
    assert all(isinstance(result, SearchResult) for result in results)
    assert all(result.source == "wikimedia_commons" for result in results)


def test_the_limit_is_honoured_and_zero_does_not_ask_the_source():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    assert len(adapter_for(fetcher).search("Big Buck Bunny", 3, deadline())) == 3
    empty = FixtureFetcher(SEARCH_FIXTURE)
    assert adapter_for(empty).search("Big Buck Bunny", 0, deadline()) == []
    assert empty.calls == []


def test_an_invalid_query_is_refused_before_any_request():
    fetcher = FixtureFetcher(SEARCH_FIXTURE)
    with pytest.raises(InvalidQuery, match="at least"):
        adapter_for(fetcher).search("x", 25, deadline())
    assert fetcher.calls == []


@pytest.mark.parametrize(
    "answer",
    [
        [],
        "not an object",
        {"query": "not an object"},
        {"query": {"pages": "not a list"}},
        {"query": {"pages": [None, 1, "x", {"pageid": 1, "title": "File:x.webm"}]}},
    ],
)
def test_malformed_search_answers_are_skipped_without_an_exception(answer):
    assert wc.parse_search(answer, 25) == []


@pytest.mark.parametrize("absurd", [10**1000, float("inf"), float("nan"), "1e999", "-1e999"])
def test_absurd_durations_never_raise(absurd):
    assert wc._duration(absurd) is None


def test_a_page_without_a_pageid_uses_the_numeric_pages_key():
    page = {
        "title": "File:keyed.webm",
        "imageinfo": [
            {"url": "https://upload.wikimedia.org/x/keyed.webm", "mime": "video/webm", "size": 1}
        ],
    }
    (result,) = wc.parse_search({"query": {"pages": {"123": page}}}, 25)
    assert result.item_id == "123"


def test_an_absurd_search_index_never_raises():
    page = {
        "pageid": 1,
        "title": "File:x.webm",
        "index": 10**1000,
        "imageinfo": [
            {"url": "https://upload.wikimedia.org/x.webm", "mime": "video/webm", "size": 1}
        ],
    }
    assert len(wc.parse_search({"query": {"pages": {"1": page}}}, 25)) == 1


# --- the licence (HTML-ish untrusted metadata) -------------------------------------------------


def test_the_licence_is_reduced_to_plain_text():
    assert (
        wc._licence(
            {
                "extmetadata": {
                    "LicenseShortName": {
                        "value": (
                            '<a href="https://creativecommons.org/licenses/by-sa/4.0/">'
                            "CC&nbsp;BY-SA&nbsp;4.0</a>"
                        )
                    }
                }
            }
        )
        == "CC BY-SA 4.0"
    )


def test_an_entity_encoded_tag_is_removed_too():
    value = "&lt;b&gt;Public domain&lt;/b&gt;"
    assert wc._licence({"extmetadata": {"LicenseShortName": {"value": value}}}) == "Public domain"


@pytest.mark.parametrize(
    "imageinfo",
    [
        {},
        {"extmetadata": None},
        {"extmetadata": {"LicenseShortName": None}},
        {"extmetadata": {"LicenseShortName": {"value": ""}}},
        {"extmetadata": {"LicenseShortName": {"value": "<b></b>"}}},
        {"extmetadata": {"LicenseShortName": {"value": 42}}},
        {"extmetadata": {"LicenseShortName": {"value": "x" * 5000}}},
    ],
)
def test_a_missing_or_unusable_licence_says_so(imageinfo):
    assert wc._licence(imageinfo) == UNKNOWN


def test_every_recorded_hit_shows_its_licence():
    for result in wc.parse_search(fixture("search.json"), 25):
        assert result.licence == "CC BY 3.0"


# --- hostile input -----------------------------------------------------------------------------


def test_the_hostile_fixture_keeps_only_usable_hits():
    fetcher = FixtureFetcher(HOSTILE_FIXTURE)
    results = adapter_for(fetcher).search("anything", 25, deadline())
    assert [result.item_id for result in results] == [
        "900000001",
        "900000002",
        results[2].item_id,  # the page without a page id: a stable derived key
        "900000014",
    ]
    assert results[2].item_id.startswith("file-")
    assert wc.TITLE_KEY.fullmatch(results[2].item_id)
    # The answer was fetched exactly once; nothing else in it became a hit.
    assert len(fetcher.calls) == 1

    markup, no_licence, derived, absurd = results
    assert markup.title.startswith('File:<b onclick="alert(1)">Markup</b>')
    assert "<script>" in markup.title, "the display title is untouched; the page escapes it"
    assert markup.licence == "CC BY-SA 4.0"  # tags and entities stripped
    assert markup.page_url == ""  # commons.wikimedia.org is not on the allowed list
    assert markup.suggested_metadata == {"title": sanitize_name(markup.title, markup.item_id)}

    assert no_licence.licence == UNKNOWN
    assert no_licence.suggested_target == "music"  # an audio file
    assert no_licence.size_bytes == 42  # the API sent a string
    assert no_licence.duration_s == 95

    assert derived.title == "File:No page id.oga"
    assert derived.licence == "Public domain"
    assert derived.suggested_target == "music"

    assert absurd.size_bytes is None  # 10**30 is not a usable size
    assert absurd.duration_s is None


def test_the_hostile_fixture_skips_foreign_hosts_and_non_media():
    results = wc.parse_search(fixture("hostile.json"), 25)
    ids = {result.item_id for result in results}
    for skipped in (
        "900000003",  # foreign host
        "900000004",  # login in the address
        "900000005",  # not https
        "900000006",  # stream playlist
        "900000007",  # the description page as a download
        "900000008",  # no imageinfo
        "900000009",  # imageinfo is not a list
        "900000010",  # non-media mime
        "900000011",  # oversized title
        "900000012",  # lone surrogate (non-UTF-8 text)
    ):
        assert skipped not in ids


def test_a_non_utf8_answer_is_a_usable_source_error_not_a_crash():
    fetcher = FixtureFetcher(body=b'{\xff\xfe"query": {}}')
    with pytest.raises(SourceError) as error:
        adapter_for(fetcher).search("anything", 25, deadline())
    assert "not UTF-8" in str(error.value)


def test_a_fetch_error_keeps_its_readable_message():
    fetcher = FixtureFetcher(
        body=b"",
        error=FetchError("temporary", "commons.wikimedia.org answered HTTP 429; try later"),
    )
    with pytest.raises(SourceError, match="try later"):
        adapter_for(fetcher).search("anything", 25, deadline())


# --- only upload.wikimedia.org may become a download address ----------------------------------


@pytest.mark.parametrize(
    ("url", "needle"),
    [
        ("https://evil.example/wikipedia/file.webm", "evil.example"),
        ("https://upload.wikimedia.org.evil.example/x.webm", "upload.wikimedia.org.evil.example"),
        ("https://commons.wikimedia.org/wiki/File:X.webm", "commons.wikimedia.org"),
        ("https://user:secret@upload.wikimedia.org/x.webm", "login"),
        ("http://upload.wikimedia.org/x.webm", "not https"),
        ("https://upload.wikimedia.org/x/index.m3u8", "playlist"),
        ("https://upload.wikimedia.org/x/index.mpd", "playlist"),
        ("https://upload.wikimedia.org/x/page.html", "web page"),
        ("file:///etc/passwd", "not https"),
        ("", "not usable text"),
        (None, "not usable text"),
    ],
)
def test_the_adapter_refuses_every_download_address_but_upload_https(url, needle):
    with pytest.raises(SourceError, match=needle) as error:
        wc._checked_download_url(url)
    text = str(error.value)
    assert "secret" not in text
    assert "file.webm" not in text


def test_an_allowed_address_is_returned_normalised():
    url = "https://upload.wikimedia.org/wikipedia/commons/a/b/File.webm"
    assert wc._checked_download_url(url) == url


def test_a_foreign_host_is_refused_with_its_name_and_logged_without_the_url(caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(SourceError) as error:
        wc._checked_download_url("https://evil.example/wikipedia/private-file.webm")
    assert "evil.example" in str(error.value)
    assert any(getattr(record, "host", None) == "evil.example" for record in caplog.records)
    assert "private-file.webm" not in caplog.text
    assert "wikipedia/private" not in caplog.text


# --- resolve -----------------------------------------------------------------------------------


def test_resolving_a_page_looks_it_up_through_the_api():
    fetcher = FixtureFetcher(RESOLVE_FIXTURE)
    plan = adapter_for(fetcher).resolve(REAL_ID, deadline())
    raw = fixture("resolve_40108642.json")["query"]["pages"][REAL_ID]["imageinfo"][0]
    assert plan.kind == "direct"
    assert plan.url == raw["url"]
    assert plan.title == "File:Big Buck Bunny 4K.webm"
    assert plan.size_bytes == raw["size"]
    assert plan.extension_hint == "webm"
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == wc.API_URL
    query = parse_qs(parts.query)
    assert query["pageids"] == [REAL_ID]
    assert query["prop"] == ["imageinfo"]
    assert query["iiprop"] == ["url|size|mime|extmetadata"]
    assert kwargs["user_agent"] == wc.SPEC.user_agent


@pytest.mark.parametrize(
    ("item_id", "needle"),
    [
        ("900000003", "evil.example"),  # foreign host
        ("900000004", "login"),  # credentials
        ("900000005", "not https"),
        ("900000006", "playlist"),
        ("900000007", "commons.wikimedia.org"),  # the description page is not a file
        ("900000008", "no downloadable"),
        ("900000010", "not a video or audio file"),
    ],
)
def test_hostile_pages_are_refused_at_resolve_time(item_id, needle):
    adapter = adapter_for(FixtureFetcher(HOSTILE_FIXTURE))
    with pytest.raises(SourceError, match=needle) as error:
        adapter.resolve(item_id, deadline())
    assert "private" not in str(error.value)


def test_a_hit_without_a_page_id_is_resolved_by_its_remembered_title():
    fetcher = FixtureFetcher(HOSTILE_FIXTURE)
    adapter = adapter_for(fetcher)
    results = adapter.search("anything", 25, deadline())
    derived = next(result for result in results if result.item_id.startswith("file-"))
    fetcher.body = HOSTILE_FIXTURE.read_bytes()  # the same recorded answer answers the lookup
    plan = adapter.resolve(derived.item_id, deadline())
    assert plan.kind == "direct"
    assert plan.url == "https://upload.wikimedia.org/wikipedia/commons/x/no_page_id.oga"
    assert plan.title == "File:No page id.oga"
    assert plan.size_bytes == 99
    assert plan.extension_hint == "oga"
    lookup = parse_qs(urlsplit(fetcher.calls[-1][0]).query)
    assert lookup["titles"] == ["File:No page id.oga"]


def test_a_derived_id_that_was_not_seen_in_a_search_is_refused():
    with pytest.raises(SourceError, match="search again"):
        adapter_for(FixtureFetcher(HOSTILE_FIXTURE)).resolve("file-" + "0" * 32, deadline())


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "0",
        "..",
        "a/b",
        "../etc/passwd",
        "with space",
        "x" * 201,
        "https://evil.example/item",
        "file-abc",  # too short for the derived key
        "file-" + "g" * 32,  # not hex
        "bad\udcff",
        None,
        42,
    ],
)
def test_an_invalid_item_id_is_refused_before_any_request(bad_id):
    fetcher = FixtureFetcher(RESOLVE_FIXTURE)
    with pytest.raises(InvalidItemId):
        adapter_for(fetcher).resolve(bad_id, deadline())
    assert fetcher.calls == []


def test_the_recent_titles_are_bounded_and_expire():
    now = [0.0]
    recent = wc._RecentTitles(entries=2, seconds=10, clock=lambda: now[0])
    recent.put("file-00000000000000000000000000000001", "File:One.webm")
    recent.put("file-00000000000000000000000000000002", "File:Two.webm")
    recent.put("file-00000000000000000000000000000003", "File:Three.webm")
    assert len(recent) == 2
    assert recent.get("file-00000000000000000000000000000001") is None
    assert recent.get("file-00000000000000000000000000000003") == "File:Three.webm"
    now[0] = 10.0
    assert recent.get("file-00000000000000000000000000000002") is None
    assert recent.get("file-00000000000000000000000000000003") is None


# --- paging (#102) ---------------------------------------------------------------------------


def test_the_url_carries_gsrlimit_and_gsroffset_and_the_limit_is_capped_at_fifty():
    query = parse_qs(urlsplit(wc.search_url("x", 50, 100)).query)
    assert (query["gsrlimit"], query["gsroffset"]) == (["50"], ["100"])
    assert parse_qs(urlsplit(wc.search_url("x", 500)).query)["gsrlimit"] == ["50"]


def test_the_recorded_second_page_is_asked_with_its_offset_and_continues():
    fetcher = FixtureFetcher(FIXTURES / "search_page2.json")
    results = adapter_for(fetcher).search("Big Buck Bunny", 5, deadline(), offset=5)
    query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert (query["gsrlimit"], query["gsroffset"]) == (["5"], ["5"])
    assert len(results) == 5
    assert results.more is True, "the answer has a `continue` block with gsroffset"


def test_the_recorded_first_page_continues_and_one_without_the_block_is_the_last_page():
    first = adapter_for(FixtureFetcher(SEARCH_FIXTURE)).search("Big Buck Bunny", 10, deadline())
    assert first.more is True, "the recorded answer has `continue: {gsroffset: 10}`"
    answer = fixture("search.json")
    del answer["continue"]
    last = adapter_for(FixtureFetcher(body=json.dumps(answer).encode())).search(
        "Big Buck Bunny", 10, deadline()
    )
    assert len(last) == len(first)
    assert last.more is False


def test_a_continue_block_of_another_kind_is_no_next_page():
    answer = fixture("search_page2.json")
    answer["continue"] = {"gsrcontinue": "x", "continue": "-||"}
    results = adapter_for(FixtureFetcher(body=json.dumps(answer).encode())).search(
        "Big Buck Bunny", 5, deadline(), offset=5
    )
    assert results.more is False


# --- the total of the whole query (#104) -------------------------------------------------------


def test_the_search_asks_for_the_total_in_the_same_request():
    fetcher = FixtureFetcher(FIXTURES / "search_total.json")
    adapter_for(fetcher).search("Big Buck Bunny", 5, deadline())
    assert len(fetcher.calls) == 1, "the count must not cost a request of its own"
    assert parse_qs(urlsplit(fetcher.calls[0][0]).query)["gsrinfo"] == ["totalhits"]


def test_the_recorded_answer_gives_the_total_hits():
    results = adapter_for(FixtureFetcher(FIXTURES / "search_total.json")).search(
        "Big Buck Bunny", 5, deadline()
    )
    assert len(results) == 5
    assert results.total == 96
    assert results.more is True


def test_an_answer_without_searchinfo_has_no_total():
    results = adapter_for(FixtureFetcher(SEARCH_FIXTURE)).search("Big Buck Bunny", 10, deadline())
    assert len(results) > 0
    assert results.total is None


@pytest.mark.parametrize("value", [-1, True, "96", 9.5, None, [96]])
def test_an_unusable_totalhits_is_no_total(value):
    answer = fixture("search_total.json")
    answer["query"]["searchinfo"]["totalhits"] = value
    results = adapter_for(FixtureFetcher(body=json.dumps(answer).encode())).search(
        "Big Buck Bunny", 5, deadline()
    )
    assert results.total is None
