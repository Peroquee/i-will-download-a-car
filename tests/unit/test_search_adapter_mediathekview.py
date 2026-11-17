"""The MediathekView adapter (issue #93): the recorded answers, the download plan and every
refusal. No network: the fetcher is a fake and the fixtures are read from disk."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from ytp.metadata import sanitize_name
from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext, find
from ytp.search.adapters.mediathekview import (
    API_URL,
    SPEC,
    MediathekViewAdapter,
    _download_url,
    _Item,
    _number,
    _RecentItems,
    _year,
    episode_numbers,
)
from ytp.search.base import InvalidItemId, SourceError

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "search" / "mediathekview"
REAL_ID = "vhxKV1Hah6N/xRvltckOAMKZNcZFPx2lW6AOfJNDazw="
EXPECTED_HOSTS = {
    "daserste.de",
    "ard-mcdn.de",
    "br.de",
    "zdf.de",
    "nrodlzdf-a.akamaihd.net",
    "rbprogressivedl-a.akamaihd.net",
    "rodlzdf-a.akamaihd.net",
    "srstorage01-a.akamaihd.net",
    "wdrmedien-a.akamaihd.net",
}

pytestmark = pytest.mark.security


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


class FakeFetcher:
    """What `post_json` calls: records the request, returns the fixture (or raises)."""

    def __init__(
        self,
        answer: dict | None = None,
        *,
        body: bytes | None = None,
        error: Exception | None = None,
    ):
        self.answer = answer
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        body = self.body
        if body is None:
            body = json.dumps(self.answer, ensure_ascii=False).encode("utf-8")
        return Fetched(url, "application/json", body, len(body))


def adapter(fetcher: FakeFetcher | None = None) -> MediathekViewAdapter:
    return MediathekViewAdapter(AdapterContext(settings=None, fetcher=fetcher or FakeFetcher({})))


def searched(name: str, *, limit: int = 25) -> tuple[MediathekViewAdapter, FakeFetcher]:
    fetcher = FakeFetcher(fixture(name))
    instance = adapter(fetcher)
    instance.search("Bundestag", limit, deadline())
    return instance, fetcher


# --- the paperwork --------------------------------------------------------


def test_the_spec_is_the_reviewed_paperwork():
    assert SPEC.name == "mediathekview"
    assert SPEC.homepage == "https://mediathekviewweb.de"
    assert SPEC.api_docs.startswith("https://")
    assert SPEC.terms_url.startswith("https://")
    assert "§ 53 UrhG" in SPEC.legal_basis
    assert SPEC.rate_limit_per_second == 1.0
    assert SPEC.burst == 1  # one request at a time, one per second
    assert SPEC.kinds == ("direct",)
    assert SPEC.default_target == "movies"
    assert "youtube-premium" in SPEC.user_agent
    assert "github.com/Peroquee" in SPEC.user_agent


def test_the_allowed_hosts_are_the_reviewed_broadcasters_and_cdns():
    assert set(SPEC.allowed_hosts) == EXPECTED_HOSTS
    for host in SPEC.allowed_hosts:
        assert host == host.lower().strip(".")
        assert "/" not in host
        assert ":" not in host


def test_every_download_host_of_the_recorded_answer_is_on_the_allowed_list():
    for hit in fixture("search.json")["result"]["results"]:
        for field in ("url_video", "url_video_hd", "url_video_low"):
            url = hit.get(field) or ""
            if not url:
                continue
            parts = urlsplit(url)
            if parts.scheme == "https" and parts.hostname:
                assert SPEC.allows_host(parts.hostname), url


def test_the_registry_holds_the_adapter():
    entry = find("mediathekview")
    assert entry is not None
    assert entry.spec is SPEC
    assert entry in REGISTRY
    built = entry.factory(AdapterContext(settings=None, fetcher=FakeFetcher({})))
    assert isinstance(built, MediathekViewAdapter)
    assert built.spec is SPEC


# --- search ---------------------------------------------------------------


def test_search_posts_the_documented_json_as_text_plain():
    fetcher = FakeFetcher(fixture("search.json"))
    adapter(fetcher).search("Bundestag", 25, deadline())
    ((url, kwargs),) = fetcher.calls
    assert url == API_URL
    assert kwargs["method"] == "POST"
    assert kwargs["content_type"] == "text/plain"
    assert kwargs["user_agent"] == SPEC.user_agent
    assert kwargs["deadline_seconds"] > 0
    assert json.loads(kwargs["body"]) == {
        "queries": [{"fields": ["title", "topic"], "query": "Bundestag"}],
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": 0,
        "size": 25,
    }


def test_search_maps_the_recorded_hits():
    results = adapter(FakeFetcher(fixture("search.json"))).search("Bundestag", 25, deadline())
    assert len(results) == 25
    first = results[0]
    assert first.source == "mediathekview"
    assert first.item_id == REAL_ID
    assert first.title == "Bundestag beschließt große Geheimdienstreform"
    # zdfheute.de is a page-only host: it is not in allowed_hosts (the download gate), so the
    # hit carries no source link. The page still opens at the source.
    assert first.page_url == ""
    assert first.size_bytes == 30408704
    assert first.duration_s == 91
    assert first.kind == "direct"
    # topic "Politik" differs from the title: an episode of a series, no invented episode number.
    assert first.suggested_target == "series"
    assert dict(first.suggested_metadata) == {"title": "Politik", "year": 2026}


def test_the_limit_is_the_page_size_asked_for_and_never_more_than_fifty():
    fetcher = FakeFetcher(fixture("search.json"))
    results = adapter(fetcher).search("Bundestag", 3, deadline())
    assert len(results) == 3
    assert json.loads(fetcher.calls[0][1]["body"])["size"] == 3
    adapter(fetcher).search("Bundestag", 500, deadline())
    assert json.loads(fetcher.calls[1][1]["body"])["size"] == 50


def test_an_empty_answer_is_an_empty_result():
    fetcher = FakeFetcher({"result": {"results": []}, "err": None})
    assert adapter(fetcher).search("Bundestag", 25, deadline()) == []


def test_a_limit_of_zero_does_not_ask_the_source():
    fetcher = FakeFetcher({"result": {"results": []}, "err": None})
    assert adapter(fetcher).search("Bundestag", 0, deadline()) == []
    assert fetcher.calls == []


def test_missing_fields_and_markup_are_handled_without_crashing():
    instance, _ = searched("hostile.json")
    results = instance.search("Bundestag", 25, deadline())
    assert len(results) == 12  # the non-object and the two untitled entries are skipped

    markup = next(result for result in results if result.item_id == "hostileMarkupTitle001")
    assert markup.title.startswith("<b onclick=alert(1)>")
    assert markup.suggested_target == "movies"  # topic equals title here
    assert dict(markup.suggested_metadata) == {
        "title": sanitize_name(markup.title, "download"),
        "year": 2026,
    }
    assert "<script>" in markup.title, "the display title is untouched; the page escapes it"

    missing = next(
        result for result in results if result.title == "Ein Treffer ohne verwertbare Felder"
    )
    assert missing.size_bytes is None
    assert missing.duration_s is None
    assert missing.page_url == ""
    assert missing.item_id.startswith("mv-")

    page = next(result for result in results if result.title == "Unbekannte Webseite")
    assert page.page_url == ""  # a host outside the allowed list is not shown as a link


def test_a_hit_without_or_with_a_broken_id_gets_a_stable_derived_key():
    first, _ = searched("hostile.json")
    second, _ = searched("hostile.json")
    by_title = {result.title: result.item_id for result in first.search("xy", 25, deadline())}
    again = {result.title: result.item_id for result in second.search("xy", 25, deadline())}

    missing = by_title["Ein Treffer ohne verwertbare Felder"]
    assert missing.startswith("mv-")
    assert again["Ein Treffer ohne verwertbare Felder"] == missing

    broken = by_title["Unsaubere Kennung"]
    assert broken.startswith("mv-")
    assert "../../etc/passwd" not in broken
    assert again["Unsaubere Kennung"] == broken


@pytest.mark.parametrize(
    "body",
    [
        b"not json at all",
        b"{}",
        b'{"result": {"results": "no list"}}',
        b'{"result": [], "err": null}',
        b'"just a string"',
        b'{"err": "boom", "result": {"results": []}}',
    ],
)
def test_an_answer_of_another_shape_is_a_readable_source_error(body):
    with pytest.raises(SourceError) as error:
        adapter(FakeFetcher(body=body)).search("Bundestag", 25, deadline())
    assert "boom" not in str(error.value)  # untrusted error text is never echoed


def test_a_non_utf8_answer_is_a_source_error():
    with pytest.raises(SourceError, match="not UTF-8"):
        adapter(FakeFetcher(body=b"\xff\xfe{}")).search("Bundestag", 25, deadline())


def test_a_fetch_error_keeps_its_readable_message():
    fetcher = FakeFetcher(
        error=FetchError("temporary", "mediathekviewweb.de answered HTTP 429; try later")
    )
    with pytest.raises(SourceError, match="try later"):
        adapter(fetcher).search("Bundestag", 25, deadline())


# --- resolve --------------------------------------------------------------


def test_resolve_prefers_the_hd_address_and_needs_no_request():
    instance, fetcher = searched("search.json")
    calls = len(fetcher.calls)
    hit = fixture("search.json")["result"]["results"][0]
    plan = instance.resolve(REAL_ID, deadline())
    assert len(fetcher.calls) == calls  # no HTTP: the bounded cache answers
    assert plan.kind == "direct"
    assert plan.url == hit["url_video_hd"]
    assert plan.title == hit["title"]
    assert plan.size_bytes == hit["size"]
    assert plan.extension_hint == "mp4"


@pytest.mark.parametrize(
    ("item_id", "field"),
    [
        ("hostileNoHd000000001", "url_video"),
        ("hostileLowOnly000001", "url_video_low"),
        # A bad HD address must not hide the valid normal one.
        ("hostileUnknownHost0001", "url_video"),
        ("hostileStreamM3U80001", "url_video"),
        ("hostileHtmlPage00001", "url_video"),
        ("hostileHttpAddress01", "url_video"),
        ("hostileCredentials01", "url_video"),
    ],
)
def test_resolve_falls_back_when_the_hd_address_is_unusable(item_id, field):
    instance, _ = searched("hostile.json")
    hit = next(
        raw
        for raw in fixture("hostile.json")["result"]["results"]
        if isinstance(raw, dict) and raw.get("id") == item_id
    )
    assert instance.resolve(item_id, deadline()).url == hit[field]


def _item_with(url_hd: str, url: str = "", url_low: str = "") -> _Item:
    return _Item(
        item_id="synthetic",
        title="T",
        topic="",
        page_url="",
        url_hd=url_hd,
        url=url,
        url_low=url_low,
        size_bytes=None,
        duration_s=None,
        year=None,
    )


@pytest.mark.parametrize(
    ("item", "needle"),
    [
        (_item_with("https://nrodlzdf-a.akamaihd.net/x/index.m3u8"),
         "stream playlist"),
        (_item_with("https://nrodlzdf-a.akamaihd.net/x/index.html"), "web page"),
        (_item_with("http://nrodlzdf-a.akamaihd.net/x.mp4"), "not https"),
        (_item_with("https://user:secret@nrodlzdf-a.akamaihd.net/x.mp4"), "login"),
        (_item_with("https://evil.example/x.mp4"), "evil.example"),
    ],
)  # fmt: skip
def test_an_item_whose_only_address_is_dangerous_is_refused(item, needle):
    with pytest.raises(SourceError, match=needle) as error:
        _download_url(item)
    text = str(error.value)
    assert "m3u8" not in text
    assert "index.html" not in text
    assert "secret" not in text


def test_an_item_without_any_address_is_refused():
    with pytest.raises(SourceError, match="no downloadable address"):
        _download_url(_item_with(""))


def test_absurd_numbers_and_out_of_range_years_are_dropped_not_raised():
    assert _number("9" * 5000) is None
    assert _year(4102444800) is None  # 2100: outside the metadata form's range
    assert _year(-5364662400) is None  # 1800: before MIN_YEAR


def test_an_unknown_download_host_is_refused_with_the_reason_and_logged(caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(SourceError) as error:
        _download_url(_item_with("https://evil.example/video.mp4"))
    message = str(error.value)
    assert "evil.example" in message
    assert "extended" in message
    assert "merge request" in message
    assert "video.mp4" not in message  # the address itself is never echoed
    assert any(getattr(record, "host", None) == "evil.example" for record in caplog.records)
    assert "video.mp4" not in caplog.text


def test_a_missing_address_is_refused_after_the_hit_was_shown():
    instance, _ = searched("hostile.json")
    results = instance.search("xy", 25, deadline())
    missing = next(
        result for result in results if result.title == "Ein Treffer ohne verwertbare Felder"
    )
    with pytest.raises(SourceError, match="no downloadable address"):
        instance.resolve(missing.item_id, deadline())


@pytest.mark.parametrize(
    "url",
    [
        "https://rbprogressivedl-a.akamaihd.net/video.mp4",  # Radio Bremen (#132)
        "https://wdrmedien-a.akamaihd.net/medp/ondemand/x/1.mp4",  # WDR (real answer, #132)
    ],
)
def test_resolve_accepts_an_item_on_a_new_ard_akamai_host(url):
    """A resolve test, not only the gate: the hit reaches the download plan (#132)."""
    instance, _ = searched("search.json")
    item = _item_with(url)
    instance._recent.put(item)
    plan = instance.resolve(item.item_id, deadline())
    assert (plan.kind, plan.url, plan.extension_hint) == ("direct", url, "mp4")


def test_a_lookalike_akamai_host_is_still_refused():
    with pytest.raises(SourceError, match=r"evil-a\.akamaihd\.net"):
        _download_url(_item_with("https://evil-a.akamaihd.net/video.mp4"))
    # Exact names, not a wildcard: a superstring or a suffix attack does not match.
    assert not SPEC.allows_host("xrbprogressivedl-a.akamaihd.net")
    assert not SPEC.allows_host("rbprogressivedl-a.akamaihd.net.evil.example")


@pytest.mark.parametrize(
    "item_id",
    ["x", "not an id", "../../etc/passwd", "x" * 201, "id with spaces"],
)
def test_an_item_id_of_the_wrong_shape_is_refused(item_id):
    with pytest.raises(InvalidItemId):
        adapter().resolve(item_id, deadline())


def test_an_id_that_was_not_seen_in_a_search_is_refused():
    with pytest.raises(SourceError, match="search again"):
        adapter().resolve("AAAAAAAAAAAAAAAAAAAAAA==", deadline())


def test_the_recent_items_are_bounded_and_expire():
    now = [0.0]
    recent = _RecentItems(entries=2, seconds=10, clock=lambda: now[0])

    def item(name: str) -> _Item:
        return _Item(
            item_id=name,
            title="t",
            topic="",
            page_url="",
            url_hd="",
            url="",
            url_low="",
            size_bytes=None,
            duration_s=None,
            year=None,
        )

    recent.put(item("item0001"))
    recent.put(item("item0002"))
    recent.put(item("item0003"))
    assert len(recent) == 2
    assert recent.get("item0001") is None
    assert recent.get("item0003") is not None
    now[0] = 10.0  # the ten seconds are over
    assert recent.get("item0002") is None
    assert recent.get("item0003") is None


# --- episode numbers from the title (#101) --------------------------------


def test_the_real_titles_that_name_an_episode_prefill_season_and_episode():
    """Real hits recorded from the API (episodes.json): what the title says, nothing more."""
    results = adapter(FakeFetcher(fixture("episodes.json"))).search("Folge", 25, deadline())
    found = {
        result.title: (
            result.suggested_metadata.get("season"),
            result.suggested_metadata.get("episode"),
        )
        for result in results
    }
    assert found == {
        "Folge 5: Einer für alle, alle für einen (S01/E05)": (1, 5),
        # The running number (50) is not the episode: the tag says season 5, episode 2.
        "Folge 50: Wettersturz (S05/E02)": (5, 2),
        "Folge 6: Wurzeln, Wünsche & (kleine) Wunder": (1, 6),
        "Schweizer Liebesgeschichten aus aller Welt (Staffel 9, Folge 1)": (9, 1),
        "hallo hessen \u2013 Teil 2 vom 13.11.2026": (1, 2),
        "Franklin und die vier Jahreszeiten, Teil 2": (1, 2),
        "270 km durch Brandenburg: Radweg Kohle-Wind-Wasser - Teil 8": (1, 8),
        "Sanitätsnotruf: Ohnmacht oder Hirnschlag? (Staffel 2, Folge 2)": (2, 2),
        "Wenn ein Wunsch ein Leben verändern kann (Staffel 2026, Folge 4)": (2026, 4),
        "Nussbaumbandi \u2013 Früehligslieder (Staffel 1, Folge 2)": (1, 2),
        # "teilen" and "2026/27" are no episode number.
        "Barcelona und Arsenal teilen die Punkte - Champions League der Frauen 2026/27": (
            None,
            None,
        ),
    }  # fmt: skip


def test_no_recorded_title_without_a_number_gets_one_invented():
    results = adapter(FakeFetcher(fixture("search.json"))).search("Bundestag", 25, deadline())
    assert len(results) == 25
    for result in results:
        assert "episode" not in result.suggested_metadata, result.title
        assert "season" not in result.suggested_metadata, result.title
    # "105. Sitzung" and "ersten Teil der Führerschein-Reform" are not episodes either.
    assert any("105. Sitzung" in result.title for result in results)
    assert any("ersten Teil der" in result.title for result in results)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Tatort S01E03", (1, 3)),
        ("Tatort s1 e3", (1, 3)),
        ("Tatort S1 E3 Die Folge", (1, 3)),
        ("Der Fall (S12/E04)", (12, 4)),
        ("Der Fall S02.E10", (2, 10)),
        ("Der Fall (S1 / E3)", (1, 3)),
        ("Der Fall S00E02", (0, 2)),
        ("Der Fall - Staffel 2, Folge 5", (2, 5)),
        ("Der Fall (Staffel 3 Folge 12)", (3, 12)),
        ("Der Fall - staffel 2: folge 5", (2, 5)),
        ("Der Fall (Staffel 2 \u2013 Folge 5)", (2, 5)),
        ("Folge 3", (1, 3)),
        ("Der Fall: Folge 3 - Das Ende", (1, 3)),
        ("Der Fall, Teil 3", (1, 3)),
        ("Der Fall (3/8)", (1, 3)),
        ("Der Fall (1/2)", (1, 1)),
        ("Der Fall ( 3 / 8 )", (1, 3)),
        # The tag beats the running number; the words with a season beat a bare "Folge".
        ("Folge 50: Der Fall (S05/E02)", (5, 2)),
        ("Der Fall (Staffel 2, Folge 5) Teil 9", (2, 5)),
        ("Der Fall (S2E1) (3/8)", (2, 1)),
        # No pattern, or a number that is none.
        ("Der Fall", (None, None)),
        ("", (None, None)),
        ("Der Fall Teil", (None, None)),
        ("Mehrere Folgen am Stück", (None, None)),
        ("Folgen 3 und 4", (None, None)),
        ("Der Fall Teile 3", (None, None)),
        ("Der Fall Teilnehmer 3", (None, None)),
        ("Der Fall Folge3a", (None, None)),
        ("Teil 0", (None, None)),
        ("Der Fall S01E00", (None, None)),
        ("Der Fall S01E1234", (None, None)),
        ("Der Fall Folge 2024", (None, None)),
        ("Der Fall (9/8)", (None, None)),
        ("Der Fall (0/8)", (None, None)),
        ("Der Fall (13/11)", (None, None)),
        ("Der Fall vom 13/11/2026", (None, None)),
        ("MS1E3 Typ", (None, None)),
        ("S1", (None, None)),
        ("Sendung 3", (None, None)),
    ],
)  # fmt: skip
def test_episode_numbers_reads_the_common_title_patterns(title, expected):
    assert episode_numbers(title) == expected


def test_a_hit_carries_its_broadcast_time_and_a_hit_without_one_has_none():
    results = adapter(FakeFetcher(fixture("search.json"))).search("Bundestag", 25, deadline())
    assert results[0].published == 1794577200
    assert results[0].as_dict()["published"] == 1794577200
    undated = _item_with("https://nrodlzdf-a.akamaihd.net/x.mp4").as_result()
    assert undated.published is None
    assert "published" not in undated.as_dict(), "a source that does not date its hits adds no key"


def test_a_timestamp_in_milliseconds_or_out_of_range_is_handled():
    from ytp.search.adapters.mediathekview import _seconds

    assert _seconds(1794577200) == 1794577200
    assert _seconds(1794577200000) == 1794577200
    assert _seconds(None) is None
    assert _seconds(10**20) is None


# --- paging (#102) ---------------------------------------------------------------------------


def test_the_page_is_asked_with_its_offset_and_size():
    fetcher = FakeFetcher(fixture("search_page2.json"))
    adapter(fetcher).search("Bundestag", 5, deadline(), offset=5)
    body = json.loads(fetcher.calls[0][1]["body"])
    assert (body["offset"], body["size"]) == (5, 5)
    assert body["sortBy"] == "timestamp"
    assert body["sortOrder"] == "desc"


def test_the_recorded_second_page_has_the_next_hits_and_says_more_follow():
    results = adapter(FakeFetcher(fixture("search_page2.json"))).search(
        "Bundestag", 5, deadline(), offset=5
    )
    assert len(results) == 5
    assert results.more is True, "5 + 5 of 1919 hits: the API's own total says more follow"
    assert all(result.published for result in results)


def test_the_recorded_last_page_says_nothing_follows():
    results = adapter(FakeFetcher(fixture("search_last_page.json"))).search(
        "Geheimdienstreform", 50, deadline()
    )
    assert len(results) == 3
    assert results.more is False, "3 hits of a total of 3"


def test_without_a_total_a_full_page_means_maybe_more_and_a_short_one_does_not():
    answer = fixture("search_page2.json")
    del answer["result"]["queryInfo"]["totalResults"]
    full = adapter(FakeFetcher(answer)).search("Bundestag", 5, deadline(), offset=5)
    assert full.more is True
    short = adapter(FakeFetcher(answer)).search("Bundestag", 6, deadline(), offset=5)
    assert short.more is False


def test_unusable_entries_do_not_make_the_last_page_look_like_the_end():
    """A page whose hits are all dropped (no title) is still followed by another one."""
    answer = fixture("search_page2.json")
    for entry in answer["result"]["results"]:
        entry["title"] = ""
    results = adapter(FakeFetcher(answer)).search("Bundestag", 5, deadline(), offset=5)
    assert len(results) == 0
    assert results.more is True


def test_a_page_past_the_end_is_empty_with_no_more():
    results = adapter(
        FakeFetcher({"result": {"results": [], "queryInfo": {}}, "err": None})
    ).search("Bundestag", 50, deadline(), offset=150)
    assert results == []
    assert results.more is False


# --- the total of the whole query (#104) -------------------------------------------------------


def test_the_total_is_the_api_totalresults():
    first = adapter(FakeFetcher(fixture("search_page2.json"))).search(
        "Bundestag", 5, deadline(), offset=5
    )
    assert first.total == 1919
    last = adapter(FakeFetcher(fixture("search_last_page.json"))).search(
        "Geheimdienstreform", 50, deadline()
    )
    assert last.total == 3


@pytest.mark.parametrize("value", ["missing", None, -4, True, "many", [1919]])
def test_a_missing_or_unusable_totalresults_is_no_total(value):
    answer = fixture("search_page2.json")
    if value == "missing":
        del answer["result"]["queryInfo"]["totalResults"]
    else:
        answer["result"]["queryInfo"]["totalResults"] = value
    results = adapter(FakeFetcher(answer)).search("Bundestag", 5, deadline(), offset=5)
    assert results.total is None


def test_asking_for_no_hits_has_no_total():
    none = adapter(FakeFetcher(fixture("search_page2.json"))).search("Bundestag", 0, deadline())
    assert none.total is None
