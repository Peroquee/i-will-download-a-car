#!/usr/bin/env python3
"""Record the Wikimedia Commons search fixtures once (issue #99).

Needs the network. The tests and CI never run this script: they read the files it writes under
``tests/fixtures/search/wikimedia_commons/``. Run it from the repository root with the app's
virtualenv::

    .venv/bin/python scripts/dev/record_search_wikimedia_commons.py

It records one real search answer (the adapter's own API call) and the matching `imageinfo`
answer for one page id, plus a hand-written ``hostile.json`` (no network). The hostile fixture
exercises markup in a title and in the licence, a foreign download host, credentials, http, a
stream playlist, the description page as a "download", missing/oversized fields, a non-media mime
type, an absurd size/duration, a lone surrogate (the JSON form of a non-UTF-8 text) and a page
without a page id.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

from ytp.safefetch import SafeFetcher  # noqa: E402
from ytp.search.adapters import wikimedia_commons as wc  # noqa: E402
from ytp.search.adapters._http import get_json  # noqa: E402

DEFAULT_OUTPUT = ROOT / "tests" / "fixtures" / "search" / "wikimedia_commons"
SEARCH_QUERY = "Big Buck Bunny"
UPLOAD = "https://upload.wikimedia.org/wikipedia/commons"


def _page(
    pageid: int,
    title: str,
    index: int,
    *,
    url: str = f"{UPLOAD}/x/hostile.webm",
    size: Any = 1234,
    mime: Any = "video/webm",
    duration: Any = 12.5,
    licence: Any = "CC BY-SA 4.0",
) -> dict[str, Any]:
    imageinfo: dict[str, Any] = {"url": url, "size": size, "mime": mime, "duration": duration}
    if licence is not None:
        imageinfo["extmetadata"] = {
            "LicenseShortName": {"value": licence, "source": "commons-desc-page"}
        }
    return {
        "pageid": pageid,
        "ns": 6,
        "title": title,
        "index": index,
        "imageinfo": [imageinfo],
    }


HOSTILE: dict[str, Any] = {
    "batchcomplete": "",
    "query": {
        "pages": {
            # 1. Valid hit: markup in the title stays text, the licence is HTML-ish metadata.
            "900000001": _page(
                900000001,
                'File:<b onclick="alert(1)">Markup</b> &amp; <script>alert(2)</script>.webm',
                1,
                url=f"{UPLOAD}/x/hostile_markup.webm",
                size=2048,
                licence=(
                    '<a href="https://creativecommons.org/licenses/by-sa/4.0/">'
                    "CC&nbsp;BY-SA&nbsp;4.0</a>"
                ),
            ),
            # 2. Valid hit without a licence: shown as "Lizenz unbekannt".
            "900000002": _page(
                900000002,
                "File:No licence.flac",
                2,
                url=f"{UPLOAD}/x/no_licence.flac",
                size="42",
                mime="audio/x-flac",
                duration="95",
                licence=None,
            ),
            # 3. A download address on a host that is not upload.wikimedia.org.
            "900000003": _page(
                900000003,
                "File:Foreign host.webm",
                3,
                url="https://evil.example/wikipedia/file.webm",
            ),
            # 4. A login in the address.
            "900000004": _page(
                900000004,
                "File:Credentials.webm",
                4,
                url="https://user:secret@upload.wikimedia.org/wikipedia/x/file.webm",
            ),
            # 5. Not https.
            "900000005": _page(
                900000005,
                "File:Plain http.webm",
                5,
                url="http://upload.wikimedia.org/wikipedia/x/file.webm",
            ),
            # 6. A stream playlist instead of a file.
            "900000006": _page(
                900000006,
                "File:Stream.m3u8",
                6,
                url=f"{UPLOAD}/x/stream.m3u8",
            ),
            # 7. The description page offered as the download address.
            "900000007": _page(
                900000007,
                "File:Description page.webm",
                7,
                url="https://commons.wikimedia.org/wiki/File:Description_page.webm",
            ),
            # 8. No imageinfo, and 9. imageinfo that is not a list.
            "900000008": {
                "pageid": 900000008,
                "ns": 6,
                "title": "File:No imageinfo.webm",
                "index": 8,
            },
            "900000009": {
                "pageid": 900000009,
                "ns": 6,
                "title": "File:Broken imageinfo.webm",
                "index": 9,
                "imageinfo": "not a list",
            },
            # 10. A non-media mime type.
            "900000010": _page(
                900000010,
                "File:A picture.webm",
                10,
                url=f"{UPLOAD}/x/picture.webm",
                mime="image/jpeg",
            ),
            # 11. An oversized title (far beyond the adapter's 500-character limit).
            "900000011": _page(900000011, "File:" + "x" * 10_000 + ".webm", 11),
            # 12. A lone surrogate (the JSON form of a non-UTF-8 text) in the title.
            "900000012": _page(900000012, "File:Non-UTF-8-\udcff.webm", 12),
            # 13. Valid hit without a page id: the adapter derives a stable id and remembers the
            #     title to resolve it later through `titles=`.
            "no-page-id": {
                "ns": 6,
                "title": "File:No page id.oga",
                "index": 13,
                "imageinfo": [
                    {
                        "url": f"{UPLOAD}/x/no_page_id.oga",
                        "size": 99,
                        "mime": "audio/ogg",
                        "duration": 7,
                        "extmetadata": {
                            "LicenseShortName": {"value": "Public domain", "source": "x"}
                        },
                    }
                ],
            },
            # 14. Valid hit with an absurd size and duration: both become None.
            "900000014": _page(
                900000014,
                "File:Absurd numbers.webm",
                14,
                url=f"{UPLOAD}/x/absurd.webm",
                size=10**30,
                duration=10**30,
            ),
            # 15. A page that is not an object at all.
            "900000015": "not a page object",
        }
    },
}


def _write(path: Path, payload: object, *, ascii_only: bool = False) -> None:
    text = json.dumps(payload, ensure_ascii=ascii_only, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def _record(fetcher: SafeFetcher, url: str, path: Path) -> object:
    payload = get_json(
        fetcher,
        url,
        user_agent=wc.SPEC.user_agent,
        deadline=time.monotonic() + 60.0,
    )
    _write(path, payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--query", default=SEARCH_QUERY, help="the search text to record")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"fixtures folder (default: {DEFAULT_OUTPUT.relative_to(ROOT)})",
    )
    parser.add_argument("--force", action="store_true", help="overwrite recorded files")
    args = parser.parse_args(argv)
    output: Path = args.output
    output.mkdir(parents=True, exist_ok=True)

    search_path = output / "search.json"
    if not args.force and search_path.exists():
        print("a fixture already exists; pass --force to record again", file=sys.stderr)
        return 1

    # Direct connection: the running app goes through the VPN proxy, the recorder does not.
    fetcher = SafeFetcher("")
    payload = _record(fetcher, wc.search_url(args.query), search_path)
    hits = wc.parse_hits(payload, 25)
    page_id = next(
        (hit.item_id for hit in hits if wc.PAGE_ID.fullmatch(hit.item_id)),
        None,
    )
    if page_id is None:
        print("the recorded search had no page id to resolve", file=sys.stderr)
        return 1
    _record(fetcher, wc.page_lookup_url(page_id), output / f"resolve_{page_id}.json")
    _write(output / "hostile.json", HOSTILE, ascii_only=True)
    print(f"recorded {len(hits)} search hits and page {page_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
