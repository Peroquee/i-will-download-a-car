"""Wikimedia Commons thumbnails (issue #141): `thumb.wikimedia.org`, and the thumbnail check kept
apart from the download-host check.

`search_thumbs.json` is a real answer recorded on 2026-11-21 for "nature filetype:video|audio" with
`iiurlwidth=240`, cut to three hits (no `extmetadata`): two videos whose `thumburl` is on
`thumb.wikimedia.org` and one sound file whose `thumburl` is Commons' generic file-type icon on
`commons.wikimedia.org` (47 and 3 of the 50 hits of the real answer).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from ytp.search import REGISTRY
from ytp.search.adapters import wikimedia_commons as wm
from ytp.search.base import SourceError
from ytp.search.service import usable_thumbnail_url

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "search" / "wikimedia_commons"
LOGGER = "ytp.search.adapters.wikimedia_commons"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def page(number: int, thumburl: object, *, url: str | None = None):
    return {
        "pageid": number,
        "title": f"File:Clip {number}.webm",
        "index": number,
        "imageinfo": [
            {
                "url": url
                or f"https://upload.wikimedia.org/wikipedia/commons/a/ab/Clip_{number}.webm",
                "mime": "video/webm",
                "size": 1000,
                "duration": 12.0,
                "thumburl": thumburl,
            }
        ],
    }


def search(*pages):
    return wm.parse_search({"query": {"pages": {str(p["pageid"]): p for p in pages}}}, 100)


def test_the_spec_allows_the_thumbnail_host_as_an_exact_list():
    assert wm.SPEC.thumbnail_hosts == ("thumb.wikimedia.org", "upload.wikimedia.org")
    assert wm.SPEC.allowed_hosts == ("upload.wikimedia.org",), "downloads stay on one host"
    assert all(
        not host.startswith("*") and host != "wikimedia.org" for host in wm.SPEC.thumbnail_hosts
    )


def test_the_registry_has_the_same_hosts():
    spec = next(entry.spec for entry in REGISTRY if entry.spec.name == "wikimedia_commons")
    assert spec.thumbnail_hosts == ("thumb.wikimedia.org", "upload.wikimedia.org")


def test_the_real_answer_gives_thumbnails_on_the_thumb_host_and_keeps_every_hit():
    answer = load("search_thumbs.json")
    hits = wm.parse_search(answer, 50)
    assert len(hits) == 3
    by_id = {pg["pageid"]: pg["imageinfo"][0] for pg in answer["query"]["pages"].values()}
    videos = [hit for hit in hits if hit.thumbnail_url]
    assert len(videos) == 2
    for hit in videos:
        assert hit.thumbnail_url.startswith("https://thumb.wikimedia.org/wikipedia/commons/thumb/")
        assert usable_thumbnail_url(wm.SPEC, hit.thumbnail_url)
    for hit in hits:
        assert hit.kind == "direct"
        assert hit.title
    assert {hit.item_id for hit in hits} == {str(number) for number in by_id}


def test_the_generic_sound_icon_is_no_thumbnail_and_the_hit_stays(caplog):
    answer = load("search_thumbs.json")
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        hits = wm.parse_search(answer, 50)
    sound = next(hit for hit in hits if "Birds" in hit.title)
    assert sound.thumbnail_url == ""
    assert sound.suggested_target == "music"
    assert [r for r in caplog.records if r.name == LOGGER] == [], "the icon is not logged at all"


def test_a_real_search_logs_nothing_above_debug(caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        wm.parse_search(load("search_thumbs.json"), 50)
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == []


def test_a_refused_thumbnail_host_leaves_the_hit_intact_and_logs_once_without_a_warning(caplog):
    pages = [page(n, "https://elsewhere.example/t.jpg?token=secret") for n in range(1, 31)]
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        hits = search(*pages)
    assert len(hits) == 30, "no hit is dropped because of its thumbnail"
    assert all(hit.thumbnail_url == "" for hit in hits)
    assert all(hit.item_id and hit.title for hit in hits)
    records = [r for r in caplog.records if r.name == LOGGER]
    assert [r.levelno for r in records] == [logging.INFO], "one line per search, never a WARNING"
    assert "thumbnail host refused" in records[0].getMessage()
    assert "download host refused" not in " ".join(r.getMessage() for r in records)
    assert records[0].hosts == ["elsewhere.example"]
    assert records[0].hits == 30
    assert "secret" not in str(records[0].__dict__)


def test_a_thumbnail_on_another_host_does_not_trigger_the_download_check(caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        (hit,) = search(page(1, "https://thumb.example.org/x.jpg"))
    assert hit.thumbnail_url == ""
    assert not [r for r in caplog.records if "download host" in r.getMessage()]
    assert hit.page_url == "" or hit.page_url.startswith("https://")


THUMB = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Clip.webm/240px-Clip.webm.jpg"


@pytest.mark.parametrize(
    "thumburl",
    [
        "http://thumb.wikimedia.org/x.jpg",  # not https
        "https://user:pw@thumb.wikimedia.org/x.jpg",  # a login
        "https://thumb.wikimedia.org.evil.example/x.jpg",
        "https://evil.thumb.wikimedia.org/x.jpg",  # exact hosts, no subdomain wildcard
        "https://wikimedia.org/x.jpg",
        "https://other.wikimedia.org/x.jpg",
        "https://commons.wikimedia.org/wiki/File:Clip.webm",  # a page, not the icon path
        "https://commons.wikimedia.org/w/resources/other/x.png",
        "https://thumb.wikimedia.org:99999/x.jpg",  # a malformed port
        "",
        None,
        7,
    ],
)
def test_a_refused_thumbnail_address_means_no_thumbnail(thumburl):
    (hit,) = search(page(1, thumburl))
    assert hit.thumbnail_url == ""
    assert hit.title == "File:Clip 1.webm"


@pytest.mark.parametrize("thumburl", [THUMB, THUMB.replace("thumb.", "upload.")])
def test_both_thumbnail_hosts_are_accepted(thumburl):
    (hit,) = search(page(1, thumburl))
    assert hit.thumbnail_url == thumburl
    assert usable_thumbnail_url(wm.SPEC, thumburl)


def test_a_thumbnail_host_is_still_never_a_download_host():
    with pytest.raises(SourceError, match=r"upload\.wikimedia\.org"):
        wm._checked_download_url("https://thumb.wikimedia.org/wikipedia/commons/a/ab/Clip.webm")
    assert search(page(1, THUMB, url="https://thumb.wikimedia.org/a/b/Clip.webm")) == []


def test_the_download_host_check_still_warns_for_a_download(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER), pytest.raises(SourceError):
        wm._checked_download_url("https://evil.example/Clip.webm")
    assert [r.levelno for r in caplog.records if r.name == LOGGER] == [logging.WARNING]
