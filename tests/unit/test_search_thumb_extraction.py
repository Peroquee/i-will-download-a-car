"""Which hits have a thumbnail, and where it comes from, for each source (issue #135).

The address is always built from, or checked against, the source's own thumbnail host and is never
passed on to the page (that is `test_search_thumbs.py`). MediathekView and The Pirate Bay have none.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ytp.safefetch import Fetched
from ytp.search import REGISTRY, AdapterContext
from ytp.search.adapters import internet_archive as ia
from ytp.search.adapters import librivox as lv
from ytp.search.adapters import mediathekview as mv
from ytp.search.adapters import piratebay as pb
from ytp.search.adapters import wikimedia_commons as wm
from ytp.search.adapters import youtube as yt
from ytp.search.service import usable_thumbnail_url

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "search"


def load(source: str, name: str):
    return json.loads((FIXTURES / source / name).read_text(encoding="utf-8"))


def spec_of(name: str):
    return next(entry.spec for entry in REGISTRY if entry.spec.name == name)


# --- Internet Archive --------------------------------------------------------------------------


def test_an_internet_archive_hit_has_the_image_service_address_of_its_identifier():
    hits = ia.parse_search(load("internet_archive", "search.json"), 50)
    assert hits
    for hit in hits:
        assert hit.thumbnail_url == f"https://archive.org/services/img/{hit.item_id}"
        assert usable_thumbnail_url(ia.SPEC, hit.thumbnail_url)


def test_the_archive_search_asks_for_the_description_field():
    assert "description" in ia.SEARCH_FIELDS
    assert "fl%5B%5D=description" in ia.search_url("big buck")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("A <i>short</i> film<br/>by Blender", "A short film by Blender"),
        (["first <b>one</b>", "second"], "first one"),
        ("", ""),
        (None, ""),
        (7, ""),
        ({"a": 1}, ""),
    ],
)
def test_an_archive_description_is_plain_text_from_a_string_or_a_list(raw, clean):
    doc = {"identifier": "x1", "title": "T", "mediatype": "movies", "description": raw}
    (hit,) = ia.parse_search({"response": {"docs": [doc]}}, 5)
    assert hit.description == clean


def test_an_archive_description_is_never_longer_than_300_characters():
    doc = {"identifier": "x1", "title": "T", "mediatype": "movies", "description": "w " * 5000}
    (hit,) = ia.parse_search({"response": {"docs": [doc]}}, 5)
    assert len(hit.description) == 300


def test_a_hostile_archive_answer_gives_no_thumbnail_for_a_bad_identifier():
    docs = [
        {"identifier": "../etc", "title": "T", "mediatype": "movies"},
        {"identifier": "a b", "title": "T", "mediatype": "movies"},
        {"identifier": "good-id", "title": "T", "mediatype": "movies"},
    ]
    hits = ia.parse_search({"response": {"docs": docs}}, 10)
    assert [hit.item_id for hit in hits] == ["good-id"]
    assert hits[0].thumbnail_url == "https://archive.org/services/img/good-id"


# --- LibriVox ----------------------------------------------------------------------------------


def test_a_librivox_hit_takes_its_cover_from_the_archive_item_and_has_a_plain_description():
    hits = lv.parse_search(load("librivox", "search.json"), 50)
    by_id = {hit.item_id: hit for hit in hits}
    holmes = by_id["314"]
    assert holmes.thumbnail_url == "https://archive.org/services/img/adventures_holmes"
    assert usable_thumbnail_url(lv.SPEC, holmes.thumbnail_url)
    assert "<" not in holmes.description
    assert len(holmes.description) <= 300
    # a book without an Archive identifier has no cover
    assert by_id["22681"].thumbnail_url == ""


def test_a_librivox_cover_is_never_built_from_a_foreign_address():
    book = {
        "id": "9",
        "title": "T",
        "url_iarchive": "https://evil.example/details/abc",
        "url_zip_file": "https://evil.example/compress/abc/file.zip",
        "description": "<p>x</p>",
    }
    (hit,) = lv.parse_search({"books": [book]}, 5)
    assert hit.thumbnail_url == ""
    assert hit.description == "x"


# --- Wikimedia Commons -------------------------------------------------------------------------


def _page(**imageinfo):
    return {
        "pageid": 5,
        "title": "File:Clip.webm",
        "imageinfo": [
            {
                "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Clip.webm",
                "mime": "video/webm",
                "size": 1000,
                "duration": 12.0,
                **imageinfo,
            }
        ],
    }


def _hits(*pages):
    return wm.parse_search({"query": {"pages": {str(i): page for i, page in enumerate(pages)}}}, 10)


def test_the_commons_search_asks_for_a_thumbnail_of_a_fixed_small_width():
    url = wm.search_url("clip")
    assert "iiurlwidth=240" in url
    assert wm.THUMBNAIL_WIDTH == 240


def test_a_commons_hit_has_the_apis_thumbnail_when_it_is_on_the_upload_host():
    thumb = (
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Clip.webm/240px-Clip.webm.jpg"
    )
    (hit,) = _hits(_page(thumburl=thumb))
    assert hit.thumbnail_url == thumb
    assert usable_thumbnail_url(wm.SPEC, hit.thumbnail_url)


@pytest.mark.parametrize(
    "thumburl",
    [
        None,  # a sound file has none
        "",
        "http://upload.wikimedia.org/x.jpg",
        "https://evil.example/x.jpg",
        "https://upload.wikimedia.org.evil.example/x.jpg",
        7,
    ],
)
def test_a_commons_hit_without_a_usable_thumbnail_address_has_none(thumburl):
    (hit,) = _hits(_page(thumburl=thumburl))
    assert hit.thumbnail_url == ""


def test_the_commons_fixture_without_thumbnails_still_gives_hits():
    hits = wm.parse_search(load("wikimedia_commons", "search.json"), 50)
    assert hits
    assert all(hit.thumbnail_url == "" for hit in hits)


# --- YouTube -----------------------------------------------------------------------------------


def test_a_youtube_hit_gets_the_picture_address_rebuilt_from_its_validated_id():
    entries = load("youtube", "search_flat.json")
    hits = yt.YoutubeSearch._to_results(entries, 50)
    assert hits
    for hit in hits:
        assert hit.thumbnail_url == f"https://i.ytimg.com/vi/{hit.item_id}/mqdefault.jpg"
        assert usable_thumbnail_url(yt.SPEC, hit.thumbnail_url)


def test_youtube_never_takes_the_extractors_thumbnail_list():
    entry = {
        "id": "dQw4w9WgXcQ",
        "title": "T",
        "thumbnails": [{"url": "https://evil.example/x.jpg"}],
        "thumbnail": "https://evil.example/y.jpg",
    }
    (hit,) = yt.YoutubeSearch._to_results([entry], 5)
    assert hit.thumbnail_url == "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg"


def test_a_youtube_description_is_used_only_when_the_entry_has_one():
    entry = {"id": "dQw4w9WgXcQ", "title": "T", "description": "Line one\nLine <b>two</b>"}
    other = {"id": "aaaaaaaaaaa", "title": "T", "description": None}
    first, second = yt.YoutubeSearch._to_results([entry, other], 5)
    assert first.description == "Line one Line two"
    assert second.description == ""
    assert "description" not in second.as_dict()


def test_a_video_id_that_is_not_one_has_no_hit_and_so_no_thumbnail():
    assert yt.YoutubeSearch._to_results([{"id": "../../x", "title": "T"}], 5) == []


# --- sources with and without pictures ---------------------------------------------------------


def test_mediathekview_has_no_thumbnails_and_the_pirate_bay_gets_only_lazy_refs():
    assert spec_of("mediathekview").thumbnail_hosts == ()
    answer = json.dumps(load("mediathekview", "search.json")).encode()
    fetcher = SimpleNamespace(
        fetch_bytes=lambda url, **kw: Fetched(url, "application/json", answer)
    )
    found = mv.MediathekViewAdapter(AdapterContext(settings=None, fetcher=fetcher)).search(
        "Bundestag", 25, time.monotonic() + 5
    )
    assert found
    for hit in found:
        assert hit.thumbnail_url == ""
        assert "thumb" not in hit.as_dict()

    assert spec_of("piratebay").thumbnail_hosts == ("image.tmdb.org",)
    assert spec_of("piratebay").thumbnail_provider == "tmdb"
    pirate = {hit.item_id: hit for hit in pb.parse_search(load("piratebay", "search.json"))}
    assert pirate
    movie = pirate["5317685"]  # imdb tt1254207, no year in the release name
    assert movie.thumbnail_url == ""
    assert movie.thumbnail_ref is not None
    assert movie.thumbnail_ref.imdb_id == "tt1254207"
    assert movie.thumbnail_ref.kind == "movie"
    as_dict = movie.as_dict()
    assert as_dict["thumb"] is True
    assert "thumbnail_ref" not in as_dict
    assert "tt1254207" not in str(as_dict)
    assert "image.tmdb.org" not in str(as_dict)
    music = pirate["4294609"]  # category 101: no poster lookup
    assert music.thumbnail_ref is None
    assert "thumb" not in music.as_dict()
